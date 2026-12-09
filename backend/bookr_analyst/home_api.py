"""GET /api/home: the live Home numbers, read from Bookkr's production database.

The current window, the previous window and the "now" numbers are read at the same time, each in a read-only
transaction of its own (three of the pool's three connections): every statement pays a round trip to the database,
so reading them one after another took three times as long. The "now" numbers don't depend on the range, so they
are cached on their own and reused when the range changes.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query

from . import live
from .ranges import Range, RangeError, compare_numbers, parse_range
from .readers import rupees
from .readers.bookings import read_daily, read_products
from .readers.funnel import read_headline
from .readers.groups import read_group_pulse
from .readers.payments import read_paid_not_booked, read_stuck
from .readers.payments_range import read_payment_numbers
from .readers.support import read_raised, read_support_now
from .readers.users import (ACTIVE_WINDOW, CLOCK_AHEAD, read_active_people, read_signup_methods, read_signups,
                            read_signups_7d, read_user_counts)

router = APIRouter(prefix="/api")
# Under the shortest live-update interval Home offers (20 s), so every update reads new numbers.
HOME_TTL_S = 15


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _read_window(start, end, ids, with_daily: bool) -> tuple[dict, dict[str, str]]:
    """The range sections for one window, in a transaction of their own, and the failures by section name."""
    errors: dict[str, str] = {}
    with live.transaction() as con:
        def sec(name, read):
            return live.section(con, name, lambda: read(con, start, end, ids), errors)
        out = {"bookings": sec("bookings", read_products), "signups": sec("signups", read_signups),
               "signup_methods": sec("signup_methods", read_signup_methods), "support": sec("support", read_raised),
               "payments": sec("payments", _payment_totals), "groups": sec("groups", read_group_pulse),
               "funnel": sec("funnel", read_headline)}
        out["daily"] = sec("daily", read_daily) if with_daily else None
    return out, errors


def _payment_totals(con, start, end, ids) -> dict:
    """The Payments tab's numbers without the split by method, which Home doesn't show."""
    return {k: v for k, v in read_payment_numbers(con, start, end, ids).items() if k != "by_method"}


def _read_now(now: datetime, ids) -> tuple[dict, dict[str, str]]:
    """The numbers that ignore the range, in a transaction of their own, and the failures by section name."""
    errors: dict[str, str] = {}
    with live.transaction() as con:
        def sec(name, read):
            return live.section(con, name, read, errors)
        out = {"support_now": sec("support_now", lambda: read_support_now(con, now, ids)),
               "pnb": sec("paid_not_booked", lambda: read_paid_not_booked(con, now, ids)),
               "stuck": sec("stuck", lambda: read_stuck(con, now, ids)),
               "active": sec("active_now", lambda: read_active_people(con, now - ACTIVE_WINDOW, now + CLOCK_AHEAD, ids)),
               "users": sec("users", lambda: read_user_counts(con, now, ids)),
               "signups_7d": sec("signups_7d", lambda: read_signups_7d(con, now, ids))}
    return out, errors


def _with_total(b: dict | None) -> dict | None:
    """The products plus `all`, flights and hotels together: confirmed, GBV, how it was paid, cancelled and failed."""
    if b is None:
        return None
    f, h = b["flights"], b["hotels"]
    gbv, wallet = rupees(f["gbv"] + h["gbv"]), rupees(f["wallet"] + h["wallet"])
    return {**b, "all": {"confirmed": f["confirmed"] + h["confirmed"], "gbv": gbv, "card": rupees(gbv - wallet),
                         "wallet": wallet, "cancelled": f["cancelled"] + h["cancelled"],
                         "failed": f["failed"] + h["failed"]}}


def _compare(cur, prev, reached_of=None):
    return None if cur is None else compare_numbers(cur, prev, reached_of)


def _compute(r: Range, now: datetime) -> dict:
    errors: dict[str, str] = {}
    ids = live.excluded_ids(errors)
    with ThreadPoolExecutor(max_workers=3) as pool:
        cur_job = pool.submit(_read_window, r.start, r.end, ids, r.preset not in ("today", "yesterday"))
        prev_job = pool.submit(_read_window, r.prev_start, r.prev_end, ids, False)
        now_job = pool.submit(live.cached, "home:now", HOME_TTL_S, lambda: _read_now(now, ids))
        (cur, cur_errors), (prev, prev_errors), (now_block, now_errors) = (
            cur_job.result(), prev_job.result(), now_job.result())
    errors.update(cur_errors)
    errors.update(now_errors)
    for name, message in prev_errors.items():  # a previous-window failure still explains the missing change
        errors.setdefault(name, message)
    daily = cur["daily"]
    support_now, pnb, stuck = now_block["support_now"], now_block["pnb"], now_block["stuck"]
    active, users = now_block["active"], now_block["users"]

    signups = None
    if cur["signups"] is not None:
        both = cur["signup_methods"] is not None and prev["signup_methods"] is not None
        if both and prev["signups"] is not None:
            signups = compare_numbers({**cur["signups"], **cur["signup_methods"]},
                                      {**prev["signups"], **prev["signup_methods"]}, r.reached_of)
        else:
            signups = compare_numbers({"accounts": cur["signups"]["accounts"]},
                                      {"accounts": prev["signups"]["accounts"]} if prev["signups"] else None,
                                      r.reached_of)
    needs_action = None
    if pnb is not None or stuck is not None:
        needs_action = {"paid_not_booked": pnb, "paid_not_booked_inr": round(sum(p["inr"] for p in pnb or []), 2),
                        "stuck": stuck}
    return {
        "range": {"preset": r.preset, "label": r.label, "previous_label": r.previous_label,
                  "compare": r.compare,
                  "from": r.key.split(":")[1] if r.preset == "custom" else None,
                  "to": r.key.split(":")[2] if r.preset == "custom" else None},
        "read_at": now.isoformat(timespec="seconds") + "Z",
        "excluded_accounts": len(ids),
        "bookings": _compare(_with_total(cur["bookings"]), _with_total(prev["bookings"]), r.reached_of),
        "signups": signups,
        "support": _compare(cur["support"], prev["support"], r.reached_of),
        "payments": _compare(cur["payments"], prev["payments"], r.reached_of),
        "groups": _compare(cur["groups"], prev["groups"], r.reached_of),
        "funnel": _compare(cur["funnel"], prev["funnel"], r.reached_of),
        "signups_7d": now_block["signups_7d"],
        "support_now": support_now,
        "needs_action": needs_action,
        "live": None if active is None and users is None else {"active_now": active, "users": users},
        "daily": daily,
        "errors": errors,
    }


@router.get("/home")
def home(range: str | None = None, frm: str | None = Query(None, alias="from"), to: str | None = None,
         compare: str | None = None):
    now = utcnow()
    try:
        r = parse_range(range, frm, to, now, compare)
    except RangeError as e:
        raise HTTPException(400, str(e)) from None

    def compute():
        t0 = time.monotonic()
        out = _compute(r, now)
        print(f"home {r.key} {round((time.monotonic() - t0) * 1000)} ms", flush=True)
        return out

    try:
        return live.cached(f"home:{r.key}", HOME_TTL_S, compute)
    except live.LiveUnavailable as e:
        raise HTTPException(503, str(e)) from None
