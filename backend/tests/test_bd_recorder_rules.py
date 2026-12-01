"""The Call recorder's pure rules in the BD CRM (#846): how a recorded call went, how its transcript
reads, and what a recorder key looks like. No database, no app: bd/recorder.py's functions alone.

How a recorded call went (bd.recorder.call_outcome), from the seconds of speech on each side and the
other side's OPENING words (what they said before the salesperson first spoke, or in their first
turn when the salesperson spoke first; words later in the call never count here):
  * a voicemail greeting in their opening ("leave a message", "after the tone", "voicemail", ...)
    while they spoke under 45 s: Voicemail when the salesperson spoke after it (they left a
    message), else No answer (they hung up on the greeting);
  * the phone network in their opening saying the call did not get through ("not available", "not
    in service", ...): No answer;
  * otherwise the other person spoke for 3 s or more: Answered; less (a call that drops after a
    second's "Hello?", or nobody at all): No answer.
Everything is made up.
"""
from __future__ import annotations

import hashlib

import pytest

from bd import recorder


def seg(speaker, start, end, text):
    return {"speaker": speaker, "start": start, "end": end, "text": text}


TALK = [
    seg("me", 0.5, 3.0, "Hi Dana, it's Avery at Treadwell."),
    seg("them", 3.2, 9.0, "Oh hi Avery, thanks for calling back."),
    seg("me", 9.5, 14.0, "You asked about the epoxy sample board."),
    seg("them", 14.2, 40.0, "Yes. Call me after the 15th, the spring bid list is out then."),
]

GREETING = [
    seg("them", 2.0, 9.0, "Hi, you've reached Dana Whitlow. Please leave a message after the tone."),
    seg("me", 10.5, 18.0, "Hi Dana, Avery at Treadwell. Call me back at 816-555-0110."),
]


@pytest.mark.parametrize("segments,them_s,want", [
    (TALK, 31.6, "answered"),
    (GREETING, 7.0, "voicemail"),
    (GREETING[:1], 7.0, "no_answer"),                                  # the greeting, then a hang-up
    ([seg("me", 0.0, 2.0, "Hello?"), seg("them", 0.5, 8.0, "Hello, you've reached the voicemail of Dana.")]
     , 7.5, "no_answer"),                                              # "Hello?" before the greeting is no message
    ([seg("them", 1.0, 6.0, "The wireless customer you are calling is not available."),
      seg("me", 7.0, 8.0, "Hmm.")], 5.0, "no_answer"),                  # the network, not a person
    ([seg("them", 1.0, 4.0, "The number you have dialed is not in service.")], 3.0, "no_answer"),
    ([seg("them", 1.0, 2.0, "Hello?")], 1.0, "no_answer"),               # dropped after a second
    ([], 0.0, "no_answer"),                                            # nobody at all
    ([seg("me", 0.0, 5.0, "Hello? Hello?")], 0.0, "no_answer"),
    ([seg("them", 1.0, 5.0, "Treadwell, sure, go ahead.")], 3.0, "answered"),   # 3 s is enough
    ([seg("them", 0.0, 50.0, "You can leave a message with Marisa at the front desk, she has my calendar."),
      seg("me", 51.0, 55.0, "Will do, thanks.")], 50.0, "answered"),    # a real talk that says "leave a message"
])
def test_how_the_call_went(segments, them_s, want):
    assert recorder.call_outcome(segments, them_s) == want


@pytest.mark.parametrize("segments,them_s", [
    # Voicemail words later in a real talk are the talk, not a greeting (review finding, #846).
    ([seg("them", 0.5, 2.0, "Hello, Dana speaking."),
      seg("me", 2.3, 4.0, "Hi Dana, it's Avery."),
      seg("them", 4.2, 7.0, "Oh hey, I got your voicemail last week."),
      seg("me", 7.2, 9.0, "Can we meet Thursday?"),
      seg("them", 9.2, 10.5, "Sure, Thursday works.")], 5.6),
    # So are the network's words: a person who is "not available Tuesday" answered.
    ([seg("them", 0.5, 1.2, "Hello?"),
      seg("me", 1.5, 5.0, "Hi, it's Avery at Treadwell, do you have a minute Tuesday?"),
      seg("them", 5.3, 8.5, "I'm not available Tuesday, try me Wednesday.")], 3.9),
    ([seg("them", 0.0, 1.5, "Treadwell? Hi."),
      seg("me", 1.6, 3.0, "Hi, is your mailbox full?"),
      seg("them", 3.1, 6.0, "Ha, my mailbox is always full. Try again later today.")], 4.4),
])
def test_only_the_opening_words_can_make_it_a_voicemail_or_the_network(segments, them_s):
    assert recorder.call_outcome(segments, them_s) == "answered"


def test_a_greeting_after_the_salespersons_hello_is_still_the_opening():
    segments = [seg("me", 0.0, 1.0, "Hello?"),
                seg("them", 1.5, 8.0, "You've reached Dana. Leave a message after the tone."),
                seg("me", 9.0, 15.0, "Hi Dana, Avery at Treadwell.")]
    assert recorder.call_outcome(segments, 6.5) == "voicemail"


def test_the_greeting_words_are_read_in_any_case():
    segments = [seg("them", 0.0, 5.0, "PLEASE LEAVE YOUR MESSAGE AFTER THE BEEP."), seg("me", 6.0, 9.0, "Hi, Avery here.")]
    assert recorder.call_outcome(segments, 5.0) == "voicemail"


def test_the_transcript_is_speaker_labelled_in_time_order_with_one_line_per_turn():
    segments = [TALK[3], TALK[0], TALK[1], TALK[2],
                seg("them", 40.5, 42.0, "Bye now."), seg("them", 42.5, 43.0, "  ")]
    assert recorder.transcript_text(segments, "Avery Quill", "Dana Whitlow") == (
        "Avery: Hi Dana, it's Avery at Treadwell.\n"
        "Dana: Oh hi Avery, thanks for calling back.\n"
        "Avery: You asked about the epoxy sample board.\n"
        "Dana: Yes. Call me after the 15th, the spring bid list is out then. Bye now.")


def test_without_a_contact_the_other_side_is_them():
    assert recorder.transcript_text(GREETING, "Avery Quill", None) == (
        "Them: Hi, you've reached Dana Whitlow. Please leave a message after the tone.\n"
        "Avery: Hi Dana, Avery at Treadwell. Call me back at 816-555-0110.")


def test_a_transcript_with_no_words_is_none():
    assert recorder.transcript_text([], "Avery Quill", "Dana Whitlow") is None
    assert recorder.transcript_text([seg("me", 0, 1, " ")], "Avery Quill", "Dana Whitlow") is None


def test_a_very_long_transcript_is_cut_to_the_interaction_limit():
    from bd import interactions_service

    words = "word " * 300
    segments = [seg("me" if i % 2 else "them", i, i + 1, words) for i in range(1000)]
    text = recorder.transcript_text(segments, "Avery Quill", "Dana Whitlow")
    assert len(text) <= interactions_service.TRANSCRIPT_MAX
    assert text.endswith("[The rest of the transcript was cut.]")


def test_a_recorder_key_is_long_random_and_kept_only_as_its_hash():
    a, b = recorder.new_key(), recorder.new_key()
    assert a != b and a.startswith(recorder.KEY_PREFIX) and len(a) >= 40
    assert recorder.hash_key(a) == hashlib.sha256(a.encode("utf-8")).hexdigest()
    assert recorder.hash_key(a) != a and a not in recorder.hash_key(a)
    assert recorder.key_hint(a) == a[:len(recorder.KEY_PREFIX) + 4]


@pytest.mark.parametrize("header,key", [
    ("Bearer twrec_abc", "twrec_abc"), ("bearer   twrec_abc  ", "twrec_abc"), ("Basic twrec_abc", None),
    ("Bearer", None), ("", None), (None, None), ("Bearer twrec_a b", None),
])
def test_the_key_is_read_from_a_bearer_header_only(header, key):
    assert recorder.key_from_header(header) == key


# ── the computer name a recorder reports (#852) ──────────────────────────────────────────────────
@pytest.mark.parametrize("header,name", [
    ("AVERY-PC", "AVERY-PC"),
    ("  Avery's office PC  ", "Avery's office PC"),         # trimmed
    ("x" * 64, "x" * 64),                                     # the longest kept
])
def test_a_short_printable_computer_name_is_kept(header, name):
    assert recorder.computer_name(header) == name


@pytest.mark.parametrize("header", [
    None, "", "   ",
    "x" * 65,                                                 # too long
    "PC\x01", "PC\ttab", "PC\x7f",                            # control characters
    "Café-PC",                                           # not plain ASCII (a header arrives as latin-1)
    123,
])
def test_anything_else_is_ignored(header):
    assert recorder.computer_name(header) is None


# ── how a key's recorder is doing (#852): recorder.key_status(row) ──────────────────────────────────
SEEN = "2026-11-04T10:05:12-06:00"


@pytest.mark.parametrize("row,status", [
    ({"turned_off_at": SEEN, "last_seen_at": SEEN, "fresh": True}, "turned_off"),       # off wins
    ({"turned_off_at": SEEN, "last_seen_at": None, "fresh": False}, "turned_off"),
    ({"turned_off_at": None, "last_seen_at": None, "fresh": False}, "never_connected"),
    ({"turned_off_at": None, "last_seen_at": SEEN, "fresh": True}, "connected"),
    ({"turned_off_at": None, "last_seen_at": SEEN, "fresh": False}, "not_running"),
])
def test_a_keys_status_is_off_never_seen_seen_lately_or_not(row, status):
    assert recorder.key_status(row) == status
