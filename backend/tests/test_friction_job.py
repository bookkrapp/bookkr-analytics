import plistlib
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import install_friction_job as inst  # noqa: E402
import run_friction as job  # noqa: E402

TODAY = date(2026, 12, 8)


def test_missing_days_oldest_first_capped():
    analysed = {date(2026, 12, 6)}
    days = job.missing_days(analysed, TODAY, 5, since=date(2026, 1, 1))
    assert days == [date(2026, 12, 3), date(2026, 12, 4), date(2026, 12, 5), date(2026, 12, 7)]
    assert TODAY not in days  # yesterday is the newest
    assert job.missing_days(set(), TODAY, 5, since=date(2026, 1, 1))[-1] == date(2026, 12, 7)


def test_missing_days_respects_sync_since():
    days = job.missing_days(set(), TODAY, 30, since=date(2026, 12, 5))
    assert days == [date(2026, 12, 5), date(2026, 12, 6), date(2026, 12, 7)]
    assert job.missing_days(set(), TODAY, 30, since=date(2026, 12, 8)) == []


def test_lock_prevents_second_run(tmp_path):
    p = tmp_path / "job.lock"
    with job.take_lock(p) as first:
        assert first is True
        with job.take_lock(p) as second:
            assert second is False
    with job.take_lock(p) as again:
        assert again is True


def test_plist_has_one_entry_per_day(tmp_path):
    cfg = {"days": ["mon", "wed", "fri"], "time": "02:30", "max_days": 7, "lookback_days": 30}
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
    assert back["ProgramArguments"] == ["/venv/bin/python", "/repo/backend/scripts/run_friction.py"]
    assert back["WorkingDirectory"] == "/repo/backend"
    assert back["StandardOutPath"] == back["StandardErrorPath"] == "/repo/data/logs/friction-job.log"
    assert back["Label"] == "com.bookkr.analyst.friction"


def test_schedule_file_is_valid():
    cfg = inst.load_schedule(Path(__file__).resolve().parents[2] / "config" / "friction_schedule.json")
    assert cfg["max_days"] >= 1 and cfg["days"]
