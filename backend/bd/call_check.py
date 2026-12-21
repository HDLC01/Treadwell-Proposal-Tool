"""Check the call (#1096, spec #1095; GLOSSARY.md "Recorded call", "Waiting for you to check"): every Recorded
call filed from now on waits for its salesperson's check, and Claude's next step waits with it.

    from bd import call_check
    call_check.start(conn, interaction_id, speech=True)   # filed: it waits (no speech: checked at once)
    call_check.mark_checked(conn, interaction_id)         # checked by nobody (no speech, a person's words)
    call_check.waiting(conn, interaction_id)              # does it wait? (locks its row)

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


def waiting(conn, interaction_id) -> bool:
    """Does this call wait for its check? Locks its check row for the caller's transaction."""
    row = conn.execute("select accepted_at from call_checks where interaction_id = %s for update",
                       (interaction_id,)).fetchone()
    return row is not None and row["accepted_at"] is None
