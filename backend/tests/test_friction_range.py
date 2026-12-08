from datetime import date

import pytest
from fastapi.testclient import TestClient

from bookr_analyst import api, friction_api
from bookr_analyst.friction import issues as IS
from bookr_analyst.ranges import RangeError

TODAY = date(2026, 12, 8)


class Row(dict):
    def __getitem__(self, k):
        return list(self.values())[k] if isinstance(k, int) else super().__getitem__(k)


class Cur:
    def __init__(self, rows):
        self.rows = [Row(r) for r in rows]

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows

    def __iter__(self):
        return iter(self.rows)


class FakeConn:
    """Canned rows keyed by the SQL's shape; keeps what ran so tests can look at it."""

    cur_start = None

    def __init__(self, stats=None, prev=None, meta=None, runs=None, last_run=None, bucket_chats=None):
        self.stats, self.prev, self.meta = stats or [], prev or [], meta or []
        self.runs, self.last_run, self.bucket_chats = runs or [], last_run, bucket_chats or []
        self.sql = []

    def execute(self, sql, params=()):
        self.sql.append((sql, list(params)))
        if "avg(CASE" in sql:
            return Cur(self.stats if params[0] == self.cur_start else self.prev)
        if "FROM issues WHERE id IN" in sql:
            return Cur(self.meta)
        if "ORDER BY id DESC LIMIT 1" in sql and "finished_at" in sql:
            return Cur([self.last_run] if self.last_run else [])
        if "FROM runs" in sql:
            return Cur(self.runs)
        if "SELECT i.bucket, count(DISTINCT" in sql:
            return Cur(self.bucket_chats)
        if "count(*) FROM items" in sql:
            return Cur([{"n": 0}])
        return Cur([])

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def issue_meta(iid, status="open", bucket="technical", status_at=None):
    return {"id": iid, "title": f"t{iid}", "theme": "Hotels", "description": "d", "bucket": bucket, "owner": "unknown",
            "fix_lane": "engineer", "recommended_fix": "", "lesson": "", "status": status, "status_note": None,
            "status_at": status_at, "created_at": "2026-11-01T00:00:00"}


def stat(iid, chats=3, last_day="2026-12-07"):
    return {"id": iid, "items": chats, "chats": chats, "users": chats, "sev": 2.0, "high": 0, "booked_chats": 0,
            "first_day": "2026-12-01", "last_day": last_day}


@pytest.fixture
def fake(monkeypatch):
    def install(**kw):
        f = FakeConn(**kw)
        f.cur_start = "2026-12-02"
        monkeypatch.setattr(IS, "conn", lambda: f)
        monkeypatch.setattr(IS, "_baseline", lambda *a, **k: {"chats": 10, "users": 5, "booked": 1, "booking_rate_pct": 10.0})
        return f
    return install


def test_range_maps_presets_to_days():
    f = IS.range_days
    assert f("today", None, None, TODAY) == (TODAY, TODAY)
    assert f("yesterday", None, None, TODAY) == (date(2026, 12, 7), date(2026, 12, 7))
    assert f("7d", None, None, TODAY) == (date(2026, 12, 2), TODAY)
    assert f("30d", None, None, TODAY) == (date(2026, 11, 9), TODAY)
    assert f("month", None, None, TODAY) == (date(2026, 12, 1), TODAY)
    assert f(None, "2026-11-01", "2026-11-05", TODAY) == (date(2026, 11, 1), date(2026, 11, 5))
    with pytest.raises(RangeError):
        f("7d", "2026-01-01", "2026-12-08", TODAY)       # more than 92 days
    with pytest.raises(RangeError):
        f("forever", None, None, TODAY)
    with pytest.raises(RangeError):
        f(None, "2026-12-01", "2026-12-30", TODAY)       # future


def test_group_filters_buckets(fake):
    assert IS.group_filter(None) == ""
    assert IS.group_filter("technical") == "AND i.bucket IN ('technical')"
    assert IS.group_filter("ai") == "AND i.bucket IN ('intent', 'suggestion')"
    with pytest.raises(ValueError):
        IS.group_filter("nope")
    f = fake(meta=[issue_meta(1, bucket="technical"), issue_meta(2, bucket="intent")], stats=[stat(1), stat(2)])
    rep = IS.range_report(date(2026, 12, 2), TODAY, None, "ai")
    assert [i["id"] for i in rep["issues"]] == [2]          # a technical issue never shows under AI
    item_sql = [s for s, _ in f.sql if "FROM items i" in s]
    assert item_sql and all("i.bucket IN ('intent', 'suggestion')" in s for s in item_sql)
    rep = IS.range_report(date(2026, 12, 2), TODAY, None, "technical")
    assert [i["id"] for i in rep["issues"]] == [1]


def test_previous_window_same_length_before(fake):
    fake()
    rep = IS.range_report(date(2026, 12, 2), TODAY, None, None)
    assert (rep["start"], rep["end"]) == ("2026-12-02", "2026-12-08")
    assert (rep["prev_start"], rep["prev_end"]) == ("2026-11-25", "2026-12-01")


def test_coverage_lists_missing_days():
    cov = IS.coverage(date(2026, 12, 6), TODAY, {"2026-12-06", "2026-12-07"})
    assert cov["days"] == 3 and cov["analysed"] == 2
    assert cov["missing"] == ["2026-12-08"]                  # today is missing until analysed
    assert cov["note"] == "2 of 3 days analysed"


def test_day_whose_latest_run_is_rules_counts_as_missing(fake):
    # the runs query keeps only the latest done run per day, so an llm run followed by a rules run arrives as rules
    fake(runs=[{"day": "2026-12-06", "mode": "rules", "sessions_scanned": 5, "sessions_judged": 0, "sessions_flagged": 0},
               {"day": "2026-12-07", "mode": "llm", "sessions_scanned": 5, "sessions_judged": 2, "sessions_flagged": 1}])
    rep = IS.range_report(date(2026, 12, 6), TODAY, None, None)
    cov = IS.coverage(date(2026, 12, 6), TODAY, rep["coverage"]["llm_days"])
    assert cov["analysed"] == 1 and "2026-12-06" in cov["missing"] and "2026-12-07" not in cov["missing"]
    assert rep["coverage"]["rules_only_days"] == ["2026-12-06"]


def test_brief_key_per_preset():
    k = friction_api._range_brief_key
    assert k("today", None, None, TODAY) is None
    assert k("yesterday", None, None, TODAY) == ("day", date(2026, 12, 7))
    assert k("7d", None, None, TODAY) == ("last7", date(2026, 12, 1))     # run anchored on yesterday (12-07): 12-01..12-07
    assert k("month", None, None, TODAY) == ("month", date(2026, 12, 1))
    assert k("30d", None, None, TODAY) is None
    assert k(None, "2026-12-01", "2026-12-03", TODAY) is None


def test_zero_analysed_days_says_so():
    cov = IS.coverage(date(2026, 12, 2), TODAY, set())
    assert cov["analysed"] == 0 and len(cov["missing"]) == 7
    assert cov["note"] == "0 of 7 days analysed"


def test_planned_hidden_by_default_regression_shown(fake):
    fake(meta=[issue_meta(1, "open"), issue_meta(2, "in_progress"), issue_meta(3, "fixed", status_at="2026-12-01T00:00:00"),
               issue_meta(4, "fixed", status_at="2026-12-09T10:00:00"), issue_meta(5, "wont_fix")],
         stats=[stat(i) for i in range(1, 6)])
    rep = IS.range_report(date(2026, 12, 2), TODAY, None, None)
    # #3 was marked fixed on 12-01 and seen again on 12-07: a regression. #4 was marked fixed after its last sighting.
    assert {i["id"] for i in rep["issues"]} == {1, 3}
    assert all(i["status"] == "open" or i["regression"] for i in rep["issues"])
    assert {i["id"] for i in rep["closed_but_seen"]} == {2, 4, 5}
    labels = {i["id"]: i["status_label"] for i in rep["closed_but_seen"]}
    assert labels == {2: "In progress", 4: "Fixed", 5: "Won't fix"}


def test_a_tab_leaves_regressions_to_the_board(fake):
    fake(meta=[issue_meta(1, "open"), issue_meta(3, "fixed", status_at="2026-12-01T00:00:00")],
         stats=[stat(1), stat(3)])
    rep = IS.range_report(date(2026, 12, 2), TODAY, None, None)
    assert {i["id"] for i in rep["issues"]} == {1, 3}            # the brief still sees the regression
    tab = IS.range_report(date(2026, 12, 2), TODAY, None, "technical")   # issue_meta's bucket is technical
    assert {i["id"] for i in tab["issues"]} == {1}


def _client(monkeypatch, fake):
    f = fake(meta=[issue_meta(1, "open"), issue_meta(2, "in_progress"), issue_meta(3, "wont_fix"),
                   issue_meta(4, "not_issue")], stats=[stat(1), stat(2), stat(3)],
             runs=[{"day": "2026-12-06", "mode": "llm", "sessions_scanned": 5, "sessions_judged": 2, "sessions_flagged": 1}],
             last_run={"finished_at": "2026-12-07T01:30:00", "day": "2026-12-06"})
    monkeypatch.setattr(friction_api, "conn", lambda: f)
    monkeypatch.setattr(friction_api, "today_ist", lambda: TODAY)
    monkeypatch.setattr(friction_api.IS, "latest_brief", lambda p, s: {"period": p, "start": s})
    monkeypatch.setattr(friction_api.IS, "state", lambda: {})
    monkeypatch.setattr(friction_api.J, "llm_enabled", lambda: False)
    return TestClient(api.app), f


def test_endpoint_range_coverage_last_run_brief(monkeypatch, fake):
    c, f = _client(monkeypatch, fake)
    r = c.get("/api/friction/report?range=7d&group=technical")
    assert r.status_code == 200, r.text
    b = r.json()
    assert (b["start"], b["end"]) == ("2026-12-02", "2026-12-08")
    assert b["coverage"]["days"] == 7 and b["coverage"]["analysed"] == 1 and len(b["coverage"]["missing"]) == 6
    assert b["last_run"] == {"at": "2026-12-07T01:30:00", "day": "2026-12-06"}
    assert b["brief"] == {"period": "last7", "start": "2026-12-01"}
    assert [i["id"] for i in b["issues"]] == [1]
    closed = c.get("/api/friction/report?range=7d&closed=1").json()
    # Closed = won't fix / not an issue, seen in the range (#4 was not seen; #2 is in progress, on the board)
    assert [i["id"] for i in closed["issues"]] == [3] and closed["issues"][0]["status_label"] == "Won't fix"
    assert closed["counts"]["closed"] == 1
    # a custom range is not a period the run writes
    assert c.get("/api/friction/report?from=2026-12-01&to=2026-12-03").json()["brief"] is None


def test_endpoint_bad_range_is_400(monkeypatch, fake):
    c, _ = _client(monkeypatch, fake)
    assert c.get("/api/friction/report?from=2026-01-01&to=2026-12-01").status_code == 400
    assert c.get("/api/friction/report?range=forever").status_code == 400
    assert c.get("/api/friction/report?range=7d&group=nope").status_code == 400
    assert c.get("/api/friction/report?range=month&compare=half").status_code == 400


def test_month_previous_window_same_and_full():
    def f(*a):
        return IS.range_prev(IS.range_at(*a))
    assert f("month", None, None, date(2026, 12, 9)) == (date(2026, 11, 1), date(2026, 11, 9))
    assert f("month", None, None, date(2026, 12, 9), "same") == (date(2026, 11, 1), date(2026, 11, 9))
    assert f("month", None, None, date(2026, 12, 9), "full") == (date(2026, 11, 1), date(2026, 11, 30))
    assert f("month", None, None, date(2026, 3, 31)) == (date(2026, 2, 1), date(2026, 2, 28))
    assert f("month", None, None, date(2026, 1, 15)) == (date(2025, 12, 1), date(2025, 12, 15))
    assert f("7d", None, None, TODAY, "full") is None
    assert f(None, "2026-11-01", "2026-11-05", TODAY, "full") is None
    with pytest.raises(RangeError, match="Unknown comparison"):
        IS.range_at("month", None, None, TODAY, "half")


def test_endpoint_compare_block_and_previous_window(monkeypatch, fake):
    c, _ = _client(monkeypatch, fake)
    monkeypatch.setattr(friction_api, "today_ist", lambda: date(2026, 12, 9))
    same = c.get("/api/friction/report?range=month").json()
    assert same["compare"] == {"mode": "same", "of": "Nov"}
    assert (same["prev_start"], same["prev_end"]) == ("2026-11-01", "2026-11-09")
    full = c.get("/api/friction/report?range=month&compare=full").json()
    assert full["compare"] == {"mode": "full", "of": "Nov"}
    assert (full["prev_start"], full["prev_end"]) == ("2026-11-01", "2026-11-30")
    other = c.get("/api/friction/report?range=7d&compare=full").json()
    assert other["compare"] is None and other["prev_start"] == "2026-11-26"
