"""The No-answer email: the routes (#990, spec #988). The rules are bd/no_answer.py's; Gmail is bd/gmail_drafts.py's.

    POST  /api/bd/no-answer-emails/preview   salesperson, admin: Claude's words for the company's due email
    POST  /api/bd/no-answer-emails           salesperson, admin: save it in my Gmail drafts (never sent)

Both take {contact_id}: any person at the company (This Week's row, the contact page). The email is the one
due for that company, To the person whose Unanswered try reached the count, and only that person's OWNER
may preview or save it (403 otherwise, naming whose it is): a Gmail connection is per person, so anyone
else's save would land in the wrong Gmail. The role check is the Gmail drafts' (salesperson, admin).
"""
from __future__ import annotations

from typing import Any

from fastapi import Body, Depends

from .. import auth, web
from .. import no_answer as na
from ..paging import json_object

router = web.make_router()

CALLER = auth.require_role("salesperson")


@router.post("/api/bd/no-answer-emails/preview")
def no_answer_preview(body: Any = Body(None), user: dict = Depends(CALLER)):
    cid = na.contact_id_of(json_object(body))
    return {"ok": True, "email": na.preview(user, cid)}


@router.post("/api/bd/no-answer-emails")
def no_answer_save(body: Any = Body(None), user: dict = Depends(CALLER)):
    body = json_object(body)
    cid = na.contact_id_of(body)
    return dict({"ok": True}, **na.save(user, cid, body.get("subject"), body.get("body")))
