# Bookr Analyst

Internal analytics platform for Bookkr.
- **Pages (live from Bookkr's production database):** Home, Bookings (list, booking detail with its chat, Payments, Demand), Users (sign-ups & sources, activity & retention, wallet & referrals), Funnel, Groups, Support, Conversations, Tech & AI issues (Technical and AI from the Friction Finder, Ratings & errors), the Fix board, and Services health/balance. Every page except the Fix board and Services follows the date range at the top.
- **Friction Finder:** finds chats where users had to repeat or correct themselves. The team reviews each one, and agreed items are exported as a RAG / few-shot dataset for Bookkr's intent extraction.

**Start every working session with [TRACKER.md](TRACKER.md)**: team rules (e.g. mandatory fields) and the inputs we're waiting on.

Plan docs: [PLATFORM_PLAN.md](PLATFORM_PLAN.md) · [DATA_DICTIONARY.md](DATA_DICTIONARY.md) · [REPORTING_USE_CASES.md](REPORTING_USE_CASES.md) · [ARCHITECTURE.md](ARCHITECTURE.md)

## Run it

```powershell
.\start.ps1
```
Then open **http://localhost:8000**. The first run creates the Python env and builds the UI; if the database has never been synced, the server starts a sync.
Use the **Refresh data** button (top right) to re-sync from the source database (old pages only: Home reads live and ignores it).

`.env` needs two connection strings (see `.env.example`):
- `SOURCE_DATABASE_URL`: the Bookkr database, read with a read-only login.
- `ANALYST_DATABASE_URL`: Bookr Analyst's **own** Neon database. Everything the app stores lives here, so a laptop and the deployed app that use the same value see the same data, reviews and exports. It must not be the source database.

### Deploy (Render)
`render.yaml` deploys one Docker web service (`Dockerfile` builds the UI and serves it from the API). Set the same `ANALYST_DATABASE_URL` there. The container keeps no state, so no disk is needed. Set `BACKEND_URL` (Bookkr's API) so people sign in with their Bookkr admin account; the app refuses to start on Render without it. Set `OPS_EXCLUDED_EMAILS` too (see "Live data and login").
Set `FRICTION_DAILY_AT` in **one** place only (normally Render): two servers with the schedule on would both run the daily analysis.

Development mode (hot reload):
```powershell
# terminal 1 — API
cd backend; .\.venv\Scripts\python.exe -m uvicorn bookr_analyst.api:app --reload --port 8000
# terminal 2 — UI at http://localhost:5173 (proxies /api to :8000)
cd frontend; npm run dev
```
Sync from the command line: `cd backend; .\.venv\Scripts\python.exe -m bookr_analyst.sync`

## How it works

```
Neon (source)  ──read-only, one REPEATABLE READ snapshot──►  sync.py
                                                                 │  drop PII columns, regex-mask text & JSON
                                                                 ▼
                                  Postgres, schema `analyst`  (raw_* tables)
                                                                 │  transform.py
                                                                 ▼
                              users · messages · session_facts · booking_ops · stages
                                                                 │
                                    FastAPI (backend/bookr_analyst/api.py)  ──►  React UI (frontend/)
```

| Piece | File |
|---|---|
| Settings (.env) | `backend/bookr_analyst/config.py` |
| Postgres access (pool, schemas) | `backend/bookr_analyst/db.py` |
| PII masking | `backend/bookr_analyst/masking.py` |
| Extract + swap-in | `backend/bookr_analyst/sync.py` |
| Derived tables & metric definitions | `backend/bookr_analyst/transform.py` |
| API endpoints | `backend/bookr_analyst/api.py` (synced copy: `/api/overview`, `/api/ops`, `/api/sessions`, `/api/sessions/{id}`, `/api/meta`, `POST /api/sync`); live: `home_api.py` (`/api/home`), `bookings_api.py` (`/api/bookings`, `/list`, `/payments`, `/payments/list`, `/demand`, `/flights/{id}`, `/hotels/{id}`), `chats_api.py` (`/api/chats`, `/api/chats/{id}`), `users_api.py` (`/api/users/signups`, `/activity`, `/wallet`), `groups_api.py` (`/api/groups`, `/api/groups/{id}`), `support_api.py` (`/api/support`), `quality_api.py` (`/api/quality/live`), `diag_api.py` (`/api/live-check`); `funnel_api.py` (`/api/funnel`, `/api/funnel/part`, `/api/funnel/stage`, `/api/funnel/checkout`, live); `auth.py` (`POST /api/auth/login`, `POST /api/auth/logout`, `/api/auth/me`) |
| UI pages | `frontend/src/pages/*.tsx` |

### Live data and login
- **Every page except the Friction Finder reads live.** The `*_api.py` endpoints (`readers/*`) query Bookkr's production database through `SOURCE_DATABASE_URL` (`live.py`), not the synced copy. Every read runs in a read-only transaction with an 8 s statement timeout, is rolled back, and uses at most 3 connections. It never selects emails, phones or names; `User.email` is only tested in `WHERE`/`FILTER`.
- **Cache:** results are cached for 20 s per endpoint and range (Home: 15 s), so a page can lag production by up to 20 s. A section that cannot be read blanks only its own tile, with the reason; the rest of Home still loads. If the live connections are all busy the API answers 503 after 10 s.
- **Home** is the whole business on one page: bookings, money & payments, users (with sign-ups per IST day for the last 7 days, today included, whatever the range), groups & chats, support and services. Its **Live** switch reads Home again every 20, 30 or 60 s, or never (Off); the choice is kept in the browser, 20 s by default, and updates pause while the tab is hidden. A tile whose number changed since the last update flashes amber, as on the TV Stats board. *Group chats created* = groups whose second person joined in the range; *Active group members* = people (team and test accounts left out) who wrote in a group in the range; *search → booking* = confirmed bookings per 100 searches. The « button at the top of the menu hides it (kept in the browser); **☰ Menu** brings it back.
- **Refunds** (Bookings › Payments): *Refunded* = the money of refunds created in the range that didn't fail (processed or on their way), compared with the previous period. A failed refund gave nothing back, so it is only counted in the by-status line.
- **Services health/balance** checks the notification service (bookkr-notifications) at `NOTIFICATIONS_SERVICE_URL/health`. It is not critical: bookings still work while pushes and emails are down, so it shows as a delay, not a disruption. Until the URL is set on Render it reads NOT SET UP.
- **Range** (in the URL): `today` (default), `yesterday`, `7d`, `30d`, `month`, or a custom `from`/`to` (IST dates, `YYYY-MM-DD`) of at most **92 days**, ending no later than today. Days are IST; each tile is compared with the previous period of the same length. **This month** is compared with last month up to the same day and time ("vs 1–9 Nov"); its toggle (`compare=full`) compares with the whole of last month instead, and then counts and amounts read as how much of it has been reached ("23% of Nov") while rates and averages keep their change (`ranges.compare_numbers`). On Tech & AI issues the month is compared day for day: 1–9 Dec against 1–9 Nov, or against all of November.
- **Bookings volume** (Bookings › Numbers, confirmed bookings only): *Flights booked* = directions of travel (one-way 1, return 2; a connection counts once, because the fare snapshot keeps one flight per direction); *Tickets booked* = a seat for one traveller on one flight (2 travellers on a return trip = 4); *Room nights* = nights × rooms. Traveller and room lists are only counted (`readers/bookings.py` VOLUME).
- **Excluded accounts** are the union of `OPS_EXCLUDED_EMAILS` (comma-separated emails, resolved to user ids on the server), `INTERNAL_USER_IDS` and `INTERNAL_EMAIL_DOMAINS`. They are left out of every live number. Set `OPS_EXCLUDED_EMAILS` on Render before deploying, or team traffic counts as customers.
- **Login:** the Bookkr admin login, checked through `BACKEND_URL`. With `BACKEND_URL` unset on a laptop there is no login; on Render (`RENDER` set) the app will not start without it. If Bookkr's backend is down at sign-in the page says it could not reach Bookkr; people already signed in stay signed in.
- **Synced-copy pages** are out of the menu. An old address opens its live replacement (e.g. `/ops/payments` → Bookings › Payments). Ops › Outcomes, Quality › Operations (hotel catalogue sync), Ask, the Feature tracker and the Friction Finder's Patterns, Review queue and Rules still open by address (the last three are linked from Tech & AI issues). Refresh data, the start-up sync and the Friction run use the synced copy.

### Safety & privacy
- The sync opens the source connection with `read_only = True` and a `statement_timeout`, so it cannot write. **Still, `.env` currently uses the `neondb_owner` login.** Create the read-only role in [sql/create_readonly_role.sql](sql/create_readonly_role.sql) and swap the connection string. Also reset the owner password, because it was shared in chat.
- These are **never copied**: emails, phones, names, DOB, password hashes, guest secrets, GST info, traveller details, booking request/response JSON, PNRs (only a "has PNR" flag), and user location.
- Message text, titles, intent JSON and failure reasons are regex-masked (emails → `[email]`, phones → `[phone]`, long numbers, passport-like IDs). **Personal names inside free text are not masked yet.** That needs NER/LLM masking, planned with the Friction Finder.
- `.env` and `data/` (local export files) are git-ignored.
- The sync writes a fresh copy into a build schema in one transaction and swaps it in for `analyst` on commit. The `friction` schema (findings, reviews, exports) is never touched by a sync.

### Metric definitions (in `transform.py`)
- **Funnel stage** = furthest stage a chat session reached: Chat created → User engaged (≥1 user message) → Intent captured (intent-confirmation card, flow state `intent_ready`, or a multi-city phase) → Search run (flight or hotel search row) → Results shown (flight/hotel results card or panel) → Booking attempted → Booked (`FlightBooking.status = BOOKED`). The live Funnel (`readers/funnel.py`, menu path `/conversion`) uses the same stages and journeys for the chats started in the range, with two differences: Booked = a confirmed flight (`BOOKED`/`TICKETED`) or hotel (`CONFIRMED`) made from the chat, and a message card or panel of 8 KB or more (stored size) counts as results without being read, because reading those would not fit in the 8 s limit.
- **Journey** (`session_facts.journey_type`, the Funnel and Conversations filter) = what the user came to do, first match wins: *Trip planning* (a plan card, the `multi_city` flow, a `multi_city_trip_planning` intent or a `trip_plan_options` panel) → *Flight + hotel* (searched, or for chats with no search asked for, both) → *Round-trip flight* (a round-trip search, or a `ROUND_TRIP` intent when no search ran) → *One-way flight* → *Hotel only* → *Not clear yet*. Needs a sync after deploy (Refresh data) to appear.
- **Booked / GMV** = `FlightBooking.status = 'BOOKED'`, sum of `amountPayable` (INR). Hotel bookings are not included yet.
- **Ops severity**: *critical* = money taken but no confirmed booking (`FAILED` with `CAPTURED`/`VOID_PENDING`/`CAPTURED_AWAITING_PROVIDER`, or pending with a captured payment). *Warning* = pending for more than 30 minutes, or booked without a confirmation email. *Info* = failed but resolved, or failed before payment.
- **Times**: the source stores UTC (Prisma), and everything is shown in IST (`TZ_OFFSET_MINUTES=330`).

### Internal / test users
Put internal user IDs or email domains in `.env` (`INTERNAL_USER_IDS`, `INTERNAL_EMAIL_DOMAINS`), then refresh. The **Exclude internal users** toggle hides them everywhere. Nothing is configured yet, so the toggle currently changes nothing. Of 261 users, 257 are guest accounts (`anonymous.bookkr.local`).

## Friction Finder

```
one day of chats ──► rule signals (score) ──► LLM judge (Claude, optional) ──► findings ──► human review ──► RAG file
 (masked, schema analyst) friction/signals.py    friction/judge.py            schema friction        /friction/:id   data/exports/ + DB
```

- **Run it:** in the app, go to Friction Finder → pick a day → **Run analysis**. Or from the command line:
  `cd backend; .\.venv\Scripts\python.exe -m bookr_analyst.friction --sync --day 2026-11-20` (default day = yesterday, IST; `--rules-only` skips the LLM).
- **One day, end to end, without an API key:** `cd backend; python scripts/run_day.py 2026-11-22` syncs, judges that day through the Claude Code CLI, groups the items into issues, writes the briefs and refreshes the RAG pack (the same steps as the daily schedule). A future date is refused; `--skip-sync` reuses the data already synced.
- **Daily, automatically:** set `FRICTION_DAILY_AT=09:00` in `.env`. While the server runs, it syncs and analyses yesterday's chats at that time each day.
- **Which chats:** a chat belongs to the IST day of its *last* user message, so it is analysed once, with its full history.
- **Rule R1:** the assistant asking for a mandatory field is never friction. The user repeating a value they had already given *is*. The fields are in `config/friction.json → ask_patterns` (still to be confirmed by the team, see TRACKER Q1).
- **LLM judge on a Claude subscription (no API key):** install Claude Code, run `claude` once and log in with your Pro/Max account, then restart the server. The judge calls `claude -p` in an empty temp folder with tools disabled, so usage counts against your plan's limits rather than a per-token bill. With `FRICTION_LLM_PROVIDER=auto` this is used whenever there's no API key; set `CLAUDE_CLI_PATH` if `claude` isn't on PATH.
- **LLM judge on an API key:** set `ANTHROPIC_API_KEY` in `.env` and restart. Chats with a rule score ≥ 1 are sent to `claude-sonnet-5-5` (switch to `claude-opus-5-5` in `config/friction.json` if precision is low) (structured JSON output, server-side refusal fallback enabled), which writes for each item: the turns, the quote, what went wrong, the correct interpretation (travel_intent JSON) and a guidance rule. Items reviewers mark **Not friction** are fed back into the prompt as known false positives. Without a key, it runs rules-only.
- **Review:** each item gets **Agree** (goes into the dataset), **Not friction** (teaches the judge), or **Skip**. Reviewers can edit the interpretation and guidance. Re-running a day never touches chats that have already been reviewed.
- **Export:** Dataset & export → **Generate file** writes `data/exports/bookkr_friction_rag_<time>.jsonl` (also stored in the database, so it can be downloaded from any machine) (one example per line: context, user_message, what_went_wrong, expected_interpretation, guidance, source) and a `.md` with the rules plus readable examples.
- **Tuning:** weights, thresholds, regexes and the model are in `config/friction.json`, picked up on the next run.
- **Technical and AI tabs:** each tab lists only its own issues (Technical = the `technical` bucket, which includes wrong flows and wrong or misleading error messages; AI = `intent` + `suggestion`), ranked P1–P3 within that tab: top 5, then the rest. Each top-5 row opens (▸) into a plain-English summary for the founder (`issues.gist`, written by Claude after each daily run for issues seen in the last 30 days that have none; editing an issue's title or description clears it so it is rewritten; `friction/gists.py`). Tick issues to **Add to board**, **Download brief** or **Remove**.
- **Fix board** (`/board`): one card per issue in **To do → In progress → Fixed** (drag, or the card's **Move to**), filtered All / Technical / AI. A Fixed issue that shows up in chats after the day it was marked fixed returns to To do as **Back after fix**. **Remove** is soft: the issue leaves every list but stays in the database, still collects new chats, and comes back from **Removed** (`/board/removed`). Statuses: `open` (on the tabs), `todo`, `in_progress`, `fixed`, `wont_fix`, `not_issue`.
- **Agent brief** (`GET /api/friction/agent-brief?ids=…`, at most 25): one Markdown file for an AI coding agent to find the root cause. Per issue it has the stats for the last 30 days, what goes wrong, the reviewer's guess at where it starts with code paths from `config/bookkr_architecture.md`, up to 5 example chats with a masked transcript excerpt and the system's log lines, and the other chat ids. It never includes suggested fixes or lessons.

## Friction Finder on your laptop

A launchd job on your Mac analyses the chats since its last run, using your Claude CLI login (never an API key): every IST day after the newest one analysed, and always the last `recent_days` (3), up to yesterday, at most `max_days` (7). Older gaps are left alone, since those issues may be fixed by now. A chat belongs to the day of its last user message and is judged **once**: `friction.analysed_chats` records every chat Claude looked at, and later runs skip it, so a chat that goes on into another day is never judged twice or replaced (a chat continued on a later day keeps its first judgement; the later messages are not analysed). It then groups issues, writes briefs and refreshes the RAG pack. Results are written to the shared analyst database, so they appear on UAT when the run ends. A day counts as analysed when `friction.runs` has an `llm` run with status `done` for it.

1. `config/friction_schedule.json` holds the schedule: Mon, Wed and Sat at 06:00 local time, `max_days` 7, `recent_days` 3. On that schedule each run covers the 2–3 days since the one before, and a missed run is made up by the next (up to 7 days), so every day is judged without anyone stepping in.
2. From `backend/`, run `.venv/bin/python scripts/install_friction_job.py` (add `--print` to preview). Re-run it after every edit to the schedule or to `.env`.
   macOS does not let background jobs read `~/Desktop` (or Documents, Downloads), so the job runs from its own clone at `~/.bookkr-analyst/bookkr-analytics`. The installer clones it, copies `.env` into it (owner-only) and sets up its venv. Before each run the job brings the clone to `origin/main` (and reinstalls requirements when they changed), so it always runs the merged code, whatever is checked out here. If GitHub can't be reached it runs the code it has.
3. Check `data/logs/friction-job.log`, a link to `~/Library/Logs/bookkr-analyst/friction-job.log` (launchd cannot reopen a file under `~/Desktop`). `python scripts/run_friction.py --dry-run` lists the days the next run would analyse, without syncing or judging. `launchctl print gui/$(id -u)/com.bookkr.analyst.friction` shows the schedule, the number of runs and the last exit code.
4. Remove the job, and its clone, with `python scripts/install_friction_job.py --uninstall`.

**Interrupted runs resume.** If the Mac sleeps or the network drops part-way through, the failed step (the sync, a day, or a day's follow-up) waits until Claude and both databases answer again, for up to 24 hours, and runs again. A day whose Claude calls failed is judged again for those chats only. Claude's answers are kept in `~/.bookkr-analyst/cli-cache` for 14 days, so nothing is asked twice. `~/.bookkr-analyst/job-state.json` holds the days and follow-up steps the run still owes, so if the process dies (battery, shutdown), the next run does those first. A chat whose Claude call failed is not counted as judged. Every database connection probes the server after 30 s without traffic (`db.KEEPALIVE`), so a connection the server dropped while the Mac slept fails within about a minute of waking and the step is retried, instead of hanging; macOS's default waits two hours of awake time.

If the laptop is asleep at the set time, launchd runs the job when it wakes; if it is shut down, that run is skipped and the next one makes it up. The job runs under `caffeinate -i -s`, so once started it keeps the Mac awake until it ends (on AC power; a closed lid on battery still sleeps). To have it start on time every time, schedule a wake once: `sudo pmset repeat wakeorpoweron MWS 05:55:00`.

## Ask

The **Ask** page answers plain-English questions about the data (`backend/bookr_analyst/ask.py`):

1. Claude writes one PostgreSQL query from the live table list plus the notes in `ask.py → NOTES` (keep those up to date when tables change).
2. The query is checked: a single `SELECT`/`WITH`, no writes, no settings or server functions, no schema other than `analyst`. It then runs in a **read-only transaction** with a 20 s timeout and a 500-row cap. If Postgres rejects it, Claude gets the error once to fix it.
3. Claude explains the rows it got back, using only numbers from the result. The page shows the answer, a chart when it fits, the table and the SQL. Follow-up questions reuse the previous SQL.

Every question is logged in `friction.ask_log` (question, SQL, answer, first 200 rows). It uses the same Claude account as the Friction Finder judge; on Render that means `ANTHROPIC_API_KEY`.

## Moving an old local store to Postgres
Earlier versions kept data in local files (`data/analytics.duckdb`, `data/friction.sqlite`). The analytics copy is rebuilt by a sync. To carry over findings, reviews and export files:
`cd backend; python scripts/migrate_sqlite_to_postgres.py` (reads `data/friction.sqlite`, never changes it; refuses to overwrite a non-empty store unless `--replace` is given).

## Moving to production data
1. Create `bookr_analyst_ro` on production (ideally on a read replica) with `sql/create_readonly_role.sql`.
2. Set `SOURCE_DATABASE_URL` to it, configure the internal users (`INTERNAL_USER_IDS`), and refresh.
3. **Clear the test-data review queue:** `cd backend; .\.venv\Scripts\python.exe -m bookr_analyst.friction --reset`. This renames the `friction` schema to `friction_archived_<time>` so test findings don't end up in the production dataset. It affects every machine using the database.
4. Set `ANTHROPIC_API_KEY` for the LLM judge (optional but recommended), then run the Friction Finder on the first production day.
5. At production volume, switch the sync from full refresh to incremental (by `updatedAt`). It is a full copy today.
