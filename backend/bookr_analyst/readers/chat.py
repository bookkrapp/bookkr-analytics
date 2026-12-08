"""One chat and the list of chats, read live (spec §5.14 and the Conversations list). The chat is found by its id, and
each part reads through the id alone, so the parts can be read at the same time.

Nothing personal is read: the user's email only appears in an EXISTS (the guest test), never selected. Message text
and cards are masked (masking.py) before they leave; a card of 8 KB or more is not sent at all. Of the whole
`metadata` only `card` is read."""
from __future__ import annotations

from .. import db, live
from ..masking import mask_obj, mask_text
from . import rupees_or_none, utc_iso
from .bookings import PRODUCTS

MESSAGE_LIMIT = 500
TEXT_MAX = 4000
CARD_MAX_BYTES = 8192
# Where a card keeps its main list (card.data.<key>), from a production sample: flight_results `data.data`,
# itinerary_options `data.options`; the hotel keys are the likely names, none was in the sample.
CARD_LISTS = ("data", "options", "hotels", "results")
_CARD_ITEMS = "coalesce(" + ", ".join(
    f"CASE WHEN jsonb_typeof(metadata#>'{{card,data,{k}}}') = 'array' THEN jsonb_array_length(metadata#>'{{card,data,{k}}}') END"
    for k in CARD_LISTS) + ")"
LIST_LIMIT = 50
YES_NO = ("any", "yes", "no")
PRODUCT_FILTERS = ("any", "flights", "hotels")

# Bookkr gives every guest a `guest_` id; an older kind has a placeholder address on this domain (masking.py).
_GUEST = """(left(c."userId", 6) = 'guest_' OR EXISTS (SELECT 1 FROM "User" gu
              WHERE gu.id = c."userId" AND gu.email LIKE '%@anonymous.bookkr.local'))"""
_USER = f"""left(c."userId", 8) AS id_short, {_GUEST} AS guest"""
_MEMBERS = """(SELECT count(DISTINCT m."userId") FROM "ChatSessionMember" m WHERE m."chatSessionId" = c.id)"""


def read_chat(con, chat_id: str) -> dict | None:
    """`{id, created_at, is_group, user: {id_short, guest}, members}`; None when there is no such chat. `members` is
    the number of distinct people who have been in it."""
    c = db.one(con, f"""SELECT c.id, {utc_iso('c."createdAt"')} AS created_at, c."isGroupChat" AS is_group,
            {_USER}, {_MEMBERS}::int AS members
       FROM "ChatSession" c WHERE c.id = $id""", {"id": chat_id})
    if c is None:
        return None
    return {"id": c["id"], "created_at": c["created_at"], "is_group": bool(c["is_group"]),
            "user": {"id_short": c["id_short"], "guest": bool(c["guest"])}, "members": c["members"]}


def read_messages(con, chat_id: str) -> list[dict]:
    """The chat's messages, oldest first, at most 500; deleted ones are left out: `[{at, role, kind, text, card_type,
    card, card_summary}]`. Text is masked and cut to 4000 characters; the card is masked. A card of 8 KB or more is not
    sent: `card` is null and `card_summary` is `{type, items}`, items being the length of its main list (None when it
    has none); `card_summary` is null for every other message."""
    rows = db.rows(con, f"""SELECT {utc_iso('"createdAt"')} AS at, role::text AS role, kind, content,
            metadata->'card'->>'type' AS card_type,
            CASE WHEN octet_length((metadata->'card')::text) < {CARD_MAX_BYTES} THEN metadata->'card' END AS card,
            metadata->'card' IS NOT NULL AS has_card, {_CARD_ITEMS} AS card_items
       FROM "Message"
      WHERE "chatSessionId" = $id AND "deletedAt" IS NULL
      ORDER BY "createdAt", id LIMIT {MESSAGE_LIMIT}""", {"id": chat_id}, json_cols=("card",))
    return [{"at": r["at"], "role": r["role"], "kind": r["kind"], "text": mask_text(r["content"], TEXT_MAX),
             "card_type": r["card_type"], "card": None if r["card"] is None else mask_obj(r["card"]),
             "card_summary": {"type": r["card_type"], "items": r["card_items"]}
             if r["has_card"] and r["card"] is None else None} for r in rows]


def read_searches(con, chat_id: str) -> dict:
    """`{flights: [{at, from, to, date, return_date, adults, results}], hotels: [{at, destination, check_in,
    check_out, results}]}`, oldest first. A flight search's results are its flight options; a hotel search's, its
    result rows."""
    p = {"id": chat_id}
    flights = db.rows(con, f"""SELECT {utc_iso('r."createdAt"')} AS at, r."originCode" AS origin,
            r."destinationCode" AS destination, to_char(r."departureDate", 'YYYY-MM-DD') AS date,
            to_char(r."returnDate", 'YYYY-MM-DD') AS return_date, r.adults,
            (SELECT count(*) FROM "FlightSearchResult" sr JOIN "FlightOption" o ON o."searchResultId" = sr.id
              WHERE sr."searchRequestId" = r.id)::int AS results
       FROM "FlightSearchRequest" r WHERE r."chatSessionId" = $id ORDER BY r."createdAt", r.id""", p)
    hotels = db.rows(con, f"""SELECT {utc_iso('r."createdAt"')} AS at, r."destinationName" AS destination,
            to_char(r."checkInDate", 'YYYY-MM-DD') AS check_in, to_char(r."checkOutDate", 'YYYY-MM-DD') AS check_out,
            (SELECT count(*) FROM "HotelSearchResult" sr WHERE sr."searchRequestId" = r.id)::int AS results
       FROM "HotelSearchRequest" r WHERE r."chatSessionId" = $id ORDER BY r."createdAt", r.id""", p)
    return {"flights": [{"at": r["at"], "from": r["origin"], "to": r["destination"], "date": r["date"],
                         "return_date": r["return_date"], "adults": r["adults"], "results": r["results"]}
                        for r in flights],
            "hotels": [{"at": r["at"], "destination": r["destination"], "check_in": r["check_in"],
                        "check_out": r["check_out"], "results": r["results"]} for r in hotels]}


def read_bookings(con, chat_id: str) -> list[dict]:
    """The flights and hotels booked from this chat, oldest first: `[{product, id, status, amount_inr, created_at}]`.
    The amount is INR only (None otherwise)."""
    branches = [f"""SELECT '{name}' AS product, id, status::text AS status, "createdAt" AS created,
            {utc_iso('"createdAt"')} AS created_at,
            CASE WHEN currency = 'INR' THEN {p['price']} END AS amount
       FROM {p['table']} WHERE "chatSessionId" = $id""" for name, p in PRODUCTS.items()]
    rows = db.rows(con, "\n     UNION ALL\n     ".join(branches) + "\n      ORDER BY created, product, id",
                   {"id": chat_id})
    return [{"product": r["product"], "id": r["id"], "status": r["status"], "amount_inr": rupees_or_none(r["amount"]),
             "created_at": r["created_at"]} for r in rows]


def read_llm(con, chat_id: str) -> list[dict]:
    """The chat's model calls grouped by task: `[{task, calls, failures, avg_ms}]`, busiest first."""
    rows = db.rows(con, """SELECT task, count(*)::int AS calls,
            count(*) FILTER (WHERE success IS NOT TRUE)::int AS failures, round(avg("latencyMs"))::int AS avg_ms
       FROM "LlmCallLog" WHERE "chatSessionId" = $id GROUP BY task ORDER BY calls DESC, task""", {"id": chat_id})
    return [{"task": r["task"], "calls": r["calls"], "failures": r["failures"], "avg_ms": r["avg_ms"]} for r in rows]


def read_chat_list(con, start, end, excluded, booked: str, group: str, offset: int,
                   journey: str = "any", product: str = "any") -> dict:
    """One page (50, newest first) of the chats created in the window: `{rows, total}`, a row `{id, created_at, user:
    {id_short, guest}, messages, searches, booked, product_booked, is_group}`. `booked` and `group` are any, yes or
    no. Booked is a confirmed flight or hotel made from the chat; group is a group chat with two or more people.
    `journey` is any or one of the Funnel's journeys (readers/funnel.py: the chat's facts decide it); `product` is any,
    flights or hotels: the chat has a confirmed flight (hotel) booking. `messages` counts the people's messages,
    `searches` flight and hotel searches. The counts are grouped over the page only. Chats of excluded accounts (by the
    chat's creator) are left out."""
    from . import funnel  # funnel imports this module (list_page), so not at the top
    if booked not in YES_NO or group not in YES_NO:
        raise ValueError(f"unknown filter: {booked!r}, {group!r}")
    if product not in PRODUCT_FILTERS:
        raise ValueError(f"unknown product: {product!r}")
    if journey != "any" and journey not in funnel.JOURNEYS:
        raise ValueError(f"unknown journey: {journey!r}")
    # A filter is tested on every chat of the window; what is only shown is worked out for the page's 50.
    tests = [f"({'' if flag == 'yes' else 'NOT '}{test})" for flag, test in
             ((booked, f"({_FLIGHT_BOOKED} OR {_HOTEL_BOOKED})"), (group, _IS_GROUP)) if flag != "any"]
    if product != "any":
        tests.append(_FLIGHT_BOOKED if product == "flights" else _HOTEL_BOOKED)
    extra = "".join(" AND " + t for t in tests)
    params = {"start": start, "end": end, "excluded": excluded, "offset": offset}
    if journey == "any":
        return list_page(con, f"""filtered AS (
        SELECT c.id, c."userId", c."createdAt" AS created
          FROM "ChatSession" c
         WHERE {live.in_window('c."createdAt"')} AND {live.not_excluded('c."userId"')}{extra}
     )""", params)
    # The Funnel's per-chat facts decide the journey; the other filters test the chat row they join.
    params["journey"] = journey
    ctes = f"""{funnel._facts()},
     filtered AS (SELECT c.id, c."userId", fx.created FROM facts fx JOIN "ChatSession" c ON c.id = fx.id
                   WHERE fx.journey = $journey{extra})"""
    return funnel._once_more_if_slow(con, lambda: list_page(con, ctes, params))


_FLIGHT_BOOKED = f"""EXISTS (SELECT 1 FROM "FlightBooking" f WHERE f."chatSessionId" = c.id AND {PRODUCTS['flights']['confirmed']})"""
_HOTEL_BOOKED = f"""EXISTS (SELECT 1 FROM "HotelBookingState" h WHERE h."chatSessionId" = c.id AND {PRODUCTS['hotels']['confirmed']})"""
_IS_GROUP = f"""(c."isGroupChat" IS TRUE AND {_MEMBERS} >= 2)"""


def list_page(con, ctes: str, params: dict) -> dict:
    """One page (50, newest first) of the chats in the CTE `filtered` (columns `id`, `created`): `{rows, total}`, rows
    as read_chat_list describes them. `ctes` is the text after WITH, ending with `filtered AS (...)`; `params` binds its
    placeholders and `$offset`. The counts are grouped over the page only."""
    rows = db.rows(con, f"""WITH {ctes},
     page AS (
        SELECT c.id, f.created, {utc_iso('c."createdAt"')} AS created_at, {_USER}, {_IS_GROUP} AS is_group,
               {_FLIGHT_BOOKED} AS flight_booked, {_HOTEL_BOOKED} AS hotel_booked
          FROM (SELECT * FROM filtered ORDER BY created DESC, id LIMIT {LIST_LIMIT} OFFSET $offset) f
          JOIN "ChatSession" c ON c.id = f.id
     ),
     msgs AS (SELECT "chatSessionId" AS id, count(*)::int AS n FROM "Message"
               WHERE "chatSessionId" IN (SELECT id FROM page) AND role::text = 'USER' AND "deletedAt" IS NULL
               GROUP BY 1),
     fs AS (SELECT "chatSessionId" AS id, count(*)::int AS n FROM "FlightSearchRequest"
             WHERE "chatSessionId" IN (SELECT id FROM page) GROUP BY 1),
     hs AS (SELECT "chatSessionId" AS id, count(*)::int AS n FROM "HotelSearchRequest"
             WHERE "chatSessionId" IN (SELECT id FROM page) GROUP BY 1)
     SELECT t.total, page.*, coalesce(msgs.n, 0) AS messages, coalesce(fs.n, 0) + coalesce(hs.n, 0) AS searches
       FROM (SELECT count(*)::int AS total FROM filtered) t
       LEFT JOIN page ON TRUE
       LEFT JOIN msgs ON msgs.id = page.id
       LEFT JOIN fs ON fs.id = page.id
       LEFT JOIN hs ON hs.id = page.id
      ORDER BY page.created DESC, page.id""", params)
    return {"rows": [_list_row(r) for r in rows if r["id"] is not None], "total": rows[0]["total"] if rows else 0}


def _list_row(r: dict) -> dict:
    flight, hotel = bool(r["flight_booked"]), bool(r["hotel_booked"])
    return {"id": r["id"], "created_at": r["created_at"], "user": {"id_short": r["id_short"], "guest": bool(r["guest"])},
            "messages": r["messages"], "searches": r["searches"], "booked": flight or hotel,
            "product_booked": "both" if flight and hotel else "flights" if flight else "hotels" if hotel else None,
            "is_group": bool(r["is_group"])}
