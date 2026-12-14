"""The Gmail button on a Project's Follow-up tab (Direct Projects and GC Projects, #956, spec #955),
and Write email (#957).

    GET   /api/gmail              my Gmail connection: {available, connected, email, connected_at,
                                  message, dropped}
    POST  /api/gmail/connect      {return_to} -> {url}: Google's consent page
    POST  /api/gmail/disconnect   end my connection (here and in the BD CRM alike)
    POST  /api/gmail/draft        {proposal_id, subject, body} -> a new draft in MY Gmail:
                                  {draft: {from, to, subject, gmail_url}, logged, message?}

WRITE EMAIL (#957). The draft goes To every contact on the Proposal (the portal's recipient list, the
"Who gets chased" contacts ticked or not, primary first), From the person's connected address, with
their Gmail signature and no attachment. It is a new email, never a reply, and it is never sent: the
Gmail client can only create a draft (bd/gmail.py). The server reads the Customer's portal link itself,
from the same portal answer the drawer reads (/api/admin/proposal/<id>), and puts it where the body's
"[Link to your proposal]" is, or at the end when the person deleted that spot (spec #955, decision 5).
THE LINK NEVER LEAVES THE SERVER except inside the draft: it holds the Customer's portal key, so it is
not in the answer and never in a log line. Then the history line, "Email draft saved to Gmail", goes
through the portal's follow-up log as a NOTE by the presser: a note is not contact, so it never counts
as one of the two automatic emails and never skips the 2nd one. When that write fails the draft still
stands, and the answer says the line could not be added (logged: false).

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

import logging
import re
from collections.abc import Callable
from typing import Any

from fastapi import Body, Request
from starlette.exceptions import HTTPException

from bd import auth as bd_auth
from bd import db as bd_db
from bd import errors as bd_errors
from bd import gmail_drafts as gd
from bd import ledger as bd_ledger
from bd import web as bd_web
from bd.paging import json_object

log = logging.getLogger("project_gmail")

router = bd_web.make_router()

STATUS_PATH = "/api/gmail"
CONNECT_PATH = "/api/gmail/connect"
DISCONNECT_PATH = "/api/gmail/disconnect"
DRAFT_PATH = "/api/gmail/draft"

# The spot in the body where the Customer's portal link goes. The page shows these words; only the
# server ever puts the link itself in (js/gmail-connect.js LINK_SPOT says the same).
LINK_SPOT = "[Link to your proposal]"
HISTORY_LINE = "Email draft saved to Gmail"

NO_PROPOSAL = "Open a sent Proposal first."
PORTAL_DOWN = "The customer portal isn't responding, so the email can't get its link. Nothing was saved."
NOT_IN_PORTAL = "That Proposal isn't in the customer portal."
NO_LINK = "This Proposal has no portal link yet, so the email can't include it. Nothing was saved."
NO_CONTACT = "This Proposal has no contact with an email address."
BUSY = "Gmail drafts are busy right now. Try again in a moment."
NOT_LOGGED = "The draft is in your Gmail, but its line under \"What has been done\" couldn't be added."

_PROPOSAL_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")

# The portal, as main.py reaches it: fn(path, method, body) -> (status, json body), raising an
# HTTPException when the portal is not configured or cannot be reached (main._portal_call). Handed
# over by main.py at startup, so this module never imports main.
_portal_call: Callable[..., Any] | None = None


def set_portal(fn: Callable[..., Any] | None) -> None:
    global _portal_call
    _portal_call = fn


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


def _log_id(value) -> str:
    """An id as a log line may show it: every line break removed, so a value that came in on a request
    can never start a fake log line (CodeQL py/log-injection; the id was checked already)."""
    return str(value).replace("\r", "").replace("\n", "")


def _safe_pid(pid: str) -> str:
    """The Proposal id as it may go into the portal's address: letters, digits, _ and - only, the whole
    value (fullmatch: a trailing line break is refused too), checked where the address is built so
    no other path or host can be reached (CodeQL py/partial-ssrf; main.py _safe_id is the same rule)."""
    if not isinstance(pid, str) or not _PROPOSAL_ID.fullmatch(pid):
        raise bd_errors.bad_request("Some fields need fixing.", {"proposal_id": NO_PROPOSAL})
    return pid


def _proposal(pid: str) -> dict:
    """The portal's answer for the Proposal the drawer has open (the one the drawer reads)."""
    if _portal_call is None:
        raise bd_errors.unavailable(PORTAL_DOWN)
    try:
        status, data = _portal_call("/api/admin/proposal/" + _safe_pid(pid), "GET")
    except HTTPException:
        raise bd_errors.unavailable(PORTAL_DOWN) from None
    if status == 404:
        raise bd_errors.not_found(NOT_IN_PORTAL)
    if status != 200 or not isinstance(data, dict) or not isinstance(data.get("proposal"), dict):
        raise bd_errors.unavailable(PORTAL_DOWN)
    return data


def _portal_link(data: dict) -> str:
    """The Customer's portal link, an http(s) address with nothing odd in it, or the plain 409."""
    url = data["proposal"].get("url")
    if not isinstance(url, str) or not re.match(r"^https?://[^\s\"'<>]+$", url):
        raise bd_errors.conflict(NO_LINK)
    return url


def _addresses(data: dict) -> list:
    """Every contact the Proposal went to, primary first (the portal's own order), each address once,
    any that a draft's To line can't carry left out (not a plain address, or not plain ASCII: an
    accented address would make the message builder raise). The pop-up's To line is drawn by the
    same rule (js/gmail-connect.js draftAddresses), so it never names someone the draft leaves out."""
    out, seen = [], set()
    for value in data.get("recipients") or []:
        address = str(value or "").strip()
        if gd.is_plain_address(address) and address.lower() not in seen:
            seen.add(address.lower())
            out.append(address)
    if not out:
        raise bd_errors.conflict(NO_CONTACT)
    return out


def _with_link(body: str, link: str) -> str:
    """The body with the link where the spot is, or at the end when the person deleted the spot."""
    if LINK_SPOT in body:
        return body.replace(LINK_SPOT, link)
    return body + "\n\n" + link


def _log_history(pid: str, email: str) -> bool:
    """The history line, through the portal's follow-up log as a note by the presser. False when it
    could not be written (the draft stands either way)."""
    try:
        status, _data = _portal_call("/api/admin/proposal/%s/followups" % _safe_pid(pid), "POST",
                                     {"kind": "note", "note": HISTORY_LINE, "by": email})
    except Exception as exc:  # noqa: BLE001  the draft is saved: say so, whatever the portal did
        log.info("gmail draft: the history line for Proposal %s was not written (%s)", _log_id(pid),
                 type(exc).__name__)
        return False
    if status >= 400:
        log.info("gmail draft: the portal refused the history line for Proposal %s (%s)", _log_id(pid), status)
        return False
    return True


@router.post(DRAFT_PATH)
def gmail_draft(request: Request, body: Any = Body(None)):
    identity = bd_auth.signed_in_identity(request)
    email = gd.person_email(identity["email"])
    body = json_object(body)
    if not _set_up():
        raise bd_errors.ApiError(409, gd.OFF, fields={"gmail": gd.OFF})
    fields: dict = {}
    pid = body.get("proposal_id")
    if not isinstance(pid, str) or not _PROPOSAL_ID.fullmatch(pid):
        fields["proposal_id"] = NO_PROPOSAL
    try:
        subject, text = gd.check_text(body.get("subject"), body.get("body"))
    except bd_errors.ApiError as exc:
        fields.update(exc.fields or {})
    if fields:
        raise bd_errors.bad_request("Some fields need fixing.", fields)
    try:
        with bd_db.connect() as conn:
            _up_to_date(conn)
            now = gd.status(conn, email)
            if not now["connected"]:
                raise bd_errors.ApiError(409, now["message"], fields={"gmail": now["message"]})
            login = gd.bd_login(conn, email)
        data = _proposal(pid)
        link, to = _portal_link(data), _addresses(data)
        person = {"id": login["id"] if login else None, "email": email,
                  "name": identity.get("name") or (login["name"] if login else "")}
        made, sender = gd.make_draft(person, {"contact_name": "", "contact_email": to}, subject,
                                     _with_link(text, link), link)
    except bd_db.Busy:
        raise bd_errors.unavailable(BUSY) from None
    log.info("gmail draft: a draft for Proposal %s was saved in the presser's Gmail", _log_id(pid))
    answer = {"ok": True, "draft": {"from": sender, "to": to, "subject": subject,
                                    "gmail_url": gd.gmail.drafts_link(sender, made["message_id"])},
              "logged": _log_history(pid, email)}
    if not answer["logged"]:
        answer["message"] = NOT_LOGGED
    return answer
