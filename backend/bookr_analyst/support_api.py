"""Support, read live from Bookkr's production database (spec §5.10).

    GET /api/support    raised and closed (compared), the open-now block, median hours to close, per day, tickets

No ticket subject or message text leaves the database; a ticket's text stays in Bookkr admin."""
from __future__ import annotations

from fastapi import APIRouter, Query

from . import live, live_page
from .readers.support import (TICKET_LIMIT, read_daily_support, read_median_hours_to_close, read_support_now,
                              read_support_numbers, read_ticket_list)

router = APIRouter(prefix="/api")


@router.get("/support")
def support(range: str | None = None, compare: str | None = None, frm: str | None = Query(None, alias="from"), to: str | None = None):
    now = live_page.utcnow()
    r = live_page.range_or_400(range, frm, to, now, compare)

    def compute():
        errors: dict[str, str] = {}
        ids = live.excluded_ids(errors)
        extra = {
            "now": lambda con: read_support_now(con, now, ids),
            "median": lambda con: read_median_hours_to_close(con, r.start, r.end, ids),
            "tickets": lambda con: read_ticket_list(con, now, r.start, r.end, ids),
        }
        if r.preset not in ("today", "yesterday"):  # one day needs no chart
            extra["daily"] = lambda con: read_daily_support(con, r.start, r.end, ids)
        out, read_errors = live_page.compared(r, ids, {"numbers": read_support_numbers}, extra)
        errors.update(read_errors)
        return {"range": live_page.range_info(r), "read_at": live_page.iso(now), "excluded_accounts": len(ids),
                "numbers": out["numbers"], "now": out["now"], "median_hours_to_close": out["median"],
                "daily": out.get("daily"), "tickets": out["tickets"], "tickets_limit": TICKET_LIMIT,
                "errors": errors}

    return live_page.respond(f"support {r.key}", f"support:{r.key}", compute)
