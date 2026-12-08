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

    def __init__(self, issues=(), stats=(), seen=None, items=(), findings=None):
        self.issues, self.stats = list(issues), list(stats)
        self.seen = seen if seen is not None else [{"id": s["id"], "chats": s["chats"], "last_day": s["last_day"]} for s in stats]
        self.items, self.findings = list(items), findings or {}
        self.sql = []

    def execute(self, sql, params=()):
        self.sql.append((sql, list(params)))
        if sql.lstrip().startswith("UPDATE"):
            return Cur(rowcount=len([p for p in params if isinstance(p, int)]))
        if "avg(CASE" in sql:
            return Cur(self.stats)
        if "AS last_day" in sql and "GROUP BY" in sql:
            return Cur(self.seen)
        if "count(*) FROM items" in sql:
            return Cur([{"n": 0}])
        if "FROM issues WHERE id IN" in sql:
            return Cur([i for i in self.issues if i["id"] in params])
        if "FROM issues WHERE merged_into IS NULL" in sql:
            return Cur(self.issues)
        if "FROM items i JOIN findings f" in sql:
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
    """A tiny stateful stand-in for the items and issues tables."""

    def __init__(self, items, issues):
        self.items = {i["id"]: dict(i) for i in items}
        self.issues = {i["id"]: dict(i) for i in issues}

    def execute(self, sql, params=()):
        if "FROM items WHERE type IN" in sql:
            return Cur([dict(i) for i in self.items.values() if i["type"] in params])
        if sql.startswith("UPDATE items SET bucket"):
            bucket, lane, iid = params
            self.items[iid].update(bucket=bucket, fix_lane=lane)
            return Cur(rowcount=1)
        if "FROM items WHERE issue_id = ? GROUP BY bucket" in sql:
            counts = {}
            for i in self.items.values():
                if i["issue_id"] == params[0]:
                    counts[i["bucket"]] = counts.get(i["bucket"], 0) + 1
            return Cur([{"bucket": b, "n": n} for b, n in counts.items()])
        if "FROM issues WHERE id = ?" in sql:
            return Cur([self.issues[params[0]]])
        if sql.startswith("UPDATE issues SET bucket"):
            bucket, lane, iid = params
            self.issues[iid].update(bucket=bucket, fix_lane=lane)
            return Cur(rowcount=1)
        raise AssertionError(sql)


def item(iid, type_, bucket, issue_id=1):
    return {"id": iid, "type": type_, "bucket": bucket, "owner": "unified_chat_route", "served_model": None,
            "lesson_is_rule": 0, "issue_id": issue_id, "fix_lane": "rag"}


def test_resort_moves_fixed_type_items_and_issue_majority():
    c = ResortConn([item(1, "wrong_flow", "intent"), item(2, "wrong_flow", "intent"), item(3, "missed_info", "intent")],
                   [{"id": 1, "bucket": "intent", "owner": "unified_chat_route"}])
    assert store.resort_buckets(c) == {"items": 2, "issues": 1}
    assert [c.items[i]["bucket"] for i in (1, 2, 3)] == ["technical", "technical", "intent"]
    assert c.items[1]["fix_lane"] == "engineering"
    assert c.issues[1]["bucket"] == "technical" and c.issues[1]["fix_lane"] == "engineering"
    assert store.resort_buckets(c) == {"items": 0, "issues": 0}      # idempotent


def test_resort_leaves_cross_bucket_types():
    c = ResortConn([item(1, "user_frustration", "suggestion"), item(2, "other", "intent")],
                   [{"id": 1, "bucket": "suggestion", "owner": "unknown"}])
    assert store.resort_buckets(c) == {"items": 0, "issues": 0}
    assert c.items[1]["bucket"] == "suggestion" and c.issues[1]["bucket"] == "suggestion"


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
    assert "Don't propose fixes" in md and "These 1 issues come from real Bookkr user chats" in md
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
