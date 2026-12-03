"""Starred contacts on This Week (#861): the weekly build. Seam 1 of the ticket.

GLOSSARY.md "Starred contact": the one person at an account a salesperson has starred as the one to
reach first. Whenever the account is on This Week, its row leads with them (and its Call dials them),
ahead of whoever scores best. Starring someone else there moves the star (one per company). It does
NOT put the account on This Week: only a Starred account does that.

  * PURE: weekly.lead_first (who a company's row leads with) and weekly.rank_companies with `leads`
    (the starred contact ids): the company is picked, or not, and keeps its place by its best person
    exactly as before; only the person it leads with changes.
  * THE PAGE'S TWIN: bd-core.js leadFirst gives the same order (node), on hand-made cases and on
    random sets. This Week re-leads a row with it the moment a person's star is pressed.
  * DATABASE: the Friday build reads the companies' starred contacts (companies.starred_contact_id,
    migration 014), only while that person is still at that company.

All data is made up.
"""
from __future__ import annotations

import json
import random

import pytest

from bd import weekly
from _node import last_json_line, require_node, run_node
from test_bd_core_js import CORE, HARNESS, TODAY, contact, follows, mdue, mwait, news

RECENT = "2026-11-03T09:00:00-06:00"     # the day before TODAY: inside the 3-day rest
WEEK = "2026-11-09"
PAT = 41


def at(c, company):
    c = dict(c)
    c["company_id"] = company
    return c


def ids(picks):
    return [p["contact_id"] for p in picks]


def companies_of(picks):
    return [p["company_id"] for p in picks]


def person(pid, **kw):
    p = {"id": pid, "name": "Person %d" % pid, "not_right_person": False}
    p.update(kw)
    return p


# ── pure: who a row leads with ───────────────────────────────────────────────────────────────
def test_the_starred_person_leads_and_the_rest_keep_their_order():
    people = [person(1), person(2), person(3)]
    assert [p["id"] for p in weekly.lead_first(people, 3)] == [3, 1, 2]
    assert [p["id"] for p in weekly.lead_first(people, 1)] == [1, 2, 3]


@pytest.mark.parametrize("lead", [None, 99])
def test_no_star_on_the_row_changes_nothing(lead):
    people = [person(1), person(2), person(3)]
    assert weekly.lead_first(people, lead) == people


def test_someone_marked_not_the_right_person_still_goes_last_starred_or_not():
    """The row's first person is whom its Call dials: never someone this week found is not the one."""
    people = [person(1, not_right_person=True), person(2), person(3, not_right_person=True), person(4)]
    assert [p["id"] for p in weekly.lead_first(people, 4)] == [4, 2, 1, 3]
    assert [p["id"] for p in weekly.lead_first(people, 3)] == [2, 4, 3, 1], "first among the last"
    assert [p["id"] for p in weekly.lead_first(people, None)] == [2, 4, 1, 3]


def test_lead_first_reads_any_key_and_leaves_its_input_alone():
    picks = [{"contact_id": 7}, {"contact_id": 8}]
    assert weekly.lead_first(picks, 8, key="contact_id") == [{"contact_id": 8}, {"contact_id": 7}]
    assert picks == [{"contact_id": 7}, {"contact_id": 8}]


# ── pure: company picks ──────────────────────────────────────────────────────────────────────
# Bluestem-like company 1600: Lena 1 (68, key account) and Sam 2 (48); Cottonwood-like 1700: Marisa 3 (58).
def world():
    return [at(contact(1, confirmed=False, importance=3), 1600), at(contact(2, confirmed=False), 1600),
            at(contact(3, confirmed=False, importance=2), 1700)]


def test_a_company_leads_with_its_starred_person_and_keeps_its_place():
    plain = weekly.rank_companies(world(), {}, {}, TODAY, (), WEEK, PAT)
    led = weekly.rank_companies(world(), {}, {}, TODAY, (), WEEK, PAT, leads={2})
    assert companies_of(led) == companies_of(plain) == [1600, 1700], "placed by its best person, as before"
    assert ids(led) == [2, 3] and ids(plain) == [1, 3]
    assert [m["contact_id"] for m in led[0]["members"]] == [2], "one task, the starred person's"
    assert led[0]["kind"] == plain[0]["kind"] == "new"
    assert led[0]["score"] == 48 and led[0]["reasons"][0] == "Never contacted", "the task carries their own score"
    assert ids(weekly.members(weekly.pick_weekly(led))) == [2, 3]


def test_a_starred_person_does_not_put_their_company_on_the_list():
    """Everyone at 1600 was tried yesterday (the company rests): the star there adds nothing."""
    people = [at(contact(1, last_attempt_at=RECENT, attempts_since_live=1), 1600),
              at(contact(2, last_attempt_at=RECENT, attempts_since_live=1), 1600)] + world()[2:]
    picks = weekly.rank_companies(people, {}, {}, TODAY, (), WEEK, PAT, leads={2})
    assert companies_of(picks) == [1700]


def test_a_busy_company_stays_out_with_its_starred_person():
    picks = weekly.rank_companies(world(), {}, {}, TODAY, {1600}, WEEK, PAT, leads={2})
    assert companies_of(picks) == [1700]


def test_a_starred_person_who_cannot_be_suggested_leaves_the_best_in_front():
    """Sam 2 is archived (or otherwise left out by the rules): Lena still leads Bluestem."""
    people = world()
    people[1]["archived_at"] = "2026-11-01T10:00:00-05:00"
    picks = weekly.rank_companies(people, {}, {}, TODAY, (), WEEK, PAT, leads={2})
    assert ids(picks) == [1, 3]


def test_a_starred_account_leads_with_its_starred_person_whatever_their_rest():
    """A Starred account (#860) is on the list whatever its people's rest; its row leads with the starred
    person even though they were tried yesterday and score lower."""
    people = [at(contact(1, confirmed=False, importance=3), 1600),
              at(contact(2, last_attempt_at=RECENT, attempts_since_live=1), 1600)] + world()[2:]
    picks = weekly.rank_companies(people, {}, {}, TODAY, (), WEEK, PAT, starred=[1600], leads={2})
    assert (picks[0]["company_id"], picks[0]["contact_id"], picks[0]["starred"]) == (1600, 2, True)
    assert picks[0]["reasons"][0] == "Starred account"


def test_a_maintenance_row_puts_its_starred_due_person_first():
    """Every due person at a maintenance account keeps a task; the starred one is the row's first."""
    people = [at(mdue(10, "2026-09-01"), 1800), at(mdue(11, "2026-10-01"), 1800)] + world()
    plain = weekly.rank_companies(people, {}, {}, TODAY, (), WEEK, PAT)
    led = weekly.rank_companies(people, {}, {}, TODAY, (), WEEK, PAT, leads={11})
    assert [m["contact_id"] for m in plain[0]["members"]] == [10, 11]
    assert [m["contact_id"] for m in led[0]["members"]] == [11, 10]
    assert led[0]["contact_id"] == 11 and led[0]["kind"] == "maintenance"
    assert companies_of(led) == companies_of(plain)


def test_a_starred_person_not_due_at_a_maintenance_account_adds_no_task():
    people = [at(mdue(10, "2026-09-01"), 1800), at(mwait(12), 1800)] + world()
    led = weekly.rank_companies(people, {}, {}, TODAY, (), WEEK, PAT, leads={12})
    assert [m["contact_id"] for m in led[0]["members"]] == [10]


def test_a_star_at_another_company_leads_nothing_here():
    """The loader only hands over a person still at the company; a stray id never moves anyone."""
    picks = weekly.rank_companies(world(), {}, {}, TODAY, (), WEEK, PAT, leads={999})
    assert ids(picks) == [1, 3]


# ── the page's twin agrees ───────────────────────────────────────────────────────────────────
def _js(cases, tmp_path):
    require_node()
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases), encoding="utf-8")
    proc = run_node(HARNESS, CORE, path)
    assert proc.returncode == 0, "the bd-core harness failed:\n" + proc.stderr
    out = last_json_line(proc.stdout)
    assert out["vm_disagrees"] == []
    return out["results"]


def _cases():
    rnd = random.Random(861)
    out = [
        {"id": "plain", "args": [[person(1), person(2), person(3)], 3]},
        {"id": "first", "args": [[person(1), person(2), person(3)], 1]},
        {"id": "none", "args": [[person(1), person(2)], None]},
        {"id": "absent", "args": [[person(1), person(2)], 9]},
        {"id": "empty", "args": [[], 1]},
        {"id": "flagged", "args": [[person(1, not_right_person=True), person(2), person(3, not_right_person=True)], 3]},
    ]
    for k in range(80):
        people = [person(i, not_right_person=rnd.random() < 0.25) for i in rnd.sample(range(1, 40), rnd.randint(0, 8))]
        lead = rnd.choice([None, 99] + [p["id"] for p in people])
        out.append({"id": "r%d" % k, "args": [people, lead]})
    for c in out:
        c["fn"] = "leadFirst"
    return out


def test_the_page_leads_a_row_with_the_same_person(tmp_path):
    cases = _cases()
    js = _js(cases, tmp_path)
    for case in cases:
        assert js[case["id"]] == weekly.lead_first(*case["args"]), case["id"]


# ── property: a star moves a person, never a company ─────────────────────────────────────────
def _random_people(rnd):
    people = []
    for i in range(rnd.randint(0, 30)):
        cid = 1 + i
        co = 3000 + rnd.randint(0, 9)
        kind = rnd.random()
        if kind < 0.2:
            c = mdue(cid, rnd.choice([None, "2026-09-01", "2026-10-01"]))
        elif kind < 0.3:
            c = mwait(cid)
        elif kind < 0.6:
            c = contact(cid, confirmed=rnd.random() < 0.5, importance=rnd.choice([1, 2, 3]))
        else:
            c = follows([cid])[0]
        if rnd.random() < 0.3:
            c.update(last_attempt_at=RECENT, attempts_since_live=1)
        people.append(at(c, co))
    return people


@pytest.mark.parametrize("seed", range(40))
def test_random_weeks_pick_the_same_companies_with_or_without_starred_people(seed):
    rnd = random.Random(seed)
    people = _random_people(rnd)
    starred = rnd.sample(range(3000, 3010), rnd.randint(0, 3))
    busy = set(rnd.sample(range(3000, 3010), rnd.randint(0, 2)))
    by_co: dict = {}
    for p in people:
        by_co.setdefault(p["company_id"], []).append(p["id"])
    leads = {rnd.choice(v) for v in by_co.values() if rnd.random() < 0.6}
    plain = weekly.rank_companies(people, {}, {}, TODAY, busy, WEEK, PAT, starred=starred)
    led = weekly.rank_companies(people, {}, {}, TODAY, busy, WEEK, PAT, starred=starred, leads=leads)
    assert companies_of(led) == companies_of(plain)
    assert [p["kind"] for p in led] == [p["kind"] for p in plain]
    week_plain = weekly.pick_weekly(plain)
    week_led = weekly.pick_weekly(led)
    assert companies_of(week_led) == companies_of(week_plain), "the same rows, in the same order"
    for a, b in zip(led, plain):
        if b["kind"] == "maintenance":
            assert sorted(ids(a["members"])) == sorted(ids(b["members"])), "the same due people"
        if any(m in leads for m in ids(a["members"])):
            assert ids(a["members"])[0] in leads and a["contact_id"] in leads, "the starred person is first"


# ── the Friday build reads the starred contacts ──────────────────────────────────────────────
# The fixture seed (bd/ops/fixture_seed.py), built on WED NOV 4 for the week of Nov 9. Avery (1) owns
# Lena 27 at Bluestem (16), where Sam 28 is Blair's and Ines 29 Devon's; Marisa 23 (Cottonwood, 12);
# Nora 31 and Hal 30 at Kaw Valley (17), Nora due, Hal not. Without stars: Nora, Lena 68, Marisa 58.
AVERY = 1
BLUESTEM, KAW = 16, 17


def _star_person(db, company, contact_id):
    db.execute("update bd.companies set starred_contact_id = %s where id = %s", (contact_id, company))


def _build(db):
    res = weekly.build_batch(db, AVERY, "2026-11-04", week_start="2026-11-09")
    return [(p["contact_id"], p["kind"]) for p in res["picks"]]


def test_the_friday_build_leads_a_company_with_its_starred_person(bd_seeded, bd_db):
    bd_db.execute("update bd.contacts set owner_id = %s where id = 28", (AVERY,))     # Sam is Avery's too
    _star_person(bd_db, BLUESTEM, 28)
    assert _build(bd_db) == [(31, "maintenance"), (28, "new"), (23, "followup")]
    assert weekly.load_leads(bd_db, [BLUESTEM, KAW, 12]) == {BLUESTEM: 28}


def test_a_starred_person_someone_else_owns_leads_nothing_on_this_list(bd_seeded, bd_db):
    _star_person(bd_db, BLUESTEM, 28)            # Sam is Blair's: not on Avery's list
    assert _build(bd_db) == [(31, "maintenance"), (27, "new"), (23, "followup")]


def test_a_star_on_someone_who_moved_company_counts_nowhere(bd_seeded, bd_db):
    _star_person(bd_db, BLUESTEM, 27)
    bd_db.execute("update bd.contacts set company_id = 12 where id = 27")      # Lena moves to Cottonwood
    assert weekly.load_leads(bd_db, [BLUESTEM, 12]) == {}


def test_a_starred_person_not_due_leaves_the_due_one_on_the_row(bd_seeded, bd_db):
    _star_person(bd_db, KAW, 30)                 # Hal is not due until Dec 18
    assert _build(bd_db) == [(31, "maintenance"), (27, "new"), (23, "followup")]
