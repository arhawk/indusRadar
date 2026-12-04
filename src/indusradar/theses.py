"""Research Thesis Registry (architecture master §9).

Fixed remark-pool notes are hypotheses — never treated as proven facts.
Weekly review statuses: CONFIRMED / WEAKENED / INVALIDATED / UNCHANGED / NEEDS_REVIEW.

Gap F deepens weekly updates: idempotent week rows, evidence refs, prior-week
delta, confidence from evidence grades, and deterministic §8.11 cognition.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.config_loader import load_watchlist
from indusradar.db.models import EventEvidenceRow, EventRow, ResearchThesisRow, ThesisReviewRow
from indusradar.reports.status import MISSING_SOFT, NO_NEW
from indusradar.settings import Settings, get_settings

REVIEW_STATUSES = frozenset(
    {"CONFIRMED", "WEAKENED", "INVALIDATED", "UNCHANGED", "NEEDS_REVIEW"}
)
LIFECYCLE_STATUSES = frozenset({"ACTIVE", "UNDER_REVIEW", "REJECTED", "CONFIRMED"})


def seed_theses_from_watchlist(
    session: Session,
    *,
    settings: Settings | None = None,
) -> int:
    """Upsert theses from watchlist investor_notes. Returns rows created."""
    settings = settings or get_settings()
    watchlist = load_watchlist(settings.watchlist_path)
    notes = watchlist.investor_notes or []
    now = datetime.now(timezone.utc)
    created = 0
    for note in notes:
        tid = str(note.get("id") or "").strip()
        text = str(note.get("text") or "").strip()
        if not tid or not text:
            continue
        existing = session.scalar(
            select(ResearchThesisRow).where(ResearchThesisRow.thesis_id == tid)
        )
        title = text[:48] + ("…" if len(text) > 48 else "")
        if existing:
            existing.statement = text
            existing.title = title
            existing.updated_at = now
            continue
        session.add(
            ResearchThesisRow(
                thesis_id=tid,
                title=title,
                statement=text,
                status="ACTIVE",
                last_review_status="UNCHANGED",
                confidence=None,
                supporting_events_json="[]",
                opposing_events_json="[]",
                owner_notes="Seeded from watchlist investor_notes — hypothesis, not fact",
                source=str(note.get("source") or "user_supplied_framework"),
                created_at=now,
                updated_at=now,
            )
        )
        created += 1
    session.flush()
    return created


def list_theses(session: Session) -> list[ResearchThesisRow]:
    return list(
        session.scalars(select(ResearchThesisRow).order_by(ResearchThesisRow.thesis_id)).all()
    )


def review_theses_for_week(
    session: Session,
    week_id: str,
    event_rows: list[EventRow],
    *,
    settings: Settings | None = None,
    use_llm: bool = False,
) -> list[dict[str, Any]]:
    """Update theses against week events. Soft-fails without LLM (heuristic path).

    Idempotent per (thesis_id, week_id): re-running the same week updates the
    existing ThesisReviewRow instead of appending duplicates.
    """
    settings = settings or get_settings()
    seed_theses_from_watchlist(session, settings=settings)
    theses = list_theses(session)
    now = datetime.now(timezone.utc)
    results: list[dict[str, Any]] = []

    llm_map: dict[str, dict[str, Any]] = {}
    if use_llm and settings.llm_configured and theses:
        try:
            llm_map = _llm_thesis_reviews(theses, event_rows, settings)
        except Exception:  # noqa: BLE001
            llm_map = {}

    for th in theses:
        prior_status = th.last_review_status
        prior_week = _prior_review_row(session, th.thesis_id, week_id)
        if prior_week is not None:
            prior_status = prior_week.review_status

        if th.thesis_id in llm_map:
            review_status = str(llm_map[th.thesis_id].get("review_status") or "UNCHANGED")
            reason = str(llm_map[th.thesis_id].get("reason") or "")
            event_ids = list(llm_map[th.thesis_id].get("event_ids") or [])
            # LLM may only cite events that exist in this week's window.
            allowed = {e.event_id for e in event_rows}
            event_ids = [eid for eid in event_ids if eid in allowed]
        else:
            review_status, reason, event_ids = _heuristic_review(th, event_rows)

        if review_status not in REVIEW_STATUSES:
            review_status = "UNCHANGED"

        supporting = json.loads(th.supporting_events_json or "[]")
        opposing = json.loads(th.opposing_events_json or "[]")
        for eid in event_ids:
            if review_status in {"CONFIRMED"} and eid not in supporting:
                supporting.append(eid)
            if review_status in {"WEAKENED", "INVALIDATED"} and eid not in opposing:
                opposing.append(eid)

        evidence_refs = _evidence_refs_for_events(session, event_ids)
        confidence = _confidence_from_events(event_rows, event_ids, review_status)

        th.last_review_status = review_status
        th.supporting_events_json = json.dumps(supporting, ensure_ascii=False)
        th.opposing_events_json = json.dumps(opposing, ensure_ascii=False)
        th.confidence = confidence
        th.updated_at = now
        if review_status == "NEEDS_REVIEW":
            th.status = "UNDER_REVIEW"
        elif review_status == "INVALIDATED":
            th.status = "REJECTED"
        elif review_status == "CONFIRMED" and th.status == "ACTIVE":
            # Keep ACTIVE until human promotes; last_review_status carries CONFIRMED.
            pass
        elif review_status == "WEAKENED" and th.status == "CONFIRMED":
            th.status = "UNDER_REVIEW"

        existing = session.scalar(
            select(ThesisReviewRow).where(
                ThesisReviewRow.thesis_id == th.thesis_id,
                ThesisReviewRow.week_id == week_id,
            )
        )
        if existing is not None:
            existing.review_status = review_status
            existing.reason = reason[:800] if reason else None
            existing.event_ids_json = json.dumps(event_ids, ensure_ascii=False)
            existing.created_at = now
        else:
            session.add(
                ThesisReviewRow(
                    thesis_id=th.thesis_id,
                    week_id=week_id,
                    review_status=review_status,
                    reason=reason[:800] if reason else None,
                    event_ids_json=json.dumps(event_ids, ensure_ascii=False),
                    created_at=now,
                )
            )

        delta = _status_delta(prior_status, review_status)
        results.append(
            {
                "thesis_id": th.thesis_id,
                "title": th.title,
                "statement": th.statement,
                "lifecycle": th.status,
                "review_status": review_status,
                "prior_review_status": prior_status,
                "status_delta": delta,
                "reason": reason,
                "event_ids": event_ids,
                "evidence_refs": evidence_refs,
                "confidence": confidence,
                "disclaimer": "研究假设 — 不得当作已证实事实；CONFIRMED≠已证实事实",
            }
        )
    session.flush()
    return results


def build_cognition_iteration(
    thesis_reviews: list[dict[str, Any]],
    event_rows: list[EventRow],
    *,
    history_event_ids: list[str] | None = None,
) -> dict[str, Any]:
    """§8.11 deterministic cognition from thesis reviews + week events.

    Soft LLM may elaborate empty narrative slots later; structured thesis
    deltas and linked event IDs stay locked.
    """
    confirmed = [r for r in thesis_reviews if r.get("review_status") == "CONFIRMED"]
    weakened = [
        r for r in thesis_reviews if r.get("review_status") in {"WEAKENED", "INVALIDATED"}
    ]
    needs = [r for r in thesis_reviews if r.get("review_status") == "NEEDS_REVIEW"]
    changed = [
        r
        for r in thesis_reviews
        if r.get("status_delta") not in {None, "UNCHANGED", "SAME"}
        and r.get("review_status") != "UNCHANGED"
    ]

    def _line(r: dict[str, Any]) -> str:
        eid_s = ",".join(r.get("event_ids") or []) or "—"
        return (
            f"[{r.get('review_status')}] {r.get('thesis_id')}: "
            f"{(r.get('reason') or '')[:120]} (events={eid_s})"
        )

    relative = (
        "；".join(_line(r) for r in changed[:6])
        if changed
        else "本周研究假设相对上周无状态跃迁（多为 UNCHANGED）"
    )
    logic = (
        "；".join(_line(r) for r in confirmed[:4])
        if confirmed
        else MISSING_SOFT
    )
    fallacy = (
        "；".join(_line(r) for r in weakened[:4])
        if weakened
        else MISSING_SOFT
    )
    new_facts = []
    for ev in sorted(
        event_rows,
        key=lambda r: (
            r.importance_score is not None,
            r.importance_score or -1.0,
            (r.evidence_grade or "E5"),
        ),
        reverse=True,
    )[:5]:
        grade = ev.evidence_grade or ev.evidence_level or "?"
        new_facts.append(f"[{grade}] {ev.title} ({ev.event_id})")

    open_q = [_line(r) for r in needs[:4]] or [NO_NEW]

    linked = list(history_event_ids or [])
    for r in thesis_reviews:
        for eid in r.get("event_ids") or []:
            if eid not in linked:
                linked.append(eid)

    return {
        "相对上周变化": relative,
        "逻辑修正": logic if confirmed else "本周无假设获更多支持（非证伪）",
        "误区修正": fallacy if weakened else "本周无假设被削弱/证伪",
        "新产业真相": "；".join(new_facts) if new_facts else MISSING_SOFT,
        "仍待验证": open_q,
        "thesis_status_counts": {
            "CONFIRMED": len(confirmed),
            "WEAKENED": len([r for r in thesis_reviews if r.get("review_status") == "WEAKENED"]),
            "INVALIDATED": len(
                [r for r in thesis_reviews if r.get("review_status") == "INVALIDATED"]
            ),
            "UNCHANGED": len(
                [r for r in thesis_reviews if r.get("review_status") == "UNCHANGED"]
            ),
            "NEEDS_REVIEW": len(needs),
        },
        "linked_event_ids": linked[:16],
        "disclaimer": "认知迭代绑定 thesis_reviews + event_id；假设≠事实",
        "_source": "thesis_registry_v1",
    }


def _prior_review_row(
    session: Session, thesis_id: str, week_id: str
) -> ThesisReviewRow | None:
    rows = list(
        session.scalars(
            select(ThesisReviewRow)
            .where(
                ThesisReviewRow.thesis_id == thesis_id,
                ThesisReviewRow.week_id != week_id,
            )
            .order_by(ThesisReviewRow.week_id.desc(), ThesisReviewRow.id.desc())
        ).all()
    )
    return rows[0] if rows else None


def _status_delta(prior: str | None, current: str) -> str:
    if not prior or prior == current:
        return "SAME" if prior == current else "NEW"
    return f"{prior}→{current}"


def _evidence_refs_for_events(
    session: Session, event_ids: list[str], *, limit_per: int = 2
) -> list[str]:
    out: list[str] = []
    for eid in event_ids[:8]:
        links = list(
            session.scalars(
                select(EventEvidenceRow)
                .where(EventEvidenceRow.event_id == eid)
                .order_by(EventEvidenceRow.id)
                .limit(limit_per)
            ).all()
        )
        if not links:
            out.append(f"{eid}: (no evidence link)")
            continue
        for lnk in links:
            grade = lnk.evidence_grade or "?"
            excerpt = (lnk.evidence_excerpt or "")[:60]
            out.append(
                f"{eid}/{lnk.document_id[:12]}… grade={grade} {excerpt}".strip()
            )
    return out


def _confidence_from_events(
    events: list[EventRow],
    event_ids: list[str],
    review_status: str,
) -> float | None:
    """Conservative 0–1 confidence from cited evidence grades. No events → None."""
    if review_status == "UNCHANGED" or not event_ids:
        return None
    by_id = {e.event_id: e for e in events}
    weights = {"E1": 1.0, "E2": 0.85, "E3": 0.55, "E4": 0.3, "E5": 0.15}
    scores: list[float] = []
    for eid in event_ids:
        ev = by_id.get(eid)
        if ev is None:
            continue
        grade = (ev.evidence_grade or "").upper()
        scores.append(weights.get(grade, 0.25))
    if not scores:
        return None
    base = sum(scores) / len(scores)
    if review_status == "NEEDS_REVIEW":
        base *= 0.5
    elif review_status == "INVALIDATED":
        base = min(1.0, base + 0.1)
    return round(min(1.0, max(0.0, base)), 3)


def _heuristic_review(
    thesis: ResearchThesisRow,
    events: list[EventRow],
) -> tuple[str, str, list[str]]:
    """Keyword / direction heuristic when LLM unavailable — conservative."""
    text = (thesis.statement or "").lower()
    keywords = _thesis_keywords(text)
    supporting: list[str] = []
    opposing: list[str] = []
    conflicted = False

    # Thesis-specific polarity hints (layered cut / domestic loop / etc.)
    thesis_negative_frame = any(
        k in text for k in ("切割", "风险", "控仓", "高依赖", "紧张")
    )

    for ev in events:
        blob = f"{ev.title} {ev.summary} {ev.primary_topic or ''} {ev.event_type or ''}".lower()
        if keywords and not any(k in blob for k in keywords):
            continue
        if not keywords:
            # No keyword anchor — do not force-match unrelated events
            continue
        grade = (ev.evidence_grade or "").upper()
        direction = (ev.impact_direction or ev.direction or "").upper()
        status = (ev.event_status or "").upper()
        if status == "CONFLICTED":
            conflicted = True
            opposing.append(ev.event_id)
            continue
        strong = grade in {"E1", "E2"} or (
            ev.importance_score is not None and ev.importance_score >= 7.0
        )
        if not strong and grade not in {"E3"}:
            continue
        if any(x in direction for x in ("NEGATIVE", "STRONG_NEGATIVE")):
            # Negative news can CONFIRM a risk/cut thesis rather than weaken it.
            if thesis_negative_frame and any(
                k in text for k in ("切割", "分层", "风险", "高依赖")
            ):
                supporting.append(ev.event_id)
            else:
                opposing.append(ev.event_id)
        elif any(x in direction for x in ("POSITIVE", "STRONG_POSITIVE")):
            if thesis_negative_frame and any(k in text for k in ("切割", "分层")):
                # Positive relaxation weakens a layered-cut risk thesis only lightly
                opposing.append(ev.event_id)
            else:
                supporting.append(ev.event_id)
        else:
            supporting.append(ev.event_id)

    if conflicted:
        return "NEEDS_REVIEW", "出现 CONFLICTED 事件与假设关键词重叠", opposing[:5]
    if opposing and not supporting:
        return "WEAKENED", "本周相关负面证据上升（启发式，待人工复核）", opposing[:5]
    if supporting and not opposing:
        return "CONFIRMED", "本周相关正面证据增加（启发式，待人工复核）", supporting[:5]
    if supporting and opposing:
        return "NEEDS_REVIEW", "正负面证据并存", (supporting + opposing)[:5]
    return "UNCHANGED", "本周无足够相关高证据事件", []


def _thesis_keywords(statement: str) -> list[str]:
    seeds = [
        "地缘",
        "切割",
        "本土",
        "闭环",
        "现金流",
        "稼动率",
        "北美",
        "ai ssd",
        "推理",
        "新凯来",
        "设备",
        "国产",
        "idm",
        "gpu",
        "出口管制",
        "算力",
    ]
    found = [s for s in seeds if s in statement]
    # Also pull short CJK tokens from statement
    cjk = re.findall(r"[\u4e00-\u9fff]{2,6}", statement)
    for tok in cjk[:8]:
        if tok not in found:
            found.append(tok)
    return found[:12]


def _llm_thesis_reviews(
    theses: list[ResearchThesisRow],
    events: list[EventRow],
    settings: Settings,
) -> dict[str, dict[str, Any]]:
    from indusradar.llm.deepseek import DeepSeekClient

    payload = {
        "theses": [
            {"thesis_id": t.thesis_id, "statement": t.statement, "status": t.status}
            for t in theses
        ],
        "events": [
            {
                "event_id": e.event_id,
                "title": e.title,
                "evidence_grade": e.evidence_grade,
                "impact_direction": e.impact_direction or e.direction,
                "event_status": e.event_status,
                "importance_score": e.importance_score,
            }
            for e in events[:30]
        ],
        "rules": [
            "假设不是事实；不得因为写在备注池就判定 CONFIRMED",
            "review_status 仅可为 CONFIRMED|WEAKENED|INVALIDATED|UNCHANGED|NEEDS_REVIEW",
            "无证据 → UNCHANGED",
            "event_ids 必须来自本周 events 列表",
            "负面地缘事件可支持「分层切割」类风险假设（CONFIRMED），而非一律 WEAKENED",
        ],
    }
    user = (
        "比较本周事件与研究假设，返回 JSON："
        '{"reviews":[{"thesis_id":str,"review_status":str,"reason":str,"event_ids":[str]}]}。\n'
        f"{json.dumps(payload, ensure_ascii=False)}"
    )
    client = DeepSeekClient(settings)
    parsed = client.generate_json(
        system_prompt="你是研究假设复核助手。假设可被证伪；无证据则 UNCHANGED。",
        user_prompt=user,
    ).parsed
    out: dict[str, dict[str, Any]] = {}
    for row in parsed.get("reviews") or []:
        if not isinstance(row, dict) or not row.get("thesis_id"):
            continue
        out[str(row["thesis_id"])] = row
    return out
