# Tech & AI issues: decluttered tabs, a Fix board, and one brief for an AI coding agent

Date: 2026-12-08. Founder decisions came from the conversation; lines marked *(call)* were decided by the builder,
because the founder said "go ahead and work end to end".

## Why

The founder opens **Tech & AI issues** to see clear product problems, reads the top 5, opens each to look at
the chats, and picks the ones worth fixing for the team's task list. Today the tabs are cluttered:
- A Claude-written analyst brief covers both tabs, so AI items show on Technical and the priority badges disagree.
- "Tech action items" produces two documents, an investigation brief and a friction log. The founder found the
  split confusing.
- Nothing tracks what the team has picked up.

## Goals

1. **Technical** shows only technical issues and **AI** only AI issues. Each tab ranks its issues on its own
   (P1 = top 3, P2 = next 7, P3 = the rest, by users × average severity). This ranking already exists per tab.
2. Each tab starts with its **top 5**, and the rest sits one click away. Each issue opens its own page, where the
   founder goes into its chats.
3. Issues can be **ticked**: one, or several together.
4. A **Fix board** on its own menu page has the columns To do → In progress → Fixed. One card is one issue.
   Moving an issue to the board takes it off the tab's open list. The board has no assignees.
5. **One downloadable document** per selection, for one or many issues. It gives an AI coding agent working in the
   Bookkr repo enough to find the root cause, and asks for the root cause only, with no fix. It carries no
   prescriptive guidance.
6. **Remove** hides an issue from the tabs and the board. It stays in the database and can be restored from a
   Removed view.
7. Wrong flows and wrong error messages count as **Technical**.

## Non-goals and anti-goals

- No assignees and no comments on cards. A card is exactly one issue; there are no multi-issue tasks.
- No manual ordering inside a column. Cards are ordered by priority, then by when they were moved. *(call)*
- The document must not tell the agent what to change. It carries no suggested fixes, "lessons" or step lists.
- No backend capability is removed. The old investigation export (`POST /api/friction/investigation`) and the
  analyst-brief generation stay; they are only no longer shown on these tabs.
- Nothing is permanently deleted.

## Classification change (Technical vs AI)

- In `taxonomy.TYPES`, `wrong_flow` moves from the intent bucket to `technical`.
- A new technical type is added: `wrong_error_message`, "The user saw an error or status message that was wrong,
  misleading, or didn't match what actually happened." The judge prompt is built from the taxonomy, so future runs
  sort both ways correctly.
- **Re-sorting what's stored.** This is an idempotent step in `store._backfill`, so it runs on every machine's
  first connection.
  - Every item whose type has a fixed bucket different from its stored bucket gets that bucket, and its `fix_lane`
    is recomputed.
  - Every issue that has such items takes the majority bucket of its items, and its `fix_lane` is recomputed.
  - Today this moves 70 `wrong_flow` items. The founder approved re-sorting existing data (option A).
- Past error-message findings filed as `poor_answer` can't be told apart without re-judging, so they stay where
  they are. *(call)*

## Statuses and Remove

| Status | Where it shows | Label |
|---|---|---|
| `open` | the Technical / AI tab | Open |
| `todo` (new) | board column 1 | To do |
| `in_progress` | board column 2 | In progress (was labelled "Planned"; no stored rows use it today) |
| `fixed` | board column 3 | Fixed |
| `wont_fix`, `not_issue` | off the board; set on the issue page | Won't fix, Not an issue |

- **Remove** adds the columns `issues.removed_at TEXT` and `issues.removed_by TEXT`, through
  `ADD COLUMN IF NOT EXISTS` in the schema DDL.
  - It doesn't change the status, so Restore returns the issue to wherever it was.
  - Removed issues are left out of the tab lists, the board and the documents.
  - They stay in the grouping catalogue, so new chats with the same problem attach to them rather than creating a
    fresh issue.
  - "Not an issue" keeps feeding the judge's known false positives.
  - The RAG pack is not affected by Remove. *(call)*
- **Back after fix.** A `fixed` issue seen in chats after its `status_at` day shows in **To do** with a
  "Back after fix" tag. This is computed when the board is read; nothing is written.

## API

The existing `/api/friction` router gets the following. All of them sit behind the existing login.

- **`GET /api/friction/report`:** unchanged shape. Additions:
  - Removed issues are skipped everywhere.
  - New `counts: {on_board, removed, closed}` for the tab's group.
- **`POST /api/friction/issues/status`:** body `{ids: [int], status}`. Sets the status in bulk, together with
  `status_at` and `status_by`. "Add to board" sends `status: "todo"`. Allowed statuses are `STATUSES`.
- **`POST /api/friction/issues/remove`:** body `{ids}`. Sets `removed_at` and `removed_by`.
- **`POST /api/friction/issues/restore`:** body `{ids}`. Clears both.
- **`GET /api/friction/board?group=technical|ai`:** the group is optional.
  - Returns `{columns: {todo: [Card], in_progress: [Card], fixed: [Card]}, removed: int}`.
  - `Card` has these fields: `id`, `title`, `group` ("technical" | "ai"), `bucket`, `theme`, `status`,
    `status_at`, `priority` (P1/P2/P3 within its group over the last 30 days, or null if unseen), `rank`,
    `chats`, `users` (last 30 days), `last_seen`, `regression` (bool).
- **`GET /api/friction/removed`:** returns `{issues: [{id, title, group, status, removed_at, chats}]}`.
- **`GET /api/friction/agent-brief?ids=1,2,3`:** a Markdown file download, `bookkr-issues-YYYYMMDD-HHMM.md`, at most
  25 ids. Returns 404 if none of the ids exist, and 400 for a bad list.
- **`PATCH /api/friction/issues/{id}`:** keeps working and accepts the new statuses.

## The agent document

The Markdown has three parts.

**1. Header.** Three sentences: "These N issues come from real Bookkr user chats (personal data masked). An
automated reviewer found them; it saw the chats and the system's logs, but not the code, so its reading may be
wrong. For each issue, find the root cause in the code and report what is wrong, with file and line references,
and whether the reviewer's reading holds. Don't propose fixes." This is the only instruction in the document.

**2. Per issue.** Statistics cover the last 30 days.
- `## <title>`, with Technical or AI, priority, chats, users, and first and last seen.
- **What goes wrong:** the issue description, as an observation.
- **Where the reviewer thinks it starts:** the owner label and the code paths from `config/bookkr_architecture.md`
  (the existing `investigation.code_paths`). It is labelled as the reviewer's guess.
- **Example chats:** up to 5 distinct chats, highest severity first, then newest. For each:
  - chat id, IST day, flow, and how the chat ended
  - what went wrong (the judge's observation)
  - the user's words
  - for intent-type items, what the user meant
  - a masked transcript excerpt around the flagged turns, of about 12 lines, including the system lines inside
    that window: searches, LLM call failures with latency, app events
- **Other chats:** the remaining distinct chat ids with their days, at most 50.

**3. Excluded.** The document never includes `recommended_fix`, `lesson`, guidance or a separate occurrence log.
Items with the verdict `not_friction` are skipped.

All free text passes through `masking.mask_text`.

## UI

**Tech & AI issues: Technical and AI tabs.** Both tabs use the same layout. Ratings & errors and Services are
unchanged.
- The coverage line stays, as one line.
- **Top 5:** compact rows with checkbox · priority · title (opens the issue page) · theme and team (small) ·
  users · chats · trend · severity · "Add to board".
- **More open issues (N):** a collapsed section with the same rows, in rank order.
- **A selection bar** appears while anything is ticked: "N selected · Add to board · Download brief · Remove ·
  Clear".
- **Footer line:** "On the board N · Removed N · Closed N", each linked, plus the Friction tools links (Patterns,
  Review queue, Rules).
- **AI tab only:** a collapsed "Training data for prompts" section with the RAG pack and dataset files.
- **Removed from these tabs:**
  - the analyst brief block (headline, Fix first, Quick wins, Keep an eye on)
  - the "Tech action items" button
  - the theme section headers
  - the 💡 suggested fix
  - the bucket and lane pills
- On a phone, rows become cards.

**Fix board.** It is a new menu item, "Fix board", after Tech & AI issues, at `/board`. It has no range bar.
- Filter chips: All / Technical / AI.
- Three columns: To do, In progress, Fixed.
- Desktop: native HTML5 drag and drop. Every card also has a "Move to" menu, so it works on a phone.
- Each card shows:
  - a checkbox and the priority badge
  - the title, which opens the issue page
  - a Technical or AI tag
  - chats and users over 30 days
  - "Back after fix" when it applies
  - "moved <date>"
- **Selection bar:** Download brief (N) · Move to… · Remove.
- **Fixed column:** a "Clear Fixed" button with an inline confirm (no browser dialog). It removes every card in
  that column.
- **Removed (N):** opens `/board/removed`, a list with Restore for one or for the ticked issues.
- On a phone, the columns stack.

**Issue page (`/friction/issue/:id`).** It gains these actions, and everything else stays:
- Add to board, or show its board column with a Move to menu.
- Download brief.
- Remove, or Restore.

The status options use the new labels.

## Constraints

- Hard rules (CLAUDE.md):
  - Live reads stay read-only.
  - Friction writes go only to the `friction` schema of the analyst database.
  - Nothing personal is shown or exported unmasked.
  - Secrets stay server-side.
- The laptop job runs the code in the main checkout at 06:00 IST. The main checkout must be on a working commit
  overnight.
- Tests use fake connections (as in `tests/test_friction_range.py`) and never the shared database.
- Manual checks against the shared database undo whatever they change.
