"""The Contacts page's Done tab (#1020, spec #1009 D1 to D5; GLOSSARY.md "Done tab"): GET
/api/bd/contacts/accounts?category=done (bd/routers/accounts.py) answers `accounts` below.

ONE LINE PER COMPANY whose LATEST ROW on any This Week list is done. The latest row is the row (as This Week
groups them, bd/routers/week.py _row_tasks: one owner's week at one company, the "Due now" group for maintenance
tasks, else one batch) of the company's latest task: the latest week, then the task made last (a Give me another
row after the Friday batch, a carried copy on the next week's list). Its status is company_facts.row_status of its
tasks. So a later row in any state (open, done, taken off with Custom cadence, carried; a Friday batch, a carried copy or Give
me another) takes the company off the tab, and a company Done in two weeks is listed once, from the later week.
Newest `done_at` first (sort=name: by name), ties by company id.

  * owner / account_owner / people: as the company's BD or Maintenance tab row (contacts_service.account_owners,
    account_owner_refs), from the row's tab: `tab` is "maintenance" for a "Due now" row, else "bd" (row_tab).
    A company moved after its Done (nobody left on the row's tab, people on the other) reads from the other tab,
    so the line shows its people, its owner and when it comes back as the tab it sits on now.
  * done_at / done_by / done_by_name: the latest Done on the row; done_by null when nobody was recorded (a row a
    logged call closed before #1011).
  * task_id, week_start, week_owner: the row Undo reopens (POST /api/bd/tasks/{id}/reopen, unchanged), its week,
    and whose list it is on.
  * undo: only while the row's week is this week (Central), for whom reopen lets act on it (the list's owner, or
    a BD admin). Reopen keeps every This Week rule, the weekend carry included: a reopened or carried row is a
    later row, so the company leaves the tab.
  * The come-back fields (comes_back, from contacts_summary, the cadence view):
      maintenance  back_week: the Monday of its maintenance people's earliest maintenance_due_date (a person with
                   none is due now), never before the week after the row's week, never before its Start week.
      BD           due_again_from: the earliest next_due_date of its BD people (a person never reached has none),
                   or, while the account is held off after its round's email (#995, bd/hold_off.py), the later of
                   that and the day the hold-off ends, so the line never says "Due" while the Friday batch and
                   Give me another still leave it out.
      waiting      "Due, waiting for a spot on the 10": the back week has come (it is this week or earlier), or
                   the due date has passed (before today), or nobody there has a due date (and it is not held
                   off).
      return_week  the return week on the line's list (#1108, Custom cadence): when one is set it is when the
                   company comes back, the line reads "Back on This Week the week of <date>" and is not
                   waiting. Every list's return weeks ride `return_weeks`, as on the other tabs.
    Nothing here can be edited (D4); a return week is changed or cleared on the contact page or the BD tab.

Not listed: a company archived (companies.archived_at, #1017), merged into another (companies.merged_into, kept as
a guard although a merge moves the people and so their tasks) or deleted (its tasks go with its people). No
migration.
"""
from __future__ import annotations

import datetime as _dt
from typing import Any

from . import bizdate, company_facts, hold_off, no_answer, return_weeks, serialize
from .auth import has_role, is_admin
from .contacts_service import account_owner_refs, account_owners

SORTS = {
    "done_at": "line.done_at desc nulls last, co.id",
    "name": 'lower(btrim(co.name)) collate "C", co.id',
}

_TASKS = ("select t.id, t.status, t.kind, t.done_at, t.done_by, t.batch_id, b.owner_id, b.week_start, c.company_id"
          " from tasks t join task_batches b on b.id = t.batch_id join contacts c on c.id = t.contact_id")

# Each company's latest row, with what its status needs (company_facts.row_status: a "Due now" row is done when
# none of it is open and some of it is done; any other row once any of it is done).
_LINES = (
    "with t as (" + _TASKS + "),"
    " latest as (select distinct on (company_id) * from t order by company_id, week_start desc, id desc),"
    " line as (select l.company_id, l.id as task_id, l.owner_id, l.week_start, l.kind = 'maintenance' as due,"
    "   max(r.done_at) filter (where r.status = 'done') as done_at,"
    "   (array_agg(r.done_by order by r.done_at desc nulls last, r.id desc) filter (where r.status = 'done'))[1]"
    "   as done_by,"
    "   bool_or(r.status = 'open') as any_open, bool_or(r.status = 'done') as any_done"
    "   from latest l join t r on r.company_id = l.company_id and r.owner_id = l.owner_id"
    "   and r.week_start = l.week_start and (case when l.kind = 'maintenance' then r.kind = 'maintenance'"
    "   else r.kind <> 'maintenance' and r.batch_id = l.batch_id end)"
    "   group by l.company_id, l.id, l.owner_id, l.week_start, l.kind)"
    " select line.*, co.id, co.name, co.city, co.industry, co.start_week, wo.name as week_owner_name,"
    " db.name as done_by_name"
    " from line join companies co on co.id = line.company_id"
    " left join users wo on wo.id = line.owner_id left join users db on db.id = line.done_by"
    " where line.any_done and not (line.due and line.any_open) and co.merged_into is null and co.archived_at is null")


def comes_back(tab: str, due_dates: list, row_week: Any, start_week: Any, today: Any, held_until: Any = None) -> dict:
    """When a Done line's company comes back (the rule above). `due_dates`: each of its people's
    maintenance_due_date (tab "maintenance") or next_due_date (tab "bd"), None where there is none. `held_until`:
    the day a BD account's hold-off after its round's email ends, while it still holds (hold_off.load)."""
    today = bizdate.parse_date(today)
    if tab == "maintenance":
        floor = bizdate.add_days(bizdate.parse_date(row_week), 7)
        first = min((bizdate.parse_date(d) if d else floor for d in due_dates), default=floor)
        weeks = [bizdate.week_start(first), floor]
        if start_week:
            weeks.append(bizdate.week_start(start_week))
        week = max(weeks)
        return {"back_week": week, "due_again_from": None, "waiting": week <= bizdate.week_start(today)}
    dates = [bizdate.parse_date(d) for d in due_dates if d]
    due = min(dates) if dates else None
    if held_until is not None:
        held = bizdate.parse_date(held_until)
        due = held if due is None else max(due, held)
    return {"back_week": None, "due_again_from": due, "waiting": due is None or due < today}


def may_undo(me: dict, row: Any, today: _dt.date) -> bool:
    """Undo shows while the row's week is this week, for whom reopen lets act on it (bd/routers/week.py
    _salesperson_task: a salesperson on their own list, or a BD admin)."""
    if bizdate.parse_date(row["week_start"]) != bizdate.week_start(today):
        return False
    return has_role(me, "salesperson") and (is_admin(me) or row["owner_id"] == me.get("id"))


def accounts(conn, me: dict, sort: str, limit: int, offset: int) -> tuple:
    """(total, [Done tab line]) for the asker `me`."""
    # One pass: the page and, on each of its lines, how many lines there are in all. A page past the end has no
    # line to carry it, so only then is it counted on its own.
    rows = conn.execute(
        "with d as (" + _LINES + "), counted as (select d.*, count(*) over () as total from d)"
        " select line.*, live.last_live_at, conn.last_connection_at from counted line"
        " join companies co on co.id = line.id"
        " left join lateral (" + company_facts.LIVE_AT_COMPANY + ") live on true"
        " left join lateral (" + company_facts.CONNECTION_AT_COMPANY + ") conn on true"
        " order by " + SORTS[sort] + " limit %(limit)s offset %(offset)s",
        {"limit": limit, "offset": offset}).fetchall()
    if rows:
        total = rows[0]["total"]
    else:
        total = conn.execute("select count(*) as n from (" + _LINES + ") d").fetchone()["n"] if offset else 0
    ids = [r["id"] for r in rows]
    people = {tab: account_owners(conn, ids, tab) for tab in ("bd", "maintenance")}
    owner_of = account_owner_refs(conn, ids)
    # The company's No-answer email (#991): it stays due after Done, so the line says "Email to write".
    emails = no_answer.load(conn, ids, me.get("id"))
    back_on = return_weeks.for_companies(conn, ids)        # the return weeks there (#1108)
    held_off = hold_off.load(conn, ids)                     # emailed BD accounts still held off (#995)
    today = bizdate.today_central()
    items = []
    for r in rows:
        tab = "maintenance" if r["due"] else "bd"
        other = "bd" if tab == "maintenance" else "maintenance"
        if not people[tab][r["id"]][2] and people[other][r["id"]][2]:
            tab = other                    # moved after its Done: its people are on the other tab now
        owner, others, ps = people[tab][r["id"]]
        field = "maintenance_due_date" if tab == "maintenance" else "next_due_date"
        back = comes_back(tab, [p[field] for p in ps], r["week_start"], r["start_week"], today,
                          held_off.get(r["id"]) if tab == "bd" else None)
        items.append(serialize.done_account(r, tab, owner, others, ps, owner_of[r["id"]], back,
                                            may_undo(me, r, today), emails.get(r["id"], {}).get("email"),
                                            back_on.get(r["id"])))
    return int(total), items
