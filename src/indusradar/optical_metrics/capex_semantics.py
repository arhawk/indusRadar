"""CapEx account-type classification and YoY comparability rules (round-4)."""

from __future__ import annotations

import re
from dataclasses import dataclass

# Standardized account types (task §2).
ACCOUNT_CASH_CAPEX = "CASH_CAPEX"
ACCOUNT_LEASE_ADDITIONS = "LEASE_ADDITIONS"
ACCOUNT_PPE_AP = "PPE_ACCOUNTS_PAYABLE"
ACCOUNT_DEPRECIATION = "DEPRECIATION_EXPENSE"
ACCOUNT_GUIDANCE = "CAPEX_GUIDANCE"
ACCOUNT_AI = "AI_SPECIFIC_CAPEX"
ACCOUNT_OTHER = "OTHER"
ACCOUNT_UNKNOWN = "UNKNOWN"

VERIFIED = "VERIFIED"
UNVERIFIED = "UNVERIFIED"
INVALID = "INVALID"
UNKNOWN = "UNKNOWN"

# Metric kinds used in DB (keep upsert uniqueness workable).
KIND_BY_ACCOUNT = {
    ACCOUNT_CASH_CAPEX: "total_capex",
    ACCOUNT_LEASE_ADDITIONS: "lease_additions",
    ACCOUNT_PPE_AP: "ppe_accounts_payable",
    ACCOUNT_DEPRECIATION: "depreciation_expense",
    ACCOUNT_GUIDANCE: "guidance_total",
    ACCOUNT_AI: "ai_capex",
    ACCOUNT_OTHER: "other_capex_related",
    ACCOUNT_UNKNOWN: "unknown_capex_related",
}

# Only these may enter formal CapEx YoY when both sides match.
COMPARABLE_FOR_YOY = frozenset({ACCOUNT_CASH_CAPEX, ACCOUNT_GUIDANCE, ACCOUNT_AI})

_AP_HINT = re.compile(
    r"remaining\s+in\s+accounts\s+payable|"
    r"in\s+accounts\s+payable|"
    r"accounts\s+payable\s+and\s+accrued|"
    r"property\s+and\s+equipment\s+in\s+accounts\s+payable",
    re.IGNORECASE,
)
_DEP_HINT = re.compile(r"depreciation\s+expense", re.IGNORECASE)
_LEASE_ACQUIRED = re.compile(
    r"(?:property\s+and\s+equipment\s+)?acquired\s+under\s+finance\s+leases|"
    r"finance\s+leases?\s+was\s+\$|"
    r"under\s+finance\s+leases?\s+was",
    re.IGNORECASE,
)
_CASH_EXPLICIT = re.compile(r"cash\s+capital\s+expenditures?", re.IGNORECASE)
_PPE_PURCHASES = re.compile(r"purchases?\s+of\s+property\s+and\s+equipment", re.IGNORECASE)
_CAPEX_WORD = re.compile(r"\bcapital\s+expenditures?\b|\bcapex\b", re.IGNORECASE)
_GUIDANCE_HINT = re.compile(
    r"(expect|expects|guidance|outlook|plan\s+to\s+spend|approximately)",
    re.IGNORECASE,
)
_AI_HINT = re.compile(
    r"\b(AI|artificial\s+intelligence)\b.{0,40}\b(capex|capital\s+expenditures?)\b|"
    r"\b(capex|capital\s+expenditures?)\b.{0,40}\b(AI|artificial\s+intelligence)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class CapexSemantics:
    account_type: str
    account_label_raw: str
    verification_status: str
    metric_kind: str
    includes_finance_leases: str  # yes | no | unknown
    usable_as_cash_capex: bool


def _nearest_trap(window: str) -> tuple[str, str] | None:
    """Pick non-cash trap closest to end of window (near matched $ amount)."""
    hits: list[tuple[int, str, str]] = []
    for m in _AP_HINT.finditer(window):
        hits.append((m.start(), ACCOUNT_PPE_AP, "property and equipment accounts payable"))
    for m in _DEP_HINT.finditer(window):
        hits.append((m.start(), ACCOUNT_DEPRECIATION, "depreciation expense"))
    for m in _LEASE_ACQUIRED.finditer(window):
        hits.append(
            (m.start(), ACCOUNT_LEASE_ADDITIONS, "PPE acquired under finance leases")
        )
    if not hits:
        return None
    hits.sort(key=lambda x: x[0])
    _, account, name = hits[-1]
    return account, name


def classify_capex_window(window: str, label: str = "") -> CapexSemantics:
    """Classify a local excerpt. Prefer specific non-cash traps over generic CapEx."""
    w = window or ""
    lab = (label or "").strip() or _guess_label(w)

    trap = _nearest_trap(w)
    if trap:
        account, name = trap
        return CapexSemantics(
            account_type=account,
            account_label_raw=lab or name,
            verification_status=INVALID,
            metric_kind=KIND_BY_ACCOUNT[account],
            includes_finance_leases="yes" if account == ACCOUNT_LEASE_ADDITIONS else "unknown",
            usable_as_cash_capex=False,
        )
    if _GUIDANCE_HINT.search(w) and (_CAPEX_WORD.search(w) or _CASH_EXPLICIT.search(w)):
        return CapexSemantics(
            account_type=ACCOUNT_GUIDANCE,
            account_label_raw=lab or "capital expenditures guidance",
            verification_status=UNVERIFIED,
            metric_kind=KIND_BY_ACCOUNT[ACCOUNT_GUIDANCE],
            includes_finance_leases="unknown",
            usable_as_cash_capex=False,
        )
    if _AI_HINT.search(w):
        return CapexSemantics(
            account_type=ACCOUNT_AI,
            account_label_raw=lab or "AI-related capital expenditures",
            verification_status=UNVERIFIED,
            metric_kind=KIND_BY_ACCOUNT[ACCOUNT_AI],
            includes_finance_leases="unknown",
            usable_as_cash_capex=False,
        )
    # Cash CapEx: explicit cash phrase, or cash-flow purchases without AP/lease traps.
    if _CASH_EXPLICIT.search(w):
        return CapexSemantics(
            account_type=ACCOUNT_CASH_CAPEX,
            account_label_raw=lab or "cash capital expenditures",
            verification_status=UNVERIFIED,
            metric_kind=KIND_BY_ACCOUNT[ACCOUNT_CASH_CAPEX],
            includes_finance_leases="no",
            usable_as_cash_capex=True,
        )
    if _PPE_PURCHASES.search(w) and not _AP_HINT.search(w) and not _LEASE_ACQUIRED.search(w):
        return CapexSemantics(
            account_type=ACCOUNT_CASH_CAPEX,
            account_label_raw=lab or "purchases of property and equipment",
            verification_status=UNVERIFIED,
            metric_kind=KIND_BY_ACCOUNT[ACCOUNT_CASH_CAPEX],
            includes_finance_leases="unknown",
            usable_as_cash_capex=True,
        )
    if _CAPEX_WORD.search(w) and not _AP_HINT.search(w) and not _DEP_HINT.search(w):
        # Generic "capital expenditures" without cash qualifier → UNKNOWN (do not force).
        lease = "yes" if re.search(r"including\s+principal\s+payments\s+on\s+finance\s+leases", w, re.I) else "unknown"
        return CapexSemantics(
            account_type=ACCOUNT_UNKNOWN,
            account_label_raw=lab or "capital expenditures",
            verification_status=UNVERIFIED,
            metric_kind=KIND_BY_ACCOUNT[ACCOUNT_UNKNOWN],
            includes_finance_leases=lease,
            usable_as_cash_capex=False,
        )
    return CapexSemantics(
        account_type=ACCOUNT_UNKNOWN,
        account_label_raw=lab or "unknown",
        verification_status=UNKNOWN,
        metric_kind=KIND_BY_ACCOUNT[ACCOUNT_UNKNOWN],
        includes_finance_leases="unknown",
        usable_as_cash_capex=False,
    )


def _guess_label(window: str) -> str:
    for pat, name in (
        (_DEP_HINT, "depreciation expense"),
        (_AP_HINT, "property and equipment accounts payable"),
        (_LEASE_ACQUIRED, "PPE acquired under finance leases"),
        (_CASH_EXPLICIT, "cash capital expenditures"),
        (_PPE_PURCHASES, "purchases of property and equipment"),
        (_CAPEX_WORD, "capital expenditures"),
    ):
        if pat.search(window):
            return name
    return ""


def yoy_comparable(
    *,
    ticker_a: str,
    ticker_b: str,
    account_type_a: str | None,
    account_type_b: str | None,
    period_type_a: str | None,
    period_type_b: str | None,
    unit_a: str | None,
    unit_b: str | None,
    currency_a: str | None,
    currency_b: str | None,
    verification_a: str | None,
    verification_b: str | None,
    definition_a: str | None,
    definition_b: str | None,
) -> tuple[bool, str]:
    """Return (ok, reason). ok=False → UNDETERMINED or INVALID_COMPARISON."""
    if (ticker_a or "").upper() != (ticker_b or "").upper():
        return False, "INVALID_COMPARISON"
    ta, tb = account_type_a or "", account_type_b or ""
    if not ta or not tb or ta != tb:
        return False, "INVALID_COMPARISON"
    if ta not in COMPARABLE_FOR_YOY:
        return False, "INVALID_COMPARISON"
    if ta in {ACCOUNT_PPE_AP, ACCOUNT_DEPRECIATION, ACCOUNT_LEASE_ADDITIONS}:
        return False, "INVALID_COMPARISON"
    # Reject INVALID verification on either side.
    if (verification_a or "") == INVALID or (verification_b or "") == INVALID:
        return False, "INVALID_COMPARISON"
    if (verification_a or "") not in {VERIFIED, UNVERIFIED}:
        return False, "UNDETERMINED"
    if (verification_b or "") not in {VERIFIED, UNVERIFIED}:
        return False, "UNDETERMINED"
    # Formal YoY for research conclusions requires VERIFIED both sides.
    # Computational YoY allowed for UNVERIFIED same-type (still not research-grade).
    pa, pb = period_type_a or "unknown", period_type_b or "unknown"
    if pa == "unknown" or pb == "unknown" or pa != pb:
        return False, "UNDETERMINED"
    if (unit_a or "") != (unit_b or ""):
        return False, "UNDETERMINED"
    if (currency_a or "USD") != (currency_b or "USD"):
        return False, "UNDETERMINED"
    da = (definition_a or "").strip().lower()
    db = (definition_b or "").strip().lower()
    if da and db and da != db:
        return False, "INVALID_COMPARISON"
    return True, "OK"


def reclassify_from_excerpt(excerpt: str | None, label: str = "") -> CapexSemantics:
    return classify_capex_window(excerpt or "", label)
