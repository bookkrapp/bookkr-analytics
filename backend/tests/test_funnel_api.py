"""The live Funnel: GET /api/funnel, /api/funnel/part, /api/funnel/stage and /api/funnel/checkout.

API tests patch the readers on `funnel_api` and fake the transaction (the tests/test_bookings_api.py style). Reader
tests run the real SQL builders against the recording connection from tests/test_readers.py: no database is touched."""
import re
import threading
from contextlib import contextmanager
from datetime import datetime

import psycopg
import pytest
from fastapi.testclient import TestClient

from bookr_analyst import api, auth, db, funnel_api, live, live_page
from bookr_analyst.ranges import parse_range
from bookr_analyst.readers import funnel
from test_readers import END, EX, START, FakeCon, PERSONAL, _placeholders, _select_list, _strip_groups

NOW = datetime(2026, 12, 7, 10, 0, 0)
R7 = parse_range("7d", None, None, NOW)
PREV_STARTS = {parse_range(p, None, None, NOW).prev_start for p in ("today", "7d", "30d")}

# chats by journey and furthest stage
GRID = [
    {"journey": "one_way", "stage": 1, "chats": 10}, {"journey": "one_way", "stage": 2, "chats": 20},
    {"journey": "one_way", "stage": 5, "chats": 40}, {"journey": "one_way", "stage": 7, "chats": 30},
    {"journey": "hotel", "stage": 4, "chats": 5}, {"journey": "hotel", "stage": 7, "chats": 5},
    {"journey": "unclear", "stage": 2, "chats": 10},
]
HEADLINE = {"chats": 120, "flight_searches": 300, "hotel_searches": 20,
            "bookings_per_100": {"flights": 10.0, "hotels": None}}


class Stubs:
    def __init__(self):
        self.calls, self.fail, self.fail_prev, self.ttls = {}, set(), set(), []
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

    real_put = live._cache_put

    def cache_put(key, ttl_s, value):
        s.ttls.append((key, ttl_s))
        real_put(key, ttl_s, value)

    monkeypatch.setattr(live, "transaction", tx)
    monkeypatch.setattr(live, "_cache_put", cache_put)
    monkeypatch.setattr(live, "excluded", lambda con, errors: {"ids": ["u1"], "accounts": 1})
    monkeypatch.setattr(live_page, "utcnow", lambda: NOW)
    monkeypatch.setattr(funnel_api, "read_headline", s.make("headline", lambda a: {
        **HEADLINE, "chats": 100 if a[0] in PREV_STARTS else 120}))
    monkeypatch.setattr(funnel_api, "read_grid", s.make("grid", lambda a: [dict(r) for r in GRID]))
    monkeypatch.setattr(funnel_api, "read_effort", s.make("effort", lambda a: {
        "chats": 50 if a[0] in PREV_STARTS else 60, "no_search": 6}))
    monkeypatch.setattr(funnel_api, "read_planning", s.make("planning", lambda a: {"sides": {}}))
    monkeypatch.setattr(funnel_api, "read_checkout", s.make("checkout", lambda a: {"flight": {"attempts": 3}}))
    monkeypatch.setattr(funnel_api, "read_stage_list", s.make("stage", lambda a: {"rows": [{"id": "c1"}], "total": 61}))
    monkeypatch.setattr(funnel_api, "read_checkout_attempts", s.make("attempts", lambda a: {"rows": [], "total": 0}))
    s.client = TestClient(api.app)
    return s


# ---- GET /api/funnel ----

def test_funnel_headline_compared_and_stages_in_order(env):
    r = env.client.get("/api/funnel?range=7d")
    assert r.status_code == 200
    body = r.json()
    h = body["headline"]
    assert h["chats"] == {"value": 120, "prev": 100, "change": "+20%"}
    assert h["bookings_per_100"]["flights"]["value"] == 10.0 and h["bookings_per_100"]["hotels"]["value"] is None
    assert env.calls["headline"] == [(R7.start, R7.end, ["u1"]), (R7.prev_start, R7.prev_end, ["u1"])]
    assert env.calls["grid"] == [(R7.start, R7.end, ["u1"])]  # current window only
    stages = body["stages"]
    assert [s["stage"] for s in stages] == [1, 2, 3, 4, 5, 6, 7]
    assert [s["label"] for s in stages][:2] == ["Chat created", "User engaged"] and stages[-1]["label"] == "Booked"
    assert [s["chats"] for s in stages] == [120, 110, 80, 80, 75, 35, 35]
    assert [s["stopped"] for s in stages] == [10, 30, 0, 5, 40, 0, 35]
    assert stages[0]["pct_of_prev"] is None and stages[1]["pct_of_prev"] == 91.7 and stages[3]["pct_of_prev"] == 100.0
    assert stages[-1]["pct_of_start"] == 29.2
    assert body["journeys"][:3] == [
        {"journey": "one_way", "chats": 100, "booked": 30, "booked_pct": 30.0},
        {"journey": "hotel", "chats": 10, "booked": 5, "booked_pct": 50.0},
        {"journey": "unclear", "chats": 10, "booked": 0, "booked_pct": 0.0}]
    assert {j["journey"] for j in body["journeys"]} == set(funnel.JOURNEYS)
    assert body["journeys"][-1]["booked_pct"] is None  # a journey with no chats
    assert body["journey"] is None and body["errors"] == {} and body["excluded_accounts"] == 1
    assert body["range"]["preset"] == "7d" and body["read_at"] == "2026-12-07T10:00:00Z"


def test_journey_filter_narrows_stages_only_and_reads_nothing_again(env):
    body = env.client.get("/api/funnel?range=7d&journey=hotel").json()
    assert body["journey"] == "hotel"
    assert [s["chats"] for s in body["stages"]] == [10, 10, 10, 10, 5, 5, 5]
    assert body["journeys"][0]["journey"] == "one_way"  # every journey, whatever the filter
    env.client.get("/api/funnel?range=7d")
    assert len(env.calls["grid"]) == 1 and len(env.calls["headline"]) == 2  # one read per range, cached 20 s
    assert ("funnel:7d", live.NUMBERS_TTL_S) in env.ttls


def test_bad_journey_422(env):
    assert env.client.get("/api/funnel?journey=train").status_code == 422


def test_grid_failure_blanks_stages_and_journeys_only(env):
    env.fail.add("grid")
    body = env.client.get("/api/funnel?range=7d").json()
    assert body["stages"] is None and body["journeys"] is None
    assert body["errors"]["stages"].startswith("Not readable yet") and body["errors"]["journeys"] == body["errors"]["stages"]
    assert "grid" not in body["errors"] and body["headline"]["chats"]["value"] == 120


def test_headline_failure_blanks_only_itself(env):
    env.fail.add("headline")
    body = env.client.get("/api/funnel?range=7d").json()
    assert body["headline"] is None and set(body["errors"]) == {"headline"} and len(body["stages"]) == 7


@pytest.mark.parametrize("url,detail", [
    ("/api/funnel?range=90d", "Unknown range"),
    ("/api/funnel/part?name=effort&from=2026-08-01&to=2026-12-01", "Pick at most 92 days"),
    ("/api/funnel/stage?stage=2&from=2026-12-05&to=2026-12-01", "From must be on or before To"),
    ("/api/funnel/checkout?from=2026-12-01", "Use YYYY-MM-DD for from and to"),
])
def test_bad_range_400(env, url, detail):
    r = env.client.get(url)
    assert r.status_code == 400 and r.json() == {"detail": detail}


def test_live_unavailable_503(env, monkeypatch):
    @contextmanager
    def busy():
        raise live.LiveUnavailable("Bookkr's database is busy, try again in a moment")
        yield
    monkeypatch.setattr(live, "transaction", busy)
    for url in ("/api/funnel", "/api/funnel/part?name=planning", "/api/funnel/stage?stage=1", "/api/funnel/checkout"):
        assert env.client.get(url).status_code == 503


# ---- GET /api/funnel/part ----

def test_effort_is_compared_with_the_journey_passed_through(env):
    body = env.client.get("/api/funnel/part?name=effort&range=7d&journey=one_way").json()
    assert body["name"] == "effort" and body["journey"] == "one_way"
    assert body["data"]["chats"] == {"value": 60, "prev": 50, "change": "+20%"}
    assert sorted(env.calls["effort"]) == sorted([(R7.start, R7.end, ["u1"], "one_way"),
                                                  (R7.prev_start, R7.prev_end, ["u1"], "one_way")])
    assert ("funnel:part:7d:effort:one_way", funnel_api.PART_TTL_S) in env.ttls and funnel_api.PART_TTL_S == 300


def test_planning_and_checkout_read_the_current_window_without_journey(env):
    body = env.client.get("/api/funnel/part?name=planning&range=7d&journey=hotel").json()
    assert body["data"] == {"sides": {}} and body["journey"] is None
    assert env.calls["planning"] == [(R7.start, R7.end, ["u1"])]
    body = env.client.get("/api/funnel/part?name=checkout&range=7d").json()
    assert body["data"] == {"flight": {"attempts": 3}} and env.calls["checkout"] == [(R7.start, R7.end, ["u1"])]
    env.client.get("/api/funnel/part?name=planning&range=7d")  # the journey is not part of the planning key
    assert len(env.calls["planning"]) == 1


def test_part_failure_blanks_only_itself(env):
    env.fail.add("checkout")
    body = env.client.get("/api/funnel/part?name=checkout").json()
    assert body["data"] is None and body["errors"]["checkout"].startswith("Not readable yet")


def test_failed_part_is_kept_20_seconds_not_5_minutes(env):
    env.fail_prev.add("effort")  # an error from the previous window alone is still an error
    env.client.get("/api/funnel/part?name=effort&range=7d")
    env.fail.add("planning")
    env.client.get("/api/funnel/part?name=planning&range=7d")
    env.client.get("/api/funnel/part?name=checkout&range=7d")
    assert env.ttls == [("funnel:part:7d:effort:", live.NUMBERS_TTL_S), ("funnel:part:7d:planning:", live.NUMBERS_TTL_S),
                        ("funnel:part:7d:checkout:", funnel_api.PART_TTL_S)]


@pytest.mark.parametrize("query", ["name=journeys", "", "name=effort&journey=boat"])
def test_part_rejects_unknown(env, query):
    assert env.client.get(f"/api/funnel/part?{query}").status_code == 422


# ---- GET /api/funnel/stage and /api/funnel/checkout ----

def test_stage_list_passes_stage_journey_and_offset(env):
    body = env.client.get("/api/funnel/stage?stage=4&range=7d&journey=hotel&offset=50").json()
    assert body == {"stage": 4, "label": "Search run", "journey": "hotel", "rows": [{"id": "c1"}], "total": 61,
                    "offset": 50, "limit": 50, "errors": {}}
    assert env.calls["stage"] == [(R7.start, R7.end, ["u1"], 4, "hotel", 50)]


@pytest.mark.parametrize("query", ["stage=0", "stage=8", "", "stage=2&offset=-1", "stage=2&journey=x"])
def test_stage_list_rejects_unknown(env, query):
    assert env.client.get(f"/api/funnel/stage?{query}").status_code == 422


def test_stage_list_failure(env):
    env.fail.add("stage")
    body = env.client.get("/api/funnel/stage?stage=3").json()
    assert body["rows"] is None and body["total"] is None and "list" in body["errors"]


def test_checkout_attempts(env):
    body = env.client.get("/api/funnel/checkout?product=hotel&step=rooms&range=7d&offset=50").json()
    assert body["product"] == "hotel" and body["step"] == "rooms" and body["rows"] == [] and body["total"] == 0
    assert env.calls["attempts"] == [(R7.start, R7.end, ["u1"], "hotel", "rooms", 50)]
    env.client.get("/api/funnel/checkout")
    assert env.calls["attempts"][-1][3:] == ("flight", None, 0)
    assert env.client.get("/api/funnel/checkout?step=Seat_Map-2").status_code == 200  # the app's step names may grow


@pytest.mark.parametrize("query", ["product=train", "step=Fare%20chosen", "step=" + "a" * 61, "step=fare.x", "offset=-1"])
def test_checkout_attempts_rejects_unknown(env, query):
    assert env.client.get(f"/api/funnel/checkout?{query}").status_code == 422


# ---- readers: shapes from stub rows and zero rows ----

def test_stages_from_grid_never_rise_and_filter_by_journey():
    stages = funnel.stages_from(GRID)
    counts = [s["chats"] for s in stages]
    assert counts == sorted(counts, reverse=True) and sum(s["stopped"] for s in stages) == counts[0]
    assert [s["chats"] for s in funnel.stages_from(GRID, "unclear")] == [10, 10, 0, 0, 0, 0, 0]
    empty = funnel.stages_from([])
    assert [s["chats"] for s in empty] == [0] * 7 and all(s["pct_of_prev"] is None for s in empty)
    with pytest.raises(ValueError):
        funnel.stages_from(GRID, "boat")


def test_readers_with_zero_rows():
    c = FakeCon()
    assert funnel.read_grid(c, START, END, EX) == []
    assert funnel.read_headline(c, START, END, EX) == {
        "chats": 0, "flight_searches": 0, "hotel_searches": 0, "bookings_per_100": {"flights": None, "hotels": None}}
    effort = funnel.read_effort(c, START, END, EX)
    assert effort["chats"] == 0 and effort["median_msgs_to_search"] is None and effort["no_search_pct"] is None
    plan = funnel.read_planning(c, START, END, EX)
    assert plan["sides"]["planned"]["chats"] == 0 and plan["sides"]["direct"]["booked_pct"] is None
    assert [s["chats"] for s in plan["planned_steps"]] == [0] * 6 and plan["people"] == {
        "both": 0, "planned_only": 0, "direct_only": 0}
    assert funnel.read_checkout(c, START, END, EX) == {
        p: {"attempts": 0, "chats": 0, "payment_opened": 0, "confirmed": 0, "steps": []} for p in ("flight", "hotel")}
    assert funnel.read_stage_list(c, START, END, EX, 3, None, 0) == {"rows": [], "total": 0}
    assert funnel.read_checkout_attempts(c, START, END, EX, "flight", None, 0) == {"rows": [], "total": 0}


def _answer(names, *rows):
    return lambda sql: (names, list(rows))


def test_planning_shape():
    names = ["side", *funnel._SIDE_ZERO, "both_ways", "planned_only", "direct_only"]
    planned = ("planned", 10, 8, 9, 5, 4, 2, 2, 3, 1, 0, 2.5, 3, 5, 40)
    direct = ("direct", 50, 45, 0, 0, 40, 38, 3, 39, 6, 3, 3.1, 3, 5, 40)
    out = funnel.read_planning(FakeCon(_answer(names, planned, direct)), START, END, EX)
    assert out["people"] == {"both": 3, "planned_only": 5, "direct_only": 40}
    assert [(s["key"], s["chats"], s["pct_of_prev"]) for s in out["planned_steps"]] == [
        ("chats", 10, None), ("plan_shown", 9, 90.0), ("dates_picked", 5, 55.6), ("searched", 4, 80.0),
        ("booking_attempted", 1, 25.0), ("booked", 0, 0.0)]
    assert out["sides"]["direct"]["booked_pct"] == 6.0 and out["sides"]["unclear"]["chats"] == 0


def test_checkout_shape():
    steps = (["product", "step", "viewed", "completed", "skipped", "ended_here"],
             [("flight", "fare", 100, 40, 0, 60), ("flight", "payment", 10, 5, 0, 10)])
    totals = (["product", "attempts", "chats", "payment_opened", "confirmed"],
              [("flight", 100, 60, 10, 4), ("hotel", 0, 0, 0, 1)])
    con = FakeCon(lambda sql: totals if "VALUES" in sql else steps)
    out = funnel.read_checkout(con, START, END, EX)
    assert out["flight"]["attempts"] == 100 and out["hotel"]["confirmed"] == 1
    assert out["flight"]["steps"][0] == {"step": "fare", "viewed": 100, "completed": 40, "skipped": 0, "ended_here": 60}


def test_effort_shape_and_journey():
    names = ["chats", "avg_user_msgs", "median_msgs_to_search", "median_minutes_to_search", "no_search", "unresolved",
             "with_failures"]
    con = FakeCon(_answer(names, (200, 3.4, 3.0, 0.6666, 20, 10, 1)))
    out = funnel.read_effort(con, START, END, EX, "hotel")
    assert out["median_minutes_to_search"] == 0.7 and out["no_search_pct"] == 10.0 and out["with_failures_pct"] == 0.5
    sql, params = con.sent[0]
    assert "f.journey = $journey" in sql and params["journey"] == "hotel"
    with pytest.raises(ValueError):
        funnel.read_effort(FakeCon(), START, END, EX, "boat")


def test_stage_list_sql():
    con = FakeCon()
    funnel.read_stage_list(con, START, END, EX, 5, "trip_plan", 50)
    sql, params = con.sent[1]  # after the SAVEPOINT
    assert "stage = $stage AND journey = $journey" in sql and params["stage"] == 5 and params["offset"] == 50
    assert "LIMIT 50 OFFSET $offset" in sql  # the chat list's page (readers/chat.list_page)
    with pytest.raises(ValueError):
        funnel.read_stage_list(FakeCon(), START, END, EX, 9, None, 0)


def test_checkout_attempts_shape():
    names = ["total", "started", "started_at", "last_step", "steps_seen", "payment_opened", "minutes", "platform",
             "chat_session_id"]
    con = FakeCon(_answer(names, (7, None, "2026-12-07T05:00:00Z", "fare", 1, False, 2.5, "web", "c1")))
    out = funnel.read_checkout_attempts(con, START, END, EX, "flight", "fare", 0)
    assert out == {"total": 7, "rows": [{"started_at": "2026-12-07T05:00:00Z", "last_step": "fare", "steps_seen": 1,
                                         "payment_opened": False, "minutes": 2.5, "platform": "web",
                                         "chat_session_id": "c1"}]}
    assert "last_step = $step" in con.sent[0][0]
    con = FakeCon()
    funnel.read_checkout_attempts(con, START, END, EX, "hotel", None, 0)
    assert "$step" not in con.sent[0][0]
    with pytest.raises(ValueError):
        funnel.read_checkout_attempts(FakeCon(), START, END, EX, "train", None, 0)


def test_stage_and_booked_definitions():
    facts = funnel._facts()
    assert "WHEN b.booked THEN 7" in facts and "WHEN b.n_booking_attempts > 0 THEN 6" in facts
    # booked: a confirmed flight or hotel of the chat (the copy counted flight BOOKED only)
    assert "status::text IN ('BOOKED', 'TICKETED')" in facts and "status::text = 'CONFIRMED'" in facts
    assert '"HotelBookingState"' in facts and '"FlightBooking"' in facts
    assert "WHEN b.is_trip_plan THEN 'trip_plan'" in facts  # transform.py's JOURNEY_SQL, reused as it is
    # a chat belongs to its creator and to the window it was created in; per-chat facts are grouped, not per row
    assert 'c."createdAt" >= $start AND c."createdAt" < $end' in facts and 'NOT (c."userId" = ANY' in facts
    assert facts.count("GROUP BY 1") >= 5


def test_big_json_is_never_read():
    # the size test comes first, so a NULL metadata is "no card", and a big one is not read
    assert funnel.CARD_TYPE.startswith("CASE WHEN pg_column_size(metadata) >= 8000 THEN 'large' ELSE metadata->")
    assert funnel.PANEL_RESULTS.startswith('CASE WHEN pg_column_size(c."panelCards") >= 8000 THEN TRUE ELSE EXISTS')
    assert funnel.PANEL_PLAN.startswith('CASE WHEN pg_column_size(c."panelCards") >= 8000 THEN FALSE ELSE EXISTS')
    assert "'large')) AS result_card" in funnel._facts()


class SlowCon(FakeCon):
    """Its first `fails` statements over the facts are cancelled at the statement timeout."""
    def __init__(self, fails):
        super().__init__()
        self.fails = fails

    def execute(self, sql, params=None):
        if sql.startswith("WITH") and self.fails:
            self.fails -= 1
            self.sent.append((sql, params))
            raise psycopg.errors.QueryCanceled("statement timeout")
        return super().execute(sql, params)


def _kinds(con):
    return [s[0].split()[0] for s in con.sent]


@pytest.mark.parametrize("read", [lambda c: funnel.read_grid(c, START, END, EX),
                                  lambda c: funnel.read_stage_list(c, START, END, EX, 4, None, 0)])
def test_current_window_facts_are_read_once_more_when_too_slow(read):
    con = SlowCon(1)
    assert read(con) in ([], {"rows": [], "total": 0})
    assert _kinds(con) == ["SAVEPOINT", "WITH", "ROLLBACK", "WITH"]
    con = SlowCon(2)
    with pytest.raises(live.SectionError, match="Took too long to read, twice"):
        read(con)
    assert _kinds(con) == ["SAVEPOINT", "WITH", "ROLLBACK", "WITH"]


@pytest.mark.parametrize("read", [lambda c: funnel.read_effort(c, START, END, EX),
                                  lambda c: funnel.read_planning(c, START, END, EX),
                                  lambda c: funnel.read_checkout(c, START, END, EX)])
def test_other_reads_are_not_retried(read):
    # a retry holds the connection for up to 16 s: only the page's own grid and the stage list may do that
    con = SlowCon(1)
    with pytest.raises(psycopg.errors.QueryCanceled):
        read(con)
    assert _kinds(con) == ["WITH"]


# ---- what may leave the database ----

CALLS = {
    "headline": lambda c: funnel.read_headline(c, START, END, EX),
    "grid": lambda c: funnel.read_grid(c, START, END, EX),
    "effort": lambda c: funnel.read_effort(c, START, END, EX),
    "effort_journey": lambda c: funnel.read_effort(c, START, END, EX, "one_way"),
    "planning": lambda c: funnel.read_planning(c, START, END, EX),
    "checkout": lambda c: funnel.read_checkout(c, START, END, EX),
    "stage": lambda c: funnel.read_stage_list(c, START, END, EX, 2, None, 0),
    "stage_journey": lambda c: funnel.read_stage_list(c, START, END, EX, 2, "hotel", 0),
    "attempts": lambda c: funnel.read_checkout_attempts(c, START, END, EX, "flight", "fare", 0),
    "attempts_all": lambda c: funnel.read_checkout_attempts(c, START, END, EX, "hotel", None, 0),
}
# JSON columns, and the only ways they may be read: a named sub-key, the stored size, or (panel cards) the card list
# read for each card's `type` inside a test
JSON_USES = {
    "metadata": r"metadata->'card'->>'type'|pg_column_size\(metadata\)",
    '"panelCards"': r'pg_column_size\(c\."panelCards"\)|jsonb_typeof\(c\."panelCards"\)|THEN c\."panelCards" ELSE',
    '"flightState"': r"\"flightState\"->>'status'",
    '"multiCityState"': r"\"multiCityState\"->>'phase'",
    '"travelIntent"': r"\"travelIntent\"->>'tripType'",
    "parameters": r"parameters->>'(origin|destination)' IS NOT NULL",
    "properties": r"properties->>'(product|kind|booking_attempt_id|step|skipped|chat_session_id)'",
}


@pytest.mark.parametrize("name", CALLS)
def test_no_personal_data_and_json_only_by_named_keys(name):
    con = FakeCon()
    CALLS[name](con)
    sent = [(s, p) for s, p in con.sent if not s.startswith("SAVEPOINT")]
    assert sent
    for sql, params in sent:
        assert isinstance(params, dict) and _placeholders(sql) == set(params)
        assert not re.search(r"\$\w", db.to_pg(sql, params))
        assert re.match(r"\s*(SELECT|WITH)\b", sql)
        assert not PERSONAL.search(_select_list(sql))
        # the chat list's guest test reads the user's email inside EXISTS only (readers/chat.py)
        assert not re.search(r"\b(email|phone|content|rawText|title)\b|passwordHash", _strip_groups(sql, "EXISTS"))
        for column, allowed in JSON_USES.items():
            assert not re.sub(allowed, "", sql).count(column), (name, column)


def test_json_guard_catches_a_leak():
    leaks = {"metadata": "SELECT metadata FROM \"Message\"", "properties": "SELECT properties->>'email' FROM e",
             '"flightState"': 'SELECT f."flightState" FROM f', "parameters": "SELECT parameters FROM i"}
    for column, sql in leaks.items():
        assert re.sub(JSON_USES[column], "", sql).count(column)
