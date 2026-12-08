"""The live Support endpoint: GET /api/support. API tests patch the readers on `support_api` and fake the transaction;
reader tests run the real SQL builders against the recording connection from tests/test_readers.py."""
import re
import threading
from contextlib import contextmanager
from datetime import datetime

import psycopg
import pytest
from fastapi.testclient import TestClient

from bookr_analyst import api, auth, live, live_page, support_api
from bookr_analyst.ranges import parse_range
from bookr_analyst.readers import support
from test_readers import END, EX, NOW as READ_NOW, START, FakeCon, PERSONAL, _placeholders, _select_list

NOW = datetime(2026, 12, 7, 10, 0, 0)
R7 = parse_range("7d", None, None, NOW)
PREV_STARTS = {parse_range(p, None, None, NOW).prev_start for p in ("today", "7d", "30d")}
TICKET = {"number": 12, "priority": "HIGH", "status": "OPEN", "created_at": "2026-12-06T10:00:00Z",
          "last_message_at": "2026-12-06T11:00:00Z", "waiting_min": 90, "guest": False}


class Stubs:
    def __init__(self):
        self.calls, self.cons = {}, {}
        self.fail, self.fail_prev = set(), set()
        self.lock = threading.Lock()

    def make(self, name, fn):
        def stub(con, *args):
            with self.lock:
                self.calls.setdefault(name, []).append(args)
                self.cons.setdefault(name, []).append(con)
            if name in self.fail or (name in self.fail_prev and args[0] in PREV_STARTS):
                raise psycopg.errors.UndefinedTable("missing")
            return fn(args)
        return stub


@pytest.fixture
def env(monkeypatch):
    live.clear_cache()
    auth._auth = None
    s = Stubs()

    class Con:
        def execute(self, sql, params=None):
            return self

    @contextmanager
    def tx():
        yield Con()

    monkeypatch.setattr(live, "transaction", tx)
    monkeypatch.setattr(live, "excluded", lambda con, errors: {"ids": ["u1"], "accounts": 1})
    monkeypatch.setattr(live_page, "utcnow", lambda: NOW)
    monkeypatch.setattr(support_api, "read_support_numbers", s.make("numbers", lambda a: {
        "raised": 4 if a[0] in PREV_STARTS else 6, "closed": 2 if a[0] in PREV_STARTS else 3}))
    monkeypatch.setattr(support_api, "read_support_now", s.make("now", lambda a: {"open": 5, "awaiting": 2}))
    monkeypatch.setattr(support_api, "read_median_hours_to_close", s.make("median", lambda a: 7.5))
    monkeypatch.setattr(support_api, "read_daily_support", s.make("daily", lambda a: [{"day": "2026-12-06", "raised": 1, "closed": 2}]))
    monkeypatch.setattr(support_api, "read_ticket_list", s.make("tickets", lambda a: [dict(TICKET)]))
    s.client = TestClient(api.app)
    return s


def test_support_compares_windows(env):
    r = env.client.get("/api/support?range=7d")
    assert r.status_code == 200
    body = r.json()
    assert body["numbers"]["raised"] == {"value": 6, "prev": 4, "change": "+50%"}
    assert body["numbers"]["closed"] == {"value": 3, "prev": 2, "change": "+50%"}
    assert body["now"] == {"open": 5, "awaiting": 2} and body["median_hours_to_close"] == 7.5
    assert body["daily"] == [{"day": "2026-12-06", "raised": 1, "closed": 2}]
    assert body["tickets"] == [TICKET] and body["tickets_limit"] == 200
    assert env.calls["numbers"] == [(R7.start, R7.end, ["u1"]), (R7.prev_start, R7.prev_end, ["u1"])]
    assert env.calls["now"] == [(NOW, ["u1"])]
    assert env.calls["tickets"] == [(NOW, R7.start, R7.end, ["u1"])]
    assert body["read_at"] == "2026-12-07T10:00:00Z" and body["excluded_accounts"] == 1 and body["errors"] == {}
    assert body["range"]["preset"] == "7d"


def test_ticket_rows_carry_no_text(env):
    body = env.client.get("/api/support?range=7d").json()
    assert set(body["tickets"][0]) == {"number", "priority", "status", "created_at", "last_message_at", "waiting_min", "guest"}


def test_daily_null_for_a_single_day(env):
    assert env.client.get("/api/support?range=today").json()["daily"] is None
    assert "daily" not in env.calls


def test_a_failing_section_blanks_only_itself(env):
    env.fail.add("tickets")
    body = env.client.get("/api/support?range=7d").json()
    assert body["tickets"] is None and body["errors"]["tickets"].startswith("Not readable yet")
    assert body["numbers"]["raised"]["value"] == 6 and body["now"] is not None
    live.clear_cache()
    env.fail.clear()
    env.fail.add("now")
    body = env.client.get("/api/support?range=7d").json()
    assert body["now"] is None and "now" in body["errors"] and body["median_hours_to_close"] == 7.5


def test_numbers_failure_blanks_numbers(env):
    env.fail.add("numbers")
    body = env.client.get("/api/support?range=7d").json()
    assert body["numbers"] is None and "numbers" in body["errors"] and body["tickets"] is not None


@pytest.mark.parametrize("url,detail", [
    ("/api/support?range=90d", "Unknown range"),
    ("/api/support?from=2026-08-01&to=2026-12-01", "Pick at most 92 days"),
])
def test_bad_range_400(env, url, detail):
    r = env.client.get(url)
    assert r.status_code == 400 and r.json() == {"detail": detail}


def test_live_unavailable_503(env, monkeypatch):
    @contextmanager
    def busy():
        raise live.LiveUnavailable("busy")
        yield
    monkeypatch.setattr(live, "transaction", busy)
    assert env.client.get("/api/support").status_code == 503


# ---- readers ----

READERS = {
    "closed": lambda c: support.read_closed(c, START, END, EX),
    "numbers": lambda c: support.read_support_numbers(c, START, END, EX),
    "median": lambda c: support.read_median_hours_to_close(c, START, END, EX),
    "daily": lambda c: support.read_daily_support(c, START, END, EX),
    "tickets": lambda c: support.read_ticket_list(c, READ_NOW, START, END, EX),
}


@pytest.mark.parametrize("name,empty", [("closed", {"closed": 0}), ("numbers", {"raised": 0, "closed": 0}),
                                         ("median", None), ("daily", []), ("tickets", [])])
def test_zero_rows(name, empty):
    assert READERS[name](FakeCon()) == empty


@pytest.mark.parametrize("name", READERS)
def test_support_sql_is_clean(name):
    con = FakeCon()
    READERS[name](con)
    assert con.sent
    for sql, params in con.sent:
        assert _placeholders(sql) == set(params)
        assert re.match(r"\s*(SELECT|WITH)\b", sql)
        assert not PERSONAL.search(_select_list(sql))
        assert "subject" not in sql.lower() and "SupportMessage" not in sql  # no ticket text


def test_median_rounds_to_one_decimal():
    con = FakeCon(lambda sql: (["h"], [(7.4567,)]))
    assert support.read_median_hours_to_close(con, START, END, EX) == 7.5
