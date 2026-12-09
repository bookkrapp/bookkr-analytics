"""Bookings and money per product for a window (ports ops-dashboard/src/queries/bookings.js). A booking belongs to
the window it was started in (`createdAt`). GBV is the full price of confirmed bookings, the wallet's share
included; money totals are INR only. Flights and hotels are never added together."""
from .. import db, live
from ..masking import mask_text
from ..ranges import ist_day
from . import rupees, rupees_or_none, utc_iso

PRODUCTS = {
    "flights": {
        "table": '"FlightBooking"',
        "price": '"amountPayable"',
        "confirmed": "status::text IN ('BOOKED', 'TICKETED')",
        "cancelled": "status::text = 'CANCELLED'",
        # A checkout the traveller walked away from is stored as FAILED with this reason
        # (BookingPaymentService's ABANDONED_REASON); nothing failed.
        "failed": "status::text = 'FAILED' AND \"failureReason\" IS DISTINCT FROM 'User abandoned payment'",
        "abandoned": "status::text = 'FAILED' AND \"failureReason\" = 'User abandoned payment'",
    },
    "hotels": {
        "table": '"HotelBookingState"',
        "price": "amount / 100.0",
        "confirmed": "status::text = 'CONFIRMED'",
        # CANCELLED is a booking the traveller cancelled or an unpaid hold TripJack let go.
        "cancelled": "status::text = 'CANCELLED'",
        # An abandoned hotel checkout never leaves INITIATED, so FAILED is a real failure.
        "failed": "status::text IN ('FAILED', 'ABORTED')",
        "abandoned": "FALSE",  # none: hotels have no abandoned state
    },
}

_ZERO = {"confirmed": 0, "with_wallet": 0, "not_inr": 0, "inr_confirmed": 0, "gbv": 0, "wallet": 0,
         "cancelled": 0, "failed": 0, "abandoned": 0}


def _read_product(con, name: str, start, end, excluded) -> dict:
    product = PRODUCTS[name]
    confirmed, price = product["confirmed"], product["price"]
    inr = f"({confirmed}) AND currency = 'INR'"
    volume = "".join(f"coalesce(sum({expr}) FILTER (WHERE {confirmed}), 0)::int AS {key},\n            "
                     for key, expr in VOLUME[name].items())
    r = db.one(
        con,
        f"""SELECT count(*) FILTER (WHERE {confirmed})::int AS confirmed,
            count(*) FILTER (WHERE ({confirmed}) AND "walletAmount" > 0)::int AS with_wallet,
            count(*) FILTER (WHERE ({confirmed}) AND currency <> 'INR')::int AS not_inr,
            count(*) FILTER (WHERE {inr})::int AS inr_confirmed,
            coalesce(sum({price}) FILTER (WHERE {inr}), 0) AS gbv,
            coalesce(sum("walletAmount") FILTER (WHERE {inr}), 0) / 100.0 AS wallet,
            count(*) FILTER (WHERE {product['cancelled']})::int AS cancelled,
            count(*) FILTER (WHERE {product['failed']})::int AS failed,
            {volume}count(*) FILTER (WHERE {product['abandoned']})::int AS abandoned
       FROM {product['table']}
      WHERE {live.in_window()} AND {live.not_excluded('"userId"')}""",
        {"start": start, "end": end, "excluded": excluded},
    ) or {**_ZERO, **dict.fromkeys(VOLUME[name], 0)}
    return {**r, "gbv": rupees(r["gbv"]), "wallet": rupees(r["wallet"])}


def read_products(con, start, end, excluded) -> dict:
    """`{"flights": P, "hotels": P}`, P = {confirmed, with_wallet, not_inr, inr_confirmed, gbv, wallet, cancelled,
    failed, abandoned} plus the product's VOLUME (flights_booked and tickets_booked, or room_nights). `abandoned` is a
    flight checkout left at payment (0 for hotels)."""
    return {name: _read_product(con, name, start, end, excluded) for name in ("flights", "hotels")}


# Every IST day from $start to $end (the last instant of the window decides the last day).
_DAYS = """days AS (
       SELECT d::date AS day
         FROM generate_series(($start::timestamp + interval '5 hours 30 minutes')::date,
                              (($end::timestamp - interval '1 microsecond') + interval '5 hours 30 minutes')::date,
                              interval '1 day') d
     )"""


def with_card(p: dict) -> dict:
    """A product's numbers (or flights and hotels together) plus the card/UPI part: GBV less the wallet."""
    return {**p, "card": rupees(p["gbv"] - p["wallet"])}


# New accounts per IST day in the window, `(day, n)` (guests and deleted accounts left out, as read_signups).
SIGNUPS_PER_DAY = f"""SELECT {ist_day('created_at')} AS day, count(*)::int AS n
         FROM ops.accounts_created($start::timestamp, $end::timestamp)
        WHERE {live.not_excluded('user_id')}
        GROUP BY 1"""


def _per_day(name: str) -> str:
    """A product's confirmed bookings per IST day in the window, `(day, n, gbv)`: GBV in INR only, the wallet's share
    included."""
    p = PRODUCTS[name]
    return f"""SELECT {ist_day('"createdAt"')} AS day, count(*)::int AS n,
              coalesce(sum({p['price']}) FILTER (WHERE currency = 'INR'), 0) AS gbv
         FROM {p['table']}
        WHERE {p['confirmed']} AND {live.in_window()} AND {live.not_excluded('"userId"')}
        GROUP BY 1"""


def read_daily(con, start, end, excluded) -> list[dict]:
    """One row per IST day from `start` to `end`, zeros included: confirmed flights, confirmed hotels, new accounts
    and the day's GBV (flights and hotels together, as read_daily_bookings). `[{day, flights, hotels, signups, gbv}]`."""
    rows = db.rows(
        con,
        f"""WITH {_DAYS},
     f AS ({_per_day('flights')}),
     h AS ({_per_day('hotels')}),
     s AS ({SIGNUPS_PER_DAY})
     SELECT to_char(days.day, 'YYYY-MM-DD') AS day,
            coalesce(f.n, 0) AS flights, coalesce(h.n, 0) AS hotels, coalesce(s.n, 0) AS signups,
            coalesce(f.gbv, 0) + coalesce(h.gbv, 0) AS gbv
       FROM days
       LEFT JOIN f ON f.day = days.day
       LEFT JOIN h ON h.day = days.day
       LEFT JOIN s ON s.day = days.day
      ORDER BY days.day""",
        {"start": start, "end": end, "excluded": excluded},
    )
    return [{"day": r["day"], "flights": r["flights"], "hotels": r["hotels"], "signups": r["signups"],
             "gbv": rupees(r["gbv"])} for r in rows]


def read_daily_bookings(con, start, end, excluded) -> list[dict]:
    """One row per IST day from `start` to `end`, zeros included: confirmed flights and hotels, and each one's GBV
    (INR only, the wallet's share included). `[{day, flights, hotels, flights_gbv, hotels_gbv}]`."""
    rows = db.rows(
        con,
        f"""WITH {_DAYS},
     f AS ({_per_day('flights')}),
     h AS ({_per_day('hotels')})
     SELECT to_char(days.day, 'YYYY-MM-DD') AS day, coalesce(f.n, 0) AS flights, coalesce(h.n, 0) AS hotels,
            coalesce(f.gbv, 0) AS flights_gbv, coalesce(h.gbv, 0) AS hotels_gbv
       FROM days
       LEFT JOIN f ON f.day = days.day
       LEFT JOIN h ON h.day = days.day
      ORDER BY days.day""",
        {"start": start, "end": end, "excluded": excluded},
    )
    return [{"day": r["day"], "flights": r["flights"], "hotels": r["hotels"], "flights_gbv": rupees(r["flights_gbv"]),
             "hotels_gbv": rupees(r["hotels_gbv"])} for r in rows]


# ---- the booking list ----
# JSON is read only as the sub-keys below. Traveller lists are only counted: nobody's details leave the database.
# A flight's legs are `fareSnapshotJson.tripInfo` (written by the client at booking time, in every row today); early
# snapshots held a whole offer instead, `trips[].segments[]` (Bookkr's bookingItinerary.ts reads them in this order).

FLIGHT_TRAVELLERS = ("""CASE WHEN jsonb_typeof("bookRequestJson"->'travellers') = 'array' """
                     """THEN jsonb_array_length("bookRequestJson"->'travellers') END""")
# A hotel's `travellers` is one entry per room, each with its guests in `travellerInfo`.
HOTEL_GUESTS = ("""(SELECT sum(jsonb_array_length(r->'travellerInfo'))::int """
                """FROM jsonb_array_elements(CASE WHEN jsonb_typeof(travellers) = 'array' THEN travellers END) r """
                """WHERE jsonb_typeof(r->'travellerInfo') = 'array')""")

_SNAPSHOT = '"fareSnapshotJson"'
_TRIP_INFO = f"{_SNAPSHOT}->'tripInfo'"
_HAS_TRIP_INFO = f"jsonb_typeof({_TRIP_INFO}) = 'array'"


def _from_trip_info(trip_info: str, offer: str) -> str:
    return f"CASE WHEN {_HAS_TRIP_INFO} THEN {trip_info} ELSE {offer} END"


FLIGHT_ORIGIN = _from_trip_info(f"{_TRIP_INFO}->0->>'from'", f"{_SNAPSHOT}#>>'{{trips,0,segments,0,departure,iata}}'")
FLIGHT_DESTINATION = _from_trip_info(f"{_TRIP_INFO}-> -1->>'to'",
                                     f"{_SNAPSHOT}->'trips'-> -1->'segments'-> -1->'arrival'->>'iata'")
FLIGHT_AIRLINE = _from_trip_info(f"{_TRIP_INFO}->0->>'airline'",
                                 f"{_SNAPSHOT}#>>'{{trips,0,segments,0,marketingCarrier,name}}'")
FLIGHT_LEGS = (f"CASE WHEN {_HAS_TRIP_INFO} THEN jsonb_array_length({_TRIP_INFO}) "
               f"WHEN jsonb_typeof({_SNAPSHOT}->'trips') = 'array' THEN jsonb_array_length({_SNAPSHOT}->'trips') END")

# What the confirmed bookings add up to. A flight is one direction of travel (a tripInfo entry: one-way 1, return 2;
# a connection counts once, since the snapshot keeps one flight per direction). A ticket is a seat: a traveller on one
# flight. A room night is a night in one room (a hotel's `travellers` has one entry per room). Traveller lists are
# only counted.
HOTEL_ROOMS = "CASE WHEN jsonb_typeof(travellers) = 'array' THEN jsonb_array_length(travellers) END"
_YMD = "'^\\d{4}-\\d{2}-\\d{2}'"
HOTEL_NIGHTS = (f"CASE WHEN stay->>'checkInDate' ~ {_YMD} AND stay->>'checkOutDate' ~ {_YMD} "
                "THEN greatest(left(stay->>'checkOutDate', 10)::date - left(stay->>'checkInDate', 10)::date, 0) END")
VOLUME = {
    "flights": {"flights_booked": FLIGHT_LEGS, "tickets_booked": f"({FLIGHT_LEGS}) * ({FLIGHT_TRAVELLERS})"},
    "hotels": {"room_nights": f"({HOTEL_NIGHTS}) * ({HOTEL_ROOMS})"},
}

LIST_LIMIT = 50
STATUSES = ("confirmed", "pending", "failed", "cancelled", "abandoned", "all")
LIST_PRODUCTS = ("all", "flights", "hotels")
FAILURE_REASON_MAX = 200

# The list's status chips. Confirmed, failed, cancelled and abandoned are the numbers' definitions (PRODUCTS), with
# two additions for hotels so every state has a chip: a hold or a cancellation under way is pending, a refunded
# booking is cancelled. The numbers keep the Ops board's definitions. Pending is started, not settled: the checkout
# is open, the payment is in, or TripJack has not answered yet.
LIST_GROUPS = {
    "flights": {**{g: PRODUCTS["flights"][g] for g in ("confirmed", "failed", "cancelled", "abandoned")},
                "pending": "status::text IN ('PENDING', 'PENDING_BOOK', 'PENDING_PAYMENT')"},
    "hotels": {**{g: PRODUCTS["hotels"][g] for g in ("confirmed", "failed", "abandoned")},
               "cancelled": "status::text IN ('CANCELLED', 'REFUNDED')",
               "pending": "status::text IN ('INITIATED', 'ORDER_CREATED', 'AUTHORIZED', 'BOOK_PENDING', "
                          "'CAPTURE_PENDING', 'VOID_PENDING', 'ON_HOLD', 'CANCELLATION_PENDING')"},
}

_LIST_COLUMNS = {
    "flights": {"origin": FLIGHT_ORIGIN, "destination": FLIGHT_DESTINATION, "hotel_name": "NULL::text",
                "airline": FLIGHT_AIRLINE, "legs": FLIGHT_LEGS, "travellers": FLIGHT_TRAVELLERS},
    "hotels": {"origin": "NULL::text", "destination": "NULL::text", "hotel_name": "stay->>'hotelName'",
               "airline": "NULL::text", "legs": "NULL::int", "travellers": HOTEL_GUESTS},
}


def _list_branch(name: str, status: str, one_user: bool) -> str:
    p, c = PRODUCTS[name], _LIST_COLUMNS[name]
    picked = "TRUE" if status == "all" else LIST_GROUPS[name][status]
    whose = '"userId" = $user' if one_user else f"{live.in_window()} AND " + live.not_excluded('"userId"')
    return f"""SELECT '{name}' AS product, id, "createdAt" AS created, {utc_iso('"createdAt"')} AS created_at,
              {c['origin']} AS origin, {c['destination']} AS destination, {c['hotel_name']} AS hotel_name,
              {c['airline']} AS airline, {c['legs']} AS legs, {c['travellers']} AS travellers,
              CASE WHEN currency = 'INR' THEN {p['price']} END AS amount, "walletAmount" / 100.0 AS wallet,
              status::text AS status, "failureReason" AS failure_reason, left("userId", 8) AS user_short,
              left("userId", 6) = 'guest_' AS guest, "chatSessionId" AS chat_session_id
         FROM {p['table']}
        WHERE {whose} AND ({picked})"""


def _route(origin, destination) -> str | None:
    return " → ".join(x for x in (origin, destination) if x) or None


def read_booking_list(con, start, end, excluded, product: str, status: str, offset: int,
                      user: str | None = None) -> dict:
    """One page (50, newest first) of the window's bookings: `{rows, total}`. `product` is all, flights or hotels;
    `status` a LIST_GROUPS group (confirmed, pending, failed, cancelled, abandoned) or all. `user` keeps one account's
    bookings (exact id), whoever it is: asked for by name, like a booking opened by id, so the excluded accounts don't
    apply, and all of them, whenever they were made (the booking detail's counts are lifetime too), still 50 a page. Amounts are INR only (None otherwise); a failure reason is masked and cut to 200 characters. The total
    comes back even past the last page."""
    if product not in LIST_PRODUCTS or status not in STATUSES:
        raise ValueError(f"unknown product or status: {product!r}, {status!r}")
    names = ("flights", "hotels") if product == "all" else (product,)
    union = "\n        UNION ALL\n        ".join(_list_branch(n, status, user is not None) for n in names)
    params = {"offset": offset, **({"user": user} if user is not None else
                                   {"start": start, "end": end, "excluded": excluded})}
    rows = db.rows(
        con,
        f"""WITH b AS (
        {union}
     ),
     page AS (SELECT * FROM b ORDER BY created DESC, product, id LIMIT {LIST_LIMIT} OFFSET $offset)
     SELECT t.total, page.*
       FROM (SELECT count(*)::int AS total FROM b) t
       LEFT JOIN page ON TRUE
      ORDER BY page.created DESC, page.product, page.id""",
        params,
    )
    return {"rows": [_list_row(r) for r in rows if r["id"] is not None], "total": rows[0]["total"] if rows else 0}


def _list_row(r: dict) -> dict:
    flight = r["product"] == "flights"
    return {
        "product": r["product"], "id": r["id"], "created_at": r["created_at"],
        "route": _route(r["origin"], r["destination"]) if flight else r["hotel_name"],
        "airline": r["airline"], "legs": r["legs"], "travellers": r["travellers"],
        "amount_inr": rupees_or_none(r["amount"]), "wallet_inr": rupees(r["wallet"]),
        "status": r["status"], "failure_reason": mask_text(r["failure_reason"], FAILURE_REASON_MAX),
        "guest": bool(r["guest"]), "user": r["user_short"], "chat_session_id": r["chat_session_id"],
    }
