"""Support tickets (ports ops-dashboard/src/queries/support.js). OPEN means the customer wrote last, so we owe a reply."""
from .. import db, live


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
