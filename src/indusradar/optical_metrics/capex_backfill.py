"""Backfill cash CapEx / guidance / auxiliaries from stored SEC document text.

Round-6: only promote to VERIFIED when the sentence is explicit cash CapEx with
scale + period. Never invent numbers. Never mix AP/lease/depreciation into cash.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from indusradar.db.models import CapexObservationRow, RawDocumentRow
from indusradar.optical_metrics.capex_calc import ParsedCapex, upsert_capex_rows
from indusradar.optical_metrics.capex_periods import (
    PERIOD_ANNUAL,
    PERIOD_GUIDANCE,
    PERIOD_QUARTER,
    PERIOD_YTD,
    ParsedPeriod,
    parse_period_from_text,
)
from indusradar.optical_metrics.capex_semantics import (
    ACCOUNT_CASH_CAPEX,
    ACCOUNT_DEPRECIATION,
    ACCOUNT_GUIDANCE,
    ACCOUNT_LEASE_ADDITIONS,
    ACCOUNT_OTHER,
    ACCOUNT_PPE_AP,
    INVALID,
    UNVERIFIED,
    VERIFIED,
    classify_capex_window,
)
from indusradar.optical_metrics.config import load_optical_metrics_config

# Explicit cash CapEx pair: "... were $A billion and $B billion during Q3 2025 and Q3 2026"
_CASH_PAIR = re.compile(
    r"[Cc]ash\s+capital\s+expenditures?\s+were\s+"
    r"\$\s*(?P<a>\d{1,3}(?:,\d{3})*(?:\.\d+)?)\s*(?P<a_scale>billion|million)\b"
    r"[^\$]{0,40}"
    r"\$\s*(?P<b>\d{1,3}(?:,\d{3})*(?:\.\d+)?)\s*(?P<b_scale>billion|million)\b"
    r"(?P<tail>.{0,160})",
    re.IGNORECASE,
)
_CASH_YTD_PAIR = re.compile(
    r"[Cc]ash\s+capital\s+expenditures?\s+were\s+"
    r"\$\s*(?P<a>\d{1,3}(?:,\d{3})*(?:\.\d+)?)\s*(?P<a_scale>billion|million)\b"
    r"[^\$]{0,40}"
    r"\$\s*(?P<b>\d{1,3}(?:,\d{3})*(?:\.\d+)?)\s*(?P<b_scale>billion|million)\b"
    r"[^.]{0,40}"
    r"(?:for\s+the\s+)?(?P<span>nine|six|three)\s+months\s+ended\s+"
    r"(?P<mon>January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(?P<day>\d{1,2}),?\s+(?P<y1>20\d{2})\s+and\s+(?P<y2>20\d{2})",
    re.IGNORECASE,
)
# Continuation ONLY immediately after a cash CapEx sentence (must keep cash context).
_CASH_YTD_CONT = re.compile(
    r"[Cc]ash\s+capital\s+expenditures?\s+were\s+"
    r"\$\s*(?P<q_a>\d{1,3}(?:,\d{3})*(?:\.\d+)?)\s*(?P<q_a_scale>billion|million)\b"
    r"[^\$]{0,40}"
    r"\$\s*(?P<q_b>\d{1,3}(?:,\d{3})*(?:\.\d+)?)\s*(?P<q_b_scale>billion|million)\b"
    r"[^,]{0,80},\s*and\s+"
    r"\$\s*(?P<a>\d{1,3}(?:,\d{3})*(?:\.\d+)?)\s*(?P<a_scale>billion|million)\b"
    r"[^\$]{0,40}"
    r"\$\s*(?P<b>\d{1,3}(?:,\d{3})*(?:\.\d+)?)\s*(?P<b_scale>billion|million)\b"
    r"[^.]{0,40}"
    r"(?:for\s+the\s+)?(?P<span>nine|six)\s+months\s+ended\s+"
    r"(?P<mon>January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(?P<day>\d{1,2}),?\s+(?P<y1>20\d{2})\s+and\s+(?P<y2>20\d{2})",
    re.IGNORECASE,
)
_GUIDANCE_EXPECT = re.compile(
    r"[Ww]e\s+expect\s+cash\s+capital\s+expenditures?.{0,120}",
    re.IGNORECASE,
)
_LEASE_PAIR = re.compile(
    r"[Pp]roperty\s+and\s+equipment\s+acquired\s+under\s+finance\s+leases\s+was\s+"
    r"\$\s*(?P<a>\d{1,3}(?:,\d{3})*(?:\.\d+)?)\s*(?P<a_scale>billion|million)\b"
    r"[^\$]{0,40}"
    r"\$\s*(?P<b>\d{1,3}(?:,\d{3})*(?:\.\d+)?)\s*(?P<b_scale>billion|million)\b"
    r"(?P<tail>.{0,120})",
    re.IGNORECASE,
)
# Cash-flow statement: Purchases/Additions of/to property and equipment (A) (B).
_PPE_CF = re.compile(
    r"(?:[Pp]urchases\s+of|[Aa]dditions\s+to)\s+property\s+and\s+equipment\s*"
    r"\(\s*(?P<a>[\d,]+)\s*\)\s*\(\s*(?P<b>[\d,]+)\s*\)",
    re.IGNORECASE,
)
_CF_PERIOD_HEADER = re.compile(
    r"(?P<span>Three|Six|Nine|Twelve)\s+Months\s+Ended\s+"
    r"(?P<mon>January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(?P<day>\d{1,2}),?\s+(?P<y1>20\d{2})\s+(?P<y2>20\d{2})",
    re.IGNORECASE,
)
_CF_YEARS_HEADER = re.compile(
    r"(?:Years?|Year)\s+Ended\s+"
    r"(?P<mon>January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(?P<day>\d{1,2}),?\s+(?P<y1>20\d{2})\s+(?P<y2>20\d{2})",
    re.IGNORECASE,
)
_TABLE_MILLIONS = re.compile(r"\(\s*[Ii]n\s+millions\b", re.IGNORECASE)
# META-style hybrid CapEx (includes finance-lease principal) — not pure cash.
_META_INCL_LEASE = re.compile(
    r"[Cc]apital\s+expenditures,\s+including\s+principal\s+payments\s+on\s+finance\s+leases,\s+"
    r"were\s+\$?\s*(?P<num>\d{1,3}(?:,\d{3})*(?:\.\d+)?)\s*(?:&#160;|\s)*(?P<scale>billion|million)\b"
    r"[^.]{0,40}for\s+the\s+(?P<span>three|six|nine)\s+months\s+ended\s+"
    r"(?P<mon>January|February|March|April|May|June|July|August|September|October|November|December)"
    r"(?:\s|&#160;)+(?P<day>\d{1,2}),?\s*(?:&#160;)?\s*(?P<year>20\d{2})",
    re.IGNORECASE,
)
_DEP_PAIR = re.compile(
    r"[Dd]epreciation\s+on\s+property\s+and\s+equipment\s+was\s+"
    r"\$\s*(?P<a>\d{1,3}(?:,\d{3})*(?:\.\d+)?)\s*(?P<a_scale>billion|million)\b"
    r"[^\$]{0,40}"
    r"\$\s*(?P<b>\d{1,3}(?:,\d{3})*(?:\.\d+)?)\s*(?P<b_scale>billion|million)\b"
    r"[^.]{0,60}(?P<y1>20\d{2})\s+and\s+(?P<y2>20\d{2})",
    re.IGNORECASE,
)

_QN_IN_TAIL = re.compile(
    r"during\s+Q(?P<q>[1-4])\s*(?P<y1>20\d{2})\s+and\s+Q(?P<q2>[1-4])\s*(?P<y2>20\d{2})",
    re.I,
)


def _to_bn(num: float, scale: str) -> float:
    return num / 1000.0 if scale.lower().startswith("million") else num


def _parse_num(s: str) -> float:
    return float(s.replace(",", ""))


@dataclass
class BackfillStats:
    docs_scanned: int = 0
    rows_extracted: int = 0
    rows_written: int = 0
    by_ticker: dict[str, int] | None = None
    by_account: dict[str, int] | None = None
    by_verification: dict[str, int] | None = None


def _mk_row(
    *,
    ticker: str,
    company: str | None,
    period: ParsedPeriod,
    num: float,
    scale: str,
    account_type: str,
    label: str,
    verification: str,
    excerpt: str,
    source_id: str,
    document_id: str,
    source_url: str | None,
    definition: str,
    metric_kind: str,
    leases: str = "unknown",
    guidance_as_of=None,
) -> ParsedCapex:
    value = _to_bn(num, scale)
    # Map period_type storage to existing slot vocabulary (quarter|annual|unknown|ytd)
    ptype_map = {
        PERIOD_QUARTER: "quarter",
        PERIOD_YTD: "ytd",
        PERIOD_GUIDANCE: "guidance",
        "ANNUAL": "annual",
        "UNKNOWN": "unknown",
    }
    return ParsedCapex(
        ticker=ticker.upper(),
        company=company,
        period=period.period_key,
        period_type=ptype_map.get(period.period_type, "unknown"),
        fiscal_period=period.period_key,
        metric_kind=metric_kind,
        value=value,
        unit="USD_billions",
        currency="USD",
        reported_value=num,
        reported_unit=f"USD_{scale.lower()}",
        capex_definition=definition,
        includes_finance_leases=leases,
        management_guidance=excerpt[:500] if account_type == ACCOUNT_GUIDANCE else None,
        source_id=source_id,
        document_id=document_id,
        source_url=source_url,
        evidence_grade="E1",
        excerpt=excerpt[:500],
        source_excerpt=excerpt[:500],
        extraction_method="backfill_cash_capex_v1",
        data_status="available",
        change_status="UNDETERMINED",
        is_mock=False,
        account_label_raw=label,
        account_type=account_type,
        verification_status=verification,
        evidence_status="AVAILABLE" if verification != INVALID else "CONFLICTED",
        guidance_as_of=guidance_as_of if account_type == ACCOUNT_GUIDANCE else None,
    )


def extract_cash_capex_sentences(
    text: str,
    *,
    ticker: str,
    company: str | None,
    source_id: str,
    document_id: str,
    source_url: str | None,
    definition: str,
    guidance_as_of=None,
) -> list[ParsedCapex]:
    """Extract only high-confidence cash CapEx (and clear auxiliaries) from text."""
    if not text:
        return []
    out: list[ParsedCapex] = []

    # --- Cash CapEx quarterly pairs ---
    for m in _CASH_PAIR.finditer(text):
        window = text[max(0, m.start() - 40) : m.end()]
        if classify_capex_window(window).account_type != ACCOUNT_CASH_CAPEX:
            # Still allow if explicit cash phrase present
            if "cash capital expenditure" not in window.lower():
                continue
        tail = m.group("tail") or ""
        qn = _QN_IN_TAIL.search(tail)
        if not qn:
            # May be YTD clause handled below
            continue
        q = int(qn.group("q"))
        y1, y2 = int(qn.group("y1")), int(qn.group("y2"))
        a = _parse_num(m.group("a"))
        b = _parse_num(m.group("b"))
        # Convention in AMZN prose: first amount = earlier year, second = later year
        out.append(
            _mk_row(
                ticker=ticker,
                company=company,
                period=ParsedPeriod(f"{y1}Q{q}", PERIOD_QUARTER, raw=qn.group(0)),
                num=a,
                scale=m.group("a_scale"),
                account_type=ACCOUNT_CASH_CAPEX,
                label="cash capital expenditures",
                verification=VERIFIED,
                excerpt=window.strip()[:500],
                source_id=source_id,
                document_id=document_id,
                source_url=source_url,
                definition=definition,
                metric_kind="total_capex",
                leases="no",
            )
        )
        out.append(
            _mk_row(
                ticker=ticker,
                company=company,
                period=ParsedPeriod(f"{y2}Q{q}", PERIOD_QUARTER, raw=qn.group(0)),
                num=b,
                scale=m.group("b_scale"),
                account_type=ACCOUNT_CASH_CAPEX,
                label="cash capital expenditures",
                verification=VERIFIED,
                excerpt=window.strip()[:500],
                source_id=source_id,
                document_id=document_id,
                source_url=source_url,
                definition=definition,
                metric_kind="total_capex",
                leases="no",
            )
        )

    def _emit_ytd_pair(m: re.Match[str]) -> None:
        from indusradar.optical_metrics.capex_periods import _month_num

        mon = _month_num(m.group("mon"))
        if not mon:
            return
        y1, y2 = int(m.group("y1")), int(m.group("y2"))
        a = _parse_num(m.group("a"))
        b = _parse_num(m.group("b"))
        excerpt = m.group(0)[:500]
        for year, num, scale in (
            (y1, a, m.group("a_scale")),
            (y2, b, m.group("b_scale")),
        ):
            out.append(
                _mk_row(
                    ticker=ticker,
                    company=company,
                    period=ParsedPeriod(
                        f"{year}YTD{mon}",
                        PERIOD_YTD,
                        end_date=f"{year:04d}-{mon:02d}-{int(m.group('day')):02d}",
                        start_date=f"{year:04d}-01-01",
                        raw=m.group(0)[:80],
                    ),
                    num=num,
                    scale=scale,
                    account_type=ACCOUNT_CASH_CAPEX,
                    label="cash capital expenditures",
                    verification=VERIFIED,
                    excerpt=excerpt,
                    source_id=source_id,
                    document_id=document_id,
                    source_url=source_url,
                    definition=definition,
                    metric_kind="total_capex",
                    leases="no",
                )
            )

    for m in _CASH_YTD_PAIR.finditer(text):
        _emit_ytd_pair(m)
    # Prefer the tighter cash+YTD continuation (includes quarterly preamble) so we
    # do not double-count the same YTD pair from _CASH_YTD_PAIR when both fire.
    seen_ytd = {(r.period, float(r.value or 0)) for r in out if r.period_type == "ytd"}
    for m in _CASH_YTD_CONT.finditer(text):
        before = len(out)
        _emit_ytd_pair(m)
        # Drop duplicates just appended
        new_rows = out[before:]
        keep: list[ParsedCapex] = []
        for r in new_rows:
            key = (r.period, float(r.value or 0))
            if key in seen_ytd:
                continue
            seen_ytd.add(key)
            keep.append(r)
        del out[before:]
        out.extend(keep)

    # --- Guidance (store separately, UNVERIFIED unless explicit cash + expect) ---
    for m in _GUIDANCE_EXPECT.finditer(text):
        excerpt = m.group(0)[:500]
        period = parse_period_from_text(excerpt, guidance=True)
        # No numeric parse forced — skip if no $ amount
        am = re.search(
            r"\$\s*(\d{1,3}(?:,\d{3})*(?:\.\d+)?)\s*(billion|million)",
            excerpt,
            re.I,
        )
        if not am:
            continue
        out.append(
            _mk_row(
                ticker=ticker,
                company=company,
                period=period,
                num=_parse_num(am.group(1)),
                scale=am.group(2),
                account_type=ACCOUNT_GUIDANCE,
                label="cash capital expenditures guidance",
                verification=UNVERIFIED,
                excerpt=excerpt,
                source_id=source_id,
                document_id=document_id,
                source_url=source_url,
                definition=definition,
                metric_kind="guidance_total",
                leases="unknown",
                guidance_as_of=guidance_as_of,
            )
        )

    # --- Lease additions (auxiliary, INVALID as cash) ---
    for m in _LEASE_PAIR.finditer(text):
        tail = m.group("tail") or ""
        qn = _QN_IN_TAIL.search(tail)
        if not qn:
            continue
        q = int(qn.group("q"))
        y1, y2 = int(qn.group("y1")), int(qn.group("y2"))
        excerpt = m.group(0)[:500]
        for year, num, scale in (
            (y1, _parse_num(m.group("a")), m.group("a_scale")),
            (y2, _parse_num(m.group("b")), m.group("b_scale")),
        ):
            out.append(
                _mk_row(
                    ticker=ticker,
                    company=company,
                    period=ParsedPeriod(f"{year}Q{q}", PERIOD_QUARTER, raw=qn.group(0)),
                    num=num,
                    scale=scale,
                    account_type=ACCOUNT_LEASE_ADDITIONS,
                    label="PPE acquired under finance leases",
                    verification=INVALID,
                    excerpt=excerpt,
                    source_id=source_id,
                    document_id=document_id,
                    source_url=source_url,
                    definition=definition,
                    metric_kind="lease_additions",
                    leases="yes",
                )
            )

    # --- Cash-flow PPE purchases (millions) with explicit year column order ---
    for m in _PPE_CF.finditer(text):
        # Reject AP footnotes near the amount (not the operating CF "Accounts payable" line).
        near = text[max(0, m.start() - 80) : m.end() + 120].lower()
        if "remaining in accounts payable" in near or "in accounts payable were" in near:
            continue
        # Nearest cash-flow period header within ±8KB (META excerpts sometimes
        # place the investing block before the titled CASH FLOWS header).
        win_lo = max(0, m.start() - 8000)
        win_hi = min(len(text), m.end() + 8000)
        window = text[win_lo:win_hi]
        if not _TABLE_MILLIONS.search(window):
            continue
        hdr = None
        hdr_abs = None
        best_dist = 10**9
        for cre in (_CF_PERIOD_HEADER, _CF_YEARS_HEADER):
            for hm in cre.finditer(window):
                abs_pos = win_lo + hm.start()
                dist = abs(abs_pos - m.start())
                if dist < best_dist:
                    best_dist = dist
                    hdr = hm
                    hdr_abs = abs_pos
        if not hdr or best_dist > 8000:
            continue
        # Require millions scale between header and PPE (same statement).
        between_lo = min(hdr_abs, m.start())
        between_hi = max(hdr_abs + len(hdr.group(0)), m.end())
        if not _TABLE_MILLIONS.search(text[max(0, between_lo - 200) : between_hi + 200]):
            # Still accept if millions appears anywhere in the ±8KB window near CASH FLOWS.
            near_hdr = text[max(0, hdr_abs - 120) : hdr_abs + 80]
            if not _TABLE_MILLIONS.search(near_hdr):
                continue
        from indusradar.optical_metrics.capex_periods import _month_num, _quarter_from_month

        mon = _month_num(hdr.group("mon"))
        if not mon:
            continue
        y1, y2 = int(hdr.group("y1")), int(hdr.group("y2"))
        a = _parse_num(m.group("a"))
        b = _parse_num(m.group("b"))
        day = int(hdr.group("day"))
        excerpt = (hdr.group(0) + " … " + m.group(0))[:500]
        span = (hdr.groupdict().get("span") or "year").lower()
        for year, num in ((y1, a), (y2, b)):
            end = f"{year:04d}-{mon:02d}-{day:02d}"
            if span == "three":
                period = ParsedPeriod(
                    f"{year}Q{_quarter_from_month(mon)}",
                    PERIOD_QUARTER,
                    end_date=end,
                    raw=hdr.group(0),
                )
            elif span in {"six", "nine", "twelve"}:
                period = ParsedPeriod(
                    f"{year}YTD{mon}",
                    PERIOD_YTD,
                    end_date=end,
                    start_date=f"{year:04d}-01-01",
                    raw=hdr.group(0),
                )
            else:
                period = ParsedPeriod(
                    f"FY{year}",
                    PERIOD_ANNUAL,
                    end_date=end,
                    raw=hdr.group(0),
                )
            out.append(
                _mk_row(
                    ticker=ticker,
                    company=company,
                    period=period,
                    num=num,
                    scale="million",
                    account_type=ACCOUNT_CASH_CAPEX,
                    label="purchases of property and equipment (cash flow)",
                    verification=VERIFIED,
                    excerpt=excerpt,
                    source_id=source_id,
                    document_id=document_id,
                    source_url=source_url,
                    definition="cash purchases of PPE from consolidated cash flow statement",
                    metric_kind="total_capex",
                    leases="no",
                )
            )

    # --- META-style CapEx including lease principal (not pure cash) ---
    for m in _META_INCL_LEASE.finditer(text):
        from indusradar.optical_metrics.capex_periods import _month_num, _quarter_from_month

        mon = _month_num(m.group("mon"))
        if not mon:
            continue
        year = int(m.group("year"))
        day = int(m.group("day"))
        span = m.group("span").lower()
        end = f"{year:04d}-{mon:02d}-{day:02d}"
        if span == "three":
            period = ParsedPeriod(
                f"{year}Q{_quarter_from_month(mon)}",
                PERIOD_QUARTER,
                end_date=end,
                raw=m.group(0)[:80],
            )
        else:
            period = ParsedPeriod(
                f"{year}YTD{mon}",
                PERIOD_YTD,
                end_date=end,
                start_date=f"{year:04d}-01-01",
                raw=m.group(0)[:80],
            )
        out.append(
            _mk_row(
                ticker=ticker,
                company=company,
                period=period,
                num=_parse_num(m.group("num")),
                scale=m.group("scale"),
                account_type=ACCOUNT_OTHER,
                label="capex including finance lease principal",
                verification=UNVERIFIED,
                excerpt=m.group(0)[:500],
                source_id=source_id,
                document_id=document_id,
                source_url=source_url,
                definition="capex including principal payments on finance leases (not pure cash CapEx)",
                metric_kind="other_capex_related",
                leases="yes",
            )
        )

    # --- Depreciation (auxiliary) ---
    for m in _DEP_PAIR.finditer(text):
        excerpt = m.group(0)[:500]
        y1, y2 = int(m.group("y1")), int(m.group("y2"))
        for year, num, scale in (
            (y1, _parse_num(m.group("a")), m.group("a_scale")),
            (y2, _parse_num(m.group("b")), m.group("b_scale")),
        ):
            out.append(
                _mk_row(
                    ticker=ticker,
                    company=company,
                    period=ParsedPeriod(f"FY{year}", PERIOD_ANNUAL, raw=m.group(0)[:60]),
                    num=num,
                    scale=scale,
                    account_type=ACCOUNT_DEPRECIATION,
                    label="depreciation on property and equipment",
                    verification=INVALID,
                    excerpt=excerpt,
                    source_id=source_id,
                    document_id=document_id,
                    source_url=source_url,
                    definition=definition,
                    metric_kind="depreciation_expense",
                    leases="unknown",
                )
            )

    return out


def backfill_capex_from_documents(
    session: Session,
    *,
    tickers: list[str] | None = None,
) -> dict[str, Any]:
    """Scan stored SEC/IR docs and upsert classified CapEx rows."""
    cfg = load_optical_metrics_config()
    companies = {c.ticker.upper(): c.name for c in cfg.capex.companies}
    want = [t.upper() for t in (tickers or list(companies.keys()))]
    definition = cfg.capex.default_definition

    docs = list(
        session.scalars(
            select(RawDocumentRow).where(
                RawDocumentRow.is_mock.is_(False),
                or_(
                    RawDocumentRow.source_id.like("sec%"),
                    RawDocumentRow.source_id.like("company_ir%"),
                ),
            )
        ).all()
    )
    stats = BackfillStats(by_ticker={}, by_account={}, by_verification={})
    all_rows: list[ParsedCapex] = []

    for doc in docs:
        text = doc.content or ""
        if len(text) < 200:
            continue
        meta: dict[str, Any] = {}
        try:
            meta = json.loads(doc.raw_metadata_json or "{}")
        except json.JSONDecodeError:
            meta = {}
        ticker = str(meta.get("ticker") or "").upper()
        if not ticker:
            title = (doc.title or "").upper()
            for t in want:
                if t in title:
                    ticker = t
                    break
        if ticker not in want:
            continue
        stats.docs_scanned += 1
        as_of = None
        if doc.published_at is not None:
            as_of = doc.published_at.date()
        elif doc.fetched_at is not None:
            as_of = doc.fetched_at.date()
        rows = extract_cash_capex_sentences(
            text,
            ticker=ticker,
            company=companies.get(ticker),
            source_id=doc.source_id or "sec_edgar",
            document_id=doc.content_hash or "",
            source_url=doc.url,
            definition=definition,
            guidance_as_of=as_of,
        )
        stats.rows_extracted += len(rows)
        all_rows.extend(rows)

    # Dedup cash/lease by (ticker, period, account_type); guidance keeps every document_id.
    def _rank(r: ParsedCapex) -> tuple[int, int, float]:
        v_rank = {VERIFIED: 2, UNVERIFIED: 1, INVALID: 0}.get(r.verification_status, 0)
        prose = 1 if "cash capital expenditure" in (r.account_label_raw or "").lower() or (
            "cash capital expenditure" in (r.source_excerpt or "").lower()
        ) else 0
        return (v_rank, prose, abs(float(r.value or 0)))

    best: dict[tuple, ParsedCapex] = {}
    for r in all_rows:
        if r.account_type == ACCOUNT_GUIDANCE:
            key = (r.ticker, r.period, r.account_type, r.document_id or "")
        else:
            key = (r.ticker, r.period, r.account_type)
        prev = best.get(key)
        if prev is None or _rank(r) >= _rank(prev):
            best[key] = r
    deduped = list(best.values())
    written = upsert_capex_rows(
        session, deduped, methodology_version=cfg.methodology_version
    )
    stats.rows_written = written
    for r in deduped:
        stats.by_ticker[r.ticker] = stats.by_ticker.get(r.ticker, 0) + 1
        stats.by_account[r.account_type] = stats.by_account.get(r.account_type, 0) + 1
        stats.by_verification[r.verification_status] = (
            stats.by_verification.get(r.verification_status, 0) + 1
        )

    return {
        "docs_scanned": stats.docs_scanned,
        "rows_extracted": stats.rows_extracted,
        "rows_written": stats.rows_written,
        "deduped": len(deduped),
        "by_ticker": stats.by_ticker,
        "by_account": stats.by_account,
        "by_verification": stats.by_verification,
        "as_of": datetime.now(timezone.utc).isoformat(),
    }
