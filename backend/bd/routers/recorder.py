"""The Call recorder's routes (#845, #846). The rules are bd/recorder.py's; this module checks who is
calling, reads the bodies with BD's words and shapes the answers.

The CRM's side, with the person's BD sign-in:
    GET   /api/bd/admin/recorder-keys                   admin (the list; never a key or its hash)
    POST  /api/bd/admin/recorder-keys                   admin; only the super admin makes one
    POST  /api/bd/admin/recorder-keys/{id}/turn-off     admin; only the super admin turns one off
    POST  /api/bd/contacts/{id}/call-intents            salesperson, admin: a Call click
    GET   /api/bd/me/recorder                           any BD role: is my recorder on, and on which computer?

The recorder's side, with a recorder key ("Authorization: Bearer <key>") and no Google sign-in. These
two exact paths are the only ones the tool's gate opens for it (main._AUTH_PUBLIC_PATHS lists
RECORDER_PATHS), so a key opens nothing else:
    GET   /api/bd/recorder/intent                       the poll, which is also the heartbeat
    POST  /api/bd/recorder/calls                        a finished call's transcript

Only the super admin makes or turns off a key (Hanz, 2026-12-01). The check comes after the body's
fields and the key's lookup, so a plain admin meets the same 400 and 404 as the super admin and then
403 SUPER_ONLY: the role door (admins) is the matrix's; this is the finer rule behind it.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
from typing import Any

from fastapi import Body, Depends, Path, Request
from starlette.types import Message, Receive

from .. import auth, bizdate, db, errors, ledger, serialize, web
from .. import recorder as rec
from ..events import log_event
from ..paging import as_id, json_object, page_or_400, path_id

log = logging.getLogger("bd.recorder")

router = web.make_router()

ADMIN_ONLY = auth.require_role()
CALLER = auth.require_role("salesperson")

INTENT_PATH = "/api/bd/recorder/intent"
CALLS_PATH = "/api/bd/recorder/calls"
RECORDER_PATHS = (INTENT_PATH, CALLS_PATH)

SUPER_ONLY = "Only the super admin can make or turn off a recorder key."
NO_KEY = "Send the recorder key."
BAD_KEY = "That recorder key is not valid."
KEY_OFF = "That recorder key is turned off. Ask the BD admin for a new one."
KEY_NOT_FOUND = "That recorder key does not exist."
NO_CONTACT = "That contact does not exist."
LABEL_MAX = 120
PHONE_MAX = 40
CALL_ID_MAX = 200
# The upload's limits. A 90-minute call's transcript is about 100 KB; BODY_MAX is far above that and
# SEGMENTS_MAX x SEGMENT_TEXT_MAX (2 MB of words) fits under it.
BODY_MAX = 3 * 1024 * 1024
SEGMENTS_MAX = 2000
SEGMENT_TEXT_MAX = 1000
LONGEST_CALL_S = 24 * 60 * 60
EARLIEST_YEAR = 1990
CLOCK_AHEAD = dt.timedelta(minutes=5)     # a recorder's clock this far ahead is let through
BAD_JSON = "The request body is not valid JSON."
IN_THE_FUTURE = "That time is in the future. Check the computer's clock."
LABEL_HINT = "Name the computer, e.g. Avery's office PC."
SEGMENT_HINT = "Each segment needs a speaker (me or them), a start and end in seconds, and its text."
WHEN_HINT = "Use a date and time (ISO 8601)."


# ── the recorder's door ──────────────────────────────────────────────────────────────────────────
def recorder_person(request: Request) -> dict:
    """The person a recorder key acts as (their bd.users row, with `key_id`). 401 without a key, with
    an unknown one or a turned-off one; 403 when that person's BD login is off. Every good request
    marks the key as seen: the heartbeat. It also keeps the computer's name when the request carries
    one rec.computer_name() accepts (#852); a missing or bad name keeps the old one and never fails
    the request. Neither the key nor the name is ever logged."""
    key = rec.key_from_header(request.headers.get("authorization"))
    if key is None:
        raise errors.unauthenticated(NO_KEY)
    with db.connect() as conn:
        if ledger.ledger_behind(conn):
            raise errors.ApiError(503, auth.NOT_UP_TO_DATE, code="unavailable")
        row = conn.execute(
            "select k.id as key_id, k.turned_off_at, u.id, u.email, u.name, u.role, u.active"
            " from recorder_keys k join users u on u.id = k.user_id where k.key_hash = %s",
            (rec.hash_key(key),)).fetchone()
        if row is None:
            raise errors.unauthenticated(BAD_KEY)
        if row["turned_off_at"] is not None:
            raise errors.unauthenticated(KEY_OFF)
        if not row["active"]:
            raise errors.forbidden(auth.TURNED_OFF)
        conn.execute("update recorder_keys set last_seen_at = bd_now(), computer_name = coalesce(%s, computer_name)"
                     " where id = %s", (rec.computer_name(request.headers.get(rec.COMPUTER_HEADER)), row["key_id"]))
    return dict(row)


# ── recorder keys (the BD Admin page) ────────────────────────────────────────────────────────────
@router.get("/api/bd/admin/recorder-keys")
def list_keys(request: Request, me: dict = Depends(ADMIN_ONLY)):
    limit, offset = page_or_400(request.query_params)
    with db.connect() as conn:
        total = conn.execute("select count(*)::integer as n from recorder_keys").fetchone()["n"]
        rows = conn.execute(serialize.RECORDER_KEY_SELECT + " order by k.id limit %s offset %s",
                            (limit, offset)).fetchall()
    return {"ok": True, "items": [serialize.recorder_key(r) for r in rows], "total": total}


@router.post("/api/bd/admin/recorder-keys")
def make_key(body: Any = Body(None), me: dict = Depends(ADMIN_ONLY)):
    body = json_object(body)
    fields = {}
    user_id = body.get("user_id")
    if isinstance(user_id, bool) or not isinstance(user_id, int) or as_id(user_id) is None:
        fields["user_id"] = "Pick a person."
    label = body.get("label")
    label = label.strip() if isinstance(label, str) else ""
    if not label:
        fields["label"] = LABEL_HINT
    elif len(label) > LABEL_MAX:
        fields["label"] = "Use at most %d characters." % LABEL_MAX
    if fields:
        raise errors.bad_request("Some fields need fixing.", fields)
    if me.get("role") != "super_admin":
        raise errors.forbidden(SUPER_ONLY)
    with db.connect() as conn:
        person = conn.execute("select id, name, active from users where id = %s", (user_id,)).fetchone()
        if person is None:
            raise errors.not_found("That user does not exist.")
        if not person["active"]:
            raise errors.bad_request("Some fields need fixing.",
                                     {"user_id": "%s's BD login is turned off." % person["name"]})
        key = rec.new_key()
        kid = conn.execute(
            "insert into recorder_keys (user_id, label, key_hash, hint, created_by) values (%s, %s, %s, %s, %s)"
            " returning id", (person["id"], label, rec.hash_key(key), rec.key_hint(key), me["id"])).fetchone()["id"]
        log_event(conn, "recorder_key_made", me, data={"recorder_key_id": kid, "user_id": person["id"]})
        row = conn.execute(serialize.RECORDER_KEY_SELECT + " where k.id = %s", (kid,)).fetchone()
    log.info("recorder key %s made for user %s", kid, person["id"])
    return {"ok": True, "key": key, "recorder_key": serialize.recorder_key(row)}


@router.post("/api/bd/admin/recorder-keys/{id}/turn-off")
def turn_off_key(key_id: str = Path(alias="id"), me: dict = Depends(ADMIN_ONLY)):
    kid = path_id(key_id, KEY_NOT_FOUND)
    with db.connect() as conn:
        row = conn.execute("select id, turned_off_at from recorder_keys where id = %s for update", (kid,)).fetchone()
        if row is None:
            raise errors.not_found(KEY_NOT_FOUND)
        if me.get("role") != "super_admin":
            raise errors.forbidden(SUPER_ONLY)
        if row["turned_off_at"] is None:
            conn.execute("update recorder_keys set turned_off_at = greatest(bd_now(), created_at), turned_off_by = %s"
                         " where id = %s", (me["id"], kid))
            log_event(conn, "recorder_key_turned_off", me, data={"recorder_key_id": kid})
        out = conn.execute(serialize.RECORDER_KEY_SELECT + " where k.id = %s", (kid,)).fetchone()
    return {"ok": True, "recorder_key": serialize.recorder_key(out)}


# ── a Call click, and the warning beside the Call button ─────────────────────────────────────────
@router.post("/api/bd/contacts/{id}/call-intents")
def call_intent(contact_id: str = Path(alias="id"), body: Any = Body(None), me: dict = Depends(CALLER)):
    """A Call click: "I am calling this contact now". The page sends it beside the tel: link, which
    dials as before. Each click is its own intent (a double click is one: rec.new_intent); a recording
    uses up exactly one."""
    body = json_object(body)
    cid = path_id(contact_id, NO_CONTACT)
    phone = body.get("phone")
    if phone is not None and not isinstance(phone, str):
        raise errors.bad_request("Some fields need fixing.", {"phone": "Use text."})
    phone = (phone or "").strip()
    if len(phone) > PHONE_MAX:
        raise errors.bad_request("Some fields need fixing.", {"phone": "Use at most %d characters." % PHONE_MAX})
    with db.connect() as conn:
        contact = conn.execute("select id, phone from contacts where id = %s", (cid,)).fetchone()
        if contact is None:
            raise errors.not_found(NO_CONTACT)
        iid = rec.new_intent(conn, me["id"], cid, phone or contact["phone"])
        intent = rec.fetch_intent(conn, iid)
        state = rec.recorder_state(conn, me["id"])
    return {"ok": True, "call_intent": intent, "recorder": state}


@router.get("/api/bd/me/recorder")
def my_recorder(me: dict = Depends(auth.current_user)):
    with db.connect() as conn:
        return {"ok": True, "recorder": rec.recorder_state(conn, me["id"])}


# ── the recorder's routes ────────────────────────────────────────────────────────────────────────
@router.get(INTENT_PATH)
def poll(person: dict = Depends(recorder_person)):
    """The person's latest unused Call click from the last 2 minutes, or null. Answered every few
    seconds while the recorder is idle, so it is small."""
    with db.connect() as conn:
        intent = rec.latest_intent(conn, person["id"])
    return {"ok": True, "user": serialize.user_ref(person["id"], person["name"]), "call_intent": intent}


def _number(v) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or v < 0 or v == float("inf"):
        return None
    return float(v)


def _moment(value, field, fields):
    if not isinstance(value, str) or not value.strip():
        fields[field] = WHEN_HINT
        return None
    try:
        at = bizdate.parse_ts(value)
        if at.astimezone(bizdate.BIZ_TZ).year < EARLIEST_YEAR:
            raise ValueError(value)
    except (ValueError, TypeError, OverflowError):
        fields[field] = WHEN_HINT
        return None
    return at


def _segments(value, fields):
    if not isinstance(value, list) or len(value) > SEGMENTS_MAX:
        fields["segments"] = "Send a list of transcript segments."
        return None
    out = []
    for s in value:
        if not isinstance(s, dict) or s.get("speaker") not in rec.SPEAKERS or not isinstance(s.get("text"), str) \
                or len(s["text"]) > SEGMENT_TEXT_MAX:
            fields["segments"] = SEGMENT_HINT
            return None
        start, end = _number(s.get("start")), _number(s.get("end"))
        if start is None or end is None or end < start:
            fields["segments"] = SEGMENT_HINT
            return None
        out.append({"speaker": s["speaker"], "start": start, "end": end, "text": s["text"]})
    return out


def _upload(body: dict) -> dict:
    """The upload's fields, checked: 400 with every bad one, else a dict file_upload reads."""
    fields: dict = {}
    call_id = body.get("recorder_call_id")
    call_id = call_id.strip() if isinstance(call_id, str) else ""
    if not call_id:
        fields["recorder_call_id"] = "Send the recorder's id for this call."
    elif len(call_id) > CALL_ID_MAX:
        fields["recorder_call_id"] = "Use at most %d characters." % CALL_ID_MAX
    intent_id = body.get("intent_id")
    if intent_id is not None and (isinstance(intent_id, bool) or not isinstance(intent_id, int)
                                  or as_id(intent_id) is None):
        fields["intent_id"] = "Use a call intent's id, or null."
    started = _moment(body.get("started_at"), "started_at", fields)
    ended = _moment(body.get("ended_at"), "ended_at", fields)
    latest = bizdate.now_central() + CLOCK_AHEAD
    for field, moment in (("started_at", started), ("ended_at", ended)):
        if moment is not None and moment > latest:
            fields[field] = IN_THE_FUTURE
    if started is not None and ended is not None and "ended_at" not in fields:
        if ended < started:
            fields["ended_at"] = "The call must end after it starts."
        elif (ended - started).total_seconds() > LONGEST_CALL_S:
            fields["ended_at"] = "A call can last at most a day."
    segments = _segments(body.get("segments"), fields)
    seconds = None
    raw = body.get("speech_seconds")
    if raw is not None:
        if isinstance(raw, dict) and all(_number(raw.get(k)) is not None for k in rec.SPEAKERS):
            seconds = {k: _number(raw[k]) for k in rec.SPEAKERS}
        else:
            fields["speech_seconds"] = "Use seconds of speech for me and them."
    if fields:
        raise errors.bad_request("Some fields need fixing.", fields)
    return {"recorder_call_id": call_id, "intent_id": intent_id, "started_at": started, "ended_at": ended,
            "duration_s": int(round((ended - started).total_seconds())), "segments": segments,
            "speech_seconds": seconds}


def _too_big() -> errors.ApiError:
    return errors.ApiError(413, "That call is too big to send. The limit is %d MB." % (BODY_MAX // (1024 * 1024)),
                           code="bad_request", fields={"segments": "Send fewer or shorter segments."})


def _capped_receive(receive: Receive, limit: int) -> Receive:
    """`receive`, counting the request body's bytes: past `limit` it raises the 413."""
    seen = 0

    async def capped() -> Message:
        nonlocal seen
        message = await receive()
        if message.get("type") == "http.request":
            seen += len(message.get("body") or b"")
            if seen > limit:
                raise _too_big()
        return message

    return capped


async def read_call_body(request: Request) -> bytes:
    """The upload's raw body, at most BODY_MAX bytes: a Content-Length over it is refused before
    anything is read, and a body without one is counted while it streams. Declared AFTER
    recorder_person on the route (FastAPI resolves dependencies in that order), so a caller without
    a good key is refused before a byte of the body is read or parsed. No database work here."""
    length = request.headers.get("content-length")
    if length and length.isdigit() and int(length) > BODY_MAX:
        raise _too_big()
    capped = Request(request.scope, _capped_receive(request.receive, BODY_MAX))
    return await capped.body()


def _json_body(raw: bytes) -> dict:
    if not raw.strip():
        return {}
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise errors.bad_request(BAD_JSON, {"body": BAD_JSON}) from None
    return json_object(body)


_LOG_RESULTS = ("interaction_created", "interaction_updated", "unmatched")
_LOG_OUTCOMES = ("answered", "voicemail", "no_answer", None)


@router.post(CALLS_PATH)
def upload(person: dict = Depends(recorder_person), raw: bytes = Depends(read_call_body)):
    """A finished call: filed on its intent's contact, or in the unmatched calls. Idempotent on the
    person and the recorder's call id. Logged without a word of the call. The body is read only after
    the key is checked, and only up to BODY_MAX (read_call_body)."""
    up = _upload(_json_body(raw))
    with db.connect() as conn:
        out = rec.file_upload(conn, person, up)
    # Only known words reach the log (CodeQL py/log-injection): anything else is written as "?".
    result = out["result"] if out["result"] in _LOG_RESULTS else "?"
    outcome = out["outcome"] if out["outcome"] in _LOG_OUTCOMES else "?"
    log.info("recorded call from user %d: %s%s, %s", int(person["id"]), result,
             " (again)" if out["duplicate"] else "", outcome)
    return {"ok": True, **out}
