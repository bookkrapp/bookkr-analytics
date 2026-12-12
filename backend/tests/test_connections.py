"""Every Postgres connection notices a dead server within about a minute instead of hanging (the live pool: test_live)."""
from __future__ import annotations

import contextlib
import types

import psycopg
import pytest

from bookr_analyst import db, sync


class Stop(Exception):
    pass


@pytest.fixture
def connect(monkeypatch):
    """psycopg.connect, recording its keyword arguments and stopping there."""
    seen = {}

    def fake(url, **kw):
        seen.update(kw)
        raise Stop

    monkeypatch.setattr(psycopg, "connect", fake)
    return seen


def test_keepalives_fail_a_dead_connection_within_a_minute():
    k = db.KEEPALIVE
    assert k["keepalives"] == 1 and k["keepalives_idle"] + k["keepalives_interval"] * k["keepalives_count"] <= 60
    assert db.KEEPALIVE.items() <= db.CONNECT_KWARGS.items()


def test_dedicated_analyst_connection(monkeypatch, connect):
    monkeypatch.setattr(db, "database_url", lambda: "postgresql://x/y")
    with pytest.raises(Stop):
        db.open_connection()
    assert connect == db.CONNECT_KWARGS


def test_analyst_pool(monkeypatch):
    made = {}
    monkeypatch.setattr(db, "ConnectionPool", lambda url, **kw: made.update(kw))
    monkeypatch.setattr(db, "_pool", None)
    monkeypatch.setattr(db, "database_url", lambda: "postgresql://x/y")
    db._get_pool()
    assert made["kwargs"] is db.CONNECT_KWARGS


def test_sync_source_connection(monkeypatch, connect):
    monkeypatch.setattr(sync, "settings", types.SimpleNamespace(source_database_url="postgresql://x/y"))
    monkeypatch.setattr(sync, "open_connection", lambda: contextlib.nullcontext(object()))
    monkeypatch.setattr(sync, "begin_build", lambda tgt: None)
    with pytest.raises(Stop):
        sync.run_sync()
    assert db.KEEPALIVE.items() <= connect.items()
