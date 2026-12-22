"""Tries RJ did not log by hand, and fixing an entry fixes the count (#993, spec #988: BD auto email 5/7), at the
HTTP seam: the real app, a real Postgres, the business day pinned (the fixture seed's Wed 2026-11-04) and release
day pinned to Tue 2026-11-03 (test_bd_no_answer_email.py's `released`). Google and Claude are never reached.

    POST  /api/bd/recorder/calls               the Call recorder's upload: its "no answer" is an Unanswered try;
                                               no outcome of it ever takes a row off or reopens one
    POST  /api/bd/contacts/{id}/recordings     Record a Call files the call as No answer while nobody knows yet:
                                               it counts only once its outcome is confirmed
    POST  /api/bd/interactions/{id}/transcript the transcript decided it (call_recordings.transcribed_at)
    PATCH /api/bd/interactions/{id}            a person picked it (outcome_picked_at, recordings.mark_picked);
                                               answers `no_answer_email` AND `task` (the row the email shows on)
    DELETE /api/bd/interactions/{id}           worked out on read: the count goes down
    GET   /api/bd/week, /api/bd/contacts/{id}, /api/bd/contacts/accounts?category=done

The fixture seed: 1 Avery Quill (salesperson), 5 Emery Stoll (admin), 6 Frankie Oduya (super admin). 21 Dana Whitlow
is Avery's, the only person at Prairie Ridge Builders LLC (company 10, a BD account: 1 try makes the email due);
Avery's row 302 is open, and Avery's week is 1 of 3 done. Everything is made up.
"""
from __future__ import annotations

import pytest

from test_bd_gmail_api import claude, google, ok, on  # noqa: F401
from test_bd_no_answer_email import (AVERY, DANA, EMERY, PRAIRIE, PRAIRIE_NAME, PRAIRIE_ROW, PREVIEW,  # noqa: F401
                                     due_email, log, released, row, week)
from test_bd_no_answer_unsaved import done_line
from test_bd_record_a_call_transcript import TALK, VOICEMAIL, record, recording_row, transcript_path  # noqa: F401
from test_bd_recorder_api import UPLOAD, at, bearer, click_call, make_key, recorded

OFF = "GMAIL_OFF"                       # no BD_GMAIL_* on the server: the due email's `blocked` for its owner
CONTACT = "/api/bd/contacts/%d" % DANA
ENTRY = "/api/bd/interactions/%d"
OPEN_ROW = {"task_id": PRAIRIE_ROW, "status": "open", "company": {"id": PRAIRIE, "name": PRAIRIE_NAME}}
DONE_ROW = dict(OPEN_ROW, status="done")
MARISA = 23
# What the Call recorder sends for each way a call can go (test_bd_recorder_api.py's shapes).
NOBODY = {"segments": [], "them": 0}
VOICEMAIL_LEFT = {"segments": [
    {"speaker": "them", "start": 2.0, "end": 9.0, "text": "You've reached Dana. Leave a message after the tone."},
    {"speaker": "me", "start": 10.0, "end": 20.0, "text": "Hi Dana, Avery at Treadwell, call me at 816-555-0110."}],
    "me": 10.0, "them": 7.0, "length": 30}
TALKED = {}                             # recorded()'s own two-sided talk


@pytest.fixture
def recorder_call(released, bd_as_user, bd_client):
    """recorder_call(how) files a call the Call recorder made for Avery to Dana; returns the upload's answer."""
    key, _ = make_key(bd_as_user)
    n = {"i": 0}

    def _call(how=NOBODY):
        n["i"] += 1
        intent = click_call(bd_as_user)
        return ok(bd_client.post(UPLOAD, headers=bearer(key), json=recorded("PC9-%04d" % n["i"], intent["id"], **how)))
    return _call


def tries(client):
    return row(week(client), PRAIRIE)["tries"]


def contact(client):
    return ok(client.get(CONTACT))


def done(client, task=PRAIRIE_ROW):
    return ok(client.post("/api/bd/tasks/%d/done" % task, json={}))


# ── 1. the Call recorder ─────────────────────────────────────────────────────────────────────────────
def test_a_call_recorder_no_answer_is_an_unanswered_try_and_makes_the_email_due(recorder_call, bd_as_user):
    avery = bd_as_user(AVERY)
    up = recorder_call(NOBODY)
    assert (up["result"], up["outcome"]) == ("interaction_created", "no_answer")
    w = week(avery)
    r = row(w, PRAIRIE)
    assert r["tries"] == {"count": 1, "needed": 1}
    assert r["no_answer_email"] == due_email(up["interaction_id"], blocked=OFF)
    assert r["status"] == "open" and (w["done_count"], w["total"]) == (1, 3)
    assert contact(avery)["no_answer_email"] == due_email(up["interaction_id"], blocked=OFF)


def test_a_call_recorder_voicemail_is_an_unanswered_try_too(recorder_call, bd_as_user):
    up = recorder_call(VOICEMAIL_LEFT)
    assert up["outcome"] == "voicemail"
    assert row(week(bd_as_user(AVERY)), PRAIRIE)["no_answer_email"] == due_email(up["interaction_id"], blocked=OFF)


def test_a_call_recorder_talk_is_a_real_conversation_and_counts_nothing(recorder_call, bd_as_user):
    avery = bd_as_user(AVERY)
    log(avery, occurred_at=at(-600))                        # a miss first: the talk sets the count back to 0
    up = recorder_call(TALKED)
    assert up["outcome"] == "answered"
    r = row(week(avery), PRAIRIE)
    assert r["tries"] == {"count": 0, "needed": 1} and r["no_answer_email"] is None
    assert r["status"] == "open", "a reply never takes the row off"


@pytest.mark.parametrize("how", [NOBODY, VOICEMAIL_LEFT, TALKED], ids=["no_answer", "voicemail", "answered"])
def test_a_recorder_call_never_takes_the_row_off_whatever_its_outcome(recorder_call, bd_as_user, how):
    avery = bd_as_user(AVERY)
    recorder_call(how)
    w = week(avery)
    assert row(w, PRAIRIE)["status"] == "open"
    assert (w["done_count"], w["total"]) == (1, 3)


@pytest.mark.parametrize("how", [NOBODY, TALKED], ids=["no_answer", "answered"])
def test_a_recorder_call_never_reopens_a_row_marked_done(recorder_call, bd_as_user, how):
    avery = bd_as_user(AVERY)
    done(avery)
    up = recorder_call(how)
    r = row(week(avery), PRAIRIE)
    assert r["status"] == "done"
    if up["outcome"] == "no_answer":
        assert r["no_answer_email"] == due_email(up["interaction_id"], blocked=OFF), "due on the Done row"
        assert done_line(avery)["no_answer_email"] == due_email(up["interaction_id"], blocked=OFF)


# ── 2. Record a Call counts only once its outcome is confirmed ────────────────────────────────────────
def test_a_record_a_call_recording_waiting_for_its_outcome_is_not_counted(record, released, bd_as_user, bd_db):
    """Filed as No answer while nobody has heard it: no transcript, nobody picked. It is not a try yet."""
    avery = bd_as_user(AVERY)
    call = record()
    assert (call["kind"], call["outcome"]) == ("call", "no_answer")
    assert recording_row(bd_db, call["id"]) == {"transcribed_at": None, "heard_outcome": None,
                                                "outcome_picked_at": None}
    assert tries(avery) == {"count": 0, "needed": 1}
    assert row(week(avery), PRAIRIE)["no_answer_email"] is None
    assert contact(avery)["no_answer_email"] is None


def test_the_transcript_deciding_no_answer_confirms_it_and_the_email_is_due(record, released, bd_as_user):
    avery = bd_as_user(AVERY)
    call = record()
    got = ok(avery.post(transcript_path(call["id"]), json={"segments": []}))
    assert got["heard"] == "no_answer"
    assert tries(avery) == {"count": 1, "needed": 1}
    assert row(week(avery), PRAIRIE)["no_answer_email"] == due_email(call["id"], blocked=OFF)


def test_the_transcript_deciding_voicemail_counts_too(record, released, bd_as_user):
    avery = bd_as_user(AVERY)
    call = record()
    assert ok(avery.post(transcript_path(call["id"]), json={"segments": VOICEMAIL}))["heard"] == "voicemail"
    assert row(week(avery), PRAIRIE)["no_answer_email"] == due_email(call["id"], blocked=OFF)


def test_the_transcript_deciding_a_talk_counts_nothing(record, released, bd_as_user):
    avery = bd_as_user(AVERY)
    call = record()
    assert ok(avery.post(transcript_path(call["id"]), json={"segments": TALK}))["heard"] == "answered"
    assert tries(avery) == {"count": 0, "needed": 1}
    assert row(week(avery), PRAIRIE)["no_answer_email"] is None


@pytest.mark.parametrize("pick", [{"kind": "call", "outcome": "no_answer"}, {"kind": "call", "outcome": "voicemail"},
                                  {"outcome": "no_answer"}], ids=["no_answer", "voicemail", "outcome only"])
def test_a_person_picking_a_missed_outcome_confirms_it_and_the_email_is_due(record, released, bd_as_user, bd_db,
                                                                              pick):
    """From History or the after-a-call box: a PATCH of the outcome is a pick (recordings.mark_picked), even one that
    keeps the outcome the recording was filed with. The answer carries the email it made due, for the page."""
    avery = bd_as_user(AVERY)
    call = record()
    got = ok(avery.patch(ENTRY % call["id"], json=pick))
    assert recording_row(bd_db, call["id"])["outcome_picked_at"] is not None
    assert recording_row(bd_db, call["id"])["transcribed_at"] is None
    assert got["no_answer_email"] == due_email(call["id"], blocked=OFF)
    assert tries(avery) == {"count": 1, "needed": 1}


def test_history_says_whether_a_recordings_outcome_is_confirmed(record, released, bd_as_user):
    """The timeline's recording carries transcribed_at and outcome_picked_at, so History can offer the pick only
    while neither is set."""
    avery = bd_as_user(AVERY)
    call = record()

    def rec():
        items = ok(avery.get("/api/bd/contacts/%d/interactions" % DANA))["items"]
        return next(t["interaction"]["recording"] for t in items
                    if t["type"] == "interaction" and t["interaction"]["id"] == call["id"])
    assert (rec()["transcribed_at"], rec()["outcome_picked_at"]) == (None, None)
    ok(avery.patch(ENTRY % call["id"], json={"kind": "call", "outcome": "no_answer"}))
    assert rec()["transcribed_at"] is None and rec()["outcome_picked_at"] is not None


def test_a_person_picking_talked_counts_nothing(record, released, bd_as_user):
    avery = bd_as_user(AVERY)
    call = record()
    got = ok(avery.patch(ENTRY % call["id"], json={"kind": "call", "outcome": "answered"}))
    assert got["no_answer_email"] is None
    assert tries(avery) == {"count": 0, "needed": 1}


def test_an_admin_picking_the_outcome_of_averys_recording_confirms_it_for_avery(record, released, bd_as_user):
    call = record()
    got = ok(bd_as_user(EMERY).patch(ENTRY % call["id"], json={"kind": "call", "outcome": "no_answer"}))
    assert got["no_answer_email"] == due_email(call["id"], for_me=False, blocked=None)
    assert row(week(bd_as_user(AVERY)), PRAIRIE)["no_answer_email"] == due_email(call["id"], blocked=OFF)


@pytest.mark.parametrize("edit", [{"summary": "Rang out."}, {"occurred_at": None}], ids=["summary", "time"])
def test_editing_anything_but_the_outcome_is_no_pick_and_it_still_waits(record, released, bd_as_user, bd_db, edit):
    """Only a person's outcome is a pick: fixing the words or the time of a recording nobody has heard yet leaves
    it unconfirmed, so it still does not count."""
    avery = bd_as_user(AVERY)
    call = record()
    body = dict(edit)
    if "occurred_at" in body:
        body["occurred_at"] = call["occurred_at"]
    got = ok(avery.patch(ENTRY % call["id"], json=body))
    assert got["no_answer_email"] is None
    assert recording_row(bd_db, call["id"])["outcome_picked_at"] is None
    assert tries(avery) == {"count": 0, "needed": 1}


def test_a_recording_waiting_does_not_hide_a_hand_logged_miss(record, released, bd_as_user):
    """The waiting recording is left out of the count, not the company: a miss logged by hand still counts."""
    avery = bd_as_user(AVERY)
    record()
    miss = log(avery)["interaction"]["id"]
    assert tries(avery) == {"count": 1, "needed": 1}
    assert row(week(avery), PRAIRIE)["no_answer_email"] == due_email(miss, blocked=OFF)


@pytest.mark.parametrize("how", ["pick", "transcript"])
def test_a_recording_confirmed_after_a_newer_shown_try_keeps_the_same_email_shown(on, record, released, bd_as_user,
                                                                                   how):
    """Avery records a call nobody hears yet (R), then logs a miss by hand (M): the email is M's and its pop-up is
    shown. Later R is confirmed as a miss (a pick from History, or a late transcript). R is older, so it joins the
    round, but the round's email stays M's and stays shown: the pop-up never opens twice for one round, and the
    words kept under "noanswer:" + M still belong to it."""
    avery = bd_as_user(AVERY)
    call = record()
    miss = log(avery)["interaction"]["id"]
    ok(avery.post(PREVIEW, json={"contact_id": DANA}))
    assert row(week(avery), PRAIRIE)["no_answer_email"]["shown"] is True
    if how == "pick":
        got = ok(avery.patch(ENTRY % call["id"], json={"kind": "call", "outcome": "no_answer"}))["no_answer_email"]
    else:
        assert ok(avery.post(transcript_path(call["id"]), json={"segments": []}))["heard"] == "no_answer"
        got = contact(avery)["no_answer_email"]
    for e in (got, row(week(avery), PRAIRIE)["no_answer_email"], contact(avery)["no_answer_email"]):
        assert (e["id"], e["tries"], e["state"], e["shown"]) == (miss, 2, "due", True)


def test_every_other_kind_of_entry_counts_as_confirmed(recorder_call, released, bd_as_user):
    """A hand-logged miss and the Call recorder's miss have no recording row to wait on: both count at once."""
    avery = bd_as_user(AVERY)
    first = log(avery, occurred_at=at(-600))["interaction"]["id"]
    recorder_call(NOBODY)
    assert tries(avery) == {"count": 2, "needed": 1}
    assert row(week(avery), PRAIRIE)["no_answer_email"] == due_email(first, tries=2, blocked=OFF)


# ── 3. PATCH answers the email and the task; edits and deletes fix the count ──────────────────────────
def test_patch_answers_the_no_answer_email_and_the_task(released, bd_as_user):
    avery = bd_as_user(AVERY)
    iid = log(avery, outcome="answered")["interaction"]["id"]
    got = ok(avery.patch(ENTRY % iid, json={"outcome": "no_answer"}))
    assert got["no_answer_email"] == due_email(iid, blocked=OFF)
    assert got["task"] == OPEN_ROW, "the row the email shows on, still open: a PATCH never moves a row"


def test_patch_answers_a_null_task_when_the_company_is_not_on_the_owners_list(released, bd_as_user):
    """Marisa Cole (23, Avery's) is at Cottonwood (12), which has no row on Avery's week: nothing to redraw."""
    avery = bd_as_user(AVERY)
    iid = log(avery, cid=MARISA)["interaction"]["id"]
    got = ok(avery.patch(ENTRY % iid, json={"summary": "Rang out."}))
    assert got["task"] is None
    assert (got["no_answer_email"]["state"], got["no_answer_email"]["contact_id"]) == ("due", MARISA)


def test_a_no_answer_changed_to_talked_removes_the_email_due(released, bd_as_user):
    avery = bd_as_user(AVERY)
    iid = log(avery)["interaction"]["id"]
    got = ok(avery.patch(ENTRY % iid, json={"outcome": "answered"}))
    assert got["no_answer_email"] is None
    assert got["task"] == OPEN_ROW
    r = row(week(avery), PRAIRIE)
    assert r["tries"] == {"count": 0, "needed": 1} and r["no_answer_email"] is None and r["status"] == "open"
    assert contact(avery)["no_answer_email"] is None


@pytest.mark.parametrize("change", [{"outcome": "meeting_set"}, {"kind": "meeting"}, {"kind": "hosted"},
                                    {"kind": "email", "direction": "in"}],
                         ids=["meeting set", "meeting", "hosted event", "they sent an email"])
def test_an_edit_into_a_real_conversation_sets_the_count_back_to_0_and_leaves_the_row_open(released, bd_as_user,
                                                                                         change):
    """Two misses, then the later one is fixed into a Real conversation: the count after it is 0 and nothing is due,
    and the row is still open for Avery to mark Done."""
    avery = bd_as_user(AVERY)
    log(avery, occurred_at="2026-11-04T08:00:00-06:00")
    second = log(avery, occurred_at="2026-11-04T09:00:00-06:00")["interaction"]["id"]
    assert tries(avery) == {"count": 2, "needed": 1}
    got = ok(avery.patch(ENTRY % second, json=change))
    assert got["no_answer_email"] is None and got["task"] == OPEN_ROW
    w = week(avery)
    assert row(w, PRAIRIE)["tries"] == {"count": 0, "needed": 1}
    assert row(w, PRAIRIE)["status"] == "open" and (w["done_count"], w["total"]) == (1, 3)


def test_deleting_an_entry_lowers_the_count(released, bd_as_user):
    avery = bd_as_user(AVERY)
    first = log(avery, occurred_at="2026-11-04T08:00:00-06:00")["interaction"]["id"]
    second = log(avery, kind="voicemail", outcome=None, occurred_at="2026-11-04T09:00:00-06:00")["interaction"]["id"]
    assert tries(avery) == {"count": 2, "needed": 1}
    emery = bd_as_user(EMERY)
    ok(emery.delete(ENTRY % first))
    assert tries(avery) == {"count": 1, "needed": 1}
    assert row(week(avery), PRAIRIE)["no_answer_email"] == due_email(second, blocked=OFF), "the next try names it"
    ok(emery.delete(ENTRY % second))
    r = row(week(avery), PRAIRIE)
    assert r["tries"] == {"count": 0, "needed": 1} and r["no_answer_email"] is None
    assert r["status"] == "open", "a delete never moves a row"


def test_deleting_a_real_conversation_brings_the_tries_before_it_back(released, bd_as_user):
    avery = bd_as_user(AVERY)
    miss = log(avery, occurred_at="2026-11-04T08:00:00-06:00")["interaction"]["id"]
    talk = log(avery, outcome="answered", occurred_at="2026-11-04T09:00:00-06:00")["interaction"]["id"]
    assert tries(avery) == {"count": 0, "needed": 1}
    ok(bd_as_user(EMERY).delete(ENTRY % talk))
    assert row(week(avery), PRAIRIE)["no_answer_email"] == due_email(miss, blocked=OFF)


# ── 4. a live talk changed to no answer after Done: due on the Done row, never reopened ──────────────
def test_a_live_talk_changed_to_no_answer_after_done_makes_the_email_due_on_the_done_row(released, bd_as_user):
    avery = bd_as_user(AVERY)
    iid = log(avery, outcome="answered")["interaction"]["id"]
    assert done(avery)["task"]["status"] == "done"
    got = ok(avery.patch(ENTRY % iid, json={"outcome": "no_answer"}))
    want = due_email(iid, blocked=OFF)
    assert got["no_answer_email"] == want
    assert got["task"] == DONE_ROW, "nothing reopens a row Avery marked Done"
    w = week(avery)
    r = row(w, PRAIRIE)
    assert r["status"] == "done" and r["no_answer_email"] == want
    assert (w["done_count"], w["total"]) == (2, 3)
    assert contact(avery)["no_answer_email"] == want
    assert done_line(avery)["no_answer_email"] == want
    # The row stays Done until Avery presses Undo; then it is open with the email still due.
    ok(avery.post("/api/bd/tasks/%d/reopen" % PRAIRIE_ROW, json={}))
    r = row(week(avery), PRAIRIE)
    assert r["status"] == "open" and r["no_answer_email"] == want


def test_an_admin_changing_averys_talk_after_done_answers_averys_row(released, bd_as_user):
    avery = bd_as_user(AVERY)
    iid = log(avery, outcome="answered")["interaction"]["id"]
    done(avery)
    got = ok(bd_as_user(EMERY).patch(ENTRY % iid, json={"outcome": "voicemail"}))
    assert got["task"] == DONE_ROW and got["no_answer_email"] == due_email(iid, for_me=False, blocked=None)
    assert row(week(avery), PRAIRIE)["status"] == "done"
