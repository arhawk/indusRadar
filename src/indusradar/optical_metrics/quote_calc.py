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
    is_mock: bool = False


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
    seen: set[tuple[str, float]] = set()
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
            key = (spec, price)
            if key in seen:
                continue
            seen.add(key)
            channel = "asp_press" if "asp" in m.group(0).lower() else "unknown"
            volume = "unknown"
            low = m.group(0).lower()
            if "sample" in low or "样品" in low:
                volume = "sample"
            elif "volume" in low or "量产" in low:
                volume = "volume"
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
                    is_mock=is_mock,
                )
            )
    return out


def group_quote_stats(quotes: list[ParsedQuote]) -> list[dict[str, Any]]:
    """Median/min/max per (product_spec, channel, volume_bucket); no cross-group average."""
    buckets: dict[tuple[str, str, str], list[ParsedQuote]] = {}
    for q in quotes:
        key = (q.product_spec, q.channel, q.volume_bucket)
        buckets.setdefault(key, []).append(q)
    rows: list[dict[str, Any]] = []
    for (spec, channel, volume), items in sorted(buckets.items()):
        prices = [i.price for i in items]
        rows.append(
            {
                "product_spec": spec,
                "channel": channel,
                "volume_bucket": volume,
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
    """Insert/update quote rows; fill comparable change vs prior same group."""
    written = 0
    now = datetime.now(timezone.utc)
    for q in quotes:
        prev_row = session.scalar(
            select(OpticalPriceObservationRow)
            .where(
                OpticalPriceObservationRow.product_spec == q.product_spec,
                OpticalPriceObservationRow.channel == q.channel,
                OpticalPriceObservationRow.volume_bucket == q.volume_bucket,
                OpticalPriceObservationRow.quote_date < q.quote_date,
                OpticalPriceObservationRow.data_status == "available",
            )
            .order_by(OpticalPriceObservationRow.quote_date.desc())
            .limit(1)
        )
        prev_price = float(prev_row.price) if prev_row else None
        change = (q.price - prev_price) if prev_price is not None else None
        change_pct = comparable_change_pct(prev_price, q.price)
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
                currency=q.currency,
                unit=q.unit,
                quote_date=q.quote_date,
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
