"""Laptop catch-up job: analyse every day the LLM judge has not yet covered.

    python scripts/run_friction.py --dry-run        # print the missing days, run nothing
    python scripts/run_friction.py [--max-days N]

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


def missing_days(analysed: set[date], today: date, lookback: int, since: date | None = None) -> list[date]:
    """Days not yet analysed, oldest first. Yesterday is the newest; nothing before `since` (SYNC_SINCE)."""
    if since is None:
        from bookr_analyst.config import settings
        since = date.fromisoformat(settings.sync_since[:10]) if settings.sync_since else None
    first = today - timedelta(days=lookback)
    if since and since > first:
        first = since
    out, d = [], first
    while d < today:
        if d not in analysed:
            out.append(d)
        d += timedelta(days=1)
    return out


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


def analysed_days() -> set[date]:
    from bookr_analyst.friction import store
    with store.conn() as c:
        rows = c.execute("SELECT DISTINCT day FROM runs WHERE mode = 'llm' AND status = 'done'").fetchall()
    return {date.fromisoformat(r["day"]) for r in rows}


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
    lookback = int(cfg.get("lookback_days", 30))

    from bookr_analyst.config import settings
    from bookr_analyst.friction import judge as J

    if J.provider() != "subscription":
        log("error: the Claude CLI is not available (run `claude` once to log in, or set CLAUDE_CLI_PATH).")
        return 2
    today = (datetime.now(timezone.utc) + timedelta(minutes=settings.tz_offset_minutes)).date()
    try:
        days = missing_days(analysed_days(), today, lookback)
    except Exception as e:  # noqa: BLE001
        log(f"error: could not read the analyst database: {type(e).__name__}: {e}")
        return 2

    batch = days[:max_days]
    log(f"{len(days)} day(s) not yet analysed: {', '.join(map(str, days)) or 'none'}"
        + (f" (this run: {len(batch)})" if len(days) > len(batch) else ""))
    if a.dry_run or not batch:
        return 0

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
        failed, last_ok = 0, None
        for day in batch:
            t0 = time.time()
            try:
                run = run_day(day, use_llm=True, triggered_by="laptop-job")
                log(f"{day}: scanned {run.get('scanned')}, flagged {run.get('flagged')}, items {run.get('items')} "
                    f"in {time.time() - t0:.0f}s")
                last_ok = day
            except Exception as e:  # noqa: BLE001
                failed += 1
                log(f"{day}: FAILED {type(e).__name__}: {e}")
        if last_ok:
            try:
                log("grouping issues, writing briefs and the RAG pack")
                IS.after_daily_run(last_ok)
            except Exception as e:  # noqa: BLE001
                failed += 1
                log(f"error: issue grouping failed: {type(e).__name__}: {e}")
        log("done" if not failed else f"finished with {failed} failure(s)")
        return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
