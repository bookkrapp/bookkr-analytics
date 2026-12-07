"""Bookings and money per product for a window (ports ops-dashboard/src/queries/bookings.js). A booking belongs to
the window it was started in (`createdAt`). GBV is the full price of confirmed bookings, the wallet's share
included; money totals are INR only. Flights and hotels are never added together."""
from .. import db, live
from ..ranges import ist_day
from . import rupees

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


def _read_product(con, product: dict, start, end, excluded) -> dict:
    confirmed, price = product["confirmed"], product["price"]
    inr = f"({confirmed}) AND currency = 'INR'"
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
            count(*) FILTER (WHERE {product['abandoned']})::int AS abandoned
       FROM {product['table']}
      WHERE {live.in_window()} AND {live.not_excluded('"userId"')}""",
        {"start": start, "end": end, "excluded": excluded},
    ) or _ZERO
    return {**r, "gbv": rupees(r["gbv"]), "wallet": rupees(r["wallet"])}


def read_products(con, start, end, excluded) -> dict:
    """`{"flights": P, "hotels": P}`, P = {confirmed, with_wallet, not_inr, inr_confirmed, gbv, wallet, cancelled,
    failed, abandoned}. `abandoned` is a flight checkout left at payment (0 for hotels)."""
    return {name: _read_product(con, PRODUCTS[name], start, end, excluded) for name in ("flights", "hotels")}


def read_daily(con, start, end, excluded) -> list[dict]:
    """One row per IST day from `start` to `end`, zeros included: confirmed flights, confirmed hotels, new accounts."""
    rows = db.rows(
        con,
        f"""WITH days AS (
       SELECT d::date AS day
         FROM generate_series(($start::timestamp + interval '5 hours 30 minutes')::date,
                              (($end::timestamp - interval '1 microsecond') + interval '5 hours 30 minutes')::date,
                              interval '1 day') d
     ),
     f AS (
       SELECT {ist_day('"createdAt"')} AS day, count(*)::int AS n
         FROM "FlightBooking"
        WHERE {PRODUCTS['flights']['confirmed']} AND {live.in_window()} AND {live.not_excluded('"userId"')}
        GROUP BY 1
     ),
     h AS (
       SELECT {ist_day('"createdAt"')} AS day, count(*)::int AS n
         FROM "HotelBookingState"
        WHERE {PRODUCTS['hotels']['confirmed']} AND {live.in_window()} AND {live.not_excluded('"userId"')}
        GROUP BY 1
     ),
     s AS (
       SELECT {ist_day('created_at')} AS day, count(*)::int AS n
         FROM ops.accounts_created($start::timestamp, $end::timestamp)
        WHERE {live.not_excluded('user_id')}
        GROUP BY 1
     )
     SELECT to_char(days.day, 'YYYY-MM-DD') AS day,
            coalesce(f.n, 0) AS flights, coalesce(h.n, 0) AS hotels, coalesce(s.n, 0) AS signups
       FROM days
       LEFT JOIN f ON f.day = days.day
       LEFT JOIN h ON h.day = days.day
       LEFT JOIN s ON s.day = days.day
      ORDER BY days.day""",
        {"start": start, "end": end, "excluded": excluded},
    )
    return [{"day": r["day"], "flights": r["flights"], "hotels": r["hotels"], "signups": r["signups"]} for r in rows]
