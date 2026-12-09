"""Groups, read live (spec §5.9). A group is a chat with `isGroupChat` and at least two distinct members. It was formed
when its first non-owner member joined (the earliest `ChatMembershipPeriod.createdAt`, else `ChatSessionMember.joinedAt`).
A group whose creator is an excluded account is left out. Only people's ids (8 characters) and roles are read: no
email, name or message text leaves the database."""
from __future__ import annotations

from .. import db, live
from . import utc_iso
from .bookings import PRODUCTS

LIST_LIMIT = 50
STAGES = ("formed", "planned", "searched", "booked")
_PLAN = "metadata->'card'->>'type' = 'itinerary_options'"
_FLIGHT_OK, _HOTEL_OK = PRODUCTS["flights"]["confirmed"], PRODUCTS["hotels"]["confirmed"]
# a flight search that returned at least one flight option
_FS_WITH_RESULTS = """EXISTS (SELECT 1 FROM "FlightSearchResult" sr JOIN "FlightOption" o ON o."searchResultId" = sr.id
                                  WHERE sr."searchRequestId" = r.id)"""
_GUEST = """(left(m."userId", 6) = 'guest_' OR EXISTS (SELECT 1 FROM "User" gu
              WHERE gu.id = m."userId" AND gu.email LIKE '%@anonymous.bookkr.local'))"""
# People who wrote in a group: distinct senders of a person's message, team and test accounts left out.
_ACTIVE = f"""count(DISTINCT "userId") FILTER (WHERE role::text = 'USER' AND {live.not_excluded('"userId"')})::int"""
_JOINED = """coalesce((SELECT min(p."createdAt") FROM "ChatMembershipPeriod" p WHERE p."membershipId" = m.id),
                      m."joinedAt")"""


def _formed_ctes(which: str) -> str:
    """CTEs `g` (the groups), `joins` (one row per non-owner membership with when it began) and `formed` (a group's
    first join). `which` is the WHERE part that picks the chats."""
    return f"""g AS (
        SELECT c.id FROM "ChatSession" c
         WHERE c."isGroupChat" IS TRUE AND {which}
           AND (SELECT count(DISTINCT m."userId") FROM "ChatSessionMember" m WHERE m."chatSessionId" = c.id) >= 2
     ),
     joins AS (
        SELECT m."chatSessionId" AS id, {_JOINED} AS at
          FROM "ChatSessionMember" m
         WHERE m."chatSessionId" IN (SELECT id FROM g) AND m.role::text <> 'OWNER'
     ),
     formed AS (SELECT id, min(at) AS at FROM joins WHERE at IS NOT NULL GROUP BY 1)"""


def read_group_numbers(con, start, end, excluded) -> dict:
    """The activity of groups in the window: `{formed, members_joined, active_members, people_messages, bookkr_replies,
    plans, searched_with_results, booked}`. Formed and members joined count by when people joined; the rest by when
    the message, search or booking was made, over every group. `active_members` is the people who wrote in a group."""
    p = {"start": start, "end": end, "excluded": excluded}
    prefix = _formed_ctes(live.not_excluded('c."userId"'))
    joined = db.one(con, f"""WITH {prefix}
        SELECT (SELECT count(*) FROM formed WHERE {live.in_window('at')})::int AS formed,
               (SELECT count(*) FROM joins WHERE {live.in_window('at')})::int AS members_joined""", p)
    msgs = db.one(con, f"""WITH {prefix}
        SELECT {_ACTIVE} AS active_members,
               count(*) FILTER (WHERE role::text = 'USER')::int AS people_messages,
               count(*) FILTER (WHERE role::text = 'ASSISTANT')::int AS bookkr_replies,
               count(*) FILTER (WHERE {_PLAN})::int AS plans
          FROM "Message"
         WHERE "chatSessionId" IN (SELECT id FROM g) AND "deletedAt" IS NULL AND {live.in_window()}""", p)
    acts = db.one(con, f"""WITH {prefix}
        SELECT (SELECT count(DISTINCT r."chatSessionId") FROM "FlightSearchRequest" r
                 WHERE r."chatSessionId" IN (SELECT id FROM g) AND {live.in_window('r."createdAt"')}
                   AND {_FS_WITH_RESULTS})::int AS searched_with_results,
               (SELECT count(DISTINCT id) FROM (
                    SELECT "chatSessionId" AS id FROM "FlightBooking"
                     WHERE "chatSessionId" IN (SELECT id FROM g) AND {_FLIGHT_OK} AND {live.in_window()}
                    UNION ALL
                    SELECT "chatSessionId" FROM "HotelBookingState"
                     WHERE "chatSessionId" IN (SELECT id FROM g) AND {_HOTEL_OK} AND {live.in_window()}) b)::int AS booked""", p)
    return {k: (src or {}).get(k) or 0 for src, keys in (
        (joined, ("formed", "members_joined")), (msgs, ("active_members", "people_messages", "bookkr_replies", "plans")),
        (acts, ("searched_with_results", "booked"))) for k in keys}


def read_group_pulse(con, start, end, excluded) -> dict:
    """Home's group numbers in one statement, counted as read_group_numbers counts them: `{formed, active_members}`."""
    r = db.one(con, f"""WITH {_formed_ctes(live.not_excluded('c."userId"'))}
        SELECT (SELECT count(*) FROM formed WHERE {live.in_window('at')})::int AS formed,
               (SELECT {_ACTIVE} FROM "Message"
                 WHERE "chatSessionId" IN (SELECT id FROM g) AND "deletedAt" IS NULL AND {live.in_window()}) AS active_members""",
               {"start": start, "end": end, "excluded": excluded})
    return {"formed": (r or {}).get("formed") or 0, "active_members": (r or {}).get("active_members") or 0}


def _rows_sql(which: str, when: str) -> str:
    """Per-group counts over every group picked by `which` and `when` (a condition on formed.at; TRUE for none)."""
    return f"""WITH {_formed_ctes(which)},
     f AS (SELECT id, at FROM formed WHERE {when}),
     mem AS (SELECT "chatSessionId" AS id, count(DISTINCT "userId")::int AS n FROM "ChatSessionMember"
              WHERE "chatSessionId" IN (SELECT id FROM f) GROUP BY 1),
     msg AS (SELECT "chatSessionId" AS id,
                    count(*) FILTER (WHERE role::text = 'USER')::int AS people,
                    count(*) FILTER (WHERE role::text = 'ASSISTANT')::int AS replies,
                    count(*) FILTER (WHERE {_PLAN})::int AS plans, max("createdAt") AS last
               FROM "Message" WHERE "chatSessionId" IN (SELECT id FROM f) AND "deletedAt" IS NULL GROUP BY 1),
     fs AS (SELECT r."chatSessionId" AS id, count(*)::int AS n FROM "FlightSearchRequest" r
             WHERE r."chatSessionId" IN (SELECT id FROM f) AND {_FS_WITH_RESULTS} GROUP BY 1),
     hs AS (SELECT "chatSessionId" AS id, count(*)::int AS n FROM "HotelSearchRequest"
             WHERE "chatSessionId" IN (SELECT id FROM f) GROUP BY 1),
     fb AS (SELECT "chatSessionId" AS id, count(*)::int AS n FROM "FlightBooking"
             WHERE "chatSessionId" IN (SELECT id FROM f) AND {_FLIGHT_OK} GROUP BY 1),
     hb AS (SELECT "chatSessionId" AS id, count(*)::int AS n FROM "HotelBookingState"
             WHERE "chatSessionId" IN (SELECT id FROM f) AND {_HOTEL_OK} GROUP BY 1)
     SELECT f.id, {utc_iso('f.at')} AS formed_at, {utc_iso('greatest(f.at, msg.last)')} AS last_activity,
            coalesce(mem.n, 0) AS members, coalesce(msg.people, 0) AS people_messages,
            coalesce(msg.replies, 0) AS bookkr_replies, coalesce(msg.plans, 0) AS plans,
            coalesce(fs.n, 0) AS flight_searches_with_results, coalesce(hs.n, 0) AS hotel_searches,
            coalesce(fb.n, 0) AS flights_booked, coalesce(hb.n, 0) AS hotels_booked
       FROM f LEFT JOIN mem ON mem.id = f.id LEFT JOIN msg ON msg.id = f.id LEFT JOIN fs ON fs.id = f.id
       LEFT JOIN hs ON hs.id = f.id LEFT JOIN fb ON fb.id = f.id LEFT JOIN hb ON hb.id = f.id
      ORDER BY f.at DESC, f.id"""


def _row(r: dict) -> dict:
    stage = ("booked" if r["flights_booked"] or r["hotels_booked"] else
             "searched" if r["flight_searches_with_results"] else "planned" if r["plans"] else "formed")
    return {"id": r["id"], "formed_at": r["formed_at"], "members": r["members"],
            "people_messages": r["people_messages"], "bookkr_replies": r["bookkr_replies"], "plans": r["plans"],
            "flight_searches_with_results": r["flight_searches_with_results"], "hotel_searches": r["hotel_searches"],
            "bookings": {"flights": r["flights_booked"], "hotels": r["hotels_booked"]},
            "last_activity": r["last_activity"] or r["formed_at"], "stage": stage}


def read_groups(con, start, end, excluded) -> list[dict]:
    """Every group formed in the window, newest first: `[{id, formed_at, members, people_messages, bookkr_replies,
    plans, flight_searches_with_results, hotel_searches, bookings: {flights, hotels}, last_activity, stage}]`. The
    counts cover the group's whole life. `stage` is the furthest of formed, planned (an itinerary card), searched
    (a flight search with results) and booked (a confirmed flight or hotel). Groups of excluded creators are left out."""
    rows = db.rows(con, _rows_sql(live.not_excluded('c."userId"'), live.in_window('at')),
                   {"start": start, "end": end, "excluded": excluded})
    return [_row(r) for r in rows]


def conversion(groups: list[dict]) -> list[dict]:
    """`[{stage, groups}]`: how many of the groups reached at least each stage."""
    rank = {s: i for i, s in enumerate(STAGES)}
    return [{"stage": s, "groups": sum(1 for g in groups if rank[g["stage"]] >= i)} for i, s in enumerate(STAGES)]


def read_group(con, group_id: str) -> dict | None:
    """One group by id, whoever created it: the list row, or None when it isn't a group of two or more people."""
    rows = db.rows(con, _rows_sql("c.id = $id", "TRUE"), {"id": group_id})
    return _row(rows[0]) if rows else None


def read_members(con, group_id: str) -> list[dict]:
    """`[{role, status, joined_at, left_at, guest, id_short}]`, in the order they joined. Ids are cut to 8 characters."""
    rows = db.rows(con, f"""SELECT m.role::text AS role, m.status::text AS status,
            {utc_iso(_JOINED)} AS joined_at, {utc_iso('m."endedAt"')} AS left_at,
            {_GUEST} AS guest, left(m."userId", 8) AS id_short
       FROM "ChatSessionMember" m WHERE m."chatSessionId" = $id
      ORDER BY {_JOINED} NULLS LAST, m.id""", {"id": group_id})
    return [{**r, "guest": bool(r["guest"])} for r in rows]


def read_invites(con, group_id: str) -> dict:
    """`{by_channel: [{channel, sent, used}]}`: invites made per channel and how many were redeemed. The link token and
    the invitee's address are never read."""
    rows = db.rows(con, """SELECT coalesce(i.channel::text, 'unknown') AS channel, count(DISTINCT i.id)::int AS sent,
            count(DISTINCT i.id) FILTER (WHERE r.id IS NOT NULL)::int AS used
       FROM "ChatInvite" i LEFT JOIN "ChatInviteRedemption" r ON r."inviteId" = i.id
      WHERE i."chatSessionId" = $id GROUP BY 1 ORDER BY sent DESC, channel""", {"id": group_id})
    return {"by_channel": rows}
