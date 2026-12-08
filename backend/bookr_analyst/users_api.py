"""Users, read live from Bookkr's production database (spec §5.5 to §5.7).

    GET /api/users/signups     sign-ups by method and source, visitors, referrers, landing pages, campaigns, latest 10
    GET /api/users/activity    active people, DAU/WAU, returning, stayed, daily chart; ?part=retention|behaviour
    GET /api/users/wallet      wallet credit, launch vouchers, wallet spend, credits and debits by kind, referrals

Team and test accounts are left out (live.excluded_ids). The `latest` list carries a masked email only. Retention and
behaviour are heavier, so they are read only when asked for (`?part=`) and cached for 5 minutes.
"""
from __future__ import annotations

import time
from typing import Callable, Literal

from fastapi import APIRouter, HTTPException, Query

from . import live, live_page
from .readers.users import read_active_people, read_user_counts
from .ranges import compare_numbers
from .readers.users_page import (read_behaviour, read_daily_active, read_entries_by_kind, read_landing,
                                 read_last_30_min, read_latest_signups, read_outstanding, read_referrals,
                                 read_referrers, read_retention, read_retention_days, read_returning,
                                 read_signup_breakdown, read_signup_numbers, read_stayed, read_vouchers,
                                 read_voucher_holders, read_visitors, read_wallet_spent)

router = APIRouter(prefix="/api/users")

PART_TTL_S = 300
Part = Literal["retention", "behaviour"]


def _base(r, now, ids) -> dict:
    return {"range": live_page.range_info(r), "read_at": live_page.iso(now), "excluded_accounts": len(ids)}


@router.get("/signups")
def signups(range: str | None = None, frm: str | None = Query(None, alias="from"), to: str | None = None):
    now = live_page.utcnow()
    r = live_page.range_or_400(range, frm, to, now)

    def compute():
        errors: dict[str, str] = {}
        ids = live.excluded_ids(errors)
        window = lambda f: (lambda con: f(con, r.start, r.end, ids))  # noqa: E731
        # three connections at the same time (the pool's size), the reads on each in turn
        out, read_errors = live_page.read_parallel(
            {"numbers": window(read_signup_numbers), "last_30_min": lambda con: read_last_30_min(con, now, ids),
             "latest": lambda con: read_latest_signups(con, now, ids)},
            {"numbers_prev": lambda con: read_signup_numbers(con, r.prev_start, r.prev_end, ids),
             "visitors": window(read_visitors), "referrers": window(read_referrers)},
            {"breakdown": window(read_signup_breakdown), "landing": window(read_landing)})
        errors.update(read_errors)
        if "numbers_prev" in errors:  # the numbers keep their values, without a change
            errors.setdefault("numbers", errors.pop("numbers_prev"))
        numbers = out["numbers"] and compare_numbers(out["numbers"], out["numbers_prev"])
        breakdown = out["breakdown"] or {}
        if "breakdown" in errors:  # one statement feeds all three, so all three share its error
            why = errors.pop("breakdown")
            errors.update({k: why for k in ("daily", "by_signup_source", "campaigns")})
        return {**_base(r, now, ids), "numbers": numbers, "last_30_min": out["last_30_min"],
                "daily": breakdown.get("daily"), "by_signup_source": breakdown.get("by_signup_source"),
                "visitors": out["visitors"], "referrers": out["referrers"], "landing": out["landing"],
                "campaigns": breakdown.get("campaigns"), "latest": out["latest"], "errors": errors}

    return live_page.respond(f"users signups {r.key}", f"users:signups:{r.key}", compute)


FAILED_PART_TTL_S = live.NUMBERS_TTL_S


def _part(label: str, key: str, compute: Callable[[], dict]) -> dict:
    """`compute()` cached for 5 minutes (the heavy parts), its time logged. An answer with an error in it is kept for
    20 s only, so a part that failed once isn't stuck for 5 minutes. 503 when Bookkr's database can't be used."""
    hit = live._cache_get(key)
    if hit is not None:
        return hit
    try:
        t0 = time.monotonic()
        out = compute()
    except live.LiveUnavailable as e:
        raise HTTPException(503, str(e)) from None
    print(f"{label} {round((time.monotonic() - t0) * 1000)} ms", flush=True)
    live._cache_put(key, FAILED_PART_TTL_S if out["errors"] else PART_TTL_S, out)
    return out


@router.get("/activity")
def activity(range: str | None = None, frm: str | None = Query(None, alias="from"), to: str | None = None,
             part: Part | None = None):
    now = live_page.utcnow()
    r = live_page.range_or_400(range, frm, to, now)

    if part == "retention":  # the last 8 weeks, whatever the range
        def compute_retention():
            errors: dict[str, str] = {}
            ids = live.excluded_ids(errors)
            out, read_errors = live_page.read_parallel(  # the cohorts and the day counts don't need each other
                {"retention": lambda con: read_retention(con, now, ids)},
                {"retention_days": lambda con: read_retention_days(con, now, ids)})
            errors.update(read_errors)
            days = out["retention_days"] or {"median_gap_days": None, "days_active_histogram": None}
            retention = out["retention"] and {**out["retention"], **days}
            return {"part": part, "read_at": live_page.iso(now), "retention": retention, "errors": errors}
        return _part("users retention", "users:activity:retention", compute_retention)

    if part == "behaviour":
        def compute_behaviour():
            errors: dict[str, str] = {}
            ids = live.excluded_ids(errors)
            out, read_errors = live_page.read({"behaviour": lambda con: read_behaviour(con, r.start, r.end, ids)})
            errors.update(read_errors)
            return {"part": part, "range": live_page.range_info(r), "read_at": live_page.iso(now),
                    "behaviour": out["behaviour"], "errors": errors}
        return _part(f"users behaviour {r.key}", f"users:activity:behaviour:{r.key}", compute_behaviour)

    def compute():
        errors: dict[str, str] = {}
        ids = live.excluded_ids(errors)
        # the slow daily chart first: compared() puts it on the previous window's (lighter) connection
        current = {"daily": lambda con: read_daily_active(con, r.start, r.end, ids),
                   "now": lambda con: read_user_counts(con, now, ids)}
        if r.preset in ("today", "yesterday"):  # one day needs no chart
            del current["daily"]
        out, read_errors = live_page.compared(
            r, ids, {"active": read_active_people, "returning": read_returning, "stayed": read_stayed}, current)
        errors.update(read_errors)
        return {**_base(r, now, ids), "active": out["active"], "now": out["now"],
                "returning": out["returning"], "stayed": out["stayed"], "daily": out.get("daily"), "errors": errors}

    return live_page.respond(f"users activity {r.key}", f"users:activity:{r.key}", compute)


@router.get("/wallet")
def wallet(range: str | None = None, frm: str | None = Query(None, alias="from"), to: str | None = None):
    now = live_page.utcnow()
    r = live_page.range_or_400(range, frm, to, now)

    def compute():
        errors: dict[str, str] = {}
        ids = live.excluded_ids(errors)
        current = {"outstanding": lambda con: read_outstanding(con, now, ids),
                   "voucher_holders_spent": lambda con: read_voucher_holders(con, now, ids),
                   "entries_by_kind": lambda con: read_entries_by_kind(con, r.start, r.end, ids)}
        out, read_errors = live_page.compared(
            r, ids, {"vouchers": read_vouchers, "spent": read_wallet_spent, "referrals": read_referrals}, current)
        errors.update(read_errors)
        spent = out["spent"]
        return {**_base(r, now, ids), "outstanding": out["outstanding"], "vouchers": out["vouchers"],
                "voucher_holders_spent": out["voucher_holders_spent"], "spent_inr": spent and spent["inr"],
                "entries_by_kind": out["entries_by_kind"], "referrals": out["referrals"], "errors": errors}

    return live_page.respond(f"users wallet {r.key}", f"users:wallet:{r.key}", compute)
