"""The Call recorder's state machine (#847): idle -> recording -> transcribing -> uploading -> idle,
driven by a fake clock, fake sound readings, a fake CRM and a fake Whisper. Seam 4 of #845: when to
start, when to stop, the no-call-sound case, the upload's shape, the audio deleted, the queue."""
from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest

from recorder_fakes import (DANA, LEE, OFFLINE, QUIET, SESSION_SILENT, TALKING, Api, Capture, Clock, Jobs,
                            Transcriber)
from treadwell_recorder import api as api_mod
from treadwell_recorder.machine import Controller, Phase, Reading, Timing
from treadwell_recorder.outbox import Outbox, PendingCalls

IN_THE_FUTURE = "That time is in the future. Check the computer's clock."


class Rig:
    def __init__(self, tmp_path: Path, auto: bool = True, timing: Timing | None = None, api=True) -> None:
        self.tmp = tmp_path
        self.clock = Clock()
        self.api = Api() if api else None
        self.audio = tmp_path / "calls"
        self.audio.mkdir()
        self.capture = Capture(self.audio)
        self.transcriber = Transcriber()
        self.jobs = Jobs(auto=auto)
        self.outbox = Outbox(tmp_path / "outbox", wall=self.clock.wall)
        self.pending = PendingCalls(self.audio)
        self.c = Controller(timing=timing or Timing(), api=self.api, capture=self.capture,
                            transcriber=self.transcriber, outbox=self.outbox, pending=self.pending,
                            clock=self.clock, run_async=self.jobs)

    def step(self, seconds: float = 0.0, reading: Reading | None = None) -> None:
        if reading is not None:
            self.capture.reading = reading
        self.clock.advance(seconds)
        self.c.step()

    def run(self, seconds: float, reading: Reading | None = None, every: float = 0.5) -> None:
        """Step every `every` seconds for `seconds` with this reading."""
        if reading is not None:
            self.capture.reading = reading
        n = int(round(seconds / every))
        for _ in range(n):
            self.step(every)

    def audio_files(self) -> list[str]:
        return sorted(p.name for p in self.audio.glob("*.wav"))


@pytest.fixture
def rig(tmp_path):
    return Rig(tmp_path)


# ── polling: the heartbeat ───────────────────────────────────────────────────────────────────────
def test_idle_it_polls_every_three_seconds(rig):
    rig.step()
    assert rig.api.polls == 1
    rig.step(1.0)
    rig.step(1.0)
    assert rig.api.polls == 1
    rig.step(1.0)
    assert rig.api.polls == 2
    assert rig.c.status().connection == "connected"
    assert rig.c.status().person == "Avery Quill"


def test_without_a_click_nothing_is_recorded(rig):
    rig.run(30, TALKING)
    assert rig.capture.started == []
    assert rig.c.phase is Phase.IDLE


def test_not_set_up_it_never_calls_the_crm_and_says_so(tmp_path):
    rig = Rig(tmp_path, api=False)
    rig.run(10)
    assert rig.c.status().connection == "not_set_up"
    assert "Settings" in rig.c.status().problem


def test_a_refused_key_shows_the_crms_words(rig):
    rig.api.poll_error = api_mod.ApiError(401, "That recorder key is turned off. Ask the BD admin for a new one.")
    rig.step()
    s = rig.c.status()
    assert s.connection == "refused"
    assert "turned off" in s.problem


def test_offline_it_keeps_polling_and_says_offline(rig):
    rig.api.poll_error = OFFLINE
    rig.run(9)
    assert rig.api.polls == 3
    assert rig.c.status().connection == "offline"
    rig.api.poll_error = None
    rig.run(3)
    assert rig.c.status().connection == "connected"


# ── starting ─────────────────────────────────────────────────────────────────────────────────────
def test_a_fresh_click_starts_recording_at_once(rig):
    rig.api.intent = DANA
    rig.step()
    assert rig.c.phase is Phase.RECORDING
    assert len(rig.capture.started) == 1
    uuid.UUID(rig.capture.started[0])                 # the recorder's own call id is a UUID
    assert rig.c.status().contact == "Dana Whitlow"


def test_a_recorder_that_cannot_record_says_why_and_does_not_retry_the_same_click(rig):
    rig.capture.fail_start = RuntimeError("no loopback for 'Headset'")
    rig.api.intent = DANA
    rig.step()
    assert rig.c.phase is Phase.IDLE
    assert "Couldn't record" in rig.c.status().problem
    rig.capture.fail_start = None
    rig.run(9)
    assert rig.capture.started == []
    assert rig.api.uploads == []


# ── stopping ─────────────────────────────────────────────────────────────────────────────────────
def test_it_stops_when_the_call_sound_has_been_quiet_for_four_seconds(rig):
    rig.api.intent = DANA
    rig.step()
    rig.run(30, TALKING)
    rig.run(3, QUIET)
    assert rig.c.phase is Phase.RECORDING
    rig.run(1.5, QUIET)
    assert rig.capture.stopped == 1
    assert rig.c.phase is Phase.IDLE
    assert len(rig.api.uploads) == 1


def test_a_silent_moment_on_a_live_call_does_not_stop_it(rig):
    """Phone Link's call session (svchost.exe on the call device) stays active while nobody talks."""
    rig.api.intent = DANA
    rig.step()
    rig.run(10, TALKING)
    rig.run(40, SESSION_SILENT)
    assert rig.c.phase is Phase.RECORDING
    rig.run(5, QUIET)
    assert rig.c.phase is Phase.IDLE


def test_without_session_readings_the_salesperson_talking_keeps_it_going(rig):
    """When Windows can't say which program plays, the levels decide: either side talking is a call."""
    rig.api.intent = DANA
    rig.step()
    rig.run(5, Reading(them_db=-25.0, me_db=-120.0, call_session=None))
    rig.run(20, Reading(them_db=-120.0, me_db=-25.0, call_session=None))
    assert rig.c.phase is Phase.RECORDING
    rig.run(5, Reading(them_db=-120.0, me_db=-120.0, call_session=None))
    assert rig.c.phase is Phase.IDLE


def test_it_stops_at_the_ninety_minute_cap(rig):
    rig.api.intent = DANA
    rig.step()
    rig.run(90 * 60 - 5, TALKING, every=5)
    assert rig.c.phase is Phase.RECORDING
    rig.run(10, TALKING, every=5)
    assert rig.capture.stopped == 1
    assert len(rig.api.uploads) == 1


def test_a_session_left_open_with_no_sound_for_two_minutes_ends_it(rig):
    rig.api.intent = DANA
    rig.step()
    rig.run(10, TALKING)
    rig.run(115, SESSION_SILENT, every=5)
    assert rig.c.phase is Phase.RECORDING
    rig.run(10, SESSION_SILENT, every=5)
    assert rig.c.phase is Phase.IDLE


def test_a_click_with_no_call_sound_in_a_minute_is_sent_without_the_microphones_words(rig):
    """No call: still filed (the CRM reads no words as no answer), but the office talk the microphone
    picked up is never turned into words or sent, and its audio is deleted."""
    rig.api.intent = DANA
    rig.step()
    rig.run(55, Reading(them_db=-120.0, me_db=-25.0, call_session=False))
    assert rig.c.phase is Phase.RECORDING                   # the microphone alone is not call sound
    rig.run(6, QUIET)
    assert rig.capture.stopped == 1
    body = rig.api.uploads[0]
    assert body["intent_id"] == 41
    assert body["segments"] == []
    assert body["speech_seconds"] == {"me": 0.0, "them": 0.0}
    assert rig.transcriber.calls == []
    assert rig.audio_files() == []


def test_other_programs_sound_on_the_call_device_is_not_a_call_when_windows_says_no_call_program(rig):
    """Music or a video in the browser on the headset: Windows answers that no call program plays, so
    it is not call sound, and the salesperson talking over it never keeps a failed dial recording."""
    rig.api.intent = DANA
    rig.step()
    rig.run(55, Reading(them_db=-20.0, me_db=-25.0, call_session=False))
    assert rig.c.phase is Phase.RECORDING
    rig.run(6, Reading(them_db=-20.0, me_db=-25.0, call_session=False))
    assert rig.capture.stopped == 1
    assert rig.api.uploads[0]["segments"] == []
    assert rig.transcriber.calls == []


def test_quitting_before_any_call_sound_never_makes_words_of_the_microphone(rig, tmp_path):
    rig.api.intent = DANA
    rig.step()
    rig.run(20, Reading(them_db=-120.0, me_db=-25.0, call_session=False))
    rig.c.shutdown()
    again = Controller(timing=Timing(), api=rig.api, capture=rig.capture, transcriber=rig.transcriber,
                       outbox=rig.outbox, pending=rig.pending, clock=rig.clock, run_async=rig.jobs)
    again.recover()
    rig.clock.advance(3)
    again.step()
    assert [b["segments"] for b in rig.api.uploads] == [[]]
    assert rig.transcriber.calls == []
    assert rig.audio_files() == []


# ── a new click while the last call is still in hand ─────────────────────────────────────────────
def test_a_second_click_before_any_call_sound_records_the_second_call_for_its_own_contact(rig):
    """Dana's dial never connected; 20 s later the salesperson calls Lee and talks. Lee's words go to
    Lee, and Dana's click is sent with no words (no answer)."""
    rig.api.intent = DANA
    rig.step()
    rig.run(20, QUIET)
    rig.api.intent = LEE
    rig.run(30, TALKING)
    rig.run(6, QUIET)
    assert len(rig.capture.started) == 2
    by_intent = {b["intent_id"]: b for b in rig.api.uploads}
    assert set(by_intent) == {41, 42}
    assert by_intent[41]["segments"] == []
    assert by_intent[42]["segments"] != []
    assert by_intent[42]["recorder_call_id"] == rig.capture.started[1]
    assert len(rig.transcriber.calls) == 1
    assert "Lee Marsh" in rig.transcriber.calls[0][1]
    assert rig.audio_files() == []


def test_a_click_during_a_call_is_ignored_and_never_arms_the_recorder_later(rig):
    rig.api.upload_error = OFFLINE                          # the CRM never retires Lee's click
    rig.api.intent = DANA
    rig.step()
    rig.run(10, TALKING)
    rig.api.intent = LEE
    rig.run(20, TALKING)
    rig.run(5, QUIET)
    assert rig.c.phase is not Phase.RECORDING
    rig.run(60, QUIET)
    assert len(rig.capture.started) == 1


def test_a_click_while_the_last_call_is_turned_into_words_is_recorded(tmp_path):
    """Calling down a list: the next call starts before Whisper has finished the last one."""
    rig = Rig(tmp_path, auto=False)
    rig.api.intent = DANA
    rig.step()
    rig.run(10, TALKING)
    rig.run(5, QUIET)
    assert rig.c.phase is Phase.TRANSCRIBING
    rig.api.intent = LEE
    rig.run(3)
    assert rig.c.phase is Phase.RECORDING
    assert len(rig.capture.started) == 2
    assert rig.c.status().contact == "Lee Marsh"
    rig.run(10, TALKING)
    rig.run(5, QUIET)
    assert rig.capture.stopped == 2
    assert len(rig.jobs.jobs) == 1                          # one Whisper job at a time
    rig.jobs.jobs[0].finish()
    rig.run(1)
    assert [b["intent_id"] for b in rig.api.uploads] == [41]
    assert len(rig.jobs.jobs) == 2                          # Lee's call next
    rig.jobs.jobs[1].finish()
    rig.run(1)
    assert [b["intent_id"] for b in rig.api.uploads] == [41, 42]
    assert rig.audio_files() == []
    assert rig.c.phase is Phase.IDLE


def test_a_transcription_retry_never_stops_a_new_click_being_recorded(tmp_path):
    rig = Rig(tmp_path, auto=False)
    rig.transcriber.error = RuntimeError("model download failed")
    rig.api.intent = DANA
    rig.step()
    rig.run(10, TALKING)
    rig.run(5, QUIET)
    rig.jobs.jobs[-1].finish()
    rig.run(1)
    rig.transcriber.error = None
    rig.run(65, QUIET)
    assert len(rig.jobs.jobs) == 2 and not rig.jobs.jobs[1].done()   # the retry is under way
    rig.api.intent = LEE
    rig.run(3)
    assert rig.c.phase is Phase.RECORDING


# ── busy: the heartbeat goes on ──────────────────────────────────────────────────────────────────
def test_while_recording_and_transcribing_it_keeps_polling(tmp_path):
    rig = Rig(tmp_path, auto=False)
    rig.api.intent = DANA
    rig.step()
    polls = rig.api.polls
    rig.run(30, TALKING)
    assert rig.api.polls >= polls + 9
    rig.run(5, QUIET)
    assert rig.c.phase is Phase.TRANSCRIBING
    polls = rig.api.polls
    rig.run(30, QUIET)
    assert rig.api.polls >= polls + 9
    assert len(rig.capture.started) == 1
    rig.jobs.jobs[-1].finish()
    rig.step(0.5)
    assert rig.api.uploads[0]["intent_id"] == 41


def test_the_same_click_is_never_recorded_twice(rig):
    """The CRM keeps handing out an intent until the upload lands; a queued call must not re-arm it."""
    rig.api.upload_error = OFFLINE
    rig.api.intent = DANA
    rig.step()
    rig.run(10, TALKING)
    rig.run(5, QUIET)
    assert rig.outbox.count() == 1
    rig.run(30, QUIET)
    assert len(rig.capture.started) == 1


def test_a_second_click_after_the_first_call_is_a_second_recording(rig):
    rig.api.intent = DANA
    rig.step()
    rig.run(10, TALKING)
    rig.run(5, QUIET)
    rig.api.intent = LEE
    rig.run(3)
    assert len(rig.capture.started) == 2
    assert rig.capture.started[0] != rig.capture.started[1]


def test_a_click_already_waiting_in_the_queue_after_a_restart_is_not_recorded(rig, tmp_path):
    rig.api.upload_error = OFFLINE
    rig.api.intent = DANA
    rig.step()
    rig.run(10, TALKING)
    rig.run(5, QUIET)
    again = Controller(timing=Timing(), api=rig.api, capture=rig.capture, transcriber=rig.transcriber,
                       outbox=Outbox(tmp_path / "outbox", wall=rig.clock.wall), pending=rig.pending,
                       clock=rig.clock, run_async=rig.jobs)
    again.recover()
    rig.clock.advance(3)
    again.step()
    assert len(rig.capture.started) == 1


# ── transcribing, the audio, the upload ──────────────────────────────────────────────────────────
def test_the_upload_has_the_contracts_shape(rig):
    rig.api.intent = DANA
    rig.step()
    started = rig.clock.wall()
    rig.run(95, TALKING)
    rig.run(5, QUIET)
    body = rig.api.uploads[0]
    assert set(body) == {"recorder_call_id", "intent_id", "started_at", "ended_at", "segments", "speech_seconds"}
    assert body["recorder_call_id"] == rig.capture.started[0]
    assert body["intent_id"] == 41
    assert body["started_at"] == started.isoformat(timespec="seconds")
    assert body["started_at"].endswith("+00:00")
    assert body["ended_at"] > body["started_at"]
    assert body["segments"] == [
        {"speaker": "me", "start": 0.5, "end": 3.0, "text": "Hi Dana, it's Avery at Treadwell."},
        {"speaker": "them", "start": 3.2, "end": 9.0, "text": "Oh hi Avery. Call me after the 15th."},
    ]
    assert body["speech_seconds"] == {"me": 2.5, "them": 5.8}
    json.dumps(body)


def test_the_audio_is_deleted_once_the_words_exist(tmp_path):
    rig = Rig(tmp_path, auto=False)
    rig.api.intent = DANA
    rig.step()
    rig.run(10, TALKING)
    assert len(rig.audio_files()) == 2
    rig.run(5, QUIET)
    assert len(rig.audio_files()) == 2                  # still transcribing
    rig.jobs.jobs[-1].finish()
    rig.step(0.5)
    assert rig.audio_files() == []
    assert list(rig.audio.glob("*.json")) == []


def test_whisper_gets_the_contact_the_company_the_salesperson_and_treadwell(rig):
    rig.api.intent = DANA
    rig.step()
    rig.run(10, TALKING)
    rig.run(5, QUIET)
    parts, hints = rig.transcriber.calls[0]
    assert {p["speaker"] for p in parts} == {"me", "them"}
    for word in ("Dana Whitlow", "Prairie Ridge Builders LLC", "Avery Quill", "Treadwell"):
        assert word in hints


def test_a_failed_transcription_keeps_the_audio_and_tries_again(rig):
    rig.transcriber.error = RuntimeError("model download failed")
    rig.api.intent = DANA
    rig.step()
    rig.run(10, TALKING)
    rig.run(5, QUIET)
    assert rig.api.uploads == []
    assert len(rig.audio_files()) == 2
    assert rig.c.status().queued == 1
    rig.transcriber.error = None
    rig.run(30, QUIET)
    assert rig.api.uploads == []                        # waits before trying again
    rig.run(40, QUIET)
    assert len(rig.api.uploads) == 1
    assert rig.audio_files() == []


def test_a_call_that_never_transcribes_is_sent_without_words_after_a_day(rig):
    rig.transcriber.error = RuntimeError("broken")
    rig.api.intent = DANA
    rig.step()
    rig.run(10, TALKING)
    rig.run(5, QUIET)
    rig.run(25 * 3600, QUIET, every=600)
    assert len(rig.api.uploads) == 1
    assert rig.api.uploads[0]["segments"] == []
    assert rig.audio_files() == []


# ── offline: queued on disk, sent once ───────────────────────────────────────────────────────────
def test_an_offline_call_is_sent_once_when_back_online(rig):
    rig.api.upload_error = OFFLINE
    rig.api.intent = DANA
    rig.step()
    rig.run(10, TALKING)
    rig.run(5, QUIET)
    assert rig.api.uploads == []
    assert rig.outbox.count() == 1
    assert rig.c.status().queued == 1
    assert rig.audio_files() == []                      # the words wait, not the audio
    rig.api.upload_error = None
    rig.run(120, QUIET)
    assert len(rig.api.uploads) == 1
    assert rig.outbox.count() == 0
    rig.run(600, QUIET, every=5)
    assert len(rig.api.uploads) == 1
    assert "sent" in rig.c.status().last_call


def test_a_call_on_a_contact_deleted_meanwhile_says_it_was_not_kept(rig):
    """The CRM drops a recording whose contact was deleted for good after the Call click (#853)."""
    rig.api.intent = DANA
    rig.api.result = "ignored"
    rig.step()
    rig.run(10, TALKING)
    rig.run(5, QUIET)
    rig.run(120, QUIET)
    assert len(rig.api.uploads) == 1
    assert rig.c.status().last_call.endswith(": not kept, the contact was deleted"), rig.c.status().last_call


def test_nothing_is_sent_while_a_call_is_being_recorded(rig):
    rig.api.upload_error = OFFLINE
    rig.api.intent = DANA
    rig.step()
    rig.run(10, TALKING)
    rig.run(5, QUIET)
    rig.api.upload_error = None
    rig.api.intent = LEE
    rig.step(3)
    assert rig.c.phase is Phase.RECORDING
    rig.run(300, TALKING, every=5)
    assert rig.api.uploads == []


# ── a crash or a restart ─────────────────────────────────────────────────────────────────────────
def test_after_a_restart_a_finished_recording_is_transcribed_and_a_broken_one_deleted(rig):
    finished = {"call_id": "11111111-1111-4111-8111-111111111111", "intent": DANA, "person": "Avery Quill",
                "started_at": "2026-11-04T16:00:00+00:00", "ended_at": "2026-11-04T16:01:00+00:00",
                "stop_reason": "call ended", "attempts": 0, "next_try": 0,
                "parts": [{"speaker": "me", "path": str(rig.audio / "1111-me-1.wav"), "offset_s": 0.0}]}
    (rig.audio / "1111-me-1.wav").write_bytes(b"RIFF")
    rig.pending.save(finished)
    broken = dict(finished, call_id="22222222-2222-4222-8222-222222222222", ended_at=None, parts=[])
    (rig.audio / "22222222-2222-4222-8222-222222222222-them-1.wav").write_bytes(b"RIFF")
    rig.pending.save(broken)
    (rig.audio / "stray-them-1.wav").write_bytes(b"RIFF")
    rig.c.recover()
    rig.step()
    assert [b["recorder_call_id"] for b in rig.api.uploads] == [finished["call_id"]]
    assert rig.audio_files() == []
    assert list(rig.audio.glob("*.json")) == []


def test_quitting_mid_call_keeps_the_recording_for_the_next_start(rig, tmp_path):
    rig.api.intent = DANA
    rig.step()
    rig.run(10, TALKING)
    rig.c.shutdown()
    assert rig.capture.stopped == 1
    assert rig.api.uploads == []
    assert len(rig.audio_files()) == 2
    again = Rig.__new__(Rig)
    again.__dict__.update(rig.__dict__)
    again.c = Controller(timing=Timing(), api=rig.api, capture=rig.capture, transcriber=rig.transcriber,
                         outbox=rig.outbox, pending=rig.pending, clock=rig.clock, run_async=rig.jobs)
    again.c.recover()
    again.step(3)
    assert [b["intent_id"] for b in rig.api.uploads] == [41]
    assert rig.audio_files() == []


def test_the_tray_says_what_is_happening():
    from treadwell_recorder.machine import Status
    from treadwell_recorder.tray import describe, kind
    s = Status(phase=Phase.RECORDING, connection="connected", person="Avery Quill", contact="Dana Whitlow")
    tip, lines = describe(s)
    assert lines[:3] == ["Recording the call with Dana Whitlow", "Connected as Avery Quill", "No calls yet"]
    assert kind(s) == "recording"
    s = Status(connection="refused", problem="That recorder key is not valid.", last_call="Dana Whitlow: sent",
               queued=2)
    tip, lines = describe(s)
    assert "That recorder key is not valid." in tip
    assert lines[2:] == ["Last call: Dana Whitlow: sent", "Waiting to send: 2 calls"]
    assert kind(s) == "off"
    assert kind(Status(connection="connected")) == "ok"


def test_once_the_call_program_was_seen_other_sound_on_the_device_does_not_hold_the_call_open(rig):
    """Proven on Hanz's PC: svchost.exe played the whole call and stopped when it ended. Music in a
    browser on the same device after the hang-up must not keep the recording going."""
    rig.api.intent = DANA
    rig.step()
    rig.run(30, TALKING)
    rig.run(4.5, Reading(them_db=-20.0, me_db=-120.0, call_session=False))
    assert rig.c.phase is Phase.IDLE


def test_a_moment_windows_cannot_answer_does_not_end_a_call(rig):
    rig.api.intent = DANA
    rig.step()
    rig.run(10, TALKING)
    rig.run(10, Reading(them_db=-120.0, me_db=-120.0, call_session=None))
    assert rig.c.phase is Phase.RECORDING


# ── the computer's clock ─────────────────────────────────────────────────────────────────────────
def test_a_clock_running_ahead_keeps_the_call_and_says_check_the_clock(rig):
    rig.api.upload_error = api_mod.ApiError(
        400, "Some fields need fixing.", {"started_at": IN_THE_FUTURE, "ended_at": IN_THE_FUTURE})
    rig.api.intent = DANA
    rig.step()
    rig.run(10, TALKING)
    rig.run(5, QUIET)
    assert rig.outbox.count() == 1
    assert "clock" in rig.c.status().problem
    rig.api.upload_error = None
    rig.run(30, QUIET)
    assert len(rig.api.uploads) == 1
    assert rig.outbox.count() == 0
    assert "clock" not in rig.c.status().problem
