"""The live Bookings section: GET /api/bookings, /api/bookings/list and /api/bookings/{flights|hotels}/{id}.

API tests patch the readers on `bookings_api` and fake the transaction (the tests/test_home_api.py style). Reader tests
run the real SQL builders against the recording connection from tests/test_readers.py: no database is touched."""
import re
import threading
from contextlib import contextmanager
from datetime import datetime

import psycopg
import pytest
from fastapi.testclient import TestClient

from bookr_analyst import api, auth, bookings_api, live, live_page
from bookr_analyst.masking import mask_email
from bookr_analyst.ranges import parse_range
from bookr_analyst.readers import booking_detail, bookings
from test_readers import END, EX, START, FakeCon, PERSONAL, _placeholders, _select_list, _strip_groups

NOW = datetime(2026, 12, 7, 10, 0, 0)
R7 = parse_range("7d", None, None, NOW)
PREV_STARTS = {parse_range(p, None, None, NOW).prev_start for p in ("today", "7d", "30d")}


def product(n, gbv=1000.0, wallet=100.0):
    return {"confirmed": n, "with_wallet": 1, "not_inr": 0, "inr_confirmed": n, "gbv": gbv, "wallet": wallet,
            "cancelled": 0, "failed": 1, "abandoned": 0}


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


BOOKING = {"product": "flights", "id": "fb1", "status": "BOOKED", "legs": [{"direction": "OUTBOUND", "from": "DEL"}],
           "hotel": None, "chat_session_id": "c1"}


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
    monkeypatch.setattr(bookings_api, "read_products", s.make("products", lambda a: {
        "flights": product(2 if a[0] in PREV_STARTS else 3), "hotels": product(1, gbv=0.0, wallet=0.0)}))
    monkeypatch.setattr(bookings_api, "read_daily_bookings", s.make("daily", lambda a: [
        {"day": "2026-12-06", "flights": 1, "hotels": 0, "flights_gbv": 5000.0, "hotels_gbv": 0}]))
    monkeypatch.setattr(bookings_api, "read_booking_list", s.make("list", lambda a: {"rows": [{"id": "fb1"}], "total": 61}))
    s.booking = dict(BOOKING)
    monkeypatch.setattr(bookings_api, "read_booking", s.make("booking", lambda a: s.booking and dict(s.booking)))
    monkeypatch.setattr(bookings_api, "read_payment", s.make("payment", lambda a: {
        "order": {"status": "CAPTURED"}, "attempts": [{"status": "CAPTURED"}], "refunds": []}))
    monkeypatch.setattr(bookings_api, "read_wallet", s.make("wallet", lambda a: [{"kind": "DEBIT"}]))
    monkeypatch.setattr(bookings_api, "read_webhooks", s.make("webhooks", lambda a: [{"event": "payment.captured"}]))
    monkeypatch.setattr(bookings_api, "read_user", s.make("user", lambda a: {"id_short": "abcd1234", "masked_email": "a•••@gmail.com"}))
    monkeypatch.setattr(bookings_api, "read_also_in_chat", s.make("also", lambda a: [{"product": "hotels", "id": "h1", "status": "CONFIRMED"}]))
    s.client = TestClient(api.app)
    return s


# ---- GET /api/bookings ----

def test_bookings_compares_windows(env):
    r = env.client.get("/api/bookings?range=7d")
    assert r.status_code == 200
    body = r.json()
    flights = body["numbers"]["flights"]
    assert flights["confirmed"] == {"value": 3, "prev": 2, "change": "+50%"}
    assert flights["card"]["value"] == 900.0 and flights["avg"]["value"] == 333.33
    assert body["numbers"]["hotels"]["avg"]["value"] == 0.0
    assert env.calls["products"] == [(R7.start, R7.end, ["u1"]), (R7.prev_start, R7.prev_end, ["u1"])]
    # the two windows are read at the same time, each in its own transaction
    assert env.cons["products"][0] is not env.cons["products"][1]
    assert body["daily"] == [{"day": "2026-12-06", "flights": 1, "hotels": 0, "flights_gbv": 5000.0, "hotels_gbv": 0}]
    assert env.calls["daily"] == [(R7.start, R7.end, ["u1"])]
    assert body["range"] == {"preset": "7d", "label": R7.label, "previous_label": R7.previous_label, "from": None, "to": None}
    assert body["read_at"] == "2026-12-07T10:00:00Z"
    assert body["excluded_accounts"] == 1
    assert body["errors"] == {}


def test_daily_null_for_today(env):
    assert env.client.get("/api/bookings?range=today").json()["daily"] is None
    assert env.client.get("/api/bookings?range=yesterday").json()["daily"] is None
    assert "daily" not in env.calls
    assert isinstance(env.client.get("/api/bookings?range=30d").json()["daily"], list)


def test_custom_range_echoes_dates(env):
    body = env.client.get("/api/bookings?from=2026-12-01&to=2026-12-05").json()
    assert body["range"]["preset"] == "custom" and (body["range"]["from"], body["range"]["to"]) == ("2026-12-01", "2026-12-05")


def test_bookings_failed_section_blanks_only_itself(env):
    env.fail.add("products")
    body = env.client.get("/api/bookings?range=7d").json()
    assert body["numbers"] is None and body["errors"]["numbers"].startswith("Not readable yet")
    assert body["daily"] is not None


def test_previous_window_failure_is_reported(env):
    env.fail_prev.add("products")
    body = env.client.get("/api/bookings?range=7d").json()
    assert body["numbers"]["flights"]["confirmed"] == {"value": 3, "prev": None, "change": None}
    assert body["errors"]["numbers"].startswith("Not readable yet")


def test_bookings_cached_for_20_seconds(env):
    env.client.get("/api/bookings?range=7d")
    env.client.get("/api/bookings?range=7d")
    assert len(env.calls["products"]) == 2


def test_live_unavailable_503(env, monkeypatch):
    @contextmanager
    def busy():
        raise live.LiveUnavailable("Bookkr's database is busy, try again in a moment")
        yield
    monkeypatch.setattr(live, "transaction", busy)
    for url in ("/api/bookings", "/api/bookings/list", "/api/bookings/flights/fb1"):
        r = env.client.get(url)
        assert r.status_code == 503 and r.json() == {"detail": "Bookkr's database is busy, try again in a moment"}


@pytest.mark.parametrize("url,detail", [
    ("/api/bookings?range=90d", "Unknown range"),
    ("/api/bookings/list?from=2026-08-01&to=2026-12-01", "Pick at most 92 days"),
    ("/api/bookings/list?from=2026-12-05&to=2026-12-01", "From must be on or before To"),
    ("/api/bookings?from=2026-12-01", "Use YYYY-MM-DD for from and to"),
])
def test_bad_range_400(env, url, detail):
    r = env.client.get(url)
    assert r.status_code == 400 and r.json() == {"detail": detail}


# ---- GET /api/bookings/list ----

def test_list_filters_status_and_pages(env):
    r = env.client.get("/api/bookings/list?range=7d&product=hotels&status=pending&offset=50")
    assert r.status_code == 200
    assert r.json() == {"rows": [{"id": "fb1"}], "total": 61, "offset": 50, "limit": 50, "errors": {}}
    assert env.calls["list"] == [(R7.start, R7.end, ["u1"], "hotels", "pending", 50)]


def test_list_defaults_to_confirmed_newest_page(env):
    env.client.get("/api/bookings/list")
    rng = parse_range("today", None, None, NOW)
    assert env.calls["list"] == [(rng.start, rng.end, ["u1"], "all", "confirmed", 0)]


@pytest.mark.parametrize("query", ["status=done", "product=trains", "offset=-1"])
def test_list_rejects_unknown_filters(env, query):
    assert env.client.get(f"/api/bookings/list?{query}").status_code == 422


def test_list_failure_blanks_the_list(env):
    env.fail.add("list")
    body = env.client.get("/api/bookings/list").json()
    assert body["rows"] is None and body["total"] is None and body["errors"]["list"].startswith("Not readable yet")


# ---- GET /api/bookings/{flights|hotels}/{id} ----

def test_detail_404(env):
    env.booking = None
    r = env.client.get("/api/bookings/flights/nope")
    assert r.status_code == 404
    assert env.client.get("/api/bookings/trains/fb1").status_code == 404


def test_detail_reads_every_part_for_that_booking(env):
    r = env.client.get("/api/bookings/flights/fb1")
    assert r.status_code == 200
    body = r.json()
    assert body["booking"]["legs"] == [{"direction": "OUTBOUND", "from": "DEL"}] and "chat_session_id" not in body["booking"]
    assert body["chat_session_id"] == "c1"
    assert body["payment"] == {"order": {"status": "CAPTURED"}, "attempts": [{"status": "CAPTURED"}], "refunds": [],
                               "wallet": [{"kind": "DEBIT"}], "webhooks": [{"event": "payment.captured"}]}
    assert body["user"]["masked_email"] == "a•••@gmail.com"
    assert body["also_in_chat"] == [{"product": "hotels", "id": "h1", "status": "CONFIRMED"}]
    assert body["errors"] == {}
    for name in ("booking", "payment", "wallet", "webhooks", "user", "also"):
        assert env.calls[name] == [("flights", "fb1")]
    env.client.get("/api/bookings/hotels/h1")
    assert env.calls["booking"][-1] == ("hotels", "h1")


def test_detail_missing_parts_render(env, monkeypatch):
    env.booking = {**BOOKING, "legs": [], "chat_session_id": None}
    monkeypatch.setattr(bookings_api, "read_payment", lambda con, p, i: {"order": None, "attempts": [], "refunds": []})
    monkeypatch.setattr(bookings_api, "read_wallet", lambda con, p, i: [])
    monkeypatch.setattr(bookings_api, "read_webhooks", lambda con, p, i: [])
    monkeypatch.setattr(bookings_api, "read_also_in_chat", lambda con, p, i: [])
    monkeypatch.setattr(bookings_api, "read_user", lambda con, p, i: None)
    r = env.client.get("/api/bookings/flights/fb1")
    assert r.status_code == 200
    body = r.json()
    assert body["payment"]["order"] is None and body["booking"]["legs"] == []
    assert body["chat_session_id"] is None and body["also_in_chat"] == [] and body["user"] is None
    assert body["errors"] == {}


def test_detail_failed_section_blanks_only_itself(env):
    env.fail.update({"payment", "webhooks"})
    body = env.client.get("/api/bookings/flights/fb1").json()
    assert body["payment"] == {"order": None, "attempts": None, "refunds": None, "wallet": [{"kind": "DEBIT"}],
                               "webhooks": None}
    assert set(body["errors"]) == {"payment", "webhooks"}
    assert body["booking"]["id"] == "fb1" and body["user"] is not None


def test_detail_booking_unreadable_is_not_404(env):
    env.fail.add("booking")
    r = env.client.get("/api/bookings/flights/fb1")
    assert r.status_code == 200
    assert r.json()["booking"] is None and r.json()["errors"]["booking"].startswith("Not readable yet")


# ---- masking ----

def test_masked_email():
    assert mask_email("ab@gmail.com") == "a•••@gmail.com"
    assert mask_email("a@Gmail.COM") == "a•••@gmail.com"
    assert mask_email("guest_123@anonymous.bookkr.local") is None
    assert mask_email(None) is None
    assert mask_email("not an address") is None


# ---- the readers, against the recording connection ----

FLIGHT_ROW = {"id": "fb1", "status": "FAILED", "created_at": "2026-12-07T05:00:00Z", "ticketed_at": None,
              "cancelled_at": None, "amount": 5234.567, "wallet": 200.0, "currency": "INR",
              "provider_booking_id_present": True, "pnr_present": False, "ticket_count": 0,
              "confirmation_email_sent": False, "failure_reason": "Card declined, call 9876543210", "fare_name": "SAVER",
              "is_lcc": True, "travellers": 2, "chat_session_id": None}
HOTEL_ROW = {**FLIGHT_ROW, "id": "hb1", "status": "CONFIRMED", "amount": 7000.0, "wallet": 0.0, "failure_reason": None,
             "fare_name": None, "is_lcc": None, "pnr_present": None, "ticket_count": None,
             "confirmation_email_sent": None, "hotel_name": "Sea View", "room_name": "Deluxe",
             "check_in": "2026-12-20", "check_out": "2026-12-23T00:00:00.000Z", "is_hold": False, "refund": None,
             "cancellation_charge": 150.0}
USER_ROW = {"id_short": "abcd1234", "guest": False, "signed_up_at": "2026-11-01T00:00:00Z", "has_password": False,
            "has_google": True, "has_apple": True, "source": "instagram", "email_first": "a", "email_domain": "gmail.com", "flights": 2, "hotels": 0, "chats": 5}


def _answer(sql):
    """A booking row for the booking statements, a user row for the user statement, nothing for the rest."""
    for marker, row in (("AS is_hold", HOTEL_ROW), ("AS ticket_count", FLIGHT_ROW), ("AS email_first", USER_ROW)):
        if marker in sql:
            return list(row), [tuple(row.values())]
    return [], []


DETAIL = {"booking": booking_detail.read_booking, "payment": booking_detail.read_payment,
          "wallet": booking_detail.read_wallet, "webhooks": booking_detail.read_webhooks,
          "user": booking_detail.read_user, "also_in_chat": booking_detail.read_also_in_chat}
READERS = {
    **{f"{name}:{p}": (lambda c, f=f, p=p: f(c, p, "b1")) for name, f in DETAIL.items() for p in ("flights", "hotels")},
    "products": lambda c: bookings.read_products(c, START, END, EX),
    "daily": lambda c: bookings.read_daily(c, START, END, EX),
    "daily_bookings": lambda c: bookings.read_daily_bookings(c, START, END, EX),
    **{f"list:{p}:{s}": (lambda c, p=p, s=s: bookings.read_booking_list(c, START, END, EX, p, s, 0))
       for p in ("all", "flights", "hotels") for s in bookings.STATUSES},
}
# Whole JSON documents never leave the database: only sub-keys (->, #>) are read.
WHOLE_JSON = re.compile(r'"(fareSnapshotJson|bookRequestJson|bookResponseJson|conditionsJson|pricingRules|gstInfoJson|'
                        r'details)"(?!\s*(->|#>))')


def _no_personal_data(sql):
    """The Home guard (nothing personal in any SELECT list), then stricter whole-statement rules for bookings: email
    only as the first character and the domain (EMAIL_PARTS); passwordHash only inside EXISTS; pnr and ticketNumbers
    only tested or counted; traveller lists only counted; JSON read only as sub-keys."""
    sql = sql.replace(booking_detail.EMAIL_PARTS, " ")
    assert not PERSONAL.search(_select_list(sql))
    assert not re.search(r"\b(email|phone)\b|passwordHash|contactEmail|contactPhone|gstin|deliveryInfo",
                         _strip_groups(sql, "EXISTS"))
    assert not re.search(r"\bpnr\b|ticketNumbers", re.sub(r'"pnr" IS NOT NULL|cardinality\("ticketNumbers"\)', " ", sql))
    assert not WHOLE_JSON.search(sql)
    rest = re.sub(r"\bAS\s+\w+", " ", sql.replace(bookings.FLIGHT_TRAVELLERS, " ").replace(bookings.HOTEL_GUESTS, " "))
    assert "bookRequestJson" not in rest and not re.search(r"\btravellers\b", rest)
    assert not re.search(r"\bstay\b(?!->>)", sql)


def test_no_personal_columns_selected():
    assert booking_detail.EMAIL_PARTS == "left(u.email, 1) AS email_first, split_part(u.email, '@', 2) AS email_domain"
    assert "jsonb_array_length" in bookings.FLIGHT_TRAVELLERS and "sum(jsonb_array_length" in bookings.HOTEL_GUESTS
    seen = 0
    for name, call in READERS.items():
        con = FakeCon(_answer)
        call(con)
        assert con.sent, name
        for sql, params in con.sent:
            seen += 1
            assert isinstance(params, dict) and _placeholders(sql) == set(params), name
            assert re.match(r"\s*(SELECT|WITH)\b", sql), name
            _no_personal_data(sql)
    assert seen >= 39  # 17 detail statements (both products) and 22 list, daily and number ones


def test_guard_catches_a_leak():
    with pytest.raises(AssertionError):
        _no_personal_data('SELECT "pnr" FROM "FlightBooking"')
    with pytest.raises(AssertionError):
        _no_personal_data('SELECT "bookRequestJson" FROM "FlightBooking"')
    with pytest.raises(AssertionError):
        _no_personal_data('SELECT (SELECT 1 FROM t) AS x, u.email FROM "User" u')
    with pytest.raises(AssertionError):
        _no_personal_data('SELECT stay FROM "HotelBookingState"')
    _no_personal_data('SELECT "pnr" IS NOT NULL AS p, cardinality("ticketNumbers") AS n, stay->>\'hotelName\' AS h FROM t')


def test_detail_readers_with_zero_rows():
    for p in ("flights", "hotels"):
        assert booking_detail.read_booking(FakeCon(), p, "b1") is None
        assert booking_detail.read_payment(FakeCon(), p, "b1") == {"order": None, "attempts": [], "refunds": []}
        assert booking_detail.read_wallet(FakeCon(), p, "b1") == []
        assert booking_detail.read_webhooks(FakeCon(), p, "b1") == []
        assert booking_detail.read_user(FakeCon(), p, "b1") is None
        assert booking_detail.read_also_in_chat(FakeCon(), p, "b1") == []


def test_flight_booking_without_legs_or_chat():
    out = booking_detail.read_booking(FakeCon(_answer), "flights", "fb1")
    assert out["legs"] == [] and out["hotel"] is None and out["chat_session_id"] is None
    assert out["amount_inr"] == 5234.57 and out["wallet_inr"] == 200.0 and out["card_inr"] == 5034.57
    assert out["failure_reason"] == "Card declined, call [phone]"
    assert out["product"] == "flights" and out["pnr_present"] is False and out["travellers"] == 2


def test_flight_legs_from_trip_info_or_offer_segments():
    names = ["src", "i", "k", "direction", "origin", "destination", "departure_time", "arrival_time", "airline",
             "flight_number"]
    legs = [(1, 1, 0, "outbound", "DEL", "BOM", "2026-12-20T07:10", None, "IndiGo", "6E 21"),
            (1, 2, 0, "RETURN", "BOM", "DEL", "2026-12-23T09:00", "2026-12-23T11:05", "IndiGo", "6E 22"),
            (1, 3, 0, None, None, None, None, None, None, None)]

    def answer(sql):
        if "WITH ORDINALITY" in sql:
            return names, legs
        return _answer(sql)
    out = booking_detail.read_booking(FakeCon(answer), "flights", "fb1")
    assert out["legs"] == [
        {"direction": "OUTBOUND", "from": "DEL", "to": "BOM", "departure_time": "2026-12-20T07:10", "arrival_time": None,
         "airline": "IndiGo", "flight_number": "6E 21"},
        {"direction": "RETURN", "from": "BOM", "to": "DEL", "departure_time": "2026-12-23T09:00",
         "arrival_time": "2026-12-23T11:05", "airline": "IndiGo", "flight_number": "6E 22"}]
    con = FakeCon(answer)
    booking_detail.read_booking(con, "flights", "fb1")
    legs_sql = con.sent[1][0]
    assert "'tripInfo'" in legs_sql and "'{departure,iata}'" in legs_sql and "'{marketingCarrier,flightNumber}'" in legs_sql


def test_hotel_booking_stay():
    out = booking_detail.read_booking(FakeCon(_answer), "hotels", "hb1")
    assert out["legs"] == [] and out["amount_inr"] == 7000.0 and out["card_inr"] == 7000.0
    assert out["hotel"] == {"hotel_name": "Sea View", "room_name": "Deluxe", "check_in": "2026-12-20",
                            "check_out": "2026-12-23T00:00:00.000Z", "nights": 3, "is_hold": False, "refund_inr": None,
                            "cancellation_charge_inr": 150.0}


def test_user_email_is_masked_and_guest_has_no_method():
    out = booking_detail.read_user(FakeCon(_answer), "flights", "fb1")
    assert out == {"id_short": "abcd1234", "guest": False, "signed_up_at": "2026-11-01T00:00:00Z", "method": "google",
                   "source": "instagram", "masked_email": "a•••@gmail.com", "bookings": {"flights": 2, "hotels": 0},
                   "chats": 5}
    guest = {**USER_ROW, "guest": True, "has_google": False, "email_domain": "anonymous.bookkr.local"}
    out = booking_detail.read_user(FakeCon(lambda s: (list(guest), [tuple(guest.values())])), "flights", "fb1")
    assert out["masked_email"] is None and out["method"] is None and out["guest"] is True


def test_payment_parts_are_masked_and_in_rupees():
    def answer(sql):
        if "AS error" in sql:
            return ["at", "method", "status", "amount", "error"], [("2026-12-07T05:00:00Z", "upi", "FAILED", 5234.56, "Failed for ab@gmail.com")]
        if "AS authorized_at" in sql:
            return (["status", "amount", "authorized_at", "captured_at", "voided_at"],
                    [("CAPTURED", 5234.56, "2026-12-07T05:01:00Z", None, None)])
        if 'payments."Refund"' in sql:
            return ["at", "status", "amount"], [("2026-12-08T05:00:00Z", "PROCESSED", 100.5)]
        return [], []
    out = booking_detail.read_payment(FakeCon(answer), "flights", "fb1")
    assert out["order"] == {"status": "CAPTURED", "amount_inr": 5234.56, "authorized_at": "2026-12-07T05:01:00Z",
                            "captured_at": None, "voided_at": None}
    assert out["attempts"] == [{"at": "2026-12-07T05:00:00Z", "method": "upi", "status": "FAILED", "amount_inr": 5234.56,
                                "error": "Failed for [email]"}]
    assert out["refunds"] == [{"at": "2026-12-08T05:00:00Z", "status": "PROCESSED", "amount_inr": 100.5}]


def test_payment_finds_the_order_by_id_or_reference():
    con = FakeCon()
    booking_detail.read_payment(con, "hotels", "hb1")
    sql = con.sent[0][0]
    assert '"HotelBookingState"' in sql and "'HOTEL'" in sql and '"paymentOrderId"' in sql and '"referenceId"' in sql
    con = FakeCon()
    booking_detail.read_webhooks(con, "flights", "fb1")
    assert "ops.payment_webhooks(" in con.sent[0][0] and "razorpay_payment_id" in con.sent[0][0]


def test_list_rows_are_shaped_and_masked():
    names = ["total", "product", "id", "created", "created_at", "origin", "destination", "hotel_name", "airline", "legs",
             "travellers", "amount", "wallet", "status", "failure_reason", "user_short", "guest", "chat_session_id"]
    rows = [(61, "flights", "fb1", None, "2026-12-07T05:00:00Z", "DEL", "GOI", None, "IndiGo", 2, 1, 5234.567, 0.0,
             "FAILED", "x" * 300 + " 9876543210", "abcd1234", False, "c1"),
            (61, "hotels", "hb1", None, "2026-12-07T04:00:00Z", None, None, "Sea View", None, None, 2, None, 50.0,
             "CONFIRMED", None, "guest_ab", True, None)]
    out = bookings.read_booking_list(FakeCon(lambda s: (names, rows)), START, END, EX, "all", "all", 0)
    assert out["total"] == 61
    flight, hotel = out["rows"]
    assert flight == {"product": "flights", "id": "fb1", "created_at": "2026-12-07T05:00:00Z", "route": "DEL → GOI",
                      "airline": "IndiGo", "legs": 2, "travellers": 1, "amount_inr": 5234.57, "wallet_inr": 0.0,
                      "status": "FAILED", "failure_reason": "x" * 200 + "…", "guest": False, "user": "abcd1234",
                      "chat_session_id": "c1"}
    assert hotel["route"] == "Sea View" and hotel["amount_inr"] is None and hotel["guest"] is True


def test_list_empty_page_still_has_the_total():
    names = ["total", "product", "id"]
    out = bookings.read_booking_list(FakeCon(lambda s: (names, [(61, None, None)])), START, END, EX, "all", "all", 100)
    assert out == {"rows": [], "total": 61}
    assert bookings.read_booking_list(FakeCon(), START, END, EX, "all", "all", 0) == {"rows": [], "total": 0}


def test_list_sql_follows_product_status_and_page():
    con = FakeCon()
    bookings.read_booking_list(con, START, END, EX, "hotels", "pending", 50)
    sql, params = con.sent[0]
    assert '"HotelBookingState"' in sql and '"FlightBooking"' not in sql
    assert "'ORDER_CREATED'" in sql and "'VOID_PENDING'" in sql and "LIMIT 50 OFFSET $offset" in sql
    assert params["offset"] == 50 and "ORDER BY" in sql and "DESC" in sql
    con = FakeCon()
    bookings.read_booking_list(con, START, END, EX, "all", "abandoned", 0)
    sql = con.sent[0][0]
    assert "'User abandoned payment'" in sql and "FALSE" in sql
    con = FakeCon()
    bookings.read_booking_list(con, START, END, EX, "flights", "pending", 0)
    assert "'PENDING_PAYMENT'" in con.sent[0][0] and '"HotelBookingState"' not in con.sent[0][0]


def test_daily_bookings_rows_and_gbv():
    names = ["day", "flights", "hotels", "flights_gbv", "hotels_gbv"]
    con = FakeCon(lambda s: (names, [("2026-12-07", 3, 1, 15000.555, 7000)]))
    assert bookings.read_daily_bookings(con, START, END, EX) == [
        {"day": "2026-12-07", "flights": 3, "hotels": 1, "flights_gbv": 15000.56, "hotels_gbv": 7000.0}]
    sql = con.sent[0][0]
    assert "generate_series" in sql and "currency = 'INR'" in sql and "amount / 100.0" in sql
