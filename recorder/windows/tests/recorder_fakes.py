"""Stand-ins for the recorder's outside world: the clocks, the CRM, the sound card and Whisper. All
data is fictional (555-01xx numbers, example.com)."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from treadwell_recorder import api
from treadwell_recorder.machine import Reading

QUIET = Reading(them_db=-120.0, me_db=-120.0, call_session=False)
TALKING = Reading(them_db=-20.0, me_db=-120.0, call_session=True)
SESSION_SILENT = Reading(them_db=-120.0, me_db=-120.0, call_session=True)

DANA = {"id": 41, "contact_id": 21,
        "contact": {"id": 21, "name": "Dana Whitlow", "company": {"id": 10, "name": "Prairie Ridge Builders LLC"}},
        "phone": "913-555-0101", "created_at": "2026-11-04T10:05:00-06:00"}
LEE = {"id": 42, "contact_id": 22, "contact": {"id": 22, "name": "Lee Marsh", "company": None},
       "phone": "913-555-0102", "created_at": "2026-11-04T10:09:00-06:00"}


class Clock:
    """A monotonic clock and a wall clock that move together, only when the test says."""

    def __init__(self) -> None:
        self.t = 1000.0
        self.start_wall = dt.datetime(2026, 11, 4, 16, 5, 0, tzinfo=dt.timezone.utc)

    def mono(self) -> float:
        return self.t

    def wall(self) -> dt.datetime:
        return self.start_wall + dt.timedelta(seconds=self.t - 1000.0)

    def advance(self, seconds: float) -> None:
        self.t += seconds


class Api:
    """The CRM: answers polls with `intent` (or raises `poll_error`), keeps every upload."""

    def __init__(self) -> None:
        self.intent: dict | None = None
        self.person = {"id": 1, "name": "Avery Quill"}
        self.poll_error: Exception | None = None
        self.upload_error: Exception | None = None
        self.result = "interaction_created"
        self.polls = 0
        self.uploads: list[dict] = []
        self.filed: dict[str, dict] = {}

    def poll_intent(self) -> dict:
        self.polls += 1
        if self.poll_error:
            raise self.poll_error
        return {"ok": True, "user": self.person, "call_intent": self.intent}

    def upload_call(self, body: dict) -> dict:
        if self.upload_error:
            raise self.upload_error
        self.uploads.append(body)
        dup = body["recorder_call_id"] in self.filed
        answer = {"ok": True, "result": self.result, "duplicate": dup, "outcome": "answered",
                  "interaction_id": 1102, "unmatched_call_id": None}
        self.filed.setdefault(body["recorder_call_id"], body)
        return answer


class Capture:
    """The sound card: `start` makes a real (tiny) file per side so the tests can see it deleted."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.reading = QUIET
        self.started: list[str] = []
        self.stopped = 0
        self.fail_start: Exception | None = None
        self.recording = False

    def start(self, call_id: str) -> None:
        if self.fail_start:
            raise self.fail_start
        self.started.append(call_id)
        self.recording = True
        self.call_id = call_id
        for who in ("me", "them"):
            (self.folder / f"{call_id}-{who}-1.wav").write_bytes(b"RIFF")

    def read(self) -> Reading:
        return self.reading

    def stop(self) -> list[dict]:
        self.stopped += 1
        self.recording = False
        return [{"speaker": who, "path": str(self.folder / f"{self.call_id}-{who}-1.wav"), "offset_s": 0.0}
                for who in ("me", "them")]


class Transcriber:
    def __init__(self) -> None:
        self.segments = [
            {"speaker": "them", "start": 3.2, "end": 9.0, "text": " Oh hi Avery. Call me after the 15th."},
            {"speaker": "me", "start": 0.5, "end": 3.0, "text": "Hi Dana, it's Avery at Treadwell. "},
        ]
        self.error: Exception | None = None
        self.calls: list[tuple[list[dict], list[str]]] = []

    def transcribe(self, parts: list[dict], hints: list[str]) -> list[dict]:
        self.calls.append((parts, hints))
        if self.error:
            raise self.error
        return [dict(s) for s in self.segments]


class ManualJob:
    """A background job the test finishes by hand."""

    def __init__(self, fn) -> None:
        self.fn = fn
        self._done = False
        self._value = None
        self._error: BaseException | None = None

    def finish(self) -> None:
        try:
            self._value = self.fn()
        except BaseException as e:  # noqa: BLE001 - the job hands any failure back
            self._error = e
        self._done = True

    def done(self) -> bool:
        return self._done

    def result(self):
        if self._error:
            raise self._error
        return self._value


class Jobs:
    """run_async for the controller: `auto` finishes each job at once."""

    def __init__(self, auto: bool = True) -> None:
        self.auto = auto
        self.jobs: list[ManualJob] = []

    def __call__(self, fn) -> ManualJob:
        job = ManualJob(fn)
        self.jobs.append(job)
        if self.auto:
            job.finish()
        return job


OFFLINE = api.Offline("no network")
