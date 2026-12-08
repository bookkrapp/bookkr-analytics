"""What every live page endpoint does: parse the range (400 on a bad one), read its sections in read-only
transactions (live.py), compare the current window with the previous one, cache the answer for 20 s, and turn an
unusable database into 503.

Each statement pays a round trip to production (~100 ms from India), so independent reads run at the same time, each
in a transaction of its own; the pool holds three connections, as on the Bookkr Ops board.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Callable, TypeVar

from fastapi import HTTPException

from . import live
from .ranges import Range, RangeError, compare_numbers, parse_range

T = TypeVar("T")
WindowReader = Callable[..., dict]  # (con, start, end, excluded ids) -> numbers


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def iso(dt: datetime) -> str:
    """A naive-UTC time as `2026-12-08T06:30:00Z`."""
    return dt.isoformat(timespec="seconds") + "Z"


def range_or_400(range_: str | None, frm: str | None, to: str | None, now: datetime,
                 compare: str | None = None) -> Range:
    try:
        return parse_range(range_, frm, to, now, compare)
    except RangeError as e:
        raise HTTPException(400, str(e)) from None


def range_info(r: Range) -> dict:
    """The range as Home returns it: preset, labels, and the dates of a custom range."""
    custom = r.preset == "custom"
    return {"preset": r.preset, "label": r.label, "previous_label": r.previous_label,
            "compare": r.compare,
            "from": r.key.split(":")[1] if custom else None, "to": r.key.split(":")[2] if custom else None}


def read(name_readers: dict[str, Callable[[object], T]]) -> tuple[dict[str, T | None], dict[str, str]]:
    """One read-only transaction, one live.section per reader, in order: `({name: value or None}, errors)`."""
    errors: dict[str, str] = {}
    with live.transaction() as con:
        out = {name: live.section(con, name, lambda fn=fn: fn(con), errors)
               for name, fn in name_readers.items()}
    return out, errors


def read_parallel(*groups: dict[str, Callable[[object], T]]) -> tuple[dict[str, T | None], dict[str, str]]:
    """Each group read() in a transaction of its own, all at the same time; the results and errors merged."""
    out: dict[str, T | None] = {}
    errors: dict[str, str] = {}
    with ThreadPoolExecutor(max_workers=len(groups)) as pool:
        for values, failed in pool.map(read, groups):
            out.update(values)
            errors.update(failed)
    return out, errors


def compared(r: Range, ids: list[str], readers: dict[str, WindowReader],
             current_only: dict[str, Callable[[object], T]] | None = None) -> tuple[dict, dict[str, str]]:
    """Every reader for the current and the previous window, the two windows read at the same time (a transaction
    each): `({name: compare_numbers(current, previous) or None}, errors)`. A section that failed in the current window
    is None; one that failed only in the previous window keeps its values without a change, and its error is still
    reported. `current_only` readers (`con -> value`) don't depend on the window: they are shared out between the two
    transactions (after the window readers) so neither connection does all the extra work, and they come back as they
    are. A page needs two connections, not three."""
    current_only = current_only or {}
    names = list(current_only)
    on_prev = {n: current_only[n] for n in names[0::2]}  # the first, third, … on the previous window's connection
    on_cur = {n: current_only[n] for n in names[1::2]}

    def window(start, end, extra):
        return read({**{name: (lambda con, f=f: f(con, start, end, ids)) for name, f in readers.items()}, **extra})

    with ThreadPoolExecutor(max_workers=2) as pool:
        cur_job = pool.submit(window, r.start, r.end, on_cur)
        prev_job = pool.submit(window, r.prev_start, r.prev_end, on_prev)
        (cur, errors), (prev, prev_errors) = cur_job.result(), prev_job.result()
    for name, message in prev_errors.items():
        errors.setdefault(name, message)
    out = {name: None if cur[name] is None else compare_numbers(cur[name], prev[name], r.reached_of) for name in readers}
    extra = {**{n: prev[n] for n in on_prev}, **{n: cur[n] for n in on_cur}}
    return {**out, **{name: extra[name] for name in names}}, errors


def respond(label: str, key: str, compute: Callable[[], T], ttl_s: float = live.NUMBERS_TTL_S) -> T:
    """`compute()` cached for `ttl_s` (20 s) under `key`, its time logged under `label` (no ids in the log); 503 when
    Bookkr's database can't be used. An answer with errors in it is kept for 20 s at most, so a section that failed
    once isn't stuck for a longer `ttl_s`."""
    hit = live._cache_get(key)
    if hit is not None:
        return hit
    t0 = time.monotonic()
    try:
        out = compute()
    except live.LiveUnavailable as e:
        raise HTTPException(503, str(e)) from None
    print(f"{label} {round((time.monotonic() - t0) * 1000)} ms", flush=True)
    failed = isinstance(out, dict) and out.get("errors")
    live._cache_put(key, min(ttl_s, live.NUMBERS_TTL_S) if failed else ttl_s, out)
    return out
