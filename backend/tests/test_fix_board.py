"""Fix board backend: taxonomy, re-sort, statuses, remove/restore, board, agent brief. Fake connections only."""
import json
import re
from datetime import date

import pytest
from fastapi.testclient import TestClient

from bookr_analyst import api, friction_api
from bookr_analyst.friction import board as BD
from bookr_analyst.friction import issues as IS
from bookr_analyst.friction import store
from bookr_analyst.friction import taxonomy as TX

TODAY = date(2026, 12, 8)


class Row(dict):
    def __getitem__(self, k):
        return list(self.values())[k] if isinstance(k, int) else super().__getitem__(k)


class Cur:
    def __init__(self, rows=(), rowcount=0):
        self.rows = [Row(r) for r in rows]
        self.rowcount = rowcount

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows

    def __iter__(self):
        return iter(self.rows)


def issue(iid, status="open", bucket="technical", status_at=None, removed_at=None, **kw):
    return {"id": iid, "title": f"Issue {iid}", "description": "Something fails", "bucket": bucket, "owner": "backend",
            "theme": "Hotels", "fix_lane": "engineering", "recommended_fix": "SECRET-FIX-TEXT", "lesson": "SECRET-LESSON-TEXT",
            "status": status, "status_at": status_at, "status_by": None, "removed_at": removed_at, "removed_by": None,
            "status_note": None, "merged_into": None, "created_at": "2026-11-01T00:00:00", **kw}


def stat(iid, users=3, chats=3, sev=2.0, last_day="2026-12-07"):
    return {"id": iid, "items": chats, "chats": chats, "users": users, "sev": sev, "high": 0, "booked_chats": 0,
            "first_day": "2026-12-01", "last_day": last_day}


class FakeConn:
    """Canned rows keyed by the SQL's shape; records every statement."""

    def __init__(self, issues=(), stats=(), seen=None, items=(), findings=None, seen_days=None):
        self.issues, self.stats = list(issues), list(stats)
        self.seen = seen if seen is not None else [{"id": s["id"], "chats": s["chats"], "last_day": s["last_day"]} for s in stats]
        self.items, self.findings = list(items), findings or {}
        self.seen_days = seen_days or []
        self.sql = []

    def execute(self, sql, params=()):
        self.sql.append((sql, list(params)))
        if sql.lstrip().startswith("UPDATE"):
            return Cur(rowcount=len([p for p in params if isinstance(p, int)]))
        if "AS seen_day" in sql:
            return Cur([r for r in self.seen_days if r["id"] in params])
        if "avg(CASE" in sql:
            if "r.removed_at IS NOT NULL" in sql:                     # the SQL leaves removed issues out
                gone = {i["id"] for i in self.issues if i["removed_at"]}
                return Cur([s for s in self.stats if s["id"] not in gone])
            return Cur(self.stats)
        if "AS last_day" in sql and "GROUP BY" in sql:
            return Cur(self.seen)
        if "count(*) FROM items" in sql:
            return Cur([{"n": 0}])
        if "FROM issues WHERE id IN" in sql:
            return Cur([i for i in self.issues if i["id"] in params])
        if "removed_at IS NOT NULL AS gone" in sql and "GROUP BY 1, 2, 3" in sql:      # the register's counts, grouped
            groups = {}
            for i in self.issues:
                k = (i["bucket"], i["removed_at"] is not None, i["status"])
                groups[k] = groups.get(k, 0) + 1
            return Cur([{"bucket": b, "gone": g, "status": st, "n": n} for (b, g, st), n in groups.items()])
        if "FROM issues WHERE merged_into IS NULL" in sql:
            return Cur(self.issues)
        if "FROM items i JOIN findings f" in sql:
            if "verdict <> 'not_friction'" in sql:                    # the SQL leaves these out
                return Cur([i for i in self.items if i["verdict"] != "not_friction"])
            return Cur(self.items)
        if "FROM findings WHERE id IN" in sql:
            return Cur([{"id": k, "transcript": json.dumps(v)} for k, v in self.findings.items()])
        return Cur()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture
def fake(monkeypatch):
    def install(**kw):
        f = FakeConn(**kw)
        monkeypatch.setattr(BD, "conn", lambda: f)
        monkeypatch.setattr(IS, "conn", lambda: f)
        return f
    return install


# --- taxonomy ------------------------------------------------------------------------------------------------

def test_wrong_flow_is_technical():
    assert TX.bucket_for("wrong_flow") == "technical"
    assert TX.bucket_for("wrong_error_message") == "technical"
    assert "wrong_error_message" in TX.DEFAULT_OWNER
    assert TX.fix_lane("technical", TX.DEFAULT_OWNER["wrong_error_message"]) == "engineering"


# --- re-sort -------------------------------------------------------------------------------------------------

class ResortConn:
    """A tiny stateful stand-in for the items, issues and migrations tables."""

    def __init__(self, items, issues, done=False):
        self.items = {i["id"]: dict(i) for i in items}
        self.issues = {i["id"]: dict(i) for i in issues}
        self.done, self.sql = done, []

    def execute(self, sql, params=()):
        self.sql.append(sql)
        if "FROM migrations" in sql:
            return Cur([{"x": 1}] if self.done else [])
        if sql.startswith("INSERT INTO migrations"):
            assert params[0] == store.RESORT_KEY
            self.done = True
            return Cur(rowcount=1)
        if "FROM items WHERE type = ?" in sql:
            assert "coalesce(routing_edited, 0) = 0" in sql and "IS DISTINCT FROM" in sql     # narrowed in SQL
            t, want = params
            return Cur([dict(i) for i in self.items.values() if i["type"] == t and i["bucket"] != want
                        and not i.get("routing_edited")])
        if sql.startswith("UPDATE items SET bucket"):
            bucket, lane, iid = params
            self.items[iid].update(bucket=bucket, fix_lane=lane)
            return Cur(rowcount=1)
        if "FROM items WHERE issue_id = ?" in sql:
            assert "bucket IS NOT NULL" in sql and "verdict <> 'not_friction'" in sql
            counts = {}
            for i in self.items.values():
                if i["issue_id"] == params[0] and i["bucket"] and i.get("verdict") != "not_friction":
                    counts[i["bucket"]] = counts.get(i["bucket"], 0) + 1
            return Cur([{"bucket": b, "n": n} for b, n in counts.items()])
        if "FROM issues WHERE id = ?" in sql:
            return Cur([self.issues[params[0]]])
        if sql.startswith("UPDATE issues SET bucket"):
            bucket, lane, iid = params
            self.issues[iid].update(bucket=bucket, fix_lane=lane)
            return Cur(rowcount=1)
        raise AssertionError(sql)


def item(iid, type_, bucket, issue_id=1, **kw):
    return {"id": iid, "type": type_, "bucket": bucket, "owner": "unified_chat_route", "served_model": None,
            "lesson_is_rule": 0, "issue_id": issue_id, "fix_lane": "rag", **kw}


def test_resort_moves_fixed_type_items_and_issue_majority():
    c = ResortConn([item(1, "wrong_flow", "intent"), item(2, "wrong_flow", "intent"), item(3, "missed_info", "intent")],
                   [{"id": 1, "bucket": "intent", "owner": "unified_chat_route"}])
    assert store.resort_buckets(c) == {"items": 2, "issues": 1}
    assert [c.items[i]["bucket"] for i in (1, 2, 3)] == ["technical", "technical", "intent"]
    assert c.items[1]["fix_lane"] == "engineering" and c.items[3]["fix_lane"] == "rag"      # lane only for changed rows
    assert c.issues[1]["bucket"] == "technical" and c.issues[1]["fix_lane"] == "engineering"


def test_resort_runs_once():
    c = ResortConn([item(1, "wrong_flow", "intent")], [{"id": 1, "bucket": "intent", "owner": "unified_chat_route"}])
    assert store.resort_buckets(c) == {"items": 1, "issues": 1}
    c.items[1]["bucket"] = "intent"                      # edited back by hand after the migration ran
    c.sql.clear()
    assert store.resort_buckets(c) == {"items": 0, "issues": 0}
    assert c.items[1]["bucket"] == "intent" and len(c.sql) == 1      # only the marker was read


def test_resort_leaves_reviewer_edited_items():
    c = ResortConn([item(1, "wrong_flow", "intent", routing_edited=1), item(2, "wrong_flow", "intent")],
                   [{"id": 1, "bucket": "intent", "owner": "unified_chat_route"}])
    assert store.resort_buckets(c)["items"] == 1
    assert c.items[1]["bucket"] == "intent" and c.items[1]["fix_lane"] == "rag"
    assert c.items[2]["bucket"] == "technical"


def test_resort_issue_with_mixed_items_takes_majority_and_a_tie_keeps_its_bucket():
    mixed = [item(1, "wrong_flow", "intent"), item(2, "missed_info", "intent"), item(3, "missed_info", "intent")]
    c = ResortConn(mixed, [{"id": 1, "bucket": "technical", "owner": "unified_chat_route"}])
    store.resort_buckets(c)
    assert c.issues[1]["bucket"] == "intent"            # 2 intent beat 1 technical
    tie = [item(1, "wrong_flow", "intent"), item(2, "missed_info", "intent")]
    c = ResortConn(tie, [{"id": 1, "bucket": "intent", "owner": "unified_chat_route"}])
    store.resort_buckets(c)
    assert c.issues[1]["bucket"] == "intent"            # 1 technical vs 1 intent: unchanged


def test_resort_ignores_null_bucket_and_not_friction_items():
    its = [item(1, "wrong_flow", None), item(2, "missed_info", None), item(3, "missed_info", "intent", verdict="not_friction"),
           item(4, "missed_info", "intent", verdict="not_friction")]
    c = ResortConn(its, [{"id": 1, "bucket": "intent", "owner": "unified_chat_route"}])
    assert store.resort_buckets(c) == {"items": 1, "issues": 1}      # only the moved item counts: technical wins
    assert c.issues[1]["bucket"] == "technical" and c.items[2]["bucket"] is None


def test_resort_leaves_other_types():
    c = ResortConn([item(1, "user_frustration", "suggestion"), item(2, "other", "intent"), item(3, "poor_answer", "technical")],
                   [{"id": 1, "bucket": "suggestion", "owner": "unknown"}])
    assert store.resort_buckets(c) == {"items": 0, "issues": 0}
    assert store.RESORTED_TYPES == ("wrong_flow",)


def test_schema_checks_columns_before_altering():
    assert "ALTER TABLE issues ADD COLUMN IF NOT EXISTS" not in store.SCHEMA
    assert "DO $$" in store.SCHEMA and "information_schema.columns" in store.SCHEMA
    assert "ADD COLUMN removed_at TEXT" in store.SCHEMA and "ADD COLUMN removed_by TEXT" in store.SCHEMA
    assert "CREATE TABLE IF NOT EXISTS migrations (key TEXT PRIMARY KEY, done_at TEXT)" in store.SCHEMA


# --- statuses, remove, restore -------------------------------------------------------------------------------

def test_set_status_rejects_unknown(fake):
    fake()
    with pytest.raises(ValueError):
        BD.set_status([1], "done", "x")


def test_set_status_todo_sets_status_at(fake):
    f = fake()
    assert BD.set_status([1, 2], "todo", "ann") == 2
    sql, params = f.sql[-1]
    assert "status_at" in sql and "status_by" in sql
    assert params[0] == "todo" and params[2] == "ann" and params[-2:] == [1, 2]
    assert re.match(r"\d{4}-\d\d-\d\dT", params[1])
    assert IS.STATUSES == ("open", "todo", "in_progress", "fixed", "wont_fix", "not_issue")
    assert IS.STATUS_LABEL["in_progress"] == "In progress" and IS.STATUS_LABEL["todo"] == "To do"


def test_remove_and_restore_are_soft(fake):
    f = fake()
    assert BD.remove([4], "ann") == 1
    sql, params = f.sql[-1]
    assert sql.lstrip().startswith("UPDATE issues SET removed_at") and "DELETE" not in sql and params[1] == "ann"
    assert BD.restore([4]) == 1
    sql, _ = f.sql[-1]
    assert "removed_at = NULL" in sql and "removed_by = NULL" in sql
    assert BD.remove([], "ann") == 0


# --- board ---------------------------------------------------------------------------------------------------

def test_board_columns_and_regression(fake):
    fake(issues=[issue(1, "todo", status_at="2026-12-01T00:00:00"),
                 issue(2, "fixed", status_at="2026-12-01T00:00:00"),      # seen again on 12-07: back after fix
                 issue(3, "fixed", status_at="2026-12-07T09:00:00"),      # last seen the day it was fixed
                 issue(4, "in_progress", status_at="2026-12-02T00:00:00"),
                 issue(5, "todo", removed_at="2026-12-05T00:00:00"),
                 issue(6, "open")],
         stats=[stat(1), stat(2), stat(3), stat(4), stat(5), stat(6)])
    b = BD.board(None, TODAY)
    cols = {k: {c["id"]: c for c in v} for k, v in b["columns"].items()}
    assert set(cols["todo"]) == {1, 2} and cols["todo"][2]["regression"] is True and cols["todo"][1]["regression"] is False
    assert set(cols["in_progress"]) == {4}
    assert set(cols["fixed"]) == {3} and cols["fixed"][3]["regression"] is False
    assert b["removed"] == 1
    card = cols["todo"][1]
    assert set(card) == {"id", "title", "group", "bucket", "theme", "status", "status_at", "priority", "rank", "chats",
                         "users", "last_seen", "regression"}


def test_board_group_filter(fake):
    fake(issues=[issue(1, "todo", bucket="technical"), issue(2, "todo", bucket="intent"), issue(3, "todo", bucket="suggestion")],
         stats=[stat(1), stat(2), stat(3)])
    ids = lambda g: sorted(c["id"] for c in BD.board(g, TODAY)["columns"]["todo"])
    assert ids("technical") == [1] and ids("ai") == [2, 3] and ids(None) == [1, 2, 3]
    assert {c["id"]: c["group"] for c in BD.board(None, TODAY)["columns"]["todo"]} == {1: "technical", 2: "ai", 3: "ai"}


def test_board_priority_within_group(fake):
    f = fake(issues=[issue(1, "todo", bucket="technical"), issue(2, "todo", bucket="intent"), issue(3, "todo", bucket="intent")],
             stats=[stat(1, users=1, chats=1), stat(2, users=50, chats=50), stat(3, users=40, chats=40)])
    cards = {c["id"]: c for c in BD.board(None, TODAY)["columns"]["todo"]}
    assert cards[1]["priority"] == "P1" and cards[1]["rank"] == 1       # ai issues score higher, but rank apart
    assert cards[2]["rank"] == 1 and cards[3]["rank"] == 2
    window = [p for s, p in f.sql if "avg(CASE" in s][0]
    assert window == ["2026-11-08", "2026-12-07"]                        # the last 30 days, ending yesterday


# --- agent brief ---------------------------------------------------------------------------------------------

def brief_items(n=7, iid=1):
    out = []
    for k in range(1, n + 1):
        out.append({"id": 100 + k, "finding_id": 200 + k, "issue_id": iid, "session_id": f"chat-{k}", "type": "app_error",
                    "severity": "high" if k == 3 else "medium", "turns": "[2]", "user_quote": f"quote {k}",
                    "what_went_wrong": f"went wrong {k} mail me at jo@example.com" if k == 7 else f"went wrong {k}",
                    "expected_interpretation": "", "bucket": "technical", "verdict": "agree",
                    "day": f"2026-12-0{k}", "flow": "hotel", "outcome": "Abandoned"})
    return out


TRANSCRIPT = [{"t": 1, "role": "USER", "text": "find hotel"},
              {"t": 2, "role": "ASSISTANT", "text": "Something went wrong", "events": [{"text": "LLM call failed after 30s"}]}]


def test_agent_brief_content(fake):
    fake(issues=[issue(1, "todo")], stats=[stat(1, users=5, chats=7)], items=brief_items(7),
         findings={200 + k: TRANSCRIPT for k in range(1, 8)})
    md, found = BD.agent_brief([1], TODAY)
    assert found == 1
    assert "Don't propose fixes" in md and "This issue comes from real Bookkr user chats" in md
    assert "SECRET-FIX-TEXT" not in md and "SECRET-LESSON-TEXT" not in md
    assert "jo@example.com" not in md and "[email]" in md
    examples, _, others = md.partition("Other chats")
    assert len(re.findall(r"^### Chat ", examples, re.M)) == 5
    assert len(re.findall(r"^- `chat-", others, re.M)) == 2
    assert examples.index("chat-3") < examples.index("chat-7")           # high severity first, then newest
    assert "LLM call failed after 30s" in md                              # system lines inside the excerpt


def test_agent_brief_skips_not_friction_items(fake):
    its = brief_items(2)
    its[0]["verdict"] = "not_friction"
    its[0]["what_went_wrong"] = "NOT-FRICTION-TEXT"
    f = fake(issues=[issue(1, "todo")], stats=[stat(1)], items=its, findings={201: TRANSCRIPT, 202: TRANSCRIPT})
    md, _ = BD.agent_brief([1], TODAY)
    assert "NOT-FRICTION-TEXT" not in md and "chat-1" not in md and "chat-2" in md
    assert any("verdict <> 'not_friction'" in s for s, _ in f.sql)


def test_agent_brief_leaves_out_removed_and_unknown(fake):
    fake(issues=[issue(1, "todo"), issue(2, "todo", removed_at="2026-12-05T00:00:00")], stats=[stat(1)], items=brief_items(1))
    md, found = BD.agent_brief([1, 2, 99], TODAY)
    assert found == 1
    assert BD.agent_brief([2, 99], TODAY) == ("", 0)


@pytest.fixture
def client(monkeypatch, fake):
    fake(issues=[issue(1, "todo")], stats=[stat(1)], items=brief_items(2), findings={201: TRANSCRIPT, 202: TRANSCRIPT})
    monkeypatch.setattr(friction_api, "today_ist", lambda: TODAY)
    return TestClient(api.app)


def test_agent_brief_endpoint_limits(client):
    assert client.get("/api/friction/agent-brief?ids=" + ",".join(str(n) for n in range(1, 27))).status_code == 400
    assert client.get("/api/friction/agent-brief?ids=a,b").status_code == 400
    assert client.get("/api/friction/agent-brief?ids=").status_code == 400
    assert client.get("/api/friction/agent-brief?ids=98,99").status_code == 404
    r = client.get("/api/friction/agent-brief?ids=1,99")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/markdown")
    assert re.fullmatch(r'attachment; filename="bookkr-issues-\d{8}-\d{4}\.md"', r.headers["content-disposition"])
    assert "Don't propose fixes" in r.text


def test_status_remove_restore_endpoints(client):
    assert client.post("/api/friction/issues/status", json={"ids": [1], "status": "todo", "by": "ann"}).json() == {"changed": 1}
    assert client.post("/api/friction/issues/status", json={"ids": [1], "status": "nope"}).status_code == 400
    assert client.post("/api/friction/issues/status", json={"ids": "1", "status": "todo"}).status_code == 400
    assert client.post("/api/friction/issues/status", json={"ids": [], "status": "todo"}).status_code == 400
    assert client.post("/api/friction/issues/remove", json={"ids": [1], "by": "ann"}).json() == {"changed": 1}
    assert client.post("/api/friction/issues/restore", json={"ids": [1]}).json() == {"changed": 1}
    assert client.get("/api/friction/board?group=nope").status_code == 400
    assert set(client.get("/api/friction/board").json()["columns"]) == {"todo", "in_progress", "fixed"}
    assert client.get("/api/friction/removed").json() == {"issues": []}


# --- range_report and the catalogue --------------------------------------------------------------------------

def test_report_skips_removed_and_counts(monkeypatch, fake):
    f = fake(issues=[issue(1, "todo"), issue(2, "open", removed_at="2026-12-05T00:00:00"), issue(3, "wont_fix"),
                     issue(4, "open", bucket="intent")],
             stats=[stat(1), stat(2), stat(3), stat(4)])
    monkeypatch.setattr(IS, "_baseline", lambda *a, **k: {"chats": 10, "users": 5, "booked": 1, "booking_rate_pct": 10.0})
    rep = IS.range_report(date(2026, 12, 2), TODAY, None, "technical")
    assert [i["id"] for i in rep["issues"]] == []                     # #1 is on the board, #2 removed, #3 closed
    assert all(i["id"] != 2 for k in ("issues", "closed_but_seen", "gone_quiet") for i in rep[k])
    assert rep["counts"] == {"on_board": 1, "removed": 1, "closed": 1}
    assert any("removed_at IS NOT NULL" in s for s, _ in f.sql if "avg(CASE" in s)


def test_catalog_keeps_removed(fake):
    f = fake(issues=[issue(2, "open", removed_at="2026-12-05T00:00:00")])
    IS._catalog(f)
    sql = f.sql[-1][0]
    assert "removed_at" not in sql and "merged_into IS NULL" in sql


# --- review fixes --------------------------------------------------------------------------------------------

def test_judge_prompt_lists_wrong_flow_under_technical_not_intent():
    from bookr_analyst.friction import judge as J
    system = J.build_system([])
    lines = {ln.split(":")[0]: ln for ln in system.splitlines() if ln.startswith(("- technical:", "- intent:"))}
    assert "wrong flow" in lines["- technical"] and "wrong flow" not in lines["- intent"]
    assert "wrong flow" in TX.BUCKETS["technical"] and "wrong flow" not in TX.BUCKETS["intent"]
    assert "wrong or misleading error" in TX.BUCKETS["technical"]
    assert "wrong_flow item (whatever its bucket)" in system


def test_back_after_fix_compares_ist_days(fake, monkeypatch):
    # fixed at 02:00 IST on 12-07 = 20:30 UTC on 12-06; a chat on 12-07 is the same IST day, so not back
    f = "2026-12-06T20:30:00+00:00"
    fake(issues=[issue(1, "fixed", status_at=f), issue(2, "fixed", status_at=f)],
         stats=[stat(1, last_day="2026-12-07"), stat(2, last_day="2026-12-08")])
    cols = BD.board(None, TODAY)["columns"]
    assert [k["id"] for k in cols["fixed"]] == [1] and [k["id"] for k in cols["todo"]] == [2]
    monkeypatch.setattr(IS, "_baseline", lambda *a, **k: {"chats": 10, "users": 5, "booked": 1, "booking_rate_pct": 10.0})
    rep = IS.range_report(date(2026, 12, 2), TODAY, None, None)
    assert {i["id"]: i["regression"] for i in rep["closed_but_seen"] + rep["issues"]} == {1: False, 2: True}


def test_agent_brief_ids_accept_only_ascii_digits(client):
    assert client.get("/api/friction/agent-brief?ids=²").status_code == 400
    assert client.get("/api/friction/agent-brief?ids=١").status_code == 400
    assert client.get("/api/friction/agent-brief?ids=1234567890").status_code == 400
    assert client.get("/api/friction/agent-brief?ids=1").status_code == 200


def test_removed_group_scope_and_seen_since_removed(fake):
    fake(issues=[issue(1, "open", bucket="technical", removed_at="2026-12-05T10:00:00+00:00"),
                 issue(2, "open", bucket="intent", removed_at="2026-12-05T10:00:00+00:00"), issue(3, "open")],
         seen=[{"id": 1, "chats": 4, "first_day": "2026-11-01", "last_day": "2026-12-07"},
               {"id": 2, "chats": 1, "first_day": "2026-11-01", "last_day": "2026-12-01"}],
         seen_days=[{"id": 1, "session_id": "a", "seen_day": "2026-12-05"}, {"id": 1, "session_id": "b", "seen_day": "2026-12-06"},
                    {"id": 1, "session_id": "c", "seen_day": "2026-12-07"}, {"id": 1, "session_id": "d", "seen_day": "2026-12-04"}])
    assert {r["id"] for r in BD.removed(None, TODAY)["issues"]} == {1, 2}
    tech = BD.removed("technical", TODAY)["issues"]
    assert [(r["id"], r["chats"], r["seen_since_removed"]) for r in tech] == [(1, 4, 2)]   # days after the removal day
    assert [r["id"] for r in BD.removed("ai", TODAY)["issues"]] == [2]
    with pytest.raises(ValueError):
        BD.removed("x", TODAY)


def test_removed_endpoint_group(client):
    assert client.get("/api/friction/removed?group=technical").json() == {"issues": []}
    assert client.get("/api/friction/removed?group=nope").status_code == 400


def test_removed_runs_no_issue_stats_and_seen_is_narrow(fake):
    f = fake(issues=[issue(1, "open", removed_at="2026-12-05T10:00:00+00:00"), issue(2, "open"), issue(3, "wont_fix"),
                     issue(4, "fixed", status_at="2026-12-01T00:00:00")])
    BD.removed(None, TODAY)
    assert not any("avg(CASE" in s for s, _ in f.sql)
    assert not any("AS last_day" in s for s, _ in f.sql)                                        # no SEEN query at all
    assert [p for s, p in f.sql if "AS seen_day" in s] == [[1]]                                  # only the removed id
    f.sql.clear()
    BD.board(None, TODAY)
    assert [p for s, p in f.sql if "AS last_day" in s and "avg(CASE" not in s] == [[1, 4]]


def test_board_stats_count_only_the_issues_group_buckets(fake):
    f = fake(issues=[issue(1, "todo", bucket="technical"), issue(2, "todo", bucket="intent")], stats=[stat(1), stat(2)])
    BD.board(None, TODAY)
    stat_sql = [s for s, _ in f.sql if "avg(CASE" in s]
    assert any("i.bucket IN ('technical')" in s for s in stat_sql)
    assert any("i.bucket IN ('intent', 'suggestion')" in s for s in stat_sql)


LONG = [{"t": 1, "role": "USER", "text": "hello"}, {"t": 2, "role": "ASSISTANT", "text": "hi there"},
        {"t": 3, "role": "USER", "text": "book ``` it ~~~~ now"}, {"t": 4, "role": "ASSISTANT", "text": "the reply"},
        {"t": 5, "role": "USER", "text": "thanks"}]


def test_brief_first_seen_other_chats_more_header_fence_and_reply(fake):
    its = brief_items(60)
    for it in its:
        it["turns"] = "[3]"
        it["day"] = "2026-12-01"
    its[0]["type"], its[0]["bucket"], its[0]["expected_interpretation"] = "wrong_flow", "technical", '{"flow": "hotel"}'
    its[0]["severity"] = "high"
    fake(issues=[issue(1, "todo")], stats=[stat(1, chats=60)], items=its,
         seen=[{"id": 1, "chats": 60, "first_day": "2026-06-01", "last_day": "2026-12-07"}],
         findings={200 + k: LONG for k in range(1, 61)})
    md, _ = BD.agent_brief([1], TODAY)
    assert "first seen 2026-06-01" in md                                  # all time, not the 30-day window
    assert "This issue comes from" in md and "These 1 issues" not in md
    assert md.count("- `chat-") == 50 and "- +5 more" in md               # 60 chats - 5 examples = 55, 50 listed
    assert '{"flow": "hotel"}' in md                                       # wrong_flow shows what the user meant
    assert "[t4] ASSISTANT: the reply" in md                               # the reply right after the flagged user turn
    fence = "~~~~~"                                                        # longer than the ~~~~ inside a line
    assert fence + "\n" in md and md.count(fence) % 2 == 0


def test_brief_header_plural(fake):
    other = dict(brief_items(1)[0], id=900, issue_id=2)
    fake(issues=[issue(1, "todo"), issue(2, "todo")], stats=[stat(1), stat(2)], items=brief_items(1) + [other],
         findings={201: TRANSCRIPT})
    md, found = BD.agent_brief([1, 2], TODAY)
    assert found == 2 and "These 2 issues come from real Bookkr user chats" in md


def test_evidence_reply_only_when_asked():
    from bookr_analyst.friction import investigation as INV
    assert not any("the reply" in ln for ln in INV._evidence(LONG, [3]))
    got = INV._evidence(LONG, [3], 12, with_reply=True)
    assert any("the reply" in ln for ln in got) and len(got) <= 12


def test_excerpt_keeps_every_flagged_turn():
    from bookr_analyst.friction import investigation as INV
    ev = [{"text": f"event {k}"} for k in range(4)]
    tr = [{"t": n, "role": "USER" if n % 2 else "ASSISTANT", "text": f"turn {n}", "events": ev if n % 2 == 0 else []}
          for n in range(1, 12)]
    got = INV._evidence(tr, [5, 9], 12, with_reply=True)
    assert len(got) <= 12
    assert any(ln.startswith("[t5] ") for ln in got) and any(ln.startswith("[t9] ") for ln in got)
    assert any(ln.startswith("[t10] ") for ln in got)                  # the reply to the flagged user turn t9
    assert [ln for ln in got if ln.startswith("[t")] == sorted((ln for ln in got if ln.startswith("[t")),
                                                               key=lambda ln: int(ln[2:ln.index("]")]))
    many = INV._evidence(tr, list(range(1, 12)), 6, with_reply=True)   # more turns than lines: flagged ones win
    assert len(many) == 6 and all(ln.startswith("[t") for ln in many)
