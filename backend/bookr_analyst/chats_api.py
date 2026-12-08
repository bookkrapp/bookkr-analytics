"""The live Chats section: GET /api/chats (the Conversations list) and GET /api/chats/{id} (the chat view, spec
§5.14), read live from Bookkr's production database. Team and test accounts are left out of the list; a chat opened by
id is shown whoever made it. Text and cards are masked in readers/chat.py."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query

from . import live, live_page
from .readers.chat import LIST_LIMIT, read_bookings, read_chat, read_chat_list, read_llm, read_messages, read_searches

router = APIRouter(prefix="/api")

Flag = Literal["any", "yes", "no"]


@router.get("/chats")
def chat_list(range: str | None = None, frm: str | None = Query(None, alias="from"), to: str | None = None,
              booked: Flag = "any", group: Flag = "any", offset: int = Query(0, ge=0)):
    now = live_page.utcnow()
    r = live_page.range_or_400(range, frm, to, now)

    def compute():
        errors: dict[str, str] = {}
        ids = live.excluded_ids(errors)
        out, read_errors = live_page.read(
            {"list": lambda con: read_chat_list(con, r.start, r.end, ids, booked, group, offset)})
        errors.update(read_errors)
        page = out["list"]
        return {"rows": page and page["rows"], "total": page and page["total"], "offset": offset, "limit": LIST_LIMIT,
                "errors": errors}

    key = f"{r.key}:{booked}:{group}:{offset}"
    return live_page.respond(f"chats list {key}", f"chats:list:{key}", compute)


@router.get("/chats/{chat_id}")
def chat_detail(chat_id: str):
    def bind(read):
        return lambda con: read(con, chat_id)

    def compute():
        out, errors = live_page.read_parallel(
            {"chat": bind(read_chat), "messages": bind(read_messages)},
            {"searches": bind(read_searches), "bookings": bind(read_bookings)},
            {"llm": bind(read_llm)})
        if out["chat"] is None and "chat" not in errors:
            raise HTTPException(404, "No such chat")
        return {"chat": out["chat"], "messages": out["messages"], "searches": out["searches"],
                "bookings": out["bookings"], "llm": out["llm"], "errors": errors}

    return live_page.respond("chats detail", f"chats:{chat_id}", compute)
