"""Industry hard-data (§6.3): tender amounts, price/utilization status rows.

Rules: no invented numbers; Yahoo is not a cross-check for industry prices;
missing public sources → persist NOT_AVAILABLE with attempted_sources notes.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.db.models import IndustryHardObservationRow, RawDocumentRow
from indusradar.reports.status import NOT_AVAILABLE, NOT_AVAILABLE_ZH
from indusradar.schemas import IndustryHardObservation

FIELD_OPTICAL_800G = "optical_800g_quote"
FIELD_HBM3E = "hbm3e_spot_price"
FIELD_TENDER_AMOUNT = "domestic_equipment_tender_amount"
FIELD_UTILIZATION = "packaging_utilization"

# Public sources attempted for fields that still lack free continuous series.
ATTEMPTED_SOURCES: dict[str, list[dict[str, str]]] = {
    FIELD_OPTICAL_800G: [
        {
            "name": "TrendForce Press Center",
            "url": "https://www.trendforce.com/presscenter",
            "note": "公开新闻/摘要偶有 ASP 口径；无稳定免费日频 800G 报价序列",
        },
        {
            "name": "LightCounting / vendor IR",
            "url": "https://www.lightcounting.com/",
            "note": "完整光模块价格库通常订阅制；未接入付费源",
        },
    ],
    FIELD_HBM3E: [
        {
            "name": "TrendForce / DRAMeXchange press",
            "url": "https://www.trendforce.com/presscenter",
            "note": "HBM 多为合约价；免费公开连续现货不足",
        },
        {
            "name": "SK hynix / Samsung / Micron IR",
            "url": "https://www.skhynix.com/",
            "note": "厂商指引偶有 ASP 方向，非标准化日频现货",
        },
    ],
    FIELD_UTILIZATION: [
        {
            "name": "ASE / Amkor / 长电 / 通富 / 华天 公告财报",
            "url": "https://www.cninfo.com.cn/",
            "note": "仅当公司明确披露利用率才记数值；禁止用营收反推稼动率%",
        },
    ],
}

_AMOUNT_LABEL_RE = re.compile(
    r"(总中标金额|中标（成交）金额|中标\(成交\)金额|中标金额|成交金额|"
    r"合同金额|预算金额|采购预算|控制价)"
    r"[^\d￥¥]{0,16}[￥¥]?\s*([\d,.]+)\s*(万元|亿元|元)",
    re.IGNORECASE,
)
_QUOTE_RE = re.compile(r"报价[：:\s]*[￥¥]?\s*([\d,.]+)\s*(万元|亿元|元)")
_AWARD_TITLE_HINTS = ("中标公告", "成交公告", "结果公告")
_CANDIDATE_HINTS = ("候选人", "更正", "废标", "终止")


def parse_cny_amount(text: str) -> dict[str, Any] | None:
    """Extract the best public CNY amount from tender plain text.

    Prefers award/contract labels over budget. Returns None if no labeled amount.
    Never invents a number from unrelated digits.
    """
    if not text:
        return None
    compact = re.sub(r"\s+", " ", text)
    best: dict[str, Any] | None = None
    priority = {
        "总中标金额": 100,
        "中标（成交）金额": 95,
        "中标(成交)金额": 95,
        "中标金额": 90,
        "成交金额": 85,
        "合同金额": 80,
        "预算金额": 40,
        "采购预算": 35,
        "控制价": 30,
    }
    for m in _AMOUNT_LABEL_RE.finditer(compact):
        label = m.group(1)
        raw = m.group(2).replace(",", "")
        unit = m.group(3)
        try:
            num = float(raw)
        except ValueError:
            continue
        cny = _to_cny(num, unit)
        amount_type = "award" if "中标" in label or "成交" in label else (
            "contract" if "合同" in label else "budget"
        )
        cand = {
            "amount_cny": cny,
            "amount_raw": num,
            "unit_raw": unit,
            "label": label,
            "amount_type": amount_type,
            "priority": priority.get(label, 10),
        }
        if best is None or cand["priority"] > best["priority"]:
            best = cand
    if best is None:
        # Candidate public notices sometimes only list 报价: N元
        for m in _QUOTE_RE.finditer(compact):
            raw = m.group(1).replace(",", "")
            unit = m.group(2)
            try:
                num = float(raw)
            except ValueError:
                continue
            return {
                "amount_cny": _to_cny(num, unit),
                "amount_raw": num,
                "unit_raw": unit,
                "label": "报价",
                "amount_type": "quote",
                "priority": 20,
            }
    if best is not None:
        best.pop("priority", None)
    return best


def _to_cny(num: float, unit: str) -> float:
    if unit == "亿元":
        return num * 100_000_000.0
    if unit == "万元":
        return num * 10_000.0
    return num


def html_to_plain(html: str) -> str:
    text = re.sub(r"<script[\s\S]*?</script>", " ", html, flags=re.I)
    text = re.sub(r"<style[\s\S]*?</style>", " ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def is_award_notice_title(title: str) -> bool:
    t = title or ""
    if any(h in t for h in _CANDIDATE_HINTS):
        return False
    return any(h in t for h in _AWARD_TITLE_HINTS)


def upsert_industry_hard(
    session: Session, rows: list[IndustryHardObservation]
) -> int:
    written = 0
    for obs in rows:
        existing = session.scalar(
            select(IndustryHardObservationRow).where(
                IndustryHardObservationRow.field_id == obs.field_id,
                IndustryHardObservationRow.observation_date == obs.observation_date,
                IndustryHardObservationRow.source_id == obs.source_id,
                IndustryHardObservationRow.record_key == obs.record_key,
            )
        )
        meta = json.dumps(obs.metadata or {}, ensure_ascii=False)
        if existing:
            existing.product_spec = obs.product_spec
            existing.value = obs.value
            existing.currency = obs.currency
            existing.unit = obs.unit
            existing.amount_type = obs.amount_type
            existing.data_status = obs.data_status
            existing.quote_quality = obs.quote_quality
            existing.source_url = obs.source_url
            existing.source_name = obs.source_name
            existing.evidence_grade = obs.evidence_grade
            existing.title = obs.title
            existing.notes = obs.notes
            existing.metadata_json = meta
            existing.fetched_at = obs.fetched_at
            existing.is_mock = obs.is_mock
            continue
        session.add(
            IndustryHardObservationRow(
                field_id=obs.field_id,
                observation_date=obs.observation_date,
                product_spec=obs.product_spec,
                value=obs.value,
                currency=obs.currency,
                unit=obs.unit,
                amount_type=obs.amount_type,
                data_status=obs.data_status,
                quote_quality=obs.quote_quality,
                source_id=obs.source_id,
                source_url=obs.source_url,
                source_name=obs.source_name,
                record_key=obs.record_key,
                evidence_grade=obs.evidence_grade,
                title=obs.title,
                notes=obs.notes,
                metadata_json=meta,
                fetched_at=obs.fetched_at,
                is_mock=obs.is_mock,
            )
        )
        written += 1
    session.flush()
    return written


def observations_from_tender_docs(
    docs: list[RawDocumentRow] | list[Any],
    *,
    fetched_at: datetime | None = None,
) -> list[IndustryHardObservation]:
    """Build award-amount observations from CCGP docs with parsed metadata/content."""
    now = fetched_at or datetime.now(timezone.utc)
    out: list[IndustryHardObservation] = []
    for doc in docs:
        source_id = getattr(doc, "source_id", None) or ""
        if "ccgp" not in source_id:
            continue
        title = getattr(doc, "title", "") or ""
        meta: dict[str, Any]
        raw_meta = getattr(doc, "raw_metadata_json", None)
        if raw_meta is None:
            meta = getattr(doc, "raw_metadata", None) or {}
        else:
            try:
                meta = json.loads(raw_meta or "{}")
            except json.JSONDecodeError:
                meta = {}
        amount_cny = meta.get("amount_cny")
        amount_type = meta.get("amount_type")
        if amount_cny is None:
            blob = " ".join(
                x
                for x in (
                    title,
                    getattr(doc, "summary", None) or "",
                    getattr(doc, "content", None) or "",
                )
                if x
            )
            parsed = parse_cny_amount(blob)
            if not parsed or parsed.get("amount_type") not in {"award", "contract"}:
                continue
            amount_cny = parsed["amount_cny"]
            amount_type = parsed["amount_type"]
            meta = {**meta, **parsed}
        else:
            try:
                amount_cny = float(amount_cny)
            except (TypeError, ValueError):
                continue
            if amount_type not in {"award", "contract"}:
                # Only land award/contract into the hard tender-amount field.
                continue
        pub = getattr(doc, "published_at", None)
        if isinstance(pub, datetime):
            obs_day = pub.date()
        else:
            obs_day = now.date()
        record_key = getattr(doc, "content_hash", None) or getattr(doc, "url", "") or title
        out.append(
            IndustryHardObservation(
                field_id=FIELD_TENDER_AMOUNT,
                observation_date=obs_day,
                product_spec=meta.get("keyword"),
                value=amount_cny,
                currency="CNY",
                unit="CNY",
                amount_type=str(amount_type),
                data_status="available",
                quote_quality="official_award_notice",
                source_id=source_id,
                source_url=getattr(doc, "url", None),
                source_name=getattr(doc, "source_name", None) or "中国政府采购网",
                record_key=str(record_key)[:120],
                evidence_grade="E1",
                title=title[:500],
                notes="CCGP 中标/成交公告解析金额；预算与候选人不计入落地金额汇总",
                metadata={
                    "amount_raw": meta.get("amount_raw"),
                    "unit_raw": meta.get("unit_raw"),
                    "label": meta.get("label"),
                    "keyword": meta.get("keyword"),
                },
                fetched_at=getattr(doc, "fetched_at", None) or now,
                is_mock=bool(getattr(doc, "is_mock", False)),
            )
        )
    return out


def status_rows_for_unavailable(
    as_of: date,
    *,
    fetched_at: datetime | None = None,
) -> list[IndustryHardObservation]:
    """Persist honest NOT_AVAILABLE markers for fields without public series."""
    now = fetched_at or datetime.now(timezone.utc)
    rows: list[IndustryHardObservation] = []
    for field_id, sources in ATTEMPTED_SOURCES.items():
        rows.append(
            IndustryHardObservation(
                field_id=field_id,
                observation_date=as_of,
                value=None,
                currency=None,
                unit=None,
                amount_type="status_only",
                data_status=NOT_AVAILABLE,
                source_id="industry_hard_status",
                source_url=sources[0]["url"] if sources else None,
                source_name="attempted_public_sources",
                record_key="status",
                evidence_grade=None,
                title=f"{field_id} unavailable",
                notes="无稳定免费公开连续序列；禁止用模型或行情代理填数",
                metadata={"attempted_sources": sources},
                fetched_at=now,
                is_mock=False,
            )
        )
    return rows


def compute_industry_hard(
    session: Session,
    as_of: date,
    *,
    lookback_days: int = 90,
) -> dict[str, int]:
    """Extract tender awards from stored docs + write NOT_AVAILABLE status rows.

    Also runs optical-metrics (800G quotes + CapEx) from stored SEC/IR/news docs.
    """
    start = as_of - timedelta(days=lookback_days)
    docs = list(
        session.scalars(
            select(RawDocumentRow).where(
                RawDocumentRow.source_id.like("%ccgp%"),
                RawDocumentRow.document_type == "tender",
            )
        ).all()
    )
    # Prefer docs in window when published_at is known; keep undated for parse attempt.
    windowed: list[RawDocumentRow] = []
    for d in docs:
        if d.published_at is None:
            windowed.append(d)
            continue
        day = d.published_at.date()
        if start <= day <= as_of:
            windowed.append(d)
    tender_obs = observations_from_tender_docs(windowed)
    # Optical 800G status is owned by optical_metrics.pipeline (avoid double write).
    status_obs = [
        o for o in status_rows_for_unavailable(as_of) if o.field_id != FIELD_OPTICAL_800G
    ]
    n_tender = upsert_industry_hard(session, tender_obs)
    n_status = upsert_industry_hard(session, status_obs)
    from indusradar.optical_metrics.pipeline import compute_optical_metrics

    optical = compute_optical_metrics(session, as_of, lookback_days=max(lookback_days, 120))
    return {
        "tender_docs_scanned": len(windowed),
        "tender_observations": len(tender_obs),
        "tender_written": n_tender,
        "status_written": n_status,
        "optical_quotes_parsed": int(optical.get("quotes_parsed") or 0),
        "optical_quotes_written": int(optical.get("quotes_written") or 0),
        "capex_written": int(optical.get("capex_written") or 0),
        "optical_hard_written": int(optical.get("hard_written") or 0),
    }


def tender_amount_slot(
    session: Session,
    *,
    start: date,
    end: date,
    field_id: str = FIELD_TENDER_AMOUNT,
) -> dict[str, Any]:
    """Aggregate award amounts in [start, end] for daily/weekly industry slots."""
    rows = list(
        session.scalars(
            select(IndustryHardObservationRow)
            .where(
                IndustryHardObservationRow.field_id == field_id,
                IndustryHardObservationRow.data_status == "available",
                IndustryHardObservationRow.value.is_not(None),
                IndustryHardObservationRow.observation_date >= start,
                IndustryHardObservationRow.observation_date <= end,
                IndustryHardObservationRow.amount_type.in_(("award", "contract")),
            )
            .order_by(IndustryHardObservationRow.observation_date.desc())
        ).all()
    )
    if not rows:
        return {
            "value": None,
            "status": NOT_AVAILABLE,
            "display": NOT_AVAILABLE_ZH,
            "field": field_id,
            "unit": "CNY",
            "currency": "CNY",
            "count": 0,
            "source_refs": [],
            "note": (
                "窗口内无解析到 CCGP 中标/成交金额；"
                "已尝试中国政府采购网关键词检索，不编造金额"
            ),
            "attempted_sources": [
                {
                    "name": "中国政府采购网",
                    "url": "https://www.ccgp.gov.cn/",
                    "note": "中标公告详情页可解析金额；预算/候选人不计入落地汇总",
                }
            ],
        }

    total = sum(float(r.value) for r in rows if r.value is not None)
    refs = []
    for r in rows[:8]:
        wan = (r.value or 0) / 10_000.0
        refs.append(
            {
                "date": r.observation_date.isoformat(),
                "amount_wan": round(wan, 4),
                "title": (r.title or "")[:120],
                "url": r.source_url,
                "evidence_grade": r.evidence_grade,
            }
        )
    display = (
        f"窗口合计中标/成交 {total / 10_000.0:.2f} 万元"
        f"（{len(rows)} 条 CCGP 公告，E1；口径=落地中标/合同，不含预算）"
    )
    return {
        "value": total,
        "status": "available",
        "display": display,
        "field": field_id,
        "unit": "CNY",
        "currency": "CNY",
        "count": len(rows),
        "amount_type": "award_sum",
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "source_refs": refs,
        "note": "金额由 Python 从政府采购中标公告解析并汇总，非模型估算",
    }


def hard_field_slot(
    session: Session,
    field_id: str,
    *,
    as_of: date | None = None,
) -> dict[str, Any]:
    """Slot for a single hard field — available row or NOT_AVAILABLE with attempts."""
    if field_id == FIELD_TENDER_AMOUNT:
        end = as_of or date.today()
        start = end - timedelta(days=7)
        return tender_amount_slot(session, start=start, end=end, field_id=field_id)

    if field_id == FIELD_OPTICAL_800G:
        from indusradar.db.models import CollectionQualityRunRow, OpticalPriceObservationRow

        qrow = session.scalar(
            select(OpticalPriceObservationRow)
            .where(
                OpticalPriceObservationRow.data_status == "available",
                OpticalPriceObservationRow.is_mock.is_(False),
            )
            .order_by(OpticalPriceObservationRow.quote_date.desc())
            .limit(1)
        )
        qmeta: dict[str, Any] = {}
        qrun = session.scalar(
            select(CollectionQualityRunRow)
            .where(CollectionQualityRunRow.pipeline == "optical_800g_quote")
            .order_by(CollectionQualityRunRow.fetched_at.desc())
            .limit(1)
        )
        if qrun:
            try:
                qmeta = json.loads(qrun.report_json or "{}")
            except json.JSONDecodeError:
                qmeta = {}
        extras = qmeta.get("extras") or {}
        if qrow is not None:
            has_series = qrow.price_change_pct is not None and qrow.previous_price is not None
            change_status = "CHANGED" if has_series else "UNDETERMINED"
            ch = (
                f" 较前值 {qrow.price_change_pct:+.2f}%"
                if has_series
                else "（无连续可比报价，不计算涨跌幅；change_status=UNDETERMINED）"
            )
            qtype = qrow.quote_type or qrow.channel
            region = qrow.region or "unknown"
            terms = qrow.trade_terms or "unknown"
            return {
                "value": qrow.price,
                "status": "available",
                "display": (
                    f"{qrow.product_spec} {qrow.price} {qrow.unit} "
                    f"({qtype}/{qrow.volume_bucket}/{terms}/{region}) "
                    f"@ {qrow.quote_date.isoformat()}"
                    f"{ch}"
                ),
                "field": field_id,
                "unit": qrow.unit,
                "currency": qrow.currency,
                "quote_date": qrow.quote_date.isoformat(),
                "quote_type": qtype,
                "quantity": qrow.quantity,
                "region": region,
                "trade_terms": terms,
                "source": qrow.source_id,
                "source_url": qrow.source_url,
                "product_spec": qrow.product_spec,
                "quote_quality": qrow.quote_quality,
                "price_change_pct": qrow.price_change_pct if has_series else None,
                "change_status": change_status,
                "document_id": qrow.document_id,
                "pages_scanned": extras.get("pages_scanned"),
                "numeric_quote_count": extras.get("numeric_quote_count"),
                "valid_quote_count": extras.get("valid_quote_count"),
                "note": qrow.notes,
                "quality": qmeta or None,
            }

    row = session.scalar(
        select(IndustryHardObservationRow)
        .where(
            IndustryHardObservationRow.field_id == field_id,
            IndustryHardObservationRow.data_status == "available",
            IndustryHardObservationRow.value.is_not(None),
        )
        .order_by(IndustryHardObservationRow.observation_date.desc())
        .limit(1)
    )
    if row is not None:
        return {
            "value": row.value,
            "status": "available",
            "display": (
                f"{row.value} {row.unit or ''} ({row.currency or ''}) "
                f"@ {row.observation_date.isoformat()} / {row.source_name or row.source_id}"
            ).strip(),
            "field": field_id,
            "unit": row.unit,
            "currency": row.currency,
            "quote_date": row.observation_date.isoformat(),
            "source": row.source_id,
            "source_url": row.source_url,
            "product_spec": row.product_spec,
            "quote_quality": row.quote_quality,
            "note": row.notes,
            "change_status": "UNDETERMINED",
        }

    status_row = session.scalar(
        select(IndustryHardObservationRow)
        .where(
            IndustryHardObservationRow.field_id == field_id,
            IndustryHardObservationRow.data_status == NOT_AVAILABLE,
        )
        .order_by(IndustryHardObservationRow.observation_date.desc())
        .limit(1)
    )
    attempted = ATTEMPTED_SOURCES.get(field_id, [])
    if status_row is not None:
        try:
            meta = json.loads(status_row.metadata_json or "{}")
            attempted = meta.get("attempted_sources") or attempted
        except json.JSONDecodeError:
            pass
    missing = None
    quality = None
    pages = numeric = valid = None
    if field_id == FIELD_OPTICAL_800G:
        from indusradar.db.models import CollectionQualityRunRow

        qrun = session.scalar(
            select(CollectionQualityRunRow)
            .where(CollectionQualityRunRow.pipeline == "optical_800g_quote")
            .order_by(CollectionQualityRunRow.fetched_at.desc())
            .limit(1)
        )
        if qrun:
            try:
                quality = json.loads(qrun.report_json or "{}")
            except json.JSONDecodeError:
                quality = {}
            missing = quality.get("missing_reason") or qrun.missing_reason
            extras = quality.get("extras") or {}
            pages = extras.get("pages_scanned")
            numeric = extras.get("numeric_quote_count")
            valid = extras.get("valid_quote_count")
        if status_row is not None:
            try:
                meta = json.loads(status_row.metadata_json or "{}")
                missing = missing or meta.get("missing_reason")
                pages = pages if pages is not None else meta.get("pages_scanned")
                numeric = numeric if numeric is not None else meta.get("numeric_quote_count")
                valid = valid if valid is not None else meta.get("valid_quote_count")
            except json.JSONDecodeError:
                pass
    coll = (quality or {}).get("collection_status") if isinstance(quality, dict) else None
    evidence = "NOT_FOUND" if coll == "COMPLETE" and (valid == 0 or valid is None) else "UNKNOWN"
    if pages and pages > 0 and (valid == 0 or valid is None):
        evidence = "NOT_FOUND" if coll == "COMPLETE" else "UNKNOWN"
    return {
        "value": None,
        "status": NOT_AVAILABLE,
        "data_status": NOT_AVAILABLE,
        "collection_status": coll or "UNKNOWN",
        "evidence_status": evidence,
        "display": NOT_AVAILABLE_ZH,
        "field": field_id,
        "note": missing or "无结构化公开报价/披露入库，禁止用模型编造；采集成功≠存在有效报价",
        "missing_reason": missing,
        "pages_scanned": pages,
        "numeric_quote_count": numeric,
        "valid_quote_count": valid,
        "change_status": "UNDETERMINED",
        "attempted_sources": attempted,
        "quality": quality,
    }
