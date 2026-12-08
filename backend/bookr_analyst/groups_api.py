"""Groups, read live from Bookkr's production database (spec §5.9).

    GET /api/groups        numbers (compared), conversion, a page of groups formed in the range
    GET /api/groups/{id}   one group: members, invites by channel, bookings

Team and test accounts' groups are left out of the page; a group opened by id is shown whoever made it. Only roles
and the first 8 characters of an id are shown for people: no names, emails or message text."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query

from . import live, live_page
from .readers.chat import read_bookings, read_chat
from .readers.groups import (LIST_LIMIT, conversion, read_group, read_group_numbers, read_groups, read_invites,
                             read_members)

router = APIRouter(prefix="/api")
Stage = Literal["formed", "planned", "searched", "booked"]


@router.get("/groups")
def groups(range: str | None = None, compare: str | None = None, frm: str | None = Query(None, alias="from"), to: str | None = None,
           stage: Stage | None = None, offset: int = Query(0, ge=0)):
    now = live_page.utcnow()
    r = live_page.range_or_400(range, frm, to, now, compare)

    def compute():  # the whole range, once: a stage or a page is then picked from it without reading again
        errors: dict[str, str] = {}
        ids = live.excluded_ids(errors)
        out, read_errors = live_page.compared(
            r, ids, {"numbers": read_group_numbers},
            {"groups": lambda con: read_groups(con, r.start, r.end, ids)})
        errors.update(read_errors)
        return {"range": live_page.range_info(r), "read_at": live_page.iso(now), "excluded_accounts": len(ids),
                "numbers": out["numbers"], "groups": out["groups"], "errors": errors}

    whole = live_page.respond(f"groups {r.key}", f"groups:{r.key}", compute)
    rows = whole["groups"]  # None when it couldn't be read: conversion and list are blank, errors["groups"] says why
    shown = None if rows is None else [g for g in rows if stage is None or g["stage"] == stage]
    return {**{k: v for k, v in whole.items() if k != "groups"},
            "conversion": None if rows is None else conversion(rows),
            "list": None if shown is None else shown[offset:offset + LIST_LIMIT],
            "total": None if shown is None else len(shown), "offset": offset, "limit": LIST_LIMIT}


@router.get("/groups/{group_id}")
def group_detail(group_id: str):
    def compute():
        out, errors = live_page.read_parallel(
            {"group": lambda con: read_group(con, group_id), "chat": lambda con: read_chat(con, group_id)},
            {"members": lambda con: read_members(con, group_id), "invites": lambda con: read_invites(con, group_id),
             "bookings": lambda con: read_bookings(con, group_id)})
        if out["group"] is None and "group" not in errors:
            raise HTTPException(404, "No such group")
        chat = out["chat"] or {}
        return {"group": out["group"] and {**out["group"], "created_at": chat.get("created_at"),
                                           "creator": chat.get("user")},
                "members": out["members"], "invites": out["invites"], "bookings": out["bookings"], "errors": errors}

    return live_page.respond("groups detail", f"groups:{group_id}", compute)
