"""Compute optical quotes + CapEx from stored documents; emit quality reports."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from indusradar.db.models import RawDocumentRow
from indusradar.industry_hard import (
    FIELD_OPTICAL_800G,
    IndustryHardObservation,
    upsert_industry_hard,
)
from indusradar.optical_metrics.capex_backfill import backfill_capex_from_documents
from indusradar.optical_metrics.capex_calc import (
    extract_capex_from_text,
    reclassify_existing_capex_rows,
    upsert_capex_rows,
)
from indusradar.optical_metrics.config import load_optical_metrics_config
from indusradar.optical_metrics.quality import (
    QualityReport,
    persist_quality_run,
    source_health_snapshot,
)
from indusradar.optical_metrics.quote_calc import (
    ParsedQuote,
    parse_optical_quotes_from_text,
    upsert_optical_prices,
)
from indusradar.reports.status import NOT_AVAILABLE


def compute_optical_metrics(
    session: Session,
    as_of: date,
    *,
    lookback_days: int = 120,
) -> dict[str, Any]:
    """Scan raw_documents for 800G quotes and CapEx; persist observations + quality."""
    cfg = load_optical_metrics_config()
    start = as_of - timedelta(days=lookback_days)
    now = datetime.now(timezone.utc)
    # Round-4: relabel historical CapEx semantics without deleting excerpts.
    reclassify_existing_capex_rows(session)
    # Round-6: backfill VERIFIED cash CapEx from stored SEC/IR bodies.
    backfill_stats = backfill_capex_from_documents(session)
    quote_expected = list(cfg.quote.expected_sources)
    quote_ok, quote_fail, quote_coll = source_health_snapshot(session, quote_expected)
    capex_expected = list(cfg.capex.expected_sources)
    capex_ok, capex_fail, capex_coll = source_health_snapshot(session, capex_expected)

    docs = list(
        session.scalars(
            select(RawDocumentRow).where(
                or_(
                    RawDocumentRow.source_id.in_(
                        ["sec_edgar", "company_ir", "optical_quote", "rss_news"]
                    ),
                    RawDocumentRow.source_id.like("rss%"),
                    RawDocumentRow.source_id.like("sec%"),
                    RawDocumentRow.source_id.like("company_ir%"),
                )
            )
        ).all()
    )
    windowed: list[RawDocumentRow] = []
    for d in docs:
        day = None
        if d.published_at is not None:
            day = d.published_at.date()
        elif d.fetched_at is not None:
            day = d.fetched_at.date()
        if day is None or start <= day <= as_of:
            windowed.append(d)

    # pages_scanned: optical_quote docs + pages that mention product hints
    optical_pages = [d for d in windowed if (d.source_id or "") == "optical_quote"]
    pages_scanned = len(optical_pages) if optical_pages else len(
        [d for d in windowed if any(h.lower() in (d.content or d.summary or d.title or "").lower()
                                   for h in cfg.quote.product_hints)]
    )

    quotes: list[ParsedQuote] = []
    numeric_quote_count = 0
    rejected_quotes = 0
    capex_n = 0
    capex_rejected = 0
    tickers = {c.ticker.upper(): c.name for c in cfg.capex.companies}
    doc_hashes = {d.content_hash for d in windowed if d.content_hash}

    for doc in windowed:
        text = "\n".join(x for x in (doc.title, doc.content or doc.summary or "") if x)
        pub = doc.published_at.date() if doc.published_at else as_of
        doc_id = doc.content_hash or ""
        parsed_q = parse_optical_quotes_from_text(
            text,
            quote_date=pub,
            source_id=doc.source_id or "unknown",
            document_id=doc_id,
            source_url=doc.url,
            cfg=cfg,
            is_mock=bool(doc.is_mock),
        )
        # Count numeric-looking 800G mentions even if rejected by filters is hard;
        # treat successful parses as numeric+valid.
        numeric_quote_count += len(parsed_q)
        quotes.extend(parsed_q)

        sid = (doc.source_id or "").lower()
        if "sec" not in sid and "company_ir" not in sid:
            continue
        meta: dict[str, Any] = {}
        try:
            meta = json.loads(doc.raw_metadata_json or "{}")
        except json.JSONDecodeError:
            meta = {}
        ticker = str(meta.get("ticker") or "").upper()
        if not ticker:
            for t in tickers:
                if t in (doc.title or "").upper():
                    ticker = t
                    break
        if ticker not in tickers:
            continue
        parsed, rejected = extract_capex_from_text(
            text,
            ticker=ticker,
            company=tickers.get(ticker),
            source_id=doc.source_id or "sec_edgar",
            document_id=doc_id,
            source_url=doc.url,
            period_fallback=f"FY{pub.year}",
            evidence_grade="E1" if "sec" in sid else "E2",
            is_mock=bool(doc.is_mock),
            guidance_as_of=pub,
        )
        capex_rejected += rejected
        capex_n += upsert_capex_rows(
            session, parsed, methodology_version=cfg.methodology_version
        )

    valid_quote_count = len(quotes)
    quote_written = upsert_optical_prices(
        session, quotes, methodology_version=cfg.methodology_version
    )

    hard_rows: list[IndustryHardObservation] = []
    quote_collection_ok = quote_coll in {"COMPLETE", "PARTIAL"} and (
        pages_scanned > 0 or "optical_quote" in quote_ok
    )
    missing_reason = None
    if quotes:
        from indusradar.optical_metrics.quote_calc import comparable_group_key, group_quote_stats

        by_day = sorted(quotes, key=lambda q: q.quote_date, reverse=True)
        latest_day = by_day[0].quote_date
        day_quotes = [q for q in by_day if q.quote_date == latest_day]
        # One hard row per comparable group — never cross-average trade terms/region.
        groups = group_quote_stats(day_quotes)
        # Prefer largest group for the primary industry_hard mirror; keep others in metadata.
        groups_sorted = sorted(groups, key=lambda g: g["n"], reverse=True)
        g0 = groups_sorted[0]
        q0 = next(
            q
            for q in day_quotes
            if comparable_group_key(q)
            == (
                g0["product_spec"],
                g0["channel"],
                g0["volume_bucket"],
                g0["currency"],
                g0["region"],
                g0["trade_terms"],
            )
        )
        hard_rows.append(
            IndustryHardObservation(
                field_id=FIELD_OPTICAL_800G,
                observation_date=latest_day,
                product_spec=q0.product_spec,
                value=g0["median"],
                currency=q0.currency,
                unit="USD/module",
                amount_type="quote",
                data_status="available",
                quote_quality=q0.quote_quality,
                source_id=q0.source_id,
                source_url=q0.source_url,
                source_name=q0.source_id,
                record_key=(
                    f"{q0.product_spec}:{q0.channel}:{q0.trade_terms}:"
                    f"{q0.region}:{latest_day.isoformat()}"
                ),
                evidence_grade="E3",
                title=(
                    f"800G public quote median group n={g0['n']} "
                    f"({q0.trade_terms}/{q0.region})"
                ),
                notes="无连续可比序列时不计算涨跌幅；不同交易条件禁止比较",
                metadata={
                    "n": g0["n"],
                    "min": g0["min"],
                    "max": g0["max"],
                    "median": g0["median"],
                    "quote_type": q0.quote_type,
                    "region": q0.region,
                    "trade_terms": q0.trade_terms,
                    "quantity": q0.quantity,
                    "group_count": len(groups_sorted),
                    "groups": groups_sorted[:8],
                    "pages_scanned": pages_scanned,
                    "numeric_quote_count": numeric_quote_count,
                    "valid_quote_count": valid_quote_count,
                    "quote_collection_ok": quote_collection_ok,
                    "document_ids": [q.document_id for q in day_quotes if q.document_id],
                },
                fetched_at=now,
                is_mock=any(q.is_mock for q in day_quotes),
            )
        )
        quote_data_status = "available"
    else:
        attempted = [
            {"name": s.name, "url": s.url, "note": s.note}
            for s in cfg.quote.attempted_sources
        ]
        if quote_coll == "ERROR":
            quote_data_status = "ERROR"
            missing_reason = "报价相关源全部失败，采集未成功"
        elif pages_scanned > 0 and valid_quote_count == 0:
            quote_data_status = NOT_AVAILABLE
            missing_reason = (
                f"报价采集成功（pages_scanned={pages_scanned}）但有效报价获取失败："
                f"numeric_quote_count={numeric_quote_count}, valid_quote_count=0；"
                "公开页无明确 ASP/报价数字，禁止编造涨跌幅"
            )
        elif pages_scanned == 0:
            quote_data_status = NOT_AVAILABLE
            missing_reason = (
                "无扫描页/无 800G 相关文档落入窗口；"
                "区分：采集失败见 collection_status，此处为无有效报价"
            )
        else:
            quote_data_status = NOT_AVAILABLE
            missing_reason = "无有效可比 800G 报价入库"
        hard_rows.append(
            IndustryHardObservation(
                field_id=FIELD_OPTICAL_800G,
                observation_date=as_of,
                value=None,
                currency=None,
                unit=None,
                amount_type="status_only",
                data_status=NOT_AVAILABLE,
                source_id="optical_quote_status",
                source_url=attempted[0]["url"] if attempted else None,
                source_name="attempted_public_sources",
                record_key="status",
                title="optical_800g_quote unavailable",
                notes=missing_reason,
                metadata={
                    "attempted_sources": attempted,
                    "pages_scanned": pages_scanned,
                    "numeric_quote_count": numeric_quote_count,
                    "valid_quote_count": valid_quote_count,
                    "quote_collection_ok": quote_collection_ok,
                    "missing_reason": missing_reason,
                },
                fetched_at=now,
                is_mock=False,
            )
        )

    hard_written = upsert_industry_hard(session, hard_rows)

    quote_report = QualityReport(
        pipeline="optical_800g_quote",
        as_of=as_of.isoformat(),
        sources_expected=quote_expected,
        sources_succeeded=quote_ok,
        sources_failed=quote_fail,
        documents_collected=len(windowed),
        documents_after_dedup=len(doc_hashes),
        records_parsed=valid_quote_count,
        records_rejected=rejected_quotes,
        data_status=quote_data_status,
        collection_status=quote_coll,
        missing_reason=missing_reason,
        extras={
            "pages_scanned": pages_scanned,
            "numeric_quote_count": numeric_quote_count,
            "valid_quote_count": valid_quote_count,
            "quote_collection_ok": quote_collection_ok,
        },
    )
    persist_quality_run(session, quote_report)

    capex_report = QualityReport(
        pipeline="capex_extract",
        as_of=as_of.isoformat(),
        sources_expected=capex_expected,
        sources_succeeded=capex_ok,
        sources_failed=capex_fail,
        documents_collected=len(
            [d for d in windowed if "sec" in (d.source_id or "") or "company_ir" in (d.source_id or "")]
        ),
        documents_after_dedup=0,
        records_parsed=capex_n,
        records_rejected=capex_rejected,
        data_status="available" if capex_n else "NOT_AVAILABLE",
        collection_status=capex_coll,
        missing_reason=None if capex_n else "无带明确 million/billion 的 CapEx 抽取结果",
    )
    persist_quality_run(session, capex_report)

    return {
        "docs_scanned": len(windowed),
        "pages_scanned": pages_scanned,
        "numeric_quote_count": numeric_quote_count,
        "valid_quote_count": valid_quote_count,
        "quotes_parsed": len(quotes),
        "quotes_written": quote_written,
        "capex_written": capex_n,
        "capex_rejected": capex_rejected,
        "capex_backfill": backfill_stats,
        "hard_written": hard_written,
        "quote_quality": quote_report.to_dict(),
        "capex_quality": capex_report.to_dict(),
    }
