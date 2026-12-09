"""The live Groups section: GET /api/groups and /api/groups/{id}. API tests fake the transaction and patch the readers
on `groups_api`; reader tests run the real SQL builders against the recording connection: no database is touched."""
import threading
from contextlib import contextmanager
from datetime import datetime

import psycopg
import pytest
from fastapi.testclient import TestClient

from bookr_analyst import api, auth, groups_api, live, live_page
from bookr_analyst.ranges import parse_range
from bookr_analyst.readers import groups
from test_readers import END, EX, PERSONAL, START, FakeCon, _placeholders, _select_list
from bookr_analyst import db

NOW = datetime(2026, 12, 7, 10, 0, 0)
R7 = parse_range("7d", None, None, NOW)
PREV_STARTS = {parse_range(p, None, None, NOW).prev_start for p in ("today", "7d", "30d")}


def row(i, stage="formed"):
    return {"id": f"g{i}", "formed_at": "2026-12-06T10:00:00Z", "members": 2, "people_messages": 4, "bookkr_replies": 3,
            "plans": 1, "flight_searches_with_results": 0, "hotel_searches": 0,
            "bookings": {"flights": 0, "hotels": 0}, "last_activity": "2026-12-06T11:00:00Z", "stage": stage}


def numbers(n):
    return {"formed": n, "members_joined": 2 * n, "people_messages": 10, "bookkr_replies": 8, "plans": 2,
            "searched_with_results": 1, "booked": 0}


class Env:
    def __init__(self):
        self.fail = set()
        self.fail_prev = set()
        self.calls = []
        self.lock = threading.Lock()


@pytest.fixture
def env(monkeypatch):
    live.clear_cache()
    auth._auth = None
    e = Env()

    class Con:
        def execute(self, sql, params=None):
            return self

    @contextmanager
    def tx():
        yield Con()

    def guard(name, start=None):
        if name in e.fail or (name in e.fail_prev and start in PREV_STARTS):
            raise psycopg.errors.UndefinedTable("missing")

    def read_numbers(con, start, end, ids):
        with e.lock:
            e.calls.append(("numbers", start, end, ids))
        guard("numbers", start)
        return numbers(2 if start in PREV_STARTS else 3)

    def read_groups(con, start, end, ids):
        with e.lock:
            e.calls.append(("groups", start, end, ids))
        guard("groups")
        return [row(1, "booked"), row(2, "searched"), row(3, "planned"), row(4)]

    monkeypatch.setattr(live, "transaction", tx)
    monkeypatch.setattr(live, "excluded", lambda con, errors: {"ids": ["u1"], "accounts": 1})
    monkeypatch.setattr(live_page, "utcnow", lambda: NOW)
    monkeypatch.setattr(groups_api, "read_group_numbers", read_numbers)
    monkeypatch.setattr(groups_api, "read_groups", read_groups)
    monkeypatch.setattr(groups_api, "read_group", lambda con, gid: None if gid == "none" else row(1, "booked"))
    monkeypatch.setattr(groups_api, "read_chat", lambda con, gid: {"created_at": "2026-12-05T09:00:00Z",
                                                                    "user": {"id_short": "abcd1234", "guest": False}})
    monkeypatch.setattr(groups_api, "read_members", lambda con, gid: [
        {"role": "OWNER", "status": "ACTIVE", "joined_at": "2026-12-05T09:00:00Z", "left_at": None, "guest": False,
         "id_short": "abcd1234"}])
    monkeypatch.setattr(groups_api, "read_invites", lambda con, gid: {"by_channel": [{"channel": "WHATSAPP", "sent": 1, "used": 1}]})
    monkeypatch.setattr(groups_api, "read_bookings", lambda con, gid: [{"product": "flights", "id": "fb1"}])
    e.client = TestClient(api.app)
    return e


def test_groups_compares_windows_and_derives_conversion(env):
    r = env.client.get("/api/groups?range=7d")
    assert r.status_code == 200
    body = r.json()
    assert body["numbers"]["formed"] == {"value": 3, "prev": 2, "change": "+50%"}
    assert [c["stage"] for c in body["conversion"]] == ["formed", "planned", "searched", "booked"]
    assert [c["groups"] for c in body["conversion"]] == [4, 3, 2, 1]
    assert [g["id"] for g in body["list"]] == ["g1", "g2", "g3", "g4"] and body["total"] == 4
    assert body["range"]["preset"] == "7d" and body["errors"] == {} and body["excluded_accounts"] == 1
    assert ("groups", R7.start, R7.end, ["u1"]) in env.calls


def test_stage_filter_and_offset(env):
    body = env.client.get("/api/groups?range=7d&stage=searched").json()
    assert [g["id"] for g in body["list"]] == ["g2"] and body["total"] == 1
    assert env.client.get("/api/groups?range=7d&offset=3").json()["list"] == [row(4)]
    assert env.client.get("/api/groups?range=7d&stage=nope").status_code == 422


def test_a_stage_or_page_is_picked_from_one_read_of_the_range(env):
    for q in ("", "&stage=searched", "&stage=booked", "&offset=3"):
        assert env.client.get(f"/api/groups?range=7d{q}").status_code == 200
    assert sum(1 for c in env.calls if c[0] == "groups") == 1


def test_bad_range_is_400(env):
    assert env.client.get("/api/groups?from=2026-01-01&to=2026-12-01").status_code == 400
    assert env.client.get("/api/groups?range=nope").status_code == 400


def test_failing_groups_blanks_list_and_conversion_only(env):
    env.fail.add("groups")
    body = env.client.get("/api/groups?range=7d").json()
    assert body["list"] is None and body["conversion"] is None and body["total"] is None
    assert body["errors"]["groups"].startswith("Not readable yet") and body["numbers"]["formed"]["value"] == 3


def test_failing_numbers_blanks_only_numbers(env):
    env.fail.add("numbers")
    body = env.client.get("/api/groups?range=7d").json()
    assert body["numbers"] is None and body["errors"]["numbers"].startswith("Not readable yet")
    assert len(body["list"]) == 4


def test_previous_window_failure_is_reported(env):
    env.fail_prev.add("numbers")
    body = env.client.get("/api/groups?range=7d").json()
    assert body["numbers"]["formed"] == {"value": 3, "prev": None, "change": None} and "numbers" in body["errors"]


def test_detail(env):
    body = env.client.get("/api/groups/g1").json()
    assert body["group"]["stage"] == "booked" and body["group"]["creator"] == {"id_short": "abcd1234", "guest": False}
    assert body["members"][0]["id_short"] == "abcd1234" and "email" not in str(body)
    assert body["invites"]["by_channel"] == [{"channel": "WHATSAPP", "sent": 1, "used": 1}]
    assert body["bookings"] == [{"product": "flights", "id": "fb1"}] and body["errors"] == {}


def test_detail_404_when_not_a_group(env):
    assert env.client.get("/api/groups/none").status_code == 404


def test_detail_failed_section_blanks_only_itself(env, monkeypatch):
    def boom(con, gid):
        raise psycopg.errors.UndefinedTable("missing")
    monkeypatch.setattr(groups_api, "read_invites", boom)
    body = env.client.get("/api/groups/g1").json()
    assert body["invites"] is None and "invites" in body["errors"] and body["members"]


# ---- readers ----

CALLS = {
    "numbers": lambda c: groups.read_group_numbers(c, START, END, EX),
    "groups": lambda c: groups.read_groups(c, START, END, EX),
    "group": lambda c: groups.read_group(c, "g1"),
    "members": lambda c: groups.read_members(c, "g1"),
    "invites": lambda c: groups.read_invites(c, "g1"),
}


def test_zero_rows():
    assert groups.read_group_numbers(FakeCon(), START, END, EX) == {
        "formed": 0, "members_joined": 0, "active_members": 0, "people_messages": 0, "bookkr_replies": 0, "plans": 0,
        "searched_with_results": 0, "booked": 0}
    assert groups.read_groups(FakeCon(), START, END, EX) == []
    assert groups.read_group(FakeCon(), "g1") is None
    assert groups.read_members(FakeCon(), "g1") == []
    assert groups.read_invites(FakeCon(), "g1") == {"by_channel": []}
    assert [c["groups"] for c in groups.conversion([])] == [0, 0, 0, 0]


@pytest.mark.parametrize("name", CALLS)
def test_every_statement_is_clean(name):
    con = FakeCon()
    CALLS[name](con)
    assert con.sent
    for sql, params in con.sent:
        assert _placeholders(sql) == set(params)
        assert not PERSONAL.search(_select_list(sql))
        assert "token" not in _select_list(sql).lower() and "recipient" not in _select_list(sql).lower()
        db.to_pg(sql, params)


def test_stage_is_the_furthest_reached():
    base = {"id": "g", "formed_at": "x", "last_activity": None, "members": 2, "people_messages": 0, "bookkr_replies": 0,
            "plans": 0, "flight_searches_with_results": 0, "hotel_searches": 0, "flights_booked": 0, "hotels_booked": 0}
    names = list(base)

    def stage(**kw):
        d = {**base, **kw}
        return groups.read_groups(FakeCon(lambda s: (names, [tuple(d[n] for n in names)])), START, END, EX)[0]["stage"]

    assert stage() == "formed" and stage(plans=1) == "planned"
    assert stage(plans=1, flight_searches_with_results=1) == "searched"
    assert stage(hotels_booked=1) == "booked"
