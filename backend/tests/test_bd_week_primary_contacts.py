"""Primary contacts on This Week (#1015, spec #1009): the weekly build and the row order. Seams 2 and 3 of
the spec.

GLOSSARY.md "Primary contact": a person at an account marked as one to reach first; an account may have
several. Whenever the account is on This Week, its row leads with the best-scoring of them (and its Call
dials them), from the moment one is marked. Being primary never puts an account on This Week and never
changes which accounts are picked or in what order.

  * PURE: weekly.lead_first (a This Week row's people in order: primaries by score, then the rest by
    score, anyone marked not the right person last) and weekly.rank_companies with `leads` (the primary
    contact ids): the company is picked, or not, and keeps its place by its best person exactly as
    before; only the person it leads with changes, the best-ranked primary.
  * THE PAGE'S TWIN: bd-core.js leadFirst gives the same order (node), on hand-made cases and on random
    sets. This Week re-leads a row with it the moment a person is marked primary.
  * DATABASE: the Friday build reads the companies' Primary contacts (contacts.primary_at, migration
    026): with two at a company the better-scoring one leads; with none, the best-scoring person.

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


def person(pid, score=0, primary=False, nrp=False, task=None, due=False):
    return {"id": pid, "name": "Person %d" % pid, "score": score, "primary": primary, "not_right_person": nrp,
            "task_id": task, "maintenance_due": due}


def order(people, due=False):
    return [p["id"] for p in weekly.lead_first(people, due=due)]


# ── pure: a row's people in order ────────────────────────────────────────────────────────────
def test_with_no_primary_the_best_scoring_person_leads():
    assert order([person(1, 20), person(2, 48), person(3, 27)]) == [2, 3, 1]


def test_primaries_lead_by_score_whatever_the_others_score():
    people = [person(1, 90), person(2, 30, primary=True), person(3, 60, primary=True), person(4, 70)]
    assert order(people) == [3, 2, 1, 4]


def test_someone_marked_not_the_right_person_goes_last_primary_or_not():
    """The row's first person is whom its Call dials: never someone this week found is not the one."""
    people = [person(1, 90, nrp=True), person(2, 10), person(3, 80, primary=True, nrp=True), person(4, 50)]
    assert order(people) == [4, 2, 3, 1], "the not-right ones last, primaries first among them"
    assert order([person(1, 5, primary=True, nrp=True), person(2, 1)]) == [2, 1]


def test_equal_scores_go_by_the_lower_id_and_a_missing_score_is_0():
    assert order([person(9, 40), person(3, 40), person(5)]) == [3, 9, 5]
    assert order([{"id": 2, "score": None}, {"id": 1, "score": "abc"}, {"id": 3, "score": 1}]) == [3, 1, 2]


def test_on_a_due_row_the_people_it_is_for_go_before_a_better_scoring_coworker():
    """A "Due now" maintenance row is for the people due there (its tasks were made for them). A coworker
    on the maintenance tab who is not due and holds no task never leads it, however well they score: the
    row's Call dials someone the row is for. A task holder followed up mid-week (no longer due) and
    someone who fell due mid-week (no task yet) are both the row's people."""
    due_one, coworker = person(1, 33, task=301, due=True), person(2, 40)
    assert order([due_one, coworker], due=True) == [1, 2]
    assert order([due_one, coworker]) == [2, 1], "a BD row goes by score alone"
    people = [person(1, 27, task=301), person(2, 48, due=True), person(3, 90)]
    assert order(people, due=True) == [2, 1, 3], "both the row's people by score, the coworker after"
    assert order([person(1, 33, task=301, due=True), person(2, 40, nrp=True, task=302, due=True)], due=True) == [1, 2]


def test_on_a_due_row_a_primary_still_leads_due_or_not():
    """As the old person star did: a Primary contact leads the row, then the row's own people, then the
    rest (the open question for Hanz is whether a primary who is not due should)."""
    people = [person(1, 33, task=301, due=True), person(2, 10, primary=True), person(3, 90)]
    assert order(people, due=True) == [2, 1, 3]


def test_lead_first_reads_any_key_and_leaves_its_input_alone():
    picks = [{"contact_id": 7, "score": 1}, {"contact_id": 8, "score": 1, "primary": True}]
    assert weekly.lead_first(picks, key="contact_id") == [picks[1], picks[0]]
    assert picks == [{"contact_id": 7, "score": 1}, {"contact_id": 8, "score": 1, "primary": True}]


# ── pure: company picks ──────────────────────────────────────────────────────────────────────
# Bluestem-like company 1600: Lena 1 (68, key account) and Sam 2 (48); Cottonwood-like 1700: Marisa 3 (58).
def world():
    return [at(contact(1, confirmed=False, importance=3), 1600), at(contact(2, confirmed=False), 1600),
            at(contact(3, confirmed=False, importance=2), 1700)]


def test_a_company_leads_with_its_primary_and_keeps_its_place():
    plain = weekly.rank_companies(world(), {}, {}, TODAY, (), WEEK, PAT)
    led = weekly.rank_companies(world(), {}, {}, TODAY, (), WEEK, PAT, leads={2})
    assert companies_of(led) == companies_of(plain) == [1600, 1700], "placed by its best person, as before"
    assert ids(led) == [2, 3] and ids(plain) == [1, 3]
    assert [m["contact_id"] for m in led[0]["members"]] == [2], "one task, the primary's"
    assert led[0]["kind"] == plain[0]["kind"] == "new"
    assert led[0]["score"] == 48 and led[0]["reasons"][0] == "Never contacted", "the task carries their own score"
    assert ids(weekly.members(weekly.pick_weekly(led))) == [2, 3]


def test_with_two_primaries_the_better_scoring_one_leads():
    led = weekly.rank_companies(world(), {}, {}, TODAY, (), WEEK, PAT, leads={1, 2})
    assert ids(led) == [1, 3] and led[0]["score"] == 68
    people = world() + [at(contact(4, confirmed=False, importance=2), 1600)]          # 4 scores 58
    led = weekly.rank_companies(people, {}, {}, TODAY, (), WEEK, PAT, leads={2, 4})
    assert ids(led) == [4, 3], "4 (58) before 2 (48); 1 (68) is not primary"


def test_a_primary_does_not_put_their_company_on_the_list():
    """Everyone at 1600 was tried yesterday (the company rests): a primary there adds nothing."""
    people = [at(contact(1, last_attempt_at=RECENT, attempts_since_live=1), 1600),
              at(contact(2, last_attempt_at=RECENT, attempts_since_live=1), 1600)] + world()[2:]
    picks = weekly.rank_companies(people, {}, {}, TODAY, (), WEEK, PAT, leads={1, 2})
    assert companies_of(picks) == [1700]


def test_a_busy_company_stays_out_with_its_primaries():
    picks = weekly.rank_companies(world(), {}, {}, TODAY, {1600}, WEEK, PAT, leads={1, 2})
    assert companies_of(picks) == [1700]


def test_a_primary_who_cannot_be_suggested_leaves_the_best_in_front():
    """Sam 2 is archived (or otherwise left out by the rules): Lena still leads Bluestem."""
    people = world()
    people[1]["archived_at"] = "2026-11-01T10:00:00-05:00"
    picks = weekly.rank_companies(people, {}, {}, TODAY, (), WEEK, PAT, leads={2})
    assert ids(picks) == [1, 3]


def test_a_maintenance_row_puts_its_due_primaries_first():
    """Every due person at a maintenance account keeps a task; the primaries' are the row's first."""
    people = [at(mdue(10, "2026-09-01"), 1800), at(mdue(11, "2026-10-01"), 1800),
              at(mdue(13, "2026-10-15"), 1800)] + world()
    plain = weekly.rank_companies(people, {}, {}, TODAY, (), WEEK, PAT)
    led = weekly.rank_companies(people, {}, {}, TODAY, (), WEEK, PAT, leads={11, 13})
    assert [m["contact_id"] for m in plain[0]["members"]] == [10, 11, 13]
    assert [m["contact_id"] for m in led[0]["members"]] == [11, 13, 10]
    assert led[0]["contact_id"] == 11 and led[0]["kind"] == "maintenance"
    assert companies_of(led) == companies_of(plain)


def test_a_primary_not_due_at_a_maintenance_account_adds_no_task():
    people = [at(mdue(10, "2026-09-01"), 1800), at(mwait(12), 1800)] + world()
    led = weekly.rank_companies(people, {}, {}, TODAY, (), WEEK, PAT, leads={12})
    assert [m["contact_id"] for m in led[0]["members"]] == [10]


def test_a_primary_elsewhere_leads_nothing_here():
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
    rnd = random.Random(1015)
    out = [
        {"id": "plain", "args": [[person(1, 20), person(2, 48), person(3, 27)]]},
        {"id": "two", "args": [[person(1, 90), person(2, 30, True), person(3, 60, True), person(4, 70)]]},
        {"id": "flagged", "args": [[person(1, 90, nrp=True), person(2, 10), person(3, 80, True, True), person(4, 50)]]},
        {"id": "ties", "args": [[person(9, 40), person(3, 40), person(5)]]},
        {"id": "odd", "args": [[{"id": 2, "score": None}, {"id": 1, "score": "abc"}, {"id": 3, "score": 1}]]},
        {"id": "empty", "args": [[]]},
        {"id": "none", "args": [None]},
        {"id": "due-row", "args": [[person(1, 33, task=301, due=True), person(2, 40)], True]},
        {"id": "due-row-mixed", "args": [[person(1, 27, task=301), person(2, 48, due=True), person(3, 90)], True]},
        {"id": "bd-row", "args": [[person(1, 33, task=301, due=True), person(2, 40)], False]},
    ]
    for k in range(120):
        people = [person(i, rnd.choice([0, 8, 27, 27, 48, 68, 90, rnd.randint(-5, 120)]),
                         rnd.random() < 0.3, rnd.random() < 0.2,
                         rnd.choice([None, None, 300 + i]), rnd.random() < 0.4)
                  for i in rnd.sample(range(1, 40), rnd.randint(0, 8))]
        out.append({"id": "r%d" % k, "args": [people, rnd.random() < 0.5]})
    for c in out:
        c["fn"] = "leadFirst"
    return out


def test_the_page_orders_a_row_the_same_way(tmp_path):
    cases = _cases()
    js = _js(cases, tmp_path)
    for case in cases:
        people, *due = case["args"]
        assert js[case["id"]] == weekly.lead_first(people, due=bool(due and due[0])), case["id"]


# ── property: a primary moves a person, never a company ──────────────────────────────────────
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
def test_random_weeks_pick_the_same_companies_with_or_without_primaries(seed):
    rnd = random.Random(seed)
    people = _random_people(rnd)
    busy = set(rnd.sample(range(3000, 3010), rnd.randint(0, 2)))
    leads = {p["id"] for p in people if rnd.random() < 0.35}
    plain = weekly.rank_companies(people, {}, {}, TODAY, busy, WEEK, PAT)
    led = weekly.rank_companies(people, {}, {}, TODAY, busy, WEEK, PAT, leads=leads)
    assert companies_of(led) == companies_of(plain)
    assert [p["kind"] for p in led] == [p["kind"] for p in plain]
    week_plain = weekly.pick_weekly(plain)
    week_led = weekly.pick_weekly(led)
    assert companies_of(week_led) == companies_of(week_plain), "the same rows, in the same order"
    for a, b in zip(led, plain):
        if b["kind"] == "maintenance":
            assert sorted(ids(a["members"])) == sorted(ids(b["members"])), "the same due people"
        could = ids(b["members"]) if b["kind"] == "maintenance" else None
        hit = [m for m in ids(a["members"]) if m in leads]
        if hit:
            assert a["contact_id"] in leads, "a primary leads"
            if could is not None:
                n = len(hit)
                assert set(ids(a["members"])[:n]) == set(hit), "every due primary before the rest"


# ── the Friday build reads the Primary contacts ──────────────────────────────────────────────
# The fixture seed (bd/ops/fixture_seed.py), built on WED NOV 4 for the week of Nov 9. Avery (1) owns
# Lena 27 at Bluestem (16), where Sam 28 is Blair's and Ines 29 Devon's; Marisa 23 (Cottonwood, 12);
# Nora 31 and Hal 30 at Kaw Valley (17), Nora due, Hal not. With no primary: Nora, Lena 68, Marisa 58.
# Sam, never contacted and not confirmed, scores 48.
AVERY = 1
BLUESTEM, KAW = 16, 17


def _primary(db, *contact_ids):
    db.execute("update bd.contacts set primary_at = now(), primary_by = 1 where id = any(%s)", (list(contact_ids),))


def _build(db):
    # Every open row of the seed's week marked Done first, so nothing carries over (#1012) and the
    # batch is picked whole.
    db.execute("update bd.tasks t set status = 'done', done_at = bd_now() from bd.task_batches b"
               " where b.id = t.batch_id and b.owner_id = %s and t.status = 'open'", (AVERY,))
    res = weekly.build_batch(db, AVERY, "2026-11-04", week_start="2026-11-09")
    return [(p["contact_id"], p["kind"]) for p in res["picks"]]


def test_with_no_primary_the_best_scoring_person_leads_the_built_row(bd_seeded, bd_db):
    bd_db.execute("update bd.contacts set owner_id = %s where id = 28", (AVERY,))     # Sam is Avery's too
    assert _build(bd_db) == [(31, "maintenance"), (27, "new"), (23, "followup")]
    assert weekly.load_leads(bd_db, [BLUESTEM, KAW, 12]) == set()


def test_the_friday_build_leads_a_company_with_its_primary(bd_seeded, bd_db):
    bd_db.execute("update bd.contacts set owner_id = %s where id = 28", (AVERY,))
    _primary(bd_db, 28)
    assert _build(bd_db) == [(31, "maintenance"), (28, "new"), (23, "followup")]
    assert weekly.load_leads(bd_db, [BLUESTEM, KAW, 12]) == {28}


def test_with_two_primaries_the_better_scoring_one_leads_the_built_row(bd_seeded, bd_db):
    """Lena (68) and Sam (48) both primary at Bluestem: Lena leads."""
    bd_db.execute("update bd.contacts set owner_id = %s where id = 28", (AVERY,))
    _primary(bd_db, 27, 28)
    assert _build(bd_db) == [(31, "maintenance"), (27, "new"), (23, "followup")]
    assert weekly.load_leads(bd_db, [BLUESTEM]) == {27, 28}


def test_a_primary_someone_else_owns_leads_nothing_on_this_list(bd_seeded, bd_db):
    _primary(bd_db, 28)                          # Sam is Blair's: not on Avery's list
    assert _build(bd_db) == [(31, "maintenance"), (27, "new"), (23, "followup")]


def test_the_loader_reads_only_the_companies_asked_for(bd_seeded, bd_db):
    _primary(bd_db, 27, 31)
    assert weekly.load_leads(bd_db, [BLUESTEM]) == {27}
    assert weekly.load_leads(bd_db, [12, None]) == set()


def test_a_primary_not_due_leaves_the_due_one_on_the_row(bd_seeded, bd_db):
    _primary(bd_db, 30)                          # Hal is not due until Dec 18
    assert _build(bd_db) == [(31, "maintenance"), (27, "new"), (23, "followup")]
