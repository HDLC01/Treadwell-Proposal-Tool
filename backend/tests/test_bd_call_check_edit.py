"""Check the call 2/4: Edit (#1097, spec #1095; GLOSSARY.md "Recorded call", "Edited by"), seam 1: the BD HTTP API
with the call summary worker run by hand, against the real app and a real Postgres. Claude is the stand-in runner
the call summary tests use (test_bd_call_summary.FakeClaude); no test calls the real CLI.

    PATCH /api/bd/interactions/{id}   transcript   the first transcript is kept, once, the first time it changes;
                                                   the editor and the time are recorded; the summary, the outcome
                                                   and every Unanswered try stay as they are
                                      summary      the editor and the time; a person's words, so the summary worker
                                                   never writes over them
                                      held_step    {id, action, due_date, promised}: Claude's held step changed
                                                   before Accept (the person's step from then, open question 5);
                                                   Accept applies it by today's rule. After Accept: 409
    who                               the person who logged the call, or a BD admin (who is named as the editor)
    the interaction's check           edited_by and edited_at, and first_transcript, for everyone who reads the call
    saving an edit never accepts the call (open question 6)

Both providers: the Call recorder's (treadwell-recorder) and Record a Call's (record-a-call). The fixture seed
(bd/ops/fixture_seed.py), its business day pinned to Wed 2026-11-04 (BD_NOW 10:30 Central): users 1 Avery Quill,
2 Blair Fenn (salespeople), 3 Casey Moret (assistant), 4 Devon Hale (manager), 5 Emery Stoll (admin), 6 Frankie
Oduya (super admin); contacts 21 Dana Whitlow (Avery's, her own step on Fri 2026-11-06), 23 Marisa Cole (Avery's,
no next step). Everything is made up.
"""
from __future__ import annotations

import datetime as dt
import logging

import pytest

from test_bd_call_check import (BLAIR, CASEY, DANA_REPLY, DANA_TASK, DEVON, EMERY, NOT_YOURS, TALK, accept_path,
                                bells, check_row, entry, record_a_call, recs, refused)  # noqa: F401
from test_bd_call_summary import (AVERY, DANA, FRANKIE, GOOD, MARISA, FakeClaude, calls, clock,  # noqa: F401
                                  contact_step, interaction, ok, seen, tick)

FIXED = "Hi, it's Avery at Treadwell.\nSend me the sealer spec sheet and call me after the 15th. Jayhawk Floors."
ALREADY = "This call is already checked. Change its next step on the contact."
STEP_CHANGED = "Claude's suggested next step changed after you opened this call. Look at it again."
ACCEPT_CHANGED = "Claude's suggested next step changed after you opened this call. Look at it again, then accept."
PAST = "Pick today or a later day."


def patch(client, iid, body):
    return client.patch("/api/bd/interactions/%d" % iid, json=body)


def live(rows):
    """The suggestions still in play: an edited held step leaves its old row set aside (dismissed)."""
    return [r for r in rows if r["status"] != "dismissed"]


@pytest.fixture(params=["recorder", "record-a-call"])
def summarised(request, calls, bd_as_user):
    """make() -> a Recorded call on Marisa from the provider, its transcript made and Claude's summary written,
    waiting for Avery's check with Claude's step held."""
    def make():
        if request.param == "recorder":
            iid = calls(MARISA)
        else:
            iid = record_a_call(bd_as_user)["id"]
            ok(bd_as_user(AVERY).post("/api/bd/interactions/%d/transcript" % iid, json={"segments": TALK}))
        done = tick(FakeClaude(GOOD))
        assert done[0]["interaction_id"] == iid and done[0]["step"] == "held", done
        return iid
    make.provider = request.param
    return make


# ── the transcript ───────────────────────────────────────────────────────────────────────────────
def test_editing_the_transcript_keeps_the_first_once_and_records_who_and_when(summarised, bd_db, bd_as_user):
    iid = summarised()
    heard = interaction(bd_db, iid)["transcript"]
    assert heard and check_row(bd_db, iid)["first_transcript"] is None
    got = ok(patch(bd_as_user(AVERY), iid, {"transcript": FIXED}))
    row = check_row(bd_db, iid)
    assert row["first_transcript"] == heard, "the transcript as it was, kept"
    assert row["edited_by"] == AVERY and row["edited_at"] is not None
    assert interaction(bd_db, iid)["transcript"] == FIXED
    shown = got["interaction"]["check"]
    assert shown["edited_by"] == {"id": AVERY, "name": "Avery Quill"} and shown["edited_at"]
    assert shown["first_transcript"] == heard
    assert shown["state"] == "waiting", "saving an edit never accepts the call (open question 6)"
    ok(patch(bd_as_user(AVERY), iid, {"transcript": FIXED + " Thanks."}))
    again = check_row(bd_db, iid)
    assert again["first_transcript"] == heard, "a second edit keeps the first transcript unchanged"
    assert again["edited_at"] >= row["edited_at"]


def test_editing_the_transcript_changes_neither_the_summary_nor_the_outcome(summarised, bd_db, bd_as_user):
    iid = summarised()
    before = interaction(bd_db, iid)
    step_before = contact_step(bd_db, MARISA)
    held_before = [(r["id"], r["status"], r["action"]) for r in recs(bd_db, MARISA)]
    # Words that, read by the opening-words rule, would say a machine picked up.
    ok(patch(bd_as_user(AVERY), iid, {"transcript": "You have reached the voicemail of Marisa Cole. Leave a message."}))
    after = interaction(bd_db, iid)
    assert (after["summary"], after["kind"], after["outcome"], after["counts_as_touch"]) == (
        before["summary"], before["kind"], before["outcome"], before["counts_as_touch"])
    assert contact_step(bd_db, MARISA) == step_before
    assert [(r["id"], r["status"], r["action"]) for r in recs(bd_db, MARISA)] == held_before
    if summarised.provider == "record-a-call":
        rec = bd_db.execute("select outcome_picked_at from bd.call_recordings where interaction_id = %s",
                            (iid,)).fetchone()
        assert rec["outcome_picked_at"] is None, "an edit is not a person picking how the call went"
    assert tick(FakeClaude(GOOD)) == [], "nothing is asked of Claude again"


def test_a_recorded_calls_transcript_cannot_be_emptied(summarised, bd_db, bd_as_user):
    """Clearing the whole transcript would hide it and its first transcript from every reader: refused."""
    iid = summarised()
    before = interaction(bd_db, iid)["transcript"]
    for empty in ("", None):
        got = refused(patch(bd_as_user(AVERY), iid, {"transcript": empty, "summary": "Not saved either."}), 400)
        assert got["fields"] == {"transcript": "The transcript can't be empty."}
    assert interaction(bd_db, iid)["transcript"] == before and interaction(bd_db, iid)["summary"] == GOOD["summary"]
    assert check_row(bd_db, iid)["edited_by"] is None and check_row(bd_db, iid)["first_transcript"] is None


def test_editing_the_transcript_changes_no_unanswered_try(calls, bd_db, bd_as_user):
    """Dana's company has an open row on Avery's week (task 302), and the no-answer call is an Unanswered try
    there (#990). Fixing the transcript neither counts nor uncounts it."""
    bd_db.execute("insert into bd.settings (key, value) values ('no_answer_tries_from', to_jsonb('2026-11-03'::text))"
                  " on conflict (key) do update set value = excluded.value")
    iid = calls(DANA, "913-555-0101", them="Hello?", them_seconds=1.0)
    tick(FakeClaude(dict(DANA_REPLY, outcome="no_answer")))
    week_before = ok(bd_as_user(AVERY).get("/api/bd/week"))["week"]
    [row_before] = [r for r in week_before["rows"] if DANA_TASK in r["task_ids"]]
    assert row_before["tries"]["count"] >= 1, row_before
    tasks_before = bd_db.execute("select * from bd.tasks order by id").fetchall()
    ok(patch(bd_as_user(AVERY), iid, {"transcript": "Hello? Yes, this is Dana, I can talk now. Send the spec."}))
    assert interaction(bd_db, iid)["outcome"] == "no_answer"
    week_after = ok(bd_as_user(AVERY).get("/api/bd/week"))["week"]
    assert [r for r in week_after["rows"] if DANA_TASK in r["task_ids"]] == [row_before]
    assert bd_db.execute("select * from bd.tasks order by id").fetchall() == tasks_before
    for key in ("pace", "touches_this_week"):
        assert week_after.get(key) == week_before.get(key), key


# ── the summary ──────────────────────────────────────────────────────────────────────────────────
def test_editing_the_summary_records_who_and_when_and_keeps_the_first_transcript_empty(summarised, bd_db,
                                                                                       bd_as_user):
    iid = summarised()
    got = ok(patch(bd_as_user(AVERY), iid, {"summary": "Marisa at Jayhawk Floors wants the sealer spec sheet."}))
    row = check_row(bd_db, iid)
    assert row["edited_by"] == AVERY and row["edited_at"] is not None
    assert row["first_transcript"] is None, "only a transcript edit keeps the first transcript"
    assert got["interaction"]["check"]["first_transcript"] is None
    assert got["interaction"]["check"]["state"] == "waiting"


def test_an_edited_summary_is_a_persons_words_the_summary_worker_never_writes_over(calls, bd_db, bd_as_user,
                                                                                   bells):
    """Avery fixes the summary before Claude writes it: Claude is never asked about the call. She fixes another
    call's summary WHILE Claude runs: Claude's answer writes nothing on it and holds no step, as typed words win
    today. Both calls still wait for her check."""
    first = calls(MARISA)
    ok(patch(bd_as_user(AVERY), first, {"summary": "Avery's own words."}))
    claude = FakeClaude(GOOD)
    assert tick(claude) == [] and claude.calls == [], "a call with a person's summary is never asked about"
    second = calls(MARISA)

    def claude_while_avery_types(user_input, system_prompt, model):
        ok(patch(bd_as_user(AVERY), second, {"summary": "Typed while Claude ran."}))
        return GOOD
    done = tick(claude_while_avery_types)
    assert done[0]["interaction_id"] == second and done[0]["result"] == "skipped"
    assert interaction(bd_db, first)["summary"] == "Avery's own words."
    assert interaction(bd_db, second)["summary"] == "Typed while Claude ran."
    assert recs(bd_db, MARISA) == [] and contact_step(bd_db, MARISA)["next_step"] is None and bells == []
    for iid in (first, second):
        assert check_row(bd_db, iid)["accepted_at"] is None and check_row(bd_db, iid)["edited_by"] == AVERY
    assert tick(FakeClaude(GOOD)) == [], "and neither is asked about again"


def test_saving_what_is_already_there_is_not_an_edit(summarised, bd_db, bd_as_user):
    iid = summarised()
    now = interaction(bd_db, iid)
    held = seen(iid)["held_step_id"]
    ok(patch(bd_as_user(AVERY), iid, {"summary": now["summary"], "transcript": now["transcript"],
                                      "held_step": {"id": held, "action": "Call Marisa about the sealer",
                                                    "due_date": "2026-11-16", "promised": True}}))
    row = check_row(bd_db, iid)
    assert (row["edited_by"], row["edited_at"], row["first_transcript"]) == (None, None, None)
    [rec] = recs(bd_db, MARISA)
    assert rec["decided_by"] is None, "an unchanged step stays Claude's"


def test_an_edit_on_a_call_with_no_check_records_nothing(calls, bd_db, bd_as_user):
    typed = ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/interactions" % MARISA,
                                      json={"kind": "call", "outcome": "answered", "summary": "Typed."}))["interaction"]
    got = ok(patch(bd_as_user(AVERY), typed["id"], {"summary": "Typed, fixed.", "transcript": "Some words."}))
    assert got["interaction"]["check"] is None and check_row(bd_db, typed["id"]) is None


# ── the held step ────────────────────────────────────────────────────────────────────────────────
def test_the_held_step_can_be_changed_before_accept_and_accept_applies_the_changed_step(summarised, bd_db,
                                                                                        bd_as_user, bells):
    iid = summarised()
    held = seen(iid)["held_step_id"]
    got = ok(patch(bd_as_user(AVERY), iid, {"held_step": {"id": held, "action": "Send Marisa the sealer spec sheet",
                                                          "due_date": "2026-11-09", "promised": False}}))
    shown = got["interaction"]["check"]
    changed = shown["held_step"]["id"]
    assert changed != held, "an edit is a new held step, so a page that showed the old one can't accept it"
    assert shown["held_step"] == {"id": changed, "action": "Send Marisa the sealer spec sheet",
                                  "due_date": "2026-11-09", "reason": "She asked for a call after the 15th.",
                                  "promised": False}
    assert seen(iid) == {"held_step_id": changed}
    assert shown["state"] == "waiting" and shown["edited_by"] == {"id": AVERY, "name": "Avery Quill"}
    assert contact_step(bd_db, MARISA)["next_step"] is None, "still held: nothing reaches the contact"
    assert ok(bd_as_user(AVERY).get("/api/bd/contacts/%d" % MARISA))["pending_recommendation"] is None
    acc = ok(bd_as_user(AVERY).post(accept_path(iid), json={"held_step_id": changed}))
    assert acc["step"] == "confirmed"
    assert contact_step(bd_db, MARISA) == {"next_step": "Send Marisa the sealer spec sheet",
                                           "next_step_date": dt.date(2026, 11, 9), "promised_date": None}
    [rec] = live(recs(bd_db, MARISA))
    assert (rec["status"], rec["decided_by"]) == ("confirmed", AVERY), "a step changed before Accept is hers (q 5)"
    assert bells == []


def test_a_changed_step_is_the_persons_so_the_next_recorded_call_does_not_replace_it(calls, bd_db, bd_as_user,
                                                                                     clock):
    older = calls(MARISA)
    tick(FakeClaude(GOOD))
    held = seen(older)["held_step_id"]
    ok(patch(bd_as_user(AVERY), older, {"held_step": {"id": held, "action": "Visit the Jayhawk site",
                                                      "due_date": "2026-11-12", "promised": True}}))
    ok(bd_as_user(AVERY).post(accept_path(older), json=seen(older)))
    assert contact_step(bd_db, MARISA) == {"next_step": "Visit the Jayhawk site", "next_step_date": dt.date(2026, 11, 12),
                                           "promised_date": dt.date(2026, 11, 12)}
    clock("2026-11-04T11:30:00-06:00")
    newer = calls(MARISA, them="Call me on the 20th.")
    tick(FakeClaude({"summary": "Call on the 20th.", "outcome": "answered",
                     "next_step": {"action": "Call Marisa on the 20th", "date": "2026-11-20"}}))
    assert ok(bd_as_user(AVERY).post(accept_path(newer), json=seen(newer)))["step"] == "pending"
    assert contact_step(bd_db, MARISA)["next_step"] == "Visit the Jayhawk site", "her step still wins"


def test_a_changed_step_with_a_persons_step_ahead_waits_under_it_and_the_bell_rings_at_accept(calls, bd_db,
                                                                                            bd_as_user, bells):
    before = contact_step(bd_db, DANA)
    iid = calls(DANA, "913-555-0101")
    tick(FakeClaude(DANA_REPLY))
    held = seen(iid)["held_step_id"]
    ok(patch(bd_as_user(AVERY), iid, {"held_step": {"id": held, "action": "Bring Dana the sample board",
                                                    "due_date": "2026-11-13"}}))
    assert bells == []
    assert ok(bd_as_user(AVERY).post(accept_path(iid), json=seen(iid)))["step"] == "pending"
    assert contact_step(bd_db, DANA) == before
    shown = ok(bd_as_user(AVERY).get("/api/bd/contacts/%d" % DANA))["pending_recommendation"]
    assert (shown["action"], shown["due_date"]) == ("Bring Dana the sample board", "2026-11-13")
    assert [b["action"] for b in bells] == ["Bring Dana the sample board"]


def test_the_held_step_cannot_be_changed_once_the_call_is_checked(summarised, bd_db, bd_as_user):
    iid = summarised()
    held = seen(iid)["held_step_id"]
    ok(bd_as_user(AVERY).post(accept_path(iid), json={"held_step_id": held}))
    step = contact_step(bd_db, MARISA)
    refused(patch(bd_as_user(AVERY), iid, {"held_step": {"id": held, "action": "Something else",
                                                         "due_date": "2026-11-20"}}), 409, ALREADY)
    assert contact_step(bd_db, MARISA) == step
    # The transcript of a checked call can still be fixed (user story 27).
    ok(patch(bd_as_user(AVERY), iid, {"transcript": FIXED}))
    assert check_row(bd_db, iid)["first_transcript"]


def test_a_held_step_the_page_never_showed_is_not_changed(calls, bd_db, bd_as_user):
    iid = calls(MARISA)
    refused(patch(bd_as_user(AVERY), iid, {"held_step": {"id": 1, "action": "Call", "due_date": None}}), 409,
            STEP_CHANGED)
    tick(FakeClaude(GOOD))
    held = seen(iid)["held_step_id"]
    refused(patch(bd_as_user(AVERY), iid, {"held_step": {"id": held + 1000, "action": "Call", "due_date": None},
                                           "summary": "Not saved either."}), 409, STEP_CHANGED)
    assert interaction(bd_db, iid)["summary"] == GOOD["summary"], "a refused edit saves nothing"
    assert check_row(bd_db, iid)["edited_by"] is None
    [rec] = recs(bd_db, MARISA)
    assert (rec["action"], rec["status"]) == ("Call Marisa about the sealer", "held")


def test_the_held_step_on_a_call_with_no_check_is_refused(calls, bd_db, bd_as_user):
    typed = ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/interactions" % MARISA,
                                      json={"kind": "call", "outcome": "answered"}))["interaction"]
    refused(patch(bd_as_user(AVERY), typed["id"], {"held_step": {"id": 1, "action": "Call", "due_date": None}}),
            409, "That call has nothing to check.")


@pytest.mark.parametrize("step, field, words", [
    ("call", "held_step", "Send the step as {id, action, due_date}."),
    ({"action": "Call", "due_date": None}, "held_step", "Send the step as {id, action, due_date}."),
    ({"id": "x", "action": "Call", "due_date": None}, "held_step", "Send the step as {id, action, due_date}."),
    ({"id": 1, "action": "  ", "due_date": None}, "action", "Say what's next."),
    ({"id": 1, "action": "x" * 501, "due_date": None}, "action", "Use at most 500 characters."),
    ({"id": 1, "action": "Call", "due_date": "next week"}, "due_date", "Use a date (YYYY-MM-DD)."),
    ({"id": 1, "action": "Call", "due_date": "2026-11-09", "promised": "yes"}, "promised", "Use true or false."),
])
def test_a_held_step_that_needs_fixing_is_refused_with_the_field(calls, bd_db, bd_as_user, step, field, words):
    iid = calls(MARISA)
    tick(FakeClaude(GOOD))
    got = refused(patch(bd_as_user(AVERY), iid, {"held_step": step}), 400)
    assert got["fields"] == {field: words}
    assert check_row(bd_db, iid)["edited_by"] is None


def test_a_page_that_showed_the_step_before_an_edit_can_neither_accept_nor_change_it(summarised, bd_db,
                                                                                         bd_as_user):
    """Tab A shows Claude's step; in tab B (or a BD admin elsewhere) it is changed. Tab A's Accept takes nothing,
    and its own edit does not quietly write over the other one: both are told to look again."""
    iid = summarised()
    old = seen(iid)["held_step_id"]
    ok(patch(bd_as_user(AVERY), iid, {"held_step": {"id": old, "action": "Send pricing", "due_date": "2026-11-13"}}))
    refused(bd_as_user(AVERY).post(accept_path(iid), json={"held_step_id": old}), 409, ACCEPT_CHANGED)
    assert check_row(bd_db, iid)["accepted_at"] is None and contact_step(bd_db, MARISA)["next_step"] is None
    refused(patch(bd_as_user(EMERY), iid, {"held_step": {"id": old, "action": "Call back Monday",
                                                         "due_date": "2026-11-09"}}), 409, STEP_CHANGED)
    [rec] = live(recs(bd_db, MARISA))
    assert (rec["action"], rec["due_date"], rec["status"]) == ("Send pricing", dt.date(2026, 11, 13), "held")
    assert check_row(bd_db, iid)["edited_by"] == AVERY, "the refused edit names nobody"
    assert ok(bd_as_user(AVERY).post(accept_path(iid), json=seen(iid)))["step"] == "confirmed"
    assert contact_step(bd_db, MARISA)["next_step"] == "Send pricing"


def test_a_held_step_whose_day_has_passed_can_be_reworded_on_that_day_but_not_moved_to_another_past_day(
        summarised, bd_db, bd_as_user, clock):
    """A call left waiting past its step's day: fixing the step's words keeps that day (Accept moves it to today)."""
    iid = summarised()
    clock("2026-11-18T10:30:00-06:00")
    held = seen(iid)["held_step_id"]
    got = refused(patch(bd_as_user(AVERY), iid, {"held_step": {"id": held, "action": "Call Marisa about the sealer",
                                                               "due_date": "2026-11-17"}}), 400)
    assert got["fields"] == {"due_date": PAST}
    assert seen(iid) == {"held_step_id": held} and check_row(bd_db, iid)["edited_by"] is None
    got = ok(patch(bd_as_user(AVERY), iid, {"held_step": {"id": held, "action": "Call Marisa about the Jayhawk sealer",
                                                          "due_date": "2026-11-16", "promised": True}}))
    step = got["interaction"]["check"]["held_step"]
    assert (step["action"], step["due_date"], step["promised"]) == ("Call Marisa about the Jayhawk sealer",
                                                                    "2026-11-16", True)
    ok(bd_as_user(AVERY).post(accept_path(iid), json=seen(iid)))
    assert contact_step(bd_db, MARISA)["next_step_date"] == dt.date(2026, 11, 18), "Accept moves a past day to today"


@pytest.mark.parametrize("sent, kept", [
    ({"due_date": "2026-11-16"}, ("2026-11-16", True)),                   # left out, same day: kept
    ({"due_date": "2026-11-20"}, ("2026-11-20", False)),                  # left out, day changed: dropped
    ({"due_date": None}, (None, False)),                                  # left out, day gone: dropped
    ({"due_date": None, "promised": True}, (None, False)),                # no day, no promise
    ({"due_date": "2026-11-20", "promised": True}, ("2026-11-20", True)),
])
def test_whether_the_contact_asked_for_the_day_follows_the_day(summarised, bd_db, bd_as_user, sent, kept):
    """Claude's step is one the contact asked for (Mon 2026-11-16). `promised` left out keeps that while the day
    stays, and drops it when the day changes or goes; a step with no day is never promised."""
    iid = summarised()
    step = dict({"id": seen(iid)["held_step_id"], "action": "Call Marisa about the Jayhawk sealer"}, **sent)
    got = ok(patch(bd_as_user(AVERY), iid, {"held_step": step}))["interaction"]["check"]["held_step"]
    assert (got["due_date"], got["promised"]) == kept
    [rec] = live(recs(bd_db, MARISA))
    assert bool(rec["promised"]) is kept[1]


# ── who may edit ─────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("who", [BLAIR, CASEY, DEVON])
def test_anyone_who_may_not_edit_the_call_is_refused_in_the_existing_words(summarised, bd_db, bd_as_user, who):
    iid = summarised()
    held = seen(iid)["held_step_id"]
    before = interaction(bd_db, iid)
    for body in ({"transcript": FIXED}, {"summary": "Not mine."},
                 {"held_step": {"id": held, "action": "Not mine", "due_date": "2026-11-09"}}):
        refused(patch(bd_as_user(who), iid, body), 403, NOT_YOURS)
    assert interaction(bd_db, iid) == before
    row = check_row(bd_db, iid)
    assert (row["edited_by"], row["first_transcript"]) == (None, None)
    assert [r["action"] for r in recs(bd_db, MARISA)] == ["Call Marisa about the sealer"]


@pytest.mark.parametrize("admin", [EMERY, FRANKIE])
def test_a_bd_admins_edit_names_the_admin(summarised, bd_db, bd_as_user, admin):
    iid = summarised()
    ok(patch(bd_as_user(AVERY), iid, {"summary": "Avery's fix."}))
    got = ok(patch(bd_as_user(admin), iid, {"transcript": FIXED}))
    assert check_row(bd_db, iid)["edited_by"] == admin, "the last editor"
    assert got["interaction"]["check"]["edited_by"]["id"] == admin
    assert got["interaction"]["user"]["id"] == AVERY, "still Avery's call"


@pytest.mark.parametrize("reader", [AVERY, BLAIR, CASEY, DEVON, EMERY])
def test_everyone_who_reads_the_call_sees_edited_by_and_the_first_transcript(summarised, bd_db, bd_as_user,
                                                                             reader):
    iid = summarised()
    heard = interaction(bd_db, iid)["transcript"]
    ok(patch(bd_as_user(AVERY), iid, {"transcript": FIXED}))
    shown = entry(bd_as_user(reader), MARISA, iid)
    assert shown["transcript"] == FIXED
    assert shown["check"]["edited_by"] == {"id": AVERY, "name": "Avery Quill"} and shown["check"]["edited_at"]
    assert shown["check"]["first_transcript"] == heard


def test_an_edit_logs_no_words_of_the_call(summarised, bd_db, bd_as_user, caplog):
    caplog.set_level(logging.DEBUG)
    iid = summarised()
    held = seen(iid)["held_step_id"]
    ok(patch(bd_as_user(AVERY), iid, {"transcript": FIXED, "summary": "Jayhawk wants the spec.",
                                      "held_step": {"id": held, "action": "Send Jayhawk the spec",
                                                    "due_date": "2026-11-09"}}))
    text = "\n".join(r.getMessage() for r in caplog.records)
    text += repr(bd_db.execute("select data, detail from bd.events").fetchall())
    for word in ("Jayhawk", "sealer spec sheet"):
        assert word not in text, word
