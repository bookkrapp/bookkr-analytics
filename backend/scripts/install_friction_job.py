"""Install (or remove) the launchd job that runs the Friction Finder on this Mac.

    python scripts/install_friction_job.py              # read config/friction_schedule.json, (re)load the job
    python scripts/install_friction_job.py --uninstall
    python scripts/install_friction_job.py --print      # show the plist and the commands, change nothing

Edit config/friction_schedule.json, then run this again to change the schedule.
"""
import argparse
import json
import os
import plistlib
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
LABEL = "com.bookkr.analyst.friction"
PLIST = Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"
SCHEDULE = ROOT / "config" / "friction_schedule.json"
LOG = ROOT / "data" / "logs" / "friction-job.log"
DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"]  # launchd Weekday: 0 = Sunday


def load_schedule(path: Path = SCHEDULE) -> dict:
    cfg = json.loads(path.read_text())
    days = [str(d).lower()[:3] for d in cfg.get("days", [])]
    bad = [d for d in days if d not in DAYS]
    if not days or bad:
        raise SystemExit(f"error: 'days' in {path} must be a non-empty list of mon..sun (bad: {bad or 'empty'})")
    try:
        h, m = map(int, str(cfg.get("time", "")).split(":"))
        assert 0 <= h < 24 and 0 <= m < 60
    except (ValueError, AssertionError):
        raise SystemExit(f"error: 'time' in {path} must be HH:MM, 24-hour")
    return {**cfg, "days": days}


FALLBACK_PATH = "/opt/homebrew/bin:/usr/local/bin:~/.local/bin:/usr/bin:/bin"
CAFFEINATE = "/usr/bin/caffeinate"


def build_plist(cfg: dict, python: str, script: str, workdir: str, log: str,
                path: str | None = None, claude: str | None = None) -> dict:
    """launchd starts jobs with a minimal PATH, so an npm-installed `claude` (env node) would not run.
    The installing shell's PATH and the claude found on it are passed through. The job runs under caffeinate, so once
    started (at the scheduled time, or on wake if the Mac was asleep) the Mac stays awake until it ends; -s only
    holds on AC power, and a closed lid on battery still sleeps."""
    h, m = map(int, cfg["time"].split(":"))
    env = {"PATH": path or ":".join(os.path.expanduser(p) for p in FALLBACK_PATH.split(":"))}
    if claude:
        env["CLAUDE_CLI_PATH"] = claude
    return {
        "Label": LABEL,
        "ProgramArguments": [CAFFEINATE, "-i", "-s", python, script],
        "WorkingDirectory": workdir,
        "StartCalendarInterval": [{"Weekday": DAYS.index(d), "Hour": h, "Minute": m} for d in cfg["days"]],
        "EnvironmentVariables": env,
        "StandardOutPath": log,
        "StandardErrorPath": log,
    }


def next_runs(cfg: dict, now: datetime, n: int = 3) -> list[datetime]:
    h, m = map(int, cfg["time"].split(":"))
    want = {(DAYS.index(d) - 1) % 7 for d in cfg["days"]}  # python weekday: Mon = 0
    out, d = [], now.replace(hour=h, minute=m, second=0, microsecond=0)
    while len(out) < n:
        if d > now and d.weekday() in want:
            out.append(d)
        d += timedelta(days=1)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--print", dest="show", action="store_true", help="Print the plist and commands; change nothing")
    a = ap.parse_args(argv)
    target = f"gui/{os.getuid()}"
    boot_out = ["launchctl", "bootout", f"{target}/{LABEL}"]

    if a.uninstall:
        if a.show:
            print(" ".join(boot_out))
            print(f"rm {PLIST}")
            return 0
        subprocess.run(boot_out, check=False)
        PLIST.unlink(missing_ok=True)
        print("Removed the Friction Finder job.")
        return 0

    cfg = load_schedule()
    python = str(BACKEND / ".venv" / "bin" / "python")
    data = build_plist(cfg, python, str(BACKEND / "scripts" / "run_friction.py"), str(BACKEND), str(LOG),
                       path=os.environ.get("PATH"), claude=shutil.which("claude"))
    boot_in = ["launchctl", "bootstrap", target, str(PLIST)]
    if a.show:
        print(plistlib.dumps(data).decode())
        print(f"# would write {PLIST} and run:")
        print(" ".join(boot_out) + "   # failure ignored")
        print(" ".join(boot_in))
    else:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        PLIST.parent.mkdir(parents=True, exist_ok=True)
        PLIST.write_bytes(plistlib.dumps(data))
        subprocess.run(boot_out, check=False, capture_output=True)  # not loaded yet is fine
        if subprocess.run(boot_in, check=False).returncode:
            print("error: launchctl bootstrap failed.", file=sys.stderr)
            return 1
    print("Next runs:")
    for t in next_runs(cfg, datetime.now()):
        print("  " + t.strftime("%a %d %b %Y %H:%M"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
