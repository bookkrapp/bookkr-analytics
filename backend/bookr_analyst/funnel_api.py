"""Funnel, read live from Bookkr's production database (spec §5.8): where chats convert or stall.

    GET /api/funnel                 headline (compared with the previous window), stages and journeys; `journey`
                                    narrows the stages
    GET /api/funnel/part?name=      a section loaded when opened: effort (compared; `journey` applies), planning,
                                    checkout. Cached 5 minutes; an answer with an error, 20 s.
    GET /api/funnel/stage           one page of the chats whose furthest stage is `stage` (rows as /api/chats)
    GET /api/funnel/checkout        one page of the checkout attempts whose last step was `step`

Chats belong to the window they were created in; team and test accounts are left out (live.excluded_ids). The stages
and journeys come from one grid of chats by journey and stage, read once per range, so changing the journey filter
reads nothing again.
"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Query

from . import live, live_page
from .readers.chat import LIST_LIMIT
from .readers.funnel import (CHECKOUT_PRODUCTS, JOURNEYS, STAGE_LABELS, journeys_from, read_checkout,
                             read_checkout_attempts, read_effort, read_grid, read_headline, read_planning,
                             read_stage_list, stages_from)

router = APIRouter(prefix="/api")

Journey = Literal[JOURNEYS]
Part = Literal["effort", "planning", "checkout"]
Product = Literal[CHECKOUT_PRODUCTS]
PART_TTL_S = 300


@router.get("/funnel")
def funnel(range: str | None = None, compare: str | None = None, frm: str | None = Query(None, alias="from"), to: str | None = None,
           journey: Journey | None = None):
    now = live_page.utcnow()
    r = live_page.range_or_400(range, frm, to, now, compare)

    def compute():
        errors: dict[str, str] = {}
        ids = live.excluded_ids(errors)
        out, read_errors = live_page.compared(
            r, ids, {"headline": read_headline}, {"grid": lambda con: read_grid(con, r.start, r.end, ids)})
        errors.update(read_errors)
        return {"range": live_page.range_info(r), "read_at": live_page.iso(now), "excluded_accounts": len(ids),
                "headline": out["headline"], "grid": out["grid"], "errors": errors}

    page = live_page.respond(f"funnel {r.key}", f"funnel:{r.key}", compute)
    grid, errors = page["grid"], dict(page["errors"])
    if "grid" in errors:  # the stages and the journeys are both read from the grid
        errors["stages"] = errors["journeys"] = errors.pop("grid")
    return {**{k: v for k, v in page.items() if k != "grid"}, "journey": journey, "errors": errors,
            "stages": None if grid is None else stages_from(grid, journey),
            "journeys": None if grid is None else journeys_from(grid)}


@router.get("/funnel/part")
def funnel_part(name: Part, range: str | None = None, compare: str | None = None, frm: str | None = Query(None, alias="from"),
                to: str | None = None, journey: Journey | None = None):
    now = live_page.utcnow()
    r = live_page.range_or_400(range, frm, to, now, compare)
    journey = journey if name == "effort" else None  # the journey filter applies to the effort section only

    def compute():
        errors: dict[str, str] = {}
        ids = live.excluded_ids(errors)
        if name == "effort":
            out, read_errors = live_page.compared(
                r, ids, {name: lambda con, start, end, x: read_effort(con, start, end, x, journey)})
        else:
            reader = read_planning if name == "planning" else read_checkout
            out, read_errors = live_page.read({name: lambda con: reader(con, r.start, r.end, ids)})
        errors.update(read_errors)
        return {"range": live_page.range_info(r), "read_at": live_page.iso(now), "excluded_accounts": len(ids),
                "name": name, "journey": journey, "data": out[name], "errors": errors}

    key = f"{r.key}:{name}:{journey or ''}"
    return live_page.respond(f"funnel part {key}", f"funnel:part:{key}", compute, ttl_s=PART_TTL_S)


@router.get("/funnel/stage")
def funnel_stage(stage: int = Query(..., ge=min(STAGE_LABELS), le=max(STAGE_LABELS)), range: str | None = None, compare: str | None = None,
                 frm: str | None = Query(None, alias="from"), to: str | None = None, journey: Journey | None = None,
                 offset: int = Query(0, ge=0)):
    now = live_page.utcnow()
    r = live_page.range_or_400(range, frm, to, now, compare)

    def compute():
        errors: dict[str, str] = {}
        ids = live.excluded_ids(errors)
        out, read_errors = live_page.read(
            {"list": lambda con: read_stage_list(con, r.start, r.end, ids, stage, journey, offset)})
        errors.update(read_errors)
        page = out["list"]
        return {"stage": stage, "label": STAGE_LABELS[stage], "journey": journey, "rows": page and page["rows"],
                "total": page and page["total"], "offset": offset, "limit": LIST_LIMIT, "errors": errors}

    key = f"{r.key}:{stage}:{journey or ''}:{offset}"
    return live_page.respond(f"funnel stage {key}", f"funnel:stage:{key}", compute)


@router.get("/funnel/checkout")
def funnel_checkout(product: Product = "flight", step: str | None = Query(None, pattern=r"^[A-Za-z0-9_-]{1,60}$"),
                    range: str | None = None, compare: str | None = None, frm: str | None = Query(None, alias="from"), to: str | None = None,
                    offset: int = Query(0, ge=0)):
    now = live_page.utcnow()
    r = live_page.range_or_400(range, frm, to, now, compare)

    def compute():
        errors: dict[str, str] = {}
        ids = live.excluded_ids(errors)
        out, read_errors = live_page.read(
            {"list": lambda con: read_checkout_attempts(con, r.start, r.end, ids, product, step, offset)})
        errors.update(read_errors)
        page = out["list"]
        return {"product": product, "step": step, "rows": page and page["rows"], "total": page and page["total"],
                "offset": offset, "limit": LIST_LIMIT, "errors": errors}

    key = f"{r.key}:{product}:{step or ''}:{offset}"
    return live_page.respond(f"funnel checkout {key}", f"funnel:checkout:{key}", compute)
