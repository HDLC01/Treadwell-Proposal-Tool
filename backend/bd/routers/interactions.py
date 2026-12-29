"""Interactions: GET/POST /api/bd/contacts/{id}/interactions (the timeline and logging),
PATCH/DELETE /api/bd/interactions/{id}, POST /api/bd/interactions/{id}/accept and /redo-summary
(docs/bd/api-contract.md "Interactions").

BD's interactions routes, moved under /api/bd/ (#807) with the same checks, answers and words. This
Week's call dialog logs calls through them. The rules live in bd/interactions_service.py (shared
with the week router and, later, the importer and the telephony webhook); this module checks who
may do what, validates the body with BD's words and shapes the answers through bd/serialize.py.

Who:
    GET    any signed-in role
    POST   salesperson, admin; an assistant may log notes only ("Assistants can add notes only.")
    PATCH  the user who logged it, or an admin ("Only the person who logged this can change it.");
           an assistant cannot turn her note into another kind. `direction` is "I sent it" (out)
           or "They sent it" (in) for an email or text (#867); on any other kind it is left off
    DELETE admin
    POST .../accept  the user who logged it, or an admin (PATCH's rule, NOT_YOURS when refused): a Recorded
           call's check (#1096). The body names the held step the page showed ({"held_step_id": id or null});
           409 STEP_CHANGED when the call now holds another, so a step nobody saw never lands; 409 REDO_WAITING
           while Redo summary's new summary is still being written (nothing new to check yet)
    POST .../redo-summary  the same rule: Redo summary (#1098, GLOSSARY.md "Redo summary"). Clears Claude's summary
           and held step and resets the call's summary run so the summary worker asks Claude again at once, from
           the transcript as it is now. Allowed once the transcript was edited since Claude last summarised the call
           (409 EDIT_FIRST otherwise); pressed again while the call is queued, it changes nothing (changed false).
           An accepted call goes back to waiting: Claude's new words are unchecked

PATCH on a Recorded call (#1097, GLOSSARY.md "Edited by"): a change to its `summary` or `transcript`, or to its held
step (`held_step` {id, action, due_date, promised?}: before Accept only, 409 HELD_GONE after it and 409
HELD_CHANGED when the call holds another), records the editor and the time on its check, and the first time the
transcript changes the transcript as it was is kept (call_check.record_edit). Saving what is already there is not
an edit. An edit never accepts the call, never runs the opening-words rule again and never changes the outcome.

POST and PATCH answer `no_answer_email` (#990, spec #988): the No-answer email of the contact's company after
the change (bd/no_answer.py), or null. The page opens the pop-up only when it is due, `for_me` and its `id` is
the entry just logged (the Unanswered try that reached the count). PATCH also answers `task` (#993): the row the
contact's company holds on the contact owner's week this week ({task_id, status, company}, no_answer.contact_row),
or null, for a page to redraw its badge (no page reads it yet: the contact page reloads after an edit). An edit
never opens, closes or reopens that row. A PATCH that changes
a Record a Call recording's outcome is a person's pick (recordings.mark_picked): it confirms the recording, so its
no answer or voicemail now counts as an Unanswered try.

One Call click, one call (#846): a call the person logs from the after-a-call sheet after the Call
recorder already filed that call is the recorded call, changed (recorder.join_own_log), not a second
row. The answer has the same shape either way.
"""
from __future__ import annotations

from typing import Any

from fastapi import Body, Depends

from .. import auth, bizdate, call_summary, db, errors, events, notify, paging, recordings, serialize, web
from .. import interactions_service as svc
from .. import call_check, no_answer, recorder

router = web.make_router()

# The earliest moment an interaction may be logged at (Central): the importer's dates start in
# 1990 too. An earlier one (year 1, say) is a typo, and would overflow the Central conversion.
EARLIEST_OCCURRED = 1990
_INT_MAX = 2 ** 31 - 1
ASSISTANT_NOTES_ONLY = "Assistants can add notes only."
NOT_YOURS = svc.NOT_YOURS
NO_CONTACT = "That contact does not exist."
NO_INTERACTION = svc.NO_INTERACTION
NOTHING_TO_CHECK = "That call has nothing to check."
STEP_CHANGED = "Claude's suggested next step changed after you opened this call. Look at it again, then accept."
SAY_THE_STEP = "Say which suggested next step you saw (null for none)."
HELD_GONE = "This call is already checked. Change its next step on the contact."
HELD_CHANGED = "Claude's suggested next step changed after you opened this call. Look at it again."
TRANSCRIPT_EMPTY = "The transcript can't be empty."
HELD_SHAPE = "Send the step as {id, action, due_date}."
EDIT_FIRST = "Fix the transcript first. Redo summary writes the summary again from the fixed transcript."
REDO_WAITING = "Claude is writing a new summary. Check it when it comes."
HELD_ACTION_MAX = 500      # the contact's next_step (contacts_service.TEXT_MAX), as the suggestion's Confirm


# ── input helpers ────────────────────────────────────────────────────────────────────────────
def _occurred_at(value):
    """A timestamp that has happened (its Central date is not after today) and is not before
    1990, as an aware datetime. Review finding DATA-3: the Central conversion is inside the same
    try, so a moment near year 1 (which overflows it) is the plain 400, never a 500."""
    if not isinstance(value, str) or not value.strip():
        raise errors.bad_request("Some fields need fixing.", {"occurred_at": "Use a date and time (ISO 8601)."})
    try:
        at = bizdate.parse_ts(value)
        day = at.astimezone(bizdate.BIZ_TZ).date()      # at is an aware datetime: biz_date(at)'s own branch
    except (ValueError, TypeError, OverflowError):
        raise errors.bad_request("Some fields need fixing.",
                                 {"occurred_at": "Use a date and time (ISO 8601)."}) from None
    if day.year < EARLIEST_OCCURRED:
        raise errors.bad_request("Some fields need fixing.",
                                 {"occurred_at": "Use a date from %d on." % EARLIEST_OCCURRED})
    if day > bizdate.today_central():
        raise errors.bad_request("That time is in the future.", {"occurred_at": "Pick a time that has happened."})
    return at


def _duration(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        n = None
    elif isinstance(value, int):
        n = value
    elif isinstance(value, float) and value.is_integer():
        n = int(value)
    elif isinstance(value, str) and value.strip().isascii() and value.strip().isdigit():
        n = int(value.strip())
    else:
        n = None
    if n is None or n < 0 or n > _INT_MAX:
        raise errors.bad_request("Some fields need fixing.", {"duration_s": "Use a whole number of seconds."})
    return n


def _text(value, field: str, limit: int, empty):
    if value is None or value == "":
        return empty
    if not isinstance(value, str):
        raise errors.bad_request("Some fields need fixing.", {field: "Use text."})
    if len(value) > limit:
        raise errors.bad_request("Some fields need fixing.", {field: "Too long."})
    return value


def _direction(value):
    if value is None or value == "":
        return None
    if value not in svc.DIRECTIONS:
        raise errors.bad_request("Some fields need fixing.", {"direction": "Use in or out."})
    return value


def _held_step(value):
    """PATCH's `held_step` (#1097), checked: (id, action, due_date, promised or None). 400 with the field to fix, in
    the words of the suggestion's Confirm (bd/routers/recommendations.py). A date before today (Central) is refused
    by call_summary.edit_held, unless it is the step's own day (the words of a step left waiting can be fixed)."""
    sid = paging.as_id(value.get("id")) if isinstance(value, dict) else None
    if sid is None:
        raise errors.bad_request("Some fields need fixing.", {"held_step": HELD_SHAPE})
    fields = {}
    action = value.get("action")
    if not isinstance(action, str) or not action.strip():
        fields["action"] = "Say what's next."
    elif len(action.strip()) > HELD_ACTION_MAX:
        fields["action"] = "Use at most %d characters." % HELD_ACTION_MAX
    day = value.get("due_date")
    if day is not None and day != "":
        try:
            if not isinstance(day, str):
                raise ValueError
            day = bizdate.parse_date(day)
        except ValueError:
            fields["due_date"] = "Use a date (YYYY-MM-DD)."
    else:
        day = None
    promised = value.get("promised")
    if promised is not None and not isinstance(promised, bool):
        fields["promised"] = "Use true or false."
    if fields:
        raise errors.bad_request("Some fields need fixing.", fields)
    return sid, action.strip(), day, promised


def _kind_outcome(kind, outcome):
    try:
        return svc.normalize_kind(kind, outcome)
    except svc.InteractionInputError as e:
        raise errors.bad_request(e.message, e.fields) from None


# ── routes ───────────────────────────────────────────────────────────────────────────────────
@router.get("/api/bd/contacts/{id}/interactions")
def list_interactions(id: str, user: dict = Depends(auth.current_user)):
    cid = paging.path_id(id, NO_CONTACT)
    with db.connect() as conn:
        c = conn.execute("select c.id, c.source, c.created_at, c.name, c.company_id, co.name as company_name"
                         " from contacts c join companies co on co.id = c.company_id where c.id = %s",
                         (cid,)).fetchone()
        if c is None:
            raise errors.not_found(NO_CONTACT)
        items = svc.timeline(conn, c, user)
    return {"ok": True, "items": items}


@router.post("/api/bd/contacts/{id}/interactions")
def log_interaction(id: str, body: Any = Body(None), user: dict = Depends(auth.current_user)):
    body = paging.json_object(body)
    if user.get("role") == "assistant":
        if body.get("kind") != "note":
            raise errors.forbidden(ASSISTANT_NOTES_ONLY)
    elif not auth.has_role(user, "salesperson"):
        raise errors.forbidden()
    cid = paging.path_id(id, NO_CONTACT)
    with db.connect() as conn:
        c = conn.execute("select id from contacts where id = %s for update", (cid,)).fetchone()
        if c is None:
            raise errors.not_found(NO_CONTACT)
        kind, outcome = _kind_outcome(body.get("kind"), body.get("outcome"))
        raw_at = body.get("occurred_at")
        at = None if raw_at is None or raw_at == "" else _occurred_at(raw_at)
        duration = _duration(body.get("duration_s"))
        summary = _text(body.get("summary"), "summary", svc.SUMMARY_MAX, "")
        transcript = _text(body.get("transcript"), "transcript", svc.TRANSCRIPT_MAX, None)
        direction = _direction(body.get("direction"))
        out = recorder.join_own_log(conn, cid, user, kind=kind, outcome=outcome, occurred_at=at,
                                    direction=direction, summary=summary)
        if out is None:
            out = svc.log_interaction(conn, cid, user, kind=kind, outcome=outcome, occurred_at=at,
                                      direction=direction, duration_s=duration, summary=summary,
                                      transcript=transcript)
        crow = svc.recompute_contact(conn, cid)
        # The No-answer email of the contact's company after this entry (#990): due once the Unanswered try that
        # reaches the count is logged, for the contact owner only (`for_me`), whoever logged it.
        email = no_answer.for_contact(conn, cid, user["id"])
    # `task` is always null: logging never closes a row, only Done does (#1011). The contract keeps the
    # key (docs/bd/api-contract.md, POST /api/bd/interactions); no page reads it.
    return {
        "ok": True,
        "interaction": serialize.interaction(out["interaction"], user),
        "contact": serialize.contact(crow),
        "task": None,
        # The suggestion as the sheet shows it: none when it repeats the contact's next step (a second no-answer
        # the same day as the one whose suggestion became the step).
        "recommendation": svc.shown_suggestion(out["recommendation"], crow),
        "missed_call": out["missed_call"],
        "no_answer_email": email,
    }


@router.patch("/api/bd/interactions/{id}")
def patch_interaction(id: str, body: Any = Body(None), user: dict = Depends(auth.current_user)):
    iid = paging.path_id(id, NO_INTERACTION)
    body = paging.json_object(body)
    with db.connect() as conn:
        row = conn.execute("select * from interactions where id = %s for update", (iid,)).fetchone()
        if row is None:
            raise errors.not_found(NO_INTERACTION)
        if not auth.may_change_entry(user, row["user_id"]):
            raise errors.forbidden(NOT_YOURS)
        changes = {}
        if "kind" in body or "outcome" in body:
            new_kind = body.get("kind") or ("call" if row["kind"] == "voicemail" and body.get("outcome") else row["kind"])
            new_outcome = body["outcome"] if "outcome" in body else row["outcome"]
            kind, outcome = _kind_outcome(new_kind, new_outcome)
            if user.get("role") == "assistant" and kind != "note":
                raise errors.forbidden(ASSISTANT_NOTES_ONLY)
            changes["kind"], changes["outcome"] = kind, outcome
            # A person picked how a Record a Call call went (#885): its transcript never changes it.
            recordings.mark_picked(conn, iid)
        if "direction" in body:
            changes["direction"] = _direction(body["direction"])
        if "occurred_at" in body:
            changes["occurred_at"] = _occurred_at(body["occurred_at"])
        if "duration_s" in body:
            changes["duration_s"] = _duration(body["duration_s"])
        if "summary" in body:
            changes["summary"] = _text(body["summary"], "summary", svc.SUMMARY_MAX, "")
        if "transcript" in body:
            changes["transcript"] = _text(body["transcript"], "transcript", svc.TRANSCRIPT_MAX, None)
            # A Recorded call's transcript is fixed, never emptied (#1097): an empty one would hide it, and its
            # first transcript, from every reader.
            if changes["transcript"] is None and row["transcript"] and call_check.has_check(conn, iid):
                raise errors.bad_request("Some fields need fixing.", {"transcript": TRANSCRIPT_EMPTY})
        held = _held_step(body["held_step"]) if "held_step" in body else None
        stepped = False
        if held is not None:
            # Claude's held step, changed before Accept (#1097): the person's step from now.
            try:
                stepped = call_summary.edit_held(conn, iid, user, *held, bizdate.today_central())
            except call_summary.NothingToCheck:
                raise errors.conflict(NOTHING_TO_CHECK) from None
            except call_summary.AlreadyChecked:
                raise errors.conflict(HELD_GONE) from None
            except call_summary.StepChanged:
                raise errors.conflict(HELD_CHANGED) from None
            except call_summary.PastDay:
                raise errors.bad_request("Some fields need fixing.", {"due_date": "Pick today or a later day."}) from None
        # Edited by (#1097): what really changed on a Recorded call. A transcript edit keeps the first transcript.
        said = "summary" in changes and (changes["summary"] or "") != (row["summary"] or "")
        heard = "transcript" in changes and (changes["transcript"] or "") != (row["transcript"] or "")
        if said or heard or stepped:
            call_check.record_edit(conn, iid, user, first_transcript=(row["transcript"] or "") if heard else None)
        irow = svc.update_interaction(conn, row, changes)
        # The No-answer email after the edit, and the row it shows on (#993): an edit never moves the row (an edit
        # into a Real conversation clears the email and leaves the row open; one into no answer after Done makes
        # the email due on the Done row), so the page only redraws its badge.
        email = no_answer.for_contact(conn, row["contact_id"], user["id"])
        task = no_answer.contact_row(conn, row["contact_id"])
    return {"ok": True, "interaction": serialize.interaction(irow, user), "no_answer_email": email, "task": task}


@router.delete("/api/bd/interactions/{id}")
def delete_interaction(id: str, user: dict = Depends(auth.require_role())):
    iid = paging.path_id(id, NO_INTERACTION)
    with db.connect() as conn:
        row = conn.execute("select id, contact_id, kind, occurred_at from interactions where id = %s for update",
                           (iid,)).fetchone()
        if row is None:
            raise errors.not_found(NO_INTERACTION)
        audio = recordings.files_of_call(conn, iid)
        svc.delete_interaction(conn, iid)
        # An audit row with no contact_id, so it never shows on the contact's timeline.
        events.log_event(conn, "interaction_deleted", actor=user, contact_id=None,
                         data={"interaction_id": iid, "contact_id": row["contact_id"], "kind": row["kind"],
                               "occurred_at": serialize.ts(row["occurred_at"])})
    # Its Record a Call audio (#884), once the delete has committed.
    recordings.remove(audio)
    return {"ok": True, "deleted": iid}


def _own_call_for_update(conn, iid: int, user: dict):
    """The entry `iid`, locked for this transaction, when `user` may change it (PATCH's rule: the person who logged
    it, or an admin): Accept's and Redo summary's opening steps. 404 when it does not exist, 403 when not theirs."""
    row = conn.execute("select id, contact_id, user_id from interactions where id = %s for update", (iid,)).fetchone()
    if row is None:
        raise errors.not_found(NO_INTERACTION)
    if not auth.may_change_entry(user, row["user_id"]):
        raise errors.forbidden(NOT_YOURS)
    return row


@router.post("/api/bd/interactions/{id}/accept")
def accept_call(id: str, body: Any = Body(None), user: dict = Depends(auth.current_user)):
    """Accept a Recorded call (#1096): it is checked, by this person, now, and Claude's held step is applied by
    Option B at this moment (call_summary.accept). One click: the page sends {"held_step_id"}, the held step it
    showed (null when it showed none), and a call that now holds another step answers 409 STEP_CHANGED with
    nothing accepted (the summary came, or was redone, after the page loaded). A call already checked changes
    nothing and answers as it is (two tabs, a double click). The bell for a step left pending is sent after the
    commit, as the summary worker sends it."""
    iid = paging.path_id(id, NO_INTERACTION)
    body = paging.json_object(body)
    with db.connect() as conn:
        row = _own_call_for_update(conn, iid, user)
        seen = body.get("held_step_id")
        if "held_step_id" not in body or (seen is not None and paging.as_id(seen) is None):
            raise errors.bad_request(fields={"held_step_id": SAY_THE_STEP})
        seen = paging.as_id(seen) if seen is not None else None
        try:
            out = call_summary.accept(conn, iid, user, bizdate.today_central(), seen)
        except call_summary.NothingToCheck:
            raise errors.conflict(NOTHING_TO_CHECK) from None
        except call_summary.StepChanged:
            raise errors.conflict(STEP_CHANGED) from None
        except call_summary.RedoWaiting:
            raise errors.conflict(REDO_WAITING) from None
        irow = svc.fetch_interaction_row(conn, iid)
        crow = svc.recompute_contact(conn, row["contact_id"])
    if out["bell"] is not None:
        notify.send("next_step_pending", **out["bell"])
    return {"ok": True, "changed": out["changed"], "step": out["step"],
            "interaction": serialize.interaction(irow, user), "contact": serialize.contact(crow)}


@router.post("/api/bd/interactions/{id}/redo-summary")
def redo_summary(id: str, user: dict = Depends(auth.current_user)):
    """Redo summary (#1098): Claude writes the Call summary and the next step again from the transcript as it is
    now. The route never calls Claude: it clears Claude's summary and the held step and puts the call back in the
    summary worker's queue (call_summary.redo), so the worker asks at its next tick with the first summary's runner,
    model, prompt, timeout, retry and backoff. A call still queued changes nothing ("changed": false). The call
    waits for its check again, and its new step is held until Accept."""
    iid = paging.path_id(id, NO_INTERACTION)
    with db.connect() as conn:
        _own_call_for_update(conn, iid, user)
        try:
            changed = call_summary.redo(conn, iid, user)
        except call_summary.NothingToCheck:
            raise errors.conflict(NOTHING_TO_CHECK) from None
        except call_summary.NothingToRedo:
            raise errors.conflict(EDIT_FIRST) from None
        irow = svc.fetch_interaction_row(conn, iid)
    return {"ok": True, "changed": changed, "interaction": serialize.interaction(irow, user)}
