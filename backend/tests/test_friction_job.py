import plistlib
import sys
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import install_friction_job as inst  # noqa: E402
import run_friction as job  # noqa: E402

TODAY = date(2026, 12, 8)


def test_days_since_last_run_and_always_the_last_three():
    """Wed 9 Dec: 7 Dec was the last day analysed, so the run takes the last 3 days (6-8 Dec) less 7 Dec; the older
    gaps are left alone."""
    analysed = {date(2026, 11, 20), date(2026, 12, 7)}
    wed = date(2026, 12, 9)
    assert job.days_to_run(analysed, wed, 3, 7, since=date(2026, 1, 1)) == [date(2026, 12, 6), date(2026, 12, 8)]
    # Saturday after a Wednesday run that analysed up to Tuesday: Wed, Thu, Fri
    sat = date(2026, 12, 12)
    assert job.days_to_run({date(2026, 12, 8)}, sat, 3, 7, since=date(2026, 1, 1)) == [
        date(2026, 12, 9), date(2026, 12, 10), date(2026, 12, 11)]
    # a missed run: every day since the last one, at most the cap, yesterday the newest
    assert job.days_to_run({date(2026, 12, 1)}, sat, 3, 7, since=date(2026, 1, 1)) == [
        date(2026, 12, 5) + timedelta(days=n) for n in range(7)]
    assert job.days_to_run(set(), sat, 3, 7, since=date(2026, 1, 1))[-1] == date(2026, 12, 11)
    assert job.days_to_run({date(2026, 12, 11), date(2026, 12, 10), date(2026, 12, 9)}, sat, 3, 7,
                           since=date(2026, 1, 1)) == []


def test_days_to_run_respects_sync_since():
    assert job.days_to_run(set(), TODAY, 3, 7, since=date(2026, 12, 6)) == [date(2026, 12, 6), date(2026, 12, 7)]
    assert job.days_to_run(set(), TODAY, 3, 7, since=date(2026, 12, 8)) == []


def test_lock_prevents_second_run(tmp_path):
    p = tmp_path / "job.lock"
    with job.take_lock(p) as first:
        assert first is True
        with job.take_lock(p) as second:
            assert second is False
    with job.take_lock(p) as again:
        assert again is True


def test_plist_has_one_entry_per_day(tmp_path):
    cfg = {"days": ["mon", "wed", "fri"], "time": "02:30", "max_days": 7, "recent_days": 3}
    data = inst.build_plist(cfg, python="/venv/bin/python", script="/repo/backend/scripts/run_friction.py",
                            workdir="/repo/backend", log="/repo/data/logs/friction-job.log")
    out = tmp_path / "x.plist"
    out.write_bytes(plistlib.dumps(data))
    back = plistlib.loads(out.read_bytes())
    assert back["StartCalendarInterval"] == [
        {"Weekday": 1, "Hour": 2, "Minute": 30},
        {"Weekday": 3, "Hour": 2, "Minute": 30},
        {"Weekday": 5, "Hour": 2, "Minute": 30},
    ]
    # kept awake until the run ends
    assert back["ProgramArguments"] == ["/usr/bin/caffeinate", "-i", "-s", "/venv/bin/python",
                                        "/repo/backend/scripts/run_friction.py", "--self-update"]
    assert back["WorkingDirectory"] == "/repo/backend"
    assert back["StandardOutPath"] == back["StandardErrorPath"] == "/repo/data/logs/friction-job.log"
    assert back["Label"] == "com.bookkr.analyst.friction"


def test_schedule_file_is_valid():
    cfg = inst.load_schedule(Path(__file__).resolve().parents[2] / "config" / "friction_schedule.json")
    assert cfg["max_days"] >= cfg["recent_days"] >= 1 and cfg["days"]
    assert "lookback_days" not in cfg   # replaced by recent_days


def test_plist_has_path_and_claude_cli():
    cfg = {"days": ["mon"], "time": "02:00"}
    d = inst.build_plist(cfg, "/p", "/s", "/w", "/l", path="/opt/node/bin:/usr/bin", claude="/opt/node/bin/claude")
    assert d["EnvironmentVariables"] == {"PATH": "/opt/node/bin:/usr/bin", "CLAUDE_CLI_PATH": "/opt/node/bin/claude"}
    d = inst.build_plist(cfg, "/p", "/s", "/w", "/l")
    assert "/opt/homebrew/bin" in d["EnvironmentVariables"]["PATH"] and "~" not in d["EnvironmentVariables"]["PATH"]
    assert "CLAUDE_CLI_PATH" not in d["EnvironmentVariables"]


def _fake_pipeline(monkeypatch, tmp_path, days, calls, fail=()):
    from bookr_analyst.friction import issues, runner
    import bookr_analyst.sync as sync
    monkeypatch.setattr(job, "LOCK", tmp_path / "l.lock")
    monkeypatch.setattr(job, "SCHEDULE", tmp_path / "none.json")
    monkeypatch.setattr(job, "analysed_days", lambda read_only=False: set())
    monkeypatch.setattr(job, "days_to_run", lambda *a, **k: days)
    monkeypatch.setattr(job, "cli_available", lambda: True)
    monkeypatch.setattr(sync, "run_sync", lambda: {"duration_s": 0})

    def run_day(day, use_llm, triggered_by):
        if day in fail:
            raise RuntimeError("boom")
        calls.append(("run", day))
        return {"scanned": 1, "flagged": 0, "items": 0}
    monkeypatch.setattr(runner, "run_day", run_day)
    monkeypatch.setattr(issues, "after_daily_run", lambda day: calls.append(("after", day)))


def test_catch_up_runs_after_daily_run_for_each_successful_day(monkeypatch, tmp_path):
    days = [date(2026, 12, 5), date(2026, 12, 6), date(2026, 12, 7)]  # the middle day fails
    calls = []
    _fake_pipeline(monkeypatch, tmp_path, days, calls, fail={days[1]})
    assert job.main([]) == 1
    assert [c for c in calls if c[0] == "after"] == [("after", days[0]), ("after", days[2])]
    assert [c for c in calls if c[0] == "run"] == [("run", days[0]), ("run", days[2])]


def test_catch_up_all_ok_calls_after_for_every_day(monkeypatch, tmp_path):
    days = [date(2026, 12, 5), date(2026, 12, 6), date(2026, 12, 7)]
    calls = []
    _fake_pipeline(monkeypatch, tmp_path, days, calls)
    assert job.main([]) == 0
    assert [c[1] for c in calls if c[0] == "after"] == days


def test_dry_run_never_uses_store_conn_and_never_writes(monkeypatch):
    from bookr_analyst import db
    from bookr_analyst.friction import store
    executed = []

    class FakePg:
        def execute(self, sql, params=None):
            executed.append(sql)
            return self

        def fetchall(self):
            return [("2026-12-06",)]

    @contextmanager
    def fake_session(schema, require_table=None):
        yield FakePg()

    def boom(*a, **k):
        raise AssertionError("store.conn() must not be used by a dry run")

    monkeypatch.setattr(store, "conn", boom)
    monkeypatch.setattr(db, "session", fake_session)
    monkeypatch.setattr(job, "cli_available", lambda: (_ for _ in ()).throw(AssertionError("no CLI check in dry run")))
    monkeypatch.setattr(job, "take_lock", boom)
    assert job.analysed_days(read_only=True) == {date(2026, 12, 6)}
    assert job.main(["--dry-run"]) == 0
    assert executed[0] == "SET TRANSACTION READ ONLY"
    assert all(q.startswith(("SET TRANSACTION READ ONLY", "SELECT")) for q in executed)


def test_dry_run_missing_schema_means_none_analysed(monkeypatch):
    from bookr_analyst import db

    @contextmanager
    def fake_session(schema, require_table=None):
        raise FileNotFoundError("no table")
        yield

    monkeypatch.setattr(db, "session", fake_session)
    assert job.analysed_days(read_only=True) == set()


# --- the job's own clone: macOS keeps background jobs out of ~/Desktop, where the checkout lives ---

def _fake_git(calls, heads=(), fail_on=None, changed=""):
    """A subprocess.run stand-in: records each command, answers rev-parse with `heads` in turn."""
    heads = list(heads)

    def run(cmd, **kw):
        calls.append(cmd)
        if fail_on and fail_on in cmd:
            raise job.subprocess.CalledProcessError(1, cmd, stderr="fatal: could not read from remote")
        out = heads.pop(0) if "rev-parse" in cmd else changed if "diff" in cmd else ""
        return job.subprocess.CompletedProcess(cmd, 0, stdout=out + "\n", stderr="")
    return run


def test_self_update_without_new_code_does_not_restart(tmp_path):
    calls = []
    assert job.self_update(tmp_path, _fake_git(calls, ["a" * 40, "a" * 40])) is False
    assert any("pull" in c for c in calls) and not any("pip" in c for c in calls)


def test_self_update_with_new_code_restarts_and_installs_changed_requirements(tmp_path):
    calls = []
    assert job.self_update(tmp_path, _fake_git(calls, ["a" * 40, "b" * 40])) is True
    assert not any("pip" in c for c in calls)            # requirements unchanged: no install
    calls = []
    assert job.self_update(tmp_path, _fake_git(calls, ["a" * 40, "b" * 40], changed="backend/requirements.txt")) is True
    assert any("pip" in c for c in calls)


def test_self_update_failure_runs_the_current_code(tmp_path, capsys):
    assert job.self_update(tmp_path, _fake_git([], ["a" * 40], fail_on="pull")) is False
    assert "could not update the code" in capsys.readouterr().out


def test_main_restarts_on_new_code_without_the_flag(monkeypatch):
    monkeypatch.setattr(job, "self_update", lambda: True)

    class Restarted(Exception):
        pass

    def execv(path, args):
        raise Restarted(args)
    monkeypatch.setattr(job.os, "execv", execv)
    try:
        job.main(["--self-update", "--dry-run"])
        raise AssertionError("main did not restart")
    except Restarted as e:
        args = e.args[0]
    assert args[1].endswith("run_friction.py") and args[2:] == ["--dry-run"]


def test_lock_is_shared_and_outside_the_checkout():
    assert job.ROOT not in job.LOCK.parents and inst.RUNTIME not in job.LOCK.parents


def test_prepare_runtime_clones_once_then_updates(tmp_path):
    root, runtime = tmp_path / "checkout", tmp_path / "home" / "runtime"
    root.mkdir()
    (root / ".env").write_text("ANALYST_DATABASE_URL=x\n")
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        if cmd[:2] == ["git", "clone"]:
            (runtime / ".git").mkdir(parents=True)
        if "venv" in cmd:
            py = runtime / "backend" / ".venv" / "bin" / "python"
            py.parent.mkdir(parents=True)
            py.touch()
        return inst.subprocess.CompletedProcess(cmd, 0, stdout="https://github.com/o/r.git\n", stderr="")

    py = inst.prepare_runtime(root, runtime, run)
    assert py == str(runtime / "backend" / ".venv" / "bin" / "python")
    assert ["git", "clone", "--quiet", "--branch", "main", "https://github.com/o/r.git", str(runtime)] in calls
    env = runtime / ".env"
    assert env.read_text() == "ANALYST_DATABASE_URL=x\n" and env.stat().st_mode & 0o777 == 0o600
    assert any("venv" in c for c in calls) and any("pip" in c for c in calls)

    calls.clear()
    (root / ".env").write_text("ANALYST_DATABASE_URL=y\n")
    inst.prepare_runtime(root, runtime, run)
    assert not any("clone" in c or "venv" in c for c in calls)
    assert ["git", "-C", str(runtime), "pull", "--ff-only", "--quiet", "origin", "main"] in calls
    assert env.read_text() == "ANALYST_DATABASE_URL=y\n"   # an edited .env is copied again


def test_log_lives_outside_desktop_and_the_old_one_is_carried_over(tmp_path):
    """launchd cannot reopen an existing file under ~/Desktop (exit 78), so the log lives in ~/Library/Logs and the
    checkout keeps a link to it."""
    assert "Desktop" not in str(inst.LOG) and inst.LOG.parent.parent == Path.home() / "Library" / "Logs"
    log, link = tmp_path / "Logs" / "job.log", tmp_path / "checkout" / "data" / "logs" / "job.log"
    link.parent.mkdir(parents=True)
    link.write_text("old line\n")
    inst.link_log(log, link)
    assert link.is_symlink() and link.resolve() == log.resolve() and log.read_text() == "old line\n"
    inst.link_log(log, link)                      # again: nothing changes
    assert log.read_text() == "old line\n" and link.is_symlink()
