"""This Week: GET /api/bd/week, POST /api/bd/week/ten-more, POST /api/bd/tasks/{id}/done|snooze|
reopen|not-right-person. (The admin's "Run Friday batch now", POST /api/bd/admin/weekly/run, is in
admin.py; whose week a request means, week_owner / list_owner / monday_or_none, is bd/weekly.py's.)

BD's /api/week and /api/tasks routes, moved under /api/bd/ (#807) with the same checks, answers and
words. docs/bd/api-contract.md "This Week" is the spec. BD's retired mock was the reference where the
contract is silent ("api.js X" names a function of frontend/js/api.js in the BD repository), and the
checks run in its order:

    GET /api/bd/week       owner (404) -> role (403) -> week_start (400)
    ten-more               salesperson or admin (403) -> owner (404; also when the owner it falls
                           back to is not a salesperson) -> a non-admin on someone else's list
                           (403) -> nobody left (409)
    done/snooze            task (404) -> salesperson or admin (403) -> own list (403)
                           -> body (400) -> state (409)
    reopen                 task (404) -> salesperson or admin (403) -> own list (403)
                           -> body (400) -> state (409)
    not-right-person       salesperson, assistant or admin (403) -> task (404) -> body (400);
                           any list (the contract names no task owner here; review finding C5)

ONE ROW PER COMPANY (#828). The week's tasks are shown as company rows (WeekView `rows`): the tasks of
one owner's week at one company (the contact's company now) in one place, which is the maintenance
group for `maintenance` tasks (any batch) and the batch for the others. A row built after #828 holds
one task (a due maintenance company: one per due person); a week built before it can hold two people
at one company, and is shown as one row all the same. The task buttons act on the WHOLE row of the
task named in the path: done, Custom cadence (snooze) and Reopen change every task of the row, and the row's
status is company_facts.row_status of its tasks. "Not the right person" marks one person (body
`contact_id`, default the task's) and never closes the row: its answer says `nobody_left` when nobody
else on it can be called.

ONLY DONE CLOSES A ROW (#1011, spec #1009 A1; GLOSSARY.md "Done"). Logging a call, voicemail, meeting,
hosted event, email or text never takes a row off (bd/interactions_service.py): only Done or "Not this
week" do, on any open row of the asker's week, maintenance included. Done records who pressed it
(tasks.done_by, migration 022) with done_at on every task of the row, and Undo (reopen) clears both;
the Done answer, the WeekRow and the contact page's open_task carry `done_by_name` (null for a row a
logged call closed before #1011: nobody can say who finished it).

CARRY-OVER (#1012, spec #1009; GLOSSARY.md "Carried-over row"). The Friday batch carries every open
row to the top of next week's list (bd/weekly.py build_batch): the old row's tasks become `carried`
and next week holds copies (tasks.carried_from_task_id, migration 024; Task and WeekRow
`carried_from_week`). The task buttons on a carried row, all under the owner's list lock
(weekly.lock_lists, taken before the row's tasks are read and locked):
    done      between the build and Monday: deletes the row's copies on next week's list and marks it
              done (done_by) as any Done; 409 "This row moved to next week." when a copy was already
              done or taken off. From the row's next Monday on: 409 "This row moved to this week."
              and nothing changes.
    reopen    409, "This row moved to next week." before Monday, "This row moved to this week." after.
              Undo on a done or snoozed row of a week whose next Friday batch is built, before that
              Monday, carries the row at once (weekly.carry_forward: a copy at the top of next week's
              batch, unless its company is already on that list) and answers status "carried". A
              row with nobody who qualifies cannot carry and may not open on the old week: 409
              CANNOT_CARRY, nothing changes.
    snooze    409 with the same words as reopen.
    ten-more  Give me another (#1016): one company a press, into the week's one Give me another
              batch. Pressed between the build and Monday, its row carries to next week's batch at
              once, and it leaves out every company on next week's list in any state.
Each of done, reopen and snooze reads the task again once the lock is held (_lock_list): a forced
re-run may have moved a copy to its new batch meanwhile.

ARCHIVED ACCOUNTS (#1017, GLOSSARY.md "Archived account"). Archiving a company takes off every open row of
its people on this week's list and later ones (snoozed, closed_by_archive: bd/routers/account_archive.py);
the WeekRow says `taken_off: "archived"` so the page reads "Archived", not "Back the week of", and the row
stays in the total, not done. Done, Custom cadence and Undo on a row whose company is archived answer 409
"Restore <Company> first." and change nothing (checked once the row is locked, before its state): without
it an archived company's row could be marked Done and counted. Restore reopens what the archive took off.

THE 10 HOLDS MAINTENANCE (#859). The week's build puts up to 3 due maintenance rows inside the 10
(bd/weekly.py pick_weekly), so a maintenance row on the live Friday batch is section "ten" like any
row of the 10; a maintenance row on any other list is section "due", outside the 10. Since
2026-12-02 nothing puts one there (a company made a maintenance account mid-week waits for the next
Friday batch); the section stays for the small pin-only lists such a move made before then.

EACH ROW'S ACCOUNT. Each row says `account_owner` (the account's owner, contacts_service.account_owner_refs,
who is not always the week's owner: the page offers "Delete <account>..." by it) and `category`, its
tab (row_tab): the "Due now" group is maintenance; every other row is "bd", even when its first person
moved to maintenance mid-week (#870: a mid-week move changes nothing on the week). Accounts have no
star since 2026-12-15 (#1010): a row an older build put first with the old star reason (a BD kind, even
at a maintenance account) is an ordinary BD row, and the page draws it by its category alone.

`done_count` / `total` are EVERY ROW of the LIVE Friday batch, maintenance included (the "did I do
my 10?" headline: the latest Friday batch of the week; one a forced re-run replaced is still listed
but no longer counted); a Give me another batch never moves them, and only Done and Undo move
`done_count`. `due_count` is the number of OPEN maintenance rows, in the 10 or not, one per company
("Due now: N"). Done on a maintenance row logs nothing, so a person still due stays due (the view's
maintenance_due) and comes up again in a later Weekly 10. Every date is Central (bd_today(), bd_now()).

GET /api/bd/week never builds anything: a week with no batch is the empty state ("No list yet").
Batches are made only by the Friday worker (bd/weekly_worker.py), the admin's run and "Give Me 10
More" (bd/weekly.py does all three; it never calls the model). The week is a function of the server's
data alone: the page shows what this route answers and keeps no list of its own.
"""
from __future__ import annotations

import datetime as _dt
from typing import Any

from fastapi import Body, Depends, Path, Query

from .. import appsettings, bizdate, company_facts, db, errors, no_answer, paging, priority, return_weeks, serialize, web, weekly
from .. import pace as pacemod
from ..auth import current_user, has_role, is_admin, require_role
from ..contacts_service import RESTORE_FIRST, account_owner_refs, archived_company_of
from ..events import log_event

router = web.make_router()

MAX_NOTE = 2000
# Last week's carried row (#1012, spec #1009 decided 9): from Monday its copy is this week's row; before
# Monday (after the Friday batch) it is next week's.
MOVED_THIS_WEEK = "This row moved to this week."
MOVED_NEXT_WEEK = "This row moved to next week."
# Undo after the Friday batch on a row that cannot carry (#1012, decided 5 and 9): it may not open on the
# old week, and it does not qualify for next week's list.
CANNOT_CARRY = "This row can't move to next week. Nobody there is on your list now."


# ── helpers ──────────────────────────────────────────────────────────────────────────────────
def _parse_week_start(value) -> _dt.date:
    if value is None or value == "":
        return bizdate.week_start()
    d = weekly.monday_or_none(value)
    if d is None:
        raise errors.bad_request("week_start must be a Monday.", {"week_start": "Pick a Monday."})
    return d


def friday_counts(conn, owner_id, week_start) -> dict:
    """{"done_count", "total"} of the owner's live Friday batch that week, in COMPANY ROWS (#828), every
    row of it, its maintenance rows included (#859: they are inside the 10) (BDCore.weeklyProgress over
    the rows; api.js fridayTasks: the latest one, which is the one a forced re-run has not replaced)."""
    rows = conn.execute(
        "select t.kind, t.batch_id, t.status, c.company_id from tasks t join task_batches b on b.id = t.batch_id"
        " join contacts c on c.id = t.contact_id"
        " where b.owner_id = %s and b.week_start = %s and b.kind = 'friday' and b.replaced_at is null"
        " order by t.id",
        (owner_id, week_start)).fetchall()
    groups: dict = {}
    for r in rows:
        groups.setdefault(_row_key(r["kind"], r["batch_id"], r["company_id"]), []).append(r)
    p = pacemod.weekly_progress([{"status": company_facts.row_status((t["status"] for t in g),
                                                                    due=g[0]["kind"] == "maintenance")}
                                 for g in groups.values()])
    return {"done_count": p["done"], "total": p["total"]}


# ── company rows (#828) ──────────────────────────────────────────────────────────────────────
# THE ROW: which row a task is on (company_facts.row_key, shared with the bell's morning list,
# bd/calls_due.py). week_rows and friday_counts group by it, _row_tasks finds the same tasks in SQL.
_row_key = company_facts.row_key


def _section(row, live, batch_kinds) -> str:
    """ten (the live Friday 10, its maintenance rows included, #859) | due (a maintenance row on any
    other list: "Due now", outside the 10) | more (Give me another) | replaced (an old Friday).
    A maintenance row groups its company's tasks of every batch of the week, so it is in the 10 when
    ANY of them is on the live batch: after a forced re-run its first task is on the replaced batch
    (#859 review), and friday_counts still counts the row."""
    if any(t["batch_id"] == live for t in row):
        return "ten"
    task = row[0]
    if task["kind"] == "maintenance":
        return "due"
    return "more" if batch_kinds.get(task["batch_id"]) == "ten_more" else "replaced"


def load_row_people(conn, owner_id, company_ids, contact_ids) -> list:
    """contacts_summary rows of everyone a row may show: the owner's people at these companies (not at an
    Archived account: the view's archived_at is the company's, #1017), and the people the rows' tasks are
    for (whoever owns them now), by name."""
    return conn.execute(
        serialize.CONTACT_SELECT + " where (cs.company_id = any(%s) and cs.owner_id = %s and cs.archived_at is null)"
        " or cs.id = any(%s) order by lower(cs.name) collate \"C\", cs.id",
        (sorted(company_ids), owner_id, sorted(contact_ids))).fetchall()


def row_tab(due: bool) -> str:
    """The tab a row is on: "maintenance" for a "Due now" row (`due`), else "bd", whatever its first
    reason (#1010: an old star-reason row is a BD row) and even when its first person moved to
    maintenance mid-week (#870)."""
    return "maintenance" if due else "bd"


def row_people(people, owner_id, company_id, tab, task_contact_ids) -> list:
    """The people a row shows (`people` from load_row_people): the row's task people first, in task
    order (the first is the person to call first), then the owner's other people at the company on
    the row's tab (`tab`, row_tab), by name. (week_rows then puts them in the order the row leads with
    them, weekly.lead_first.)"""
    by_id = {p["id"]: p for p in people}
    first = [by_id[c] for c in dict.fromkeys(task_contact_ids) if c in by_id]
    seen = {p["id"] for p in first}
    return first + [p for p in people if p["company_id"] == company_id and p["owner_id"] == owner_id
                    and p["category"] == tab and p["archived_at"] is None and p["id"] not in seen]


def person_score(person, company) -> Any:
    """A row person's priority score now (#1015): priority.score on their contacts_summary row with the
    company's facts laid over it (company_facts.score_facts, as the Friday build scores them; a due
    maintenance person keeps their own), as of the row's own day (the view's as_of)."""
    facts = company_facts.score_facts(company, weekly.task_kind(person))
    return priority.score(person, facts, person["as_of"])["score"]


def week_rows(conn, owner_id, tasks, batches, me_id=None) -> list:
    """The WeekRows of a week (`tasks`: its Task objects in list order, `batches`: its TaskBatches),
    in the order of each row's first task. Each row carries its company's Unanswered tries and No-answer
    email (#990, bd/no_answer.py), `for_me` for `me_id` (who is looking)."""
    fridays = [b["id"] for b in batches if b["kind"] == "friday"]
    live = fridays[-1] if fridays else None
    kinds = {b["id"]: b["kind"] for b in batches}
    groups: dict = {}
    for t in tasks:
        groups.setdefault(_row_key(t["kind"], t["batch_id"], t["contact"]["company"]["id"]), []).append(t)
    if not groups:
        return []
    company_ids = {key[1] for key in groups}
    facts = company_facts.load(conn, company_ids, with_connection=True)
    people = load_row_people(conn, owner_id, company_ids, {t["contact"]["id"] for t in tasks})
    flagged = company_facts.flagged(conn, [t["id"] for t in tasks])
    owner_of = account_owner_refs(conn, company_ids)
    emails = no_answer.load(conn, company_ids, me_id)
    out = []
    for (place, company_id), row in groups.items():
        task_of: dict = {}
        for t in row:
            task_of.setdefault(t["contact"]["id"], t["id"])
        tab = row_tab(place == "due")
        persons = [serialize.week_row_person(p, task_of.get(p["id"]), any((p["id"], t["id"]) in flagged for t in row),
                                             person_score(p, facts.get(company_id)))
                   for p in row_people(people, owner_id, company_id, tab, [t["contact"]["id"] for t in row])]
        # The row's people in the order it leads with them, now, whoever the first task is for (#1015):
        # the Primary contacts by score, then everyone else by score (on a Due now row, the people the row
        # is for, holding its task or due now, before the owner's other maintenance people there); anyone
        # marked not the right person on this row last. The first is whom the row's Call and Next up's
        # Call dial (weekly.lead_first, BDCore.leadFirst).
        persons = weekly.lead_first(persons, due=place == "due")
        out.append(serialize.week_row(_section(row, live, kinds), row,
                                      company_facts.row_status((t["status"] for t in row), due=place == "due"),
                                      row[0]["contact"]["company"], facts.get(company_id), persons,
                                      account_owner=owner_of.get(company_id), category=tab,
                                      no_answer=emails.get(company_id)))
    return out


def owner_pace(conn, owner_id) -> dict:
    """The Pace object of `owner_id` as of bd_today() (#1013, spec #1009 P1 to P3, P8): the companies they
    marked Done on their lists (task_batches.owner_id: Friday and Give me another rows, whoever owns the
    person now, archived or not) from their own start date (users.pace_start, #941: the stored date when it
    is in today's year, else January 1) to today, one per company per week, against ten companies a week.
    Touches never count. The SQL finds the rows (week, company) with a task done in that range and hands
    pace.pace every task of them, which applies the row rule (company_facts.row_status) and takes each
    row's done date as its latest done task's. Their "Done before the CRM" (users.done_before_crm, #1014)
    is added while their stored pace_start is in today's year (pace.done_before_crm)."""
    row = conn.execute("select bd_today() as today, u.pace_start, u.done_before_crm from (select 1) one"
                       " left join users u on u.id = %s", (owner_id,)).fetchone()
    begin = pacemod.effective_start(row["pace_start"], row["today"])
    tasks: list = []
    if begin <= row["today"]:
        first, after = bizdate.range_utc(begin, row["today"])
        tasks = conn.execute(
            "with hit as (select distinct b.week_start, c.company_id from tasks t"
            "   join task_batches b on b.id = t.batch_id join contacts c on c.id = t.contact_id"
            "   where b.owner_id = %(owner)s and t.status = 'done' and t.done_at >= %(first)s and t.done_at < %(after)s)"
            " select t.kind, t.batch_id, t.status, t.done_at, b.week_start, c.company_id from tasks t"
            " join task_batches b on b.id = t.batch_id join contacts c on c.id = t.contact_id"
            " join hit h on h.week_start = b.week_start and h.company_id = c.company_id"
            " where b.owner_id = %(owner)s order by t.id",
            {"owner": owner_id, "first": first, "after": after}).fetchall()
    return pacemod.pace(tasks, row["today"], row["pace_start"], row["done_before_crm"])


def calls_to_check(conn, owner_id, me: dict | None = None) -> list:
    """Calls to check (#1099, spec #1095; GLOSSARY.md "Calls to check"): every Recorded call `owner_id` logged
    that still waits for its check (call_checks.accepted_at is null), from any week and with no time limit,
    oldest first, as Interactions whose `check` says whether `me` may Accept it (auth.may_change_entry: the
    person who logged it, or a BD admin; a BD manager may not). An Archived account's calls are left out while it
    is archived (spec #1095 open question 9, its recommended answer): they still wait, and come back on Restore.
    A call leaves the list once accepted or deleted (its check row goes with it). Never a row: nothing here is
    counted in "N of 10 done", the total, Due now or the pace."""
    rows = conn.execute(
        serialize.INTERACTION_SELECT +
        " where cc.interaction_id is not null and cc.accepted_at is null and i.user_id = %s and co.archived_at is null"
        " order by i.occurred_at, i.id", (owner_id,)).fetchall()
    return [serialize.interaction(r, me) for r in rows]


def week_view(conn, owner: dict, week_start: _dt.date, me: dict | None = None) -> dict:
    """The WeekView (docs/bd/api-contract.md) of `owner` for the week starting `week_start`, as `me` sees it
    (the rows' No-answer email is `for_me` only for its owner)."""
    from psycopg import sql

    week_end = bizdate.add_days(week_start, 6)
    today = bizdate.today_central()
    batches = [serialize.task_batch(r) for r in conn.execute(
        serialize.BATCH_SELECT + " where b.owner_id = %s and b.week_start = %s order by b.id",
        (owner["id"], week_start)).fetchall()]
    tasks = serialize.fetch_tasks(conn, sql.SQL("b.owner_id = %s and b.week_start = %s"),
                                  (owner["id"], week_start), "batch", serialize.MAX_LIMIT)
    # One row per company (#828). The headline counts every row of the live Friday batch, its
    # maintenance rows included (#859): the latest batch (a forced re-run's replaced one is still
    # listed, not counted). "Due now": the open maintenance rows, one per company, any batch.
    rows = week_rows(conn, owner["id"], tasks, batches, (me or {}).get("id"))
    progress = pacemod.weekly_progress([r for r in rows if r["section"] == "ten"])
    due_count = sum(1 for r in rows if r["kind"] == "maintenance" and r["status"] == "open")

    settings = appsettings.load(conn)
    # Interactions on the owner's contacts dated in this week and not after today (Central). Every
    # meeting counts, whatever the contact's lead source (the DSBC / website share was retired
    # 2026-12-08).
    last = min(week_end, today)
    start, end = bizdate.range_utc(week_start, last) if last >= week_start else (None, None)
    counts = {"touches": 0, "meetings": 0}
    if start is not None:
        counts = conn.execute(
            "select count(*) filter (where i.counts_as_touch) as touches,"
            " count(*) filter (where i.kind in ('meeting', 'hosted')"
            "   or (i.kind = 'call' and i.outcome = 'meeting_set')) as meetings"
            " from interactions i join contacts c on c.id = i.contact_id join companies co on co.id = c.company_id"
            " where c.owner_id = %s and co.archived_at is null"
            " and i.occurred_at >= %s and i.occurred_at < %s",
            (owner["id"], start, end)).fetchone()

    return {
        "week_start": bizdate.iso_date(week_start),
        "week_end": bizdate.iso_date(week_end),
        "owner": serialize.user_ref(owner["id"], owner["name"]),
        "batch": batches[-1] if batches else None,
        "batches": batches,
        "tasks": tasks,
        "rows": rows,
        "done_count": progress["done"],
        "total": progress["total"],
        "due_count": due_count,
        "pace": owner_pace(conn, owner["id"]),
        "weekly_meetings": {
            "count": int(counts["meetings"]),
            "goal": settings.get("weekly_meeting_goal"),
        },
        "touches_this_week": int(counts["touches"]),
        # Calls to check (#1099): the week's person's waiting Recorded calls, any week. Not a row.
        "calls_to_check": calls_to_check(conn, owner["id"], me),
    }


def _load_task(conn, task_id):
    """The task row with its batch's owner_id, week_start and kind, or 404. Not locked: _row_tasks
    locks every task of its row in id order, so two buttons on one row never wait on each other."""
    tid = paging.as_id(task_id)
    row = None
    if tid is not None:
        row = conn.execute(
            "select t.*, b.owner_id, b.week_start, b.kind as batch_kind"
            " from tasks t join task_batches b on b.id = t.batch_id where t.id = %s", (tid,)).fetchone()
    if row is None:
        raise errors.not_found("That task does not exist.")
    return row


def _check_own_list(me, task) -> None:
    if not is_admin(me) and task["owner_id"] != me["id"]:
        raise errors.forbidden("That task is on someone else's list.")


def _salesperson_task(conn, me, task_id):
    """api.js taskById + taskOwnerCheck: 404, then salesperson/admin, then own list."""
    task = _load_task(conn, task_id)
    if not has_role(me, "salesperson"):
        raise errors.forbidden("Your role can't do that.")
    _check_own_list(me, task)
    return task


def _row_tasks(conn, task) -> list:
    """Every task of `task`'s company row (_row_key), locked, in id order: the same owner's week, the
    same company (its people's company now), and the "Due now" group for a maintenance task, else the
    same batch. Always holds `task` itself."""
    return conn.execute(
        "select t.* from tasks t join task_batches b on b.id = t.batch_id join contacts c on c.id = t.contact_id"
        " where b.owner_id = %(owner)s and b.week_start = %(ws)s"
        " and c.company_id = (select company_id from contacts where id = %(cid)s)"
        " and (case when %(due)s then t.kind = 'maintenance' else t.kind <> 'maintenance' and t.batch_id = %(batch)s end)"
        " order by t.id for update of t",
        {"owner": task["owner_id"], "ws": task["week_start"], "cid": task["contact_id"],
         "due": task["kind"] == "maintenance", "batch": task["batch_id"]}).fetchall()


def _row_status(row) -> str:
    return company_facts.row_status((t["status"] for t in row), due=row[0]["kind"] == "maintenance")


def _ids(row) -> list:
    return [t["id"] for t in row]


def _not_archived(conn, task) -> None:
    """409 "Restore <Company> first." when the task's company is an Archived account (#1017)."""
    asleep = archived_company_of(conn, task["contact_id"])
    if asleep is not None:
        raise errors.conflict(RESTORE_FIRST % asleep[1])


def _lock_list(conn, task):
    """The builds' lock of the task's list (weekly.lock_lists), taken before any task is locked: Done
    and Undo on a carried row change next week's batch too, and a build must not be making it. Returns
    the task read again once the lock is held: a forced re-run that committed meanwhile may have moved
    it to its new batch (_row_tasks reads the row by batch)."""
    weekly.lock_lists(conn, [], bizdate.today_central(), task_ids=[task["id"]])
    return _load_task(conn, task["id"])


def _moved_words(task) -> str:
    """Why a carried row cannot be changed: its copy is this week's row from Monday, else next week's."""
    monday = bizdate.add_days(task["week_start"], 7)
    return MOVED_THIS_WEEK if bizdate.today_central() >= monday else MOVED_NEXT_WEEK


def _done_carried(conn, task, tasks) -> None:
    """Done on last week's carried row between the Friday batch and Monday (#1012, decided 9): it counts
    for last week, and its copy comes off next week's batch, which is not refilled. 409 from Monday, or
    when the copy was already marked Done or taken off there (the company would count twice); then
    nothing changes."""
    words = _moved_words(task)
    if words == MOVED_THIS_WEEK:
        raise errors.conflict(words)
    # Only a copy on a live list: one a forced re-run left behind in the batch it replaced is not on
    # next week's list.
    copies = conn.execute(
        "select t.id, t.status from tasks t join task_batches b on b.id = t.batch_id"
        " where t.carried_from_task_id = any(%s) and b.replaced_at is null order by t.id for update of t",
        (_ids(tasks),)).fetchall()
    if any(c["status"] != "open" for c in copies):
        raise errors.conflict(words)
    conn.execute("delete from tasks where id = any(%s)", ([c["id"] for c in copies],))


def _body_text(body, key: str, limit: int, what: str):
    """An optional text field of an optional JSON object body: stripped, "" -> None."""
    value = paging.json_object(body).get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise errors.bad_request("Some fields need fixing.", {key: "Type the %s as text." % what})
    value = value.strip()
    if len(value) > limit:
        raise errors.bad_request("Some fields need fixing.",
                                 {key: "Keep the %s under %d characters." % (what, limit)})
    return value or None


# ── GET /api/bd/week ────────────────────────────────────────────────────────────────────────
@router.get("/api/bd/week")
def get_week(owner: str | None = Query(None), week_start: str | None = Query(None),
             me: dict = Depends(current_user)):
    with db.connect() as conn:
        who = weekly.week_owner(conn, owner, me)
        if not has_role(me, "salesperson", "manager"):
            raise errors.forbidden("The weekly list is the salesperson's.")
        if me.get("role") == "salesperson" and who["id"] != me["id"]:
            raise errors.forbidden("You can see only your own week.")
        ws = _parse_week_start(week_start)
        return {"ok": True, "week": week_view(conn, who, ws, me)}


# ── POST /api/bd/week/ten-more ───────────────────────────────────────────────────────────────
@router.post("/api/bd/week/ten-more")
def give_another(body: Any = Body(None), me: dict = Depends(require_role("salesperson"))):
    """Give me another (#1016): ONE more company on this week's one Give me another batch (weekly.another),
    the next by score, leaving out anyone on this week's lists in any state; answers with the whole week
    and the id of the task it added (`task_id`), so the page names that company even when another press
    added a row it has not drawn yet.
    The path keeps the old button's name (Give Me 10 More), as task_batches.kind keeps 'ten_more'."""
    # api.js reads body.owner, and a body that is not an object has none.
    asked = body.get("owner") if isinstance(body, dict) else None
    if asked is None and me.get("role") == "salesperson":
        asked = me["id"]
    with db.connect() as conn:
        who = weekly.list_owner(conn, asked, me)
        if not is_admin(me) and who["id"] != me["id"]:
            raise errors.forbidden("You can ask for more only on your own list.")
        today = bizdate.today_central()          # read once: the build and the answer share a week
        try:
            added = weekly.another(conn, who, today)
        except weekly.NothingLeft:
            raise errors.conflict("Everyone on your list is already covered this week.") from None
        return {"ok": True, "week": week_view(conn, who, bizdate.week_start(today), me),
                "task_id": added["task_ids"][0]}


# ── the task buttons ─────────────────────────────────────────────────────────────────────────
@router.post("/api/bd/tasks/{id}/done")
def task_done(task_id: str = Path(alias="id"), body: Any = Body(None), me: dict = Depends(current_user)):
    with db.connect() as conn:
        task = _salesperson_task(conn, me, task_id)
        paging.json_object(body)
        task = _lock_list(conn, task)
        tasks = _row_tasks(conn, task)
        _not_archived(conn, task)
        status = _row_status(tasks)
        if status == "done":
            raise errors.conflict("That task is already done.")
        if status == "carried":
            _done_carried(conn, task, tasks)
        # Who pressed it, on every task of the row (#1011): the salesperson on their own week, or a BD
        # admin acting on it.
        conn.execute(
            "update tasks set status = 'done', done_at = bd_now(), done_by = %s, snoozed_until = null,"
            " custom_cadence = false, closed_by_archive = false where id = any(%s) and status <> 'done'", (me["id"], _ids(tasks)))
        row = conn.execute(
            "select t.id, t.batch_id, t.status, t.done_at, u.name as done_by_name from tasks t"
            " left join users u on u.id = t.done_by where t.id = %s", (task["id"],)).fetchone()
        n = friday_counts(conn, task["owner_id"], task["week_start"])
        return {"ok": True,
                "task": {"id": row["id"], "batch_id": row["batch_id"], "status": row["status"],
                         "done_at": serialize.ts(row["done_at"]), "done_by_name": row["done_by_name"]},
                "done_count": n["done_count"], "total": n["total"]}


def _company_of(conn, task) -> int:
    """The company a task's row is for: its person's company now (_row_key)."""
    return conn.execute("select company_id from contacts where id = %s", (task["contact_id"],)).fetchone()["company_id"]


@router.post("/api/bd/tasks/{id}/snooze")
def task_snooze(task_id: str = Path(alias="id"), body: Any = Body(None), me: dict = Depends(current_user)):
    """Custom cadence (#1107; the route kept the old "Not this week" path): body {"return_week": "1_week" |
    "2_weeks" | "1_month" | "3_months" | "YYYY-MM-DD"} (return_weeks.parse). The whole row comes off this
    week, snoozed until its return week's Monday and marked custom_cadence; the company's return week on the
    row owner's list is set (bd/return_weeks.py). It is not Done: the counts read as after any take-off. When
    that week's Friday batch is already built, the row goes on it at once (weekly.place_return) and the return
    week is cleared."""
    with db.connect() as conn:
        task = _salesperson_task(conn, me, task_id)
        today = bizdate.today_central()
        week = return_weeks.parse(paging.json_object(body).get("return_week"), task["week_start"], today)
        task = _lock_list(conn, task)
        tasks = _row_tasks(conn, task)
        _not_archived(conn, task)
        status = _row_status(tasks)
        if status == "carried":
            raise errors.conflict(_moved_words(task))
        if status != "open":
            raise errors.conflict("Only an open task can be skipped.")
        conn.execute(
            "update tasks set status = 'snoozed', snoozed_until = %s, snooze_reason = null, custom_cadence = true,"
            " closed_by_archive = false where id = any(%s) and status = 'open'", (week, _ids(tasks)))
        company_id = _company_of(conn, task)
        return_weeks.set_week(conn, company_id, task["owner_id"], week, task["contact_id"], me)
        if weekly.place_return(conn, task["owner_id"], company_id, week, today) is not None:
            return_weeks.delete(conn, company_id, task["owner_id"])
        row = conn.execute("select id, status, snoozed_until from tasks where id = %s", (task["id"],)).fetchone()
        n = friday_counts(conn, task["owner_id"], task["week_start"])
        return {"ok": True,
                "task": {"id": row["id"], "status": row["status"],
                         "snoozed_until": bizdate.iso_date(row["snoozed_until"]), "custom_cadence": True},
                "return_week": bizdate.iso_date(week),
                "done_count": n["done_count"], "total": n["total"]}


@router.post("/api/bd/tasks/{id}/reopen")
def task_reopen(task_id: str = Path(alias="id"), body: Any = Body(None), me: dict = Depends(current_user)):
    with db.connect() as conn:
        task = _salesperson_task(conn, me, task_id)
        paging.json_object(body)
        task = _lock_list(conn, task)
        tasks = _row_tasks(conn, task)
        _not_archived(conn, task)
        status = _row_status(tasks)
        if status == "open":
            raise errors.conflict("That task is already open.")
        if status == "carried":
            raise errors.conflict(_moved_words(task))
        # Once next week's Friday batch is built (and before Monday) the row does not open on this week:
        # it goes straight to the top of next week's list, carried (#1012, decided 9). A task of the row
        # whose person no longer qualifies stays off, with nothing left of what closed it. A row with
        # nobody who qualifies cannot carry and may not open on the old week: 409, nothing changes.
        monday = bizdate.add_days(task["week_start"], 7)
        built = (bizdate.today_central() < monday
                 and weekly.live_friday(conn, task["owner_id"], monday) is not None)
        carried = weekly.carry_forward(conn, task["owner_id"], task["week_start"], _ids(tasks)) if built else []
        if built and not carried:
            raise errors.conflict(CANNOT_CARRY)
        # Undo of a Custom cadence (#1107): the company's return week on this list is cleared, or the one the
        # choice replaced is put back as it was (return_weeks.undo); one whose Friday batch is already built
        # gets its row at once, as a new choice would.
        if any(t["custom_cadence"] for t in tasks):
            company_id = _company_of(conn, task)
            back = return_weeks.undo(conn, company_id, task["owner_id"], task["week_start"], me, task["contact_id"])
            if back is not None and weekly.place_return(conn, task["owner_id"], company_id, back,
                                                        bizdate.today_central()) is not None:
                return_weeks.delete(conn, company_id, task["owner_id"])
        if carried:
            conn.execute(
                "update tasks set status = 'snoozed', snoozed_until = %s, done_at = null, done_by = null,"
                " snooze_reason = null, custom_cadence = false, closed_by_archive = false"
                " where id = any(%s) and not (id = any(%s))", (monday, _ids(tasks), carried))
        else:
            conn.execute(
                "update tasks set status = 'open', done_at = null, done_by = null, snoozed_until = null,"
                " snooze_reason = null, custom_cadence = false, closed_by_archive = false where id = any(%s)",
                (_ids(tasks),))
        row = conn.execute("select id, status from tasks where id = %s", (task["id"],)).fetchone()
        # custom_cadence false: the page drops "Back the week of" from the row at once (bd-week.js applyRow).
        return {"ok": True, "task": {"id": row["id"], "status": row["status"], "done_at": None,
                                     "snoozed_until": None, "done_by_name": None, "custom_cadence": False}}


def _row_person(body, on_row: list, task) -> int:
    """The person a "not the right person" names: body `contact_id`, someone on the task's row (400
    otherwise), or the task's own person when it is left out."""
    value = paging.json_object(body).get("contact_id")
    if value is None:
        return task["contact_id"]
    cid = paging.as_id(value)
    if cid is None or cid not in on_row:
        raise errors.bad_request("Some fields need fixing.", {"contact_id": "Pick someone on this row."})
    return cid


@router.post("/api/bd/tasks/{id}/not-right-person")
def task_not_right_person(task_id: str = Path(alias="id"), body: Any = Body(None),
                          me: dict = Depends(require_role("salesperson", "assistant"))):
    with db.connect() as conn:
        # Any salesperson or the assistant, on anyone's list: the contract names no task owner
        # here (unlike /done, /snooze, /reopen) and api.js taskNotRightPerson checks only the role
        # (review finding C5). Flagging a wrong person is a data fix, not a list action.
        task = _load_task(conn, task_id)
        note = _body_text(body, "note", MAX_NOTE, "note")
        tasks = _row_tasks(conn, task)
        company_id = conn.execute("select company_id from contacts where id = %s",
                                  (task["contact_id"],)).fetchone()["company_id"]
        task_people = [t["contact_id"] for t in tasks]
        loaded = load_row_people(conn, task["owner_id"], [company_id], task_people)
        tab = row_tab(task["kind"] == "maintenance")
        on_row = [p["id"] for p in row_people(loaded, task["owner_id"], company_id, tab, task_people)]
        who = _row_person(body, on_row, task)
        contact = conn.execute(
            "update contacts set confirmed = false,"
            " notes = case when %(note)s::text is null then notes"
            "              when coalesce(notes, '') = '' then %(note)s::text"
            "              else notes || E'\\n' || %(note)s::text end"
            " where id = %(id)s returning id, confirmed, notes",
            {"note": note, "id": who}).fetchone()
        log_event(conn, "unconfirmed", actor=me, contact_id=who, detail=note,
                  data={"task_id": task["id"], "via": "not_right_person"})
        # The row stays open, even with nobody left to call (#1011, A1: only Done or Custom cadence take
        # a row off); the answer says when nobody else on it can be called, so the page can say so.
        left = conn.execute("select p.id from contacts p where p.id = any(%(people)s) and " + company_facts.CALLABLE_SQL,
                            {"people": on_row, "tasks": [str(i) for i in _ids(tasks)]}).fetchall()
        row = conn.execute("select id, status, done_at from tasks where id = %s", (task["id"],)).fetchone()
        return {"ok": True,
                "task": {"id": row["id"], "status": row["status"], "done_at": serialize.ts(row["done_at"])},
                "contact": {"id": contact["id"], "confirmed": bool(contact["confirmed"]),
                            "notes": contact["notes"]},
                "nobody_left": not left}
