import psycopg
from bookr_analyst import db, live
from bookr_analyst.config import parse_emails

class FakeCon:
    def __init__(self): self.sql = []
    def execute(self, sql, params=None): self.sql.append(sql); return self

def test_section_returns_value_in_one_savepoint_round_trip():
    # like the Bookkr Ops board: no RELEASE, which saves a database round trip per section
    con, errors = FakeCon(), {}
    assert live.section(con, "x", lambda: 5, errors) == 5
    assert con.sql == ["SAVEPOINT live_section"]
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

def test_section_error_is_shown_as_it_is():
    con, errors = FakeCon(), {}
    def twice(): raise live.SectionError("Took too long to read, twice.")
    assert live.section(con, "grid", twice, errors) is None
    assert con.sql[-1] == "ROLLBACK TO SAVEPOINT live_section"
    assert errors == {"grid": "Took too long to read, twice."}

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


# transaction(), against a fake pool ------------------------------------------------------------------------

import types  # noqa: E402
from contextlib import contextmanager  # noqa: E402

import psycopg_pool  # noqa: E402
import pytest  # noqa: E402


class FakePg:
    """A pooled connection that records what is done to it. `stale` fails the first statement, as a connection
    Neon dropped while it sat in the pool does."""

    def __init__(self, log, stale=False):
        self.read_only = False
        self.log, self.stale = log, stale
        self.closed = self.broken = False

    def __setattr__(self, name, value):
        if name == "read_only" and "log" in self.__dict__:
            self.log.append(("read_only", value))
        object.__setattr__(self, name, value)

    def lose(self):
        """The server drops the connection."""
        self.closed = self.broken = True

    def execute(self, sql, params=()):
        if self.closed:
            raise psycopg.OperationalError("the connection is closed")
        if self.stale:
            self.lose()
            raise psycopg.OperationalError("server closed the connection unexpectedly")
        self.log.append(("execute", sql))
        return self

    def cursor(self):
        return self

    def rollback(self):
        if self.closed:
            raise psycopg.OperationalError("the connection is closed")
        self.log.append(("rollback",))

    def close(self):
        self.log.append(("close",))
        self.closed = True


class FakePool:
    """Hands out the given connections in order; `busy` makes every wait time out."""

    def __init__(self, *conns, busy=False):
        self.conns, self.busy = list(conns), busy

    @contextmanager
    def connection(self):
        if self.busy:
            raise psycopg_pool.PoolTimeout("couldn't get a connection after 10.00 sec")
        yield self.conns.pop(0)


@pytest.fixture
def pool(monkeypatch):
    def use(*conns, busy=False):
        p = FakePool(*conns, busy=busy)
        monkeypatch.setattr(live, "_get_pool", lambda: p)
        return p
    return use


def test_transaction_is_read_only_with_timeout_and_rolled_back(pool):
    log = []
    pg = FakePg(log)
    pool(pg)
    with live.transaction() as con:
        assert con.pg is pg
        con.execute("SELECT 1")
    assert log == [("read_only", True), ("execute", "SET LOCAL statement_timeout = '8s'"),
                   ("execute", "SELECT 1"), ("rollback",)]


def test_transaction_rolls_back_when_the_caller_raises(pool):
    log = []
    pool(FakePg(log))
    with pytest.raises(ValueError):
        with live.transaction():
            raise ValueError("boom")
    assert log[-1] == ("rollback",)


def test_stale_connection_is_closed_and_a_fresh_one_used(pool):
    log1, log2 = [], []
    fresh = FakePg(log2)
    pool(FakePg(log1, stale=True), fresh)
    with live.transaction() as con:
        assert con.pg is fresh
    assert log1 == [("read_only", True), ("close",)]
    assert log2 == [("read_only", True), ("execute", "SET LOCAL statement_timeout = '8s'"), ("rollback",)]


def test_busy_pool_is_live_unavailable(pool):
    pool(busy=True)
    with pytest.raises(live.LiveUnavailable, match="busy"):
        with live.transaction():
            pass


def test_pool_timeout_from_the_callers_code_is_not_reported_as_busy(pool):
    pool(FakePg([]))
    with pytest.raises(psycopg_pool.PoolTimeout):
        with live.transaction():
            raise psycopg_pool.PoolTimeout("the analyst pool")


def test_two_stale_connections_are_live_unavailable(pool):
    pool(FakePg([], stale=True), FakePg([], stale=True))
    with pytest.raises(live.LiveUnavailable, match="Couldn't reach Bookkr's database") as e:
        with live.transaction():
            pass
    assert isinstance(e.value.__cause__, psycopg.OperationalError)


def test_connection_lost_inside_a_section_is_live_unavailable(pool):
    pg = FakePg([])
    pool(pg)

    def dies():
        pg.lose()
        raise psycopg.OperationalError("server closed the connection unexpectedly")

    errors = {}
    with pytest.raises(live.LiveUnavailable, match="Couldn't reach Bookkr's database"):
        with live.transaction() as con:
            live.section(con, "bookings", dies, errors)
    assert errors == {}


def test_connection_lost_between_sections_is_live_unavailable(pool):
    pg = FakePg([])
    pool(pg)
    with pytest.raises(live.LiveUnavailable):
        with live.transaction() as con:
            pg.lose()
            live.section(con, "bookings", lambda: 1, {})


def test_statement_timeout_in_a_section_keeps_the_transaction(pool):
    log = []
    pool(FakePg(log))

    def slow():
        raise psycopg.errors.QueryCanceled("canceling statement due to statement timeout")

    errors = {}
    with live.transaction() as con:
        assert live.section(con, "funnel", slow, errors) is None
        assert live.section(con, "bookings", lambda: 5, errors) == 5
    assert errors == {"funnel": "Took too long to read (over 8 s)."}
    assert ("execute", "ROLLBACK TO SAVEPOINT live_section") in log and log[-1] == ("rollback",)


def test_excluded_ids_reads_once_then_uses_the_cache(monkeypatch):
    opened = []

    @contextmanager
    def tx():
        opened.append(1)
        yield FakeCon()
    monkeypatch.setattr(live, "transaction", tx)
    monkeypatch.setattr(live, "_ids_for_emails", lambda con: ["u1"])
    monkeypatch.setattr(live, "_ids_for_domains", lambda con: [])
    monkeypatch.setattr(live, "_env_ids", lambda: ())
    live.clear_cache()
    errors = {}
    assert live.excluded_ids(errors) == ["u1"] and live.excluded_ids(errors) == ["u1"]
    assert len(opened) == 1 and errors == {}


def test_pool_is_created_warm_without_a_per_checkout_check(monkeypatch):
    made = {}

    class FakePool:
        check_connection = staticmethod(lambda conn: None)

        def __init__(self, conninfo, **kw):
            made.update(kw)

    monkeypatch.setattr(live, "ConnectionPool", FakePool)
    monkeypatch.setattr(live, "_pool", None)
    monkeypatch.setattr(live, "settings", types.SimpleNamespace(source_database_url="postgresql://x/y"))
    live._get_pool()
    assert made["min_size"] == live.POOL_MAX == made["max_size"] and made["max_idle"] == 600
    assert made["timeout"] == 10 and "check" not in made
    assert made["kwargs"] is db.CONNECT_KWARGS   # keepalives, so a dead connection fails instead of hanging
    monkeypatch.setattr(live, "_pool", None)


def test_warm_up_never_raises_without_a_database(monkeypatch):
    monkeypatch.setattr(live, "settings", types.SimpleNamespace(source_database_url=None))
    live.warm_up()
