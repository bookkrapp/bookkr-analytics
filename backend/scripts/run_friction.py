"""Laptop job: analyse the chats since the last run, newest days only.

    python scripts/run_friction.py --dry-run        # print the days this run would analyse, run nothing
    python scripts/run_friction.py [--max-days N]

Each run takes every IST day after the newest one analysed, and always the last `recent_days` (3), up to yesterday:
at most `max_days` (7) of them. Older gaps are left alone, since those issues may be fixed by now. A chat belongs to
the day of its last user message and is judged once (friction.analysed_chats); later runs skip it.

Started by launchd (see install_friction_job.py). Runs the judge through the Claude Code CLI login, never an
API key, then groups issues, writes briefs and refreshes the RAG pack. Results go to the shared analyst
database, so they show on UAT when the run ends.

A day counts as analysed when `friction.runs` has a row with mode 'llm' and status 'done' for that IST day.
Exit codes: 0 ok (or nothing to do / already running), 1 a day failed, 2 Claude CLI or database unavailable.
Output goes to stdout; launchd writes it to data/logs/friction-job.log.
"""
import argparse
import fcntl
import json
import os
import sys
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

LOCK = ROOT / "data" / "friction-job.lock"
SCHEDULE = ROOT / "config" / "friction_schedule.json"


def days_to_run(analysed: set[date], today: date, recent: int, cap: int, since: date | None = None) -> list[date]:
    """The days this run analyses, oldest first: every day after the newest analysed one and always the last `recent`
    days, at most the last `cap`, yesterday the newest, nothing before `since` (SYNC_SINCE), analysed days left out."""
    if since is None:
        from bookr_analyst.config import settings
        since = date.fromisoformat(settings.sync_since[:10]) if settings.sync_since else None
    newest = max((d for d in analysed if d < today), default=None)
    oldest = today - timedelta(days=cap)
    first = oldest if newest is None else min(newest + timedelta(days=1), today - timedelta(days=recent))
    first = max(first, oldest, since or oldest)
    days = (first + timedelta(days=n) for n in range((today - first).days))
    return [d for d in days if d not in analysed]


@contextmanager
def take_lock(path: Path):
    """Yields True if this process got the lock, False if another run holds it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "w")
    try:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)
    finally:
        f.close()


def log(msg: str) -> None:
    print(f"{datetime.now().isoformat(timespec='seconds')} {msg}", flush=True)


def analysed_days(read_only: bool = False) -> set[date]:
    """IST days with a finished LLM run. read_only: a plain SELECT in a read-only transaction that never
    creates or backfills anything (store.conn() does both); a missing schema or table means none analysed."""
    sql = "SELECT DISTINCT day FROM runs WHERE mode = 'llm' AND status = 'done'"
    if read_only:
        from bookr_analyst import db
        try:
            with db.session(db.FRICTION_SCHEMA, "runs") as pg:
                pg.execute("SET TRANSACTION READ ONLY")
                rows = [r[0] for r in pg.execute(sql).fetchall()]
        except FileNotFoundError:
            rows = []
    else:
        from bookr_analyst.friction import store
        with store.conn() as c:
            rows = [r["day"] for r in c.execute(sql).fetchall()]
    return {date.fromisoformat(d) for d in rows}


def cli_available() -> bool:
    from bookr_analyst.friction import judge as J
    return J.provider() == "subscription"


def main(argv=None) -> int:
    # The job always uses the CLI login and never starts the app's own scheduler. Set before the app modules load.
    os.environ["FRICTION_LLM_PROVIDER"] = "subscription"
    os.environ["FRICTION_DAILY_AT"] = ""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="Print the missing days and exit; no sync, no judging")
    ap.add_argument("--max-days", type=int, default=None, help="Cap on days per run (default: from the schedule file)")
    a = ap.parse_args(argv)

    cfg = json.loads(SCHEDULE.read_text()) if SCHEDULE.exists() else {}
    max_days = a.max_days or int(cfg.get("max_days", 7))
    recent = int(cfg.get("recent_days", 3))

    from bookr_analyst.config import settings

    today = (datetime.now(timezone.utc) + timedelta(minutes=settings.tz_offset_minutes)).date()
    try:
        batch = days_to_run(analysed_days(read_only=a.dry_run), today, recent, max_days)
    except Exception as e:  # noqa: BLE001
        log(f"error: could not read the analyst database: {type(e).__name__}: {e}")
        return 2

    log(f"days to analyse: {', '.join(map(str, batch)) or 'none'} (chats judged before are skipped)")
    if a.dry_run or not batch:
        return 0
    if not cli_available():
        log("error: the Claude CLI is not available (run `claude` once to log in, or set CLAUDE_CLI_PATH).")
        return 2

    with take_lock(LOCK) as got:
        if not got:
            log("already running; exiting.")
            return 0
        from bookr_analyst.friction import issues as IS
        from bookr_analyst.friction.runner import run_day
        from bookr_analyst.sync import run_sync

        try:
            log("syncing from the source database")
            r = run_sync()
            log(f"synced in {r['duration_s']}s")
        except Exception as e:  # noqa: BLE001
            log(f"error: sync failed: {type(e).__name__}: {e}")
            return 2
        failed = 0
        for day in batch:
            t0 = time.time()
            try:
                run = run_day(day, use_llm=True, triggered_by="laptop-job")
                log(f"{day}: scanned {run.get('scanned')}, flagged {run.get('flagged')}, items {run.get('items')} "
                    f"in {time.time() - t0:.0f}s")
                # after_daily_run writes the weekly brief on a Sunday and the monthly one on a month's last day,
                # so it runs for every processed day, not just the last
                log(f"{day}: grouping issues, writing briefs, the RAG pack and plain-English summaries")
                after = IS.after_daily_run(day) or {}
                log(f"{day}: {after.get('gists', 0)} summaries written"
                    + (f" (summaries failed: {after['gists_error']})" if after.get("gists_error") else ""))
            except Exception as e:  # noqa: BLE001
                failed += 1
                log(f"{day}: FAILED {type(e).__name__}: {e}")
        log("done" if not failed else f"finished with {failed} failure(s)")
        return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
