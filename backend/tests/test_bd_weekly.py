"""backend/bd/weekly.py: the weekly 10, inside the proposal tool (#807).

Moved from BD's tests/test_weekly.py.

  * PURE (as in BD): task_kind, rank_contacts + pick_weekly + pick_next against bd-core.js (node)
    on the shared WEEKLY_CASES and on random contact sets full of ties, over several weeks and
    owners (the order is score desc, then the week's random tie key, then id asc); the tie hash
    against pinned values; should_run as a table (Thursday 23:59, Friday 15:59 / 16:00, the weekend
    catch-up, Monday, both 2026 DST weeks, run day/hour settings).
  * BD's PARITY block ran the same calls through its in-browser mock (api.js) and compared. The
    mock is gone (#806), so those scenarios are checked here on the fixture seed
    (bd/ops/fixture_seed.py) against lists worked out by hand (below), or on data built in the test.
  * THE WEEK IS AT MOST 10 ROWS (#859): up to 3 due maintenance first, most overdue first (the rest
    wait for a later week), then BD for the room left, shared new : follow-up with new taking the
    odd slot; a not-due one is never picked; the rollover re-creates it each Friday; Give me another
    never adds a maintenance follow-up. Random maintenance-heavy weeks are checked against bd-core.js.
  * DATABASE: the split from settings, no refill, Give me another (one company a press, #1016) never re-adds, the carry-over (#1012:
    last week's open rows carry to the top; tests/test_bd_weekly_carry.py has the rest of its rules),
    the unique index and a real race between two connections (the per-owner advisory lock, and the
    index alone), run_due, the business-day override. A test about the PICK first marks the seed's
    open rows Done (_finish), so nothing carries and the picks are the whole list.

THE FIXTURE SEED, worked by hand with bd/priority.py's rules:
  Avery (1) owns 21, 23, 25, 27 (BD) and 30, 31 (maintenance). Her Friday batch 201 (week of Nov 2)
  holds 301 (Hal 30, open), 302 (Dana 21, open), 303 (Priya 25, done).
  Built on FRI NOV 6 for the week of Nov 9, with 301 and 302 marked Done first (_finish; left open,
  they carry to the top instead, tests/test_bd_weekly_carry.py):
    31 Nora   maintenance, never followed up: due. Never contacted +40, not confirmed +8 = 48.
    21 Dana   tried Nov 2 (4 days ago: out of the 3-day cool-off). Live call Oct 20, 17 days,
              on the team's quarterly BD cadence (her stored 12 a year is not used) 30 x 17 / 91.25
              = 5.6 -> 6; promised Thu Nov 5, past, +50; quote Oct 15 (22 days) +15; key account
              +20; 1 try since live +5 = 96. Follow-up.
    27 Lena   never contacted +40, key account +20, not confirmed +8 = 68. New.
    23 Marisa live meeting Jun 15, 144 days, 30 x 144 / 91.25 = 47, capped at 40; importance 2 +10;
              not confirmed +8 = 58. Follow-up.
    25 Priya  tried Nov 3 (3 days ago: out of the cool-off). Never reached after 1 try +40 +5; not
              confirmed +8 = 53. New.
    30 Hal    maintenance, followed up Aug 20: due on Aug 20 + 120 days = Fri Dec 18. Left out.
    -> 31 (maintenance) first, then the BD side by score: 21, 27, 23, 25.
  On WED NOV 4 (the seed day) Dana (Nov 2) and Priya (Nov 3) are still cooling off, and 30, 21, 25
  are on this week's list, so Give me another finds 27 (68), then 23 (58), then nobody (31 is due, but
  Give me another never adds a maintenance follow-up, #859).
  Blair (2) owns 22, 24, 26, 28, 33, none ever reached or confirmed: 48 each, new. 22 and 33
  are both at Prairie Ridge Builders, Inc. (company 11), which takes one slot (#828): 22's (the
  lower id at a company). The four companies come in the week's random tie order, not by id.

RANDOM AMONG TIES (Hanz, 2026-12-02). Equal scores are ordered by weekly.tie_key(week_start, owner,
company id, else contact id), the same all week (the Friday build, a forced re-run and Give me
another agree) and reshuffled for a new week. Tests that used to read "ties by id" say so where changed.
"""
import datetime as dt
import json
import random
import threading

import pytest

from bd import appsettings, bizdate, weekly
from _node import last_json_line, run_node
from test_bd_core_js import (BAD_WEEKS, CARRY_CASES, CORE, HARNESS, TIE_HASH_CASES, TIES, TODAY, WEEKLY_CASES,
                             carry_args, contact)

AVERY, BLAIR = 1, 2
D = dt.date.fromisoformat


def _harness(cases, tmp_path):
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases), encoding="utf-8")
    proc = run_node(HARNESS, CORE, path)
    assert proc.returncode == 0, "the bd-core harness failed:\n" + proc.stderr
    out = last_json_line(proc.stdout)
    assert out["vm_disagrees"] == []
    return out["results"]


def _slim(picks):
    return [{"contact_id": p["contact_id"], "kind": p["kind"], "score": p["score"], "reason": p["reason"],
             "reasons": p["reasons"]} for p in picks]


# ── pure rules ─────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("c, kind", [
    ({"last_live_at": None}, "new"), ({}, "new"), ({"last_live_at": ""}, "new"),
    ({"last_live_at": "2026-06-01T10:00:00-05:00"}, "followup"),
    ({"last_live_at": dt.datetime(2026, 6, 1, 15, tzinfo=dt.UTC), "confirmed": False}, "followup"),
    ({"last_live_at": None, "confirmed": False}, "new"),
    # a due maintenance contact is a maintenance task whatever its history; not due, it keeps the old kind
    ({"category": "maintenance", "maintenance_due": True, "last_live_at": None}, "maintenance"),
    ({"category": "maintenance", "maintenance_due": True, "last_live_at": "2026-06-01T10:00:00-05:00"}, "maintenance"),
    ({"category": "maintenance", "maintenance_due": False, "last_live_at": "2026-06-01T10:00:00-05:00"}, "followup"),
    ({"category": "maintenance", "last_live_at": None}, "new"),
    ({"category": "bd", "maintenance_due": True, "last_live_at": None}, "new"),
])
def test_task_kind(c, kind):
    assert weekly.task_kind(c) == kind


def _py_pick(fn, args):
    """The Python twin of one bd-core case: pickWeekly(contacts, interactions, skip, today, nNew,
    nFollow, bdCadence, weekStart, ownerId, carried, carriedMaintenance), pickNext(contacts, interactions, skip, today, n,
    bdCadence, weekStart, ownerId) or rankContacts(contacts, interactions, skip, today, bdCadence,
    weekStart, ownerId)."""
    contacts, interactions, skip, today = args[:4]
    assert interactions is None
    rest = list(args[4:]) + [None] * 7
    if fn == "pickWeekly":
        n_new, n_follow, cadence, week, owner, carried, carried_m = rest[:7]
    elif fn == "pickNext":
        n, cadence, week, owner = rest[:4]
    else:
        cadence, week, owner = rest[:3]
    assert cadence is None
    ranked = weekly.rank_contacts(contacts, weekly.facts_from_ids(skip), today, week, owner)
    if fn == "pickWeekly":
        return weekly.pick_weekly(ranked, n_new, n_follow, carried or 0, carried_m or 0)
    if fn == "pickNext":
        return weekly.pick_next(ranked, n)
    return ranked


def _rank_slim(ranked):
    return [(r["contact"]["id"], r["kind"], r["score"], r["reason"], r["reasons"]) for r in ranked]


def _random_sets(n_sets=40, seed=1106):
    """Contact sets with many ties: few distinct importances, dates on a handful of days, people
    sharing a company, and the week and owner of the tie key varied (none: today's week)."""
    rnd = random.Random(seed)
    cases = []
    days = [TODAY, "2026-11-06", "2026-03-06", "2026-03-13", "2026-10-30", "2026-11-01"]
    weeks = [None, "2026-11-02", "2026-11-09", "2026-11-30", "2027-01-04"]
    for k in range(n_sets):
        today = rnd.choice(days)
        base = dt.date.fromisoformat(today)
        contacts = []
        for _ in range(rnd.randint(0, 35)):
            cid = rnd.randint(1, 400)
            if any(c["id"] == cid for c in contacts):
                continue
            live = None
            if rnd.random() < 0.55:
                live = bizdate.to_iso_central(dt.datetime.combine(
                    base - dt.timedelta(days=rnd.choice([3, 30, 91, 200, 400])), dt.time(10, 0)).replace(tzinfo=bizdate.BIZ_TZ))
            attempt = None
            if rnd.random() < 0.4:
                attempt = bizdate.to_iso_central(dt.datetime.combine(
                    base - dt.timedelta(days=rnd.choice([0, 1, 2, 3, 9])), dt.time(9, 0)).replace(tzinfo=bizdate.BIZ_TZ))
            contacts.append(contact(cid, rnd.choice([2, 4, 4, 6]), confirmed=rnd.random() < 0.7,
                                    importance=rnd.choice([1, 1, 2, 3]), last_live_at=live,
                                    last_attempt_at=attempt, attempts_since_live=rnd.choice([0, 0, 1, 2]),
                                    category=rnd.choice(["bd", "bd", "maintenance"]),
                                    company_id=rnd.choice([None, None, 901, 902, 903, cid + 1000]),
                                    promised_date=rnd.choice([None, None, None, (base + dt.timedelta(days=rnd.choice([-2, 0, 5]))).isoformat()])))
        rnd.shuffle(contacts)
        ids = [c["id"] for c in contacts]
        skip = rnd.sample(ids, min(len(ids), rnd.randint(0, 6)))
        n_new = rnd.choice([None, 0, 2, 5, 7, 10])
        week, owner = rnd.choice(weeks), rnd.choice([None, 1, 7, 380])
        tail = [] if week is None else [None, week, owner]
        if n_new is None:
            args = [contacts, None, skip, today] + ([None, None] + tail if tail else [])
        else:
            args = [contacts, None, skip, today, n_new, 10 - n_new] + tail
        cases.append({"id": "w%d" % k, "fn": "pickWeekly", "args": args})
        cases.append({"id": "n%d" % k, "fn": "pickNext", "args": [contacts, None, skip, today, rnd.choice([3, 10])] + tail})
        cases.append({"id": "r%d" % k, "fn": "rankContacts", "args": [contacts, None, skip, today] + tail})
    return cases


def _random_capped_sets(n_sets=40, seed=859):
    """Weeks with 0 to 14 DUE maintenance contacts (some never followed up, many sharing a due date),
    a few waiting ones and up to 20 BD people, some already on the list: the cap of 10, the 5
    maintenance and the shared BD room (#859)."""
    rnd = random.Random(seed)
    cases = []
    for k in range(n_sets):
        contacts, used = [], set()
        def fresh():
            while True:
                cid = rnd.randint(1, 600)
                if cid not in used:
                    used.add(cid)
                    return cid
        for _ in range(rnd.randint(0, 14)):
            d = rnd.choice([None, "2026-08-01", "2026-09-15", "2026-09-15", "2026-10-20", TODAY])
            contacts.append(due(fresh(), d, company_id=rnd.choice([None, 950, 951, None])))
        for _ in range(rnd.randint(0, 3)):
            contacts.append(waiting(fresh()))
        for _ in range(rnd.randint(0, 20)):
            live = rnd.choice([None, None, "2026-01-05T10:00:00-06:00", "2026-06-01T10:00:00-05:00"])
            contacts.append(contact(fresh(), 4, importance=rnd.choice([1, 2, 3]), last_live_at=live,
                                    confirmed=rnd.random() < 0.6, company_id=rnd.choice([None, 960, 961])))
        rnd.shuffle(contacts)
        ids = [c["id"] for c in contacts]
        skip = rnd.sample(ids, min(len(ids), rnd.randint(0, 4)))
        n_new = rnd.choice([0, 3, 5, 6, 10])
        tail = [None, rnd.choice(["2026-11-02", "2026-11-30"]), rnd.choice([1, 7])]
        cases.append({"id": "cw%d" % k, "fn": "pickWeekly", "args": [contacts, None, skip, TODAY, n_new, 10 - n_new] + tail})
        cases.append({"id": "cd%d" % k, "fn": "pickWeekly", "args": [contacts, None, skip, TODAY]})
        cases.append({"id": "cn%d" % k, "fn": "pickNext", "args": [contacts, None, skip, TODAY, rnd.choice([3, 10])] + tail})
    return cases


def test_the_capped_week_matches_bd_core_js_and_never_passes_ten(tmp_path):
    """The server's copy and the page's agree on maintenance-heavy weeks, and every week keeps the
    rule: at most 10 rows, at most 3 maintenance and those first, Give me another never maintenance."""
    cases = _random_capped_sets()
    results = _harness(cases, tmp_path)
    capped = 0
    for case in cases:
        got = _py_pick(case["fn"], case["args"])
        assert _slim(got) == _slim(results[case["id"]]), case["id"]
        kinds = _kinds(got)
        if case["fn"] == "pickNext":
            assert "maintenance" not in kinds, case["id"]
            continue
        m = kinds.count("maintenance")
        assert len(got) <= 10 and m <= weekly.MAX_MAINTENANCE, case["id"]
        assert kinds[:m] == ["maintenance"] * m, case["id"]
        capped += m == weekly.MAX_MAINTENANCE
    assert capped >= 10, "the random sets should often hit the maintenance cap"


def test_the_carried_room_matches_bd_core_js(tmp_path):
    """#1012: the server's pick_weekly and the page's pickWeekly leave the same room for carried rows
    (max(0, 10 - carried), at most 3 - carried maintenance), on the parity table and on the capped
    random weeks with a random carried count."""
    rnd = random.Random(1012)
    cases = [{"id": "carry:" + c[0], "fn": "pickWeekly", "args": carry_args(*c[1:5])} for c in CARRY_CASES]
    for case in _random_capped_sets(n_sets=30, seed=1012):
        if case["fn"] == "pickWeekly":
            args = (list(case["args"]) + [None] * 9)[:9]
            carried = rnd.choice([0, 1, 2, 4, 7, 9, 10, 11])
            cases.append({"id": "r" + case["id"], "fn": "pickWeekly",
                          "args": args + [carried, rnd.randint(0, min(carried, 4))]})
    results = _harness(cases, tmp_path)
    for case in cases:
        got = _py_pick(case["fn"], case["args"])
        assert _slim(got) == _slim(results[case["id"]]), case["id"]
        carried, carried_m = case["args"][9], case["args"][10]
        n_new, n_follow = case["args"][4], case["args"][5]
        cap = 10 if n_new is None else n_new + n_follow
        assert len(got) <= max(0, cap - carried), case["id"]
        assert _kinds(got).count("maintenance") <= max(0, weekly.MAX_MAINTENANCE - carried_m), case["id"]


def test_pick_weekly_leaves_room_for_the_carried_rows():
    """pick_weekly(ranked, n_new, n_follow, carried, carried_maintenance) on the CARRY_CASES table."""
    for cid, mix, carried, carried_m, split, want in CARRY_CASES:
        args = carry_args(mix, carried, carried_m, split)
        kinds = _kinds(_py_pick("pickWeekly", args))
        assert (kinds.count("maintenance"), kinds.count("new"), kinds.count("followup")) == want, cid


def test_bd_split_matches_the_pinned_table():
    from test_bd_core_js import BD_SPLIT_CASES, BD_SPLIT_WANT
    assert [list(weekly.bd_split(*c)) for c in BD_SPLIT_CASES] == BD_SPLIT_WANT


def test_picks_match_bd_core_js_on_the_shared_and_random_cases(tmp_path):
    cases = [{"id": "shared:" + cid, "fn": "pickWeekly", "args": args} for cid, args, *_ in WEEKLY_CASES]
    cases.append({"id": "shared:next", "fn": "pickNext",
                  "args": [WEEKLY_CASES[0][1][0], None, [1, 2], TODAY, 10]})
    cases += _random_sets()
    # The 380 tied people of an A-Z import, ranked and picked for several weeks and owners.
    for k in range(6):
        week = bizdate.add_days(D("2026-11-30"), 7 * k).isoformat()
        for owner in (7, 8):
            tail = [None, week, owner]
            cases.append({"id": "tw%d:%d" % (k, owner), "fn": "pickWeekly", "args": [TIES, None, [], TODAY, 5, 5] + tail})
            cases.append({"id": "tn%d:%d" % (k, owner), "fn": "pickNext", "args": [TIES, None, [3, 4], TODAY, 10] + tail})
            cases.append({"id": "tr%d:%d" % (k, owner), "fn": "rankContacts", "args": [TIES, None, [], TODAY] + tail})
    results = _harness(cases, tmp_path)
    ties = 0
    for case in cases:
        if case["fn"] == "rankContacts":
            assert _rank_slim(_py_pick(case["fn"], case["args"])) == _rank_slim(results[case["id"]]), case["id"]
            continue
        want = _slim(results[case["id"]])
        got = _slim(_py_pick(case["fn"], case["args"]))
        assert got == want, case["id"]
        scores = [p["score"] for p in got]
        ties += len(scores) - len(set(scores))
    assert ties > 50, "the random sets should exercise the tie-break"


def test_pick_weekly_split_and_fill():
    def ranked(n_new, n_follow):
        out = [{"contact_id": i, "kind": "new", "score": 50 - i} for i in range(1, n_new + 1)]
        out += [{"contact_id": 100 + i, "kind": "followup", "score": 49 - i} for i in range(1, n_follow + 1)]
        return sorted(out, key=lambda r: (-r["score"], r["contact_id"]))

    def kinds(picks):
        return [p["kind"] for p in picks].count("new"), [p["kind"] for p in picks].count("followup")

    assert kinds(weekly.pick_weekly(ranked(8, 8))) == (5, 5)
    assert kinds(weekly.pick_weekly(ranked(2, 12))) == (2, 8)          # short new: follow-ups fill
    assert kinds(weekly.pick_weekly(ranked(12, 1))) == (9, 1)          # short follow-ups: new fill
    assert kinds(weekly.pick_weekly(ranked(3, 2))) == (3, 2)           # fewer than 10: all of them
    assert kinds(weekly.pick_weekly(ranked(8, 8), 7, 3)) == (7, 3)
    assert kinds(weekly.pick_weekly(ranked(8, 8), 10, 0)) == (8, 2)
    assert weekly.pick_weekly([]) == []
    picks = weekly.pick_weekly(ranked(8, 8))
    assert [p["score"] for p in picks] == sorted((p["score"] for p in picks), reverse=True)
    assert len(weekly.pick_next(ranked(8, 8))) == 10 and len(weekly.pick_next(ranked(8, 8), 3)) == 3


# ── maintenance, pinned to the top (pure) ──────────────────────────────────────────────────────
def due(cid, due_date=None, **kw):
    """A DUE maintenance contact as the view hands it over; never followed up when due_date is None."""
    return contact(cid, 3, category="maintenance", maintenance_due=True, maintenance_due_date=due_date,
                   last_followup_at="2026-07-01T10:00:00-05:00" if due_date else None, **kw)


def waiting(cid, **kw):
    """A maintenance contact that is NOT due yet."""
    return contact(cid, 3, category="maintenance", maintenance_due=False, maintenance_due_date="2027-01-29",
                   last_followup_at="2026-10-01T10:00:00-05:00", **kw)


def _bd(n_new, n_follow, first=1):
    """BD contacts: n_new never reached (score 40 + importance), n_follow reached long ago."""
    out = [contact(first + i, 4, importance=2 + (i % 2)) for i in range(n_new)]
    out += [contact(first + 100 + i, 4, last_live_at="2026-01-05T10:00:00-06:00") for i in range(n_follow)]
    return out


def _ids(picks):
    return [p["contact_id"] for p in picks]


def _kinds(picks):
    return [p["kind"] for p in picks]


def test_pick_weekly_maintenance_first():
    contacts = _bd(8, 8) + [due(500, "2026-10-01"), due(501, "2026-09-15"), waiting(502)]
    ranked = weekly.rank_contacts(contacts, {}, TODAY)
    picks = weekly.pick_weekly(ranked)
    # the two due maintenance contacts, most overdue first, then BD for the other 8: 4 new + 4
    # follow-ups by score (#859: the week is at most 10 rows, maintenance inside them)
    assert _ids(picks)[:2] == [501, 500]
    assert _kinds(picks)[:2] == ["maintenance", "maintenance"]
    assert len(picks) == 10
    bd = picks[2:]
    assert _kinds(bd).count("new") == 4 and _kinds(bd).count("followup") == 4
    # Best first; equal scores keep the ranking's order (the week's random tie key; it was the
    # contact id until 2026-12-02, when Hanz chose random among ties).
    assert [p["score"] for p in bd] == sorted((p["score"] for p in bd), reverse=True)
    assert _ids(bd) == [r["contact_id"] for r in ranked if r in bd]
    # the not-due one is nowhere
    assert 502 not in _ids(weekly.pick_weekly(ranked, 100, 100)) and 502 not in _ids(ranked)
    # a maintenance task: normal score, the due reason first, the top two as the chip
    first = picks[0]
    assert first["reasons"][0] == "Follow-up was due Tue, Sep 15"
    assert first["reason"].startswith("Follow-up was due Tue, Sep 15. ")
    assert first["score"] == weekly.priority.score(first["contact"], {"has_open_task": False}, TODAY)["score"]
    assert first["reasons"][1:] == weekly.priority.score(first["contact"], {}, TODAY)["reasons"]


def _due_many(n):
    """n due maintenance contacts 500.., the lower id the more overdue (Jun 1, Jun 2, ...)."""
    return [due(500 + i, "2026-%02d-%02d" % (6 + i // 20, 1 + i % 20)) for i in range(n)]


def _split(picks):
    k = _kinds(picks)
    return k.count("maintenance"), k.count("new"), k.count("followup")


# (case, due maintenance, BD new, BD follow-ups, want: maintenance, new, follow-ups) (#859)
CAP_CASES = [
    ("six_due", 6, 8, 8, (3, 4, 3)),               # the other 3 come next week; new takes the odd slot
    ("two_due", 2, 8, 8, (2, 4, 4)),
    ("twelve_due", 12, 8, 8, (3, 4, 3)),           # never more than 10 rows
    ("none_due", 0, 8, 8, (0, 5, 5)),
    ("three_due", 3, 8, 8, (3, 4, 3)),
    ("one_due", 1, 8, 8, (1, 5, 4)),
    ("short_new_side", 2, 1, 12, (2, 1, 7)),       # the short side is filled from the other
    ("short_follow_side", 3, 12, 0, (3, 7, 0)),
    ("too_few_companies", 1, 2, 3, (1, 2, 3)),     # the week is simply shorter
    ("only_maintenance", 7, 0, 0, (3, 0, 0)),
]


@pytest.mark.parametrize("cid, n_due, n_new, n_follow, want", CAP_CASES, ids=[c[0] for c in CAP_CASES])
def test_the_week_holds_at_most_ten_rows_up_to_three_maintenance(cid, n_due, n_new, n_follow, want):
    picks = weekly.pick_weekly(weekly.rank_contacts(_bd(n_new, n_follow) + _due_many(n_due), {}, TODAY))
    assert _split(picks) == want
    assert len(picks) <= 10
    # maintenance first, most overdue first; the ones left over are the least overdue
    m = want[0]
    assert _ids(picks)[:m] == [500 + i for i in range(m)]
    assert "maintenance" not in _kinds(picks)[m:]


def test_maintenance_left_over_waits_for_a_later_week_in_the_same_order():
    """Six due: the 3 most overdue this week; once they are followed up (no longer due), the other 3
    head next week's maintenance, ahead of the two that fell due since."""
    this_week = weekly.pick_weekly(weekly.rank_contacts(_bd(8, 8) + _due_many(6), {}, TODAY))
    assert [p for p in _ids(this_week) if p >= 500] == [500, 501, 502]
    next_week = weekly.pick_weekly(weekly.rank_contacts(_bd(8, 8) + _due_many(6)[3:] + _due_many(8)[6:], {}, TODAY))
    assert [p for p in _ids(next_week) if p >= 500] == [503, 504, 505]


def test_only_waiting_maintenance_gives_nothing():
    assert weekly.pick_weekly(weekly.rank_contacts([waiting(1), waiting(2)], {}, TODAY)) == []


def test_a_custom_split_shares_the_bd_room_the_same_way():
    """weekly.new_count / followup_count (they add up to 10) say how the BD room is shared; the room
    is what the maintenance rows leave, the new side takes the odd slot."""
    contacts = _bd(10, 10) + _due_many(3)
    ranked = weekly.rank_contacts(contacts, {}, TODAY)
    assert _split(weekly.pick_weekly(ranked, 6, 4)) == (3, 5, 2)        # room 7: 7 x 6/10 = 4.2 -> 5
    assert _split(weekly.pick_weekly(ranked, 10, 0)) == (3, 7, 0)
    assert _split(weekly.pick_weekly(ranked, 0, 10)) == (3, 0, 7)
    # The settings always add up to 10; this only checks the function's maths: a total under 3
    # caps the maintenance too.
    assert _split(weekly.pick_weekly(weekly.rank_contacts(_bd(8, 8) + _due_many(13), {}, TODAY), 1, 1)) == (2, 0, 0)


def test_maintenance_order_is_most_overdue_first_never_followed_up_first():
    contacts = [due(9, "2026-10-20"), due(7, "2026-09-01"), due(5), due(3), due(8, "2026-10-20"),
                contact(1, importance=3, confirmed=False), waiting(11)]
    ranked = weekly.rank_contacts(contacts, {}, TODAY)
    # never followed up (lower id first), then the earliest date, a shared date by id, then BD
    assert _ids(ranked) == [3, 5, 7, 8, 9, 1]
    assert [r["reasons"][0] for r in ranked[:5]] == [
        "No follow-up logged yet", "No follow-up logged yet", "Follow-up was due Tue, Sep 1",
        "Follow-up was due Tue, Oct 20", "Follow-up was due Tue, Oct 20"]
    # a due maintenance contact with a LOW score still beats a BD contact with a high one
    assert ranked[0]["score"] < ranked[-1]["score"]
    # due today says so
    assert weekly.rank_contacts([due(1, TODAY)], {}, TODAY)[0]["reasons"][0] == "Follow-up due today"
    # a database row holds a date, not text: same order
    rows = [dict(c, maintenance_due_date=(dt.date.fromisoformat(c["maintenance_due_date"])
                                          if c.get("maintenance_due_date") else None)) for c in contacts]
    assert _ids(weekly.rank_contacts(rows, {}, TODAY)) == _ids(ranked)


def test_maintenance_on_a_list_is_skipped():
    contacts = [due(1, "2026-10-01"), due(2, "2026-10-02"), contact(3)]
    ranked = weekly.rank_contacts(contacts, weekly.facts_from_ids([1]), TODAY)
    assert _ids(ranked) == [2, 3]


def test_pick_next_is_the_same_ranking_and_never_adds_maintenance():
    contacts = _bd(8, 8) + [due(500, "2026-10-01"), due(501, "2026-09-15")]
    ranked = weekly.rank_contacts(contacts, {}, TODAY)
    nxt = weekly.pick_next(ranked)
    assert "maintenance" not in _kinds(nxt) and len(nxt) == 10
    assert _ids(nxt) == [r["contact_id"] for r in ranked if r["kind"] != "maintenance"][:10]
    assert _ids(weekly.pick_next(ranked, 1)) == _ids(nxt)[:1]
    # nobody but due maintenance left: nothing
    assert weekly.pick_next(weekly.rank_contacts([due(500), due(501, "2026-10-01")], {}, TODAY)) == []


# ── random among ties, the same all week (Hanz, 2026-12-02) ──────────────────────────────────
WEEK_A, PAT = "2026-11-30", 7


def test_tie_hash_matches_the_pinned_values():
    for cid, text, want in TIE_HASH_CASES:
        assert weekly.tie_hash(text) == want, cid
    assert weekly.tie_key(WEEK_A, PAT, {"id": 1001}) == 651594844                 # "2026-11-30:7:p:1001"
    assert weekly.tie_key(D(WEEK_A), {"id": PAT}, {"id": 1001}) == 651594844      # a date and a users row too
    assert weekly.tie_key(WEEK_A, None, {"id": 1001}) == 4273440469               # "2026-11-30::p:1001"
    assert weekly.tie_key(WEEK_A, PAT, {"id": 1, "company_id": 1001}) == 2901349838   # "2026-11-30:7:co:1001"
    assert all(0 <= weekly.tie_hash("x" * n) <= 0xFFFFFFFF for n in range(0, 200, 7))


def test_a_person_without_a_company_and_a_company_of_the_same_number_get_different_keys():
    """Contact 5000 with no company and company 5000 used to share the tie key of "...:5000"; they
    are "p:5000" and "co:5000" now, the same numbers as bd-core.js (TIE_HASH_CASES)."""
    person = weekly.tie_key(WEEK_A, PAT, {"id": 5000, "company_id": None})
    company = weekly.tie_key(WEEK_A, PAT, {"id": 1, "company_id": 5000})
    assert person == 756570715                                                   # "2026-11-30:7:p:5000"
    assert company == 3589579351                                                 # "2026-11-30:7:co:5000"
    assert person != company
    assert weekly.tie_key(WEEK_A, PAT, {"id": 5000}) == person                   # no company_id at all


def test_tie_key_refuses_a_week_that_is_not_exactly_a_date():
    """bd-core.js's tieKey refuses the same weeks (test_bd_core_js BAD_WEEKS)."""
    for week in BAD_WEEKS + [dt.datetime(2026, 11, 30, 9, 0)]:
        with pytest.raises(ValueError):
            weekly.tie_key(week, PAT, {"id": 1001})


def test_ties_are_random_not_by_id_or_name_yet_the_same_all_week():
    ranked = weekly.rank_contacts(TIES, {}, TODAY, WEEK_A, PAT)
    ids = _ids(ranked)
    assert sorted(ids) == list(range(1, 381))
    assert ids != sorted(ids) and ids != sorted(ids, reverse=True), "ties must not be in id order"
    names = [r["contact"]["name"] for r in ranked]
    assert names != sorted(names), "ties must not be alphabetical"
    assert len({n[0] for n in names[:10]}) >= 4, "the first ten should mix the alphabet, not start at A"
    # exactly the tie key's order, then the id
    assert ids == sorted(range(1, 381), key=lambda i: (weekly.tie_key(WEEK_A, PAT, {"id": i}), i))
    # the same for the whole week, whatever the input order or the argument types
    assert _ids(weekly.rank_contacts(TIES, {}, TODAY, WEEK_A, PAT)) == ids
    assert _ids(weekly.rank_contacts(TIES[::-1], {}, TODAY, D(WEEK_A), {"id": PAT})) == ids
    # another week, another salesperson: another shuffle
    assert _ids(weekly.rank_contacts(TIES, {}, TODAY, "2026-12-07", PAT)) != ids
    assert _ids(weekly.rank_contacts(TIES, {}, TODAY, WEEK_A, 8)) != ids
    # no week given: today's week (TODAY is Wed 2026-11-04, so Monday 2026-11-02)
    assert _ids(weekly.rank_contacts(TIES, {}, TODAY)) == _ids(weekly.rank_contacts(TIES, {}, TODAY, "2026-11-02"))
    # eight weeks, eight different tens
    tens = {tuple(_ids(weekly.pick_weekly(weekly.rank_contacts(TIES, {}, TODAY, bizdate.add_days(D(WEEK_A), 7 * k), PAT))))
            for k in range(8)}
    assert len(tens) == 8


def test_a_higher_score_still_always_comes_first():
    """Random only among EQUAL scores: a promised call and a key account still lead, every week."""
    promised = contact(1001, last_live_at="2026-06-01T10:00:00-05:00", promised_date="2026-11-03")
    key = contact(1000, confirmed=False, importance=3)                     # 40 + 20 + 8 = 68
    for k in range(8):
        week = bizdate.add_days(D(WEEK_A), 7 * k)
        ranked = weekly.rank_contacts(TIES + [key, promised], {}, TODAY, week, PAT)
        assert _ids(ranked)[:2] == [1001, 1000]
        scores = [r["score"] for r in ranked]
        assert scores == sorted(scores, reverse=True)
        assert _ids(weekly.pick_weekly(ranked))[:2] == [1001, 1000]
    for case in _random_sets(n_sets=30, seed=1202):
        got = _py_pick(case["fn"], case["args"])
        bd = [p["score"] for p in got if p["kind"] != "maintenance"]
        assert bd == sorted(bd, reverse=True), case["id"]


def test_company_picks_break_ties_by_company_at_random():
    """rank_companies (#828): 30 made-up companies of two tied people each, and one company with a key
    account. The key account's company leads; the rest come in the week's tie order of their company
    ids, each led by its lower id; pick_next's next 10 (what ten Give me another presses add) and the Friday split follow that order."""
    people = [contact(i, confirmed=False, company_id=700 + (i + 1) // 2) for i in range(1, 61)]
    people.append(contact(61, confirmed=False, importance=3, company_id=799))
    picks = weekly.rank_companies(people, {}, {}, TODAY, (), WEEK_A, PAT)
    cos = [p["company_id"] for p in picks]
    assert cos[0] == 799
    assert cos[1:] == sorted(range(701, 731), key=lambda co: (weekly.tie_key(WEEK_A, PAT, {"company_id": co}), co))
    assert cos[1:] != sorted(cos[1:]), "companies must not be in id order"
    assert all(p["contact_id"] == 2 * (p["company_id"] - 700) - 1 for p in picks[1:]), "the lower id leads a company"
    assert [p["company_id"] for p in weekly.rank_companies(people[::-1], {}, {}, TODAY, (), D(WEEK_A), PAT)] == cos
    assert [p["company_id"] for p in weekly.rank_companies(people, {}, {}, TODAY, (), "2026-12-07", PAT)] != cos
    assert [p["company_id"] for p in weekly.pick_weekly(picks)] == cos[:10]
    # a busy company (already on the list) is left out; the others keep their order
    rest = weekly.rank_companies(people, {}, {}, TODAY, set(cos[:10]), WEEK_A, PAT)
    assert [p["company_id"] for p in weekly.pick_next(rest)] == cos[10:20]


def test_maintenance_picks_match_bd_core_js(tmp_path):
    contacts = [due(9, "2026-10-20"), due(7, "2026-09-01"), due(5), due(3), due(8, "2026-10-20"), waiting(11),
                due(12, TODAY)] + _bd(8, 8)
    cases = [
        {"id": "w", "fn": "pickWeekly", "args": [contacts, None, [], TODAY]},
        {"id": "w_skip", "fn": "pickWeekly", "args": [contacts, None, [3, 1], TODAY]},
        {"id": "w_split", "fn": "pickWeekly", "args": [contacts, None, [], TODAY, 2, 1]},
        {"id": "n", "fn": "pickNext", "args": [contacts, None, [], TODAY, 10]},
        {"id": "n3", "fn": "pickNext", "args": [contacts, None, [], TODAY, 3]},
        {"id": "n_skip", "fn": "pickNext", "args": [contacts, None, [3, 5, 100], TODAY, 10]},
    ]
    results = _harness(cases, tmp_path)
    for case in cases:
        assert _slim(_py_pick(case["fn"], case["args"])) == _slim(results[case["id"]]), case["id"]


def test_weekly_settings_defaults():
    assert weekly.weekly_settings({}) == {"new_count": 5, "followup_count": 5, "run_day": "friday",
                                          "run_hour": 16, "enabled": True}
    w = weekly.weekly_settings({"weekly": {"new_count": 6, "followup_count": 4, "run_day": "Saturday",
                                           "run_hour": 9, "enabled": False}})
    assert w == {"new_count": 6, "followup_count": 4, "run_day": "saturday", "run_hour": 9, "enabled": False}
    assert weekly.weekly_settings(appsettings.defaults())["run_hour"] == 16


# ── should_run ─────────────────────────────────────────────────────────────────────────────────
SHOULD_RUN = [
    # (id, now, last_run_week, kwargs, expected week_start or None)
    ("thursday_23_59", "2026-11-05T23:59:59-06:00", None, {}, None),
    ("friday_15_59", "2026-11-06T15:59:59-06:00", None, {}, None),
    ("friday_16_00", "2026-11-06T16:00:00-06:00", None, {}, "2026-11-09"),
    ("friday_16_00_last_week_built", "2026-11-06T16:00:00-06:00", "2026-11-02", {}, "2026-11-09"),
    ("friday_16_00_already_built", "2026-11-06T16:00:00-06:00", "2026-11-09", {}, None),
    ("friday_23_59", "2026-11-06T23:59:59-06:00", "2026-11-02", {}, "2026-11-09"),
    ("saturday_catch_up", "2026-11-07T09:00:00-06:00", "2026-11-02", {}, "2026-11-09"),
    ("sunday_catch_up", "2026-11-08T23:59:59-06:00", None, {}, "2026-11-09"),
    ("saturday_done", "2026-11-07T09:00:00-06:00", "2026-11-09", {}, None),
    ("monday_new_week", "2026-11-09T00:00:00-06:00", "2026-11-02", {}, None),
    ("utc_input_15_59_cst", "2026-11-06T21:59:59Z", None, {}, None),
    ("utc_input_16_00_cst", "2026-11-06T22:00:00Z", None, {}, "2026-11-09"),
    ("naive_is_central", dt.datetime(2026, 11, 6, 16, 0), None, {}, "2026-11-09"),
    ("aware_datetime", dt.datetime(2026, 11, 6, 22, 0, tzinfo=dt.UTC), None, {}, "2026-11-09"),
    # Spring forward (Sun 2026-03-08): Friday Mar 6 is CST (UTC-6), Friday Mar 13 is CDT (UTC-5).
    ("dst_spring_fri_before_15_59", "2026-03-06T21:59:00Z", None, {}, None),
    ("dst_spring_fri_before_16_00", "2026-03-06T22:00:00Z", None, {}, "2026-03-09"),
    ("dst_spring_sunday_after_jump", "2026-03-08T03:30:00-05:00", None, {}, "2026-03-09"),
    ("dst_spring_fri_after_15_59", "2026-03-13T20:59:00Z", "2026-03-09", {}, None),
    ("dst_spring_fri_after_16_00", "2026-03-13T21:00:00Z", "2026-03-09", {}, "2026-03-16"),
    # Fall back (Sun 2026-11-01): Friday Oct 30 is CDT, Friday Nov 6 is CST.
    ("dst_fall_fri_before_15_59", "2026-10-30T20:59:00Z", None, {}, None),
    ("dst_fall_fri_before_16_00", "2026-10-30T21:00:00Z", None, {}, "2026-11-02"),
    ("dst_fall_repeated_hour", "2026-11-01T01:30:00-06:00", "2026-10-26", {}, "2026-11-02"),
    ("dst_fall_fri_after_15_30_cst", "2026-11-06T21:30:00Z", "2026-11-02", {}, None),
    # Settings: off, another day and hour.
    ("disabled", "2026-11-06T17:00:00-06:00", None, {"enabled": False}, None),
    ("saturday_9_before", "2026-11-07T08:59:00-06:00", None, {"run_day": "saturday", "run_hour": 9}, None),
    ("saturday_9_at", "2026-11-07T09:00:00-06:00", None, {"run_day": "saturday", "run_hour": 9}, "2026-11-09"),
    ("friday_hour_18", "2026-11-06T17:00:00-06:00", None, {"run_hour": 18}, None),
    ("sunday_midnight", "2026-11-08T00:00:00-06:00", None, {"run_day": "sunday", "run_hour": 0}, "2026-11-09"),
    ("sunday_23_built", "2026-11-08T23:00:00-06:00", "2026-11-09", {"run_day": "sunday", "run_hour": 0}, None),
    ("sunday_run_next_monday", "2026-11-09T08:00:00-06:00", "2026-11-09", {"run_day": "sunday", "run_hour": 0}, None),
]


@pytest.mark.parametrize("cid, now, last, kw, want", SHOULD_RUN, ids=[s[0] for s in SHOULD_RUN])
def test_should_run(cid, now, last, kw, want):
    got = weekly.should_run(now, D(last) if isinstance(last, str) else last, **kw)
    assert got == (D(want) if want else None)


def test_should_run_refuses_bad_settings():
    with pytest.raises(ValueError):
        weekly.should_run("2026-11-06T16:00:00-06:00", None, run_day="funday")
    # Finding: a run day before Friday built NEXT week's list and its rollover snoozed the list
    # still being worked (a Monday run snoozed the whole list on the Monday it starts). Only the
    # end of the week may hold the run.
    for day in ("monday", "tuesday", "wednesday", "thursday"):
        with pytest.raises(ValueError):
            weekly.should_run("2026-11-09T08:00:00-06:00", "2026-11-09", run_day=day, run_hour=8)
    assert weekly.ALLOWED_RUN_DAYS == ("friday", "saturday", "sunday")
    with pytest.raises(ValueError):
        weekly.should_run("2026-11-06T16:00:00-06:00", None, run_hour=24)


def test_run_moment_follows_dst():
    assert weekly.run_moment(D("2026-03-04")).astimezone(dt.UTC).hour == 22     # CST
    assert weekly.run_moment(D("2026-03-11")).astimezone(dt.UTC).hour == 21     # CDT
    assert weekly.run_moment(D("2026-10-28")).astimezone(dt.UTC).hour == 21     # CDT
    assert weekly.run_moment(D("2026-11-04")).astimezone(dt.UTC).hour == 22     # CST


# ── the database ───────────────────────────────────────────────────────────────────────────────
def _tasks(db, batch_id):
    return db.execute("select * from bd.tasks where batch_id = %s order by id", (batch_id,)).fetchall()


def _picked(db, batch_id):
    return [(r["contact_id"], r["kind"]) for r in _tasks(db, batch_id)]


def _finish(db, owner=AVERY):
    """Every open row on the owner's lists marked Done, as RJ finishing his week: nothing carries over
    (#1012), so the next Friday batch is picked whole."""
    db.execute("update bd.tasks t set status = 'done', done_at = bd_now() from bd.task_batches b"
               " where b.id = t.batch_id and b.owner_id = %s and t.status = 'open'", (owner,))


AVERYS_NOV_9 = [(31, "maintenance", 48), (21, "followup", 96), (27, "new", 68), (23, "followup", 58),
                (25, "new", 53)]


def test_the_friday_build_on_the_fixture_seed(bd_seeded, bd_db, bd_today):
    day = bd_today("2026-11-06")
    _finish(bd_db)
    res = weekly.build_batch(bd_db, AVERY, day)
    rows = _tasks(bd_db, res["batch"]["id"])
    assert res["batch"]["week_start"] == D("2026-11-09") and res["batch"]["kind"] == "friday"
    assert [(r["contact_id"], r["kind"], r["score"]) for r in rows] == AVERYS_NOV_9
    assert res["tasks_created"] == 5 and res["snoozed"] == 0 and res["carried"] == 0
    assert all(r["carried_from_task_id"] is None for r in rows)
    assert rows[0]["reasons"] == ["No follow-up logged yet", "Never contacted",
                                  "Needs confirming: still the right person?"]
    # Dana's parts, most points first: promised (50), key account (20), the quote (15), the cadence
    # (6: 17 days is "2 weeks ago", 4 a year), one try (5).
    assert rows[1]["reasons"] == ["Promised a call by Thu, Nov 5", "Key account",
                                  "Recent quote activity (Thu, Oct 15)",
                                  "Last live talk 2 weeks ago; needs 4 a year", "1 try since the last live talk"]
    assert all(r["status"] == "open" and r["snoozed_until"] is None for r in rows)


def test_blairs_friday_build_on_the_fixture_seed(bd_seeded, bd_db, bd_today):
    res = weekly.build_batch(bd_db, BLAIR, bd_today("2026-11-06"))
    # Her open 304 (Rory 22, company 11) carries to the top, as it was (score 38); 305 was taken off
    # with "Not this week" and does not. The other three are 48: the companies come in the week's random
    # tie order (they came by id until 2026-12-02): 24 at 13, 26 at 15, 28 at 16.
    want = sorted([(24, 13), (26, 15), (28, 16)],
                  key=lambda p: (weekly.tie_key("2026-11-09", BLAIR, {"company_id": p[1]}), p[0]))
    assert [(r["contact_id"], r["kind"], r["score"]) for r in _tasks(bd_db, res["batch"]["id"])] == [
        (22, "new", 38)] + [(cid, "new", 48) for cid, _ in want]
    assert res["carried"] == 1 and res["snoozed"] == 0


# Data built in the test: a salesperson with `n_new` never-reached contacts and `n_follow` last
# talked to on 2025-11-04 (a year before: the cadence is capped at 40), each at a company of their own
# (the split counts companies, #828). Everyone is confirmed and of importance 1, so every score is 40
# and only the kinds differ.
def _salesperson(db, n_new, n_follow):
    uid = db.execute("insert into bd.users (email, name, role) values ('pat.test@example.com',"
                     " 'Pat Test', 'salesperson') returning id").fetchone()["id"]
    for k in range(n_new + n_follow):
        co = db.execute("insert into bd.companies (name, normalized_name) values (%s, %s) returning id",
                        ("Test Supply Co %d" % k, "test supply co %d" % k)).fetchone()["id"]
        cid = db.execute("insert into bd.contacts (company_id, name, phone, email, category, owner_id,"
                         " confirmed) values (%s, %s, %s, %s, 'bd', %s, true) returning id",
                         (co, "Person %d" % k, "816-555-01%02d" % k, "person%d@example.com" % k,
                          uid)).fetchone()["id"]
        if k >= n_new:
            db.execute("insert into bd.interactions (contact_id, kind, occurred_at)"
                       " values (%s, 'meeting', '2025-11-04T10:00:00-06:00')", (cid,))
    return uid


def _kind_counts(db, batch_id):
    kinds = [r["kind"] for r in _tasks(db, batch_id)]
    return kinds.count("new"), kinds.count("followup")


def test_the_split_follows_settings(bd_db, bd_today):
    day = bd_today("2026-11-06")
    pat = _salesperson(bd_db, 8, 8)
    appsettings.store(bd_db, {"weekly": {"new_count": 7, "followup_count": 3}})
    assert _kind_counts(bd_db, weekly.build_batch(bd_db, pat, day)["batch"]["id"]) == (7, 3)


def test_five_and_five_by_default(bd_db, bd_today):
    pat = _salesperson(bd_db, 8, 8)
    assert _kind_counts(bd_db, weekly.build_batch(bd_db, pat, bd_today("2026-11-06"))["batch"]["id"]) == (5, 5)


def test_short_side_is_filled(bd_db, bd_today):
    """Two never-reached contacts: the follow-ups fill the other three slots."""
    pat = _salesperson(bd_db, 2, 12)
    assert _kind_counts(bd_db, weekly.build_batch(bd_db, pat, bd_today("2026-11-06"))["batch"]["id"]) == (2, 8)


def _press(db, owner, day, times):
    """`times` Give me another presses on `day`: the contact ids they added, in order (#1016)."""
    out = []
    for _ in range(times):
        res = weekly.another(db, owner, day)
        assert res["tasks_created"] == 1
        out += [p["contact_id"] for p in res["picks"]]
    return out


def test_give_me_another_never_repeats_this_weeks_ten_and_follows_the_same_order(bd_db, bd_today):
    """Hanz, 2026-12-02: random among ties, the same all week. 30 made-up companies, one person each,
    all 40 and new, so the whole order is the tie key of (the week of Nov 9, Pat, the company). The
    Friday build (Fri Nov 6) takes the first 10, a forced re-run on Saturday the same 10, ten Give me
    another presses on Tuesday the next 10 and ten on Wednesday the 10 after, all on the week's one
    Give me another list (#1016); next week is a new shuffle."""
    pat = _salesperson(bd_db, 30, 0)
    co = {r["id"]: r["company_id"] for r in bd_db.execute(
        "select id, company_id from bd.contacts where owner_id = %s", (pat,)).fetchall()}

    def order(week):
        return sorted(co, key=lambda cid: (weekly.tie_key(week, pat, {"company_id": co[cid]}), cid))

    want = order("2026-11-09")
    assert want != sorted(want)
    fri = weekly.build_batch(bd_db, pat, bd_today("2026-11-06"))
    ten = [r["contact_id"] for r in _tasks(bd_db, fri["batch"]["id"])]
    assert ten == want[:10]
    again = weekly.build_batch(bd_db, pat, bd_today("2026-11-07"), force=True)
    assert [r["contact_id"] for r in _tasks(bd_db, again["batch"]["id"])] == ten, "a re-run must not reshuffle"
    more = _press(bd_db, pat, bd_today("2026-11-10"), 10)
    assert more == want[10:20]
    assert not set(ten) & set(more)
    more2 = _press(bd_db, pat, bd_today("2026-11-11"), 10)
    assert more2 == want[20:30]
    batch = bd_db.execute("select id from bd.task_batches where owner_id = %s and kind = 'ten_more'",
                          (pat,)).fetchall()
    assert len(batch) == 1 and [r["contact_id"] for r in _tasks(bd_db, batch[0]["id"])] == want[10:30]
    with pytest.raises(weekly.NothingLeft):
        weekly.another(bd_db, pat, bd_today("2026-11-11"))
    _finish(bd_db, pat)                              # nothing carries (#1012): the next week is picked whole
    nxt = weekly.build_batch(bd_db, pat, bd_today("2026-11-13"))
    assert [r["contact_id"] for r in _tasks(bd_db, nxt["batch"]["id"])] == order("2026-11-16")[:10]
    assert order("2026-11-16")[:10] != ten


def test_the_carry_over_marks_earlier_weeks_open_rows_carried(bd_seeded, bd_db, bd_today):
    """#1012 replaced the rollover (every open task closed as snoozed): last week's open rows are marked
    carried and go to the top of the new list; nothing is snoozed."""
    res = weekly.build_batch(bd_db, AVERY, bd_today("2026-11-06"))
    assert res["snoozed"] == 0 and res["carried"] == 2
    rows = [(r["id"], r["status"], r["snoozed_until"]) for r in _tasks(bd_db, 201)]
    assert rows == [(301, "carried", None), (302, "carried", None), (303, "done", None)]
    # Blair's list is not Avery's: her open 304 stays open.
    assert bd_db.execute("select status from bd.tasks where id = 304").fetchone()["status"] == "open"


def test_never_refills(bd_seeded, bd_db, bd_today):
    """Skipping tasks leaves the slots empty: a second build is refused, and Give me another never
    brings the skipped names back (on the seed nobody else is left)."""
    day = bd_today("2026-11-09")
    res = weekly.build_batch(bd_db, AVERY, day, week_start="2026-11-09")
    bid = res["batch"]["id"]
    assert len(_tasks(bd_db, bid)) == 5
    bd_db.execute("update bd.tasks set status = 'snoozed', snoozed_until = '2026-11-16' where batch_id = %s"
                  " and contact_id in (27, 23)", (bid,))
    with pytest.raises(weekly.BatchExists):
        weekly.build_batch(bd_db, AVERY, day, week_start="2026-11-09")
    assert len(_tasks(bd_db, bid)) == 5
    with pytest.raises(weekly.NothingLeft):
        weekly.another(bd_db, AVERY, day)


def test_the_friday_batch_has_every_due_maintenance_contact_first(bd_seeded, bd_db, bd_today):
    bd_today("2026-11-06")
    _finish(bd_db)
    due_ids = [r["id"] for r in bd_db.execute(
        "select id from bd.contacts_summary where owner_id = 1 and category = 'maintenance' and maintenance_due"
        " order by id").fetchall()]
    assert due_ids == [31]                             # Hal (30) was followed up on Aug 20
    rows = _tasks(bd_db, weekly.build_batch(bd_db, AVERY, "2026-11-06")["batch"]["id"])
    assert [r["kind"] for r in rows] == ["maintenance", "followup", "new", "followup", "new"]
    assert rows[0]["contact_id"] == 31


def test_not_due_maintenance_is_never_picked(bd_seeded, bd_db, bd_today):
    for d in ("2026-11-04", "2026-11-06"):
        day = bd_today(d)
        assert 30 not in {p["contact_id"] for p in weekly.rank(bd_db, AVERY, day)}
    # Give me another on the seed day, to the end of the list: 27, 23, never Hal (nor Nora: #859).
    day = bd_today("2026-11-04")
    assert _press(bd_db, AVERY, day, 2) == [27, 23]
    with pytest.raises(weekly.NothingLeft):
        weekly.another(bd_db, AVERY, day)
    # Nor Friday's build (the week finished first, so nothing carries: #1012).
    _finish(bd_db)
    picked = {r["contact_id"] for r in _tasks(bd_db, weekly.build_batch(bd_db, AVERY, "2026-11-06")["batch"]["id"])}
    assert picked == {31, 21, 27, 23, 25}


def test_a_maintenance_contact_that_is_not_due_comes_on_when_it_falls_due(bd_seeded, bd_db, bd_today):
    """Hal (30) falls due on Fri 2026-12-18 (followed up 2026-08-20 + 120 days)."""
    before = {p["contact_id"] for p in weekly.rank(bd_db, AVERY, bd_today("2026-12-17"))}
    after = {p["contact_id"]: p for p in weekly.rank(bd_db, AVERY, bd_today("2026-12-18"))}
    assert 30 not in before and after[30]["kind"] == "maintenance"
    assert after[30]["reasons"][0] == "Follow-up due today"


def test_a_due_maintenance_row_carries_until_done_and_comes_back_while_due(bd_seeded, bd_db, bd_today):
    """Friday after Friday a due maintenance contact is on the list: left open, last week's row carries
    (#1012); marked Done (which logs nothing) she is still due, so the next build picks her fresh; once
    a follow-up is logged, nobody is pinned."""
    _finish(bd_db)
    first = weekly.build_batch(bd_db, AVERY, bd_today("2026-11-06"))
    m1 = [r for r in _tasks(bd_db, first["batch"]["id"]) if r["kind"] == "maintenance"]
    assert [r["contact_id"] for r in m1] == [31]
    second = weekly.build_batch(bd_db, AVERY, bd_today("2026-11-13"))
    assert second["batch"]["week_start"] == D("2026-11-16")
    assert [r["status"] for r in _tasks(bd_db, first["batch"]["id"]) if r["kind"] == "maintenance"] == ["carried"]
    m2 = [r for r in _tasks(bd_db, second["batch"]["id"]) if r["kind"] == "maintenance"]
    assert [(r["contact_id"], r["carried_from_task_id"]) for r in m2] == [(31, m1[0]["id"])]
    _finish(bd_db)
    third = weekly.build_batch(bd_db, AVERY, bd_today("2026-11-20"))
    m3 = [r for r in _tasks(bd_db, third["batch"]["id"]) if r["kind"] == "maintenance"]
    assert [(r["contact_id"], r["carried_from_task_id"], r["status"]) for r in m3] == [(31, None, "open")]
    assert m3[0]["id"] > m2[0]["id"]
    # An email clears Nora for good (her clock restarts), so the next Friday nobody is pinned.
    bd_db.execute("insert into bd.interactions (contact_id, kind, direction, occurred_at, user_id)"
                  " values (31, 'email', 'out', '2026-11-23T10:00:00-06:00', 1)")
    _finish(bd_db)
    third = weekly.build_batch(bd_db, AVERY, bd_today("2026-11-27"))
    assert [r["contact_id"] for r in _tasks(bd_db, third["batch"]["id"]) if r["kind"] == "maintenance"] == []


def test_a_forced_re_run_recreates_the_maintenance_tasks(bd_seeded, bd_db, bd_today):
    day = bd_today("2026-11-06")
    _finish(bd_db)
    first = weekly.build_batch(bd_db, AVERY, day)
    second = weekly.build_batch(bd_db, AVERY, day, force=True)
    assert _picked(bd_db, second["batch"]["id"])[0] == (31, "maintenance")
    assert {r["status"] for r in _tasks(bd_db, first["batch"]["id"])} == {"snoozed"}


def test_give_me_another_never_adds_a_mid_week_due_contact(bd_seeded, bd_db, bd_today):
    """The week of 2026-12-14 was built on Fri 12-11 (Nora and the four BD contacts on it); Hal falls
    due on Fri 12-18. Give me another never adds a maintenance follow-up (#859), so nobody is left;
    the next week's build (that Friday) has him."""
    _finish(bd_db)
    weekly.build_batch(bd_db, AVERY, bd_today("2026-12-11"))
    with pytest.raises(weekly.NothingLeft):
        weekly.another(bd_db, AVERY, bd_today("2026-12-18"))
    _finish(bd_db)                                   # nothing carries (#1012)
    nxt = weekly.build_batch(bd_db, AVERY, bd_today("2026-12-18"))
    rows = _tasks(bd_db, nxt["batch"]["id"])
    # Nora (never followed up) first, then Hal
    assert [r["contact_id"] for r in rows if r["kind"] == "maintenance"] == [31, 30]
    assert rows[1]["reasons"][0] == "Follow-up due today"


def test_give_me_another_on_the_seed_day_never_re_adds(bd_seeded, bd_db, bd_today):
    """Wed Nov 4: 30, 21, 25 are on this week's list (in any state); Dana and Priya also cool off.
    The presses give Lena (68), Marisa (58), then nobody (Nora is due, but Give me another never adds
    a maintenance follow-up, #859); the Friday 10's counts never move (303 done of 301, 302, 303:
    the maintenance row is one of the 10)."""
    from bd.routers.week import friday_counts

    day = bd_today("2026-11-04")
    res = weekly.another(bd_db, AVERY, day)
    assert res["batch"]["kind"] == "ten_more" and res["batch"]["week_start"] == D("2026-11-02")
    assert [(p["contact_id"], p["kind"], p["score"]) for p in res["picks"]] == [(27, "new", 68)]
    assert res["tasks_created"] == 1
    res2 = weekly.another(bd_db, AVERY, day)
    assert [(p["contact_id"], p["kind"], p["score"]) for p in res2["picks"]] == [(23, "followup", 58)]
    assert res2["batch"]["id"] == res["batch"]["id"]
    with pytest.raises(weekly.NothingLeft):
        weekly.another(bd_db, AVERY, day)
    assert friday_counts(bd_db, AVERY, D("2026-11-02")) == {"done_count": 1, "total": 3}


def test_force_replaces_the_batch(bd_seeded, bd_db, bd_today):
    day = bd_today("2026-11-06")
    first = weekly.build_batch(bd_db, AVERY, day)["batch"]["id"]
    with pytest.raises(weekly.BatchExists) as exc:
        weekly.build_batch(bd_db, AVERY, day)
    assert exc.value.batch_id == first and exc.value.week_start == D("2026-11-09")
    second = weekly.build_batch(bd_db, AVERY, day, force=True)
    assert second["replaced"] == [first]
    old = bd_db.execute("select replaced_at from bd.task_batches where id = %s", (first,)).fetchone()
    assert old["replaced_at"] is not None
    assert {r["status"] for r in _tasks(bd_db, first)} == {"snoozed"}
    assert weekly.last_friday_week(bd_db, AVERY) == D("2026-11-09")


def test_the_unique_index_refuses_a_second_live_friday_batch(bd_seeded, bd_db):
    from psycopg.errors import UniqueViolation

    with pytest.raises(UniqueViolation):
        bd_db.execute("insert into bd.task_batches (owner_id, week_start, kind) values (1, '2026-11-02', 'friday')")
    # Several ten_more batches may share a week (Give me another makes one, older weeks may hold more);
    # a replaced Friday batch frees the slot.
    bd_db.execute("insert into bd.task_batches (owner_id, week_start, kind) values (1, '2026-11-02', 'ten_more')")
    bd_db.execute("insert into bd.task_batches (owner_id, week_start, kind) values (1, '2026-11-02', 'ten_more')")
    bd_db.execute("update bd.task_batches set replaced_at = bd_now() where id = 201")
    bd_db.execute("insert into bd.task_batches (owner_id, week_start, kind) values (1, '2026-11-02', 'friday')")
    with pytest.raises(UniqueViolation):
        bd_db.execute("insert into bd.task_batches (owner_id, week_start, kind) values (1, '2026-11-02', 'friday')")
    # Another owner's Friday batch of the same week is fine (Blair's 202 already is one).
    idx = bd_db.execute("select indexdef from pg_indexes where indexname = 'task_batches_one_friday_key'").fetchone()
    assert "UNIQUE" in idx["indexdef"] and "replaced_at IS NULL" in idx["indexdef"]


def _race(url, monkeypatch, without_lock):
    """Two connections build Avery's Friday batch at the same moment."""
    from bd import db as dbmod

    barrier = threading.Barrier(2, timeout=30)
    if without_lock:
        # Both pass the "is there a batch?" check before either inserts: only the index stops one.
        monkeypatch.setattr(weekly, "_lock_owner", lambda conn, owner_id: barrier.wait())
    results = []

    def worker():
        conn = dbmod.direct(url, autocommit=False)
        try:
            if not without_lock:
                barrier.wait()
            try:
                with conn.transaction():
                    res = weekly.build_batch(conn, AVERY, D("2026-11-06"))
                results.append(("built", res["batch"]["id"]))
            except weekly.BatchExists as exc:
                # Under the lock the loser waits, then SEES the batch (and names it); the index
                # alone refuses its insert, so it never saw one.
                results.append(("exists", exc.batch_id))
        except Exception as exc:  # reported below
            results.append(("error", repr(exc)))
        finally:
            conn.close()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    return sorted(results)


@pytest.mark.parametrize("without_lock", [False, True], ids=["with_the_lock", "index_alone"])
def test_a_race_builds_one_batch(bd_seeded, bd_db, bd_db_url, bd_today, monkeypatch, without_lock):
    """The per-owner advisory lock makes the second builder wait and then see the batch; with the
    lock taken away, the one-Friday-per-week unique index alone still refuses the second."""
    import _bd_db

    bd_today("2026-11-06")
    results = _race(_bd_db.app_login_url(bd_db_url), monkeypatch, without_lock)
    assert [r[0] for r in results] == ["built", "exists"], results
    assert results[1][1] == (None if without_lock else results[0][1]), results
    live = bd_db.execute("select id from bd.task_batches where owner_id = 1 and week_start = '2026-11-09'"
                         " and kind = 'friday'").fetchall()
    assert [r["id"] for r in live] == [results[0][1]]
    # The loser's rollover rolled back with it; the winner's stands, once.
    assert bd_db.execute("select count(*) as n from bd.tasks where batch_id = %s",
                         (results[0][1],)).fetchone()["n"] == 5


@pytest.fixture
def weekly_on(monkeypatch):
    """BD_WEEKLY_ENABLED on, as in prod: settings.weekly.enabled takes its default from it (a stored
    setting wins), and run_due builds nothing while it is false."""
    from bd import config

    monkeypatch.setattr(config, "BD_WEEKLY_ENABLED", True)


def test_run_due_builds_nothing_by_default_with_the_flag_off(bd_seeded, bd_db, bd_today):
    bd_today("2026-11-06")
    assert weekly.run_due(bd_db, "2026-11-06T16:00:00-06:00") == []


@pytest.mark.usefixtures("weekly_on")
def test_run_due(bd_seeded, bd_db, bd_today):
    bd_today("2026-11-06")
    assert weekly.run_due(bd_db, "2026-11-06T15:59:00-06:00") == []
    built = weekly.run_due(bd_db, "2026-11-06T16:00:00-06:00")
    assert [(b["owner_id"], b["week_start"], b["tasks_created"]) for b in built] == [
        (AVERY, D("2026-11-09"), 5), (BLAIR, D("2026-11-09"), 4)]
    assert weekly.run_due(bd_db, "2026-11-06T16:05:00-06:00") == []
    assert weekly.run_due(bd_db, "2026-11-07T10:00:00-06:00") == []


@pytest.mark.usefixtures("weekly_on")
def test_run_due_refuses_a_run_day_before_friday(bd_seeded, bd_db, bd_today):
    """Finding: with run_day monday the worker snoozed the current week's list on its Monday. Such
    a setting can no longer be saved, and one stored anyway builds nothing and closes nothing:
    run_due raises (the worker logs the tick as failed)."""
    bd_today("2026-11-09")
    appsettings.store(bd_db, {"weekly": {"run_day": "monday", "run_hour": 8}})
    with pytest.raises(ValueError):
        weekly.run_due(bd_db, "2026-11-09T08:00:00-06:00")
    assert bd_db.execute("select count(*) as n from bd.task_batches where week_start > '2026-11-02'").fetchone()["n"] == 0
    assert [r["status"] for r in _tasks(bd_db, 201)] == ["open", "open", "done"]


@pytest.mark.usefixtures("weekly_on")
def test_run_due_one_owner_failing_never_costs_the_others_their_batch(bd_seeded, bd_db, bd_today, monkeypatch):
    """Finding: one owner's exception rolled back every other owner's batch on every tick. Each
    owner is built on its own now: Avery's batch stands, Blair's failure is reported and retried."""
    bd_today("2026-11-06")
    real = weekly.build_batch

    def flaky(conn, owner, *a, **kw):
        if weekly._owner_id(owner) == BLAIR:
            conn.execute("select 1")
            raise RuntimeError("boom")
        return real(conn, owner, *a, **kw)

    monkeypatch.setattr(weekly, "build_batch", flaky)
    failed = []
    built = weekly.run_due(bd_db, "2026-11-06T16:00:00-06:00", failed=failed)
    assert [(b["owner_id"], b["week_start"]) for b in built] == [(AVERY, D("2026-11-09"))]
    assert failed == [BLAIR]
    fridays = bd_db.execute("select owner_id from bd.task_batches where kind = 'friday'"
                            " and week_start = '2026-11-09' order by owner_id").fetchall()
    assert [r["owner_id"] for r in fridays] == [AVERY]
    # The next tick tries Blair again (Avery is done); once the fault is gone she gets her list.
    monkeypatch.setattr(weekly, "build_batch", real)
    again = weekly.run_due(bd_db, "2026-11-06T16:01:00-06:00")
    assert [b["owner_id"] for b in again] == [BLAIR]


@pytest.mark.usefixtures("weekly_on")
def test_run_due_in_one_transaction_keeps_the_built_owners(bd_seeded, bd_db_url, bd_today, monkeypatch):
    """The worker's case: a pooled-style connection with autocommit OFF (one implicit transaction)
    and commit=True. A later owner's failure must not roll back the earlier owner's batch, even
    when the connection is then rolled back as a whole."""
    import _bd_db
    from bd import db as dbmod

    bd_today("2026-11-06")
    url = _bd_db.app_login_url(bd_db_url)
    real = weekly.build_batch

    def flaky(conn, owner, *a, **kw):
        if weekly._owner_id(owner) == BLAIR:
            raise RuntimeError("boom")
        return real(conn, owner, *a, **kw)

    monkeypatch.setattr(weekly, "build_batch", flaky)
    conn = dbmod.direct(url, autocommit=False)
    try:
        failed = []
        built = weekly.run_due(conn, "2026-11-06T16:00:00-06:00", commit=True, failed=failed)
        conn.rollback()                    # whatever happens to the rest of the tick
    finally:
        conn.close()
    assert [b["owner_id"] for b in built] == [AVERY] and failed == [BLAIR]
    check = dbmod.direct(url, autocommit=True)
    try:
        rows = check.execute("select owner_id from bd.task_batches where kind = 'friday'"
                             " and week_start = '2026-11-09'").fetchall()
    finally:
        check.close()
    assert [r["owner_id"] for r in rows] == [AVERY]


def test_give_me_another_on_the_weekend_skips_next_weeks_open_list(bd_seeded, bd_db, bd_today):
    """Finding: after Friday 16:00 built next week's list, Give Me 10 More (Give me another's old name)
    on Saturday picked people who are open on it. Anyone open on a later week's list is left out now. A
    contact Avery adds on Saturday (never reached, not confirmed: 48) is the only one left, and
    since next week's list is built, that row goes straight to its top, carried (#1012, decided 9)."""
    bd_today("2026-11-06")
    nxt = weekly.build_batch(bd_db, AVERY, "2026-11-06")["batch"]["id"]
    # Hal (30) and Dana (21) carried from batch 201; Nora is at Hal's company, so not picked.
    assert {r["contact_id"] for r in _tasks(bd_db, nxt)} == {30, 21, 27, 23, 25}
    co = bd_db.execute("insert into bd.companies (name, normalized_name) values ('Test Mill', 'test mill')"
                       " returning id").fetchone()["id"]
    added = bd_db.execute("insert into bd.contacts (company_id, name, phone, email, category, owner_id)"
                          " values (%s, 'Kit Test', '913-555-0150', 'kit@example.com', 'bd', 1) returning id",
                          (co,)).fetchone()["id"]
    day = bd_today("2026-11-07")
    res = weekly.another(bd_db, AVERY, day)
    assert [(p["contact_id"], p["kind"], p["score"]) for p in res["picks"]] == [(added, "new", 48)]
    with pytest.raises(weekly.NothingLeft):
        weekly.another(bd_db, AVERY, day)
    extra = _tasks(bd_db, res["batch"]["id"])
    assert [(r["contact_id"], r["status"]) for r in extra] == [(added, "carried")]
    copy = [r for r in _tasks(bd_db, nxt) if r["carried_from_task_id"] == extra[0]["id"]]
    assert [(r["contact_id"], r["status"]) for r in copy] == [(added, "open")]
    # This week's lists in any state are 30, 21, 25 (batch 201) and the pressed `added`; next
    # week's open list adds 27 and 23.
    assert set(weekly.load_facts(bd_db, AVERY, D("2026-11-02"), any_status=True)) == {
        30, 21, 25, added, 27, 23}
    # A done one on next week's list no longer counts there (only OPEN tasks of a later week do).
    bd_db.execute("update bd.tasks set status = 'done' where batch_id = %s", (nxt,))
    assert set(weekly.load_facts(bd_db, AVERY, D("2026-11-02"), any_status=True)) == {30, 21, 25, added}
    # The Friday build's facts (open tasks of that week only): 301, 302 and the pressed row
    # carried, 303 is done: nothing is open.
    assert set(weekly.load_facts(bd_db, AVERY, D("2026-11-02"), any_status=False)) == set()


def test_a_forced_re_run_closes_a_reopened_task_of_a_replaced_batch(bd_seeded, bd_db, bd_today):
    """Finding: force, reopen a task of the now-replaced batch, force again: the reopened task stayed
    open (the rollover skipped replaced batches) and its contact was left out of the new list. Every
    Friday batch of the week closes now."""
    day = bd_today("2026-11-04")
    first = weekly.build_batch(bd_db, AVERY, day, week_start="2026-11-02", force=True)
    assert [(r["id"], r["status"]) for r in _tasks(bd_db, 201)] == [
        (301, "snoozed"), (302, "snoozed"), (303, "done")]
    bd_db.execute("update bd.tasks set status = 'open', snoozed_until = null where id = 301")
    second = weekly.build_batch(bd_db, AVERY, day, week_start="2026-11-02", force=True)
    assert second["replaced"] == [first["batch"]["id"]]
    row = bd_db.execute("select status, snoozed_until from bd.tasks where id = 301").fetchone()
    assert (row["status"], row["snoozed_until"]) == ("snoozed", D("2026-11-02"))
    assert bd_db.execute("select count(*) as n from bd.tasks t join bd.task_batches b on b.id = t.batch_id"
                         " where b.week_start = '2026-11-02' and b.kind = 'friday' and t.status = 'open'"
                         " and b.owner_id = 1 and b.id <> %s", (second["batch"]["id"],)).fetchone()["n"] == 0


def test_run_due_catches_up_and_respects_off(bd_seeded, bd_db, bd_today):
    bd_today("2026-11-07")
    appsettings.store(bd_db, {"weekly": {"enabled": False}})
    assert weekly.run_due(bd_db, "2026-11-07T10:00:00-06:00") == []
    appsettings.store(bd_db, {"weekly": {"enabled": True}})
    built = weekly.run_due(bd_db, "2026-11-07T10:00:00-06:00")
    assert [(b["owner_id"], b["week_start"]) for b in built] == [(AVERY, D("2026-11-09")), (BLAIR, D("2026-11-09"))]


def test_scoring_day_overrides_the_connection_for_its_own_transaction(bd_seeded, bd_db, bd_today):
    """The session's business date is 2026-11-04; ranking as of 2026-11-13 must equal ranking on a
    connection whose business date IS 2026-11-13, and leave the session at 2026-11-04."""
    as_of_13 = _slim(weekly.rank(bd_db, AVERY, "2026-11-13"))
    assert bd_db.execute("select bd_today() as d").fetchone()["d"] == D("2026-11-04")
    bd_today("2026-11-13")
    assert _slim(weekly.rank(bd_db, AVERY, "2026-11-13")) == as_of_13
    bd_today("2026-11-04")
    assert _slim(weekly.rank(bd_db, AVERY, "2026-11-04")) != as_of_13


def test_bad_arguments(bd_seeded, bd_db):
    with pytest.raises(ValueError):
        weekly.build_batch(bd_db, AVERY, "2026-11-06", week_start="2026-11-10")
    with pytest.raises(ValueError):
        weekly.build_batch(bd_db, AVERY, "2026-11-06", kind="monthly")
    with pytest.raises(ValueError):
        weekly.build_batch(bd_db, AVERY, None)


def test_the_weekly_batch_never_calls_the_model():
    import pathlib
    src = (pathlib.Path(weekly.__file__)).read_text(encoding="utf-8") + \
        (pathlib.Path(weekly.priority.__file__)).read_text(encoding="utf-8")
    for word in ("subprocess", "claude", "anthropic", "datetime.now(", "date.today("):
        assert word not in src.lower(), word
