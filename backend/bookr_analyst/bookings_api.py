"""Bookings › Bookings, read live from Bookkr's production database (spec §5.2).

    GET /api/bookings                      numbers per product (compared with the previous window) and per day
    GET /api/bookings/list                 one page of bookings, filtered by product and status
    GET /api/bookings/payments             Razorpay attempts, success rate, reasons, refunds (spec §5.3)
    GET /api/bookings/payments/list        one page of attempts, filtered by method and status
    GET /api/bookings/demand               searches against bookings, top routes, airlines, cities (spec §5.4)
    GET /api/bookings/flights/{id}         one booking: summary, legs or stay, payment, wallet, webhooks, user, chat
    GET /api/bookings/hotels/{id}

Team and test accounts are left out of the numbers and the list (live.excluded_ids); a booking opened by id is shown
whoever made it. The detail has a route per product so that later /api/bookings/<name>/<sub> routes can't be taken
for a booking.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Literal

from fastapi import APIRouter, HTTPException, Query

from . import live, live_page
from .readers import rupees
from .readers.booking_detail import read_also_in_chat, read_booking, read_payment, read_user, read_wallet, read_webhooks
from .readers.demand import (read_airlines_booked, read_cities_searched, read_demand_numbers, read_hotels_booked,
                             read_routes_booked, read_routes_searched)
from .readers.payments_range import (read_daily_payments, read_payment_list, read_payment_numbers,
                                     read_payment_reasons, read_refunds)
from .readers.bookings import LIST_LIMIT, read_booking_list, read_daily_bookings, read_products

router = APIRouter(prefix="/api")

ListProduct = Literal["all", "flights", "hotels"]
PaymentMethod = Literal["upi", "card", "netbanking", "other"]
PaymentStatus = Literal["succeeded", "failed", "pending"]
ListStatus = Literal["confirmed", "pending", "failed", "cancelled", "abandoned", "all"]


def _numbers(con, start, end, ids) -> dict:
    """read_products, plus each product's card/UPI part (GBV − wallet) and average booking value (INR bookings)."""
    out = {}
    for name, p in read_products(con, start, end, ids).items():
        avg = rupees(p["gbv"] / p["inr_confirmed"]) if p["inr_confirmed"] else None
        out[name] = {**p, "card": rupees(p["gbv"] - p["wallet"]), "avg": avg}
    return out


@router.get("/bookings")
def bookings(range: str | None = None, frm: str | None = Query(None, alias="from"), to: str | None = None):
    now = live_page.utcnow()
    r = live_page.range_or_400(range, frm, to, now)

    def compute():
        errors: dict[str, str] = {}
        ids = live.excluded_ids(errors)
        with ThreadPoolExecutor(max_workers=2) as pool:
            numbers_job = pool.submit(live_page.compared, r, ids, {"numbers": _numbers})
            daily_job = None
            if r.preset not in ("today", "yesterday"):  # one day needs no chart
                daily_job = pool.submit(live_page.read,
                                        {"daily": lambda con: read_daily_bookings(con, r.start, r.end, ids)})
            numbers, numbers_errors = numbers_job.result()
            daily, daily_errors = daily_job.result() if daily_job else ({"daily": None}, {})
        errors.update(numbers_errors)
        errors.update(daily_errors)
        return {"range": live_page.range_info(r), "read_at": live_page.iso(now), "excluded_accounts": len(ids),
                "numbers": numbers["numbers"], "daily": daily["daily"], "errors": errors}

    return live_page.respond(f"bookings {r.key}", f"bookings:{r.key}", compute)


@router.get("/bookings/list")
def booking_list(range: str | None = None, frm: str | None = Query(None, alias="from"), to: str | None = None,
                 product: ListProduct = "all", status: ListStatus = "confirmed", offset: int = Query(0, ge=0)):
    now = live_page.utcnow()
    r = live_page.range_or_400(range, frm, to, now)

    def compute():
        errors: dict[str, str] = {}
        ids = live.excluded_ids(errors)
        out, read_errors = live_page.read(
            {"list": lambda con: read_booking_list(con, r.start, r.end, ids, product, status, offset)})
        errors.update(read_errors)
        page = out["list"]
        return {"rows": page and page["rows"], "total": page and page["total"], "offset": offset, "limit": LIST_LIMIT,
                "errors": errors}

    key = f"{r.key}:{product}:{status}:{offset}"
    return live_page.respond(f"bookings list {key}", f"bookings:list:{key}", compute)


@router.get("/bookings/payments")
def payments(range: str | None = None, frm: str | None = Query(None, alias="from"), to: str | None = None):
    now = live_page.utcnow()
    r = live_page.range_or_400(range, frm, to, now)

    def compute():
        errors: dict[str, str] = {}
        ids = live.excluded_ids(errors)
        parts = {"reasons": lambda con: read_payment_reasons(con, r.start, r.end, ids),
                 "refunds": lambda con: read_refunds(con, r.start, r.end, ids)}
        if r.preset not in ("today", "yesterday"):  # one day needs no chart
            parts["daily"] = lambda con: read_daily_payments(con, r.start, r.end, ids)
        with ThreadPoolExecutor(max_workers=2) as pool:
            numbers_job = pool.submit(live_page.compared, r, ids, {"numbers": read_payment_numbers})
            rest_job = pool.submit(live_page.read, parts)
            numbers, numbers_errors = numbers_job.result()
            rest, rest_errors = rest_job.result()
        errors.update(numbers_errors)
        errors.update(rest_errors)
        return {"range": live_page.range_info(r), "read_at": live_page.iso(now), "excluded_accounts": len(ids),
                "numbers": numbers["numbers"], "reasons": rest["reasons"], "refunds": rest["refunds"],
                "daily": rest.get("daily"), "errors": errors}

    return live_page.respond(f"payments {r.key}", f"bookings:payments:{r.key}", compute)


@router.get("/bookings/payments/list")
def payment_list(range: str | None = None, frm: str | None = Query(None, alias="from"), to: str | None = None,
                 method: PaymentMethod | None = None, status: PaymentStatus | None = None,
                 offset: int = Query(0, ge=0)):
    now = live_page.utcnow()
    r = live_page.range_or_400(range, frm, to, now)

    def compute():
        errors: dict[str, str] = {}
        ids = live.excluded_ids(errors)
        out, read_errors = live_page.read(
            {"list": lambda con: read_payment_list(con, r.start, r.end, ids, method, status, offset)})
        errors.update(read_errors)
        page = out["list"]
        return {"rows": page and page["rows"], "total": page and page["total"], "offset": offset,
                "limit": LIST_LIMIT, "errors": errors}

    key = f"{r.key}:{method}:{status}:{offset}"
    return live_page.respond(f"payments list {key}", f"bookings:payments:list:{key}", compute)


@router.get("/bookings/demand")
def demand(range: str | None = None, frm: str | None = Query(None, alias="from"), to: str | None = None):
    now = live_page.utcnow()
    r = live_page.range_or_400(range, frm, to, now)

    def compute():
        errors: dict[str, str] = {}
        ids = live.excluded_ids(errors)
        top = {name: (lambda con, f=f: f(con, r.start, r.end, ids)) for name, f in {
            "routes_searched": read_routes_searched, "routes_booked": read_routes_booked,
            "airlines_booked": read_airlines_booked, "cities_searched": read_cities_searched,
            "hotels_booked": read_hotels_booked}.items()}
        with ThreadPoolExecutor(max_workers=2) as pool:
            numbers_job = pool.submit(live_page.compared, r, ids, {"numbers": read_demand_numbers})
            top_job = pool.submit(live_page.read, top)
            numbers, numbers_errors = numbers_job.result()
            lists, list_errors = top_job.result()
        errors.update(numbers_errors)
        errors.update(list_errors)
        return {"range": live_page.range_info(r), "read_at": live_page.iso(now), "excluded_accounts": len(ids),
                "numbers": numbers["numbers"],
                "routes": {"searched": lists["routes_searched"], "booked": lists["routes_booked"]},
                "airlines_booked": lists["airlines_booked"],
                "cities": {"searched": lists["cities_searched"], "booked": lists["hotels_booked"]},
                "errors": errors}

    return live_page.respond(f"demand {r.key}", f"bookings:demand:{r.key}", compute)


def _detail(product: str, booking_id: str) -> dict:
    def bind(read):
        return lambda con: read(con, product, booking_id)

    def compute():
        # Every part is found through the booking row, so three transactions read them at the same time.
        out, errors = live_page.read_parallel(
            {"booking": bind(read_booking), "also_in_chat": bind(read_also_in_chat)},
            {"payment": bind(read_payment), "webhooks": bind(read_webhooks)},
            {"wallet": bind(read_wallet), "user": bind(read_user)})
        booking = out["booking"]
        if booking is None and "booking" not in errors:
            raise HTTPException(404, "No such booking")
        chat_session_id = booking.pop("chat_session_id") if booking else None
        payment = out["payment"] or {}
        return {
            "booking": booking,
            "payment": {"order": payment.get("order"), "attempts": payment.get("attempts"),
                        "refunds": payment.get("refunds"), "wallet": out["wallet"], "webhooks": out["webhooks"]},
            "user": out["user"],
            "chat_session_id": chat_session_id,
            "also_in_chat": out["also_in_chat"],
            "errors": errors,
        }

    return live_page.respond(f"bookings detail {product}", f"bookings:{product}:{booking_id}", compute)


@router.get("/bookings/flights/{booking_id}")
def flight_detail(booking_id: str):
    return _detail("flights", booking_id)


@router.get("/bookings/hotels/{booking_id}")
def hotel_detail(booking_id: str):
    return _detail("hotels", booking_id)
