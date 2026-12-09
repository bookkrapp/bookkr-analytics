"""Offline tests for the Home readers: no database is touched. A fake connection records every statement and
returns what the test says (nothing by default), so the SQL's placeholders, shape and column use are checked."""
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

from bookr_analyst import db
from bookr_analyst.readers import bookings, groups, payments, support, users

NOW = datetime(2026, 12, 7, 6, 30)
START, END = datetime(2026, 12, 6, 18, 30), datetime(2026, 12, 7, 6, 30)
EX = ["u1", "u2"]


class FakeCursor:
    def __init__(self, names, rows):
        self.description = [(n,) for n in names]
        self._rows = rows

    def fetchall(self):
        return self._rows


class FakeCon:
    """Records (sql, params); `answer(sql)` may return (column names, rows), default no rows."""

    def __init__(self, answer=None):
        self.sent, self.answer = [], answer

    def execute(self, sql, params=None):
        self.sent.append((sql, params))
        names, rows = self.answer(sql) if self.answer else ([], [])
        return FakeCursor(names, rows)


# name -> call(con) for every reader
CALLS = {
    "products": lambda c: bookings.read_products(c, START, END, EX),
    "daily": lambda c: bookings.read_daily(c, START, END, EX),
    "signups": lambda c: users.read_signups(c, START, END, EX),
    "signup_methods": lambda c: users.read_signup_methods(c, START, END, EX),
    "active_people": lambda c: users.read_active_people(c, START, END, EX),
    "user_counts": lambda c: users.read_user_counts(c, NOW, EX),
    "raised": lambda c: support.read_raised(c, START, END, EX),
    "support_now": lambda c: support.read_support_now(c, NOW, EX),
    "paid_not_booked": lambda c: payments.read_paid_not_booked(c, NOW, EX),
    "stuck": lambda c: payments.read_stuck(c, NOW, EX),
    "signups_7d": lambda c: users.read_signups_7d(c, NOW, EX),
    "group_pulse": lambda c: groups.read_group_pulse(c, START, END, EX),
}

P = {"confirmed": 0, "with_wallet": 0, "not_inr": 0, "inr_confirmed": 0, "gbv": 0, "wallet": 0, "cancelled": 0,
     "failed": 0, "abandoned": 0}
EMPTY = {
    "products": {"flights": {**P, "flights_booked": 0, "tickets_booked": 0}, "hotels": {**P, "room_nights": 0}},
    "daily": [],
    "signups": {"accounts": 0},
    "signup_methods": {"email": 0, "google": 0, "apple": 0, "other": 0, "with_phone": 0, "guests": 0},
    "active_people": {"accounts": {"total": 0, "web": 0, "app": 0}, "guests": {"total": 0, "web": 0, "app": 0}},
    "raised": {"raised": 0},
    "support_now": {"open": 0, "awaiting": 0, "high": 0, "medium": 0, "low": 0, "oldest_wait_min": None, "over_24h": 0},
    "paid_not_booked": [],
    "stuck": [],
    "signups_7d": [],
    "group_pulse": {"formed": 0, "active_members": 0},
}
NO_CHANGE = {"value": 0, "prev": 0, "change": None}
EMPTY["user_counts"] = {a: {"today": 0, "yesterday": 0, "week": NO_CHANGE} for a in ("accounts", "guests")}


@pytest.mark.parametrize("name", CALLS)
def test_empty_database_gives_zeros(name):
    assert CALLS[name](FakeCon()) == EMPTY[name]


def _placeholders(sql):
    return set(re.findall(r"\$([A-Za-z_]\w*)", sql))


def _strip_groups(text, keyword):
    """Remove `KEYWORD ( ... )` groups (balanced); FILTER and EXISTS only test columns."""
    while True:
        m = re.search(keyword + r"\s*\(", text, re.I)
        if not m:
            return text
        j, depth = m.end(), 1
        while depth:
            depth += {"(": 1, ")": -1}.get(text[j], 0)
            j += 1
        text = text[:m.start()] + " " + text[j:]


PERSONAL = re.compile(r"\b(email|phone)\b|passwordHash")


def _select_list(sql):
    """Every `SELECT ... FROM` list (CTEs, UNION branches, subqueries) joined: comments, FILTER/EXISTS groups and
    `AS alias` names removed."""
    body = _strip_groups(_strip_groups(re.sub(r"--[^\n]*", "", sql), "FILTER"), "EXISTS")
    body = re.sub(r"\bAS\s+\w+", " ", body)
    return " ; ".join(re.findall(r"\bSELECT\b(.*?)\bFROM\b", body, re.S | re.I))


@pytest.mark.parametrize("name", CALLS)
def test_every_statement_is_clean(name):
    con = FakeCon()
    CALLS[name](con)
    assert con.sent
    for sql, params in con.sent:
        assert isinstance(params, dict)
        used = _placeholders(sql)
        assert used == set(params), (used, set(params))
        pg = db.to_pg(sql, params)
        assert not re.search(r"\$\w", pg)
        assert re.match(r"\s*(SELECT|WITH)\b", sql)
        # email, phone and passwordHash may only be tested in FILTER/EXISTS/WHERE, never selected
        assert not PERSONAL.search(_select_list(sql))


def test_select_list_check_catches_a_leak():
    assert PERSONAL.search(_select_list('SELECT u.email, 1 FROM "User" u'))
    assert PERSONAL.search(_select_list('WITH x AS (SELECT 1 FROM t) SELECT u.email FROM "User" u'))
    assert PERSONAL.search(_select_list('SELECT a FROM t UNION ALL SELECT u.phone FROM "User" u'))
    assert PERSONAL.search(_select_list('SELECT lower(email) AS x FROM "User"'))
    assert not PERSONAL.search(_select_list('SELECT count(*) FILTER (WHERE u.phone <> \'\') AS with_phone FROM "User" u'))


def test_excluded_is_bound_as_a_list_never_none():
    con = FakeCon()
    users.read_signups(con, START, END, [])
    assert con.sent[0][1]["excluded"] == []


def test_products_shape_and_rounding():
    row = ["confirmed", "with_wallet", "not_inr", "inr_confirmed", "gbv", "wallet", "cancelled", "failed", "abandoned"]
    con = FakeCon(lambda sql: (row, [(5, 2, 1, 4, 1234.567, 10.005, 3, 2, 1)]))
    out = bookings.read_products(con, START, END, EX)
    assert out["flights"]["gbv"] == 1234.57 and out["flights"]["wallet"] == 10.01
    assert out["flights"]["abandoned"] == 1 and set(out["hotels"]) == set(P)
    flight_sql, hotel_sql = con.sent[0][0], con.sent[1][0]
    assert "'User abandoned payment'" in flight_sql and "FILTER (WHERE FALSE)" in hotel_sql
    assert '"FlightBooking"' in flight_sql and '"HotelBookingState"' in hotel_sql and "amount / 100.0" in hotel_sql


def test_rupees_rounds_half_up_and_treats_none_as_zero():
    from bookr_analyst.readers import rupees
    assert rupees(None) == 0 and rupees(10.005) == 10.01 and rupees(99.999) == 100.0 and rupees(0) == 0


def test_paid_not_booked_without_an_amount_is_zero_rupees():
    names = ["product", "booking_id", "payment_id", "inr", "state", "age_min"]
    out = payments.read_paid_not_booked(FakeCon(lambda s: (names, [("Hotel", "b2", None, None, "wallet", 31)])), NOW, EX)
    assert out[0]["inr"] == 0


def test_daily_covers_the_ist_days_and_returns_rows():
    con = FakeCon(lambda sql: (["day", "flights", "hotels", "signups", "gbv"], [("2026-12-07", 3, 1, 2, 1500.555)]))
    # gbv is flights and hotels together, to the paisa
    assert bookings.read_daily(con, START, END, EX) == [
        {"day": "2026-12-07", "flights": 3, "hotels": 1, "signups": 2, "gbv": 1500.56}]
    sql = con.sent[0][0]
    assert "generate_series" in sql and "interval '1 microsecond'" in sql and "ops.accounts_created" in sql


def test_user_counts_windows_and_week_comparison():
    names = ["guest", "today", "yesterday", "week", "prev_week"]
    con = FakeCon(lambda sql: (names, [(False, 4, 3, 12, 10), (True, 1, 0, 2, 0)]))
    out = users.read_user_counts(con, NOW, EX)
    assert out["accounts"]["today"] == 4 and out["accounts"]["week"] == {"value": 12, "prev": 10, "change": "+20%"}
    assert out["guests"]["week"]["change"] == "new"
    p = con.sent[0][1]
    assert p["today_start"] == datetime(2026, 12, 6, 18, 30)          # IST midnight
    assert p["today_end"] == p["week_end"] == datetime(2026, 12, 7, 6, 35)  # now + 5 min
    assert p["yesterday_start"] == datetime(2026, 12, 5, 18, 30) and p["yesterday_end"] == p["today_start"]
    assert p["week_start"] == datetime(2026, 11, 30, 6, 30) and p["prev_week_end"] == p["week_start"]


def test_support_now_maps_awaiting():
    def answer(sql):
        if "status::text <> 'CLOSED'" in sql:
            return ["n"], [(9,)]
        return (["total", "high", "medium", "low", "oldest_wait_min", "over_24h"], [(4, 1, 2, 1, 130, 2)])
    assert support.read_support_now(FakeCon(answer), NOW, EX) == {
        "open": 9, "awaiting": 4, "high": 1, "medium": 2, "low": 1, "oldest_wait_min": 130, "over_24h": 2}


def test_support_now_reads_only_columns_ops_is_granted():
    """Ops grants SupportTicket column by column: userId, status, priority, lastMessageAt, createdAt. "Open" is
    status not CLOSED (spec 7.2), so a missing closedAt grant can't blank Open, Awaiting and over-24 h."""
    con = FakeCon()
    support.read_support_now(con, NOW, EX)
    sql = " ".join(s for s, _ in con.sent)
    assert "closedAt" not in sql
    assert set(re.findall(r'"(\w+)"', sql)) <= {"SupportTicket", "userId", "status", "priority", "lastMessageAt",
                                                 "createdAt"}


def test_paid_not_booked_rounds_inr():
    names = ["product", "booking_id", "payment_id", "inr", "state", "age_min"]
    out = payments.read_paid_not_booked(FakeCon(lambda s: (names, [("Flight", "b1", "pay_1", 99.999, "held", 45)])), NOW, EX)
    assert out == [{"product": "Flight", "booking_id": "b1", "payment_id": "pay_1", "inr": 100.0, "state": "held", "age_min": 45}]


def test_payment_constants_match_ops():
    assert (payments.LIVE_DAYS, payments.STUCK_MINUTES, payments.LIST_LIMIT) == (30, 30, 20)
    con = FakeCon()
    payments.read_stuck(con, NOW, EX)
    assert "LIMIT 20" in con.sent[0][0] and "interval '30 days'" in con.sent[0][0]


def test_active_window_constants():
    assert users.ACTIVE_WINDOW.total_seconds() == 300 and users.CLOCK_AHEAD.total_seconds() == 300


def test_check_live_readers_without_url_exits_2():
    script = Path(__file__).resolve().parents[1] / "scripts" / "check_live.py"
    env = {"PATH": "/usr/bin:/bin", "SOURCE_DATABASE_URL": ""}
    r = subprocess.run([sys.executable, str(script), "--readers"], capture_output=True, text=True, env=env,
                       cwd=script.parents[1])
    assert r.returncode == 2 and "SOURCE_DATABASE_URL is not set" in r.stderr and r.stdout == ""


def test_signups_7d_is_the_last_seven_ist_days():
    con = FakeCon()
    users.read_signups_7d(con, NOW, EX)
    params = con.sent[0][1]
    # NOW is 12:00 IST on 7 Dec: from 1 Dec 00:00 IST (30 Nov 18:30 UTC) to now
    assert params["start"] == datetime(2026, 11, 30, 18, 30) and params["end"] == NOW
    rows = [(f"2026-12-0{d}", d) for d in range(1, 8)]
    out = users.read_signups_7d(FakeCon(lambda sql: (["day", "signups"], rows)), NOW, EX)
    assert out[0] == {"day": "2026-12-01", "signups": 1} and len(out) == 7


def test_group_active_members_leave_out_excluded_people():
    con = FakeCon()
    groups.read_group_pulse(con, START, END, EX)
    sql = con.sent[0][0]
    assert 'count(DISTINCT "userId") FILTER (WHERE role::text = \'USER\' AND NOT ("userId" = ANY($excluded::text[])))' in sql
    con = FakeCon(lambda q: (["formed", "active_members"], [(2, 5)]))
    assert groups.read_group_pulse(con, START, END, EX) == {"formed": 2, "active_members": 5}
