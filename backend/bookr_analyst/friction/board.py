"""The Fix board: statuses in bulk, soft Remove / Restore, the board read and the brief for an AI coding agent.

Statistics here cover the last 30 IST days, ending yesterday (a fixed window, whatever range the tabs show). An issue's
counts include only the items in its own group's buckets (technical, or intent + suggestion), to match its tab. A removed issue (removed_at set) is in no view; it stays
in the grouping catalogue (issues._catalog) so new chats with the same problem still attach to it. Nothing is deleted.
The brief carries observations only: never recommended_fix, lesson or any guidance, and all free text is masked.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta

from ..masking import mask_text
from . import investigation as INV
from . import issues as IS
from . import taxonomy as TX
from .store import conn, now_iso

WINDOW_DAYS = 30
MAX_BRIEF_IDS = 25
EXAMPLES = 5
OTHER_CHATS = 50
EXCERPT_LINES = 12
SEV_ORDER = {"high": 0, "medium": 1, "low": 2}

# when an issue was seen, any time ago: for "back after fix", the Removed list and "first seen". Run only for the
# issues that need it (on the board, removed, or in a brief), not the whole register.
SEEN = """
    SELECT i.issue_id AS id, count(DISTINCT i.session_id) AS chats, min(f.day) AS first_day, max(f.day) AS last_day
    FROM items i JOIN findings f ON f.id = i.finding_id
    WHERE i.issue_id IN ({ids}) AND i.verdict <> 'not_friction' GROUP BY 1"""

# the chats of removed issues, by day, to count what came in after the removal
SEEN_DAYS = """
    SELECT DISTINCT i.issue_id AS id, i.session_id, f.day AS seen_day
    FROM items i JOIN findings f ON f.id = i.finding_id
    WHERE i.issue_id IN ({ids}) AND i.verdict <> 'not_friction'"""


def group_of(bucket: str | None) -> str:
    return "technical" if bucket in IS.GROUP_BUCKETS["technical"] else "ai"


def window(today: date) -> tuple[str, str]:
    return (today - timedelta(days=WINDOW_DAYS)).isoformat(), (today - timedelta(days=1)).isoformat()


def _marks(ids: list[int]) -> str:
    return ",".join("?" * len(ids))


# --- writes --------------------------------------------------------------------------------------------------

def set_status(ids: list[int], status: str, by: str | None) -> int:
    if status not in IS.STATUSES:
        raise ValueError(f"status must be one of {', '.join(IS.STATUSES)}")
    if not ids:
        return 0
    now = now_iso()
    with conn() as c:
        cur = c.execute(f"UPDATE issues SET status = ?, status_at = ?, status_by = ?, updated_at = ? "
                        f"WHERE id IN ({_marks(ids)})", [status, now, by, now, *ids])
        return cur.rowcount


def remove(ids: list[int], by: str | None) -> int:
    if not ids:
        return 0
    now = now_iso()
    with conn() as c:
        cur = c.execute(f"UPDATE issues SET removed_at = ?, removed_by = ?, updated_at = ? "
                        f"WHERE id IN ({_marks(ids)}) AND removed_at IS NULL", [now, by, now, *ids])
        return cur.rowcount


def restore(ids: list[int]) -> int:
    if not ids:
        return 0
    with conn() as c:
        cur = c.execute(f"UPDATE issues SET removed_at = NULL, removed_by = NULL, updated_at = ? "
                        f"WHERE id IN ({_marks(ids)}) AND removed_at IS NOT NULL", [now_iso(), *ids])
        return cur.rowcount


# --- reads ---------------------------------------------------------------------------------------------------

def _load(today: date, with_stats: bool = True, also: tuple = ()) -> tuple[dict, dict, dict]:
    """Live issues, their last-30-days stats (each over its own group's buckets) and when they were seen, any time
    ago (only for issues on the board, removed ones, and the ids in `also`)."""
    s, e = window(today)
    with conn() as c:
        issues = {r["id"]: dict(r) for r in c.execute("SELECT * FROM issues WHERE merged_into IS NULL")}
        stats: dict[int, dict] = {}
        if with_stats:
            for g in IS.GROUP_BUCKETS:
                for r in c.execute(IS.ISSUE_STATS.format(jf=IS.group_filter(g)), (s, e)):
                    if r["id"] in issues and group_of(issues[r["id"]]["bucket"]) == g:
                        stats[r["id"]] = dict(r)
        need = sorted({i for i, m in issues.items() if m["status"] in IS.BOARD or m.get("removed_at")} | set(also))
        seen = {r["id"]: dict(r) for r in c.execute(SEEN.format(ids=_marks(need)), need)} if need else {}
    return issues, stats, seen


def _regression(m: dict, seen: dict | None) -> bool:
    """A fixed issue seen again on a day after the one it was marked fixed."""
    return bool(m["status"] == "fixed" and m.get("status_at") and seen and seen.get("last_day")
                and seen["last_day"] > IS.ist_day(m["status_at"]))


def _ranks(issues: dict, stats: dict, seen: dict) -> dict[int, tuple[int, str]]:
    """Rank and priority inside each group, over every live issue that is still to be worked on (open, to do,
    in progress, or fixed and back), by users x average severity. P1 = 1-3, P2 = 4-10, P3 = the rest."""
    out: dict[int, tuple[int, str]] = {}
    for g in IS.GROUP_BUCKETS:
        pool = [m for m in issues.values()
                if not m.get("removed_at") and group_of(m["bucket"]) == g and stats.get(m["id"], {}).get("chats")
                and (m["status"] in ("open", "todo", "in_progress") or _regression(m, seen.get(m["id"])))]
        pool.sort(key=lambda m: (-(stats[m["id"]]["users"] * (stats[m["id"]]["sev"] or 0)), -stats[m["id"]]["chats"], m["id"]))
        for rank, m in enumerate(pool, 1):
            out[m["id"]] = (rank, "P1" if rank <= 3 else "P2" if rank <= 10 else "P3")
    return out


def board(group: str | None, today: date) -> dict:
    if group and group not in IS.GROUP_BUCKETS:
        raise ValueError("group must be technical or ai")
    issues, stats, seen = _load(today)
    ranks = _ranks(issues, stats, seen)
    columns: dict[str, list[dict]] = {k: [] for k in IS.BOARD}
    removed = 0
    for m in issues.values():
        if group and group_of(m["bucket"]) != group:
            continue
        if m.get("removed_at"):
            removed += 1
            continue
        if m["status"] not in IS.BOARD:
            continue
        x = stats.get(m["id"]) or {}
        regression = _regression(m, seen.get(m["id"]))
        rank, priority = ranks.get(m["id"], (None, None))
        columns["todo" if regression else m["status"]].append({
            "id": m["id"], "title": m["title"], "group": group_of(m["bucket"]), "bucket": m["bucket"],
            "theme": m.get("theme") or "Other", "status": m["status"], "status_at": m.get("status_at"),
            "priority": priority, "rank": rank, "chats": int(x.get("chats") or 0), "users": int(x.get("users") or 0),
            "last_seen": (seen.get(m["id"]) or {}).get("last_day"), "regression": regression})
    for cards in columns.values():
        cards.sort(key=lambda k: (k["rank"] is None, k["rank"] or 0, k["status_at"] or "", k["id"]))
    return {"columns": columns, "removed": removed}


def removed(group: str | None, today: date) -> dict:
    """Removed issues (of one group, as the board's `removed` count), with the chats seen since the removal."""
    if group and group not in IS.GROUP_BUCKETS:
        raise ValueError("group must be technical or ai")
    issues, _, seen = _load(today, with_stats=False)
    gone = {i: m for i, m in issues.items() if m.get("removed_at") and (not group or group_of(m["bucket"]) == group)}
    days: dict[int, set] = {}
    if gone:
        with conn() as c:
            for r in c.execute(SEEN_DAYS.format(ids=_marks(list(gone))), list(gone)):
                if r["seen_day"] > IS.ist_day(gone[r["id"]]["removed_at"]):
                    days.setdefault(r["id"], set()).add(r["session_id"])
    rows = [{"id": m["id"], "title": m["title"], "group": group_of(m["bucket"]), "status": m["status"],
             "removed_at": m["removed_at"], "chats": int((seen.get(m["id"]) or {}).get("chats") or 0),
             "seen_since_removed": len(days.get(m["id"], ()))} for m in gone.values()]
    return {"issues": sorted(rows, key=lambda r: (r["removed_at"] or "", r["id"]), reverse=True)}


# --- the brief for an AI coding agent --------------------------------------------------------------------------

HEADER = ("{these} from real Bookkr user chats (personal data masked). An automated reviewer found {them}; "
          "it saw the chats and the system's logs, but not the code, so its reading may be wrong. For each issue, find "
          "the root cause in the code and report what is wrong, with file and line references, and whether the "
          "reviewer's reading holds. Don't propose fixes.")


def _m(s) -> str:
    return (mask_text(str(s)) if s else "") or ""


def _turns(raw) -> list[int]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw else []
        except ValueError:
            return []
    return [t for t in (raw or []) if isinstance(t, int)]


def _examples(its: list[dict]) -> tuple[list[dict], list[dict], int]:
    """One item per chat (its worst, then newest), chats ordered worst first then newest."""
    best: dict[str, dict] = {}
    for it in its:
        cur = best.get(it["session_id"])
        if cur is None or (SEV_ORDER.get(it["severity"], 3), -it["id"]) < (SEV_ORDER.get(cur["severity"], 3), -cur["id"]):
            best[it["session_id"]] = it
    chats = sorted(best.values(), key=lambda it: (SEV_ORDER.get(it["severity"], 3), -(date.fromisoformat(it["day"]).toordinal()
                                                                                       if it.get("day") else 0), -it["id"]))
    rest = sorted(chats[EXAMPLES:], key=lambda it: (it["day"] or "", it["id"]), reverse=True)
    return chats[:EXAMPLES], rest[:OTHER_CHATS], max(0, len(rest) - OTHER_CHATS)


def agent_brief(ids: list[int], today: date) -> tuple[str, int]:
    """The Markdown brief for these issues, and how many of them exist (removed and unknown ids are left out)."""
    ids = list(dict.fromkeys(ids))[:MAX_BRIEF_IDS]
    issues, stats, seen = _load(today, also=tuple(ids))
    ranks = _ranks(issues, stats, seen)
    found = [issues[i] for i in ids if i in issues and not issues[i].get("removed_at")]
    if not found:
        return "", 0
    fids = [m["id"] for m in found]
    with conn() as c:
        rows = [dict(r) for r in c.execute(f"""
            SELECT i.id, i.finding_id, i.issue_id, i.session_id, i.type, i.severity, i.turns, i.user_quote,
                   i.what_went_wrong, i.expected_interpretation, i.bucket, i.verdict,
                   f.day, f.flow, f.outcome
            FROM items i JOIN findings f ON f.id = i.finding_id
            WHERE i.issue_id IN ({_marks(fids)}) AND i.verdict <> 'not_friction'""", fids)]
        rows = [r for r in rows if r["verdict"] != "not_friction"]
        by_issue: dict[int, list[dict]] = {}
        for r in rows:
            by_issue.setdefault(r["issue_id"], []).append(r)
        picked = {iid: _examples(by_issue.get(iid, [])) for iid in fids}
        need = sorted({it["finding_id"] for ex, *_ in picked.values() for it in ex})
        transcripts = {r["id"]: r["transcript"] for r in c.execute(
            f"SELECT id, transcript FROM findings WHERE id IN ({_marks(need)})", need)} if need else {}
    arch = INV.architecture_sections()
    these = "This issue comes" if len(found) == 1 else f"These {len(found)} issues come"
    md = [f"# Bookkr issues to investigate ({len(found)})", "", HEADER.format(these=these, them="it" if len(found) == 1 else "them"), "",
          f"Statistics cover the last {WINDOW_DAYS} days, ending {window(today)[1]}.", ""]
    for m in found:
        x = stats.get(m["id"]) or {}
        rank, priority = ranks.get(m["id"], (None, None))
        md += [f"## {_m(m['title'])}", "",
               f"{'Technical' if group_of(m['bucket']) == 'technical' else 'AI'} · {priority or 'unranked'} · "
               f"{int(x.get('chats') or 0)} chats · {int(x.get('users') or 0)} users · "
               f"first seen {(seen.get(m['id']) or {}).get('first_day') or '-'} · last seen {(seen.get(m['id']) or {}).get('last_day') or '-'}", ""]
        if m.get("description"):
            md += ["**What goes wrong:** " + _m(m["description"]), ""]
        owner = m.get("owner") or "unknown"
        paths = INV.code_paths(arch.get(owner, ""))
        md.append(f"**Where the reviewer thinks it starts** (a guess): {TX.OWNER_LABEL.get(owner, owner)}")
        if paths:
            md.append("Code: " + ", ".join(f"`{p}`" for p in paths))
        md.append("")
        examples, others, more = picked[m["id"]]
        md += ["**Example chats**", ""]
        for it in examples:
            md += [f"### Chat `{it['session_id']}`",
                   f"{it['day']} · flow {_m(it['flow']) or '-'} · ended: {_m(it['outcome']) or '-'} · severity {it['severity']}",
                   "", "What went wrong: " + _m(it["what_went_wrong"])]
            if it["user_quote"]:
                md.append('The user said: "' + _m(it["user_quote"])[:300] + '"')
            if (it["bucket"] == "intent" or it["type"] == "wrong_flow") and it["expected_interpretation"]:
                md.append("What the user meant (reviewer's reading): " + _m(it["expected_interpretation"])[:300])
            lines = [_m(line) for line in INV._evidence(transcripts.get(it["finding_id"]), _turns(it["turns"]),
                                                       EXCERPT_LINES, with_reply=True)]
            if lines:
                # a fence longer than any run of ~ inside the lines, so a chat can't close it early
                fence = "~" * max(3, 1 + max((len(r) for line in lines for r in re.findall(r"~+", line)), default=0))
                md += ["", fence, *lines, fence]
            md.append("")
        if others:
            md += ["**Other chats**", "", *[f"- `{it['session_id']}` ({it['day']})" for it in others],
                   *([f"- +{more} more"] if more else []), ""]
    return "\n".join(md).rstrip() + "\n", len(found)
