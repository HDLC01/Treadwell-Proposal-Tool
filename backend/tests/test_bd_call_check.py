"""Check the call (#1096, spec #1095; GLOSSARY.md "Waiting for you to check"), seam 1: the BD HTTP API with the
call summary worker run by hand, against the real app and a real Postgres. Claude is the stand-in runner the
call summary tests use (test_bd_call_summary.FakeClaude); no test calls the real CLI.

    a Recorded call filed from now on WAITS    Record a Call, the Call recorder (alone or joined to a call the
                                               person logged), an Unmatched call once attached
    no speech                                  checked at once, by nobody
    while it waits                             the worker writes the summary and HOLDS Claude's step: the
                                               contact's step, promise and suggestions are untouched, no bell
    POST /api/bd/interactions/{id}/accept      whoever logged the call, or a BD admin: checked, who and when,
                                               the held step applied by Option B at that moment, the bell then
    the interaction's `check`                  waiting or checked, by whom and when, may this person check it,
                                               the held step, is a summary being written

The fixture seed (bd/ops/fixture_seed.py), its business day pinned to Wed 2026-11-04 (BD_NOW 10:30 Central):
    users     1 Avery Quill, 2 Blair Fenn (salespeople), 3 Casey Moret (assistant), 4 Devon Hale (manager),
              5 Emery Stoll (admin), 6 Frankie Oduya (super admin)
    contacts  21 Dana Whitlow (Avery's): her own step on Fri 2026-11-06 and a promise for Thu 2026-11-05
              23 Marisa Cole (Avery's): no next step
Everything is made up: 555-01xx numbers, example.com addresses, the words.
"""
from __future__ import annotations

import datetime as dt
import logging

import pytest

from bd import bizdate, notify
from test_bd_call_summary import (AVERY, DANA, FRANKIE, GOOD, MARISA, NOW, UPLOAD, WORDS,  # noqa: F401
                                  FakeClaude, calls, clock, contact_step, interaction, ok, seen, tick)

BLAIR, CASEY, DEVON, EMERY = 2, 3, 4, 5
WEBM = b"\x1aE\xdf\xa3" + b"MADE-UP-AUDIO" * 40
NOT_YOURS = "Only the person who logged this can change it."
DANA_REPLY = {"summary": "Dana wants the sample board.", "outcome": "answered",
              "next_step": {"action": "Call Dana about the sample board", "date": "2026-11-12"}}


def accept_path(iid):
    return "/api/bd/interactions/%d/accept" % iid


def refused(r, status, message=None):
    assert r.status_code == status, r.text
    body = r.json()
    assert body["ok"] is False
    if message is not None:
        assert body["message"] == message, body
    return body


@pytest.fixture
def bells(monkeypatch):
    """Every item handed to the bell (bd/notify.py), in order."""
    told = []
    monkeypatch.setattr(notify, "send", lambda item, **facts: told.append(dict(facts, item=item)))
    return told


def check_row(bd_db, iid):
    return bd_db.execute("select * from bd.call_checks where interaction_id = %s", (iid,)).fetchone()


def entry(client, cid, iid):
    """The call as the contact page's History reads it (GET /api/bd/contacts/{id}/interactions)."""
    items = ok(client.get("/api/bd/contacts/%d/interactions" % cid))["items"]
    return next(it["interaction"] for it in items if it["type"] == "interaction" and it["interaction"]["id"] == iid)


def recs(bd_db, cid):
    """Claude's suggestions on the contact (the seed's own usual-rule one on Marisa is left out)."""
    return bd_db.execute("select * from bd.ai_recommendations where contact_id = %s and source = 'ai' order by id",
                         (cid,)).fetchall()


def record_a_call(bd_as_user, who=AVERY, contact=MARISA, n=[0]):
    """A Recorded call filed through Record a Call's upload route; returns its interaction."""
    n[0] += 1
    started = (bizdate.now_central() - dt.timedelta(seconds=300)).replace(microsecond=0).isoformat()
    q = "recording_id=chk-%04d&duration_s=192&started_at=%s" % (n[0], started.replace("+", "%2B"))
    r = bd_as_user(who).post("/api/bd/contacts/%d/recordings?%s" % (contact, q), content=WEBM,
                             headers={"Content-Type": "audio/webm;codecs=opus"})
    return ok(r)["interaction"]


TALK = [{"start": 3.0, "end": 3.8, "text": "Hello?"},
        {"start": 5.0, "end": 9.0, "text": "Hi Marisa, it's Avery at Treadwell. Do you have a minute?"},
        {"start": 9.3, "end": 12.1, "text": "Sure. Send me the sealer spec sheet and call me after the 15th."}]


# ── a call starts to wait when it is filed ───────────────────────────────────────────────────────
def test_a_call_recorder_call_waits_and_its_step_is_held_while_the_summary_is_written(
        calls, bd_db, bd_as_user, bells):
    iid = calls(MARISA)
    row = check_row(bd_db, iid)
    assert row is not None and row["accepted_at"] is None, "filed: waiting"
    shown = entry(bd_as_user(AVERY), MARISA, iid)["check"]
    assert shown["state"] == "waiting" and shown["summary_coming"] is True and shown["held_step"] is None
    before = contact_step(bd_db, MARISA)
    done = tick(FakeClaude(GOOD))
    assert done[0]["result"] == "summarized" and done[0]["step"] == "held"
    assert interaction(bd_db, iid)["summary"] == GOOD["summary"], "the summary is written as today"
    assert contact_step(bd_db, MARISA) == before, "nothing reaches the contact"
    [rec] = recs(bd_db, MARISA)
    assert (rec["status"], rec["action"], rec["due_date"], rec["promised"], rec["decided_at"]) == (
        "held", "Call Marisa about the sealer", dt.date(2026, 11, 16), True, None)
    got = ok(bd_as_user(AVERY).get("/api/bd/contacts/%d" % MARISA))
    assert got["pending_recommendation"] is None and got["contact"]["next_step"] is None
    assert bells == [], "no bell while it waits"
    shown = entry(bd_as_user(AVERY), MARISA, iid)["check"]
    assert shown["state"] == "waiting" and shown["summary_coming"] is False and shown["can_check"] is True
    assert shown["held_step"] == {"id": rec["id"], "action": "Call Marisa about the sealer", "due_date": "2026-11-16",
                                  "reason": "She asked for a call after the 15th.", "promised": True}
    assert shown["accepted_by"] is None and shown["accepted_at"] is None


def test_a_waiting_call_leaves_a_persons_step_and_every_suggestion_alone(calls, bd_db, bd_as_user, bells):
    before = contact_step(bd_db, DANA)
    pending_before = [(r["id"], r["status"]) for r in recs(bd_db, DANA)]
    calls(DANA, "913-555-0101")
    assert tick(FakeClaude(DANA_REPLY))[0]["step"] == "held"
    assert contact_step(bd_db, DANA) == before
    after = recs(bd_db, DANA)
    assert [(r["id"], r["status"]) for r in after[:-1]] == pending_before, "the pending suggestions are untouched"
    assert after[-1]["status"] == "held" and bells == []


def test_a_record_a_call_call_waits_from_filing_and_one_with_no_speech_is_checked(bd_seeded, bd_as_user, bd_db,
                                                                                  clock):
    clock(NOW)
    call = record_a_call(bd_as_user)
    assert call["check"]["state"] == "waiting" and check_row(bd_db, call["id"])["accepted_at"] is None
    heard = ok(bd_as_user(AVERY).post("/api/bd/interactions/%d/transcript" % call["id"], json={"segments": TALK}))
    assert heard["interaction"]["check"]["state"] == "waiting", "a transcript keeps it waiting"
    silent = record_a_call(bd_as_user)
    got = ok(bd_as_user(AVERY).post("/api/bd/interactions/%d/transcript" % silent["id"], json={"segments": []}))
    row = check_row(bd_db, silent["id"])
    assert row["accepted_at"] is not None and row["accepted_by"] is None, "no speech: checked, by nobody"
    assert got["interaction"]["check"]["state"] == "checked"


def test_a_recorder_call_joined_to_a_call_logged_first_waits(calls, bd_db, bd_as_user, bd_client):
    """Avery saves the after-a-call box (an outcome, no words) before the recording arrives: the recording joins
    her entry, which then waits for her check."""
    intent = ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/call-intents" % MARISA, json={"phone": "816.555.0103"}))
    own = ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/interactions" % MARISA,
                                    json={"kind": "call", "outcome": "answered"}))["interaction"]
    assert check_row(bd_db, own["id"]) is None, "a typed call has no check"
    filed = upload(bd_client, bd_as_user, intent["call_intent"]["id"], "JOIN-1")
    assert filed["result"] == "interaction_updated" and filed["interaction_id"] == own["id"]
    assert check_row(bd_db, own["id"])["accepted_at"] is None


def test_a_recorder_call_joined_by_the_box_saved_second_still_waits(calls, bd_db, bd_as_user):
    iid = calls(MARISA)
    joined = ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/interactions" % MARISA,
                                       json={"kind": "call", "outcome": "answered"}))["interaction"]
    assert joined["id"] == iid and joined["check"]["state"] == "waiting"


def test_a_recorder_call_whose_summary_a_person_wrote_counts_as_checked(calls, bd_db, bd_as_user, bd_client):
    """Open question 1 (recommended answer): the after-a-call box's words are the call's summary, so Claude writes
    none and there is nothing of Claude's to check."""
    iid = calls(MARISA)
    ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/interactions" % MARISA,
                              json={"kind": "call", "outcome": "answered", "summary": "Wants the spec sheet."}))
    row = check_row(bd_db, iid)
    assert row["accepted_at"] is not None and row["accepted_by"] is None
    intent = ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/call-intents" % DANA, json={"phone": "913-555-0101"}))
    own = ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/interactions" % DANA,
                                    json={"kind": "call", "outcome": "answered", "summary": "Call after the 15th."}))
    upload(bd_client, bd_as_user, intent["call_intent"]["id"], "JOIN-2", phone="913-555-0101")
    assert check_row(bd_db, own["interaction"]["id"])["accepted_at"] is not None


def test_an_unmatched_call_attached_to_a_contact_waits_from_the_attach(calls, bd_db, bd_as_user, bd_client):
    filed = upload(bd_client, bd_as_user, None, "LOOSE-1")
    assert filed["result"] == "unmatched"
    out = ok(bd_as_user(CASEY).post("/api/bd/admin/unmatched-calls/%d/attach" % filed["unmatched_call_id"],
                                    json={"contact_id": MARISA}))
    iid = out["interaction"]["id"]
    assert check_row(bd_db, iid)["accepted_at"] is None
    assert entry(bd_as_user(AVERY), MARISA, iid)["check"]["can_check"] is True, "it is the recording person's"


def test_a_call_recorder_call_with_no_speech_is_checked_alone_or_joined(calls, bd_db, bd_as_user, bd_client):
    intent = ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/call-intents" % MARISA, json={"phone": "816.555.0103"}))
    filed = upload(bd_client, bd_as_user, intent["call_intent"]["id"], "QUIET-1", silent=True)
    assert filed["result"] == "interaction_created"
    row = check_row(bd_db, filed["interaction_id"])
    assert row["accepted_at"] is not None and row["accepted_by"] is None, "no speech: checked, by nobody"
    intent = ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/call-intents" % DANA, json={"phone": "913-555-0101"}))
    own = ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/interactions" % DANA,
                                    json={"kind": "call", "outcome": "no_answer"}))["interaction"]
    joined = upload(bd_client, bd_as_user, intent["call_intent"]["id"], "QUIET-2", phone="913-555-0101", silent=True)
    assert joined["result"] == "interaction_updated" and joined["interaction_id"] == own["id"]
    row = check_row(bd_db, own["id"])
    assert row["accepted_at"] is not None and row["accepted_by"] is None


def test_an_unmatched_call_with_no_speech_is_checked_when_attached(calls, bd_db, bd_as_user, bd_client):
    filed = upload(bd_client, bd_as_user, None, "LOOSE-QUIET", silent=True)
    assert filed["result"] == "unmatched"
    out = ok(bd_as_user(CASEY).post("/api/bd/admin/unmatched-calls/%d/attach" % filed["unmatched_call_id"],
                                    json={"contact_id": MARISA}))
    row = check_row(bd_db, out["interaction"]["id"])
    assert row["accepted_at"] is not None and row["accepted_by"] is None
    assert out["interaction"]["check"]["state"] == "checked"


def test_the_box_saved_after_claudes_summary_sets_the_held_step_aside(calls, bd_db, bd_as_user, bells):
    """Claude holds a step on the recorder's call, then Avery saves the after-a-call box with her own words: the
    call is checked by nobody (open question 1) and Claude's held step reaches nothing, now or later."""
    iid = calls(MARISA)
    assert tick(FakeClaude(GOOD))[0]["step"] == "held"
    before = contact_step(bd_db, MARISA)
    joined = ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/interactions" % MARISA,
                                       json={"kind": "call", "outcome": "answered", "summary": "Wants the spec sheet."}))
    assert joined["interaction"]["id"] == iid
    row = check_row(bd_db, iid)
    assert row["accepted_at"] is not None and row["accepted_by"] is None
    [rec] = recs(bd_db, MARISA)
    assert rec["status"] == "dismissed", "a checked call holds nothing"
    shown = entry(bd_as_user(AVERY), MARISA, iid)["check"]
    assert shown["state"] == "checked" and shown["held_step"] is None
    assert contact_step(bd_db, MARISA) == before and bells == []


def test_typed_calls_and_notes_have_no_check(bd_seeded, bd_as_user, clock):
    clock(NOW)
    i = ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/interactions" % MARISA,
                                  json={"kind": "call", "outcome": "answered", "summary": "Typed."}))["interaction"]
    assert i["check"] is None


def upload(bd_client, bd_as_user, intent_id, call_id, phone="816.555.0103", them=WORDS, silent=False):
    """The Call recorder's upload, with Avery's key (made here once per test by the calls fixture's key).
    `silent`: a recording in which nobody spoke (no segments)."""
    import test_bd_call_summary as cs
    key = ok(bd_as_user(FRANKIE).post(cs.KEYS, json={"user_id": AVERY, "label": "Avery's laptop %s" % call_id}))["key"]
    now = bizdate.now_central()
    body = {"recorder_call_id": call_id, "intent_id": intent_id,
            "started_at": (now - dt.timedelta(seconds=100)).isoformat(),
            "ended_at": (now - dt.timedelta(seconds=5)).isoformat(),
            "segments": [{"speaker": "me", "start": 0.5, "end": 3.0, "text": "Hi, it's Avery at Treadwell."},
                         {"speaker": "them", "start": 3.2, "end": 23.2, "text": them}],
            "speech_seconds": {"me": 2.5, "them": 20.0}}
    if silent:
        body.update(segments=[], speech_seconds={"me": 0.0, "them": 0.0})
    return ok(bd_client.post(UPLOAD, json=body, headers={"Authorization": "Bearer " + key}))


# ── Accept ───────────────────────────────────────────────────────────────────────────────────────
def test_accept_with_no_step_ahead_puts_the_held_step_on_the_contact(calls, bd_db, bd_as_user, bells):
    iid = calls(MARISA)
    tick(FakeClaude(GOOD))
    got = ok(bd_as_user(AVERY).post(accept_path(iid), json=seen(iid)))
    assert got["changed"] is True and got["step"] == "confirmed"
    assert got["interaction"]["check"]["state"] == "checked"
    assert got["interaction"]["check"]["accepted_by"] == {"id": AVERY, "name": "Avery Quill"}
    assert got["interaction"]["check"]["accepted_at"] and got["interaction"]["check"]["held_step"] is None
    assert contact_step(bd_db, MARISA) == {"next_step": "Call Marisa about the sealer",
                                           "next_step_date": dt.date(2026, 11, 16),
                                           "promised_date": dt.date(2026, 11, 16)}
    [rec] = recs(bd_db, MARISA)
    assert (rec["status"], rec["decided_by"]) == ("confirmed", None), "an accepted step stays Claude's (open q 5)"
    row = check_row(bd_db, iid)
    assert row["accepted_by"] == AVERY and row["accepted_at"] is not None
    assert got["contact"]["next_step"] == "Call Marisa about the sealer"
    assert bells == [], "a step set on the contact rings no bell, as today"


def test_accept_with_a_persons_step_ahead_makes_the_pending_suggestion_and_only_then_the_bell(
        calls, bd_db, bd_as_user, bells):
    before = contact_step(bd_db, DANA)
    iid = calls(DANA, "913-555-0101")
    tick(FakeClaude(DANA_REPLY))
    assert bells == []
    got = ok(bd_as_user(AVERY).post(accept_path(iid), json=seen(iid)))
    assert got["step"] == "pending"
    assert contact_step(bd_db, DANA) == before, "the person's step still wins"
    shown = ok(bd_as_user(AVERY).get("/api/bd/contacts/%d" % DANA))["pending_recommendation"]
    assert shown["action"] == "Call Dana about the sample board" and shown["source"] == "ai"
    assert [b["item"] for b in bells] == ["next_step_pending"]
    assert bells[0]["contact_id"] == DANA and bells[0]["person_email"] == "avery.quill@example.com"
    assert bells[0]["action"] == "Call Dana about the sample board" and bells[0]["interaction_id"] == iid
    others = [r for r in recs(bd_db, DANA) if r["status"] == "pending"]
    assert [r["action"] for r in others] == ["Call Dana about the sample board"], "only the newest waits"


def test_option_b_is_worked_out_at_accept_not_when_claude_answered(calls, bd_db, bd_as_user, bells):
    """Dana's own step is ahead when Claude answers, and gone by the time Avery accepts: the held step goes on."""
    iid = calls(DANA, "913-555-0101")
    tick(FakeClaude(DANA_REPLY))
    bd_db.execute("update bd.contacts set next_step = null, next_step_date = null, promised_date = null"
                  " where id = %s", (DANA,))
    assert ok(bd_as_user(AVERY).post(accept_path(iid), json=seen(iid)))["step"] == "confirmed"
    assert contact_step(bd_db, DANA)["next_step"] == "Call Dana about the sample board" and bells == []


def test_a_second_accept_changes_nothing(calls, bd_db, bd_as_user, bells):
    iid = calls(DANA, "913-555-0101")
    tick(FakeClaude(DANA_REPLY))
    ok(bd_as_user(AVERY).post(accept_path(iid), json=seen(iid)))
    first = check_row(bd_db, iid)
    recs_after = recs(bd_db, DANA)
    again = ok(bd_as_user(EMERY).post(accept_path(iid), json=seen(iid)))
    assert again["changed"] is False and again["step"] is None
    assert check_row(bd_db, iid) == first, "still Avery's Accept"
    assert recs(bd_db, DANA) == recs_after and len(bells) == 1
    assert bd_db.execute("select count(*) as n from bd.events where kind = 'call_accepted'").fetchone()["n"] == 1


def test_accept_from_a_page_that_never_showed_the_step_accepts_nothing(calls, bd_db, bd_as_user, bells):
    """Avery opens Marisa while Claude is still writing (no step shown), Claude then holds a step, and she
    presses Accept on the old page: nothing lands, and the page is told to look again."""
    iid = calls(MARISA)
    shown = entry(bd_as_user(AVERY), MARISA, iid)["check"]
    assert shown["held_step"] is None and shown["summary_coming"] is True
    tick(FakeClaude(GOOD))
    changed = "Claude's suggested next step changed after you opened this call. Look at it again, then accept."
    refused(bd_as_user(AVERY).post(accept_path(iid), json={"held_step_id": None}), 409, changed)
    held = seen(iid)["held_step_id"]
    refused(bd_as_user(AVERY).post(accept_path(iid), json={"held_step_id": held + 1000}), 409, changed)
    assert check_row(bd_db, iid)["accepted_at"] is None and contact_step(bd_db, MARISA)["next_step"] is None
    assert [r["status"] for r in recs(bd_db, MARISA)] == ["held"] and bells == []
    assert bd_db.execute("select count(*) as n from bd.events where kind = 'call_accepted'").fetchone()["n"] == 0
    assert ok(bd_as_user(AVERY).post(accept_path(iid), json={"held_step_id": held}))["step"] == "confirmed"


@pytest.mark.parametrize("body", [{}, None, {"held_step_id": "abc"}, {"held_step_id": True}, {"held_step_id": 0}])
def test_accept_must_say_which_step_the_page_showed(calls, bd_db, bd_as_user, body):
    iid = calls(MARISA)
    tick(FakeClaude(GOOD))
    got = refused(bd_as_user(AVERY).post(accept_path(iid), json=body), 400)
    assert got["fields"] == {"held_step_id": "Say which suggested next step you saw (null for none)."}
    assert check_row(bd_db, iid)["accepted_at"] is None


@pytest.mark.parametrize("who", [BLAIR, CASEY, DEVON])
def test_only_the_person_who_logged_it_or_a_bd_admin_may_accept(calls, bd_db, bd_as_user, who):
    iid = calls(MARISA)
    tick(FakeClaude(GOOD))
    refused(bd_as_user(who).post(accept_path(iid), json=seen(iid)), 403, NOT_YOURS)
    assert check_row(bd_db, iid)["accepted_at"] is None and contact_step(bd_db, MARISA)["next_step"] is None
    assert entry(bd_as_user(who), MARISA, iid)["check"]["can_check"] is False


@pytest.mark.parametrize("who", [EMERY, FRANKIE])
def test_a_bd_admin_may_accept_someone_elses_call_and_is_named(calls, bd_db, bd_as_user, who):
    iid = calls(MARISA)
    tick(FakeClaude(GOOD))
    assert entry(bd_as_user(who), MARISA, iid)["check"]["can_check"] is True
    ok(bd_as_user(who).post(accept_path(iid), json=seen(iid)))
    assert check_row(bd_db, iid)["accepted_by"] == who
    assert contact_step(bd_db, MARISA)["next_step"] == "Call Marisa about the sealer"


DANA_TASK = 302                                  # the seed's open task for Dana on Avery's week


def test_accept_changes_no_outcome_transcript_summary_row_or_try(calls, bd_db, bd_as_user):
    """Dana's company has an open row on Avery's week (task 302), and the no-answer call is an Unanswered try
    there (counted from the day before, #990). Accepting the call changes neither."""
    bd_db.execute("insert into bd.settings (key, value) values ('no_answer_tries_from', to_jsonb('2026-11-03'::text))"
                  " on conflict (key) do update set value = excluded.value")
    iid = calls(DANA, "913-555-0101", them="Hello?", them_seconds=1.0)
    tick(FakeClaude(dict(DANA_REPLY, outcome="no_answer")))
    call_before = interaction(bd_db, iid)
    assert call_before["outcome"] == "no_answer"
    tasks_before = bd_db.execute("select * from bd.tasks order by id").fetchall()
    week_before = ok(bd_as_user(AVERY).get("/api/bd/week"))["week"]
    [row_before] = [r for r in week_before["rows"] if DANA_TASK in r["task_ids"]]
    assert row_before["status"] == "open" and row_before["tries"]["count"] >= 1, row_before
    got = ok(bd_as_user(AVERY).post(accept_path(iid), json=seen(iid)))
    assert got["changed"] is True
    assert interaction(bd_db, iid) == call_before
    assert bd_db.execute("select * from bd.tasks order by id").fetchall() == tasks_before
    week_after = ok(bd_as_user(AVERY).get("/api/bd/week"))["week"]
    assert [r for r in week_after["rows"] if DANA_TASK in r["task_ids"]] == [row_before]
    for key in ("pace", "touches_this_week"):
        assert week_after.get(key) == week_before.get(key), key


def test_accept_logs_one_event_with_no_words_of_the_call(calls, bd_db, bd_as_user, caplog):
    caplog.set_level(logging.DEBUG)
    iid = calls(MARISA)
    tick(FakeClaude(GOOD))
    ok(bd_as_user(AVERY).post(accept_path(iid), json=seen(iid)))
    [ev] = bd_db.execute("select * from bd.events where kind = 'call_accepted'").fetchall()
    assert ev["actor_id"] == AVERY and ev["contact_id"] is None, "an audit row, never on the timeline"
    assert ev["data"]["interaction_id"] == iid and ev["data"]["contact_id"] == MARISA
    text = repr(ev["data"]) + (ev["detail"] or "") + "\n".join(r.getMessage() for r in caplog.records)
    for word in ("sealer", "spec sheet", "15th", "Marisa"):
        assert word not in text, word


def test_accept_on_a_call_with_nothing_to_check_is_refused(bd_seeded, bd_as_user, clock):
    clock(NOW)
    i = ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/interactions" % MARISA,
                                  json={"kind": "call", "outcome": "answered"}))["interaction"]
    refused(bd_as_user(AVERY).post(accept_path(i["id"]), json={"held_step_id": None}), 409, "That call has nothing to check.")
    refused(bd_as_user(AVERY).post(accept_path(999999), json={"held_step_id": None}), 404)


def test_accept_before_the_summary_then_claudes_step_goes_on_by_todays_rule(calls, bd_db, bd_as_user):
    """Open question 2 (recommended answer): Claude can't be reached yet; Avery accepts the call with its
    transcript only. When the summary arrives, its step is applied at once."""
    iid = calls(MARISA)
    got = ok(bd_as_user(AVERY).post(accept_path(iid), json=seen(iid)))
    assert got["step"] is None and got["interaction"]["check"]["summary_coming"] is True
    assert tick(FakeClaude(GOOD))[0]["step"] == "confirmed"
    assert contact_step(bd_db, MARISA)["next_step"] == "Call Marisa about the sealer"


def test_an_old_checked_call_behaves_as_today(calls, bd_db, bd_as_user, bells):
    """A Recorded call the migration marked checked (accepted_at set, by nobody): no hold, Option B at once."""
    iid = calls(DANA, "913-555-0101")
    bd_db.execute("update bd.call_checks set accepted_at = now() where interaction_id = %s", (iid,))
    assert tick(FakeClaude(DANA_REPLY))[0]["step"] == "pending"
    assert [b["item"] for b in bells] == ["next_step_pending"]


def test_accepting_an_older_call_never_replaces_the_step_a_newer_call_set(calls, bd_db, bd_as_user, clock):
    """Open question 4 (recommended answer): two unchecked calls on Marisa; Avery accepts the newer first, then
    the older. The older call's step is set aside."""
    older = calls(MARISA)
    tick(FakeClaude(GOOD))
    clock("2026-11-04T11:30:00-06:00")
    newer = calls(MARISA, them="Actually call me on the 20th instead, please.")
    tick(FakeClaude({"summary": "Marisa moved the call to the 20th.", "outcome": "answered",
                     "next_step": {"action": "Call Marisa on the 20th", "date": "2026-11-20"}}))
    ok(bd_as_user(AVERY).post(accept_path(newer), json=seen(newer)))
    assert contact_step(bd_db, MARISA)["next_step"] == "Call Marisa on the 20th"
    got = ok(bd_as_user(AVERY).post(accept_path(older), json=seen(older)))
    assert got["step"] == "set_aside"
    assert contact_step(bd_db, MARISA)["next_step"] == "Call Marisa on the 20th"
    statuses = {r["interaction_id"]: r["status"] for r in recs(bd_db, MARISA)}
    assert statuses == {newer: "confirmed", older: "dismissed"}


def test_a_held_step_dated_before_accept_day_goes_on_dated_today(calls, bd_db, bd_as_user, clock):
    iid = calls(MARISA)
    tick(FakeClaude(dict(GOOD, next_step={"action": "Call Marisa back", "date": "2026-11-05"})))
    clock("2026-11-10T09:00:00-06:00")
    ok(bd_as_user(AVERY).post(accept_path(iid), json=seen(iid)))
    assert contact_step(bd_db, MARISA)["next_step_date"] == dt.date(2026, 11, 10)


def test_deleting_a_waiting_call_takes_its_check_and_held_step_with_it(calls, bd_db, bd_as_user):
    iid = calls(MARISA)
    tick(FakeClaude(GOOD))
    ok(bd_as_user(EMERY).delete("/api/bd/interactions/%d" % iid))
    assert check_row(bd_db, iid) is None
    [rec] = recs(bd_db, MARISA)
    assert (rec["status"], rec["interaction_id"]) == ("dismissed", None), "set aside, reaching nothing"
