"""Fresh cadence from the restore day (#1018, spec #1009 decided 12; GLOSSARY.md "Archived account").

A restored company starts its cadence fresh from the restore day (companies.cadence_from, written by
Restore, #1017), so it is not overdue the moment it wakes. The rule lives in ONE place on each side: the
contacts_summary view (backend/bd/migrations/029_fresh_cadence.sql) on the server, BDCore.deriveContact /
cadenceStart / scoreContact (frontend/bd/js/bd-core.js) on the page, and backend/bd/priority.py, the
port of scoreContact. Each table below runs through BOTH sides and must give the same answer.

  * The clock start of a contact who has had a live talk is the later of that talk's Central day and the
    restore day. It drives next_due_date, cadence_status and the score's cadence factor. When the restore
    day is the later one the factor's words say so: "Restored 4 weeks ago; needs 4 a year".
  * Tries (call or voicemail with no live talk) count towards attempts_since_live only from the restore
    day on, so misses from before it no longer raise the score.
  * "Never contacted" still applies to anyone never reached (decided 12): no next due date, status never.
  * A maintenance contact's follow-up date is the latest of the last follow-up + 120 days, the restore
    day + 120 days and the Start week; it is due only once all three have come.
  * An account never archived (cadence_from null) is exactly as before.

Everything is invented (Fresh Start Co, Pat Example, Pat Builder).
"""
from __future__ import annotations

import datetime as dt
import json
import random

import pytest

from bd import bizdate
from bd import priority
from _node import last_json_line, require_node, run_node
from test_bd_core_js import CORE, HARNESS, contact

TODAY = "2026-11-04"          # a Wednesday
D = dt.date.fromisoformat


def _day(iso, days):
    return (D(iso) + dt.timedelta(days=days)).isoformat()


def at(day, hhmm="10:00"):
    """A Central timestamp with the offset that day really has."""
    return bizdate.to_iso_central(dt.datetime.fromisoformat(day + "T" + hhmm).replace(tzinfo=bizdate.BIZ_TZ))


# ── the cadence view and BDCore.deriveContact on one table ─────────────────────────────────────
# A history is a list of "kind:day": live (an answered call), vm (a voicemail: a try), email (a
# follow-up that is neither a touch nor a try). Expected: (next_due_date, cadence_status,
# attempts_since_live, maintenance_due_date, maintenance_due). BD is quarterly: 91 days.
# (case id, category, history, cadence_from, start_week, today, expected)
VIEW_CASES = [
    # BD
    ("bd_never_archived_is_unchanged", "bd", ["live:2026-06-01", "vm:2026-07-01", "vm:2026-08-01"], None, None,
     TODAY, ("2026-08-31", "behind", 2, None, False)),
    ("bd_restored_after_the_last_talk_starts_fresh", "bd", ["live:2026-06-01", "vm:2026-07-01", "vm:2026-08-01"],
     "2026-11-02", None, TODAY, ("2027-02-01", "on_track", 0, None, False)),
    ("bd_restored_before_the_last_talk_changes_nothing", "bd",
     ["live:2026-06-01", "vm:2026-07-01", "vm:2026-08-01"], "2026-05-01", None, TODAY,
     ("2026-08-31", "behind", 2, None, False)),
    ("bd_tries_from_the_restore_day_on_still_count", "bd",
     ["live:2026-06-01", "vm:2026-07-01", "vm:2026-10-01", "vm:2026-10-20"], "2026-10-01", None, TODAY,
     ("2026-12-31", "on_track", 2, None, False)),
    ("bd_restored_today_is_just_reached", "bd", ["live:2025-01-10", "vm:2025-03-01"], TODAY, None, TODAY,
     ("2027-02-03", "on_track", 0, None, False)),
    ("bd_a_live_talk_on_the_restore_day", "bd", ["live:2026-08-03"], "2026-08-03", None, TODAY,
     ("2026-11-02", "behind", 0, None, False)),
    ("bd_behind_again_once_the_fresh_interval_passes", "bd", ["live:2026-01-05"], "2026-08-01", None, TODAY,
     ("2026-10-31", "behind", 0, None, False)),
    ("bd_never_reached_stays_never_and_old_tries_drop", "bd", ["vm:2026-07-01", "vm:2026-10-30"], "2026-10-01",
     None, TODAY, (None, "never", 1, None, False)),
    ("bd_never_reached_restored_with_no_tries_since", "bd", ["vm:2026-07-01"], "2026-10-01", None, TODAY,
     (None, "never", 0, None, False)),
    ("bd_complete_stays_complete", "bd",
     ["live:2026-01-05", "live:2026-02-05", "live:2026-03-05", "live:2026-04-06"], "2026-10-01", None, TODAY,
     ("2026-12-31", "complete", 0, None, False)),
    ("bd_a_start_week_is_not_a_bd_thing", "bd", ["live:2026-06-01"], "2026-10-01", "2026-11-02", TODAY,
     ("2026-12-31", "on_track", 0, None, False)),
    # Maintenance: 120 days
    ("maint_never_archived_is_unchanged", "maintenance", ["email:2026-06-01"], None, None, TODAY,
     (None, "never", 0, "2026-09-29", True)),
    ("maint_restored_after_the_last_follow_up_waits_120_days", "maintenance", ["email:2026-06-01"], "2026-10-15",
     None, TODAY, (None, "never", 0, "2027-02-12", False)),
    ("maint_restored_before_the_last_follow_up_changes_nothing", "maintenance", ["email:2026-06-01"], "2026-05-01",
     None, TODAY, (None, "never", 0, "2026-09-29", True)),
    ("maint_never_followed_up_restored_today_is_due_in_120_days", "maintenance", [], TODAY, None, TODAY,
     (None, "never", 0, "2027-03-04", False)),
    ("maint_due_on_the_120th_day_after_the_restore", "maintenance", [], "2026-07-07", None, TODAY,
     (None, "never", 0, "2026-11-04", True)),
    ("maint_not_the_day_before", "maintenance", [], "2026-07-08", None, TODAY,
     (None, "never", 0, "2026-11-05", False)),
    ("maint_a_start_week_still_holds_it_back", "maintenance", [], "2026-06-01", "2026-11-16", TODAY,
     (None, "never", 0, "2026-11-16", False)),
    ("maint_until_its_start_week", "maintenance", [], "2026-06-01", "2026-11-16", "2026-11-16",
     (None, "never", 0, "2026-11-16", True)),
    ("maint_an_earlier_start_week_gives_way_to_the_restore", "maintenance", [], "2026-10-15", "2026-10-05", TODAY,
     (None, "never", 0, "2027-02-12", False)),
    ("maint_a_live_talk_runs_the_cadence_from_the_restore", "maintenance", ["live:2026-06-01"], "2026-10-15", None,
     TODAY, ("2027-02-12", "on_track", 0, "2027-02-12", False)),
    ("maint_a_follow_up_after_the_restore_runs_120_days", "maintenance", ["email:2026-10-20"], "2026-10-15", None,
     TODAY, (None, "never", 0, "2027-02-17", False)),
]


def _company(db, cadence_from, start_week, n=0):
    return db.execute("insert into companies (name, normalized_name, cadence_from, start_week) values (%s, %s, %s, %s)"
                      " returning id", ("Fresh Start Co %d" % n, "fresh start co %d" % n, cadence_from,
                                        start_week)).fetchone()["id"]


_KINDS = {"live": ("call", "answered"), "vm": ("voicemail", "voicemail"), "email": ("email", None)}


def _person(db, company_id, category, history, n=0, owner=None):
    cid = db.execute("insert into contacts (company_id, name, category, frequency_per_year, owner_id, confirmed)"
                     " values (%s, %s, %s, %s, %s, true) returning id",
                     (company_id, "Pat Example %d" % n, category, 3 if category == "maintenance" else None,
                      owner)).fetchone()["id"]
    for h in history:
        kind, outcome = _KINDS[h.split(":")[0]]
        db.execute("insert into interactions (contact_id, kind, outcome, occurred_at, provider)"
                   " values (%s, %s, %s, %s, 'manual')", (cid, kind, outcome, "%sT16:00:00Z" % h.split(":")[1]))
    return cid


def _iso(v):
    return v.isoformat() if v is not None else None


def _view(db, cid):
    r = db.execute("select next_due_date, cadence_status, attempts_since_live, maintenance_due_date,"
                   " maintenance_due, cadence_from from contacts_summary where id = %s", (cid,)).fetchone()
    return (_iso(r["next_due_date"]), r["cadence_status"], r["attempts_since_live"], _iso(r["maintenance_due_date"]),
            r["maintenance_due"]), _iso(r["cadence_from"])


@pytest.mark.parametrize("case, category, history, fresh, start, today, want", VIEW_CASES,
                         ids=[c[0] for c in VIEW_CASES])
def test_the_view(bd_db, bd_today, case, category, history, fresh, start, today, want):
    bd_today(today)
    person = _person(bd_db, _company(bd_db, fresh, start), category, history)
    assert _view(bd_db, person) == (want, fresh)


def _js_contact(cid, category, fresh, start):
    return {"id": cid, "name": "Person %d" % cid, "category": category,
            "frequency_per_year": 3 if category == "maintenance" else None, "confirmed": True, "importance": 1,
            "start_week": start, "cadence_from": fresh}


def _js_acts(cid, history, first_id):
    out = []
    for k, h in enumerate(history):
        kind, outcome = _KINDS[h.split(":")[0]]
        out.append({"id": first_id + k, "contact_id": cid, "kind": kind, "outcome": outcome,
                    "occurred_at": h.split(":")[1] + "T10:00:00-06:00", "counts_as_touch": outcome == "answered"})
    return out


def _harness(cases, tmp_path):
    require_node()
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases), encoding="utf-8")
    proc = run_node(HARNESS, CORE, path)
    assert proc.returncode == 0, proc.stderr
    out = last_json_line(proc.stdout)
    assert out["vm_disagrees"] == []
    return out["results"]


def _derive_all(cases, tmp_path):
    """BDCore.deriveContact of each (category, history, cadence_from, start week, today)."""
    js = [{"id": "f:%d" % n, "fn": "deriveContact",
           "args": [_js_contact(n + 1, category, fresh, start), _js_acts(n + 1, history, 10000 + 10 * n), today,
                    "quarterly"]}
          for n, (category, history, fresh, start, today) in enumerate(cases)]
    res = _harness(js, tmp_path)
    out = []
    for n in range(len(cases)):
        r = res["f:%d" % n]
        out.append(((r["next_due_date"], r["cadence_status"], r["attempts_since_live"], r["maintenance_due_date"],
                     r["maintenance_due"]), r["cadence_from"]))
    return out


def test_the_page_gives_the_same_answers(tmp_path):
    got = _derive_all([c[1:6] for c in VIEW_CASES], tmp_path)
    assert got == [(c[6], c[3]) for c in VIEW_CASES]


def test_the_page_names_the_clock_start(tmp_path):
    cases = [("none", contact(1)), ("live", contact(1, last_live_at=at("2026-06-01"))),
             ("later", contact(1, last_live_at=at("2026-06-01"), cadence_from="2026-10-01")),
             ("earlier", contact(1, last_live_at=at("2026-06-01"), cadence_from="2026-05-01")),
             ("never_reached", contact(1, cadence_from="2026-10-01")),
             ("late_evening_live", contact(1, last_live_at="2026-10-02T04:30:00Z", cadence_from="2026-10-01"))]
    res = _harness([{"id": k, "fn": "cadenceStart", "args": [c]} for k, c in cases], tmp_path)
    assert res == {"none": "", "live": "2026-06-01", "later": "2026-10-01", "earlier": "2026-06-01",
                   "never_reached": "", "late_evening_live": "2026-10-01"}
    assert {k: priority.cadence_start(c) for k, c in cases} == res


# ── random histories: the view and the page agree, and the rule holds ──────────────────────────
def _random_cases(n=140, seed=1018):
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        today = _day(TODAY, rng.randint(-10, 150))
        history = sorted(rng.choice(["live", "vm", "vm", "email"]) + ":" + _day(TODAY, rng.randint(-400, 100))
                         for _ in range(rng.choice((0, 1, 2, 3, 4))))
        history = sorted(history, key=lambda h: h.split(":")[1])
        fresh = None if rng.random() < 0.3 else _day(TODAY, rng.randint(-250, 60))
        start = None if rng.random() < 0.7 else _day("2026-11-02", 7 * rng.randint(-20, 20))
        out.append(("maintenance" if rng.random() < 0.4 else "bd", history, fresh, start, today))
    return out


def _expected(category, history, fresh, start, today):
    """The rule as GLOSSARY.md words it, on its own: the five view fields."""
    logged = [h for h in history if h.split(":")[1] <= today]
    lives = [h.split(":")[1] for h in logged if h.startswith("live:")]
    last_live = lives[-1] if lives else None
    interval = 120 if category == "maintenance" else 91
    clock = max(last_live, fresh) if last_live and fresh else last_live
    tries = [h.split(":")[1] for h in logged if h.startswith("vm:")
             and (last_live is None or h.split(":")[1] > last_live) and (fresh is None or h.split(":")[1] >= fresh)]
    touches = [d for d in lives if d[:4] == today[:4]]
    need = 3 if category == "maintenance" else 4
    nxt = _day(clock, interval) if clock else None
    status = ("never" if not last_live else "complete" if len(touches) >= need
              else "behind" if nxt < today else "on_track")
    if category != "maintenance":
        return nxt, status, len(tries), None, False
    followups = [h.split(":")[1] for h in logged]
    dates = [d for d in (_day(followups[-1], 120) if followups else None, _day(fresh, 120) if fresh else None, start)
             if d]
    due_date = max(dates) if dates else None
    due = (start is None or start <= bizdate.week_start(D(today)).isoformat()) \
        and all(d <= today for d in dates if d != start)
    return nxt, status, len(tries), due_date, due


def test_random_histories_agree_and_keep_the_rule(bd_db, bd_today, tmp_path):
    cases = _random_cases()
    page = _derive_all(cases, tmp_path)
    for n, c in enumerate(cases):
        assert page[n] == (_expected(*c), c[2]), ("page", n, c)
    assert any(c[2] and page[n][0][1] == "on_track" for n, c in enumerate(cases))
    assert any(c[0] == "maintenance" and c[2] and not page[n][0][4] for n, c in enumerate(cases))
    by_today: dict = {}
    for n, c in enumerate(cases):
        by_today.setdefault(c[4], []).append(n)
    for today, ns in sorted(by_today.items()):
        bd_today(today)
        for n in ns:
            category, history, fresh, start, _ = cases[n]
            person = _person(bd_db, _company(bd_db, fresh, start, n), category, history, n)
            assert _view(bd_db, person) == page[n], ("server", n, cases[n])


# ── the score: the cadence factor counts from the restore day ──────────────────────────────────
NEED4 = "needs 4 a year"


def row(score, reasons, excluded=False, why=None):
    return {"score": score, "reasons": reasons, "excluded": excluded, "exclude_reason": why}


SCORE_TABLE = [
    # 30 days since the restore (Oct 5): x 30 / 91.25 = 9.86 -> 10, worded from the restore.
    ("restored_after_the_last_talk", contact(1, last_live_at=at("2026-06-01"), cadence_from="2026-10-05"), {},
     TODAY, row(10, ["Restored 4 weeks ago; " + NEED4])),
    ("never_restored_for_comparison", contact(1, last_live_at=at("2026-06-01")), {}, TODAY,
     row(40, ["Last live talk 5 months ago; " + NEED4])),
    ("restored_before_the_last_talk", contact(1, last_live_at=at("2026-10-05"), cadence_from="2026-06-01"), {},
     TODAY, row(10, ["Last live talk 4 weeks ago; " + NEED4])),
    ("restored_the_day_of_the_last_talk", contact(1, last_live_at=at("2026-10-05"), cadence_from="2026-10-05"), {},
     TODAY, row(10, ["Last live talk 4 weeks ago; " + NEED4])),
    # Restored today: scores exactly as a contact reached today does.
    ("restored_today_scores_as_just_reached", contact(1, last_live_at=at("2024-06-01"), cadence_from=TODAY), {},
     TODAY, row(0, [])),
    ("reached_today_for_comparison", contact(1, last_live_at=at(TODAY, "08:00")), {}, TODAY, row(0, [])),
    ("restored_yesterday", contact(1, last_live_at=at("2024-06-01"), cadence_from="2026-11-03"), {}, TODAY,
     row(0, [])),
    ("restored_long_ago_is_capped", contact(1, last_live_at=at("2024-06-01"), cadence_from="2025-06-01"), {}, TODAY,
     row(40, ["Restored 17 months ago; " + NEED4])),
    # "Never contacted" still applies to anyone never reached (decided 12).
    ("never_contacted_is_unchanged", contact(1, cadence_from="2026-11-04"), {}, TODAY, row(40, ["Never contacted"])),
    ("never_reached_counts_the_tries_it_is_given", contact(1, cadence_from="2026-10-01", attempts_since_live=1,
                                                           last_attempt_at=at("2026-10-20")), {}, TODAY,
     row(45, ["Never reached after 1 try"])),
    # Maintenance: interval 120. 121 days since the Jul 6 restore -> round(30.25) = 30.
    ("maintenance_restored", contact(1, 3, category="maintenance", maintenance_due=True,
                                     last_live_at=at("2026-05-01"), cadence_from="2026-07-06"), {}, TODAY,
     row(30, ["Restored 4 months ago; needs 3 a year"])),
    ("archived_still_excluded_first", contact(1, last_live_at=at("2026-06-01"), cadence_from="2026-10-05",
                                              archived_at=at("2026-10-20")), {}, TODAY,
     row(10, ["Restored 4 weeks ago; " + NEED4], True, "archived")),
    # A promise met by the last live talk stays met; the restore does not bring it back.
    ("a_met_promise_stays_met", contact(1, last_live_at=at("2026-06-01"), promised_date="2026-05-20",
                                        cadence_from="2026-10-05"), {}, TODAY,
     row(10, ["Restored 4 weeks ago; " + NEED4])),
]


@pytest.mark.parametrize("cid, c, facts, today, expected", SCORE_TABLE, ids=[t[0] for t in SCORE_TABLE])
def test_the_score_table_in_python(cid, c, facts, today, expected):
    assert priority.score(c, facts, today) == expected


def test_the_score_table_is_what_bd_core_js_says(tmp_path):
    results = _harness([{"id": t[0], "fn": "scoreContact", "args": [t[1], t[2], t[3]]} for t in SCORE_TABLE],
                       tmp_path)
    wrong = {t[0]: results[t[0]] for t in SCORE_TABLE if results[t[0]] != t[4]}
    assert not wrong, wrong


def test_a_restore_day_from_the_database_scores_like_its_text():
    text = contact(1, last_live_at=at("2026-06-01"), cadence_from="2026-10-05")
    db = dict(text, cadence_from=dt.date(2026, 10, 5),
              last_live_at=dt.datetime(2026, 6, 1, 15, 0, tzinfo=dt.UTC))
    assert priority.score(db, {}, D(TODAY)) == priority.score(text, {}, TODAY)


# ── misses before the restore day, through the database ───────────────────────────────────────
def test_misses_before_the_restore_day_no_longer_raise_the_score(bd_db, bd_today):
    """Two people with the same history: three unanswered tries after a June talk, and one never reached
    after three tries. Restoring their companies on Nov 2 drops the tries and the old cadence; the
    never-reached one still reads "Never contacted"."""
    bd_today(TODAY)
    history = ["live:2026-06-01", "vm:2026-07-01", "vm:2026-08-01", "vm:2026-09-01"]
    never = ["vm:2026-07-01", "vm:2026-08-01", "vm:2026-09-01"]
    people = {}
    for n, (name, h, fresh) in enumerate((("kept", history, None), ("restored", history, "2026-11-02"),
                                          ("never_kept", never, None), ("never_restored", never, "2026-11-02"))):
        people[name] = _person(bd_db, _company(bd_db, fresh, None, n), "bd", h, n)
    rows = {k: bd_db.execute("select * from contacts_summary where id = %s", (v,)).fetchone()
            for k, v in people.items()}
    got = {k: priority.score(r, {"has_open_task": False}, D(TODAY)) for k, r in rows.items()}
    assert got["kept"] == row(55, ["Last live talk 5 months ago; " + NEED4, "3 tries since the last live talk"])
    assert got["restored"] == row(1, ["Restored 2 days ago; " + NEED4])
    assert got["never_kept"] == row(55, ["Never reached after 3 tries"])
    assert got["never_restored"] == row(40, ["Never contacted"])


def test_the_api_sends_the_restore_day_and_the_page_scores_it_the_same(bd_db, bd_today, tmp_path):
    from bd import serialize

    bd_today(TODAY)
    history = ["live:2026-06-01", "vm:2026-07-01", "vm:2026-08-01"]
    ids = [_person(bd_db, _company(bd_db, fresh, None, n), "bd", history, n)
           for n, fresh in enumerate((None, "2026-10-05", TODAY))]
    rows = [serialize.CONTACT_SELECT and bd_db.execute(serialize.CONTACT_SELECT + " where cs.id = %s",
                                                       (i,)).fetchone() for i in ids]
    sent = [serialize.contact(r) for r in rows]
    assert [s["cadence_from"] for s in sent] == [None, "2026-10-05", TODAY]
    results = _harness([{"id": str(n), "fn": "scoreContact", "args": [s, {"has_open_task": False}, TODAY]}
                        for n, s in enumerate(sent)], tmp_path)
    assert [results[str(n)] for n in range(3)] == [priority.score(r, {"has_open_task": False}, D(TODAY))
                                                   for r in rows]
    assert results["2"] == row(0, [])


# ── the Friday batch: a company restored today ─────────────────────────────────────────────────
FRIDAY = "2026-11-13"


def _salesperson(db):
    return db.execute("insert into users (email, name, role) values ('pat.builder@example.com', 'Pat Builder',"
                      " 'salesperson') returning id").fetchone()["id"]


def test_a_maintenance_account_restored_today_is_not_due_this_friday(bd_db, bd_today):
    from bd import weekly

    uid = _salesperson(bd_db)
    bd_today(FRIDAY)
    kept = _person(bd_db, _company(bd_db, None, None, 1), "maintenance", ["email:2026-01-05"], 1, uid)
    restored = _person(bd_db, _company(bd_db, FRIDAY, None, 2), "maintenance", ["email:2026-01-05"], 2, uid)
    never = _person(bd_db, _company(bd_db, FRIDAY, None, 3), "maintenance", [], 3, uid)
    res = weekly.build_batch(bd_db, uid, FRIDAY)
    picked = [(p["contact_id"], p["kind"]) for p in res["picks"]]
    assert picked == [(kept, "maintenance")]
    assert (restored, "maintenance") not in picked and (never, "maintenance") not in picked
    assert _view(bd_db, restored)[0][3:] == ("2027-03-13", False)
    assert _view(bd_db, never)[0][3:] == ("2027-03-13", False)


def test_a_bd_account_restored_today_scores_as_just_reached(bd_db, bd_today):
    from bd import weekly

    uid = _salesperson(bd_db)
    bd_today(FRIDAY)
    history = ["live:2025-03-02", "vm:2025-06-02", "vm:2025-09-02"]
    kept = _person(bd_db, _company(bd_db, None, None, 1), "bd", history, 1, uid)
    restored = _person(bd_db, _company(bd_db, FRIDAY, None, 2), "bd", history, 2, uid)
    # Reached today: an answered call on Friday morning. Its own score is what "just reached" means (it is
    # left off the list itself, tried in the last 3 days).
    reached = _person(bd_db, _company(bd_db, None, None, 3), "bd", ["live:" + FRIDAY], 3, uid)
    just = priority.score(bd_db.execute("select * from contacts_summary where id = %s", (reached,)).fetchone(),
                          {"has_open_task": False}, D(FRIDAY))
    assert (just["score"], just["reasons"]) == (0, [])
    res = weekly.build_batch(bd_db, uid, FRIDAY)
    by_id = {p["contact_id"]: p for p in res["picks"]}
    assert set(by_id) == {kept, restored}
    assert (by_id[restored]["score"], by_id[restored]["reasons"], by_id[restored]["kind"]) == \
        (just["score"], just["reasons"], "followup")
    assert (by_id[kept]["score"], by_id[kept]["reasons"]) == (
        50, ["Last live talk 20 months ago; " + NEED4, "2 tries since the last live talk"])
    assert [p["contact_id"] for p in res["picks"]][0] == kept, "the account that was never archived goes first"


def test_the_companys_misses_count_from_the_restore_day(bd_db, bd_today):
    """The weekly build scores a BD person with their COMPANY's misses (company_facts, #828), and This
    Week's row shows them: misses from before the restore day are left out there too. The 3-day rest
    still reads the latest try, whenever it was."""
    from bd import company_facts

    bd_today(TODAY)
    history = ["live:2026-06-01", "vm:2026-07-01", "vm:2026-11-02", "vm:2026-11-03"]
    kept = _company(bd_db, None, None, 1)
    restored = _company(bd_db, "2026-11-02", None, 2)
    _person(bd_db, kept, "bd", history, 1)
    _person(bd_db, restored, "bd", history, 2)
    facts = company_facts.load(bd_db, [kept, restored])
    assert (facts[kept]["misses"], facts[restored]["misses"]) == (3, 2)
    assert facts[restored]["last_attempt_at"] == facts[kept]["last_attempt_at"] is not None


def test_the_restore_route_starts_the_cadence_fresh(bd_seeded, bd_as_user, bd_db):
    """Through the HTTP API on the fixture seed: Dana (21) at Prairie Ridge (10) last talked Oct 20. Archive
    and restore on Wed Nov 4: her contact reads the fresh clock at once."""
    avery = bd_as_user(1)
    before = avery.get("/api/bd/contacts/21").json()["contact"]
    assert (before["next_due_date"], before["cadence_from"]) == ("2027-01-19", None)
    assert avery.post("/api/bd/contacts/accounts/10/archive", json={"archived": True}).status_code == 200
    assert avery.post("/api/bd/contacts/accounts/10/archive", json={"archived": False}).status_code == 200
    after = avery.get("/api/bd/contacts/21").json()["contact"]
    assert (after["next_due_date"], after["cadence_status"], after["attempts_since_live"], after["cadence_from"]) == \
        ("2027-02-03", "on_track", 0, "2026-11-04")
    row21 = bd_db.execute("select * from contacts_summary where id = 21").fetchone()
    assert not any(r.startswith(("Last live talk", "Restored")) for r in
                   priority.score(row21, {"has_open_task": False}, D(TODAY))["reasons"])
