"""800G optical quote parse + comparable group stats (Python only)."""

from __future__ import annotations

import hashlib
import json
import re
import statistics
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.db.models import OpticalPriceObservationRow
from indusradar.optical_metrics.config import OpticalMetricsConfig, load_optical_metrics_config

# e.g. "800G ASP of $450", "800G module priced at USD 380", "800G 报价约 2800 美元"
_QUOTE_PATTERNS = [
    re.compile(
        r"(?P<spec>800\s*[Gg](?:bps)?)\s*"
        r"(?:ASP|asp|price|priced|报价|均价)[^\$￥¥\d]{0,24}"
        r"(?:USD|US\$|\$|美元)?\s*(?P<price>\d{2,5}(?:\.\d+)?)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:USD|US\$|\$|美元)\s*(?P<price>\d{2,5}(?:\.\d+)?)\s*"
        r"(?:per\s+)?(?:module|modules)?[^.]{0,40}(?P<spec>800\s*[Gg](?:bps)?)",
        re.IGNORECASE,
    ),
]
_QTY_RE = re.compile(
    r"(?:qty|quantity|数量|volume\s+of)\s*[：:=\s]*([\d,]+(?:\.\d+)?)",
    re.IGNORECASE,
)
_TRADE_TERMS_RE = re.compile(r"\b(FOB|CIF|CFR|EXW|DDP|DAP|FCA)\b", re.IGNORECASE)
_REGION_RE = re.compile(
    r"\b(China|CN|US|USA|EU|Europe|Asia|Taiwan|Japan|Korea|全球|中国|美国|欧洲)\b",
    re.IGNORECASE,
)


@dataclass
class ParsedQuote:
    product_spec: str
    channel: str
    volume_bucket: str
    price: float
    currency: str
    unit: str
    quote_date: date
    quote_quality: str
    source_id: str
    document_id: str
    source_url: str | None
    notes: str
    quote_type: str = "unknown"
    quantity: float | None = None
    region: str = "unknown"
    trade_terms: str = "unknown"
    is_mock: bool = False


def _norm_unknown(value: str | None, default: str = "unknown") -> str:
    v = (value or "").strip()
    return v if v else default


def comparable_group_key(q: ParsedQuote | OpticalPriceObservationRow) -> tuple[str, ...]:
    """Full comparability key — different trade terms / region / currency never share a group."""
    if isinstance(q, ParsedQuote):
        return (
            q.product_spec,
            _norm_unknown(q.quote_type or q.channel),
            _norm_unknown(q.volume_bucket),
            _norm_unknown(q.currency, "USD"),
            _norm_unknown(q.region),
            _norm_unknown(q.trade_terms),
        )
    return (
        q.product_spec,
        _norm_unknown(q.quote_type or q.channel),
        _norm_unknown(q.volume_bucket),
        _norm_unknown(q.currency, "USD"),
        _norm_unknown(q.region),
        _norm_unknown(q.trade_terms),
    )


def keys_known_and_equal(a: tuple[str, ...], b: tuple[str, ...]) -> bool:
    """Comparable only when every key matches and trade_terms/region/currency are known."""
    if a != b:
        return False
    # indices: product, type, volume, currency, region, trade_terms
    for idx in (3, 4, 5):
        if a[idx] == "unknown":
            return False
    return True


def parse_optical_quotes_from_text(
    text: str,
    *,
    quote_date: date,
    source_id: str,
    document_id: str = "",
    source_url: str | None = None,
    cfg: OpticalMetricsConfig | None = None,
    is_mock: bool = False,
) -> list[ParsedQuote]:
    """Extract explicit 800G prices from free-text; empty if none clearly stated."""
    cfg = cfg or load_optical_metrics_config()
    if not text:
        return []
    hints = [h.lower() for h in cfg.quote.product_hints]
    if not any(h.lower() in text.lower() for h in hints):
        return []
    out: list[ParsedQuote] = []
    seen: set[tuple[str, float, str, str]] = set()
    qty: float | None = None
    qm = _QTY_RE.search(text)
    if qm:
        try:
            qty = float(qm.group(1).replace(",", ""))
        except ValueError:
            qty = None
    trade = "unknown"
    tm = _TRADE_TERMS_RE.search(text)
    if tm:
        trade = tm.group(1).upper()
    region = "unknown"
    rm = _REGION_RE.search(text)
    if rm:
        region = rm.group(1)
    for pat in _QUOTE_PATTERNS:
        for m in pat.finditer(text):
            raw = m.group("price")
            try:
                price = float(raw)
            except ValueError:
                continue
            if price < 10 or price > 50_000:
                continue
            spec = re.sub(r"\s+", "", m.group("spec")).upper()
            if not spec.startswith("800"):
                spec = "800G"
            channel = "asp_press" if "asp" in m.group(0).lower() else "unknown"
            volume = "unknown"
            low = m.group(0).lower()
            if "sample" in low or "样品" in low:
                volume = "sample"
            elif "volume" in low or "量产" in low:
                volume = "volume"
            # Prefer nearby Incoterms/region around the match window.
            win = text[max(0, m.start() - 80) : min(len(text), m.end() + 80)]
            local_trade = trade
            tm2 = _TRADE_TERMS_RE.search(win)
            if tm2:
                local_trade = tm2.group(1).upper()
            local_region = region
            rm2 = _REGION_RE.search(win)
            if rm2:
                local_region = rm2.group(1)
            key = (spec, price, local_trade, local_region)
            if key in seen:
                continue
            seen.add(key)
            out.append(
                ParsedQuote(
                    product_spec=spec,
                    channel=channel,
                    volume_bucket=volume,
                    price=price,
                    currency="USD",
                    unit="USD/module",
                    quote_date=quote_date,
                    quote_quality="press_asp_mention",
                    source_id=source_id,
                    document_id=document_id or "",
                    source_url=source_url,
                    notes="Parsed from explicit public text; not a continuous series",
                    quote_type=channel,
                    quantity=qty,
                    region=_norm_unknown(local_region),
                    trade_terms=_norm_unknown(local_trade),
                    is_mock=is_mock,
                )
            )
    return out


def group_quote_stats(quotes: list[ParsedQuote]) -> list[dict[str, Any]]:
    """Median/min/max per comparable group; no cross-group average."""
    buckets: dict[tuple[str, ...], list[ParsedQuote]] = {}
    for q in quotes:
        buckets.setdefault(comparable_group_key(q), []).append(q)
    rows: list[dict[str, Any]] = []
    for key, items in sorted(buckets.items()):
        prices = [i.price for i in items]
        rows.append(
            {
                "product_spec": key[0],
                "channel": key[1],
                "volume_bucket": key[2],
                "currency": key[3],
                "region": key[4],
                "trade_terms": key[5],
                "n": len(prices),
                "median": statistics.median(prices),
                "min": min(prices),
                "max": max(prices),
                "prices": prices,
            }
        )
    return rows


def comparable_change_pct(prev: float | None, current: float) -> float | None:
    if prev is None or prev == 0:
        return None
    return (current - prev) / prev * 100.0


def upsert_optical_prices(
    session: Session,
    quotes: list[ParsedQuote],
    *,
    methodology_version: str,
) -> int:
    """Insert/update quote rows; change% only for continuous comparable same-group priors."""
    written = 0
    now = datetime.now(timezone.utc)
    for q in quotes:
        q_type = _norm_unknown(q.quote_type or q.channel)
        region = _norm_unknown(q.region)
        trade = _norm_unknown(q.trade_terms)
        currency = _norm_unknown(q.currency, "USD")
        # Load candidates in same coarse group, then enforce full key + known terms.
        candidates = list(
            session.scalars(
                select(OpticalPriceObservationRow)
                .where(
                    OpticalPriceObservationRow.product_spec == q.product_spec,
                    OpticalPriceObservationRow.channel == q.channel,
                    OpticalPriceObservationRow.volume_bucket == q.volume_bucket,
                    OpticalPriceObservationRow.quote_date < q.quote_date,
                    OpticalPriceObservationRow.data_status == "available",
                )
                .order_by(OpticalPriceObservationRow.quote_date.desc())
            ).all()
        )
        cur_key = comparable_group_key(q)
        prev_row = None
        for cand in candidates:
            if keys_known_and_equal(cur_key, comparable_group_key(cand)):
                prev_row = cand
                break
        prev_price = float(prev_row.price) if prev_row else None
        change = (q.price - prev_price) if prev_price is not None else None
        change_pct = comparable_change_pct(prev_price, q.price) if prev_price is not None else None
        metric_id = hashlib.sha256(
            f"{q.product_spec}|{q.channel}|{q.volume_bucket}|{q.quote_date}|{q.document_id}".encode()
        ).hexdigest()[:24]
        existing = session.scalar(
            select(OpticalPriceObservationRow).where(
                OpticalPriceObservationRow.product_spec == q.product_spec,
                OpticalPriceObservationRow.channel == q.channel,
                OpticalPriceObservationRow.volume_bucket == q.volume_bucket,
                OpticalPriceObservationRow.quote_date == q.quote_date,
                OpticalPriceObservationRow.source_id == q.source_id,
                OpticalPriceObservationRow.document_id == (q.document_id or ""),
            )
        )
        if existing:
            existing.price = q.price
            existing.previous_price = prev_price
            existing.price_change = change
            existing.price_change_pct = change_pct
            existing.quote_type = q_type
            existing.quantity = q.quantity
            existing.region = region
            existing.trade_terms = trade
            existing.currency = currency
            existing.fetched_at = now
            existing.data_status = "available"
            written += 1
            continue
        session.add(
            OpticalPriceObservationRow(
                metric_id=metric_id,
                product_spec=q.product_spec,
                channel=q.channel,
                volume_bucket=q.volume_bucket,
                price=q.price,
                currency=currency,
                unit=q.unit,
                quote_date=q.quote_date,
                quote_type=q_type,
                quantity=q.quantity,
                region=region,
                trade_terms=trade,
                previous_price=prev_price,
                price_change=change,
                price_change_pct=change_pct,
                quote_quality=q.quote_quality,
                source_id=q.source_id,
                source_ids_json=json.dumps([q.source_id], ensure_ascii=False),
                document_id=q.document_id or "",
                source_url=q.source_url,
                methodology_version=methodology_version,
                data_status="available",
                notes=q.notes,
                fetched_at=now,
                is_mock=q.is_mock,
            )
        )
        written += 1
    return written
