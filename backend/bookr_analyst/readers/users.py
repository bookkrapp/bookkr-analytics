"""Accounts and unique users (ports ops-dashboard/src/queries/growth.js readSignups, queries/users.js and
metrics.js readLiveUsers). `User.email`, `passwordHash` and `phone` are only tested in FILTER/WHERE, never selected."""
from datetime import timedelta

from .. import db, live
from ..ranges import DAY, compare_numbers, ist_day, parse_range
from .bookings import _DAYS

ACTIVE_WINDOW = timedelta(minutes=5)
# A device clock up to 5 minutes fast is kept as sent, so "now" allows that much ahead.
CLOCK_AHEAD = timedelta(minutes=5)

# A narrow view of AnalyticsEvent (user, platform, time, event name) that the Ops README has you create, so the
# read-only role never sees IP addresses or locations.
ACTIVITY_VIEW = "ops.activity"
# Backend events say `mobile`; the apps themselves say `ios` / `android`.
APP_PLATFORMS = "('ios', 'android', 'mobile')"

# Events no person caused: errors, failed requests (a poll can fail by itself), the app leaving the foreground, and
# booking outcomes a webhook or reconciler can write. Named here rather than listing the real ones, so a new or
# renamed event still counts.
NOT_ACTIVITY = ["client_error", "server_error", "request_rejected", "app_backgrounded", "booking_confirmed",
                "booking_failed"]


def _none_of(names, alias=""):
    """`alias.event_name` is none of `names`: fixed names from this file, never input."""
    return f"{alias}event_name NOT IN ({', '.join(repr(n) for n in names)})"


def _is_activity(alias=""):
    return _none_of(NOT_ACTIVITY, alias)


def _is_guest(column):
    """Guest ids are `guest_<uuid>` (ANONYMOUS_USER_ID_PATTERN in the backend), so no email is read."""
    return f"left({column}, 6) = 'guest_'"


def _by_audience(rows, empty):
    """Rows grouped on `guest` -> {accounts, guests}, `empty` where an audience has no row."""
    def pick(guest):
        row = next((r for r in rows if bool(r["guest"]) == guest), empty)
        return {k: v for k, v in row.items() if k != "guest"}
    return {"accounts": pick(False), "guests": pick(True)}


def read_signups(con, start, end, excluded) -> dict:
    """New accounts (guests and deleted accounts left out by `ops.accounts_created`)."""
    r = db.one(
        con,
        f"""SELECT count(*)::int AS n
       FROM ops.accounts_created($start::timestamp, $end::timestamp)
      WHERE {live.not_excluded('user_id')}""",
        {"start": start, "end": end, "excluded": excluded},
    )
    return {"accounts": r["n"] if r else 0}


def read_signups_7d(con, now, excluded) -> list[dict]:
    """New accounts per IST day for the last 7 days, today included, whatever range the page shows (TV Stats' "daily
    joins"): `[{day, signups}]`, zeros included, counted as read_signups counts them."""
    start = parse_range("today", None, None, now).start - 6 * DAY
    rows = db.rows(
        con,
        f"""WITH {_DAYS},
     s AS (
       SELECT {ist_day('created_at')} AS day, count(*)::int AS n
         FROM ops.accounts_created($start::timestamp, $end::timestamp)
        WHERE {live.not_excluded('user_id')}
        GROUP BY 1
     )
     SELECT to_char(days.day, 'YYYY-MM-DD') AS day, coalesce(s.n, 0) AS signups
       FROM days LEFT JOIN s ON s.day = days.day
      ORDER BY days.day""",
        {"start": start, "end": now, "excluded": excluded},
    )
    return [{"day": r["day"], "signups": r["signups"]} for r in rows]


def read_signup_methods(con, start, end, excluded) -> dict:
    """How the window's new accounts were created, and how many guest rows were made. Email sign-up always sets a
    password; Google/Apple sign-up sets none and writes a UserIdentity. An email user who later links Google keeps
    the password, so stays Email (the TV Stats rule). Phone is counted apart: mobile email sign-up does not ask."""
    p = {"start": start, "end": end, "excluded": excluded}
    m = db.one(
        con,
        f"""SELECT count(*) FILTER (WHERE u."passwordHash" IS NOT NULL)::int AS email,
                count(*) FILTER (WHERE u."passwordHash" IS NULL AND EXISTS (
                  SELECT 1 FROM "UserIdentity" i WHERE i."userId" = u.id AND i.provider = 'GOOGLE'))::int AS google,
                count(*) FILTER (WHERE u."passwordHash" IS NULL AND NOT EXISTS (
                  SELECT 1 FROM "UserIdentity" i WHERE i."userId" = u.id AND i.provider = 'GOOGLE') AND EXISTS (
                  SELECT 1 FROM "UserIdentity" i WHERE i."userId" = u.id AND i.provider = 'APPLE'))::int AS apple,
                count(*) FILTER (WHERE u."passwordHash" IS NULL AND NOT EXISTS (
                  SELECT 1 FROM "UserIdentity" i WHERE i."userId" = u.id))::int AS other,
                count(*) FILTER (WHERE coalesce(trim(u.phone), '') <> '')::int AS with_phone
           FROM ops.accounts_created($start::timestamp, $end::timestamp) a
           JOIN "User" u ON u.id = a.user_id
          WHERE {live.not_excluded('a.user_id')}""",
        p,
    ) or {}
    g = db.one(
        con,
        f"""SELECT count(*)::int AS n
           FROM "User" u
          WHERE {live.in_window('u."createdAt"')} AND {live.not_excluded('u.id')}
            AND (left(u.id, 6) = 'guest_' OR u.email LIKE '%@anonymous.bookkr.local')""",
        p,
    )
    return {k: m.get(k, 0) for k in ("email", "google", "apple", "other", "with_phone")} | {"guests": g["n"] if g else 0}


def read_active_people(con, start, end, excluded) -> dict:
    """Distinct people active in the window. Someone on both counts once in the total and once in each.
    `{"accounts": {total, web, app}, "guests": {...}}`."""
    rows = db.rows(
        con,
        f"""SELECT {_is_guest('user_id')} AS guest,
            count(DISTINCT user_id)::int AS total,
            count(DISTINCT user_id) FILTER (WHERE platform = 'web')::int AS web,
            count(DISTINCT user_id) FILTER (WHERE platform IN {APP_PLATFORMS})::int AS app
       FROM {ACTIVITY_VIEW}
      WHERE {live.in_window('event_at')} AND {_is_activity()} AND {live.not_excluded('user_id')}
      GROUP BY 1""",
        {"start": start, "end": end, "excluded": excluded},
    )
    return _by_audience(rows, {"total": 0, "web": 0, "app": 0})


def read_user_counts(con, now, excluded) -> dict:
    """DAU today and yesterday, WAU and the week before, up to now (like Ops `readLiveUsers`). One read over the
    widest window. `{"accounts": {today, yesterday, week}, "guests": {...}}`; `week` is {value, prev, change}."""
    today = parse_range("today", None, None, now)
    yesterday = parse_range("yesterday", None, None, now)
    week = parse_range("7d", None, None, now)
    to_now = now + CLOCK_AHEAD

    def distinct_in(frm, to):
        return f"count(DISTINCT user_id) FILTER (WHERE event_at >= {frm} AND event_at < {to})::int"

    rows = db.rows(
        con,
        f"""SELECT {_is_guest('user_id')} AS guest,
            {distinct_in('$today_start', '$today_end')} AS today,
            {distinct_in('$yesterday_start', '$yesterday_end')} AS yesterday,
            {distinct_in('$week_start', '$week_end')} AS week,
            {distinct_in('$prev_week_start', '$prev_week_end')} AS prev_week
       FROM {ACTIVITY_VIEW}
      WHERE event_at >= $prev_week_start AND {_is_activity()} AND {live.not_excluded('user_id')}
      GROUP BY 1""",
        {"today_start": today.start, "today_end": to_now,
         "yesterday_start": yesterday.start, "yesterday_end": yesterday.end,
         "week_start": week.start, "week_end": to_now,
         "prev_week_start": week.prev_start, "prev_week_end": week.prev_end, "excluded": excluded},
    )

    def shape(a):
        return {"today": a["today"], "yesterday": a["yesterday"],
                "week": compare_numbers({"wau": a["week"]}, {"wau": a["prev_week"]})["wau"]}

    by = _by_audience(rows, {"today": 0, "yesterday": 0, "week": 0, "prev_week": 0})
    return {"accounts": shape(by["accounts"]), "guests": shape(by["guests"])}
