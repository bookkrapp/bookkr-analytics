import psycopg
from bookr_analyst import live
from bookr_analyst.config import parse_emails

class FakeCon:
    def __init__(self): self.sql = []
    def execute(self, sql, params=None): self.sql.append(sql); return self

def test_section_returns_value_and_releases_savepoint():
    con, errors = FakeCon(), {}
    assert live.section(con, "x", lambda: 5, errors) == 5
    assert con.sql == ["SAVEPOINT live_section", "RELEASE SAVEPOINT live_section"]
    assert errors == {}

def test_missing_table_reads_as_waiting():
    con, errors = FakeCon(), {}
    def boom(): raise psycopg.errors.UndefinedTable("relation does not exist")
    assert live.section(con, "bookings", boom, errors) is None
    assert con.sql[-1] == "ROLLBACK TO SAVEPOINT live_section"
    assert errors["bookings"].startswith("Not readable yet")

def test_timeout_says_too_long():
    con, errors = FakeCon(), {}
    def slow(): raise psycopg.errors.QueryCanceled("canceling statement due to statement timeout")
    live.section(con, "funnel", slow, errors)
    assert errors["funnel"] == "Took too long to read (over 8 s)."

def test_other_error_says_couldnt_read():
    con, errors = FakeCon(), {}
    def bad(): raise ValueError("x")
    live.section(con, "s", bad, errors)
    assert errors["s"].startswith("Couldn't read this")

def test_cached_within_ttl(monkeypatch):
    t = [100.0]; monkeypatch.setattr(live.time, "monotonic", lambda: t[0]); live.clear_cache()
    calls = []
    f = lambda: (calls.append(1), len(calls))[1]
    assert live.cached("k", 20, f) == 1
    t[0] = 119.9; assert live.cached("k", 20, f) == 1
    t[0] = 120.1; assert live.cached("k", 20, f) == 2

def test_parse_emails():
    assert parse_emails("A@x.com, b@y.com;bad  a@x.com\nc@z.in") == ("a@x.com", "b@y.com", "c@z.in")

def test_excluded_merges_and_dedups(monkeypatch):
    monkeypatch.setattr(live, "_ids_for_emails", lambda con: ["u1", "u2"])
    monkeypatch.setattr(live, "_ids_for_domains", lambda con: ["u2", "u3"])
    monkeypatch.setattr(live, "_env_ids", lambda: ("u4", "u1"))
    live.clear_cache()
    out = live.excluded(FakeCon(), {})
    assert sorted(out["ids"]) == ["u1", "u2", "u3", "u4"] and out["accounts"] == 4

def test_excluded_keeps_env_ids_when_lookup_fails(monkeypatch):
    def missing(con): raise psycopg.errors.UndefinedFunction("no ops.user_ids_for_emails")
    monkeypatch.setattr(live, "_ids_for_emails", missing)
    monkeypatch.setattr(live, "_ids_for_domains", lambda con: [])
    monkeypatch.setattr(live, "_env_ids", lambda: ("u4",))
    live.clear_cache(); errors = {}
    assert live.excluded(FakeCon(), errors)["ids"] == ["u4"] and "excluded_emails" in errors

def test_excluded_partial_result_is_not_cached(monkeypatch):
    calls = []
    def flaky(con): calls.append(1); raise psycopg.errors.UndefinedFunction("no ops.user_ids_for_emails")
    monkeypatch.setattr(live, "_ids_for_emails", flaky)
    monkeypatch.setattr(live, "_ids_for_domains", lambda con: [])
    monkeypatch.setattr(live, "_env_ids", lambda: ("u4",))
    live.clear_cache()
    for n in (1, 2):
        errors = {}
        assert live.excluded(FakeCon(), errors)["ids"] == ["u4"]
        assert "excluded_emails" in errors and len(calls) == n
    def ok(con): calls.append(1); return ["u1"]
    monkeypatch.setattr(live, "_ids_for_emails", ok)
    errors = {}
    assert live.excluded(FakeCon(), errors)["ids"] == ["u1", "u4"] and errors == {} and len(calls) == 3
    assert live.excluded(FakeCon(), {})["ids"] == ["u1", "u4"] and len(calls) == 3
