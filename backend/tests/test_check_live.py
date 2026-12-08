import re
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
        "schemas": {s: {"exists": True, "usage": True} for s in cl.SCHEMAS},
        "tables": {q: {"exists": True, "select": True, "missing_columns": [], "ungranted_columns": [], "columns": [],
                       "reltuples": 1, "indexes": []}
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


def test_column_that_exists_but_is_not_granted_is_a_problem_of_its_own(check_live):
    r = _good_report(check_live)
    r["tables"]['public."SupportTicket"']["ungranted_columns"] = ["closedAt"]
    r["tables"]['public."Referral"']["missing_columns"] = ["rewardedAt"]
    out = check_live.missing_items(r)
    assert out == ['public."SupportTicket": column closedAt not granted', 'public."Referral": column rewardedAt missing']
    text = check_live.render(r)
    assert "| closedAt |" in text and "- public.\"SupportTicket\": column closedAt not granted" in text


def test_not_granted_column_exits_1(check_live, monkeypatch, capsys):
    """main() offline: a fake transaction and report, never a database."""
    from contextlib import contextmanager
    from types import SimpleNamespace

    @contextmanager
    def tx():
        yield None

    r = _good_report(check_live)
    monkeypatch.setattr(check_live, "settings", SimpleNamespace(source_database_url="postgresql://offline"))
    monkeypatch.setattr(check_live.live, "transaction", tx)
    monkeypatch.setattr(check_live, "build_report", lambda con: r)
    assert check_live.main([]) == 0
    r["tables"]['public."SupportTicket"']["ungranted_columns"] = ["closedAt"]
    assert check_live.main([]) == 1
    assert "column closedAt not granted" in capsys.readouterr().out


def test_no_grant_at_all_is_one_line(check_live):
    r = _good_report(check_live)
    r["tables"]['payments."Refund"'].update(select=False, ungranted_columns=["id", "amount"])
    assert check_live.missing_items(r) == ['payments."Refund": no SELECT privilege']
    assert '| payments."Refund" | yes | NO | none | all |' in check_live.render(r)


def test_schema_usage_is_checked(check_live):
    r = _good_report(check_live)
    r["schemas"]["ops"] = {"exists": True, "usage": False}
    r["schemas"]["payments"] = {"exists": False, "usage": False}
    assert check_live.missing_items(r) == ["schema payments: missing", "schema ops: no USAGE privilege"]
    text = check_live.render(r)
    assert "- USAGE on schema public: yes" in text and "- USAGE on schema ops: NO" in text
    assert "- schema payments: MISSING" in text
    r["schemas"] = None
    assert check_live.missing_items(r) == ["schemas: could not be checked"]


class _Cursor:
    def __init__(self, names, rows):
        self.description = [(n,) for n in names]
        self._rows = rows

    def fetchall(self):
        return self._rows


class CatalogCon:
    """Answers the catalog checks offline: SupportTicket granted column by column, closedAt not granted."""

    ATTRS = [("id", "text", True), ("userId", "text", True), ("status", '"TicketStatus"', True),
             ("closedAt", "timestamp(3) without time zone", False)]

    def __init__(self):
        self.sent = []

    def execute(self, sql, params=None):
        self.sent.append((sql, params))
        if "has_any_column_privilege" in sql:
            return _Cursor(["ex", "sel"], [(True, True)])
        if "pg_attribute" in sql:
            return _Cursor(["name", "type", "granted"], self.ATTRS)
        if "reltuples" in sql:
            return _Cursor(["n"], [(42,)])
        if "pg_namespace" in sql:
            return _Cursor(["nsp", "ex", "has_usage"], [("public", True, True), ("payments", True, True),
                                                        ("ops", False, False)])
        return _Cursor(["indexdef"], [])


def _catalog_only(sent):
    for sql, params in sent:
        assert re.match(r"\s*SELECT\b", sql), sql
        assert "information_schema" not in sql and "has_table_privilege" not in sql, sql
        assert not re.search(r'\bFROM\s+(public|payments)\.|"SupportTicket"', sql), sql  # catalog only, no table rows


def test_table_check_reads_grants_per_column_from_the_catalog(check_live):
    con = CatalogCon()
    t = check_live._table(con, 'public."SupportTicket"', ["id", "userId", "status", "closedAt", "priority"])
    assert t["exists"] and t["select"]
    assert t["missing_columns"] == ["priority"] and t["ungranted_columns"] == ["closedAt"]
    assert "closedAt timestamp(3) without time zone (not granted)" in t["columns"] and "id text" in t["columns"]
    assert t["reltuples"] == 42
    _catalog_only(con.sent)
    assert "has_column_privilege" in con.sent[1][0] and "attisdropped" in con.sent[1][0]


def test_schema_check_uses_the_catalog(check_live):
    con = CatalogCon()
    assert check_live._schemas(con) == {"public": {"exists": True, "usage": True},
                                        "payments": {"exists": True, "usage": True},
                                        "ops": {"exists": False, "usage": False}}
    _catalog_only(con.sent)
    assert "has_schema_privilege" in con.sent[0][0] and con.sent[0][1] == {"schemas": ["public", "payments", "ops"]}


def test_expected_covers_the_brief(check_live):
    assert len(check_live.EXPECTED) == 29  # + ExtractedIntent (Funnel)
    assert len(check_live.OPS_OBJECTS) == 4


def test_render_has_the_gate_lines(check_live):
    text = check_live.render(_good_report(check_live))
    assert "transaction_read_only: on" in text and "statement_timeout: 8s" in text
    assert "empty excluded list keeps rows: true" in text and "Nothing missing." in text


def _run(*args):
    env = {"PATH": "/usr/bin:/bin", "SOURCE_DATABASE_URL": ""}  # load_dotenv never overrides a set variable, so .env cannot supply a URL
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, env=env,
                          cwd=SCRIPT.parents[1])


def test_help_works():
    r = _run("--help")
    assert r.returncode == 0 and "usage" in r.stdout.lower()


def test_no_url_exits_2_with_one_line():
    r = _run()
    assert "SOURCE_DATABASE_URL is not set" in r.stderr
    assert r.returncode == 2
    assert r.stdout == "" and len(r.stderr.strip().splitlines()) == 1
