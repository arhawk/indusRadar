"""Round-6 event library denoise for a rolling lookback window.

Goals (no invented facts):
- Merge reprint / same-body clusters into one display weight.
- Down-weight pure background / glossary news.
- Separate policy vs commercial orders; product launch vs customer validation;
  government procurement vs commercial demand.
- Keep export-control events but collapse duplicate headlines.
- Preserve evidence_grade, event_status, and source links on each row.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from indusradar.db.models import EventRow
from indusradar.event_library import title_fingerprint

# Soft tags stored in quality_flags_json / jev_summary — never wipe evidence fields.
FLAG_REPRINT_MERGED = "denoise_reprint_merged"
FLAG_BACKGROUND = "denoise_background"
FLAG_EXPORT_COLLAPSED = "denoise_export_collapsed"
FLAG_POLICY_NOT_ORDER = "denoise_policy_not_order"
FLAG_PRODUCT_NOT_VALIDATION = "denoise_product_not_validation"
FLAG_PROCUREMENT_NOT_COMMERCIAL = "denoise_procurement_not_commercial"

_BACKGROUND = re.compile(
    r"(什么是|百科|概念股|盘前必读|早报|晚报|一周回顾|glossary|what\s+is|"
    r"backgrounder|explainer|科普|入门|"
    r"激光治疗|半导体激光治疗|泌尿外科|医院关于)",
    re.I,
)
_POLICY = re.compile(
    r"(政策|监管|部委|发改委|工信部|商务部|海关|regulation|policy|tariff|"
    r"export\s+control|实体清单|entity\s+list|bis\b)",
    re.I,
)
_ORDER = re.compile(
    r"(订单|中标|签约|long[- ]term\s+agreement|purchase\s+order|合同|"
    r"\border\b|contract\s+win|award)",
    re.I,
)
_PRODUCT_LAUNCH = re.compile(
    r"(发布|推出|launch|unveil|announce.{0,20}product|新品|roadmap)",
    re.I,
)
_VALIDATION = re.compile(
    r"(客户验证|送样|认证|qualification|customer\s+validation|design[- ]in|"
    r"sampling|量产|mass\s+production)",
    re.I,
)
_PROCUREMENT = re.compile(
    r"(政采|政府采购|中央预算|专项债|招标公告|government\s+procurement|"
    r"tender\s+notice)",
    re.I,
)
_COMMERCIAL = re.compile(
    r"(商业化|cloud厂商|hyperscaler|datacenter|数据中心|CSP|AWS|Azure|GCP|"
    r"commercial\s+deploy)",
    re.I,
)
_EXPORT = re.compile(
    r"(出口管制|export\s+control|entity\s+list|实体清单|制裁|sanction|"
    r"bis\b|芯片管制)",
    re.I,
)


@dataclass
class DenoiseStats:
    window_days: int = 30
    before_count: int = 0
    after_active_count: int = 0
    reprints_merged: int = 0
    background_downweighted: int = 0
    export_collapsed: int = 0
    policy_tagged: int = 0
    product_tagged: int = 0
    procurement_tagged: int = 0
    flags_written: int = 0
    by_event_type_before: dict[str, int] = field(default_factory=dict)
    by_event_type_after: dict[str, int] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "window_days": self.window_days,
            "before_count": self.before_count,
            "after_active_count": self.after_active_count,
            "reprints_merged": self.reprints_merged,
            "background_downweighted": self.background_downweighted,
            "export_collapsed": self.export_collapsed,
            "policy_tagged": self.policy_tagged,
            "product_tagged": self.product_tagged,
            "procurement_tagged": self.procurement_tagged,
            "flags_written": self.flags_written,
            "by_event_type_before": self.by_event_type_before,
            "by_event_type_after": self.by_event_type_after,
            "notes": self.notes,
        }


def _flags(row: EventRow) -> list[str]:
    try:
        raw = json.loads(row.quality_flags_json or "[]")
    except json.JSONDecodeError:
        raw = []
    return [str(x) for x in raw] if isinstance(raw, list) else []


def _set_flags(row: EventRow, flags: list[str]) -> None:
    # Preserve order, unique.
    seen: set[str] = set()
    out: list[str] = []
    for f in flags:
        if f not in seen:
            seen.add(f)
            out.append(f)
    row.quality_flags_json = json.dumps(out, ensure_ascii=False)


def _text(row: EventRow) -> str:
    return f"{row.title or ''}\n{row.summary or ''}"


def _bump_importance(row: EventRow, factor: float, floor: float = 0.5) -> None:
    if row.importance_score is None:
        row.importance_score = floor
        return
    row.importance_score = max(floor, min(10.0, float(row.importance_score) * factor))


def denoise_events(
    session: Session,
    *,
    as_of: date | None = None,
    lookback_days: int = 30,
) -> dict[str, Any]:
    """Apply denoise rules to events in the lookback window; persist flag/score updates."""
    as_of = as_of or datetime.now(timezone.utc).date()
    start = datetime.combine(
        as_of - timedelta(days=lookback_days), datetime.min.time(), tzinfo=timezone.utc
    )
    rows = list(
        session.scalars(
            select(EventRow).where(
                or_(
                    EventRow.event_date >= start,
                    EventRow.first_seen_at >= start,
                    EventRow.created_at >= start,
                )
            )
        ).all()
    )
    stats = DenoiseStats(window_days=lookback_days, before_count=len(rows))
    for r in rows:
        key = r.event_type or "UNKNOWN"
        stats.by_event_type_before[key] = stats.by_event_type_before.get(key, 0) + 1

    # --- 1) Reprint / same-cluster merge: keep canonical, down-weight siblings ---
    by_cluster: dict[str, list[EventRow]] = defaultdict(list)
    for r in rows:
        ck = r.cluster_key or f"event:{r.event_id}"
        by_cluster[ck].append(r)
    for members in by_cluster.values():
        if len(members) < 2:
            continue
        # Prefer highest evidence / importance as canonical.
        def _canon_key(e: EventRow) -> tuple:
            grade = (e.evidence_grade or e.evidence_level or "E5").upper()
            g_rank = {"E1": 0, "E2": 1, "E3": 2, "E4": 3, "E5": 4}.get(grade, 5)
            return (g_rank, -(e.importance_score or 0), e.created_at or datetime.min.replace(tzinfo=timezone.utc))

        ordered = sorted(members, key=_canon_key)
        canon = ordered[0]
        for sib in ordered[1:]:
            flags = _flags(sib)
            if FLAG_REPRINT_MERGED not in flags:
                flags.append(FLAG_REPRINT_MERGED)
                stats.reprints_merged += 1
                stats.flags_written += 1
            _set_flags(sib, flags)
            _bump_importance(sib, 0.35, floor=0.3)
            if sib.event_status not in {"SUPERSEDED", "MERGED"}:
                sib.event_status = "MERGED"

    # --- 2) Title-fingerprint collapse for export-control spam ---
    export_groups: dict[str, list[EventRow]] = defaultdict(list)
    for r in rows:
        blob = _text(r)
        if _EXPORT.search(blob) or (r.event_type or "") == "EXPORT_RESTRICTION":
            export_groups[title_fingerprint(r.title or "")].append(r)
    for group in export_groups.values():
        if len(group) < 2:
            continue
        ordered = sorted(
            group,
            key=lambda e: (
                -((e.importance_score or 0)),
                e.created_at or datetime.min.replace(tzinfo=timezone.utc),
            ),
        )
        for sib in ordered[1:]:
            flags = _flags(sib)
            if FLAG_EXPORT_COLLAPSED not in flags:
                flags.append(FLAG_EXPORT_COLLAPSED)
                stats.export_collapsed += 1
                stats.flags_written += 1
            _set_flags(sib, flags)
            _bump_importance(sib, 0.4, floor=0.4)
            if sib.event_status not in {"SUPERSEDED", "MERGED"}:
                sib.event_status = "MERGED"

    # --- 3) Per-event semantic down-weights / tags ---
    for r in rows:
        blob = _text(r)
        flags = _flags(r)
        changed = False

        if _BACKGROUND.search(blob):
            if FLAG_BACKGROUND not in flags:
                flags.append(FLAG_BACKGROUND)
                stats.background_downweighted += 1
                changed = True
            _bump_importance(r, 0.45, floor=0.4)

        if _POLICY.search(blob) and not _ORDER.search(blob):
            if FLAG_POLICY_NOT_ORDER not in flags:
                flags.append(FLAG_POLICY_NOT_ORDER)
                stats.policy_tagged += 1
                changed = True
            # Policy ≠ commercial order
            if (r.event_type or "").upper() in {"ORDER", "CONTRACT", "BID_WINNING"}:
                r.event_type = "REGULATION"

        if _PRODUCT_LAUNCH.search(blob) and not _VALIDATION.search(blob):
            if FLAG_PRODUCT_NOT_VALIDATION not in flags:
                flags.append(FLAG_PRODUCT_NOT_VALIDATION)
                stats.product_tagged += 1
                changed = True

        if _PROCUREMENT.search(blob) and not _COMMERCIAL.search(blob):
            if FLAG_PROCUREMENT_NOT_COMMERCIAL not in flags:
                flags.append(FLAG_PROCUREMENT_NOT_COMMERCIAL)
                stats.procurement_tagged += 1
                changed = True
            # Local gov server tenders are noise vs commercial optical demand.
            _bump_importance(r, 0.5, floor=0.4)

        if changed:
            _set_flags(r, flags)
            stats.flags_written += 1
        r.last_updated_at = datetime.now(timezone.utc)

    # --- 4) Title-fingerprint merge for 政府采购 / tender spam ---
    tender_groups: dict[str, list[EventRow]] = defaultdict(list)
    for r in rows:
        if FLAG_PROCUREMENT_NOT_COMMERCIAL in _flags(r) or (r.event_type or "") == "TENDER":
            # Coarser key: strip leading [政府采购] and numeric corrections.
            t = re.sub(r"^\[政府采购\]\s*", "", r.title or "")
            t = re.sub(r"(二次|三次|第[一二三]次|更正公告).*$", "", t)
            tender_groups[title_fingerprint(t)].append(r)
    for group in tender_groups.values():
        if len(group) < 2:
            continue
        ordered = sorted(
            group,
            key=lambda e: (
                -(e.importance_score or 0),
                e.created_at or datetime.min.replace(tzinfo=timezone.utc),
            ),
        )
        for sib in ordered[1:]:
            flags = _flags(sib)
            if FLAG_REPRINT_MERGED not in flags:
                flags.append(FLAG_REPRINT_MERGED)
                stats.reprints_merged += 1
                stats.flags_written += 1
            _set_flags(sib, flags)
            _bump_importance(sib, 0.3, floor=0.2)
            if sib.event_status not in {"SUPERSEDED", "MERGED"}:
                sib.event_status = "MERGED"

    # Active = not MERGED/SUPERSEDED and importance >= 1.0 (or unknown score kept if not background)
    active = []
    for r in rows:
        if (r.event_status or "").upper() in {"MERGED", "SUPERSEDED"}:
            continue
        if FLAG_BACKGROUND in _flags(r) and (r.importance_score or 0) < 1.0:
            continue
        active.append(r)
        key = r.event_type or "UNKNOWN"
        stats.by_event_type_after[key] = stats.by_event_type_after.get(key, 0) + 1

    stats.after_active_count = len(active)
    stats.notes.append(
        "Denoise adjusts importance/flags/status only; evidence_grade and source links retained."
    )
    session.flush()
    return stats.to_dict()
