"""CapEx extraction from SEC/IR text + YoY/QoQ (strict units; no invented change)."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.db.models import CapexObservationRow
from indusradar.optical_metrics.capex_periods import periods_comparable
from indusradar.optical_metrics.capex_semantics import (
    ACCOUNT_CASH_CAPEX,
    ACCOUNT_DEPRECIATION,
    ACCOUNT_GUIDANCE,
    ACCOUNT_LEASE_ADDITIONS,
    ACCOUNT_PPE_AP,
    INVALID,
    UNKNOWN,
    UNVERIFIED,
    VERIFIED,
    classify_capex_window,
    reclassify_from_excerpt,
    yoy_comparable,
)
from indusradar.optical_metrics.config import load_optical_metrics_config
from indusradar.optical_metrics.quality import (
    QualityReport,
    persist_quality_run,
    source_health_snapshot,
)

# Require explicit million/billion — unlabeled $N is rejected (not assumed billion).
_CAPEX_LABEL = r"(?:capital\s+expenditures?|capex|purchases?\s+of\s+property\s+and\s+equipment|property\s+and\s+equipment)"
_CAPEX_VALUE_RE = re.compile(
    rf"(?P<label>{_CAPEX_LABEL})"
    r"[^\$]{0,80}\$\s*(?P<num>\d{1,3}(?:,\d{3})*(?:\.\d+)?)\s*(?P<scale>billion|million)\b",
    re.IGNORECASE,
)
_CAPEX_UNLABELED_RE = re.compile(
    rf"(?P<label>{_CAPEX_LABEL})"
    r"[^\$]{0,120}\$\s*(?P<num>\d{1,3}(?:,\d{3})*(?:\.\d+)?)\b(?!\s*(?:billion|million))",
    re.IGNORECASE,
)
# Table headers like "(in millions)" / "(in billions of U.S. dollars)" near CapEx rows.
_TABLE_SCALE_RE = re.compile(
    r"\(\s*in\s+(?P<scale>millions|billions)"
    r"(?:\s+of\s+(?:U\.?S\.?\s+)?dollars)?\s*\)",
    re.IGNORECASE,
)
_PRIOR_AMOUNT_RE = re.compile(
    r"(?:compared\s+to|versus|vs\.?|year\s+ago|from|"
    r"in\s+the\s+(?:prior|previous)\s+(?:year|period)|"
    r"prior(?:\s+year)?(?:\s+period)?)"
    r"[^\$]{0,80}\$\s*(?P<num>\d{1,3}(?:,\d{3})*(?:\.\d+)?)\s*(?P<scale>billion|million)?\b",
    re.IGNORECASE,
)
_SECOND_DOLLAR_RE = re.compile(
    r"\$\s*(?P<num>\d{1,3}(?:,\d{3})*(?:\.\d+)?)\s*(?P<scale>billion|million)?\b",
    re.IGNORECASE,
)
_GUIDANCE_HINT = re.compile(
    r"(expect|expects|guidance|outlook|plan\s+to\s+spend|approximately)",
    re.IGNORECASE,
)
_AI_HINT = re.compile(
    r"\b(AI|artificial\s+intelligence|data\s+center(?:s)?)\b",
    re.IGNORECASE,
)
_QUARTER_HINT = re.compile(r"\b(quarter|quarterly|Q[1-4])\b", re.IGNORECASE)
_ANNUAL_HINT = re.compile(r"\b(fiscal\s+year|full\s+year|FY\d{2,4}|annual)\b", re.IGNORECASE)
_LEASE_HINT = re.compile(r"finance\s+lease|financing\s+lease|capital\s+lease", re.IGNORECASE)
_PERIOD_RE = re.compile(
    r"(?:(?:fiscal\s+)?(?:year|quarter)|(?:FY|Q))[\s-]?"
    r"(?P<p>(?:20\d{2}\s*Q[1-4])|(?:Q[1-4]\s*20\d{2})|(?:FY\s*20\d{2})|(?:20\d{2}))",
    re.IGNORECASE,
)


@dataclass
class ParsedCapex:
    ticker: str
    company: str | None
    period: str
    period_type: str
    fiscal_period: str
    metric_kind: str
    value: float | None
    unit: str
    currency: str
    reported_value: float | None
    reported_unit: str | None
    capex_definition: str
    includes_finance_leases: str
    management_guidance: str | None
    source_id: str
    document_id: str
    source_url: str | None
    evidence_grade: str
    excerpt: str
    source_excerpt: str
    extraction_method: str
    data_status: str
    change_status: str = "UNDETERMINED"
    is_mock: bool = False
    account_label_raw: str = ""
    account_type: str = "UNKNOWN"
    verification_status: str = UNVERIFIED
    evidence_status: str = "AVAILABLE"
    guidance_as_of: date | None = None


def _to_billions(num: float, scale: str) -> float:
    s = scale.lower()
    if s.startswith("million"):
        return num / 1000.0
    return num


def _normalize_period(raw: str | None, fallback: str) -> str:
    if not raw:
        return fallback
    t = re.sub(r"\s+", "", raw.upper().replace("FISCAL", "").replace("YEAR", "FY"))
    m = re.search(r"(20\d{2})Q([1-4])", t)
    if m:
        return f"{m.group(1)}Q{m.group(2)}"
    m = re.search(r"Q([1-4])(20\d{2})", t)
    if m:
        return f"{m.group(2)}Q{m.group(1)}"
    m = re.search(r"FY?(20\d{2})", t)
    if m:
        return f"FY{m.group(1)}"
    m = re.search(r"(20\d{2})", t)
    if m:
        return f"FY{m.group(1)}"
    return fallback


def _period_type(period: str, window: str) -> str:
    if re.match(r"20\d{2}Q[1-4]$", period):
        return "quarter"
    if period.startswith("FY"):
        if _QUARTER_HINT.search(window) and not _ANNUAL_HINT.search(window):
            return "unknown"  # FY label but quarter language — inconsistent
        return "annual"
    return "unknown"


def _table_scale_near(text: str, pos: int, *, lookback: int = 2500) -> str | None:
    """Return 'million'/'billion' if a table header scale sits near CapEx row."""
    start = max(0, pos - lookback)
    region = text[start : min(len(text), pos + 200)]
    # Prefer the last header before the amount (closest above the row).
    hits = list(_TABLE_SCALE_RE.finditer(region))
    if not hits:
        return None
    scale = hits[-1].group("scale").lower()
    return "million" if scale.startswith("million") else "billion"


def _build_parsed(
    *,
    ticker: str,
    company: str | None,
    period: str,
    ptype: str,
    num: float,
    scale: str,
    value: float,
    window: str,
    label: str,
    source_id: str,
    document_id: str,
    source_url: str | None,
    evidence_grade: str,
    extraction_method: str,
    is_mock: bool,
    definition: str,
    guidance_as_of: date | None = None,
) -> ParsedCapex:
    sem = classify_capex_window(window, label=label or "")
    excerpt = window.strip()[:500]
    # Persist all classified rows; non-cash keep evidence AVAILABLE but verification INVALID.
    data_status = "available"
    evidence_status = "AVAILABLE"
    if sem.verification_status == INVALID:
        # Still stored as evidence of extraction; not research-grade cash CapEx.
        evidence_status = "CONFLICTED"
    as_of = guidance_as_of if sem.account_type == ACCOUNT_GUIDANCE else None
    return ParsedCapex(
        ticker=ticker.upper(),
        company=company,
        period=period,
        period_type=ptype,
        fiscal_period=period,
        metric_kind=sem.metric_kind,
        value=value,
        unit="USD_billions",
        currency="USD",
        reported_value=num,
        reported_unit=f"USD_{scale.lower()}",
        capex_definition=definition,
        includes_finance_leases=sem.includes_finance_leases,
        management_guidance=excerpt if sem.account_type == ACCOUNT_GUIDANCE else None,
        source_id=source_id,
        document_id=document_id or "",
        source_url=source_url,
        evidence_grade=evidence_grade,
        excerpt=excerpt,
        source_excerpt=excerpt,
        extraction_method=extraction_method,
        data_status=data_status,
        change_status="UNDETERMINED",
        is_mock=is_mock,
        account_label_raw=sem.account_label_raw,
        account_type=sem.account_type,
        verification_status=sem.verification_status,
        evidence_status=evidence_status,
        guidance_as_of=as_of,
    )


def _try_add_prior_from_window(
    out: list[ParsedCapex],
    seen: set[tuple[str, str, float]],
    *,
    window: str,
    current: ParsedCapex,
    default_scale: str,
    definition: str,
    label: str,
) -> None:
    """Emit prior-period row only when the second amount shares the same account_type."""
    if current.account_type not in {ACCOUNT_CASH_CAPEX, "CAPEX_GUIDANCE", "AI_SPECIFIC_CAPEX"}:
        return
    prior_period = _prior_period(current.period, mode="yoy")
    if not prior_period:
        return
    scale = default_scale
    num: float | None = None
    prior_local = window
    for m in _PRIOR_AMOUNT_RE.finditer(window):
        try:
            cand = float(m.group("num").replace(",", ""))
        except ValueError:
            continue
        cand_scale = m.group("scale") or default_scale
        cand_value = _to_billions(cand, cand_scale)
        if abs(cand_value - (current.value or 0)) < 1e-9:
            continue
        # Classify local neighborhood of the prior amount — block depreciation/AP mixups.
        prior_local = window[max(0, m.start() - 120) : min(len(window), m.end() + 80)]
        prior_sem = classify_capex_window(prior_local, label=label)
        if prior_sem.account_type != current.account_type:
            current.change_status = "INVALID_COMPARISON"
            return
        num = cand
        scale = cand_scale
        break
    if num is None:
        dollars = list(_SECOND_DOLLAR_RE.finditer(window))
        if len(dollars) < 2:
            return
        if not re.search(
            r"prior|previous|year\s+ago|compared|versus|\bvs\b|20\d{2}",
            window,
            re.IGNORECASE,
        ):
            return
        m2 = dollars[1]
        try:
            num = float(m2.group("num").replace(",", ""))
        except ValueError:
            return
        if m2.group("scale"):
            scale = m2.group("scale")
        prior_local = window[max(0, m2.start() - 120) : min(len(window), m2.end() + 80)]
        prior_sem = classify_capex_window(prior_local, label=label)
        if prior_sem.account_type != current.account_type:
            current.change_status = "INVALID_COMPARISON"
            return
    if num is None or num <= 0:
        return
    value = _to_billions(num, scale)
    if value <= 0 or value > 500:
        return
    key = (prior_period, current.metric_kind, value)
    if key in seen:
        return
    if abs(value - (current.value or 0)) < 1e-9:
        return
    seen.add(key)
    out.append(
        _build_parsed(
            ticker=current.ticker,
            company=current.company,
            period=prior_period,
            ptype=current.period_type,
            num=num,
            scale=scale,
            value=value,
            window=prior_local,
            label=label,
            source_id=current.source_id,
            document_id=current.document_id,
            source_url=current.source_url,
            evidence_grade=current.evidence_grade,
            extraction_method="regex_same_doc_prior_period",
            is_mock=current.is_mock,
            definition=definition,
        )
    )


def extract_capex_from_text(
    text: str,
    *,
    ticker: str,
    company: str | None = None,
    source_id: str,
    document_id: str = "",
    source_url: str | None = None,
    period_fallback: str = "unknown",
    evidence_grade: str = "E2",
    is_mock: bool = False,
    guidance_as_of: date | None = None,
) -> tuple[list[ParsedCapex], int]:
    """Return (accepted rows, rejected_count).

    Accepts labeled million/billion, or unlabeled $ near a table header
    ``(in millions|billions)``. Bare $ with neither is rejected — never default billion.
    """
    cfg = load_optical_metrics_config()
    if not text:
        return [], 0
    out: list[ParsedCapex] = []
    rejected = 0
    seen: set[tuple[str, str, float]] = set()
    definition = cfg.capex.default_definition

    # Unlabeled $: accept only with nearby table-header scale evidence.
    for m in _CAPEX_UNLABELED_RE.finditer(text):
        header_scale = _table_scale_near(text, m.start())
        if header_scale:
            start = max(0, m.start() - 200)
            end = min(len(text), m.end() + 220)
            window = text[start:end]
            label = (m.group("label") or "").strip()
            try:
                num = float(m.group("num").replace(",", ""))
            except ValueError:
                rejected += 1
                continue
            value = _to_billions(num, header_scale)
            if value <= 0 or value > 500:
                rejected += 1
                continue
            period_m = _PERIOD_RE.search(window) or _PERIOD_RE.search(text[:2000])
            period = _normalize_period(
                period_m.group("p") if period_m else None, period_fallback
            )
            ptype = _period_type(period, window)
            if ptype == "unknown" and period.startswith("FY") and _QUARTER_HINT.search(window):
                rejected += 1
                continue
            row = _build_parsed(
                ticker=ticker,
                company=company,
                period=period,
                ptype=ptype,
                num=num,
                scale=header_scale,
                value=value,
                window=window,
                label=label,
                source_id=source_id,
                document_id=document_id,
                source_url=source_url,
                evidence_grade=evidence_grade,
                extraction_method="regex_table_header_scale",
                is_mock=is_mock,
                definition=definition,
                guidance_as_of=guidance_as_of,
            )
            key = (period, row.metric_kind, value)
            if key in seen:
                continue
            seen.add(key)
            out.append(row)
            _try_add_prior_from_window(
                out,
                seen,
                window=window,
                current=row,
                default_scale=header_scale,
                definition=definition,
                label=label,
            )
        elif cfg.capex.require_explicit_scale:
            rejected += 1

    for m in _CAPEX_VALUE_RE.finditer(text):
        start = max(0, m.start() - 160)
        end = min(len(text), m.end() + 220)
        window = text[start:end]
        label = (m.group("label") or "").strip()
        try:
            num = float(m.group("num").replace(",", ""))
        except ValueError:
            rejected += 1
            continue
        scale = m.group("scale")
        value = _to_billions(num, scale)
        if value <= 0 or value > 500:
            rejected += 1
            continue
        period_m = _PERIOD_RE.search(window) or _PERIOD_RE.search(text[:2000])
        period = _normalize_period(period_m.group("p") if period_m else None, period_fallback)
        ptype = _period_type(period, window)
        if ptype == "unknown" and period.startswith("FY") and _QUARTER_HINT.search(window):
            rejected += 1
            continue
        row = _build_parsed(
            ticker=ticker,
            company=company,
            period=period,
            ptype=ptype,
            num=num,
            scale=scale,
            value=value,
            window=window,
            label=label,
            source_id=source_id,
            document_id=document_id,
            source_url=source_url,
            evidence_grade=evidence_grade,
            extraction_method="regex_labeled_capex_usd_scale",
            is_mock=is_mock,
            definition=definition,
            guidance_as_of=guidance_as_of,
        )
        key = (period, row.metric_kind, value)
        if key in seen:
            continue
        seen.add(key)
        out.append(row)
        _try_add_prior_from_window(
            out,
            seen,
            window=window,
            current=row,
            default_scale=scale,
            definition=definition,
            label=label,
        )
    return out, rejected


def _prior_period(period: str, *, mode: str) -> str | None:
    m = re.match(r"(20\d{2})Q([1-4])", period)
    if m:
        year, q = int(m.group(1)), int(m.group(2))
        if mode == "yoy":
            return f"{year - 1}Q{q}"
        if mode == "qoq":
            if q == 1:
                return f"{year - 1}Q4"
            return f"{year}Q{q - 1}"
        return None
    m = re.match(r"FY(20\d{2})", period)
    if m and mode == "yoy":
        return f"FY{int(m.group(1)) - 1}"
    return None


def reclassify_existing_capex_rows(session: Session) -> int:
    """Re-label historical rows from stored excerpts; never delete or wipe excerpts."""
    rows = list(session.scalars(select(CapexObservationRow)).all())
    # Unique key for collision checks when metric_kind would change.
    occupied = {
        (r.ticker, r.period, r.metric_kind, r.source_id, r.document_id): r.id for r in rows
    }
    n = 0
    for r in rows:
        excerpt = r.source_excerpt or r.excerpt or ""
        if not excerpt and r.account_type:
            continue
        # Do not downgrade backfilled VERIFIED cash CapEx via short/ambiguous excerpts.
        if (r.verification_status or "") == VERIFIED and (r.account_type or "") == "CASH_CAPEX":
            continue
        # Keep stored guidance revisions — short excerpts may lack the CapEx keyword.
        if (r.account_type or "") == ACCOUNT_GUIDANCE:
            continue
        sem = reclassify_from_excerpt(excerpt, label=r.account_label_raw or "")
        changed = False
        if (r.account_type or "") != sem.account_type:
            r.account_type = sem.account_type
            changed = True
        if (r.account_label_raw or "") != sem.account_label_raw:
            r.account_label_raw = sem.account_label_raw
            changed = True
        if (r.verification_status or "") != sem.verification_status:
            r.verification_status = sem.verification_status
            changed = True
        if sem.metric_kind and r.metric_kind != sem.metric_kind:
            new_key = (r.ticker, r.period, sem.metric_kind, r.source_id, r.document_id)
            conflict_id = occupied.get(new_key)
            if conflict_id is None or conflict_id == r.id:
                old_key = (r.ticker, r.period, r.metric_kind, r.source_id, r.document_id)
                occupied.pop(old_key, None)
                r.metric_kind = sem.metric_kind
                occupied[new_key] = r.id
                changed = True
            # else keep old metric_kind to avoid UNIQUE constraint failure
        if sem.verification_status == INVALID:
            r.yoy_change = None
            r.qoq_change = None
            r.change_status = "INVALID_COMPARISON"
            r.evidence_status = "CONFLICTED"
            changed = True
        elif not r.evidence_status:
            r.evidence_status = "AVAILABLE"
            changed = True
        if changed:
            n += 1
    if n:
        session.flush()
    return n


def upsert_capex_rows(
    session: Session,
    rows: list[ParsedCapex],
    *,
    methodology_version: str,
) -> int:
    written = 0
    now = datetime.now(timezone.utc)
    # Older periods first so same-batch YoY can resolve against just-written priors.
    for r in sorted(rows, key=lambda x: (x.ticker, x.period, x.metric_kind)):
        metric_id = hashlib.sha256(
            f"{r.ticker}|{r.period}|{r.metric_kind}|{r.account_type}|{r.document_id}".encode()
        ).hexdigest()[:24]
        yoy = qoq = None
        change_status = r.change_status or "UNDETERMINED"
        if change_status == "INVALID_COMPARISON":
            yoy = qoq = None
        elif r.value is not None and r.verification_status != INVALID:
            for mode in ("yoy", "qoq"):
                prior = _prior_period(r.period, mode=mode)
                if not prior:
                    continue
                prev = session.scalar(
                    select(CapexObservationRow).where(
                        CapexObservationRow.ticker == r.ticker,
                        CapexObservationRow.period == prior,
                        CapexObservationRow.account_type == r.account_type,
                        CapexObservationRow.metric_kind == r.metric_kind,
                        CapexObservationRow.unit == r.unit,
                        CapexObservationRow.value.is_not(None),
                        CapexObservationRow.data_status == "available",
                    )
                )
                if not prev or prev.value is None:
                    continue
                def _ptype_norm(p: str | None) -> str:
                    x = (p or "unknown").strip().upper()
                    aliases = {
                        "QUARTER": "QUARTER",
                        "Q": "QUARTER",
                        "YTD": "YTD",
                        "ANNUAL": "ANNUAL",
                        "FY": "ANNUAL",
                        "GUIDANCE": "GUIDANCE",
                        "UNKNOWN": "UNKNOWN",
                    }
                    return aliases.get(x, x if x in aliases.values() else "UNKNOWN")

                if not periods_comparable(
                    _ptype_norm(r.period_type), _ptype_norm(prev.period_type)
                ):
                    change_status = "INVALID_COMPARISON"
                    yoy = qoq = None
                    break
                ok, reason = yoy_comparable(
                    ticker_a=r.ticker,
                    ticker_b=prev.ticker,
                    account_type_a=r.account_type,
                    account_type_b=prev.account_type,
                    period_type_a=r.period_type,
                    period_type_b=prev.period_type,
                    unit_a=r.unit,
                    unit_b=prev.unit,
                    currency_a=r.currency,
                    currency_b=prev.currency,
                    verification_a=r.verification_status,
                    verification_b=prev.verification_status,
                    definition_a=r.capex_definition,
                    definition_b=prev.capex_definition,
                )
                if not ok:
                    if reason == "INVALID_COMPARISON":
                        change_status = "INVALID_COMPARISON"
                        yoy = qoq = None
                        break
                    continue
                pct = (r.value - float(prev.value)) / float(prev.value) * 100.0
                if mode == "yoy":
                    yoy = pct
                else:
                    qoq = pct
            if change_status != "INVALID_COMPARISON":
                if yoy is not None or qoq is not None:
                    change_status = (
                        "CHANGED" if (yoy or 0) != 0 or (qoq or 0) != 0 else "UNCHANGED"
                    )
                else:
                    change_status = "UNDETERMINED"
        elif r.verification_status == INVALID:
            change_status = "INVALID_COMPARISON"
            yoy = qoq = None
        r.change_status = change_status
        existing = session.scalar(
            select(CapexObservationRow).where(
                CapexObservationRow.ticker == r.ticker,
                CapexObservationRow.period == r.period,
                CapexObservationRow.metric_kind == r.metric_kind,
                CapexObservationRow.source_id == r.source_id,
                CapexObservationRow.document_id == (r.document_id or ""),
            )
        )
        fields = dict(
            value=r.value,
            unit=r.unit,
            currency=r.currency,
            yoy_change=yoy,
            qoq_change=qoq,
            management_guidance=r.management_guidance,
            excerpt=r.excerpt,
            fetched_at=now,
            data_status=r.data_status,
            period_type=r.period_type,
            fiscal_period=r.fiscal_period,
            capex_definition=r.capex_definition,
            reported_value=r.reported_value,
            reported_unit=r.reported_unit,
            source_document_id=r.document_id or None,
            source_excerpt=r.source_excerpt,
            extraction_method=r.extraction_method,
            change_status=change_status,
            includes_finance_leases=r.includes_finance_leases,
            methodology_version=methodology_version,
            account_label_raw=r.account_label_raw,
            account_type=r.account_type,
            verification_status=r.verification_status,
            evidence_status=r.evidence_status,
            guidance_as_of=r.guidance_as_of,
        )
        if existing:
            # Never wipe original excerpt evidence if new excerpt empty.
            if not fields.get("source_excerpt") and existing.source_excerpt:
                fields["source_excerpt"] = existing.source_excerpt
            if not fields.get("excerpt") and existing.excerpt:
                fields["excerpt"] = existing.excerpt
            # Keep earliest guidance_as_of if new one missing.
            if fields.get("guidance_as_of") is None and existing.guidance_as_of is not None:
                fields["guidance_as_of"] = existing.guidance_as_of
            # Never downgrade VERIFIED → weaker status on re-upsert.
            rank = {VERIFIED: 3, UNVERIFIED: 2, UNKNOWN: 1, INVALID: 0}
            old_v = existing.verification_status or ""
            new_v = fields.get("verification_status") or ""
            if rank.get(old_v, -1) > rank.get(new_v, -1):
                fields["verification_status"] = old_v
                if existing.account_type:
                    fields["account_type"] = existing.account_type
            for k, v in fields.items():
                setattr(existing, k, v)
            written += 1
            session.flush()
            continue
        session.add(
            CapexObservationRow(
                metric_id=metric_id,
                ticker=r.ticker,
                company=r.company,
                period=r.period,
                metric_kind=r.metric_kind,
                source_id=r.source_id,
                source_ids_json=json.dumps([r.source_id], ensure_ascii=False),
                document_id=r.document_id or "",
                source_url=r.source_url,
                evidence_grade=r.evidence_grade,
                is_mock=r.is_mock,
                **fields,
            )
        )
        written += 1
        session.flush()
    return written


def _row_to_item(r: CapexObservationRow) -> dict[str, Any]:
    cs = r.change_status or "UNDETERMINED"
    yoy = r.yoy_change if cs not in {"UNDETERMINED", "INVALID_COMPARISON"} else None
    qoq = r.qoq_change if cs not in {"UNDETERMINED", "INVALID_COMPARISON"} else None
    return {
        "ticker": r.ticker,
        "period": r.period,
        "period_type": r.period_type,
        "fiscal_period": r.fiscal_period or r.period,
        "kind": r.metric_kind,
        "account_type": r.account_type,
        "account_label_raw": r.account_label_raw,
        "verification_status": r.verification_status,
        "evidence_status": r.evidence_status,
        "capex_definition": r.capex_definition,
        "currency": r.currency,
        "unit": r.unit,
        "reported_value": r.reported_value,
        "reported_unit": r.reported_unit,
        "value_usd_bn": r.value,
        "yoy_pct": yoy,
        "qoq_pct": qoq,
        "change_status": cs,
        "includes_finance_leases": r.includes_finance_leases,
        "source_document_id": r.source_document_id or r.document_id,
        "source_excerpt": (r.source_excerpt or r.excerpt or "")[:240],
        "extraction_method": r.extraction_method,
        "url": r.source_url,
        "document_id": r.document_id,
        "guidance_as_of": r.guidance_as_of.isoformat() if r.guidance_as_of else None,
    }


def _format_capex_lines(items: list[dict[str, Any]]) -> str:
    lines = []
    for it in items[:12]:
        bits = [
            f"{it['ticker']} {it['fiscal_period']}({it['period_type']}) "
            f"{it.get('account_type') or it['kind']}={it['value_usd_bn']}bn "
            f"[reported {it['reported_value']} {it['reported_unit']}] "
            f"verify={it.get('verification_status')} change={it['change_status']}"
        ]
        if it.get("yoy_pct") is not None:
            bits.append(f"YoY {it['yoy_pct']:+.1f}%")
        if it.get("qoq_pct") is not None:
            bits.append(f"QoQ {it['qoq_pct']:+.1f}%")
        lines.append(" · ".join(bits))
    return "；".join(lines)


def capex_slot(session: Session, *, as_of: str | None = None) -> dict[str, Any]:
    """Daily CapEx slot with collection / evidence / data status separation."""
    cfg = load_optical_metrics_config()
    as_of_s = as_of or datetime.now(timezone.utc).date().isoformat()
    # Ensure historical INVALID rows are labeled (idempotent; keeps excerpts).
    reclassify_existing_capex_rows(session)
    succeeded, failed, coll_status = source_health_snapshot(
        session, list(cfg.capex.expected_sources)
    )
    rows = list(
        session.scalars(
            select(CapexObservationRow)
            .where(
                CapexObservationRow.data_status == "available",
                CapexObservationRow.value.is_not(None),
                CapexObservationRow.reported_unit.is_not(None),
                CapexObservationRow.reported_value.is_not(None),
                CapexObservationRow.is_mock.is_(False),
            )
            .order_by(CapexObservationRow.fetched_at.desc())
            .limit(80)
        ).all()
    )

    def _period_rank(period: str | None) -> tuple[int, int]:
        p = period or ""
        m = re.match(r"(20\d{2})Q([1-4])", p)
        if m:
            return (int(m.group(1)), int(m.group(2)))
        m = re.match(r"FY(20\d{2})", p)
        if m:
            return (int(m.group(1)), 9)
        return (0, 0)

    # Formal research numbers: VERIFIED cash CapEx only.
    formal_rows = [
        r
        for r in rows
        if (r.account_type or "") == ACCOUNT_CASH_CAPEX
        and (r.verification_status or "") == VERIFIED
    ]
    # Pending human/source verification (shown separately, no change conclusions).
    pending_rows = [
        r
        for r in rows
        if (r.account_type or "") == ACCOUNT_CASH_CAPEX
        and (r.verification_status or "") == UNVERIFIED
    ]
    # Guidance history — keep every document revision (do not collapse by ticker alone).
    guidance_rows = [
        r for r in rows if (r.account_type or "") == ACCOUNT_GUIDANCE
    ]
    # Lease / AP / depreciation auxiliaries (never cash YoY).
    lease_rows = [
        r
        for r in rows
        if (r.account_type or "")
        in {ACCOUNT_PPE_AP, ACCOUNT_DEPRECIATION, ACCOUNT_LEASE_ADDITIONS}
    ]
    # Anomaly / non-cash mis-extractions.
    anomaly_rows = [
        r
        for r in rows
        if (r.verification_status or "") == INVALID
        or (r.account_type or "")
        in {ACCOUNT_PPE_AP, ACCOUNT_DEPRECIATION, ACCOUNT_LEASE_ADDITIONS}
        or (r.change_status or "") == "INVALID_COMPARISON"
    ]

    def _best(subset: list[CapexObservationRow]) -> list[CapexObservationRow]:
        best: dict[tuple[str, str], CapexObservationRow] = {}
        for r in subset:
            key = (r.ticker, r.account_type or r.metric_kind)
            if key not in best or _period_rank(r.period) > _period_rank(best[key].period):
                best[key] = r
        return sorted(best.values(), key=lambda x: (x.ticker, x.metric_kind))

    items = [_row_to_item(r) for r in _best(formal_rows)]
    pending_items = [_row_to_item(r) for r in _best(pending_rows)]
    anomaly_items = [_row_to_item(r) for r in _best(anomaly_rows)]
    guidance_history = sorted(
        [_row_to_item(r) for r in guidance_rows],
        key=lambda it: (it.get("guidance_as_of") or "", it.get("ticker") or ""),
        reverse=True,
    )
    lease_and_aux = [_row_to_item(r) for r in _best(lease_rows)]
    # Strip YoY from lease/aux — never compare into cash conclusions.
    for it in lease_and_aux:
        it["yoy_pct"] = None
        it["qoq_pct"] = None
        if it["change_status"] not in {"INVALID_COMPARISON"}:
            it["change_status"] = "UNDETERMINED"

    # Strip change conclusions for non-verified / undetermined.
    for it in pending_items:
        it["yoy_pct"] = None
        it["qoq_pct"] = None
        if it["change_status"] not in {"INVALID_COMPARISON"}:
            it["change_status"] = "UNDETERMINED"

    if coll_status == "ERROR":
        data_status = "NOT_AVAILABLE"
        evidence_status = "UNKNOWN"
        missing = "预定 SEC/IR 源全部失败；采集失败≠无 CapEx 披露"
        display = "CapEx 采集失败（collection=ERROR）"
        overall_change = "UNDETERMINED"
    elif items:
        data_status = "AVAILABLE"
        evidence_status = "AVAILABLE"
        missing = None
        display = _format_capex_lines(items)
        if guidance_history:
            display += f"；指引历史 {len(guidance_history)} 条（与现金分列）"
        if any(i["change_status"] == "CHANGED" for i in items):
            overall_change = "CHANGED"
        elif any(i["change_status"] == "UNCHANGED" for i in items):
            overall_change = "UNCHANGED"
        else:
            overall_change = "UNDETERMINED"
    elif pending_items:
        data_status = "PARTIAL"
        evidence_status = "AVAILABLE"
        missing = (
            "有未核验现金 CapEx 候选（UNVERIFIED），尚未进入正式结论区；"
            "禁止用采集成功替代核验通过"
        )
        display = (
            f"待核验现金 CapEx {len(pending_items)} 条（不生成变化结论）；"
            f"异常核验区 {len(anomaly_items)} 条"
        )
        overall_change = "UNDETERMINED"
    elif guidance_history:
        data_status = "PARTIAL"
        evidence_status = "AVAILABLE"
        missing = "仅有管理层指引，无 VERIFIED 现金 CapEx；指引≠实际现金开支"
        display = f"指引历史 {len(guidance_history)} 条（无正式现金 CapEx）"
        overall_change = "UNDETERMINED"
    elif anomaly_items:
        data_status = "NOT_AVAILABLE"
        evidence_status = "CONFLICTED"
        missing = (
            "抽取到相关数字但科目为应付 PPE / 折旧 / 融资租赁等，已入异常核验区；"
            "不得作为现金 CapEx 结论"
        )
        display = f"正式区无 VERIFIED 现金 CapEx；异常核验区 {len(anomaly_items)} 条"
        overall_change = "UNDETERMINED"
    else:
        data_status = "NOT_AVAILABLE"
        evidence_status = "NOT_FOUND" if coll_status == "COMPLETE" else "UNKNOWN"
        missing = (
            "完整采集后未得到带明确单位的可展示 CapEx"
            if coll_status == "COMPLETE"
            else "采集未完整且无可用 CapEx 记录"
        )
        display = "暂无可靠公开数据"
        overall_change = "UNDETERMINED"

    report = QualityReport(
        pipeline="capex",
        as_of=as_of_s,
        sources_expected=list(cfg.capex.expected_sources),
        sources_succeeded=succeeded,
        sources_failed=failed,
        documents_collected=len(rows),
        documents_after_dedup=len(items) + len(pending_items) + len(anomaly_items),
        records_parsed=len(items),
        records_rejected=len(anomaly_items),
        data_status=data_status,
        collection_status=coll_status,
        missing_reason=missing,
        extras={
            "change_status": overall_change,
            "evidence_status": evidence_status,
            "formal_n": len(items),
            "pending_n": len(pending_items),
            "anomaly_n": len(anomaly_items),
            "guidance_n": len(guidance_history),
            "lease_aux_n": len(lease_and_aux),
            "status_legend": {
                "collection_status": "COMPLETE|PARTIAL|ERROR — 源是否采到",
                "evidence_status": "AVAILABLE|NOT_FOUND|UNKNOWN|CONFLICTED — 是否有有效证据",
                "data_status": "AVAILABLE|NOT_AVAILABLE|PARTIAL — 正式结论区是否可用",
            },
        },
    )
    persist_quality_run(session, report)
    return {
        "status": data_status,
        "data_status": data_status,
        "collection_status": coll_status,
        "evidence_status": evidence_status,
        "display": display,
        "note": missing
        or (
            "仅 VERIFIED + CASH_CAPEX 进入正式区；"
            "指引历史与租赁分列；UNDETERMINED 不生成变化结论"
        ),
        "items": items,
        "cash_actuals": items,
        "guidance_history": guidance_history,
        "lease_and_aux": lease_and_aux,
        "pending_verification": pending_items,
        "anomaly_review": anomaly_items,
        "change_status": overall_change,
        "quality": report.to_dict(),
    }
