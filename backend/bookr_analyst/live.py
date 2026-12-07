"""Live, read-only access to Bookkr's production database (SOURCE_DATABASE_URL).

Every read happens inside `transaction()`: READ ONLY, a statement timeout, always rolled back. Nothing here (or
anywhere that uses it) may run DDL or DML against production. Each page section is read through `section()`, so one
unreadable table blanks only its own tile.
"""
from __future__ import annotations

import threading
import time
import traceback
from contextlib import contextmanager
from typing import Callable, TypeVar

import psycopg
import psycopg_pool
from psycopg_pool import ConnectionPool

from . import db
from .config import settings

T = TypeVar("T")

NUMBERS_TTL_S = 20
EXCLUDED_TTL_S = 600
POOL_MAX = 3
STATEMENT_TIMEOUT = "8s"
_CACHE_MAX_KEYS = 200
_NOT_READABLE = {"42501", "42P01", "42883", "42703", "3F000"}


class LiveUnavailable(RuntimeError):
    """The live database can't be used right now (not configured, or every connection is busy)."""


_pool: ConnectionPool | None = None
_pool_lock = threading.Lock()


def _get_pool() -> ConnectionPool:
    global _pool
    with _pool_lock:
        if _pool is None:
            if not settings.source_database_url:
                raise LiveUnavailable("SOURCE_DATABASE_URL is not set")
            _pool = ConnectionPool(settings.source_database_url, min_size=0, max_size=POOL_MAX, max_idle=120,
                                   timeout=10, kwargs={"cursor_factory": psycopg.ClientCursor},
                                   configure=db.configure, open=True)
        return _pool


@contextmanager
def transaction():
    """One read-only transaction on production with a statement timeout. Always rolled back."""
    pool = _get_pool()
    last_error: Exception | None = None
    for _ in range(2):
        try:
            with pool.connection() as pg:
                try:
                    pg.read_only = True
                    pg.execute(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'")
                except psycopg.OperationalError as e:  # stale pooled connection (Neon dropped it): retry fresh
                    last_error = e
                    pg.close()
                    continue
                try:
                    yield db.Con(pg)
                finally:
                    if not pg.closed:
                        pg.rollback()
                return
        except psycopg_pool.PoolTimeout:
            raise LiveUnavailable("Bookkr's database is busy, try again in a moment") from None
    raise last_error  # type: ignore[misc]


def section(con, name: str, read: Callable[[], T], errors: dict[str, str]) -> T | None:
    """Run `read` inside a savepoint. On failure roll back to it, note a plain reason in `errors[name]`, return None."""
    con.execute("SAVEPOINT live_section")
    try:
        value = read()
    except Exception as e:  # noqa: BLE001 - any failure blanks only this section
        con.execute("ROLLBACK TO SAVEPOINT live_section")
        sqlstate = getattr(e, "sqlstate", None)
        if sqlstate in _NOT_READABLE:
            errors[name] = "Not readable yet: Bookkr's database is missing a table, column or permission this needs."
        elif isinstance(e, psycopg.errors.QueryCanceled):
            errors[name] = "Took too long to read (over 8 s)."
        else:
            errors[name] = f"Couldn't read this ({sqlstate or type(e).__name__}). The server log has details."
            traceback.print_exc()
        return None
    con.execute("RELEASE SAVEPOINT live_section")
    return value


_cache: dict[str, tuple[float, object]] = {}
_cache_lock = threading.Lock()


def _cache_get(key: str):
    with _cache_lock:
        hit = _cache.get(key)
        return hit[1] if hit and hit[0] > time.monotonic() else None


def _cache_put(key: str, ttl_s: float, value) -> None:
    with _cache_lock:
        _cache[key] = (time.monotonic() + ttl_s, value)
        if len(_cache) > _CACHE_MAX_KEYS:
            del _cache[min(_cache, key=lambda k: _cache[k][0])]


def cached(key: str, ttl_s: float, compute: Callable[[], T]) -> T:
    hit = _cache_get(key)
    if hit is not None:
        return hit  # type: ignore[return-value]
    value = compute()
    _cache_put(key, ttl_s, value)
    return value


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def _env_ids() -> tuple[str, ...]:
    return settings.internal_user_ids


def _ids_for_emails(con) -> list[str]:
    if not settings.ops_excluded_emails:
        return []
    return [r[0] for r in con.execute("SELECT user_id FROM ops.user_ids_for_emails($emails::text[])",
                                      {"emails": list(settings.ops_excluded_emails)}).fetchall()]


def _ids_for_domains(con) -> list[str]:
    if not settings.internal_email_domains:
        return []
    return [r[0] for r in con.execute(
        'SELECT id FROM "User" WHERE lower(split_part(email, \'@\', 2)) = ANY($domains::text[])',
        {"domains": list(settings.internal_email_domains)}).fetchall()]


def excluded(con, errors: dict[str, str]) -> dict:
    """Team and test accounts left out of every number: {"ids": [...], "accounts": n}. Always a list, never NULL.

    Only a fully successful result is cached; a partial one (a lookup failed) is returned but retried next time.
    """
    hit = _cache_get("excluded")
    if hit is not None:
        return hit
    failed: dict[str, str] = {}
    ids = set(_env_ids())
    ids.update(section(con, "excluded_emails", lambda: _ids_for_emails(con), failed) or [])
    ids.update(section(con, "excluded_domains", lambda: _ids_for_domains(con), failed) or [])
    errors.update(failed)
    out = {"ids": sorted(ids), "accounts": len(ids)}
    if not failed:
        _cache_put("excluded", EXCLUDED_TTL_S, out)
    return out


def not_excluded(column: str) -> str:
    return f"NOT ({column} = ANY($excluded::text[]))"


def in_window(column: str = '"createdAt"') -> str:
    return f"{column} >= $start AND {column} < $end"
