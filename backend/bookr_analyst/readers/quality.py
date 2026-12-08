"""Ratings and server errors (spec §5.12). Ratings: AssistantMessageFeedback. Errors: AnalyticsEvent `server_error`,
read only as `properties->>'path'`, `properties->>'status'` and `eventAt`; ids in a path become `:id`."""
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
        f"""SELECT {utc_iso('"createdAt"')} AS at, left(nullif(trim(comment), ''), {COMMENT_MAX}) AS comment,
            "chatSessionId" AS chat_session_id
       FROM "AssistantMessageFeedback"
      WHERE NOT "isPositive" AND {live.in_window()} AND {live.not_excluded('"userId"')}
      ORDER BY "createdAt" DESC LIMIT {LATEST_DOWN}""",
        {"start": start, "end": end, "excluded": excluded},
    )
    return [{"at": r["at"], "comment": mask_text(r["comment"]), "chat_session_id": r["chat_session_id"]} for r in rows]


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
    """The endpoints that failed most: `[{path, n}]`, ids replaced by `:id`."""
    rows = db.rows(
        con,
        f"""SELECT {PATH} AS path, count(*)::int AS n FROM "AnalyticsEvent" WHERE {ERROR_WHERE}
      GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT {BY_ENDPOINT}""",
        {"start": start, "end": end, "excluded": excluded},
    )
    return [{"path": r["path"] or "—", "n": r["n"]} for r in rows]


def read_latest_errors(con, start, end, excluded) -> list[dict]:
    """The newest 5 errors: `[{at, path, status}]`."""
    rows = db.rows(
        con,
        f"""SELECT {utc_iso('"eventAt"')} AS at, {PATH} AS path, properties->>'status' AS status
       FROM "AnalyticsEvent" WHERE {ERROR_WHERE} ORDER BY "eventAt" DESC LIMIT {LATEST_ERRORS}""",
        {"start": start, "end": end, "excluded": excluded},
    )
    return [{"at": r["at"], "path": r["path"] or "—", "status": r["status"]} for r in rows]
