"""Demand: what travellers searched for against what they booked in a window (ports ops-dashboard readTopSearched
and readTopBooked, widened to 10). Searches belong to the window of their `createdAt`, like bookings. Per 100 =
confirmed bookings / searches x 100, one decimal. Flights and hotels are never added together. Only names, codes and
counts leave: no search request body and no traveller."""
from .. import db, live
from .bookings import FLIGHT_AIRLINE, FLIGHT_DESTINATION, FLIGHT_ORIGIN, PRODUCTS

TOP_LIMIT = 10


def _params(start, end, excluded) -> dict:
    return {"start": start, "end": end, "excluded": excluded}


def _per_100(booked: int, searched: int) -> float | None:
    return round(booked / searched * 100, 1) if searched else None


def read_demand_numbers(con, start, end, excluded) -> dict:
    """`{flight_searches, hotel_searches, flights_per_100, hotels_per_100}`; per 100 is None with no searches."""
    r = db.one(
        con,
        f"""SELECT
       (SELECT count(*)::int FROM "FlightSearchRequest"
         WHERE {live.in_window()} AND {live.not_excluded('"userId"')}) AS flight_searches,
       (SELECT count(*)::int FROM "HotelSearchRequest"
         WHERE {live.in_window()} AND {live.not_excluded('"userId"')}) AS hotel_searches,
       (SELECT count(*)::int FROM "FlightBooking"
         WHERE {PRODUCTS['flights']['confirmed']} AND {live.in_window()}
           AND {live.not_excluded('"userId"')}) AS flights,
       (SELECT count(*)::int FROM "HotelBookingState"
         WHERE {PRODUCTS['hotels']['confirmed']} AND {live.in_window()}
           AND {live.not_excluded('"userId"')}) AS hotels""",
        _params(start, end, excluded),
    ) or {"flight_searches": 0, "hotel_searches": 0, "flights": 0, "hotels": 0}
    return {"flight_searches": r["flight_searches"], "hotel_searches": r["hotel_searches"],
            "flights_per_100": _per_100(r["flights"], r["flight_searches"]),
            "hotels_per_100": _per_100(r["hotels"], r["hotel_searches"])}


def _top(con, label: str, table: str, where: str, start, end, excluded, group: str | None = None) -> list[dict]:
    """The 10 most common `label`s of `table` rows matching `where`: `[{label, n}]`. Rows are grouped by `group`
    (default: the label); the shown label is the group's smallest spelling."""
    rows = db.rows(
        con,
        f"""SELECT min({label}) AS label, count(*)::int AS n
       FROM {table}
      WHERE {where} AND {live.in_window()} AND {live.not_excluded('"userId"')}
      GROUP BY {group or label}
      ORDER BY 2 DESC, 1
      LIMIT {TOP_LIMIT}""",
        _params(start, end, excluded),
    )
    return [{"label": r["label"], "n": r["n"]} for r in rows]


_CITY = 'trim("destinationName")'
_HOTEL = "trim(stay->>'hotelName')"


def read_routes_searched(con, start, end, excluded) -> list[dict]:
    return _top(con, """"originCode" || ' → ' || "destinationCode\"""", '"FlightSearchRequest"',
                '"originCode" IS NOT NULL AND "destinationCode" IS NOT NULL', start, end, excluded)


def read_routes_booked(con, start, end, excluded) -> list[dict]:
    """Confirmed flights' first origin to last destination (a booking with no legs is left out)."""
    return _top(con, f"{FLIGHT_ORIGIN} || ' → ' || {FLIGHT_DESTINATION}", '"FlightBooking"',
                f"{PRODUCTS['flights']['confirmed']} AND ({FLIGHT_ORIGIN}) IS NOT NULL "
                f"AND ({FLIGHT_DESTINATION}) IS NOT NULL", start, end, excluded)


def read_airlines_booked(con, start, end, excluded) -> list[dict]:
    return _top(con, f"coalesce(nullif(trim({FLIGHT_AIRLINE}), ''), 'Unknown')", '"FlightBooking"',
                PRODUCTS["flights"]["confirmed"], start, end, excluded)


def read_cities_searched(con, start, end, excluded) -> list[dict]:
    """HotelSearchRequest.destinationName, trimmed and grouped case-insensitively."""
    return _top(con, _CITY, '"HotelSearchRequest"', f"nullif({_CITY}, '') IS NOT NULL", start, end, excluded,
                group=f"lower({_CITY})")


def read_hotels_booked(con, start, end, excluded) -> list[dict]:
    """Confirmed hotels' name (a stay carries no city)."""
    return _top(con, _HOTEL, '"HotelBookingState"',
                f"{PRODUCTS['hotels']['confirmed']} AND nullif({_HOTEL}, '') IS NOT NULL", start, end, excluded,
                group=f"lower({_HOTEL})")
