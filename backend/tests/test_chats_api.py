"""The live Chats section: GET /api/chats and GET /api/chats/{id}. API tests fake the transaction and the readers (the
tests/test_bookings_api.py style); reader tests run the real SQL builders against the recording connection of
tests/test_readers.py. No database is touched."""
import json
import re
from contextlib import contextmanager
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from bookr_analyst import api, auth, chats_api, live, live_page
from bookr_analyst.readers import chat
from test_readers import END, EX, START, FakeCon, PERSONAL, _placeholders, _select_list, _strip_groups

NOW = datetime(2026, 12, 7, 10, 0, 0)

CHAT = {"id": "c1", "created_at": "2026-12-07T05:00:00Z", "is_group": False,
        "user": {"id_short": "abcd1234", "guest": False}, "members": 1}


@pytest.fixture
def env(monkeypatch):
    live.clear_cache()
    auth._auth = None

    class Con:
        def execute(self, sql, params=None):
            return self

    @contextmanager
    def tx():
        yield Con()

    class S:
        calls: dict = {}
        chat = dict(CHAT)

    s = S()
    s.calls = {}
    monkeypatch.setattr(live, "transaction", tx)
    monkeypatch.setattr(live, "excluded", lambda con, errors: {"ids": ["u1"], "accounts": 1})
    monkeypatch.setattr(live_page, "utcnow", lambda: NOW)

    def stub(name, value):
        def f(con, *args):
            s.calls.setdefault(name, []).append(args)
            return value() if callable(value) else value
        monkeypatch.setattr(chats_api, name_of[name], f)

    name_of = {"chat": "read_chat", "messages": "read_messages", "searches": "read_searches",
               "bookings": "read_bookings", "llm": "read_llm", "list": "read_chat_list"}
    stub("chat", lambda: s.chat and dict(s.chat))
    stub("messages", [{"at": "2026-12-07T05:00:01Z", "role": "USER", "kind": None, "text": "hi", "card_type": None,
                       "card": None, "card_summary": None}])
    stub("searches", {"flights": [{"from": "DEL", "to": "BOM", "results": 12}], "hotels": []})
    stub("bookings", [{"product": "flights", "id": "fb1", "status": "BOOKED", "amount_inr": 5000.0,
                       "created_at": "2026-12-07T05:09:00Z"}])
    stub("llm", [{"task": "chat", "calls": 3, "failures": 0, "avg_ms": 900}])
    stub("list", {"rows": [{"id": "c1"}], "total": 61})
    s.client = TestClient(api.app)
    return s


def test_detail_has_every_part(env):
    r = env.client.get("/api/chats/c1")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"chat", "messages", "searches", "bookings", "llm", "errors"}
    assert body["chat"] == CHAT and body["errors"] == {}
    assert body["searches"]["flights"][0]["results"] == 12 and body["bookings"][0]["id"] == "fb1"
    for name in ("chat", "messages", "searches", "bookings", "llm"):
        assert env.calls[name] == [("c1",)]


def test_chat_404(env):
    env.chat = None
    assert env.client.get("/api/chats/nope").status_code == 404


def test_detail_failed_section_blanks_only_itself(env, monkeypatch):
    def boom(con, chat_id):
        import psycopg
        raise psycopg.errors.UndefinedTable("missing")
    monkeypatch.setattr(chats_api, "read_llm", boom)
    body = env.client.get("/api/chats/c1").json()
    assert body["llm"] is None and set(body["errors"]) == {"llm"} and body["chat"]["id"] == "c1"


def test_chat_unreadable_is_not_404(env, monkeypatch):
    import psycopg

    def boom(con, chat_id):
        raise psycopg.errors.UndefinedTable("missing")
    monkeypatch.setattr(chats_api, "read_chat", boom)
    r = env.client.get("/api/chats/c1")
    assert r.status_code == 200 and r.json()["chat"] is None and "chat" in r.json()["errors"]


def test_list_filters(env):
    body = env.client.get("/api/chats?range=7d&booked=yes&group=no&offset=50").json()
    assert body["total"] == 61 and body["offset"] == 50 and body["limit"] == 50 and body["rows"] == [{"id": "c1"}]
    args = env.calls["list"][0]
    assert args[2:] == (["u1"], "yes", "no", 50, "any", "any")
    env.client.get("/api/chats?range=7d")
    assert env.calls["list"][1][3:] == ("any", "any", 0, "any", "any")


def test_list_journey_and_product(env):
    env.client.get("/api/chats?range=7d&journey=round_trip&product=hotels")
    assert env.calls["list"][0][2:] == (["u1"], "any", "any", 0, "round_trip", "hotels")


def test_list_cache_key_includes_the_new_filters(env):
    for q in ("", "&journey=hotel", "&product=flights", "&journey=hotel", "&journey=hotel&product=flights"):
        env.client.get("/api/chats?range=7d" + q)
    assert len(env.calls["list"]) == 4  # the repeated journey=hotel request is served from the cache


def test_detail_reads_on_two_connections(env, monkeypatch):
    groups = []
    real = live_page.read_parallel
    monkeypatch.setattr(live_page, "read_parallel", lambda *g: (groups.append(len(g)), real(*g))[1])
    assert env.client.get("/api/chats/c1").status_code == 200
    assert groups == [2]


@pytest.mark.parametrize("query", ["booked=maybe", "group=x", "offset=-1", "journey=nope", "product=cars"])
def test_list_rejects_unknown_filters(env, query):
    assert env.client.get(f"/api/chats?{query}").status_code == 422


def test_list_bad_range_400(env):
    assert env.client.get("/api/chats?range=nope").status_code == 400


# ---- readers ----

def _msg_answer(content, card=None, card_type=None, has_card=None, items=None):
    def answer(sql):
        return ["at", "role", "kind", "content", "card_type", "card", "has_card", "card_items"], \
            [("2026-12-07T05:00:00Z", "USER", None, content, card_type, card,
              card_type is not None if has_card is None else has_card, items)]
    return answer


def test_messages_masked():
    out = chat.read_messages(FakeCon(_msg_answer("call me at 9876543210")), "c1")
    assert "[phone]" in out[0]["text"] and "9876543210" not in out[0]["text"]
    out = chat.read_messages(FakeCon(_msg_answer("x" * 5000)), "c1")
    assert len(out[0]["text"]) == 4001


def test_card_is_masked_and_typed():
    card = {"type": "intent_confirmation", "email": "a@b.com", "note": "mail me a@b.com"}
    out = chat.read_messages(FakeCon(_msg_answer("hi", json.dumps(card), "intent_confirmation")), "c1")
    assert out[0]["card_type"] == "intent_confirmation"
    assert out[0]["card"]["email"] == "[redacted]" and out[0]["card"]["note"] == "mail me [email]"


def test_card_too_big_is_null():
    sql = FakeCon()
    chat.read_messages(sql, "c1")
    text = sql.sent[0][0]
    assert "octet_length((metadata->'card')::text) < 8192 THEN" in text and "metadata->'card'" in text and "deletedAt" in text and "LIMIT 500" in text
    # a card the database did not send (8 KB or more) comes out null, whatever the type
    out = chat.read_messages(FakeCon(_msg_answer("hi", None, "flight_results", items=183)), "c1")
    assert out[0]["card"] is None and out[0]["card_type"] == "flight_results"
    assert out[0]["card_summary"] == {"type": "flight_results", "items": 183}
    assert "card.data.data" not in text and "{card,data,data}" in text and "{card,data,options}" in text


def test_oversized_card_without_a_list_has_no_item_count_and_small_card_no_summary():
    out = chat.read_messages(FakeCon(_msg_answer("hi", None, "weird", items=None)), "c1")
    assert out[0]["card_summary"] == {"type": "weird", "items": None}
    out = chat.read_messages(FakeCon(_msg_answer("hi", json.dumps({"type": "payment_result"}), "payment_result")), "c1")
    assert out[0]["card"] == {"type": "payment_result"} and out[0]["card_summary"] is None
    out = chat.read_messages(FakeCon(_msg_answer("hi")), "c1")
    assert out[0]["card"] is None and out[0]["card_summary"] is None


def test_readers_with_zero_rows():
    c = FakeCon()
    assert chat.read_chat(c, "x") is None
    assert chat.read_messages(c, "x") == [] and chat.read_bookings(c, "x") == [] and chat.read_llm(c, "x") == []
    assert chat.read_searches(c, "x") == {"flights": [], "hotels": []}
    assert chat.read_chat_list(c, START, END, EX, "any", "any", 0) == {"rows": [], "total": 0}


def test_chat_and_list_shape():
    row = {"id": "c1", "created_at": "t", "is_group": None, "id_short": "abcd1234", "guest": 1, "members": 2}
    out = chat.read_chat(FakeCon(lambda s: (list(row), [tuple(row.values())])), "c1")
    assert out == {"id": "c1", "created_at": "t", "is_group": False, "user": {"id_short": "abcd1234", "guest": True},
                   "members": 2}
    lst = {"total": 7, "id": "c1", "created_at": "t", "id_short": "abcd1234", "guest": False, "is_group": True,
           "flight_booked": True, "hotel_booked": False, "messages": 4, "searches": 2}
    out = chat.read_chat_list(FakeCon(lambda s: (list(lst), [tuple(lst.values())])), START, END, EX, "any", "any", 0)
    assert out == {"total": 7, "rows": [{"id": "c1", "created_at": "t", "user": {"id_short": "abcd1234", "guest": False},
                                         "messages": 4, "searches": 2, "booked": True, "product_booked": "flights",
                                         "is_group": True}]}


def test_list_sql_filters_and_groups():
    def sql_for(booked, group):
        con = FakeCon()
        chat.read_chat_list(con, START, END, EX, booked, group, 0)
        return con.sent[0][0]
    any_ = sql_for("any", "any")
    assert " AND ((EXISTS" not in any_ and " AND (NOT " not in any_
    yes_no = sql_for("yes", "no")
    assert re.search(r'NOT \(c\."userId" = ANY\(\$excluded::text\[\]\)\) AND \(\(EXISTS .*\) AND \(NOT \(c\."isGroupChat"',
                     yes_no.replace("\n", " "))
    assert "GROUP BY" in any_ and "IN (SELECT id FROM page)" in any_  # counts are grouped subqueries over the page
    assert "LIMIT 50 OFFSET $offset" in any_ and "ORDER BY created DESC" in any_
    with pytest.raises(ValueError):
        chat.read_chat_list(FakeCon(), START, END, EX, "maybe", "any", 0)


def test_list_journey_and_product_sql():
    con = FakeCon()
    chat.read_chat_list(con, START, END, EX, "any", "no", 0, "hotel", "flights")
    sql = con.sent[-1][0]
    assert "facts fx JOIN \"ChatSession\" c" in sql and "fx.journey = $journey" in sql
    assert "FROM \"FlightBooking\" f" in sql and con.sent[-1][1]["journey"] == "hotel"
    con = FakeCon()
    chat.read_chat_list(con, START, END, EX, "any", "any", 0, "any", "hotels")
    assert "journey" not in con.sent[-1][1] and "HotelBookingState" in con.sent[-1][0]
    for bad in (("bad", "any"), ("any", "cars")):
        with pytest.raises(ValueError):
            chat.read_chat_list(FakeCon(), START, END, EX, "any", "any", 0, *bad)


CALLS = {
    "chat": lambda c: chat.read_chat(c, "c1"), "messages": lambda c: chat.read_messages(c, "c1"),
    "searches": lambda c: chat.read_searches(c, "c1"), "bookings": lambda c: chat.read_bookings(c, "c1"),
    "llm": lambda c: chat.read_llm(c, "c1"),
    **{f"list:{b}:{g}": (lambda c, b=b, g=g: chat.read_chat_list(c, START, END, EX, b, g, 0))
       for b in chat.YES_NO for g in chat.YES_NO},
    "list:journey": lambda c: chat.read_chat_list(c, START, END, EX, "yes", "no", 0, "round_trip", "flights"),
    "list:hotel": lambda c: chat.read_chat_list(c, START, END, EX, "any", "any", 0, "flight_hotel", "hotels"),
}
WHOLE_METADATA = re.compile(r'\bmetadata\b(?!\s*(->|#>))')


@pytest.mark.parametrize("name", CALLS)
def test_no_personal_data_selected(name):
    con = FakeCon()
    CALLS[name](con)
    assert con.sent
    for sql, params in con.sent:
        if sql.startswith(("SAVEPOINT", "ROLLBACK")):
            continue
        assert isinstance(params, dict) and _placeholders(sql) == set(params)
        assert re.match(r"\s*(SELECT|WITH)\b", sql)
        assert not PERSONAL.search(_select_list(sql))
        # the user's email is only tested (LIKE) inside EXISTS; never anywhere else
        assert not re.search(r"\b(email|phone)\b|passwordHash", _strip_groups(sql, "EXISTS"))
        # only the card sub-key of metadata (its size, for the Funnel's facts, is fine)
        assert not WHOLE_METADATA.search(sql.replace("pg_column_size(metadata)", ""))
        assert "recipientEmail" not in sql and "rawResponse" not in sql and "details" not in sql


def test_guard_catches_a_leak():
    assert PERSONAL.search(_select_list('SELECT gu.email FROM "User" gu'))
    assert WHOLE_METADATA.search('SELECT metadata FROM "Message"')
    assert not WHOLE_METADATA.search("SELECT metadata->'card' FROM \"Message\"")
