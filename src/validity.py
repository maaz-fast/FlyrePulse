"""Promo-validity parsing for FlyerPulse.

Two sources feed this module:

1. Listing cards on the source websites (most reliable). Every site except
   LeafletStore prints the catalog's validity next to the catalog link:

   - ClicFlyer         "Valid Till Dec 03, 2026"
   - D4D Online        "+8 Days left", "Ends today", and an ISO timestamp in the
                       link's title attribute ("2026-12-14T19:59:00Z")
   - WowDeals          "5 - 10 Dec"            (no year)
   - ShoppingInformer  "From 14 Nov 2026 Till 25 Dec 2026", "Till Limited Period",
                       "EXPIRED"
   - Promotions.ae     "valid until 8-12" (day-month), "Valid for 8 days",
                       "Still valid for 23 hours"

2. OCR text of a flyer page (fallback when the listing has no date).

The important rule is that only an END date decides expiry. "Valid from X" on
its own is a start date and never expires an offer. A date without a year is
placed in the year that keeps it closest to today, so "till 5 Jan" read in
December means next January, not last January.
"""

from __future__ import annotations

import datetime as dt
import math
import re
from typing import Callable, Iterable, Optional, Tuple

from config.settings import NO_EXPIRY_TEXT

GST = dt.timezone(dt.timedelta(hours=4))
LIMITED_PERIOD_TEXT = "Limited Period"

Validity = Tuple[str, Optional[dt.date]]

_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10,
    "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_MON = r"(?:" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\.?(?![a-z])"
_ORD = r"(?:st|nd|rd|th)?"
_YEAR = r"(?:,?\s*(\d{4}))?"

# "05 Jan 2027", "5th January", "11December" (OCR often drops the space)
_DMY = rf"(\d{{1,2}}){_ORD}\s*(?:of\s+)?({_MON}){_YEAR}"
# "Jan 5, 2027", "Dec 03, 2026"
_MDY = rf"({_MON})\s*(\d{{1,2}}){_ORD}{_YEAR}"
# "31.12.2026", "04/12/2026", "8-12" (UAE sites write day first)
_NUM = r"(\d{1,2})[./-](\d{1,2})(?:[./-](\d{2}|\d{4}))?(?!\d)"

_ANY_TEXT_DATE = rf"(?:{_DMY}|{_MDY})"
_ANY_DATE = rf"(?:{_DMY}|{_MDY}|{_NUM})"

_END_WORDS = r"(?:till|until|untill|valid\s+upto|valid\s+up\s+to|valid\s+to|ends?(?:\s+on)?|expires?(?:\s+on)?|valid\s+thru)"


def today_gst() -> dt.date:
    return dt.datetime.now(GST).date()


def _clean(text: str) -> str:
    return " ".join(str(text or "").split())


def _month(token: str) -> Optional[int]:
    return _MONTHS.get(token.lower().rstrip("."))


def _with_year(day: int, month: int, year: Optional[int], today: dt.date) -> Optional[dt.date]:
    """Build a date; infer a missing year so the date lands closest to today."""
    if year is not None:
        if year < 100:
            year += 2000
        try:
            return dt.date(year, month, day)
        except ValueError:
            return None
    candidates = []
    for y in (today.year - 1, today.year, today.year + 1):
        try:
            candidates.append(dt.date(y, month, day))
        except ValueError:
            continue
    if not candidates:
        return None
    # A flyer's end date is almost always within a few months of today, so the
    # nearest calendar year is the right one ("till 5 Jan" in Dec = next Jan).
    return min(candidates, key=lambda d: abs((d - today).days))


def parse_date(token: str, today: dt.date, allow_numeric: bool = True) -> Optional[dt.date]:
    """Parse one date token in any supported format."""
    token = _clean(token)
    m = re.fullmatch(_DMY, token, re.IGNORECASE)
    if m:
        month = _month(m.group(2))
        if month:
            return _with_year(int(m.group(1)), month, int(m.group(3)) if m.group(3) else None, today)
    m = re.fullmatch(_MDY, token, re.IGNORECASE)
    if m:
        month = _month(m.group(1))
        if month:
            return _with_year(int(m.group(2)), month, int(m.group(3)) if m.group(3) else None, today)
    if allow_numeric:
        m = re.fullmatch(_NUM, token)
        if m and 1 <= int(m.group(2)) <= 12:
            return _with_year(int(m.group(1)), int(m.group(2)), int(m.group(3)) if m.group(3) else None, today)
    return None


def format_validity(end: dt.date) -> str:
    return f"Valid till {end:%d %b %Y}"


def _parse_iso(text: str) -> Optional[dt.date]:
    m = re.search(r"\b(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2}(?::\d{2})?)(Z|[+-]\d{2}:?\d{2})?)?", text)
    if not m:
        return None
    try:
        if m.group(2):
            stamp = f"{m.group(1)}T{m.group(2)}{(m.group(3) or '').replace('Z', '+00:00')}"
            value = dt.datetime.fromisoformat(stamp)
            if value.tzinfo is not None:
                value = value.astimezone(GST)
            return value.date()
        return dt.date.fromisoformat(m.group(1))
    except ValueError:
        return None


def _relative_end(text: str, today: dt.date) -> Optional[Validity]:
    lower = text.lower()
    if re.search(r"\bends?\s+today\b|\blast\s+day\b", lower):
        return text, today
    if re.search(r"\bends?\s+tomorrow\b", lower):
        return text, today + dt.timedelta(days=1)
    m = re.search(
        r"(?:\+?\s*(\d{1,3})\s*(day|days|week|weeks|month|months|hour|hours|hrs?)\s+(?:left|remaining))"
        r"|(?:(?:still\s+)?valid\s+for\s+(?:another\s+)?(\d{1,3}|an?|one)\s*(day|days|week|weeks|month|months|hour|hours|hrs?)\b)",
        lower,
    )
    if not m:
        return None
    amount_text = m.group(1) or m.group(3)
    unit = m.group(2) or m.group(4)
    amount = 1 if amount_text in {"a", "an", "one"} else int(amount_text)
    if unit.startswith("h"):
        days = math.ceil(amount / 24)
    elif unit.startswith("week"):
        days = amount * 7
    elif unit.startswith("month"):
        days = amount * 30
    else:
        days = amount
    return _clean(m.group(0)), today + dt.timedelta(days=days)


def parse_validity_text(text: str, today: Optional[dt.date] = None) -> Validity:
    """Return (validity text, END date) from free text.

    The end date is None when the text shows no end date. Expired listings
    tagged "EXPIRED" get yesterday's date so they are treated as expired.
    """
    today = today or today_gst()
    text = _clean(text)
    if not text:
        return NO_EXPIRY_TEXT, None

    # 1) ISO timestamps, e.g. D4D link titles "2026-12-14T19:59:00Z"
    iso = _parse_iso(text)
    if iso:
        return format_validity(iso), iso

    # 2) Explicit ranges: "From 14 Nov 2026 Till 25 Dec 2026",
    #    "Valid from 01 Dec 2026 to 15 Dec 2026", "28 Dec - 3 Jan",
    #    "04/12/2026 - 10/12/2026"
    m = re.search(
        rf"(?P<lead>(?:valid\s+)?(?:from\s+)?)(?P<start>{_ANY_DATE})\s*(?:till|until|to|[-–—])\s*(?P<end>{_ANY_DATE})",
        text, re.IGNORECASE,
    )
    if m:
        whole = m.group(0)
        # Numeric dates ("8-12") are only trusted with a year or a "valid/from"
        # lead-in, so random OCR numbers like "5-10" are not read as dates.
        numeric_ok = bool(re.search(r"\d{4}", whole)) or bool(m.group("lead").strip())
        end = parse_date(m.group("end"), today, allow_numeric=numeric_ok)
        start = parse_date(m.group("start"), today, allow_numeric=numeric_ok)
        if end:
            if start and start > end and not re.search(r"\d{4}", m.group("end")):
                # "28 Dec - 3 Jan": a year-less end date comes after its start.
                try:
                    end = end.replace(year=start.year + (1 if end.month < start.month else 0))
                except ValueError:
                    pass
            return _clean(whole), end

    # 3) "Till Limited Period" (ShoppingInformer): no end date by design.
    if re.search(r"\b(?:till|until)\s+limited\s+period\b", text, re.IGNORECASE):
        if re.search(r"\bexpired\b", text, re.IGNORECASE):
            return "EXPIRED", today - dt.timedelta(days=1)
        return LIMITED_PERIOD_TEXT, None

    # 4) "Valid till Dec 03, 2026", "valid until 8-12", "Ends on 5 Jan"
    m = re.search(rf"(?:valid\s+)?{_END_WORDS}\s*[:\-]?\s*({_ANY_DATE})", text, re.IGNORECASE)
    if m:
        token = m.group(0)
        date_tok = re.sub(rf"^(?:valid\s+)?{_END_WORDS}\s*[:\-]?\s*", "", token, flags=re.IGNORECASE)
        end = parse_date(date_tok, today, allow_numeric=True)
        if end:
            return _clean(token), end

    # 5) Relative: "+8 Days left", "Ends today", "Valid for 8 days"
    rel = _relative_end(text, today)
    if rel:
        return rel

    # 6) Compact ranges: "5 - 10 Dec", "11-13December", "1 - 15 December 2026", "Dec 1-15"
    m = re.search(rf"\b(\d{{1,2}})\s*[-–—&]\s*(\d{{1,2}}){_ORD}\s*({_MON}){_YEAR}", text, re.IGNORECASE)
    if m and _month(m.group(3)):
        end = _with_year(int(m.group(2)), _month(m.group(3)), int(m.group(4)) if m.group(4) else None, today)
        if end:
            return _clean(m.group(0)), end
    m = re.search(rf"\b({_MON})\s*(\d{{1,2}})\s*[-–—]\s*(\d{{1,2}}){_YEAR}", text, re.IGNORECASE)
    if m and _month(m.group(1)):
        end = _with_year(int(m.group(3)), _month(m.group(1)), int(m.group(4)) if m.group(4) else None, today)
        if end:
            return _clean(m.group(0)), end

    # 7) A bare "EXPIRED" tag
    if re.search(r"\bexpired\b", text, re.IGNORECASE):
        return "EXPIRED", today - dt.timedelta(days=1)

    return NO_EXPIRY_TEXT, None


def parse_validity_lines(lines: Iterable[dict], today: Optional[dt.date] = None) -> Validity:
    """OCR helper: lines are dicts with a "text" key (RapidOCR output)."""
    return parse_validity_text(" ".join(str(line.get("text", "")) for line in lines), today)


def is_expired(validity: Validity, today: Optional[dt.date] = None) -> bool:
    end = validity[1]
    return end is not None and end < (today or today_gst())


# ---------------------------------------------------------------------------
# Listing-card extraction (lxml elements)
# ---------------------------------------------------------------------------
def _element_text(element) -> str:
    titles = " ".join(str(t) for t in element.xpath("./@title | .//@title"))
    return _clean(f"{element.text_content()} {titles}")


def validity_near(
    element,
    today: dt.date,
    belongs_to_other_catalog: Callable[[object], bool],
    max_levels: int = 7,
) -> Optional[Validity]:
    """Validity printed in the same listing card as a catalog link.

    Walk up from the link until the container would also hold a different
    catalog's link (that container is the whole grid, not one card). Return
    the nearest container's validity, or None when the card shows none.
    """
    current = element
    for _ in range(max_levels + 1):
        if current is None:
            return None
        if current is not element and belongs_to_other_catalog(current):
            return None
        text = _element_text(current)
        if len(text) > 1500:
            return None
        found = parse_validity_text(text, today)
        if found[1] is not None or found[0] in {LIMITED_PERIOD_TEXT, "EXPIRED"}:
            return found
        current = current.getparent()
    return None
