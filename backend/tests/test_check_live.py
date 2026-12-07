import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_live.py"


@pytest.fixture
def check_live(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    import check_live
    return check_live


def _good_report(cl):
    return {
        "connection": {"user": "ro", "read_only": "on", "statement_timeout": "8s"},
        "excluded_empty": True,
        "tables": {q: {"exists": True, "select": True, "missing_columns": [], "columns": [], "reltuples": 1, "indexes": []}
                   for q in cl.EXPECTED},
        "ops": {n: {"kind": k, "exists": True, "privilege": True} for n, (k, _) in cl.OPS_OBJECTS.items()},
        "json": {}, "errors": {}, "timings": {},
    }


def test_complete_report_has_nothing_missing(check_live):
    assert check_live.missing_items(_good_report(check_live)) == []


def test_missing_things_are_listed(check_live):
    r = _good_report(check_live)
    r["tables"]['public."User"']["select"] = False
    r["tables"]['public."Message"']["missing_columns"] = ["metadata"]
    r["tables"]['payments."Refund"'] = {"exists": False, "select": False}
    r["tables"]['public."Wallet"'] = None
    r["ops"]["ops.activity"]["exists"] = False
    r["ops"]["ops.payment_webhooks(timestamp)"]["privilege"] = False
    r["excluded_empty"] = None
    r["connection"]["read_only"] = "off"
    out = check_live.missing_items(r)
    assert len(out) == 8
    assert 'public."User": no SELECT privilege' in out
    assert 'public."Message": column metadata missing' in out
    assert 'payments."Refund": table missing' in out
    assert any("ops.activity" in m for m in out) and any("EXECUTE" in m for m in out)
    assert any("check 1" in m for m in out) and any("check 2" in m for m in out)


def test_failed_connection_check_is_missing(check_live):
    r = _good_report(check_live)
    r["connection"] = None
    assert check_live.missing_items(r) == ["check 1: connection could not be read"]


def test_expected_covers_the_brief(check_live):
    assert len(check_live.EXPECTED) == 28
    assert len(check_live.OPS_OBJECTS) == 4


def test_render_has_the_gate_lines(check_live):
    text = check_live.render(_good_report(check_live))
    assert "transaction_read_only: on" in text and "statement_timeout: 8s" in text
    assert "empty excluded list keeps rows: true" in text and "Nothing missing." in text


def _run(*args):
    env = {"PATH": "/usr/bin:/bin"}  # no SOURCE_DATABASE_URL, no .env lookup through the environment
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, env=env,
                          cwd=SCRIPT.parents[1])


def test_help_works():
    r = _run("--help")
    assert r.returncode == 0 and "usage" in r.stdout.lower()


def test_no_url_exits_2_with_one_line(tmp_path):
    r = _run()
    if "SOURCE_DATABASE_URL is not set" not in r.stderr:
        pytest.skip("a .env on this machine sets SOURCE_DATABASE_URL")
    assert r.returncode == 2
    assert r.stdout == "" and len(r.stderr.strip().splitlines()) == 1
