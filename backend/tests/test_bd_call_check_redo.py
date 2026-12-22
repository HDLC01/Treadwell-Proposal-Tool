"""Check the call 3/4: Redo summary (#1098, spec #1095; GLOSSARY.md "Redo summary"), seam 1: the BD HTTP API with the
call summary worker run by hand, against the real app and a real Postgres. Claude is the stand-in runner the call
summary tests use (test_bd_call_summary.FakeClaude); no test calls the real CLI.

    POST /api/bd/interactions/{id}/redo-summary
        who        the person who logged the call, or a BD admin (the rule for editing a logged call)
        what       clears Claude's summary and the held step and resets the call's summary run, so the summary
                   worker asks Claude at once, from the transcript as it is now (the same runner, model, prompt,
                   timeout, retry and backoff as the first summary). The route never calls Claude itself.
        again      pressed while the call is still queued: nothing changes
        when       only once the transcript was edited since Claude last summarised it (open question 7, Hanz:
                   yes); the interaction's check says `can_redo`
        accepted   Redo on an accepted call puts it back to Waiting for you to check (open question 6, Hanz: yes)
    the new step is held until Accept, like the first one
    a summary a person types while Redo waits is kept, and the worker marks the run done unchanged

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

from test_bd_call_check import (BLAIR, CASEY, DEVON, EMERY, NOT_YOURS, accept_path, bells, check_row,  # noqa: F401
                                entry, recs, refused)
from test_bd_call_check_edit import FIXED, patch, summarised  # noqa: F401
from test_bd_call_summary import (AVERY, FRANKIE, GOOD, MARISA, NOW, FakeClaude, calls, clock,  # noqa: F401
                                  contact_step, interaction, ok, seen, tick)

NEW = {
    "summary": "Marisa at Jayhawk Floors wants the sealer spec sheet.\nCall her after the 15th.",
    "outcome": "answered",
    "next_step": {"action": "Send Jayhawk Floors the sealer spec sheet", "date": "2026-11-17",
                  "contact_asked_for_date": False, "why": "She asked for the spec sheet."},
}
EDIT_FIRST = "Fix the transcript first. Redo summary writes the summary again from the fixed transcript."
NOTHING_TO_CHECK = "That call has nothing to check."


def redo_path(iid):
    return "/api/bd/interactions/%d/redo-summary" % iid


def redo(client, iid):
    return client.post(redo_path(iid))


def run_row(bd_db, iid):
    return bd_db.execute("select * from bd.call_summary_runs where interaction_id = %s", (iid,)).fetchone()


def held(bd_db, iid):
    return bd_db.execute("select * from bd.ai_recommendations where interaction_id = %s and status = 'held'"
                         " order by id", (iid,)).fetchall()


def fixed(bd_as_user, iid, who=AVERY):
    """The transcript fixed by a person (a misheard company name), as the check box's Edit saves it."""
    return ok(patch(bd_as_user(who), iid, {"transcript": FIXED}))["interaction"]


# ── when Redo summary shows ──────────────────────────────────────────────────────────────────────
def test_redo_shows_only_once_the_transcript_was_edited_since_claudes_summary(summarised, bd_db, bd_as_user):
    iid = summarised()
    assert entry(bd_as_user(AVERY), MARISA, iid)["check"]["can_redo"] is False, "nothing fixed yet"
    shown = ok(patch(bd_as_user(AVERY), iid, {"summary": "Marisa wants the spec sheet."}))["interaction"]["check"]
    assert shown["can_redo"] is False, "a summary edit alone is no reason to ask Claude again"
    assert fixed(bd_as_user, iid)["check"]["can_redo"] is True
    assert entry(bd_as_user(AVERY), MARISA, iid)["check"]["can_redo"] is True
    assert entry(bd_as_user(EMERY), MARISA, iid)["check"]["can_redo"] is True, "a BD admin may edit the call"
    for who in (BLAIR, CASEY, DEVON):
        assert entry(bd_as_user(who), MARISA, iid)["check"]["can_redo"] is False, who


def test_a_transcript_fixed_before_claudes_first_summary_needs_no_redo(calls, bd_db, bd_as_user):
    """Claude had not answered yet: the summary worker reads the fixed transcript anyway."""
    iid = calls(MARISA)
    shown = fixed(bd_as_user, iid)["check"]
    assert shown["summary_coming"] is True and shown["can_redo"] is False
    claude = FakeClaude(NEW)
    tick(claude)
    assert "Jayhawk Floors" in claude.calls[0]["input"]
    assert entry(bd_as_user(AVERY), MARISA, iid)["check"]["can_redo"] is False


# ── what Redo does ───────────────────────────────────────────────────────────────────────────────
def test_redo_clears_the_summary_and_held_step_and_the_worker_writes_new_ones_from_the_fixed_transcript(
        summarised, bd_db, bd_as_user, bells):
    iid = summarised()
    before = interaction(bd_db, iid)
    step_before = contact_step(bd_db, MARISA)
    [old] = held(bd_db, iid)
    fixed(bd_as_user, iid)
    got = ok(redo(bd_as_user(AVERY), iid))
    assert got["changed"] is True
    row = interaction(bd_db, iid)
    assert not (row["summary"] or "").strip(), "Claude's summary is cleared"
    assert (row["kind"], row["outcome"], row["counts_as_touch"]) == (before["kind"], before["outcome"],
                                                                    before["counts_as_touch"])
    assert row["transcript"] == FIXED, "the fixed transcript stays"
    assert held(bd_db, iid) == [], "the held step is set aside"
    assert recs(bd_db, MARISA)[-1]["id"] == old["id"] and recs(bd_db, MARISA)[-1]["status"] == "dismissed"
    run = run_row(bd_db, iid)
    assert (run["attempts"], run["next_at"], run["done_at"], run["last_error"]) == (0, None, None, None)
    shown = got["interaction"]["check"]
    assert shown["state"] == "waiting" and shown["held_step"] is None
    assert shown["summary_coming"] is True and shown["redoing"] is True and shown["can_redo"] is False
    assert contact_step(bd_db, MARISA) == step_before, "nothing reaches the contact"

    claude = FakeClaude(NEW)
    [done] = tick(claude)
    assert (done["interaction_id"], done["result"], done["step"]) == (iid, "summarized", "held")
    assert len(claude.calls) == 1, "one ask"
    assert "Jayhawk Floors" in claude.calls[0]["input"], "asked from the transcript as it is now"
    assert claude.calls[0]["prompt"] == calls_prompt()
    assert interaction(bd_db, iid)["summary"] == NEW["summary"]
    [new] = held(bd_db, iid)
    assert (new["action"], new["due_date"]) == ("Send Jayhawk Floors the sealer spec sheet", dt.date(2026, 11, 17))
    assert contact_step(bd_db, MARISA) == step_before, "the new step is held until Accept, like the first one"
    assert bells == []
    after = entry(bd_as_user(AVERY), MARISA, iid)["check"]
    assert after["state"] == "waiting" and after["redoing"] is False and after["summary_coming"] is False
    assert after["can_redo"] is False and after["held_step"]["id"] == new["id"]
    assert after["first_transcript"] == before["transcript"], "the first transcript is still kept"
    # Accept puts the new step on by today's rule (Marisa has no step ahead).
    ok(bd_as_user(AVERY).post(accept_path(iid), json=seen(iid)))
    assert contact_step(bd_db, MARISA)["next_step"] == "Send Jayhawk Floors the sealer spec sheet"


def calls_prompt():
    from bd import call_summary
    return call_summary.SYSTEM_PROMPT


def test_a_second_redo_while_queued_changes_nothing(summarised, bd_db, bd_as_user):
    iid = summarised()
    fixed(bd_as_user, iid)
    ok(redo(bd_as_user(AVERY), iid))
    run = dict(run_row(bd_db, iid))
    check = dict(check_row(bd_db, iid))
    events = bd_db.execute("select count(*) as n from bd.events").fetchone()["n"]
    again = ok(redo(bd_as_user(AVERY), iid))
    assert again["changed"] is False and again["interaction"]["check"]["redoing"] is True
    assert dict(run_row(bd_db, iid)) == run and dict(check_row(bd_db, iid)) == check
    assert bd_db.execute("select count(*) as n from bd.events").fetchone()["n"] == events
    claude = FakeClaude(NEW)
    assert [d["interaction_id"] for d in tick(claude)] == [iid] and len(claude.calls) == 1, "one Claude call"
    assert tick(claude) == [] and len(claude.calls) == 1


def test_redo_while_the_first_summary_is_still_queued_changes_nothing(calls, bd_db, bd_as_user):
    """Claude has not answered yet (a transcript, no summary): the worker will read the transcript as it is."""
    iid = calls(MARISA)
    fixed(bd_as_user, iid)
    got = ok(redo(bd_as_user(AVERY), iid))
    assert got["changed"] is False and run_row(bd_db, iid) is None


def test_when_claude_cannot_be_reached_redo_backs_off_as_today_and_keeps_saying_a_summary_is_being_written(
        summarised, bd_db, bd_as_user, clock):
    iid = summarised()
    fixed(bd_as_user, iid)
    ok(redo(bd_as_user(AVERY), iid))
    claude = FakeClaude(RuntimeError("claude CLI exited with code 1"), NEW)
    assert [d["result"] for d in tick(claude)] == ["failed"]
    run = run_row(bd_db, iid)
    assert run["attempts"] == 1 and run["done_at"] is None and run["last_error"] == "RuntimeError"
    from bd import call_summary
    wait = (run["next_at"] - run["updated_at"]).total_seconds() / 60
    assert round(wait) == call_summary.backoff_minutes(1), "the same backoff as the first summary"
    shown = entry(bd_as_user(AVERY), MARISA, iid)["check"]
    assert shown["summary_coming"] is True and shown["redoing"] is True and shown["can_redo"] is False
    assert not (interaction(bd_db, iid)["summary"] or "").strip() and held(bd_db, iid) == []
    assert tick(claude) == [] and len(claude.calls) == 1, "not asked again at once"
    assert ok(redo(bd_as_user(AVERY), iid))["changed"] is False, "still queued: a press changes nothing"
    clock("2026-11-04T10:45:00-06:00")
    assert [d["result"] for d in tick(claude)] == ["summarized"] and len(claude.calls) == 2
    assert interaction(bd_db, iid)["summary"] == NEW["summary"]


def test_a_summary_a_person_types_while_redo_waits_is_kept_and_the_run_is_marked_done(summarised, bd_db,
                                                                                      bd_as_user):
    iid = summarised()
    fixed(bd_as_user, iid)
    ok(redo(bd_as_user(AVERY), iid))
    ok(patch(bd_as_user(AVERY), iid, {"summary": "Avery's own words."}))
    claude = FakeClaude(NEW)
    tick(claude)
    assert claude.calls == [], "their words win: Claude is not asked"
    assert interaction(bd_db, iid)["summary"] == "Avery's own words."
    run = run_row(bd_db, iid)
    assert run["done_at"] is not None and run["next_at"] is None and run["attempts"] == 0, "done, unchanged"
    assert held(bd_db, iid) == []
    shown = entry(bd_as_user(AVERY), MARISA, iid)["check"]
    assert shown["summary_coming"] is False and shown["redoing"] is False and shown["can_redo"] is False


def test_a_summary_a_person_types_while_claude_runs_the_redo_is_kept(summarised, bd_db, bd_as_user):
    iid = summarised()
    fixed(bd_as_user, iid)
    ok(redo(bd_as_user(AVERY), iid))

    def claude(user_input, system_prompt, model):
        bd_db.execute("update bd.interactions set summary = 'Avery got there first.' where id = %s", (iid,))
        return NEW
    [done] = tick(claude)
    assert done["result"] == "skipped"
    assert interaction(bd_db, iid)["summary"] == "Avery got there first." and held(bd_db, iid) == []
    assert run_row(bd_db, iid)["done_at"] is not None


def test_a_transcript_fixed_while_claude_runs_is_asked_about_again(summarised, bd_db, bd_as_user):
    """The reply came from the transcript as it was: it is not written, and Claude is asked from the new one."""
    iid = summarised()
    fixed(bd_as_user, iid)
    ok(redo(bd_as_user(AVERY), iid))
    seen_inputs = []

    def claude(user_input, system_prompt, model):
        seen_inputs.append(user_input)
        if len(seen_inputs) == 1:
            bd_db.execute("update bd.interactions set transcript = transcript || ' Prairie Ridge too.' where id = %s",
                          (iid,))
            return GOOD
        return NEW
    done = tick(claude)
    assert [d["result"] for d in done] == ["stale", "summarized"], done
    assert "Prairie Ridge too." not in seen_inputs[0] and "Prairie Ridge too." in seen_inputs[1]
    assert interaction(bd_db, iid)["summary"] == NEW["summary"]
    [new] = held(bd_db, iid)
    assert new["action"] == NEW["next_step"]["action"]


def test_a_failure_from_a_run_redo_reset_does_not_bring_back_its_old_backoff(summarised, bd_db, bd_as_user):
    """Claude was already running when Redo reset the call's run: that attempt's failure is about the run as it was,
    so the reset run keeps no attempts and no retry time, and the worker asks Claude again at once."""
    iid = summarised()
    fixed(bd_as_user, iid)
    ok(redo(bd_as_user(AVERY), iid))
    bd_db.execute("update bd.call_summary_runs set attempts = 3 where interaction_id = %s", (iid,))
    asked = []

    def claude(user_input, system_prompt, model):
        asked.append(user_input)
        if len(asked) == 1:
            # While Claude runs: Avery types her own summary and fixes the transcript again, then presses Redo.
            ok(patch(bd_as_user(AVERY), iid, {"summary": "Avery's own words.",
                                              "transcript": FIXED + " Prairie Ridge too."}))
            assert ok(redo(bd_as_user(AVERY), iid))["changed"] is True
            raise RuntimeError("claude CLI exited with code 1")
        return NEW
    done = tick(claude)
    assert [d["result"] for d in done] == ["failed"], done
    run = run_row(bd_db, iid)
    assert (run["attempts"], run["next_at"], run["done_at"]) == (0, None, None), "the reset run is left as Redo made it"
    assert [d["result"] for d in tick(claude)] == ["summarized"] and len(asked) == 2, "asked again at once"
    assert "Prairie Ridge too." in asked[1]


# ── Accept while Redo summary is being written ───────────────────────────────────────────────────
REDO_WAITING = "Claude is writing a new summary. Check it when it comes."


def test_accept_while_claude_writes_the_new_summary_is_refused_and_nothing_reaches_the_contact(
        summarised, bd_db, bd_as_user, bells):
    """The check box showed Accept beside "Claude is writing a new summary." (or a second tab still shows the old
    summary): an Accept now would let Claude's new step reach the contact with nobody checking it."""
    iid = summarised()
    ok(bd_as_user(AVERY).post(accept_path(iid), json=seen(iid)))
    on_contact = contact_step(bd_db, MARISA)
    fixed(bd_as_user, iid)
    ok(redo(bd_as_user(AVERY), iid))
    for who in (AVERY, EMERY):
        refused(bd_as_user(who).post(accept_path(iid), json={"held_step_id": None}), 409, REDO_WAITING)
    row = check_row(bd_db, iid)
    assert row["accepted_at"] is None and row["accepted_by"] is None, "nothing accepted"
    tick(FakeClaude(NEW))
    assert held(bd_db, iid)[0]["action"] == NEW["next_step"]["action"], "the new step is held"
    assert contact_step(bd_db, MARISA) == on_contact, "nothing reached the contact"
    assert bells == []
    ok(bd_as_user(AVERY).post(accept_path(iid), json=seen(iid)))
    assert contact_step(bd_db, MARISA)["next_step"] == NEW["next_step"]["action"]


def test_accept_while_redo_waits_is_allowed_once_a_person_typed_the_summary(summarised, bd_db, bd_as_user):
    """Their words win: nothing of Claude's is coming, so there is something to check again."""
    iid = summarised()
    fixed(bd_as_user, iid)
    ok(redo(bd_as_user(AVERY), iid))
    ok(patch(bd_as_user(AVERY), iid, {"summary": "Avery's own words."}))
    got = ok(bd_as_user(AVERY).post(accept_path(iid), json={"held_step_id": None}))
    assert got["changed"] is True and got["interaction"]["check"]["state"] == "checked"


def test_accept_before_claudes_first_summary_still_works(calls, bd_db, bd_as_user):
    """Only Redo's new summary is waited for: the first one may still be accepted before it arrives (#1096)."""
    iid = calls(MARISA)
    got = ok(bd_as_user(AVERY).post(accept_path(iid), json={"held_step_id": None}))
    assert got["changed"] is True


# ── Redo on an accepted call (open question 6) ───────────────────────────────────────────────────
def test_redo_on_an_accepted_call_puts_it_back_to_waiting_and_holds_the_new_step(summarised, bd_db, bd_as_user,
                                                                                 bells):
    iid = summarised()
    ok(bd_as_user(AVERY).post(accept_path(iid), json=seen(iid)))
    on_contact = contact_step(bd_db, MARISA)
    assert on_contact["next_step"] == "Call Marisa about the sealer"
    shown = fixed(bd_as_user, iid)["check"]
    assert shown["state"] == "checked" and shown["can_redo"] is True
    got = ok(redo(bd_as_user(AVERY), iid))
    assert got["changed"] is True
    row = check_row(bd_db, iid)
    assert row["accepted_at"] is None and row["accepted_by"] is None
    assert got["interaction"]["check"]["state"] == "waiting", "Claude's new words are unchecked"
    assert contact_step(bd_db, MARISA) == on_contact, "the step already on the contact stays until the next Accept"
    tick(FakeClaude(NEW))
    assert held(bd_db, iid)[0]["action"] == NEW["next_step"]["action"]
    assert contact_step(bd_db, MARISA) == on_contact, "held, not on the contact"
    assert bells == []
    ok(bd_as_user(AVERY).post(accept_path(iid), json=seen(iid)))
    assert contact_step(bd_db, MARISA)["next_step"] == NEW["next_step"]["action"], "Claude's old step is replaced"
    assert check_row(bd_db, iid)["accepted_by"] == AVERY


def test_redo_on_a_call_the_migration_marked_checked_waits_too(calls, bd_db, bd_as_user):
    """A Recorded call already in the CRM when the check shipped (checked by nobody)."""
    iid = calls(MARISA)
    tick(FakeClaude(GOOD))
    bd_db.execute("update bd.call_checks set accepted_at = now(), accepted_by = null where interaction_id = %s",
                  (iid,))
    bd_db.execute("update bd.ai_recommendations set status = 'dismissed' where interaction_id = %s", (iid,))
    fixed(bd_as_user, iid)
    assert ok(redo(bd_as_user(AVERY), iid))["interaction"]["check"]["state"] == "waiting"
    tick(FakeClaude(NEW))
    assert contact_step(bd_db, MARISA)["next_step"] is None and held(bd_db, iid)


# ── who, and what is refused ─────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("who", [BLAIR, CASEY, DEVON])
def test_only_the_person_who_logged_it_or_a_bd_admin_may_redo(summarised, bd_db, bd_as_user, who):
    iid = summarised()
    fixed(bd_as_user, iid)
    before = (dict(interaction(bd_db, iid)), dict(check_row(bd_db, iid)), dict(run_row(bd_db, iid)))
    refused(redo(bd_as_user(who), iid), 403, NOT_YOURS)
    assert (dict(interaction(bd_db, iid)), dict(check_row(bd_db, iid)), dict(run_row(bd_db, iid))) == before


@pytest.mark.parametrize("admin", [EMERY, FRANKIE])
def test_a_bd_admin_may_redo_someone_elses_call(summarised, bd_db, bd_as_user, admin):
    iid = summarised()
    fixed(bd_as_user, iid)
    assert ok(redo(bd_as_user(admin), iid))["changed"] is True
    [ev] = bd_db.execute("select * from bd.events where kind = 'call_summary_redone'").fetchall()
    assert ev["actor_id"] == admin


def test_redo_before_the_transcript_was_fixed_is_refused(summarised, bd_db, bd_as_user):
    iid = summarised()
    before = (dict(interaction(bd_db, iid)), dict(check_row(bd_db, iid)), dict(run_row(bd_db, iid)))
    refused(redo(bd_as_user(AVERY), iid), 409, EDIT_FIRST)
    assert (dict(interaction(bd_db, iid)), dict(check_row(bd_db, iid)), dict(run_row(bd_db, iid))) == before
    # Fixed, redone, summarised again: the transcript has not changed since, so another Redo is refused too.
    fixed(bd_as_user, iid)
    ok(redo(bd_as_user(AVERY), iid))
    tick(FakeClaude(NEW))
    refused(redo(bd_as_user(AVERY), iid), 409, EDIT_FIRST)


def test_redo_on_a_call_with_nothing_to_check_or_no_call_is_refused(bd_seeded, bd_as_user, clock):
    clock(NOW)
    note = ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/interactions" % MARISA,
                                     json={"kind": "call", "outcome": "answered", "summary": "Typed."}))
    refused(redo(bd_as_user(AVERY), note["interaction"]["id"]), 409, NOTHING_TO_CHECK)
    refused(redo(bd_as_user(AVERY), 999999), 404)


def test_redo_logs_one_event_and_no_words_of_the_call(summarised, bd_db, bd_as_user, caplog):
    caplog.set_level(logging.DEBUG)
    iid = summarised()
    fixed(bd_as_user, iid)
    ok(redo(bd_as_user(AVERY), iid))
    tick(FakeClaude(NEW))
    [ev] = bd_db.execute("select * from bd.events where kind = 'call_summary_redone'").fetchall()
    assert ev["actor_id"] == AVERY and ev["contact_id"] is None, "an audit row, never on the timeline"
    assert ev["data"]["interaction_id"] == iid and ev["data"]["contact_id"] == MARISA
    text = repr(ev["data"]) + (ev["detail"] or "") + "\n".join(r.getMessage() for r in caplog.records)
    for word in ("sealer", "spec sheet", "15th", "Jayhawk", "Marisa"):
        assert word not in text, word
