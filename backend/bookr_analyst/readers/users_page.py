"""Users page readers (spec §5.5 to §5.7): sign-ups and sources, activity and retention, wallet and referrals.

Each takes a `db.Con` inside `live.transaction()` and the excluded user ids, binds `$start`/`$end` and `$excluded`
as naive UTC, and returns snake_case numbers. Ports of the Bookkr Ops board's growth.js and users.js. Personal data
never leaves: `User.email` is only read as its first character and domain (booking_detail.EMAIL_PARTS), the
sign-up method is tested with EXISTS, and JSON is read as the named `->>` keys only.
"""
import re
from datetime import date, timedelta

from .. import db, live
from ..masking import mask_email, mask_text
from ..ranges import ist_day
from . import rupees, utc_iso
from .booking_detail import EMAIL_PARTS, _method
from .bookings import PRODUCTS, _DAYS
from .users import ACTIVITY_VIEW, APP_PLATFORMS, NOT_ACTIVITY, _by_audience, _is_activity, _is_guest, _none_of

TOP = 10
LATEST = 10
TOP_USERS = 20
COHORT_WEEKS = 8
LOOKBACK_DAYS = COHORT_WEEKS * 7
LATEST_LOOKBACK = timedelta(days=30)
IST = timedelta(hours=5, minutes=30)

# Returning asks more than "was here": opening Bookkr or signing in isn't using it (Ops NOT_ENGAGEMENT). Events that
# fire by themselves, and every sign-in, sign-up and sign-out step, are left out on top of NOT_ACTIVITY.
NOT_ENGAGEMENT = NOT_ACTIVITY + [
    "session_ended", "app_loaded", "page_view", "screen_view", "app_opened", "feature_seen",
    "booking_price_changed", "booking_fare_expired",
    "login_started", "login_success", "login_failed", "google_signin_clicked", "signin_completed",
    "signup_started", "signup_initiated", "signup_success", "sign_up", "signup_completed", "signup_failed", "logout"]


def _is_engagement(alias=""):
    return _none_of(NOT_ENGAGEMENT, alias)


def _p(start, end, excluded, **more) -> dict:
    return {"start": start, "end": end, "excluded": excluded, **more}


def _used(sql: str, params: dict) -> dict:
    """Only the parameters this statement names (a reader shares one set between statements)."""
    names = set(re.findall(r"\$([A-Za-z_]\w*)", sql))
    return {k: v for k, v in params.items() if k in names}


def _rows(con, sql, params):
    return db.rows(con, sql, _used(sql, params))


def _one(con, sql, params):
    return db.one(con, sql, _used(sql, params))


# ---- Sign-ups and sources ----

def read_signup_numbers(con, start, end, excluded) -> dict:
    """New accounts, by method, with a phone number, and the guests started: one `ops.accounts_created` call, and the
    same definitions as readers/users.py read_signups + read_signup_methods (which Home uses). Compared with the
    previous window. Email sign-up always sets a password; Google/Apple sets none and writes a UserIdentity; an email
    user who later links Google stays Email."""
    p = _p(start, end, excluded)
    m = _one(
        con,
        f"""SELECT count(*)::int AS accounts,
                count(*) FILTER (WHERE u."passwordHash" IS NOT NULL)::int AS email,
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
          WHERE {live.not_excluded('a.user_id')}""", p) or {}
    g = _one(
        con,
        f"""SELECT count(*)::int AS n FROM "User" u
          WHERE {live.in_window('u."createdAt"')} AND {live.not_excluded('u.id')}
            AND (left(u.id, 6) = 'guest_' OR u.email LIKE '%@anonymous.bookkr.local')""", p)
    return {k: m.get(k, 0) for k in ("accounts", "email", "google", "apple", "other", "with_phone")} | {"guests": g["n"] if g else 0}


def read_last_30_min(con, now, excluded) -> int:
    """Accounts that joined in the last 30 minutes (TV Stats)."""
    r = _one(con, f"""SELECT count(*)::int AS n FROM ops.accounts_created($since::timestamp, $until::timestamp)
      WHERE {live.not_excluded('user_id')}""",
               {"since": now - timedelta(minutes=30), "until": now + timedelta(minutes=5), "excluded": excluded})
    return r["n"] if r else 0


def _ist_days(start, end) -> list[str]:
    """Every IST calendar day from `start` to `end` (the last instant of the window decides the last day)."""
    first, last = (start + IST).date(), (end - timedelta(microseconds=1) + IST).date()
    return [(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]


def read_signup_breakdown(con, start, end, excluded) -> dict:
    """What the window's new accounts look like, from one `ops.accounts_created` call and one guests-per-day read:
    `{daily: [{day, accounts, guests}] (every IST day, zeros included), by_signup_source: [{label, n}] (12),
    campaigns: [{campaign, signups, booked}] (15)}`. Campaigns: the `utm_campaign` key of each new account's first
    `visit_attributed` event (looked for from a week before the window), with how many have a confirmed booking."""
    flights, hotels = PRODUCTS["flights"], PRODUCTS["hotels"]
    p = _p(start, end, excluded, event_from=start - timedelta(days=7))
    rows = _rows(
        con,
        f"""WITH new AS (
       SELECT a.user_id, a.created_at, nullif(u."signupSource", '') AS src
         FROM ops.accounts_created($start::timestamp, $end::timestamp) a
         JOIN "User" u ON u.id = a.user_id
        WHERE {live.not_excluded('a.user_id')}
     ), first AS (
       SELECT DISTINCT ON (e."userId") e."userId" AS user_id, e.properties->>'utm_campaign' AS campaign
         FROM "AnalyticsEvent" e JOIN new n ON n.user_id = e."userId"
        WHERE e."eventName" = 'visit_attributed' AND e."eventAt" >= $event_from
        ORDER BY e."userId", e."eventAt"
     )
     SELECT 'd' AS kind, to_char({ist_day('created_at')}, 'YYYY-MM-DD') AS label, count(*)::int AS n, 0 AS n2
       FROM new GROUP BY 2
     UNION ALL
     SELECT 's', coalesce(src, 'unknown'), count(*)::int, 0 FROM new GROUP BY 2
     UNION ALL
     SELECT 'c', coalesce(nullif(f.campaign, ''), '(none)'), count(*)::int,
            count(*) FILTER (WHERE EXISTS (SELECT 1 FROM {flights['table']} b WHERE b."userId" = f.user_id AND {flights['confirmed']})
                                OR EXISTS (SELECT 1 FROM {hotels['table']} b WHERE b."userId" = f.user_id AND {hotels['confirmed']}))::int
       FROM first f GROUP BY 2""", p)
    guests = _rows(
        con,
        f"""SELECT to_char({ist_day('u."createdAt"')}, 'YYYY-MM-DD') AS day, count(*)::int AS n
       FROM "User" u
      WHERE {live.in_window('u."createdAt"')} AND {live.not_excluded('u.id')}
        AND (left(u.id, 6) = 'guest_' OR u.email LIKE '%@anonymous.bookkr.local')
      GROUP BY 1""", p)
    accounts_by_day = {r["label"]: r["n"] for r in rows if r["kind"] == "d"}
    guests_by_day = {r["day"]: r["n"] for r in guests}
    ranked = lambda kind: sorted((r for r in rows if r["kind"] == kind), key=lambda r: (-r["n"], r["label"]))  # noqa: E731
    return {
        "daily": [{"day": d, "accounts": accounts_by_day.get(d, 0), "guests": guests_by_day.get(d, 0)} for d in _ist_days(start, end)],
        "by_signup_source": [{"label": mask_text(r["label"], 60), "n": r["n"]} for r in ranked("s")[:12]],
        "campaigns": [{"campaign": mask_text(r["label"], 80), "signups": r["n"], "booked": r["n2"]} for r in ranked("c")[:15]],
    }


def read_visitors(con, start, end, excluded) -> list[dict]:
    """Unique visitors and visits by source (`SourceVisit`; visitors are anonymous, so nobody is excluded).
    `[{source, visitors, visits}]`."""
    rows = _rows(
        con,
        f"""SELECT coalesce(nullif(source, ''), nullif("rawSource", ''), 'direct / unknown') AS source,
            count(DISTINCT "visitorId")::int AS visitors, count(*)::int AS visits
       FROM "SourceVisit"
      WHERE {live.in_window()}
      GROUP BY 1 ORDER BY 2 DESC, 3 DESC, 1 LIMIT 12""",
        _p(start, end, excluded))
    return [{"source": mask_text(r["source"], 60), "visitors": r["visitors"], "visits": r["visits"]} for r in rows]


def read_referrers(con, start, end, excluded) -> list[dict]:
    """Top referrer hosts of the window's visits. `[{label, n}]` (visits)."""
    rows = _rows(
        con,
        f"""SELECT coalesce(nullif("referrerHost", ''), '(none)') AS label, count(*)::int AS n
       FROM "SourceVisit" WHERE {live.in_window()}
      GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT {TOP}""",
        _p(start, end, excluded))
    return [{"label": mask_text(r["label"], 80), "n": r["n"]} for r in rows]


# A landing path without its query string or #fragment; a segment that looks like a token (16+ letters and digits) or
# is only digits becomes `:id`, so one page isn't spread over a thousand ids.
LANDING_PATH = (r"""regexp_replace(split_part(split_part("landingPath", '?', 1), '#', 1), """
                r"""'/([A-Za-z0-9]{16,}|[0-9]+)(/|$)', '/:id\2', 'g')""")


def read_landing(con, start, end, excluded) -> list[dict]:
    """Top landing pages (path only). `[{label, n}]` (visits)."""
    rows = _rows(
        con,
        f"""SELECT coalesce(nullif({LANDING_PATH}, ''), '/') AS label, count(*)::int AS n
       FROM "SourceVisit" WHERE {live.in_window()}
      GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT {TOP}""",
        _p(start, end, excluded))
    return [{"label": mask_text(r["label"], 80), "n": r["n"]} for r in rows]


def read_latest_signups(con, now, excluded) -> list[dict]:
    """The latest 10 new accounts (whatever the range; no guests, no deleted accounts): time, masked email, method,
    sign-up source and the platform of the person's first event on their first day. Read straight from "User", newest
    first. `[{at, masked_email, method, source, platform}]`."""
    rows = _rows(
        con,
        f"""SELECT {utc_iso('u."createdAt"')} AS at, {EMAIL_PARTS},
            EXISTS (SELECT 1 FROM "User" p WHERE p.id = u.id AND p."passwordHash" IS NOT NULL) AS has_password,
            EXISTS (SELECT 1 FROM "UserIdentity" i WHERE i."userId" = u.id AND i.provider = 'GOOGLE') AS has_google,
            EXISTS (SELECT 1 FROM "UserIdentity" i WHERE i."userId" = u.id AND i.provider = 'APPLE') AS has_apple,
            u."signupSource" AS source,
            (SELECT a.platform FROM {ACTIVITY_VIEW} a
              WHERE a.user_id = u.id AND a.event_at >= u."createdAt" AND a.event_at < u."createdAt" + interval '1 day'
              ORDER BY a.event_at LIMIT 1) AS platform
       FROM "User" u
      WHERE u."createdAt" < $until AND u."createdAt" >= $since AND u."deletedAt" IS NULL
        AND left(u.id, 6) <> 'guest_' AND u.email NOT LIKE '%@anonymous.bookkr.local'
        AND {live.not_excluded('u.id')}
      ORDER BY u."createdAt" DESC LIMIT {LATEST}""",
        {"since": now - LATEST_LOOKBACK, "until": now + timedelta(minutes=5), "excluded": excluded})
    return [{"at": r["at"], "masked_email": mask_email(f"{r['email_first']}@{r['email_domain']}")
             if r["email_first"] and r["email_domain"] else None,
             "method": _method(r), "source": mask_text(r["source"], 60), "platform": r["platform"]} for r in rows]


# ---- Activity and retention ----

def read_returning(con, start, end, excluded) -> dict:
    """Of the people who used Bookkr in the window, how many did so on a later IST day than the first day they ever
    used it. `{"accounts": {active, came_back}, "guests": {...}}`."""
    rows = _rows(
        con,
        f"""WITH active AS (
       SELECT user_id, max({ist_day('event_at')}) AS last_day
         FROM {ACTIVITY_VIEW}
        WHERE {live.in_window('event_at')} AND {_is_engagement()} AND {live.not_excluded('user_id')}
        GROUP BY 1
     )
     SELECT {_is_guest('a.user_id')} AS guest, count(*)::int AS active,
            count(*) FILTER (WHERE a.last_day > (
              SELECT min({ist_day('f.event_at')}) FROM {ACTIVITY_VIEW} f
               WHERE f.user_id = a.user_id AND {_is_engagement('f.')}))::int AS came_back
       FROM active a GROUP BY 1""",
        _p(start, end, excluded))
    return _by_audience(rows, {"active": 0, "came_back": 0})


def read_stayed(con, start, end, excluded) -> dict:
    """Of the people active in the period of the same length before the window, how many were active again in it.
    `{"accounts": {cohort, stayed}, "guests": {...}}`."""
    rows = _rows(
        con,
        f"""WITH cohort AS (
       SELECT DISTINCT user_id FROM {ACTIVITY_VIEW}
        WHERE event_at >= $cohort_from AND event_at < $start AND {_is_activity()} AND {live.not_excluded('user_id')}
     )
     SELECT {_is_guest('c.user_id')} AS guest, count(*)::int AS cohort,
            count(*) FILTER (WHERE EXISTS (
              SELECT 1 FROM {ACTIVITY_VIEW} n
               WHERE n.user_id = c.user_id AND n.event_at >= $start AND n.event_at < $end AND {_is_activity('n.')}))::int AS stayed
       FROM cohort c GROUP BY 1""",
        _p(start, end, excluded, cohort_from=start - (end - start)))
    return _by_audience(rows, {"cohort": 0, "stayed": 0})


def read_daily_active(con, start, end, excluded) -> list[dict]:
    """Distinct people active per IST day, zeros included: accounts and guests, each also on the web and in the app.
    `[{day, accounts, guests, web, app, accounts_web, accounts_app, guests_web, guests_app}]` (web/app: everyone)."""
    def distinct(guest, platform):
        cond = [f"{'' if guest else 'NOT '}({_is_guest('user_id')})"]
        if platform == "web":
            cond.append("platform = 'web'")
        elif platform == "app":
            cond.append(f"platform IN {APP_PLATFORMS}")
        return f"count(DISTINCT user_id) FILTER (WHERE {' AND '.join(cond)})::int"

    rows = _rows(
        con,
        f"""WITH {_DAYS},
     d AS (
       SELECT {ist_day('event_at')} AS day,
              {distinct(False, None)} AS accounts, {distinct(True, None)} AS guests,
              {distinct(False, 'web')} AS accounts_web, {distinct(False, 'app')} AS accounts_app,
              {distinct(True, 'web')} AS guests_web, {distinct(True, 'app')} AS guests_app,
              count(DISTINCT user_id) FILTER (WHERE platform = 'web')::int AS web,
              count(DISTINCT user_id) FILTER (WHERE platform IN {APP_PLATFORMS})::int AS app
         FROM {ACTIVITY_VIEW}
        WHERE {live.in_window('event_at')} AND {_is_activity()} AND {live.not_excluded('user_id')}
        GROUP BY 1)
     SELECT to_char(days.day, 'YYYY-MM-DD') AS day, coalesce(d.accounts, 0) AS accounts, coalesce(d.guests, 0) AS guests,
            coalesce(d.web, 0) AS web, coalesce(d.app, 0) AS app,
            coalesce(d.accounts_web, 0) AS accounts_web, coalesce(d.accounts_app, 0) AS accounts_app,
            coalesce(d.guests_web, 0) AS guests_web, coalesce(d.guests_app, 0) AS guests_app
       FROM days LEFT JOIN d ON d.day = days.day ORDER BY days.day""",
        _p(start, end, excluded))
    return [dict(r) for r in rows]


# Retention is about accounts (a guest id is one browser), over the last 8 weeks, whatever the range: it is read
# when its section is opened. "Active" is the one definition used everywhere: any event a person caused.
_HISTOGRAM = [("1 day", 1, 1), ("2 days", 2, 2), ("3–5 days", 3, 5), ("6–10 days", 6, 10), ("11+ days", 11, None)]


def read_retention(con, now, excluded) -> dict:
    """`{came_back_7d_pct, came_back_30d_pct, cohorts: [{week, size, w1..w7}]}` (read_retention_days has the rest).
    `week` is the Monday of the sign-up week (IST); `wN` is the share of that week's new accounts active in the Nth
    week after it (None until that week is over)."""
    since = now - timedelta(days=LOOKBACK_DAYS)
    p = {"since": since, "until": now + timedelta(minutes=5), "excluded": excluded, "today": (now + timedelta(hours=5, minutes=30)).date()}
    new = f"""new AS (
       SELECT a.user_id, {ist_day('a.created_at')} AS day
         FROM ops.accounts_created($since::timestamp, $until::timestamp) a WHERE {live.not_excluded('a.user_id')}
     ), act AS (
       SELECT n.user_id, n.day AS first_day, {ist_day('v.event_at')} AS day
         FROM new n JOIN {ACTIVITY_VIEW} v ON v.user_id = n.user_id
        WHERE v.event_at >= $since AND {_is_activity('v.')}
        GROUP BY 1, 2, 3
     )"""
    # a new account's own sign-up day isn't coming back
    back = _one(
        con,
        f"""WITH {new}, r AS (
       SELECT n.day, coalesce(bool_or(a.day > n.day AND a.day <= n.day + 7), false) AS r7,
              coalesce(bool_or(a.day > n.day AND a.day <= n.day + 30), false) AS r30
         FROM new n LEFT JOIN act a ON a.user_id = n.user_id GROUP BY n.user_id, n.day
     )
     SELECT count(*) FILTER (WHERE day <= $today - 7)::int AS base7,
            count(*) FILTER (WHERE day <= $today - 7 AND r7)::int AS back7,
            count(*) FILTER (WHERE day <= $today - 30)::int AS base30,
            count(*) FILTER (WHERE day <= $today - 30 AND r30)::int AS back30
       FROM r""", p) or {}
    cohort_rows = _rows(
        con,
        f"""WITH {new}, sz AS (
       SELECT date_trunc('week', day::timestamp)::date AS wk, count(DISTINCT user_id)::int AS size FROM new GROUP BY 1
     )
     SELECT to_char(sz.wk, 'YYYY-MM-DD') AS week, sz.size,
            ((date_trunc('week', a.day::timestamp)::date - sz.wk) / 7)::int AS k,
            count(DISTINCT a.user_id)::int AS users
       FROM new n JOIN sz ON sz.wk = date_trunc('week', n.day::timestamp)::date
       LEFT JOIN act a ON a.user_id = n.user_id AND a.day >= n.day
      GROUP BY sz.wk, sz.size, 3 ORDER BY sz.wk DESC, 3""", p)
    def pct(num, den):
        return round(100 * (num or 0) / den, 1) if den else None

    cohorts: dict[str, dict] = {}
    for r in cohort_rows:
        c = cohorts.setdefault(r["week"], {"week": r["week"], "size": r["size"]})
        if r["k"] is not None and r["k"] >= 1:
            c[f"w{r['k']}"] = pct(r["users"], r["size"])
    today = p["today"]
    out = []
    for week, c in list(cohorts.items())[:COHORT_WEEKS]:
        elapsed = (today - timedelta(days=today.weekday()) - date.fromisoformat(week)).days // 7
        out.append({"week": week, "size": c["size"],
                    **{f"w{k}": (c.get(f"w{k}", 0.0) if k < elapsed else None) for k in range(1, COHORT_WEEKS)}})
    return {"came_back_7d_pct": pct(back.get("back7"), back.get("base7")), "came_back_7d_base": back.get("base7", 0),
            "came_back_30d_pct": pct(back.get("back30"), back.get("base30")), "came_back_30d_base": back.get("base30", 0),
            "cohorts": out}


def read_retention_days(con, now, excluded) -> dict:
    """`{median_gap_days, days_active_histogram: [{label, users}]}`: accounts active in the last 8 weeks (their own
    connection: independent of the cohorts)."""
    since = now - timedelta(days=LOOKBACK_DAYS)
    p = {"since": since, "excluded": excluded}
    gaps = _one(
        con,
        f"""WITH d AS (
       SELECT user_id, {ist_day('event_at')} AS day FROM {ACTIVITY_VIEW}
        WHERE event_at >= $since AND {_is_activity()} AND NOT ({_is_guest('user_id')}) AND {live.not_excluded('user_id')}
        GROUP BY 1, 2
     ), g AS (SELECT day - lag(day) OVER (PARTITION BY user_id ORDER BY day) AS gap FROM d)
     SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY gap) AS median_gap FROM g WHERE gap IS NOT NULL""", p) or {}
    hist = _rows(
        con,
        f"""WITH d AS (
       SELECT user_id, count(DISTINCT {ist_day('event_at')})::int AS days FROM {ACTIVITY_VIEW}
        WHERE event_at >= $since AND {_is_activity()} AND NOT ({_is_guest('user_id')}) AND {live.not_excluded('user_id')}
        GROUP BY 1)
     SELECT days, count(*)::int AS users FROM d GROUP BY 1""", p)

    counts = {r["days"]: r["users"] for r in hist}
    histogram = [{"label": label, "users": sum(u for d, u in counts.items() if d >= lo and (hi is None or d <= hi))}
                 for label, lo, hi in _HISTOGRAM]
    gap = gaps.get("median_gap")
    return {"median_gap_days": None if gap is None else round(float(gap), 1), "days_active_histogram": histogram}


# ---- Behaviour (chat based) ----

_BUCKETS = [("1st chat", 1, 1), ("2nd chat", 2, 2), ("3rd–5th chat", 3, 5), ("6th+ chat", 6, None)]


def read_behaviour(con, start, end, excluded) -> dict:
    """`{by_chat_number: [{label, chats, searched_pct, booked_pct}], top_users: [{id, id_short, chats, bookings: {flights, hotels}}]}`.
    Chats started in the window (excluded accounts left out, guests too), numbered by the person's chat order of all
    time. Searched: the chat ran a flight or hotel search; booked: a confirmed flight or hotel came from it. Top
    users: most chats in the window, with their confirmed flights and hotels in it (never summed)."""
    p = _p(start, end, excluded)
    flights, hotels = PRODUCTS["flights"], PRODUCTS["hotels"]
    rows = _rows(
        con,
        f"""WITH w AS (
       SELECT c.id, c."userId" AS user_id FROM "ChatSession" c
        WHERE {live.in_window('c."createdAt"')} AND {live.not_excluded('c."userId"')} AND NOT ({_is_guest('c."userId"')})
     ), n AS (
       SELECT w.id, (SELECT count(*) FROM "ChatSession" o
                      WHERE o."userId" = w.user_id AND o."createdAt" <= (SELECT "createdAt" FROM "ChatSession" WHERE id = w.id))::int AS nth,
              EXISTS (SELECT 1 FROM "FlightSearchRequest" s WHERE s."chatSessionId" = w.id)
                OR EXISTS (SELECT 1 FROM "HotelSearchRequest" s WHERE s."chatSessionId" = w.id) AS searched,
              EXISTS (SELECT 1 FROM {flights['table']} b WHERE b."chatSessionId" = w.id AND {flights['confirmed']})
                OR EXISTS (SELECT 1 FROM {hotels['table']} b WHERE b."chatSessionId" = w.id AND {hotels['confirmed']}) AS booked
         FROM w
     )
     SELECT nth, count(*)::int AS chats, count(*) FILTER (WHERE searched)::int AS searched,
            count(*) FILTER (WHERE booked)::int AS booked
       FROM n GROUP BY 1""", p)
    by = {r["nth"]: r for r in rows}
    buckets = []
    for label, lo, hi in _BUCKETS:
        sel = [r for k, r in by.items() if k >= lo and (hi is None or k <= hi)]
        chats = sum(r["chats"] for r in sel)
        buckets.append({"label": label, "chats": chats,
                        "searched_pct": round(100 * sum(r["searched"] for r in sel) / chats, 1) if chats else None,
                        "booked_pct": round(100 * sum(r["booked"] for r in sel) / chats, 1) if chats else None})
    top = _rows(
        con,
        f"""SELECT t.user_id AS id, left(t.user_id, 8) AS id_short, t.chats,
            (SELECT count(*) FROM {flights['table']} b WHERE b."userId" = t.user_id AND {flights['confirmed']}
                 AND {live.in_window('b."createdAt"')})::int AS flights,
            (SELECT count(*) FROM {hotels['table']} b WHERE b."userId" = t.user_id AND {hotels['confirmed']}
                 AND {live.in_window('b."createdAt"')})::int AS hotels
       FROM (SELECT c."userId" AS user_id, count(*)::int AS chats FROM "ChatSession" c
              WHERE {live.in_window('c."createdAt"')} AND {live.not_excluded('c."userId"')}
                AND NOT ({_is_guest('c."userId"')})
              GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT {TOP_USERS}) t
      ORDER BY t.chats DESC, t.user_id""", p)
    return {"by_chat_number": buckets,
            "top_users": [{"id": r["id"], "id_short": r["id_short"], "chats": r["chats"],
                           "bookings": {"flights": r["flights"], "hotels": r["hotels"]}} for r in top]}


# ---- Wallet and referrals ----

def read_outstanding(con, now, excluded) -> dict:
    """Wallet credit customers can spend now, in rupees: `{any, flights, hotels, wallets}` (wallets with a balance)."""
    r = _one(
        con,
        f"""SELECT coalesce(sum(coalesce("anyBalance", 0)), 0) / 100.0 AS any,
            coalesce(sum(coalesce("flightBalance", 0)), 0) / 100.0 AS flights,
            coalesce(sum(coalesce("hotelBalance", 0)), 0) / 100.0 AS hotels,
            count(*) FILTER (WHERE coalesce("anyBalance", 0) + coalesce("flightBalance", 0) + coalesce("hotelBalance", 0) > 0)::int AS wallets
       FROM "Wallet" WHERE {live.not_excluded('"userId"')}""",
        {"excluded": excluded}) or {}
    return {"any": rupees(r.get("any")), "flights": rupees(r.get("flights")), "hotels": rupees(r.get("hotels")),
            "wallets": r.get("wallets", 0)}


def read_vouchers(con, start, end, excluded) -> dict:
    """Launch vouchers credited in the window: `{granted, inr}`."""
    r = _one(
        con,
        f"""SELECT count(*)::int AS n, coalesce(sum(e.amount), 0) / 100.0 AS inr
       FROM "WalletEntry" e JOIN "Wallet" w ON w.id = e."walletId"
      WHERE e.kind = 'CREDIT' AND e."referenceType" = 'LAUNCH_VOUCHER'
        AND {live.in_window('e."createdAt"')} AND {live.not_excluded('w."userId"')}""",
        _p(start, end, excluded)) or {}
    return {"granted": r.get("n", 0), "inr": rupees(r.get("inr"))}


def read_voucher_holders(con, now, excluded) -> dict:
    """Wallets that were ever given a launch voucher: how many have spent from the wallet (used) and how many not
    yet (unused)."""
    r = _one(
        con,
        f"""WITH holders AS (
       SELECT DISTINCT e."walletId" FROM "WalletEntry" e JOIN "Wallet" w ON w.id = e."walletId"
        WHERE e.kind = 'CREDIT' AND e."referenceType" = 'LAUNCH_VOUCHER' AND {live.not_excluded('w."userId"')}
     )
     SELECT count(*) FILTER (WHERE spent)::int AS used, count(*) FILTER (WHERE NOT spent)::int AS unused
       FROM (SELECT EXISTS (SELECT 1 FROM "WalletEntry" d WHERE d."walletId" = h."walletId"
                             AND d.kind = 'DEBIT' AND d.status = 'SPENT') AS spent FROM holders h) s""",
        {"excluded": excluded}) or {}
    return {"used": r.get("used", 0), "unused": r.get("unused", 0)}


def read_wallet_spent(con, start, end, excluded) -> dict:
    """Wallet money spent in the window (debits that were spent, not released): `{inr}`."""
    r = _one(
        con,
        f"""SELECT coalesce(sum(e.amount), 0) / 100.0 AS inr
       FROM "WalletEntry" e JOIN "Wallet" w ON w.id = e."walletId"
      WHERE e.kind = 'DEBIT' AND e.status = 'SPENT'
        AND {live.in_window('e."createdAt"')} AND {live.not_excluded('w."userId"')}""",
        _p(start, end, excluded)) or {}
    return {"inr": rupees(r.get("inr"))}


def read_entries_by_kind(con, start, end, excluded) -> list[dict]:
    """Credits and spent debits of the window by what they were for (`referenceType`). `[{kind, credits_inr, debits_inr}]`."""
    rows = _rows(
        con,
        f"""SELECT coalesce(e."referenceType"::text, 'other') AS kind,
            coalesce(sum(e.amount) FILTER (WHERE e.kind = 'CREDIT'), 0) / 100.0 AS credits_inr,
            coalesce(sum(e.amount) FILTER (WHERE e.kind = 'DEBIT' AND e.status = 'SPENT'), 0) / 100.0 AS debits_inr
       FROM "WalletEntry" e JOIN "Wallet" w ON w.id = e."walletId"
      WHERE {live.in_window('e."createdAt"')} AND {live.not_excluded('w."userId"')}
      GROUP BY 1 ORDER BY 2 DESC, 3 DESC, 1""",
        _p(start, end, excluded))
    return [{"kind": r["kind"], "credits_inr": rupees(r["credits_inr"]), "debits_inr": rupees(r["debits_inr"])} for r in rows]


def read_referrals(con, start, end, excluded) -> dict:
    """Refer & earn in the window. `given`: a friend entered someone's referral code (one row per friend, ever).
    `availed`: that friend's booking went through, which is when the referrer is paid; it belongs to the moment of
    the reward. A referral drops out when either side is an excluded account."""
    r = _one(
        con,
        f"""SELECT count(*) FILTER (WHERE {live.in_window()})::int AS given,
            count(*) FILTER (WHERE status = 'REWARDED' AND {live.in_window('"rewardedAt"')})::int AS availed
       FROM "Referral"
      WHERE {live.not_excluded('"referrerUserId"')} AND {live.not_excluded('"refereeUserId"')}""",
        _p(start, end, excluded)) or {}
    return {"given": r.get("given", 0), "availed": r.get("availed", 0)}
