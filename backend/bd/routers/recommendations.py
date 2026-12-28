"""A suggested next step, decided by a person (#848): Use it (confirm) and Dismiss.

    POST /api/bd/recommendations/{id}/confirm   {} as it is, or {action?, due_date?, promised?}
    POST /api/bd/recommendations/{id}/dismiss   {}

The call summary (bd/call_summary.py) leaves its step as a pending suggestion under a person's step
that is still ahead (Option B), and the after-a-call sheet's usual rule leaves one too. These are the
two ways a person decides it (BD's api.js confirmRecommendation / dismissRecommendation):

  * confirm: the suggestion (with the person's edits) becomes the contact's next_step and
    next_step_date; `promised` also sets promised_date to that day. Without it, a promise that went
    with the step being replaced (the same day) or is already past is cleared, and any other stays.
    Taken as it is, the day is the one the page showed: the suggestion's own day, or today (Central) once that
    day has passed (interactions_service.suggested_day). Status `confirmed` when taken as it is, `changed`
    when the action or the day was edited. Every
    other suggestion still waiting on the contact is set aside (dismissed, by nobody): the person
    just chose the step, so none is left to show under it or to overwrite it later.
  * dismiss: set aside; the contact's step stays as it was.

Either is decided once: a suggestion that is no longer pending is 409. Salesperson (and admin).
"""
from __future__ import annotations

from typing import Any

from fastapi import Body, Depends, Path

from .. import bizdate, db, errors, interactions_service, return_weeks, serialize, web
from ..auth import require_role
from ..paging import json_object, path_id

router = web.make_router()

DECIDER = require_role("salesperson")
NOT_FOUND = "That suggestion does not exist."
DECIDED = "That suggestion was already decided."
ACTION_MAX = 500          # the contact's next_step (contacts_service.TEXT_MAX)


def _edits(body: dict) -> dict:
    """The person's edits, checked: {action?, due_date?, promised}. 400 with the fields that need fixing."""
    fields, out = {}, {"promised": False}
    if body.get("action") is not None:
        a = body["action"]
        if not isinstance(a, str) or not a.strip():
            fields["action"] = "Say what's next."
        elif len(a.strip()) > ACTION_MAX:
            fields["action"] = "Use at most %d characters." % ACTION_MAX
        else:
            out["action"] = a.strip()
    if body.get("due_date") is not None:
        try:
            if not isinstance(body["due_date"], str):
                raise ValueError
            out["due_date"] = bizdate.parse_date(body["due_date"])
        except ValueError:
            fields["due_date"] = "Use a date (YYYY-MM-DD)."
    if body.get("promised") is not None:
        if not isinstance(body["promised"], bool):
            fields["promised"] = "Use true or false."
        else:
            out["promised"] = body["promised"]
    if fields:
        raise errors.bad_request("Some fields need fixing.", fields)
    return out


def _pending(conn, rid: int) -> dict:
    row = conn.execute("select * from ai_recommendations where id = %s for update", (rid,)).fetchone()
    if row is None:
        raise errors.not_found(NOT_FOUND)
    if row["status"] != "pending":
        raise errors.conflict(DECIDED)
    return row


def _fetch(conn, rid: int) -> dict:
    return serialize.recommendation(conn.execute(serialize.RECOMMENDATION_SELECT + " where r.id = %s",
                                                 (rid,)).fetchone())


@router.post("/api/bd/recommendations/{id}/confirm")
def confirm(rec_id: str = Path(alias="id"), body: Any = Body(None), me: dict = Depends(DECIDER)):
    rid = path_id(rec_id, NOT_FOUND)
    edits = _edits(json_object(body))
    today = bizdate.today_central()
    with db.connect() as conn:
        rec = _pending(conn, rid)
        action = edits.get("action", rec["action"])
        # The day the page showed: a suggestion left waiting past its own day is offered on today.
        shown = interactions_service.suggested_day(rec["due_date"], today)
        day = edits.get("due_date", shown)
        status = "confirmed" if (action, day) == (rec["action"], shown) else "changed"
        contact = conn.execute("select id, next_step_date, promised_date from contacts where id = %s for update",
                               (rec["contact_id"],)).fetchone()
        promised = contact["promised_date"]
        if edits["promised"] and day is not None:
            promised = day
        elif promised is not None and (promised == contact["next_step_date"] or promised < today):
            promised = None
        conn.execute("update ai_recommendations set status = %s, action = %s, due_date = %s, decided_at = bd_now(),"
                     " decided_by = %s where id = %s", (status, action, day, me["id"], rid))
        conn.execute("update ai_recommendations set status = 'dismissed', decided_at = bd_now()"
                     " where contact_id = %s and status = 'pending' and id <> %s", (contact["id"], rid))
        conn.execute("update contacts set next_step = %s, next_step_date = %s, promised_date = %s where id = %s",
                     (action, day, promised, contact["id"]))
        # A person confirmed the step (#1107): a company held for its return week is scored again from the step's
        # week (a promise this confirm sets is the step's day; one it only keeps is older than the date).
        return_weeks.note_step(conn, contact["id"], day)
        out = _fetch(conn, rid)
    return {"ok": True, "recommendation": out,
            "contact": {"id": contact["id"], "next_step": action, "next_step_date": serialize.iso_date(day),
                        "promised_date": serialize.iso_date(promised)}}


@router.post("/api/bd/recommendations/{id}/dismiss")
def dismiss(rec_id: str = Path(alias="id"), body: Any = Body(None), me: dict = Depends(DECIDER)):
    rid = path_id(rec_id, NOT_FOUND)
    json_object(body)
    with db.connect() as conn:
        _pending(conn, rid)
        conn.execute("update ai_recommendations set status = 'dismissed', decided_at = bd_now(), decided_by = %s"
                     " where id = %s", (me["id"], rid))
        out = _fetch(conn, rid)
    return {"ok": True, "recommendation": out}
