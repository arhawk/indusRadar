"""Research Thesis Registry (architecture master §9).

Fixed remark-pool notes are hypotheses — never treated as proven facts.
Weekly review statuses: CONFIRMED / WEAKENED / INVALIDATED / UNCHANGED / NEEDS_REVIEW.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.config_loader import load_watchlist
from indusradar.db.models import EventRow, ResearchThesisRow, ThesisReviewRow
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
    """Update theses against week events. Soft-fails without LLM (heuristic path)."""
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
        if th.thesis_id in llm_map:
            review_status = str(llm_map[th.thesis_id].get("review_status") or "UNCHANGED")
            reason = str(llm_map[th.thesis_id].get("reason") or "")
            event_ids = list(llm_map[th.thesis_id].get("event_ids") or [])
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

        th.last_review_status = review_status
        th.supporting_events_json = json.dumps(supporting, ensure_ascii=False)
        th.opposing_events_json = json.dumps(opposing, ensure_ascii=False)
        th.updated_at = now
        if review_status == "NEEDS_REVIEW":
            th.status = "UNDER_REVIEW"
        elif review_status == "INVALIDATED":
            th.status = "REJECTED"
        elif review_status == "CONFIRMED" and th.status == "ACTIVE":
            # Keep ACTIVE until human promotes; last_review_status carries CONFIRMED.
            pass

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
        results.append(
            {
                "thesis_id": th.thesis_id,
                "title": th.title,
                "lifecycle": th.status,
                "review_status": review_status,
                "reason": reason,
                "event_ids": event_ids,
                "disclaimer": "研究假设 — 不得当作已证实事实",
            }
        )
    session.flush()
    return results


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
            opposing.append(ev.event_id)
        elif any(x in direction for x in ("POSITIVE", "STRONG_POSITIVE")):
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
