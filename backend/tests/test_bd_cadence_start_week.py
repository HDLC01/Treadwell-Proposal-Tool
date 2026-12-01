"""The Start week (#866): the Monday of the week a Maintenance account's first follow-up comes up.

The rule (GLOSSARY.md "Start week"), held in ONE place on each side: the contacts_summary view
(backend/bd/migrations/011_start_week.sql) on the server, BDCore.deriveContact (frontend/bd/js/bd-core.js)
on the page. This file runs one table of cases through BOTH and requires the same answer, then a few
hundred random histories through both, checking the rule's promises on every one:

  * before its start week an account's people are never due, whatever their history;
  * in that week and after, the normal rule: due when never followed up or 120 days after the last;
  * once a follow-up is logged, the next one is due 120 days after it; a start week still ahead keeps
    holding it back until that week (an earlier one no longer matters);
  * no start week: exactly as before;
  * maintenance_due_date is the day it is (or was) due: the later of the start week and the last
    follow-up + 120 days; null only when never followed up and no start week.
A BD contact at an account with a start week is never due (the start week is a maintenance thing).
"Its week has come" is for the week whose list is looked at (this week) or built: the Friday build
of next week's list takes an account whose start week is that week (bd_list_week(), set by
bd/weekly.py; BDCore's listWeek), though on that Friday the account is not due yet.

Everything is invented (Start Week Test Co, Pat Example).
"""
from __future__ import annotations

import datetime as dt
import json
import random

import psycopg
import pytest

from _node import last_json_line, require_node, run_node
from test_bd_core_js import CORE, HARNESS

TODAY = "2026-11-04"          # a Wednesday; its week starts Mon 2026-11-02
D = dt.date.fromisoformat


def _day(iso, days):
    return (D(iso) + dt.timedelta(days=days)).isoformat()


# (case id, category, follow-up days, start week, today, maintenance_due_date, maintenance_due)
CASES = [
    ("ahead_never_followed_up_is_not_due", "maintenance", [], "2026-11-09", TODAY, "2026-11-09", False),
    ("in_its_week_it_is_due", "maintenance", [], "2026-11-02", TODAY, "2026-11-02", True),
    ("its_monday_is_due", "maintenance", [], "2026-11-09", "2026-11-09", "2026-11-09", True),
    ("the_sunday_before_is_not", "maintenance", [], "2026-11-09", "2026-11-08", "2026-11-09", False),
    ("a_past_week_is_due_and_says_since_when", "maintenance", [], "2026-10-05", TODAY, "2026-10-05", True),
    ("old_history_waits_for_the_start_week", "maintenance", ["2025-01-10"], "2026-12-14", TODAY, "2026-12-14", False),
    ("old_history_is_due_in_the_start_week", "maintenance", ["2025-01-10"], "2026-12-14", "2026-12-16", "2026-12-14", True),
    ("a_follow_up_logged_early_runs_120_days", "maintenance", ["2026-11-03"], "2026-11-16", TODAY, "2027-03-03", False),
    ("then_the_start_week_no_longer_matters", "maintenance", ["2026-11-03"], "2026-11-16", "2026-11-20", "2027-03-03", False),
    ("and_it_is_due_120_days_on", "maintenance", ["2026-11-03"], "2026-11-16", "2027-03-03", "2027-03-03", True),
    ("a_later_start_week_still_holds_it_back", "maintenance", ["2026-11-03"], "2027-04-05", "2027-03-10", "2027-04-05", False),
    ("until_that_week", "maintenance", ["2026-11-03"], "2027-04-05", "2027-04-05", "2027-04-05", True),
    ("a_follow_up_in_the_week_runs_120_days", "maintenance", ["2026-11-03"], "2026-11-02", TODAY, "2027-03-03", False),
    ("a_note_is_not_a_follow_up", "maintenance", ["note:2026-11-03"], "2026-11-09", TODAY, "2026-11-09", False),
    ("no_start_week_is_as_before", "maintenance", [], None, TODAY, None, True),
    ("no_start_week_with_history_is_as_before", "maintenance", ["2026-07-07"], None, TODAY, "2026-11-04", True),
    ("a_bd_contact_is_never_due", "bd", [], "2026-11-02", TODAY, None, False),
]


# ── the server: contacts_summary ──────────────────────────────────────────────────────────────
def _company(db, start_week, n=0):
    return db.execute("insert into companies (name, normalized_name, start_week) values (%s, %s, %s) returning id",
                      ("Start Week Test Co %d" % n, "start week test co %d" % n, start_week)).fetchone()["id"]


def _person(db, company_id, category, followups, n=0):
    cid = db.execute("insert into contacts (company_id, name, category, frequency_per_year)"
                     " values (%s, %s, %s, 3) returning id",
                     (company_id, "Pat Example %d" % n, category)).fetchone()["id"]
    for f in followups:
        kind, day = ("note", f[5:]) if f.startswith("note:") else ("call", f)
        db.execute("insert into interactions (contact_id, kind, outcome, occurred_at, provider)"
                   " values (%s, %s, %s, %s, 'manual')",
                   (cid, kind, "answered" if kind == "call" else None, "%sT16:00:00Z" % day))
    return cid


def _view(db, cid):
    r = db.execute("select maintenance_due, maintenance_due_date, start_week from contacts_summary where id = %s",
                   (cid,)).fetchone()
    return (r["maintenance_due_date"].isoformat() if r["maintenance_due_date"] else None,
            r["maintenance_due"], r["start_week"].isoformat() if r["start_week"] else None)


@pytest.mark.parametrize("cid, category, followups, start, today, due_date, due", CASES, ids=[c[0] for c in CASES])
def test_the_view(bd_db, bd_today, cid, category, followups, start, today, due_date, due):
    bd_today(today)
    person = _person(bd_db, _company(bd_db, start), category, followups)
    assert _view(bd_db, person) == (due_date, due, start)


def test_a_start_week_is_a_monday(bd_db):
    with pytest.raises(psycopg.errors.CheckViolation):
        _company(bd_db, "2026-11-11")


def test_clearing_the_start_week_makes_a_never_followed_up_account_due_at_once(bd_db, bd_today):
    bd_today(TODAY)
    co = _company(bd_db, "2026-12-07")
    person = _person(bd_db, co, "maintenance", [])
    assert _view(bd_db, person)[1] is False
    bd_db.execute("update companies set start_week = null where id = %s", (co,))
    assert _view(bd_db, person) == (None, True, None)


# ── the page: BDCore.deriveContact, on the same table ─────────────────────────────────────────
def _js_contact(cid, category, start):
    return {"id": cid, "name": "Person %d" % cid, "category": category, "frequency_per_year": 3,
            "confirmed": True, "importance": 1, "start_week": start}


def _js_acts(cid, followups, first_id):
    out = []
    for k, f in enumerate(followups):
        kind, day = ("note", f[5:]) if f.startswith("note:") else ("call", f)
        out.append({"id": first_id + k, "contact_id": cid, "kind": kind, "outcome": "answered" if kind == "call" else None,
                    "occurred_at": day + "T10:00:00-06:00", "counts_as_touch": kind == "call"})
    return out


def _derive_all(cases, tmp_path):
    """[(maintenance_due_date, maintenance_due)] of each (category, follow-ups, start week, today)."""
    require_node()
    js = []
    for n, (category, followups, start, today) in enumerate(cases):
        js.append({"id": "sw:%d" % n, "fn": "deriveContact",
                   "args": [_js_contact(n + 1, category, start), _js_acts(n + 1, followups, 10000 + 10 * n), today,
                            "quarterly"]})
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(js), encoding="utf-8")
    proc = run_node(HARNESS, CORE, path)
    assert proc.returncode == 0, proc.stderr
    out = last_json_line(proc.stdout)
    assert out["vm_disagrees"] == []
    return [(out["results"]["sw:%d" % n]["maintenance_due_date"], out["results"]["sw:%d" % n]["maintenance_due"])
            for n in range(len(cases))]


def test_the_page_gives_the_same_answers(tmp_path):
    got = _derive_all([(c[1], c[2], c[3], c[4]) for c in CASES], tmp_path)
    assert got == [(c[5], c[6]) for c in CASES]


# ── random histories: both sides agree, and the promises hold ─────────────────────────────────
MONDAYS = [_day("2026-11-02", 7 * k) for k in range(-12, 13)]


def _random_cases(n=160, seed=866):
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        today = _day(TODAY, rng.randint(-20, 200))
        followups = sorted(_day(TODAY, rng.randint(-500, 150)) for _ in range(rng.choice((0, 0, 1, 1, 2, 3))))
        followups = [f for f in followups if f <= today] if rng.random() < 0.7 else followups
        start = rng.choice(MONDAYS + [None] * 6)
        out.append(("maintenance" if rng.random() < 0.9 else "bd", followups, start, today))
    return out


def _expected(category, followups, start, today):
    """The rule as GLOSSARY.md words it, written out on its own: (due date, due)."""
    if category != "maintenance":
        return None, False
    logged = [f for f in followups if f <= today]
    last_plus = _day(logged[-1], 120) if logged else None
    if start is not None and start > today:           # before its start week: never due
        return (max(start, last_plus) if last_plus else start), False
    if last_plus is None:
        return start, True
    date = max(start, last_plus) if start else last_plus
    return date, date <= today


def test_random_histories_agree_and_keep_the_rule(bd_db, bd_today, tmp_path):
    cases = _random_cases()
    page = _derive_all(cases, tmp_path)
    for n, (category, followups, start, today) in enumerate(cases):
        want = _expected(category, followups, start, today)
        assert page[n] == want, ("page", n, category, followups, start, today)
        if start is not None and start > today:
            assert page[n][1] is False
        if category == "maintenance" and start is None:
            logged = [f for f in followups if f <= today]
            assert page[n][1] is (not logged or _day(logged[-1], 120) <= today)
    # The server, on the same histories, grouped by today (the view reads one business clock).
    by_today: dict = {}
    for n, c in enumerate(cases):
        by_today.setdefault(c[3], []).append(n)
    for today, ns in sorted(by_today.items()):
        bd_today(today)
        for n in ns:
            category, followups, start, _ = cases[n]
            person = _person(bd_db, _company(bd_db, start, n), category, followups, n)
            date, due, _sw = _view(bd_db, person)
            assert (date, due) == page[n], ("server", n, cases[n])


# ── the weekly build: the start week's own list holds the account ─────────────────────────────
# The Friday build makes NEXT week's list, scored as of Friday. An account whose start week is that
# next week is due on that list (its start week has come for the week being built), though on Friday
# itself it is not due yet; the list of the week before never has it. Made-up people: Pat Builder
# (a salesperson) and one maintenance account, never followed up.
def _salesperson_with_an_account(db, start_week):
    uid = db.execute("insert into users (email, name, role) values ('pat.builder@example.com', 'Pat Builder',"
                     " 'salesperson') returning id").fetchone()["id"]
    co = _company(db, start_week, 77)
    cid = db.execute("insert into contacts (company_id, name, category, frequency_per_year, owner_id, confirmed)"
                     " values (%s, 'Lee Example', 'maintenance', 3, %s, true) returning id", (co, uid)).fetchone()["id"]
    return uid, cid


@pytest.mark.parametrize("start, friday, picked", [
    ("2026-11-16", "2026-11-06", False),      # the list for Nov 9: a week early
    ("2026-11-16", "2026-11-13", True),       # the list for Nov 16: its start week
    ("2026-11-09", "2026-11-13", True),       # a week later: still due (never followed up)
    (None, "2026-11-06", True),               # no start week: as before
])
def test_the_friday_build_puts_it_on_its_start_weeks_list(bd_db, bd_today, start, friday, picked):
    from bd import weekly

    uid, cid = _salesperson_with_an_account(bd_db, start)
    bd_today(friday)
    res = weekly.build_batch(bd_db, uid, friday)
    got = [(p["contact_id"], p["kind"]) for p in res["picks"]]
    assert got == ([(cid, "maintenance")] if picked else [])
    # On Friday itself, This Week's own week, the account is due only once its start week has come.
    assert _view(bd_db, cid)[1] is (start is None or start <= friday)


@pytest.mark.parametrize("start, friday, week, picked", [
    ("2026-11-16", "2026-11-06", "2026-11-09", False),
    ("2026-11-16", "2026-11-13", "2026-11-16", True),
    (None, "2026-11-06", "2026-11-09", True),
])
def test_the_page_builds_the_same_lists(tmp_path, start, friday, week, picked):
    require_node()
    c = _js_contact(1, "maintenance", start)
    path = tmp_path / "cases.json"
    path.write_text(json.dumps([{"id": "w", "fn": "pickWeekly", "args": [[c], [], [], friday, 5, 5, "quarterly", week]},
                                {"id": "d", "fn": "deriveContact", "args": [c, [], friday, "quarterly"]}]),
                    encoding="utf-8")
    proc = run_node(HARNESS, CORE, path)
    assert proc.returncode == 0, proc.stderr
    out = last_json_line(proc.stdout)
    assert out["vm_disagrees"] == []
    assert [(t["contact_id"], t["kind"]) for t in out["results"]["w"]] == ([(1, "maintenance")] if picked else [])
    assert out["results"]["d"]["maintenance_due"] is (start is None or start <= friday)


# ── the order: never followed up first, as before (#857) ───────────────────────────────────────
# Due maintenance goes "most overdue first, never followed up first". A start week only holds an
# account back; once it has come, a never-followed-up account still goes before anyone followed up,
# whatever its start week. Among the never followed up: no start week first, then the earlier start
# week, then the lower id. Made-up people: Ann, Bea, Cal never followed up (no start week, Oct 5,
# Nov 9), Dee followed up Mar 2 (due Jun 30). With 3 maintenance rows a week, Dee waits.
ORDER = [("Dee Example", None, ["2026-03-02"]), ("Cal Example", "2026-11-09", []),
         ("Bea Example", "2026-10-05", []), ("Ann Example", None, [])]
ORDER_WANT = ["Ann Example", "Bea Example", "Cal Example"]


def test_the_friday_build_takes_the_never_followed_up_first(bd_db, bd_today):
    from bd import weekly

    uid = bd_db.execute("insert into users (email, name, role) values ('pat.builder@example.com', 'Pat Builder',"
                        " 'salesperson') returning id").fetchone()["id"]
    names = {}
    for n, (name, start, followups) in enumerate(ORDER):
        cid = _person(bd_db, _company(bd_db, start, 100 + n), "maintenance", followups, 100 + n)
        bd_db.execute("update contacts set name = %s, owner_id = %s, confirmed = true where id = %s", (name, uid, cid))
        names[cid] = name
    bd_today("2026-11-13")
    res = weekly.build_batch(bd_db, uid, "2026-11-13")
    assert [(names[p["contact_id"]], p["kind"]) for p in res["picks"]] == [(n, "maintenance") for n in ORDER_WANT]


def test_the_page_takes_the_never_followed_up_first(tmp_path):
    require_node()
    contacts, acts = [], []
    for n, (name, start, followups) in enumerate(ORDER):
        c = _js_contact(n + 1, "maintenance", start)
        c.update(name=name, company_id=500 + n)
        contacts.append(c)
        acts += _js_acts(n + 1, followups, 20000 + 10 * n)
    path = tmp_path / "cases.json"
    path.write_text(json.dumps([{"id": "w", "fn": "pickWeekly",
                                 "args": [contacts, acts, [], "2026-11-13", 5, 5, "quarterly", "2026-11-16"]}]),
                    encoding="utf-8")
    proc = run_node(HARNESS, CORE, path)
    assert proc.returncode == 0, proc.stderr
    out = last_json_line(proc.stdout)
    assert out["vm_disagrees"] == []
    by_id = {c["id"]: c["name"] for c in contacts}
    assert [(by_id[t["contact_id"]], t["kind"]) for t in out["results"]["w"]] == [(n, "maintenance") for n in ORDER_WANT]
