"""The weekly 10: who is suggested, the Friday batch, "Give me another", the carry-over and when the
Friday run is due. Ported from BD's weekly.py (#807) with package-relative imports and psycopg
imported where it is used (the app imports this module at start-up, and imports open nothing);
the rules are unchanged. BD's Phase 1 mock was the reference:

    BDCore.taskKind / rankContacts / bdSplit / pickWeekly / pickNext / toTask / tieHash / tieKey
           / leadFirst                                                frontend/bd/js/bd-core.js
    api.js runWeekly (the Friday batch; its rollover is now the carry-over, #1012), tenMore (now Give me
    another, one company a press, #1016), addBatch (BD's mock, retired in #806)

"api.js X" below names a function of BD's retired mock, frontend/js/api.js in the BD repository; it
is kept only to trace a rule back. docs/bd/api-contract.md is the spec.

The routes that build (POST /api/bd/week/ten-more, POST /api/bd/admin/weekly/run) call
another() and build_batch(); the Friday worker (bd/weekly_worker.py) calls run_due().

NOT AI. Nothing here calls the model; the score is the rule table in priority.py.

PURE RULES (no database)
    task_kind(contact) -> "maintenance" | "new" | "followup"
    rank_contacts(contacts, facts_by_id, today, week_start=None, owner=None) -> [Pick]
                                                              best first, excluded ones left out
    rank_companies(contacts, facts_by_id, companies, today, busy=(), week_start=None, owner=None,
                   leads=())                                  -> [Pick]   one per company (#828)
    lead_first(people, key="id", due=False) -> [person]       a row's people in order: who it leads with (#1015)
    members(company picks) -> [Pick]                          the people who get the tasks
    pick_weekly(ranked, n_new=5, n_follow=5) -> [Pick]        the week: at most 10 rows (#859)
    bd_split(room, want_new, want_follow) -> (new, follow)    how the BD room is shared
    pick_next(ranked, n=10) -> [Pick]                         the next n BD picks; Give me another takes 1
    return_pick(people, company, today, week_start, owner, leads) -> company Pick | None
                                                              a return week's guaranteed row (#1107)
    should_run(now, last_run_week, run_day="friday", run_hour=16, enabled=True) -> date | None
    facts_from_ids(ids) -> {id: {"has_open_task": True}}
    tie_hash(text) -> int, tie_key(week_start, owner, contact) -> int   the random tie-break (below)

    Pick = {"contact_id", "contact", "kind", "score", "reason", "reasons"}   (BDCore toTask)
    company Pick = a Pick of the company's person suggested first, plus "company_id" and "members"
                   (the Picks that become its tasks: that one person, or every due maintenance person)

THE WEEKLY 10 IS TEN COMPANIES (#828). The builds rank companies, not people (rank_companies): every
BD person is scored by the rules below with the COMPANY's misses and 3-day rest laid over their own
(company_facts.score_facts; a due maintenance person keeps their own, as before), a company already on
the list being built is left out whole, and each company takes ONE pick: its best person (the first
of the ranking), with the company's kind ("new" only when nobody there has had a live talk,
company_facts.company_kind) and its chip worded for the company (company_facts.reason_words). A company with a due
maintenance person is a maintenance row: every due person there gets their own pinned task (the
cycle is still per person) and the company takes no BD slot. pick_weekly and pick_next then work on
these company picks unchanged, so the cap of 10, the 3 maintenance and "the next 10" count companies.
The per-person rules (rank_contacts, pick_weekly, pick_next) are BDCore's and stay checked against
bd-core.js.

THE ORDER (rankContacts), two tiers that never mix (accounts have no star since 2026-12-15, #1010:
the old companies.starred_by / starred_at columns of migration 012 are read by nothing):
    1. DUE MAINTENANCE (kind "maintenance": a maintenance contact whose follow-up is due, the
       contacts_summary maintenance_due), most overdue first: a contact never followed up
       (last_followup_at null) before anyone followed up, as before the Start week (#857, #866);
       then maintenance_due_date ascending (no date, for a contact never followed up whose account has
       no start week and was never restored, before any date; a restored account's date is at least
       its restore day + 120 days, #1018), then contact id ascending. A
       maintenance contact that is NOT due is excluded (priority.py exclusion 4): it is on a list
       only when due, in the Friday build and in Give me another alike.
    2. EVERYONE ELSE (business development), score descending, then THE WEEK'S RANDOM TIE KEY
       ascending, then contact id ascending.
That is a total order (ids are unique), so it is deterministic.

RANDOM AMONG TIES (Hanz, 2026-12-02). Equal scores used to go by contact id, and an A-Z import gave
nearly everyone the same score, so every week filled from the top of the alphabet. Now equal scores
go by tie_key(week_start, owner, contact): FNV-1a 32-bit over the UTF-8 bytes of
"<week_start ISO>:<owner id>:co:<company id>" ("...:p:<contact id>" for a contact with no company, so
company 5000 and contact 5000 never share a key), then murmur3's final mix, as an unsigned integer.
The week must be a date or exactly "YYYY-MM-DD" (bizdate.parse_date), never a timestamp. A higher score
still always comes first (promised calls, overdue follow-ups and the scores are unchanged). The key
is fixed for one salesperson's week, so the Friday build (made the Friday before, for that week), a
forced re-run, Give me another and a reload all agree, and the next week is a new shuffle. Keyed on
the company, people tied at one company stay together, the lower id first, and the company picks
come in the week's company order. The builds pass the week they build for and the owner; a pure
call without them uses `today`'s week and no owner. bd-core.js (tieHash / tieKey) computes the same
numbers (the tests pin them). The due maintenance tier is untouched.

PRIMARY CONTACTS (#1015, GLOSSARY.md "Primary contact"): people at a company marked as ones to reach
first, several per company (contacts.primary_at, migration 026; `leads`, the ids of those people). It
moves a PERSON, never a company: whether a company is picked, its kind and its place are decided by its
best person exactly as before (so a primary at a company nobody would pick, a resting or busy one, adds
nothing), and then its row leads with the best-ranked primary among the people the company could be
picked with: the company's people in ranking order, primaries first (each side keeping that order).
The task of a BD row is theirs (with their own score and reasons), and on a maintenance row, where
every due person has a task, the primaries' are first. A primary the rules leave out (archived, not
due, someone else's) leaves the best person in front. GET /api/bd/week orders a row's people now by
lead_first (primaries by score, then the rest by score, anyone marked not the right person last), and
bd-core.js leadFirst is the same rule, so marking someone primary mid-week re-leads the row at once.

THE WEEK HOLDS AT MOST 10 ROWS (#859, Hanz 2026-12-02). pick_weekly makes, in order:
    1. up to MAX_MAINTENANCE (3) due maintenance picks, the first of the ranking's maintenance tier
       (most overdue first, never followed up first). The ones beyond 3 are not picked: next week
       they are still due and still first in the same order, so they come then.
    2. BD for the room left (n_new + n_follow, which the settings keep at 10, minus the maintenance),
       shared by bd_split in the proportion n_new : n_follow with the new side rounded up: with the
       default 5 : 5, as even as the room allows, new taking the odd slot (6 due -> 3 + 4 new + 3
       follow-ups; 2 due -> 2 + 4 + 4; 12 due -> 3 + 4 + 3). When one side is short the OTHER side
       fills the gap (new first, then follow-ups, as the mock does), so the week reaches 10 whenever
       enough people are left; with too few it is simply shorter.
The BD picks keep the ranking's order (best first, equal scores by the tie key). That is the order a
batch's rows are inserted (task ids ascend: maintenance first, then BD best first). The Friday worker
(run_due) and an admin's run (build_batch, forced or not) build by these same rules. pick_next
("Give me another") never adds a maintenance follow-up. A maintenance task's score is the normal
priority score and its reasons start with why it is due (priority.maintenance_due_reason).

DATABASE (psycopg 3 connection with dict rows; every build runs in ONE transaction of its own, a
savepoint when the caller already has one; run_due builds each owner in its own, see there)
    load_owned(conn, owner, today) -> [contacts_summary row]   the owner's contacts, not archived
    load_facts(conn, owner, week_start, any_status) -> facts_by_id   ONE query per batch
    load_busy(conn, owner, week_start, any_status) -> (facts_by_id, company ids)   the same, with companies
    load_leads(conn, company_ids) -> {contact id}              their Primary contacts (#1015)
    rank_owned(conn, owner, day, week_start, any_status) -> [company Pick]   what the builds rank
    rank(conn, owner, today, facts_by_id=None) -> [Pick]
    build_batch(conn, owner, today, kind="friday", week_start=None, force=False, settings=None)
    another(conn, owner, today) -> dict                        one Give me another press (#1016)
    last_friday_week(conn, owner, up_to=None) -> date | None
    lock_lists(conn, contact_ids, today, task_ids=()) -> [owner id]   another writer of these lists
    run_due(conn, now=None, commit=False, failed=None) -> [result]   what the worker calls

WHOSE WEEK (the routes' owner rules: This Week's routes and the admin's run share them)
    week_owner(conn, owner_param, me) -> users dict    GET /api/bd/week's owner (404 when unknown)
    list_owner(conn, owner_param, me) -> users dict    the builds' owner: a salesperson, else 404
    monday_or_none(value) -> date | None               a week_start a caller sent

`owner` is a users row/dict with "id", or a bare id. `today` is a Central date (or "YYYY-MM-DD").
contacts_summary derives last_live_at, attempts_since_live ... as of the SQL bd_today(); when
`today` is not the connection's business date, these functions set it for their own transaction
only (set_config(..., true)) and put it back. A Friday build also sets bd.list_week, the Monday of
the list it builds, for its own transaction: an account's Start week (#866) has come when it is that
week or earlier (contacts_summary.maintenance_due, migration 011), so the list of the start week takes it.

THE FACTS (priority.py's second argument), loaded by load_facts in one query:
    Friday batch      has_open_task = the contact has an OPEN task in the TARGET week (any batch:
                      a Give me another batch of that week counts; the carry-over and a forced
                      replacement have already carried, moved or snoozed the older ones). api.js
                      runWeekly `skip`. A carried company is left out of the picks whole besides.
    Give me another   has_open_task = the contact has a task in THIS week in ANY state (open, done
                      snoozed or carried), so a press never repeats a name, or an OPEN task on a
                      LATER week's list (next week's Friday batch, built on Friday at 16:00, so a
                      press on Friday evening or the weekend never doubles a name). api.js
                      tenMore `skip`.
    Both, per company (#828): a company where anyone has such a task is left out of the BD picks
                      whole (load_busy). A due maintenance person keeps the per-person fact, so
                      each due person there still gets their own pin.
    No quote fact: last_quote_date is the contact's own column (see priority.py).

THE CARRY-OVER (#1012, spec #1009; GLOSSARY.md "Carried-over row"), done by build_batch(kind="friday")
BEFORE it picks. Only Done takes a row off for good, so every OPEN task of the owner in a batch of an
EARLIER week than the target week (Friday or Give me another) becomes "carried" (migration 024) and is
copied into the new batch as an open task whose carried_from_task_id is the old one, keeping its kind,
score and reasons (it is not scored again). The copies are the batch's first tasks, one row per company
(carry_rows: a maintenance row is one per week and company, else one per batch and company); a company
already holding a copy is only marked. pick_weekly then fills max(0, 10 - carried rows), carried
maintenance rows using up the MAX_MAINTENANCE places first, and never picks a carried company again.
A carried row comes back whatever the 3-day rest or the due date say. Done and snoozed tasks never carry.
A task carries only while its person is the owner's, their company is not archived (#1017: the company's
archive, companies.archived_at) and they were not moved away by a standing merge
(MERGED_AWAY_SQL: a company_merged event that moved them at or after the task was made, its loser still
marked merged_into); otherwise it is snoozed with snoozed_until = the target week's Monday, as before.
With force, the open copies already in the target week's Friday batches move to the new batch (same
ids, so their marks stay), and every other open task there is snoozed. Not-the-right-person marks
follow a copy through carried_from_task_id (company_facts.TASK_LINE_SQL); the build writes no event.
It happens when the batch is built (Friday 16:00 for next week), not on Monday.

Between the build and Monday (bd/routers/week.py): Done on an old carried row deletes its copy and marks
it done, Undo (reopen) of a done or snoozed last-week row carries it at once (carry_forward), and
Give me another pressed then carries its row too. From Monday a carried row answers 409.

RETURN WEEKS (#1107, spec #1106; GLOSSARY.md "Custom cadence", "Return week"). Custom cadence on This Week
takes a company's row off and names the week it comes back, one per company and list owner (bd.return_weeks,
migration 033; bd/return_weeks.py sets and clears it). build_batch(kind="friday"), after the carry-over and
before it picks, adds ONE row for every company on the owner's list whose return week is the week being
built (or an earlier one a missed build left behind) and that is not on that week's list already in any
state: right after the carried rows, counting toward the ten like them (the picks fill only what is left, and
a maintenance one uses one of the MAX_MAINTENANCE places), whatever the score, the 3-day rest or a
maintenance follow-up not being due say (return_pick ignores every exclusion but archived and not owned).
More than ten guaranteed and carried rows all come. The row leads with the best-ranked Primary contact, else
the best-ranked person; a company with due maintenance people is a maintenance row of them, one whose people
are all maintenance and none due leads with one of them; its first reason is CHOSE_REASON. Its tasks are
marked return_row, so a forced re-run moves an open one to the new batch as it moves carried copies. Every
return week of that week is then deleted: a company archived or merged away, or with nobody left on the
owner's list, gets no row and its return week is dropped with a history line (return_week_dropped).
Until its return week, the company is HELD: the Friday batch and Give me another leave it out of the picks
for that owner (rank_owned). The company's return week wins (Hanz, 2026-12-28, spec #1106's open question): a
next step or promised call someone there is due for sooner, even one saved after the date was chosen, does not
bring it back early (return_weeks.early_from is no longer read). Another owner's list is never touched.
place_return puts the row on a return week whose Friday batch is already built, at once.

THE BD HOLD-OFF (#995, spec #988; bd/hold_off.py). After a BD account's round's email of any kind, rank_owned lays
the day its hold-off ends over every BD person there (the priority fact held_off_until, priority.HELD_OFF), so the
Friday batch and Give me another leave the account out until that day: the email's day plus the emailed person's own
cadence, else the BD follow-up cadence. A Real conversation after the email ends it at once, and an email before the
account's restore day holds nothing off. It is read as of the first day the list is worked: a Friday batch as of the
Monday its week starts (an account whose hold-off ends that Monday is picked), Give me another as of today. It only
stops new picks: a carried row (#1012) and a return week's row (#1107, the salesperson's own choice) are not picks
and still come.

IDEMPOTENCY. One live Friday batch per owner and week: the unique index of
migrations/003_one_friday_batch.sql, plus a per-owner advisory lock so two builders take turns.
An existing batch (or a racing one) raises BatchExists, and the whole build rolls back.
"""
from __future__ import annotations

import contextlib
import datetime as _dt
import logging
from collections.abc import Iterator
from typing import Any

from . import appsettings, bizdate, company_facts, errors, hold_off, paging, priority, return_weeks, serialize

RUN_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
# The run builds NEXT week's list and its carry-over moves this week's open rows to it, so it may only
# run once this week's work is over: Friday, Saturday or Sunday (a Monday run would take the list away
# on the Monday it starts). the admin's settings accept only these.
ALLOWED_RUN_DAYS = ("friday", "saturday", "sunday")
DEFAULT_NEW = 5
DEFAULT_FOLLOW = 5
MAX_MAINTENANCE = 3       # due maintenance rows a week holds at most (#859); BDCore.MAX_MAINTENANCE
DEFAULT_RUN_DAY = "friday"
DEFAULT_RUN_HOUR = 16
ANOTHER_COUNT = 1         # companies one Give me another press adds (#1016; it added 10 before)
NEXT_DEFAULT = 10         # pick_next's n when none is given, as BDCore.pickNext's
log = logging.getLogger("bd.weekly")
_LOCK_KEY = 0x0BDC0003          # pg_advisory_xact_lock(_LOCK_KEY, hashtext(owner id))


class WeeklyError(Exception):
    """A weekly build that cannot happen (the routes answer 409)."""


class BatchExists(WeeklyError):
    def __init__(self, owner_id: Any, week_start: Any, batch_id: Any = None) -> None:
        self.owner_id, self.week_start, self.batch_id = owner_id, week_start, batch_id
        super().__init__("A Friday batch already exists for owner %s, week of %s." % (owner_id, week_start))


class NothingLeft(WeeklyError):
    def __init__(self, owner_id: Any, week_start: Any) -> None:
        self.owner_id, self.week_start = owner_id, week_start
        super().__init__("Everyone on your list is already covered this week.")


# ── pure rules ───────────────────────────────────────────────────────────────────────────────
def task_kind(contact: Any) -> str:
    """BDCore.taskKind: "maintenance" (a due maintenance contact), else "new" (never had a live
    talk) or "followup". Being unconfirmed does not change the kind (it adds +8 and a reason
    instead)."""
    c = contact or {}
    if c.get("category") == "maintenance" and priority._truthy(c.get("maintenance_due")):
        return "maintenance"
    return "followup" if priority._truthy(c.get("last_live_at")) else "new"


def facts_from_ids(ids: Any) -> dict:
    """{contact_id: {"has_open_task": True}} for a list of ids (api.js `skip`)."""
    return {int(i): {"has_open_task": True} for i in (ids or [])}


def _facts_for(facts_by_id: Any, cid: Any) -> dict:
    """The facts of one contact; has_open_task is always sent (the mock sends true or false)."""
    f = dict((facts_by_id or {}).get(cid) or {})
    f["has_open_task"] = bool(f.get("has_open_task"))
    return f


_FNV_OFFSET = 0x811C9DC5
_FNV_PRIME = 0x01000193
_U32 = 0xFFFFFFFF


def tie_hash(text: Any) -> int:
    """BDCore.tieHash: FNV-1a 32-bit over the UTF-8 bytes of `text`, then murmur3's final mix
    (fmix32: without it, ids that differ in their last digit land next to each other), as an
    unsigned 32-bit integer. Exactly reproducible; bd-core.js gives the same number."""
    h = _FNV_OFFSET
    for b in str(text).encode("utf-8"):
        h = ((h ^ b) * _FNV_PRIME) & _U32
    h ^= h >> 16
    h = (h * 0x85EBCA6B) & _U32
    h ^= h >> 13
    h = (h * 0xC2B2AE35) & _U32
    return h ^ (h >> 16)


def tie_key(week_start: Any, owner: Any, contact: Any) -> int:
    """BDCore.tieKey: where a BD contact goes among equal scores (Hanz, 2026-12-02: random among
    ties), tie_hash("<week_start ISO>:<owner id>:<item>"). The item is "co:<company id>" (so people
    tied at one company stay together, lower id first), else "p:<contact id>" for a contact with no
    company; the prefixes keep company 5000 and contact 5000 apart. `week_start` is a date or exactly
    "YYYY-MM-DD" (bizdate.parse_date: anything else, a timestamp included, is a ValueError), `owner` a
    users row, an id or None (""), `contact` a contacts row (a dict with "company_id" and/or "id")."""
    week = bizdate.parse_date(week_start).isoformat()
    who = "" if owner is None else str(_owner_id(owner))
    co = (contact or {}).get("company_id")
    item = "co:%s" % co if co is not None else "p:%s" % contact["id"]
    return tie_hash("%s:%s:%s" % (week, who, item))


def _rank_key(r: dict, week_start: Any, owner: Any) -> tuple:
    """BDCore.rankOrder: due maintenance first (never followed up before anyone followed up, whatever
    the start week; then the earliest follow-up date, "" = no date before any date, then id), then the
    rest by score descending, the week's tie key, and id."""
    if r["kind"] == "maintenance":
        due = priority._text(r["contact"].get("maintenance_due_date"))
        followed = 1 if priority._truthy(r["contact"].get("last_followup_at")) else 0
        return (1, followed, 0, str(due) if priority._truthy(due) else "", r["contact_id"])
    return (2, -r["score"], tie_key(week_start, owner, r["contact"]), "", r["contact_id"])


def rank_contacts(contacts: Any, facts_by_id: Any, today: Any, week_start: Any = None, owner: Any = None) -> list:
    """BDCore.rankContacts over contacts whose derived fields are already as of `today`: every
    contact that may be suggested, scored, in list order: due maintenance first (most overdue first),
    then everyone else by score, best first (equal scores: the tie key of `week_start`, `owner` and the
    company, then the lower id; no week_start: `today`'s week). A maintenance contact that is not due
    is left out; a due one's reasons start with why it is due."""
    week = bizdate.week_start(_day(today)) if week_start is None else week_start
    out = []
    for c in contacts or []:
        cid = c["id"]
        s = priority.score(c, _facts_for(facts_by_id, cid), today)
        if s["excluded"]:
            continue
        reasons = s["reasons"]
        kind = task_kind(c)
        if kind == "maintenance":
            reasons = [priority.maintenance_due_reason(c, today)] + reasons
        out.append({"contact_id": cid, "contact": c, "kind": kind, "score": s["score"],
                    "reason": priority.reason_text(reasons), "reasons": reasons})
    out.sort(key=lambda r: _rank_key(r, week, owner))
    return out


def bd_split(room: int, want_new: int, want_follow: int) -> tuple:
    """BDCore.bdSplit: how the `room` BD rows a week has left are shared between new and follow-up,
    in the proportion of the settings' want_new : want_follow, the new side rounded up (with the
    default 5 : 5 that is half each, new taking the odd one). Returns (new, follow-up)."""
    total = want_new + want_follow
    if room <= 0 or total <= 0:
        return 0, 0
    new = (room * want_new + total - 1) // total
    return new, room - new


def pick_weekly(ranked: list[dict], n_new: Any = None, n_follow: Any = None, carried: Any = 0,
                carried_maintenance: Any = 0) -> list:
    """BDCore.pickWeekly on an already ranked list: THE WEEK, at most n_new + n_follow rows (10).
    `carried` rows (#1012: last week's open rows, already on top of the batch) take places in it, so
    the picks fill only the room left, max(0, cap - carried): ten or more carried rows leave none.
    First the first MAX_MAINTENANCE due maintenance picks as ranked, less the `carried_maintenance`
    rows (most overdue first; the rest wait for a later week, still first in the same order), then BD
    for the room left, shared by bd_split (5 : 5 by default, new taking the odd slot), the short side
    filled from the other (new first), best first (equal scores in the ranking's order: the week's tie
    key). The ranking is already best first, so the picks are taken from it in its own order: the
    first take_new "new" and the first take_follow "followup"."""
    want_new = DEFAULT_NEW if n_new is None else int(n_new)
    want_follow = DEFAULT_FOLLOW if n_follow is None else int(n_follow)
    room = max(max(want_new + want_follow, 0) - int(carried or 0), 0)
    m_room = max(min(MAX_MAINTENANCE - int(carried_maintenance or 0), room), 0)
    pinned = [r for r in ranked if r["kind"] == "maintenance"][:m_room]
    want_new, want_follow = bd_split(room - len(pinned), want_new, want_follow)
    news = [r for r in ranked if r["kind"] == "new"]
    follows = [r for r in ranked if r["kind"] == "followup"]
    take_new = min(want_new, len(news))
    take_follow = min(want_follow, len(follows))
    room = want_new + want_follow - take_new - take_follow
    if room > 0 and take_new < len(news):
        a = min(room, len(news) - take_new)
        take_new += a
        room -= a
    if room > 0 and take_follow < len(follows):
        take_follow += min(room, len(follows) - take_follow)
    left = {"new": take_new, "followup": take_follow}
    picked = []
    for r in ranked:
        if left.get(r["kind"], 0) > 0:
            left[r["kind"]] -= 1
            picked.append(r)
    return pinned + picked


def pick_next(ranked: list[dict], n: Any = None) -> list:
    """BDCore.pickNext: the next n BD picks of the same ranking (default NEXT_DEFAULT); Give me another
    takes ANOTHER_COUNT, one (#1016). It never adds a maintenance follow-up (#859): those come only
    through the week's own build, at most MAX_MAINTENANCE a week, so one the cap held back waits for a
    later week."""
    return [r for r in ranked if r["kind"] != "maintenance"][:NEXT_DEFAULT if n is None else int(n)]


def _company_key(c: Any) -> Any:
    """The company a contact belongs to; a hand-built contact with none is a company of its own."""
    co = (c or {}).get("company_id")
    return co if co is not None else ("contact", c["id"])


def _score_of(p: Any) -> float:
    v = priority._js_number(p.get("score"))
    return float(v) if isinstance(v, (int, float)) and v == v else 0.0


def lead_first(people: Any, key: str = "id", *, due: bool = False) -> list:
    """BDCore.leadFirst (#1015): a This Week row's `people` in the order the row leads with them:
    Primary contacts (`primary`) first, best `score` first, then everyone else by `score`; anyone marked
    not the right person on the row (`not_right_person`) last, primary or not, so the row's Call never
    dials someone this week found is not the one. On a "Due now" maintenance row (`due`), after the
    primaries come the people the row is for (holding its task, `task_id`, or due now,
    `maintenance_due`), then the owner's other maintenance people there: a coworker who is not due never
    leads a due row on score alone. Equal scores go by `key` (the lower id first), as the build's tie
    key does inside one company. A new list; the input is untouched."""
    def order(p: Any) -> tuple:
        k = p.get(key)
        theirs = p.get("task_id") is not None or bool(p.get("maintenance_due"))
        return (bool(p.get("not_right_person")), not p.get("primary"), bool(due) and not theirs, -_score_of(p),
                (0, k) if isinstance(k, (int, float)) else (1, str(k)))
    return sorted(people or [], key=order)


def _primaries_first(rs: list, lead_ids: set) -> list:
    """A company's ranked people `rs` (Picks) with its Primary contacts (`lead_ids`) first, each side in
    the ranking's order: the best-ranked primary leads (#1015)."""
    return [r for r in rs if r["contact_id"] in lead_ids] + [r for r in rs if r["contact_id"] not in lead_ids]


def _company_pick(rs: list, key: Any, companies: dict, best: dict) -> dict:
    """A BD company's pick from its people `rs` (lead first): one person, with the company's kind
    (company_facts; a company missing from `companies` takes its `best` person's, so a Primary contact
    never changes a company's kind, nor so the Weekly 10's new / follow-up split) and the chip worded
    for the company."""
    r = rs[0]
    kind = company_facts.company_kind(companies[key]) if key in companies else best["kind"]
    reasons = company_facts.reason_words(r["reasons"], r["contact"], companies.get(key))
    best = dict(r, kind=kind, reasons=reasons, reason=priority.reason_text(reasons))
    return dict(best, company_id=key, members=[best])


def rank_companies(contacts: Any, facts_by_id: Any, companies: Any, today: Any, busy: Any = (),
                   week_start: Any = None, owner: Any = None, leads: Any = (), held_off: Any = None) -> list:
    """The company picks (#828), best first, as rank_contacts orders people: due maintenance companies
    first (in the order of their most overdue person), then the BD companies by their best person's
    score, then the tie key of (`week_start`, `owner`, the company), then that person's id. Each
    company is placed by its best person and picked with them, unless people it could be picked with
    are in `leads` (#1015, its Primary contacts): then with the best-ranked of them. A maintenance
    company's members are every due person there, the primaries first. `companies` is
    company_facts.load's {company_id: Facts} (a company missing from it is scored on its people's own
    facts and takes its best person's kind); `busy` the ids of companies already on the list being
    built (every BD person there is left out); `held_off` {company_id: date} the BD accounts held off after their
    round's email (#995, bd/hold_off.py): each BD person there gets the priority fact held_off_until, so the
    account is left out of new picks until that day."""
    companies = companies or {}
    busy = set(busy or ())
    held_off = held_off or {}
    lead_ids = set(leads or ())
    facts: dict = {}
    for c in contacts or []:
        key = _company_key(c)
        f = company_facts.score_facts(companies.get(key), task_kind(c))
        own = _facts_for(facts_by_id, c["id"])
        if task_kind(c) != "maintenance" and key in busy:
            own["has_open_task"] = True
        if task_kind(c) != "maintenance" and key in held_off:
            own["held_off_until"] = held_off[key]
        f.update(own)
        facts[c["id"]] = f
    # The ranking's two tiers never mix (due maintenance, the rest), so each company comes
    # first in the tier of its first person, in the ranking's order: its place. Its people of that tier,
    # in the ranking's order, are those it can be picked with.
    tier_of: dict = {}
    people_of: dict = {}
    order: list = []
    for r in rank_contacts(contacts, facts, today, week_start, owner):
        key = _company_key(r["contact"])
        tier = 1 if r["kind"] == "maintenance" else 2
        if key not in tier_of:
            tier_of[key] = tier
            people_of[key] = []
            order.append(key)
        if tier_of[key] == tier:
            people_of[key].append(r)
    out: list = []
    for key in order:
        best = people_of[key][0]
        rs = _primaries_first(people_of[key], lead_ids)
        if tier_of[key] == 1:                # due maintenance: every due person a task, grouped
            out.append(dict(rs[0], company_id=key, members=rs))
        else:                                # a BD company: one person
            out.append(_company_pick(rs, key, companies, best))
    return out


def members(picks: list[dict]) -> list:
    """The person Picks of company picks, in order: the tasks a build inserts."""
    return [m for p in picks for m in p.get("members", [p])]


def weekly_settings(settings: Any) -> dict:
    """The `weekly` Settings with the defaults filled in: new_count, followup_count, run_day,
    run_hour, enabled."""
    w = dict((settings or {}).get("weekly") or {})
    return {
        "new_count": DEFAULT_NEW if w.get("new_count") is None else int(w["new_count"]),
        "followup_count": DEFAULT_FOLLOW if w.get("followup_count") is None else int(w["followup_count"]),
        "run_day": str(w.get("run_day") or DEFAULT_RUN_DAY).lower(),
        "run_hour": DEFAULT_RUN_HOUR if w.get("run_hour") is None else int(w["run_hour"]),
        "enabled": True if w.get("enabled") is None else bool(w["enabled"]),
    }


def run_moment(day: Any, run_day: str = DEFAULT_RUN_DAY, run_hour: Any = DEFAULT_RUN_HOUR) -> _dt.datetime:
    """The aware Central moment of the weekly run in the Monday-Sunday week `day` falls in."""
    if run_day not in ALLOWED_RUN_DAYS:
        raise ValueError("run_day must be one of %s" % ", ".join(ALLOWED_RUN_DAYS))
    if not 0 <= int(run_hour) <= 23:
        raise ValueError("run_hour must be 0-23")
    when = bizdate.add_days(bizdate.week_start(day), RUN_DAYS.index(run_day))
    # The run day never holds a DST change at that hour in America/Chicago (they happen on Sunday
    # at 02:00), so the wall-clock time is unambiguous; fold=0 picks the first if it ever were.
    return _dt.datetime.combine(when, _dt.time(int(run_hour), 0)).replace(tzinfo=bizdate.BIZ_TZ, fold=0)


def should_run(now: Any, last_run_week: Any, run_day: str = DEFAULT_RUN_DAY, run_hour: Any = DEFAULT_RUN_HOUR,
               enabled: bool = True) -> _dt.date | None:
    """The Monday of the week to build a Friday batch for, or None.

    Due once the run moment of the current Central week has passed (Friday 16:00 by default; a
    naive `now` is Central wall-clock time), for NEXT week, and only while that week has no live
    Friday batch yet: `last_run_week` is the latest week_start of the owner's live Friday
    batches up to that Monday (None: never). So Friday 15:59 is not due, 16:00 is, and a worker
    that was down on Friday catches up on Saturday or Sunday. On Monday a new week begins and its
    run moment is ahead again: a batch missed over a whole weekend is not built by the worker
    (an admin builds it with POST /api/bd/admin/weekly/run and week_start = this Monday)."""
    if not enabled:
        return None
    moment = bizdate.parse_ts(now).astimezone(bizdate.BIZ_TZ)
    due = run_moment(moment.date(), run_day, run_hour)
    if moment < due:
        return None
    target = bizdate.add_days(bizdate.week_start(moment.date()), 7)
    if last_run_week is not None and bizdate.parse_date(last_run_week) >= target:
        return None
    return target


# ── database helpers ─────────────────────────────────────────────────────────────────────────
def _owner_id(owner: Any) -> int:
    return int(owner["id"] if isinstance(owner, dict) else owner)


def _day(today: Any) -> _dt.date:
    if today is None:
        raise ValueError("today is required (a Central date)")
    if isinstance(today, _dt.datetime):
        return bizdate.parse_ts(today).astimezone(bizdate.BIZ_TZ).date()     # its Central date, whatever zone
    return bizdate.parse_date(today if isinstance(today, _dt.date) else str(today)[:10])


@contextlib.contextmanager
def _transaction(conn: Any, today: Any, list_week: Any = None) -> Iterator[None]:
    """One transaction (a savepoint inside the caller's) in which bd_today() is `today` (None: left
    as it is) and, when given, bd_list_week() is `list_week`: the Monday of the list being built or
    read, so an account whose Start week (#866) is that week is due on it (migration 011)."""
    with conn.transaction():
        row = conn.execute("select bd_today() as d, current_setting('bd.today', true) as raw,"
                           " current_setting('bd.list_week', true) as week").fetchone()
        moved = today is not None and row["d"] != today
        if moved:
            conn.execute("select set_config('bd.today', %s, true)", (today.isoformat(),))
        if list_week is not None:
            conn.execute("select set_config('bd.list_week', %s, true)", (bizdate.parse_date(list_week).isoformat(),))
        yield
        if moved:
            conn.execute("select set_config('bd.today', %s, true)", (row["raw"] or "",))
        if list_week is not None:
            conn.execute("select set_config('bd.list_week', %s, true)", (row["week"] or "",))


def _lock_owner(conn: Any, owner_id: Any) -> None:
    """Builders of one owner's list take turns until their transaction ends."""
    conn.execute("select pg_advisory_xact_lock(%s, hashtext(%s))", (_LOCK_KEY, str(owner_id)))


def lock_lists(conn: Any, contact_ids: Any, today: Any, task_ids: Any = (), owner_ids: Any = ()) -> list:
    """For a writer of people's tasks outside the builds (a company move and its Undo,
    bd/routers/accounts.py): takes the builds' per-owner lock of every list these people's tasks may
    be on, lowest owner id first, until the transaction ends. Those are the people's owners (a build
    picks only its owner's people), the owners of lists holding an open task of theirs this week or
    later, the owners of lists holding `task_ids`, and `owner_ids` (a return week's list, #1108, even
    with nobody of theirs left there). Take it before changing a person or a task: a build takes it
    before its carry-over changes tasks, and reads the people after it. Returns the ids."""
    rows = conn.execute(
        "select owner_id from contacts where id = any(%(c)s) and owner_id is not null"
        " union select b.owner_id from tasks t join task_batches b on b.id = t.batch_id"
        " where (t.contact_id = any(%(c)s) and t.status = 'open' and b.week_start >= %(ws)s) or t.id = any(%(t)s)",
        {"c": list(contact_ids), "t": list(task_ids), "ws": bizdate.week_start(_day(today))}).fetchall()
    owners = sorted({int(r["owner_id"]) for r in rows} | {int(o) for o in owner_ids})
    for owner_id in owners:
        _lock_owner(conn, owner_id)
    return owners


def load_owned(conn: Any, owner: Any, today: Any) -> list:
    """Every contact the owner owns, at an account not archived (the view's archived_at is the company's,
    #1017), as contacts_summary rows as of `today`
    (api.js ownedBy). Call inside _transaction, or through rank()."""
    return conn.execute(
        "select * from contacts_summary where owner_id = %s and archived_at is null order by id",
        (_owner_id(owner),)).fetchall()


def load_facts(conn: Any, owner: Any, week_start: Any, any_status: bool) -> dict:
    """The facts of every contact on the owner's lists for the week starting `week_start`, in one
    query: {contact_id: {"has_open_task": True}}. any_status=False counts OPEN tasks only (the
    Friday batch); True counts every task of that week, plus every OPEN task on a later week's
    list (Give me another)."""
    return load_busy(conn, owner, week_start, any_status)[0]


def load_busy(conn: Any, owner: Any, week_start: Any, any_status: bool) -> tuple:
    """load_facts, and the ids of the companies those people are at now, in one query:
    (facts_by_id, {company_id}). rank_companies leaves a busy company out of the BD picks whole."""
    rows = conn.execute(
        "select distinct t.contact_id, c.company_id from tasks t join task_batches b on b.id = t.batch_id"
        " join contacts c on c.id = t.contact_id"
        " where b.owner_id = %(owner)s and ((b.week_start = %(ws)s and (%(any)s or t.status = 'open'))"
        " or (%(any)s and b.week_start > %(ws)s and t.status = 'open'))",
        {"owner": _owner_id(owner), "ws": bizdate.parse_date(week_start), "any": bool(any_status)}).fetchall()
    return facts_from_ids(r["contact_id"] for r in rows), {r["company_id"] for r in rows}


def load_leads(conn: Any, company_ids: Any) -> set:
    """The ids of every Primary contact (#1015, contacts.primary_at, migration 026) at the companies
    among `company_ids`. A company change clears the flag, so a primary always belongs to the company
    they are at."""
    ids = sorted({i for i in company_ids or () if i is not None})
    rows = conn.execute("select id from contacts where company_id = any(%s) and primary_at is not null"
                        " order by id", (ids,)).fetchall()
    return {r["id"] for r in rows}


def rank_owned(conn: Any, owner: Any, day: _dt.date, week_start: Any, any_status: bool) -> list:
    """rank_companies over the owner's people as of `day` (call inside _transaction), with the facts
    of the list for the week starting `week_start` (load_busy), their companies' facts and their
    companies' Primary contacts (load_leads, #1015: who each company's row leads with). Ties go
    by that week's and owner's tie key, so every build of one week agrees."""
    people = load_owned(conn, owner, day)
    facts, busy = load_busy(conn, owner, week_start, any_status)
    company_ids = {p["company_id"] for p in people}
    companies = company_facts.load(conn, company_ids)
    leads = load_leads(conn, company_ids)
    held = load_held(conn, owner, week_start)
    # Emailed BD accounts (#995), as of the first day this list is worked: a Friday batch's Monday, else `day`.
    held_off = hold_off.load(conn, company_ids, max(day, bizdate.parse_date(week_start)))
    return [p for p in rank_companies(people, facts, companies, day, busy, week_start, owner, leads, held_off)
            if p["company_id"] not in held]


def load_held(conn: Any, owner: Any, week_start: Any) -> set:
    """The companies the owner's list for the week starting `week_start` leaves out of its picks (#1107,
    RETURN WEEKS above): a return week after that week. The return week wins, so an early_from left from the
    earlier rule counts for nothing."""
    ws = bizdate.parse_date(week_start)
    return {r["company_id"] for r in conn.execute(
        "select company_id from return_weeks where owner_id = %s and week_start > %s",
        (_owner_id(owner), ws)).fetchall()}


CHOSE_REASON = "You chose this week"


def return_pick(people: Any, company: Any, today: Any, week_start: Any = None, owner: Any = None,
                leads: Any = ()) -> dict | None:
    """A return week's guaranteed row (#1107) from the owner's `people` at one company (contacts_summary rows
    as of `today`, archived ones already left out), as a company Pick; None when there is nobody. Every
    exclusion is ignored (the 3-day rest, a maintenance follow-up not being due, already on a list): each
    person is scored as the builds score them (`company` is the company's Facts) and ranked as rank_contacts
    ranks. A company with due maintenance people is a maintenance row of every one of them, its Primary
    contacts first; else its BD people give one person, the best-ranked Primary contact or the best-ranked
    person, with the company's kind; else (maintenance people, none due) the best-ranked of them, as a
    maintenance row. Each task's reasons start with CHOSE_REASON."""
    people = list(people or [])
    if not people:
        return None
    week = bizdate.week_start(_day(today)) if week_start is None else week_start
    lead_ids = set(leads or ())
    scored = []
    for c in people:
        kind = task_kind(c)
        f = company_facts.score_facts(company, kind)
        f["has_open_task"] = False
        s = priority.score(c, f, today)
        reasons = s["reasons"]
        if kind == "maintenance":
            reasons = [priority.maintenance_due_reason(c, today)] + reasons
        scored.append({"contact_id": c["id"], "contact": c, "kind": kind, "score": s["score"],
                       "reason": priority.reason_text(reasons), "reasons": reasons})
    scored.sort(key=lambda r: _rank_key(r, week, owner))

    def chose(r: dict, kind: str | None = None) -> dict:
        reasons = [CHOSE_REASON] + [x for x in r["reasons"] if x != CHOSE_REASON]
        return dict(r, kind=kind or r["kind"], reasons=reasons, reason=priority.reason_text(reasons))

    key = _company_key(people[0])
    due = [r for r in scored if r["kind"] == "maintenance"]
    if due:
        rs = [chose(r) for r in _primaries_first(due, lead_ids)]
        return dict(rs[0], company_id=key, members=rs)
    bd = [r for r in scored if r["contact"].get("category") != "maintenance"]
    if bd:
        pick = _company_pick(_primaries_first(bd, lead_ids), key, {key: company} if company else {}, bd[0])
        first = chose(pick)
        return dict(first, company_id=key, members=[first])
    first = chose(_primaries_first(scored, lead_ids)[0], "maintenance")
    return dict(first, company_id=key, members=[first])


def rank(conn: Any, owner: Any, today: Any, facts_by_id: Any = None) -> list:
    """rank_contacts over the owner's contacts as of `today` (ties: `today`'s week, this owner)."""
    day = _day(today)
    with _transaction(conn, day):
        rows = load_owned(conn, owner, day)
    return rank_contacts(rows, facts_by_id, day, bizdate.week_start(day), owner)


def _insert_tasks(conn: Any, batch_id: Any, picks: list[dict], return_row: bool = False) -> list:
    """The picks' tasks on batch `batch_id`, in pick order (`return_row`: a return week's guaranteed row,
    #1107). Returns their ids, in that order."""
    if not picks:
        return []
    ids = []
    with conn.cursor() as cur:
        cur.executemany(
            "insert into tasks (batch_id, contact_id, kind, reason, reasons, score, return_row)"
            " values (%s, %s, %s, %s, %s, %s, %s) returning id",
            [(batch_id, p["contact_id"], p["kind"], p["reason"], list(p["reasons"]), p["score"], bool(return_row))
             for p in picks],
            returning=True)
        while True:
            ids.append(cur.fetchone()["id"])
            if not cur.nextset():
                break
    return ids


def _new_batch(conn: Any, owner_id: Any, week_start: Any, kind: str) -> int:
    return conn.execute("insert into task_batches (owner_id, week_start, kind) values (%s, %s, %s) returning id",
                        (owner_id, week_start, kind)).fetchone()["id"]


def last_friday_week(conn: Any, owner: Any, up_to: Any = None) -> Any:
    """The latest week_start of the owner's live (not replaced) Friday batches, on or before
    `up_to` when given; None when there is none."""
    row = conn.execute(
        "select max(week_start) as w from task_batches where owner_id = %s and kind = 'friday'"
        " and replaced_at is null and (%s::date is null or week_start <= %s::date)",
        (_owner_id(owner), up_to, up_to)).fetchone()
    return row["w"]


# ── carry-over (#1012) ────────────────────────────────────────────────────────────────────────
# A task's person was moved to another account by a merge that still stands (its account is still marked
# merged), made on or after the task was: its row is "merged away" and does not carry (spec #1009 decided
# 5). The merge event lists the people it moved (data->'contacts'); its account id is compared as TEXT,
# so no event's data is ever cast. Over tasks `t`.
MERGED_AWAY_SQL = (
    "exists (select 1 from events e join companies m on m.id::text = e.data->>'company_id'"
    " where e.kind = 'company_merged' and m.merged_into is not null and e.at >= t.created_at"
    " and e.data->'contacts' @> to_jsonb(t.contact_id))")

# Every task that may carry, with what decides whether it does: its week, its person's company now (every
# person has one: contacts.company_id is not null), and whether the row's owner still owns that person
# (not merged away, at a live account that is not archived: an archive is the company's, #1017).
_CARRY_SELECT = (
    "select t.*, b.week_start, c.company_id,"
    " (c.owner_id = b.owner_id and co.archived_at is null and co.merged_into is null"
    "  and not " + MERGED_AWAY_SQL + ") as qualifies"
    " from tasks t join task_batches b on b.id = t.batch_id join contacts c on c.id = t.contact_id"
    " join companies co on co.id = c.company_id")


def _carry_key(t: Any) -> Any:
    """The company a task's row is for: its person's company now, as rank_companies keys a company pick."""
    return t["company_id"]


def carry_rows(tasks: Any) -> list:
    """`tasks` (_CARRY_SELECT rows, in id order) as rows, in the order of each row's first task: a
    maintenance task's row is its company's maintenance group of that week, any other task's its batch
    and company (bd/routers/week.py _row_key, across weeks)."""
    rows: dict = {}
    for t in tasks:
        place = ("due", t["week_start"]) if t["kind"] == "maintenance" else (t["batch_id"],)
        rows.setdefault(place + (_carry_key(t),), []).append(t)
    return list(rows.values())


def _copy_tasks(conn: Any, batch_id: Any, tasks: list) -> list:
    """Copies of `tasks` on batch `batch_id`, in their order: same person, kind, reason, reasons and
    score, carried_from_task_id the old task. Returns the new ids."""
    return [conn.execute(
        "insert into tasks (batch_id, contact_id, kind, reason, reasons, score, carried_from_task_id)"
        " values (%s, %s, %s, %s, %s, %s, %s) returning id",
        (batch_id, t["contact_id"], t["kind"], t["reason"], list(t["reasons"] or []), t["score"], t["id"])
    ).fetchone()["id"] for t in tasks]


def _carry(conn: Any, rows: list, batch_id: Any, taken: set) -> dict:
    """Carry `rows` (carry_rows) to batch `batch_id`, in order. A row carries the tasks whose person
    still qualifies (_CARRY_SELECT); with none it does not carry. A carried row is marked `carried` and
    copied on top of the batch, unless its company is in `taken` (already on that list: then it is only
    marked, as it is there already). Returns {"rows": [carried rows' tasks], "marked": [task ids marked
    carried], "snooze": [task ids of rows that do not carry, and of the tasks a row leaves behind],
    "copies": [new task ids]}; `taken` gains the carried companies."""
    out: dict = {"rows": [], "marked": [], "snooze": [], "copies": []}
    for row in rows:
        keep = [t for t in row if t["qualifies"]]
        out["snooze"] += [t["id"] for t in row if not t["qualifies"]]
        if not keep:
            continue
        out["marked"] += [t["id"] for t in keep]
        conn.execute("update tasks set status = 'carried', done_at = null, done_by = null, snoozed_until = null,"
                     " snooze_reason = null, closed_by_archive = false where id = any(%s)", ([t["id"] for t in keep],))
        key = _carry_key(keep[0])
        if key in taken:
            continue
        taken.add(key)
        out["rows"].append(keep)
        out["copies"] += _copy_tasks(conn, batch_id, keep)
    return out


def next_list_companies(conn: Any, owner: Any, week_start: Any) -> set:
    """The companies with anyone, in any state, on the owner's lists of the week after the one starting
    `week_start` (next week's Friday batch exists from Friday 16:00)."""
    return {r["company_id"] for r in conn.execute(
        "select distinct c.company_id from tasks t join task_batches b on b.id = t.batch_id"
        " join contacts c on c.id = t.contact_id where b.owner_id = %s and b.week_start = %s",
        (_owner_id(owner), bizdate.add_days(bizdate.parse_date(week_start), 7))).fetchall()}


def live_friday(conn: Any, owner: Any, week_start: Any) -> Any:
    """The id of the owner's live Friday batch of the week starting `week_start`, or None."""
    row = conn.execute("select id from task_batches where owner_id = %s and week_start = %s and kind = 'friday'"
                       " and replaced_at is null", (_owner_id(owner), bizdate.parse_date(week_start))).fetchone()
    return row["id"] if row else None


def carry_forward(conn: Any, owner: Any, week_start: Any, task_ids: Any) -> list:
    """After the build (#1012, decided 9): a row of the week starting `week_start` that becomes open
    once next week's live Friday batch exists (Undo on a row that was Done or taken off with Custom cadence, a Give
    me another press on Friday evening or the weekend) goes straight to the top of that batch, carried.
    `task_ids` are the row's tasks (open or about to be). Call inside a transaction, after locking the
    owner's lists (_lock_owner) and before anything else locks a task. Returns the ids of the tasks
    marked carried ([] when there is no such batch, or the row does not qualify: then it is left as it
    is, and the next build snoozes it). A row whose company is on that list already in any state is
    marked carried and gets no copy."""
    nxt = bizdate.add_days(bizdate.parse_date(week_start), 7)
    batch = live_friday(conn, owner, nxt)
    if batch is None or not task_ids:
        return []
    tasks = conn.execute(_CARRY_SELECT + " where t.id = any(%s) order by t.id for update of t",
                         (list(task_ids),)).fetchall()
    return _carry(conn, carry_rows(tasks), batch, next_list_companies(conn, owner, week_start))["marked"]


def carry_reopened(conn: Any, task_ids: Any, today: Any) -> list:
    """Tasks a writer outside This Week's buttons has just reopened (a company restored,
    bd/routers/account_archive.py): those on `today`'s week go to next week's list as carry_forward puts them,
    once its Friday batch is built, so none stays open on a week nobody looks at (#1012, decided 9).
    Call after taking the owners' list locks (lock_lists). Returns the ids marked carried. (A company
    move's Undo does not use it: its two minutes leave next week's list as built.)"""
    ws = bizdate.week_start(_day(today))
    rows = conn.execute("select t.id, b.owner_id from tasks t join task_batches b on b.id = t.batch_id"
                        " where t.id = any(%s) and t.status = 'open' and b.week_start = %s order by t.id",
                        (list(task_ids or []), ws)).fetchall()
    by_owner: dict = {}
    for r in rows:
        by_owner.setdefault(r["owner_id"], []).append(r["id"])
    out: list = []
    for owner_id in sorted(by_owner):
        out += carry_forward(conn, owner_id, ws, by_owner[owner_id])
    return out


# ── the builds ───────────────────────────────────────────────────────────────────────────────
def build_batch(conn: Any, owner: Any, today: Any, kind: str = "friday", week_start: Any = None,
                force: bool = False, settings: Any = None) -> dict:
    """Build a batch (api.js runWeekly for "friday"; "ten_more" is one Give me another press, another).

    friday: for the week starting `week_start` (default: the Monday after `today`'s week), scored
    as of `today`. Raises BatchExists when that week already has a live Friday batch, unless
    `force` (then that batch is marked replaced). The carry-over runs first (#1012, THE CARRY-OVER
    above), then the room it leaves is picked by pick_weekly over the owner's company picks
    (rank_companies), carried companies left out: at most 10 rows in all, up to 3 maintenance rows
    (carried ones included) with a task for each due person there, then the BD companies, one person
    each, shared by settings.weekly (new_count / followup_count). A batch with no tasks is still created
    when nobody is left (tasks_created 0), as the mock does.

    Returns {"batch": BATCH_SELECT row (serialize.task_batch makes the TaskBatch), "picks": [Pick]
    (the rows picked fresh, one per task, in task order, after the carried ones), "tasks_created": int
    (every task of the batch, carried ones included), "carried": int (its carried tasks), "snoozed": int
    (tasks the build took off), "replaced": [batch ids]}."""
    if kind == "ten_more":
        return another(conn, owner, today)
    if kind != "friday":
        raise ValueError("kind must be friday or ten_more")
    owner_id = _owner_id(owner)
    day = _day(today)
    ws = bizdate.add_days(bizdate.week_start(day), 7) if week_start is None else bizdate.parse_date(week_start)
    if ws.weekday() != 0:
        raise ValueError("week_start must be a Monday")
    with _transaction(conn, day, ws):
        _lock_owner(conn, owner_id)
        if settings is None:
            settings = appsettings.load(conn)
        w = weekly_settings(settings)
        fridays = conn.execute(
            "select id, replaced_at from task_batches where owner_id = %s and week_start = %s"
            " and kind = 'friday' order by id for update", (owner_id, ws)).fetchall()
        old = [r["id"] for r in fridays if r["replaced_at"] is None]
        if old and not force:
            raise BatchExists(owner_id, ws, old[-1])
        if old:
            conn.execute("update task_batches set replaced_at = bd_now() where id = any(%s)", (old,))
        from psycopg.errors import UniqueViolation

        try:
            with conn.transaction():
                batch_id = _new_batch(conn, owner_id, ws, "friday")
        except UniqueViolation as exc:
            raise BatchExists(owner_id, ws) from exc
        # What carries: the owner's open rows on earlier weeks' lists (Friday and Give me another), and
        # with force the open carried rows of this week's Friday batches (the one being replaced, and
        # one replaced earlier), which move to the new batch as they are.
        # A return week's guaranteed row (#1107) moves with them, so a forced re-run keeps it.
        cands = conn.execute(
            _CARRY_SELECT + " where b.owner_id = %(owner)s and t.status = 'open' and (b.week_start < %(ws)s"
            " or (b.id = any(%(all)s) and (t.carried_from_task_id is not null or t.return_row)))"
            " order by t.id for update of t",
            {"owner": owner_id, "ws": ws, "all": [r["id"] for r in fridays]}).fetchall()
        taken: set = set()
        moved_rows = [[t for t in row if t["qualifies"]] for row in carry_rows(
            [t for t in cands if t["week_start"] == ws])]
        moved_rows = [row for row in moved_rows if row]
        moved = [t["id"] for row in moved_rows for t in row]
        if moved:
            conn.execute("update tasks set batch_id = %s where id = any(%s)", (batch_id, moved))
        taken.update(_carry_key(row[0]) for row in moved_rows)
        carried = _carry(conn, carry_rows([t for t in cands if t["week_start"] < ws]), batch_id, taken)
        # What does not carry closes as before: the rows that do not qualify, and with force every other
        # open task of this week's Friday batches (the fresh picks of the one being replaced).
        snoozed = conn.execute(
            "update tasks t set status = 'snoozed', snoozed_until = %(ws)s from task_batches b"
            " where b.id = t.batch_id and t.status = 'open' and (t.id = any(%(off)s)"
            " or (b.id = any(%(all)s) and b.id <> %(new)s))",
            {"ws": ws, "off": carried["snooze"], "all": [r["id"] for r in fridays], "new": batch_id}).rowcount
        rows = moved_rows + carried["rows"]
        n_maint = sum(1 for row in rows if row[0]["kind"] == "maintenance")
        # The return weeks of this week (#1107): right after the carried rows, counting toward the ten.
        back = _returns_due(conn, owner_id, day, ws, taken)
        back_tasks = members(back)
        _insert_tasks(conn, batch_id, back_tasks, return_row=True)
        taken.update(p["company_id"] for p in back)
        n_maint += sum(1 for p in back if p["kind"] == "maintenance")
        ranked = [p for p in rank_owned(conn, owner_id, day, ws, any_status=False) if p["company_id"] not in taken]
        picks = members(pick_weekly(ranked, w["new_count"], w["followup_count"], len(rows) + len(back), n_maint))
        _insert_tasks(conn, batch_id, picks)
        batch = conn.execute(serialize.BATCH_SELECT + " where b.id = %s", (batch_id,)).fetchone()
    n_carried = len(moved) + len(carried["copies"])
    return {"batch": batch, "picks": picks, "tasks_created": n_carried + len(back_tasks) + len(picks),
            "carried": n_carried, "returned": len(back), "snoozed": snoozed, "replaced": old}


def list_companies(conn: Any, owner: Any, week_start: Any) -> set:
    """The companies with anyone, in any state, on the owner's live lists of the week starting `week_start`
    (a Friday batch a forced re-run replaced is not one)."""
    return {r["company_id"] for r in conn.execute(
        "select distinct c.company_id from tasks t join task_batches b on b.id = t.batch_id"
        " join contacts c on c.id = t.contact_id where b.owner_id = %s and b.week_start = %s"
        " and b.replaced_at is null", (_owner_id(owner), bizdate.parse_date(week_start))).fetchall()}


def _return_people(conn: Any, owner_id: Any, company_ids: Any) -> tuple:
    """The owner's people at `company_ids` as of the transaction's bd_today() (load_owned: not archived), their
    companies' Facts and Primary contacts: ({company_id: [row]}, {company_id: Facts}, {contact id})."""
    ids = sorted(set(company_ids))
    by_company: dict = {}
    for p in conn.execute("select * from contacts_summary where owner_id = %s and archived_at is null"
                          " and company_id = any(%s) order by id", (owner_id, ids)).fetchall():
        by_company.setdefault(p["company_id"], []).append(p)
    return by_company, company_facts.load(conn, ids), load_leads(conn, ids)


NOBODY_LEFT = "nobody there is on the list now"


def _returns_due(conn: Any, owner_id: Any, day: Any, ws: Any, taken: set) -> list:
    """The guaranteed rows of the owner's return weeks on or before `ws` (RETURN WEEKS above), as company
    Picks, in return week then company order; every one of those return weeks is deleted. A company in
    `taken` or already on that week's live lists gets no second row. Call inside build_batch's transaction."""
    due = conn.execute(
        "select rw.*, co.archived_at, co.merged_into from return_weeks rw join companies co on co.id = rw.company_id"
        " where rw.owner_id = %s and rw.week_start <= %s order by rw.week_start, rw.company_id for update of rw",
        (owner_id, ws)).fetchall()
    if not due:
        return []
    on_list = set(taken) | list_companies(conn, owner_id, ws)
    people, facts, leads = _return_people(conn, owner_id, [r["company_id"] for r in due])
    out: list = []
    for rw in due:
        co = rw["company_id"]
        if rw["archived_at"] is not None or rw["merged_into"] is not None:
            return_weeks.drop(conn, rw, "the company is archived" if rw["archived_at"] is not None
                              else "the company was merged into another")
            continue
        return_weeks.delete(conn, co, owner_id)
        if co in on_list:
            continue
        pick = return_pick(people.get(co), facts.get(co), day, ws, owner_id, leads)
        if pick is None:
            return_weeks.drop(conn, rw, NOBODY_LEFT)
            continue
        on_list.add(co)
        out.append(pick)
    return out


def place_return(conn: Any, owner: Any, company_id: Any, week_start: Any, today: Any) -> list | None:
    """A return week whose Friday batch is already built (#1107, between the build and Monday): the company's
    guaranteed row goes on that batch at once, after what is there. None when the week has no live Friday
    batch (the build will place it); [] when the company is on that week's lists already in any state, or
    nobody there is on the owner's list (then its return week is dropped with a history line, as the build
    does); else the new task ids. Every answer but None has used the return week up: the caller deletes it.
    Call under the owner's list lock."""
    owner_id = _owner_id(owner)
    ws = bizdate.parse_date(week_start)
    batch = live_friday(conn, owner_id, ws)
    if batch is None:
        return None
    if company_id in list_companies(conn, owner_id, ws):
        return []
    day = _day(today)
    with _transaction(conn, day, ws):
        people, facts, leads = _return_people(conn, owner_id, [company_id])
        pick = return_pick(people.get(company_id), facts.get(company_id), day, ws, owner_id, leads)
        if pick is None:
            rw = return_weeks.current(conn, company_id, owner_id)
            if rw is not None:
                return_weeks.drop(conn, rw, NOBODY_LEFT)
            return []
        return _insert_tasks(conn, batch, members([pick]), return_row=True)


def another_batch(conn: Any, owner_id: Any, week_start: Any) -> int:
    """The id of the owner's ONE Give me another batch of the week starting `week_start` (#1016), made
    on the week's first press. A week that already holds several (the old ten-at-once button made one a
    press, until #1016) uses the latest. Call under the owner's list lock (_lock_owner), so two
    presses never make two."""
    row = conn.execute("select max(id) as id from task_batches where owner_id = %s and week_start = %s"
                       " and kind = 'ten_more'", (owner_id, bizdate.parse_date(week_start))).fetchone()
    return row["id"] if row and row["id"] is not None else _new_batch(conn, owner_id, week_start, "ten_more")


def another(conn: Any, owner: Any, today: Any) -> dict:
    """Give me another (#1016, spec #1009 P4): ONE more company for `today`'s week, the next BD COMPANY of
    the ranking (by score, ties in this week's random order, the one the Friday build used;
    rank_companies; never a due maintenance company, #859), added to the week's one Give me another
    batch (another_batch; task_batches.kind stays 'ten_more'). Ten presses on one day add the ten the old
    ten-at-once button added, in its order. It leaves out any company with someone on this week's lists
    in any state or still open on a later week's list (next week's Friday batch exists from Friday
    16:00), and any company where anyone was tried in the last 3 days. Raises NothingLeft when nobody is
    left. Once next week's Friday batch is built (Friday evening, the weekend), the new row goes straight
    to its top, carried (#1012, decided 9: carry_forward), and every company on next week's list in any
    state is left out. It never touches the Friday batch, so "N of 10 done" never moves. Returns the
    build_batch shape plus `task_ids`, the ids of the tasks it added (one), in pick order."""
    owner_id = _owner_id(owner)
    day = _day(today)
    ws = bizdate.week_start(day)
    with _transaction(conn, day):
        _lock_owner(conn, owner_id)
        # After the build its row goes to next week's list, so a company on that list in any state (a row
        # marked Done there too) is left out: it would be marked carried with no copy and vanish.
        built = live_friday(conn, owner_id, bizdate.add_days(ws, 7)) is not None
        taken = next_list_companies(conn, owner_id, ws) if built else set()
        picks = members(pick_next([p for p in rank_owned(conn, owner_id, day, ws, any_status=True)
                                   if p["company_id"] not in taken], ANOTHER_COUNT))
        if not picks:
            raise NothingLeft(owner_id, ws)
        batch_id = another_batch(conn, owner_id, ws)
        task_ids = _insert_tasks(conn, batch_id, picks)
        carried = carry_forward(conn, owner_id, ws, task_ids)
        batch = conn.execute(serialize.BATCH_SELECT + " where b.id = %s", (batch_id,)).fetchone()
    return {"batch": batch, "picks": picks, "tasks_created": len(picks), "carried": len(carried), "snoozed": 0,
            "replaced": [], "task_ids": task_ids}


def run_due(conn: Any, now: Any = None, commit: bool = False, failed: list | None = None) -> list:
    """The background worker's one call: for every active salesperson whose Friday batch is due
    (should_run, with settings.weekly), build it, scored as of `now`'s Central date. A batch that
    appeared meanwhile (an admin's run) is skipped. Returns [{"owner_id", "week_start",
    "batch_id", "tasks_created"}] for the batches built.

    ONE OWNER NEVER COSTS THE OTHERS THEIR LIST. Each build is its own savepoint (build_batch), so
    an owner whose build raises is rolled back alone, logged by id, appended to `failed` (a list,
    when given) and skipped; the others are still built, and the failed one is tried again on the
    next tick. With commit=True (the worker's pooled connection) each successful build is
    committed at once, so a later failure, even of the connection itself, cannot undo it. Each row
    also names the owner (`owner_email`, `owner_name`) for the bell, which the caller tells once the
    connection is closed (bd/weekly_worker.py, #979), never from here."""
    moment = bizdate.now_central() if now is None else bizdate.parse_ts(now).astimezone(bizdate.BIZ_TZ)
    day = moment.date()
    settings = appsettings.load(conn)
    w = weekly_settings(settings)
    if not w["enabled"]:
        return []
    target = bizdate.add_days(bizdate.week_start(day), 7)
    built = []
    owners = conn.execute("select id, email, name from users where role = 'salesperson' and active"
                          " order by id").fetchall()
    for o in owners:
        week = should_run(moment, last_friday_week(conn, o["id"], up_to=target), w["run_day"], w["run_hour"])
        if week is None:
            continue
        try:
            res = build_batch(conn, o["id"], day, week_start=week, settings=settings)
        except BatchExists:
            continue
        except Exception:  # one owner's failure must not cost the others their list
            log.exception("weekly batch for owner %s, week of %s failed; trying again next tick",
                          o["id"], week)
            if failed is not None:
                failed.append(o["id"])
            continue
        if commit:
            conn.commit()
        built.append({"owner_id": o["id"], "week_start": week, "batch_id": res["batch"]["id"],
                      "tasks_created": res["tasks_created"], "owner_email": o["email"], "owner_name": o["name"]})
    return built


# ── whose week ───────────────────────────────────────────────────────────────────────────────
_ABSENT = object()


def _owner_param(value):
    """The `owner` asked for (query text or a JSON body value), as api.js ownerParam reads it:
    _ABSENT when none (None, blank text), the id for a whole number (a JSON 1.0 is JavaScript's 1)
    or digit text with spaces around it, else None (no such user: true, [1], 1.5, "1e0")."""
    if value is None:
        return _ABSENT
    if isinstance(value, float):
        return paging.as_id(int(value)) if value.is_integer() else None
    if isinstance(value, str):
        return _ABSENT if value.strip() == "" else paging.as_id(value.strip())
    return paging.as_id(value) if isinstance(value, int) else None


def week_owner(conn, owner_param, me) -> dict:
    """The owner whose week is shown (api.js weekOwner): the `owner` asked for, else me when I am
    a salesperson, else the first active salesperson (else me: nobody has a list yet)."""
    uid = _owner_param(owner_param)
    if uid is not _ABSENT:
        row = conn.execute("select id, name, role, active from users where id = %s", (uid,)).fetchone()             if uid is not None else None
        if row is None:
            raise errors.not_found("That user does not exist.")
        if row["role"] != "salesperson":
            raise errors.not_found("%s has no weekly list. Only salespeople do." % row["name"])
        return dict(row)
    if me.get("role") == "salesperson":
        return {"id": me["id"], "name": me["name"], "role": me["role"], "active": me.get("active", True)}
    row = conn.execute("select id, name, role, active from users where role = 'salesperson' and active"
                       " order by id limit 1").fetchone()
    if row is not None:
        return dict(row)
    return {"id": me["id"], "name": me["name"], "role": me["role"], "active": me.get("active", True)}


def list_owner(conn, owner_param, me) -> dict:
    """week_owner for the builds (ten-more, the admin's run; api.js listOwner): the owner it
    falls back to when nobody active is a salesperson is me, and only a salesperson has a weekly
    list, so that is the same 404 as naming one. GET /api/bd/week keeps the fallback (an empty week)."""
    who = week_owner(conn, owner_param, me)
    if who.get("role") != "salesperson":
        raise errors.not_found("%s has no weekly list. Only salespeople do." % who["name"])
    return who


MAX_WEEK_YEAR = 9998          # a week's Sunday must still be a date (9999-12-27 + 6 overflows)


def monday_or_none(value):
    """A week_start the caller sent, as api.js isMondayISO: exactly "YYYY-MM-DD" (nothing around
    it), a real date in years 1-9998, a Monday; else None."""
    d = bizdate.exact_date(value)
    return d if d is not None and d.year <= MAX_WEEK_YEAR and d.weekday() == 0 else None
