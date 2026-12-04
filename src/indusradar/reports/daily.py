"""Build daily report aligned to Zhao Leo Word template outline slots."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.calendar_util import market_as_of_map
from indusradar.config_loader import load_watchlist
from indusradar.db.models import (
    DailyMetricRow,
    MacroObservationRow,
    MarketObservationRow,
    RawDocumentRow,
    ReportRunRow,
    SourceHealthRow,
)
from indusradar.llm.deepseek import DeepSeekClient
from indusradar.quality import allow_as_fact
from indusradar.reports.event_window import classify_period_new, events_in_window
from indusradar.schemas import DailyReport, Evidence, EvidenceLevel, Event
from indusradar.settings import REPO_ROOT, Settings, get_settings

PROMPT_VERSION = "daily_outline_v3"
MISSING = "暂无可靠公开数据"
NO_NEW = "本期未发现新增可靠公开信息"

# Word-template chapter order (日报部分)
OUTLINE_ORDER = [
    "1_当日核心结论",
    "2_市场核心数据",
    "3_产业当日真实数据",
    "4_一级组合标的当日跟踪",
    "5_地缘风险当日观察",
    "6_明日重点催化与观察清单",
    "7_数据质量与来源",
    "固定备注池",
]


def build_daily_report(
    session: Session,
    trade_date: date,
    *,
    settings: Settings | None = None,
    use_llm: bool = True,
) -> DailyReport:
    settings = settings or get_settings()
    outline, missing, evidence_index, events = build_outline(session, trade_date, settings)

    soft: dict[str, Any] = {}
    model_name = None
    if use_llm and settings.llm_configured:
        try:
            soft = _llm_soft_fields(outline, events, settings)
            model_name = settings.llm_model
        except Exception as exc:  # noqa: BLE001
            missing.append(f"LLM soft fields failed: {exc}"[:200])
            soft = _soft_fallback(outline)
    else:
        soft = _soft_fallback(outline)
        if use_llm and not settings.llm_configured:
            missing.append("LLM key missing — soft fields heuristic")

    # Merge soft into outline without overwriting numeric slots
    core = outline["1_当日核心结论"]
    if isinstance(soft.get("core"), dict):
        for k, v in soft["core"].items():
            if k in core and (core[k] in (None, "", MISSING) or k in {
                "盘面情绪", "核心驱动", "当日最大超预期点", "当日最大利空点"
            }):
                if k == "盘面情绪" or core.get(k) in (None, "", MISSING):
                    core[k] = v
    if soft.get("catalysts"):
        outline["6_明日重点催化与观察清单"] = soft["catalysts"]
    if soft.get("geo_notes"):
        outline["5_地缘风险当日观察"]["说明"] = soft["geo_notes"]
    if soft.get("primary_signals"):
        outline["4_一级组合标的当日跟踪"].update(soft["primary_signals"])

    summary = soft.get("summary") or _default_summary(outline, trade_date)
    sections = {k: outline[k] for k in OUTLINE_ORDER if k in outline}
    as_of = market_as_of_map(session, trade_date)

    report = DailyReport(
        report_id=f"daily-{trade_date.isoformat()}",
        trade_date=trade_date,
        status="draft",
        title=f"indusRadar 日报 {trade_date.isoformat()}",
        summary=summary if isinstance(summary, str) else str(summary),
        market_as_of=as_of,
        sections=sections,
        missing_fields=missing,
        evidence_index=evidence_index,
        generated_at=datetime.now(timezone.utc),
        model_name=model_name,
        prompt_version=PROMPT_VERSION,
    )
    session.add(
        ReportRunRow(
            report_type="daily",
            report_key=report.report_id,
            status=report.status,
            summary=report.summary,
            created_at=report.generated_at,
            error_summary="; ".join(missing) if missing else None,
        )
    )
    session.flush()
    return report


def build_outline(
    session: Session,
    trade_date: date,
    settings: Settings,
) -> tuple[dict[str, Any], list[str], list[Evidence], list[Event]]:
    missing: list[str] = []
    watchlist = load_watchlist(settings.watchlist_path)

    def obs(symbol: str, market: str | None = None) -> MarketObservationRow | None:
        q = select(MarketObservationRow).where(
            MarketObservationRow.symbol == symbol,
            MarketObservationRow.trade_date == trade_date,
            MarketObservationRow.is_mock.is_(False),
            MarketObservationRow.close.is_not(None),
        )
        if market:
            q = q.where(MarketObservationRow.market == market)
        # prefer non-proxy providers when duplicates
        rows = session.scalars(q.order_by(MarketObservationRow.fetched_at.desc())).all()
        if not rows:
            return None
        pref = [
            "baostock",
            "akshare",
            "yfinance",
            "yahoo_chart",
            "eastmoney_kline",
            "basket_equal_weight",
        ]
        rows_sorted = sorted(
            rows,
            key=lambda r: pref.index(r.provider) if r.provider in pref else 99,
        )
        return rows_sorted[0]

    def fmt_pct(row: MarketObservationRow | None) -> str:
        if not row or row.pct_change is None:
            return MISSING
        return (
            f"{row.pct_change:+.2f}% | close={row.close} | "
            f"{row.provider} | {row.trade_date.isoformat()} | {row.timezone}"
        )

    def fmt_px(row: MarketObservationRow | None) -> str:
        if not row or row.close is None:
            return MISSING
        ccy = getattr(row, "currency", None) or ""
        return (
            f"close={row.close} {ccy} | 1d={_pct(row.pct_change)} | "
            f"{row.provider} | {row.trade_date.isoformat()}"
        )

    def macro_rows(series_id: str) -> list[MacroObservationRow]:
        return list(
            session.scalars(
                select(MacroObservationRow)
                .where(
                    MacroObservationRow.series_id == series_id,
                    MacroObservationRow.observation_date <= trade_date,
                )
                .order_by(MacroObservationRow.observation_date.desc())
            ).all()
        )

    def macro(series_id: str) -> MacroObservationRow | None:
        rows = macro_rows(series_id)
        if not rows:
            return None
        # Prefer FRED official when available on/near trade_date (yields often lag 1d).
        fred = [r for r in rows if r.provider == "fred_csv"]
        if fred and (trade_date - fred[0].observation_date).days <= 3:
            return fred[0]
        best = rows[0]
        same_day = [r for r in rows if r.observation_date == best.observation_date]
        for r in same_day:
            if r.provider == "fred_csv":
                return r
        return best

    def fmt_macro(series_id: str, label: str) -> str:
        primary = macro(series_id)
        if not primary:
            return MISSING
        note = f" | note={primary.notes}" if primary.notes else ""
        line = (
            f"{label}={primary.value} {primary.unit} | asof={primary.observation_date.isoformat()} | "
            f"{primary.provider}{note}"
        )
        # If primary is proxy, also surface recent FRED when present.
        if primary.provider != "fred_csv":
            fred = next((r for r in macro_rows(series_id) if r.provider == "fred_csv"), None)
            if fred:
                line += (
                    f"； FRED最近={fred.value} asof={fred.observation_date.isoformat()}"
                )
        return line

    nasdaq = obs("nasdaq_composite", "US")
    nvda = obs("NVDA", "US")
    sox = obs("sox", "US")
    smh = obs("us_semi_etf_smh", "US")
    cn_semi = obs("cn_semiconductor", "CN")
    cn_chip = obs("cn_chip_etf", "CN")
    optical = obs("cn_optical_module", "CN")

    dgs2 = macro("DGS2")
    dgs10 = macro("DGS10")
    dollar = macro("DTWEXBGS")

    for label, row in [
        ("纳指", nasdaq),
        ("英伟达", nvda),
        ("SOX", sox),
        ("SMH", smh),
        ("CN半导体ETF", cn_semi),
        ("光模块篮子", optical),
        ("美债2Y", dgs2),
        ("美债10Y", dgs10),
        ("美元代理", dollar),
    ]:
        if row is None:
            missing.append(label)

    # AI compute board sentiment heuristic from US equity metrics
    us_syms = ["NVDA", "AMD", "AVGO", "MSFT", "AMZN", "GOOGL", "META"]
    pcts: list[float] = []
    for sym in us_syms:
        m = session.scalar(
            select(DailyMetricRow).where(
                DailyMetricRow.symbol == sym,
                DailyMetricRow.trade_date == trade_date,
            )
        )
        row = obs(sym, "US")
        val = m.pct_change_1d if m and m.pct_change_1d is not None else (
            row.pct_change if row else None
        )
        if val is not None:
            pcts.append(float(val))
    if pcts:
        med = sorted(pcts)[len(pcts) // 2]
        if med > 1:
            sentiment = f"强（启发式：美股算力相关样本中位1d={med:+.2f}%）"
        elif med < -1:
            sentiment = f"弱（启发式：美股算力相关样本中位1d={med:+.2f}%）"
        else:
            sentiment = f"中（启发式：美股算力相关样本中位1d={med:+.2f}%）"
        ai_board = sentiment
    else:
        ai_board = MISSING
        missing.append("AI算力板块情绪")

    # AI算力指数 proxy: equal-weight 1d of NVDA/AMD/AVGO if all present
    ai_proxy_rows = [obs(s, "US") for s in ("NVDA", "AMD", "AVGO")]
    ai_pcts = [float(r.pct_change) for r in ai_proxy_rows if r is not None and r.pct_change is not None]
    ai_closes = [r.close for r in ai_proxy_rows if r is not None and r.close is not None]
    if len(ai_pcts) == 3:
        ai_idx = (
            f"自建等权代理(NVDA/AMD/AVGO) 1d={sum(ai_pcts)/3:+.2f}% "
            f"| closes={ai_closes} | 非官方指数"
        )
    else:
        ai_idx = MISSING
        missing.append("AI算力指数")

    # Event window: trade_date ± lookback using event_date (else created_at). Not "last N rows".
    window_start = trade_date - timedelta(days=3)
    events = events_in_window(session, window_start, trade_date, limit=40)
    period_new, ongoing = classify_period_new(events, trade_date)
    evidence_index: list[Evidence] = []
    for e in events:
        evidence_index.extend(e.evidence)

    # Primary pool: entities news_only — surface matching event titles if any
    entity_names = [e.name for e in watchlist.entities if e.enabled]
    primary_hits: list[str] = []
    for name in entity_names:
        hits = [ev for ev in events if name in (ev.title + ev.summary + "".join(ev.entities))]
        if hits:
            primary_hits.append(
                f"{name}: " + "; ".join(f"[{h.evidence_level.value}] {h.title}" for h in hits[:2])
            )
        else:
            primary_hits.append(f"{name}: {MISSING}（tracking_mode=news_only）")

    investor_notes = [
        n.get("text") or n.get("id")
        for n in (watchlist.investor_notes or [])
    ]

    outline: dict[str, Any] = {
        "1_当日核心结论": {
            "盘面情绪": MISSING,  # filled by LLM/heuristic soft
            "核心驱动": MISSING,
            "当日最大超预期点": MISSING,
            "当日最大利空点": MISSING,
            "交易日": trade_date.isoformat(),
        },
        "2_市场核心数据": {
            "美股算力端": {
                "纳指涨跌幅": fmt_pct(nasdaq),
                "英伟达涨跌幅": fmt_pct(nvda),
                "英伟达价格": fmt_px(nvda),
                "AI算力板块情绪": ai_board,
                "美债2Y": fmt_macro("DGS2", "2Y"),
                "美债10Y": fmt_macro("DGS10", "10Y"),
                "美元指数": fmt_macro("DTWEXBGS", "USD"),
            },
            "A股赛道指数": {
                "半导体指数": (
                    f"ETF代理512480 {fmt_pct(cn_semi)}"
                    if cn_semi
                    else MISSING
                ),
                "半导体补充_SOX": fmt_pct(sox),
                "半导体补充_SMH": fmt_pct(smh),
                "芯片ETF_159995": fmt_pct(cn_chip) if cn_chip else MISSING,
                "光模块指数": (
                    f"自定义等权篮子 {fmt_pct(optical)} | 非官方指数"
                    if optical
                    else MISSING
                ),
                "AI算力指数": ai_idx,
                "北向净流入/流出": _fmt_hsgt_north(session, trade_date, missing),
            },
        },
        "3_产业当日真实数据": _industry_from_events(events),
        "4_一级组合标的当日跟踪": {
            "观察池": entity_names,
            "今日新增正面信号": MISSING,
            "今日新增负面信号": MISSING,
            "估值/订单/客户/产能最新变化": MISSING,
            "当日配置判断": "仅待人工审核观察，不自动给出买卖指令",
            "分标的线索": primary_hits,
            "本期新增事件": [
                f"[{e.evidence_level.value}] {e.title} ({e.event_id})" for e in period_new[:12]
            ]
            or [NO_NEW],
            "持续跟踪（窗口内非当日）": [
                f"[{e.evidence_level.value}] {e.title} ({e.event_id})" for e in ongoing[:8]
            ]
            or [NO_NEW],
        },
        "5_地缘风险当日观察": {
            "海外切割风险": MISSING + "（无0–10模型，不做伪精确打分）",
            "美联储流动性风险": MISSING + "（无0–10模型，不做伪精确打分）",
            "海外砍单风险": MISSING + "（无0–10模型，不做伪精确打分）",
            "国内对冲政策力度": MISSING + "（无0–10模型，不做伪精确打分）",
            "说明": "",
        },
        "6_明日重点催化与观察清单": [MISSING],
        "7_数据质量与来源": {
            "missing_fields": missing,
            "events_in_window": len(events),
            "period_new_events": len(period_new),
            "market_as_of": market_as_of_map(session, trade_date),
            "price_basis": "CN share_unadj; US yfinance auto_adjust=False (unadjusted)",
            "macro_providers": list({
                *([dgs2.provider] if dgs2 else []),
                *([dgs10.provider] if dgs10 else []),
                *([dollar.provider] if dollar else []),
            }),
            "source_health": _source_health_lines(session),
            "note": (
                "数字仅来自采集/确定性计算；"
                f"无公开可靠源→{MISSING}；窗口内无新增披露→{NO_NEW}。"
            ),
        },
        "固定备注池": {
            "source": "user_supplied_framework",
            "disclaimer": "研究框架备注（用户提供，未独立验证）",
            "notes": investor_notes,
        },
    }

    # Seed core sentiment heuristically from ai_board
    if ai_board != MISSING:
        if "强" in ai_board:
            outline["1_当日核心结论"]["盘面情绪"] = "偏多（启发式，待审核）"
        elif "弱" in ai_board:
            outline["1_当日核心结论"]["盘面情绪"] = "偏空（启发式，待审核）"
        else:
            outline["1_当日核心结论"]["盘面情绪"] = "中性（启发式，待审核）"

    if not session.scalar(select(RawDocumentRow).where(RawDocumentRow.is_mock.is_(False)).limit(1)):
        missing.append("news documents")

    return outline, missing, evidence_index, events


def _pct(v: float | None) -> str:
    if v is None:
        return "n/a"
    return f"{v:+.2f}%"


def _macro_on(
    session: Session, series_id: str, trade_date: date, *, providers: tuple[str, ...] | None = None
) -> MacroObservationRow | None:
    q = (
        select(MacroObservationRow)
        .where(
            MacroObservationRow.series_id == series_id,
            MacroObservationRow.observation_date == trade_date,
        )
        .order_by(MacroObservationRow.fetched_at.desc())
    )
    rows = list(session.scalars(q).all())
    if providers:
        for pref in providers:
            for row in rows:
                if row.provider == pref:
                    return row
    return rows[0] if rows else None


def _yi_from_wan(value: float) -> str:
    """Format 万元 → 亿元 with sign."""
    yi = value / 10_000.0
    return f"{yi:+.2f}亿" if yi != 0 else "0.00亿"


def _fmt_hsgt_north(session: Session, trade_date: date, missing: list[str]) -> str:
    """Surface East Money northbound close figures; never invent net inflow."""
    net = _macro_on(
        session, "HSGT_NORTH_NET", trade_date, providers=("eastmoney_hsgt",)
    )
    north_deal = _macro_on(
        session, "HSGT_NORTH_DEAL_AMT", trade_date, providers=("eastmoney_hsgt",)
    )
    sh_deal = _macro_on(
        session, "HSGT_SH_DEAL_AMT", trade_date, providers=("eastmoney_hsgt",)
    )
    sz_deal = _macro_on(
        session, "HSGT_SZ_DEAL_AMT", trade_date, providers=("eastmoney_hsgt",)
    )
    if not any((net, north_deal, sh_deal, sz_deal)):
        missing.append("北向净流入/流出")
        return MISSING

    parts: list[str] = []
    if net is not None:
        parts.append(f"净买入={_yi_from_wan(float(net.value))}({net.unit})")
    else:
        parts.append("净买入=停披(交易所约2024-08起不再披露日频净流入，非估算)")

    if north_deal is not None:
        parts.append(f"北向成交额={_yi_from_wan(float(north_deal.value)).lstrip('+')}")
    if sh_deal is not None:
        parts.append(f"沪股通成交={_yi_from_wan(float(sh_deal.value)).lstrip('+')}")
    if sz_deal is not None:
        parts.append(f"深股通成交={_yi_from_wan(float(sz_deal.value)).lstrip('+')}")

    provider = (net or north_deal or sh_deal or sz_deal).provider  # type: ignore[union-attr]
    parts.append(f"{provider} asof={trade_date.isoformat()}")
    return " | ".join(parts)


def _source_health_lines(session: Session) -> list[str]:
    rows = session.scalars(select(SourceHealthRow).order_by(SourceHealthRow.source_id)).all()
    if not rows:
        return ["暂无采集健康记录（先运行 indusradar collect）"]
    lines = []
    for r in rows:
        status = "ok" if r.ok else "FAIL"
        err = f" | {r.error}" if r.error else ""
        lines.append(
            f"{r.source_id}: {status} n={r.item_count} http={r.http_status} "
            f"checked={r.checked_at.isoformat()}{err}"
        )
    return lines


def _industry_from_events(events: list[Event]) -> dict[str, Any]:
    """Fill template industry slots from structured events; never invent hard numbers."""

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
        return "；".join(hits) if hits else MISSING

    return {
        "光模块": {
            "800G最新报价变动": MISSING,
            "1.6T订单传闻/实锤": pick({"optical"}, ("1.6t", "800g", "光模块", "光芯片", "cpo")),
            "海外大厂资本开支传闻": pick(
                {"ai_compute"}, ("资本开支", "capex", "资本支出", "云厂商开支")
            ),
            "砍单/延期传闻（有/无）": pick(
                {"optical", "ai_compute"}, ("砍单", "延期交付", "取消订单", "order cut")
            ),
        },
        "HBM/存储": {
            "HBM3E现货价格波动": MISSING,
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
            "国产设备招标落地金额": MISSING,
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


def _default_summary(outline: dict[str, Any], trade_date: date) -> str:
    mkt = outline["2_市场核心数据"]["美股算力端"]
    return (
        f"{trade_date.isoformat()} 草稿：纳指 {mkt['纳指涨跌幅']}；"
        f"NVDA {mkt['英伟达涨跌幅']}；情绪 {mkt['AI算力板块情绪']}。"
    )


def _soft_fallback(outline: dict[str, Any]) -> dict[str, Any]:
    return {
        "summary": _default_summary(outline, date.fromisoformat(outline["1_当日核心结论"]["交易日"])),
        "core": {
            "核心驱动": "流动性/地缘/订单/政策/财报 — 待人工根据证据选择；无充分证据不判定。",
            "当日最大超预期点": MISSING,
            "当日最大利空点": MISSING,
        },
        "catalysts": [
            "核对已披露日程与监管文件（无公开日程则本项为暂无可靠公开数据）",
            "观察美股算力相关标的是否延续当日涨跌方向（价格观察，非投资建议）",
            "补齐产业硬核字段的公开来源（若仍无则保持暂无可靠公开数据）",
        ],
        "geo_notes": "无统一量化模型；下列仅为待核实线索，不输出0–10伪精确分数。",
        "primary_signals": {},
    }


def _llm_soft_fields(
    outline: dict[str, Any],
    events: list[Event],
    settings: Settings,
) -> dict[str, Any]:
    payload = {
        "outline_numeric": outline["2_市场核心数据"],
        "events": [
            {
                "event_id": e.event_id,
                "title": e.title,
                "summary": e.summary,
                "evidence_level": e.evidence_level.value,
                "is_fact_eligible": allow_as_fact(e),
            }
            for e in events[:20]
        ],
        "rules": [
            "不得编造或改写任何价格/涨跌幅/宏观数值",
            "产业硬核无证据则写暂无可靠公开数据",
            "不做买卖指令；配置判断仅待审核观察",
            "地缘不输出0-10分数",
        ],
    }
    user = (
        "根据 verified JSON，只返回软性字段 JSON："
        '{"summary":str,"core":{"盘面情绪":str,"核心驱动":str,"当日最大超预期点":str,"当日最大利空点":str},'
        '"catalysts":[str,str,str],"geo_notes":str,'
        '"primary_signals":{"今日新增正面信号":str,"今日新增负面信号":str}}。\n'
        f"{json.dumps(payload, ensure_ascii=False)}"
    )
    client = DeepSeekClient(settings)
    return client.generate_json(
        system_prompt="你是 indusRadar 日报编辑。数字已给定，只写可审核的定性文字。",
        user_prompt=user,
    ).parsed


def _row_to_event(r: EventRow) -> Event:
    evidence = [Evidence.model_validate(e) for e in json.loads(r.evidence_json or "[]")]
    return Event(
        event_id=r.event_id,
        title=r.title,
        summary=r.summary,
        event_date=r.event_date,
        topics=json.loads(r.topics_json or "[]"),
        entities=json.loads(r.entities_json or "[]"),
        direction=r.direction,
        impact_horizon=r.impact_horizon,
        evidence_level=EvidenceLevel(r.evidence_level),
        evidence=evidence,
        open_questions=json.loads(r.open_questions_json or "[]"),
    )
