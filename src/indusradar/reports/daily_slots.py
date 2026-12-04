"""Phase 5 daily outline helpers — industry / portfolio / risk / catalysts.

Hard numeric industry fields stay NOT_AVAILABLE unless a structured source exists.
Event-backed slots cite evidence; never invent prices, amounts, or 0–10 risk scores.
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
    day = as_of or date.today()
    cut_hits = pick_event_rows(
        rows,
        keywords=("砍单", "延期", "cut order", "delay", "取消订单"),
        event_types={"CUT_ORDER", "DELAY"},
    )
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
            "800G最新报价变动": hard_field_slot(session, FIELD_OPTICAL_800G, as_of=day),
            "1.6T订单传闻/实锤": format_event_hits(
                session,
                pick_event_rows(
                    rows,
                    topics={"OPTICAL_MODULE", "OPTICAL_CHIP", "optical"},
                    keywords=("1.6t", "800g", "光模块", "光芯片", "cpo", "订单"),
                    event_types={"ORDER", "CONTRACT", "BID_WINNING", "CUSTOMER_VALIDATION"},
                ),
            ),
            "海外大厂资本开支传闻": format_event_hits(
                session,
                pick_event_rows(
                    rows,
                    topics={"AI_CAPEX", "ai_compute"},
                    keywords=("资本开支", "capex", "资本支出", "云厂商"),
                    event_types={"CAPEX", "MANAGEMENT_GUIDANCE", "FINANCIAL_RESULT"},
                ),
            ),
            "砍单/延期传闻（有/无）": (
                format_event_hits(session, cut_hits)
                if cut_hits
                else "无窗口内公开砍单/延期事件（不等于确认无风险）"
            ),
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
    entity_names: list[str],
    period_new: list[Event],
    ongoing: list[Event],
) -> dict[str, Any]:
    """§4 primary portfolio tracking with evidence refs where events exist."""
    per_entity: list[dict[str, Any]] = []
    positive: list[str] = []
    negative: list[str] = []
    changes: list[str] = []

    for name in entity_names:
        matched = [
            r
            for r in rows
            if name in (r.title or "")
            or name in (r.summary or "")
            or name in (r.entities_json or "")
        ]
        if not matched:
            per_entity.append(
                {
                    "entity": name,
                    "status": "NOT_AVAILABLE",
                    "display": f"{name}: {MISSING_SOFT}（tracking_mode=news_only）",
                    "evidence_refs": [],
                }
            )
            continue
        top = matched[0]
        refs = evidence_refs_for(session, top.event_id)
        direction = (top.impact_direction or top.direction or "").upper()
        line = event_line(top)
        per_entity.append(
            {
                "entity": name,
                "status": "ok",
                "display": f"{name}: {line}",
                "evidence_refs": refs,
                "event_id": top.event_id,
                "evidence_grade": top.evidence_grade,
            }
        )
        if any(x in direction for x in ("POSITIVE", "positive")):
            positive.append(f"{name}: {line}")
        elif any(x in direction for x in ("NEGATIVE", "negative")):
            negative.append(f"{name}: {line}")
        if top.event_type in {
            "ORDER",
            "CUSTOMER_VALIDATION",
            "CAPACITY_EXPANSION",
            "PRICE_CHANGE",
            "CONTRACT",
            "BID_WINNING",
        }:
            changes.append(f"{name}: {line}")

    return {
        "观察池": entity_names,
        "今日新增正面信号": positive or [NO_EVIDENCE_JUDGMENT],
        "今日新增负面信号": negative or [NO_EVIDENCE_JUDGMENT],
        "估值/订单/客户/产能最新变化": changes or [NOT_AVAILABLE_ZH],
        "当日配置判断": "仅待人工审核观察，不自动给出买卖指令",
        "分标的线索": per_entity,
        "本期新增事件": [
            f"[{e.evidence_level.value}] {e.title} ({e.event_id})" for e in period_new[:12]
        ]
        or [NO_NEW],
        "持续跟踪（窗口内非当日）": [
            f"[{e.evidence_level.value}] {e.title} ({e.event_id})" for e in ongoing[:8]
        ]
        or [NO_NEW],
    }


def risk_section(session: Session, rows: list[EventRow]) -> dict[str, Any]:
    """§5 geo/macro risk — evidence-linked notes; no invented 0–10 scores."""
    cut = pick_event_rows(
        rows,
        topics={"EXPORT_CONTROL", "GEOPOLITICS"},
        keywords=("出口管制", "实体清单", "切割", "制裁", "export"),
        event_types={"EXPORT_RESTRICTION", "REGULATION"},
        limit=5,
    )
    fed = pick_event_rows(
        rows,
        topics={"MONETARY", "MACRO"},
        keywords=("美联储", "fed", "降息", "加息", "流动性", "fomc"),
        limit=5,
    )
    order_cut = pick_event_rows(
        rows,
        keywords=("砍单", "cut order", "需求下滑", "订单取消"),
        event_types={"CUT_ORDER", "DELAY"},
        limit=5,
    )
    policy = pick_event_rows(
        rows,
        topics={"MACRO"},
        keywords=("产业政策", "补贴", "国产替代", "专项债", "对冲"),
        event_types={"REGULATION"},
        limit=5,
    )

    def slot(label: str, hits: list[EventRow]) -> dict[str, Any]:
        if not hits:
            return {
                "score": None,
                "score_status": "NOT_AVAILABLE",
                "display": f"{MISSING_SOFT}（无0–10模型，不做伪精确打分）",
                "evidence_refs": [],
                "events": [],
            }
        refs: list[str] = []
        events_out: list[str] = []
        for h in hits:
            events_out.append(event_line(h))
            refs.extend(evidence_refs_for(session, h.event_id, limit=2))
        return {
            "score": None,
            "score_status": "NOT_SCORED",
            "display": "；".join(events_out),
            "evidence_refs": refs[:8],
            "events": [h.event_id for h in hits],
            "note": f"{label}：有事件线索但未启用量化评分公式",
        }

    return {
        "海外切割风险": slot("海外切割", cut),
        "美联储流动性风险": slot("美联储流动性", fed),
        "海外砍单风险": slot("海外砍单", order_cut),
        "国内对冲政策力度": slot("国内政策", policy),
        "说明": (
            "风险分项不输出伪精确 0–10；有事件则附 evidence_refs。"
            "评分公式未配置时 score=null / NOT_AVAILABLE。"
        ),
    }


def catalysts_from_events(rows: list[EventRow], *, limit: int = 5) -> list[str]:
    """§6 catalyst list from high-importance / high-evidence events."""
    ranked = sorted(
        rows,
        key=lambda r: (
            r.importance_score is not None,
            r.importance_score or -1.0,
            (r.evidence_grade or "E5"),
        ),
        reverse=True,
    )
    out: list[str] = []
    for r in ranked:
        grade = (r.evidence_grade or "").upper()
        imp = r.importance_score
        if grade in {"E1", "E2", "E3"} or (imp is not None and imp >= 6.0) or r.gpt_upgraded:
            out.append(f"跟踪 {event_line(r)}")
        if len(out) >= limit:
            break
    if not out:
        return [
            "核对已披露日程与监管文件（无公开日程则本项为 NOT_AVAILABLE）",
            "观察美股算力相关标的是否延续当日涨跌方向（价格观察，非投资建议）",
            "补齐产业硬核字段的公开来源（若仍无则保持 NOT_AVAILABLE）",
        ]
    while len(out) < 3:
        out.append("继续核验窗口内高证据事件的后续披露（无新增则保持观察）")
    return out[:limit]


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
