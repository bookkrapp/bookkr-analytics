import threading
from contextlib import contextmanager
from datetime import datetime

import psycopg
import pytest
from fastapi.testclient import TestClient

from bookr_analyst import api, auth, home_api, live, live_page
from bookr_analyst.ranges import parse_range

NOW = datetime(2026, 12, 7, 10, 0, 0)
REAL_TRANSACTION = live.transaction
PREV_START = parse_range("7d", None, None, NOW).prev_start


class FakeCon:
    def execute(self, sql, params=None):
        return self


class Stubs:
    def __init__(self):
        self.calls = {}
        self.cons = {}
        self.fail = set()
        self.fail_prev = set()
        self.barrier = None  # names that must all be running at the same moment
        self.lock = threading.Lock()

    def make(self, name, fn):
        def stub(con, *args):
            with self.lock:
                self.calls.setdefault(name, []).append(args)
                self.cons.setdefault(name, []).append(con)
            if self.barrier and name in self.barrier[0]:
                self.barrier[1].wait(timeout=3)
            if name in self.fail or (name in self.fail_prev and args[0] == PREV_START):
                raise psycopg.errors.UndefinedTable("missing")
            return fn(args)
        return stub


@pytest.fixture
def env(monkeypatch):
    live.clear_cache()
    auth._auth = None
    s = Stubs()

    @contextmanager
    def tx():
        with s.lock:
            s.tx_opened = getattr(s, "tx_opened", 0) + 1
        yield FakeCon()

    monkeypatch.setattr(live, "transaction", tx)
    monkeypatch.setattr(live, "excluded", lambda con, errors: {"ids": ["u1"], "accounts": 1})
    monkeypatch.setattr(live_page, "utcnow", lambda: NOW)

    def is_prev(args):
        return args[0] == parse_range("7d", None, None, NOW).prev_start or args[0] == parse_range("today", None, None, NOW).prev_start

    def flight(n): return {"confirmed": n, "gbv": 1000.5 * n, "wallet": 100.0, "cancelled": 1, "failed": 0}
    monkeypatch.setattr(home_api, "read_products", s.make("products", lambda a: {
        "flights": flight(2 if is_prev(a) else 3), "hotels": flight(1)}))
    monkeypatch.setattr(home_api, "read_daily", s.make("daily", lambda a: [{"day": "2026-12-06", "flights": 1, "hotels": 0, "signups": 2}]))
    monkeypatch.setattr(home_api, "read_signups", s.make("signups", lambda a: {"accounts": 4}))
    monkeypatch.setattr(home_api, "read_signup_methods", s.make("methods", lambda a: {"email": 1, "google": 2, "apple": 0, "other": 1, "with_phone": 3, "guests": 5}))
    monkeypatch.setattr(home_api, "read_active_people", s.make("active", lambda a: {"total": 2, "web": 1, "app": 1}))
    monkeypatch.setattr(home_api, "read_user_counts", s.make("users", lambda a: {"accounts": {"today": 1}, "guests": {"today": 2}}))
    monkeypatch.setattr(home_api, "read_raised", s.make("raised", lambda a: {"raised": 7}))
    monkeypatch.setattr(home_api, "read_support_now", s.make("support_now", lambda a: {"open": 1}))
    monkeypatch.setattr(home_api, "read_paid_not_booked", s.make("pnb", lambda a: [{"inr": 100.1}, {"inr": 200.2}]))
    monkeypatch.setattr(home_api, "read_stuck", s.make("stuck", lambda a: []))
    monkeypatch.setattr(home_api, "read_signups_7d", s.make("signups_7d", lambda a: [{"day": "2026-12-07", "signups": 3}]))
    monkeypatch.setattr(home_api, "read_payment_numbers", s.make("payments", lambda a: {
        "attempts": 4 if is_prev(a) else 5, "succeeded": 4, "failed": 1, "pending": 0, "success_pct": 80.0,
        "by_method": {"upi": {"attempts": 5, "succeeded": 4}}}))
    monkeypatch.setattr(home_api, "read_group_pulse", s.make("groups", lambda a: {"formed": 1, "active_members": 6}))
    monkeypatch.setattr(home_api, "read_headline", s.make("funnel", lambda a: {
        "chats": 20, "flight_searches": 9, "hotel_searches": 2, "bookings_per_100": {"flights": 33.3, "hotels": None}}))
    s.client = TestClient(api.app)
    return s


def test_home_compares_with_previous_window(env):
    r = env.client.get("/api/home?range=7d")
    assert r.status_code == 200
    body = r.json()
    assert body["bookings"]["flights"]["confirmed"] == {"value": 3, "prev": 2, "change": "+50%"}
    # flights and hotels together: 3 + 1 now, 2 + 1 before; card/UPI is GBV less the wallet
    total = body["bookings"]["all"]
    assert total["confirmed"] == {"value": 4, "prev": 3, "change": "+33%"}
    assert total["gbv"]["value"] == 4002.0 and total["wallet"]["value"] == 200.0 and total["card"]["value"] == 3802.0
    assert total["cancelled"]["value"] == 2
    rng = parse_range("7d", None, None, NOW)
    assert env.calls["products"] == [(rng.start, rng.end, ["u1"]), (rng.prev_start, rng.prev_end, ["u1"])]
    assert env.calls["active"][0][0] == NOW - home_api.ACTIVE_WINDOW
    assert body["range"] == {"preset": "7d", "label": rng.label, "previous_label": rng.previous_label, "compare": "same", "from": None, "to": None}
    assert body["read_at"] == "2026-12-07T10:00:00Z"
    assert body["excluded_accounts"] == 1
    assert body["signups"]["guests"]["value"] == 5 and body["signups"]["accounts"]["value"] == 4
    assert body["support"]["raised"]["value"] == 7
    assert body["needs_action"]["paid_not_booked_inr"] == 300.3
    assert set(body["live"]) == {"active_now", "users"}
    assert body["payments"]["attempts"] == {"value": 5, "prev": 4, "change": "+25%"}
    assert "by_method" not in body["payments"]  # Home doesn't show the split
    assert body["groups"]["active_members"]["value"] == 6 and body["groups"]["formed"]["value"] == 1
    assert body["funnel"]["chats"]["value"] == 20
    assert body["funnel"]["bookings_per_100"]["flights"]["value"] == 33.3
    assert body["signups_7d"] == [{"day": "2026-12-07", "signups": 3}]
    assert env.calls["signups_7d"] == [(NOW, ["u1"])]  # the last 7 days whatever the range
    assert env.calls["groups"] == [(rng.start, rng.end, ["u1"]), (rng.prev_start, rng.prev_end, ["u1"])]
    assert body["errors"] == {}
    # the current window, the previous window and the "now" numbers each read on their own connection
    assert len({id(env.cons["products"][0]), id(env.cons["products"][1]), id(env.cons["support_now"][0])}) == 3


def test_custom_range_echoes_dates(env):
    body = env.client.get("/api/home?from=2026-12-01&to=2026-12-05").json()
    assert body["range"]["preset"] == "custom"
    assert (body["range"]["from"], body["range"]["to"]) == ("2026-12-01", "2026-12-05")


def test_daily_only_for_longer_ranges(env):
    assert env.client.get("/api/home?range=today").json()["daily"] is None
    assert env.client.get("/api/home?range=yesterday").json()["daily"] is None
    assert isinstance(env.client.get("/api/home?range=7d").json()["daily"], list)


def test_failed_section_blanks_only_itself(env):
    env.fail.add("products")
    body = env.client.get("/api/home?range=7d").json()
    assert body["bookings"] is None
    assert body["errors"]["bookings"].startswith("Not readable yet")
    assert body["signups"] is not None


def test_signup_methods_failure_keeps_accounts_only(env):
    env.fail.add("methods")
    body = env.client.get("/api/home").json()
    assert set(body["signups"]) == {"accounts"}
    assert "signup_methods" in body["errors"]


def test_each_section_name_reported(env):
    env.fail.update({"raised", "support_now", "pnb", "stuck", "active", "users", "daily", "signups_7d", "payments",
                     "groups", "funnel"})
    body = env.client.get("/api/home?range=7d").json()
    assert set(body["errors"]) == {"support", "support_now", "paid_not_booked", "stuck", "active_now", "users", "daily",
                                   "signups_7d", "payments", "groups", "funnel"}
    assert body["signups_7d"] is None and body["payments"] is None and body["groups"] is None and body["funnel"] is None
    assert body["needs_action"] is None and body["live"] is None and body["daily"] is None
    assert body["support"] is None and body["support_now"] is None


def test_needs_action_partial(env):
    env.fail.add("stuck")
    na = env.client.get("/api/home").json()["needs_action"]
    assert na["stuck"] is None or na["stuck"] == []
    assert na["paid_not_booked_inr"] == 300.3


def test_bad_range_400(env):
    r = env.client.get("/api/home?range=90d")
    assert r.status_code == 400 and r.json() == {"detail": "Unknown range"}


def test_cached_for_a_few_seconds(env):
    env.client.get("/api/home?range=7d")
    env.client.get("/api/home?range=7d")
    assert len(env.calls["raised"]) == 2  # current + previous, once
    env.client.get("/api/home?range=30d")
    assert len(env.calls["raised"]) == 4


def test_now_numbers_are_reused_when_the_range_changes(env):
    env.client.get("/api/home?range=7d")
    env.client.get("/api/home?range=month")
    assert len(env.calls["raised"]) == 4  # both ranges read their own windows
    assert len(env.calls["support_now"]) == 1 and len(env.calls["users"]) == 1  # "now" read once in 20 s


def test_windows_and_now_numbers_are_read_at_the_same_time(env):
    # all three must be inside their reads at once, or the barrier breaks and a section fails
    env.barrier = ({"products", "support_now"}, threading.Barrier(3))
    body = env.client.get("/api/home?range=7d").json()
    assert body["errors"] == {}


def test_live_unavailable_503(env, monkeypatch):
    @contextmanager
    def busy():
        raise live.LiveUnavailable("Bookkr's database is busy, try again in a moment")
        yield
    monkeypatch.setattr(live, "transaction", busy)
    r = env.client.get("/api/home")
    assert r.status_code == 503 and r.json() == {"detail": "Bookkr's database is busy, try again in a moment"}


def test_previous_window_bookings_failure_is_reported(env):
    env.fail_prev.add("products")
    body = env.client.get("/api/home?range=7d").json()
    assert body["bookings"]["flights"]["confirmed"] == {"value": 3, "prev": None, "change": None}
    assert body["errors"]["bookings"].startswith("Not readable yet")


def test_previous_window_signup_methods_failure_reduces_signups(env):
    env.fail_prev.add("methods")
    body = env.client.get("/api/home?range=7d").json()
    assert set(body["signups"]) == {"accounts"}
    assert body["signups"]["accounts"]["value"] == 4
    assert "signup_methods" in body["errors"]


class LivePg:
    """A production connection for the real live.transaction(); `lose()` is the server dropping it."""

    def __init__(self, stale=False):
        self.closed = self.broken = False
        self.stale = stale

    def lose(self):
        self.closed = self.broken = True

    def execute(self, sql, params=()):
        if self.stale:
            self.lose()
        if self.closed:
            raise psycopg.OperationalError("server closed the connection unexpectedly")
        return self

    def cursor(self):
        return self

    def rollback(self):
        pass

    def close(self):
        self.closed = True


def _real_transaction(monkeypatch, *conns):
    """Use the real live.transaction() over a fake pool that hands out `conns` in order."""
    left = list(conns)
    lock = threading.Lock()

    class Pool:
        @contextmanager
        def connection(self):
            with lock:
                pg = left.pop(0)
            yield pg
    monkeypatch.setattr(live, "transaction", REAL_TRANSACTION)
    monkeypatch.setattr(live, "_get_pool", lambda: Pool())


def test_stale_connections_are_503(env, monkeypatch):
    _real_transaction(monkeypatch, *[LivePg(stale=True) for _ in range(8)])
    r = env.client.get("/api/home")
    assert r.status_code == 503 and r.json() == {"detail": "Couldn't reach Bookkr's database"}


def test_connection_lost_mid_read_is_503(env, monkeypatch):
    _real_transaction(monkeypatch, *[LivePg() for _ in range(4)])

    def dies(con, *args):
        con.pg.lose()
        raise psycopg.OperationalError("server closed the connection unexpectedly")
    monkeypatch.setattr(home_api, "read_products", dies)
    r = env.client.get("/api/home")
    assert r.status_code == 503 and r.json() == {"detail": "Couldn't reach Bookkr's database"}
