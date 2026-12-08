# Agent log

Append-only. Newest at the bottom. See `CLAUDE.md`.

---

## 2026-11-23 22:37 IST · `main`

**Summary:** Render deployment (Dockerfile, render.yaml, optional login); moved all storage from DuckDB/SQLite files to Postgres (ANALYST_DATABASE_URL); added CLAUDE.md

**Notes:** Tested against a local Postgres only; no Neon database for ANALYST_DATABASE_URL exists yet. Not committed.

**Files:** `.claude/hooks/agent-log.sh`, `.env.example`, `.gitignore`, `AGENTS.md`, `CLAUDE.md`, `Dockerfile`, `README.md`, `backend/bookr_analyst/api.py`, `backend/bookr_analyst/config.py`, `backend/bookr_analyst/db.py`, `backend/bookr_analyst/friction/__main__.py`, `backend/bookr_analyst/friction/export.py` (+12 more)

---

## 2026-11-23 23:11 IST · `main`

**Summary:** Manual run of the daily pipeline against the Neon analyst DB, no API key: sync, Friction Finder for 2026-11-22 (114 chats judged in Claude Code), 33 issues, day/last7/week briefs, RAG pack

**Notes:** No code changed. Judge verdicts came from Claude Code subagents and were loaded through runner.run_day; grouping and briefs written in-session through issues.py. Only 22 Nov is judged; 2-21 Nov and 23 Nov are not.

**Files:** _none in the working tree — already committed?_

---

## 2026-11-23 23:13 IST · `main`

**Summary:** Added backend/scripts/run_day.py: one-date run of sync, Friction Finder (judge via Claude Code CLI, no API key), issue grouping, briefs and RAG pack; refuses future dates

**Notes:** Tested date checks and one CLI model call; a full day was not run through the script. README Friction Finder section updated.

**Files:** `README.md`, `agent_log.md`, `backend/scripts/run_day.py`

---

## 2026-11-24 22:10 IST · `main`

**Summary:** Cloned the repo onto the Windows laptop (Git 2.56 via winget); first push from this machine

**Notes:** No code changed. Local .env not set up yet.

**Files:** _none in the working tree — already committed?_

---

## 2026-11-24 22:55 IST · `main`

**Summary:** Funnel journey filter, trip planning vs direct report, R10 fare-category context for the judge, Priorities redesign, Ask (text-to-SQL); one commit each (1a7b7f8, 6b6c579, 8423b10, 60fe3ef, 2ec1091)

**Notes:** Tested against the 20 Nov prod snapshot loaded into a local Postgres; judge and Ask tested via the Claude subscription. Docker build not run. Render needs Refresh data once and ANTHROPIC_API_KEY for Ask.

**Files:** `TRACKER.md`

---

## 2026-11-25 19:57 IST · `main`

**Summary:** Ops-board parity: 14 new synced tables, date range presets with previous period, Bookings & money, Needs action, Payments, Support, Checkout steps, Growth, audience, Quality, service checks, Feature tracker (342bce4, ea0bc75, 1d87c5c)

**Notes:** Tested on a local Postgres synced read-only from production on 25 Nov. Shared analyst DB needs one sync for the new tables. Service checks need their env vars on Render.

**Files:** _none in the working tree — already committed?_

---

## 2026-12-07 20:46 IST · `main`

**Summary:** Design doc for simplifying Bookr Analyst: live reads like Bookkr Ops, 7 sections, booking/group drill-downs, Friction issue-level review, Bookkr admin login (docs/superpowers/specs/2026-12-07-analyst-simplification-design.md); no code changed

**Notes:** Awaiting founder approval before writing-plans

**Files:** `docs/superpowers/specs/2026-12-07-analyst-simplification-design.md`

---

## 2026-12-07 21:19 IST · `main`

**Summary:** Implementation plan for phases 0–1 of the Analyst simplification (docs/superpowers/plans/2026-12-07-analyst-live-foundation.md); design doc updated with admin login and masked email; no code changed

**Files:** `agent_log.md`, `docs/superpowers/plans/2026-12-07-analyst-live-foundation.md`, `docs/superpowers/specs/2026-12-07-analyst-simplification-design.md`

---

## 2026-12-07 22:28 IST · `live-foundation`

**Summary:** Task 2: added backend/scripts/check_live.py (Phase 0 read-only production check) and offline tests

**Files:** _none in the working tree — already committed?_

---

## 2026-12-07 23:04 IST · `live-foundation`

**Summary:** Task 7 shell: URL range, Login, Old pages nav, phone layout, useApi cache/poll

**Files:** _none in the working tree — already committed?_

---

## 2026-12-07 23:10 IST · `live-foundation`

**Summary:** Phase 0–1 of the Analyst simplification: live reads, admin login, range in URL, Home

**Notes:** Render needs BACKEND_URL and OPS_EXCLUDED_EMAILS before deploy

**Files:** `agent_log.md`

---

## 2026-12-07 23:41 IST · `live-foundation`

**Summary:** Phase 0–1 of the Analyst simplification built on branch live-foundation: live read-only production reads, phase 0 check script, Bookkr admin login (and SPA traversal fix), ranges, Home readers/endpoint/page, shell; final review fix wave

**Notes:** Not pushed. Founder runs: check_live.py, check_live.py --readers, /api/home timing, docker build; Render needs BACKEND_URL + OPS_EXCLUDED_EMAILS

**Files:** _none in the working tree — already committed?_

---

## 2026-12-08 01:09 IST · `hide-old-pages`

**Summary:** Hid old pages (menu + routes → Home), date range bar only on Home, Home tiles no longer link to stale pages; Home reads current/previous/now in parallel, now-block cached, no RELEASE SAVEPOINT

**Notes:** Branch hide-old-pages; /simplify not run (usage limit)

**Files:** `backend/bookr_analyst/home_api.py`, `backend/bookr_analyst/live.py`, `backend/tests/test_home_api.py`, `backend/tests/test_live.py`, `frontend/src/App.tsx`, `frontend/src/pages/Home.tsx`, `frontend/src/pages/SessionDetail.tsx`

---

## 2026-12-08 12:31 IST · `live-sections`

**Summary:** Task 1 (live sections): live_page helper (range 400, compared windows in parallel, read/read_parallel, 20 s cache + 503), mask_email, Bookings API: /api/bookings numbers+daily, /api/bookings/list (status groups, 50 a page), /api/bookings/{flights|hotels}/{id} detail (legs, stay, payment, wallet, webhooks, masked user, also in chat); check_live allow-list

**Notes:** Branch live-sections. 167 tests green, frontend build green. Readers run read-only against production (today, 30d, a confirmed flight, a confirmed hotel, a failed flight): no section errors. /simplify skill not run (no subagents in this task): manual simplification pass instead.

**Files:** `backend/bookr_analyst/api.py`, `backend/bookr_analyst/bookings_api.py`, `backend/bookr_analyst/live_page.py`, `backend/bookr_analyst/masking.py`, `backend/bookr_analyst/readers/__init__.py`, `backend/bookr_analyst/readers/booking_detail.py`, `backend/bookr_analyst/readers/bookings.py`, `backend/scripts/check_live.py`, `backend/tests/test_bookings_api.py`
## 2026-12-08 12:14 IST · `worktree-agent-a2475c37c992528d9`

**Summary:** Task 7: laptop catch-up job (run_friction.py, install_friction_job.py, friction_schedule.json)
## 2026-12-08 12:27 IST · `worktree-agent-acc6adc7010b607e7`

**Summary:** Tech & AI issues frontend (TechAI.tsx, nav, redirects, merge UI)

**Files:** _none in the working tree — already committed?_

---

## 2026-12-08 12:44 IST · `live-sections`

**Summary:** Task 1 follow-up: UPI ids masked ([upi]); hotel ON_HOLD/CANCELLATION_PENDING pending and REFUNDED cancelled in the bookings list only; /api/bookings/list?user= (one account, range kept, exclusion not applied) and user.id in the booking detail; /api/bookings reads daily in the current window's transaction (2 connections); live_page.read lambda rename

**Notes:** 216 tests green, frontend build green; endpoints re-run read-only against production via the local server (stopped).

**Files:** `backend/bookr_analyst/bookings_api.py`, `backend/bookr_analyst/live_page.py`, `backend/bookr_analyst/masking.py`, `backend/bookr_analyst/readers/booking_detail.py`, `backend/bookr_analyst/readers/bookings.py`, `backend/tests/test_bookings_api.py`
## 2026-12-08 12:38 IST · `worktree-agent-a2651f501b3ce2b73`

**Summary:** Task 2: live chat view API (GET /api/chats/{id}) and Conversations list (GET /api/chats)

**Files:** `backend/bookr_analyst/api.py`, `backend/bookr_analyst/chats_api.py`, `backend/bookr_analyst/readers/chat.py`, `backend/tests/test_chats_api.py`

---

## 2026-12-08 12:43 IST · `worktree-agent-a2651f501b3ce2b73`

**Summary:** Task 2 fix round 1: card_summary for oversized cards (octet_length gate); warm live pool (min_size=POOL_MAX, max_idle=600, check) with startup warm-up

**Files:** `backend/bookr_analyst/api.py`, `backend/bookr_analyst/live.py`, `backend/bookr_analyst/readers/chat.py`, `backend/tests/test_chats_api.py`, `backend/tests/test_live.py`

---

## 2026-12-08 12:51 IST · `live-sections`

**Summary:** Task 4: Bookings tabs (bookings, payments, demand), booking detail drawer, chat page, Home tile links

**Files:** _none in the working tree — already committed?_

---

## 2026-12-08 14:59 IST · `live-sections`

**Summary:** frontend review fixes (paged lists, drawer, phone cards)

**Files:** _none in the working tree — already committed?_

---

## 2026-12-08 18:29 IST · `live-sections`

**Summary:** Live sections: Bookings (list, detail, chat, payments, demand), Users, Funnel, Groups, Support, Conversations (journey/product filters), Tech & AI (quality, services), menu of live pages only with old-page redirects; final review fixes (2 connections per endpoint, Home-only polling, all-time user bookings, masking keys); simplify cleanups

**Files:** _none in the working tree — already committed?_
