"""Plain-English summaries ("gists") of issues, for the founder: what the user tried, what went wrong for them, what it
cost them. Written by Claude after each daily run, for issues seen in the last 30 days that have none yet (an edit to
an issue's title or description clears its gist, so it is rewritten). Shown in the Technical / AI tabs' top-5 accordion.
Everything sent and stored goes through masking.mask_text."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ..config import settings
from ..masking import mask_text
from . import judge as J
from .store import conn

WINDOW_DAYS = 30
BATCH = 15
MAX_LEN = 600

NEEDS_GIST = """
    SELECT s.id, s.title, s.theme, s.description FROM issues s
    WHERE s.gist IS NULL AND s.removed_at IS NULL AND s.merged_into IS NULL AND s.status NOT IN ('wont_fix', 'not_issue')
      AND EXISTS (SELECT 1 FROM items i JOIN findings f ON f.id = i.finding_id
                  WHERE i.issue_id = s.id AND i.verdict <> 'not_friction' AND f.day >= ?)
    ORDER BY s.id LIMIT ?"""

EXAMPLES = """
    SELECT i.issue_id, i.what_went_wrong, i.user_quote FROM items i JOIN findings f ON f.id = i.finding_id
    WHERE i.issue_id IN ({ids}) AND i.verdict <> 'not_friction'
    ORDER BY i.issue_id, CASE i.severity WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, f.day DESC"""

PROMPT = """You write short plain-English summaries of problems in Bookkr, a chat assistant that books flights and hotels.
The reader is the founder, who doesn't read code. For each issue write 2-3 short sentences (at most 60 words): what the
user was trying to do, what went wrong for them, and what it cost them (waiting, retyping, giving up). Use everyday words.
Don't use code, event or field names, internal component names, or abbreviations such as LLM, API or IATA; name airports
by their city. Don't guess causes or suggest fixes.

{issues}

Reply with ONLY a JSON object: {{"gists": [{{"id": 12, "gist": "..."}}]}}"""


def _block(s: dict, examples: list[dict]) -> str:
    lines = [f"Issue #{s['id']}: {mask_text(s['title'], 200)} ({s['theme'] or 'Other'})",
             f"What goes wrong: {mask_text(s['description'], 600)}"]
    for e in examples[:3]:
        said = f' (the user said: "{mask_text(e["user_quote"], 200)}")' if e.get("user_quote") else ""
        lines.append(f"- Example: {mask_text(e['what_went_wrong'], 300)}{said}")
    return "\n".join(lines)


def write_gists(max_issues: int = 400, today_ist: str | None = None) -> int:
    """Write the missing gists, BATCH issues per Claude call. Returns how many were written."""
    today = today_ist or (datetime.now(timezone.utc) + timedelta(minutes=int(settings.tz_offset_minutes))).date().isoformat()
    since = (datetime.fromisoformat(today) - timedelta(days=WINDOW_DAYS)).date().isoformat()
    with conn() as c:
        todo = [dict(r) for r in c.execute(NEEDS_GIST, (since, max_issues)).fetchall()]
    written, failed = 0, []
    for k in range(0, len(todo), BATCH):
        batch = todo[k:k + BATCH]
        ids = [s["id"] for s in batch]
        with conn() as c:
            rows = [dict(r) for r in c.execute(EXAMPLES.format(ids=",".join("?" * len(ids))), ids).fetchall()]
        ex: dict[int, list[dict]] = {}
        for r in rows:
            ex.setdefault(r["issue_id"], []).append(r)
        try:                                             # one bad answer skips its batch, not the rest
            out = J.ask_json(PROMPT.format(issues="\n\n".join(_block(s, ex.get(s["id"], [])) for s in batch)))
        except Exception as e:  # noqa: BLE001
            failed.append(f"{type(e).__name__}: {e}")
            continue
        got = {}
        for g in out.get("gists") or []:
            try:
                iid = int(g.get("id"))
            except (AttributeError, TypeError, ValueError):
                continue
            text = (g.get("gist") or "").strip() if isinstance(g.get("gist"), str) else ""
            if iid in ids and len(text) >= 20:
                got[iid] = mask_text(text, MAX_LEN)
        if got:
            with conn() as c:
                for iid, text in got.items():
                    c.execute("UPDATE issues SET gist = ? WHERE id = ? AND gist IS NULL", (text, iid))
            written += len(got)
    if failed and not written:
        raise RuntimeError(f"every summary batch failed: {failed[0]}")
    return written
