"""Phase 0 check: can the read-only login read what the live pages need? Prints a markdown report to stdout.

    python scripts/check_live.py > ../docs/superpowers/live-check-2026-12-07.md; echo exit=$?

One read-only transaction on SOURCE_DATABASE_URL (live.transaction(): READ ONLY, 8 s statement timeout, always rolled
back), one live.section per check. Only SELECT/SHOW on catalog views and the EXPECTED tables. The JSON checks return
key names and a few short type values, never whole values, ids, emails or text.

Ops grants some tables column by column (SupportTicket, Referral, payments.*), so grants are read per column from
pg_catalog: a column that exists but isn't granted is reported "not granted", apart from a missing one.

Exit code: 0 everything present, 1 something missing (see the report), 2 could not run (no SOURCE_DATABASE_URL, the
database is unreachable or busy).
"""
import argparse
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bookr_analyst import db, live  # noqa: E402
from bookr_analyst.config import settings  # noqa: E402
from bookr_analyst.ranges import parse_range  # noqa: E402
from bookr_analyst.readers import bookings, payments, support, users  # noqa: E402

# Allow-list of what live queries may read. Keys are qualified table names. User.email, passwordHash and phone are
# only tested in WHERE/FILTER, never selected.
EXPECTED: dict[str, list[str]] = {
    'public."User"': ["id", "createdAt", "deletedAt", "signupSource", "email", "passwordHash", "phone"],
    'public."UserIdentity"': ["userId", "provider"],
    # panelCards: only its stored size and each card's `type` (Funnel)
    'public."ChatSession"': ["id", "userId", "createdAt", "isGroupChat", "panelCards"],
    'public."Message"': ["id", "chatSessionId", "userId", "role", "kind", "content", "metadata", "createdAt", "deletedAt"],
    'public."ChatSessionMember"': ["id", "chatSessionId", "userId", "role", "status", "joinedAt", "endedAt", "createdAt"],
    'public."ChatMembershipPeriod"': ["id", "membershipId", "visibleFrom", "endedAt", "createdAt"],
    'public."ChatInvite"': ["id", "chatSessionId", "channel", "createdBy", "createdAt", "revokedAt"],
    'public."ChatInviteRedemption"': ["id", "inviteId", "membershipId", "userId", "redeemedAt"],
    'public."FlightSearchRequest"': ["id", "chatSessionId", "userId", "createdAt", "originCode", "destinationCode",
                                     "departureDate", "isRoundTrip", "returnDate", "adults"],
    'public."FlightSearchResult"': ["id", "searchRequestId"],
    'public."FlightOption"': ["id", "searchResultId"],
    'public."HotelSearchRequest"': ["id", "chatSessionId", "userId", "createdAt", "destinationName", "checkInDate",
                                     "checkOutDate"],
    'public."HotelSearchResult"': ["id", "searchRequestId", "createdAt"],
    'public."FlightBooking"': ["id", "userId", "chatSessionId", "status", "createdAt", "updatedAt", "ticketedAt",
                               "cancelledAt", "amountPayable", "walletAmount", "currency", "failureReason",
                               "paymentOrderId", "paymentTransactionId", "paymentStatus", "provider",
                               "providerBookingId", "confirmationEmailSentAt", "fareSnapshotJson", "bookResponseJson",
                               # tested or counted only: `pnr IS NOT NULL`, cardinality("ticketNumbers"), the number
                               # of bookRequestJson travellers; conditionsJson and pricingRules only IS NOT NULL
                               "ticketNumbers", "pnr", "bookRequestJson", "conditionsJson", "pricingRules"],
    'public."HotelBookingState"': ["id", "userId", "chatSessionId", "status", "createdAt", "updatedAt", "cancelledAt",
                                   "amount", "walletAmount", "currency", "failureReason", "paymentOrderId", "isHold",
                                   "refundAmount", "cancellationCharge", "stay", "tripjackBookingId",
                                   "travellers"],  # travellers: counted only
    'payments."PaymentOrder"': ["id", "userId", "status", "amount", "referenceType", "referenceId", "razorpayOrderId",
                                "authorizedAt", "capturedAt", "voidedAt", "createdAt"],
    'payments."PaymentTransaction"': ["id", "orderId", "status", "method", "amount", "errorDescription",
                                      "razorpayPaymentId", "createdAt"],
    'payments."Refund"': ["id", "transactionId", "status", "amount", "createdAt"],
    'public."Wallet"': ["id", "userId", "anyBalance", "flightBalance", "hotelBalance"],
    'public."WalletEntry"': ["id", "walletId", "kind", "status", "amount", "referenceType", "referenceId", "createdAt",
                             "updatedAt"],
    'public."SupportTicket"': ["id", "number", "userId", "status", "priority", "createdAt", "lastMessageAt", "closedAt"],
    'public."Referral"': ["createdAt", "rewardedAt", "status", "referrerUserId", "refereeUserId"],
    'public."AnalyticsEvent"': ["userId", "eventName", "eventAt", "platform", "chatSessionId", "properties"],
    'public."SourceVisit"': ["visitorId", "source", "rawSource", "landingPath", "referrerHost", "createdAt"],
    'public."AssistantMessageFeedback"': ["id", "isPositive", "comment", "messageId", "chatSessionId", "userId", "createdAt"],
    'public."LlmCallLog"': ["chatSessionId", "task", "model", "success", "latencyMs", "costUsd", "createdAt"],
    # flightState, multiCityState, travelIntent: only `status`, `phase`, `tripType` (Funnel)
    'public."UnifiedChatFlowState"': ["chatSessionId", "currentFlow", "flightState", "multiCityState", "travelIntent",
                                      "createdAt", "updatedAt"],
    # parameters: only `origin` and `destination` are tested for presence (Funnel journeys)
    'public."ExtractedIntent"': ["chatSessionId", "intentType", "confidence", "parameters", "createdAt", "deletedAt"],
    'public."HotelCatalogueSyncRun"': ["status", "startedAt", "finishedAt"],
}

# name -> (kind, lookup). Functions are looked up by signature with to_regprocedure.
OPS_OBJECTS: dict[str, tuple[str, str]] = {
    "ops.activity": ("view", "ops.activity"),
    "ops.accounts_created(timestamp,timestamp)": ("function", "ops.accounts_created(timestamp,timestamp)"),
    "ops.user_ids_for_emails(text[])": ("function", "ops.user_ids_for_emails(text[])"),
    "ops.payment_webhooks(timestamp)": ("function", "ops.payment_webhooks(timestamp)"),
}

# Schemas the live queries read; without USAGE on one, nothing in it can be read.
SCHEMAS = ("public", "payments", "ops")

BIG_TABLE_ROWS = 900_000
SAMPLE_ROWS = 500


def _split(qualified: str) -> tuple[str, str]:
    schema, table = qualified.split(".", 1)
    return schema, table.strip('"')


def missing_items(report: dict) -> list[str]:
    """What the report says is missing. Empty means exit code 0."""
    out: list[str] = []
    conn = report.get("connection")
    if not conn:
        out.append("check 1: connection could not be read")
    else:
        if conn.get("read_only") != "on":
            out.append(f"check 1: transaction_read_only is {conn.get('read_only')!r}, not 'on'")
        if conn.get("statement_timeout") != live.STATEMENT_TIMEOUT:
            out.append(f"check 1: statement_timeout is {conn.get('statement_timeout')!r}, not {live.STATEMENT_TIMEOUT!r}")
    if report.get("excluded_empty") is not True:
        out.append("check 2: an empty excluded list does not keep rows")
    schemas = report.get("schemas")
    if not schemas:
        out.append("schemas: could not be checked")
    for name, sc in (schemas or {}).items():
        if not sc.get("exists"):
            out.append(f"schema {name}: missing")
        elif not sc.get("usage"):
            out.append(f"schema {name}: no USAGE privilege")
    for name, t in (report.get("tables") or {}).items():
        if not t:
            out.append(f"{name}: could not be checked")
            continue
        if not t.get("exists"):
            out.append(f"{name}: table missing")
            continue
        if not t.get("select"):
            out.append(f"{name}: no SELECT privilege")
        for c in t.get("missing_columns") or []:
            out.append(f"{name}: column {c} missing")
        if t.get("select"):  # with no grant at all, the line above already says every column
            for c in t.get("ungranted_columns") or []:
                out.append(f"{name}: column {c} not granted")
    for name, o in (report.get("ops") or {}).items():
        if not o:
            out.append(f"{name}: could not be checked")
        elif not o.get("exists"):
            out.append(f"{name}: missing")
        elif not o.get("privilege"):
            out.append(f"{name}: no {'EXECUTE' if o.get('kind') == 'function' else 'SELECT'} privilege")
    return out


# ---- the checks (each runs inside one live.section) ----

def _connection(con) -> dict:
    return {
        "user": db.one(con, "SELECT current_user AS v")["v"],
        "read_only": db.one(con, "SHOW transaction_read_only")["transaction_read_only"],
        "statement_timeout": db.one(con, "SHOW statement_timeout")["statement_timeout"],
    }


def _excluded_empty(con) -> bool:
    return bool(db.one(con, "SELECT NOT ('x' = ANY($excluded::text[])) AS v", {"excluded": []})["v"])


def _schemas(con) -> dict:
    """{schema: {"exists", "usage"}} for SCHEMAS, from pg_namespace (has_schema_privilege on a name that doesn't
    exist would fail the whole check)."""
    rows = db.rows(con, "SELECT s.nsp, n.oid IS NOT NULL AS ex, "
                        "CASE WHEN n.oid IS NULL THEN false "
                        "ELSE has_schema_privilege(current_user, n.oid, 'USAGE') END AS has_usage "
                        "FROM unnest($schemas::text[]) WITH ORDINALITY AS s(nsp, i) "
                        "LEFT JOIN pg_catalog.pg_namespace n ON n.nspname = s.nsp ORDER BY s.i",
                   {"schemas": list(SCHEMAS)})
    return {r["nsp"]: {"exists": bool(r["ex"]), "usage": bool(r["has_usage"])} for r in rows}


def _table(con, qualified: str, columns: list[str]) -> dict:
    """Whether the table exists and what the login may read of it. `select` is SELECT on the table or on any of its
    columns (has_table_privilege is false for a column-only grant). Columns come from pg_attribute, which lists them
    all, granted or not (information_schema.columns hides the ungranted ones), with has_column_privilege each."""
    schema, table = _split(qualified)
    p = {"q": qualified, "s": schema, "t": table}
    head = db.one(con, "SELECT to_regclass($q) IS NOT NULL AS ex, "
                       "CASE WHEN to_regclass($q) IS NULL THEN false "
                       "ELSE has_any_column_privilege(current_user, to_regclass($q), 'SELECT') END AS sel", p)
    if not head["ex"]:
        return {"exists": False, "select": False}
    have = db.rows(con, "SELECT a.attname AS name, format_type(a.atttypid, a.atttypmod) AS type, "
                        "has_column_privilege(current_user, a.attrelid, a.attnum, 'SELECT') AS granted "
                        "FROM pg_catalog.pg_attribute a "
                        "WHERE a.attrelid = to_regclass($q) AND a.attnum > 0 AND NOT a.attisdropped "
                        "ORDER BY a.attnum", p)
    granted = {r["name"]: bool(r["granted"]) for r in have}
    est = db.one(con, "SELECT reltuples::bigint AS n FROM pg_class WHERE oid = to_regclass($q)", p)
    idx = db.rows(con, "SELECT indexdef FROM pg_indexes WHERE schemaname = $s AND tablename = $t ORDER BY indexname", p)
    return {"exists": True, "select": bool(head["sel"]),
            "missing_columns": [c for c in columns if c not in granted],
            "ungranted_columns": [c for c in columns if c in granted and not granted[c]],
            "columns": [f"{r['name']} {r['type']}" + ("" if r["granted"] else " (not granted)") for r in have],
            "reltuples": est["n"] if est else None, "indexes": [r["indexdef"] for r in idx]}


def _ops(con, kind: str, lookup: str) -> dict:
    p = {"o": lookup}
    if kind == "function":
        r = db.one(con, "SELECT to_regprocedure($o) IS NOT NULL AS ex, "
                        "CASE WHEN to_regprocedure($o) IS NULL THEN false "
                        "ELSE has_function_privilege(current_user, to_regprocedure($o), 'EXECUTE') END AS priv", p)
    else:
        r = db.one(con, "SELECT to_regclass($o) IS NOT NULL AS ex, "
                        "CASE WHEN to_regclass($o) IS NULL THEN false "
                        "ELSE has_table_privilege(current_user, to_regclass($o), 'SELECT') END AS priv", p)
    return {"kind": kind, "exists": bool(r["ex"]), "privilege": bool(r["priv"])}


def _newest(table: str, column: str) -> str:
    return f'(SELECT "{column}"::jsonb AS j FROM {table} ORDER BY "createdAt" DESC LIMIT {SAMPLE_ROWS}) s'


def _counts(con, sql: str) -> dict[str, int]:
    return {r["k"]: r["n"] for r in db.rows(con, sql)}


def _object_keys(con, table: str, column: str, path: str = "") -> dict[str, int]:
    """How many of the newest rows carry each key of the object at `j<path>` (key names only)."""
    return _counts(con, f"SELECT k, count(*) AS n FROM (SELECT jsonb_object_keys(j{path}) AS k FROM {_newest(table, column)} "
                        f"WHERE jsonb_typeof(j{path}) = 'object') t GROUP BY k ORDER BY k")


def _types(con, table: str, column: str, path: str) -> dict[str, int]:
    return _counts(con, f"SELECT coalesce(jsonb_typeof(j{path}), 'missing') AS k, count(*) AS n FROM {_newest(table, column)} "
                        "GROUP BY 1 ORDER BY 1")


def _short_values(con, expr: str, table: str, column: str) -> dict[str, int]:
    """Distinct short text values (at most 40 chars, at most 50 of them) of `expr` over the newest rows."""
    return _counts(con, f"SELECT v AS k, count(*) AS n FROM (SELECT {expr} AS v FROM {_newest(table, column)}) t "
                        "WHERE v IS NOT NULL AND length(v) <= 40 GROUP BY v ORDER BY n DESC, v LIMIT 50")


def _fare_snapshot(con) -> dict:
    t, c = 'public."FlightBooking"', "fareSnapshotJson"
    trip_elements = (f"(SELECT x FROM (SELECT jsonb_array_elements(j->'tripInfo') AS x FROM {_newest(t, c)} "
                     "WHERE jsonb_typeof(j->'tripInfo') = 'array' "
                     f"UNION ALL SELECT j->'tripInfo' FROM {_newest(t, c)} WHERE jsonb_typeof(j->'tripInfo') = 'object') u "
                     "WHERE jsonb_typeof(x) = 'object') e")
    return {
        "top_level": _object_keys(con, t, c),
        "tripInfo_type": _types(con, t, c, "->'tripInfo'"),
        "tripInfo_element_keys": _counts(con, f"SELECT k, count(*) AS n FROM (SELECT jsonb_object_keys(x) AS k FROM {trip_elements}) q "
                                              "GROUP BY k ORDER BY k"),
        "planLeg_type": _types(con, t, c, "->'planLeg'"),
        "planLeg_keys": _object_keys(con, t, c, "->'planLeg'"),
    }


def _stay(con) -> dict:
    t, c = 'public."HotelBookingState"', "stay"
    return {"type": _types(con, t, c, ""), "keys": _object_keys(con, t, c)}


def _message_metadata(con) -> dict:
    t, c = 'public."Message"', "metadata"
    return {
        "top_level": _object_keys(con, t, c),
        "card_type": _short_values(con, "j->'card'->>'type'", t, c),
        "systemNotice_kind": _short_values(con, "j->'systemNotice'->>'kind'", t, c),
    }


JSON_CHECKS = {
    'FlightBooking.fareSnapshotJson': _fare_snapshot,
    'HotelBookingState.stay': _stay,
    'Message.metadata': _message_metadata,
}


def build_report(con) -> dict:
    errors: dict[str, str] = {}
    timings: dict[str, int] = {}

    def run(name: str, read):
        t0 = time.perf_counter()
        value = live.section(con, name, read, errors)
        timings[name] = round((time.perf_counter() - t0) * 1000)
        return value

    report = {
        "connection": run("connection", lambda: _connection(con)),
        "excluded_empty": run("excluded_empty", lambda: _excluded_empty(con)),
        "schemas": run("schemas", lambda: _schemas(con)),
        "tables": {q: run(q, lambda q=q, cols=cols: _table(con, q, cols)) for q, cols in EXPECTED.items()},
        "ops": {n: run(n, lambda k=k, l=l: _ops(con, k, l)) for n, (k, l) in OPS_OBJECTS.items()},
        "json": {n: run(n, lambda f=f: f(con)) for n, f in JSON_CHECKS.items()},
    }
    report["errors"], report["timings"] = errors, timings
    return report


# ---- markdown ----

def _fmt_counts(d: dict | None) -> str:
    return ", ".join(f"`{k}` ({n})" for k, n in d.items()) if d else "none"


def render(report: dict) -> str:
    L: list[str] = ["# Live check: read-only production access", ""]
    errors, timings = report["errors"], report["timings"]
    conn = report["connection"] or {}
    L += ["## 1. Connection", "",
          f"- current_user: {conn.get('user')}",
          f"- transaction_read_only: {conn.get('read_only')}",
          f"- statement_timeout: {conn.get('statement_timeout')}"]
    if "connection" in errors:
        L.append(f"- not readable: {errors['connection']}")
    for name, sc in (report.get("schemas") or {}).items():
        L.append(f"- USAGE on schema {name}: {'yes' if sc['usage'] else 'NO'}" if sc["exists"] else
                 f"- schema {name}: MISSING")
    if "schemas" in errors:
        L.append(f"- schemas not readable: {errors['schemas']}")
    L += ["", "## 2. Empty excluded list", "",
          f"- empty excluded list keeps rows: {str(report['excluded_empty']).lower()}"]
    if "excluded_empty" in errors:
        L.append(f"- not readable: {errors['excluded_empty']}")
    L += ["", "## 3. Tables", "",
          "SELECT is on the table or on any column. Not granted: expected columns that exist but this login can't read.",
          "",
          "| table | exists | SELECT | missing columns | not granted | est. rows | createdAt index |",
          "|---|---|---|---|---|---|---|"]
    big: list[str] = []
    for name, t in report["tables"].items():
        if not t:
            L.append(f"| {name} | ? | ? | {errors.get(name, 'not checked')} | | | |")
            continue
        if not t["exists"]:
            L.append(f"| {name} | no | no | | | | |")
            continue
        has_idx = any('"createdAt"' in d for d in t["indexes"])
        n = t["reltuples"]
        if n is not None and n >= BIG_TABLE_ROWS and "createdAt" in EXPECTED[name] and not has_idx:
            big.append(name)
        ungranted = (", ".join(t.get("ungranted_columns") or []) or "none") if t["select"] else "all"
        L.append(f"| {name} | yes | {'yes' if t['select'] else 'NO'} | {', '.join(t['missing_columns']) or 'none'} | "
                 f"{ungranted} | {n if n is not None and n >= 0 else 'never analyzed'} | {'yes' if has_idx else 'no'} |")
    L += ["", "Near or over 1M rows without a `createdAt` index: " + (", ".join(big) if big else "none"), "",
          "### Columns and indexes", ""]
    for name, t in report["tables"].items():
        if t and t["exists"]:
            L += [f"#### {name}", "", "Columns: " + ", ".join(t["columns"]), ""]
            L += [f"- `{d}`" for d in t["indexes"]] or ["- no indexes"]
            L.append("")
    L += ["## 4. ops objects", "", "| object | exists | privilege |", "|---|---|---|"]
    for name, o in report["ops"].items():
        L.append(f"| {name} | ? | {errors.get(name, 'not checked')} |" if not o else
                 f"| {name} | {'yes' if o['exists'] else 'NO'} | {'yes' if o['privilege'] else 'NO'} |")
    L += ["", "## 5. JSON keys (newest 500 rows each; key names and short type values only)", ""]
    for name, j in report["json"].items():
        L += [f"### {name}", ""]
        if j is None:
            L += [f"- not readable: {errors.get(name, 'not checked')}", ""]
            continue
        L += [f"- {label}: {_fmt_counts(v)}" for label, v in j.items()] + [""]
    L += ["## 6. Timing (ms)", "", ", ".join(f"{k}: {v}" for k, v in timings.items()), ""]
    miss = missing_items(report)
    L += ["## Result", ""] + ([f"- {m}" for m in miss] if miss else ["Nothing missing."])
    return "\n".join(L) + "\n"


# ---- --readers: run every Home reader for today and 30d ----

def _readers(rng, now, excluded) -> dict:
    """name -> zero-argument-after-con callable. Window readers take the range, live ones take `now`."""
    window = (rng.start, rng.end, excluded)
    return {
        "products": lambda con: bookings.read_products(con, *window),
        "daily": lambda con: bookings.read_daily(con, *window),
        "signups": lambda con: users.read_signups(con, *window),
        "signup_methods": lambda con: users.read_signup_methods(con, *window),
        "active_people": lambda con: users.read_active_people(con, *window),
        "raised": lambda con: support.read_raised(con, *window),
        "user_counts": lambda con: users.read_user_counts(con, now, excluded),
        "support_now": lambda con: support.read_support_now(con, now, excluded),
        "paid_not_booked": lambda con: payments.read_paid_not_booked(con, now, excluded),
        "stuck": lambda con: payments.read_stuck(con, now, excluded),
    }


def _show(value) -> str:
    """Numbers as they are; a list as its row count only (never ids)."""
    return f"{len(value)} rows" if isinstance(value, list) else str(value)


def run_readers(con) -> tuple[str, bool]:
    """Every reader, for `today` and `30d`, each in its own live.section. Returns (markdown, any_errors)."""
    errors: dict[str, str] = {}
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    ex = live.excluded(con, errors)["ids"]
    lines = ["# Live check: Home readers", "", f"excluded accounts: {len(ex)}", ""]
    for preset in ("today", "30d"):
        rng = parse_range(preset, None, None, now)
        lines += [f"## {preset} ({rng.label})", ""]
        for name, read in _readers(rng, now, ex).items():
            key = f"{preset}:{name}"
            t0 = time.perf_counter()
            value = live.section(con, key, lambda read=read: read(con), errors)
            ms = round((time.perf_counter() - t0) * 1000)
            lines.append(f"- {name}: {ms} ms, " + (f"ERROR {errors[key]}" if key in errors else _show(value)))
        lines.append("")
    lines += ["## Result", ""] + ([f"- {k}: {v}" for k, v in errors.items()] if errors else ["Every reader ran."])
    return "\n".join(lines) + "\n", bool(errors)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Check that the read-only production login can read what the live pages need. "
                                             "Markdown report on stdout. Exit 0 ok, 1 something missing, 2 could not run.")
    ap.add_argument("--readers", action="store_true",
                    help="instead, run every Home reader for today and 30d and print timings and numbers")
    args = ap.parse_args(argv)
    if not settings.source_database_url:
        print("SOURCE_DATABASE_URL is not set. Put the read-only login in .env (see .env.example) and run again.",
              file=sys.stderr)
        return 2
    try:
        with live.transaction() as con:
            if args.readers:
                text, failed = run_readers(con)
            else:
                report = build_report(con)
    except live.LiveUnavailable as e:
        print(f"Cannot use the live database: {e}", file=sys.stderr)
        return 2
    except Exception as e:  # noqa: BLE001 - never echo the connection string
        print(f"Could not connect to the live database ({type(e).__name__}).", file=sys.stderr)
        return 2
    sys.stdout.reconfigure(encoding="utf-8")
    if args.readers:
        sys.stdout.write(text)
        return 1 if failed else 0
    sys.stdout.write(render(report))
    return 1 if missing_items(report) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
