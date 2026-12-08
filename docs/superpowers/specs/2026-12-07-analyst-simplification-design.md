# Bookr Analyst: simpler, live, one place for everything

Status: **for approval** (2026-12-07). Open questions answered; nothing here is built yet.

Sources read: Bookr Analyst `main` (116027c); Bookkr Ops = `ops-dashboard/` on branch `worktree-ops-dashboard` of
`bookkrapp/bookkr-combined` (f6f6c3a8e, 4 Dec); TV Stats = `tools/tv-stats/` on branch `worktree-tv-stats` (21800583d,
4 Nov); Bookkr data model = `bookkrapp/prisma/schema.prisma` on `bookkr-combined` `main`.

Marks used below: **[decided]** = the founder decided it in the conversation. **[call]** = my proposal, open to correction.

---

## 1. Intent

The founder is the only regular user. Every day they want to know, in seconds: **how many bookings happened, how many
people signed up, and how many support tickets were raised and are still pending** [decided]. When something looks
off, they want to drill from a number to the individual booking, its payment, its user and its chat, or to a group, or
to an AI/technical issue, without hunting through 34 screens.

Today Bookr Analyst has 9 sections, 28 sub-pages, plus Conversations, Ask, Feature tracker and three detail pages. It shows
the same thing in several places under different definitions, and it reads a copy of the database that is only as fresh
as the last manual **Refresh data** (a full re-copy that took 240 s on 20 Nov and grows every day). Bookkr Ops and TV
Stats are two more dashboards that the founder also checks.

The goal: one dashboard, fast like Bookkr Ops, accurate, usable on a phone, with fewer and more meaningful numbers.
Bookkr Ops and TV Stats are retired once it covers them [decided].

### Goals
- Home shows the founder's three daily numbers first, then anything that needs action.
- Every number is read live from Bookkr's database, the way Bookkr Ops does it [decided]. Changing the date range is
  as quick as on Bookkr Ops. No sync, no Refresh button.
- Detail (a booking, a chat, a group, a list behind a number) is queried only when opened [decided].
- One definition per metric, the Bookkr Ops definitions [decided]; flights and hotels always shown separately [decided].
- New: booking list and booking detail with its one chat [decided]; group travel section [decided].
- Friction Finder groups repeated issues so the founder reviews issues, not chats, and can export tech and AI action
  items whenever they want [decided].
- Works on mobile [decided].

### Non-goals
- No new metrics beyond those named in this document.
- No changes to the Bookkr app, its data collection, or its database schema (no indexes, views or grants added to
  production as part of this work).
- No read replica (cost) [call]. No scheduled reports or emails. No TV mode.
- Friction Finder judging is not moved to the server: it stays a local run on the Claude subscription
  (`backend/scripts/run_day.py`) [decided].

### Anti-goals (a failure even if it technically works)
- A page that is slower than Bookkr Ops for the same range, or a number that differs from Bookkr Ops for the same range.
- A personal-data column (email, phone, name, traveller details, PNR, documents, payment payloads) selected by a live
  query or reaching the browser. Free text (chat messages, comments, failure reasons) goes through `masking.py` exactly
  as today's Conversations page does; it does not catch names written inside free text (TRACKER Q8), and that stays a
  known gap rather than something this work adds an NER step for [call].
- A background job or preloading that adds database cost without the founder opening a page.
- A page that needs a manual refresh to show today's data.

---

## 2. Current state (summary of the Phase 1 analysis)

**Inconsistent numbers.**
- Overview › Summary "Bookings"/"GMV" counts flights with status `BOOKED` only (`booking_ops`). Overview › Bookings &
  money counts flights `BOOKED`/`TICKETED` plus hotels `CONFIRMED` (`bookings_all`, the Ops definition). Ops › Outcomes
  and the chat detail use the flight-only table, so hotel bookings never show inside a conversation.
- Three "active user" definitions: sent a message (Overview), active day = sent a message (Users › Retention,
  Behaviour), any person-caused app event (Users › Activity, the Ops definition). Two "returning" definitions.
- Two "money at risk" rules: Ops › Outcomes (flight status) and Needs action (Ops rules incl. Razorpay webhooks).
- The date range applies to some pages and not others; Friction Finder has its own period picker; every page carries
  chips explaining which filters apply.

**Clutter.** Top searched lists on Summary and Demand; top booked on Bookings & money and Demand; Friction Finder alone
has 7 tabs, 4 of them export/workflow tools; a Feature tracker that is a migration checklist.

**Why it feels like syncing.** The API reads a copy (`analyst` schema) and "now" is the last sync. Today and
Yesterday show nothing new until someone presses Refresh data, which re-copies every table and rebuilds every derived
table. There is no scheduled sync since 24 Nov. Users › Retention rebuilds every user's all-time activity from all
messages several times per request. No browser cache, so every tab switch refetches. The Analyst Neon database
suspends when idle and pays a cold start. Bookkr Ops, by contrast, reads production live through `ops_readonly`: one
request per range, one read-only transaction, current and previous window together, cached 20 s per range.

**Gaps against Bookkr Ops and TV Stats.** Not in Analyst: Active now, referrals given/availed (added to Ops on 4 Dec),
latest 500s, range in the URL. From TV Stats: sign-up method (email/Google/Apple), with-phone count, joined in the
last 30 minutes, latest sign-ups.

---

## 3. Approaches considered

| | Approach | Trade-off | Verdict |
|---|---|---|---|
| A | **Live reads on production for every dashboard and drill-down** (the Bookkr Ops way), through the read-only `ops_readonly` login, short cache per range. The `analyst` copy is used only by the local Friction Finder run. | Always current, no sync in daily use, lowest Analyst DB cost. Every page view runs small read-only queries on production (cache and timeouts bound it). Two rules in CLAUDE.md change. | **Chosen** [decided] |
| B | Keep the copy, make the sync incremental every ~5 minutes, fix slow queries. | Production never sees dashboard queries, but data is up to 5 min old, the Analyst DB stays awake all day (cost), and the sync machinery grows. | Rejected by the founder |
| C | Metric definitions as views inside production (the TV Stats `launch_stats` way). | Needs DDL on production; views block Bookkr migrations (TV Stats README). | Rejected |

Within A, the Friction Finder keeps its current local flow unchanged: `scripts/run_day.py` syncs into the `analyst`
schema, judges with the Claude subscription, groups issues and writes to the `friction` schema; the deployed app only
reads the `friction` schema [decided].

---

## 4. Information architecture

### Current vs proposed

| Current (12 menu entries, 28 sub-pages, ~34 screens) | Proposed (7 menu entries, 12 views + drill-downs) |
|---|---|
| Overview: Summary, Bookings & money, Demand | **Home** (one screen) |
| Funnel: Conversion, Speed & effort, Journeys compared, Trip planning, Checkout steps | **Bookings**: Bookings · Payments · Demand |
| Booking & payment ops: Needs action, Payments, Outcomes, Support | **Users**: Sign-ups & sources · Activity & retention · Wallet & referrals |
| Growth: Signups & vouchers, Wallet, Traffic sources | **Funnel** (one page, six sections) |
| Users & retention: Activity, Retention, Behaviour | **Groups** (one page) |
| Quality & reliability: Reply ratings, Server errors, Operations | **Support** (one page) |
| Conversations · Ask · Friction Finder (7 tabs) · Feature tracker | **Tech & AI**: AI issues · Ratings & errors · Services |
| | Drill-downs (no menu entry): booking, chat, user, group, issue |

Plus Bookkr Ops (1 page) and TV Stats (1 page) retired.

Purpose of each section:

- **Home**: the daily glance. Founder's three numbers, what needs action, is anything down.
- **Bookings**: what was booked and paid, one row per booking, and the full story of any booking.
- **Users**: who signed up, from where, who is active and coming back, wallet and referrals.
- **Funnel**: where chats convert or stall.
- **Groups**: whether group travel gets used and leads to bookings.
- **Support**: tickets raised, pending and waiting on us.
- **Tech & AI**: what is broken or misunderstood, grouped and ranked, with action items on demand.

Business sections come first; Tech & AI sits at the bottom of the menu so the two never mix on one screen.

### Shell (every page)
- Desktop: left sidebar with the 7 entries; a section's views show as tabs under its title. Mobile: the sidebar
  becomes a menu button; tabs scroll sideways; tiles stack in one column; tables become cards [decided: mobile].
- Top bar: date range. Presets **Today** (default), **Yesterday**, **7 days**, **30 days**, **This month**, **Custom**
  (two IST dates). 90d and All are removed [decided]. Custom is capped at 92 days, as on Bookkr Ops [call].
- The range lives in the URL (`?range=7d`, `?from=2026-12-01&to=2026-12-07`) so a link opens the same view, and is
  remembered in the browser for the next visit [call].
- Every range number shows its change against the previous period with the Bookkr Ops rules: today so far vs
  yesterday up to the same time, yesterday vs the day before, 7 days (the last 7×24 hours, as Bookkr Ops counts it) vs
  the 7×24 hours before, 30 days likewise, this month vs last month up to the same day, custom vs the same length just
  before. Shown as `+20%`, `−8%`, `new`, or nothing when both are zero.
- Numbers marked **now** (open tickets, needs action, active now, wallet outstanding, service status) ignore the range
  and say so with a small "now" tag instead of the filter chips used today.
- Team and test accounts are always excluded (`INTERNAL_USER_IDS`, `INTERNAL_EMAIL_DOMAINS`); the toggle is removed
  and a footnote says how many accounts are excluded [call].
- "Updated 14:32:05" next to the range instead of "Data as of last sync"; no Refresh data button. Home re-reads every
  60 s while the tab is visible; other pages re-read when the range changes or the page is opened [call].

---

## 5. Page by page

Times are IST. "Click" means a request made only at that moment.

### 5.1 Home
Order matters: the first screen on a phone shows rows 1 and 2.

1. **Three tiles** (range numbers, each with change vs previous):
   - **Bookings**: Flights confirmed · Hotels confirmed (two numbers, never added together); under each, its GBV.
     Click → Bookings list for the range, that product, Confirmed.
   - **New sign-ups**: accounts created; under it Email / Google / Apple, and guests started as a small number.
     Click → Users › Sign-ups & sources.
   - **Support tickets**: raised in range; under it **open now** and **awaiting our reply now** (oldest wait).
     Click → Support.
2. **Needs action** (now; shown only when something is in it, red): paid not booked (count, ₹), paid and stuck at
   TripJack (count), tickets waiting over 24 h. Each line opens its list (Bookings list filtered, or Support).
3. **Service status line** (now): "All services OK" or "TripJack hotels down · SerpAPI credits low"; click → Tech & AI ›
   Services. The Bookkr Ops rule applies: SERVICE DISRUPTION when a critical service is down, CHECKS NOT SET UP when a
   critical check has no configuration.
4. **Live line** (now): Active now (last 5 minutes), DAU today vs yesterday, WAU vs the week before; accounts and
   guests apart.
5. **One chart** (desktop and phone): confirmed flights, confirmed hotels and sign-ups per day for the range (hidden
   for Today and Yesterday, where it would be one bar).

### 5.2 Bookings › Bookings
- **Numbers**, two columns, Flights | Hotels: confirmed, GBV, paid by card/UPI, paid from wallet, bookings that used
  the wallet, average booking value, cancelled, failed, abandoned at payment (flights only).
- **One chart**: per day, with a toggle Count | GBV, flights and hotels as two series [call: merges the two charts on
  today's Bookings & money].
- **Booking list** (one row per booking row in Bookkr): status chips All attempts · Confirmed (default) · Pending ·
  Failed · Cancelled · Abandoned; product Flights · Hotels · Both. Columns: time, product, route or city, airline or
  hotel, travellers, amount (wallet part), status, account/guest. 50 per page.
  - A trip ticketed as two one-way tickets is two rows linked by `fareSnapshotJson.planLeg.legGroupKey`; each shows
    "Ticket 1 of 2" and links to the other.
  - A flight and hotel booked from the same chat each show "Also booked in this chat: …".
  - Failed rows show the failure reason (masked text) in the row.
- **Booking detail** (click; drawer on desktop, full screen on phone), one request:
  - Summary: product, status, total, wallet part, card part, created / ticketed / cancelled times, provider booking id,
    PNR present (yes/no, never the PNR), confirmation email sent.
  - Flight: legs table (airline, flight number, from → to, departure and arrival, stops) read from
    `fareSnapshotJson.tripInfo`, falling back to `fareSnapshotJson.trips[].segments`, then
    `bookResponseJson.trips[].segments` (same order as `bookkrapp/src/.../chat/bookingItinerary.ts`); fare name, LCC;
    traveller count by type. No traveller names or documents.
  - Hotel: hotel name, city, check-in, check-out, nights, rooms and guests (from `stay`), hold vs pay now, refund and
    cancellation charge.
  - Payment: payment order status with authorized / captured / voided times; each attempt (method, status, error);
    refunds; wallet entries held / spent / released; Razorpay webhook events in time order.
  - User: short user id, account or guest, sign-up date, method and source, bookings and chats to date, link to all
    their bookings, and their email masked (`a•••@gmail.com`) [decided]. Full contact details stay in Bookkr admin.
  - Chat: **Open chat** (click) loads the booking's one chat (`chatSessionId`) [decided]. When it is empty: "No chat
    recorded for this booking (made before Aug 2026, outside chat, or a web retry)."

### 5.3 Bookings › Payments
Payment success rate overall and by UPI / card / netbanking (with change), attempts per day, still pending, top failure
reasons, refunds (count, amount, status). Click on a method or reason → the attempts behind it, each linking to its
booking.

### 5.4 Bookings › Demand [decided: required]
Flight and hotel searches (count), bookings per 100 searches (flights, hotels; from Bookkr Ops "Growth"). Two
side-by-side lists per product: most searched vs most booked (routes and airlines for flights, cities for hotels).
Click a route or city → Bookings list filtered to it.

### 5.5 Users › Sign-ups & sources
- Numbers: new accounts (no guests, no deleted accounts), by method Email / Google / Apple / other, with a phone number,
  guests started; **joined in the last 30 minutes** (now) [from TV Stats].
- Chart: accounts and guests per day.
- Where they come from: sign-ups by `signupSource`; unique visitors and visits by source (`SourceVisit`); top referrers;
  top landing pages; campaigns (UTM from `visit_attributed`) with how many of their users booked.
- Latest 10 sign-ups: time, masked email, method, source, platform.

### 5.6 Users › Activity & retention [decided: required]
One definition of active throughout: any event a person caused (Bookkr Ops definition) [decided].
- Activity: active people in range (accounts | guests; web | app), DAU today/yesterday and WAU (now), returning rate
  (used Bookkr on a later IST day than their first ever), stayed from the previous period; one chart of daily active
  accounts vs guests with a web/app toggle.
- Retention (section below): came back within 7 / 30 days, median days between active days, weekly cohorts (last 8
  weeks), how many days users were active. Recomputed on the event-based definition instead of chat messages [call].
- Behaviour (section below, loads when opened): behaviour by chat number (1st chat vs 2nd and later: searches,
  bookings), most active users (top 20, click → that user's bookings and chats). Chat-based by nature.

### 5.7 Users › Wallet & referrals [decided: wallet required]
Wallet credit customers can spend now (any / flights only / hotels only), launch vouchers granted in range, voucher
holders who have spent, wallet money spent in range, credits and debits by kind; referrals given out and availed (as
on Bookkr Ops since 4 Dec).

### 5.8 Funnel [decided: required]
One page; a journey filter (one-way, round trip, flight + hotel, hotel, trip planning, not clear yet) at the top
applies to sections 2 and 4. Sections 1 and 2 load with the page; 3 to 6 load when opened [call: on-demand cost].
1. Headline: chats started, flight searches, hotel searches, bookings per 100 searches.
2. Conversion: chat created → user engaged → intent captured → search run → results shown → booking attempted →
   booked. Booked = a confirmed flight or hotel booking from that chat (was: flight BOOKED only). Click a stage → the
   chats that stopped there (paged) → chat.
3. Journeys compared: one table (journey, chats, booked, booked %), replacing two charts.
4. Speed & effort: median user messages and minutes to first search, chats with no search, flows never resolved,
   chats with failure messages.
5. Trip planning vs direct: the planning funnel (planned → saw plan ideas → picked dates → searched → booked) against
   direct searches.
6. Checkout steps: per product, each step viewed / completed / skipped; click a step → the attempts whose last step
   was that one.

### 5.9 Groups
A group is a chat with `isGroupChat = true` that has had **at least two members** [decided]. Single-member "groups" do
not appear anywhere [decided]. A group's date is when its second member first joined [call].
- Numbers for the range (activity in the range): groups formed, members who joined, messages sent by people, replies
  from Bookkr, trip plans generated, groups that ran a flight search that returned results, groups with a confirmed
  booking.
- Conversion (groups formed in the range, stages reached so far): formed → two or more people wrote → trip plan
  generated → flight search with results → booked, with % between stages [call].
- Group list: formed, members, people's messages, Bookkr replies, plans, flight searches with results, hotel
  searches, bookings, last activity, furthest stage. Filter by stage.
- Group detail (click): members (role, status, joined and left times, account or guest, masked email), invites sent by channel and
  how many were used, the group's bookings (each opens the booking detail), and **Open chat** (click).

### 5.10 Support
Tickets raised in range (with change), open now, awaiting our reply now by priority with the oldest wait and how many
waited over 24 h, closed in range, median time to close; one chart raised vs closed per day; a ticket list (number,
priority, status, created, last message, waiting time, account/guest) without subjects or message text. Click a ticket
→ its user's bookings and chats. Ticket text stays in Bookkr admin.

### 5.11 Tech & AI › AI issues (Friction Finder, reshaped)
The founder wants similar issues grouped so review is short and the same issue is never reviewed twice [decided].
- Default view: open issues ranked P1 → P3, grouped by category (Bucket › Category › Issue, which exists in
  `friction/investigation.py`). Each issue: users hit, chats, trend, chats that still booked, owner lane (Tech, or AI:
  prompt / RAG / fine-tune). The top shows the latest Claude brief for the range when one exists, and "N of M days in
  this range analysed".
- Review per issue, not per chat: **Confirm** (an action item), **Not an issue**, **Fixed**, **Won't fix**,
  **Merge into…**. New occurrences of a closed issue are counted silently; only an issue that comes back after
  **Fixed** returns to the list, flagged "Back after fix" (this rule already exists: `regression` in
  `issues.period_report`).
- Issue detail: what goes wrong, recommended fix, the evidence chats (click → chat). A single chat can still be marked
  "Not friction" there; the separate Review queue tab goes.
- Fewer duplicate issues: at the end of each local run, a **consolidation pass** has Claude read every open issue and
  merge the ones with the same root cause [call]. Merges it is sure about are applied and listed under "Merged in the
  last run" with **Undo**; the rest appear as suggested merges, one click each [call].
- **Confirm** is the existing `in_progress` status, shown as "Confirmed"; issues already in progress count as
  confirmed [call].
- Action items on demand: **Tech action items** (the existing code-agent investigation brief) and **AI action items**
  (the existing intent RAG pack, prompt rules and fine-tune queue). Each is one button that downloads the file, covering
  every issue not closed, confirmed ones first and marked, so a download is never empty before a review [call]. The
  RAG pack already works per issue (`issues.rag_pack_items`). The fine-tune queue still needs chats a person checked:
  issue detail keeps a per-chat **Good example** tick (the existing `agree` verdict), used only for that file [call].
- Running an analysis stays a local command (`python scripts/run_day.py <day>`); the deployed app shows the last
  analysed day and that command, and no Run button or daily schedule [decided].

### 5.12 Tech & AI › Ratings & errors
Thumbs up / down and the thumbs-down share (with change); latest thumbs-down comments (masked), each opening its chat;
server errors (5xx) per day, by endpoint, and the latest five. 4xx rejected requests are removed [decided].

### 5.13 Tech & AI › Services
The Bookkr Ops service rows (Bookkr API, Postgres, Redis, travel gateway, payments, TripJack flights and hotels,
SerpAPI, SearchAPI, Tavily, OpenAI, Ably), credits left, and the TripJack hotel catalogue sync, re-checked every 5
minutes (existing `service_checks.py`). Provider success rates from `ProviderCallLog` wait until that table exists in
production [defer].

### 5.14 Chat view (drill-down only)
Opened from a booking, group, funnel stage, thumbs-down or issue. Loads on click: messages with cards (intent
confirmation, results, payment result), intents, flight and hotel searches with result counts, **flight and hotel
bookings** (today only flights show), and LLM calls by task. Text and card JSON are masked before they leave the API.
The browse-all-chats list (Conversations) is removed: every way in is a drill-down [call, needs approval with §6].

---

## 6. Consolidation table

Removing something from the dashboard never stops Bookkr collecting the data. Backend endpoints of removed pages are
deleted only in the clean-up phase (§10, phase 7), and only with the founder's OK on that list.

| Existing | Purpose today | Action | Why | Impact |
|---|---|---|---|---|
| Overview › Summary: Chat sessions | Volume of chats | Relocate → Funnel §1 | Funnel input, not a daily number | Off Home |
| Overview › Summary: Active users (sent a message) | Engagement | Merge → Users › Activity (event definition) | Second definition of active | Number changes (higher) |
| Overview › Summary: Flight / hotel searches | Demand volume | Relocate → Funnel §1, Demand | Funnel input | Off Home |
| Overview › Summary: Bookings (flights), GMV | Bookings | Merge → Home tile, Ops definitions, flights and hotels apart | Flight `BOOKED` only, disagreed with Bookings & money | Numbers rise (TICKETED and hotels now counted) |
| Overview › Summary: Chat → booking % | Conversion | Relocate → Funnel §2 | Funnel metric | — |
| Overview › Summary: LLM cost | AI spend | Remove [decided] | Not used | `LlmCallLog` untouched; per-chat LLM calls stay in the chat view |
| Overview › Summary: Daily activity chart | Trend | Merge → Home chart | One chart on Home | — |
| Overview › Summary: Top searched routes / cities | Demand | Merge → Bookings › Demand | Duplicate | — |
| Overview › Summary: Money at risk banner | Alert | Retain → Home Needs action (Ops rules) | Two rules today | One rule |
| Overview › Bookings & money: numbers | Bookings, GBV, wallet | Retain → Bookings › Bookings | Essential | — |
| Overview › Bookings & money: two daily charts | Trend | Merge → one chart with Count / GBV toggle | Less space | — |
| Overview › Bookings & money: top airlines / routes / cities | What sells | Relocate → Demand | Belongs with demand | — |
| Overview › Demand | Searched vs booked | Relocate → Bookings › Demand [decided: required] | — | — |
| Funnel › Conversion | Stage drop-off | Retain → Funnel §2 | Essential | Booked now includes hotels and TICKETED |
| Funnel › Journeys compared | Journey mix | Merge → Funnel §3 (one table) | Was two charts | — |
| Funnel › Speed & effort | Effort to search | Retain → Funnel §4 (on open) | Secondary | — |
| Funnel › Trip planning | Planning vs direct | Retain → Funnel §5 (on open) | Secondary | — |
| Funnel › Checkout steps | Checkout drop-off | Retain → Funnel §6 (on open) | Secondary | — |
| Ops › Needs action | Money taken, not booked | Relocate → Home strip + lists | Daily | — |
| Ops › Payments | Payment health | Relocate → Bookings › Payments | — | — |
| Ops › Outcomes (status × payment status, why failed, own severity) | Flight outcomes | Remove [decided] | Duplicate of Needs action and the booking list's Failed filter | `booking_ops` table kept (Friction Finder reads it) |
| Ops › Support | Tickets | Relocate → Support (own section) | Daily number | Gains a ticket list |
| Growth › Signups & vouchers | Sign-ups | Relocate → Users › Sign-ups; vouchers → Wallet & referrals | — | Gains method, phone, last 30 min |
| Growth › Wallet | Wallet credit | Retain → Users › Wallet & referrals [decided] | — | Movements table trimmed to credits/debits by kind |
| Growth › Traffic sources | Acquisition | Relocate → Users › Sign-ups & sources | Acquisition belongs with sign-ups | — |
| Users › Activity | Active people | Retain | Essential | — |
| Users › Retention | Coming back | Retain [decided], recomputed on event activity | One definition of active | Numbers change |
| Users › Behaviour | Usage patterns | Retain [decided], loads on open | — | — |
| Quality › Reply ratings | AI quality | Relocate → Tech & AI › Ratings & errors | — | — |
| Quality › Server errors 5xx | Reliability | Retain → Ratings & errors | — | Gains latest five |
| Quality › Server errors 4xx | Rejected requests | Remove [decided] | Not used | Events stay in `AnalyticsEvent` |
| Quality › Operations | Service health | Relocate → Tech & AI › Services; status line on Home | — | — |
| Conversations list (search, filters) | Browse chats | Remove [call] | Every way in is now a drill-down; text search over live messages is costly | Chat view stays |
| Chat detail | One chat | Retain, live, masked, loads on click | Drill-down target | Now shows hotel bookings |
| Ask | Questions in plain English | Remove from dashboard [decided] | Not used | `ask.py` and `friction.ask_log` stay |
| Friction › Brief | Period summary | Merge → AI issues header | — | — |
| Friction › Issues | Ranked issues | Retain → AI issues (default) | Core | Issue-level review |
| Friction › Patterns | Areas and types | Merge → AI issues (category grouping) | Same register | — |
| Friction › Review queue | Per-chat verdicts | Relocate → issue detail (evidence chats) | Review per issue, not per chat [decided] | Less review time |
| Friction › Code-agent export | Tech investigation | Merge → "Tech action items" button | — | — |
| Friction › Training data | RAG / fine-tune files | Merge → "AI action items" button | — | — |
| Friction › Rules | How it decides | Relocate → "How it works" link | Reference only | — |
| Friction: Run analysis button, `FRICTION_DAILY_AT` | Run on server | Remove from deployed app [decided] | Runs locally on the subscription | CLI unchanged |
| Feature tracker | Migration checklist | Remove [decided] | Not analytics | — |
| Date presets 90d, All | Long ranges | Remove [decided] | Not used | Custom up to 92 days |
| "Exclude internal users" toggle | Filter | Remove [call] | Always on | Footnote shows the count |
| Refresh data button, sync status, auto-sync on start | Freshness | Remove | Live reads | `sync.py` stays for local Friction runs |
| Filter chips on every page | Explain filters | Remove | One range everywhere; "now" tag on live numbers | — |
| Bookkr Ops: Active now | Live users | Add → Home live line | Parity | — |
| Bookkr Ops: referrals given / availed | Refer & earn | Add → Wallet & referrals | Parity | Reads `Referral` |
| Bookkr Ops: bookings per 100 searches | Conversion | Add → Funnel §1, Demand | Parity | — |
| Bookkr Ops: latest 500s | Errors | Add → Ratings & errors | Parity | — |
| Bookkr Ops: range in URL | Shareable | Add | Parity | — |
| Bookkr Ops: provider rows from `ProviderCallLog` | Provider health | Defer | Table not in production | — |
| TV Stats: people joined (waitlist + sign-ups) | Launch count | Merge → New sign-ups, no waitlist [decided] | Waitlist not needed | — |
| TV Stats: joined last 30 min, sign-up method, with phone, latest joins | Launch pulse | Add → Users › Sign-ups | Parity | — |
| TV Stats: daily joins (7 days), source visits today | Trend | Merge → sign-ups chart, visits by source | — | — |
| TV Stats: bell, TV refresh, b-roll | TV display | Remove | TV Stats retired | — |
| New: booking list and detail | Booking investigation | Add [decided] | Requirement 3 | — |
| New: Groups | Group travel | Add [decided] | Requirement 4 | — |

---

## 7. Data and metric definitions

### 7.1 Conventions
- Bookkr's `DateTime` columns are `timestamp without time zone` holding UTC (192 of them, none `timestamptz`). Every
  window is built as IST calendar boundaries converted to UTC wall-clock text, as `ops-dashboard/src/metrics.js` does
  (`utc()`), never as a zone-aware parameter. IST has no daylight saving, so +05:30 is fixed.
- A range is `[from, to)`. "Now" is the request time (not a sync time).
- Excluded accounts: the union of Bookkr Ops' `OPS_EXCLUDED_EMAILS` (resolved by the existing
  `ops.user_ids_for_emails`), Analyst's `INTERNAL_USER_IDS`, and users whose email domain is in `INTERNAL_EMAIL_DOMAINS`
  (tested in `WHERE` only; email is never selected) [call]. Applied to every number tied to a user, as on Bookkr Ops; a
  group is excluded when its creator is [call]. Errors, service checks and the hotel sync include everyone.
- Bookkr Ops created a few read-only objects in production's `ops` schema: `ops.activity` (a narrow view of
  `AnalyticsEvent`), `ops.accounts_created`, `ops.user_ids_for_emails`, `ops.payment_webhooks`. The ported readers keep
  using them, so nothing new is added to production; retiring the Ops board must leave the `ops` schema in place.
- Guests: `User.id LIKE 'guest_%'` (or email `@anonymous.bookkr.local`). When a guest signs up, Bookkr moves their chats,
  messages and memberships to the account (`AuthService.ts:1256-1293`), so counts can shift after the fact.
- Amounts: `FlightBooking.amountPayable` is rupees; hotel `amount`, every `walletAmount` and payments-service amounts are
  paise. Money totals are INR only.

### 7.2 Definitions (the Bookkr Ops ones unless noted)

| Metric | Definition | Source |
|---|---|---|
| Confirmed booking | Flight `status IN ('BOOKED','TICKETED')`; hotel `status = 'CONFIRMED'`. Belongs to its `createdAt`. | `FlightBooking`, `HotelBookingState` |
| Failed / cancelled / abandoned | Flight `FAILED` except `failureReason = 'User abandoned payment'` (= abandoned); hotel `FAILED`/`ABORTED`; `CANCELLED` | same |
| GBV | Full price of confirmed bookings incl. the wallet's share; card part = GBV − wallet | same |
| Paid not booked / stuck at TripJack | Exactly the Bookkr Ops rules (`ops-dashboard/src/queries/payments.js`: `readPaidNotBooked`, `readStuck`), incl. late authorizations from `payments."WebhookEvent"` | bookings, `payments.*`, `WalletEntry` |
| Payment success rate | Succeeded attempts / attempts, by method | `payments."PaymentTransaction"` |
| New sign-up | `User` created in range, not a guest, `deletedAt IS NULL` | `User` |
| Sign-up method | Email if `passwordHash` is set; else Google / Apple from `UserIdentity.provider`; else other (TV Stats rule; `passwordHash` is tested for null only, never selected) | `User`, `UserIdentity` |
| With phone | `trim(phone) <> ''` (tested, never selected) | `User` |
| Source | `User.signupSource` (first touch) for sign-ups; `SourceVisit.source` (else `rawSource`) for visitors; `visit_attributed` UTM for campaigns | `User`, `SourceVisit`, `AnalyticsEvent` |
| Active person | Any `AnalyticsEvent` with a `userId` except `client_error`, `server_error`, `request_rejected`, `app_backgrounded`, `booking_confirmed`, `booking_failed` | `AnalyticsEvent` |
| Returning | Of those who *used* Bookkr in range (activity minus loads, views and sign-in events: the Ops `NOT_ENGAGEMENT` list), the share whose last day in range is later than their first-ever used day | `AnalyticsEvent` |
| Stayed | Of those active in the previous period, share active again in this one | `AnalyticsEvent` |
| Active now | Distinct active people in the last 5 minutes | `AnalyticsEvent` |
| Ticket raised / open / awaiting reply | Created in range / status not closed now / `status = 'OPEN'` now (customer wrote last), oldest `lastMessageAt` | `SupportTicket` |
| Referrals given / availed | `Referral.createdAt` in range / `Referral.rewardedAt` in range | `Referral` |
| Thumbs | `AssistantMessageFeedback.isPositive` | same |
| Server errors | `AnalyticsEvent` `server_error` (path ids replaced by `:id`) | same |
| Chat funnel stages | As `transform.py` today (card types, flow state, search rows), computed live for chats created in range; Booked = a confirmed flight or hotel booking with that `chatSessionId` | `ChatSession`, `Message`, `UnifiedChatFlowState`, searches, bookings |
| Journey type | As `transform.py` `JOURNEY_SQL` today | same |
| Group | `ChatSession.isGroupChat` and ≥ 2 distinct users in `ChatSessionMember` (any status) | `ChatSession`, `ChatSessionMember` |
| Group formed at | Earliest `ChatMembershipPeriod.createdAt` among non-owner members; fallback `ChatSessionMember.joinedAt` for members backfilled on 2 Aug | `ChatMembershipPeriod`, `ChatSessionMember` |
| Members joined | Non-owner membership periods created in range (first joins only) | `ChatMembershipPeriod` |
| Group messages | `Message` in a group chat, `role = 'USER'` (people) or `'ASSISTANT'` (Bookkr); `SYSTEM` events not counted | `Message` |
| Trip plan generated | `Message.metadata.card.type = 'itinerary_options'` in a group chat | `Message` |
| Flight search with results | `FlightSearchRequest` in the group chat with a `FlightSearchResult` that has at least one `FlightOption` | searches |
| Group booking | Confirmed flight or hotel booking whose `chatSessionId` is the group chat | bookings |

### 7.3 Relationships

```
User ─┬─< ChatSession (userId = creator) ─┬─< Message (chatSessionId; userId = sender)
      │        │ isGroupChat              ├─< ChatSessionMember ─< ChatMembershipPeriod
      │        │                          ├─< ChatInvite ─< ChatInviteRedemption
      │        │                          ├─< FlightSearchRequest ─< FlightSearchResult ─< FlightOption
      │        │                          └─< HotelSearchRequest ─< HotelSearchResult
      ├─< FlightBooking (userId, chatSessionId → one chat, nullable) ──paymentOrderId──┐
      ├─< HotelBookingState (userId, chatSessionId → one chat)       ──paymentOrderId──┤
      │                                                       payments."PaymentOrder" ─< "PaymentTransaction" ─< "Refund"
      │                                                       payments."WebhookEvent" (by razorpay order / payment id)
      ├── Wallet ─< WalletEntry (referenceType FLIGHT/HOTEL/LAUNCH_VOUCHER…, referenceId = booking id)
      ├─< SupportTicket · AssistantMessageFeedback · AnalyticsEvent · Referral · UserIdentity
SourceVisit (visitorId; not linked to User)
```

- No container "trip": each flight and hotel booking is its own row; a combined round-trip fare is one row with several
  legs; two one-way tickets are two rows sharing `planLeg.legGroupKey`; a flight and a hotel relate only through the
  same chat.
- No flight segment table: legs live in JSON (order in §5.2).
- `FlightBooking.chatSessionId` is empty for rows before migration `20260814120000`, bookings outside chat, and web
  retries without the chat (`usePayment.ts:319-328`).
- Group data from before 2 Aug 2026 was dropped by Bookkr's `unified_chat_membership` migration.

---

## 8. Performance plan

- **Live reads.** A new `live.py` holds a small connection pool to `SOURCE_DATABASE_URL` (the `ops_readonly` login,
  `default_transaction_read_only = on`; max 3 connections, like Bookkr Ops). Every request runs inside
  `BEGIN READ ONLY` with `SET LOCAL statement_timeout = '8s'`.
- **One request per view.** Each view has one endpoint that returns all its numbers for the range and the previous
  range in one transaction, with each section isolated by a savepoint: a section that fails reads "Couldn't read this"
  and the rest of the page still loads (the Bookkr Ops `section()` pattern). Drill-downs are separate endpoints called
  on click.
- **Cache.** In-memory per endpoint and range: 20 s for range numbers and "now" numbers; 5 minutes for Funnel §3–6 and
  Retention. One Render instance, so in-process is enough. The browser keeps the last response per URL in memory, so
  going back to a tab is instant; nothing is prefetched.
- **No sync in daily use.** New pages never read the copy. Start-up auto-sync, `POST /api/sync`, the Refresh button and
  sync status in `/api/meta` stay only for the old pages and go with them in phase 7. `sync.py` stays for
  `scripts/run_day.py`.
- **Bounded queries.** Custom range ≤ 92 days; lists paged (50); heavy sections load on open; no text search over
  messages.
- **Indexes.** Production already indexes `User.createdAt`, `ChatSession.createdAt`, `Message.createdAt` and
  `chatSessionId`, `AnalyticsEvent (eventName, eventAt)` and `(userId, eventAt)`, `SourceVisit.createdAt`,
  `LlmCallLog.createdAt`, `FlightBooking.chatSessionId` and `paymentOrderId`. No plain `createdAt` index on
  `FlightSearchRequest`, `HotelSearchRequest`, `FlightBooking`, `HotelBookingState`; fine at today's size. Phase 0
  checks the real plans with `EXPLAIN` and lists any index the Bookkr team should add later; none are added by this work.
- **Targets.** Home, Bookings, Users, Support, Groups under 1 s per view (p95, warm); Funnel and Retention under 3 s.
  Each endpoint logs its query time.
- **Cost.** Production runs all day anyway; added load is a few small read-only queries per page view, absorbed by the
  cache. The Analyst Neon database is then only woken by AI issues pages and local Friction runs.
- **Safety.** Queries select no personal-data columns (email, phone, name, traveller details, PNR, document numbers,
  booking request/response bodies beyond the legs listed in §5.2, webhook payloads beyond ids/status/amount). Chat text,
  failure reasons and card JSON go through `masking.py` before they leave the API. One exception: `User.email` is read
  to show it masked (`a•••@gmail.com`, first character and domain only) [decided]; the masking happens in the API, so
  the full address never reaches the browser.

### Login [decided: Bookkr admin login]
Ported from Bookkr Ops (`ops-dashboard/src/auth.js`), replacing the shared password:
- The login page forwards email and password to Bookkr's `/v1/admin/auth/login`. Analyst stores no passwords; it holds
  the returned tokens server-side against a random `HttpOnly` cookie for 7 days.
- Every API call checks the session. The backend is re-asked (`/v1/admin/auth/me`, refreshing the token on 401) at most
  once a minute; a 401/403 there ends the session. A Bookkr backend outage does not log anyone out.
- 10 failed logins from one IP lock it out for 15 minutes. Log out calls `/v1/admin/auth/logout`.
- Sessions live in memory (one Render instance), so a redeploy signs everyone out, as on Bookkr Ops.
- New setting `BACKEND_URL`. The deployed app refuses to start without it; on a laptop with it unset, the app
  runs without a login, as it does today [call]. `BASIC_AUTH_*` is removed.

### CLAUDE.md changes (part of this work)
- Rule 1 becomes: `SOURCE_DATABASE_URL` is the live Bookkr database. The API reads it live through the read-only
  `ops_readonly` login (`live.py`: read-only transactions, statement timeout), and the local Friction Finder sync reads
  it in `sync.py`. Never run DDL or DML against it, with any tool.
- Rule 4 becomes: only masked data leaves the source. Emails, phones, names, traveller details, PNRs and booking
  request/response JSON are never copied. Live queries never select personal-data columns; `User.email` is only tested
  in `WHERE`/`FILTER` or, later, shown masked by the API. Chat text, reasons and card JSON pass through `masking.py`; a
  new synced column still goes through `masking.py` and `DATA_DICTIONARY.md`.
- The "Where to look" table gains `live.py` and the new page files.

---

## 9. Walk-throughs

1. **Daily business check (phone, 30 s).** Open the dashboard: Today. Read Flights 3 (+50%) · Hotels 1, New sign-ups
   12 (Email 4, Google 7, Apple 1), Tickets raised 2, open 3, awaiting reply 1 (2 h). Needs action is empty; services OK.
   Tap Yesterday to compare a full day.
2. **New registrations and sources.** Users › Sign-ups & sources, 7 days: 64 accounts (+12%), method split, chart per
   day; "Where they come from" shows Instagram 21, Google 18; campaigns show `diwali_reel` brought 9 sign-ups, 2 booked.
3. **One booking and its chat.** Home › Flights 3 → list of 3 → tap BLR → DEL 10:15. The drawer shows two legs, ₹8,420
   (₹500 wallet), UPI captured 10:14, ticketed 10:16, account user since 2 Dec (Google, Instagram). Tap **Open chat**: the
   masked conversation from "need a flight to Delhi friday" through the intent card, results and the payment card.
4. **Group travel.** Groups, 30 days: 14 formed, 31 members joined, 9 plans, 5 groups searched with results, 1 booked.
   Conversion shows the drop between plan and search. Tap the group that booked: 4 members, invites by WhatsApp, the
   booking, and its chat.
5. **An AI or technical issue.** Home says "Paid not booked: 1 (₹6,200)" → the booking shows FAILED at TripJack with
   payment captured → chat shows "Booking confirmed" then failure. Separately, Tech & AI › AI issues shows P1 "Origin
   replaced by BLR on round trips" (11 users, back after fix). Confirm it, then **Tech action items** downloads the brief
   for the code agent.

---

## 10. Roadmap

Each phase ships on its own and is verified before the next. Old pages stay reachable until their replacement is
checked, then go in phase 7.

| Phase | What | Depends on | Size |
|---|---|---|---|
| 0 | Read-only checks on production through `ops_readonly`: tables and columns this plan reads (`information_schema`), grants, `EXPLAIN` of the heaviest queries (Funnel, Retention, Groups), the `stay` JSON keys and `fareSnapshotJson` leg keys on real rows (keys only). Adjust this plan if anything is missing. | — | S |
| 1 | `live.py`, range maths (+ unit tests), shell (7-entry menu, range in URL, mobile layout), login (§8), **Home**; CLAUDE.md rule changes. The old pages move under "Old pages" in the menu and keep their Refresh button until phase 7 | 0 | M |
| 2 | **Bookings** (numbers, list, detail, Payments, Demand), **chat view** live, **Support** | 1 | L |
| 3 | **Users** (Sign-ups & sources, Activity & retention, Wallet & referrals) | 1 | M |
| 4 | **Funnel** live (stage and journey SQL ported from `transform.py`) | 1 | M |
| 5 | **Groups** | 1, 2 (booking and chat views) | M |
| 6 | **Tech & AI** (Services, Ratings & errors, AI issues with issue-level review, consolidation pass, two action-item buttons; Run button and schedule removed) | 1 | M |
| 7 | Parity and clean-up: compare Home, Bookings, Users, Support and Needs action with Bookkr Ops and TV Stats for the same ranges on 3 days; remove old pages, the server sync, start-up auto-sync and Refresh, and, with the founder's OK, the old endpoints; keep production's `ops` schema; update README, TRACKER, DATA_DICTIONARY; founder switches off the Ops and TV Stats services on Render | 2–6 | S |

**Risks.**
- Load on production: bounded by timeouts, caps, cache and on-open sections; watch query times in phase 1.
- A Bookkr migration renames a column: that section reads "Couldn't read this" instead of breaking the page; Phase 0's
  column list doubles as a checklist.
- Personal data: a column allow-list per query and masking on the way out; reviewed in each phase.
- Numbers change from what Analyst showed before (bookings now include TICKETED and hotels; active users and retention
  switch definition). Expected, and checked against Bookkr Ops in phase 7.
- Production schema is ahead of the local `main` used here (`SupportTicket`, `Referral` are not on local `main`):
  Phase 0 confirms them.

**Testing.** There is no test suite. Per CLAUDE.md, each phase runs `cd frontend && npm run build` and
`docker build -t bookr-analyst .`, and exercises the new endpoints against production read-only. Added: unit tests for
the range and previous-period maths (the part most likely to be off by a day), and a check that chat and failure text
from the live endpoints is masked. Phase 7's side-by-side comparison with Bookkr Ops is the acceptance test.

---

## 11. Left to the builder
- Component and file structure in `frontend/src` (reuse `Kpi`, `KpiC`, `Card`, `Table`, `DrillDrawer`, `TimeLines`,
  `Bars`), endpoint names, and how the live SQL is organised (one module per section is fine).
- Exact mobile breakpoints and the drawer vs full-screen switch.
- Porting each Bookkr Ops reader from JS to Python, keeping its SQL.
- Whether Funnel stage SQL is one query or a few, as long as it meets the targets.

## 12. Answered questions
- **Masked email:** shown on booking, sign-up and group views as `a•••@gmail.com` (§5.2, §5.5, §8).
- **Login:** the Bookkr admin login, ported from Bookkr Ops (§8).

## 13. Calls made (please check)
1. 7 menu entries; Funnel as one page with six sections; Retention and Behaviour kept inside Activity & retention.
2. Retention recomputed on the event-based "active" definition.
3. "Tickets" = support tickets; open now and awaiting reply both shown.
4. Custom range capped at 92 days; range kept in the URL.
5. Internal-account toggle removed; always excluded.
6. Home re-reads every 60 s while visible.
7. Funnel §3–6 and Behaviour load when opened.
8. Group date = when the second member first joined; group KPIs count activity in the range, the group funnel follows
   groups formed in the range.
9. Conversations list removed; chats open only from drill-downs.
10. Friction consolidation pass auto-merges confident duplicates with Undo; the rest are one-click suggestions.
11. No read replica; no production indexes added.
12. Names written inside chat text stay as today (masked by `masking.py`, which does not catch names in free text).
13. Excluded accounts = Bookkr Ops' email list plus Analyst's ids and domains; a group is excluded when its creator is.
14. 7 and 30 days are rolling 7×24 and 30×24 hours, as on Bookkr Ops.
15. "Confirmed" = the existing in-progress status. Action-item downloads cover every open issue, confirmed first. A
    per-chat "Good example" tick stays, only for the fine-tune file.
16. Old pages keep working on the copy, Refresh included, until phase 7 removes them.
17. The ported readers keep using the `ops` schema Bookkr Ops already created in production.
18. On a laptop without `BACKEND_URL`, Analyst runs without a login, as today; the deployed app requires it.

---

## 14. Amendments (2026-12-08, after the first UAT review)

Decided by the founder unless marked [call].

1. **Live everywhere except Friction Finder.** Every page except Tech & AI issues reads Bookkr's database live, like
   Home. The synced copy is used only by the local Friction Finder run.
2. **A page appears only once its live version ships** (no old copies on show). Today the menu holds Home and Friction
   Finder; each section below is added as it goes live.
3. **Layout:** the simplified layout of §4. The founder also uses **Conversations**: it comes back as a live, masked
   list of chats (filters: booked or not, journey, product) that opens the chat view (§5.14) [call: its own menu
   entry]. Ratings, server errors and service status live under Tech & AI (§5.12, §5.13).
4. **Order:** (1) Bookings: list, booking detail with its chat, Payments, Demand; (2) Tech & AI issues and the laptop
   job; then Users, Funnel, Support, Groups, Conversations, Ratings & errors, Services [call: order after step 2].
5. **Tech & AI issues: one menu entry, two tabs.** Technical = bucket `technical` (fix lane engineering). AI = buckets
   `intent` and `suggestion` (fix lanes prompt, RAG, fine-tune, product). Each tab ranks its open issues and has its own
   action-item download: Technical → the code-agent brief; AI → the RAG pack, prompt rules and fine-tune file.
   Friction Finder's other tabs fold in as §5.11 describes.
6. **Same range bar as Home** on Tech & AI issues: Today, Yesterday, 7 days, 30 days, This month, Custom. Issues and
   counts come from the analysed days inside the range, with "N of M days analysed; not yet: …" and "Last run: …".
   The Claude-written brief shows when the range matches a period the run wrote (day, last 7 days, week, month);
   otherwise numbers only [call].
7. **Statuses:** Open, Planned (the existing `in_progress`), Fixed, Not an issue, Won't fix. Anything but Open leaves
   the main list (a "Closed" filter shows them). New chats with the same issue attach and count silently. An issue
   seen again on a day after it was marked Fixed returns, flagged "Back after fix" (the existing regression rule).
8. **Laptop job:** a macOS launchd job. A config file sets the days of the week, the time and the most days one run
   may analyse (default 7). Each run: if days are missing, sync once, analyse missing days oldest first up to the
   limit, group issues, write briefs, refresh the RAG pack; one run at a time (lock); a log file. It uses the Claude
   CLI login. Results land in the shared database, so UAT shows them as soon as the run ends.
9. **Region move: not now.** Live pages are kept fast in code (parallel reads, fewer round trips) and stay at a few
   seconds per range change.
10. **Founder action:** set `OPS_EXCLUDED_EMAILS` on the Analyst Render service to the Ops board's list (3 accounts),
    so live numbers match the Ops board exactly.
