"""The Call recorder's brain: a call is recorded, then turned into words, then sent. Recording and
making the words are separate: the next Call click is recorded while Whisper still works on the last
call, so calls placed back to back are each their own recording.

Everything it touches is handed in, so it runs the same with the real PC or with test fakes:

    api          poll_intent() / upload_call(body)              (api.CrmClient; None = not set up)
    capture      start(call_id), read() -> Reading, stop() -> [part]   (audio.Capture)
    transcriber  transcribe(parts, hints) -> [segment]          (transcribe.Transcriber)
    outbox       finished calls waiting to be sent               (outbox.Outbox)
    pending      recorded calls waiting for their words           (outbox.PendingCalls)
    clock        mono() seconds, wall() aware UTC datetime
    run_async    fn -> job with done() / result(), so Whisper never stops the heartbeat

`step()` is called a few times a second. It polls the CRM every `poll_s` seconds ALL the time (the
heartbeat: idle, recording and transcribing alike).

Starting: a call intent the CRM hands out that this recorder has not recorded yet (it remembers the
intents of the calls it holds, so a call waiting in the outbox does not re-arm its own click):
  * not recording (idle, or making the words of an earlier call): record it;
  * recording, but no call sound heard yet (the last dial never connected, or was cancelled), or the
    call sound first heard only since the poll before this one (the new call's ringing beat the poll
    that brought its click): that recording ends as a no-answer for its own click, with no words, and
    the new click is recorded, so the call that follows is filed on the contact clicked for it;
  * recording a call heard before that: ignored for good (the contract's "ignores the intent while it
    records"), so a click made during a call never arms the recorder for a later one.

Stopping, read from `Reading` (both sides' loudness and whether the call program, svchost.exe for
Phone Link, is playing on the call device):
  * call sound = the call program playing. Once it has been seen it alone decides, so music on the
    same device does not hold a call open; proven on Hanz's PC, svchost.exe played the whole call and
    stopped when it ended. Only while Windows can't say which programs play (None) do the levels
    stand in: the other side louder than `sound_db`. When Windows says no call program plays, other
    programs' sound on the device (a video in the browser) is never call sound;
  * once heard, the call ends when there has been no call sound for `quiet_s` seconds. When the call
    is judged by the levels, the salesperson talking also counts, so a long pitch on a quiet line is
    not cut;
  * no call sound at all within `no_sound_s` of the click: stop. The click is still sent, with no
    words (the CRM files it as no answer); what the microphone picked up is never turned into words
    and its audio is deleted, so office talk around a failed dial never reaches the CRM;
  * the call program still open but nobody heard for `dead_air_s`: a line left open, stop;
  * `max_call_s` at the latest.

After it stops: the words are made on a worker, one call at a time, oldest first, while recording
goes on; then the audio is deleted, the upload queued in the outbox and sent (never while a call is
being recorded). A transcription that fails keeps the audio and tries again (1, 2, 4 ... 30 minutes);
after `give_up_s` the audio is deleted and the call is sent without words, so it is never silently
lost. A PC clock ahead of the CRM's holds the calls in the outbox and the tray says to check the clock.
Nothing here logs a key or a word of a call.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import uuid
from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from typing import Any, Callable

from . import payload
from .api import ApiError, Offline

log = logging.getLogger("recorder")


class Phase(str, Enum):
    IDLE = "idle"
    RECORDING = "recording"
    TRANSCRIBING = "transcribing"
    UPLOADING = "uploading"


@dataclass(frozen=True)
class Timing:
    poll_s: float = 3.0
    quiet_s: float = 4.0
    no_sound_s: float = 60.0
    dead_air_s: float = 120.0
    max_call_s: float = 90 * 60.0
    sound_db: float = -45.0
    retry_first_s: float = 60.0
    retry_max_s: float = 30 * 60.0
    give_up_s: float = 24 * 3600.0


@dataclass(frozen=True)
class Reading:
    them_db: float = -120.0
    me_db: float = -120.0
    call_session: bool | None = None     # the call program plays on the call device; None = can't tell


@dataclass(frozen=True)
class Status:
    phase: Phase = Phase.IDLE
    connection: str = "unknown"          # not_set_up | unknown | connected | offline | refused
    problem: str = ""
    person: str = ""
    contact: str = ""                    # the call being recorded or transcribed
    last_call: str = ""
    queued: int = 0


class SystemClock:
    def mono(self) -> float:
        import time
        return time.monotonic()

    def wall(self) -> dt.datetime:
        return dt.datetime.now(dt.timezone.utc)


class _DoneJob:
    def __init__(self, fn: Callable[[], Any]) -> None:
        self._error = None
        self._value = None
        try:
            self._value = fn()
        except Exception as e:  # noqa: BLE001 - handed back by result()
            self._error = e

    def done(self) -> bool:
        return True

    def result(self):
        if self._error:
            raise self._error
        return self._value


def run_now(fn: Callable[[], Any]) -> _DoneJob:
    return _DoneJob(fn)


def _contact_name(intent: dict | None) -> str:
    return str(((intent or {}).get("contact") or {}).get("name") or "a contact")


def _delete(paths) -> None:
    for p in paths:
        try:
            os.remove(p)
        except FileNotFoundError:
            pass
        except OSError as e:
            log.warning("could not delete an audio file (%s); will try again at the next start", e.__class__.__name__)


@dataclass
class _Call:
    record: dict
    started_mono: float
    heard: bool = False
    heard_at: float | None = None
    session_seen: bool = False
    last_live: float = 0.0
    last_voice: float = 0.0


CLOCK_AHEAD = "Calls can't be sent: this computer's clock is ahead. Check the computer's clock."


class Controller:
    def __init__(self, *, timing: Timing, api, capture, transcriber, outbox, pending, clock=None,
                 run_async: Callable = run_now, new_id: Callable[[], str] = lambda: str(uuid.uuid4())) -> None:
        self.timing = timing
        self.api = api
        self.capture = capture
        self.transcriber = transcriber
        self.outbox = outbox
        self.pending = pending
        self.clock = clock or SystemClock()
        self.run_async = run_async
        self.new_id = new_id
        self.phase = Phase.IDLE
        self._used: set[int] = set()
        self._next_poll = 0.0
        self._last_answer = float("-inf")             # when the CRM last answered a poll
        self._answer_before = float("-inf")           # ... and the time before that
        self._call: _Call | None = None
        self._job = None
        self._job_record: dict | None = None
        self._status = Status(connection="not_set_up" if api is None else "unknown",
                              problem=self._not_set_up() if api is None else "")
        self._capture_problem = ""
        self._send_problem = ""

    # ── settings ─────────────────────────────────────────────────────────────────────────────────
    @staticmethod
    def _not_set_up() -> str:
        return "Not set up: open Settings and add the CRM address and the recorder key."

    def configure(self, *, timing: Timing | None = None, api: Any = ..., problem: str = "") -> None:
        """New settings (the person saved the settings file). `api` None = not set up."""
        if timing is not None:
            self.timing = timing
        if api is not ...:
            self.api = api
            self._next_poll = 0.0
            if api is None:
                self._set(connection="not_set_up", problem=problem or self._not_set_up())
            else:
                self._set(connection="unknown", problem="")

    # ── status ───────────────────────────────────────────────────────────────────────────────────
    def _set(self, **kw) -> None:
        self._status = replace(self._status, **kw)

    def status(self) -> Status:
        waiting = self.outbox.count() + sum(1 for r in self.pending.load_all() if r.get("ended_at"))
        if self.phase is Phase.TRANSCRIBING:
            waiting = max(0, waiting - 1)               # the call in hand is shown as the phase, not queued
        if self._call is not None:
            contact = _contact_name(self._call.record.get("intent"))
        elif self._job_record is not None:
            contact = _contact_name(self._job_record.get("intent"))
        else:
            contact = ""
        problem = self._status.problem or self._capture_problem or self._send_problem
        return replace(self._status, phase=self.phase, queued=waiting, problem=problem, contact=contact)

    # ── start-up ─────────────────────────────────────────────────────────────────────────────────
    def recover(self) -> None:
        """After a start: finish or delete what an earlier run left. A finished recording waits for its
        words; one cut off mid-call (a crash) is deleted with its audio; stray audio is deleted."""
        keep: set[str] = set()
        for rec in self.pending.load_all():
            folder = self.pending.folder
            if rec.get("ended_at") and rec.get("parts"):
                keep.update(os.path.normcase(os.path.abspath(p["path"])) for p in rec["parts"])
                if (rec.get("intent") or {}).get("id"):
                    self._used.add(rec["intent"]["id"])
                continue
            _delete(str(p) for p in Path(folder).glob(rec["call_id"] + "-*.wav"))
            self.pending.remove(rec["call_id"])
            log.info("a recording cut off by a restart was deleted (call %s)", rec["call_id"])
        _delete(str(p) for p in Path(self.pending.folder).glob("*.wav")
                if os.path.normcase(os.path.abspath(p)) not in keep)
        self._used.update(self.outbox.intent_ids())

    def shutdown(self) -> None:
        """Quit: a call being recorded is closed and kept, and a call being turned into words stays
        pending; the next start makes their words (recover)."""
        if self._call is not None:
            self._close_call("the recorder was closed")
        self.phase = Phase.IDLE

    # ── the loop ─────────────────────────────────────────────────────────────────────────────────
    def step(self) -> None:
        now = self.clock.mono()
        intent = self._poll(now)
        if intent is not None and intent.get("id") not in self._used:
            self._click(intent, now)
        if self._call is not None:
            self._watch(now)
        if self._job is not None:
            self._collect()
        if self._job is None:
            self._next_transcription()
            if self._job is not None:
                self._collect()                         # a job that is done at once (a fast or failed one)
        if self._call is None:
            self._send()
        self.phase = (Phase.RECORDING if self._call is not None
                      else Phase.TRANSCRIBING if self._job is not None else Phase.IDLE)

    def _click(self, intent: dict, now: float) -> None:
        """A Call click this recorder has not recorded yet (see the module's "Starting")."""
        if self._call is None:
            self._start(intent, now)
        elif not self._call.heard or self._call.heard_at > self._answer_before:
            log.info("a new Call click came before this call's sound: intent %s ends as no answer",
                     (self._call.record.get("intent") or {}).get("id"))
            self._call.heard = False                    # any sound so far is the new call's
            self._stop("a new Call click before any call sound")
            self._start(intent, now)
        else:
            self._used.add(intent["id"])
            log.info("a Call click during a call was ignored (intent %s)", intent["id"])

    def _poll(self, now: float) -> dict | None:
        if self.api is None or now < self._next_poll:
            return None
        self._next_poll = now + self.timing.poll_s
        try:
            answer = self.api.poll_intent()
        except Offline:
            self._set(connection="offline", problem="Can't reach the CRM. Is the internet on?")
            return None
        except ApiError as e:
            refused = e.status in (401, 403)
            self._set(connection="refused" if refused else "offline", problem=e.message)
            return None
        self._answer_before, self._last_answer = self._last_answer, now
        person = str((answer.get("user") or {}).get("name") or self._status.person)
        self._set(connection="connected", problem="", person=person)
        intent = answer.get("call_intent")
        return intent if isinstance(intent, dict) and isinstance(intent.get("id"), int) else None

    def _start(self, intent: dict, now: float) -> None:
        self._used.add(intent["id"])
        call_id = self.new_id()
        try:
            self.capture.start(call_id)
        except Exception as e:  # noqa: BLE001 - any device failure: say so, keep running
            self._capture_problem = "Couldn't record the last call: %s" % e
            log.warning("could not start recording call %s: %s", call_id, e)
            return
        self._capture_problem = ""
        record = {"call_id": call_id, "intent": intent, "person": self._status.person,
                  "started_at": payload.iso_utc(self.clock.wall()), "ended_at": None, "stop_reason": "",
                  "heard": False, "parts": [], "attempts": 0, "next_try": 0}
        self.pending.save(record)
        self._call = _Call(record=record, started_mono=now, last_live=now, last_voice=now)
        self.phase = Phase.RECORDING
        log.info("recording call %s (intent %s)", call_id, intent["id"])

    def _watch(self, now: float) -> None:
        call, t = self._call, self.timing
        r = self.capture.read()
        them = r.them_db >= t.sound_db
        me = r.me_db >= t.sound_db
        if r.call_session:
            call.session_seen = True
        if call.session_seen:
            live = r.call_session is not False          # the call program decides; a moment Windows can't answer is not an end
        elif r.call_session is None:
            live = them or (call.heard and me)          # Windows can't say: levels, the salesperson's too once heard
        else:
            live = False                                # no call program plays: other programs' sound is not a call
        if live:
            if not call.heard:
                call.heard_at = now
            call.heard = True
            call.last_live = now
        if them or me:
            call.last_voice = now
        elapsed = now - call.started_mono
        if elapsed >= t.max_call_s:
            self._stop("the %d-minute cap" % round(t.max_call_s / 60))
        elif not call.heard and elapsed >= t.no_sound_s:
            self._stop("no call sound")
        elif call.heard and now - call.last_live >= t.quiet_s:
            self._stop("call ended")
        elif call.heard and now - call.last_voice >= t.dead_air_s:
            self._stop("nobody spoke for %d s" % t.dead_air_s)

    def _close_call(self, reason: str) -> dict:
        """Stop the capture and keep the call's record (with its audio files) on disk."""
        call, self._call = self._call, None
        try:
            parts = list(self.capture.stop())
        except Exception as e:  # noqa: BLE001
            log.warning("stopping the recording failed: %s", e)
            parts = []
        rec = call.record
        rec.update(ended_at=payload.iso_utc(self.clock.wall()), stop_reason=reason, parts=parts,
                   heard=call.heard)
        self.pending.save(rec)
        log.info("call %s stopped: %s", rec["call_id"], reason)
        return rec

    def _stop(self, reason: str) -> None:
        """End the recording. Its words are made when the worker is free (_next_transcription); a click
        with no call sound is sent at once with no words, its audio deleted unheard."""
        rec = self._close_call(reason)
        if not rec["heard"]:
            self._finish(rec, [], "no call sound")

    # ── words ────────────────────────────────────────────────────────────────────────────────────
    def _next_transcription(self) -> None:
        """Start the words of the oldest finished recording that is due, one at a time."""
        now = self.clock.wall().timestamp()
        due = [r for r in self.pending.load_all() if r.get("ended_at") and r.get("next_try", 0) <= now]
        if not due:
            return
        rec = min(due, key=lambda r: (r["ended_at"], r["call_id"]))
        if rec.get("heard") is False:                   # recorded before any call sound, then a restart
            self._finish(rec, [], "no call sound")
            return
        hints = payload.vocabulary_hints(rec.get("intent"), rec.get("person"))
        parts = [p for p in rec.get("parts", []) if os.path.exists(p["path"])]
        self._job_record = rec
        self._job = self.run_async(lambda: self.transcriber.transcribe(parts, hints) if parts else [])

    def _collect(self) -> None:
        if not self._job.done():
            return
        rec, job = self._job_record, self._job
        self._job = self._job_record = None
        try:
            segments = job.result()
        except Exception as e:  # noqa: BLE001 - whatever Whisper raised: keep the audio, try again
            self._transcription_failed(rec, e)
            return
        self._finish(rec, segments, "")

    def _transcription_failed(self, rec: dict, error: Exception) -> None:
        rec["attempts"] = int(rec.get("attempts", 0)) + 1
        ended = dt.datetime.fromisoformat(rec["ended_at"])
        age = (self.clock.wall() - ended).total_seconds()
        log.warning("turning call %s into words failed (try %d): %s", rec["call_id"], rec["attempts"],
                    error.__class__.__name__)
        if age >= self.timing.give_up_s:
            self._finish(rec, [], "sent without words: they could not be made")
            return
        wait = min(self.timing.retry_max_s, self.timing.retry_first_s * 2 ** (rec["attempts"] - 1))
        rec["next_try"] = self.clock.wall().timestamp() + wait
        self.pending.save(rec)
        self._set(last_call="%s: couldn't make the words yet; trying again" % _contact_name(rec.get("intent")))

    def _finish(self, rec: dict, segments: list, note: str) -> None:
        _delete(p["path"] for p in rec.get("parts", []))
        intent = rec.get("intent") or {}
        body = payload.build_upload(rec["call_id"], intent.get("id"), dt.datetime.fromisoformat(rec["started_at"]),
                                    dt.datetime.fromisoformat(rec["ended_at"]), segments)
        self.outbox.add(body)
        self.pending.remove(rec["call_id"])
        log.info("call %s: %d segments made, audio deleted, queued to send", rec["call_id"], len(body["segments"]))
        self._set(last_call="%s at %s: %s" % (_contact_name(intent), _clock_text(rec["ended_at"]),
                                              note or "waiting to send"))

    # ── sending ──────────────────────────────────────────────────────────────────────────────────
    def _send(self) -> None:
        if self.api is None:
            return
        for r in self.outbox.drain(self.api.upload_call):
            if r.state != "waiting" or not r.clock_ahead:
                self._send_problem = ""
            if r.state == "sent":
                a = r.answer or {}
                log.info("call %s sent: %s%s", r.call_id, a.get("result"), " (again)" if a.get("duplicate") else "")
                if a.get("result") == "ignored":          # the contact was deleted for good meanwhile
                    self._swap_last_call("not kept, the contact was deleted")
                else:
                    where = "unmatched calls" if a.get("result") == "unmatched" else "the contact"
                    self._swap_last_call("sent to %s (%s)" % (where, a.get("outcome") or "filed"))
            elif r.state == "rejected":
                log.warning("call %s was refused by the CRM and set aside: %s", r.call_id, r.message)
                self._swap_last_call("not sent: %s" % r.message)
            elif r.clock_ahead:
                log.warning("call %s waits: this computer's clock is ahead of the CRM's", r.call_id)
                self._send_problem = CLOCK_AHEAD
            else:
                log.info("call %s waits to be sent: %s", r.call_id, r.message)

    def _swap_last_call(self, outcome: str) -> None:
        head = self._status.last_call.split(": ", 1)[0] if self._status.last_call else "Last call"
        self._set(last_call="%s: %s" % (head, outcome))


def _clock_text(iso: str) -> str:
    """A UTC time as the PC's local clock time, e.g. 10:06 AM."""
    try:
        return dt.datetime.fromisoformat(iso).astimezone().strftime("%I:%M %p").lstrip("0")
    except (ValueError, OSError):
        return iso
