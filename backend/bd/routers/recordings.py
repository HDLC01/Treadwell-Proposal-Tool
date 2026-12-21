"""Record a Call's routes (#884, #885). The rules and the files are bd/recordings.py's; this module checks
who is calling, reads the query and the body in that order, and shapes the answers.

    POST  /api/bd/contacts/{id}/recordings     salesperson, admin (can.send): save the audio, file the call
          ?recording_id=<the page's id for it>&duration_s=<whole seconds>&started_at=<ISO 8601>
          body: the audio itself, Content-Type audio/webm | audio/ogg | audio/mp4 (codecs allowed)
    GET   /api/bd/interactions/{id}/recording  any BD role (whoever sees the contact's history): Play
    POST  /api/bd/interactions/{id}/transcript the person who recorded the call, or a BD admin: the
          transcript Whisper made in the browser, {"segments": [{"start", "end", "text"}, ...]}

THE BODY IS READ LAST. The upload's dependencies run in this order (FastAPI solves them in the order
they are declared, each after the one it depends on): the role (403), the contact's id, the fields
(400), the format named by Content-Type (415), a declared Content-Length over the cap (413), the contact
(404), and only then receive_audio streams the body to a part file, counting it as it comes (413 past
the cap, the part file removed). So a caller who may not record, or a contact nobody can see, never
gets a byte of audio read.

Answers: {"ok": true, "duplicate": false, "interaction": Interaction}; the same recording sent again
answers the call it was filed as, with duplicate true.

THE TRANSCRIPT is the caller's own call's (PATCH's rule: the person who logged it, or an admin), and
only a call with a recording takes one. It is made once: {"ok": true, "duplicate": false, "heard":
"answered" | "voicemail" | "no_answer", "interaction": Interaction, "step_before": {next_step,
next_step_date, promised_date}}; sent again, the call is answered unchanged with duplicate true.
"""
from __future__ import annotations

import datetime as dt
import logging
import math
from dataclasses import dataclass
from typing import Any

from fastapi import Body, Depends, Path, Request
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from .. import auth, bizdate, db, errors, interactions_service, paging, serialize, web
from .. import recordings as rec
from ..contacts_service import CONTACT_NOT_FOUND
from ..paging import path_id

log = logging.getLogger("bd.recordings")

router = web.make_router()

CALLER = auth.require_role("salesperson")

EARLIEST_YEAR = 1990
CLOCK_AHEAD = dt.timedelta(minutes=5)     # a computer's clock this far ahead is taken as it is
ID_HINT = "Send the recording's id: 1 to 64 letters, digits, - or _."
SECONDS_HINT = "Use a whole number of seconds, at most a day."
WHEN_HINT = "Use a date and time (ISO 8601)."
SEGMENTS_HINT = ("Send at most %d segments, each {start, end, text}: seconds into the recording (0 to a day, "
                 "end not before start) and at most %d characters of text." % (rec.MAX_SEGMENTS, rec.SEGMENT_TEXT_MAX))


def _too_big() -> errors.ApiError:
    return errors.ApiError(413, rec.TOO_BIG, code="bad_request")


def _bad_format() -> errors.ApiError:
    return errors.ApiError(415, rec.BAD_FORMAT, code="bad_request")


@dataclass(frozen=True)
class Target:
    """Everything about an upload that is not its body, checked."""
    contact_id: int
    recording_id: str
    duration_s: int
    started_at: dt.datetime
    fmt: str


def _started_at(value, seconds):
    """When the call began, or None when `value` is not a usable time. A computer's clock may run
    ahead: up to CLOCK_AHEAD the time is kept as sent; further ahead it is taken as the CRM's now less
    the call's length, never refused, because a refused upload could not be sent again any better and
    the call would be lost."""
    if not value or not value.strip():
        return None
    try:
        at = bizdate.parse_ts(value)
        if at.astimezone(bizdate.BIZ_TZ).year < EARLIEST_YEAR:
            return None
    except (ValueError, TypeError, OverflowError):
        return None
    now = bizdate.now_central()
    if at > now + CLOCK_AHEAD:
        return now.replace(microsecond=0) - dt.timedelta(seconds=seconds or 0)
    return at


def recording_target(request: Request, contact_id: str = Path(alias="id"), me: dict = Depends(CALLER)) -> Target:
    """The upload's Target, checked. Reads no body."""
    cid = path_id(contact_id, CONTACT_NOT_FOUND)
    q = request.query_params
    fields: dict = {}
    rid = q.get("recording_id") or ""
    if not rec.RECORDING_ID.match(rid):
        fields["recording_id"] = ID_HINT
    raw = (q.get("duration_s") or "").strip()
    seconds = int(raw) if raw.isascii() and raw.isdigit() else None
    if seconds is None or seconds > rec.LONGEST_CALL_S:
        fields["duration_s"] = SECONDS_HINT
    started = _started_at(q.get("started_at"), seconds)
    if started is None:
        fields["started_at"] = WHEN_HINT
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
            raise errors.not_found(CONTACT_NOT_FOUND)
    return Target(contact_id=cid, recording_id=rid, duration_s=seconds, started_at=started, fmt=fmt)


async def receive_audio(request: Request, target: Target = Depends(recording_target)) -> rec.Upload:
    """The body, saved to a part file and checked (rec.Upload). Runs only after recording_target."""
    up = await run_in_threadpool(rec.Upload, target.fmt)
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
def save_recording(me: dict = Depends(CALLER), target: Target = Depends(recording_target),
                   upload: rec.Upload = Depends(receive_audio)):
    """The audio is already saved (receive_audio); file the call, or answer the one it was filed as."""
    cid, rid = target.contact_id, target.recording_id
    try:
        with db.connect() as conn:
            if conn.execute("select id from contacts where id = %s for update", (cid,)).fetchone() is None:
                raise errors.not_found(CONTACT_NOT_FOUND)
            seen = rec.existing_call(conn, me["id"], rid)
            if seen is not None and seen["contact_id"] != cid:
                raise errors.conflict(rec.ON_ANOTHER_CONTACT)
            duplicate = seen is not None
            if duplicate:
                iid = seen["id"]
            else:
                iid = rec.file_call(conn, me, cid, recording_id=rid, started_at=target.started_at,
                                    duration_s=target.duration_s, upload=upload)
            row = interactions_service.fetch_interaction_row(conn, iid)
    except BaseException:
        upload.discard()          # the part file, or the named file of a call that did not commit
        raise
    if duplicate:
        upload.discard()
    else:
        log.info("recorded call %d filed by user %d: %s, %d bytes, %d s", int(iid), int(me["id"]), upload.fmt,
                 int(upload.size), int(target.duration_s))
    return {"ok": True, "duplicate": duplicate, "interaction": serialize.interaction(row, me)}


@router.get("/api/bd/interactions/{id}/recording")
def play(interaction_id: str = Path(alias="id"), user: dict = Depends(auth.current_user)):
    """The saved audio, for anyone who can see the contact's history. Range requests are answered
    (206), so the player can seek."""
    iid = path_id(interaction_id, rec.NO_RECORDING)
    with db.connect() as conn:
        row = rec.recording_of(conn, iid)
    if row is None:
        raise errors.not_found(rec.NO_RECORDING)
    path = rec.path_of(row)
    if row["audio_deleted_at"] is not None or not path.is_file():
        raise errors.not_found(rec.GONE)
    # identity: the tool's gzip layer must not touch audio (it would break a Range answer).
    return FileResponse(path, media_type=rec.FORMATS[row["format"]].media_type, filename="call-%d.%s" % (iid, row["format"]),
                        content_disposition_type="inline", headers={"Content-Encoding": "identity"})


# ── the transcript (#885) ────────────────────────────────────────────────────────────────────────
def _seconds(v) -> float | None:
    """A number of seconds into the recording: a real, finite number from 0 to a day, else None."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    v = float(v)
    return v if math.isfinite(v) and 0 <= v <= rec.LONGEST_CALL_S else None


def _segments(body) -> list:
    """The body's segments, checked ({start, end, text} each); 400 with `fields` otherwise."""
    segments = paging.json_object(body).get("segments")
    bad = errors.bad_request("Some fields need fixing.", {"segments": SEGMENTS_HINT})
    if not isinstance(segments, list) or len(segments) > rec.MAX_SEGMENTS:
        raise bad
    out = []
    for s in segments:
        if not isinstance(s, dict):
            raise bad
        start, end, text = _seconds(s.get("start")), _seconds(s.get("end")), s.get("text")
        if start is None or end is None or end < start or not isinstance(text, str) or len(text) > rec.SEGMENT_TEXT_MAX:
            raise bad
        out.append({"start": start, "end": end, "text": text})
    return out


@router.post("/api/bd/interactions/{id}/transcript")
def save_transcript(interaction_id: str = Path(alias="id"), body: Any = Body(None), me: dict = Depends(CALLER)):
    """The transcript Whisper made in the browser: kept on the call, and how the call went filed."""
    iid = path_id(interaction_id, interactions_service.NO_INTERACTION)
    segments = _segments(body)
    with db.connect() as conn:
        call = conn.execute("select * from interactions where id = %s for update", (iid,)).fetchone()
        if call is None:
            raise errors.not_found(interactions_service.NO_INTERACTION)
        if not auth.may_change_entry(me, call["user_id"]):
            raise errors.forbidden(interactions_service.NOT_YOURS)
        row = conn.execute("select * from call_recordings where interaction_id = %s for update", (iid,)).fetchone()
        if row is None:
            raise errors.not_found(rec.NO_RECORDING)
        if row["transcribed_at"] is not None:
            out = {"heard": row["heard_outcome"], "interaction": interactions_service.fetch_interaction_row(conn, iid),
                   "step_before": None}
            duplicate = True
        else:
            out = rec.save_transcript(conn, call, row, segments)
            duplicate = False
    if not duplicate:
        log.info("transcript for recorded call %d by user %d: %d segments, %.1f s of speech, heard %s", int(iid),
                 int(me["id"]), len(rec.clean_segments(segments)), rec.speech_seconds(segments), out["heard"])
    step = out["step_before"]
    return {"ok": True, "duplicate": duplicate, "heard": out["heard"],
            "interaction": serialize.interaction(out["interaction"], me),
            "step_before": None if step is None else {"next_step": step["next_step"],
                                                      "next_step_date": serialize.iso_date(step["next_step_date"]),
                                                      "promised_date": serialize.iso_date(step["promised_date"])}}
