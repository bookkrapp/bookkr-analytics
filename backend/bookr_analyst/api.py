"""Bookr Analyst API.

Run (dev):  uvicorn bookr_analyst.api:app --reload --port 8000
Serves the built React app from ../frontend/dist when it exists.
Data lives in Postgres (ANALYST_DATABASE_URL), see db.py.
"""
from __future__ import annotations

import contextvars
import threading
import traceback
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import auth
from .config import PROJECT_ROOT, settings
from .db import connect, is_synced, one, rows

# No /docs, /redoc or /openapi.json: they would sit outside the login (auth.py only guards /api/*)
app = FastAPI(title="Bookr Analyst", docs_url=None, redoc_url=None, openapi_url=None)
auth.install(app)
OFF = int(settings.tz_offset_minutes)

# Login is the Bookkr admin account when BACKEND_URL is set (auth.py); /api/health stays open ------------------


@app.get("/api/health", include_in_schema=False)
def health():
    return {"ok": True}


# Filters --------------------------------------------------------------------

# NOT EXISTS (not a scalar subquery) so Postgres can run it as one hash anti-join instead of a lookup per row
NOT_INTERNAL = "NOT EXISTS (SELECT 1 FROM users u WHERE u.user_id = {alias}.user_id AND u.is_internal)"


def _internal(alias: str, exclude: bool) -> str:
    return NOT_INTERNAL.format(alias=alias) if exclude else "true"


# The date range at the top of every page: ?days=N (7/30/90, 0 = all time) as before, or ?range=today|yesterday|month,
# or ?from=YYYY-MM-DD&to=YYYY-MM-DD (IST calendar days, both included). A middleware keeps these for _window, so every
# endpoint that takes `days` follows them without a new parameter. "Now" is the last sync.
_range_ctx: contextvars.ContextVar[dict] = contextvars.ContextVar("range", default={})
MAX_CUSTOM_DAYS = 366


@app.middleware("http")
async def _range_from_query(request: Request, call_next):
    token = _range_ctx.set({k: request.query_params.get(k) for k in ("range", "from", "to")})
    try:
        return await call_next(request)
    finally:
        _range_ctx.reset(token)


def _ist_midnight_utc(d: date) -> datetime:
    return datetime(d.year, d.month, d.day) - timedelta(minutes=OFF)


def _window(con, days: int) -> dict:
    """The selected range on the real calendar (spec §14): "Today" is today even when the copy is older, so days after
    the last sync read as empty; the page says how far the copy goes (`synced_at`)."""
    synced_at = con.execute("SELECT synced_at FROM sync_meta").fetchone()[0]
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    end = now + timedelta(seconds=1)
    r = _range_ctx.get()
    today = (now + timedelta(minutes=OFF)).date()
    if r.get("from") or r.get("to"):
        try:
            f = date.fromisoformat(r.get("from") or "")
            t = date.fromisoformat(r.get("to") or "")
        except ValueError:
            raise HTTPException(400, "from and to must be YYYY-MM-DD")
        if f > t:
            raise HTTPException(400, "from must be on or before to")
        if (t - f).days + 1 > MAX_CUSTOM_DAYS:
            raise HTTPException(400, f"Pick at most {MAX_CUSTOM_DAYS} days")
        start, stop = _ist_midnight_utc(f), min(_ist_midnight_utc(t + timedelta(days=1)), end)
        return {"start": start, "end": stop, "prev_start": start - (stop - start), "synced_at": synced_at}
    preset = r.get("range")
    if preset == "today":
        start = _ist_midnight_utc(today)
        return {"start": start, "end": end, "prev_start": start - timedelta(days=1), "prev_end": end - timedelta(days=1),
                "synced_at": synced_at}
    if preset == "yesterday":
        start = _ist_midnight_utc(today - timedelta(days=1))
        return {"start": start, "end": start + timedelta(days=1), "prev_start": start - timedelta(days=1),
                "synced_at": synced_at}
    if preset == "month":
        start = _ist_midnight_utc(today.replace(day=1))
        last_month = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
        prev_start = _ist_midnight_utc(last_month)
        return {"start": start, "end": end, "prev_start": prev_start, "prev_end": min(prev_start + (end - start), start),
                "synced_at": synced_at}
    if days and days > 0:
        start = end - timedelta(days=days)
        prev_start = start - timedelta(days=days)
    else:
        first = con.execute("SELECT min(created_at) FROM raw_chat_sessions").fetchone()[0] or end
        start, prev_start = first, None
    return {"start": start, "end": end, "prev_start": prev_start, "synced_at": synced_at}


def _prev(w: dict) -> tuple | None:
    """(start, end) of the period the current one is compared with, or None for all time."""
    if not w.get("prev_start"):
        return None
    return w["prev_start"], w.get("prev_end") or w["start"]


# Meta & sync ----------------------------------------------------------------

_sync_state = {"running": False, "last_error": None, "last_result": None}


@app.get("/api/meta")
def meta():
    try:
        with connect() as con:
            m = one(con, "SELECT * FROM sync_meta", json_cols=("row_counts",))
            internal = one(con, "SELECT count(*) FILTER (WHERE is_internal) AS internal_users, count(*) AS users FROM users")
    except FileNotFoundError:
        m, internal = None, None
    return {"sync": m, "users": internal, "tz_offset_minutes": OFF,
            "internal_rules": {"user_ids": len(settings.internal_user_ids),
                               "email_domains": list(settings.internal_email_domains)},
            "sync_running": _sync_state["running"], "last_sync_error": _sync_state["last_error"]}


def _run_sync_bg():
    from .sync import run_sync
    try:
        _sync_state["last_result"] = run_sync()
        _sync_state["last_error"] = None
    except Exception as e:  # surfaced in /api/meta
        _sync_state["last_error"] = f"{type(e).__name__}: {e}"
        traceback.print_exc()
    finally:
        _sync_state["running"] = False


@app.post("/api/sync")
def trigger_sync():
    if _sync_state["running"]:
        return {"started": False, "reason": "already running"}
    _sync_state["running"] = True
    threading.Thread(target=_run_sync_bg, daemon=True).start()
    return {"started": True}


# Overview -------------------------------------------------------------------

def _kpis(con, start, end, exclude: bool) -> dict:
    p = {"s": start, "e": end}
    return one(con, f"""
        SELECT
          (SELECT count(*) FROM session_facts sf WHERE created_at >= $s AND created_at < $e
              AND (NOT $x OR NOT is_internal)) AS sessions,
          (SELECT count(DISTINCT user_id) FROM messages m WHERE role = 'USER' AND created_at >= $s AND created_at < $e
              AND {_internal('m', exclude)}) AS active_users,
          (SELECT count(*) FROM messages m WHERE role = 'USER' AND created_at >= $s AND created_at < $e
              AND {_internal('m', exclude)}) AS user_messages,
          (SELECT count(*) FROM raw_flight_searches f WHERE created_at >= $s AND created_at < $e
              AND {_internal('f', exclude)}) AS flight_searches,
          (SELECT count(*) FROM raw_hotel_searches h WHERE created_at >= $s AND created_at < $e
              AND {_internal('h', exclude)}) AS hotel_searches,
          (SELECT count(*) FROM booking_ops b WHERE created_at >= $s AND created_at < $e
              AND (NOT $x OR NOT is_internal)) AS booking_attempts,
          (SELECT count(*) FROM booking_ops b WHERE status = 'BOOKED' AND created_at >= $s AND created_at < $e
              AND (NOT $x OR NOT is_internal)) AS bookings,
          (SELECT coalesce(sum(amount_payable), 0) FROM booking_ops b WHERE status = 'BOOKED'
              AND created_at >= $s AND created_at < $e AND (NOT $x OR NOT is_internal)) AS gmv,
          (SELECT count(*) FROM session_facts WHERE n_booked > 0 AND created_at >= $s AND created_at < $e
              AND (NOT $x OR NOT is_internal)) AS sessions_booked,
          (SELECT coalesce(sum(cost_usd), 0) FROM raw_llm_calls l WHERE created_at >= $s AND created_at < $e
              AND {_internal('l', exclude)}) AS llm_cost_usd
    """, {**p, "x": exclude})


@app.get("/api/overview")
def overview(days: int = 30, exclude_internal: bool = True):
    with connect() as con:
        w = _window(con, days)
        cur = _kpis(con, w["start"], w["end"], exclude_internal)
        pw = _prev(w)
        prev = _kpis(con, pw[0], pw[1], exclude_internal) if pw else None
        for k in (cur, prev):
            if k:
                k["conversion_pct"] = round(100 * k["sessions_booked"] / k["sessions"], 1) if k["sessions"] else 0
                k["avg_booking_value"] = round(k["gmv"] / k["bookings"]) if k["bookings"] else 0
        x = exclude_internal
        p = {"s": w["start"], "e": w["end"], "x": x}
        daily = rows(con, f"""
            WITH days AS (
                SELECT CAST(r AS DATE) AS d
                FROM generate_series(date_trunc('day', CAST($s AS TIMESTAMP) + INTERVAL '{OFF} minutes'),
                                     CAST($e AS TIMESTAMP) + INTERVAL '{OFF} minutes', INTERVAL '1 day') t(r)
                WHERE r < CAST($e AS TIMESTAMP) + INTERVAL '{OFF} minutes'),
            s AS (SELECT CAST(created_local AS DATE) d, count(*) n FROM session_facts
                  WHERE created_at >= $s AND created_at < $e AND (NOT $x OR NOT is_internal) GROUP BY 1),
            fs AS (SELECT CAST(created_at + INTERVAL '{OFF} minutes' AS DATE) d, count(*) n FROM raw_flight_searches f
                   WHERE created_at >= $s AND created_at < $e AND {_internal('f', x)} GROUP BY 1),
            hs AS (SELECT CAST(created_at + INTERVAL '{OFF} minutes' AS DATE) d, count(*) n FROM raw_hotel_searches h
                   WHERE created_at >= $s AND created_at < $e AND {_internal('h', x)} GROUP BY 1),
            b AS (SELECT CAST(created_local AS DATE) d, count(*) attempts,
                         count(*) FILTER (WHERE status = 'BOOKED') booked,
                         coalesce(sum(amount_payable) FILTER (WHERE status = 'BOOKED'), 0) gmv
                  FROM booking_ops WHERE created_at >= $s AND created_at < $e AND (NOT $x OR NOT is_internal) GROUP BY 1)
            SELECT days.d AS date, coalesce(s.n, 0) AS sessions, coalesce(fs.n, 0) AS flight_searches,
                   coalesce(hs.n, 0) AS hotel_searches, coalesce(b.attempts, 0) AS booking_attempts,
                   coalesce(b.booked, 0) AS bookings, coalesce(b.gmv, 0) AS gmv
            FROM days LEFT JOIN s USING (d) LEFT JOIN fs USING (d) LEFT JOIN hs USING (d) LEFT JOIN b USING (d)
            ORDER BY 1
        """, p)
        routes = rows(con, f"""
            SELECT origin || ' → ' || destination AS route, count(*) AS searches, count(DISTINCT user_id) AS users
            FROM raw_flight_searches f WHERE created_at >= $s AND created_at < $e AND {_internal('f', x)}
            GROUP BY 1 ORDER BY 2 DESC LIMIT 8""", {"s": w["start"], "e": w["end"]})
        hotels = rows(con, f"""
            SELECT trim(split_part(destination_name, ',', 1)) AS destination, count(*) AS searches,
                   round(avg(CAST(check_out_date AS DATE) - CAST(check_in_date AS DATE)), 1) AS avg_nights,
                   round(avg(adults), 1) AS avg_adults
            FROM raw_hotel_searches h WHERE created_at >= $s AND created_at < $e AND {_internal('h', x)}
            GROUP BY 1 ORDER BY 2 DESC LIMIT 8""", {"s": w["start"], "e": w["end"]})
        ops = one(con, """
            SELECT count(*) FILTER (WHERE severity = 'critical') AS critical,
                   count(*) FILTER (WHERE severity = 'warning') AS warning,
                   coalesce(sum(amount_payable) FILTER (WHERE severity = 'critical'), 0) AS money_at_risk
            FROM booking_ops WHERE (NOT $x OR NOT is_internal)""", {"x": x})
    return {"window": {k: (v.isoformat() if v else None) for k, v in w.items()},
            "kpis": cur, "previous": prev, "daily": daily, "top_routes": routes,
            "top_hotel_destinations": hotels, "ops": ops}


# Funnel ---------------------------------------------------------------------

JOURNEYS = ("one_way", "round_trip", "flight_hotel", "hotel", "trip_plan", "unclear")


def _need_journeys(con, column: str = "journey_type") -> None:
    """New session_facts columns arrive with the next sync. Until then, say so plainly instead of a SQL error."""
    if not con.execute("""SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema()
                          AND table_name = 'session_facts' AND column_name = $c""", {"c": column}).fetchone():
        raise HTTPException(409, "The data was synced before this report existed. Press Refresh data once to rebuild it.")


@app.get("/api/funnel")
def funnel(days: int = 30, exclude_internal: bool = True, journey: str | None = None):
    if journey and journey not in JOURNEYS:
        raise HTTPException(400, f"journey must be one of {list(JOURNEYS)}")
    with connect() as con:
        _need_journeys(con)
        w = _window(con, days)
        p = {"s": w["start"], "e": w["end"], "x": exclude_internal, "journey": journey}
        every = "FROM session_facts WHERE created_at >= $s AND created_at < $e AND (NOT $x OR NOT is_internal)"
        base = f"{every} AND ($journey IS NULL OR journey_type = $journey)"
        stages = rows(con, f"""
            SELECT st.level, st.name,
                   (SELECT count(*) {base} AND stage_level >= st.level) AS sessions,
                   (SELECT count(*) {base} AND stage_level = st.level) AS ended_here
            FROM stages st ORDER BY st.level""", p)
        top = stages[0]["sessions"] if stages else 0
        for i, s in enumerate(stages):
            prev_n = stages[i - 1]["sessions"] if i else s["sessions"]
            s["pct_of_start"] = round(100 * s["sessions"] / top, 1) if top else 0
            s["pct_of_prev"] = round(100 * s["sessions"] / prev_n, 1) if prev_n else 0
        by_journey = rows(con, f"""
            SELECT journey_type AS journey, count(*) AS sessions, count(DISTINCT user_id) AS users,
                   count(*) FILTER (WHERE stage_level >= 4) AS searched,
                   count(*) FILTER (WHERE stage_level >= 5) AS results_shown,
                   count(*) FILTER (WHERE stage_level >= 6) AS booking_attempted,
                   count(*) FILTER (WHERE stage_level >= 7) AS booked,
                   round(avg(n_user_msgs), 1) AS avg_user_msgs
            {every} GROUP BY 1 ORDER BY 2 DESC""", p)  # every journey, so the rows stay comparable under a filter
        weekly = rows(con, f"""
            SELECT CAST(date_trunc('week', created_local) AS DATE) AS week, count(*) AS sessions,
                   count(*) FILTER (WHERE stage_level >= 3) AS intent_captured,
                   count(*) FILTER (WHERE stage_level >= 4) AS searched,
                   count(*) FILTER (WHERE stage_level >= 6) AS booking_attempted,
                   count(*) FILTER (WHERE stage_level >= 7) AS booked
            {base} GROUP BY 1 ORDER BY 1""", p)
        ux = one(con, f"""
            SELECT round(avg(n_user_msgs), 1) AS avg_user_msgs_per_session,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY user_msgs_before_search) FILTER (WHERE first_search_at IS NOT NULL) AS median_user_msgs_to_search,
                   round(CAST(percentile_cont(0.5) WITHIN GROUP (ORDER BY minutes_to_first_search)
                              FILTER (WHERE minutes_to_first_search >= 0) AS NUMERIC), 1) AS median_minutes_to_search,
                   round(100.0 * count(*) FILTER (WHERE current_flow = 'unresolved') / nullif(count(*), 0), 1) AS pct_unresolved_flow,
                   round(100.0 * count(*) FILTER (WHERE n_user_msgs > 0 AND stage_level <= 3) / nullif(count(*), 0), 1) AS pct_no_search,
                   count(*) FILTER (WHERE n_failure_msgs > 0) AS sessions_with_failures
            {base}""", p)
    return {"stages": stages, "by_journey": by_journey, "weekly": weekly, "ux": ux}


@app.get("/api/funnel/planning")
def planning(days: int = 30, exclude_internal: bool = True):
    """Trip planning vs direct search: who asked Bookkr to plan a trip, how far they got, and how they convert."""
    with connect() as con:
        _need_journeys(con, "plan_shown")
        w = _window(con, days)
        p = {"s": w["start"], "e": w["end"], "x": exclude_internal}
        every = "FROM session_facts WHERE created_at >= $s AND created_at < $e AND (NOT $x OR NOT is_internal)"
        side = "CASE WHEN journey_type = 'trip_plan' THEN 'planned' WHEN journey_type = 'unclear' THEN 'unclear' ELSE 'direct' END"
        compare = rows(con, f"""
            SELECT {side} AS side, count(*) AS sessions, count(DISTINCT user_id) AS users,
                   count(*) FILTER (WHERE n_flight_searches + n_hotel_searches > 0) AS searched,
                   count(*) FILTER (WHERE n_flight_searches > 0) AS flight_searched,
                   count(*) FILTER (WHERE n_hotel_searches > 0) AS hotel_searched,
                   count(*) FILTER (WHERE stage_level >= 5) AS results_shown,
                   count(*) FILTER (WHERE stage_level >= 6) AS booking_attempted,
                   count(*) FILTER (WHERE stage_level >= 7) AS booked,
                   coalesce(sum(gmv), 0) AS gmv,
                   round(avg(n_user_msgs), 1) AS avg_user_msgs
            {every} GROUP BY 1""", p)
        steps = one(con, f"""
            SELECT count(*) AS asked,
                   count(*) FILTER (WHERE plan_shown) AS plan_shown,
                   count(*) FILTER (WHERE plan_dates_picked) AS dates_picked,
                   count(*) FILTER (WHERE n_flight_searches + n_hotel_searches > 0) AS searched,
                   count(*) FILTER (WHERE stage_level >= 6) AS booking_attempted,
                   count(*) FILTER (WHERE stage_level >= 7) AS booked
            {every} AND journey_type = 'trip_plan'""", p)
        both = one(con, f"""
            SELECT count(*) FILTER (WHERE planned AND direct) AS both,
                   count(*) FILTER (WHERE planned AND NOT direct) AS planned_only,
                   count(*) FILTER (WHERE direct AND NOT planned) AS direct_only
            FROM (SELECT user_id, bool_or(journey_type = 'trip_plan') AS planned,
                         bool_or(journey_type NOT IN ('trip_plan', 'unclear')) AS direct
                  {every} GROUP BY 1) u""", p)
        weekly = rows(con, f"""
            SELECT CAST(date_trunc('week', created_local) AS DATE) AS week,
                   count(*) FILTER (WHERE journey_type = 'trip_plan') AS planned,
                   count(*) FILTER (WHERE journey_type NOT IN ('trip_plan', 'unclear')) AS direct
            {every} GROUP BY 1 ORDER BY 1""", p)
    labels = [("asked", "Asked for a trip plan"), ("plan_shown", "Plan ideas shown"), ("dates_picked", "Dates picked"),
              ("searched", "Flights or hotels searched"), ("booking_attempted", "Booking attempted"), ("booked", "Booked")]
    funnel_steps = [{"key": k, "name": n, "sessions": (steps or {}).get(k, 0)} for k, n in labels]
    return {"compare": compare, "steps": funnel_steps, "users": both, "weekly": weekly}


# Ask (phase 2) --------------------------------------------------------------

@app.get("/api/ask/status")
def ask_status():
    from .friction import judge as J
    return {"llm_enabled": J.llm_enabled(), "provider": J.provider_label(), "model": J.model_name()}


@app.post("/api/ask")
def ask_question(body: dict):
    from . import ask as A
    try:
        return A.ask(str(body.get("question") or ""), body.get("previous") if isinstance(body.get("previous"), dict) else None)
    except A.AskError as e:
        raise HTTPException(400, str(e))


@app.get("/api/ask/history")
def ask_history(limit: int = Query(30, ge=1, le=200)):
    from . import ask as A
    return {"items": A.history(limit)}


@app.get("/api/ask/{ask_id}")
def ask_past(ask_id: int):
    from . import ask as A
    out = A.past(ask_id)
    if not out:
        raise HTTPException(404, "Not found")
    return out


# Booking & payment ops ------------------------------------------------------

@app.get("/api/ops")
def ops(days: int = 0, exclude_internal: bool = True):
    with connect() as con:
        w = _window(con, days)
        p = {"s": w["start"], "e": w["end"], "x": exclude_internal}
        base = "FROM booking_ops WHERE created_at >= $s AND created_at < $e AND (NOT $x OR NOT is_internal)"
        summary = one(con, f"""
            SELECT count(*) AS attempts,
                   count(*) FILTER (WHERE status = 'BOOKED') AS booked,
                   count(*) FILTER (WHERE status = 'FAILED') AS failed,
                   count(*) FILTER (WHERE status LIKE 'PENDING%') AS pending,
                   count(*) FILTER (WHERE severity = 'critical') AS critical,
                   count(*) FILTER (WHERE severity = 'warning') AS warning,
                   coalesce(sum(amount_payable) FILTER (WHERE severity = 'critical'), 0) AS money_at_risk,
                   coalesce(sum(amount_payable) FILTER (WHERE status = 'BOOKED'), 0) AS gmv,
                   round(100.0 * count(*) FILTER (WHERE status = 'BOOKED') / nullif(count(*), 0), 1) AS success_rate
            {base}""", p)
        issues = rows(con, f"""
            SELECT id, created_local, status, payment_status, amount_payable, issue, severity,
                   hours_since_update, origin, destination, airline, provider_booking_id,
                   failure_reason, failure_category, chat_session_id, user_id, has_pnr, ticket_count,
                   confirmation_email_sent_at
            {base} AND severity <> 'ok'
            ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, created_at DESC""", p)
        matrix = rows(con, f"""
            SELECT status, coalesce(payment_status, '—') AS payment_status, count(*) AS bookings,
                   coalesce(sum(amount_payable), 0) AS amount
            {base} GROUP BY 1, 2 ORDER BY 3 DESC""", p)
        failures = rows(con, f"""
            SELECT coalesce(failure_category, 'Unknown') AS category, count(*) AS bookings
            {base} AND status = 'FAILED' GROUP BY 1 ORDER BY 2 DESC""", p)
        daily = rows(con, f"""
            SELECT CAST(created_local AS DATE) AS date,
                   count(*) FILTER (WHERE status = 'BOOKED') AS booked,
                   count(*) FILTER (WHERE status = 'FAILED') AS failed,
                   count(*) FILTER (WHERE status LIKE 'PENDING%') AS pending
            {base} GROUP BY 1 ORDER BY 1""", p)
    return {"summary": summary, "issues": issues, "matrix": matrix, "failures": failures, "daily": daily}


# Conversation explorer ------------------------------------------------------

OUTCOMES = {
    "booked": "n_booked > 0",
    "booking_failed": "n_failed_bookings > 0 AND n_booked = 0",
    "no_search": "n_user_msgs > 0 AND stage_level <= 3",
    "unresolved": "current_flow = 'unresolved'",
    "failure_msgs": "n_failure_msgs > 0",
    "group": "is_group_chat",
}


@app.get("/api/sessions")
def sessions(days: int = 30, exclude_internal: bool = True, q: str | None = None,
             flow: str | None = None, outcome: str | None = None, stage: int | None = None,
             user: str | None = None, journey: str | None = None,
             sort: str = "newest", page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200)):
    if outcome and outcome not in OUTCOMES:
        raise HTTPException(400, f"outcome must be one of {list(OUTCOMES)}")
    if journey and journey not in JOURNEYS:
        raise HTTPException(400, f"journey must be one of {list(JOURNEYS)}")
    order = {"newest": "created_at DESC", "oldest": "created_at ASC",
             "most_messages": "n_user_msgs DESC, created_at DESC",
             "stage": "stage_level DESC, created_at DESC"}.get(sort, "created_at DESC")
    with connect() as con:
        _need_journeys(con)
        w = _window(con, days)
        where = f"""created_at >= $s AND created_at < $e AND (NOT $x OR NOT is_internal)
                    AND ($flow IS NULL OR current_flow = $flow) AND ($stage IS NULL OR stage_level = $stage)
                    AND {'journey_type = $journey' if journey else 'true'}
                    AND ($user IS NULL OR user_id = $user)
                    AND ({OUTCOMES[outcome] if outcome else 'true'})
                    AND ($q IS NULL OR title ILIKE '%' || $q || '%' OR session_id = $q OR EXISTS (
                        SELECT 1 FROM messages m WHERE m.chat_session_id = sf.session_id AND m.content ILIKE '%' || $q || '%'))"""
        p = {"s": w["start"], "e": w["end"], "x": exclude_internal, "flow": flow, "stage": stage, "q": q or None,
             "user": user or None, "journey": journey}
        total = con.execute(f"SELECT count(*) FROM session_facts sf WHERE {where}", p).fetchone()[0]
        items = rows(con, f"""
            SELECT sf.session_id, sf.created_local, sf.title, sf.user_id, sf.current_flow, sf.journey_type, sf.is_group_chat,
                   sf.stage_level, st.name AS stage, sf.n_user_msgs, sf.n_messages,
                   sf.n_flight_searches, sf.n_hotel_searches, sf.n_booking_attempts, sf.n_booked,
                   sf.n_failed_bookings, sf.gmv, sf.n_failure_msgs
            FROM session_facts sf JOIN stages st ON st.level = sf.stage_level
            WHERE {where} ORDER BY {order} LIMIT {page_size} OFFSET {(page - 1) * page_size}""", p)
    return {"total": total, "page": page, "page_size": page_size, "items": items}


@app.get("/api/sessions/{session_id}")
def session_detail(session_id: str):
    with connect() as con:
        facts = one(con, """SELECT sf.*, st.name AS stage FROM session_facts sf
                            JOIN stages st ON st.level = sf.stage_level WHERE session_id = $id""", {"id": session_id})
        if not facts:
            raise HTTPException(404, "session not found")
        p = {"id": session_id}
        flow = one(con, "SELECT * FROM raw_flow_state WHERE chat_session_id = $id", p,
                   json_cols=("flight_state", "multi_city_state", "travel_intent"))
        msgs = rows(con, f"""
            SELECT id, role, content, kind, card_type, card_superseded, card_data, card_shape, bookkr_invoked,
                   meta_rest, created_at, created_local
            FROM messages WHERE chat_session_id = $id ORDER BY created_at""", p,
                    json_cols=("card_data", "card_shape", "meta_rest"))
        intents = rows(con, f"""
            SELECT id, message_id, intent_type, confidence, parameters, created_at,
                   created_at + INTERVAL '{OFF} minutes' AS created_local
            FROM raw_intents WHERE chat_session_id = $id AND deleted_at IS NULL ORDER BY created_at""", p,
                       json_cols=("parameters",))
        flights = rows(con, f"""
            SELECT f.id, f.origin, f.destination, f.departure_date, f.return_date, f.adults, f.children,
                   f.infants, f.cabin_class, f.is_round_trip, f.search_hash, f.created_at,
                   f.created_at + INTERVAL '{OFF} minutes' AS created_local,
                   (SELECT count(*) FROM raw_flight_search_results r WHERE r.search_request_id = f.id) AS result_sets,
                   (SELECT coalesce(sum(option_count), 0) FROM raw_flight_search_results r WHERE r.search_request_id = f.id) AS options
            FROM raw_flight_searches f WHERE chat_session_id = $id ORDER BY created_at""", p)
        hotels = rows(con, f"""
            SELECT h.id, h.destination_name, h.check_in_date, h.check_out_date, h.adults, h.children, h.filters,
                   h.created_at, h.created_at + INTERVAL '{OFF} minutes' AS created_local,
                   (SELECT max(hotel_count) FROM raw_hotel_search_results r WHERE r.search_request_id = h.id) AS hotels
            FROM raw_hotel_searches h WHERE chat_session_id = $id ORDER BY created_at""", p, json_cols=("filters",))
        bookings = rows(con, """
            SELECT id, status, payment_status, amount_payable, wallet_amount, issue, severity, origin, destination,
                   airline, fare_name, provider_booking_id, failure_reason, has_pnr, ticket_count,
                   confirmation_email_sent_at, created_at, created_local
            FROM booking_ops WHERE chat_session_id = $id ORDER BY created_at""", p)
        llm = rows(con, """
            SELECT task, count(*) AS calls, round(CAST(sum(cost_usd) AS NUMERIC), 4) AS cost_usd, round(avg(latency_ms)) AS avg_latency_ms,
                   count(*) FILTER (WHERE NOT success) AS failures
            FROM raw_llm_calls WHERE chat_session_id = $id GROUP BY 1 ORDER BY 2 DESC""", p)

    timeline = (
        [{"type": "message", **m} for m in msgs]
        + [{"type": "intent", **i} for i in intents]
        + [{"type": "flight_search", **f} for f in flights]
        + [{"type": "hotel_search", **h} for h in hotels]
        + [{"type": "booking", **b} for b in bookings]
    )
    order = {"message": 0, "intent": 1, "flight_search": 2, "hotel_search": 2, "booking": 3}
    timeline.sort(key=lambda e: (e["created_at"], order[e["type"]]))
    return {"facts": facts, "flow_state": flow, "timeline": timeline, "llm": llm}


# Users & retention ----------------------------------------------------------

ACT = f"""
    WITH act AS (   -- one row per user per active IST day (sent at least one message)
        SELECT m.user_id, CAST(m.created_local AS DATE) AS d, count(*) AS msgs
        FROM messages m
        WHERE m.role = 'USER' AND m.user_id IS NOT NULL AND {{internal}}
        GROUP BY 1, 2),
    firsts AS (SELECT user_id, min(d) AS first_day, max(d) AS last_day, count(*) AS total_active_days FROM act GROUP BY 1)
"""


def _user_kpis(con, s, e, exclude: bool) -> dict:
    p = {"sd": s, "ed": e}
    return one(con, ACT.format(internal=_internal("m", exclude)) + """
        , win AS (SELECT a.user_id, count(*) AS days FROM act a WHERE a.d >= $sd AND a.d < $ed GROUP BY 1)
        SELECT count(*) AS active_users,
               count(*) FILTER (WHERE f.first_day >= $sd) AS new_users,
               count(*) FILTER (WHERE f.first_day < $sd) AS returning_users,
               count(*) FILTER (WHERE w.days >= 2) AS repeat_in_period,
               round(avg(w.days), 2) AS avg_active_days
        FROM win w JOIN firsts f USING (user_id)""", p)


@app.get("/api/users")
def users_report(days: int = 30, exclude_internal: bool = True):
    x = exclude_internal
    with connect() as con:
        w = _window(con, days)
        # day-level boundaries in IST
        to_d = lambda t: (t + timedelta(minutes=OFF)).date() if t else None  # noqa: E731
        sd, ed = to_d(w["start"]), to_d(w["end"] - timedelta(seconds=1)) + timedelta(days=1)
        psd = to_d(w["prev_start"]) if w["prev_start"] else None
        cur = _user_kpis(con, sd, ed, x)
        prev = _user_kpis(con, psd, sd, x) if psd else None
        for k in (cur, prev):
            if k:
                k["returning_pct"] = round(100 * k["returning_users"] / k["active_users"], 1) if k["active_users"] else 0
        A = ACT.format(internal=_internal("m", x))
        p = {"sd": sd, "ed": ed}
        extra = one(con, A + """
            , gaps AS (SELECT user_id, d, d - lag(d) OVER (PARTITION BY user_id ORDER BY d) AS gap FROM act),
            ret AS (SELECT f.user_id, f.first_day,
                           bool_or(a.d > f.first_day AND a.d <= f.first_day + 7) AS r7,
                           bool_or(a.d > f.first_day AND a.d <= f.first_day + 30) AS r30,
                           bool_or(a.d > f.first_day) AS ever
                    FROM firsts f JOIN act a USING (user_id) GROUP BY 1, 2),
            maxd AS (SELECT max(d) AS md FROM act),
            sess AS (SELECT user_id, count(*) AS sessions FROM session_facts
                     WHERE n_user_msgs > 0 AND CAST(created_local AS DATE) >= $sd AND CAST(created_local AS DATE) < $ed
                       AND (NOT $x OR NOT is_internal) GROUP BY 1),
            bk AS (SELECT user_id, count(*) AS bookings FROM booking_ops WHERE status = 'BOOKED'
                     AND (NOT $x OR NOT is_internal) GROUP BY 1)
            SELECT
              (SELECT round(avg(sessions), 2) FROM sess) AS avg_sessions_per_user,
              (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY gap) FROM gaps
                 WHERE gap IS NOT NULL AND d >= $sd AND d < $ed) AS median_days_between_visits,
              (SELECT round(100.0 * count(*) FILTER (WHERE r7) / nullif(count(*), 0), 1) FROM ret, maxd
                 WHERE first_day <= md - 7) AS returned_7d_pct,
              (SELECT count(*) FROM ret, maxd WHERE first_day <= md - 7) AS returned_7d_base,
              (SELECT round(100.0 * count(*) FILTER (WHERE r30) / nullif(count(*), 0), 1) FROM ret, maxd
                 WHERE first_day <= md - 30) AS returned_30d_pct,
              (SELECT count(*) FROM ret, maxd WHERE first_day <= md - 30) AS returned_30d_base,
              (SELECT round(100.0 * count(*) FILTER (WHERE ever) / nullif(count(*), 0), 1) FROM ret) AS ever_returned_pct,
              (SELECT count(*) FROM bk) AS booking_users,
              (SELECT count(*) FROM bk WHERE bookings >= 2) AS repeat_bookers
        """, {**p, "x": x})
        daily = rows(con, A + """
            , days AS (SELECT CAST(r AS DATE) AS d
                      FROM generate_series(CAST($sd AS TIMESTAMP), CAST($ed AS TIMESTAMP) - INTERVAL '1 day',
                                           INTERVAL '1 day') t(r))
            SELECT days.d AS date,
                   count(a.user_id) FILTER (WHERE f.first_day = a.d) AS new_users,
                   count(a.user_id) FILTER (WHERE f.first_day < a.d) AS returning_users
            FROM days LEFT JOIN act a ON a.d = days.d LEFT JOIN firsts f USING (user_id)
            GROUP BY 1 ORDER BY 1""", p)
        frequency = rows(con, A + """
            , win AS (SELECT user_id, count(*) AS n FROM act WHERE d >= $sd AND d < $ed GROUP BY 1)
            SELECT CASE WHEN n = 1 THEN '1 day' WHEN n = 2 THEN '2 days' WHEN n <= 5 THEN '3–5 days'
                        WHEN n <= 10 THEN '6–10 days' ELSE '11+ days' END AS bucket,
                   min(n) AS ord, count(*) AS users
            FROM win GROUP BY 1 ORDER BY 2""", p)
        cohorts = rows(con, A + """
            , c AS (SELECT f.user_id, CAST(date_trunc('week', CAST(f.first_day AS TIMESTAMP)) AS DATE) AS cohort,
                           (CAST(date_trunc('week', CAST(a.d AS TIMESTAMP)) AS DATE)
                            - CAST(date_trunc('week', CAST(f.first_day AS TIMESTAMP)) AS DATE)) / 7 AS wk
                    FROM firsts f JOIN act a USING (user_id))
            SELECT cohort, wk, count(DISTINCT user_id) AS users FROM c WHERE wk <= 7
            GROUP BY 1, 2 ORDER BY 1 DESC, 2""")
        by_session_n = rows(con, """
            WITH s AS (SELECT *, row_number() OVER (PARTITION BY user_id ORDER BY created_at) AS n
                       FROM session_facts WHERE n_user_msgs > 0 AND (NOT $x OR NOT is_internal))
            SELECT CASE WHEN n = 1 THEN '1st chat' WHEN n = 2 THEN '2nd chat' WHEN n <= 5 THEN '3rd–5th chat'
                        ELSE '6th+ chat' END AS bucket, min(n) AS ord, count(*) AS sessions,
                   round(100.0 * count(*) FILTER (WHERE stage_level >= 4) / count(*), 1) AS searched_pct,
                   round(100.0 * count(*) FILTER (WHERE stage_level >= 7) / count(*), 1) AS booked_pct,
                   round(avg(user_msgs_before_search) FILTER (WHERE first_search_at IS NOT NULL), 1) AS msgs_to_search
            FROM s WHERE CAST(created_local AS DATE) >= $sd AND CAST(created_local AS DATE) < $ed
            GROUP BY 1 ORDER BY 2""", {**p, "x": x})
        top = rows(con, A + """
            , win AS (SELECT user_id, count(*) AS active_days, sum(msgs) AS messages FROM act
                      WHERE d >= $sd AND d < $ed GROUP BY 1)
            SELECT w.user_id, u.is_guest, f.first_day, f.last_day, w.active_days, f.total_active_days, w.messages,
                   (SELECT count(*) FROM session_facts sf WHERE sf.user_id = w.user_id
                      AND CAST(sf.created_local AS DATE) >= $sd AND CAST(sf.created_local AS DATE) < $ed) AS sessions,
                   (SELECT count(*) FROM session_facts sf WHERE sf.user_id = w.user_id) AS sessions_all_time,
                   (SELECT count(*) FROM raw_flight_searches fs WHERE fs.user_id = w.user_id) +
                   (SELECT count(*) FROM raw_hotel_searches hs WHERE hs.user_id = w.user_id) AS searches_all_time,
                   (SELECT count(*) FROM booking_ops b WHERE b.user_id = w.user_id AND b.status = 'BOOKED') AS bookings_all_time,
                   (SELECT coalesce(sum(amount_payable), 0) FROM booking_ops b WHERE b.user_id = w.user_id AND b.status = 'BOOKED') AS gmv_all_time
            FROM win w JOIN firsts f USING (user_id) LEFT JOIN users u ON u.user_id = w.user_id
            ORDER BY w.active_days DESC, w.messages DESC LIMIT 25""", p)
    sizes = {}
    for r in cohorts:
        if r["wk"] == 0:
            sizes[r["cohort"]] = r["users"]
    grid: dict[str, dict] = {}
    for r in cohorts:
        g = grid.setdefault(r["cohort"], {"cohort": r["cohort"], "size": sizes.get(r["cohort"], 0), "weeks": {}})
        g["weeks"][r["wk"]] = round(100 * r["users"] / g["size"], 1) if g["size"] else None
    return {"kpis": cur, "previous": prev, "extra": extra, "daily": daily, "frequency": frequency,
            "cohorts": list(grid.values())[:10], "by_session_number": by_session_n, "top_users": top,
            "heavy_user_threshold": 30}


# Friction Finder ------------------------------------------------------------

from .friction_api import router as friction_router, start_daily_scheduler  # noqa: E402

app.include_router(friction_router)


@app.on_event("startup")
def _schedule():
    from .sync import run_sync
    start_daily_scheduler(run_sync)
    from . import live
    live.warm_up()
    # Empty database: pull the first copy in the background instead of showing an empty app.
    try:
        if settings.source_database_url and not is_synced():
            trigger_sync()
    except Exception:  # database unreachable or not configured: the app still starts and /api/meta reports it
        traceback.print_exc()


# Ops-board parity: money, needs action, payments, support, checkout, growth, audience, quality (ops_api.py) --------

from .ops_api import router as _ops_router  # noqa: E402  (imports _window and friends from this module)

app.include_router(_ops_router)

from .diag_api import router as _diag_router  # noqa: E402

app.include_router(_diag_router)

from .home_api import router as _home_router  # noqa: E402

app.include_router(_home_router)

from .bookings_api import router as _bookings_router  # noqa: E402

app.include_router(_bookings_router)

from .chats_api import router as _chats_router  # noqa: E402

app.include_router(_chats_router)

from .support_api import router as _support_router  # noqa: E402

app.include_router(_support_router)

from .quality_api import router as _quality_router  # noqa: E402

app.include_router(_quality_router)

from .groups_api import router as _groups_router  # noqa: E402

app.include_router(_groups_router)

from .users_api import router as _users_router  # noqa: E402

app.include_router(_users_router)


# Static frontend ------------------------------------------------------------

DIST = PROJECT_ROOT / "frontend" / "dist"


def serve_spa(dist: Path, path: str):
    """A built file when `path` names one inside `dist`, else the app shell. Never a file outside `dist`."""
    root = dist.resolve()
    try:
        f = (root / path).resolve()
    except ValueError:  # e.g. a NUL byte in the URL: no file has that name
        f = None
    if path and f is not None and f.is_relative_to(root) and f.is_file():
        return FileResponse(f)
    # never cache the app shell: after a rebuild the browser must pick up the new asset names
    return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache, no-store, must-revalidate"})


if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404)
        return serve_spa(DIST, path)
