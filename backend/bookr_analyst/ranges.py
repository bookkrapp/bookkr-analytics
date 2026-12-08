"""Date ranges and comparisons, as on Bookkr Ops (ops-dashboard range.js, compare.js).

Every bound is a naive UTC datetime built from IST boundaries; IST is a fixed
+05:30 with no daylight saving. Prisma timestamps are naive UTC, so these bounds
compare directly against them.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

IST = timedelta(hours=5, minutes=30)
DAY = timedelta(days=1)
MAX_DAYS = 92
PRESETS = ("today", "yesterday", "7d", "30d", "month")
COMPARES = ("same", "full")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


class RangeError(ValueError):
    pass


@dataclass(frozen=True)
class Range:
    preset: str
    start: datetime
    end: datetime
    prev_start: datetime
    prev_end: datetime
    key: str
    label: str
    previous_label: str
    compare: str = "same"

    @property
    def prev_month(self) -> str:
        """Short name of the month the previous window starts in ("Nov")."""
        return _MONTHS[(self.prev_start + IST).month - 1]

    @property
    def reached_of(self) -> str | None:
        """prev_month when comparing this month with the whole of last month (counts then read "62% of Nov"), else None."""
        return self.prev_month if self.preset == "month" and self.compare == "full" else None


def ist_day(column: str) -> str:
    """SQL for the IST calendar day of a naive-UTC timestamp column."""
    return f"({column} + interval '5 hours 30 minutes')::date"


def _ist_midnight(d: date) -> datetime:
    return datetime(d.year, d.month, d.day) - IST


def _month_start(year: int, month: int) -> datetime:
    year += (month - 1) // 12
    month = (month - 1) % 12 + 1
    return _ist_midnight(date(year, month, 1))


def _format(dt: datetime) -> str:
    f = dt + IST
    return f"{f.day:02d} {_MONTHS[f.month - 1]} {f.hour:02d}:{f.minute:02d}"


def _label(start: datetime, end: datetime) -> str:
    return f"{_format(start)} – {_format(end)} IST"


def _preset_windows(preset: str, now: datetime, compare: str = "same"):
    today = (now + IST).date()
    midnight = _ist_midnight(today)
    if preset == "today":
        return (midnight, now), (midnight - DAY, now - DAY)
    if preset == "yesterday":
        return (midnight - DAY, midnight), (midnight - 2 * DAY, midnight - DAY)
    if preset in ("7d", "30d"):
        span = (7 if preset == "7d" else 30) * DAY
        return (now - span, now), (now - 2 * span, now - span)
    month_start = _month_start(today.year, today.month)
    last_start = _month_start(today.year, today.month - 1)
    if compare == "full":
        return (month_start, now), (last_start, month_start)
    return (month_start, now), (last_start, min(last_start + (now - month_start), month_start))


def _parse_date(text: str | None) -> date | None:
    if not text or not _DATE_RE.match(text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _custom_windows(frm: str | None, to: str | None, now: datetime):
    start_day, end_day = _parse_date(frm), _parse_date(to)
    if start_day is None or end_day is None:
        raise RangeError("Use YYYY-MM-DD for from and to")
    if start_day > end_day:
        raise RangeError("From must be on or before To")
    if end_day > (now + IST).date():
        raise RangeError("To can't be in the future")
    if (end_day - start_day).days + 1 > MAX_DAYS:
        raise RangeError(f"Pick at most {MAX_DAYS} days")
    start = _ist_midnight(start_day)
    end = min(_ist_midnight(end_day) + DAY, now)
    return (start, end), (start - (end - start), start)


def parse_range(range_: str | None, frm: str | None, to: str | None, now: datetime,
                compare: str | None = None) -> Range:
    """`range_` is a preset (default today); `frm`/`to` are IST dates and win over it. `compare` is "same" (default)
    or "full" (this month against all of last month); "full" only matters for the month preset."""
    if compare not in (None, *COMPARES):
        raise RangeError("Unknown comparison")
    compare = compare or "same"
    if frm is not None or to is not None:
        preset = "custom"
        (start, end), (prev_start, prev_end) = _custom_windows(frm, to, now)
        key = f"custom:{frm}:{to}"
    else:
        preset = range_ or "today"
        if preset not in PRESETS:
            raise RangeError("Unknown range")
        (start, end), (prev_start, prev_end) = _preset_windows(preset, now, compare)
    if preset != "month":
        compare = "same"                                 # only the month preset has a choice of comparison
    key = "month:full" if compare == "full" else key if preset == "custom" else preset
    return Range(preset, start, end, prev_start, prev_end, key,
                 _label(start, end), _label(prev_start, prev_end), compare)


def _against(value, prev):
    """`(value, prev)` as floats to compare, or the answer without a comparison: None when either is missing or not
    finite or both are 0, `new` when only prev is 0."""
    if not _is_number(value) or not _is_number(prev):
        return None
    value, prev = float(value), float(prev)
    if not (math.isfinite(value) and math.isfinite(prev)):
        return None
    if prev == 0:
        return None if value == 0 else "new"
    return value, prev


def change(value, prev) -> str | None:
    """`+20%`, `−8%` (U+2212), `0%`, `new` when prev is 0, or None."""
    pair = _against(value, prev)
    if not isinstance(pair, tuple):
        return pair
    value, prev = pair
    pct = math.floor((value - prev) / prev * 100 + 0.5)  # JavaScript's Math.round
    if pct == 0:
        return "0%"
    return f"+{pct}%" if pct > 0 else f"−{-pct}%"


def _is_number(x) -> bool:
    return isinstance(x, (int, float, Decimal)) and not isinstance(x, bool)


_RATE_KEY = re.compile(r"(^|_)(pct|avg|rate|share|ratio|average|median)($|_)|per_100")


def _reached(value, prev, of: str) -> str | None:
    """`62% of Nov` for a count or amount; `new` when last month was 0; None when both are 0."""
    pair = _against(value, prev)
    if not isinstance(pair, tuple):
        return pair
    value, prev = pair
    return f"{math.floor(value / prev * 100 + 0.5)}% of {of}"


def compare_numbers(cur: dict, prev: dict | None, reached_of: str | None = None, _rate: bool = False) -> dict:
    """Same shape as `cur`, each leaf turned into {value, prev, change}.

    A section that failed (None where the previous period has a dict) stays None. With `reached_of` ("Nov"), counts
    and amounts say how much of that month was reached; rates and averages (the key or a parent's matches _RATE_KEY)
    keep the usual change.
    """
    out = {}
    for key, value in cur.items():
        before = prev.get(key) if isinstance(prev, dict) else None
        rate = _rate or bool(_RATE_KEY.search(str(key)))
        if isinstance(value, dict):
            out[key] = compare_numbers(value, before if isinstance(before, dict) else None, reached_of, rate)
        elif value is None and isinstance(before, dict):
            out[key] = None
        else:
            before = before if _is_number(before) else None
            ch = _reached(value, before, reached_of) if reached_of and not rate else change(value, before)
            out[key] = {"value": value, "prev": before, "change": ch}
    return out
