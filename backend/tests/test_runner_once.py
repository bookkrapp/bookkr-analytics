"""A chat is judged once: a run skips the chats Claude looked at before and records the ones it judged (fakes only)."""
from contextlib import contextmanager
from datetime import date

from bookr_analyst.friction import runner

DAY = date(2026, 12, 8)


class Cur:
    def __init__(self, rows=()):
        self.rows = list(rows)

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def __iter__(self):
        return iter(self.rows)


class FakeConn:
    def __init__(self, judged_before=()):
        self.judged_before, self.sql, self.many = list(judged_before), [], []

    def executemany(self, sql, seq):
        self.many.append((sql, list(seq)))

    def execute(self, sql, params=()):
        self.sql.append((sql, list(params)))
        if "FROM analysed_chats" in sql:
            return Cur([(s,) for s in self.judged_before if s in params])
        return Cur()


def _bundle(sid):
    return {"facts": {"session_id": sid, "user_id": "u", "title": "t", "current_flow": None, "created_local": None,
                      "n_user_msgs": 3, "stage": None}, "turns": []}


def _setup(monkeypatch, fake, fail=()):
    @contextmanager
    def conn():
        yield fake
    judged = []

    def judge(client, system, transcript, signals, facts):
        judged.append(facts["session_id"])
        if facts["session_id"] in fail:
            raise RuntimeError("no answer")
        return {"has_friction": False, "items": [], "summary": "",
                "_usage": {"input_tokens": 1, "output_tokens": 1, "cost_usd": 0.0}}
    cfg = {"thresholds": {"judge_min_score": 1, "flag_min_score": 99},
           "llm": {"max_sessions_per_run": 2, "max_known_false_positives_in_prompt": 0, "concurrency": 1,
                   "subscription_concurrency": 1}}
    monkeypatch.setattr(runner, "conn", conn)
    monkeypatch.setattr(runner, "load_day", lambda day, **k: [_bundle(s) for s in ("a", "b", "c", "d")])
    monkeypatch.setattr(runner, "render_for_llm", lambda turns: "")
    monkeypatch.setattr(runner.S, "config", lambda: cfg)
    monkeypatch.setattr(runner.S, "reload_config", lambda: None)
    monkeypatch.setattr(runner.S, "compute", lambda b: [])
    # every chat scores the same, so the cap of 2 judged chats takes them in order and leaves d for a later run
    monkeypatch.setattr(runner.S, "score", lambda signals: 1)
    monkeypatch.setattr(runner.J, "build_system", lambda fps: "")
    monkeypatch.setattr(runner.J, "make_client", lambda: None)
    monkeypatch.setattr(runner.J, "provider", lambda: "subscription")
    monkeypatch.setattr(runner.J, "judge", judge)
    monkeypatch.setattr(runner, "_progress", lambda *a, **k: None)
    return judged


def _recorded(fake):
    sql, rows = next((s, r) for s, r in fake.many if s.startswith("INSERT INTO analysed_chats"))
    assert "ON CONFLICT (session_id) DO NOTHING" in sql
    return rows


def test_chats_judged_before_are_skipped_and_the_judged_ones_recorded(monkeypatch):
    fake = FakeConn(judged_before=["a"])
    judged = _setup(monkeypatch, fake, fail={"c"})
    out = runner.run_day(DAY, use_llm=True, run_id=7)
    assert "a" not in judged and out["skipped_reviewed"] == 1
    assert sorted(judged) == ["b", "c"]                         # the cap of 2: d is not judged
    (row,) = _recorded(fake)                                     # c failed and d was over the cap: both left open
    assert row[:3] == ("b", "2026-12-08", 7)
    # chats with a finding from an earlier llm run count as judged too (runs from before analysed_chats)
    union = next(s for s, _ in fake.sql if "FROM analysed_chats" in s)
    assert "JOIN runs r ON r.id = f.run_id" in union and "r.mode = 'llm'" in union
    # ...but only Claude's own findings: the rules fallback written after a failed call does not count as judged
    assert "f.source = 'llm'" in union
    assert out["judge_errors"] == 1                              # c's call failed: the job judges it again later


def test_a_rules_run_records_nothing(monkeypatch):
    fake = FakeConn()
    _setup(monkeypatch, fake)
    runner.run_day(DAY, use_llm=False, run_id=8)
    assert not fake.many


def test_chats_asked_for_by_id_are_judged_again(monkeypatch):
    fake = FakeConn(judged_before=["a"])
    judged = _setup(monkeypatch, fake)
    runner.run_day(DAY, use_llm=True, run_id=9, session_ids=["a"])
    assert "a" in judged and not any("FROM analysed_chats" in s for s, _ in fake.sql)
