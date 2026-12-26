"""
Resolve the time expressions people use ("yesterday", "back in January",
"two weeks ago", "for the next month") against the day something was said.
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import List, Optional, Tuple

MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July",
               "August", "September", "October", "November", "December")
_MONTHS = {name.lower(): i + 1 for i, name in enumerate(MONTH_NAMES)}
_MONTHS.update({name[:3].lower(): i + 1 for i, name in enumerate(MONTH_NAMES)})
_MONTHS["sept"] = 9
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
            "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
            "couple of": 2, "a couple of": 2, "few": 3, "a few": 3, "several": 3}

MONTH = (r"(?:january|february|march|april|may|june|july|august|september|october|november|"
         r"december|jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec)\b\.?")
WEEKDAY = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
COUNT = (r"(?:\d{1,3}|a couple of|couple of|a few|few|several|a|an|one|two|three|four|five|six|"
         r"seven|eight|nine|ten|eleven|twelve)")
YEAR = r"(?:19|20)\d{2}"


@dataclass(frozen=True)
class TimeRef:
    start: datetime
    end: datetime               # exclusive
    precision: str              # day | week | weekend | month | year
    text: str
    span: Tuple[int, int]
    kind: str = "point"         # point | since | until


def _day(value: datetime) -> datetime:
    return datetime(value.year, value.month, value.day)


def add_months(value: datetime, months: int) -> datetime:
    year, month = divmod(value.year * 12 + value.month - 1 + months, 12)
    month += 1
    return value.replace(year=year, month=month, day=min(value.day, calendar.monthrange(year, month)[1]))


def _shift(value: datetime, count: int, unit: str) -> datetime:
    if unit == "day":
        return value + timedelta(days=count)
    if unit == "week":
        return value + timedelta(weeks=count)
    if unit == "month":
        return add_months(value, count)
    return add_months(value, 12 * count)


def _count(word: str) -> int:
    return int(word) if word.isdigit() else _NUMBERS.get(word, 1)


def _month_number(word: str) -> int:
    return _MONTHS[word.rstrip(".").lower()]


def _safe_date(year: int, month: int, day: int) -> Optional[datetime]:
    try:
        return datetime(year, month, day)
    except ValueError:
        return None


def find_times(text: str, anchor: datetime, future: Optional[bool] = None) -> List[TimeRef]:
    """Every time expression in `text`, resolved relative to `anchor`."""
    low = (text or "").lower()
    today = _day(anchor)
    if future is None:
        future = bool(re.search(r"\b(?:will|going to|next|due|upcoming|tomorrow|planning)\b", low))
    found: List[TimeRef] = []

    def add(match, start, end, precision, kind="point"):
        if start is not None:
            found.append(TimeRef(start, end, precision, match.group(0), match.span(), kind))

    def day(match, value, kind="point"):
        if value is not None:
            add(match, value, value + timedelta(days=1), "day", kind)

    for m in re.finditer(r"\bthe day before yesterday\b", low):
        day(m, today - timedelta(days=2))
    for m in re.finditer(r"\b(?:yesterday|last night)\b", low):
        day(m, today - timedelta(days=1))
    for m in re.finditer(r"\b(?:today|tonight|this (?:morning|afternoon|evening))\b", low):
        day(m, today)
    for m in re.finditer(r"\btomorrow\b", low):
        day(m, today + timedelta(days=1))

    for m in re.finditer(rf"\b({COUNT})\s+(day|week|month|year)s?\s+ago\b", low):
        count, unit = _count(m.group(1)), m.group(2)
        start = _shift(today, -count, unit)
        if unit in ("day", "week"):
            day(m, start)
        elif unit == "month":
            add(m, datetime(start.year, start.month, 1), add_months(datetime(start.year, start.month, 1), 1), "month")
        else:
            add(m, datetime(start.year, 1, 1), datetime(start.year + 1, 1, 1), "year")

    monday = today - timedelta(days=today.weekday())
    for m in re.finditer(r"\b(last|next|this)\s+(week|month|year|weekend)\b", low):
        which, unit = m.group(1), m.group(2)
        offset = {"last": -1, "this": 0, "next": 1}[which]
        if unit == "week":
            start = monday + timedelta(weeks=offset)
            add(m, start, start + timedelta(weeks=1), "week")
        elif unit == "weekend":
            saturday = monday + timedelta(days=5, weeks=offset)
            if which == "last" and saturday + timedelta(days=1) >= today:
                saturday -= timedelta(weeks=1)
            add(m, saturday, saturday + timedelta(days=2), "weekend")
        elif unit == "month":
            start = add_months(datetime(today.year, today.month, 1), offset)
            add(m, start, add_months(start, 1), "month")
        else:
            add(m, datetime(today.year + offset, 1, 1), datetime(today.year + offset + 1, 1, 1), "year")

    for m in re.finditer(rf"\b(last|next|this past|this|on|past)\s+({WEEKDAY})\b", low):
        which, target = m.group(1), _WEEKDAYS.index(m.group(2))
        back = (today.weekday() - target - 1) % 7 + 1
        ahead = (target - today.weekday()) % 7
        if which in ("last", "past", "this past"):
            day(m, today - timedelta(days=back))
        elif which == "next":
            day(m, today + timedelta(days=ahead or 7))
        elif which == "this" or future:
            day(m, today + timedelta(days=ahead))
        else:
            day(m, today if ahead == 0 else today - timedelta(days=back))

    def resolve_year(month: int, dom: int, year: Optional[str]) -> int:
        if year:
            return int(year)
        candidate = _safe_date(today.year, month, dom) or datetime(today.year, month, 28)
        if future and candidate < today:
            return today.year + 1
        if not future and candidate > today:
            return today.year - 1
        return today.year

    for m in re.finditer(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({MONTH})(?:,?\s+({YEAR}))?", low):
        dom, month = int(m.group(1)), _month_number(m.group(2))
        day(m, _safe_date(resolve_year(month, dom, m.group(3)), month, dom))
    for m in re.finditer(rf"\b({MONTH})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+({YEAR}))?", low):
        month, dom = _month_number(m.group(1)), int(m.group(2))
        day(m, _safe_date(resolve_year(month, dom, m.group(3)), month, dom))

    for m in re.finditer(rf"\b(back in|in|last|during|since|until|till|this past)\s+({MONTH})(?:,?\s+({YEAR}))?", low):
        prefix, month = m.group(1), _month_number(m.group(2))
        year = resolve_year(month, 1, m.group(3))
        if not m.group(3) and prefix in ("last", "back in") and datetime(year, month, 1) >= datetime(today.year, today.month, 1):
            year -= 1
        start = datetime(year, month, 1)
        kind = "since" if prefix == "since" else "until" if prefix in ("until", "till") else "point"
        add(m, start, add_months(start, 1), "month", kind)
    for m in re.finditer(rf"\b({MONTH})\s+({YEAR})\b", low):
        start = datetime(int(m.group(2)), _month_number(m.group(1)), 1)
        add(m, start, add_months(start, 1), "month")

    for m in re.finditer(rf"\b(back in|in|since|until|till|of|during|year)\s+({YEAR})\b", low):
        prefix, year = m.group(1), int(m.group(2))
        kind = "since" if prefix == "since" else "until" if prefix in ("until", "till") else "point"
        add(m, datetime(year, 1, 1), datetime(year + 1, 1, 1), "year", kind)

    # Keep the longest match where expressions overlap, then order by position.
    chosen: List[TimeRef] = []
    for ref in sorted(found, key=lambda r: (r.span[0] - r.span[1], r.span[0])):
        if all(ref.span[1] <= other.span[0] or ref.span[0] >= other.span[1] for other in chosen):
            chosen.append(ref)
    return sorted(chosen, key=lambda r: r.span[0])


def duration_end(text: str, anchor: datetime) -> Optional[datetime]:
    """When a temporary statement stops applying, or None if it is not temporary."""
    low = (text or "").lower()
    today = _day(anchor)
    m = re.search(rf"\bfor\s+(?:the\s+)?(?:next\s+)?({COUNT})\s+(day|week|month|year)s?\b", low)
    if m:
        return _shift(today, _count(m.group(1)), m.group(2))
    if re.search(r"\bthis week\b", low):
        return today - timedelta(days=today.weekday()) + timedelta(weeks=1)
    if re.search(r"\bthis month\b", low):
        return add_months(datetime(today.year, today.month, 1), 1)
    if re.search(r"\bthis semester\b", low):
        return add_months(today, 4)
    if re.search(r"\b(?:today|tonight)\b", low):
        return today + timedelta(days=1)
    if re.search(r"\b(?:temporarily|for now|for a while|for the time being)\b", low):
        return today + timedelta(days=30)
    return None


def format_date(value: datetime) -> str:
    return f"{value.day} {MONTH_NAMES[value.month - 1]} {value.year}"


def format_time(start: datetime, precision: str, anchor: Optional[datetime] = None) -> str:
    """State a date no more precisely than the source did."""
    if precision == "year":
        return str(start.year)
    if precision == "month":
        return f"{MONTH_NAMES[start.month - 1]} {start.year}"
    if precision in ("week", "weekend") and anchor is not None:
        relation = "before" if start < anchor else "after"
        return f"the {precision} {relation} {format_date(anchor)}"
    return format_date(start)
