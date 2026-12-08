from datetime import datetime
from decimal import Decimal

import pytest

from bookr_analyst.ranges import RangeError, change, compare_numbers, parse_range

NOW = datetime(2026, 12, 7, 9, 2)


def u(*a):
    return datetime(*a)


def test_today():
    r = parse_range(None, None, None, NOW)
    assert (r.preset, r.start, r.end) == ("today", u(2026,12,6,18,30), NOW)
    assert (r.prev_start, r.prev_end) == (u(2026,12,5,18,30), u(2026,12,6,9,2))
    assert r.label == "07 Dec 00:00 – 07 Dec 14:32 IST" and r.key == "today"

def test_yesterday():
    r = parse_range("yesterday", None, None, NOW)
    assert (r.start, r.end, r.prev_start, r.prev_end) == (u(2026,12,5,18,30), u(2026,12,6,18,30), u(2026,12,4,18,30), u(2026,12,5,18,30))

def test_7d_and_30d_are_rolling():
    r = parse_range("7d", None, None, NOW)
    assert (r.start, r.end, r.prev_start, r.prev_end) == (u(2026,11,30,9,2), NOW, u(2026,11,23,9,2), u(2026,11,30,9,2))
    assert parse_range("30d", None, None, NOW).start == u(2026,11,7,9,2)

def test_month_and_its_previous():
    r = parse_range("month", None, None, NOW)
    assert (r.start, r.prev_start, r.prev_end) == (u(2026,11,30,18,30), u(2026,10,31,18,30), u(2026,11,7,9,2))

def test_month_previous_never_past_its_end():
    r = parse_range("month", None, None, u(2026,3,31,6,0))   # 31 Mar 11:30 IST
    assert (r.prev_start, r.prev_end) == (u(2026,1,31,18,30), u(2026,2,28,18,30))

def test_ist_midnight_edge():
    assert parse_range("today", None, None, u(2026,12,6,18,29)).start == u(2026,12,5,18,30)
    assert parse_range("today", None, None, u(2026,12,6,18,31)).start == u(2026,12,6,18,30)

def test_custom():
    r = parse_range(None, "2026-12-01", "2026-12-03", NOW)
    assert (r.start, r.end, r.prev_start, r.prev_end) == (u(2026,11,30,18,30), u(2026,12,3,18,30), u(2026,11,27,18,30), u(2026,11,30,18,30))
    assert r.key == "custom:2026-12-01:2026-12-03"

def test_custom_to_today_ends_now():
    assert parse_range(None, "2026-12-05", "2026-12-07", NOW).end == NOW

@pytest.mark.parametrize("args,msg", [
    ((None, "2026-12-01", "2026-12-08"), "To can't be in the future"),
    ((None, "2026-12-04", "2026-12-03"), "From must be on or before To"),
    ((None, "2026-09-06", "2026-12-07"), "Pick at most 92 days"),
    ((None, "2026-12-01", None), "Use YYYY-MM-DD for from and to"),
    (("90d", None, None), "Unknown range"),
])
def test_range_errors(args, msg):
    with pytest.raises(RangeError, match=msg): parse_range(*args, NOW)

def test_92_days_allowed():
    parse_range(None, "2026-09-07", "2026-12-07", NOW)

def test_change_strings():
    assert [change(120, 100), change(92, 100), change(100, 100), change(5, 0), change(0, 0), change(None, 3)] == \
           ["+20%", "−8%", "0%", "new", None, None]

def test_change_rounds_half_up_like_javascript():
    assert change(1005, 1000) == "+1%"   # 0.5% rounds up, as Math.round does
    assert change(995, 1000) == "0%"     # -0.5% rounds to -0, shown as 0%

def test_compare_numbers_nested():
    assert compare_numbers({"a": 1, "b": {"c": 2}}, {"a": 2, "b": {"c": 2}}) == \
        {"a": {"value": 1, "prev": 2, "change": "−50%"}, "b": {"c": {"value": 2, "prev": 2, "change": "0%"}}}
    assert compare_numbers({"a": 3}, None) == {"a": {"value": 3, "prev": None, "change": None}}

def test_decimal_and_non_finite_values():
    assert change(Decimal("120"), Decimal("100")) == "+20%"
    assert compare_numbers({"g": Decimal("5.5")}, {"g": 5})["g"]["change"] == "+10%"
    assert change(float("nan"), 1) is None


# --- compare=full ----------------------------------------------------------------------------------------------

def test_month_full_previous_window_and_key():
    r = parse_range("month", None, None, NOW, "full")
    assert (r.prev_start, r.prev_end) == (u(2026,10,31,18,30), u(2026,11,30,18,30))
    assert r.key == "month:full" and r.compare == "full" and r.reached_of == "Nov"
    assert r.previous_label == "01 Nov 00:00 – 01 Dec 00:00 IST"
    same = parse_range("month", None, None, NOW)
    assert same.key == "month" and same.compare == "same" and same.reached_of is None
    assert parse_range("month", None, None, NOW, "same") == same


def test_compare_full_ignored_for_other_ranges():
    for args in (("7d", None, None), (None, "2026-12-01", "2026-12-03"), ("today", None, None)):
        r = parse_range(*args, NOW, "full")
        assert r == parse_range(*args, NOW) and r.compare == "same" and r.reached_of is None


def test_unknown_compare_is_an_error():
    with pytest.raises(RangeError, match="Unknown comparison"):
        parse_range("month", None, None, NOW, "half")


def test_live_page_bad_compare_is_400_and_range_info():
    from fastapi import HTTPException
    from bookr_analyst import live_page
    with pytest.raises(HTTPException) as e:
        live_page.range_or_400("month", None, None, NOW, "half")
    assert e.value.status_code == 400 and e.value.detail == "Unknown comparison"
    assert live_page.range_info(live_page.range_or_400("month", None, None, NOW, "full"))["compare"] == "full"
    assert live_page.range_info(live_page.range_or_400("7d", None, None, NOW))["compare"] == "same"


def test_reached_strings():
    cur = {"bookings": 6, "gone": 3, "none": 0, "avg": 5, "success_pct": 50,
           "flights_per_100": 4, "bookings_per_100": {"flights": 6, "hotels": 3}, "nest": {"count": 2, "down_pct": 10}}
    prev = {"bookings": 10, "gone": 0, "none": 0, "avg": 10, "success_pct": 100,
            "flights_per_100": 8, "bookings_per_100": {"flights": 3, "hotels": 6}, "nest": {"count": 4, "down_pct": 20}}
    out = compare_numbers(cur, prev, "Nov")
    assert out["bookings"]["change"] == "60% of Nov"
    assert out["gone"]["change"] == "new" and out["none"]["change"] is None
    assert out["avg"]["change"] == "−50%" and out["success_pct"]["change"] == "−50%"
    assert out["flights_per_100"]["change"] == "−50%"
    assert out["bookings_per_100"]["flights"]["change"] == "+100%"
    assert out["bookings_per_100"]["hotels"]["change"] == "−50%"
    assert out["nest"]["count"]["change"] == "50% of Nov" and out["nest"]["down_pct"]["change"] == "−50%"
    assert compare_numbers({"a": 6}, {"a": 10})["a"]["change"] == "−40%"   # no reached_of: unchanged
