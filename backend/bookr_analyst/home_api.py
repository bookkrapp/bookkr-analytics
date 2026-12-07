"""GET /api/home: the live Home numbers, read from Bookkr's production database in one read-only transaction."""
from __future__ import annotations

import time
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query

from . import live
from .ranges import Range, RangeError, compare_numbers, parse_range
from .readers.bookings import read_daily, read_products
from .readers.payments import read_paid_not_booked, read_stuck
from .readers.support import read_raised, read_support_now
from .readers.users import (ACTIVE_WINDOW, CLOCK_AHEAD, read_active_people, read_signup_methods, read_signups,
                            read_user_counts)

router = APIRouter(prefix="/api")


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _read_window(con, errors, start, end, ids):
    """The range sections for one window. `errors` collects failures."""
    def sec(name, read):
        return live.section(con, name, lambda: read(con, start, end, ids), errors)
    return {"bookings": sec("bookings", read_products), "signups": sec("signups", read_signups),
            "signup_methods": sec("signup_methods", read_signup_methods), "support": sec("support", read_raised)}


def _compare(cur, prev):
    return None if cur is None else compare_numbers(cur, prev)


def _compute(r: Range, now: datetime) -> dict:
    errors: dict[str, str] = {}
    with live.transaction() as con:
        ids = live.excluded(con, errors)["ids"]
        cur = _read_window(con, errors, r.start, r.end, ids)
        prev_errors: dict[str, str] = {}
        prev = _read_window(con, prev_errors, r.prev_start, r.prev_end, ids)
        for name, message in prev_errors.items():  # a previous-window failure still explains the missing change
            errors.setdefault(name, message)
        daily = None
        if r.preset not in ("today", "yesterday"):
            daily = live.section(con, "daily", lambda: read_daily(con, r.start, r.end, ids), errors)
        support_now = live.section(con, "support_now", lambda: read_support_now(con, now, ids), errors)
        pnb = live.section(con, "paid_not_booked", lambda: read_paid_not_booked(con, now, ids), errors)
        stuck = live.section(con, "stuck", lambda: read_stuck(con, now, ids), errors)
        active = live.section(con, "active_now", lambda: read_active_people(
            con, now - ACTIVE_WINDOW, now + CLOCK_AHEAD, ids), errors)
        users = live.section(con, "users", lambda: read_user_counts(con, now, ids), errors)

    signups = None
    if cur["signups"] is not None:
        both = cur["signup_methods"] is not None and prev["signup_methods"] is not None
        if both and prev["signups"] is not None:
            signups = compare_numbers({**cur["signups"], **cur["signup_methods"]},
                                      {**prev["signups"], **prev["signup_methods"]})
        else:
            signups = compare_numbers({"accounts": cur["signups"]["accounts"]},
                                      {"accounts": prev["signups"]["accounts"]} if prev["signups"] else None)
    needs_action = None
    if pnb is not None or stuck is not None:
        needs_action = {"paid_not_booked": pnb, "paid_not_booked_inr": round(sum(p["inr"] for p in pnb or []), 2),
                        "stuck": stuck}
    return {
        "range": {"preset": r.preset, "label": r.label, "previous_label": r.previous_label,
                  "from": r.key.split(":")[1] if r.preset == "custom" else None,
                  "to": r.key.split(":")[2] if r.preset == "custom" else None},
        "read_at": now.isoformat(timespec="seconds") + "Z",
        "excluded_accounts": len(ids),
        "bookings": _compare(cur["bookings"], prev["bookings"]),
        "signups": signups,
        "support": _compare(cur["support"], prev["support"]),
        "support_now": support_now,
        "needs_action": needs_action,
        "live": None if active is None and users is None else {"active_now": active, "users": users},
        "daily": daily,
        "errors": errors,
    }


@router.get("/home")
def home(range: str | None = None, frm: str | None = Query(None, alias="from"), to: str | None = None):
    now = utcnow()
    try:
        r = parse_range(range, frm, to, now)
    except RangeError as e:
        raise HTTPException(400, str(e)) from None

    def compute():
        t0 = time.monotonic()
        out = _compute(r, now)
        print(f"home {r.key} {round((time.monotonic() - t0) * 1000)} ms", flush=True)
        return out

    try:
        return live.cached(f"home:{r.key}", live.NUMBERS_TTL_S, compute)
    except live.LiveUnavailable as e:
        raise HTTPException(503, str(e)) from None
