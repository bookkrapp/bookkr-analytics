"""GET /api/live-check: the phase 0 production check (scripts/check_live.py), run on the server behind the login.

Read-only and catalog-only: it reports tables, columns, grants, `ops` objects and JSON key names, never row values.
`?readers=1` also times the Home readers. Plain markdown, the same report the script prints.
"""
from __future__ import annotations

import importlib.util
from functools import lru_cache

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse

from . import live
from .config import PROJECT_ROOT

router = APIRouter(prefix="/api")


@lru_cache(maxsize=1)
def _check_live():
    spec = importlib.util.spec_from_file_location("check_live", PROJECT_ROOT / "backend" / "scripts" / "check_live.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


@router.get("/live-check", response_class=PlainTextResponse)
def live_check(readers: bool = False):
    mod = _check_live()
    try:
        with live.transaction() as con:
            text = mod.render(mod.build_report(con))
        if readers:
            with live.transaction() as con:
                text += "\n\n" + mod.run_readers(con)[0]
    except live.LiveUnavailable as e:
        raise HTTPException(503, str(e)) from None
    return text
