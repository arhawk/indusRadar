"""Fiscal period standardization for CapEx (round-6)."""

from __future__ import annotations

import re
from dataclasses import dataclass

PERIOD_QUARTER = "QUARTER"
PERIOD_YTD = "YTD"
PERIOD_ANNUAL = "ANNUAL"
PERIOD_GUIDANCE = "GUIDANCE"
PERIOD_UNKNOWN = "UNKNOWN"

_QUARTER_ENDED = re.compile(
    r"(?:three\s+months|quarter)\s+ended\s+"
    r"(?P<mon>January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(?P<day>\d{1,2}),?\s+(?P<year>20\d{2})",
    re.IGNORECASE,
)
_YTD_ENDED = re.compile(
    r"(?:(?:six|nine|twelve)\s+months|year[- ]to[- ]date|YTD)\s+ended\s+"
    r"(?P<mon>January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(?P<day>\d{1,2}),?\s+(?P<year>20\d{2})",
    re.IGNORECASE,
)
_DURING_QN = re.compile(
    r"during\s+Q(?P<q>[1-4])\s*(?P<y1>20\d{2})\s+and\s+Q(?P<q2>[1-4])\s*(?P<y2>20\d{2})",
    re.IGNORECASE,
)
_DURING_QN_PAIR = re.compile(
    r"during\s+Q(?P<q>[1-4])\s*(?P<y1>20\d{2})\s+and\s+Q\d\s*(?P<y2>20\d{2})",
    re.IGNORECASE,
)
_NINE_MONTHS = re.compile(
    r"(?:nine\s+months|six\s+months)\s+ended\s+"
    r"(?P<mon>January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+(?P<day>\d{1,2}),?\s+(?P<year>20\d{2})",
    re.IGNORECASE,
)
_FY = re.compile(r"\bFY\s*(?P<year>20\d{2})\b|\bfiscal\s+year\s+(?P<year2>20\d{2})\b", re.I)

_MONTHS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}


@dataclass(frozen=True)
class ParsedPeriod:
    period_key: str  # e.g. 2026Q3 | 2026YTD9 | FY2025 | UNKNOWN
    period_type: str  # QUARTER | YTD | ANNUAL | GUIDANCE | UNKNOWN
    end_date: str | None = None  # ISO date if known
    start_date: str | None = None
    raw: str = ""


def _month_num(name: str) -> int | None:
    return _MONTHS.get(name.lower())


def _quarter_from_month(month: int) -> int:
    return (month - 1) // 3 + 1


def parse_period_from_text(text: str, *, guidance: bool = False) -> ParsedPeriod:
    """Parse period type from a CapEx evidence window. Never default quarter→FY."""
    if not text:
        return ParsedPeriod("UNKNOWN", PERIOD_UNKNOWN, raw="")
    if guidance:
        m = _FY.search(text)
        year = None
        if m:
            year = m.group("year") or m.group("year2")
        return ParsedPeriod(
            f"GUIDANCE_{year}" if year else "GUIDANCE",
            PERIOD_GUIDANCE,
            raw=text[:120],
        )

    m = _DURING_QN.search(text) or _DURING_QN_PAIR.search(text)
    if m:
        # Pattern describes two years for same quarter — caller picks which amount.
        q = int(m.group("q"))
        # Prefer the later year as "current" label context; amounts mapped separately.
        y2 = int(m.group("y2"))
        return ParsedPeriod(f"{y2}Q{q}", PERIOD_QUARTER, raw=m.group(0))

    m = _QUARTER_ENDED.search(text)
    if m:
        mon = _month_num(m.group("mon"))
        year = int(m.group("year"))
        day = int(m.group("day"))
        if mon:
            q = _quarter_from_month(mon)
            end = f"{year:04d}-{mon:02d}-{day:02d}"
            return ParsedPeriod(f"{year}Q{q}", PERIOD_QUARTER, end_date=end, raw=m.group(0))

    m = _YTD_ENDED.search(text) or _NINE_MONTHS.search(text)
    if m:
        mon = _month_num(m.group("mon"))
        year = int(m.group("year"))
        day = int(m.group("day"))
        if mon:
            end = f"{year:04d}-{mon:02d}-{day:02d}"
            # Encode YTD by end month count
            return ParsedPeriod(
                f"{year}YTD{mon}",
                PERIOD_YTD,
                end_date=end,
                start_date=f"{year:04d}-01-01",
                raw=m.group(0),
            )

    m = _FY.search(text)
    if m and not re.search(r"\bquarter\b|\bQ[1-4]\b|\bthree\s+months\b", text, re.I):
        year = m.group("year") or m.group("year2")
        return ParsedPeriod(f"FY{year}", PERIOD_ANNUAL, raw=m.group(0))

    return ParsedPeriod("UNKNOWN", PERIOD_UNKNOWN, raw=text[:80])


def periods_comparable(a: ParsedPeriod | str, b: ParsedPeriod | str) -> bool:
    """Same length-class only; never compare QUARTER to YTD/ANNUAL."""
    ta = a.period_type if isinstance(a, ParsedPeriod) else str(a)
    tb = b.period_type if isinstance(b, ParsedPeriod) else str(b)
    if ta in {PERIOD_UNKNOWN, PERIOD_GUIDANCE} or tb in {PERIOD_UNKNOWN, PERIOD_GUIDANCE}:
        return False
    return ta == tb
