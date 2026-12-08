"""The live Ratings & errors endpoint: GET /api/quality/live. API tests patch the readers on `quality_api` and fake the
transaction; reader tests run the real SQL builders against the recording connection from tests/test_readers.py."""
import re
import threading
from contextlib import contextmanager
from datetime import datetime

import psycopg
import pytest
from fastapi.testclient import TestClient

from bookr_analyst import api, auth, live, live_page, quality_api
from bookr_analyst.ranges import parse_range
from bookr_analyst.readers import quality
from test_readers import END, EX, FakeCon, PERSONAL, START, _placeholders, _select_list

NOW = datetime(2026, 12, 7, 10, 0, 0)
R7 = parse_range("7d", None, None, NOW)
PREV_STARTS = {parse_range(p, None, None, NOW).prev_start for p in ("today", "7d", "30d")}
DOWN = {"at": "2026-12-06T10:00:00Z", "comment": "bad", "chat_session_id": "c1"}


class Stubs:
    def __init__(self):
        self.calls = {}
        self.fail, self.fail_prev = set(), set()
        self.lock = threading.Lock()

    def make(self, name, fn):
        def stub(con, *args):
            with self.lock:
                self.calls.setdefault(name, []).append(args)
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
    monkeypatch.setattr(quality_api, "read_rating_numbers", s.make("numbers", lambda a: (
        {"up": 8, "down": 2, "down_pct": 20.0} if a[0] in PREV_STARTS else {"up": 9, "down": 3, "down_pct": 25.0})))
    monkeypatch.setattr(quality_api, "read_latest_down", s.make("latest_down", lambda a: [dict(DOWN)]))
    monkeypatch.setattr(quality_api, "read_errors_daily", s.make("errors_daily", lambda a: [{"day": "2026-12-06", "n": 4}]))
    monkeypatch.setattr(quality_api, "read_errors_by_endpoint", s.make("by_endpoint", lambda a: [{"path": "/api/x/:id", "n": 4}]))
    monkeypatch.setattr(quality_api, "read_latest_errors", s.make("latest_errors", lambda a: [{"at": "2026-12-06T10:00:00Z", "path": "/api/x/:id", "status": "500"}]))
    s.client = TestClient(api.app)
    return s


def test_quality_compares_windows(env):
    r = env.client.get("/api/quality/live?range=7d")
    assert r.status_code == 200
    body = r.json()
    assert body["numbers"]["up"] == {"value": 9, "prev": 8, "change": "+13%"}
    assert body["numbers"]["down"]["value"] == 3 and body["numbers"]["down_pct"]["prev"] == 20.0
    assert body["latest_down"] == [DOWN] and body["errors_daily"] == [{"day": "2026-12-06", "n": 4}]
    assert body["errors_by_endpoint"] == [{"path": "/api/x/:id", "n": 4}]
    assert body["latest_errors"][0]["status"] == "500"
    assert env.calls["numbers"] == [(R7.start, R7.end, ["u1"]), (R7.prev_start, R7.prev_end, ["u1"])]
    assert env.calls["latest_down"] == [(R7.start, R7.end, ["u1"])]
    assert body["excluded_accounts"] == 1 and body["errors"] == {} and body["range"]["preset"] == "7d"


def test_a_failing_section_blanks_only_itself(env):
    env.fail.add("errors_daily")
    body = env.client.get("/api/quality/live?range=7d").json()
    assert body["errors_daily"] is None and "errors_daily" in body["errors"]
    assert body["numbers"]["up"]["value"] == 9 and body["latest_errors"] is not None


def test_numbers_failure_blanks_numbers(env):
    env.fail.add("numbers")
    body = env.client.get("/api/quality/live?range=7d").json()
    assert body["numbers"] is None and "numbers" in body["errors"] and body["latest_down"] == [DOWN]


@pytest.mark.parametrize("url,detail", [
    ("/api/quality/live?range=90d", "Unknown range"),
    ("/api/quality/live?from=2026-08-01&to=2026-12-01", "Pick at most 92 days"),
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
    assert env.client.get("/api/quality/live").status_code == 503


# ---- readers ----

READERS = {
    "numbers": lambda c: quality.read_rating_numbers(c, START, END, EX),
    "latest_down": lambda c: quality.read_latest_down(c, START, END, EX),
    "daily": lambda c: quality.read_errors_daily(c, START, END, EX),
    "by_endpoint": lambda c: quality.read_errors_by_endpoint(c, START, END, EX),
    "latest_errors": lambda c: quality.read_latest_errors(c, START, END, EX),
}


@pytest.mark.parametrize("name,empty", [("numbers", {"up": 0, "down": 0, "down_pct": None}), ("latest_down", []),
                                         ("daily", []), ("by_endpoint", []), ("latest_errors", [])])
def test_zero_rows(name, empty):
    assert READERS[name](FakeCon()) == empty


@pytest.mark.parametrize("name", READERS)
def test_sql_is_clean_and_reads_only_listed_keys(name):
    con = FakeCon()
    READERS[name](con)
    assert con.sent
    for sql, params in con.sent:
        assert _placeholders(sql) == set(params)
        assert re.match(r"\s*(SELECT|WITH)\b", sql)
        assert not PERSONAL.search(_select_list(sql))
        if "AnalyticsEvent" in sql:  # only path and status of a server_error, never the whole JSON
            assert set(re.findall(r"properties\s*->>?\s*'(\w+)'", sql)) <= {"path", "status"}
            assert not re.search(r"\bproperties\b(?!\s*->>)", sql)
            assert "'server_error'" in sql


def test_comment_is_masked_and_rating_share_rounded():
    con = FakeCon(lambda sql: (["at", "comment", "chat_session_id"], [("t", "mail me a@b.com", "c1")]))
    assert quality.read_latest_down(con, START, END, EX)[0]["comment"] == "mail me [email]"
    con = FakeCon(lambda sql: (["up", "down"], [(2, 1)]))
    assert quality.read_rating_numbers(con, START, END, EX)["down_pct"] == 33.3


def test_comment_cut_cannot_split_an_email():
    text = "x" * 290 + " person@example.com tail"
    con = FakeCon(lambda sql: (["at", "comment", "chat_session_id"], [("t", text, "c1")]))
    out = quality.read_latest_down(con, START, END, EX)[0]["comment"]
    assert "person" not in out and "example" not in out and "[email]" in out
    assert all("left(" not in sql for sql, _ in con.sent)


@pytest.mark.parametrize("raw,want", [
    ("/v1/users/abc@x.com", "/v1/users/:id"),
    ("/verify/ab12-cd34_ef56", "/verify/:id"),
    ("/api/flights/cm3x9k2lq0001abcd8e7f6g5h/pay", "/api/flights/:id/pay"),
    ("/api/x/550e8400-e29b-41d4-a716-446655440000", "/api/x/:id"),
    ("/api/users/12", "/api/users/:id"),
    ("/v2/chat/fare-rule", "/v2/chat/fare-rule"),
    ("/v1/abcdefghijklmnopqrstuvwxyz", "/v1/abcdefghijklmnopqrstuvwxyz"),
    ("/v1/notifications?a=b@c.com", "/v1/notifications"),
    ("/v1/notifications#frag@x.com", "/v1/notifications"),
    ("", "—"), (None, "—"),
])
def test_normalise_path(raw, want):
    assert quality.normalise_path(raw) == want


def test_endpoints_reaggregate_and_latest_errors_normalise():
    rows = [("/a/abc@x.com", 2), ("/a/def@y.com", 3), ("/b", 4)]
    con = FakeCon(lambda sql: (["path", "n"], rows))
    assert quality.read_errors_by_endpoint(con, START, END, EX) == [{"path": "/a/:id", "n": 5}, {"path": "/b", "n": 4}]
    con = FakeCon(lambda sql: (["at", "path", "status"], [("t", "/u/a@b.com", "500")]))
    assert quality.read_latest_errors(con, START, END, EX)[0]["path"] == "/u/:id"


@pytest.mark.parametrize("name", ["daily", "by_endpoint", "latest_errors"])
def test_server_errors_include_everyone(name):
    con = FakeCon()
    READERS[name](con)
    sql, params = con.sent[0]
    assert "excluded" not in params and "$excluded" not in sql and '"userId"' not in sql


@pytest.mark.parametrize("name", ["numbers", "latest_down"])
def test_ratings_still_exclude_team_accounts(name):
    con = FakeCon()
    READERS[name](con)
    assert "$excluded" in con.sent[0][0] and con.sent[0][1]["excluded"] == EX
