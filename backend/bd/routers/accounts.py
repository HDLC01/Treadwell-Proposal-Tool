"""BD accounts: the Contacts page's two tabs, its search, and moving a whole company between the BD and
Maintenance tabs (#810).

    GET  /api/bd/contacts/accounts                       the BD tab (?category=maintenance: the Maintenance tab)
    GET  /api/bd/contacts/search?q=                      account names, people's names, phones, emails
    POST /api/bd/contacts/accounts/{id}/move             {"to": "maintenance" | "bd"}: every person at it
    POST /api/bd/contacts/accounts/moves/{id}/undo       puts back exactly what that one move changed
    PUT  /api/bd/contacts/accounts/{id}/start-week       {"start_week": "YYYY-MM-DD" | null}: a Maintenance
                                                         account's Start week (#866), set or cleared
    PUT  /api/bd/contacts/accounts/{id}/star             a Starred account (#860): star it
    DELETE /api/bd/contacts/accounts/{id}/star           take the star off
    GET  /api/bd/contacts/accounts/{id}/people           everyone at the account: whom its delete takes (#904)
    DELETE /api/bd/contacts/accounts/{id}?people=N&check=C   delete the account and everyone at it for good (#904)

A "BD account" is a companies row (the table keeps its name, Q19). Its people are its contacts that are
not archived; a person is on the BD tab or the Maintenance tab by their own `category` column, so an
account is on a tab when at least one of its people is (an account holding only maintenance people is
not on the BD tab, Q35). Nothing here changes the shape of the data. An account merged into another
(#811, bd/routers/account_merge.py) drops off both tabs and search with no test of its own here: a
merge moves every person off it, and an account with no people is on neither tab.

The paths sit under /api/bd/contacts/ on purpose: the tool's audit log records every read of a path
holding "/contacts" (main._AUDIT_SENSITIVE), and these answer people's phones and emails. They never
carry a search term: the term travels as ?q=, and the audit log writes the path alone. This module is
listed before `contacts` in bd/routers/__init__.py, so "accounts" and "search" are never read as a
contact id by GET /api/bd/contacts/{id}.

THE ACCOUNT ROW (Q19, Q33, Q34, Q41):
  * people_count   the tab's people at the account (BD tab: BD people only; Maintenance tab:
                   maintenance people only), archived people left out.
  * owner          the salesperson who owns the most of those people (Q33: people owned by a
                   manager, an admin or nobody are counted in people_count but own nothing). A tie
                   goes to the tied owner who logged the most recent live talk at the account
                   (Q41); when none of them has, to the tied owner first by name. "+N" is
                   `other_owners`: how many other salespeople own someone there.
  * last_live_at   the latest live touch (BD's one counting rule, interactions.counts_as_touch: a
                   call where someone talked, a meeting, a hosted event) with ANYONE at the account
                   who is not archived, BD or maintenance (Q34), dated on or before today (Central).
  * last_connection_at  the Last connection (#858) with anyone there who is not archived: the latest
                   of their own (company_facts.CONNECTION_AT_COMPANY).
  * start_week     the account's Start week (#866): the Monday of the week its first maintenance
                   follow-up comes up, or null. Stored on the companies row; read only for its
                   maintenance people (the contacts_summary view, migration 011, holds the rule).
  * starred        the account is a Starred account (#860): someone's star is on it (companies.starred_by,
                   migration 012). The same on both tabs.
  * starred_by     whose star it is (UserRef), or null (#860; a previous owner's when it changed hands).
  * account_owner  whose star it is or would be (UserRef or null, contacts_service.star_owners): on the
                   BD tab the row's `owner`; on the Maintenance tab the BD tab's owner when the account
                   has BD people too. The page offers the star to this person, the holder and the admins.

THE STAR (#860, GLOSSARY.md "Starred account"). A starred account is on its owner's This Week every
week, at the top of the 10 (bd/weekly.py). The star belongs to THE ACCOUNT'S OWNER
(contacts_service.account_owner: the owner the BD tab names, or the Maintenance tab's when nobody there
is on the BD tab), whoever pressed it, and is stored as companies.starred_by (one owner, so at most one
star an account). Who: that owner or a BD admin; any other salesperson is 403; the assistant and the
manager are 403 at the door. Taking it off is also open to the salesperson whose star it still is (the
account changed hands since). A merged-away account cannot be starred (409), nor one nobody owns (409:
it has no list to be on), whoever asks; both are checked before who is asking. At
most MAX_STARS per salesperson, counted over their stars on accounts not merged away: the sixth is 409
with TOO_MANY_STARS, under a lock of that salesperson's users row, so two stars at once cannot both be
the fifth. Starring a starred account, or taking a star off an account without one, changes nothing
and logs nothing. Nothing on any list changes: a star counts from the next Friday list (Hanz,
2026-12-02: a star added mid-week does not reshuffle this week's 10), and a star taken off leaves the
week's row where it is. One event, "account_starred" / "account_unstarred", by the caller, no contact:
{"company_id", "owner_id"}. The answer: {"ok", "company", "starred", "owner" (UserRef: whose star),
"stars" (how many that salesperson has now)}.

THE START WEEK (#866, GLOSSARY.md). The account's owner (the salesperson the Maintenance tab names, as
above) or a BD admin sets or clears it; any other salesperson is 403, every other role is 403 at the
door. Only an account with a maintenance person who is not archived has one (else 409, as a move to BD
says). A date that is not a Monday is stored as the Monday of its week. The account is on no list before
its start week: each open maintenance follow-up of its people on this week's list, or on a later one
before the start week (next week's, once the Friday run has made it), comes off as "Not this week" does;
nothing is added to any list mid-week (#859), so clearing it or moving it earlier waits for a Friday
list. Locks as a company move does (the company, its people, then weekly.lock_lists). One event, kind
"start_week_set", by the caller, no contact: {"company_id", "from", "to" (dates or null), "tasks_off":
[task ids]}; the week it already has changes nothing and logs nothing.

MOVING A COMPANY (2026-11-20, Q1-Q11). Salesperson, manager and admins; never the assistant (Q5). It
changes every person of the other category at that company (archived people too, so the company is
one category throughout) and nothing else, and takes effect at once:
  * to maintenance: each person's open BD call on this week's list (or on next week's, once the Friday
    run has made it) comes off, as a "Not this week" does (status snoozed). Nothing is added to any
    list mid-week (Hanz, 2026-12-02, #859): logged calls still count and the list is never refilled. A
    person whose maintenance follow-up is due by BD's rule (contacts_summary.maintenance_due: 120 days
    or more since the last follow-up, or never followed up) waits for the next Friday batch, where
    they join the maintenance queue within its 3 a week, most overdue first (bd/weekly.py
    pick_weekly), so the week never goes past 10 rows. The answer's `due` counts those people (owned
    by an active salesperson, the only owner with a weekly list) for the page to say so.
  * to BD: each person's open pinned maintenance follow-up comes off (snoozed), and nothing is added.
  * the stored frequency becomes the new category's default, as a contact edit's category flip does.
  * ONE event, kind "company_moved", actor_id = who: {"company_id", "to", "people", and the ids
    needed to undo it: "contacts" [[id, the frequency before, the frequency it gave]], "tasks_off"}.
    Ids and counts only: no name, phone, email or note.
  * Before it changes a person or a task it takes the weekly builds' lock of every list those people
    may be on (weekly.lock_lists), as a build does before its rollover, so a build and a move never
    cross: a call a running build adds still comes off, and a build that starts later reads the
    people moved.

The words differ on purpose: the page and GLOSSARY.md say "BD account" (Q19); the table, the stored
event kinds (company_moved, company_move_undone) and the can key (move_company) say "company", the
name the table keeps. A company move moves a BD account.

UNDO (Q3). Only the person who made the move, within UNDO_SECONDS of it, and only while it is the
company's latest move and everything it changed is still as it left it (each person still in the new
category with the frequency it gave, each call it took off still off). Then it puts back exactly
what was there before, the calls it took off included, and writes one "company_move_undone" event.
It changes no list the move did not change: a Friday list built since the move keeps what it took. A
stale undo is 409 and changes nothing. It locks the people, their lists and the tasks before it
checks them, so a call logged or a task closed at the same moment is either seen (409) or waits for
it.

DELETING AN ACCOUNT FOR GOOD (#904, GLOSSARY.md "Delete for good"). This Week's row menu, "Delete
<account>...", one account at a time: the route takes one id and never a list, and nothing deletes in
bulk. WHO: the account's owner (contacts_service.account_owner, as for its star) or a BD admin, by
auth.may_delete_company; any other salesperson is 403 (ONLY_YOUR_OWN_ACCOUNTS), the assistant and the
manager are 403 at the door, and an account nobody owns is the admins'. Unknown, or deleted already:
404. Merged into another: 409 (it holds nobody; its survivor is the one to delete). The page asks first,
naming everyone at the account and any account merged into it (GET .../people: archived and
maintenance people too, whoever owns them, by name, and its `check`, contacts_service.delete_check of
who they are), and the delete carries how many it named and that check (?people=N&check=C, each once):
anyone added, taken off or swapped for someone else since is 409 PEOPLE_CHANGED and changes nothing,
so nobody the person was not shown is deleted. WHAT GOES, in ONE transaction
(contacts_service.erase_company): every person at it, each as a contact deleted for good goes (#853:
their history, tasks on any list, suggestions, call intents), any account merged into it, its kept
pairs and the audit rows that name only these accounts by id; then the account. LOCKS, in the order the
other writers take them: the account and the accounts merged into it in id order
(contacts_service.lock_companies, as merge and Undo do), then the people's lists (weekly.lock_lists, as
DELETE /api/bd/contacts/{id} takes first), then the people. One audit line, kind "company_deleted", no
contact: "<who> deleted <account> and <N people> on <Mon D, YYYY>" (just "<who> deleted <account> on
..." when nobody was there), as #853's line names who and the company; data {"company_id", "contacts":
[ids], "merged": [ids], "call_intents": [their unused Call clicks]}: ids only, no person's name, so a
recording of one of those clicks that arrives later is dropped (recorder.py). Their Record a Call audio
files go once it has committed (#884). Answer: {"ok", "deleted": id, "people": N}.
"""
from __future__ import annotations

from typing import Any

from fastapi import Body, Depends, Path, Request

from .. import appsettings, auth, bizdate, company_facts, db, errors, paging, recordings, serialize, web, weekly
from ..bizdate import iso_date
from ..contacts_service import (ALREADY_MERGED, COMPANY_DELETED_KIND, COMPANY_NOT_FOUND, FIX, account_owner,
                                account_owners, default_frequency, delete_check, erase_company, lock_companies,
                                merged_family, people_at, star_owners, too_long)
from ..priority import plural
from ..events import log_event
from ..normalize import normalize_company
from ..phone import digits as phone_digits
from ..phone import to_e164

router = web.make_router()

CATEGORIES = ("bd", "maintenance")
MOVE_ROLES = ("salesperson", "manager")        # and admins (Q5); require_role adds them
UNDO_SECONDS = 120
SEARCH_MAX = 200
SEARCH_LIMIT = 100
MOVED = "company_moved"
UNDONE = "company_move_undone"

MOVE_NOT_FOUND = "That move does not exist."
NOT_YOUR_MOVE = "Only the person who made this move can undo it."
ALREADY_UNDONE = "This move is already undone."
TOO_LATE = "It's too late to undo this move."
CHANGED_SINCE = "Something changed since this move, so it can't be undone."
NOBODY_TO_MOVE = {"maintenance": "Nobody at this company is a BD contact.",
                  "bd": "Nobody at this company is a maintenance contact."}
START_WEEK_ROLES = ("salesperson",)            # and admins; a salesperson only on the account they own
START_WEEK_SET = "start_week_set"
START_WEEK_FIX = "Use a date (YYYY-MM-DD), or null to clear it."
NOT_MAINTENANCE = "Nobody at this company is a maintenance contact."   # no start week for a BD account
NOT_YOUR_ACCOUNT = "Only the account's owner or a BD admin can set its start week."
STAR_ROLES = ("salesperson",)                  # and admins; a salesperson only on the account they own
MAX_STARS = 5                                  # Starred accounts a salesperson has at most (#860)
TOO_MANY_STARS = "You can star up to 5 companies. Take a star off first."
NOT_YOUR_STAR = "Only the account's owner or a BD admin can star it."
NO_OWNER_TO_STAR = "Nobody owns anyone at this company yet, so it has no list to be on."
STARRED, UNSTARRED = "account_starred", "account_unstarred"
DELETE_ROLES = ("salesperson",)                # and admins; a salesperson only on the account they own (#904)
ONLY_YOUR_OWN_ACCOUNTS = "You can delete only your own accounts."
PEOPLE_CHANGED = "Someone was added to or taken off this account since you looked. Look again before you delete it."
SAY_HOW_MANY = "Say how many people the dialog named."
LOOK_FIRST = "Ask who is at the account before you delete it."

# How each sort orders the accounts (only these fixed strings reach the SQL); ties by id.
SORTS = {
    "name": 'lower(btrim(co.name)) collate "C", co.id',
    "people": 'acc.people desc, lower(btrim(co.name)) collate "C", co.id',
    "last_live_at": 'live.last_live_at desc nulls last, lower(btrim(co.name)) collate "C", co.id',
}

# ── the account list ─────────────────────────────────────────────────────────────────────────
def _accounts(conn, category: str, sort: str, limit: int, offset: int) -> tuple:
    params = {"cat": category, "limit": limit, "offset": offset}
    acc = ("select c.company_id, count(*)::integer as people from contacts c"
           " where c.archived_at is null and c.category = %(cat)s group by c.company_id")
    total = conn.execute("select count(*) as n from (" + acc + ") a", params).fetchone()["n"]
    rows = conn.execute(
        "with acc as (" + acc + ")"
        " select co.id, co.name, co.city, co.industry, co.start_week, co.starred_by, su.name as starred_by_name,"
        " acc.people, live.last_live_at, conn.last_connection_at"
        " from acc join companies co on co.id = acc.company_id left join users su on su.id = co.starred_by"
        " left join lateral (" + company_facts.LIVE_AT_COMPANY + ") live on true"
        " left join lateral (" + company_facts.CONNECTION_AT_COMPANY + ") conn on true"
        " order by " + SORTS[sort] + " limit %(limit)s offset %(offset)s", params).fetchall()
    ids = [r["id"] for r in rows]
    owners = account_owners(conn, ids, category)
    star_owner = star_owners(conn, ids)
    items = []
    for r in rows:
        owner, others, people = owners[r["id"]]
        items.append(serialize.account(r, category, owner, others, people, star_owner[r["id"]]))
    return int(total), items


@router.get("/api/bd/contacts/accounts")
def list_accounts(request: Request, user: dict = Depends(auth.current_user)):
    q = request.query_params
    fields: dict = {}
    category = q.get("category") or "bd"
    if category not in CATEGORIES:
        fields["category"] = "Use bd or maintenance."
    sort = q.get("sort") or "name"
    if sort not in SORTS:
        fields["sort"] = "Use name, people or last_live_at."
    limit, offset = paging.page_params(q, fields)
    if fields:
        if list(fields) == ["sort"]:
            raise errors.bad_request("Unknown sort.", fields)
        raise errors.bad_request(FIX, fields)
    with db.connect() as conn:
        total, items = _accounts(conn, category, sort, limit, offset)
    return {"ok": True, "category": category, "total": total, "items": items}


# ── search ───────────────────────────────────────────────────────────────────────────────────
@router.get("/api/bd/contacts/search")
def search(request: Request, user: dict = Depends(auth.current_user)):
    """Account names, people's names, phones (any format, on the last 10 digits) and emails (any
    case). One item per account and tab it is found on, with the people who matched there."""
    raw = request.query_params.get("q")
    needle = (raw or "").strip().lower()
    if not needle:
        raise errors.bad_request(FIX, {"q": "Type something to search for."})
    if len(needle) > SEARCH_MAX:
        raise errors.bad_request(FIX, {"q": too_long(SEARCH_MAX)})
    params: dict = {"n": needle}
    account_hit = "strpos(lower(co.name), %(n)s) > 0"
    cleaned = normalize_company(needle)
    if cleaned:                          # a term that cleans to nothing must not match everything
        account_hit = "(" + account_hit + " or strpos(co.normalized_name, %(cleaned)s) > 0)"
        params["cleaned"] = cleaned
    phone_hit = "false"
    nums = phone_digits(needle)
    plus_tel = to_e164(needle) if needle.startswith("+") else None
    if plus_tel:                         # typed with + : that exact number, any country
        phone_hit = "coalesce(c.phone_e164 = %(tel)s, false)"
        params["tel"] = plus_tel
    elif len(nums) >= 10:                # otherwise US numbers, on their last ten digits
        phone_hit = "coalesce(c.phone_e164 like '+1%%' and right(c.phone_e164, 10) = %(tel)s, false)"
        params["tel"] = nums[-10:]
    person_hit = ("(strpos(lower(c.name), %(n)s) > 0 or coalesce(strpos(c.email_lower, %(n)s) > 0, false)"
                  " or " + phone_hit + ")")
    with db.connect() as conn:
        rows = conn.execute(
            "select co.id as company_id, co.name as company_name, c.category, c.id, c.name,"
            " " + account_hit + " as account_hit, " + person_hit + " as person_hit"
            " from contacts c join companies co on co.id = c.company_id"
            " where c.archived_at is null and (" + account_hit + " or " + person_hit + ")"
            " order by lower(btrim(co.name)) collate \"C\", co.id, c.category, lower(c.name) collate \"C\", c.id",
            params).fetchall()
    items: list = []
    by_key: dict = {}
    for r in rows:
        key = (r["company_id"], r["category"])
        item = by_key.get(key)
        if item is None:
            item = {"tab": r["category"], "account": serialize.company_ref(r["company_id"], r["company_name"]),
                    "account_match": bool(r["account_hit"]), "people": []}
            by_key[key] = item
            items.append(item)
        if r["person_hit"]:
            item["people"].append({"id": r["id"], "name": r["name"]})
    return {"ok": True, "total": len(items), "items": items[:SEARCH_LIMIT]}


# ── moving a company ─────────────────────────────────────────────────────────────────────────
def _lock_company(conn, company_id) -> dict:
    return lock_companies(conn, [company_id])[company_id]


def _take_off(conn, contact_ids: list, kinds: tuple, today, before=None) -> list:
    """Each open task of `kinds` for these people on this week's list or a later one (with `before`, a
    Monday: only on the lists of weeks before it) comes off, as "Not this week" does (snoozed until the
    Monday after its week). Returns their ids."""
    rows = conn.execute(
        "update tasks t set status = 'snoozed', snoozed_until = b.week_start + 7"
        " from task_batches b where b.id = t.batch_id and t.contact_id = any(%s) and t.status = 'open'"
        " and t.kind = any(%s) and b.week_start >= %s and (%s::date is null or b.week_start < %s::date)"
        " returning t.id",
        (contact_ids, list(kinds), bizdate.week_start(today), before, before)).fetchall()
    return sorted(r["id"] for r in rows)


def _due_for_a_friday_list(conn, contact_ids: list) -> int:
    """How many of these people, not archived, have a maintenance follow-up due now (BD's rule,
    contacts_summary.maintenance_due) and an active salesperson as owner, the only owner a Friday
    batch is built for: the follow-ups that will come up on a Friday list."""
    return conn.execute(
        "select count(*) as n from contacts_summary cs join users u on u.id = cs.owner_id"
        " where cs.id = any(%s) and cs.archived_at is null and cs.maintenance_due"
        " and u.role = 'salesperson' and u.active", (contact_ids,)).fetchone()["n"]


def _move_body(body) -> str:
    to = paging.json_object(body).get("to")
    if to not in CATEGORIES:
        raise errors.bad_request(FIX, {"to": "Use maintenance or bd."})
    return to


@router.post("/api/bd/contacts/accounts/{id}/move")
def move_account(company_id: str = Path(alias="id"), body: Any = Body(None),
                 me: dict = Depends(auth.require_role(*MOVE_ROLES))):
    cid = paging.path_id(company_id, COMPANY_NOT_FOUND)
    to = _move_body(body)
    other = "bd" if to == "maintenance" else "maintenance"
    today = bizdate.today_central()
    with db.connect() as conn:
        company = _lock_company(conn, cid)
        rows = conn.execute("select id, frequency_per_year, archived_at from contacts where company_id = %s"
                            " and category = %s order by id for update", (cid, other)).fetchall()
        people = sum(1 for r in rows if r["archived_at"] is None)
        if not people:
            raise errors.conflict(NOBODY_TO_MOVE[to])
        ids = [r["id"] for r in rows]
        # Every list these people may be on, locked before anything changes: a weekly build running
        # now finishes first (and its calls come off below), and one starting now reads them moved.
        weekly.lock_lists(conn, ids, today)
        freq = default_frequency(appsettings.load(conn), to)
        conn.execute("update contacts set category = %s, frequency_per_year = %s where id = any(%s)", (to, freq, ids))
        if to == "maintenance":
            # Nothing is added mid-week (#859): a due follow-up waits for the next Friday batch.
            off = _take_off(conn, ids, ("new", "followup"), today)
            due = _due_for_a_friday_list(conn, ids)
        else:
            off = _take_off(conn, ids, ("maintenance",), today)
            due = 0
        event_id = log_event(conn, MOVED, actor=me, data={
            "company_id": cid, "to": to, "people": people,
            "contacts": [[r["id"], r["frequency_per_year"], freq] for r in rows],
            "tasks_off": off})
        at = conn.execute("select at from events where id = %s", (event_id,)).fetchone()["at"]
    return {"ok": True, "move": serialize.account_move(event_id, company, to, people, len(off), due,
                                                        at, UNDO_SECONDS)}


# ── the start week (#866) ────────────────────────────────────────────────────────────────────
def _start_week_body(body) -> Any:
    """The Monday to store (a date), or None to clear it. 400 unless the body is
    {"start_week": "YYYY-MM-DD" | null}; a date that is not a Monday becomes its week's Monday."""
    data = paging.json_object(body)
    value = data.get("start_week", "")
    if value is None:
        return None
    day = bizdate.exact_date(value)
    if day is None:
        raise errors.bad_request(FIX, {"start_week": START_WEEK_FIX})
    return bizdate.week_start(day)


@router.put("/api/bd/contacts/accounts/{id}/start-week")
def set_start_week(company_id: str = Path(alias="id"), body: Any = Body(None),
                   me: dict = Depends(auth.require_role(*START_WEEK_ROLES))):
    cid = paging.path_id(company_id, COMPANY_NOT_FOUND)
    week = _start_week_body(body)
    today = bizdate.today_central()
    with db.connect() as conn:
        company = _lock_company(conn, cid)
        ids = [r["id"] for r in conn.execute("select id from contacts where company_id = %s and category = 'maintenance'"
                                             " order by id for update", (cid,)).fetchall()]
        owner, _others, people = account_owners(conn, [cid], "maintenance")[cid]
        if not people:
            raise errors.conflict(NOT_MAINTENANCE)
        if not auth.is_admin(me) and (owner is None or owner["id"] != me["id"]):
            raise errors.forbidden(NOT_YOUR_ACCOUNT)
        before = conn.execute("select start_week from companies where id = %s", (cid,)).fetchone()["start_week"]
        if before == week:
            return {"ok": True, "company": serialize.company_ref(company["id"], company["name"]),
                    "start_week": iso_date(week), "calls_off": 0}
        # The lists these people may be on, locked first, as a company move does: a build running now
        # finishes first (and its follow-ups come off below), and one starting now reads the new week.
        weekly.lock_lists(conn, ids, today)
        conn.execute("update companies set start_week = %s where id = %s", (week, cid))
        # Not on a list before its start week: an open follow-up on this week's list, or a later one
        # before that week, comes off. Nothing is ever added mid-week (#859).
        off = _take_off(conn, ids, ("maintenance",), today, before=week) if week is not None else []
        log_event(conn, START_WEEK_SET, actor=me,
                  data={"company_id": cid, "from": iso_date(before), "to": iso_date(week), "tasks_off": off})
    return {"ok": True, "company": serialize.company_ref(company["id"], company["name"]),
            "start_week": iso_date(week), "calls_off": len(off)}


# ── the star (#860) ──────────────────────────────────────────────────────────────────────────
def _star_count(conn, user_id) -> int:
    return conn.execute("select count(*) as n from companies where starred_by = %s and merged_into is null",
                        (user_id,)).fetchone()["n"]


def _star_answer(company, starred: bool, owner, conn) -> dict:
    return {"ok": True, "company": serialize.company_ref(company["id"], company["name"]), "starred": starred,
            "owner": owner, "stars": _star_count(conn, owner["id"]) if owner else 0}


@router.put("/api/bd/contacts/accounts/{id}/star")
def star_account(company_id: str = Path(alias="id"), me: dict = Depends(auth.require_role(*STAR_ROLES))):
    cid = paging.path_id(company_id, COMPANY_NOT_FOUND)
    with db.connect() as conn:
        company = _lock_company(conn, cid)
        owner = account_owner(conn, cid)
        if company["merged_into"] is not None:
            raise errors.conflict(ALREADY_MERGED)
        if owner is None:
            raise errors.conflict(NO_OWNER_TO_STAR)
        if not auth.is_admin(me) and owner["id"] != me["id"]:
            raise errors.forbidden(NOT_YOUR_STAR)
        # The owner's row, locked: two stars of one salesperson take turns, so both cannot be the fifth.
        conn.execute("select id from users where id = %s for update", (owner["id"],))
        if company["starred_by"] == owner["id"]:
            return _star_answer(company, True, owner, conn)
        if _star_count(conn, owner["id"]) >= MAX_STARS:
            raise errors.conflict(TOO_MANY_STARS)
        conn.execute("update companies set starred_by = %s, starred_at = bd_now() where id = %s", (owner["id"], cid))
        log_event(conn, STARRED, actor=me, data={"company_id": cid, "owner_id": owner["id"]})
        return _star_answer(company, True, owner, conn)


@router.delete("/api/bd/contacts/accounts/{id}/star")
def unstar_account(company_id: str = Path(alias="id"), me: dict = Depends(auth.require_role(*STAR_ROLES))):
    cid = paging.path_id(company_id, COMPANY_NOT_FOUND)
    with db.connect() as conn:
        company = _lock_company(conn, cid)
        owner = account_owner(conn, cid)
        held = company["starred_by"]
        mine = owner is not None and owner["id"] == me["id"]
        if not auth.is_admin(me) and not mine and held != me["id"]:
            raise errors.forbidden(NOT_YOUR_STAR)
        whose = owner
        if held is not None:
            row = conn.execute("select id, name from users where id = %s", (held,)).fetchone()
            whose = serialize.user_ref(row["id"], row["name"])
            conn.execute("update companies set starred_by = null, starred_at = null where id = %s", (cid,))
            log_event(conn, UNSTARRED, actor=me, data={"company_id": cid, "owner_id": held})
        return _star_answer(company, False, whose, conn)


def _ids(value) -> list:
    return [int(v) for v in value] if isinstance(value, list) else []


@router.post("/api/bd/contacts/accounts/moves/{id}/undo")
def undo_move(move_id: str = Path(alias="id"), body: Any = Body(None),
              me: dict = Depends(auth.require_role(*MOVE_ROLES))):
    mid = paging.path_id(move_id, MOVE_NOT_FOUND)
    paging.json_object(body)
    with db.connect() as conn:
        ev = conn.execute("select id, actor_id, data from events where id = %s and kind = %s",
                          (mid, MOVED)).fetchone()
        if ev is None:
            raise errors.not_found(MOVE_NOT_FOUND)
        data = ev["data"] if isinstance(ev["data"], dict) else {}
        company = _lock_company(conn, data.get("company_id"))
        if ev["actor_id"] != me["id"]:
            raise errors.forbidden(NOT_YOUR_MOVE)
        if conn.execute("select 1 from events where kind = %s and (data->>'move_id')::bigint = %s",
                        (UNDONE, mid)).fetchone():
            raise errors.conflict(ALREADY_UNDONE)
        late = conn.execute("select at < bd_now() - %s * interval '1 second' as late from events where id = %s",
                            (UNDO_SECONDS, mid)).fetchone()["late"]
        if late:
            raise errors.conflict(TOO_LATE)
        to = data.get("to")
        # [id, the frequency before, the one the move gave]
        moved = [(int(p[0]), int(p[1]), int(p[2])) for p in data.get("contacts") or []
                 if isinstance(p, list) and len(p) == 3]
        ids = [p[0] for p in moved]
        off = _ids(data.get("tasks_off"))
        # Lock what Undo changes before looking at it (people, their lists, then the tasks), so a call
        # logged or a task closed meanwhile is either seen here or waits until Undo is done.
        conn.execute("select id from contacts where id = any(%s) order by id for update", (ids,))
        weekly.lock_lists(conn, ids, bizdate.today_central(), off)
        conn.execute("select id from tasks where id = any(%s) order by id for update", (off,))
        later = conn.execute("select 1 from events where kind = %s and id > %s and (data->>'company_id')::bigint = %s",
                             (MOVED, mid, company["id"])).fetchone()
        state = conn.execute(
            "select (select count(*) from contacts c join unnest(%(ids)s::bigint[], %(freq)s::integer[]) as p(id, freq)"
            " on p.id = c.id where c.category = %(to)s and c.frequency_per_year = p.freq) as moved,"
            " (select count(*) from tasks where id = any(%(off)s) and status = 'snoozed') as off",
            {"ids": ids, "freq": [p[2] for p in moved], "to": to, "off": off}).fetchone()
        if later or to not in CATEGORIES or (state["moved"], state["off"]) != (len(ids), len(off)):
            raise errors.conflict(CHANGED_SINCE)
        back = "bd" if to == "maintenance" else "maintenance"
        conn.execute("update contacts c set category = %s, frequency_per_year = p.freq"
                     " from unnest(%s::bigint[], %s::integer[]) as p(id, freq) where c.id = p.id",
                     (back, ids, [p[1] for p in moved]))
        # Guarded as well as locked: a task no longer as the move left it is never changed.
        reopened = conn.execute("update tasks set status = 'open', snoozed_until = null where id = any(%s)"
                                " and status = 'snoozed'", (off,)).rowcount
        if reopened != len(off):
            raise errors.conflict(CHANGED_SINCE)
        log_event(conn, UNDONE, actor=me, data={"move_id": mid, "company_id": company["id"], "to": to,
                                                "people": data.get("people")})
    return {"ok": True, "undone": {"id": mid, "company": serialize.company_ref(company["id"], company["name"]),
                                   "to": to, "people": data.get("people")}}


# ── delete an account and its people for good (#904) ─────────────────────────────────────────
def _asked(request: Request) -> tuple:
    """(?people=N, ?check=C): how many people the page's dialog named, one plain count, and GET .../people's
    check, 32 hex digits; each once, else 400 naming what is wrong."""
    given, check = request.query_params.getlist("people"), request.query_params.getlist("check")
    fields = {}
    if len(given) != 1 or not given[0].isascii() or not given[0].isdigit() or len(given[0]) > 6:
        fields["people"] = SAY_HOW_MANY
    if len(check) != 1 or len(check[0]) != 32 or not all(ch in "0123456789abcdef" for ch in check[0]):
        fields["check"] = LOOK_FIRST
    if fields:
        raise errors.bad_request(FIX, fields)
    return int(given[0]), check[0]


@router.get("/api/bd/contacts/accounts/{id}/people")
def account_people(company_id: str = Path(alias="id"), me: dict = Depends(auth.require_role(*DELETE_ROLES))):
    """Everyone at the account and at any account merged into it: whom its delete would take, for the
    dialog to name. {"ok", "company": CompanyRef, "merged": [CompanyRef], "people": [{id, name}],
    "check": contacts_service.delete_check, for the DELETE to carry back}."""
    cid = paging.path_id(company_id, COMPANY_NOT_FOUND)
    with db.connect() as conn:
        company = conn.execute("select id, name from companies where id = %s", (cid,)).fetchone()
        if company is None:
            raise errors.not_found(COMPANY_NOT_FOUND)
        family = merged_family(conn, cid)
        merged = conn.execute("select id, name from companies where id = any(%s) order by id", (family[1:],)).fetchall()
        people = people_at(conn, family)
    return {"ok": True, "company": serialize.company_ref(company["id"], company["name"]),
            "merged": [serialize.company_ref(m["id"], m["name"]) for m in merged], "people": people,
            "check": delete_check(family, people)}


@router.delete("/api/bd/contacts/accounts/{id}")
def delete_account(request: Request, company_id: str = Path(alias="id"),
                   me: dict = Depends(auth.require_role(*DELETE_ROLES))):
    cid = paging.path_id(company_id, COMPANY_NOT_FOUND)
    named, check = _asked(request)
    today = bizdate.today_central()
    with db.connect() as conn:
        # The accounts first, in id order (merge and Undo take them so); then no merge into one of them
        # or Undo of one can change the family. One that changed before the lock is a different family.
        family = merged_family(conn, cid)
        company = lock_companies(conn, family)[cid]
        if company["merged_into"] is not None:
            raise errors.conflict(ALREADY_MERGED)
        owner = account_owner(conn, cid)
        if not auth.may_delete_company(me, owner["id"] if owner else None):
            raise errors.forbidden(ONLY_YOUR_OWN_ACCOUNTS)
        if merged_family(conn, cid) != family:
            raise errors.conflict(PEOPLE_CHANGED)
        # Then every list these people may be on (DELETE /api/bd/contacts/{id} takes it first too), then
        # the people; whoever came or went in between is a different set, refused below.
        ids = sorted(p["id"] for p in people_at(conn, family))
        weekly.lock_lists(conn, ids, today)
        people = people_at(conn, family, lock=True)
        if sorted(p["id"] for p in people) != ids or len(people) != named or delete_check(family, people) != check:
            raise errors.conflict(PEOPLE_CHANGED)
        audio = [f for i in ids for f in recordings.files_of_contact(conn, i)]
        unused = erase_company(conn, family, people)
        who = me.get("name") or "Someone"
        gone = company["name"] + (" and " + plural(len(ids), "person", "people") if ids else "")
        log_event(conn, COMPANY_DELETED_KIND, actor=me, contact_id=None,
                  detail="%s deleted %s on %s" % (who, gone, bizdate.day_words(today, year=True)),
                  data={"company_id": cid, "contacts": ids, "merged": family[1:], "call_intents": unused})
    # Their Record a Call audio (#884) goes too, once the delete has committed.
    recordings.remove(audio)
    return {"ok": True, "deleted": cid, "people": len(ids)}
