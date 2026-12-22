"""A company's return week where RJ looks for it (#1108, spec #1106; GLOSSARY.md "Return week", "Contacts page").

    PUT /api/bd/contacts/accounts/{id}/return-week
        {"return_week": "1_week" | "2_weeks" | "1_month" | "3_months" | "YYYY-MM-DD" | null,
         "owner"?: a salesperson's id, "contact_id"?: someone at the company}

Custom cadence (#1107, bd/return_weeks.py) gives a company a RETURN WEEK on one salesperson's list. This route
sets, changes and clears it from the contact page (its Custom cadence button with no open row, its "Back on
This Week the week of <date>" line's Change and Clear) and from the Contacts list's row menu. The task route
(POST /api/bd/tasks/{id}/snooze, bd/routers/week.py) stays the This Week button, on an open row.

WHOSE LIST: `owner` (default the caller, when the caller is a salesperson; a BD admin names it, else 400
fields.owner). Only that salesperson or a BD admin (return_weeks.may_change): another salesperson is 403, the
manager and the assistant 403 at the door. An owner who is not a salesperson is 404, as a list for them is.

THE BODY: `return_week` is a Custom cadence choice, worked out on the server exactly as the task route does
(return_weeks.parse) with THIS WEEK as the row's week, or null to clear. A missing one is 400, never a clear.
`contact_id` names whose history gets the line (the contact page's person); it must be someone at the company
on the owner's list (400 fields.contact_id), so a line never lands on another salesperson's person. Without it the line goes on the person the return week was chosen on, else on the
owner's first person there (a Primary contact first, then the lowest id).

THE CHECKS, in order: the role at the door; the body (400); the owner (400, 404) and the caller's right to it
(403); the company, locked first as a company move and the archive lock it (404, 409 merged away); archived:
409 "Restore <Company> first." for a set, a change and a clear alike; the contact (400); then, for a set or a
change, somebody of the owner's at the company (409 "Nobody at <Company> is on <Owner>'s list.": the Friday
batch would only drop it). Then the owner's lists are locked (weekly.lock_lists), as the builds and the task
buttons take them, before any task or return week changes.

SET OR CHANGE:
  * every OPEN row of the company on the owner's live lists from this week up to (not including) the return
    week (rows as This Week groups them, per week: the "Due now" group for maintenance tasks, else one batch;
    company_facts.row_status open) comes off exactly as the task route takes one off: its open tasks snoozed
    until the return week's Monday, marked custom_cadence. Its Undo (reopen) then works as on This Week. From
    the Friday batch to Monday that includes the open copy of a row carried to next week's list: this week's
    row is then `carried` (the task route answers its moved-row 409) and the copy is the row Monday's This Week
    would show, so it comes off too and the company stays off until its return week. A return week that IS
    next week keeps its copy there (the company is on that list). A done row, a row already taken off, or no
    row: only the date.
  * the return week is set (return_weeks.set_week: return_week_set, or return_week_changed with the week it
    had). A choice that took a row off remembers the return week it replaced, for that row's Undo; a Change
    that took nothing off keeps the one it had (keep_prev), so Undo on an earlier taken-off row still clears.
  * a row Custom cadence took off at the company on that list, this week or later, now names the new week
    (its snoozed_until), so "Back the week of <date>" stays true.
  * the same week again with nothing to take off changes nothing and logs nothing.
  * a return week whose Friday batch is already built (Friday evening to Monday) puts the company's row on that
    list at once (weekly.place_return, as the task route) and the return week is used up: the answer's
    `return_week` is null and `placed` says whether a row was added.
CLEAR: the return week is deleted with a history line (return_week_cleared); nothing reopens. The return week
an earlier choice replaced (kept for that row's Undo) goes with it: Undo on a taken-off row after a Clear
reopens the row and restores no return week. A row Custom
cadence took off stays off and names no week (snoozed_until null: "Taken off this week"). Nothing set: nothing
changes and nothing is logged. The company is scored normally again from the next Friday batch.

THE ANSWER: {"ok", "company": CompanyRef, "owner": UserRef, "return_week": ReturnWeek | null, "taken_off":
[task ids], "placed": bool}. Nothing is emailed or sent.
"""
from __future__ import annotations

from typing import Any

from fastapi import Body, Depends, Path

from .. import auth, bizdate, company_facts, db, errors, paging, return_weeks, serialize, web, weekly
from ..contacts_service import ALREADY_MERGED, COMPANY_NOT_FOUND, FIX, lock_companies, restore_first

router = web.make_router()

ROLES = ("salesperson",)               # and the admins; a salesperson only on their own list
NOT_YOUR_LIST = "Only the list's salesperson or a BD admin can change its return week."
SAY_WHOSE = "Say whose list: a salesperson's id."
NOT_ON_LIST = "Pick someone at this company on that list."
NOBODY_THERE = "Nobody at %s is on %s's list."


def _body(body, today) -> tuple:
    """(the Monday asked for or None to clear, owner param, contact param). 400 with the field's words."""
    data = paging.json_object(body)
    if "return_week" not in data:
        raise errors.bad_request(FIX, {"return_week": return_weeks.PICK})
    raw = data.get("return_week")
    week = None if raw is None else return_weeks.parse(raw, bizdate.week_start(today), today)
    return week, data.get("owner"), data.get("contact_id")


def _owner(conn, asked, me) -> dict:
    """The salesperson whose list it is: `asked`, else the caller when a salesperson (a BD admin names one)."""
    if asked is None:
        if me.get("role") != "salesperson":
            raise errors.bad_request(FIX, {"owner": SAY_WHOSE})
        return {"id": me["id"], "name": me["name"], "role": me["role"]}
    owner = weekly.list_owner(conn, asked, me)
    if not return_weeks.may_change(me, owner):
        raise errors.forbidden(NOT_YOUR_LIST)
    return owner


def _people(conn, company_id, owner_id) -> list:
    """The owner's people at the company, a Primary contact first, then by id."""
    return [r["id"] for r in conn.execute(
        "select id from contacts where company_id = %s and owner_id = %s order by primary_at is null, id",
        (company_id, owner_id)).fetchall()]


def _contact(asked, people) -> Any:
    """The contact named for the history line, or None when none was named. 400 unless one of `people`, the
    owner's people at the company."""
    if asked is None:
        return None
    cid = paging.as_id(asked)
    if cid is None or cid not in people:
        raise errors.bad_request(FIX, {"contact_id": NOT_ON_LIST})
    return cid


def _take_off_open_rows(conn, company_id, owner_id, this_week, week) -> list:
    """Every open row of the company on the owner's live lists from this week up to the return week `week`
    (this week, and next week's once its Friday batch is built: a carried row's copy) comes off as the task
    route takes one off (bd/routers/week.py task_snooze). Returns the task ids taken off."""
    tasks = conn.execute(
        "select t.id, t.status, t.kind, t.batch_id, b.week_start from tasks t join task_batches b on b.id = t.batch_id"
        " join contacts c on c.id = t.contact_id where b.owner_id = %s and b.week_start >= %s and b.week_start < %s"
        " and b.replaced_at is null and c.company_id = %s order by t.id for update of t",
        (owner_id, this_week, week, company_id)).fetchall()
    rows: dict = {}
    for t in tasks:
        rows.setdefault((t["week_start"], "due" if t["kind"] == "maintenance" else t["batch_id"]), []).append(t)
    off = []
    for key, row in rows.items():
        if company_facts.row_status((t["status"] for t in row), due=key[1] == "due") == "open":
            off += [t["id"] for t in row if t["status"] == "open"]
    if off:
        conn.execute(
            "update tasks set status = 'snoozed', snoozed_until = %s, snooze_reason = null, custom_cadence = true,"
            " closed_by_archive = false where id = any(%s) and status = 'open'", (week, off))
    return sorted(off)


def _name_week(conn, company_id, owner_id, this_week, week) -> None:
    """The rows Custom cadence took off at the company on the owner's lists, this week or later, name `week`
    (None: no week, after a Clear)."""
    conn.execute(
        "update tasks t set snoozed_until = %s from task_batches b, contacts c where b.id = t.batch_id"
        " and c.id = t.contact_id and b.owner_id = %s and b.week_start >= %s and c.company_id = %s"
        " and t.status = 'snoozed' and t.custom_cadence and not t.closed_by_archive",
        (week, owner_id, this_week, company_id))


@router.put("/api/bd/contacts/accounts/{id}/return-week")
def put_return_week(company_id: str = Path(alias="id"), body: Any = Body(None),
                    me: dict = Depends(auth.require_role(*ROLES))):
    cid = paging.path_id(company_id, COMPANY_NOT_FOUND)
    today = bizdate.today_central()                  # read once: the parse, the lists and the answer share it
    this_week = bizdate.week_start(today)
    week, asked_owner, asked_contact = _body(body, today)
    with db.connect() as conn:
        owner = _owner(conn, asked_owner, me)
        oid = owner["id"]
        company = lock_companies(conn, [cid])[cid]
        if company["merged_into"] is not None:
            raise errors.conflict(ALREADY_MERGED)
        if company["archived_at"] is not None:
            raise restore_first(company["name"])
        people = _people(conn, cid, oid)
        contact = _contact(asked_contact, people)
        if week is not None and not people:
            raise errors.conflict(NOBODY_THERE % (company["name"], owner["name"]))
        weekly.lock_lists(conn, people, today, owner_ids=[oid])
        had = return_weeks.current(conn, cid, oid)
        on = contact or (had["contact_id"] if had is not None and had["contact_id"] in people else None) \
            or (people[0] if people else None)
        off: list = []
        placed = False
        if week is None:
            if return_weeks.clear(conn, cid, oid, me, on) is not None:
                _name_week(conn, cid, oid, this_week, None)
        else:
            off = _take_off_open_rows(conn, cid, oid, this_week, week)
            if off or had is None or had["week_start"] != week:
                return_weeks.set_week(conn, cid, oid, week, on, me, keep_prev=not off)
                _name_week(conn, cid, oid, this_week, week)
                got = weekly.place_return(conn, oid, cid, week, today)
                if got is not None:
                    return_weeks.delete(conn, cid, oid)
                    placed = bool(got)
        now = return_weeks.view(conn, cid, oid)
        return {"ok": True, "company": serialize.company_ref(company["id"], company["name"]),
                "owner": serialize.user_ref(oid, owner["name"]), "return_week": serialize.return_week(now),
                "taken_off": off, "placed": placed}
