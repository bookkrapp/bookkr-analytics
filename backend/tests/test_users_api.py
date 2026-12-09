"""The live Users section: GET /api/users/signups, /activity and /wallet.

API tests patch the readers on `users_api` and fake the transaction (the tests/test_bookings_api.py style). Reader
tests run the real SQL builders against the recording connection from tests/test_readers.py: no database is touched."""
import re
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta

import psycopg
import pytest
from fastapi.testclient import TestClient

from bookr_analyst import api, auth, db, live, live_page, users_api
from bookr_analyst.masking import mask_email
from bookr_analyst.ranges import parse_range
from bookr_analyst.readers import booking_detail, users_page
from test_readers import END, EX, NOW, START, FakeCon, PERSONAL, _placeholders, _select_list

CLOCK = datetime(2026, 12, 7, 10, 0, 0)
R7 = parse_range("7d", None, None, CLOCK)
PREV_STARTS = {parse_range(p, None, None, CLOCK).prev_start for p in ("today", "7d", "30d")}


class Stubs:
    def __init__(self):
        self.calls = {}
        self.fail, self.fail_prev = set(), set()
        self.lock = threading.Lock()

    def make(self, name, fn):
        def stub(con, *args):
            with self.lock:
                self.calls.setdefault(name, []).append(args)
            if name in self.fail or (name in self.fail_prev and args and args[0] in PREV_STARTS):
                raise psycopg.errors.UndefinedTable("missing")
            return fn(args)
        return stub


def aud(a, b):
    return {"accounts": a, "guests": b}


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
    monkeypatch.setattr(live_page, "utcnow", lambda: CLOCK)

    def stub(name, fn):
        monkeypatch.setattr(users_api, name, s.make(name, fn))

    def prev(a):
        return a[0] in PREV_STARTS

    stub("read_signup_numbers", lambda a: {"accounts": 5 if prev(a) else 10, "email": 4, "google": 3, "apple": 1,
                                           "other": 2, "with_phone": 1, "guests": 7})
    stub("read_last_30_min", lambda a: 2)
    stub("read_signup_breakdown", lambda a: {
        "daily": [{"day": "2026-12-06", "accounts": 3, "guests": 1}], "by_signup_source": [{"label": "google", "n": 4}],
        "campaigns": [{"campaign": "launch", "signups": 3, "booked": 1}]})
    stub("read_visitors", lambda a: [{"source": "instagram", "visitors": 9, "visits": 12}])
    stub("read_referrers", lambda a: [{"label": "(none)", "n": 5}])
    stub("read_landing", lambda a: [{"label": "/", "n": 5}])
    stub("read_signups_7d", lambda a: [{"day": "2026-12-07", "signups": 4}])
    stub("read_latest_signups", lambda a: [{"at": "2026-12-07T09:00:00Z", "masked_email": mask_email("alice@gmail.com"),
                                            "method": "google", "source": "web", "platform": "web"}])
    stub("read_active_people", lambda a: aud({"total": 4 if prev(a) else 8, "web": 5, "app": 3},
                                             {"total": 20, "web": 20, "app": 0}))
    stub("read_returning", lambda a: aud({"active": 8, "came_back": 3 if prev(a) else 6}, {"active": 2, "came_back": 0}))
    stub("read_stayed", lambda a: aud({"cohort": 10, "stayed": 4}, {"cohort": 0, "stayed": 0}))
    stub("read_user_counts", lambda a: aud({"today": 3, "yesterday": 4, "week": {"value": 9, "prev": 8, "change": "+13%"}},
                                           {"today": 1, "yesterday": 1, "week": {"value": 1, "prev": 1, "change": "0%"}}))
    stub("read_daily_active", lambda a: [{"day": "2026-12-06", "accounts": 3, "guests": 2, "web": 4, "app": 1}])
    stub("read_retention", lambda a: {"came_back_7d_pct": 25.0, "cohorts": []})
    stub("read_retention_days", lambda a: {"median_gap_days": 3.0, "days_active_histogram": [{"label": "1 day", "users": 5}]})
    stub("read_behaviour", lambda a: {"by_chat_number": [], "top_users": [{"id": "x", "id_short": "x", "chats": 2, "bookings": 1}]})
    stub("read_outstanding", lambda a: {"any": 100.0, "flights": 0.0, "hotels": 0.0, "wallets": 3})
    stub("read_voucher_holders", lambda a: {"used": 2, "unused": 8})
    stub("read_entries_by_kind", lambda a: [{"kind": "LAUNCH_VOUCHER", "credits_inr": 500.0, "debits_inr": 0.0}])
    stub("read_vouchers", lambda a: {"granted": 3 if prev(a) else 6, "inr": 300.0 if prev(a) else 600.0})
    stub("read_wallet_spent", lambda a: {"inr": 50.0 if prev(a) else 100.0})
    stub("read_referrals", lambda a: {"given": 2, "availed": 1})
    s.client = TestClient(api.app)
    return s


# ---- signups ----

def test_signups_compares_and_lists(env):
    body = env.client.get("/api/users/signups?range=7d").json()
    assert body["numbers"]["accounts"] == {"value": 10, "prev": 5, "change": "+100%"}
    assert body["numbers"]["guests"]["value"] == 7
    assert body["last_30_min"] == 2
    assert body["daily"] == [{"day": "2026-12-06", "accounts": 3, "guests": 1}]
    assert body["by_signup_source"] == [{"label": "google", "n": 4}]
    assert body["campaigns"][0]["campaign"] == "launch"
    assert body["errors"] == {} and body["excluded_accounts"] == 1
    assert env.calls["read_visitors"] == [(R7.start, R7.end, ["u1"])]
    assert body["signups_7d"] == [{"day": "2026-12-07", "signups": 4}]
    assert env.calls["read_signups_7d"] == [(CLOCK, ["u1"])]


def test_latest_is_masked_only(env):
    latest = env.client.get("/api/users/signups?range=7d").json()["latest"]
    assert latest[0]["masked_email"] == "a•••@gmail.com"
    assert "alice" not in str(latest)


def test_signups_failed_section_blanks_only_itself(env):
    env.fail.add("read_signup_breakdown")
    body = env.client.get("/api/users/signups?range=7d").json()
    assert body["campaigns"] is None and body["daily"] is None and body["by_signup_source"] is None
    assert body["errors"]["campaigns"].startswith("Not readable yet") and "breakdown" not in body["errors"]
    assert body["numbers"] is not None and body["latest"] is not None and body["visitors"] is not None


def test_signups_reads_on_two_connections(env, monkeypatch):
    groups = []
    real = live_page.read_parallel
    monkeypatch.setattr(live_page, "read_parallel", lambda *g: (groups.append(len(g)), real(*g))[1])
    env.client.get("/api/users/signups?range=7d")
    assert groups == [2]


def test_signups_previous_window_failure_reported(env):
    env.fail_prev.add("read_signup_numbers")
    body = env.client.get("/api/users/signups?range=7d").json()
    assert body["numbers"]["accounts"] == {"value": 10, "prev": None, "change": None}
    assert "numbers" in body["errors"] and "numbers_prev" not in body["errors"]


# ---- activity ----

def test_activity_compares(env):
    body = env.client.get("/api/users/activity?range=7d").json()
    assert body["active"]["accounts"]["total"] == {"value": 8, "prev": 4, "change": "+100%"}
    assert body["returning"]["accounts"]["came_back"]["value"] == 6
    assert body["stayed"]["accounts"]["stayed"]["value"] == 4
    assert body["now"]["accounts"]["today"] == 3
    assert body["daily"][0]["web"] == 4
    assert "retention" not in body and "behaviour" not in body
    assert "read_retention" not in env.calls and "read_behaviour" not in env.calls


def test_activity_no_daily_chart_for_one_day(env):
    assert env.client.get("/api/users/activity?range=today").json()["daily"] is None
    assert "read_daily_active" not in env.calls


def test_activity_failed_section_blanks_only_itself(env):
    env.fail.add("read_returning")
    body = env.client.get("/api/users/activity?range=7d").json()
    assert body["returning"] is None and "returning" in body["errors"]
    assert body["active"] is not None and body["stayed"] is not None


def test_retention_part_is_separate_and_cached_5_minutes(env):
    a = env.client.get("/api/users/activity?range=7d&part=retention").json()
    b = env.client.get("/api/users/activity?range=30d&part=retention").json()  # not range based
    assert a["retention"]["came_back_7d_pct"] == 25.0 and a == b
    assert a["retention"]["median_gap_days"] == 3.0 and a["retention"]["days_active_histogram"][0]["users"] == 5
    assert len(env.calls["read_retention"]) == 1
    assert "read_active_people" not in env.calls


def test_part_with_an_error_is_not_cached_for_5_minutes(env, monkeypatch):
    env.fail.add("read_retention_days")
    body = env.client.get("/api/users/activity?part=retention").json()
    assert body["retention"]["median_gap_days"] is None and "retention_days" in body["errors"]
    env.client.get("/api/users/activity?part=retention")
    assert len(env.calls["read_retention"]) == 1  # kept for a moment (20 s) ...
    real = live.time.monotonic
    monkeypatch.setattr(live.time, "monotonic", lambda: real() + 21)  # ... not for 5 minutes
    env.client.get("/api/users/activity?part=retention")
    assert len(env.calls["read_retention"]) == 2
    env.fail.clear()


def test_behaviour_part_uses_range_and_fails_alone(env):
    body = env.client.get("/api/users/activity?range=7d&part=behaviour").json()
    assert body["behaviour"]["top_users"][0]["chats"] == 2
    assert env.calls["read_behaviour"] == [(R7.start, R7.end, ["u1"])]
    env.fail.add("read_behaviour")
    live.clear_cache()
    body = env.client.get("/api/users/activity?range=7d&part=behaviour").json()
    assert body["behaviour"] is None and "behaviour" in body["errors"]


def test_unknown_part_422(env):
    assert env.client.get("/api/users/activity?part=other").status_code == 422


# ---- wallet ----

def test_wallet_compares(env):
    body = env.client.get("/api/users/wallet?range=7d").json()
    assert body["vouchers"]["granted"] == {"value": 6, "prev": 3, "change": "+100%"}
    assert body["vouchers"]["inr"]["value"] == 600.0
    assert body["spent_inr"] == {"value": 100.0, "prev": 50.0, "change": "+100%"}
    assert body["outstanding"]["wallets"] == 3 and body["voucher_holders_spent"] == {"used": 2, "unused": 8}
    assert body["referrals"]["given"]["value"] == 2
    assert body["entries_by_kind"][0]["kind"] == "LAUNCH_VOUCHER"


def test_wallet_failed_section_blanks_only_itself(env):
    env.fail.add("read_wallet_spent")
    env.fail.add("read_outstanding")
    body = env.client.get("/api/users/wallet?range=7d").json()
    assert body["spent_inr"] is None and body["outstanding"] is None
    assert {"spent", "outstanding"} <= set(body["errors"])
    assert body["vouchers"] is not None


# ---- all endpoints ----

URLS = ["/api/users/signups", "/api/users/activity", "/api/users/wallet"]


@pytest.mark.parametrize("url", URLS)
@pytest.mark.parametrize("query,detail", [
    ("range=90d", "Unknown range"),
    ("from=2026-08-01&to=2026-12-01", "Pick at most 92 days"),
    ("from=2026-12-05&to=2026-12-01", "From must be on or before To"),
])
def test_bad_range_400(env, url, query, detail):
    r = env.client.get(f"{url}?{query}")
    assert r.status_code == 400 and r.json() == {"detail": detail}


@pytest.mark.parametrize("url", URLS + ["/api/users/activity?part=retention"])
def test_live_unavailable_503(env, monkeypatch, url):
    @contextmanager
    def busy():
        raise live.LiveUnavailable("Bookkr's database is busy, try again in a moment")
        yield
    monkeypatch.setattr(live, "transaction", busy)
    r = env.client.get(url)
    assert r.status_code == 503 and r.json() == {"detail": "Bookkr's database is busy, try again in a moment"}


# ---- readers ----

CALLS = {
    "signup_numbers": lambda c: users_page.read_signup_numbers(c, START, END, EX),
    "last_30_min": lambda c: users_page.read_last_30_min(c, NOW, EX),
    "signup_breakdown": lambda c: users_page.read_signup_breakdown(c, START, END, EX),
    "visitors": lambda c: users_page.read_visitors(c, START, END, EX),
    "referrers": lambda c: users_page.read_referrers(c, START, END, EX),
    "landing": lambda c: users_page.read_landing(c, START, END, EX),
    "latest": lambda c: users_page.read_latest_signups(c, NOW, EX),
    "returning": lambda c: users_page.read_returning(c, START, END, EX),
    "stayed": lambda c: users_page.read_stayed(c, START, END, EX),
    "daily_active": lambda c: users_page.read_daily_active(c, START, END, EX),
    "retention": lambda c: users_page.read_retention(c, NOW, EX),
    "retention_days": lambda c: users_page.read_retention_days(c, NOW, EX),
    "behaviour": lambda c: users_page.read_behaviour(c, START, END, EX),
    "outstanding": lambda c: users_page.read_outstanding(c, NOW, EX),
    "vouchers": lambda c: users_page.read_vouchers(c, START, END, EX),
    "holders": lambda c: users_page.read_voucher_holders(c, NOW, EX),
    "spent": lambda c: users_page.read_wallet_spent(c, START, END, EX),
    "entries": lambda c: users_page.read_entries_by_kind(c, START, END, EX),
    "referrals": lambda c: users_page.read_referrals(c, START, END, EX),
}


@pytest.mark.parametrize("name", CALLS)
def test_reader_empty_database_does_not_fail(name):
    CALLS[name](FakeCon())


def test_reader_empty_shapes():
    zero = {"active": 0, "came_back": 0}
    assert users_page.read_returning(FakeCon(), START, END, EX) == aud(zero, zero)
    assert users_page.read_vouchers(FakeCon(), START, END, EX) == {"granted": 0, "inr": 0.0}
    assert users_page.read_referrals(FakeCon(), START, END, EX) == {"given": 0, "availed": 0}
    r = users_page.read_retention(FakeCon(), NOW, EX)
    assert r["came_back_7d_pct"] is None and r["cohorts"] == []
    assert users_page.read_retention_days(FakeCon(), NOW, EX)["median_gap_days"] is None
    assert users_page.read_behaviour(FakeCon(), START, END, EX)["top_users"] == []


@pytest.mark.parametrize("name", CALLS)
def test_every_statement_is_clean(name):
    con = FakeCon()
    CALLS[name](con)
    assert con.sent
    for sql, params in con.sent:
        assert isinstance(params, dict)
        assert _placeholders(sql) == set(params)
        assert not re.search(r"\$\w", db.to_pg(sql, params))
        # email only as its first character and domain; passwordHash and phone only tested
        assert not PERSONAL.search(_select_list(sql.replace(booking_detail.EMAIL_PARTS, " ")))
        # JSON is only ever read as a named key
        assert "properties" not in sql.replace("properties->>'utm_campaign'", "")


def test_latest_signup_is_masked_and_guest_address_is_none():
    cols = ["at", "email_first", "email_domain", "has_password", "has_google", "has_apple", "source", "platform"]
    rows = [("2026-12-07T09:00:00Z", "a", "gmail.com", False, True, False, "web", "ios"),
            ("2026-12-07T08:00:00Z", "g", "anonymous.bookkr.local", True, False, False, None, None)]
    out = users_page.read_latest_signups(FakeCon(lambda sql: (cols, rows)), NOW, EX)
    assert out[0] == {"at": "2026-12-07T09:00:00Z", "masked_email": "a•••@gmail.com", "method": "google",
                      "source": "web", "platform": "ios"}
    assert out[1]["masked_email"] is None and out[1]["method"] == "email"


def test_signup_breakdown_shape_and_zero_days():
    def answer(sql):
        if "AS kind" in sql:
            return (["kind", "label", "n", "n2"], [("d", "2026-12-06", 3, 0), ("s", "google", 2, 0), ("s", "unknown", 1, 0),
                                                  ("c", "launch", 2, 1)])
        return (["day", "n"], [("2026-12-07", 4)])
    out = users_page.read_signup_breakdown(FakeCon(answer), START, END, EX)
    assert [d["day"] for d in out["daily"]] == ["2026-12-07"]  # START..END is one IST day
    assert out["daily"][0] == {"day": "2026-12-07", "accounts": 0, "guests": 4}
    assert out["by_signup_source"][0] == {"label": "google", "n": 2}
    assert out["campaigns"] == [{"campaign": "launch", "signups": 2, "booked": 1}]


def test_signup_breakdown_calls_accounts_created_once_and_bounds_campaigns():
    con = FakeCon()
    users_page.read_signup_breakdown(con, START, END, EX)
    assert sum(sql.count("accounts_created") for sql, _ in con.sent) == 1
    assert 'e."eventAt" >= $event_from' in con.sent[0][0]
    assert con.sent[0][1]["event_from"] == START - timedelta(days=7)


def test_numbers_use_one_accounts_created_call():
    con = FakeCon()
    users_page.read_signup_numbers(con, START, END, EX)
    assert sum(sql.count("accounts_created") for sql, _ in con.sent) == 1


def test_latest_reads_user_table_not_the_function():
    con = FakeCon()
    users_page.read_latest_signups(con, NOW, EX)
    sql = con.sent[0][0]
    assert "accounts_created" not in sql and 'ORDER BY u."createdAt" DESC' in sql and '"deletedAt" IS NULL' in sql
    assert "ANY($excluded" in sql


def test_landing_strips_fragment_and_collapses_ids():
    sql = users_page.LANDING_PATH
    assert "'#'" in sql and "[A-Za-z0-9]{16,}" in sql and "[0-9]+" in sql and ":id" in sql


def test_wallet_sums_are_null_safe():
    con = FakeCon()
    users_page.read_outstanding(con, NOW, EX)
    assert 'coalesce("anyBalance", 0)' in con.sent[0][0] and 'coalesce("hotelBalance", 0)' in con.sent[0][0]


def test_retention_cohort_size_counts_accounts_with_no_activity():
    """The size is its own count of the week's new accounts; each (week, k) row repeats it, so an account that never
    came back is in the denominator of every wN."""
    cols = ["week", "size", "k", "users"]
    rows = [("2026-11-09", 4, 0, 2), ("2026-11-09", 4, 1, 1), ("2026-11-09", 4, None, 0)]
    con = FakeCon(lambda sql: (cols, rows) if "sz AS" in sql else ([], []))
    out = users_page.read_retention(con, datetime(2026, 12, 7, 6, 30), EX)
    c = out["cohorts"][0]
    assert c["size"] == 4 and c["w1"] == 25.0 and c["w2"] == 0.0
    sql = next(q for q, _ in con.sent if "sz AS" in q)
    assert "count(DISTINCT user_id)::int AS size FROM new GROUP BY 1" in sql  # from `new`, whatever the activity
