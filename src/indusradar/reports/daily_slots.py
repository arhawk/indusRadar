"""Phase 5 daily outline helpers — industry / portfolio / risk / catalysts.

Hard numeric industry fields stay NOT_AVAILABLE unless a structured source exists.
Event-backed slots cite evidence; never invent prices or amounts.
Gap E: §5 risk scores come from Python rules (risk_scores) — never soft-LLM invented.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.db.models import EventEvidenceRow, EventRow, GptAnalysisRow
from indusradar.industry_hard import (
    FIELD_HBM3E,
    FIELD_OPTICAL_800G,
    FIELD_TENDER_AMOUNT,
    FIELD_UTILIZATION,
    hard_field_slot,
    tender_amount_slot,
)
from indusradar.quality import allow_as_fact
from indusradar.reports.status import (
    MISSING_SOFT,
    NO_EVIDENCE_JUDGMENT,
    NO_NEW,
    NOT_AVAILABLE_ZH,
)
from indusradar.schemas import Event


def hard_unavailable(field: str) -> dict[str, str]:
    """Structured hard-field slot — never invent a number."""
    return {
        "value": None,
        "status": "NOT_AVAILABLE",
        "display": NOT_AVAILABLE_ZH,
        "field": field,
        "note": "无结构化公开报价/披露入库，禁止用模型编造",
    }


def event_line(row: EventRow) -> str:
    grade = row.evidence_grade or row.evidence_level or "?"
    status = row.event_status or "UNKNOWN"
    imp = row.importance_score
    imp_s = f" I={imp:.1f}" if imp is not None else ""
    return f"[{grade}/{status}{imp_s}] {row.title} ({row.event_id})"


def evidence_refs_for(session: Session, event_id: str, *, limit: int = 4) -> list[str]:
    links = list(
        session.scalars(
            select(EventEvidenceRow)
            .where(EventEvidenceRow.event_id == event_id)
            .order_by(EventEvidenceRow.id)
            .limit(limit)
        ).all()
    )
    out: list[str] = []
    for lnk in links:
        grade = lnk.evidence_grade or "?"
        excerpt = (lnk.evidence_excerpt or "")[:80]
        out.append(f"{lnk.document_id[:12]}… role={lnk.evidence_role} grade={grade} {excerpt}")
    return out


def pick_event_rows(
    rows: list[EventRow],
    *,
    topics: set[str] | None = None,
    keywords: tuple[str, ...] = (),
    event_types: set[str] | None = None,
    require_keyword: bool = False,
    limit: int = 3,
) -> list[EventRow]:
    hits: list[EventRow] = []
    for r in rows:
        blob = f"{r.title} {r.summary} {r.primary_topic or ''} {r.event_type or ''}".lower()
        topic_hit = False
        if topics:
            try:
                topic_list = json.loads(r.topics_json or "[]")
            except json.JSONDecodeError:
                topic_list = []
            pt = (r.primary_topic or "").upper()
            topic_hit = bool(topics.intersection({str(t).upper() for t in topic_list})) or (
                pt in {t.upper() for t in topics}
            ) or any(t.lower() in blob for t in topics)
        kw_hit = any(k.lower() in blob for k in keywords) if keywords else False
        type_hit = False
        if event_types and r.event_type:
            type_hit = r.event_type.upper() in {t.upper() for t in event_types}
        if require_keyword and keywords and not kw_hit:
            continue
        if topics and not (topic_hit or kw_hit or type_hit):
            continue
        if event_types and not type_hit and not kw_hit:
            continue
        if not topics and not keywords and not event_types:
            hits.append(r)
        elif topic_hit or kw_hit or type_hit:
            hits.append(r)
        if len(hits) >= limit:
            break
    return hits


def format_event_hits(session: Session, rows: list[EventRow]) -> str:
    if not rows:
        return NOT_AVAILABLE_ZH
    parts: list[str] = []
    for r in rows:
        refs = evidence_refs_for(session, r.event_id, limit=2)
        ref_s = f" | evidence: {'; '.join(refs)}" if refs else ""
        parts.append(event_line(r) + ref_s)
    return "；".join(parts)


def industry_section(
    session: Session,
    rows: list[EventRow],
    *,
    as_of: date | None = None,
) -> dict[str, Any]:
    """§3 industry slots — hard numbers from industry_hard; else NOT_AVAILABLE."""
    from indusradar.optical_metrics.capex_calc import capex_slot
    from indusradar.optical_metrics.cut_order_windows import cut_order_window_slot
    from indusradar.optical_metrics.orders_1p6t import orders_1p6t_slot

    day = as_of or date.today()
    cut_hits = pick_event_rows(
        rows,
        keywords=("砍单", "延期", "cut order", "delay", "取消订单"),
        event_types={"CUT_ORDER", "DELAY"},
    )
    quote_slot = hard_field_slot(session, FIELD_OPTICAL_800G, as_of=day)
    orders_slot = orders_1p6t_slot(session, as_of=day)
    # CapEx structured slot + event narrative for guidance chatter.
    capex_struct = capex_slot(session, as_of=day.isoformat())
    capex_events = format_event_hits(
        session,
        pick_event_rows(
            rows,
            topics={"AI_CAPEX", "ai_compute"},
            keywords=("资本开支", "capex", "资本支出", "云厂商"),
            event_types={"CAPEX", "MANAGEMENT_GUIDANCE", "FINANCIAL_RESULT"},
        ),
    )
    # Formal / pending / anomaly + guidance/lease buckets (evidence round-5).
    anomaly = capex_struct.get("anomaly_review") or []
    pending = capex_struct.get("pending_verification") or []
    formal_items = capex_struct.get("cash_actuals") or capex_struct.get("items") or []
    guidance_hist = capex_struct.get("guidance_history") or []
    lease_aux = capex_struct.get("lease_and_aux") or []
    capex_display: Any = {
        **capex_struct,
        "events": capex_events,
        "zones": {
            "formal": formal_items,
            "cash_actuals": formal_items,
            "guidance_history": guidance_hist,
            "lease_and_aux": lease_aux,
            "pending": pending,
            "anomaly": anomaly,
        },
        # Keep a one-line display for legacy consumers; render prefers zones.
        "display": (
            f"现金{len(formal_items)}/指引{len(guidance_hist)}/租赁辅{len(lease_aux)}"
            f"/待核验{len(pending)}/异常{len(anomaly)}"
            + (f" | 事件线索: {capex_events}" if isinstance(capex_events, str) and capex_events else "")
        ),
    }
    cut_slot = cut_order_window_slot(session, as_of=day)
    # Narrative event hits may enrich display but must not override PARTIAL/ERROR/NOT_FOUND.
    if cut_hits and cut_slot.get("status") in {"NOT_FOUND", "available"}:
        cut_slot = {
            **cut_slot,
            "event_hits": format_event_hits(session, cut_hits),
        }

    tender = tender_amount_slot(
        session,
        start=day - timedelta(days=7),
        end=day,
        field_id=FIELD_TENDER_AMOUNT,
    )
    util_slot = hard_field_slot(session, FIELD_UTILIZATION, as_of=day)
    # Utilization hard % stays NOT_AVAILABLE; keep event clues as separate narrative.
    util_events = format_event_hits(
        session,
        pick_event_rows(
            rows,
            topics={"HBM", "ADVANCED_PACKAGING", "hbm_packaging"},
            keywords=("封测", "稼动率", "cowos", "hbm", "先进封装"),
        ),
    )
    return {
        "光模块": {
            "800G最新报价变动": quote_slot,
            "1.6T订单传闻/实锤": orders_slot,
            "海外大厂资本开支传闻": capex_display,
            "砍单/延期传闻（有/无）": cut_slot,
        },
        "HBM/存储": {
            "HBM3E现货价格波动": hard_field_slot(session, FIELD_HBM3E, as_of=day),
            "封测稼动率": util_slot,
            "封测稼动率传闻": util_events,
            "国内新产能进度": format_event_hits(
                session,
                pick_event_rows(
                    rows,
                    topics={"HBM", "MEMORY", "CAPACITY_EXPANSION"},
                    keywords=("hbm产能", "扩产", "新产能", "量产"),
                    event_types={"CAPACITY_EXPANSION", "CAPACITY_RAMP", "MASS_PRODUCTION"},
                ),
            ),
        },
        "半导体设备/材料": {
            "出口管制最新动态": format_event_hits(
                session,
                pick_event_rows(
                    rows,
                    topics={"EXPORT_CONTROL", "GEOPOLITICS", "equipment"},
                    keywords=("出口管制", "实体清单", "bis", "export control", "制裁"),
                    event_types={"EXPORT_RESTRICTION", "REGULATION"},
                ),
            ),
            "国产设备招标落地金额": tender,
            "新凯来/同类设备行业消息": format_event_hits(
                session,
                pick_event_rows(
                    rows,
                    topics={"SEMICONDUCTOR_EQUIPMENT", "equipment"},
                    keywords=("新凯来", "半导体设备", "刻蚀", "薄膜沉积", "招标"),
                    event_types={"TENDER", "BID_WINNING", "PRODUCT_RELEASE"},
                ),
            ),
        },
        "AI SSD/推理算力": {
            "寅谱/瞬元最新参数对标动态": format_event_hits(
                session,
                pick_event_rows(
                    rows,
                    topics={"AI_SSD", "INFERENCE_COMPUTE", "ai_storage"},
                    keywords=("寅谱", "瞬元", "ai ssd", "推理算力"),
                ),
            ),
            "主控（英韧/忆芯/群联）最新迭代": format_event_hits(
                session,
                pick_event_rows(
                    rows,
                    topics={"AI_SSD", "ai_storage"},
                    keywords=("英韧", "忆芯", "群联", "主控"),
                    event_types={"PRODUCT_RELEASE", "TECHNOLOGY_ITERATION"},
                ),
            ),
        },
        "_hard_fields_policy": (
            "报价/金额/稼动率等硬核数字仅来自结构化采集；缺失一律 NOT_AVAILABLE，"
            "不得用 Jev/GPT 填数。招标落地金额来自 CCGP 中标/成交公告解析汇总。"
        ),
    }


def portfolio_section(
    session: Session,
    rows: list[EventRow],
    *,
    period_new: list[Event],
    ongoing: list[Event],
    entity_names: list[str] | None = None,
    entities: list[Any] | None = None,
) -> dict[str, Any]:
    """§4 primary portfolio tracking (Gap D) — config pool, traceable signals."""
    from indusradar.config_loader import EntityConfig
    from indusradar.portfolio import build_portfolio_section

    entity_objs: list[EntityConfig]
    if entities:
        entity_objs = list(entities)
    else:
        entity_objs = [
            EntityConfig(name=n, tracking_mode="news_only", enabled=True)
            for n in (entity_names or [])
        ]
    return build_portfolio_section(
        session,
        rows,
        entities=entity_objs,
        period_new=period_new,
        ongoing=ongoing,
    )


def risk_section(
    session: Session,
    rows: list[EventRow],
    *,
    as_of: date | None = None,
    settings: Any | None = None,
    use_llm: bool = True,
    entities: list[Any] | None = None,
) -> dict[str, Any]:
    """§5 geo/macro risk — Gap E Python rules + Jev class + GPT explain."""
    from indusradar.risk_scores import build_daily_risk_section

    day = as_of or date.today()
    return build_daily_risk_section(
        session,
        rows,
        as_of=day,
        settings=settings,
        use_llm=use_llm,
        entities=entities,
    )


_FUTURE_DATE_RE = __import__("re").compile(
    r"(20\d{2})[年\-/](\d{1,2})[月\-/](\d{1,2})",
)
_DATED_TYPES = frozenset(
    {"FINANCIAL_RESULT", "EARNINGS", "REGULATION", "POLICY", "PRODUCT_RELEASE"}
)
_DATED_KW = ("财报", "业绩会", "业绩说明会", "发布会", "听证", "生效日", "earnings", "fomc")
_WINDOW_KW = (
    "送样",
    "认证",
    "客户验证",
    "量产",
    "出货",
    "招标",
    "中标",
    "sampling",
    "qualification",
    "mass production",
)
_RISK_CAT_KW = ("出口管制", "实体清单", "砍单", "延期", "指引下调", "cut order", "export")


def _parse_future_date(text: str, *, as_of: date) -> date | None:
    m = _FUTURE_DATE_RE.search(text or "")
    if not m:
        return None
    try:
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None
    if d < as_of:
        return None
    return d


def build_catalyst_section(
    session: Session,
    rows: list[EventRow],
    *,
    as_of: date,
    entity_names: list[str] | None = None,
    limit: int = 8,
) -> dict[str, Any]:
    """§6 future catalysts + monitoring metrics — not a dump of past headlines."""
    from indusradar.research_coverage import load_research_coverage

    cov = load_research_coverage()
    names = [n.lower() for n in (entity_names or [])]
    catalysts: list[dict[str, Any]] = []

    for r in rows:
        blob = f"{r.title or ''} {r.summary or ''}"
        low = blob.lower()
        et = (r.event_type or "").upper()
        refs = [
            ln.document_id
            for ln in session.scalars(
                select(EventEvidenceRow)
                .where(EventEvidenceRow.event_id == r.event_id)
                .limit(4)
            ).all()
        ]
        fut = _parse_future_date(blob, as_of=as_of)
        related = [n for n in (entity_names or []) if n and n.lower() in low]

        # DATED: schedule-like with explicit future date
        if fut is not None and (
            et in _DATED_TYPES or any(k.lower() in low for k in _DATED_KW)
        ):
            catalysts.append(
                {
                    "catalyst_id": f"dated:{r.event_id}",
                    "catalyst_name": (r.title or "")[:120],
                    "catalyst_type": "DATED",
                    "expected_date": fut.isoformat(),
                    "expected_window": None,
                    "date_confidence": "HIGH",
                    "related_entities": related,
                    "verification_metric": "official_calendar_or_filing",
                    "positive_scenario": "按期披露且内容强化原有判断",
                    "negative_scenario": "延期/内容弱于预期或证伪原假设",
                    "evidence_ids": refs or [r.event_id],
                    "last_updated_at": (r.last_updated_at or r.created_at or "").isoformat()
                    if (r.last_updated_at or r.created_at)
                    else None,
                }
            )
            continue

        # WINDOW: commercialization stages without a firm date — not "tomorrow news"
        if any(k.lower() in low for k in _WINDOW_KW) and (
            (r.evidence_grade or "").upper() in {"E1", "E2", "E3", "A", "B", "C"}
            or (r.importance_score or 0) >= 6
        ):
            # Skip pure past-tense completed headlines without forward language
            if any(x in low for x in ("已完成", "已出货", "已中标", "昨日", "上周")) and fut is None:
                continue
            catalysts.append(
                {
                    "catalyst_id": f"window:{r.event_id}",
                    "catalyst_name": (r.title or "")[:120],
                    "catalyst_type": "WINDOW",
                    "expected_date": None,
                    "expected_window": "近期待验证窗口（日期未确认）",
                    "date_confidence": "LOW",
                    "related_entities": related,
                    "verification_metric": "stage_progress_disclosure",
                    "positive_scenario": "验证/量产/出货进展超预期",
                    "negative_scenario": "进度推迟或验证失败",
                    "evidence_ids": refs or [r.event_id],
                    "last_updated_at": (r.last_updated_at or r.created_at).isoformat()
                    if (r.last_updated_at or r.created_at)
                    else None,
                }
            )
            continue

        # RISK_OBSERVE: export / cut / guidance — watch items with evidence
        if any(k.lower() in low for k in _RISK_CAT_KW) and refs:
            catalysts.append(
                {
                    "catalyst_id": f"risk:{r.event_id}",
                    "catalyst_name": (r.title or "")[:120],
                    "catalyst_type": "RISK_OBSERVE",
                    "expected_date": fut.isoformat() if fut else None,
                    "expected_window": None if fut else "持续监测",
                    "date_confidence": "MEDIUM" if fut else "LOW",
                    "related_entities": related,
                    "verification_metric": "official_update_or_multi_source",
                    "positive_scenario": "风险缓和或范围收窄",
                    "negative_scenario": "风险升级或订单/交付受冲击",
                    "evidence_ids": refs,
                    "last_updated_at": (r.last_updated_at or r.created_at).isoformat()
                    if (r.last_updated_at or r.created_at)
                    else None,
                }
            )

    # Prefer dated, then risk, then window; entity relevance; never invent probability
    def _rank(c: dict[str, Any]) -> tuple:
        type_rank = {"DATED": 3, "RISK_OBSERVE": 2, "WINDOW": 1, "DATA_OBSERVE": 0}.get(
            c["catalyst_type"], 0
        )
        ent_hit = 1 if c.get("related_entities") else 0
        conf = {"HIGH": 2, "MEDIUM": 1, "LOW": 0}.get(c.get("date_confidence") or "", 0)
        return (type_rank, ent_hit, conf, 1 if c.get("expected_date") else 0)

    catalysts = sorted(catalysts, key=_rank, reverse=True)[:limit]

    monitoring = [
        {
            "id": m.id,
            "name": m.name,
            "verification_metric": m.verification_metric,
            "note": "关键观察指标（非已确认催化）",
        }
        for m in cov.monitoring_metrics
    ]

    display_note = None
    if not catalysts:
        display_note = (
            "本期暂无已确认的重大未来催化，继续监测以下关键指标。"
        )

    return {
        "标题说明": "未来催化事件与关键观察指标",
        "catalysts": catalysts,
        "monitoring_metrics": monitoring,
        "display_note": display_note,
        "display": (
            display_note
            or "；".join(
                f"[{c['catalyst_type']}] {c['catalyst_name']}"
                + (f" @{c['expected_date']}" if c.get("expected_date") else "")
                for c in catalysts[:5]
            )
        ),
        "_policy": (
            "禁止把已发生新闻默认写成明日催化；expected_date 未知则为 null；"
            "不生成伪精确概率。"
        ),
    }


def catalysts_from_events(rows: list[EventRow], *, limit: int = 5) -> list[str]:
    """Backward-compatible string list — prefer build_catalyst_section in daily outline."""
    # Lightweight: do not invent tomorrow catalysts from past headlines.
    return [
        "核对已披露日程与监管文件（无公开日程则本项为 NOT_AVAILABLE）",
        "监测 800G/1.6T/CapEx/砍单等关键指标（见 monitoring_metrics）",
        "出口管制与客户指引变化的官方更新（无则保持观察）",
    ][:limit]


def _importance_rank(row: EventRow) -> tuple:
    grade = (row.evidence_grade or row.evidence_level or "E5").upper()
    grade_rank = {"E1": 5, "E2": 4, "E3": 3, "E4": 2, "E5": 1, "A": 5, "B": 4, "C": 3}.get(
        grade, 0
    )
    return (
        1 if row.gpt_upgraded else 0,
        row.importance_score if row.importance_score is not None else -1.0,
        grade_rank,
    )


def _latest_ok_gpt(session: Session, event_id: str) -> GptAnalysisRow | None:
    return session.scalar(
        select(GptAnalysisRow)
        .where(
            GptAnalysisRow.event_id == event_id,
            GptAnalysisRow.status == "ok",
        )
        .order_by(GptAnalysisRow.created_at.desc())
        .limit(1)
    )


def _format_evidence_binding(
    session: Session,
    event_id: str,
    payload: dict[str, Any],
) -> list[str]:
    """Prefer model evidence_refs; fall back to EventEvidence links."""
    refs: list[str] = []
    raw_refs = payload.get("evidence_refs") or []
    if isinstance(raw_refs, list):
        for ref in raw_refs[:4]:
            if not isinstance(ref, dict):
                continue
            doc_id = str(ref.get("document_id") or "")[:12]
            excerpt = str(ref.get("excerpt") or "")[:60]
            role = ref.get("role") or "?"
            if doc_id:
                refs.append(f"{doc_id}… role={role} {excerpt}".strip())
    if not refs:
        refs = evidence_refs_for(session, event_id, limit=3)
    return refs


def _gap_line(gap: Any, *, event_id: str, refs: list[str]) -> str | None:
    if not isinstance(gap, dict):
        return None
    assessment = gap.get("gap_assessment")
    eids = gap.get("evidence_ids") or []
    if gap.get("status") == "NOT_AVAILABLE" or not assessment or not eids:
        return None
    ref_s = f" | evidence: {'; '.join(refs)}" if refs else ""
    return f"{assessment}（{event_id}{ref_s}）"


def _risk_line(risks: Any, *, event_id: str, refs: list[str]) -> str | None:
    if not isinstance(risks, list) or not risks:
        return None
    first = risks[0]
    if not isinstance(first, dict):
        return None
    mechanism = first.get("mechanism")
    eids = first.get("evidence_ids") or []
    if not mechanism or not eids:
        return None
    ref_s = f" | evidence: {'; '.join(refs)}" if refs else ""
    rtype = first.get("risk_type") or "risk"
    return f"[{rtype}] {mechanism}（{event_id}{ref_s}）"


def _chain_lines(chain: Any, *, event_id: str, limit: int = 3) -> list[str]:
    if not isinstance(chain, list):
        return []
    out: list[str] = []
    for item in chain:
        if not isinstance(item, dict):
            continue
        eids = item.get("evidence_ids") or []
        mechanism = item.get("mechanism")
        if not eids or not mechanism:
            continue
        segment = item.get("segment") or "?"
        direction = item.get("direction") or "?"
        eid_s = ",".join(str(x)[:12] for x in eids[:3])
        out.append(
            f"{segment}/{direction}: {mechanism}（{event_id} | evidence_ids={eid_s}）"
        )
        if len(out) >= limit:
            break
    return out


def high_ei_candidates(rows: list[EventRow]) -> list[EventRow]:
    """Events that pass the GPT gate (high E/I or CONFLICTED)."""
    from indusradar.gpt.deep_analysis import should_run_deep_analysis

    out: list[EventRow] = []
    for r in rows:
        upgrade, _ = should_run_deep_analysis(
            evidence_grade=r.evidence_grade or r.evidence_level,
            importance_score=r.importance_score,
            event_status=r.event_status,
        )
        if upgrade:
            out.append(r)
    return sorted(out, key=_importance_rank, reverse=True)


def ensure_gpt_depth_for_events(
    session: Session,
    rows: list[EventRow],
    *,
    settings: Any | None = None,
    limit: int = 5,
) -> dict[str, int]:
    """Run selective GPT deep analysis for gated window events missing an ok record.

    Soft-fails without keys / evidence; never invents numbers.
    """
    from indusradar.gpt.deep_analysis import run_deep_analysis
    from indusradar.settings import Settings, get_settings

    settings = settings or get_settings()
    assert isinstance(settings, Settings)
    tallies = {"ok": 0, "skipped": 0, "not_configured": 0, "error": 0}
    candidates = high_ei_candidates(rows)[:limit]
    for row in candidates:
        existing = _latest_ok_gpt(session, row.event_id)
        if existing is not None:
            continue
        outcome = run_deep_analysis(session, row, settings=settings)
        if outcome.status in tallies:
            tallies[outcome.status] += 1
        else:
            tallies["error"] += 1
    return tallies


def core_from_gpt(
    session: Session,
    rows: list[EventRow],
) -> dict[str, Any]:
    """Pull GPT deep-analysis into §1 conclusions with evidence bindings.

    No evidence-backed GPT payload → honest NO_EVIDENCE_JUDGMENT / NOT_AVAILABLE.
    Never invents expectation-gap or risk text.
    """
    candidates = high_ei_candidates(rows)
    depth_entries: list[dict[str, Any]] = []
    driver_parts: list[str] = []
    surprise_parts: list[str] = []
    risk_parts: list[str] = []

    # Prefer upgraded high-E/I events; also allow any gpt_upgraded in window.
    pool = candidates or [r for r in rows if r.gpt_upgraded]
    pool = sorted(pool, key=_importance_rank, reverse=True)

    for row in pool[:5]:
        analysis_row = _latest_ok_gpt(session, row.event_id)
        if not analysis_row:
            refs = evidence_refs_for(session, row.event_id, limit=2)
            depth_entries.append(
                {
                    "event_id": row.event_id,
                    "title": row.title,
                    "status": "NOT_AVAILABLE",
                    "display": (
                        f"{event_line(row)} — GPT深度分析不可用"
                        f"（无成功记录或证据不足；{NOT_AVAILABLE_ZH}）"
                    ),
                    "evidence_refs": refs,
                    "chain_impact": [],
                    "expectation_gap": NO_EVIDENCE_JUDGMENT,
                }
            )
            continue
        try:
            payload = json.loads(analysis_row.analysis_json or "{}")
        except json.JSONDecodeError:
            continue
        if not isinstance(payload, dict):
            continue

        refs = _format_evidence_binding(session, row.event_id, payload)
        if not refs:
            depth_entries.append(
                {
                    "event_id": row.event_id,
                    "title": row.title,
                    "status": "NOT_AVAILABLE",
                    "display": f"{event_line(row)} — 无证据引用，跳过深度结论",
                    "evidence_refs": [],
                    "chain_impact": [],
                    "expectation_gap": NO_EVIDENCE_JUDGMENT,
                }
            )
            continue

        summary = payload.get("summary")
        ref_s = f" | evidence: {'; '.join(refs)}"
        if summary:
            driver_parts.append(
                f"{summary}（GPT deep_research / {row.event_id}{ref_s}）"
            )

        gap_line = _gap_line(payload.get("expectation_gap"), event_id=row.event_id, refs=refs)
        if gap_line:
            surprise_parts.append(gap_line)

        risk_line = _risk_line(payload.get("risk_explain"), event_id=row.event_id, refs=refs)
        if risk_line:
            risk_parts.append(risk_line)

        chain = _chain_lines(payload.get("chain_impact"), event_id=row.event_id)
        depth_entries.append(
            {
                "event_id": row.event_id,
                "title": row.title,
                "status": "ok",
                "display": (
                    f"{summary}（{row.event_id}{ref_s}）"
                    if summary
                    else f"{event_line(row)}{ref_s}"
                ),
                "evidence_refs": refs,
                "chain_impact": chain,
                "expectation_gap": gap_line or NO_EVIDENCE_JUDGMENT,
                "risk_explain": risk_line,
                "model_name": analysis_row.model_name,
                "prompt_version": analysis_row.prompt_version,
            }
        )

    out: dict[str, Any] = {"GPT深度分析": depth_entries}
    if driver_parts:
        out["核心驱动"] = "；".join(driver_parts[:3])
    if surprise_parts:
        out["当日最大超预期点"] = "；".join(surprise_parts[:2])
    elif candidates:
        out["当日最大超预期点"] = NO_EVIDENCE_JUDGMENT
    if risk_parts:
        out["当日最大利空点"] = "；".join(risk_parts[:2])
    elif candidates and not risk_parts:
        # High E/I present but no evidence-bound risk text → do not invent
        out.setdefault("当日最大利空点", NO_EVIDENCE_JUDGMENT)

    if not depth_entries and not candidates:
        out["GPT深度分析"] = [
            {
                "event_id": None,
                "status": "NOT_AVAILABLE",
                "display": f"窗口内无高 E/I 事件触发 GPT 深度分析（{NOT_AVAILABLE_ZH}）",
                "evidence_refs": [],
            }
        ]
    return out


def legacy_industry_from_events(events: list[Event]) -> dict[str, Any]:
    """Fallback when no EventRow phase-4 fields (schema Event only)."""

    def pick(
        topic_ids: set[str],
        keywords: tuple[str, ...],
        *,
        require_keyword: bool = True,
        limit: int = 3,
    ) -> str:
        hits: list[str] = []
        for e in events:
            blob = (e.title + " " + e.summary).lower()
            topic_hit = bool(topic_ids.intersection(set(e.topics)))
            kw_hit = any(k.lower() in blob for k in keywords)
            if require_keyword and not kw_hit:
                continue
            if not topic_hit and not kw_hit:
                continue
            flag = "可作事实候选" if allow_as_fact(e) else "传闻/待核实"
            hits.append(f"[{e.evidence_level.value}/{flag}] {e.title} ({e.event_id})")
            if len(hits) >= limit:
                break
        return "；".join(hits) if hits else NOT_AVAILABLE_ZH

    return {
        "光模块": {
            "800G最新报价变动": hard_unavailable("optical_800g_quote"),
            "1.6T订单传闻/实锤": pick({"optical"}, ("1.6t", "800g", "光模块", "光芯片", "cpo")),
            "海外大厂资本开支传闻": pick(
                {"ai_compute"}, ("资本开支", "capex", "资本支出", "云厂商开支")
            ),
            "砍单/延期传闻（有/无）": pick(
                {"optical", "ai_compute"}, ("砍单", "延期交付", "取消订单", "order cut")
            ),
        },
        "HBM/存储": {
            "HBM3E现货价格波动": hard_unavailable("hbm3e_spot_price"),
            "封测稼动率传闻": pick(
                {"hbm_packaging"}, ("封测", "稼动率", "cowos", "hbm", "先进封装")
            ),
            "国内新产能进度": pick(
                {"hbm_packaging"}, ("hbm产能", "扩产", "新产能", "量产进度")
            ),
        },
        "半导体设备/材料": {
            "出口管制最新动态": pick(
                {"equipment"},
                ("出口管制", "实体清单", "bis", "export control", "制裁半导体"),
            ),
            "国产设备招标落地金额": hard_unavailable("domestic_equipment_tender_amount"),
            "新凯来/同类设备行业消息": pick(
                {"equipment"}, ("新凯来", "半导体设备", "刻蚀设备", "薄膜沉积")
            ),
        },
        "AI SSD/推理算力": {
            "寅谱/瞬元最新参数对标动态": pick(
                {"ai_storage"}, ("寅谱", "瞬元", "ai ssd", "推理算力")
            ),
            "主控（英韧/忆芯/群联）最新迭代": pick(
                {"ai_storage"}, ("英韧", "忆芯", "群联", "主控芯片")
            ),
        },
    }


def build_research_quality_section(
    session: Session,
    *,
    as_of: date,
    event_rows: list[EventRow],
    industry: dict[str, Any],
    missing: list[str],
    market_as_of: dict[str, Any],
    price_basis: str,
    macro_providers: list[str],
    source_health_lines: list[str],
    gpt_depth_tally: dict[str, int],
    entities_enabled: int,
    entities_expected: int,
) -> dict[str, Any]:
    """§7 research coverage, evidence distribution, conclusion limitations."""
    from indusradar.db.models import DocumentLinkRow, RawDocumentRow, SourceHealthRow
    from indusradar.research_coverage import load_research_coverage

    cov = load_research_coverage()
    expected_slots = list(cov.industry_hard_slots)
    # Count available industry hard slots from §3 optical payloads
    optical = (industry or {}).get("光模块") or {}

    def _slot_dict(seg: dict[str, Any] | None, key: str) -> dict[str, Any]:
        raw = (seg or {}).get(key)
        return raw if isinstance(raw, dict) else {}

    hbm = (industry or {}).get("HBM/存储") or {}
    equip = (industry or {}).get("半导体设备/材料") or {}
    q800 = _slot_dict(optical, "800G最新报价变动")
    o16 = _slot_dict(optical, "1.6T订单传闻/实锤")
    cap = _slot_dict(optical, "海外大厂资本开支传闻")
    cut = _slot_dict(optical, "砍单/延期传闻（有/无）")
    slot_status = {
        "optical_800g_quote": q800.get("status"),
        "orders_1p6t": o16.get("evidence_status") or o16.get("status"),
        "capex": cap.get("evidence_status") or cap.get("data_status") or cap.get("status"),
        "cut_order": cut.get("evidence_status") or cut.get("status"),
        "hbm3e_spot_price": _slot_dict(hbm, "HBM3E现货价格波动").get("status"),
        "domestic_equipment_tender_amount": _slot_dict(equip, "国产设备招标落地金额").get(
            "status"
        ),
        "packaging_utilization": _slot_dict(hbm, "封测稼动率").get("status")
        or _slot_dict(hbm, "封测稼动率传闻").get("status"),
    }
    ok_statuses = {"available", "AVAILABLE", "ok", "SCORED", "PARTIAL"}
    valid_n = sum(
        1
        for s in expected_slots
        if str(slot_status.get(s.id) or "").upper()
        in {x.upper() for x in ok_statuses}
        or str(slot_status.get(s.id) or "") in ok_statuses
    )
    uncovered = [
        s.label
        for s in expected_slots
        if str(slot_status.get(s.id) or "").upper()
        not in {"AVAILABLE", "OK", "SCORED", "PARTIAL"}
        and str(slot_status.get(s.id) or "") not in ok_statuses
    ]

    # Evidence distribution with reprint awareness
    grade_counts = {"E1": 0, "E2": 0, "E3": 0, "E4": 0, "E5": 0, "CONFLICTED": 0}
    independent_n = 0
    reprint_n = 0
    evidenced_events = 0
    for r in event_rows:
        grade = (r.evidence_grade or r.evidence_level or "E5").upper()
        if grade in {"A"}:
            grade = "E1"
        elif grade in {"B"}:
            grade = "E2"
        elif grade in {"C"}:
            grade = "E3"
        elif grade in {"D"}:
            grade = "E4"
        if grade not in grade_counts:
            grade = "E5"
        if (r.event_status or "").upper() in {"CONFLICTED", "CONTRADICTED"}:
            grade_counts["CONFLICTED"] += 1
        else:
            grade_counts[grade] = grade_counts.get(grade, 0) + 1
        links = list(
            session.scalars(
                select(EventEvidenceRow).where(EventEvidenceRow.event_id == r.event_id).limit(8)
            ).all()
        )
        if not links:
            continue
        evidenced_events += 1
        doc_ids = [ln.document_id for ln in links if ln.document_id]
        docs = []
        if doc_ids:
            docs = list(
                session.scalars(
                    select(RawDocumentRow).where(RawDocumentRow.content_hash.in_(doc_ids))
                ).all()
            )
        reprint_hashes = {d.content_hash for d in docs if d.reprint_of_hash}
        if doc_ids:
            dlinks = list(
                session.scalars(
                    select(DocumentLinkRow).where(
                        DocumentLinkRow.from_content_hash.in_(doc_ids),
                        DocumentLinkRow.relation.in_(["reprint_of", "same_body"]),
                    )
                ).all()
            )
            reprint_hashes |= {ln.from_content_hash for ln in dlinks}
        indep = 0
        for ln in links:
            if ln.document_id in reprint_hashes:
                reprint_n += 1
            elif (ln.source_relationship or "").lower() in {"reprint", "same_body"}:
                reprint_n += 1
            else:
                indep += 1
                independent_n += 1
        del indep

    health_rows = list(session.scalars(select(SourceHealthRow)).all())
    expected_prefixes = list(cov.expected_source_prefixes)
    succeeded: list[str] = []
    failed: list[str] = []
    by_id = {r.source_id: r for r in health_rows}
    for exp in expected_prefixes:
        matches = [r for sid, r in by_id.items() if sid == exp or sid.startswith(exp + ":")]
        if not matches:
            failed.append(exp)
            continue
        parent = by_id.get(exp)
        if parent is not None:
            (succeeded if parent.ok else failed).append(exp)
        elif any(m.ok for m in matches):
            succeeded.append(exp)
        else:
            failed.append(exp)
    expected_n = len(expected_prefixes) or 1
    success_rate = len(succeeded) / expected_n
    docs = list(
        session.scalars(select(RawDocumentRow).where(RawDocumentRow.is_mock.is_(False)).limit(5000)).all()
    )
    doc_n = len(docs)
    dedup_n = len({d.content_hash for d in docs if d.content_hash})

    limitations: list[str] = []
    if q800.get("change_status") == "UNDETERMINED" or q800.get("status") == "NOT_AVAILABLE":
        limitations.append("缺乏连续可比的 800G 公开报价（或不满足可比交易条件）")
    if not (cap.get("cash_actuals") or cap.get("items")):
        limitations.append("CapEx 缺少已验证现金数据进入正式结论区")
    if not o16.get("has_structured_evidence"):
        limitations.append("1.6T 缺少结构化订单/客户验证证据")
    if cut.get("evidence_status") == "NOT_FOUND":
        limitations.append(
            "砍单监测未发现公开事件，但不能确认产业不存在砍单风险"
        )
    if any("行情" in m or "market" in m.lower() or "history" in m.lower() for m in missing):
        limitations.append("行情数据历史覆盖不足，暂不支持稳定预期差判断")
    if failed and not succeeded:
        limitations.append("预定数据源采集失败，研究结论覆盖受限")
    if not limitations:
        limitations.append("本期关键槽位可用；仍须区分事实/传闻/推断")

    return {
        "标题说明": "研究数据质量、证据完整性与结论限制",
        "research_coverage": {
            "entities_covered": entities_enabled,
            "entities_expected": entities_expected,
            "industry_slots_valid": valid_n,
            "industry_slots_expected": len(expected_slots),
            "evidenced_events": evidenced_events,
            "uncovered_areas": uncovered,
            "note": "分母来自 config/research_coverage.yaml / watchlist；成功率≠证据完整度",
        },
        "evidence_distribution": {
            **grade_counts,
            "independent_evidence_links": independent_n,
            "reprint_evidence_links": reprint_n,
            "note": "转载不计入独立证据数量",
        },
        "source_health_summary": {
            "sources_expected": len(expected_prefixes),
            "sources_succeeded": len(succeeded),
            "sources_failed": len(failed),
            "success_rate": round(success_rate, 3),
            "documents_collected": doc_n,
            "documents_after_dedup": dedup_n,
            "as_of": as_of.isoformat(),
            "lines": source_health_lines[:40],
            "note": "来源成功率仅为采集健康指标，不等于信息完整度",
        },
        "conclusion_limitations": limitations,
        "missing_fields": list(missing),
        "events_in_window": len(event_rows),
        "market_as_of": market_as_of,
        "price_basis": price_basis,
        "macro_providers": macro_providers,
        "gpt_depth_tally": gpt_depth_tally,
        "display": (
            f"覆盖 实体{entities_enabled}/{entities_expected} "
            f"产业槽{valid_n}/{len(expected_slots)}；"
            f"独立证据链{independent_n}；局限{len(limitations)}条"
        ),
        "note": (
            "研究覆盖 ≠ 采集成功；证据完整性看独立源与等级分布；"
            "缺失/未披露/未检索到/采集失败分列；不把缺失数据写成已确认结论。"
        ),
    }
