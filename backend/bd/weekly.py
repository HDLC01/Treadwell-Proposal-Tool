"""The weekly 10: who is suggested, the Friday batch, "Give Me 10 More", the rollover and when the
Friday run is due. Ported from BD's weekly.py (#807) with package-relative imports and psycopg
imported where it is used (the app imports this module at start-up, and imports open nothing);
the rules are unchanged. BD's Phase 1 mock was the reference:

    BDCore.taskKind / rankContacts / bdSplit / pickWeekly / pickNext / toTask / tieHash / tieKey
           / leadFirst                                                frontend/bd/js/bd-core.js
    api.js runWeekly (the Friday batch + rollover), tenMore, addBatch (BD's mock, retired in #806)

"api.js X" below names a function of BD's retired mock, frontend/js/api.js in the BD repository; it
is kept only to trace a rule back. docs/bd/api-contract.md is the spec.

The routes that build (POST /api/bd/week/ten-more, POST /api/bd/admin/weekly/run) call
ten_more() and build_batch(); the Friday worker (bd/weekly_worker.py) calls run_due().

NOT AI. Nothing here calls the model; the score is the rule table in priority.py.

PURE RULES (no database)
    task_kind(contact) -> "maintenance" | "new" | "followup"
    rank_contacts(contacts, facts_by_id, today, week_start=None, owner=None, starred=()) -> [Pick]
                                                              best first, excluded ones left out
    rank_companies(contacts, facts_by_id, companies, today, busy=(), week_start=None, owner=None,
                   starred=(), leads=())                      -> [Pick]   one per company (#828)
    lead_first(people, lead_id, key="id") -> [person]         who a company's row leads with (#861)
    members(company picks) -> [Pick]                          the people who get the tasks
    pick_weekly(ranked, n_new=5, n_follow=5) -> [Pick]        the week: at most 10 rows (#859)
    bd_split(room, want_new, want_follow) -> (new, follow)    how the BD room is shared
    pick_next(ranked, n=10) -> [Pick]                         "Give Me 10 More" (never maintenance,
                                                              never a starred company)
    should_run(now, last_run_week, run_day="friday", run_hour=16, enabled=True) -> date | None
    facts_from_ids(ids) -> {id: {"has_open_task": True}}
    tie_hash(text) -> int, tie_key(week_start, owner, contact) -> int   the random tie-break (below)

    Pick = {"contact_id", "contact", "kind", "score", "reason", "reasons", "starred"}   (BDCore toTask)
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

THE ORDER (rankContacts), three tiers that never mix:
    0. STARRED ACCOUNTS (#860, GLOSSARY.md "Starred account"): a person at a company in `starred` (the
       owner's stars, companies.starred_by, migration 012). The star overrides the score, the 3-day
       rest and the maintenance due clock: such a person is excluded only when archived or already on
       the list being built (priority.py exclusions 1 and 2: never a company twice). Their kind is a BD
       kind ("new" while they never had a live talk, else "followup"), never "maintenance", even at a
       maintenance account: a starred row is done as a BD row is (a call, voicemail, meeting or hosted
       event), and it takes none of the 3 maintenance slots. Their reasons start with "Starred
       account". Score descending, then the week's tie key, then contact id.
    1. DUE MAINTENANCE (kind "maintenance": a maintenance contact whose follow-up is due, the
       contacts_summary maintenance_due), most overdue first: a contact never followed up
       (last_followup_at null) before anyone followed up, as before the Start week (#857, #866);
       then maintenance_due_date ascending (never followed up: no start week, so no date, before
       the earlier start week), then contact id ascending. A
       maintenance contact that is NOT due is excluded (priority.py exclusion 4): it is on a list
       only when due, in the Friday build and in Give Me 10 More alike.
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
forced re-run, Give Me 10 More and a reload all agree, and the next week is a new shuffle. Keyed on
the company, people tied at one company stay together, the lower id first, and the company picks
come in the week's company order. The builds pass the week they build for and the owner; a pure
call without them uses `today`'s week and no owner. bd-core.js (tieHash / tieKey) computes the same
numbers (the tests pin them). The due maintenance tier is untouched.

STARRED CONTACTS (#861, GLOSSARY.md "Starred contact"): the one person at a company a salesperson starred
as the one to reach first (companies.starred_contact_id, migration 014; `leads`, the ids of those
people). It moves a PERSON, never a company: whether a company is picked, its kind and its place are
decided by its best person exactly as before (so a star at a company nobody would pick, a resting or
busy one, adds nothing), and then its row leads with the starred person when they are one of the
people the company could be picked with (lead_first): the task of a BD or Starred account row is
theirs (with their own score and reasons), and on a maintenance row, where every due person has a
task, theirs is the first. A starred person the rules leave out (archived, not due, someone else's)
leaves the best person in front. bd-core.js leadFirst is the same rule, and GET /api/bd/week orders a
row's people by it, so a star pressed mid-week re-leads the row at once.

THE WEEK HOLDS AT MOST 10 ROWS (#859, Hanz 2026-12-02). pick_weekly makes, in order:
    0. every starred pick (#860), best first (the server keeps a salesperson to 5 stars; the rule
       still never goes past the cap). They count against the 10 but are no maintenance slot.
    1. up to MAX_MAINTENANCE (3) due maintenance picks, the first of the ranking's maintenance tier
       (most overdue first, never followed up first). The ones beyond 3 are not picked: next week
       they are still due and still first in the same order, so they come then.
    2. BD for the room left (n_new + n_follow, which the settings keep at 10, minus the stars and the
       maintenance),
       shared by bd_split in the proportion n_new : n_follow with the new side rounded up: with the
       default 5 : 5, as even as the room allows, new taking the odd slot (6 due -> 3 + 4 new + 3
       follow-ups; 2 due -> 2 + 4 + 4; 12 due -> 3 + 4 + 3). When one side is short the OTHER side
       fills the gap (new first, then follow-ups, as the mock does), so the week reaches 10 whenever
       enough people are left; with too few it is simply shorter.
The BD picks keep the ranking's order (best first, equal scores by the tie key). That is the order a
batch's rows are inserted (task ids ascend: maintenance first, then BD best first). The Friday worker
(run_due) and an admin's run (build_batch, forced or not) build by these same rules, with the
owner's stars (load_stars). pick_next ("Give Me 10 More") never adds a maintenance follow-up nor a
starred company: ten_more ranks WITH the owner's stars too, so a starred company is a starred pick
there and pick_next drops it. One already on the week is busy anyway, and one starred mid-week waits
for the next Friday list as Hanz decided (2026-12-02: a star added mid-week does not reshuffle this
week's 10; GLOSSARY.md "Give Me 10 More"). A maintenance task's score is the normal
priority score and its reasons start with why it is due (priority.maintenance_due_reason).

DATABASE (psycopg 3 connection with dict rows; every build runs in ONE transaction of its own, a
savepoint when the caller already has one; run_due builds each owner in its own, see there)
    load_owned(conn, owner, today) -> [contacts_summary row]   the owner's contacts, not archived
    load_facts(conn, owner, week_start, any_status) -> facts_by_id   ONE query per batch
    load_busy(conn, owner, week_start, any_status) -> (facts_by_id, company ids)   the same, with companies
    load_stars(conn, owner) -> [company id]                    the owner's Starred accounts (#860)
    load_leads(conn, company_ids) -> {company id: contact id}  their Starred contacts (#861)
    rank_owned(conn, owner, day, week_start, any_status, stars=False) -> [company Pick]   what the builds rank
    rank(conn, owner, today, facts_by_id=None) -> [Pick]
    build_batch(conn, owner, today, kind="friday", week_start=None, force=False, settings=None)
    ten_more(conn, owner, today, n=10)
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
                      a "Give Me 10 More" batch of that week counts; the rollover and a forced
                      replacement have already snoozed the older ones). api.js runWeekly `skip`.
    Give Me 10 More   has_open_task = the contact has a task in THIS week in ANY state (open, done
                      or snoozed), so "the next 10" never repeats a name, or an OPEN task on a
                      LATER week's list (next week's Friday batch, built on Friday at 16:00, so a
                      press on Friday evening or the weekend never doubles a name). api.js
                      tenMore `skip`.
    Both, per company (#828): a company where anyone has such a task is left out of the BD picks
                      whole (load_busy). A due maintenance person keeps the per-person fact, so
                      each due person there still gets their own pin.
    No quote fact: last_quote_date is the contact's own column (see priority.py).

THE ROLLOVER (api.js runWeekly), done by build_batch(kind="friday") BEFORE it picks: every OPEN
task of the owner in a batch of an EARLIER week than the target week (Friday or Give Me 10 More),
and with force every open task of EVERY Friday batch of the target week (the live one being
replaced and any replaced earlier, where a task may have been reopened since: the mock has no
replaced flag and treats them all alike), becomes "snoozed" with snoozed_until = the target
week's Monday. Nothing carries over as overdue; the contact is scored
again. It happens when the batch is built (Friday 16:00 for next week), not on Monday.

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

from . import appsettings, bizdate, company_facts, errors, paging, priority, serialize

RUN_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
# The run builds NEXT week's list and its rollover closes this week's open tasks, so it may only
# run once this week's work is over: Friday, Saturday or Sunday (a Monday run would snooze the
# list on the Monday it starts). the admin's settings accept only these.
ALLOWED_RUN_DAYS = ("friday", "saturday", "sunday")
DEFAULT_NEW = 5
DEFAULT_FOLLOW = 5
MAX_MAINTENANCE = 3       # due maintenance rows a week holds at most (#859); BDCore.MAX_MAINTENANCE
STARRED_REASON = "Starred account"     # the first reason of a starred pick (#860); BDCore.STARRED_REASON
# The exclusions a star overrides (priority.py's own constants, so a reworded reason cannot silently
# stop a star): the 3-day rest and the maintenance due clock. Archived and "already in this week's
# list" still hold: a company is never on the list twice.
STAR_OVERRIDES = (priority.TRIED_RECENTLY, priority.NOT_DUE_YET)
DEFAULT_RUN_DAY = "friday"
DEFAULT_RUN_HOUR = 16
TEN_MORE_COUNT = 10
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
    """BDCore.rankOrder: starred picks first (#860: score descending, the week's tie key, id), then due
    maintenance (never followed up before anyone followed up, whatever the start week; then the
    earliest follow-up date, "" = no date before any date, then id), then the rest by score
    descending, the week's tie key, and id."""
    if r.get("starred"):
        return (0, -r["score"], tie_key(week_start, owner, r["contact"]), "", r["contact_id"])
    if r["kind"] == "maintenance":
        due = priority._text(r["contact"].get("maintenance_due_date"))
        followed = 1 if priority._truthy(r["contact"].get("last_followup_at")) else 0
        return (1, followed, 0, str(due) if priority._truthy(due) else "", r["contact_id"])
    return (2, -r["score"], tie_key(week_start, owner, r["contact"]), "", r["contact_id"])


def _starred(contact: Any, starred: Any) -> bool:
    """Is this person at one of the `starred` companies (#860)? A person with no company never is."""
    co = (contact or {}).get("company_id")
    return co is not None and co in starred


def rank_contacts(contacts: Any, facts_by_id: Any, today: Any, week_start: Any = None, owner: Any = None,
                  starred: Any = ()) -> list:
    """BDCore.rankContacts over contacts whose derived fields are already as of `today`: every
    contact that may be suggested, scored, in list order: the people at the `starred` companies first
    (#860: whatever their score, 3-day rest or due clock; a BD kind; "Starred account" first in their
    reasons), then due maintenance (most overdue first), then everyone else by score, best first
    (equal scores: the tie key of `week_start`, `owner` and the company, then the lower id; no
    week_start: `today`'s week). A maintenance contact that is not due and not starred is left out; a
    due one's reasons start with why it is due."""
    week = bizdate.week_start(_day(today)) if week_start is None else week_start
    stars = set(starred or ())
    out = []
    for c in contacts or []:
        cid = c["id"]
        s = priority.score(c, _facts_for(facts_by_id, cid), today)
        star = _starred(c, stars)
        if s["excluded"] and not (star and s["exclude_reason"] in STAR_OVERRIDES):
            continue
        reasons = s["reasons"]
        if star:
            kind = "followup" if priority._truthy(c.get("last_live_at")) else "new"
            reasons = [STARRED_REASON] + reasons
        else:
            kind = task_kind(c)
            if kind == "maintenance":
                reasons = [priority.maintenance_due_reason(c, today)] + reasons
        out.append({"contact_id": cid, "contact": c, "kind": kind, "score": s["score"],
                    "reason": priority.reason_text(reasons), "reasons": reasons, "starred": star})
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


def pick_weekly(ranked: list[dict], n_new: Any = None, n_follow: Any = None) -> list:
    """BDCore.pickWeekly on an already ranked list: THE WEEK, at most n_new + n_follow rows (10).
    First every starred pick (#860), as ranked (best first), up to the cap. Then the first
    MAX_MAINTENANCE due maintenance picks as ranked (most overdue first; the rest wait for a later
    week, still first in the same order), then BD for the room left, shared by bd_split (5 : 5 by
    default, new taking the odd slot), the short side filled from the other (new first), best first
    (equal scores in the ranking's order: the week's tie key). The ranking is already best first,
    so the picks are taken from it in its own order: the first take_new "new" and the first
    take_follow "followup" that are not stars."""
    want_new = DEFAULT_NEW if n_new is None else int(n_new)
    want_follow = DEFAULT_FOLLOW if n_follow is None else int(n_follow)
    cap = max(want_new + want_follow, 0)
    stars = [r for r in ranked if r.get("starred")][:cap]
    rest = [r for r in ranked if not r.get("starred")]
    pinned = [r for r in rest if r["kind"] == "maintenance"][:min(MAX_MAINTENANCE, cap - len(stars))]
    want_new, want_follow = bd_split(cap - len(stars) - len(pinned), want_new, want_follow)
    news = [r for r in rest if r["kind"] == "new"]
    follows = [r for r in rest if r["kind"] == "followup"]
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
    for r in rest:
        if left.get(r["kind"], 0) > 0:
            left[r["kind"]] -= 1
            picked.append(r)
    return stars + pinned + picked


def pick_next(ranked: list[dict], n: Any = None) -> list:
    """BDCore.pickNext: "Give Me 10 More", the next n BD picks of the same ranking. It never adds a
    maintenance follow-up (#859): those come only through the week's own build, at most
    MAX_MAINTENANCE a week, so one the cap held back waits for a later week. Nor a starred pick
    (#860): stars come only through the week's own build."""
    return [r for r in ranked if r["kind"] != "maintenance" and not r.get("starred")][
        :TEN_MORE_COUNT if n is None else int(n)]


def _company_key(c: Any) -> Any:
    """The company a contact belongs to; a hand-built contact with none is a company of its own."""
    co = (c or {}).get("company_id")
    return co if co is not None else ("contact", c["id"])


def lead_first(people: Any, lead_id: Any, key: str = "id") -> list:
    """BDCore.leadFirst (#861): `people` in the order a company's row leads with them. The person whose
    `key` is `lead_id` (the company's Starred contact) first, everyone else after in their own order;
    then anyone marked not the right person on the row (`not_right_person`) last, starred or not, so the
    row's Call never dials someone this week found is not the one. No lead, or one not among them:
    the order as it is (bar the not-right-person rule). A new list; the input is untouched."""
    out = list(people or [])
    hit = [p for p in out if lead_id is not None and p.get(key) == lead_id][:1]
    if hit:
        out = hit + [p for p in out if p is not hit[0]]
    return [p for p in out if not p.get("not_right_person")] + [p for p in out if p.get("not_right_person")]


def _company_pick(rs: list, key: Any, companies: dict, best: dict) -> dict:
    """A Starred account's or BD company's pick from its people `rs` (lead first): one person, with the
    company's kind (company_facts; a company missing from `companies` takes its `best` person's, so a
    star never changes a company's kind, nor so the Weekly 10's new / follow-up split) and the chip
    worded for the company."""
    r = rs[0]
    kind = company_facts.company_kind(companies[key]) if key in companies else best["kind"]
    reasons = company_facts.reason_words(r["reasons"], r["contact"], companies.get(key))
    best = dict(r, kind=kind, reasons=reasons, reason=priority.reason_text(reasons))
    return dict(best, company_id=key, members=[best])


def rank_companies(contacts: Any, facts_by_id: Any, companies: Any, today: Any, busy: Any = (),
                   week_start: Any = None, owner: Any = None, starred: Any = (), leads: Any = ()) -> list:
    """The company picks (#828), best first, as rank_contacts orders people: the `starred` companies
    first (#860: each once, whatever their people's score, rest or due clock; never also a
    maintenance or BD pick), then due maintenance companies (in the order of their most overdue
    person), then the BD companies by their best person's score, then the tie key of (`week_start`,
    `owner`, the company), then that person's id. Each company is placed by its best person and picked
    with them, unless one of the people it could be picked with is in `leads` (#861, its Starred
    contact): then with that person (lead_first). A maintenance company's members are every due person
    there, the starred one first. `companies` is company_facts.load's {company_id: Facts} (a company
    missing from it is scored on its people's own facts and takes its best person's kind); `busy` the
    ids of companies already on the list being built (every BD person there is left out, and a starred
    company there whole)."""
    companies = companies or {}
    busy = set(busy or ())
    stars = set(starred or ())
    lead_ids = set(leads or ())
    facts: dict = {}
    for c in contacts or []:
        key = _company_key(c)
        f = company_facts.score_facts(companies.get(key), task_kind(c))
        own = _facts_for(facts_by_id, c["id"])
        if (task_kind(c) != "maintenance" or key in stars) and key in busy:
            own["has_open_task"] = True
        f.update(own)
        facts[c["id"]] = f
    # The ranking's three tiers never mix (starred, due maintenance, the rest), so each company comes
    # first in the tier of its first person, in the ranking's order: its place. Its people of that tier,
    # in the ranking's order, are those it can be picked with.
    tier_of: dict = {}
    people_of: dict = {}
    order: list = []
    for r in rank_contacts(contacts, facts, today, week_start, owner, stars):
        key = _company_key(r["contact"])
        tier = 0 if r["starred"] else (1 if r["kind"] == "maintenance" else 2)
        if key not in tier_of:
            tier_of[key] = tier
            people_of[key] = []
            order.append(key)
        if tier_of[key] == tier:
            people_of[key].append(r)
    out: list = []
    for key in order:
        best = people_of[key][0]
        rs = lead_first(people_of[key], next((r["contact_id"] for r in people_of[key] if r["contact_id"] in lead_ids),
                                             None), "contact_id")
        if tier_of[key] == 1:                # due maintenance: every due person a task, grouped
            out.append(dict(rs[0], company_id=key, members=rs))
        else:                                # a Starred account or a BD company: one person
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


def due_on_list(conn: Any, contact_ids: Any, week_start: Any) -> bool:
    """Is anyone of `contact_ids` maintenance-due ON the list of the week starting `week_start`:
    contacts_summary.maintenance_due read with bd_list_week() set to that Monday (#866). From the
    Friday build to Sunday, next week's list is already made, and a person whose account's Start
    week is next week is due on it though not on this week's. The business date is unchanged."""
    with _transaction(conn, None, week_start):
        return conn.execute("select 1 from contacts_summary where id = any(%s) and maintenance_due limit 1",
                            (list(contact_ids),)).fetchone() is not None


def _lock_owner(conn: Any, owner_id: Any) -> None:
    """Builders of one owner's list take turns until their transaction ends."""
    conn.execute("select pg_advisory_xact_lock(%s, hashtext(%s))", (_LOCK_KEY, str(owner_id)))


def lock_lists(conn: Any, contact_ids: Any, today: Any, task_ids: Any = ()) -> list:
    """For a writer of people's tasks outside the builds (a company move and its Undo,
    bd/routers/accounts.py): takes the builds' per-owner lock of every list these people's tasks may
    be on, lowest owner id first, until the transaction ends. Those are the people's owners (a build
    picks only its owner's people), the owners of lists holding an open task of theirs this week or
    later, and the owners of lists holding `task_ids`. Take it before changing a person or a task: a
    build takes it before its rollover changes tasks, and reads the people after it. Returns the ids."""
    rows = conn.execute(
        "select owner_id from contacts where id = any(%(c)s) and owner_id is not null"
        " union select b.owner_id from tasks t join task_batches b on b.id = t.batch_id"
        " where (t.contact_id = any(%(c)s) and t.status = 'open' and b.week_start >= %(ws)s) or t.id = any(%(t)s)",
        {"c": list(contact_ids), "t": list(task_ids), "ws": bizdate.week_start(_day(today))}).fetchall()
    owners = sorted({int(r["owner_id"]) for r in rows})
    for owner_id in owners:
        _lock_owner(conn, owner_id)
    return owners


def load_owned(conn: Any, owner: Any, today: Any) -> list:
    """Every contact the owner owns and has not archived, as contacts_summary rows as of `today`
    (api.js ownedBy). Call inside _transaction, or through rank()."""
    return conn.execute(
        "select * from contacts_summary where owner_id = %s and archived_at is null order by id",
        (_owner_id(owner),)).fetchall()


def load_facts(conn: Any, owner: Any, week_start: Any, any_status: bool) -> dict:
    """The facts of every contact on the owner's lists for the week starting `week_start`, in one
    query: {contact_id: {"has_open_task": True}}. any_status=False counts OPEN tasks only (the
    Friday batch); True counts every task of that week, plus every OPEN task on a later week's
    list (Give Me 10 More)."""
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


def load_stars(conn: Any, owner: Any) -> list:
    """The ids of the owner's Starred accounts (#860): the companies they starred (companies.starred_by,
    migration 012) that are not merged into another. One whose people the owner does not own (or has
    archived) gives no pick: rank_companies sees only the owner's people."""
    return [r["id"] for r in conn.execute(
        "select id from companies where starred_by = %s and merged_into is null order by id",
        (_owner_id(owner),)).fetchall()]


def load_leads(conn: Any, company_ids: Any) -> dict:
    """{company id: its Starred contact's id} (#861, companies.starred_contact_id, migration 014) for the
    companies among `company_ids` that have one who is still at that company. A star on someone who
    moved company since counts nowhere (it is read with the person's company, not on its own)."""
    ids = sorted({i for i in company_ids or () if i is not None})
    rows = conn.execute(
        "select co.id, co.starred_contact_id from companies co join contacts c on c.id = co.starred_contact_id"
        " and c.company_id = co.id where co.id = any(%s)", (ids,)).fetchall()
    return {r["id"]: r["starred_contact_id"] for r in rows}


def rank_owned(conn: Any, owner: Any, day: _dt.date, week_start: Any, any_status: bool, stars: bool = False) -> list:
    """rank_companies over the owner's people as of `day` (call inside _transaction), with the facts
    of the list for the week starting `week_start` (load_busy), their companies' facts and their
    companies' Starred contacts (load_leads, #861: who each company's row leads with). Ties go
    by that week's and owner's tie key, so every build of one week agrees. With `stars` the owner's
    Starred accounts (load_stars) are starred picks, first: the Friday build takes them, Give Me 10
    More (pick_next) leaves them out."""
    people = load_owned(conn, owner, day)
    facts, busy = load_busy(conn, owner, week_start, any_status)
    company_ids = {p["company_id"] for p in people}
    companies = company_facts.load(conn, company_ids)
    starred = load_stars(conn, owner) if stars else ()
    leads = load_leads(conn, company_ids).values()
    return rank_companies(people, facts, companies, day, busy, week_start, owner, starred, leads)


def rank(conn: Any, owner: Any, today: Any, facts_by_id: Any = None) -> list:
    """rank_contacts over the owner's contacts as of `today` (ties: `today`'s week, this owner)."""
    day = _day(today)
    with _transaction(conn, day):
        rows = load_owned(conn, owner, day)
    return rank_contacts(rows, facts_by_id, day, bizdate.week_start(day), owner)


def _insert_tasks(conn: Any, batch_id: Any, picks: list[dict]) -> list:
    """The picks' tasks on batch `batch_id`, in pick order. Returns their ids, in that order."""
    if not picks:
        return []
    ids = []
    with conn.cursor() as cur:
        cur.executemany(
            "insert into tasks (batch_id, contact_id, kind, reason, reasons, score)"
            " values (%s, %s, %s, %s, %s, %s) returning id",
            [(batch_id, p["contact_id"], p["kind"], p["reason"], list(p["reasons"]), p["score"]) for p in picks],
            returning=True)
        while True:
            ids.append(cur.fetchone()["id"])
            if not cur.nextset():
                break
    return ids


def _new_batch(conn: Any, owner_id: Any, week_start: Any, kind: str) -> int:
    return conn.execute("insert into task_batches (owner_id, week_start, kind) values (%s, %s, %s) returning id",
                        (owner_id, week_start, kind)).fetchone()["id"]


def _insert_batch(conn: Any, owner_id: Any, week_start: Any, kind: str, picks: list[dict]) -> Any:
    """api.js addBatch: the batch, then its tasks in pick order. Returns the BATCH_SELECT row."""
    batch_id = _new_batch(conn, owner_id, week_start, kind)
    _insert_tasks(conn, batch_id, picks)
    return conn.execute(serialize.BATCH_SELECT + " where b.id = %s", (batch_id,)).fetchone()


def last_friday_week(conn: Any, owner: Any, up_to: Any = None) -> Any:
    """The latest week_start of the owner's live (not replaced) Friday batches, on or before
    `up_to` when given; None when there is none."""
    row = conn.execute(
        "select max(week_start) as w from task_batches where owner_id = %s and kind = 'friday'"
        " and replaced_at is null and (%s::date is null or week_start <= %s::date)",
        (_owner_id(owner), up_to, up_to)).fetchone()
    return row["w"]


# ── the builds ───────────────────────────────────────────────────────────────────────────────
def build_batch(conn: Any, owner: Any, today: Any, kind: str = "friday", week_start: Any = None,
                force: bool = False, settings: Any = None) -> dict:
    """Build a batch (api.js runWeekly for "friday", tenMore for "ten_more").

    friday: for the week starting `week_start` (default: the Monday after `today`'s week), scored
    as of `today`. Raises BatchExists when that week already has a live Friday batch, unless
    `force` (then that batch is marked replaced, and the open tasks of every Friday batch of
    that week, replaced earlier or not, are snoozed). The rollover runs first, then the week is
    picked by pick_weekly over the owner's company picks (rank_companies): at most 10 rows, the
    owner's Starred accounts first (#860, one person each), up to 3 due maintenance companies (a task
    for each due person there), then the BD companies, one person each, shared by settings.weekly
    (new_count / followup_count). The stars are read when the batch is built, so a star added
    mid-week counts from the next Friday list (or a forced re-run). A
    batch with no tasks is still created when nobody is left (tasks_created 0), as the mock does.

    Returns {"batch": BATCH_SELECT row (serialize.task_batch makes the TaskBatch), "picks": [Pick]
    (one per task, in task order), "tasks_created": int, "snoozed": int (tasks the rollover closed),
    "replaced": [batch ids]}."""
    if kind == "ten_more":
        return ten_more(conn, owner, today)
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
        # The rollover: unfinished tasks of earlier weeks, and of every Friday batch of this week
        # (the one being replaced, and one replaced before whose task was reopened), close.
        snoozed = conn.execute(
            "update tasks t set status = 'snoozed', snoozed_until = %(ws)s"
            " from task_batches b where b.id = t.batch_id and b.owner_id = %(owner)s"
            " and t.status = 'open' and (b.week_start < %(ws)s or b.id = any(%(all)s))",
            {"ws": ws, "owner": owner_id, "all": [r["id"] for r in fridays]}).rowcount
        if old:
            conn.execute("update task_batches set replaced_at = bd_now() where id = any(%s)", (old,))
        picks = members(pick_weekly(rank_owned(conn, owner_id, day, ws, any_status=False, stars=True),
                                    w["new_count"], w["followup_count"]))
        from psycopg.errors import UniqueViolation

        try:
            with conn.transaction():
                batch = _insert_batch(conn, owner_id, ws, "friday", picks)
        except UniqueViolation as exc:
            raise BatchExists(owner_id, ws) from exc
    return {"batch": batch, "picks": picks, "tasks_created": len(picks), "snoozed": snoozed,
            "replaced": old}


def ten_more(conn: Any, owner: Any, today: Any, n: Any = TEN_MORE_COUNT) -> dict:
    """"Give Me 10 More" (api.js tenMore): a ten_more batch for `today`'s week of the next `n` BD
    COMPANIES of the ranking (by score, ties in this week's random order, the one the Friday build
    used; rank_companies; never a due maintenance company, #859, nor a Starred account, #860), leaving out any
    company with someone on this week's lists in any state or still open on a later week's list (next
    week's Friday batch exists from Friday 16:00), and any company where anyone was tried in the last
    3 days. Raises NothingLeft when nobody is left. No rollover. Returns the build_batch shape."""
    owner_id = _owner_id(owner)
    day = _day(today)
    ws = bizdate.week_start(day)
    with _transaction(conn, day):
        _lock_owner(conn, owner_id)
        picks = members(pick_next(rank_owned(conn, owner_id, day, ws, any_status=True, stars=True), n))
        if not picks:
            raise NothingLeft(owner_id, ws)
        batch = _insert_batch(conn, owner_id, ws, "ten_more", picks)
    return {"batch": batch, "picks": picks, "tasks_created": len(picks), "snoozed": 0, "replaced": []}


def run_due(conn: Any, now: Any = None, commit: bool = False, failed: list | None = None) -> list:
    """The background worker's one call: for every active salesperson whose Friday batch is due
    (should_run, with settings.weekly), build it, scored as of `now`'s Central date. A batch that
    appeared meanwhile (an admin's run) is skipped. Returns [{"owner_id", "week_start",
    "batch_id", "tasks_created"}] for the batches built.

    ONE OWNER NEVER COSTS THE OTHERS THEIR LIST. Each build is its own savepoint (build_batch), so
    an owner whose build raises is rolled back alone, logged by id, appended to `failed` (a list,
    when given) and skipped; the others are still built, and the failed one is tried again on the
    next tick. With commit=True (the worker's pooled connection) each successful build is
    committed at once, so a later failure, even of the connection itself, cannot undo it."""
    moment = bizdate.now_central() if now is None else bizdate.parse_ts(now).astimezone(bizdate.BIZ_TZ)
    day = moment.date()
    settings = appsettings.load(conn)
    w = weekly_settings(settings)
    if not w["enabled"]:
        return []
    target = bizdate.add_days(bizdate.week_start(day), 7)
    built = []
    owners = conn.execute("select id from users where role = 'salesperson' and active order by id").fetchall()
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
                      "tasks_created": res["tasks_created"]})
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
