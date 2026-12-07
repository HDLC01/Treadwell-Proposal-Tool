"""Gmail follow-up drafts: the routes. The rules are bd/gmail_drafts.py's; Google is bd/gmail.py.

    GET   /api/bd/gmail                                 salesperson, admin (can.send): my connection
    POST  /api/bd/gmail/connect                         salesperson, admin: {return_to?} -> {url}
    GET   /api/bd/gmail/callback                        Google's redirect: a signed state, no sign-in
    POST  /api/bd/gmail/disconnect                      salesperson, admin
    POST  /api/bd/interactions/{id}/gmail-draft/preview salesperson, admin: Claude's subject and body
    POST  /api/bd/interactions/{id}/gmail-draft         salesperson, admin: save it in my Gmail drafts

The callback is the one route here with no sign-in: Google sends the browser back to it, which cannot
carry the app's Authorization header. main._AUTH_PUBLIC_GET_PATHS opens it for GET only; the signed,
single-use, 10-minute state is its door, and it answers only with a redirect to a same-origin /bd/ page.
"""
from __future__ import annotations

from typing import Any

from fastapi import Body, Depends, Request
from fastapi.responses import RedirectResponse

from .. import auth, db, errors, web
from .. import gmail_drafts as gd
from ..paging import json_object, path_id

router = web.make_router()

CALLER = auth.require_role("salesperson")
CALLBACK_PATH = gd.CALLBACK_PATH


@router.get("/api/bd/gmail")
def gmail_status(user: dict = Depends(CALLER)):
    with db.connect() as conn:
        return {"ok": True, "gmail": gd.status(conn, user["id"])}


@router.post("/api/bd/gmail/connect")
def gmail_connect(request: Request, body: Any = Body(None), user: dict = Depends(CALLER)):
    body = json_object(body)
    back = gd.clean_return_to(body.get("return_to"))
    if back is None:
        raise errors.bad_request("Some fields need fixing.", {"return_to": gd.BAD_RETURN})
    gd.require_setup()
    redirect = gd.redirect_uri(request.headers, request.url.scheme)
    return {"ok": True, "url": gd.start_connect(user, back, redirect)}


@router.get(CALLBACK_PATH)
def gmail_callback(request: Request):
    return RedirectResponse(gd.finish_connect(request.query_params), status_code=303)


@router.post("/api/bd/gmail/disconnect")
def gmail_disconnect(user: dict = Depends(CALLER)):
    return {"ok": True, "gmail": gd.disconnect(user)}


@router.post("/api/bd/interactions/{id}/gmail-draft/preview")
def gmail_draft_preview(id: str, user: dict = Depends(CALLER)):
    iid = path_id(id, gd.NO_CALL)
    return {"ok": True, "email": gd.preview(user, iid)}


@router.post("/api/bd/interactions/{id}/gmail-draft")
def gmail_draft_save(id: str, body: Any = Body(None), user: dict = Depends(CALLER)):
    iid = path_id(id, gd.NO_CALL)
    body = json_object(body)
    return dict({"ok": True}, **gd.save(user, iid, body.get("subject"), body.get("body")))
