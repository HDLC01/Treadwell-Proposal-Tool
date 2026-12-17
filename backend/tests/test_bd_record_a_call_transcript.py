"""Record a Call's transcript (#885), seam 1: how a one-voice-track call went, and the transcript route,
against the real app and a real Postgres.

    POST /api/bd/interactions/{id}/transcript      the person who recorded the call, or a BD admin
         {"segments": [{"start": 0.0, "end": 1.2, "text": "Hello?"}, ...]}   Whisper's words, in the browser

The page makes the transcript with Whisper on the computer and sends its segments. The server keeps them
as ONE voice track (the phone was on speaker, so who said what is not known), decides how the call went
with the Call recorder's own opening-words rule (bd.recorder.call_outcome) read through that one track,
and files it: the outcome moves the week's count and Last connection like any call, and the call summary
worker picks the call up. What a person picked wins over what the recording says. A recording with no
speech is a No answer, and its audio stays.

HOW ONE TRACK IS READ (bd.recordings.heard_outcome). The speech is read a SENTENCE at a time (Whisper's
segments run on from each other and often hold both voices, so a segment or a pause alone cannot say
where the other side stopped). The other side's OPENING is the first sentences, up to the first of: a
pause of TURN_GAP_S (1 s) or more, a sound such as the beep (Whisper's note on it), a question
("Hello?"), or a voicemail greeting or the network's message. Everything after it is the salesperson's.
The opening's seconds stand for "they spoke briefly" (under 45 s, a greeting or the network decides), and
all the speech for "someone talked" (3 s or more, in more than one sentence, is a live talk: one sentence
alone is one side, such as the salesperson's "Nobody's picking up"). "Voicemail" alone is a greeting only
as the first thing heard ("This is Dana's voicemail."); later it may be the salesperson's ("Did you get
my voicemail?"). Whisper's notes on sounds ([BLANK_AUDIO], (phone ringing), *beep*) are not speech.

The fixture seed (bd/ops/fixture_seed.py), its business day pinned to Wed 2026-11-04:
    users     1 Avery Quill (salesperson)  2 Blair Fenn (salesperson)  3 Casey Moret (assistant)
              4 Devon Hale (manager)  5 Emery Stoll (admin)
    contacts  21 Dana Whitlow (Avery's), 23 Marisa Cole (Avery's, no next step)
Everything is made up: names, 555-01xx numbers, the words.
"""
from __future__ import annotations

import datetime as dt
import logging
import pathlib
import re
import time

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from bd import bizdate, call_summary_worker, recorder, recordings
from bd import config as bd_config

AVERY, BLAIR, CASEY, DEVON, EMERY = 1, 2, 3, 4, 5
DANA, MARISA = 21, 23
WEBM = b"\x1aE\xdf\xa3" + b"MADE-UP-AUDIO" * 40
GREETING = "Hi, you've reached Dana Whitlow. Please leave a message after the tone."
SECRET = "Purple-Walrus-Sealer"            # a word of the call: never in a log line


def seg(start, end, text):
    return {"start": start, "end": end, "text": text}


# ── how a one-track call went: the Call recorder's rule, read through one voice track ────────────
# Each case is worked by hand. them = the first turn's seconds; spoke = every turn's seconds.
CASES = [
    # nobody said a word
    ("nobody", [], "no_answer"),
    # it rang out and the salesperson muttered: spoke 0.6 s, under 3 s
    ("muttered", [seg(28.0, 28.6, "No answer.")], "no_answer"),
    # "Hello?", a 1.2 s pause, then a talk: them 0.8 s, spoke 0.8 + 4.0 + 2.8 = 7.6 s, no greeting
    ("hello then a talk", [seg(3.0, 3.8, "Hello?"),
                           seg(5.0, 9.0, "Hi Dana, it's Avery at Treadwell. Do you have a minute?"),
                           seg(9.3, 12.1, "Sure, what's up?")], "answered"),
    # the greeting (6.5 s), a 1.5 s pause at the tone, then a message: a greeting in the opening, and
    # the salesperson spoke after it
    ("voicemail, message left", [seg(4.0, 10.5, GREETING),
                                 seg(12.0, 20.0, "Hi Dana, it's Avery at Treadwell. Call me at 816-555-0101.")],
     "voicemail"),
    # the greeting and nothing after it: hung up at the tone
    ("voicemail, hung up", [seg(4.0, 10.5, GREETING)], "no_answer"),
    # a 50 s message after a 6.5 s greeting: spoke 56.5 s, but they (the opening) spoke under 45 s
    ("voicemail, long message", [seg(4.0, 10.5, GREETING),
                                 seg(12.0, 62.0, "Hi Dana, it's Avery at Treadwell about the warehouse floor.")],
     "voicemail"),
    # the phone network in the opening
    ("the network", [seg(2.0, 6.0, "The number you have dialed is not in service. Please check the number.")],
     "no_answer"),
    # "voicemail" said later, in the salesperson's turn: never the greeting
    ("voicemail said in the talk", [seg(3.0, 4.2, "Hello, Dana speaking."),
                                    seg(5.5, 9.5, "Hi Dana, it's Avery. I got your voicemail about the floor.")],
     "answered"),
    # no pause at all (0.3 s): one turn, 0.8 + 3.9 = 4.7 s, no greeting
    ("no pause", [seg(3.0, 3.8, "Hello?"), seg(4.1, 8.0, "Hi Dana, it's Avery at Treadwell.")], "answered"),
    # Whisper's guess on near silence: 0.9 s
    ("a guess on silence", [seg(0.0, 0.9, "Thank you.")], "no_answer"),
    # only Whisper's notes on sounds: 30 s of [BLANK_AUDIO] is no speech at all
    ("only notes on sounds", [seg(0.0, 30.0, "[BLANK_AUDIO]"), seg(30.0, 32.0, "(phone ringing)"),
                              seg(33.0, 34.0, " *beep* ")], "no_answer"),
    # ── Whisper's timestamps run on from each other (the next start is the last end): no pause to go by ──
    # the message straight after the greeting: the greeting ends the opening, the message is after it
    ("voicemail, no pause before the message",
     [seg(0.0, 7.2, "Hi, you have reached Dana Whitlow. Please leave a message after the tone."),
      seg(7.2, 16.0, "Hi Dana, it is Avery at Treadwell, call me back at 816-555-0101.")], "voicemail"),
    # the greeting heard as two segments, then the message, none of them apart
    ("voicemail, greeting in two segments",
     [seg(0.0, 3.0, "Hi, you've reached Dana Whitlow."), seg(3.0, 6.0, "Please leave a message after the tone."),
      seg(6.0, 14.0, "Hi Dana, it's Avery at Treadwell. Call me back.")], "voicemail"),
    # the beep (Whisper's note on it) between the greeting and the message, 0.6 s in all: the beep ends it
    ("voicemail, the beep between",
     [seg(2.0, 6.0, "This is Dana, I can't take your call. Please leave a message after the tone."),
      seg(6.0, 6.5, "*beep*"), seg(6.6, 14.0, "Hi Dana, it's Avery at Treadwell. Call me back.")], "voicemail"),
    # "Hello?" and the salesperson in ONE segment: the question ends the opening, so "voicemail" said
    # after it is the talk
    ("hello and the reply in one segment",
     [seg(2.0, 6.5, "Hello? Hi Dana, it is Avery. I left you a voicemail last week."),
      seg(6.5, 12.0, "Oh right, yes, send it over.")], "answered"),
    # short pauses (0.4 s, 0.3 s): "not available" and "try again later" said in the talk, never the network
    ("not available said in a short talk",
     [seg(2.0, 2.6, "Hello?"), seg(3.0, 6.0, "Hi Dana, it's Avery at Treadwell. Got a minute?"),
      seg(6.3, 9.0, "Not really, I am not available today, try again later."), seg(9.2, 10.0, "Sure, will do.")],
     "answered"),
    # no question, no pause: "voicemail" said by the salesperson inside the opening is not a greeting
    ("my voicemail, said in the opening",
     [seg(2.0, 9.0, "Dana speaking. Hi Dana, it's Avery. Did you get my voicemail?"),
      seg(9.0, 12.0, "I did, thanks.")], "answered"),
    # "voicemail" as the first thing heard is the greeting
    ("this is the voicemail of",
     [seg(1.0, 5.0, "This is the voicemail of Dana Whitlow. I'll call you back."),
      seg(5.0, 12.0, "Hi Dana, it's Avery at Treadwell. Call me back.")], "voicemail"),
    # it rang out and only the salesperson spoke, one sentence of 4 s: one side, not a talk
    ("one sentence alone", [seg(10.0, 14.0, "Nobody is picking up, I will try tomorrow")], "no_answer"),
    # the network's message in two sentences: it is the opening, and nobody answered
    ("the network in two sentences",
     [seg(2.0, 7.0, "We're sorry. The number you have dialed is not in service.")], "no_answer"),
]


@pytest.mark.parametrize("segments,want", [(s, w) for _n, s, w in CASES], ids=[n for n, _s, _w in CASES])
def test_how_a_one_track_call_went(segments, want):
    assert recordings.heard_outcome(segments) == want


def test_the_segments_are_read_in_time_order():
    shuffled = [seg(9.3, 12.1, "Sure, what's up?"), seg(3.0, 3.8, "Hello?"),
                seg(5.0, 9.0, "Hi Dana, it's Avery at Treadwell. Do you have a minute?")]
    assert recordings.heard_outcome(shuffled) == "answered"
    assert recordings.transcript_text(shuffled) == (
        "Hello?\nHi Dana, it's Avery at Treadwell. Do you have a minute? Sure, what's up?")


def test_it_is_the_call_recorders_own_rule(monkeypatch):
    """Reused, not forked: the one-track reading hands the Call recorder's call_outcome its sentences,
    the opening as theirs, with the one-track greeting words."""
    seen = []

    def spy(segments, them_seconds, spoke_seconds=None, greeting=recorder.GREETING):
        seen.append(([(s["speaker"], s["text"]) for s in segments], them_seconds, spoke_seconds, greeting))
        return "voicemail"
    monkeypatch.setattr(recorder, "call_outcome", spy)
    assert recordings.heard_outcome([seg(4.0, 10.5, GREETING), seg(12.0, 20.0, "Call me back.")]) == "voicemail"
    (said, them, spoke, greeting), = seen
    assert said == [("them", "Hi, you've reached Dana Whitlow."), ("them", "Please leave a message after the tone."),
                    ("me", "Call me back.")]
    assert them == pytest.approx(6.5) and spoke == pytest.approx(14.5)
    assert greeting is recordings.ONE_TRACK_GREETING


def test_a_long_segment_is_read_a_sentence_at_a_time_in_its_own_time():
    """A segment's sentences share its time by their length, and run on from each other."""
    got = recordings.sentences([seg(2.0, 6.0, "Hello? Hi Dana, it's Avery."), seg(6.0, 7.0, "Hi.")])
    assert [s["text"] for s in got] == ["Hello?", "Hi Dana, it's Avery.", "Hi."]
    assert got[0]["start"] == 2.0 and got[1]["start"] == pytest.approx(got[0]["end"]) and got[1]["end"] == 6.0
    assert got[0]["end"] - got[0]["start"] < got[1]["end"] - got[1]["start"], "the shorter sentence, the less time"


def test_one_track_greeting_words():
    g = recordings.ONE_TRACK_GREETING
    assert g.search("This is Dana's voicemail. Leave it there.") and g.search("Please leave a message.")
    assert g.search("You have reached the mailbox of Dana.") and g.search("At the tone, please record your message.")
    assert not g.search("Dana speaking. Did you get my voicemail?"), "voicemail later on may be the salesperson's"


def test_the_call_recorders_rule_is_unchanged_for_two_tracks():
    """spoke_seconds defaults to them_seconds: the Call recorder's calls read exactly as before."""
    hello = [{"speaker": "them", "start": 0.0, "end": 0.8, "text": "Hello?"},
             {"speaker": "me", "start": 1.0, "end": 9.0, "text": "Hi, it's Avery at Treadwell."}]
    assert recorder.call_outcome(hello, 0.8) == "no_answer"
    assert recorder.call_outcome(hello, 0.8, spoke_seconds=8.8) == "answered"


def test_the_transcript_is_one_voice_track_a_line_per_turn_without_notes_on_sounds():
    segments = [seg(0.0, 25.0, "[BLANK_AUDIO]"), seg(25.0, 25.8, "Hello?"),
                seg(27.0, 31.0, "Hi Dana [laughs] it's  Avery at Treadwell."), seg(31.2, 33.0, "Oh, hi Avery.")]
    assert recordings.transcript_text(segments) == "Hello?\nHi Dana it's Avery at Treadwell. Oh, hi Avery."
    # A sound (the beep) between two stretches of speech starts a new line, however short the pause.
    assert recordings.transcript_text([seg(0.0, 4.0, "Please leave a message after the tone."), seg(4.0, 4.4, "*beep*"),
                                       seg(4.5, 8.0, "Hi Dana, it's Avery.")]) == (
        "Please leave a message after the tone.\nHi Dana, it's Avery.")
    assert recordings.transcript_text([seg(0.0, 2.0, "(silence)")]) is None
    assert recordings.transcript_text([]) is None


# Whisper's notes on sounds as the rule was first written: a regular expression whose time grows with the
# square of a text full of "[" or "(" (CodeQL py/polynomial-redos). It is the reference the linear scan that
# replaced it must agree with, read here on short texts only.
NOISE_AS_FIRST_WRITTEN = re.compile(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*")


@settings(max_examples=500, deadline=None)
@given(st.text(alphabet="[]()* ab.?", max_size=30))
def test_notes_on_sounds_are_found_exactly_as_the_first_rule_found_them(text):
    assert recordings.strip_notes(text) == (NOISE_AS_FIRST_WRITTEN.sub(" ", text),
                                            bool(NOISE_AS_FIRST_WRITTEN.search(text)))
    want = re.sub(r"\s+", " ", NOISE_AS_FIRST_WRITTEN.sub(" ", text)).strip()
    assert [s["text"] for s in recordings.clean_segments([seg(0.0, 1.0, text)])] == ([want] if want else [])


def test_a_text_full_of_open_brackets_is_read_in_a_moment():
    """An open bracket with no close is not a note, and a text of a hundred thousand of them is read as fast
    as any other (the first rule took minutes: every "[" looked to the end for its "]"). The scan takes under
    a second here; the bound is loose so a busy CI runner cannot fail it, and still far below the first rule."""
    text = "[" * 100000 + " hi " + "(" * 100000 + " *"
    began = time.perf_counter()
    cleaned = recordings.clean_segments([seg(0.0, 5.0, text)])
    said = recordings.sentences([seg(0.0, 5.0, text)])
    heard = recordings.transcript_text([seg(0.0, 5.0, text), seg(5.0, 6.0, "[" * 50000 + "]")])
    assert time.perf_counter() - began < 10.0
    assert [s["text"] for s in cleaned] == [text] and [s["text"] for s in said] == [text]
    assert heard is not None and heard.startswith("[[[")


def test_a_very_long_transcript_is_cut_to_the_interaction_limit(monkeypatch):
    monkeypatch.setattr(recordings.interactions_service, "TRANSCRIPT_MAX", 60)
    text = recordings.transcript_text([seg(0.0, 50.0, "word " * 40)])
    assert len(text) <= 60 and text.endswith("[The rest of the transcript was cut.]")


# ── the route ────────────────────────────────────────────────────────────────────────────────────
def ok(r):
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True, body
    return body


def envelope(r, status, message=None):
    assert r.status_code == status, r.text
    body = r.json()
    assert body["ok"] is False, body
    if message is not None:
        assert body["message"] == message, body
    return body


def at(seconds_from_now):
    return (bizdate.now_central() + dt.timedelta(seconds=seconds_from_now)).replace(microsecond=0).isoformat()


def transcript_path(iid):
    return "/api/bd/interactions/%s/transcript" % iid


@pytest.fixture
def record(bd_seeded, bd_as_user):
    """record(who, contact) files a Recorded call through the real upload route; returns its interaction."""
    n = {"i": 0}

    def _record(who=AVERY, contact=DANA, seconds=192):
        n["i"] += 1
        q = "recording_id=tx-%04d&duration_s=%d&started_at=%s" % (n["i"], seconds, at(-seconds - 30).replace("+", "%2B"))
        r = bd_as_user(who).post("/api/bd/contacts/%d/recordings?%s" % (contact, q), content=WEBM,
                                 headers={"Content-Type": "audio/webm;codecs=opus"})
        return ok(r)["interaction"]
    return _record


def summary_row(bd_db, cid):
    return bd_db.execute("select last_connection_at, touches_this_year from bd.contacts_summary where id = %s",
                         (cid,)).fetchone()


def recording_row(bd_db, iid):
    return bd_db.execute("select transcribed_at, heard_outcome, outcome_picked_at from bd.call_recordings"
                         " where interaction_id = %s", (iid,)).fetchone()


TALK = [seg(3.0, 3.8, "Hello?"), seg(5.0, 9.0, "Hi Dana, it's Avery at Treadwell. Do you have a minute?"),
        seg(9.3, 12.1, "Sure, what's up?")]
VOICEMAIL = [seg(4.0, 10.5, GREETING), seg(12.0, 20.0, "Hi Dana, it's Avery at Treadwell. Call me at 816-555-0101.")]


def test_a_talk_is_saved_heard_and_counts_like_any_call(record, bd_as_user, bd_db):
    week = ok(bd_as_user(AVERY).get("/api/bd/week"))["week"]
    week_before = (week["pace"]["completed"], week["touches_this_week"])
    before = summary_row(bd_db, DANA)
    call = record()
    assert summary_row(bd_db, DANA) == before, "filed as No answer: nothing moves before it is heard"
    got = ok(bd_as_user(AVERY).post(transcript_path(call["id"]), json={"segments": TALK}))
    assert got["duplicate"] is False and got["heard"] == "answered"
    i = got["interaction"]
    assert (i["kind"], i["outcome"], i["counts_as_touch"]) == ("call", "answered", True)
    assert i["transcript"] == "Hello?\nHi Dana, it's Avery at Treadwell. Do you have a minute? Sure, what's up?"
    assert i["summary"] is None, "Claude's summary follows from the worker"
    assert i["recording"]["transcribed_at"] is not None
    row = recording_row(bd_db, call["id"])
    assert row["heard_outcome"] == "answered" and row["transcribed_at"] is not None and row["outcome_picked_at"] is None
    # A live talk: Last connection moves to the call, and the week's touches go up by one. The pace counts
    # companies marked Done (#1013), so a call never moves it.
    after = summary_row(bd_db, DANA)
    assert after["last_connection_at"] == bizdate.parse_ts(call["occurred_at"])
    assert after["touches_this_year"] == before["touches_this_year"] + 1
    week = ok(bd_as_user(AVERY).get("/api/bd/week"))["week"]
    assert (week["pace"]["completed"], week["touches_this_week"]) == (week_before[0], week_before[1] + 1)


def test_a_voicemail_is_filed_as_one_and_moves_nothing(record, bd_as_user, bd_db):
    before = summary_row(bd_db, DANA)
    call = record()
    got = ok(bd_as_user(AVERY).post(transcript_path(call["id"]), json={"segments": VOICEMAIL}))
    assert got["heard"] == "voicemail"
    i = got["interaction"]
    assert (i["kind"], i["outcome"], i["counts_as_touch"]) == ("voicemail", "voicemail", False)
    assert i["transcript"] == GREETING + "\nHi Dana, it's Avery at Treadwell. Call me at 816-555-0101."
    assert summary_row(bd_db, DANA) == before


def test_a_recording_with_no_speech_is_no_answer_and_its_audio_is_kept(record, bd_as_user, bd_db):
    call = record()
    path = pathlib.Path(bd_config.BD_RECORDINGS_DIR) / ("%d.webm" % call["id"])
    got = ok(bd_as_user(AVERY).post(transcript_path(call["id"]), json={"segments": []}))
    assert got["heard"] == "no_answer"
    i = got["interaction"]
    assert (i["kind"], i["outcome"], i["transcript"]) == ("call", "no_answer", None)
    assert i["recording"]["transcribed_at"] is not None, "made, with nothing in it: never asked again"
    assert i["recording"]["url"] == "/api/bd/interactions/%d/recording" % call["id"]
    assert path.read_bytes() == WEBM
    play = bd_as_user(CASEY).get(i["recording"]["url"])
    assert play.status_code == 200 and play.content == WEBM


def test_only_notes_on_sounds_is_no_speech_too(record, bd_as_user):
    call = record()
    got = ok(bd_as_user(AVERY).post(transcript_path(call["id"]), json={"segments": [
        seg(0.0, 30.0, "[BLANK_AUDIO]"), seg(30.0, 33.0, "(phone ringing)")]}))
    assert (got["heard"], got["interaction"]["transcript"]) == ("no_answer", None)


def test_what_the_person_picked_wins_over_what_the_recording_says(record, bd_as_user, bd_db):
    call = record()
    ok(bd_as_user(AVERY).patch("/api/bd/interactions/%d" % call["id"], json={"kind": "call", "outcome": "voicemail"}))
    assert recording_row(bd_db, call["id"])["outcome_picked_at"] is not None
    got = ok(bd_as_user(AVERY).post(transcript_path(call["id"]), json={"segments": TALK}))
    assert got["heard"] == "answered", "what the recording says is still told"
    i = got["interaction"]
    assert (i["kind"], i["outcome"], i["counts_as_touch"]) == ("voicemail", "voicemail", False)
    assert i["transcript"].startswith("Hello?"), "the transcript is saved all the same"


def test_a_persons_pick_after_the_transcript_is_kept(record, bd_as_user):
    call = record()
    ok(bd_as_user(AVERY).post(transcript_path(call["id"]), json={"segments": TALK}))
    i = ok(bd_as_user(AVERY).patch("/api/bd/interactions/%d" % call["id"],
                                   json={"kind": "call", "outcome": "no_answer"}))["interaction"]
    assert (i["outcome"], i["counts_as_touch"]) == ("no_answer", False)


def test_a_transcript_sent_again_changes_nothing(record, bd_as_user, bd_db):
    call = record()
    first = ok(bd_as_user(AVERY).post(transcript_path(call["id"]), json={"segments": TALK}))
    made = recording_row(bd_db, call["id"])["transcribed_at"]
    again = ok(bd_as_user(AVERY).post(transcript_path(call["id"]), json={"segments": VOICEMAIL}))
    assert again["duplicate"] is True and again["heard"] == "answered"
    assert again["interaction"] == first["interaction"]
    assert recording_row(bd_db, call["id"])["transcribed_at"] == made


def test_the_step_a_talk_met_comes_back_so_a_changed_mind_can_put_it_back(record, bd_as_user, bd_db):
    """A heard talk meets a next step due on or before the call's day (apply_touch), like any talk. The
    answer gives the step as it was, so the after-a-call box can give it back if the person says it was
    not a talk after all."""
    today = bizdate.today_central().isoformat()
    ok(bd_as_user(AVERY).patch("/api/bd/contacts/%d" % MARISA, json={"next_step": "Call Marisa about the sealer",
                                                                    "next_step_date": today}))
    call = record(contact=MARISA)
    got = ok(bd_as_user(AVERY).post(transcript_path(call["id"]), json={"segments": TALK}))
    assert got["step_before"] == {"next_step": "Call Marisa about the sealer", "next_step_date": today,
                                  "promised_date": None}
    now = bd_db.execute("select next_step, next_step_date from bd.contacts where id = %s", (MARISA,)).fetchone()
    assert (now["next_step"], now["next_step_date"]) == (None, None)


@pytest.mark.parametrize("who", [AVERY, EMERY])
def test_the_person_who_recorded_it_or_an_admin_makes_it(record, bd_as_user, who):
    call = record()
    assert ok(bd_as_user(who).post(transcript_path(call["id"]), json={"segments": TALK}))["heard"] == "answered"


@pytest.mark.parametrize("who", [BLAIR, CASEY, DEVON])
def test_anyone_else_is_refused_and_nothing_changes(record, bd_as_user, bd_db, who):
    call = record()
    envelope(bd_as_user(who).post(transcript_path(call["id"]), json={"segments": TALK}), 403)
    assert recording_row(bd_db, call["id"])["transcribed_at"] is None
    assert bd_db.execute("select outcome, transcript from bd.interactions where id = %s",
                         (call["id"],)).fetchone() == {"outcome": "no_answer", "transcript": None}


def test_no_sign_in_is_refused(record, bd_client):
    call = record()
    assert bd_client.post(transcript_path(call["id"]), json={"segments": TALK}).status_code == 401


def test_an_unknown_call_or_one_without_a_recording_is_404(bd_seeded, bd_as_user):
    envelope(bd_as_user(AVERY).post(transcript_path(999999), json={"segments": TALK}), 404)
    logged = ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/interactions" % DANA,
                                       json={"kind": "call", "outcome": "answered"}))["interaction"]
    envelope(bd_as_user(AVERY).post(transcript_path(logged["id"]), json={"segments": TALK}), 404,
             "That call has no recording.")


@pytest.mark.parametrize("body", [
    None, [], {"segments": "Hello"}, {"segments": [["0", "1", "Hello"]]},
    {"segments": [{"start": 0.0, "end": 1.0}]},                                  # no text
    {"segments": [{"start": 0.0, "end": 1.0, "text": 7}]},
    {"segments": [{"start": -1.0, "end": 1.0, "text": "Hello?"}]},
    {"segments": [{"start": 2.0, "end": 1.0, "text": "Hello?"}]},                # ends before it starts
    {"segments": [{"start": True, "end": 1.0, "text": "Hello?"}]},
    {"segments": [{"start": "0", "end": 1.0, "text": "Hello?"}]},
    {"segments": [{"start": 0.0, "end": 90000.0, "text": "Hello?"}]},            # longer than a day
    {"segments": [{"start": 0.0, "end": 1.0, "text": "x" * 2001}]},
    {"segments": [seg(float(n), float(n) + 0.5, "Hi.") for n in range(10001)]},  # too many
])
def test_bad_segments_are_400_and_nothing_changes(record, bd_as_user, bd_db, body):
    call = record()
    envelope(bd_as_user(AVERY).post(transcript_path(call["id"]), json=body), 400)
    assert recording_row(bd_db, call["id"])["transcribed_at"] is None


def test_not_a_number_is_400(record, bd_as_user):
    call = record()
    r = bd_as_user(AVERY).post(transcript_path(call["id"]), content=b'{"segments": [{"start": NaN, "end": 1, "text": "Hi"}]}',
                               headers={"Content-Type": "application/json"})
    assert r.status_code == 400, r.text


def test_no_word_of_the_call_reaches_a_log(record, bd_as_user, caplog):
    caplog.set_level(logging.DEBUG)
    call = record()
    ok(bd_as_user(AVERY).post(transcript_path(call["id"]), json={"segments": [
        seg(3.0, 3.8, "Hello?"), seg(5.0, 9.0, "Hi Dana, the code word is %s." % SECRET)]}))
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert SECRET not in text and "Dana" not in text and "Hello" not in text
    lines = [r.getMessage() for r in caplog.records if r.name == "bd.recordings" and "transcript" in r.getMessage()]
    assert lines == ["transcript for recorded call %d by user %d: 2 segments, 4.8 s of speech, heard answered"
                     % (call["id"], AVERY)]


# ── the call summary worker picks it up ─────────────────────────────────────────────────────────
class FakeClaude:
    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def __call__(self, user_input, system_prompt, model):
        self.calls.append(user_input)
        return self.answer


GOOD = {"summary": "Dana has a minute to talk.", "outcome": "answered",
        "next_step": {"action": "Send Dana the sealer spec sheet", "date": None, "contact_asked_for_date": False,
                      "why": "She asked for it."}}


@pytest.fixture
def worker_on(monkeypatch):
    monkeypatch.setattr(bd_config, "BD_CALL_SUMMARY_ENABLED", True)


def test_the_call_summary_worker_picks_up_a_heard_recorded_call(record, bd_as_user, bd_db, worker_on):
    call = record()
    claude = FakeClaude(GOOD)
    assert call_summary_worker.Worker(runner=claude).tick() == [], "no transcript yet: nothing to summarise"
    ok(bd_as_user(AVERY).post(transcript_path(call["id"]), json={"segments": TALK}))
    done = call_summary_worker.Worker(runner=claude).tick()
    assert [(d["interaction_id"], d["result"]) for d in done] == [(call["id"], "summarized")]
    assert bd_db.execute("select summary from bd.interactions where id = %s", (call["id"],)).fetchone()["summary"] \
        == "Dana has a minute to talk."
    asked = claude.calls[0]
    assert "one voice track" in asked and "Hello?\nHi Dana" in asked


def test_a_recorded_call_with_no_speech_is_never_summarised(record, bd_as_user, worker_on):
    call = record()
    ok(bd_as_user(AVERY).post(transcript_path(call["id"]), json={"segments": []}))
    assert call_summary_worker.Worker(runner=FakeClaude(GOOD)).tick() == []

# ── Whisper's pins (the staff tool's CSP allows exact jsDelivr files only) ───────────────────────
ROOT = pathlib.Path(__file__).resolve().parents[2]
WORKER = ROOT / "frontend" / "bd" / "js" / "bd-whisper-worker.js"
CONTRACT = ROOT / "docs" / "bd" / "api-contract.md"


def test_whisper_is_pinned_and_the_contract_names_the_workers_csp_line():
    js = WORKER.read_text(encoding="utf-8")
    lib = re.search(r'const LIB = "([^"]+)";', js).group(1)
    assert re.fullmatch(r"/bd/vendor/transformers-\d+\.\d+\.\d+/transformers\.min\.js", lib), \
        "an exact version, served from this origin: %s" % lib
    engine = re.search(r'const ENGINE = "([^"]+)";', js).group(1)
    assert re.fullmatch(r"https://cdn\.jsdelivr\.net/npm/@huggingface/transformers@\d+\.\d+\.\d+/dist/"
                        r"ort-wasm-simd-threaded\.jsep\.wasm", engine)
    assert re.search(r'const ENGINE_SHA384 = "[A-Za-z0-9+/]{64}";', js), "the engine is checked by its hash"
    assert re.search(r'const REVISION = "[0-9a-f]{40}";', js), "the model at a fixed commit"
    doc = CONTRACT.read_text(encoding="utf-8")
    line = ("default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; connect-src %s https://huggingface.co "
            "https://*.hf.co" % engine)
    assert line in doc, "docs/bd/api-contract.md must give the worker's own CSP line"
    assert lib in doc and "jsep.mjs" not in doc, "no script of ONNX Runtime's own is loaded"
