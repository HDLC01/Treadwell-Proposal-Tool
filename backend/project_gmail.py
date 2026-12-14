"""The Gmail button on a Project's Follow-up tab (Direct Projects and GC Projects, #956, spec #955).

    GET   /api/gmail              my Gmail connection: {available, connected, email, connected_at,
                                  message, dropped}
    POST  /api/gmail/connect      {return_to} -> {url}: Google's consent page
    POST  /api/gmail/disconnect   end my connection (here and in the BD CRM alike)

ONE CONNECTION PER PERSON. The connection is the one the BD CRM uses (bd/gmail_drafts.py), found by
the person's sign-in email: a BD salesperson who connected in the BD CRM is connected here, and a
person who connects here is connected in the BD CRM too. BD's own role rules do not change: drafting
inside the BD CRM still needs a BD salesperson or admin login (bd/routers/gmail.py).

THE DOOR IS THE TOOL'S SIGN-IN ONLY. These routes live outside /api/bd/, so the BD switch, the BD role
and a BD login play no part: anybody the tool's gate lets in (main._auth_gate, then the nav gate's
paused-account check) may connect their own Gmail. Each route acts only on the caller's own
connection, keyed by the email the gate verified.

WHAT THE FEATURE STILL NEEDS. The connections live in BD's part of the database, so a server needs
BD's database login (BD_DATABASE_URL) and BD's Gmail settings (BD_GMAIL_*). Without either, the status
is "Gmail drafts are not set up on this server yet." and nothing is asked of Google or the database.
BD's pool rules apply (about 8 requests at once, then "busy"), and so does its "migrations behind"
check: a database without migration 017 answers 503 rather than a database error.

Google comes back to BD's callback, /api/bd/gmail/callback (registered with Google; it answers with
the BD switch off), which sends the browser to the board's Follow-up tab with ?gmail=<result>.

Answers use BD's envelope ({"ok": false, "error", "message", "fields"?}) and are never cached: the
route class is BD's (bd/web.BDRoute). No token, code or key is ever returned or logged.
"""
from __future__ import annotations

from typing import Any

from fastapi import Body, Request

from bd import auth as bd_auth
from bd import db as bd_db
from bd import errors as bd_errors
from bd import gmail_drafts as gd
from bd import ledger as bd_ledger
from bd import web as bd_web
from bd.paging import json_object

router = bd_web.make_router()

STATUS_PATH = "/api/gmail"
CONNECT_PATH = "/api/gmail/connect"
DISCONNECT_PATH = "/api/gmail/disconnect"


def _me(request: Request) -> str:
    """The caller's sign-in email, as the gate verified it."""
    return gd.person_email(bd_auth.signed_in_identity(request)["email"])


def _set_up() -> bool:
    """True when this server can hold a connection at all (BD's database and Gmail settings)."""
    return gd.setup_problem() is None and bd_db.is_configured()


def _up_to_date(conn) -> None:
    if bd_ledger.ledger_behind(conn):
        raise bd_errors.ApiError(503, bd_auth.NOT_UP_TO_DATE, code="unavailable")


@router.get(STATUS_PATH)
def gmail_status(request: Request):
    email = _me(request)
    if not _set_up():
        return {"ok": True, "gmail": gd.off_status()}
    with bd_db.connect() as conn:
        _up_to_date(conn)
        return {"ok": True, "gmail": gd.status(conn, email)}


@router.post(CONNECT_PATH)
def gmail_connect(request: Request, body: Any = Body(None)):
    email = _me(request)
    body = json_object(body)
    back = gd.clean_return_to(body.get("return_to"))
    if back is None or not gd.is_board(back):
        raise bd_errors.bad_request("Some fields need fixing.", {"return_to": gd.BAD_RETURN})
    if not _set_up():
        raise bd_errors.ApiError(409, gd.OFF, fields={"gmail": gd.OFF})
    with bd_db.connect() as conn:
        _up_to_date(conn)
    redirect = gd.redirect_uri(request.headers, request.url.scheme)
    return {"ok": True, "url": gd.start_connect(email, back, redirect)}


@router.post(DISCONNECT_PATH)
def gmail_disconnect(request: Request):
    """Ends the connection even when Gmail's settings went missing (Google is then not asked to
    forget it); only a server with no BD database has nothing to end."""
    email = _me(request)
    if not bd_db.is_configured():
        return {"ok": True, "gmail": gd.off_status()}
    with bd_db.connect() as conn:
        _up_to_date(conn)
    return {"ok": True, "gmail": gd.disconnect(email)}
