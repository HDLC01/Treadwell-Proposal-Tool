"""The call summary (#845, #848): the worker that asks Claude to summarise a recorded call and writes
the summary and the next step, against the real app and a real Postgres. Claude is faked at the
runner boundary: the worker is handed a runner(user_input, system_prompt, model) the way main.py hands
it the container's CLI (main._bd_call_summary_via_cli), and the fake answers what the CLI's JSON
would be, or raises what the CLI raises.

    a good reply       the summary on the call; Claude's step HELD while the call waits for its check
                       (#1096: every Recorded call filed after migration 032); on Accept, the next step
                       on This Week (the contact's next step and an ai_recommendations row, confirmed)
                       when the contact has no step ahead, else a pending suggestion under the person's
                       own step (Option B). test_bd_call_check.py covers the check itself
    a failed reply     (the CLI errors or times out, the reply is not the JSON asked for) writes
                       nothing and is tried again later, with backoff
    the model          BD_CALL_SUMMARY_MODEL, default sonnet, reaches the runner

The fixture seed (bd/ops/fixture_seed.py), its business day pinned to Wed 2026-11-04 (BD_NOW 10:30
Central here, so a call's Central date never slides with the real clock):
    1 Avery Quill (salesperson), 6 Frankie Oduya (super admin)
    21 Dana Whitlow (Avery's): her own step "Send the epoxy sample board" on Fri 2026-11-06, a promise
       for Thu 2026-11-05, and an older pending AI suggestion (401)
    23 Marisa Cole (Avery's): no next step
Everything is made up: 555-01xx numbers, example.com addresses.
"""
from __future__ import annotations

import datetime as dt
import logging
import subprocess

import pytest

from bd import bizdate, call_summary_worker
from bd import config as bd_config

AVERY, FRANKIE = 1, 6
DANA, MARISA, PRIYA = 21, 23, 25
NOW = "2026-11-04T10:30:00-06:00"
KEYS = "/api/bd/admin/recorder-keys"
UPLOAD = "/api/bd/recorder/calls"
WORDS = "Send me the sealer spec sheet and call me after the 15th."
GOOD = {
    "summary": "Marisa wants the sealer spec sheet.\nShe is busy until mid-month.",
    "outcome": "answered",
    "next_step": {"action": "Call Marisa about the sealer", "date": "2026-11-16", "contact_asked_for_date": True,
                  "why": "She asked for a call after the 15th."},
}


def ok(r):
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True, body
    return body


class FakeClaude:
    """The runner the worker is handed: records every call and answers each in turn (a dict is the
    parsed JSON, an exception is raised as the CLI's would be)."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, user_input, system_prompt, model):
        self.calls.append({"input": user_input, "prompt": system_prompt, "model": model})
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, BaseException):
            raise answer
        return answer


@pytest.fixture
def clock(monkeypatch, bd_today):
    """Pin "now" (Central) to `moment`; the open test connection follows."""
    def set_now(moment):
        monkeypatch.setenv("BD_NOW", moment)
        bd_today(bizdate.parse_ts(moment).astimezone(bizdate.BIZ_TZ).date())
    yield set_now
    monkeypatch.delenv("BD_NOW", raising=False)


@pytest.fixture
def calls(bd_seeded, bd_as_user, bd_client, clock, monkeypatch):
    """A recorder key for Avery, BD and the summary worker switched on, and record(contact) to send a
    recorded call through the real routes (a Call click, then the recorder's upload)."""
    clock(NOW)
    monkeypatch.setattr(bd_config, "BD_ENABLED", True)
    monkeypatch.setattr(bd_config, "BD_CALL_SUMMARY_ENABLED", True)
    key = ok(bd_as_user(FRANKIE).post(KEYS, json={"user_id": AVERY, "label": "Avery's PC"}))["key"]
    n = {"i": 0}

    def record(contact=MARISA, phone="816.555.0103", them=WORDS, them_seconds=20.0):
        n["i"] += 1
        intent = ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/call-intents" % contact, json={"phone": phone}))
        now = bizdate.now_central()
        body = {
            "recorder_call_id": "SUM-%04d" % n["i"], "intent_id": intent["call_intent"]["id"],
            "started_at": (now - dt.timedelta(seconds=100)).isoformat(),
            "ended_at": (now - dt.timedelta(seconds=5)).isoformat(),
            "segments": [{"speaker": "me", "start": 0.5, "end": 3.0, "text": "Hi, it's Avery at Treadwell."},
                         {"speaker": "them", "start": 3.2, "end": 3.2 + them_seconds, "text": them}],
            "speech_seconds": {"me": 2.5, "them": them_seconds},
        }
        filed = ok(bd_client.post(UPLOAD, json=body, headers={"Authorization": "Bearer " + key}))
        assert filed["result"] == "interaction_created", filed
        return filed["interaction_id"]
    return record


def tick(runner):
    return call_summary_worker.Worker(runner=runner).tick()


def seen(iid):
    """Accept's body (#1096): the held step the contact page shows on the call (its check.held_step), or none."""
    from bd import db
    with db.connect() as conn:
        row = conn.execute("select id from ai_recommendations where interaction_id = %s and status = 'held'"
                           " order by id desc limit 1", (iid,)).fetchone()
    return {"held_step_id": row["id"] if row else None}


def accepted(bd_as_user, done, who=AVERY):
    """Accept (#1096) each call the tick summarised, as Avery: a Recorded call waits for its check, and Claude's
    step is applied only then. Returns the tick's answers with `step` as Accept applied it."""
    out = []
    for d in done:
        if d["result"] == "summarized":
            assert d["step"] in ("held", None), d
            got = ok(bd_as_user(who).post("/api/bd/interactions/%d/accept" % d["interaction_id"],
                                            json=seen(d["interaction_id"])))
            d = dict(d, step=got["step"])
        out.append(d)
    return out


def interaction(bd_db, iid):
    return bd_db.execute("select * from bd.interactions where id = %s", (iid,)).fetchone()


def contact_step(bd_db, cid):
    return dict(bd_db.execute("select next_step, next_step_date, promised_date from bd.contacts where id = %s",
                              (cid,)).fetchone())


def rec_row(bd_db, rid):
    return bd_db.execute("select * from bd.ai_recommendations where id = %s", (rid,)).fetchone()


def ai_recs(bd_db, cid):
    return bd_db.execute("select * from bd.ai_recommendations where contact_id = %s and source = 'ai'"
                         " order by id", (cid,)).fetchall()


# ── a good reply ─────────────────────────────────────────────────────────────────────────────────
def test_a_good_reply_writes_the_summary_and_puts_the_next_step_on_a_contact_with_none_ahead(
        calls, bd_db, bd_as_user):
    iid = calls(MARISA)
    claude = FakeClaude(GOOD)
    done = accepted(bd_as_user, tick(claude))
    assert [d["result"] for d in done] == ["summarized"] and done[0]["step"] == "confirmed"
    assert interaction(bd_db, iid)["summary"] == GOOD["summary"]
    assert contact_step(bd_db, MARISA) == {"next_step": "Call Marisa about the sealer",
                                           "next_step_date": dt.date(2026, 11, 16),
                                           "promised_date": dt.date(2026, 11, 16)}
    [rec] = ai_recs(bd_db, MARISA)
    assert (rec["interaction_id"], rec["status"], rec["action"], rec["due_date"], rec["decided_by"]) == (
        iid, "confirmed", "Call Marisa about the sealer", dt.date(2026, 11, 16), None)
    assert rec["reason"] == "She asked for a call after the 15th." and rec["decided_at"] is not None
    # What the pages read: the step on the contact (This Week ranks on it), the summary on the call,
    # and no suggestion left waiting.
    got = ok(bd_as_user(AVERY).get("/api/bd/contacts/%d" % MARISA))
    assert got["contact"]["next_step"] == "Call Marisa about the sealer"
    assert got["contact"]["next_step_date"] == "2026-11-16"
    assert got["pending_recommendation"] is None
    items = ok(bd_as_user(AVERY).get("/api/bd/contacts/%d/interactions" % MARISA))["items"]
    call = next(it["interaction"] for it in items if it["type"] == "interaction" and it["interaction"]["id"] == iid)
    assert call["summary"] == GOOD["summary"] and WORDS in call["transcript"]
    assert tick(claude) == [] and len(claude.calls) == 1, "a summarised call is never asked about again"


def test_the_runner_gets_the_transcript_as_data_and_the_calls_central_date(calls):
    calls(MARISA)
    claude = FakeClaude(GOOD)
    tick(claude)
    [c] = claude.calls
    assert WORDS in c["input"], "the transcript goes in the user slot (stdin), as data"
    assert "2026-11-04" in c["input"] and "Wednesday" in c["input"]
    assert "Marisa Cole" in c["input"] and "Cottonwood & Sons Paving" in c["input"] and "Avery Quill" in c["input"]
    assert WORDS not in c["prompt"], "never in the system prompt"
    for word in ("JSON", "summary", "outcome", "next_step", "YYYY-MM-DD"):
        assert word in c["prompt"]
    assert c["model"] == "sonnet"


def test_the_model_is_the_bd_call_summary_model_setting(calls, monkeypatch):
    calls(MARISA)
    monkeypatch.setenv("BD_CALL_SUMMARY_MODEL", "haiku")
    bd_config.reload()
    monkeypatch.setattr(bd_config, "BD_ENABLED", True)
    try:
        claude = FakeClaude(GOOD)
        tick(claude)
        assert claude.calls[0]["model"] == "haiku"
    finally:
        monkeypatch.delenv("BD_CALL_SUMMARY_MODEL")
        bd_config.reload()


def test_a_persons_step_ahead_stays_and_the_ai_step_waits_as_a_suggestion(calls, bd_db, bd_as_user):
    before = contact_step(bd_db, DANA)
    assert before["next_step_date"] == dt.date(2026, 11, 6)          # set by a person, still ahead
    iid = calls(DANA, "913-555-0101", them="Sure. Send the sample board and call me next Thursday.")
    reply = {"summary": "Dana wants the sample board.", "outcome": "answered",
             "next_step": {"action": "Call Dana about the sample board", "date": "2026-11-12"}}
    done = accepted(bd_as_user, tick(FakeClaude(reply)))
    assert done[0]["result"] == "summarized" and done[0]["step"] == "pending"
    assert contact_step(bd_db, DANA) == before, "the person's step and promise stay"
    assert interaction(bd_db, iid)["summary"] == "Dana wants the sample board."
    rec = ai_recs(bd_db, DANA)[-1]
    assert (rec["interaction_id"], rec["status"], rec["due_date"]) == (iid, "pending", dt.date(2026, 11, 12))
    shown = ok(bd_as_user(AVERY).get("/api/bd/contacts/%d" % DANA))["pending_recommendation"]
    assert shown["id"] == rec["id"] and shown["source"] == "ai" and shown["action"] == "Call Dana about the sample board"
    assert shown["reason"] == "From the recorded call on Wed, Nov 4."
    old = rec_row(bd_db, 401)
    assert (old["status"], old["decided_by"]) == ("dismissed", None), "only the newest suggestion waits"


def test_with_a_persons_step_ahead_only_the_newest_suggestion_waits(calls, bd_db, bd_as_user):
    def reply(day):
        return {"summary": "Dana talked about the floor.", "outcome": "answered",
                "next_step": {"action": "Call Dana on %s" % day, "date": day}}
    calls(DANA, "913-555-0101")
    assert accepted(bd_as_user, tick(FakeClaude(reply("2026-11-12"))))[0]["step"] == "pending"
    calls(DANA, "913-555-0101")
    assert accepted(bd_as_user, tick(FakeClaude(reply("2026-11-13"))))[0]["step"] == "pending"
    waiting = bd_db.execute("select id, action from bd.ai_recommendations where contact_id = %s and status = 'pending'",
                            (DANA,)).fetchall()
    assert [w["action"] for w in waiting] == ["Call Dana on 2026-11-13"]
    shown = ok(bd_as_user(AVERY).get("/api/bd/contacts/%d" % DANA))["pending_recommendation"]
    assert shown["id"] == waiting[0]["id"]
    assert contact_step(bd_db, DANA)["next_step"] == "Send the epoxy sample board", "the person's step stays"


def test_a_past_step_does_not_count_as_one_ahead(calls, bd_db, bd_as_user):
    bd_db.execute("update bd.contacts set next_step = 'Old step', next_step_date = '2026-11-02',"
                  " promised_date = null where id = %s", (DANA,))
    # A usual-rule suggestion from an earlier call waits too, beside the fixture's AI one (401).
    bd_db.execute("insert into bd.ai_recommendations (contact_id, interaction_id, action, due_date, reason, source,"
                  " status) values (%s, 101, 'Try Dana again', '2026-11-09', 'Voicemail.', 'fallback', 'pending')",
                  (DANA,))
    calls(DANA, "913-555-0101", them="Call me next week about the floor.")
    reply = {"summary": "Dana asked for a call next week.", "outcome": "answered",
             "next_step": {"action": "Call Dana about the floor", "date": "2026-11-11"}}
    assert accepted(bd_as_user, tick(FakeClaude(reply)))[0]["step"] == "confirmed"
    assert contact_step(bd_db, DANA) == {"next_step": "Call Dana about the floor",
                                         "next_step_date": dt.date(2026, 11, 11), "promised_date": None}
    # No older suggestion is left to show under the step the AI just set (nor to overwrite it).
    got = ok(bd_as_user(AVERY).get("/api/bd/contacts/%d" % DANA))
    assert got["pending_recommendation"] is None
    left = bd_db.execute("select status, decided_by from bd.ai_recommendations where contact_id = %s"
                         " and status <> 'confirmed'", (DANA,)).fetchall()
    assert left and all((r["status"], r["decided_by"]) == ("dismissed", None) for r in left), left


def test_a_past_promise_never_makes_the_ai_step_look_like_a_persons(calls, bd_db, bd_as_user):
    """Two no-answer calls on a contact with a past step and a past promise: the AI sets the step
    both times. A call that is not a touch never clears the promise, so the AI clears a past one."""
    bd_db.execute("update bd.contacts set next_step = 'Old step', next_step_date = '2026-11-02',"
                  " promised_date = '2026-10-30' where id = %s", (MARISA,))

    def no_answer(day):
        return {"summary": "Nobody picked up.", "outcome": "no_answer",
                "next_step": {"action": "Try Marisa again on %s" % day, "date": day}}
    iid = calls(MARISA, them="Hello?", them_seconds=1.0)
    assert interaction(bd_db, iid)["outcome"] == "no_answer", "not a touch: it clears no promise"
    assert accepted(bd_as_user, tick(FakeClaude(no_answer("2026-11-11"))))[0]["step"] == "confirmed"
    assert contact_step(bd_db, MARISA) == {"next_step": "Try Marisa again on 2026-11-11",
                                           "next_step_date": dt.date(2026, 11, 11), "promised_date": None}
    # A past promise left on the AI's step (as one set before this rule was) still does not make it a person's.
    bd_db.execute("update bd.contacts set promised_date = '2026-10-30' where id = %s", (MARISA,))
    calls(MARISA, them="Hello?", them_seconds=1.0)
    assert accepted(bd_as_user, tick(FakeClaude(no_answer("2026-11-12"))))[0]["step"] == "confirmed"
    assert contact_step(bd_db, MARISA) == {"next_step": "Try Marisa again on 2026-11-12",
                                           "next_step_date": dt.date(2026, 11, 12), "promised_date": None}
    assert ok(bd_as_user(AVERY).get("/api/bd/contacts/%d" % MARISA))["pending_recommendation"] is None


def test_a_step_the_ai_set_is_not_a_persons_and_the_next_call_replaces_it(calls, bd_db, bd_as_user):
    calls(MARISA)
    accepted(bd_as_user, tick(FakeClaude(GOOD)))
    calls(MARISA, them="Actually call me on the 20th instead, please.")
    reply = {"summary": "Marisa moved the call to the 20th.", "outcome": "answered",
             "next_step": {"action": "Call Marisa on the 20th", "date": "2026-11-20"}}
    assert accepted(bd_as_user, tick(FakeClaude(reply)))[0]["step"] == "confirmed"
    assert contact_step(bd_db, MARISA)["next_step"] == "Call Marisa on the 20th"
    assert [r["status"] for r in ai_recs(bd_db, MARISA)] == ["confirmed", "confirmed"]
    assert ok(bd_as_user(AVERY).get("/api/bd/contacts/%d" % MARISA))["pending_recommendation"] is None


def test_no_next_step_in_the_reply_writes_only_the_summary(calls, bd_db, bd_as_user):
    iid = calls(MARISA)
    reply = {"summary": "Marisa is not interested this year.", "outcome": "answered", "next_step": None}
    assert accepted(bd_as_user, tick(FakeClaude(reply)))[0]["step"] is None
    assert interaction(bd_db, iid)["summary"] == "Marisa is not interested this year."
    assert contact_step(bd_db, MARISA)["next_step"] is None and ai_recs(bd_db, MARISA) == []


def test_a_date_before_the_call_day_becomes_today(calls, bd_db, bd_as_user):
    calls(MARISA)
    reply = dict(GOOD, next_step={"action": "Call Marisa back", "date": "2026-10-01"})
    accepted(bd_as_user, tick(FakeClaude(reply)))
    assert contact_step(bd_db, MARISA)["next_step_date"] == dt.date(2026, 11, 4)


def test_the_outcome_check_only_flags_a_disagreement_in_the_log(calls, bd_db, caplog):
    caplog.set_level(logging.INFO, logger="bd.call_summary")
    iid = calls(MARISA)
    tick(FakeClaude(dict(GOOD, outcome="voicemail")))
    row = interaction(bd_db, iid)
    assert (row["kind"], row["outcome"]) == ("call", "answered"), "never overwritten"
    assert any("disagree" in r.getMessage() for r in caplog.records)


# ── a failed reply ───────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("answer", [
    RuntimeError("claude CLI exited with code 1. stderr: usage limit reached"),
    subprocess.TimeoutExpired(["claude"], 120),
    FileNotFoundError("claude"),
    ValueError("Expecting value: line 1 column 1 (char 0)"),       # what json.loads raises on prose
    {"summary": "", "outcome": "answered", "next_step": None},      # no summary
    {"summary": "Fine call.", "outcome": "maybe", "next_step": None},
    {"summary": "Fine call.", "outcome": "answered", "next_step": {"action": "Call back", "date": "16/11/2026"}},
    {"summary": "Fine call.", "outcome": "answered", "next_step": {"action": "", "date": "2026-11-16"}},
    {"summary": "Fine call.", "outcome": "answered"},                # next_step missing
    ["not", "an", "object"],
], ids=["cli-error", "timeout", "no-cli", "not-json", "empty-summary", "bad-outcome", "bad-date",
        "empty-action", "no-next-step-key", "not-an-object"])
def test_a_failed_or_malformed_reply_writes_nothing_and_is_tried_again_later(calls, bd_db, clock, answer):
    iid = calls(MARISA)
    recs_before = bd_db.execute("select count(*) as n from bd.ai_recommendations").fetchone()["n"]
    events_before = bd_db.execute("select count(*) as n from bd.events").fetchone()["n"]
    claude = FakeClaude(answer, GOOD)
    done = tick(claude)
    assert [d["result"] for d in done] == ["failed"]
    row = interaction(bd_db, iid)
    assert row["summary"] is None and WORDS in row["transcript"], "the transcript stays, nothing else is written"
    assert contact_step(bd_db, MARISA)["next_step"] is None
    assert bd_db.execute("select count(*) as n from bd.ai_recommendations").fetchone()["n"] == recs_before
    assert bd_db.execute("select count(*) as n from bd.events").fetchone()["n"] == events_before
    # Backoff: not tried again at once ...
    assert tick(claude) == [] and len(claude.calls) == 1
    # ... but later, and then it works.
    clock("2026-11-04T11:30:00-06:00")
    done = tick(claude)
    assert [d["result"] for d in done] == ["summarized"] and len(claude.calls) == 2
    assert interaction(bd_db, iid)["summary"] == GOOD["summary"]


def test_a_write_that_fails_is_backed_off_and_the_newer_calls_go_ahead(calls, bd_db, clock, monkeypatch):
    """Claude answered, then writing it failed (a database error, a constraint): the attempt is
    counted and backed off like any failure, so the same call is not sent to Claude on every tick
    and the calls behind it are summarised."""
    import psycopg

    from bd import call_summary

    first = calls(MARISA)
    second = calls(DANA, "913-555-0101")
    real, left = call_summary._write, {"n": 1}

    def write(conn, call, reply, today):
        if left["n"]:
            left["n"] -= 1
            raise psycopg.errors.DataError("cannot store this")
        return real(conn, call, reply, today)
    monkeypatch.setattr(call_summary, "_write", write)
    claude = FakeClaude(GOOD)
    done = tick(claude)
    assert [(d["interaction_id"], d["result"], d["error"]) for d in done] == [(first, "failed", "DataError")]
    assert interaction(bd_db, first)["summary"] is None and contact_step(bd_db, MARISA)["next_step"] is None
    run = bd_db.execute("select attempts, last_error, next_at, done_at from bd.call_summary_runs"
                        " where interaction_id = %s", (first,)).fetchone()
    assert (run["attempts"], run["last_error"], run["done_at"]) == (1, "DataError", None) and run["next_at"]
    # The next tick does not ask about it again: the newer call goes ahead.
    assert [d["interaction_id"] for d in tick(claude)] == [second] and len(claude.calls) == 2
    clock("2026-11-04T11:30:00-06:00")
    assert [d["interaction_id"] for d in tick(claude)] == [first]
    assert interaction(bd_db, first)["summary"] == GOOD["summary"]


def test_control_characters_in_the_reply_are_dropped_so_it_can_be_stored(calls, bd_db):
    """Postgres refuses a NUL in text; the transcript can steer the reply into holding one."""
    iid = calls(MARISA)
    reply = {"summary": "Marisa wants\x00 the spec\x07 sheet.\nShe is\x1b busy.", "outcome": "answered",
             "next_step": {"action": "Call\x00 Marisa", "date": "2026-11-16", "why": "She\x00 asked."}}
    assert tick(FakeClaude(reply))[0]["result"] == "summarized"
    assert interaction(bd_db, iid)["summary"] == "Marisa wants the spec sheet.\nShe is busy."
    [rec] = ai_recs(bd_db, MARISA)
    assert (rec["action"], rec["reason"]) == ("Call Marisa", "She asked.")


def test_the_wait_grows_with_each_failure(calls, clock):
    calls(MARISA)
    claude = FakeClaude(RuntimeError("claude CLI exited with code 1"))
    waits = []
    moment = bizdate.parse_ts(NOW)
    for _ in range(4):
        tick(claude)
        n = len(claude.calls)
        # find the first minute at which it is tried again
        for minute in range(1, 24 * 60):
            clock((moment + dt.timedelta(minutes=minute)).isoformat())
            tick(claude)
            if len(claude.calls) > n:
                waits.append(minute)
                moment = moment + dt.timedelta(minutes=minute)
                break
        else:
            pytest.fail("never tried again")
    assert waits == sorted(waits) and waits[-1] > waits[0], waits


def test_one_failure_stops_the_tick_so_a_down_claude_is_not_asked_about_every_call(calls):
    calls(MARISA)
    calls(DANA, "913-555-0101")
    claude = FakeClaude(RuntimeError("claude CLI exited with code 1"))
    assert [d["result"] for d in tick(claude)] == ["failed"] and len(claude.calls) == 1


def test_several_waiting_calls_are_summarised_one_at_a_time_in_one_tick(calls, bd_db):
    a = calls(MARISA)
    b = calls(DANA, "913-555-0101")
    claude = FakeClaude(GOOD)
    assert [d["interaction_id"] for d in tick(claude)] == [a, b]
    assert all(interaction(bd_db, i)["summary"] for i in (a, b))


def test_nothing_is_written_to_a_log_from_the_call(calls, caplog):
    caplog.set_level(logging.DEBUG)
    calls(MARISA)
    tick(FakeClaude(RuntimeError("boom " + WORDS)))      # even an error that quotes the call
    text = "\n".join(r.getMessage() + (r.exc_text or "") for r in caplog.records)
    assert "sealer" not in text and "15th" not in text


def test_the_summary_of_a_good_reply_is_not_logged_either(calls, caplog):
    caplog.set_level(logging.DEBUG)
    calls(MARISA)
    tick(FakeClaude(GOOD))
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "sealer" not in text and "mid-month" not in text
    assert any("summarized" in r.getMessage() for r in caplog.records), "the attempt itself is logged"


# ── which calls ──────────────────────────────────────────────────────────────────────────────────
def test_only_recorded_calls_with_a_transcript_and_no_summary_are_picked(calls, bd_db, bd_as_user):
    # A call a person logged by hand, even with a transcript, is theirs (on another contact: one
    # logged on Marisa since the Call click would be this recording, joined).
    ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/interactions" % PRIYA,
                              json={"kind": "call", "outcome": "answered", "transcript": "Avery: hi"}))
    iid = calls(MARISA)
    bd_db.execute("update bd.interactions set summary = 'Avery wrote this.' where id = %s", (iid,))
    claude = FakeClaude(GOOD)
    assert tick(claude) == [] and claude.calls == []
    assert interaction(bd_db, iid)["summary"] == "Avery wrote this."


def test_a_person_who_writes_words_while_claude_runs_keeps_them(calls, bd_db):
    iid = calls(MARISA)

    def claude(user_input, system_prompt, model):
        bd_db.execute("update bd.interactions set summary = 'Avery got there first.' where id = %s", (iid,))
        return GOOD
    done = tick(claude)
    assert done[0]["result"] == "skipped"
    assert interaction(bd_db, iid)["summary"] == "Avery got there first."
    assert contact_step(bd_db, MARISA)["next_step"] is None


def test_without_a_runner_or_switched_off_nothing_runs(calls, bd_db, monkeypatch):
    iid = calls(MARISA)
    monkeypatch.setattr(call_summary_worker, "_RUNNER", None)
    assert call_summary_worker.Worker().tick() == []
    claude = FakeClaude(GOOD)
    monkeypatch.setattr(bd_config, "BD_CALL_SUMMARY_ENABLED", False)
    assert tick(claude) == [] and claude.calls == []
    monkeypatch.setattr(bd_config, "BD_CALL_SUMMARY_ENABLED", True)
    monkeypatch.setattr(bd_config, "BD_ENABLED", False)
    assert tick(claude) == [] and claude.calls == []
    assert interaction(bd_db, iid)["summary"] is None


def test_the_worker_never_starts_a_thread_under_pytest():
    assert call_summary_worker.ensure_started() is False
    assert call_summary_worker.current() is None
