"""Structured daily market-core payload for cards/charts — binds to persisted fields."""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.config_loader import load_watchlist
from indusradar.db.models import DailyMetricRow, MacroObservationRow, MarketObservationRow
from indusradar.market_core import (
    DATA_STATUS_AVAILABLE,
    DATA_STATUS_PARTIAL,
    DATA_STATUS_UNAVAILABLE,
    NORTH_AVAILABLE,
    NORTH_MISSING,
    NORTH_NOT_DISCLOSED,
    NORTH_SUSPENDED,
    get_ai_sentiment,
    northbound_snapshot,
)
from indusradar.market_quality import PROVIDER_PREF
from indusradar.settings import Settings, get_settings

DATA_SHORT = "数据不足"
OPTICAL_BASKET_ID = "cn_optical_module"
AI_INDEX_ID = "us_ai_compute"
SEMI_CROSS_SPECS = [
    ("A股半导体代理(512480)", "cn_semiconductor", "CN"),
    ("芯片ETF(159995)", "cn_chip_etf", "CN"),
    ("SOX", "sox", "US"),
    ("SMH", "us_semi_etf_smh", "US"),
]


def build_market_core_viz(
    session: Session,
    trade_date: date,
    *,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Build numeric + display payload for the six daily market-core regions."""
    settings = settings or get_settings()
    watchlist = load_watchlist(settings.watchlist_path)
    equity_names = {e.symbol: e.name for e in watchlist.enabled_equities()}
    sent_cfg = watchlist.market_core.ai_sentiment
    ai_cfg = watchlist.market_core.ai_index

    nasdaq = _equity_from_metric(session, "nasdaq_composite", "US", trade_date)
    nvda = _equity_from_metric(session, "NVDA", "US", trade_date)
    sentiment = _sentiment_region(session, trade_date, sent_cfg.id, sent_cfg.label)
    macro = _macro_block(session, trade_date)
    semi = _semi_cross(session, trade_date)
    optical = _basket_index_region(
        session,
        trade_date,
        symbol=OPTICAL_BASKET_ID,
        market="CN",
        name="光模块指数",
        label="自定义等权篮子（非官方指数）",
        constituents=_optical_constituents(watchlist),
        equity_names=equity_names,
        provider_prefer="basket_equal_weight",
    )
    ai_idx = _basket_index_region(
        session,
        trade_date,
        symbol=ai_cfg.id or AI_INDEX_ID,
        market=ai_cfg.market or "US",
        name="AI算力指数",
        label=ai_cfg.note or "自建等权收益链式指数（非官方指数）",
        constituents=list(ai_cfg.constituents) or ["NVDA", "AMD", "AVGO"],
        equity_names=equity_names,
        provider_prefer="index_equal_weight_returns",
    )
    north = _north_region(session, trade_date)

    return {
        "trade_date": trade_date.isoformat(),
        "regions": {
            "全球市场与核心标的": {"纳指": nasdaq, "英伟达": nvda},
            "AI算力板块情绪": sentiment,
            "宏观指标": macro,
            "中美半导体指数对照": semi,
            "自建产业指数": {"光模块指数": optical, "AI算力指数": ai_idx},
            "北向资金": north,
        },
        "display": _display_sections(
            nasdaq=nasdaq,
            nvda=nvda,
            sentiment=sentiment,
            macro=macro,
            semi=semi,
            optical=optical,
            ai_idx=ai_idx,
            north=north,
        ),
    }


def outline_market_core_from_viz(viz: dict[str, Any]) -> dict[str, Any]:
    return viz["display"]


def collect_missing_from_viz(viz: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    regions = viz["regions"]
    g = regions["全球市场与核心标的"]
    if g["纳指"].get("status") != "ok":
        missing.append("纳指")
    if g["英伟达"].get("status") != "ok":
        missing.append("英伟达")
    sent = regions["AI算力板块情绪"]
    if sent.get("data_status") == DATA_STATUS_UNAVAILABLE:
        missing.append("AI算力板块情绪")
    macro = regions["宏观指标"]
    if macro["美债2Y"].get("status") != "ok":
        missing.append("美债2Y")
    if macro["美债10Y"].get("status") != "ok":
        missing.append("美债10Y")
    if macro["美元指数"].get("status") != "ok":
        missing.append("美元代理")
    if macro.get("history_status") != "ok":
        missing.append("美债收益率历史")
    semi_block = regions.get("中美半导体指数对照") or regions.get(
        "A股与海外半导体市场"
    )
    if not semi_block or semi_block.get("status") != "ok":
        missing.append("半导体截面")
    else:
        for b in semi_block["bars"]:
            if b.get("status") != "ok":
                missing.append(b["label"])
    if regions["自建产业指数"]["光模块指数"].get("data_status") == DATA_STATUS_UNAVAILABLE:
        missing.append("光模块篮子")
    if regions["自建产业指数"]["AI算力指数"].get("data_status") == DATA_STATUS_UNAVAILABLE:
        missing.append("AI算力指数")
    if regions["北向资金"].get("net_status") == NORTH_MISSING and regions["北向资金"].get(
        "data_status"
    ) == NORTH_MISSING:
        missing.append("北向净流入/流出")
    return missing


def _optical_constituents(watchlist: Any) -> list[str]:
    for idx in watchlist.enabled_indices():
        if idx.id == OPTICAL_BASKET_ID and idx.basket:
            return list(idx.basket)
    return ["300308", "300502", "002281"]


def _equity_from_metric(
    session: Session, symbol: str, market: str, trade_date: date
) -> dict[str, Any]:
    m = session.scalar(
        select(DailyMetricRow).where(
            DailyMetricRow.symbol == symbol,
            DailyMetricRow.market == market,
            DailyMetricRow.trade_date == trade_date,
        )
    )
    row = _best_obs(session, symbol, market, trade_date)
    if (not m or m.close is None) and (not row or row.close is None):
        return {
            "status": "unavailable",
            "data_status": DATA_STATUS_UNAVAILABLE,
            "close": None,
            "prev_close": None,
            "pct_change": None,
            "display": DATA_SHORT,
        }
    close = float(m.close) if m and m.close is not None else float(row.close)  # type: ignore[union-attr]
    prev = float(m.previous_close) if m and m.previous_close is not None else None
    if prev is None:
        prev = _prev_close(session, symbol, market, trade_date)
    pct = (
        float(m.pct_change_1d)
        if m and m.pct_change_1d is not None
        else (float(row.pct_change) if row and row.pct_change is not None else None)
    )
    data_status = (
        m.data_status
        if m and m.data_status
        else (DATA_STATUS_AVAILABLE if pct is not None else DATA_STATUS_PARTIAL)
    )
    return {
        "status": "ok" if close is not None else "unavailable",
        "data_status": data_status,
        "close": close,
        "prev_close": prev,
        "pct_change": pct,
        "provider": (m.source or m.provider) if m else (row.provider if row else None),
        "trade_date": trade_date.isoformat(),
        "timezone": row.timezone if row else ("America/New_York" if market == "US" else "Asia/Shanghai"),
        "currency": getattr(row, "currency", None) if row else None,
    }


def _sentiment_region(
    session: Session, trade_date: date, board_id: str, label: str
) -> dict[str, Any]:
    row = get_ai_sentiment(session, trade_date, board_id=board_id)
    if not row:
        return {
            "status": DATA_SHORT,
            "data_status": DATA_STATUS_UNAVAILABLE,
            "label": label,
            "level": None,
            "median_pct": None,
            "advance_ratio": None,
            "sample_n": 0,
            "valid_n": 0,
            "advance_n": 0,
            "display": DATA_SHORT,
        }
    display_label = label
    # Small sample → do not claim whole-sector mood.
    if row.valid_n < row.sample_n or row.data_status == DATA_STATUS_PARTIAL:
        display_label = label  # already "AI算力代表股样本情绪" from config
    ok = row.data_status in {DATA_STATUS_AVAILABLE, DATA_STATUS_PARTIAL} and row.level is not None
    return {
        "status": "ok" if ok else DATA_SHORT,
        "data_status": row.data_status,
        "label": display_label,
        "level": row.level,
        "median_pct": row.median_pct,
        "mean_pct": row.mean_pct,
        "advance_ratio": row.advance_ratio,
        "decline_ratio": row.decline_ratio,
        "sample_n": row.sample_n,
        "valid_n": row.valid_n,
        "advance_n": row.advance_n,
        "decline_n": row.decline_n,
        "extreme_n": row.extreme_n,
        "as_of": row.as_of.isoformat(),
        "method": row.method,
        "constituents": json.loads(row.constituents_json or "[]"),
    }


def _macro_block(session: Session, trade_date: date) -> dict[str, Any]:
    dgs2 = _macro_series_pack(session, "DGS2", trade_date, label="美债2Y")
    dgs10 = _macro_series_pack(session, "DGS10", trade_date, label="美债10Y")
    dollar = _dollar_pack(session, trade_date)
    history = _yield_history(session, trade_date, lookback_days=45)
    return {
        "美债2Y": dgs2,
        "美债10Y": dgs10,
        "美元指数": dollar,
        "yield_history": history,
        "history_status": "ok" if history else DATA_SHORT,
    }


def _macro_series_pack(
    session: Session, series_id: str, trade_date: date, *, label: str
) -> dict[str, Any]:
    primary = _best_macro(session, series_id, trade_date)
    if not primary:
        return {"status": DATA_SHORT, "data_status": DATA_STATUS_UNAVAILABLE, "label": label}
    history = _macro_history_values(session, series_id, trade_date, provider=primary.provider)
    day_chg = None
    week_chg = None
    if len(history) >= 2:
        day_chg = round(history[-1]["value"] - history[-2]["value"], 4)
    week_target = primary.observation_date - timedelta(days=7)
    older = [h for h in history if h["observation_date"] <= week_target.isoformat()]
    if older:
        week_chg = round(history[-1]["value"] - older[-1]["value"], 4)
    return {
        "status": "ok",
        "data_status": DATA_STATUS_AVAILABLE,
        "label": label,
        "series_id": series_id,
        "value": float(primary.value),
        "unit": primary.unit,
        "asof": primary.observation_date.isoformat(),
        "provider": primary.provider,
        "notes": primary.notes,
        "day_change": day_chg,
        "week_change": week_chg,
    }


def _dollar_pack(session: Session, trade_date: date) -> dict[str, Any]:
    primary = _best_macro(session, "DTWEXBGS", trade_date)
    if not primary:
        return {"status": DATA_SHORT, "data_status": DATA_STATUS_UNAVAILABLE, "label": "美元指数"}
    day_chg = None
    hist = _macro_history_values(
        session, "DTWEXBGS", trade_date, provider=primary.provider, limit=5
    )
    if len(hist) >= 2:
        day_chg = round(hist[-1]["value"] - hist[-2]["value"], 4)
    if primary.provider == "yfinance_proxy":
        basis = "Yahoo DX-Y.NYB 美元指数代理（非 ICE DXY，非 FRED DTWEXBGS）"
    elif primary.provider == "fred_csv":
        basis = "FRED DTWEXBGS 贸易加权美元宽指数（非 ICE DXY）"
    else:
        basis = primary.notes or primary.provider
    return {
        "status": "ok",
        "data_status": DATA_STATUS_AVAILABLE,
        "label": "美元指数",
        "value": float(primary.value),
        "unit": primary.unit,
        "asof": primary.observation_date.isoformat(),
        "provider": primary.provider,
        "day_change": day_chg,
        "口径": basis,
        "notes": primary.notes,
    }


def _yield_history(session: Session, trade_date: date, *, lookback_days: int) -> list[dict[str, Any]]:
    start = trade_date - timedelta(days=lookback_days)
    out: list[dict[str, Any]] = []
    for series_id, key in (("DGS2", "dgs2"), ("DGS10", "dgs10")):
        rows = list(
            session.scalars(
                select(MacroObservationRow)
                .where(
                    MacroObservationRow.series_id == series_id,
                    MacroObservationRow.observation_date >= start,
                    MacroObservationRow.observation_date <= trade_date,
                )
                .order_by(MacroObservationRow.observation_date.asc())
            ).all()
        )
        by_date: dict[date, MacroObservationRow] = {}
        for r in rows:
            existing = by_date.get(r.observation_date)
            if existing is None or _macro_rank(r) < _macro_rank(existing):
                by_date[r.observation_date] = r
        for d, r in sorted(by_date.items()):
            out.append(
                {
                    "observation_date": d.isoformat(),
                    "series": key,
                    "label": "美债2Y" if key == "dgs2" else "美债10Y",
                    "value": float(r.value),
                    "provider": r.provider,
                }
            )
    return out


def _semi_cross(session: Session, trade_date: date) -> dict[str, Any]:
    bars: list[dict[str, Any]] = []
    for label, symbol, market in SEMI_CROSS_SPECS:
        card = _equity_from_metric(session, symbol, market, trade_date)
        if card.get("status") != "ok" or card.get("pct_change") is None:
            bars.append(
                {
                    "label": label,
                    "symbol": symbol,
                    "market": market,
                    "status": DATA_SHORT,
                    "data_status": card.get("data_status", DATA_STATUS_UNAVAILABLE),
                    "pct_change": None,
                    "close": None,
                }
            )
            continue
        bars.append(
            {
                "label": label,
                "symbol": symbol,
                "market": market,
                "status": "ok",
                "data_status": card.get("data_status", DATA_STATUS_AVAILABLE),
                "pct_change": card["pct_change"],
                "close": card["close"],
                "provider": card.get("provider"),
                "trade_date": card.get("trade_date"),
                "timezone": card.get("timezone"),
            }
        )
    ok_n = sum(1 for b in bars if b["status"] == "ok")
    return {
        "status": "ok" if ok_n else DATA_SHORT,
        "bars": bars,
        "note": "CN/US 交易时段与日历不同，单日涨跌幅并列表不暗示同日同步收盘。",
    }


def _basket_index_region(
    session: Session,
    trade_date: date,
    *,
    symbol: str,
    market: str,
    name: str,
    label: str,
    constituents: list[str],
    equity_names: dict[str, str],
    provider_prefer: str,
) -> dict[str, Any]:
    idx_row = _best_obs(session, symbol, market, trade_date, prefer=provider_prefer)
    idx_metric = session.scalar(
        select(DailyMetricRow).where(
            DailyMetricRow.symbol == symbol,
            DailyMetricRow.market == market,
            DailyMetricRow.trade_date == trade_date,
        )
    )
    constituent_cards = []
    for sym in constituents:
        c = _equity_from_metric(session, sym, market, trade_date)
        constituent_cards.append(
            {
                "symbol": sym,
                "name": equity_names.get(sym, sym),
                "status": c.get("status"),
                "data_status": c.get("data_status"),
                "pct_change": c.get("pct_change"),
                "close": c.get("close"),
                "prev_close": c.get("prev_close"),
                "provider": c.get("provider"),
                "trade_date": trade_date.isoformat(),
            }
        )
    level = None
    pct = None
    if idx_metric and idx_metric.close is not None:
        level = float(idx_metric.close)
        pct = float(idx_metric.pct_change_1d) if idx_metric.pct_change_1d is not None else None
    elif idx_row and idx_row.close is not None:
        level = float(idx_row.close)
        pct = float(idx_row.pct_change) if idx_row.pct_change is not None else None

    valid_constituents = sum(1 for c in constituent_cards if c.get("pct_change") is not None)
    if level is None and pct is None:
        data_status = DATA_STATUS_UNAVAILABLE
        status = DATA_SHORT
    elif valid_constituents < len(constituents):
        data_status = DATA_STATUS_PARTIAL
        status = "ok" if (level is not None or pct is not None) else DATA_SHORT
    else:
        data_status = DATA_STATUS_AVAILABLE
        status = "ok"

    return {
        "status": status,
        "data_status": data_status,
        "name": name,
        "method": provider_prefer,
        "label": label,
        "level": level,
        "pct_change": pct,
        "provider": (idx_metric.source or idx_metric.provider)
        if idx_metric
        else (idx_row.provider if idx_row else None),
        "trade_date": trade_date.isoformat(),
        "timezone": idx_row.timezone
        if idx_row
        else ("America/New_York" if market == "US" else "Asia/Shanghai"),
        "constituents": constituent_cards,
    }


def _north_region(session: Session, trade_date: date) -> dict[str, Any]:
    snap = northbound_snapshot(session, trade_date)
    return {
        "status": "ok" if snap["data_status"] != NORTH_MISSING else DATA_SHORT,
        "data_status": snap["data_status"],
        "net_status": snap["net_status"],
        "net_yi": snap["net_yi"],
        "north_deal_yi": snap["north_deal_yi"],
        "sh_deal_yi": snap["sh_deal_yi"],
        "sz_deal_yi": snap["sz_deal_yi"],
        "disclosure": snap["disclosure"],
        "provider": snap["provider"],
        "as_of": snap["as_of"],
    }


def _display_sections(
    *,
    nasdaq: dict[str, Any],
    nvda: dict[str, Any],
    sentiment: dict[str, Any],
    macro: dict[str, Any],
    semi: dict[str, Any],
    optical: dict[str, Any],
    ai_idx: dict[str, Any],
    north: dict[str, Any],
) -> dict[str, Any]:
    return {
        "全球市场与核心标的": {
            "纳指": _fmt_equity(nasdaq),
            "英伟达": _fmt_equity(nvda, with_prev=True),
        },
        "AI算力板块情绪": _fmt_sentiment(sentiment),
        "宏观指标": {
            "美债2Y": _fmt_yield(macro["美债2Y"]),
            "美债10Y": _fmt_yield(macro["美债10Y"]),
            "美元指数": _fmt_dollar(macro["美元指数"]),
            "美债2Y_10Y历史": _fmt_yield_history(macro),
        },
        "中美半导体指数对照": _fmt_semi(semi),
        "自建产业指数": {
            "光模块指数": _fmt_index(optical),
            "AI算力指数": _fmt_index(ai_idx),
        },
        "北向资金": _fmt_north(north),
    }


def _fmt_equity(card: dict[str, Any], *, with_prev: bool = False) -> str:
    if card.get("status") != "ok" or card.get("close") is None:
        return DATA_SHORT
    pct = card.get("pct_change")
    pct_s = f"{pct:+.2f}%" if pct is not None else DATA_SHORT
    parts = [f"close={card['close']}", f"1d={pct_s}"]
    if with_prev:
        prev = card.get("prev_close")
        parts.insert(1, f"prev_close={prev if prev is not None else DATA_SHORT}")
    parts.append(f"{card.get('provider')}")
    parts.append(f"{card.get('trade_date')}")
    parts.append(f"{card.get('timezone')}")
    if card.get("data_status") and card["data_status"] != DATA_STATUS_AVAILABLE:
        parts.append(f"status={card['data_status']}")
    return " | ".join(str(p) for p in parts)


def _fmt_sentiment(s: dict[str, Any]) -> str:
    if s.get("data_status") == DATA_STATUS_UNAVAILABLE or s.get("level") is None:
        return DATA_SHORT
    tag = s.get("label") or "AI算力代表股样本情绪"
    status = s.get("data_status")
    return (
        f"{tag} level={s['level']} | 样本中位1d={s['median_pct']:+.2f}% | "
        f"上涨家数比={s['advance_n']}/{s['valid_n']}={s['advance_ratio']:.2%} | "
        f"valid={s['valid_n']}/{s['sample_n']} | status={status}"
    )


def _fmt_pct(value: float | None, *, digits: int = 2, signed: bool = False) -> str:
    """Compact percent text (yields already stored as percent points)."""
    if value is None:
        return DATA_SHORT
    if signed:
        return f"{value:+.{digits}f}%"
    return f"{value:.{digits}f}%"


def _fmt_yield(pack: dict[str, Any]) -> str:
    if pack.get("status") != "ok":
        return DATA_SHORT
    day_s = _fmt_pct(pack.get("day_change"), signed=True)
    week_s = _fmt_pct(pack.get("week_change"), signed=True)
    return (
        f"{pack['label']}={_fmt_pct(pack.get('value'))} | asof={pack['asof']} | "
        f"日变动={day_s} | 周变动={week_s} | {pack['provider']}"
    )


def _fmt_dollar(pack: dict[str, Any]) -> str:
    if pack.get("status") != "ok":
        return DATA_SHORT
    value = pack.get("value")
    day = pack.get("day_change")
    value_s = f"{value:.2f}" if value is not None else DATA_SHORT
    if day is not None and value not in (None, 0):
        day_s = f"{day:+.2f} ({day / value * 100:+.2f}%)"
    elif day is not None:
        day_s = f"{day:+.2f}"
    else:
        day_s = DATA_SHORT
    return (
        f"value={value_s} | 日变动={day_s} | 口径={pack['口径']} | "
        f"asof={pack['asof']} | {pack['provider']}"
    )


def _fmt_yield_history(macro: dict[str, Any]) -> str:
    """Compact in-report history (MD/DOCX §2) — no pointer to an external panel."""
    if macro.get("history_status") != "ok":
        return DATA_SHORT
    history = macro.get("yield_history") or []
    if not history:
        return DATA_SHORT
    by_date: dict[str, dict[str, float]] = {}
    for row in history:
        d = row.get("observation_date")
        if not d:
            continue
        slot = by_date.setdefault(d, {})
        if row.get("series") == "dgs2":
            slot["2Y"] = float(row["value"])
        elif row.get("series") == "dgs10":
            slot["10Y"] = float(row["value"])
    dates = sorted(by_date)[-10:]
    if not dates:
        return DATA_SHORT
    parts = []
    for d in dates:
        y2 = by_date[d].get("2Y")
        y10 = by_date[d].get("10Y")
        y2_s = _fmt_pct(y2) if y2 is not None else DATA_SHORT
        y10_s = _fmt_pct(y10) if y10 is not None else DATA_SHORT
        parts.append(f"{d}: 2Y={y2_s} / 10Y={y10_s}")
    return "真实历史（近点）｜ " + "； ".join(parts)


def _fmt_semi(semi: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {"说明": semi.get("note") or ""}
    for b in semi.get("bars") or []:
        if b.get("status") != "ok":
            out[b["label"]] = DATA_SHORT
            continue
        out[b["label"]] = (
            f"1d={b['pct_change']:+.2f}% | close={b['close']} | "
            f"{b.get('provider')} | {b.get('trade_date')} | {b.get('timezone')}"
        )
    return out


def _fmt_index(idx: dict[str, Any]) -> str:
    if idx.get("data_status") == DATA_STATUS_UNAVAILABLE:
        return DATA_SHORT
    level = idx.get("level")
    pct = idx.get("pct_change")
    level_s = f"{level}" if level is not None else DATA_SHORT
    pct_s = f"{pct:+.2f}%" if pct is not None else DATA_SHORT
    bars = []
    for c in idx.get("constituents") or []:
        if c.get("pct_change") is None:
            bars.append(f"{c['symbol']}={DATA_SHORT}")
        else:
            bars.append(f"{c['symbol']}={c['pct_change']:+.2f}%")
    return (
        f"{idx.get('label')} | level={level_s} | 1d={pct_s} | "
        f"status={idx.get('data_status')} | 成分=[{', '.join(bars)}]"
    )


def _fmt_north(north: dict[str, Any]) -> str:
    if north.get("data_status") == NORTH_MISSING:
        return DATA_SHORT
    net = north.get("net_status")
    if net == NORTH_AVAILABLE and north.get("net_yi") is not None:
        net_s = f"净买入={north['net_yi']:+.2f}亿"
    elif net in {NORTH_SUSPENDED, NORTH_NOT_DISCLOSED}:
        net_s = "净买入=停披/未披露"
    else:
        net_s = f"净买入={DATA_SHORT}"
    parts = [net_s, f"net_status={net}", f"disclosure={north.get('disclosure')}"]
    if north.get("north_deal_yi") is not None:
        parts.append(f"北向成交额={north['north_deal_yi']:.2f}亿")
    if north.get("sh_deal_yi") is not None:
        parts.append(f"沪股通={north['sh_deal_yi']:.2f}亿")
    if north.get("sz_deal_yi") is not None:
        parts.append(f"深股通={north['sz_deal_yi']:.2f}亿")
    parts.append(f"{north.get('provider')} asof={north.get('as_of')}")
    return " | ".join(parts)


# --- DB helpers -----------------------------------------------------------------


def _best_obs(
    session: Session,
    symbol: str,
    market: str,
    trade_date: date,
    *,
    prefer: str | None = None,
) -> MarketObservationRow | None:
    rows = list(
        session.scalars(
            select(MarketObservationRow).where(
                MarketObservationRow.symbol == symbol,
                MarketObservationRow.market == market,
                MarketObservationRow.trade_date == trade_date,
                MarketObservationRow.is_mock.is_(False),
                MarketObservationRow.close.is_not(None),
            )
        ).all()
    )
    if not rows:
        return None
    if prefer:
        preferred = [r for r in rows if r.provider == prefer]
        if preferred:
            return preferred[0]

    def rank(r: MarketObservationRow) -> int:
        return PROVIDER_PREF.index(r.provider) if r.provider in PROVIDER_PREF else 99

    return sorted(rows, key=rank)[0]


def _prev_close(
    session: Session, symbol: str, market: str, trade_date: date
) -> float | None:
    rows = list(
        session.scalars(
            select(MarketObservationRow)
            .where(
                MarketObservationRow.symbol == symbol,
                MarketObservationRow.market == market,
                MarketObservationRow.trade_date < trade_date,
                MarketObservationRow.is_mock.is_(False),
                MarketObservationRow.close.is_not(None),
            )
            .order_by(MarketObservationRow.trade_date.desc())
            .limit(20)
        ).all()
    )
    if not rows:
        return None
    by_date: dict[date, MarketObservationRow] = {}
    for r in rows:
        existing = by_date.get(r.trade_date)
        if existing is None or _obs_rank(r) < _obs_rank(existing):
            by_date[r.trade_date] = r
    latest = max(by_date)
    return float(by_date[latest].close) if by_date[latest].close is not None else None


def _obs_rank(r: MarketObservationRow) -> int:
    return PROVIDER_PREF.index(r.provider) if r.provider in PROVIDER_PREF else 99


def _macro_rank(r: MacroObservationRow) -> tuple[int, int]:
    prov = 0 if r.provider == "fred_csv" else (1 if r.provider == "yfinance_proxy" else 2)
    return (prov, 0)


def _best_macro(
    session: Session, series_id: str, trade_date: date
) -> MacroObservationRow | None:
    rows = list(
        session.scalars(
            select(MacroObservationRow)
            .where(
                MacroObservationRow.series_id == series_id,
                MacroObservationRow.observation_date <= trade_date,
            )
            .order_by(MacroObservationRow.observation_date.desc())
        ).all()
    )
    if not rows:
        return None
    fred = [r for r in rows if r.provider == "fred_csv"]
    if fred and (trade_date - fred[0].observation_date).days <= 3:
        return fred[0]
    best = rows[0]
    same_day = [r for r in rows if r.observation_date == best.observation_date]
    same_day.sort(key=_macro_rank)
    return same_day[0]


def _macro_history_values(
    session: Session,
    series_id: str,
    trade_date: date,
    *,
    provider: str | None = None,
    limit: int = 40,
) -> list[dict[str, Any]]:
    rows = list(
        session.scalars(
            select(MacroObservationRow)
            .where(
                MacroObservationRow.series_id == series_id,
                MacroObservationRow.observation_date <= trade_date,
            )
            .order_by(MacroObservationRow.observation_date.desc())
        ).all()
    )
    by_date: dict[date, MacroObservationRow] = {}
    for r in rows:
        if provider and r.provider != provider:
            continue
        existing = by_date.get(r.observation_date)
        if existing is None or _macro_rank(r) < _macro_rank(existing):
            by_date[r.observation_date] = r
    ordered = [by_date[d] for d in sorted(by_date)][-limit:]
    return [
        {
            "observation_date": r.observation_date.isoformat(),
            "value": float(r.value),
            "provider": r.provider,
        }
        for r in ordered
    ]
