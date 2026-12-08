"""Plain-English issue summaries (friction/gists.py), with a fake connection and a fake Claude."""
from contextlib import contextmanager

import pytest

from bookr_analyst.friction import gists as G


class Res:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows


class Fake:
    def __init__(self, issues, items):
        self.issues, self.items, self.updates, self.since = issues, items, [], None

    def execute(self, sql, params=()):
        if "WHERE s.gist IS NULL" in sql:
            self.since = params[0]
            return Res([dict(i) for i in self.issues if i.get("gist") is None][: params[1]])
        if "FROM items i JOIN findings" in sql:
            return Res([dict(r) for r in self.items if r["issue_id"] in params])
        if sql.startswith("UPDATE issues SET gist"):
            self.updates.append(params)
            for i in self.issues:
                if i["id"] == params[1] and i.get("gist") is None:
                    i["gist"] = params[0]
            return Res([])
        raise AssertionError(sql)


@pytest.fixture
def fake(monkeypatch):
    def make(issues, items=(), answers=()):
        f = Fake(issues, list(items))
        prompts, answers = [], list(answers)

        @contextmanager
        def conn():
            yield f

        def ask(prompt):
            prompts.append(prompt)
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a

        monkeypatch.setattr(G, "conn", conn)
        monkeypatch.setattr(G.J, "ask_json", ask)
        return f, prompts
    return make


def issue(i, **kw):
    return {"id": i, "title": f"t{i}", "theme": "Flights", "description": f"d{i} write to a@b.com", **kw}


def test_writes_masked_gists_for_issues_without_one(fake):
    f, prompts = fake([issue(1), issue(2)],
                      [{"issue_id": 1, "what_went_wrong": "w1", "user_quote": "call me on +91 98765 43210"}],
                      [{"gists": [{"id": 1, "gist": "People asking for flights wait a long time; mail x@y.com"},
                                  {"id": 2, "gist": "Short"}, {"id": 99, "gist": "Not an issue in this batch at all"}]}])
    assert G.write_gists(today_ist="2026-12-09") == 1
    assert f.since == "2026-11-09"                                    # issues seen in the last 30 days
    assert "a@b.com" not in prompts[0] and "98765" not in prompts[0]  # masked before it goes to Claude
    assert "Don't guess causes or suggest fixes" in prompts[0]
    assert f.updates == [("People asking for flights wait a long time; mail [email]", 1)]   # masked when stored


def test_batches_and_a_failed_batch_skips_only_itself(fake, monkeypatch):
    monkeypatch.setattr(G, "BATCH", 2)
    f, prompts = fake([issue(i) for i in range(1, 6)], [],
                      [RuntimeError("bad json"), {"gists": [{"id": 3, "gist": "A plain summary of issue three."}]},
                       {"gists": [{"id": 5, "gist": "A plain summary of issue five."}]}])
    assert G.write_gists(today_ist="2026-12-09") == 2
    assert len(prompts) == 3 and [p[1] for p in f.updates] == [3, 5]


def test_every_batch_failing_is_an_error(fake):
    fake([issue(1)], [], [RuntimeError("no Claude")])
    with pytest.raises(RuntimeError, match="every summary batch failed"):
        G.write_gists(today_ist="2026-12-09")


def test_nothing_to_do_calls_no_one(fake):
    f, prompts = fake([issue(1, gist="already written")])
    assert G.write_gists(today_ist="2026-12-09") == 0 and prompts == []


def test_daily_run_survives_a_failed_summary_pass(monkeypatch):
    from datetime import date
    from bookr_analyst.friction import issues as IS
    for name in ("assign_pending", "generate_brief", "write_rag_pack"):
        monkeypatch.setattr(IS, name, lambda *a, **k: None)
    monkeypatch.setattr(IS.J, "provider", lambda: "api")
    monkeypatch.setattr(G, "write_gists", lambda: 99)
    assert IS.after_daily_run(date(2026, 12, 8)) == {"gists": 0, "gists_skipped": "not on the Claude subscription"}
    monkeypatch.setattr(IS.J, "provider", lambda: "subscription")
    monkeypatch.setattr(G, "write_gists", lambda: (_ for _ in ()).throw(RuntimeError("no Claude")))
    assert IS.after_daily_run(date(2026, 12, 8)) == {"gists": 0, "gists_error": "RuntimeError: no Claude"}
    monkeypatch.setattr(G, "write_gists", lambda: 7)
    assert IS.after_daily_run(date(2026, 12, 8)) == {"gists": 7}


def test_editing_the_text_clears_the_gist(monkeypatch):
    from bookr_analyst.friction import issues as IS
    old = {"id": 4, "title": "t", "description": "d", "status": "open", "bucket": "technical", "owner": "backend"}
    seen = []

    class C:
        def execute(self, sql, params=()):
            seen.append((sql, list(params)))
            return Res([]) if sql.startswith("UPDATE") else type("R", (), {"fetchone": lambda s: old})()

    @contextmanager
    def conn():
        yield C()

    monkeypatch.setattr(IS, "conn", conn)
    monkeypatch.setattr(IS, "issue_detail", lambda iid: {"id": iid})
    IS.update_issue(4, {"description": "new words"}, None)
    upd = next((s, p) for s, p in seen if s.startswith("UPDATE"))
    assert "gist = ?" in upd[0] and None in upd[1]
    seen.clear()
    IS.update_issue(4, {"status_note": "ticket 12"}, None)
    assert "gist" not in next(s for s, _ in seen if s.startswith("UPDATE"))
