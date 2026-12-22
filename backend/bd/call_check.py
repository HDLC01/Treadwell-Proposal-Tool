"""Check the call (#1096, spec #1095; GLOSSARY.md "Recorded call", "Waiting for you to check"): every Recorded
call filed from now on waits for its salesperson's check, and Claude's next step waits with it.

    from bd import call_check
    call_check.start(conn, interaction_id, speech=True)   # filed: it waits (no speech: checked at once)
    call_check.mark_checked(conn, interaction_id)         # checked by nobody (no speech, a person's words)
    call_check.waiting(conn, interaction_id)              # does it wait? (locks its row)
    call_check.record_edit(conn, interaction_id, person, first_transcript=old)   # Edited by (#1097)

REDO SUMMARY (#1098) is call_summary.redo's: it puts a call (even an accepted one) back to waiting and stamps
redo_at, once the transcript was edited (transcript_changed) since the summary worker last finished with the call.

THE STATE lives in call_checks (migration 032), one row per Recorded call, deleted with it. A call WAITS while
its accepted_at is null and is CHECKED once it is set; accepted_by is who pressed Accept, null when nobody did
(the migration's rows for the calls already in the CRM, a recording with no speech, a call whose summary a
person wrote in the after-a-call box). A call with no row is not a Recorded call and has no check.

WHEN A CALL STARTS TO WAIT (each in the caller's transaction):
  * Record a Call (recordings.file_call): when the call is filed from the uploaded audio. Its transcript comes
    later; one with no speech marks it checked (recordings.save_transcript);
  * the Call recorder (recorder.file_upload): when its upload files the call on the intent's contact, alone or
    joined to a call the person logged first from the after-a-call box. A recording with no speech is checked;
  * an Unmatched call of either provider, when an assistant or a BD admin attaches it (the admin router).
A call whose summary is the person's own words from the after-a-call box (the recorder's join, either order)
is checked by nobody: Claude writes none, so there is nothing of Claude's to check (spec #1095 open question 1,
its recommended answer).

WHAT WAITING HOLDS BACK, and Accept, are call_summary.py's (its _write keeps Claude's step as a 'held'
suggestion on a waiting call; call_summary.accept applies it by Option B). This module is a leaf: recorder.py,
recordings.py and call_summary.py import it, never the other way round.

EDITS (#1097): a change to the call's summary, its held step (before Accept) or its transcript records its last
editor and when (edited_by, edited_at). The first time the transcript changes, the transcript as it was is kept in
first_transcript, once. An edit never accepts the call and never runs the opening-words rule again, so the call's
outcome and its Unanswered try stay as they are. An edited summary is a person's words: the summary worker writes
only on a call with no summary.

WHO MAY CHECK: auth.may_change_entry, the rule for editing a logged call (the person who logged it, or a BD
admin). Nothing here logs a word of the call.
"""
from __future__ import annotations


def start(conn, interaction_id, *, speech: bool = True) -> None:
    """The call was filed: it waits for its check, or, with no speech in it, is checked by nobody. A call that
    already has a check keeps it (the recorder's join of a call filed before)."""
    conn.execute("insert into call_checks (interaction_id, accepted_at)"
                 " values (%s, case when %s then null else bd_now() end) on conflict (interaction_id) do nothing",
                 (interaction_id, bool(speech)))


def mark_checked(conn, interaction_id) -> None:
    """Checked by nobody: a recording with no speech, or a call whose summary a person wrote. A call already
    checked keeps who checked it and when. A step of Claude's held on the call (the summary worker got there
    before the after-a-call box's words) is set aside: nobody accepted it, so it never reaches the contact, and
    a checked call holds nothing."""
    conn.execute("update call_checks set accepted_at = bd_now() where interaction_id = %s and accepted_at is null",
                 (interaction_id,))
    conn.execute("update ai_recommendations set status = 'dismissed', decided_at = bd_now()"
                 " where interaction_id = %s and status = 'held'", (interaction_id,))


def record_edit(conn, interaction_id, person: dict, *, first_transcript: str | None = None) -> bool:
    """A person edited the call's summary, its held step or its transcript (#1097, PATCH /api/bd/interactions/{id}):
    they are its last editor, now ("Edited by <name>"). `first_transcript` is the transcript as it was before a
    transcript edit (None when the transcript did not change); it is kept the first time only and never
    overwritten ('' when the call had none). A transcript edit also marks the transcript changed (transcript_changed,
    migration 035) until the summary worker next finishes with the call: Redo summary shows meanwhile (#1098). Editing never
    accepts the call (spec #1095 open question 6) and never touches its outcome. A call with no check (not a
    Recorded call) records nothing: returns False."""
    heard = first_transcript is not None
    row = conn.execute(
        "update call_checks set edited_at = bd_now(), edited_by = %s,"
        " first_transcript = case when %s then coalesce(first_transcript, %s) else first_transcript end,"
        " transcript_changed = transcript_changed or %s"
        " where interaction_id = %s returning interaction_id",
        (person["id"], heard, first_transcript or "", heard, interaction_id)).fetchone()
    return row is not None


def redo_state(transcript, summary, done_at, transcript_changed) -> str:
    """Where a Recorded call stands for Redo summary (#1098), from its transcript, its summary, its summary run's
    done_at and its check's transcript_changed: "queued" (a transcript, no summary, and the summary worker not done
    with it: Claude is writing a summary), "ready" (a person edited the transcript since the worker last finished
    with the call: Claude summarised it, or left a person's words alone; Hanz, spec #1095 open question 7) or "no"
    (nothing new for Claude to read). Pure: serialize.call_check and call_summary.redo both read it."""
    if not (transcript or "").strip():
        return "no"
    if not (summary or "").strip() and done_at is None:
        return "queued"
    return "ready" if transcript_changed else "no"


def has_check(conn, interaction_id) -> bool:
    """Is this a Recorded call (it has a check, waiting or accepted)?"""
    return conn.execute("select 1 from call_checks where interaction_id = %s",
                        (interaction_id,)).fetchone() is not None


def waiting(conn, interaction_id) -> bool:
    """Does this call wait for its check? Locks its check row for the caller's transaction."""
    row = conn.execute("select accepted_at from call_checks where interaction_id = %s for update",
                       (interaction_id,)).fetchone()
    return row is not None and row["accepted_at"] is None
