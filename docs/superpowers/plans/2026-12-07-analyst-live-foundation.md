# Bookr Analyst live foundation (phases 0–1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Check production read-only (phase 0). Then make Bookr Analyst read Bookkr live the way Bookkr Ops does, behind the Bookkr admin login, with the new date range and a Home page (phase 1). The old pages keep working beside it.

**Architecture:**
- A new `live.py` opens read-only, time-limited transactions on `SOURCE_DATABASE_URL`, the `ops_readonly` login.
- Readers ported from Bookkr Ops' `src/queries/*.js` go in `readers/`, one module per domain.
- `home_api.py` serves one endpoint per view. Each section is isolated by a savepoint, and responses are cached 20 s per range.
- `auth.py` forwards logins to Bookkr's admin API, as `ops-dashboard/src/auth.js` does.
- The React shell gains the range in the URL, a login screen, a phone layout and Home. The old pages move under "Old pages" in the menu.

**Tech Stack:** Python 3.13, FastAPI, psycopg 3 + psycopg_pool (already in use), urllib (stdlib) for the login calls. React 18 + Vite + TypeScript, recharts. pytest and httpx for tests, dev only.

**Spec:** `docs/superpowers/specs/2026-12-07-analyst-simplification-design.md`, sections 4, 5.1, 7, 8 and phase 0–1 of section 10.

**Follow-on plans.** Each of these is written after phase 0's report, because its SQL depends on the columns, JSON keys and indexes that report confirms. Each one also runs `EXPLAIN` on its own heaviest queries (Funnel, Retention, Groups); the spec put that in phase 0, but those queries can't be written before the report.
- 2: Bookings, chat view, Support
- 3: Users
- 4: Funnel
- 5: Groups
- 6: Tech & AI
- 7: parity and clean-up

## Global Constraints

**Git and safety**
- Work on branch `live-foundation`, created from `main`. Never push, deploy or change Render settings without the founder's OK.
- Production (`SOURCE_DATABASE_URL`) is only read, and only inside `live.transaction()`:
  - `READ ONLY`
  - `SET LOCAL statement_timeout = '8s'`
  - always rolled back

  No DDL or DML, by any tool (CLAUDE.md rule 1).

**What live queries may read**
- They select only columns listed in `scripts/check_live.py` `EXPECTED`.
- `User.email`, `passwordHash` and `phone` are only tested in `WHERE`/`FILTER` and never selected (spec §8). Phase 1 shows no email.

**Time and ranges**
- Prisma timestamps are `timestamp without time zone` holding UTC. Every window bound is a naive UTC `datetime` built from IST boundaries. IST is a fixed +05:30.
- Presets: `today` (default), `yesterday`, `7d` (last 7×24 h), `30d` (last 30×24 h), `month`.
- Custom: `from`/`to` as IST dates in `YYYY-MM-DD`, `to` included, at most **92** days, `to` never in the future.
- The previous period:
  - today: yesterday up to the same time
  - yesterday: the day before
  - 7d and 30d: the same length immediately before
  - month: last month up to the same point, never past its end
  - custom: the same length immediately before
- Change strings: `+20%`, `−8%` (U+2212), `0%`, `new` when the previous value is 0, or `null` when both are 0 or either is missing.

**Definitions (spec §7.2, Bookkr Ops)**
- Confirmed: flight status `BOOKED`/`TICKETED`, hotel `CONFIRMED`.
- GBV includes the wallet's share. Money is INR only.
- Flights and hotels are never added together.

**Accounts, cache and pool**
- Excluded accounts are the union of three lists: `OPS_EXCLUDED_EMAILS` (through `ops.user_ids_for_emails`), `INTERNAL_USER_IDS`, and `INTERNAL_EMAIL_DOMAINS`.
- Cache: 20 s per endpoint and range key. The excluded ids are cached 10 min.
- Live pool: at most 3 connections. A pool wait over 10 s returns 503.

**Login**
- The Bookkr admin login through `BACKEND_URL`.
- If env `RENDER` is set and `BACKEND_URL` is empty, the app refuses to start.
- With `BACKEND_URL` unset on a laptop, there is no login.

**Old pages**
- Every current page, Refresh data, the start-up auto-sync and the Friction scheduler keep working unchanged on the copy.

**Dependencies and verification**
- No new runtime dependency. `backend/requirements-dev.txt` holds `pytest>=8` and `httpx>=0.27`.
- Every task ends green on `cd backend && python -m pytest -q`.
- Every frontend task ends green on `cd frontend && npm run build`.
- The last task runs `docker build -t bookr-analyst .` and `.claude/hooks/agent-log.sh`.

## Review Focus

1. **An empty excluded list** must keep every row. `NOT (col = ANY('{}'::text[]))` is true. A list bound as `NULL` would drop every row, because NULL is not true. The fix: `live.excluded()` always returns a list, and Task 2's check asserts the empty-array binding returns true.
2. **Ranges across IST midnight and month ends**:
   - 23:59 vs 00:01 IST
   - 31 March compared with February
   - a custom `to` of today, which is capped at now

   These are pinned in Task 3's tests.
3. **One section that can't be read** (a missing grant, a renamed column, a statement timeout) blanks only that tile, with its reason. The rest of Home still loads. This is pinned in Task 1 (`section`), Task 6 (endpoint) and Task 8 (tile text).
4. **Bookkr's backend down:**
   - At login, the user sees "Couldn't reach Bookkr to check the login" (503), not a 500.
   - While already logged in, the session stays valid.

   This is pinned in Task 4.
5. **All 3 live connections busy:** the request waits up to 10 s and then gets 503 "Bookkr's database is busy, try again in a moment". It must not hang. This is pinned in Task 6 (`LiveUnavailable` → 503).

---

### Task 1: Live read layer

**Files:**
- Create: `backend/bookr_analyst/live.py`
- Modify: `backend/bookr_analyst/config.py`: add `parse_emails()` and `Settings.ops_excluded_emails`.
- Create: `backend/requirements-dev.txt`, `backend/pytest.ini` (`[pytest]` `pythonpath = .` `testpaths = tests`), `backend/tests/test_live.py`
- Modify: `CLAUDE.md`, applying rule 1 and rule 4 exactly as worded in the spec's "CLAUDE.md changes". Also add a "Where to look" row: `backend/bookr_analyst/live.py`, `readers/`, `*_api.py` live endpoints → spec + `scripts/check_live.py` (column allow-list).
- Modify: `.env.example` and `render.yaml`: add `OPS_EXCLUDED_EMAILS=` (`sync: false`) with the comment "Team and test accounts left out of every live number (same list as the Bookkr Ops board)".

**Interfaces:**
- Produces, in `config.py`: `parse_emails(text: str) -> tuple[str, ...]`. It lowercases and splits on `[\s,;]+`, keeps entries containing `@`, and de-duplicates in first-seen order. Also `Settings.ops_excluded_emails: tuple[str, ...]`, read from `OPS_EXCLUDED_EMAILS`.
- Produces, in `live.py`:
  - `class LiveUnavailable(RuntimeError)`
  - `transaction() -> ContextManager[db.Con]`
  - `section(con, name: str, read: Callable[[], T], errors: dict[str, str]) -> T | None`
  - `cached(key: str, ttl_s: float, compute: Callable[[], T]) -> T` and `clear_cache() -> None`
  - `excluded(con, errors: dict[str, str]) -> dict`, returning `{"ids": list[str], "accounts": int}`. It is built from three helpers that tests replace: `_env_ids() -> tuple[str, ...]`, `_ids_for_emails(con) -> list[str]` and `_ids_for_domains(con) -> list[str]`.
  - `not_excluded(column: str) -> str`, returning `NOT ({column} = ANY($excluded::text[]))`
  - `in_window(column: str = '"createdAt"') -> str`, returning `{column} >= $start AND {column} < $end`
  - Constants: `NUMBERS_TTL_S = 20`, `EXCLUDED_TTL_S = 600`, `POOL_MAX = 3`, `STATEMENT_TIMEOUT = "8s"`

- [ ] **Step 1: Create the branch.** Run `git checkout -b live-foundation`.

- [ ] **Step 2: Write the failing tests** in `backend/tests/test_live.py`:

```python
import psycopg
from bookr_analyst import live
from bookr_analyst.config import parse_emails

class FakeCon:
    def __init__(self): self.sql = []
    def execute(self, sql, params=None): self.sql.append(sql); return self

def test_section_returns_value_and_releases_savepoint():
    con, errors = FakeCon(), {}
    assert live.section(con, "x", lambda: 5, errors) == 5
    assert con.sql == ["SAVEPOINT live_section", "RELEASE SAVEPOINT live_section"]
    assert errors == {}

def test_missing_table_reads_as_waiting():
    con, errors = FakeCon(), {}
    def boom(): raise psycopg.errors.UndefinedTable("relation does not exist")
    assert live.section(con, "bookings", boom, errors) is None
    assert con.sql[-1] == "ROLLBACK TO SAVEPOINT live_section"
    assert errors["bookings"].startswith("Not readable yet")

def test_timeout_says_too_long():
    con, errors = FakeCon(), {}
    def slow(): raise psycopg.errors.QueryCanceled("canceling statement due to statement timeout")
    live.section(con, "funnel", slow, errors)
    assert errors["funnel"] == "Took too long to read (over 8 s)."

def test_other_error_says_couldnt_read():
    con, errors = FakeCon(), {}
    def bad(): raise ValueError("x")
    live.section(con, "s", bad, errors)
    assert errors["s"].startswith("Couldn't read this")

def test_cached_within_ttl(monkeypatch):
    t = [100.0]; monkeypatch.setattr(live.time, "monotonic", lambda: t[0]); live.clear_cache()
    calls = []
    f = lambda: (calls.append(1), len(calls))[1]
    assert live.cached("k", 20, f) == 1
    t[0] = 119.9; assert live.cached("k", 20, f) == 1
    t[0] = 120.1; assert live.cached("k", 20, f) == 2

def test_parse_emails():
    assert parse_emails("A@x.com, b@y.com;bad  a@x.com\nc@z.in") == ("a@x.com", "b@y.com", "c@z.in")

def test_excluded_merges_and_dedups(monkeypatch):
    monkeypatch.setattr(live, "_ids_for_emails", lambda con: ["u1", "u2"])
    monkeypatch.setattr(live, "_ids_for_domains", lambda con: ["u2", "u3"])
    monkeypatch.setattr(live, "_env_ids", lambda: ("u4", "u1"))
    live.clear_cache()
    out = live.excluded(FakeCon(), {})
    assert sorted(out["ids"]) == ["u1", "u2", "u3", "u4"] and out["accounts"] == 4

def test_excluded_keeps_env_ids_when_lookup_fails(monkeypatch):
    def missing(con): raise psycopg.errors.UndefinedFunction("no ops.user_ids_for_emails")
    monkeypatch.setattr(live, "_ids_for_emails", missing)
    monkeypatch.setattr(live, "_ids_for_domains", lambda con: [])
    monkeypatch.setattr(live, "_env_ids", lambda: ("u4",))
    live.clear_cache(); errors = {}
    assert live.excluded(FakeCon(), errors)["ids"] == ["u4"] and "excluded_emails" in errors
```

- [ ] **Step 3: Run the tests and see them fail.** Run `cd backend && pip install -r requirements-dev.txt && python -m pytest tests/test_live.py -q`. Expected: FAIL, `ModuleNotFoundError: bookr_analyst.live`.

- [ ] **Step 4: Implement `live.py` and the `config.py` additions.**
  - **Pool:** `ConnectionPool(settings.source_database_url, min_size=0, max_size=POOL_MAX, max_idle=120, timeout=10, kwargs={"cursor_factory": psycopg.ClientCursor}, configure=db.configure, open=True)`. Create it lazily under a lock, as `db._get_pool` does.
  - **`transaction()`:**
    - Raise `LiveUnavailable("SOURCE_DATABASE_URL is not set")` when the setting is empty, and `LiveUnavailable("Bookkr's database is busy, try again in a moment")` on `psycopg_pool.PoolTimeout`.
    - Set `pg.read_only = True` before the first statement.
    - Execute `SET LOCAL statement_timeout = '8s'`, yield `db.Con(pg)`, and always `pg.rollback()` in `finally`.
    - Retry once with a fresh connection on `psycopg.OperationalError` at the first statement (Neon's pooler drops idle connections), as `db.session` does.
  - **`section()` error texts:**
    - sqlstate in `{"42501","42P01","42883","42703","3F000"}`: "Not readable yet: Bookkr's database is missing a table, column or permission this needs."
    - `QueryCanceled`: "Took too long to read (over 8 s)."
    - Anything else: "Couldn't read this ({sqlstate or exception type}). The server log has details." Also print the traceback.
  - **`cached()`:** a dict `key → (expires_at, value)` behind a `threading.Lock`, computing outside the lock. When there are more than 200 keys, drop the soonest-expiring one.
  - **`excluded()`:** use `cached("excluded", EXCLUDED_TTL_S, …)` and combine three sources:
    - `section(con, "excluded_emails", lambda: _ids_for_emails(con), errors)`. `_ids_for_emails` returns `[]` without a query when `settings.ops_excluded_emails` is empty; otherwise it runs `SELECT user_id FROM ops.user_ids_for_emails($emails::text[])`.
    - `section(con, "excluded_domains", lambda: _ids_for_domains(con), errors)`. `_ids_for_domains` returns `[]` without a query when `INTERNAL_EMAIL_DOMAINS` is empty; otherwise it runs `SELECT id FROM "User" WHERE lower(split_part(email, '@', 2)) = ANY($domains::text[])`.
    - `_env_ids()`, which is `settings.internal_user_ids`.

    A failed section counts as `[]`. Return the ids sorted and de-duplicated.

- [ ] **Step 5: Run the tests and see them pass.** Run `python -m pytest -q`. Expected: all pass.

- [ ] **Step 6: Commit.** `git add backend/bookr_analyst/live.py backend/bookr_analyst/config.py backend/requirements-dev.txt backend/pytest.ini backend/tests CLAUDE.md .env.example render.yaml && git commit -m "Live reads: read-only transactions on production, sections, cache, excluded accounts"`

---

### Task 2: Phase 0, read-only production check

**Files:**
- Create: `backend/scripts/check_live.py`
- Create, from the run's output: `docs/superpowers/live-check-2026-12-07.md`

**Interfaces:**
- Consumes `live.transaction()` and `live.section()` from Task 1.
- Produces `EXPECTED: dict[str, list[str]]`, the allow-list of tables and columns that live queries may read (Global Constraints), and `main(argv) -> int` (exit code). Task 5 adds a `--readers` option.

`EXPECTED` (keys are qualified table names):

| Table | Columns |
|---|---|
| `public."User"` | id, createdAt, deletedAt, signupSource, email*, passwordHash*, phone* (*WHERE/FILTER only) |
| `public."UserIdentity"` | userId, provider |
| `public."ChatSession"` | id, userId, createdAt, isGroupChat |
| `public."Message"` | id, chatSessionId, userId, role, kind, content, metadata, createdAt, deletedAt |
| `public."ChatSessionMember"` | id, chatSessionId, userId, role, status, joinedAt, endedAt, createdAt |
| `public."ChatMembershipPeriod"` | id, membershipId, visibleFrom, endedAt, createdAt |
| `public."ChatInvite"` | id, chatSessionId, channel, createdBy, createdAt, revokedAt |
| `public."ChatInviteRedemption"` | id, inviteId, membershipId, userId, redeemedAt |
| `public."FlightSearchRequest"` | id, chatSessionId, userId, createdAt, originCode, destinationCode, departureDate, isRoundTrip |
| `public."FlightSearchResult"` | id, searchRequestId |
| `public."FlightOption"` | id, searchRequestId, searchResultId |
| `public."HotelSearchRequest"` | id, chatSessionId, userId, createdAt, destinationName |
| `public."HotelSearchResult"` | id, searchRequestId, createdAt |
| `public."FlightBooking"` | id, userId, chatSessionId, status, createdAt, updatedAt, ticketedAt, cancelledAt, amountPayable, walletAmount, currency, failureReason, paymentOrderId, paymentTransactionId, paymentStatus, provider, providerBookingId, confirmationEmailSentAt, fareSnapshotJson, bookResponseJson |
| `public."HotelBookingState"` | id, userId, chatSessionId, status, createdAt, updatedAt, cancelledAt, amount, walletAmount, currency, failureReason, paymentOrderId, isHold, refundAmount, cancellationCharge, stay |
| `payments."PaymentOrder"` | id, userId, status, referenceType, referenceId, razorpayOrderId, authorizedAt, capturedAt, voidedAt, createdAt |
| `payments."PaymentTransaction"` | id, orderId, status, method, amount, errorDescription, razorpayPaymentId, createdAt |
| `payments."Refund"` | id, transactionId, status, amount, createdAt |
| `public."Wallet"` | id, userId |
| `public."WalletEntry"` | id, walletId, kind, status, amount, referenceType, referenceId, createdAt, updatedAt |
| `public."SupportTicket"` | id, number, userId, status, priority, createdAt, lastMessageAt, closedAt |
| `public."Referral"` | createdAt, rewardedAt, status, referrerUserId, refereeUserId |
| `public."AnalyticsEvent"` | userId, eventName, eventAt, platform, chatSessionId, properties |
| `public."SourceVisit"` | visitorId, source, rawSource, landingPath, referrerHost, createdAt |
| `public."AssistantMessageFeedback"` | id, isPositive, comment, messageId, chatSessionId, userId, createdAt |
| `public."LlmCallLog"` | chatSessionId, task, model, success, latencyMs, costUsd, createdAt |
| `public."UnifiedChatFlowState"` | chatSessionId, currentFlow, flightState, createdAt, updatedAt |
| `public."HotelCatalogueSyncRun"` | status, startedAt, finishedAt |

`ops` objects: `ops.activity` (view), `ops.accounts_created(timestamp,timestamp)`, `ops.user_ids_for_emails(text[])`, `ops.payment_webhooks(timestamp)`.

- [ ] **Step 1: Implement `check_live.py`.** It prints markdown to stdout, one read-only transaction, with one `section` per check:
  1. **The connection:** `current_user`, `SHOW transaction_read_only` (must be `on`), `SHOW statement_timeout` (must be `8s`).
  2. **Empty excluded list:** run `SELECT NOT ('x' = ANY($excluded::text[]))` with `{"excluded": []}`. It must return `true`.
  3. **Each `EXPECTED` table:**
     - whether it exists (`to_regclass`)
     - `has_table_privilege(current_user, t, 'SELECT')`
     - expected columns missing from `information_schema.columns`
     - all columns with their types
     - `reltuples` as an estimate
     - `pg_indexes.indexdef` lines
  4. **Each `ops` object:** whether it exists (`to_regclass` / `to_regprocedure`), plus `has_function_privilege(…, 'EXECUTE')` or `has_table_privilege(…, 'SELECT')`.
  5. **JSON keys.** These are keys and short type values only, from the newest 500 rows of each source, through `jsonb_object_keys` on `::jsonb`:
     - `FlightBooking.fareSnapshotJson`: the top level, the `tripInfo` element keys (when it is an array, its elements' keys), and `planLeg`
     - `HotelBookingState.stay`
     - `Message.metadata`: the top level, distinct `metadata->'card'->>'type'`, and distinct `metadata->'systemNotice'->>'kind'`
  6. **Timing:** the milliseconds for each check.

  The exit code is `1` when any table, expected column, privilege or `ops` object is missing, or when check 1 or 2 fails. Otherwise it is `0`.

- [ ] **Step 2: Run it against production.** This needs a machine whose `.env` has `SOURCE_DATABASE_URL` set to the read-only login. If this machine has no `.env`, ask the founder to run `! cd backend && python scripts/check_live.py > ../docs/superpowers/live-check-2026-12-07.md; echo exit=$?`.
  Expected: `exit=0`, and the report says `transaction_read_only: on`, `statement_timeout: 8s` and `empty excluded list keeps rows: true`.

- [ ] **Step 3: Gate.** If the exit code is 1, stop. Bring the missing items to the founder before Task 5. A missing `User` grant, for example, blocks sign-up methods and email domains. Otherwise read the report and note in it:
  - any table near or over 1M rows without a `createdAt` index
  - the JSON keys phase 2 needs

- [ ] **Step 4: Commit.** `git add backend/scripts/check_live.py docs/superpowers/live-check-2026-12-07.md && git commit -m "Phase 0: read-only production check and its report"`

---

### Task 3: Ranges and comparisons

**Files:**
- Create: `backend/bookr_analyst/ranges.py`
- Test: `backend/tests/test_ranges.py`

**Interfaces:**
- Produces:
  - `class RangeError(ValueError)`
  - `@dataclass(frozen=True) class Range` with fields `preset: str`, `start: datetime`, `end: datetime`, `prev_start: datetime`, `prev_end: datetime` (all naive UTC), `key: str` (the preset, or `custom:YYYY-MM-DD:YYYY-MM-DD`), `label: str`, `previous_label: str`
  - `parse_range(range_: str | None, frm: str | None, to: str | None, now: datetime) -> Range`
  - `change(value, prev) -> str | None`
  - `compare_numbers(cur: dict, prev: dict | None) -> dict`, the port of `ops-dashboard/src/compare.js`
  - `ist_day(column: str) -> str`, returning `({column} + interval '5 hours 30 minutes')::date`
  - `MAX_DAYS = 92`
- The label format is `"07 Dec 00:00 – 07 Dec 14:32 IST"`, as in Bookkr Ops `labelOf`.

- [ ] **Step 1: Write the failing tests.** `NOW = datetime(2026, 12, 7, 9, 2)`, which is 14:32 IST. `u(…)` is shorthand for a naive `datetime`.

```python
def test_today():
    r = parse_range(None, None, None, NOW)
    assert (r.preset, r.start, r.end) == ("today", u(2026,12,6,18,30), NOW)
    assert (r.prev_start, r.prev_end) == (u(2026,12,5,18,30), u(2026,12,6,9,2))
    assert r.label == "07 Dec 00:00 – 07 Dec 14:32 IST" and r.key == "today"

def test_yesterday():
    r = parse_range("yesterday", None, None, NOW)
    assert (r.start, r.end, r.prev_start, r.prev_end) == (u(2026,12,5,18,30), u(2026,12,6,18,30), u(2026,12,4,18,30), u(2026,12,5,18,30))

def test_7d_and_30d_are_rolling():
    r = parse_range("7d", None, None, NOW)
    assert (r.start, r.end, r.prev_start, r.prev_end) == (u(2026,11,30,9,2), NOW, u(2026,11,23,9,2), u(2026,11,30,9,2))
    assert parse_range("30d", None, None, NOW).start == u(2026,11,7,9,2)

def test_month_and_its_previous():
    r = parse_range("month", None, None, NOW)
    assert (r.start, r.prev_start, r.prev_end) == (u(2026,11,30,18,30), u(2026,10,31,18,30), u(2026,11,7,9,2))

def test_month_previous_never_past_its_end():
    r = parse_range("month", None, None, u(2026,3,31,6,0))   # 31 Mar 11:30 IST
    assert (r.prev_start, r.prev_end) == (u(2026,1,31,18,30), u(2026,2,28,18,30))

def test_ist_midnight_edge():
    assert parse_range("today", None, None, u(2026,12,6,18,29)).start == u(2026,12,5,18,30)
    assert parse_range("today", None, None, u(2026,12,6,18,31)).start == u(2026,12,6,18,30)

def test_custom():
    r = parse_range(None, "2026-12-01", "2026-12-03", NOW)
    assert (r.start, r.end, r.prev_start, r.prev_end) == (u(2026,11,30,18,30), u(2026,12,3,18,30), u(2026,11,27,18,30), u(2026,11,30,18,30))
    assert r.key == "custom:2026-12-01:2026-12-03"

def test_custom_to_today_ends_now():
    assert parse_range(None, "2026-12-05", "2026-12-07", NOW).end == NOW

@pytest.mark.parametrize("args,msg", [
    ((None, "2026-12-01", "2026-12-08"), "To can't be in the future"),
    ((None, "2026-12-04", "2026-12-03"), "From must be on or before To"),
    ((None, "2026-09-06", "2026-12-07"), "Pick at most 92 days"),
    ((None, "2026-12-01", None), "Use YYYY-MM-DD for from and to"),
    (("90d", None, None), "Unknown range"),
])
def test_range_errors(args, msg):
    with pytest.raises(RangeError, match=msg): parse_range(*args, NOW)

def test_92_days_allowed():
    parse_range(None, "2026-09-07", "2026-12-07", NOW)

def test_change_strings():
    assert [change(120, 100), change(92, 100), change(100, 100), change(5, 0), change(0, 0), change(None, 3)] == \
           ["+20%", "−8%", "0%", "new", None, None]

def test_compare_numbers_nested():
    assert compare_numbers({"a": 1, "b": {"c": 2}}, {"a": 2, "b": {"c": 2}}) == \
        {"a": {"value": 1, "prev": 2, "change": "−50%"}, "b": {"c": {"value": 2, "prev": 2, "change": "0%"}}}
    assert compare_numbers({"a": 3}, None) == {"a": {"value": 3, "prev": None, "change": None}}
```

- [ ] **Step 2: Run the tests and see them fail.** Run `python -m pytest tests/test_ranges.py -q`. Expected: FAIL (no module).
- [ ] **Step 3: Implement `ranges.py`.** It mirrors `ops-dashboard/src/range.js`, except that custom ranges take dates: `start` is IST midnight of `from`, and `end` is `min(IST midnight of to + 1 day, now)`. A `to` date later than today's IST date is the future.
- [ ] **Step 4: Run the tests and see them pass.** Run `python -m pytest -q`. Expected: all pass.
- [ ] **Step 5: Commit.** `git add backend/bookr_analyst/ranges.py backend/tests/test_ranges.py && git commit -m "Ranges and comparisons as on Bookkr Ops (IST, 92-day cap)"`

---

### Task 4: Bookkr admin login

**Files:**
- Create: `backend/bookr_analyst/auth.py`
- Modify: `backend/bookr_analyst/api.py`: delete the basic-auth block (lines 35–49), call `auth.install(app)` right after `app = FastAPI(...)`, and keep `/api/health` open.
- Modify: `backend/bookr_analyst/config.py`: remove `basic_auth_*` and add `backend_url: str` (env `BACKEND_URL`, stripped, trailing `/` removed).
- Modify: `.env.example` and `render.yaml`:
  - Remove `BASIC_AUTH_USER` and `BASIC_AUTH_PASSWORD`.
  - Comment `BACKEND_URL` as "Bookkr API. Also the login: people sign in with their Bookkr admin account. Required on Render."
- Test: `backend/tests/test_auth.py`

**Interfaces:**
- Produces:
  - `class BackendUnreachable(RuntimeError)`
  - `class UrllibHttp`, with `post(path: str, body: dict) -> tuple[int, dict]` and `get(path: str, bearer: str) -> int`. It has a 15 s timeout and raises `BackendUnreachable` on `URLError` or a timeout.
  - `class AdminAuth(http)`:
    - `login(email, password, ip, now: float) -> dict`, returning `{"id": str}`, `{"error": "invalid"}` or `{"error": "locked"}`
    - `is_valid(sid: str | None, now: float) -> bool`
    - `logout(sid: str | None) -> None`
  - `check_config(env: Mapping[str, str], backend_url: str) -> None`, which raises `RuntimeError("BACKEND_URL is required on Render: people sign in with their Bookkr admin account")`
  - `install(app) -> None`: the middleware plus the routes `POST /api/auth/login`, `POST /api/auth/logout` and `GET /api/auth/me`
  - A module-level `_auth: AdminAuth | None`, which is `None` when `BACKEND_URL` is empty
  - Constants: `COOKIE = "ba_session"`, `SESSION_S = 7 * 86400`, `VERIFY_S = 60`, `MAX_FAILURES = 10`, `FAILURE_WINDOW_S = 900`
- Backend contract (as in `ops-dashboard/src/auth.js`):
  - `POST /v1/admin/auth/login {email, password}` returns `{data: {accessToken, refreshToken}}`.
  - `POST /v1/admin/auth/refresh {refreshToken}` returns the same shape.
  - `GET /v1/admin/auth/me` takes a Bearer token and answers 200, 401 or 403.
  - `POST /v1/admin/auth/logout {refreshToken}` is fire-and-forget.
- HTTP behaviour:
  - Without a valid session, every path starting `/api/` gets `401 {"detail": "Log in"}`, except `/api/health` and `/api/auth/login`.
  - Login answers:
    - success: `200 {"ok": true}` plus `Set-Cookie: ba_session=…; HttpOnly; SameSite=Lax; Path=/; Max-Age=604800`, adding `Secure` when the request scheme is https
    - wrong email or password: `401 {"detail": "Wrong email or password"}`
    - locked: `429 {"detail": "Too many attempts. Try again in 15 minutes."}`
    - backend unreachable: `503 {"detail": "Couldn't reach Bookkr to check the login"}`
  - `GET /api/auth/me` returns `{"ok": true, "login": true}` when logged in, or `{"ok": true, "login": false}` when login is off.

- [ ] **Step 1: Write the failing tests.** Use a `FakeBackend(login_ok=True, me_status=200, refresh_ok=True, down=False)` that records calls.
  - `test_login_then_valid`: login returns an `id` of 43 or more characters, and `is_valid(id, now)` is true.
  - `test_wrong_password_invalid`.
  - `test_locks_after_ten_failures_for_15_minutes`: after 10 bad logins from `"1.2.3.4"`, a correct login is `{"error": "locked"}`. At `now + 901` it succeeds.
  - `test_verifies_at_most_once_a_minute`: with `me_status=401` and `refresh_ok=False`, `is_valid` is true at +30 s and false at +61 s.
  - `test_refreshes_token_on_401`: me answers 401 then 200, refresh works, so the session is valid and the stored token is the new one.
  - `test_backend_down_keeps_session`: with `down=True` at +61 s, the session is still valid.
  - `test_backend_down_at_login_raises`: `BackendUnreachable`.
  - `test_session_expires_after_7_days`.
  - `test_logout_ends_session`.
  - `test_check_config`: `RENDER=true` with an empty URL raises. Without `RENDER`, it doesn't.
  - Endpoint tests with `TestClient(api.app)` and `monkeypatch.setattr(auth, "_auth", AdminAuth(FakeBackend()))`:
    - `/api/home` without a cookie gives 401 `{"detail": "Log in"}`.
    - `/api/health` gives 200.
    - A good login gives 200, and its `set-cookie` contains `ba_session=` and `HttpOnly`.
    - The same client then gets a non-401 from `/api/auth/me`.
    - A bad login gives 401 `"Wrong email or password"`.
    - Backend down gives 503.
    - With `_auth=None`, `/api/auth/me` gives `{"ok": True, "login": False}`.
- [ ] **Step 2: Run the tests and see them fail.** Run `python -m pytest tests/test_auth.py -q`.
- [ ] **Step 3: Implement `auth.py` and wire it in.**
  - Port `ops-dashboard/src/auth.js`, with sessions and failures in dicts behind a lock.
  - The middleware reads `auth._auth` at request time, so the tests can swap it.
  - The client IP is `request.client.host`. Uvicorn already runs with `--proxy-headers`.
  - At import, call `check_config(os.environ, settings.backend_url)`.
- [ ] **Step 4: Run the tests and see them pass.** Run `python -m pytest -q`. Expected: all pass.
- [ ] **Step 5: Commit.** `git commit -am "Login with the Bookkr admin account (replaces the shared password)"`, also adding `auth.py` and the test.

---

### Task 5: Home readers

**Files:**
- Create: `backend/bookr_analyst/readers/__init__.py`, `readers/bookings.py`, `readers/users.py`, `readers/support.py`, `readers/payments.py`
- Modify: `backend/scripts/check_live.py`: add `--readers`.

**Interfaces:**
- Consumes `live.not_excluded`, `live.in_window` (Task 1) and `ranges.parse_range`, `ranges.ist_day`, `ranges.compare_numbers` (Task 3).
- Every reader takes `con` (a `db.Con` inside `live.transaction()`) and `excluded: list[str]`. It binds `$start`/`$end`, or `$now`, plus `$excluded`, all naive UTC. Output keys are snake_case.

`readers/bookings.py`
- `read_products(con, start, end, excluded) -> dict` returns `{"flights": P, "hotels": P}`, where `P` = `{confirmed, with_wallet, not_inr, inr_confirmed, gbv, wallet, cancelled, failed, abandoned}`.
- It ports `readProduct` in `ops-dashboard/src/queries/bookings.js`, with `PRODUCTS` as defined there.
- `abandoned` is flight `status='FAILED' AND "failureReason" = 'User abandoned payment'`, and `0` for hotels.
- `gbv` and `wallet` are rounded to the paisa.

- `read_daily(con, start, end, excluded) -> list[dict]` returns `[{day: "YYYY-MM-DD", flights, hotels, signups}]`.
- There is one row per IST day from `start` to `end`, zeros included (`generate_series`).
- flights and hotels are confirmed bookings by `ist_day("createdAt")`. signups come from `ops.accounts_created(start, end)` by `ist_day(created_at)`.

`readers/users.py`
- `read_signups(con, start, end, excluded) -> {"accounts": int}` ports `readSignups`' accounts query (`ops.accounts_created`).
- `read_signup_methods(con, start, end, excluded) -> {"email", "google", "apple", "other", "with_phone", "guests"}`:
  - **email, google, apple, other:** accounts from `ops.accounts_created` joined to `"User"`. The method is Email when `"passwordHash" IS NOT NULL`, else Google or Apple from `"UserIdentity".provider`, else other (the TV Stats rule, `tools/tv-stats/server.js:154`).
  - **with_phone:** `coalesce(trim(u.phone), '') <> ''`.
  - **guests:** `"User"` rows created in the window where `left(id, 6) = 'guest_' OR email LIKE '%@anonymous.bookkr.local'`.
  - These are separate from `read_signups`, so a missing `User` grant blanks only this.
- `read_active_people(con, start, end, excluded)` and `read_user_counts(con, now, excluded)` port `readActivePeople` and `readLiveUsers` + `readUserCounts` (`users.js`, `metrics.js`), with `ACTIVE_WINDOW` = 5 min and `CLOCK_AHEAD` = 5 min. They return `{"accounts": {...}, "guests": {...}}`. `week` is already compared.

`readers/support.py`
- `read_raised(con, start, end, excluded) -> {"raised": int}`: `"SupportTicket"` rows created in the window.
- `read_support_now(con, now, excluded) -> {"open", "awaiting", "high", "medium", "low", "oldest_wait_min", "over_24h"}`:
  - `open`: `"closedAt" IS NULL`
  - the rest: `readSupportAwaiting` (`status = 'OPEN'`)

`readers/payments.py`
- `read_paid_not_booked(con, now, excluded) -> list[{product, booking_id, payment_id, inr, state, age_min}]`
- `read_stuck(con, now, excluded) -> list[{product, booking_id, status, age_min}]`
- Both port the SQL of `payments.js` verbatim, with `LIVE_DAYS = 30`, `STUCK_MINUTES = 30` and `LIMIT 20`.

Port rule for every reader: keep the Ops SQL and change only the placeholders:
- `$1` becomes `$start`, or `$now` in live readers
- `$2` becomes `$end`
- `$3` becomes `$excluded`
- `notExcluded(…)` becomes `live.not_excluded(…)`
- the camelCase output aliases become snake_case

- [ ] **Step 1: Implement the readers.**
- [ ] **Step 2: Add `--readers` to `check_live.py`.**
  - For `today` and `30d`, run every reader in its own `live.section`. Give live readers `now` (`datetime.now(timezone.utc).replace(tzinfo=None)`) and give the others `Range.start`/`end`.
  - Print each reader's milliseconds and its numbers. For lists, print only the row count, never ids.
  - The exit code is 1 when any reader errors.
- [ ] **Step 3: Run it against production.** As in Task 2, Step 2, this is the founder's `!` command when this machine has no `.env`: `cd backend && python scripts/check_live.py --readers`. Expected: `exit=0`, and every reader under 1000 ms.
- [ ] **Step 4: Check the numbers against Bookkr Ops.** With the Ops board open on Today, these must match:
  - flights and hotels confirmed, and GBV
  - new accounts
  - tickets awaiting reply
  - paid-not-booked count

  Any difference must come only from Analyst's extra `INTERNAL_*` exclusions; check that by running once with them empty. Note the comparison in the report file.
- [ ] **Step 5: Run the tests.** Run `python -m pytest -q`. Expected: still green.
- [ ] **Step 6: Commit.** `git add backend/bookr_analyst/readers backend/scripts/check_live.py docs/superpowers/live-check-2026-12-07.md && git commit -m "Home readers ported from Bookkr Ops, checked against production"`

---

### Task 6: `GET /api/home`

**Files:**
- Create: `backend/bookr_analyst/home_api.py`, `router = APIRouter(prefix="/api")`, included in `api.py` next to `_ops_router`
- Test: `backend/tests/test_home_api.py`

**Interfaces:**
- Consumes Tasks 1, 3 and 5.
- Produces `utcnow() -> datetime` (naive UTC, replaced in tests).
- Test seams: `home_api` calls `live.transaction`, `live.section`, `live.cached` and `live.excluded` through the module (`from . import live`). It imports each reader by name (`from .readers.bookings import read_products, read_daily`, and so on), so tests patch `home_api.read_products` and the others.
- Produces `GET /api/home?range=&from=&to=` (the contract for Task 8). `Cmp` is `{"value", "prev", "change"}`.

```
{"range": {"preset", "label", "previous_label", "from": "YYYY-MM-DD"|null, "to": "YYYY-MM-DD"|null},
 "read_at": "<UTC ISO, Z>", "excluded_accounts": int,
 "bookings":    {"flights": {k: Cmp}, "hotels": {k: Cmp}} | null,
 "signups":     {"accounts": Cmp, "email": Cmp, "google": Cmp, "apple": Cmp, "other": Cmp, "with_phone": Cmp, "guests": Cmp} | null,
 "support":     {"raised": Cmp} | null,
 "support_now": {open, awaiting, high, medium, low, oldest_wait_min, over_24h} | null,
 "needs_action": {"paid_not_booked": [...], "paid_not_booked_inr": float, "stuck": [...]} | null,
 "live":        {"active_now": {...}, "users": {...}} | null,
 "daily":       [{day, flights, hotels, signups}] | null,
 "errors":      {section_name: message}}
```

- Section names, which are also the keys in `errors`: `bookings`, `signups`, `signup_methods`, `support`, `support_now`, `paid_not_booked`, `stuck`, `active_now`, `users`, `daily`, `excluded_emails`, `excluded_domains`.
- A missing `signup_methods` leaves `signups` holding only `accounts`. `needs_action` is null only when both of its lists failed.
- `daily` is null for `today` and `yesterday`.
- The response is cached as `live.cached(f"home:{range.key}", 20, …)`.
- Errors:
  - `RangeError` → `400 {"detail": message}`
  - `LiveUnavailable` → `503 {"detail": message}`

- [ ] **Step 1: Write the failing tests.**
  - Monkeypatch `live.transaction` to yield a `FakeCon`, `live.excluded` to return `{"ids": [], "accounts": 0}`, `auth._auth = None`, and every reader in `home_api` to a stub that records its `(start, end)` or `now` and returns fixed numbers. Call `live.clear_cache()` in a fixture.
  - `test_home_compares_with_previous_window`: `?range=7d` gives `bookings.flights.confirmed == {"value": 3, "prev": 2, "change": "+50%"}`. The recorded windows equal `parse_range("7d", …)`'s start/end and prev pair. Freeze `home_api.utcnow` to `NOW`.
  - `test_daily_only_for_longer_ranges`: `today` gives `daily is None`, and `7d` gives a list.
  - `test_failed_section_blanks_only_itself`: the bookings stub raises `UndefinedTable`. Then `bookings is None`, `errors["bookings"]` starts "Not readable yet", and `signups` is still present.
  - `test_bad_range_400`: `?range=90d` gives 400 `{"detail": "Unknown range"}`.
  - `test_cached_for_20_seconds`: two calls within the TTL call the stubs once.
  - `test_live_unavailable_503`: the transaction raises `LiveUnavailable("Bookkr's database is busy, try again in a moment")`, giving 503 with that detail.
- [ ] **Step 2: Run the tests and see them fail.** Run `python -m pytest tests/test_home_api.py -q`.
- [ ] **Step 3: Implement `home_api.py`.**
  - Read `now = utcnow()` once.
  - In one `live.transaction()`, read the range sections for the current window and then the previous one, and compare them with `compare_numbers`. Then read the `now` sections.
  - Each reader is wrapped in `live.section`. Wrap the whole endpoint body in `live.cached`.
  - Log `home <key> <ms>` once per uncached read.
- [ ] **Step 4: Run the tests and see them pass.** Run `python -m pytest -q`.
- [ ] **Step 5: Exercise it against production.** This needs `.env`. Run `uvicorn bookr_analyst.api:app --port 8000` with `BACKEND_URL` empty, then `time curl -s 'localhost:8000/api/home?range=today' | head -c 600`. Expected: JSON with an empty `errors` and under 1 s. A second call is under 50 ms.
- [ ] **Step 6: Commit.** `git add backend/bookr_analyst/home_api.py backend/bookr_analyst/api.py backend/tests/test_home_api.py && git commit -m "Home endpoint: live, one transaction, sections, 20 s cache"`

---

### Task 7: The shell (range in the URL, login, menu, phone layout)

**Files:**
- Modify: `frontend/src/filters.tsx`, `frontend/src/api.ts`, `frontend/src/App.tsx`, `frontend/src/nav.tsx`, `frontend/src/styles.css`, `frontend/src/components.tsx` (wrap `Table`'s `<table>` in `<div className="table-scroll">`)
- Create: `frontend/src/pages/Login.tsx`

**Interfaces:**
- `filters.tsx`:
  - `Preset = "today" | "yesterday" | "7d" | "30d" | "month" | "custom"`.
  - `PRESETS` labels: Today, Yesterday, 7 days, 30 days, This month, Custom. The default is `today`.
  - `rangeParams()` returns `{range: preset, days: 7|30}` for 7d/30d, `{range: preset, days: 30}` for the other presets, and `{from, to}` for custom. The `days` value keeps the old pages' `_window` working.
  - `excludeInternal` is always `true`, with no setter, so the toggle goes. Delete its uses.
  - Custom Apply refuses more than 92 days with "Pick at most 92 days", and its `max` is today.
- URL sync:
  - When a location's query has `range` or `from`/`to`, the state adopts it.
  - Otherwise the current state is written into the URL with `replace`.
  - It is still saved to localStorage.
  - The result: a copied link opens the same range, and moving between pages keeps it.
- `api.ts`:
  - `getJSON` sends `credentials: "same-origin"`. On a 401 it dispatches `new Event("ba:login")` before throwing.
  - `useApi(path, extra, opts)` gains `opts.pollMs?: number`: it re-fetches every `pollMs` while `document.visibilityState === "visible"`.
  - It also gains an in-memory cache per request URL. A repeat visit shows the cached data at once and re-fetches when the data is older than 20 s. Nothing is prefetched.
- `App.tsx`:
  - On start, call `GET /api/auth/me`. A 401 or the `ba:login` event renders `<Login onDone={…} />` instead of the app.
  - When `login` is true, the sidebar footer has "Log out", which POSTs `/api/auth/logout` and shows Login.
  - `"/"` and unknown paths redirect to `/home`.
  - The sidebar holds `NAV_NEW` (only Home in this phase), then a section heading "Old pages" with today's `NAV`.
  - `SyncStatus` and its Refresh button render only when the path belongs to an old page.
- `Login.tsx`:
  - Email and password fields and a "Log in" button.
  - It shows the API's `detail` text on 401, 429 or 503.
  - On success it calls `onDone`.
- `nav.tsx`: add `export const NAV_NEW: Section[] = [{ path: "/home", label: "Home", icon: "🏠", subs: [] }]`.
- `styles.css` at `max-width: 800px`:
  - The sidebar is hidden. A "☰ Menu" button in the top bar toggles `.shell.menu-open`, which shows the sidebar as a full-height overlay, and choosing a link closes it.
  - `.topbar` and `.content` get 12px padding.
  - `.seg` scrolls sideways (`overflow-x: auto; flex-wrap: nowrap`).
  - `.kpis` uses `minmax(150px, 1fr)`, so a 390px screen shows 2 tiles per row.
  - `.table-scroll` has `overflow-x: auto`.

- [ ] **Step 1: Implement the changes above.**
- [ ] **Step 2: Build.** Run `cd frontend && npm run build`. Expected: exit 0, with no TypeScript errors.
- [ ] **Step 3: Check it by hand.** Run the backend from Task 6 with `npm run dev`, then:
  1. Choosing 7 days puts `?range=7d` in the URL. A reload keeps it. Opening `/overview/bookings` keeps it, and the old page shows 7-day numbers.
  2. A custom range of 93 days is refused.
  3. With `BACKEND_URL` set to the real API, the app opens on Login. A wrong password shows "Wrong email or password". A real admin account gets in, and Log out returns to Login.
  4. In Chrome devtools at 390×844, Menu opens and closes the navigation, and the range buttons scroll.
  5. Refresh data still works on an old page.
- [ ] **Step 4: Commit.** `git add frontend/src && git commit -m "Shell: range in the URL, admin login screen, Old pages group, phone layout"`

---

### Task 8: Home page

**Files:**
- Create: `frontend/src/pages/Home.tsx`, with a route `/home` in `App.tsx`

**Interfaces:**
- Consumes `GET /api/home` (Task 6), `GET /api/services` (existing, `overall.label` and `rows[]`), `useApi` with `pollMs` (Task 7), and `KpiC`, `Card`, `TimeLines`, `fmtINR`, `fmtNum`.

Layout, in this order. Rows 1 and 2 must fit the first phone screen.
1. **Four tiles** (`.kpis`):
   - Flights confirmed: `bookings.flights.confirmed`, sub "GBV ₹…", click → `/overview/bookings`.
   - Hotels confirmed: same, for hotels.
   - New sign-ups: `signups.accounts`, sub "Email n · Google n · Apple n · Guests n", click → `/growth/signups`.
   - Support tickets raised: `support.raised`, sub "Open n · Awaiting reply n (oldest 2 h)", click → `/ops/support`.

   A tile whose section is null shows "—" with the sub "Couldn't read this" and the `errors[...]` text as its title.
2. **Needs action** (a red card, shown only when non-empty):
   - "Paid, not booked: n (₹x)"
   - "Paid, stuck at TripJack: n"
   - "Tickets waiting over 24 h: n"

   Each line links to `/ops/attention`.
3. **Service line** from `/api/services`: "All services OK" when `overall.level === "up"`. Otherwise `overall.label` and the names of rows whose status isn't `up`. It links to `/quality/operations`.
4. **Live line**:
   - "Active now: n accounts · n guests"
   - "Today n (yesterday n)"
   - "This week n (`users.accounts.week.change` vs the week before)"
5. **Chart**: `TimeLines` of `daily`, with the series Flights, Hotels and Sign-ups. It is hidden when `daily` is null.

- The header reads "Updated HH:MM:SS" from `read_at` in IST. The page polls every 60 s (`pollMs: 60000`).
- Numbers that ignore the range carry a small "now" tag (`<span className="tag">now</span>`): Open, Awaiting reply, Needs action, the service line and the live line.
- Phase 1 links tiles to the old pages. Plans 2 and 3 repoint them to the new Bookings list and Users pages.
- The footer says "{excluded_accounts} team and test accounts left out".

- [ ] **Step 1: Implement `Home.tsx` and its route.**
- [ ] **Step 2: Build.** Run `npm run build`. Expected: exit 0.
- [ ] **Step 3: Check against production by hand.**
  - The Today and Yesterday numbers match the Ops board's for the same range, as in Task 5, Step 4.
  - At 390×844, rows 1 and 2 are visible without scrolling.
  - Breaking a section stubbed in dev shows "Couldn't read this" on that tile only. For example, point `read_products` at a wrong table name locally, then revert.
  - Switching to 30 days shows the chart.
  - Leaving the tab hidden for 2 minutes makes no requests (devtools Network).
- [ ] **Step 4: Commit.** `git add frontend/src && git commit -m "Home: bookings, sign-ups, tickets, needs action, services, live users"`

---

### Task 9: Ship phase 1

**Files:**
- Modify: `README.md`:
  - Add a "Live data and login" section covering what reads live, the 20 s cache, the 92-day cap, `OPS_EXCLUDED_EMAILS` and the admin login.
  - Mark Refresh data as "old pages only".
- Modify: `TRACKER.md`: add "Phase 1 of the simplification (spec 2026-12-07) shipped: Home live, admin login", and note that follow-on plans 2–7 are written after `live-check-2026-12-07.md`.

- [ ] **Step 1: Run the whole check.**
  - `cd backend && python -m pytest -q`: all pass.
  - `cd frontend && npm run build`: exit 0.
  - `docker build -t bookr-analyst .`: exit 0.
- [ ] **Step 2: Check the image starts as Render would.** Run `docker run --rm -e RENDER=true -e BACKEND_URL= bookr-analyst`. Expected: it exits with "BACKEND_URL is required on Render: people sign in with their Bookkr admin account".
- [ ] **Step 3: Commit.** `git add README.md TRACKER.md && git commit -m "Docs: live data and admin login"`
- [ ] **Step 4: Log the session.** Run `.claude/hooks/agent-log.sh "Phase 0–1 of the Analyst simplification: live reads, admin login, range in URL, Home" "Render needs BACKEND_URL and OPS_EXCLUDED_EMAILS before deploy"`.
- [ ] **Step 5: Hand over.** Tell the founder:
  - the branch name
  - the test, build and docker results
  - the phase 0 report's gaps
  - the parity result
  - that deploying needs `BACKEND_URL` and `OPS_EXCLUDED_EMAILS` set on Render first, and needs their OK to push and deploy
