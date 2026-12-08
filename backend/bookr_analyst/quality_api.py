"""Tech & AI › Ratings & errors, read live from Bookkr's production database (spec §5.12).

    GET /api/quality/live    thumbs up / down (compared), the latest thumbs-down with masked comments, server errors
                             per day and by endpoint, the latest errors

(/api/quality itself is the old synced-copy page's, in ops_api.py, so this one lives under /quality/live.)

Services (spec §5.13) are the existing GET /api/services. Only `path`, `status` and the time of a server_error event
are read; comments pass through masking.mask_text."""
from __future__ import annotations

from fastapi import APIRouter, Query

from . import live, live_page
from .readers.quality import (read_errors_by_endpoint, read_errors_daily, read_latest_down, read_latest_errors,
                              read_rating_numbers)

router = APIRouter(prefix="/api")


@router.get("/quality/live")
def quality(range: str | None = None, compare: str | None = None, frm: str | None = Query(None, alias="from"), to: str | None = None):
    now = live_page.utcnow()
    r = live_page.range_or_400(range, frm, to, now, compare)

    def compute():
        errors: dict[str, str] = {}
        ids = live.excluded_ids(errors)
        extra = {
            "latest_down": lambda con: read_latest_down(con, r.start, r.end, ids),
            "errors_daily": lambda con: read_errors_daily(con, r.start, r.end, ids),
            "errors_by_endpoint": lambda con: read_errors_by_endpoint(con, r.start, r.end, ids),
            "latest_errors": lambda con: read_latest_errors(con, r.start, r.end, ids),
        }
        out, read_errors = live_page.compared(r, ids, {"numbers": read_rating_numbers}, extra)
        errors.update(read_errors)
        return {"range": live_page.range_info(r), "read_at": live_page.iso(now), "excluded_accounts": len(ids),
                "numbers": out["numbers"], "latest_down": out["latest_down"], "errors_daily": out["errors_daily"],
                "errors_by_endpoint": out["errors_by_endpoint"], "latest_errors": out["latest_errors"],
                "errors": errors}

    return live_page.respond(f"quality-live {r.key}", f"quality-live:{r.key}", compute)
