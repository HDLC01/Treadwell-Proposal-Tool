"""Starred accounts on This Week (#860): the weekly build. Seam 1 of the ticket.

GLOSSARY.md "Starred account": a BD account, or now and then a maintenance account, a salesperson has
starred, so that it is on This Week every week, at the top of the Weekly 10, until the star is taken
off. The star overrides the score, the 3-day rest and the split. At most five per salesperson.

THE ORDER OF A WEEK (owner, 2026-12-02): the Starred accounts, then up to 3 due Maintenance
follow-ups, then BD companies by score; never more than 10 rows, never a company twice. A starred
maintenance account counts as a star, not as one of the 3 maintenance slots. Give Me 10 More never
takes a star (it is already on the week). A starred account where the salesperson owns nobody (or
only archived people) is skipped.

  * PURE: weekly.rank_contacts / pick_weekly / rank_companies with `starred` (company ids).
  * THE PAGE'S TWIN: bd-core.js rankContacts / pickWeekly with the same starred ids give the same
    picks (node), on hand-made cases and on random sets.
  * DATABASE: the Friday build reads the owner's stars (companies.starred_by, migration 012) on the
    fixture seed.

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


def kinds(picks):
    return [p["kind"] for p in picks]


def bd_pool(n_new=8, n_follow=8):
    """New people 1.. at companies 1001.., follow-ups 300.. at companies 1300.. (one each)."""
    return ([at(c, 1000 + c["id"]) for c in news(range(1, n_new + 1))] +
            [at(c, 1000 + c["id"]) for c in follows(range(300, 300 + n_follow))])


def due_pool(n):
    """Due maintenance people 100.. at companies 1100.., most overdue first."""
    return [at(mdue(100 + i, "2026-10-%02d" % (1 + i)), 1100 + i) for i in range(n)]


def starred_pool(n, base=900):
    """n starred BD people, low score, tried yesterday (inside the 3-day rest), one company each."""
    return [at(contact(base + i, last_live_at="2026-10-20T10:00:00-05:00", attempts_since_live=1,
                       last_attempt_at=RECENT, touches_this_year=4), 2000 + i) for i in range(n)]


def stars(n):
    return [2000 + i for i in range(n)]


# ── pure: the order of a week ────────────────────────────────────────────────────────────────
def test_a_starred_account_ignores_the_score_and_the_three_day_rest():
    people = bd_pool() + starred_pool(1)
    assert 900 not in ids(weekly.rank_contacts(people, {}, TODAY)), "tried yesterday: rested, normally"
    ranked = weekly.rank_contacts(people, {}, TODAY, starred=stars(1))
    assert ranked[0]["contact_id"] == 900
    assert ranked[0]["starred"] is True and ranked[0]["kind"] == "followup"
    assert ranked[0]["reasons"][0] == "Starred account"
    assert ranked[0]["score"] < ranked[1]["score"], "first whatever its score"
    assert all(r["starred"] is False for r in ranked[1:])


@pytest.mark.parametrize("n_star, n_due, want", [
    (0, 6, (0, 3, 4, 3)),
    (1, 6, (1, 3, 3, 3)),
    (2, 6, (2, 3, 3, 2)),
    (5, 6, (5, 3, 1, 1)),
    (5, 0, (5, 0, 3, 2)),
    (3, 1, (3, 1, 3, 3)),
])
def test_stars_first_then_up_to_three_maintenance_then_bd(n_star, n_due, want):
    """(stars, maintenance, new, follow-ups): never more than 10, the BD room split as before."""
    picks = weekly.pick_weekly(weekly.rank_contacts(bd_pool() + due_pool(n_due) + starred_pool(n_star), {}, TODAY,
                                                    starred=stars(n_star)))
    got = (sum(1 for p in picks if p["starred"]), kinds(picks).count("maintenance"),
           sum(1 for p in picks if p["kind"] == "new" and not p["starred"]),
           sum(1 for p in picks if p["kind"] == "followup" and not p["starred"]))
    assert got == want
    assert len(picks) == 10
    assert [p["starred"] for p in picks] == [True] * n_star + [False] * (10 - n_star), "stars at the top"
    assert kinds(picks)[n_star:n_star + want[1]] == ["maintenance"] * want[1], "then the maintenance"


def test_a_starred_maintenance_account_counts_as_a_star_not_a_maintenance_slot():
    """A due maintenance person at a starred account is the star's row (a BD kind, so the row goes done
    as a BD row does); the 3 maintenance slots still go to three OTHER due accounts."""
    star = at(mdue(150, "2026-09-01"), 2000)
    picks = weekly.pick_weekly(weekly.rank_contacts(bd_pool() + due_pool(5) + [star], {}, TODAY, starred=[2000]))
    assert ids(picks)[0] == 150 and picks[0]["starred"] and picks[0]["kind"] == "new"
    assert ids(picks)[1:4] == [100, 101, 102] and kinds(picks)[1:4] == ["maintenance"] * 3
    assert len(picks) == 10


def test_a_starred_maintenance_account_not_due_is_still_on_the_week():
    star = at(mwait(151), 2000)
    assert 151 not in ids(weekly.rank_contacts([star], {}, TODAY))
    picks = weekly.pick_weekly(weekly.rank_contacts([star], {}, TODAY, starred=[2000]))
    assert ids(picks) == [151] and picks[0]["starred"] and picks[0]["kind"] == "new"


def test_a_starred_person_already_on_the_list_is_not_listed_twice():
    people = bd_pool() + starred_pool(2)
    ranked = weekly.rank_contacts(people, weekly.facts_from_ids([900]), TODAY, starred=stars(2))
    assert 900 not in ids(ranked) and ids(ranked)[0] == 901


def test_give_me_ten_more_never_takes_a_star():
    ranked = weekly.rank_contacts(bd_pool() + starred_pool(2), {}, TODAY, starred=stars(2))
    assert not set(ids(weekly.pick_next(ranked))) & {900, 901}


def test_never_more_than_ten_rows_even_with_too_many_stars():
    """The server keeps a salesperson to 5 stars; the rule itself still never goes past 10."""
    picks = weekly.pick_weekly(weekly.rank_contacts(bd_pool() + starred_pool(12), {}, TODAY, starred=stars(12)))
    assert len(picks) == 10 and all(p["starred"] for p in picks)


def test_stars_go_best_first_among_themselves():
    a = at(contact(901, confirmed=False, importance=3), 2001)     # 68
    b = at(contact(900, confirmed=False), 2000)                    # 48
    picks = weekly.pick_weekly(weekly.rank_contacts([b, a] + bd_pool(), {}, TODAY, starred=[2000, 2001]))
    assert ids(picks)[:2] == [901, 900]


# ── pure: company picks (what the builds use) ────────────────────────────────────────────────
def test_a_starred_company_takes_one_row_with_its_best_person():
    people = [at(contact(900, confirmed=False), 2000), at(contact(901, confirmed=False, importance=3), 2000),
              at(mdue(902), 2000)] + due_pool(3) + bd_pool()
    picks = weekly.rank_companies(people, {}, {}, TODAY, (), WEEK, PAT, starred=[2000])
    first = picks[0]
    assert (first["company_id"], first["contact_id"], first["starred"]) == (2000, 901, True)
    assert [m["contact_id"] for m in first["members"]] == [901], "one task: the star's best person"
    assert [p["company_id"] for p in picks].count(2000) == 1, "never a company twice"
    week = weekly.members(weekly.pick_weekly(picks))
    assert len(week) == 10 and ids(week)[0] == 901 and 902 not in ids(week)
    assert kinds(week)[1:4] == ["maintenance"] * 3


def test_a_busy_starred_company_is_left_out():
    people = [at(contact(900, confirmed=False), 2000)] + bd_pool()
    picks = weekly.rank_companies(people, {}, {}, TODAY, {2000}, WEEK, PAT, starred=[2000])
    assert 2000 not in [p["company_id"] for p in picks]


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


def test_the_starred_reason_is_the_same_in_both_copies(tmp_path):
    """This Week tells the rows the build put there for a star by this first reason (bd-week.js
    isStarPick reads BDCore.STARRED_REASON), so the two copies must say the same words."""
    require_node()
    path = tmp_path / "cases.json"
    path.write_text("[]", encoding="utf-8")
    proc = run_node(HARNESS, CORE, path)
    assert proc.returncode == 0, proc.stderr
    assert last_json_line(proc.stdout)["const_values"]["STARRED_REASON"] == weekly.STARRED_REASON == "Starred account"


def _slim(picks):
    return [(p["contact_id"], p["kind"], p["score"], p["reasons"], bool(p["starred"])) for p in picks]


def _cases():
    out = []
    for n_star, n_due in ((0, 6), (1, 6), (2, 6), (5, 6), (5, 0), (3, 1), (12, 0)):
        people = bd_pool() + due_pool(n_due) + starred_pool(n_star)
        out.append({"id": "w:%d:%d" % (n_star, n_due), "fn": "pickWeekly",
                    "args": [people, None, [], TODAY, 5, 5, None, WEEK, PAT, stars(n_star)]})
        out.append({"id": "r:%d:%d" % (n_star, n_due), "fn": "rankContacts",
                    "args": [people, None, [], TODAY, None, WEEK, PAT, stars(n_star)]})
    maint = bd_pool() + due_pool(5) + [at(mdue(150, "2026-09-01"), 2000), at(mwait(151), 2001)]
    out.append({"id": "w:maint", "fn": "pickWeekly", "args": [maint, None, [], TODAY, 5, 5, None, WEEK, PAT, [2000, 2001]]})
    busy = bd_pool() + starred_pool(2)
    out.append({"id": "w:busy", "fn": "pickWeekly", "args": [busy, None, [900], TODAY, 5, 5, None, WEEK, PAT, stars(2)]})
    out.append({"id": "n:busy", "fn": "pickNext", "args": [busy, None, [], TODAY, 10, None, WEEK, PAT, stars(2)]})
    return out


def _py(case):
    fn, args = case["fn"], case["args"]
    people, _, skip, today = args[:4]
    if fn == "pickWeekly":
        n_new, n_follow, _, week, owner, starred = args[4:10]
    elif fn == "pickNext":
        n, _, week, owner, starred = args[4:9]
    else:
        _, week, owner, starred = args[4:8]
    ranked = weekly.rank_contacts(people, weekly.facts_from_ids(skip), today, week, owner, starred=starred)
    if fn == "pickWeekly":
        return weekly.pick_weekly(ranked, n_new, n_follow)
    if fn == "pickNext":
        return weekly.pick_next(ranked, n)
    return ranked


def test_the_page_picks_the_same_week(tmp_path):
    cases = _cases()
    js = _js(cases, tmp_path)
    for case in cases:
        want = _py(case)
        got = js[case["id"]]
        if case["fn"] == "rankContacts":
            got = [dict(r, contact_id=r["contact"]["id"]) for r in got]
        assert _slim(got) == _slim(want), case["id"]


def _random_cases(n_sets=60, seed=860):
    rnd = random.Random(seed)
    out = []
    for k in range(n_sets):
        people = []
        for i in range(rnd.randint(0, 30)):
            cid = 1 + i
            co = 3000 + rnd.randint(0, 14)
            kind = rnd.random()
            if kind < 0.2:
                c = mdue(cid, rnd.choice([None, "2026-09-01", "2026-10-01"]))
            elif kind < 0.3:
                c = mwait(cid)
            elif kind < 0.6:
                c = contact(cid, confirmed=rnd.random() < 0.5, importance=rnd.choice([1, 2, 3]))
            else:
                c = contact(cid, last_live_at=rnd.choice(["2026-06-01T10:00:00-05:00", "2026-10-20T10:00:00-05:00"]),
                            touches_this_year=1, importance=rnd.choice([1, 3]))
            if rnd.random() < 0.3:
                c.update(last_attempt_at=RECENT, attempts_since_live=1)
            people.append(at(c, co))
        starred = rnd.sample(range(3000, 3015), rnd.randint(0, 5))
        skip = rnd.sample(range(1, 31), rnd.randint(0, 3))
        out.append({"id": "rw:%d" % k, "fn": "pickWeekly", "args": [people, None, skip, TODAY, 5, 5, None, WEEK, PAT, starred]})
    return out


def test_random_weeks_agree_and_keep_the_order(tmp_path):
    cases = _random_cases()
    js = _js(cases, tmp_path)
    for case in cases:
        want = _py(case)
        assert _slim(js[case["id"]]) == _slim(want), case["id"]
        starred = set(case["args"][9])
        flags = [p["starred"] for p in want]
        assert flags == sorted(flags, reverse=True), "stars at the top"
        assert all((p["contact"]["company_id"] in starred) == p["starred"] for p in want)
        assert len(want) <= 10
        assert sum(1 for p in want if p["kind"] == "maintenance") <= 3
        assert not any(p["starred"] and p["kind"] == "maintenance" for p in want)


# ── the Friday build reads the owner's stars ─────────────────────────────────────────────────
# The fixture seed (bd/ops/fixture_seed.py), built on WED NOV 4 for the week of Nov 9. Avery (1) owns
# Dana 21 (Prairie Ridge LLC, 10; tried Nov 2: resting), Marisa 23 (Cottonwood & Sons, 12), Priya 25
# (Cedar Creek, 14; tried Nov 3: resting), Lena 27 (Bluestem, 16) and the maintenance people Hal 30
# and Nora 31 at Kaw Valley (17): Nora was never followed up (due), Hal is not due until Dec 18. Wes 32
# at Osage Plains (18) has no owner. Without stars: Nora (maintenance), then Lena 68, Marisa 58.
AVERY = 1
PRIYA_CO, KAW, OSAGE, BLUESTEM = 14, 17, 18, 16


def _star(db, companies, owner=AVERY):
    db.execute("update bd.companies set starred_by = %s, starred_at = bd_now() where id = any(%s)", (owner, companies))


def _build(db):
    res = weekly.build_batch(db, AVERY, "2026-11-04", week_start="2026-11-09")
    return [(p["contact_id"], p["kind"]) for p in res["picks"]]


def test_without_stars_the_build_is_as_before(bd_seeded, bd_db):
    assert _build(bd_db) == [(31, "maintenance"), (27, "new"), (23, "followup")]


def test_the_friday_build_puts_the_owners_stars_first(bd_seeded, bd_db):
    _star(bd_db, [PRIYA_CO, KAW])
    got = _build(bd_db)
    assert {c for c, _ in got[:2]} & {25} == {25}, "Priya is resting, yet starred"
    assert got[2:] == [(27, "new"), (23, "followup")]
    kaw = [k for c, k in got[:2] if c in (30, 31)]
    assert kaw and kaw[0] != "maintenance", "a starred maintenance account is a star, not a maintenance row"
    assert not any(k == "maintenance" for _, k in got)
    tasks = bd_db.execute("select t.contact_id, t.kind from bd.tasks t join bd.task_batches b on b.id = t.batch_id"
                          " where b.owner_id = %s and b.week_start = '2026-11-09' order by t.id", (AVERY,)).fetchall()
    assert [(t["contact_id"], t["kind"]) for t in tasks] == got, "the stars are the first rows of the batch"


def test_a_star_where_the_owner_has_nobody_is_skipped(bd_seeded, bd_db):
    _star(bd_db, [OSAGE])
    assert _build(bd_db) == [(31, "maintenance"), (27, "new"), (23, "followup")]


def test_a_star_whose_people_are_archived_is_skipped(bd_seeded, bd_db):
    _star(bd_db, [BLUESTEM])
    bd_db.execute("update bd.contacts set archived_at = bd_now() where id = 27")
    assert _build(bd_db) == [(31, "maintenance"), (23, "followup")]


def test_another_salespersons_star_is_not_on_this_list(bd_seeded, bd_db):
    _star(bd_db, [PRIYA_CO], owner=2)
    assert _build(bd_db) == [(31, "maintenance"), (27, "new"), (23, "followup")]


def test_give_me_ten_more_ignores_the_stars(bd_seeded, bd_db):
    """On Wed Nov 4 Give Me 10 More finds Lena 27 and Marisa 23 (Dana and Priya rest, and are on this
    week's list); a star on Cedar Creek does not bring Priya back."""
    _star(bd_db, [PRIYA_CO])
    res = weekly.ten_more(bd_db, AVERY, "2026-11-04")
    assert [p["contact_id"] for p in res["picks"]] == [27, 23]


def test_give_me_ten_more_never_takes_a_company_starred_mid_week(bd_seeded, bd_db):
    """Review #3 (GLOSSARY.md "Give Me 10 More": one starred mid-week waits for the next Weekly 10):
    Bluestem, starred on Wednesday, is not added (Lena 27); Marisa 23 still is."""
    _star(bd_db, [BLUESTEM])
    res = weekly.ten_more(bd_db, AVERY, "2026-11-04")
    assert [p["contact_id"] for p in res["picks"]] == [23]
