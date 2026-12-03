"""The upload's body (docs/bd/api-contract.md, POST /api/bd/recorder/calls) and Whisper's hints."""
from __future__ import annotations

import datetime as dt

from treadwell_recorder import payload

START = dt.datetime(2026, 11, 4, 16, 5, 9, tzinfo=dt.timezone.utc)
END = START + dt.timedelta(seconds=95)


def seg(speaker, start, end, text):
    return {"speaker": speaker, "start": start, "end": end, "text": text}


def test_the_body_has_every_field_the_crm_reads():
    body = payload.build_upload("c0ffee00-0000-4000-8000-000000000001", 41, START, END,
                                [seg("them", 3.2, 9.0, "Oh hi Avery."), seg("me", 0.5, 3.0, "Hi Dana.")])
    assert body == {
        "recorder_call_id": "c0ffee00-0000-4000-8000-000000000001",
        "intent_id": 41,
        "started_at": "2026-11-04T16:05:09+00:00",
        "ended_at": "2026-11-04T16:06:44+00:00",
        "segments": [seg("me", 0.5, 3.0, "Hi Dana."), seg("them", 3.2, 9.0, "Oh hi Avery.")],
        "speech_seconds": {"me": 2.5, "them": 5.8},
    }


def test_times_from_another_zone_are_sent_in_utc():
    central = dt.timezone(dt.timedelta(hours=-6))
    body = payload.build_upload("x", None, START.astimezone(central), END.astimezone(central), [])
    assert body["started_at"] == "2026-11-04T16:05:09+00:00"
    assert body["intent_id"] is None
    assert body["segments"] == []
    assert body["speech_seconds"] == {"me": 0.0, "them": 0.0}


def test_blank_text_is_dropped_and_text_is_trimmed():
    out = payload.clean_segments([seg("me", 0, 1, "  "), seg("them", 1, 2, "  Hello there.  "),
                                  seg("robot", 2, 3, "x"), seg("me", 5, 4, "backwards")])
    assert out == [seg("them", 1.0, 2.0, "Hello there."), seg("me", 4.0, 5.0, "backwards")]


def test_same_start_puts_the_salesperson_first_then_keeps_whisper_order():
    out = payload.clean_segments([seg("them", 1, 2, "b"), seg("me", 1, 2, "a"), seg("them", 1, 3, "c")])
    assert [s["text"] for s in out] == ["a", "b", "c"]


def test_negative_or_odd_times_are_made_safe():
    out = payload.clean_segments([seg("me", -0.3, 1.23456, "hi"), seg("them", float("nan"), 2, "x")])
    assert out == [seg("me", 0.0, 1.235, "hi")]


def test_text_longer_than_the_crm_takes_is_split_on_words_with_its_time_shared():
    words = " ".join(["word%03d" % i for i in range(300)])      # 2,399 characters
    out = payload.clean_segments([seg("them", 10.0, 70.0, words)])
    assert len(out) == 3
    assert all(len(s["text"]) <= 1000 for s in out)              # the CRM's limit per segment
    assert " ".join(s["text"] for s in out) == words
    assert out[0]["start"] == 10.0 and out[-1]["end"] == 70.0
    assert all(a["end"] == b["start"] for a, b in zip(out, out[1:]))


def test_a_thousand_characters_fit_and_one_more_does_not():
    assert len(payload.clean_segments([seg("me", 0, 1, "a" * 1000)])) == 1
    out = payload.clean_segments([seg("me", 0, 1, "a" * 1001)])
    assert [len(s["text"]) for s in out] == [1000, 1]


def test_more_segments_than_the_crm_takes_are_joined_by_speaker_then_cut():
    many = [seg("me" if i % 4 < 2 else "them", i, i + 0.5, "w%d" % i) for i in range(5000)]
    out = payload.clean_segments(many)
    assert len(out) <= 2000
    assert out[0] == seg("me", 0.0, 1.5, "w0 w1")
    assert out[1] == seg("them", 2.0, 3.5, "w2 w3")
    assert all(a["speaker"] != b["speaker"] for a, b in zip(out, out[1:]))


def test_far_too_many_turns_are_cut_at_the_limit():
    many = [seg("me" if i % 2 else "them", i, i + 0.5, "w") for i in range(4100)]
    out = payload.clean_segments(many)
    assert len(out) == 2000                                      # the CRM's limit per call
    assert out[-1]["start"] == 1999


def test_speech_seconds_add_up_each_side():
    segs = [seg("me", 0, 2.5, "a"), seg("them", 3, 4, "b"), seg("me", 5, 5.25, "c")]
    assert payload.speech_seconds(segs) == {"me": 2.8, "them": 1.0}


def test_a_parts_segments_are_moved_to_the_calls_clock():
    out = payload.offset_segments("them", 12.5, [{"start": 1.0, "end": 2.0, "text": "hi"}])
    assert out == [seg("them", 13.5, 14.5, "hi")]


def test_hints_name_the_contact_the_company_the_salesperson_and_treadwell():
    intent = {"id": 41, "contact": {"name": "Dana Whitlow", "company": {"name": "Prairie Ridge Builders LLC"}}}
    assert payload.vocabulary_hints(intent, "Avery Quill") == [
        "Dana Whitlow", "Prairie Ridge Builders LLC", "Avery Quill", "Treadwell"]


def test_hints_cope_with_missing_names_and_no_intent():
    assert payload.vocabulary_hints({"contact": {"name": "Lee Marsh", "company": None}}, "") == ["Lee Marsh", "Treadwell"]
    assert payload.vocabulary_hints(None, "Avery Quill") == ["Avery Quill", "Treadwell"]
    assert payload.vocabulary_hints({"contact": {"name": "Treadwell"}}, None) == ["Treadwell"]


def test_the_whisper_prompt_reads_like_a_sentence_of_names():
    assert payload.prompt_from_hints(["Dana Whitlow", "Treadwell"]) == "A phone call. Dana Whitlow, Treadwell."
    assert payload.prompt_from_hints([]) == "A phone call."
