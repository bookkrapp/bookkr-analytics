"""Users, read live from Bookkr's production database (spec §5.5 to §5.7).

    GET /api/users/signups     sign-ups by method and source, visitors, referrers, landing pages, campaigns, latest 10
    GET /api/users/activity    active people, DAU/WAU, returning, stayed, daily chart; ?part=retention|behaviour
    GET /api/users/wallet      wallet credit, launch vouchers, wallet spend, credits and debits by kind, referrals

Team and test accounts are left out (live.excluded_ids). The `latest` list carries a masked email only. Retention and
behaviour are heavier, so they are read only when asked for (`?part=`) and cached for 5 minutes.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Literal

from fastapi import APIRouter, HTTPException, Query

from . import live, live_page
from .readers.users import read_active_people, read_user_counts
from .readers.users_page import (read_behaviour, read_by_signup_source, read_campaigns, read_daily_active,
                                 read_daily_signups, read_entries_by_kind, read_landing, read_last_30_min,
                                 read_latest_signups, read_outstanding, read_referrals, read_referrers,
                                 read_retention, read_returning, read_signup_numbers, read_stayed, read_vouchers,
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
        lists = {"daily": window(read_daily_signups), "by_signup_source": window(read_by_signup_source),
                 "visitors": window(read_visitors), "referrers": window(read_referrers),
                 "landing": window(read_landing), "campaigns": window(read_campaigns),
                 "latest": lambda con: read_latest_signups(con, now, ids)}
        with ThreadPoolExecutor(max_workers=2) as pool:  # two connections for the numbers, one for the lists
            numbers_job = pool.submit(live_page.compared, r, ids, {"numbers": read_signup_numbers},
                                      {"last_30_min": lambda con: read_last_30_min(con, now, ids)})
            lists_job = pool.submit(live_page.read, lists)
            numbers, numbers_errors = numbers_job.result()
            rest, rest_errors = lists_job.result()
        errors.update(numbers_errors)
        errors.update(rest_errors)
        return {**_base(r, now, ids), "numbers": numbers["numbers"], "last_30_min": numbers["last_30_min"],
                **rest, "errors": errors}

    return live_page.respond(f"users signups {r.key}", f"users:signups:{r.key}", compute)


def _part(label: str, key: str, compute: Callable[[], dict]) -> dict:
    """`compute()` cached for 5 minutes (the heavy parts), its time logged; 503 when Bookkr's database can't be used."""
    def timed():
        t0 = time.monotonic()
        out = compute()
        print(f"{label} {round((time.monotonic() - t0) * 1000)} ms", flush=True)
        return out

    try:
        return live.cached(key, PART_TTL_S, timed)
    except live.LiveUnavailable as e:
        raise HTTPException(503, str(e)) from None


@router.get("/activity")
def activity(range: str | None = None, frm: str | None = Query(None, alias="from"), to: str | None = None,
             part: Part | None = None):
    now = live_page.utcnow()
    r = live_page.range_or_400(range, frm, to, now)

    if part == "retention":  # the last 8 weeks, whatever the range
        def compute_retention():
            errors: dict[str, str] = {}
            ids = live.excluded_ids(errors)
            out, read_errors = live_page.read({"retention": lambda con: read_retention(con, now, ids)})
            errors.update(read_errors)
            return {"part": part, "read_at": live_page.iso(now), "retention": out["retention"], "errors": errors}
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
        current = {"now": lambda con: read_user_counts(con, now, ids),
                   "daily": lambda con: read_daily_active(con, r.start, r.end, ids)}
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
