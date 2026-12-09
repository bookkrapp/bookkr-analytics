"""Laptop job: analyse the chats since the last run, newest days only.

    python scripts/run_friction.py --dry-run        # print the days this run would analyse, run nothing
    python scripts/run_friction.py [--max-days N]

Each run takes every IST day after the newest one analysed, and always the last `recent_days` (3), up to yesterday:
at most `max_days` (7) of them. Older gaps are left alone, since those issues may be fixed by now. A chat belongs to
the day of its last user message and is judged once (friction.analysed_chats); later runs skip it.

Started by launchd (see install_friction_job.py) from the job's own clone, ~/.bookkr-analyst/bookkr-analytics:
macOS does not let background jobs read ~/Desktop, where the working checkout lives. With --self-update (the
launchd job passes it) the clone is first brought to origin/main, so a run always uses the merged code. Runs the
judge through the Claude Code CLI login, never an API key, then groups issues, writes briefs and refreshes the
RAG pack. Results go to the shared analyst database, so they show on UAT when the run ends.

A day counts as analysed when `friction.runs` has a row with mode 'llm' and status 'done' for that IST day.

Resuming: the Mac may sleep or lose the network part-way through. A step that fails (sync, a day, a day's follow-up)
waits until Claude and both databases answer again (up to 24 hours) and runs again; a day whose Claude calls failed is
run again for those chats only. Claude's answers are kept in ~/.bookkr-analyst/cli-cache, so nothing is asked twice,
and ~/.bookkr-analyst/job-state.json holds the days and follow-up steps a run still owes: if the process dies, the
next run does those first.
Exit codes: 0 ok (or nothing to do / already running), 1 a day failed, 2 Claude CLI or database unavailable.
Output goes to stdout; launchd writes it to ~/Library/Logs/bookkr-analyst/friction-job.log (data/logs/friction-job.log
in the checkout links to it).
"""
import argparse
import fcntl
import json
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# one lock for the launchd job's clone and a run started by hand from the checkout
LOCK = Path.home() / ".bookkr-analyst" / "friction-job.lock"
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


def self_update(root: Path = ROOT, run=subprocess.run) -> bool:
    """Bring this clone to origin/main. True if the code changed (the caller restarts on it); requirements are
    installed again when they changed. A failure (offline, no credentials) is logged and the run goes on with the
    code it has."""
    def git(*args: str) -> str:
        return run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=120, check=True,
                   env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}).stdout.strip()

    before = ""
    try:
        before = git("rev-parse", "HEAD")
        git("pull", "--ff-only", "--quiet", "origin", "main")
        after = git("rev-parse", "HEAD")
        if after != before and git("diff", "--name-only", before, after, "--", "backend/requirements.txt"):
            run([sys.executable, "-m", "pip", "install", "--quiet", "-r", str(root / "backend" / "requirements.txt")],
                capture_output=True, text=True, timeout=900, check=True)
    except (subprocess.SubprocessError, OSError) as e:
        detail = (getattr(e, "stderr", None) or str(e)).strip().splitlines()
        log(f"warning: could not update the code ({detail[-1] if detail else type(e).__name__}); "
            f"running {before[:7] or 'the current version'}")
        return False
    log(f"code updated {before[:7]} -> {after[:7]}" if after != before else f"code up to date at {after[:7]}")
    return after != before


# --- resuming: the Mac may sleep or lose the network part-way through a run ---
STATE = Path.home() / ".bookkr-analyst" / "job-state.json"   # the days a run owes and the follow-up steps it owes
CLI_CACHE = Path.home() / ".bookkr-analyst" / "cli-cache"    # Claude's answers, so a step run again does not ask again
ATTEMPTS = 4             # tries of one step, each after the connection is back
RETRY_PAUSE_S = 30       # after the connection is back, before trying again
MAX_WAIT_S = 24 * 3600   # wall-clock time to wait for the connection; after that the next run resumes


def load_state(path: Path | None = None) -> dict:
    try:
        raw = json.loads((path or STATE).read_text())
    except (OSError, ValueError):
        raw = {}
    return {k: sorted(date.fromisoformat(d) for d in raw.get(k, [])) for k in ("days", "after")}


def save_state(state: dict, path: Path | None = None) -> None:
    path = path or STATE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({k: sorted({d.isoformat() for d in state.get(k, [])}) for k in ("days", "after")}))
    os.replace(tmp, path)


def update_state(day_done: date | None = None, after_done: date | None = None) -> None:
    """A day judged moves from the days owed to the follow-up steps owed; a follow-up step done leaves the state."""
    st = load_state()
    if day_done:
        st = {"days": [d for d in st["days"] if d != day_done], "after": st["after"] + [day_done]}
    if after_done:
        st["after"] = [d for d in st["after"] if d != after_done]
    save_state(st)


def prune_cache(days: int = 14) -> None:
    cutoff = time.time() - days * 86400
    for f in CLI_CACHE.glob("*.json") if CLI_CACHE.exists() else ():
        if f.stat().st_mtime < cutoff:
            f.unlink(missing_ok=True)


def _endpoints() -> list[tuple[str, str, int]]:
    from urllib.parse import urlparse
    from bookr_analyst.config import settings
    out = [("Claude", "api.anthropic.com", 443)]
    for label, url in (("the analyst database", settings.analyst_database_url),
                       ("the source database", settings.source_database_url)):
        u = urlparse(url)
        if u.hostname:
            out.append((label, u.hostname, u.port or 5432))
    return out


def _reachable(host: str, port: int) -> bool:
    try:
        socket.create_connection((host, port), timeout=10).close()
        return True
    except OSError:
        return False


def wait_for_connection(endpoints=None, check=_reachable, sleep=time.sleep, now=time.time,
                        max_wait_s: float | None = None) -> bool:
    """Wait until Claude and both databases answer; False after max_wait_s of wall-clock time (a Mac asleep counts)."""
    endpoints = _endpoints() if endpoints is None else endpoints
    limit = now() + (MAX_WAIT_S if max_wait_s is None else max_wait_s)
    said = None
    while True:
        down = [label for label, host, port in endpoints if not check(host, port)]
        if not down:
            return True
        if now() >= limit:
            return False
        if said is None or now() - said >= 600:
            log(f"waiting for the connection: cannot reach {', '.join(down)}")
            said = now()
        sleep(30)


def with_retries(label: str, fn, attempts: int | None = None):
    """Run one step; when it fails (most often the Mac slept or the network dropped), wait until the connection is
    back and run it again. Every step is safe to repeat: judged chats are recorded and Claude's answers kept."""
    attempts = attempts or ATTEMPTS
    for n in range(1, attempts + 1):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            if n == attempts:
                raise
            first = (str(e).strip().splitlines() or [""])[0][:200]
            log(f"{label}: {type(e).__name__}: {first}; trying again once the connection is back ({n}/{attempts - 1})")
            if not wait_for_connection():
                raise
            time.sleep(RETRY_PAUSE_S)


def close_interrupted_runs() -> None:
    """Runs this job left 'running' when its process died: closed, since a later run picked their day up again."""
    from bookr_analyst.friction.store import conn, now_iso
    stale = (datetime.now(timezone.utc) - timedelta(hours=2)).replace(microsecond=0).isoformat()   # as now_iso()
    with conn() as c:
        c.execute("UPDATE runs SET status='failed', finished_at=?, error=?, progress='Interrupted' "
                  "WHERE status='running' AND triggered_by='laptop-job' AND started_at < ?",
                  (now_iso(), "interrupted (the Mac slept or went offline); a later run picked the day up again", stale))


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
    ap.add_argument("--self-update", action="store_true", help="Bring this clone to origin/main first (launchd job)")
    a = ap.parse_args(argv)
    if a.self_update and self_update():   # start again on the new code, without the flag
        rest = [x for x in (sys.argv[1:] if argv is None else argv) if x != "--self-update"]
        os.execv(sys.executable, [sys.executable, str(Path(__file__).resolve()), *rest])

    cfg = json.loads(SCHEDULE.read_text()) if SCHEDULE.exists() else {}
    max_days = a.max_days or int(cfg.get("max_days", 7))
    recent = int(cfg.get("recent_days", 3))

    from bookr_analyst.config import settings

    today = (datetime.now(timezone.utc) + timedelta(minutes=settings.tz_offset_minutes)).date()
    state = load_state()
    try:   # a run that starts while the Mac is offline waits for the connection (the dry run does not)
        analysed = (analysed_days(read_only=True) if a.dry_run
                    else with_retries("reading the analysed days", analysed_days))
    except Exception as e:  # noqa: BLE001
        log(f"error: could not read the analyst database: {type(e).__name__}: {e}")
        return 2
    # the window, plus the days an earlier run did not finish (they may have left the window since)
    batch = sorted(set(days_to_run(analysed, today, recent, max_days))
                   | {d for d in state["days"] if d not in analysed and d < today})
    after = sorted(d for d in state["after"] if d not in batch)

    log(f"days to analyse: {', '.join(map(str, batch)) or 'none'} (chats judged before are skipped)"
        + (f"; follow-up steps to finish: {', '.join(map(str, after))}" if after else ""))
    if a.dry_run or not (batch or after):
        return 0
    if not cli_available():
        log("error: the Claude CLI is not available (run `claude` once to log in, or set CLAUDE_CLI_PATH).")
        return 2

    with take_lock(LOCK) as got:
        if not got:
            log("already running; exiting.")
            return 0
        os.environ["FRICTION_CLI_CACHE"] = str(CLI_CACHE)   # a step run again gets Claude's answers back
        prune_cache()
        save_state({"days": batch, "after": state["after"]})   # the checkpoint: what this run owes
        from bookr_analyst.friction import issues as IS
        from bookr_analyst.friction.runner import run_day
        from bookr_analyst.sync import run_sync

        if batch:
            try:
                with_retries("closing interrupted runs", close_interrupted_runs)
                log("syncing from the source database")
                r = with_retries("sync", run_sync)
                log(f"synced in {r['duration_s']}s")
            except Exception as e:  # noqa: BLE001
                log(f"error: sync failed: {type(e).__name__}: {e}")
                return 2

        def follow_up(day: date) -> bool:
            # after_daily_run writes the weekly brief on a Sunday and the monthly one on a month's last day,
            # so it runs for every processed day, not just the last
            log(f"{day}: grouping issues, writing briefs, the RAG pack and plain-English summaries")
            try:
                out = with_retries(f"{day} follow-up", lambda: IS.after_daily_run(day)) or {}
            except Exception as e:  # noqa: BLE001
                log(f"{day}: follow-up FAILED {type(e).__name__}: {e} (the next run finishes it)")
                return False
            log(f"{day}: {out.get('gists', 0)} summaries written"
                + (f" (summaries failed: {out['gists_error']})" if out.get("gists_error") else ""))
            update_state(after_done=day)
            return True

        failed = sum(not follow_up(day) for day in after)
        for day in batch:
            t0 = time.time()
            try:
                run = with_retries(str(day), lambda: run_day(day, use_llm=True, triggered_by="laptop-job"))
                log(f"{day}: scanned {run.get('scanned')}, flagged {run.get('flagged')}, items {run.get('items')} "
                    f"in {time.time() - t0:.0f}s")
                for _ in range(ATTEMPTS - 1):   # judge again the chats whose Claude call failed; the rest are recorded
                    if not run.get("judge_errors"):
                        break
                    log(f"{day}: {run['judge_errors']} Claude call(s) failed; judging those chats again "
                        "once the connection is back")
                    if not wait_for_connection():
                        break
                    time.sleep(RETRY_PAUSE_S)
                    run = with_retries(str(day), lambda: run_day(day, use_llm=True, triggered_by="laptop-job"))
                    log(f"{day}: judged again, flagged {run.get('flagged')}, items {run.get('items')}")
            except Exception as e:  # noqa: BLE001
                failed += 1
                log(f"{day}: FAILED {type(e).__name__}: {e} (the next run picks the day up again)")
                continue
            update_state(day_done=day)
            failed += not follow_up(day)
        log("done" if not failed else f"finished with {failed} failure(s); the next run resumes from here")
        return 1 if failed else 0

if __name__ == "__main__":
    sys.exit(main())
