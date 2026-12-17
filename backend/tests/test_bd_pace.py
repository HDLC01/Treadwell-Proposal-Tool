"""backend/bd/pace.py against frontend/bd/js/bd-core.js (BDCore.pace, rowStatus, paceGoal, paceState,
weeklyProgress).

#1013: the pace counts the companies marked Done from the person's Pace counts from date, one per company
per week, against ten companies a week (the goal is 520 x the days from the start to Dec 31 / the days in
the year, rounded down). Touches no longer count.

Two checks:
  * the SAME case tables as tests/test_bd_core_js.py (imported, so a row changed there is a row
    changed here), run through pace.py in plain Python;
  * a few hundred random cases run through BOTH pace.py and bd-core.js itself (node, the same
    harness test_bd_core_js uses), which must agree on every field. That is what catches a
    rounding difference: JavaScript's Math.round sends halves towards +infinity (-14.5 -> -14).
"""
import datetime as _dt
import json
import random

import pytest

from bd import company_facts, pace
from _node import last_json_line, run_node
from test_bd_core_js import (CORE, GOAL_CASES, HARNESS, PACE_CASES, PACE_KEYS, RJ_CRM_ROWS, RJ_ROWS,
                             ROW_STATUS_CASES,
                             STATE_CASES, ptask)

DASH = "—"


@pytest.mark.parametrize("cid, args, expected", PACE_CASES, ids=[c[0] for c in PACE_CASES])
def test_pace_matches_the_shared_table(cid, args, expected):
    got = pace.pace(*args)
    assert got["year"] == int(args[1][:4]) and got["as_of"] == args[1]
    for key, value in expected.items():
        assert got[key] == value, "%s: %s is %r, expected %r" % (cid, key, got[key], value)
    assert set(got) == PACE_KEYS


@pytest.mark.parametrize("cid, args, want", ROW_STATUS_CASES, ids=[c[0] for c in ROW_STATUS_CASES])
def test_the_row_rule_is_company_facts_row_status(cid, args, want):
    statuses, due = args
    assert company_facts.row_status(statuses, due=due) == want


@pytest.mark.parametrize("cid, args, want", GOAL_CASES, ids=[c[0] for c in GOAL_CASES])
def test_the_goal_matches_the_shared_table(cid, args, want):
    assert pace.pace_goal(_dt.date.fromisoformat(args[0])) == want


@pytest.mark.parametrize("cid, args, want", STATE_CASES, ids=[c[0] for c in STATE_CASES])
def test_the_state_matches_the_shared_table(cid, args, want):
    assert pace.pace_state(*args) == want


def test_rj_on_prod_on_dec_15_shows_11_done_from_dec_7_against_35():
    """Spec #1009: rows closed by a logged call before this shipped are stored as done and count (decided
    11). On prod on Dec 15 RJ shows 11 done from Dec 7, not the 78 touches; his goal from Dec 7 is 35."""
    got = pace.pace(RJ_ROWS, "2026-12-15", "2026-12-07")
    assert (got["completed"], got["target_total"], got["required_to_date"]) == (11, 35, 12.8)
    assert (got["state"], got["pct"], got["delta"]) == ("behind", 31, -2)
    assert got["label"] == "2026 BD Pace: 31% " + DASH + " 2 companies behind pace"
    assert got == pace.pace_from_totals(11, "2026-12-15", "2026-12-07")


def test_rj_after_the_release_step_shows_31_on_dec_15():
    """#1014's release step: Pace counts from Nov 23 and 20 done before the CRM, no Done rows before Dec 7.
    Read Dec 15 his pace is 20 + 11 = 31 against a 2026 goal of 55."""
    got = pace.pace(RJ_CRM_ROWS, "2026-12-15", "2026-11-23", 20)
    assert (got["completed"], got["done_before_crm"], got["target_total"]) == (31, 20, 55)
    assert got == pace.pace_from_totals(11, "2026-12-15", "2026-11-23", 20)
    # On Jan 1, 2027 his pace starts the full year again (goal 520) and the 20 stop counting.
    new_year = pace.pace([], "2027-01-01", "2026-11-23", 20)
    assert (new_year["completed"], new_year["done_before_crm"], new_year["target_total"]) == (0, 0, 520)


@pytest.mark.parametrize("stored, today, n, want", [
    ("2026-11-23", "2026-12-15", 20, 20),
    (_dt.date(2026, 11, 23), _dt.date(2026, 12, 15), 20, 20),     # database values
    ("2026-11-23", "2026-12-15", 0, 0),
    ("2026-11-23", "2027-01-01", 20, 0),                          # the year moved on
    (None, "2026-12-15", 20, 0),                                  # no date: nothing of their own year
    ("2027-01-04", "2026-12-15", 20, 0),                          # a later year's date: not yet
    ("2026-02-30", "2026-12-15", 20, 0),                          # not a real date
    ("2026-11-23", "2026-12-15", None, 0),
    ("2026-11-23", "2026-12-15", -1, 0),
    ("2026-11-23", "2026-12-15", True, 0),
    ("2026-11-23", "2026-12-15", 2.5, 0),
    ("2026-11-23", "2026-12-15", 20.0, 20),
])
def test_done_before_crm_counts_only_in_the_year_of_the_stored_start(stored, today, n, want):
    assert pace.done_before_crm(stored, today, n) == want


@pytest.mark.parametrize("start, want", [("2026-11-23", 55), ("2026-12-07", 35), ("2027-01-01", 520)])
def test_the_goals_from_the_ticket(start, want):
    assert pace.pace_from_totals(0, start, start)["target_total"] == want


def test_the_goal_rounds_down_where_half_up_gives_one_more():
    # Nov 23 to Dec 31 is 39 days: 520 x 39 / 365 = 55.56. Half up would be 56.
    from fractions import Fraction
    assert pace.js_round(Fraction(520 * 39, 365)) == 56
    assert pace.pace_goal(_dt.date(2026, 11, 23)) == 55


def test_a_leap_year_uses_366_days():
    # Jul 1 to Dec 31 is 184 days either way: 520 x 184 / 366 = 261.4 -> 261; over 365 it would be 262.
    assert pace.pace_goal(_dt.date(2028, 7, 1)) == 261
    assert pace.pace_goal(_dt.date(2027, 7, 1)) == 262
    assert pace.pace_from_totals(0, "2028-12-31")["required_to_date"] == 520.0


@pytest.mark.parametrize("stored, today, want", [
    (None, "2026-12-10", "2026-01-01"),                    # no date: January 1
    ("", "2026-12-10", "2026-01-01"),
    ("2026-12-07", "2026-12-10", "2026-12-07"),            # this year: kept
    ("2026-12-07", "2026-12-07", "2026-12-07"),
    ("2026-12-20", "2026-12-10", "2026-12-20"),            # later than today: kept (nothing due yet)
    ("2025-12-07", "2026-12-10", "2026-01-01"),            # an earlier year: January 1
    ("2026-12-07", "2027-01-01", "2027-01-01"),            # the year turned
    ("2027-03-08", "2027-03-10", "2027-03-08"),
    ("2027-03-08", "2026-12-10", "2026-01-01"),            # a later year than today's: not yet
    ("garbage", "2026-12-10", "2026-01-01"),
    ("2026-02-30", "2026-12-10", "2026-01-01"),            # not a real date
    (_dt.date(2026, 12, 7), "2026-12-10", "2026-12-07"),   # a database date
])
def test_effective_start(stored, today, want):
    assert pace.effective_start(stored, today).isoformat() == want


def test_a_start_after_today_owes_nothing():
    got = pace.pace_from_totals(0, "2026-12-10", "2026-12-20")
    assert (got["required_to_date"], got["completed"], got["delta"], got["state"]) == (0.0, 0, 0, "ahead")
    assert got["target_total"] == 17 and got["start"] == "2026-12-20"


def test_the_due_figure_never_passes_the_goal():
    # Dec 7 to Dec 31: the exact due figure is 35.6, held at the goal, 35.
    got = pace.pace_from_totals(0, "2026-12-31", "2026-12-07")
    assert got["target_total"] == 35 and got["required_to_date"] == 35.0 and got["delta"] == -35


def test_the_state_boundaries_on_the_whole_object():
    # Dec 1 to Dec 7 is 7 days: due 10.0. 10 is at Today's pace (ahead), 9 exactly 10% under (behind).
    assert pace.pace_from_totals(10, "2026-12-07", "2026-12-01")["state"] == "ahead"
    assert pace.pace_from_totals(9, "2026-12-07", "2026-12-01")["state"] == "behind"
    # Dec 7 to Dec 15: due 12.8. 12 is 6% under (close), 11 is 14% under (behind), 13 is over (ahead).
    assert [pace.pace_from_totals(n, "2026-12-15", "2026-12-07")["state"] for n in (11, 12, 13)] == \
        ["behind", "close", "ahead"]


def test_undo_takes_a_row_out_and_only_done_rows_count():
    done = [ptask(1, "2026-12-07", "2026-12-08"), ptask(2, "2026-12-07", "2026-12-09")]
    assert pace.pace(done, "2026-12-15", "2026-12-07")["completed"] == 2
    undone = [done[0], ptask(2, "2026-12-07")]              # Undo: open again, done_at cleared
    assert pace.pace(undone, "2026-12-15", "2026-12-07")["completed"] == 1
    for status in ("snoozed", "carried"):                    # Not this week, an archive, a carry
        assert pace.pace([ptask(3, "2026-12-07", status=status)], "2026-12-15", "2026-12-07")["completed"] == 0


def test_a_database_row_reads_like_a_page_row():
    """GET /api/bd/week hands pace() database values: dates and aware datetimes, not strings."""
    tz = _dt.timezone(_dt.timedelta(hours=-6))
    rows = [{"kind": "new", "batch_id": 7, "status": "done", "done_at": _dt.datetime(2026, 12, 7, 0, 30, tzinfo=tz),
             "week_start": _dt.date(2026, 12, 7), "company_id": 1},
            {"kind": "new", "batch_id": 7, "status": "done",
             "done_at": _dt.datetime(2026, 12, 7, 5, 30, tzinfo=_dt.timezone.utc),       # 11:30 PM Dec 6
             "week_start": _dt.date(2026, 11, 30), "company_id": 2}]
    assert pace.pace(rows, _dt.date(2026, 12, 10), _dt.date(2026, 12, 7))["completed"] == 1


def test_weekly_progress_matches_the_shared_table():
    tasks = [{"status": "done"}] * 7 + [{"status": "open"}, {"status": "snoozed"}, {"status": "open"}]
    assert pace.weekly_progress(tasks) == {"done": 7, "total": 10, "label": "7 of 10 done"}
    assert pace.weekly_progress([]) == {"done": 0, "total": 0, "label": "0 of 0 done"}
    assert pace.weekly_progress(None) == {"done": 0, "total": 0, "label": "0 of 0 done"}
    carried = [{"status": "done"}, {"status": "carried"}, {"status": "snoozed"}]
    assert pace.weekly_progress(carried) == {"done": 1, "total": 3, "label": "1 of 3 done"}


@pytest.mark.parametrize("x, want", [(0.5, 1), (1.5, 2), (2.5, 3), (-0.5, 0), (-14.5, -14),
                                     (-14.6, -15), (-14.4, -14), (12.49, 12), (0, 0)])
def test_js_round_sends_halves_up(x, want):
    from fractions import Fraction
    assert pace.js_round(Fraction(str(x))) == want


def test_labels():
    assert pace.pace_label(2026, 31, -2) == "2026 BD Pace: 31% " + DASH + " 2 companies behind pace"
    assert pace.pace_label(2026, 90, 1) == "2026 BD Pace: 90% " + DASH + " 1 company ahead of pace"
    assert pace.pace_label(2026, 50, -1) == "2026 BD Pace: 50% " + DASH + " 1 company behind pace"
    assert pace.pace_label(2026, 50, 0) == "2026 BD Pace: 50% " + DASH + " right on pace"


# ── random cases through bd-core.js itself ───────────────────────────────────────────────────
def _random_tasks(rnd, year):
    weeks = [_dt.date(year, 1, 5) + _dt.timedelta(weeks=k) for k in range(-2, 53)]
    tasks = []
    for _ in range(rnd.randint(0, 80)):
        week = rnd.choice(weeks)
        status = rnd.choice(["done", "done", "done", "open", "snoozed", "carried"])
        done_at = None
        if status == "done":
            day = week + _dt.timedelta(days=rnd.randint(0, 9))
            done_at = "%sT%02d:%02d:00%s" % (day.isoformat(), rnd.randint(0, 23), rnd.randint(0, 59),
                                             rnd.choice(["-06:00", "-05:00", "Z"]))
        tasks.append({"kind": rnd.choice(["new", "followup", "maintenance"]),
                      "batch_id": int(week.strftime("%Y%m%d")) * 10 + rnd.randint(0, 2), "status": status,
                      "done_at": done_at, "week_start": week.isoformat(), "company_id": rnd.randint(1, 25)})
    return tasks


def _random_cases(n=300, seed=20261215):
    rnd = random.Random(seed)
    cases = []
    for k in range(n):
        year = rnd.choice([2025, 2026, 2027, 2028])
        today = "%d-%02d-%02d" % (year, rnd.randint(1, 12), rnd.randint(1, 28))
        if rnd.random() < 0.1:
            today = "%d-12-31" % year
        start = rnd.choice([None, None, "%d-%02d-%02d" % (year - 1, rnd.randint(1, 12), rnd.randint(1, 28)),
                            "%d-%02d-%02d" % (year, rnd.randint(1, 12), rnd.randint(1, 28)),
                            "%d-%02d-%02d" % (year, rnd.randint(1, 12), rnd.randint(1, 28)),
                            "%d-12-07" % year, "%d-11-23" % year, "%d-01-01" % year, "%d-02-29" % year,
                            "%d-%02d-%02d" % (year + 1, rnd.randint(1, 12), rnd.randint(1, 28)), "soon", ""])
        before = rnd.choice([0, 0, 0, 20, 3, None])           # Done before the CRM (#1014)
        cases.append({"id": "rand:%d" % k, "fn": "pace", "args": [_random_tasks(rnd, year), today, start, before]})
    return cases


def test_pace_agrees_with_bd_core_js_on_random_cases(tmp_path):
    cases = _random_cases()
    for n in range(0, 40):                                  # every state edge on Dec 7 to Dec 15 (12.8 due)
        rows = [ptask(c, "2026-12-07", "2026-12-08") for c in range(n)]
        cases.append({"id": "edge:%d" % n, "fn": "pace", "args": [rows, "2026-12-15", "2026-12-07"]})
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases), encoding="utf-8")
    proc = run_node(HARNESS, CORE, path)
    assert proc.returncode == 0, proc.stderr
    js = last_json_line(proc.stdout)["results"]
    diffs = []
    states = set()
    for case in cases:
        want = js[case["id"]]
        got = pace.pace(*case["args"])
        states.add(got["state"])
        if got != want:
            diffs.append("%s: python %r != js %r" % (case["id"], got, want))
    assert not diffs, "\n".join(diffs[:20])
    assert states == {"ahead", "close", "behind"}, "the random cases must reach every state"
