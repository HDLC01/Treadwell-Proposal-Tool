"""Record a Call's routes (#884). The rules and the files are bd/recordings.py's; this module checks who
is calling, reads the query and the body in that order, and shapes the answers.

    POST  /api/bd/contacts/{id}/recordings     salesperson, admin (can.send): save the audio, file the call
          ?recording_id=<the page's id for it>&duration_s=<whole seconds>&started_at=<ISO 8601>
          body: the audio itself, Content-Type audio/webm | audio/ogg | audio/mp4 (codecs allowed)
    GET   /api/bd/interactions/{id}/recording  any BD role (whoever sees the contact's history): Play

THE BODY IS READ LAST. The upload's dependencies run in this order (FastAPI solves them in the order
they are declared, each after the one it depends on): the role (403), the contact's id, the fields
(400), the format named by Content-Type (415), a declared Content-Length over the cap (413), the contact
(404), and only then receive_audio streams the body to a part file, counting it as it comes (413 past
the cap, the part file removed). So a caller who may not record, or a contact nobody can see, never
gets a byte of audio read.

Answers: {"ok": true, "duplicate": false, "interaction": Interaction}; the same recording sent again
answers the call it was filed as, with duplicate true.
"""
from __future__ import annotations

import datetime as dt
import logging

from fastapi import Depends, Path, Request
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from .. import auth, bizdate, db, errors, interactions_service, serialize, web
from .. import recordings as rec
from ..paging import path_id

log = logging.getLogger("bd.recordings")

router = web.make_router()

CALLER = auth.require_role("salesperson")

NO_CONTACT = "That contact does not exist."
EARLIEST_YEAR = 1990
CLOCK_AHEAD = dt.timedelta(minutes=5)     # a computer's clock this far ahead is taken as it is
ID_HINT = "Send the recording's id: 1 to 64 letters, digits, - or _."
SECONDS_HINT = "Use a whole number of seconds, at most a day."
WHEN_HINT = "Use a date and time (ISO 8601)."


def _too_big() -> errors.ApiError:
    return errors.ApiError(413, rec.TOO_BIG, code="bad_request")


def _bad_format() -> errors.ApiError:
    return errors.ApiError(415, rec.BAD_FORMAT, code="bad_request")


def _started_at(value, seconds, fields):
    """When the call began. A computer's clock may run ahead: up to CLOCK_AHEAD the time is kept as
    sent; further ahead it is taken as the CRM's now less the call's length, never refused, because
    a refused upload could not be sent again any better and the call would be lost."""
    if not value or not value.strip():
        fields["started_at"] = WHEN_HINT
        return None
    try:
        at = bizdate.parse_ts(value)
        if at.astimezone(bizdate.BIZ_TZ).year < EARLIEST_YEAR:
            raise ValueError(value)
    except (ValueError, TypeError, OverflowError):
        fields["started_at"] = WHEN_HINT
        return None
    now = bizdate.now_central()
    if at > now + CLOCK_AHEAD:
        return now.replace(microsecond=0) - dt.timedelta(seconds=seconds or 0)
    return at


def recording_target(request: Request, contact_id: str = Path(alias="id"), me: dict = Depends(CALLER)) -> dict:
    """Everything about an upload that is not its body, checked: {contact_id, recording_id, duration_s,
    started_at, fmt}. Reads no body."""
    cid = path_id(contact_id, NO_CONTACT)
    q = request.query_params
    fields: dict = {}
    rid = q.get("recording_id") or ""
    if not rec.RECORDING_ID.match(rid):
        fields["recording_id"] = ID_HINT
    raw = (q.get("duration_s") or "").strip()
    seconds = int(raw) if raw.isascii() and raw.isdigit() else None
    if seconds is None or seconds > rec.LONGEST_CALL_S:
        fields["duration_s"] = SECONDS_HINT
    started = _started_at(q.get("started_at"), seconds, fields)
    if fields:
        raise errors.bad_request("Some fields need fixing.", fields)
    fmt = rec.format_of(request.headers.get("content-type"))
    if fmt is None:
        raise _bad_format()
    length = (request.headers.get("content-length") or "").strip()
    if length.isdigit() and int(length) > rec.MAX_BYTES:
        raise _too_big()
    with db.connect() as conn:
        if conn.execute("select 1 from contacts where id = %s", (cid,)).fetchone() is None:
            raise errors.not_found(NO_CONTACT)
    return {"contact_id": cid, "recording_id": rid, "duration_s": seconds, "started_at": started, "fmt": fmt}


async def receive_audio(request: Request, target: dict = Depends(recording_target)) -> rec.Upload:
    """The body, saved to a part file and checked (rec.Upload). Runs only after recording_target."""
    up = await run_in_threadpool(rec.Upload, target["fmt"])
    try:
        async for chunk in request.stream():
            await run_in_threadpool(up.write, chunk)
        await run_in_threadpool(up.finish)
    except rec.TooBig:
        up.discard()
        raise _too_big() from None
    except rec.BadFormat:
        up.discard()
        raise _bad_format() from None
    except rec.Empty:
        up.discard()
        raise errors.bad_request(rec.EMPTY, {"body": rec.EMPTY}) from None
    except BaseException:
        up.discard()
        raise
    return up


@router.post("/api/bd/contacts/{id}/recordings")
def save_recording(me: dict = Depends(CALLER), target: dict = Depends(recording_target),
                   upload: rec.Upload = Depends(receive_audio)):
    """The audio is already saved (receive_audio); file the call, or answer the one it was filed as."""
    cid, rid = target["contact_id"], target["recording_id"]
    try:
        with db.connect() as conn:
            if conn.execute("select id from contacts where id = %s for update", (cid,)).fetchone() is None:
                raise errors.not_found(NO_CONTACT)
            seen = rec.existing_call(conn, me["id"], rid)
            if seen is not None and seen["contact_id"] != cid:
                raise errors.conflict(rec.ON_ANOTHER_CONTACT)
            duplicate = seen is not None
            if duplicate:
                iid = seen["id"]
            else:
                iid = rec.file_call(conn, me, cid, recording_id=rid, started_at=target["started_at"],
                                    duration_s=target["duration_s"], upload=upload)
            row = interactions_service.fetch_interaction_row(conn, iid)
    except BaseException:
        upload.discard()          # the part file, or the named file of a call that did not commit
        raise
    if duplicate:
        upload.discard()
    else:
        log.info("recorded call %d filed by user %d: %s, %d bytes, %d s", int(iid), int(me["id"]), upload.fmt,
                 int(upload.size), int(target["duration_s"]))
    return {"ok": True, "duplicate": duplicate, "interaction": serialize.interaction(row)}


@router.get("/api/bd/interactions/{id}/recording")
def play(interaction_id: str = Path(alias="id"), user: dict = Depends(auth.current_user)):
    """The saved audio, for anyone who can see the contact's history. Range requests are answered
    (206), so the player can seek."""
    iid = path_id(interaction_id, rec.NO_RECORDING)
    with db.connect() as conn:
        row = conn.execute("select r.* from call_recordings r join interactions i on i.id = r.interaction_id"
                           " join contacts c on c.id = i.contact_id where r.interaction_id = %s", (iid,)).fetchone()
    if row is None:
        raise errors.not_found(rec.NO_RECORDING)
    path = rec.path_of(row)
    if row["audio_deleted_at"] is not None or not path.is_file():
        raise errors.not_found(rec.GONE)
    # identity: the tool's gzip layer must not touch audio (it would break a Range answer).
    return FileResponse(path, media_type=rec.MEDIA_TYPES[row["format"]], filename="call-%d.%s" % (iid, row["format"]),
                        content_disposition_type="inline", headers={"Content-Encoding": "identity"})
