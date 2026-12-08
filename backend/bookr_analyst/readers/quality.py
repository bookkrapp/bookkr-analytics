"""Ratings and server errors (spec §5.12). Ratings: AssistantMessageFeedback. Errors: AnalyticsEvent `server_error`,
read only as `properties->>'path'`, `properties->>'status'` and `eventAt`; ids in a path become `:id`."""
import re
from collections import Counter

from .. import db, live
from ..masking import mask_text
from ..ranges import ist_day
from . import utc_iso

LATEST_DOWN = 10
LATEST_ERRORS = 5
BY_ENDPOINT = 15
COMMENT_MAX = 300

# `/flights/cmabc…/x`, `/users/12`, `/a/550e8400-e29b-…`, any segment of 16+ letters or digits: one `/:id`
_ID = "'/([0-9a-fA-F-]{32,}|[A-Za-z0-9]{16,}|[0-9]+)(?=/|$)'"
_KEEP = re.compile(r"^(?:[a-z][a-z-]{0,39}|v\d{1,3})$")
RAW_PATHS = 2000


def normalise_path(path: str | None) -> str:
    """Keeps only plain route words (`^[a-z][a-z-]{0,39}$`) and versions (`v1`); every other segment (ids, emails,
    tokens) becomes `:id`. Query string and fragment are dropped; mask_text is a last guard."""
    path = (path or "").split("?", 1)[0].split("#", 1)[0]
    if not path:
        return "—"
    out = "/".join(seg if not seg or _KEEP.match(seg) else ":id" for seg in path.split("/"))
    return mask_text(out) or "—"


PATH = f"""regexp_replace(split_part(coalesce(properties->>'path', ''), '?', 1), {_ID}, '/:id', 'g')"""
# the errors of people we don't count; an event with no user is kept
ERROR_USER = f"""("userId" IS NULL OR {live.not_excluded('"userId"')})"""
ERROR_WHERE = f""""eventName" = 'server_error' AND {live.in_window('"eventAt"')} AND {ERROR_USER}"""


def read_rating_numbers(con, start, end, excluded) -> dict:
    """`{up, down, down_pct}`; down_pct is the thumbs-down share (one decimal), None with no ratings."""
    r = db.one(
        con,
        f"""SELECT count(*) FILTER (WHERE "isPositive")::int AS up, count(*) FILTER (WHERE NOT "isPositive")::int AS down
       FROM "AssistantMessageFeedback" WHERE {live.in_window()} AND {live.not_excluded('"userId"')}""",
        {"start": start, "end": end, "excluded": excluded},
    ) or {"up": 0, "down": 0}
    total = r["up"] + r["down"]
    return {"up": r["up"], "down": r["down"], "down_pct": round(r["down"] * 100 / total, 1) if total else None}


def read_latest_down(con, start, end, excluded) -> list[dict]:
    """The newest 10 thumbs-down in the window: `[{at, comment (masked, None when empty), chat_session_id}]`."""
    rows = db.rows(
        con,
        f"""SELECT {utc_iso('"createdAt"')} AS at, nullif(trim(comment), '') AS comment,
            "chatSessionId" AS chat_session_id
       FROM "AssistantMessageFeedback"
      WHERE NOT "isPositive" AND {live.in_window()} AND {live.not_excluded('"userId"')}
      ORDER BY "createdAt" DESC LIMIT {LATEST_DOWN}""",
        {"start": start, "end": end, "excluded": excluded},
    )
    return [{"at": r["at"], "comment": mask_text(r["comment"], COMMENT_MAX), "chat_session_id": r["chat_session_id"]} for r in rows]


def read_errors_daily(con, start, end, excluded) -> list[dict]:
    """One row per IST day, zeros included: `[{day, n}]`."""
    rows = db.rows(
        con,
        f"""WITH days AS (
       SELECT d::date AS day
         FROM generate_series(($start::timestamp + interval '5 hours 30 minutes')::date,
                              (($end::timestamp - interval '1 microsecond') + interval '5 hours 30 minutes')::date,
                              interval '1 day') d
     ),
     e AS (
       SELECT {ist_day('"eventAt"')} AS day, count(*)::int AS n FROM "AnalyticsEvent" WHERE {ERROR_WHERE} GROUP BY 1
     )
     SELECT to_char(days.day, 'YYYY-MM-DD') AS day, coalesce(e.n, 0) AS n
       FROM days LEFT JOIN e ON e.day = days.day ORDER BY days.day""",
        {"start": start, "end": end, "excluded": excluded},
    )
    return [{"day": r["day"], "n": r["n"]} for r in rows]


def read_errors_by_endpoint(con, start, end, excluded) -> list[dict]:
    """The endpoints that failed most: `[{path, n}]`; the SQL collapses obvious ids, normalise_path() the rest."""
    rows = db.rows(
        con,
        f"""SELECT {PATH} AS path, count(*)::int AS n FROM "AnalyticsEvent" WHERE {ERROR_WHERE}
      GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT {RAW_PATHS}""",
        {"start": start, "end": end, "excluded": excluded},
    )
    totals: Counter = Counter()
    for r in rows:
        totals[normalise_path(r["path"])] += r["n"]
    ranked = sorted(totals.items(), key=lambda kv: (-kv[1], kv[0]))[:BY_ENDPOINT]
    return [{"path": p, "n": n} for p, n in ranked]


def read_latest_errors(con, start, end, excluded) -> list[dict]:
    """The newest 5 errors: `[{at, path, status}]`."""
    rows = db.rows(
        con,
        f"""SELECT {utc_iso('"eventAt"')} AS at, {PATH} AS path, properties->>'status' AS status
       FROM "AnalyticsEvent" WHERE {ERROR_WHERE} ORDER BY "eventAt" DESC LIMIT {LATEST_ERRORS}""",
        {"start": start, "end": end, "excluded": excluded},
    )
    return [{"at": r["at"], "path": normalise_path(r["path"]), "status": r["status"]} for r in rows]
