"""Support tickets (ports ops-dashboard/src/queries/support.js). OPEN means the customer wrote last, so we owe a reply."""
from .. import db, live
from ..ranges import ist_day
from . import utc_iso

TICKET_LIMIT = 200


def read_raised(con, start, end, excluded) -> dict:
    """Tickets created in the window."""
    r = db.one(
        con,
        f"""SELECT count(*)::int AS n FROM "SupportTicket" WHERE {live.in_window()} AND {live.not_excluded('"userId"')}""",
        {"start": start, "end": end, "excluded": excluded},
    )
    return {"raised": r["n"] if r else 0}


def read_support_now(con, now, excluded) -> dict:
    """Tickets not closed now (status OPEN or ANSWERED), and (Ops `readSupportAwaiting`) those waiting on our reply:
    by priority, the oldest wait in minutes (None when none wait), and how many over 24 h. Only the columns Ops is
    granted on SupportTicket (userId, status, priority, lastMessageAt, createdAt) are read."""
    p = {"now": now, "excluded": excluded}
    o = db.one(con, f"""SELECT count(*)::int AS n FROM "SupportTicket"
      WHERE status::text <> 'CLOSED' AND {live.not_excluded('"userId"')}""", {"excluded": excluded})
    r = db.one(
        con,
        f"""SELECT count(*)::int AS total,
            count(*) FILTER (WHERE priority::text = 'HIGH')::int AS high,
            count(*) FILTER (WHERE priority::text = 'MEDIUM')::int AS medium,
            count(*) FILTER (WHERE priority::text = 'LOW')::int AS low,
            floor(extract(epoch FROM ($now::timestamp - min("lastMessageAt"))) / 60)::int AS oldest_wait_min,
            count(*) FILTER (WHERE "lastMessageAt" < $now::timestamp - interval '24 hours')::int AS over_24h
       FROM "SupportTicket"
      WHERE status::text = 'OPEN' AND {live.not_excluded('"userId"')}""",
        p,
    ) or {}
    return {"open": o["n"] if o else 0, "awaiting": r.get("total", 0), "high": r.get("high", 0),
            "medium": r.get("medium", 0), "low": r.get("low", 0), "oldest_wait_min": r.get("oldest_wait_min"),
            "over_24h": r.get("over_24h", 0)}


def read_closed(con, start, end, excluded) -> dict:
    """Tickets closed in the window (`closedAt` inside it)."""
    r = db.one(
        con,
        f"""SELECT count(*)::int AS n FROM "SupportTicket"
      WHERE status::text = 'CLOSED' AND {live.in_window('"closedAt"')} AND {live.not_excluded('"userId"')}""",
        {"start": start, "end": end, "excluded": excluded},
    )
    return {"closed": r["n"] if r else 0}


def read_support_numbers(con, start, end, excluded) -> dict:
    """What the page compares with the previous window: `{raised, closed}`."""
    return {**read_raised(con, start, end, excluded), **read_closed(con, start, end, excluded)}


def read_median_hours_to_close(con, start, end, excluded) -> float | None:
    """Median hours from creation to close, over tickets created in the window that are closed; None when none."""
    r = db.one(
        con,
        f"""SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM ("closedAt" - "createdAt")) / 3600.0) AS h
       FROM "SupportTicket"
      WHERE status::text = 'CLOSED' AND "closedAt" IS NOT NULL AND {live.in_window()} AND {live.not_excluded('"userId"')}""",
        {"start": start, "end": end, "excluded": excluded},
    )
    return None if not r or r["h"] is None else round(float(r["h"]), 1)


def read_daily_support(con, start, end, excluded) -> list[dict]:
    """One row per IST day from `start` to `end`, zeros included: `[{day, raised, closed}]` (closed by `closedAt`)."""
    rows = db.rows(
        con,
        f"""WITH days AS (
       SELECT d::date AS day
         FROM generate_series(($start::timestamp + interval '5 hours 30 minutes')::date,
                              (($end::timestamp - interval '1 microsecond') + interval '5 hours 30 minutes')::date,
                              interval '1 day') d
     ),
     r AS (
       SELECT {ist_day('"createdAt"')} AS day, count(*)::int AS n FROM "SupportTicket"
        WHERE {live.in_window()} AND {live.not_excluded('"userId"')} GROUP BY 1
     ),
     c AS (
       SELECT {ist_day('"closedAt"')} AS day, count(*)::int AS n FROM "SupportTicket"
        WHERE status::text = 'CLOSED' AND {live.in_window('"closedAt"')} AND {live.not_excluded('"userId"')} GROUP BY 1
     )
     SELECT to_char(days.day, 'YYYY-MM-DD') AS day, coalesce(r.n, 0) AS raised, coalesce(c.n, 0) AS closed
       FROM days LEFT JOIN r ON r.day = days.day LEFT JOIN c ON c.day = days.day
      ORDER BY days.day""",
        {"start": start, "end": end, "excluded": excluded},
    )
    return [{"day": r["day"], "raised": r["raised"], "closed": r["closed"]} for r in rows]


def read_ticket_list(con, now, start, end, excluded) -> list[dict]:
    """The newest 200 tickets created in the window, no subject and no text:
    `[{number, priority, status, created_at, last_message_at, waiting_min, guest}]`. `waiting_min` is how long an OPEN
    ticket (the customer wrote last) has waited for a reply, None for the others. `guest` is an anonymous visitor."""
    rows = db.rows(
        con,
        f"""SELECT t.number, t.priority::text AS priority, t.status::text AS status,
            {utc_iso('t."createdAt"')} AS created_at, {utc_iso('t."lastMessageAt"')} AS last_message_at,
            CASE WHEN t.status::text = 'OPEN'
                 THEN floor(extract(epoch FROM ($now::timestamp - t."lastMessageAt")) / 60)::int END AS waiting_min,
            (left(t."userId", 6) = 'guest_' OR EXISTS (SELECT 1 FROM "User" u
              WHERE u.id = t."userId" AND u.email LIKE '%@anonymous.bookkr.local')) AS guest
       FROM "SupportTicket" t
      WHERE {live.in_window('t."createdAt"')} AND {live.not_excluded('t."userId"')}
      ORDER BY t."createdAt" DESC, t.number DESC LIMIT {TICKET_LIMIT}""",
        {"now": now, "start": start, "end": end, "excluded": excluded},
    )
    return [{"number": r["number"], "priority": r["priority"], "status": r["status"], "created_at": r["created_at"],
             "last_message_at": r["last_message_at"], "waiting_min": r["waiting_min"], "guest": bool(r["guest"])}
            for r in rows]
