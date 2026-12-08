"""Funnel (spec §5.8): where chats convert or stall, read live for the chats created in the window.

Ports the synced copy's `session_facts` (transform.py: stages, journey type, trip-planning steps, effort) and
ops_api.py's checkout steps to production tables. Booked = a confirmed flight (BOOKED/TICKETED) or hotel (CONFIRMED)
made from the chat; the copy counted flight BOOKED only. Booking attempted = any flight or hotel booking row of the chat.

Per-chat facts are grouped aggregates joined on the chat id, never per-row subqueries. Nothing personal is read: of the
JSON columns only named sub-keys are read (card type, flow status and phase, trip type, intent origin/destination,
panel card types, checkout step/product/attempt), and no text. A chat belongs to its creator; chats of excluded
accounts are left out."""
from __future__ import annotations

from typing import Callable, TypeVar

import psycopg

from .. import db, live
from ..transform import JOURNEY_SQL, RESULT_CARDS, RESULT_PANELS, STAGES
from . import utc_iso
from .bookings import PRODUCTS
from .chat import LIST_LIMIT, list_page
from .demand import read_demand_numbers

T = TypeVar("T")

JOURNEYS = ("one_way", "round_trip", "flight_hotel", "hotel", "trip_plan", "unclear")
STAGE_LABELS = dict(STAGES)
BOOKED = max(STAGE_LABELS)


def _quoted(values) -> str:
    return ", ".join(f"'{v}'" for v in values)


# The furthest stage a chat reached (transform.py's stage_level), booked widened to a confirmed flight or hotel.
STAGE_SQL = """CASE WHEN b.booked THEN 7
                    WHEN b.n_booking_attempts > 0 THEN 6
                    WHEN b.has_results THEN 5
                    WHEN b.n_flight_searches + b.n_hotel_searches > 0 THEN 4
                    WHEN b.has_intent_card OR b.flight_state_status = 'intent_ready'
                         OR b.multi_city_phase IS NOT NULL THEN 3
                    WHEN b.n_user_msgs > 0 THEN 2 ELSE 1 END"""

# Card JSON is read for its `type` only when it is small. Results cards hold whole result lists, so 30 days of message
# metadata is about 3 GB and panel cards about 0.5 GB: far too much to read within the 8 s limit. Message metadata or
# panel cards of BIG bytes or more (as stored, compressed) are counted as results without being read. Checked against
# the exact types on production (Dec 2026, chats of one day and of the day before): every big panel held results;
# results shown came out 209 instead of 207 and 51 instead of 50 (a few big messages have no card); plan cards were
# exact (they, intent and dates cards are all under 8 KB). A big panel is not counted as a trip-plan panel: in the 30
# days to 8 Dec 2026, 77 of 2,817 big panels held one, and every one of those chats was a trip plan with plan ideas
# shown anyway (from its message cards, flow or intent), so no count changed; reading big panels would take far
# over 2 s at 92 days. pg_column_size reads only the stored size, never the value; it is NULL for NULL, so the size
# test comes first and NULL JSON stays "no card".
BIG = 8000
LARGE = "large"  # the card type given to metadata of BIG bytes or more
# A chat's panel cards, read for their types unless they are BIG. (Not a LATERAL join: the planner may memoize it on
# the whole panelCards value, which reads every one of them.)
_PANEL = ("""jsonb_array_elements(CASE WHEN jsonb_typeof(c."panelCards") = 'array' """
          """THEN c."panelCards" ELSE '[]'::jsonb END) pc""")
_PANEL_BIG = f"""pg_column_size(c."panelCards") >= {BIG}"""
PANEL_RESULTS = (f"""CASE WHEN {_PANEL_BIG} THEN TRUE ELSE EXISTS (SELECT 1 FROM {_PANEL} """
                 f"""WHERE pc->>'type' IN ({_quoted(RESULT_PANELS)})) END""")
PANEL_PLAN = (f"""CASE WHEN {_PANEL_BIG} THEN FALSE ELSE EXISTS (SELECT 1 FROM {_PANEL} """
              """WHERE pc->>'type' = 'trip_plan_options') END""")
CARD_TYPE = f"""CASE WHEN pg_column_size(metadata) >= {BIG} THEN '{LARGE}' ELSE metadata->'card'->>'type' END"""
_IN_CHATS = '"chatSessionId" IN (SELECT id FROM win)'


def _facts() -> str:
    """CTEs (the text after WITH) ending in `facts`: one row per chat created in [$start, $end) whose creator is not
    excluded, with transform.py's session_facts columns, `journey` and `stage`. Binds $start, $end, $excluded."""
    return f"""win AS (
        SELECT c.id, c."userId" AS user_id, c."createdAt" AS created,
               {PANEL_RESULTS} AS panel_results, {PANEL_PLAN} AS panel_plan
          FROM "ChatSession" c
         WHERE {live.in_window('c."createdAt"')} AND {live.not_excluded('c."userId"')}
     ),
     f_search AS (SELECT "chatSessionId" AS id, count(*)::int AS n, min("createdAt") AS first_at,
                         bool_or("isRoundTrip") AS round_trip
                    FROM "FlightSearchRequest" WHERE {_IN_CHATS} GROUP BY 1),
     h_search AS (SELECT "chatSessionId" AS id, count(*)::int AS n, min("createdAt") AS first_at
                    FROM "HotelSearchRequest" WHERE {_IN_CHATS} GROUP BY 1),
     msg AS (SELECT id, count(*) FILTER (WHERE role = 'USER')::int AS user_msgs, min(at) AS first_at,
                    count(*) FILTER (WHERE kind = 'shared_failure')::int AS failure_msgs,
                    bool_or(card = 'intent_confirmation') AS intent_card,
                    bool_or(card IN ({_quoted([*RESULT_CARDS, LARGE])})) AS result_card,
                    bool_or(card = 'itinerary_options') AS plan_card,
                    bool_or(card = 'itinerary_dates') AS plan_dates_card
               FROM (SELECT "chatSessionId" AS id, role::text AS role, kind, "createdAt" AS at, {CARD_TYPE} AS card
                       FROM "Message" WHERE {_IN_CHATS} AND "deletedAt" IS NULL) x
              GROUP BY 1),
     intent AS (SELECT id, bool_or(hotel) AS hotel, bool_or(flight) AS flight, bool_or(plan) AS plan
                  FROM (SELECT "chatSessionId" AS id, "intentType"::text = 'hotel_search' AS hotel,
                               "intentType"::text = 'flight_search'
                                 OR ("intentType"::text = 'travel_intent' AND parameters->>'origin' IS NOT NULL
                                     AND parameters->>'destination' IS NOT NULL) AS flight,
                               "intentType"::text = 'multi_city_trip_planning' AS plan
                          FROM "ExtractedIntent" WHERE {_IN_CHATS} AND "deletedAt" IS NULL
                        OFFSET 0) x  -- grouped as three booleans, so a scan in table order beats the index
                 GROUP BY 1),
     bkg AS (SELECT id, count(*)::int AS attempts, bool_or(ok) AS booked
               FROM (SELECT "chatSessionId" AS id, {PRODUCTS['flights']['confirmed']} AS ok
                       FROM "FlightBooking" WHERE {_IN_CHATS}
                     UNION ALL
                     SELECT "chatSessionId", {PRODUCTS['hotels']['confirmed']}
                       FROM "HotelBookingState" WHERE {_IN_CHATS}) x
              GROUP BY 1),
     b AS (
        SELECT w.id, w.user_id, w.created,
               coalesce(f."currentFlow"::text, 'none') AS current_flow,
               f."flightState"->>'status' AS flight_state_status,
               f."multiCityState"->>'phase' AS multi_city_phase,
               f."travelIntent"->>'tripType' AS intent_trip_type,
               coalesce(m.user_msgs, 0) AS n_user_msgs, m.first_at AS first_msg_at,
               coalesce(m.failure_msgs, 0) AS n_failure_msgs,
               coalesce(m.intent_card, false) AS has_intent_card,
               coalesce(m.result_card, false) OR w.panel_results AS has_results,
               coalesce(m.plan_card, false) OR coalesce(m.plan_dates_card, false) OR coalesce(it.plan, false)
                 OR f."currentFlow"::text IS NOT DISTINCT FROM 'multi_city' OR w.panel_plan AS is_trip_plan,
               coalesce(m.plan_card, false) OR w.panel_plan AS plan_shown,
               coalesce(m.plan_dates_card, false)
                 OR coalesce(f."multiCityState"->>'phase' IN ('dates_generated', 'flights_shown'), false)
                 AS plan_dates_picked,
               coalesce(fs.round_trip, false) AS any_round_trip_search,
               coalesce(it.hotel, false) AS has_hotel_intent, coalesce(it.flight, false) AS has_flight_intent,
               coalesce(fs.n, 0) AS n_flight_searches, coalesce(hs.n, 0) AS n_hotel_searches,
               least(fs.first_at, hs.first_at) AS first_search_at,
               coalesce(bk.attempts, 0) AS n_booking_attempts, coalesce(bk.booked, false) AS booked
          FROM win w
          LEFT JOIN "UnifiedChatFlowState" f ON f."chatSessionId" = w.id
          LEFT JOIN msg m ON m.id = w.id
          LEFT JOIN f_search fs ON fs.id = w.id
          LEFT JOIN h_search hs ON hs.id = w.id
          LEFT JOIN intent it ON it.id = w.id
          LEFT JOIN bkg bk ON bk.id = w.id
     ),
     facts AS (SELECT b.*, {JOURNEY_SQL.strip()} AS journey, {STAGE_SQL} AS stage FROM b)"""


TOO_SLOW_TWICE = "Took too long to read, twice (over 8 s each time)."


def _once_more_if_slow(con, read: Callable[[], T]) -> T:
    """`read()` (one statement over the per-chat facts), run once more if it is cancelled at the statement timeout.
    Warm, 92 days take about a second; after a quiet spell Bookkr's database may first have to fetch the message and
    panel JSON from storage, and the cancelled run leaves what it fetched cached, so the second run is quick.

    The retry can hold this request's connection for about 16 s (two 8 s timeouts) out of a pool of a few. That is
    accepted only for the current window's grid (read once per range, then cached, and it warms the cache for the
    other sections) and the stage list (one statement a click). Nothing else retries: not the previous window, not
    effort, planning or checkout."""
    con.execute("SAVEPOINT funnel_facts")
    try:
        return read()
    except psycopg.errors.QueryCanceled:
        con.execute("ROLLBACK TO SAVEPOINT funnel_facts")
    try:
        return read()
    except psycopg.errors.QueryCanceled as e:
        raise live.SectionError(TOO_SLOW_TWICE) from e


def _params(start, end, excluded, **more) -> dict:
    return {"start": start, "end": end, "excluded": excluded, **more}


def _journey_test(journey: str | None, column: str = "journey") -> str:
    if journey is not None and journey not in JOURNEYS:
        raise ValueError(f"unknown journey: {journey!r}")
    return f" AND {column} = $journey" if journey else ""


def _pct(part, whole) -> float | None:
    return round(100 * part / whole, 1) if whole else None


# ---- the page: headline, stages, journeys ----

def read_headline(con, start, end, excluded) -> dict:
    """`{chats, flight_searches, hotel_searches, bookings_per_100: {flights, hotels}}`: chats started, searches made
    and confirmed bookings per 100 searches (readers/demand.py; flights and hotels apart, None with no searches)."""
    chats = db.one(con, f"""SELECT count(*)::int AS n FROM "ChatSession"
      WHERE {live.in_window()} AND {live.not_excluded('"userId"')}""", _params(start, end, excluded))
    d = read_demand_numbers(con, start, end, excluded)
    return {"chats": chats["n"] if chats else 0, "flight_searches": d["flight_searches"],
            "hotel_searches": d["hotel_searches"],
            "bookings_per_100": {"flights": d["flights_per_100"], "hotels": d["hotels_per_100"]}}


def read_grid(con, start, end, excluded) -> list[dict]:
    """Chats by journey and furthest stage: `[{journey, stage, chats}]`. Stages and the journeys table come from it."""
    sql = f"""WITH {_facts()}
     SELECT journey, stage, count(*)::int AS chats FROM facts GROUP BY 1, 2 ORDER BY 1, 2"""
    rows = _once_more_if_slow(con, lambda: db.rows(con, sql, _params(start, end, excluded)))
    return [{"journey": r["journey"], "stage": r["stage"], "chats": r["chats"]} for r in rows]


def stages_from(grid: list[dict], journey: str | None = None) -> list[dict]:
    """Every stage in order: `[{stage, label, chats, stopped, pct_of_prev, pct_of_start}]`. `chats` reached at least
    the stage (so the counts never rise), `stopped` got no further. The first stage has no pct_of_prev."""
    _journey_test(journey)
    at = {s: 0 for s in STAGE_LABELS}
    for r in grid:
        if journey is None or r["journey"] == journey:
            at[r["stage"]] += r["chats"]
    out, prev, reached = [], None, sum(at.values())
    top = reached
    for stage, label in sorted(STAGE_LABELS.items()):
        out.append({"stage": stage, "label": label, "chats": reached, "stopped": at[stage],
                    "pct_of_prev": None if prev is None else _pct(reached, prev), "pct_of_start": _pct(reached, top)})
        prev, reached = reached, reached - at[stage]
    return out


def journeys_from(grid: list[dict]) -> list[dict]:
    """Every journey, busiest first: `[{journey, chats, booked, booked_pct}]` (booked_pct None with no chats)."""
    chats = {j: 0 for j in JOURNEYS}
    booked = {j: 0 for j in JOURNEYS}
    for r in grid:
        chats[r["journey"]] += r["chats"]
        if r["stage"] == BOOKED:
            booked[r["journey"]] += r["chats"]
    order = sorted(JOURNEYS, key=lambda j: (-chats[j], JOURNEYS.index(j)))
    return [{"journey": j, "chats": chats[j], "booked": booked[j], "booked_pct": _pct(booked[j], chats[j])}
            for j in order]


def read_stage_list(con, start, end, excluded, stage: int, journey: str | None, offset: int) -> dict:
    """One page (50, newest first) of the chats whose furthest stage is `stage` (optionally of one journey):
    `{rows, total}`, rows as readers/chat.py's chat list."""
    if stage not in STAGE_LABELS:
        raise ValueError(f"unknown stage: {stage!r}")
    params = _params(start, end, excluded, stage=stage, offset=offset)
    if journey:
        params["journey"] = journey
    ctes = f"""{_facts()},
     filtered AS (SELECT id, created FROM facts WHERE stage = $stage{_journey_test(journey)})"""
    return _once_more_if_slow(con, lambda: list_page(con, ctes, params))


# ---- sections loaded when opened ----

# Minutes from the first message to the first search, to the second (transform.py's minutes_to_first_search).
_MINUTES = ("(extract(epoch FROM date_trunc('second', f.first_search_at)) "
            "- extract(epoch FROM date_trunc('second', f.first_msg_at))) / 60.0")


def read_effort(con, start, end, excluded, journey: str | None = None) -> dict:
    """Speed and effort: `{chats, avg_user_msgs, median_msgs_to_search, median_minutes_to_search, no_search,
    no_search_pct, unresolved, unresolved_pct, with_failures, with_failures_pct}`. No search = the user wrote but no
    search ran (furthest stage intent or earlier); unresolved = the flow state is still 'unresolved'; failures = an
    assistant failure message (kind shared_failure). Medians are over chats that searched."""
    params = _params(start, end, excluded)
    if journey:
        params["journey"] = journey
    r = db.rows(con, f"""WITH {_facts()},
     before AS (SELECT x."chatSessionId" AS id, count(*)::int AS n
                  FROM "Message" x JOIN facts f ON f.id = x."chatSessionId"
                 WHERE x."deletedAt" IS NULL AND x.role::text = 'USER' AND x."createdAt" < f.first_search_at
                 GROUP BY 1)
     SELECT count(*)::int AS chats, round(avg(f.n_user_msgs), 1) AS avg_user_msgs,
            percentile_cont(0.5) WITHIN GROUP (ORDER BY coalesce(bf.n, 0))
              FILTER (WHERE f.first_search_at IS NOT NULL) AS median_msgs_to_search,
            percentile_cont(0.5) WITHIN GROUP (ORDER BY {_MINUTES})
              FILTER (WHERE {_MINUTES} >= 0) AS median_minutes_to_search,
            count(*) FILTER (WHERE f.n_user_msgs > 0 AND f.stage <= 3)::int AS no_search,
            count(*) FILTER (WHERE f.current_flow = 'unresolved')::int AS unresolved,
            count(*) FILTER (WHERE f.n_failure_msgs > 0)::int AS with_failures
       FROM facts f LEFT JOIN before bf ON bf.id = f.id
      WHERE TRUE{_journey_test(journey, 'f.journey')}""", params)
    r = r[0] if r else {}
    chats = r.get("chats") or 0
    minutes = r.get("median_minutes_to_search")
    out = {"chats": chats, "avg_user_msgs": r.get("avg_user_msgs"),
           "median_msgs_to_search": r.get("median_msgs_to_search"),
           "median_minutes_to_search": None if minutes is None else round(minutes, 1)}
    for k in ("no_search", "unresolved", "with_failures"):
        out[k] = r.get(k) or 0
        out[f"{k}_pct"] = _pct(out[k], chats)
    return out


_SIDE = "CASE WHEN journey = 'trip_plan' THEN 'planned' WHEN journey = 'unclear' THEN 'unclear' ELSE 'direct' END"
_SIDE_ZERO = {"chats": 0, "people": 0, "plan_shown": 0, "dates_picked": 0, "searched": 0, "flight_searched": 0,
              "hotel_searched": 0, "results_shown": 0, "booking_attempted": 0, "booked": 0, "avg_user_msgs": None}
PLAN_STEPS = (("chats", "Asked for a trip plan"), ("plan_shown", "Plan ideas shown"), ("dates_picked", "Dates picked"),
              ("searched", "Flights or hotels searched"), ("booking_attempted", "Booking attempted"),
              ("booked", "Booked"))
DIRECT_STEPS = (("chats", "Searched or asked for flights or hotels"), ("searched", "Flights or hotels searched"),
                ("results_shown", "Results shown"), ("booking_attempted", "Booking attempted"), ("booked", "Booked"))


def read_planning(con, start, end, excluded) -> dict:
    """Trip planning against direct search: `{sides: {planned, direct, unclear}, planned_steps, direct_steps,
    people: {both, planned_only, direct_only}}`. A side is `{chats, people, plan_shown, dates_picked, searched,
    flight_searched, hotel_searched, results_shown, booking_attempted, booked, booked_pct, avg_user_msgs}`; a step
    `{key, label, chats, pct_of_prev}`. Planned = the journey is trip planning; unclear chats are on neither side."""
    rows = db.rows(con, f"""WITH {_facts()},
     people AS (SELECT user_id, bool_or(journey = 'trip_plan') AS planned,
                       bool_or(journey NOT IN ('trip_plan', 'unclear')) AS direct
                  FROM facts GROUP BY 1)
     SELECT {_SIDE} AS side, count(*)::int AS chats, count(DISTINCT user_id)::int AS people,
            count(*) FILTER (WHERE plan_shown)::int AS plan_shown,
            count(*) FILTER (WHERE plan_dates_picked)::int AS dates_picked,
            count(*) FILTER (WHERE n_flight_searches + n_hotel_searches > 0)::int AS searched,
            count(*) FILTER (WHERE n_flight_searches > 0)::int AS flight_searched,
            count(*) FILTER (WHERE n_hotel_searches > 0)::int AS hotel_searched,
            count(*) FILTER (WHERE stage >= 5)::int AS results_shown,
            count(*) FILTER (WHERE stage >= 6)::int AS booking_attempted,
            count(*) FILTER (WHERE stage >= 7)::int AS booked,
            round(avg(n_user_msgs), 1) AS avg_user_msgs,
            (SELECT count(*) FILTER (WHERE planned AND direct) FROM people)::int AS both_ways,
            (SELECT count(*) FILTER (WHERE planned AND NOT direct) FROM people)::int AS planned_only,
            (SELECT count(*) FILTER (WHERE direct AND NOT planned) FROM people)::int AS direct_only
       FROM facts GROUP BY 1""", _params(start, end, excluded))
    sides = {s: dict(_SIDE_ZERO) for s in ("planned", "direct", "unclear")}
    for r in rows:
        sides[r["side"]] = {k: r[k] for k in _SIDE_ZERO}
    for s in sides.values():
        s["booked_pct"] = _pct(s["booked"], s["chats"])
    first = rows[0] if rows else {}

    def steps(side: dict, keys) -> list[dict]:
        out = []
        for i, (key, label) in enumerate(keys):
            out.append({"key": key, "label": label, "chats": side[key],
                        "pct_of_prev": _pct(side[key], side[keys[i - 1][0]]) if i else None})
        return out

    return {"sides": sides, "planned_steps": steps(sides["planned"], PLAN_STEPS),
            "direct_steps": steps(sides["direct"], DIRECT_STEPS),
            "people": {"both": first.get("both_ways", 0), "planned_only": first.get("planned_only", 0),
                       "direct_only": first.get("direct_only", 0)}}


# ---- checkout steps (the app's booking_step events) ----

CHECKOUT_PRODUCTS = ("flight", "hotel")
_EVENTS = ("booking_step_viewed", "booking_step_completed", "payment_checkout_opened")
_EVENT_PRODUCT = "coalesce(properties->>'product', properties->>'kind')"


def _checkout_events() -> str:
    """CTE `e`: the window's checkout events of attempts, one row each, with only named `properties` sub-keys. Events
    with no user are kept (a NULL user is never an excluded one). Binds $start, $end, $excluded."""
    return f"""e AS (
        SELECT "eventName" AS name, "eventAt" AS at, {_EVENT_PRODUCT} AS product,
               properties->>'booking_attempt_id' AS attempt, properties->>'step' AS step,
               coalesce(properties->>'skipped', 'false') = 'true' AS skipped,
               coalesce("chatSessionId", properties->>'chat_session_id') AS chat_id, platform
          FROM "AnalyticsEvent"
         WHERE "eventName" IN ({_quoted(_EVENTS)}) AND {live.in_window('"eventAt"')}
           AND ("userId" IS NULL OR {live.not_excluded('"userId"')})
           AND {_EVENT_PRODUCT} IN ({_quoted(CHECKOUT_PRODUCTS)})
           AND properties->>'booking_attempt_id' IS NOT NULL
     )"""


def read_checkout(con, start, end, excluded) -> dict:
    """Per product (`flight`, `hotel`): `{attempts, chats, payment_opened, confirmed, steps: [{step, viewed,
    completed, skipped, ended_here}]}`. An attempt is a booking_attempt_id. Steps are in the order they usually come in
    an attempt; ended_here counts attempts whose last viewed step was this one. Confirmed = bookings of the product
    confirmed in the window."""
    p = _params(start, end, excluded)
    steps = db.rows(con, f"""WITH {_checkout_events()},
     viewed AS (SELECT product, attempt, step, min(at) AS at FROM e
                 WHERE name = 'booking_step_viewed' GROUP BY 1, 2, 3),
     ranked AS (SELECT product, step, rank() OVER (PARTITION BY product, attempt ORDER BY at) AS pos FROM viewed),
     last AS (SELECT DISTINCT ON (product, attempt) product, step FROM e
               WHERE name = 'booking_step_viewed' ORDER BY product, attempt, at DESC),
     done AS (SELECT product, step, count(DISTINCT attempt)::int AS completed,
                     count(DISTINCT attempt) FILTER (WHERE skipped)::int AS skipped
                FROM e WHERE name = 'booking_step_completed' GROUP BY 1, 2),
     ended AS (SELECT product, step, count(*)::int AS n FROM last GROUP BY 1, 2)
     SELECT r.product, r.step, count(*)::int AS viewed, coalesce(max(d.completed), 0) AS completed,
            coalesce(max(d.skipped), 0) AS skipped, coalesce(max(en.n), 0) AS ended_here
       FROM ranked r LEFT JOIN done d USING (product, step) LEFT JOIN ended en USING (product, step)
      GROUP BY 1, 2 ORDER BY 1, avg(r.pos), 3 DESC, 2""", p)
    totals = db.rows(con, f"""WITH {_checkout_events()},
     t AS (SELECT product, count(DISTINCT attempt) FILTER (WHERE name = 'booking_step_viewed')::int AS attempts,
                  count(DISTINCT chat_id) FILTER (WHERE name = 'booking_step_viewed')::int AS chats,
                  count(DISTINCT attempt) FILTER (WHERE name = 'payment_checkout_opened')::int AS payment_opened
             FROM e GROUP BY 1)
     SELECT p.product, coalesce(t.attempts, 0) AS attempts, coalesce(t.chats, 0) AS chats,
            coalesce(t.payment_opened, 0) AS payment_opened,
            CASE p.product
              WHEN 'flight' THEN (SELECT count(*)::int FROM "FlightBooking" WHERE {PRODUCTS['flights']['confirmed']}
                                    AND {live.in_window()} AND {live.not_excluded('"userId"')})
              ELSE (SELECT count(*)::int FROM "HotelBookingState" WHERE {PRODUCTS['hotels']['confirmed']}
                      AND {live.in_window()} AND {live.not_excluded('"userId"')}) END AS confirmed
       FROM (VALUES ({'), ('.join(f"'{x}'" for x in CHECKOUT_PRODUCTS)})) p(product)
       LEFT JOIN t ON t.product = p.product""", p)
    out = {x: {"attempts": 0, "chats": 0, "payment_opened": 0, "confirmed": 0, "steps": []} for x in CHECKOUT_PRODUCTS}
    for r in totals:
        out[r["product"]].update({k: r[k] for k in ("attempts", "chats", "payment_opened", "confirmed")})
    for r in steps:
        out[r["product"]]["steps"].append({k: r[k] for k in ("step", "viewed", "completed", "skipped", "ended_here")})
    return out


def read_checkout_attempts(con, start, end, excluded, product: str, step: str | None, offset: int) -> dict:
    """One page (50, newest first) of the window's checkout attempts of `product` whose last viewed step was `step`
    (every attempt when None): `{rows: [{started_at, last_step, steps_seen, payment_opened, minutes, platform,
    chat_session_id}], total}`."""
    if product not in CHECKOUT_PRODUCTS:
        raise ValueError(f"unknown product: {product!r}")
    params = _params(start, end, excluded, product=product, offset=offset)
    if step:
        params["step"] = step
    rows = db.rows(con, f"""WITH {_checkout_events()},
     a AS (SELECT attempt, min(at) AS started, max(at) AS last_at, max(chat_id) AS chat_id, max(platform) AS platform,
                  bool_or(name = 'payment_checkout_opened') AS payment_opened,
                  (array_agg(step ORDER BY at DESC) FILTER (WHERE name = 'booking_step_viewed'))[1] AS last_step,
                  count(DISTINCT step) FILTER (WHERE name = 'booking_step_viewed')::int AS steps_seen
             FROM e WHERE product = $product GROUP BY 1),
     picked AS (SELECT * FROM a WHERE last_step IS NOT NULL{' AND last_step = $step' if step else ''})
     SELECT t.total, pg.* FROM (SELECT count(*)::int AS total FROM picked) t
       LEFT JOIN (SELECT started, {utc_iso('started')} AS started_at, last_step, steps_seen, payment_opened,
                         round((extract(epoch FROM last_at - started) / 60)::numeric, 1) AS minutes, platform,
                         chat_id AS chat_session_id
                    FROM picked ORDER BY started DESC, attempt LIMIT {LIST_LIMIT} OFFSET $offset) pg ON TRUE
      ORDER BY pg.started DESC""", params)
    keys = ("started_at", "last_step", "steps_seen", "payment_opened", "minutes", "platform", "chat_session_id")
    return {"rows": [{k: r[k] for k in keys} for r in rows if r["started_at"] is not None],
            "total": rows[0]["total"] if rows else 0}
