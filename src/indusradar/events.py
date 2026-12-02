"""LLM event extraction from stored news — numbers/facts only from provided docs."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.db.models import EventRow, RawDocumentRow
from indusradar.llm.deepseek import DeepSeekClient
from indusradar.quality import gate_event
from indusradar.schemas import Evidence, EvidenceLevel, Event
from indusradar.settings import REPO_ROOT, Settings, get_settings

PROMPT_VERSION = "event_extract_v1"
SYSTEM = (
    "你是产业研究资料整理助手。只能依据输入来源提取信息，不得使用未提供的外部知识补全事实。"
    "严格区分事实/传闻/推断。只返回 JSON 对象。"
)


def extract_events_for_date(
    session: Session,
    trade_date: date,
    *,
    settings: Settings | None = None,
    lookback_days: int = 3,
    max_docs: int = 20,
) -> list[Event]:
    settings = settings or get_settings()
    start = trade_date - timedelta(days=lookback_days)
    docs = session.scalars(
        select(RawDocumentRow)
        .where(
            RawDocumentRow.is_mock.is_(False),
            RawDocumentRow.fetched_at >= datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc),
        )
        .order_by(RawDocumentRow.fetched_at.desc())
        .limit(max_docs)
    ).all()
    if not docs:
        return []

    payload = [
        {
            "doc_id": d.id,
            "title": d.title,
            "summary": d.summary,
            "url": d.url,
            "publisher": d.publisher,
            "published_at": d.published_at.isoformat() if d.published_at else None,
            "source_id": d.source_id,
            "source_tier": d.source_tier,
            "source_category": d.source_category,
        }
        for d in docs
    ]

    prompt_path = REPO_ROOT / "prompts" / "event_extraction.md"
    extra = prompt_path.read_text(encoding="utf-8") if prompt_path.exists() else ""
    user = (
        f"{extra}\n\n## 文档 JSON\n"
        f"{json.dumps(payload, ensure_ascii=False)}\n\n"
        "请返回 JSON：{\"events\":[...]}。"
        "每个事件字段：event_id,title,summary,event_date,topics,entities,"
        "direction,impact_horizon,evidence_level(A-E),evidence([{evidence_id,level,source_id,url,excerpt}]),"
        "open_questions。"
        "不得编造未出现的数字、订单、客户。无依据则 evidence_level=E 且 open_questions 说明。"
    )

    client = DeepSeekClient(settings)
    result = client.generate_json(system_prompt=SYSTEM, user_prompt=user)
    raw_events = result.parsed.get("events") or []
    if not isinstance(raw_events, list):
        raise ValueError("LLM events payload must be a list")

    events: list[Event] = []
    now = datetime.now(timezone.utc)
    for i, item in enumerate(raw_events):
        if not isinstance(item, dict):
            continue
        ev = _coerce_event(item, i, docs)
        flags = gate_event(ev)
        events.append(ev)
        _upsert_event(session, ev, flags, result.model_version, now)
    session.flush()
    return events


def _coerce_event(item: dict[str, Any], idx: int, docs: list[RawDocumentRow]) -> Event:
    evidence_raw = item.get("evidence") or []
    evidence: list[Evidence] = []
    url_to_doc = {d.url: d for d in docs}
    if isinstance(evidence_raw, list):
        for j, e in enumerate(evidence_raw):
            if not isinstance(e, dict):
                continue
            url = e.get("url")
            src = e.get("source_id")
            if url and url in url_to_doc and not src:
                src = url_to_doc[url].source_id
            level = str(e.get("level") or "D")
            if level not in "ABCDE":
                level = "D"
            evidence.append(
                Evidence(
                    evidence_id=str(e.get("evidence_id") or f"E-{idx:03d}-{j:02d}"),
                    level=EvidenceLevel(level),
                    source_id=str(src or "unknown"),
                    url=url,
                    excerpt=e.get("excerpt"),
                )
            )
    # If model forgot evidence, attach first doc as D-level pointer when title overlaps weakly
    if not evidence and docs:
        d0 = docs[min(idx, len(docs) - 1)]
        evidence.append(
            Evidence(
                evidence_id=f"E-{idx:03d}-auto",
                level=EvidenceLevel(d0.source_tier if d0.source_tier in "ABCDE" else "C"),
                source_id=d0.source_id,
                url=d0.url,
                excerpt=(d0.summary or d0.title)[:240],
            )
        )

    level = str(item.get("evidence_level") or "D")
    if level not in "ABCDE":
        level = "D"
    direction = str(item.get("direction") or "uncertain").lower()
    if direction not in {"positive", "negative", "neutral", "mixed", "uncertain"}:
        direction = "uncertain"
    horizon = str(item.get("impact_horizon") or "unknown").lower()
    if horizon not in {"immediate", "short_term", "medium_term", "long_term", "unknown"}:
        horizon = "unknown"
    return Event(
        event_id=str(item.get("event_id") or f"EVT-{idx:04d}"),
        title=str(item.get("title") or "未命名事件"),
        summary=str(item.get("summary") or ""),
        # Keep null when materials do not confirm an event occurrence date.
        # Never substitute published_at here.
        event_date=_parse_optional_datetime(item.get("event_date")),
        topics=_as_str_list(item.get("topics")),
        entities=_as_str_list(item.get("entities")),
        direction=direction,
        impact_horizon=horizon,
        evidence_level=EvidenceLevel(level),
        evidence=evidence,
        open_questions=_as_str_list(item.get("open_questions")),
    )


def _parse_optional_datetime(raw: Any) -> datetime | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    if isinstance(raw, date) and not isinstance(raw, datetime):
        return datetime(raw.year, raw.month, raw.day, tzinfo=timezone.utc)
    text = str(raw).strip()
    if not text or text.lower() in {"null", "none", "n/a", "未知"}:
        return None
    try:
        if len(text) == 10 and text[4] == "-" and text[7] == "-":
            d = date.fromisoformat(text)
            return datetime(d.year, d.month, d.day, tzinfo=timezone.utc)
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _as_str_list(raw: Any) -> list[str]:
    if not raw:
        return []
    if not isinstance(raw, list):
        return [str(raw)]
    out: list[str] = []
    for item in raw:
        if isinstance(item, dict):
            name = item.get("name") or item.get("entity") or item.get("id")
            out.append(str(name or item))
        else:
            out.append(str(item))
    return out


def _upsert_event(
    session: Session,
    ev: Event,
    flags: list[str],
    model_name: str,
    created_at: datetime,
) -> None:
    existing = session.scalar(select(EventRow).where(EventRow.event_id == ev.event_id))
    payload = {
        "title": ev.title,
        "summary": ev.summary,
        "event_date": ev.event_date,
        "topics_json": json.dumps(ev.topics, ensure_ascii=False),
        "entities_json": json.dumps(ev.entities, ensure_ascii=False),
        "direction": ev.direction,
        "impact_horizon": ev.impact_horizon,
        "evidence_level": ev.evidence_level.value,
        "evidence_json": json.dumps([e.model_dump(mode="json") for e in ev.evidence], ensure_ascii=False),
        "open_questions_json": json.dumps(ev.open_questions, ensure_ascii=False),
        "model_name": model_name,
        "prompt_version": PROMPT_VERSION,
        "quality_flags_json": json.dumps(flags, ensure_ascii=False),
    }
    if existing:
        for k, v in payload.items():
            setattr(existing, k, v)
    else:
        session.add(EventRow(event_id=ev.event_id, created_at=created_at, **payload))
