# Bookr Analyst live sections Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every page except Tech & AI issues reads Bookkr's database live. The menu becomes:
- Home
- Bookings (Bookings, Payments, Demand)
- Users
- Funnel
- Groups
- Support
- Conversations
- Tech & AI issues

The local catch-up job feeds Tech & AI issues.

**Architecture:**
- Each section has a `*_api.py` router with its readers in `readers/`, built on `live.py`'s read-only transactions, sections and cache, as Home already is.
- A shared helper reads the current and previous windows at the same time and compares them.
- The React pages reuse `KpiC`, `Card`, `Table`, `TimeLines` and `Bars` and the range bar.
- Tech & AI issues reads the `friction` schema, which the laptop job writes.

**Tech Stack:** FastAPI, psycopg 3 (ClientCursor, `$name` placeholders via `db.to_pg`), React 18 + Vite + TS, recharts, pytest + httpx. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-07-analyst-simplification-design.md`: §5 (pages), §7 (definitions), §14 (amendments). Production check: `docs/superpowers/live-check-2026-12-08.md`.

## Global Constraints

**Read-only, always**
- Production is only read, inside `live.transaction()`. Never run DDL or DML, a sync, `friction --reset` or any write, with any tool (CLAUDE.md rule 1).
- To try live queries locally, use `backend/.env` through `live.transaction()`: a read-only role and transaction, 8 s per statement. Run the local server as `FRICTION_DAILY_AT= BACKEND_URL= .venv/bin/python -m uvicorn bookr_analyst.api:app --port 8011`, which turns off the daily scheduler and the login. Never start it without those overrides.

**What may leave the database**
- Never select email, phone, names, `passwordHash`, traveller details, PNR, document numbers or whole request/response JSON. A JSON value is read only as the listed sub-keys, extracted in SQL. `pnr` and `ticketNumbers` appear only as `IS NOT NULL` or `cardinality()`.
- Free text (chat messages, failure reasons, feedback comments, card JSON) goes through `masking.mask_text` / `masking.mask_obj` before it leaves the API.
- Emails are shown only as `masking.mask_email(email)` → `a•••@gmail.com` (first character, `•••`, the domain). Guest addresses (`@anonymous.bookkr.local`) become `None`.

**Definitions (§7.2)**
- Ranges come from `ranges.parse_range`: Today, Yesterday, 7d, 30d, This month, Custom ≤ 92 days, IST.
- Every range number is compared with `ranges.compare_numbers`.
- Confirmed: flight status `BOOKED`/`TICKETED`, hotel status `CONFIRMED`.
- Flights and hotels are never summed.
- Money is INR only. Flight `amountPayable` is in rupees; hotel `amount` and every `walletAmount` and payments amount are in paise.
- Excluded accounts: `live.excluded_ids(errors)`. Every per-user number uses `live.not_excluded('"col"')` with `$excluded`.
- A booking belongs to the window of its `createdAt`. A chat belongs to the window of its `createdAt`.

**Pages and requests**
- Each page makes one request per tab view, cached 20 s per range (`live.cached`). Detail requests load on click.
- Lists are paged at 50.
- Each section is wrapped in `live.section`, so a failure blanks only that section and sets `errors[name]`.
- Old pages stay in the menu under "From the synced copy" until their live replacement ships. That task removes them from the menu.

**Tests and logging**
- Every task ends with:
  - `cd backend && .venv/bin/python -m pytest -q` green
  - `cd frontend && npm run build` green
  - a run of its new readers against production, recording ms and row counts in the report (never ids or text)
- Commit messages end with a blank line and `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Any free text or JSON reaching the browser:** it must be masked, and no personal-data column may be selected. Each API task's tests assert this with the guard from `tests/test_readers.py` (`_select_list`), extended to their SQL.
2. **A booking or chat with no chat, no payment order, or legs missing from `tripInfo`:** the detail still opens, with "—" for missing parts, never a 500. This is tested with zero-row fakes.
3. **Custom ranges and the 92-day cap on every new endpoint:** a bad range gives 400 with the `RangeError` message.
4. **A section that can't be read:** that section is null, `errors[name]` is set, and the rest of the page still loads. Tested once per endpoint.
5. **Tech & AI issues for a range with no analysed days:** it says "0 of N days analysed", not an empty success. Tested.

---

### Task 1: Shared live-page helper + Bookings API

**Files:**
- Create `backend/bookr_analyst/live_page.py`, `backend/bookr_analyst/bookings_api.py`, `backend/bookr_analyst/readers/booking_detail.py`
- Modify `readers/bookings.py`, `masking.py`, `api.py` (include the router), `scripts/check_live.py` (EXPECTED: drop `FlightOption.searchRequestId`; add `FlightBooking.ticketNumbers`, `pnr`, `bookRequestJson`, `conditionsJson`, `pricingRules` for `IS NOT NULL`/`cardinality` use)
- Tests `backend/tests/test_bookings_api.py`

**Interfaces (produces)**
- `live_page.range_or_400(range_, frm, to, now) -> Range`: raises `HTTPException(400, str(RangeError))`.
- `live_page.compared(r, ids, readers: dict[str, Callable[[con, start, end, ids], dict]]) -> tuple[dict[str, dict | None], dict[str, str]]`
  - Reads the current window and the previous window at the same time, each in its own `live.transaction()`.
  - Returns `{name: compare_numbers(cur, prev) | None}` and the errors. A previous-window error is set with `setdefault`.
- `live_page.read(name_readers: dict[str, Callable[[con], T]]) -> tuple[dict[str, T | None], dict[str, str]]`: one transaction, one section per reader.
- `masking.mask_email(email: str | None) -> str | None`.
- `GET /api/bookings` → `{range, read_at, excluded_accounts, numbers: {flights: {k: Cmp}, hotels: {k: Cmp}} | null, daily: [{day, flights, hotels, flights_gbv, hotels_gbv}] | null, errors}`
  - `numbers` uses `read_products`.
  - `daily` is a new `read_daily_bookings(con, start, end, ids)`.
  - `daily` is null for today and yesterday.
- `GET /api/bookings/list?range|from|to&product=all|flights|hotels&status=confirmed|pending|failed|cancelled|abandoned|all&offset=0` → `{rows, total, offset, limit: 50}`
  - Row fields:
    - `product`, `id`
    - `created_at` (UTC ISO with `Z`)
    - `route` (flight: `tripInfo` first `from` → last `to`; hotel: `stay.hotelName`)
    - `airline` (`tripInfo[0].airline`), `legs`, `travellers` (`jsonb_array_length(bookRequestJson->'travellers')`)
    - `amount_inr`, `wallet_inr`
    - `status`, `failure_reason` (masked, 200 chars)
    - `guest`
    - `user` (first 8 characters of the user id)
    - `chat_session_id`
  - Default `status=confirmed`, newest first.
  - Status groups:
    - flight pending: `PENDING`, `PENDING_BOOK`, `PENDING_PAYMENT`
    - hotel pending: `INITIATED`, `ORDER_CREATED`, `AUTHORIZED`, `BOOK_PENDING`, `CAPTURE_PENDING`, `VOID_PENDING`
    - abandoned: flight `FAILED` with `failureReason = 'User abandoned payment'`
    - failed: flight `FAILED` otherwise; hotel `FAILED` or `ABORTED`
- `GET /api/bookings/{product}/{id}` → 404 if not found, otherwise:

  ```
  {booking: {product, id, status, created_at, ticketed_at, cancelled_at,
             amount_inr, wallet_inr, card_inr, currency,
             provider_booking_id_present, pnr_present, ticket_count, confirmation_email_sent,
             failure_reason, fare_name, is_lcc, travellers,
             legs: [{direction, from, to, departure_time, arrival_time, airline, flight_number}],
             hotel: {hotel_name, room_name, check_in, check_out, nights, is_hold,
                     refund_inr, cancellation_charge_inr} | null},
   payment: {order: {status, amount_inr, authorized_at, captured_at, voided_at} | null,
             attempts: [{at, method, status, amount_inr, error}],
             refunds: [{at, status, amount_inr}],
             wallet: [{at, kind, status, amount_inr}],
             webhooks: [{at, event}]},
   user: {id_short, guest, signed_up_at, method, source, masked_email, bookings, chats},
   chat_session_id,
   also_in_chat: [{product, id, status}],
   errors}
  ```

  - Legs: `tripInfo` elements (`from`, `to`, `departureTime`, `arrivalTime`, `airline`, `flightNumber`, `direction`). If `tripInfo` is missing, fall back to `fareSnapshotJson.trips[].segments[]` (`departure.iata/time`, `arrival.iata/time`, `marketingCarrier.name/flightNumber`). This mirrors Bookkr's `bookingItinerary.ts`.
  - Payment: the order through `FlightBooking.paymentOrderId`, else `PaymentOrder.referenceType/referenceId`. Webhooks via `ops.payment_webhooks` filtered by the order's `razorpayOrderId`.
  - `method`: Email if `passwordHash IS NOT NULL`, else Google, else Apple (from `UserIdentity`), else other.

- [ ] **Step 1: Write failing tests** in `test_bookings_api.py`, using the `tests/test_home_api.py` fixture style (fake transaction; readers patched on the module):
  - `test_bookings_compares_windows`
  - `test_daily_null_for_today`
  - `test_list_filters_status_and_pages`: the reader receives `status='pending'`, `offset=50`
  - `test_detail_404`
  - `test_detail_missing_parts_render`: order None, no legs, no chat → 200 with `payment.order is None` and `legs == []`
  - `test_bad_range_400`
  - `test_masked_email`: `mask_email("ab@gmail.com") == "a•••@gmail.com"`; a guest address gives None; None gives None
  - `test_no_personal_columns_selected`: run every SQL in `readers/booking_detail.py` and `readers/bookings.py` through the `_select_list` guard
- [ ] **Step 2:** Run the tests and see them fail.
- [ ] **Step 3:** Implement the helper, readers and router. `home_api` keeps its own code; don't refactor it now.
- [ ] **Step 4:** Run the tests and see them pass. Then run each new reader once against production with today and 30d, and note the ms and counts in the report.
- [ ] **Step 5:** Commit.

### Task 2: Live chat view API

**Files:**
- Create `backend/bookr_analyst/chats_api.py`, `readers/chat.py`
- Tests `backend/tests/test_chats_api.py`

**Interfaces**
- `GET /api/chats/{id}` → 404 if not found, otherwise:

  ```
  {chat: {id, created_at, is_group, user: {id_short, guest}, members},
   messages: [{at, role, kind, text, card_type, card}],
   searches: {flights: [{at, from, to, date, return_date, adults, results}],
              hotels: [{at, destination, check_in, check_out, results}]},
   bookings: [{product, id, status, amount_inr, created_at}],
   llm: [{task, calls, failures, avg_ms}],
   errors}
  ```

  - `messages`: at most 500, oldest first. `text` = `mask_text(content, 4000)`. `card_type` = `metadata->'card'->>'type'`. `card` = `mask_obj(metadata->'card')`, only when its JSON is shorter than 8 KB, else null. Deleted messages are skipped.
  - `searches`: `results` for flights is the count of `FlightOption` through `FlightSearchResult`; for hotels, the count of `HotelSearchResult` rows.
  - `bookings`: flights and hotels whose `chatSessionId` is this chat.
  - `llm`: `LlmCallLog` grouped by task.
- `GET /api/chats?range|from|to&booked=any|yes|no&group=any|yes|no&offset=0` → `{rows: [{id, created_at, user: {id_short, guest}, messages, searches, booked, product_booked, is_group}], total, offset, limit: 50}`. This is the Conversations list. It has no text search.

- [ ] **Step 1: Failing tests:**
  - `test_chat_404`
  - `test_messages_masked`: a stubbed content `"call me at 9876543210"` comes out with `[phone]`
  - `test_card_too_big_is_null`
  - `test_list_filters`
  - plus the PII select guard on `readers/chat.py`
- [ ] **Steps 2–5:** see them fail, implement, see them pass, run against production with a real chat id from `bookings/list`, commit.

### Task 3: Payments and Demand APIs

**Files:**
- Create `readers/payments_range.py`, `readers/demand.py`
- Add routes to `bookings_api.py`
- Tests in `test_bookings_api.py`

**Interfaces**
- `GET /api/bookings/payments` → `{numbers: {attempts, succeeded, failed, pending, success_pct, by_method: {upi|card|netbanking|other: {attempts, succeeded}}} (compared), reasons: [{label, count}] (top 5), refunds: {count, inr, by_status: {...}}, daily: [{day, attempts, succeeded}], errors}`
  - Ports Ops `readPaymentSuccess` / `readPaymentReasons` (`ops-dashboard/src/queries/payments.js`), joined `PaymentTransaction` ⨝ `PaymentOrder` on `o."userId"`.
- `GET /api/bookings/payments/list?method=&status=succeeded|failed|pending&offset=` → rows `{at, method, status, amount_inr, error, product, booking_id}`. The booking is found through `PaymentOrder.referenceType/referenceId`.
- `GET /api/bookings/demand` → `{numbers: {flight_searches, hotel_searches, flights_per_100, hotels_per_100} (compared), routes: {searched: [{label, n}], booked: [{label, n}]}, airlines_booked: [...], cities: {searched, booked}, errors}`
  - The top 10 lists come from `FlightSearchRequest` (`originCode → destinationCode`), confirmed flights' `tripInfo`, `HotelSearchRequest.destinationName`, and confirmed hotels' `stay.hotelName`.
  - Per 100 = confirmed bookings / searches × 100, rounded to one decimal place.
- [ ] TDD steps as Task 1: compare, the empty case, the PII guard; then run against production; commit.

### Task 4: Bookings frontend + chat view

**Files:**
- Create `frontend/src/pages/Bookings.tsx`, `pages/BookingDetail.tsx`, `pages/Chat.tsx`
- Modify `nav.tsx` (`NAV_NEW` adds Bookings, with subs Bookings / Payments / Demand), `App.tsx` (routes `/bookings/:sub`, `/chats/:id`), `pages/Home.tsx` (tiles: Flights → `/bookings/bookings?product=flights`, Hotels → `…product=hotels`), `components.tsx` if a small helper is needed

**Behaviour (spec §5.2–5.4, §5.14)**
- **Numbers:** a two-column Flights | Hotels card with confirmed, GBV, card/UPI, wallet, bookings that used the wallet, average, cancelled, failed and abandoned (flights only).
- **Chart:** one, with a Count | GBV toggle.
- **List:**
  - status chips: All attempts, Confirmed (default), Pending, Failed, Cancelled, Abandoned
  - product: Flights, Hotels, Both
  - 50 per page, with Next and Previous
- **Row click → booking detail**, a drawer on desktop and full screen at ≤ 800px:
  - legs table, hotel stay, payment timeline, user card (masked email)
  - "Open chat" (`/chats/:id`), or "No chat recorded for this booking (made before Aug 2026, outside chat, or a web retry)"
  - "Also booked in this chat"
- **Chat page:** messages in order, a card shown as its type plus a compact masked JSON toggle, searches, bookings (each opening its detail), LLM calls.
- **Phone layout:** tables become stacked cards at ≤ 800px. Add a `.cards-mobile` CSS rule in `styles.css` used by this page's tables.
- **Hide from the menu:** old Overview › Bookings & money and Demand, and old Ops › Payments. Overview › Summary stays until Users and Funnel ship.
- [ ] Build green; run locally against production (the overrides in Global Constraints); check each tab, a flight detail, a hotel detail and a chat in the browser at 1440px and 390px; commit.

### Task 5: Tech & AI issues backend

**Files:**
- Modify `backend/bookr_analyst/friction/issues.py`, `friction_api.py`
- Tests `backend/tests/test_friction_range.py`. Use a fake `conn()` or the existing store helpers with an in-memory fixture; never the shared database.

**Interfaces**
- `issues.range_report(start: date, end: date, journey: str | None, group: str | None) -> dict`
  - Same shape as `period_report`'s result.
  - `group`: `technical` → `bucket = 'technical'`; `ai` → `bucket IN ('intent', 'suggestion')`; None → all.
  - The previous window is the same length, immediately before.
  - `period_report` becomes a thin call to it.
- `GET /api/friction/report?range|from|to&journey=&group=technical|ai`
  - Maps the top range to IST days: today → [today, today]; yesterday; 7d → [today−6, today]; 30d → [today−29, today]; month → [1st, today]; custom → [from, to].
  - Returns `range_report(...)` plus:
    - `coverage: {days, analysed, missing: ["YYYY-MM-DD", …]}`
    - `last_run: {at, day} | null`: the newest `runs` row with status done
    - `brief`: `latest_brief(period, start)` when the range equals a period the run writes (day = today/yesterday; last7 = 7d; month = month), else null
  - The old `period=` and `start=` parameters keep working.
- Statuses: the label "Planned" shows for `in_progress`. Default list = `status = 'open'` or a regression. `?closed=1` lists the closed ones (`in_progress`, `fixed`, `wont_fix`, `not_issue`) apart from regressions.
- Downloads stay on the existing endpoints. The investigation export gets `buckets=['technical']`; the RAG pack and dataset are used for AI.
- [ ] TDD:
  - `test_range_maps_presets_to_days`
  - `test_group_filters_buckets`
  - `test_coverage_lists_missing_days`
  - `test_zero_analysed_days_says_so`
  - `test_planned_hidden_by_default_regression_shown`

  Then implement, run, commit.

### Task 6: Tech & AI issues frontend

**Files:**
- Create `frontend/src/pages/TechAI.tsx`
- Modify `nav.tsx` (`NAV_NEW` adds "Tech & AI issues" with subs Technical / AI / Ratings & errors / Services; the "Friction Finder" entry leaves the menu, and its old routes redirect to `/tech/technical`), `App.tsx` (the range bar shows on `/tech/*`)
- Reuse the existing `FrictionReport.tsx` / `FrictionIssue.tsx` pieces where possible: issue cards, issue detail, review buttons.

**Behaviour (spec §5.11, §14.5–7)**
- **Header:**
  - coverage line: "6 of 7 days analysed · not yet: 3 Dec · Last run 8 Dec 02:14"
  - the brief, when present
- **Issues:**
  - ranked P1–P3, grouped by category
  - each card: users hit, chats, trend, chats that still booked, and the owner lane
  - a "Show closed" toggle
  - status buttons: Planned, Fixed, Not an issue, Won't fix, Merge into…, using the existing PATCH and merge endpoints
- **Downloads:** Technical tab → "Tech action items" (the investigation export); AI tab → "AI action items" (the RAG pack and the dataset files).
- **Issue detail:** evidence chats open `/chats/:id`. A chat's "Not friction" uses the existing review endpoint.
- [ ] Build; check locally against the shared `friction` data, read-only browsing only: don't press status buttons on real issues in the shared database while testing; use a dry fake or skip. Commit.

### Task 7: Laptop catch-up job

**Files:**
- Create `backend/scripts/run_friction.py`, `backend/scripts/install_friction_job.py`, `config/friction_schedule.json`
- Modify `README.md` (section "Friction Finder on your laptop")
- Tests `backend/tests/test_friction_job.py`

**Interfaces**
- `config/friction_schedule.json`: `{"days": ["mon", "wed", "fri"], "time": "02:00", "max_days": 7, "lookback_days": 30}`
- `run_friction.missing_days(analysed: set[date], today: date, lookback: int) -> list[date]`: oldest first; yesterday is the newest; nothing before `SYNC_SINCE`.
- `run_friction.main(argv) -> int`, options `--dry-run` and `--max-days N`:
  1. Force `FRICTION_LLM_PROVIDER=subscription` and `FRICTION_DAILY_AT=` for its own process.
  2. Take a lock file `data/friction-job.lock`; a second run exits 0 with "already running".
  3. If no day is missing, exit 0.
  4. Otherwise: `sync.run_sync()` once, `runner.run_day(day, use_llm=True, triggered_by="laptop-job")` for each missing day up to `max_days`, oldest first, then `issues.after_daily_run(last_day)`.
  5. Log to `data/logs/friction-job.log`.
  6. Exit codes: 0 ok, 1 a day failed, 2 the Claude CLI or the database is unavailable.
- `install_friction_job.py [--uninstall]`:
  - Writes `~/Library/LaunchAgents/com.bookkr.analyst.friction.plist`: one `StartCalendarInterval` entry per configured weekday at the configured time; `ProgramArguments` = the backend venv python and `scripts/run_friction.py`; `WorkingDirectory` = backend; stdout and stderr to the log.
  - Then runs `launchctl bootout` (ignoring a failure) and `launchctl bootstrap gui/<uid> <plist>`.
  - Prints the next run times.
- [ ] TDD:
  - `test_missing_days_oldest_first_capped`
  - `test_missing_days_respects_sync_since`
  - `test_lock_prevents_second_run`
  - `test_plist_has_one_entry_per_day`: generate the plist into a temp dir; never touch `~/Library` in tests
- [ ] Verify with `python scripts/run_friction.py --dry-run`, which prints the missing days and runs nothing. Don't run a real analysis: it uses the founder's Claude quota. Commit.

### Task 8: Users (live)

**Files:**
- Create `users_api.py`, `readers/users_page.py`, `frontend/src/pages/UsersLive.tsx`
- Modify `nav.tsx` (`NAV_NEW` Users: Sign-ups & sources / Activity & retention / Wallet & referrals; the old Growth and Users groups leave the menu)
- Tests `test_users_api.py`

**Interfaces (spec §5.5–5.7)**
- `GET /api/users/signups` → `{numbers: compared {accounts, email, google, apple, other, with_phone, guests}, last_30_min, daily: [{day, accounts, guests}], by_signup_source: [{label, n}], visitors: [{source, visitors, visits}], referrers: [{label, n}], landing: [{label, n}], campaigns: [{campaign, signups, booked}], latest: [{at, masked_email, method, source, platform}] (10), errors}`
  - Visitors come from `SourceVisit` (`coalesce(source, rawSource)`, `count(DISTINCT visitorId)`).
  - Campaigns come from `AnalyticsEvent` `visit_attributed` properties (`utm_campaign`), read via `->>` sub-keys only.
- `GET /api/users/activity` → `{active: compared {accounts: {total, web, app}, guests: {…}}, now: read_user_counts, returning, stayed, daily: [{day, accounts, guests, web, app}], retention: {came_back_7d_pct, came_back_30d_pct, median_gap_days, cohorts: [{week, size, w1, w2, …}] (8 weeks), days_active_histogram}, behaviour: {by_chat_number: [...], top_users: [{id_short, chats, bookings}] (20)}, errors}`
  - Activity is the Ops rule (`ops.activity` minus `NOT_ACTIVITY`).
  - Returning and stayed port `readReturning` / `readRetained`.
  - `retention` and `behaviour` are read only when `?part=retention|behaviour`, and cached 5 min.
- `GET /api/users/wallet` → `{outstanding: {any, flights, hotels}, vouchers: compared {granted, inr}, voucher_holders_spent, spent_inr: compared, entries_by_kind: [{kind, credits_inr, debits_inr}], referrals: compared {given, availed}, errors}`. Ports Ops `readWalletOutstanding`, `readSignups` (vouchers) and `readReferrals`.
- [ ] TDD per endpoint (compare, empty, PII guard: `latest` returns a masked email only); run against production; build; commit.

### Task 9: Funnel (live)

**Files:**
- Create `funnel_api.py`, `readers/funnel.py`, `frontend/src/pages/FunnelLive.tsx`
- Modify `nav.tsx` (`NAV_NEW` Funnel; the old Funnel leaves the menu), `scripts/check_live.py` EXPECTED (add `public."ExtractedIntent"`: `chatSessionId`, `intentType`, `confidence`, `parameters`, `createdAt`, `deletedAt`)
- Tests `test_funnel_api.py`

**Interfaces (spec §5.8)**
- `GET /api/funnel?journey=` → `{headline: compared {chats, flight_searches, hotel_searches, bookings_per_100}, stages: [{stage, label, chats, pct_of_prev}], journeys: [{journey, chats, booked, booked_pct}], errors}`
  - Port the stage and journey SQL from `transform.py` (the `session_facts` CTEs, `STAGES`, `JOURNEY_SQL`) as CTEs over the production tables, restricted to chats created in the window.
  - Booked = a confirmed flight or hotel with that `chatSessionId`.
- `GET /api/funnel/part?name=effort|planning|checkout` → that section's numbers, ported from the old `api.py` `/api/funnel/*` and `ops_api.py` `/api/checkout` logic, on production tables. Cached 5 min.
- `GET /api/funnel/stage?stage=&offset=` → chats that stopped at the stage (rows as in the chat list).
- [ ] TDD (stage order and percentages from stub counts, journey filter passed through, PII guard); run against production for 30d and check the stage counts fall monotonically; build; commit.

### Task 10: Support (live) + Conversations

**Files:**
- Create `support_api.py`, `frontend/src/pages/SupportLive.tsx`, `frontend/src/pages/Conversations.tsx`
- Modify `readers/support.py`, `nav.tsx` (`NAV_NEW` Support and Conversations; the old Ops › Support, Needs action and the old Conversations leave the menu)
- Tests `test_support_api.py`

**Interfaces (spec §5.10)**
- `GET /api/support` → `{numbers: compared {raised, closed}, now: read_support_now, median_hours_to_close, daily: [{day, raised, closed}], tickets: [{number, priority, status, created_at, last_message_at, waiting_min, guest}] (newest 200 in range, no subject or text), errors}`.
- Needs action moves to Home (already there). A ticket row opens nothing: ticket text stays in Bookkr admin.
- Conversations uses `GET /api/chats` from Task 2.
- [ ] TDD, run against production, build, commit.

### Task 11: Groups (live)

**Files:**
- Create `groups_api.py`, `readers/groups.py`, `frontend/src/pages/Groups.tsx`
- Tests `test_groups_api.py`

**Interfaces (spec §5.9, §7.2)**
- A group is a chat with `isGroupChat` and at least 2 distinct `ChatSessionMember` users.
- Formed at = the earliest non-owner `ChatMembershipPeriod.createdAt` (falling back to `ChatSessionMember.joinedAt`).
- Excluded when the creator is excluded.
- `GET /api/groups` → `{numbers: compared {formed, members_joined, people_messages, bookkr_replies, plans, searched_with_results, booked}, conversion: [{stage, groups}], list: [{id, formed_at, members, people_messages, bookkr_replies, plans, flight_searches_with_results, hotel_searches, bookings, last_activity, stage}], errors}`
  - Plans = `itinerary_options` cards.
- `GET /api/groups/{id}` → `{group: {...}, members: [{role, status, joined_at, left_at, guest, id_short}], invites: {by_channel: [{channel, sent, used}]}, bookings: [...], errors}`
- [ ] TDD, run against production, build, commit.

### Task 12: Ratings & errors, Services

**Files:**
- Create `quality_api.py`
- Add tabs in `TechAI.tsx`; old Quality leaves the menu
- Tests `test_quality_api.py`

**Interfaces (spec §5.12–5.13)**
- `GET /api/quality` → `{numbers: compared {up, down, down_pct}, latest_down: [{at, comment (masked), chat_session_id}] (10), errors_daily: [{day, n}], errors_by_endpoint: [{path, n}], latest_errors: [{at, path, status}] (5), errors}`
  - `AnalyticsEvent` `server_error` `properties` sub-keys `path` (ids replaced by `:id`) and `status` only.
- Services: the existing `/api/services`.
- [ ] TDD, run against production, build, commit.

### Task 13: Menu cleanup and docs

**Files:**
- Modify `App.tsx`, `nav.tsx`, `pages/Home.tsx`, `README.md`, `TRACKER.md`

**Changes**
- **Menu:**
  - Home
  - Bookings
  - Users
  - Funnel
  - Groups
  - Support
  - Conversations
  - Tech & AI issues
- **The "From the synced copy" group and `SyncStatus` go.** Old routes redirect to their live counterparts:
  - `/overview/*` → `/home`
  - `/funnel/*` → `/funnel`
  - `/ops/*` → `/bookings/payments` or `/support`
  - `/growth/*` and `/users/*` → `/users/signups`
  - `/quality/*` → `/tech/ratings`
  - `/conversations` → `/conversations`
  - `/friction/*` → `/tech/technical`
- **Home links:** the sign-ups tile → `/users/signups`; support → `/support`; Needs action lines → `/bookings/bookings?status=pending` or `/support`; the service line → `/tech/services`.
- **Docs:** README "Pages" and TRACKER updated.
- [ ] Build; click through every menu entry with each preset against production locally; commit.
