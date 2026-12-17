"""Generated (property) coverage for backend/bd/pace.py, the pace bar (#1013: companies marked Done).

tests/test_bd_pace.py pins a fixed case table and 300 random cases against bd-core.js. This file adds
invariants that must hold for EVERY input, found by hypothesis (deterministic on CI: conftest.py
registers the "ci" profile), and fills the gaps that table leaves:

  * js_round is floor(x + 1/2) on exact values: ties go towards +infinity, it is monotone and
    shifts with whole numbers;
  * pace_goal is floor(520 x days(start..Dec 31) / days_in_year): 520 from January 1, never more, never
    up as the start moves later, at least 1 (Dec 31 alone is 1.4);
  * pace_from_totals: year/as_of follow the date; the goal is the start's; required_to_date stays within
    [0, goal], never goes down as the year goes on, is 0 before the start and the whole goal on Dec 31;
    delta and pct are exactly the JavaScript roundings of the exact quantities; the state is ahead /
    close / behind by the exact rule and never gets worse with more done; the label has its three shapes;
  * pace(): agrees with an independent oracle that groups the tasks into rows, applies the row rule
    and counts one per company per week whose latest done date is from the start to today (Central),
    and with pace_from_totals over that count; an open, snoozed or carried task never adds one, and
    Undo of a row never adds one;
  * ONE batched node run of generated task lists through BDCore.pace.

Fictional data only; every date is passed in, nothing reads a clock.
"""
import calendar
import datetime as dt
import json
import math
import re
import tempfile
from fractions import Fraction
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from bd import company_facts, pace
from _node import last_json_line, run_node
from test_bd_core_js import CORE, HARNESS

DASH = "—"
FIRST = dt.date(2024, 1, 1)
LAST = dt.date(2030, 12, 31)

# ── strategies ───────────────────────────────────────────────────────────────────────────────
dates = st.dates(min_value=FIRST, max_value=LAST)
# Jan 1, Feb 28/29 and Dec 31 of leap and common years, so the edges are always in the mix.
edge_dates = st.sampled_from([dt.date(y, m, d) for y in (2024, 2025, 2026, 2028, 2029, 2030)
                              for (m, d) in ((1, 1), (2, 28), (3, 1), (12, 31))]
                             + [dt.date(2024, 2, 29), dt.date(2028, 2, 29)])
any_date = st.one_of(dates, edge_dates)
completed_counts = st.integers(0, 600)
ratios = st.integers(-10_000, 10_000).flatmap(lambda n: st.integers(1, 40).map(lambda d: Fraction(n, d)))


def diy(year):
    return 366 if calendar.isleap(year) else 365


def exact(x: float) -> Fraction:
    """A short decimal float (13.7) as the exact decimal it prints as."""
    return Fraction(repr(x))


def start_texts(day):
    """Starts to try against `day`: none, junk, last year's, next year's, and every kind of this year's."""
    return st.one_of(
        st.none(), st.just(""), st.just("soon"),
        st.just("%d-12-07" % (day.year - 1)), st.just("%d-03-08" % (day.year + 1)),
        st.dates(min_value=dt.date(day.year, 1, 1), max_value=dt.date(day.year, 12, 31)).map(lambda d: d.isoformat()))


# ── js_round ─────────────────────────────────────────────────────────────────────────────────
@given(ratios)
def test_js_round_is_floor_of_x_plus_a_half(x):
    r = pace.js_round(x)
    assert isinstance(r, int)
    assert r - Fraction(1, 2) <= x < r + Fraction(1, 2)       # the nearest whole number, tie up


@given(st.integers(-5000, 5000))
def test_js_round_sends_every_half_towards_plus_infinity(n):
    assert pace.js_round(Fraction(2 * n + 1, 2)) == n + 1     # 14.5 -> 15, -14.5 -> -14, -0.5 -> 0
    assert pace.js_round(n) == n


@given(ratios, ratios)
def test_js_round_is_monotone(a, b):
    lo, hi = sorted((a, b))
    assert pace.js_round(lo) <= pace.js_round(hi)


@given(ratios, st.integers(-500, 500))
def test_js_round_shifts_with_whole_numbers(x, k):
    assert pace.js_round(x + k) == pace.js_round(x) + k


# ── the goal ─────────────────────────────────────────────────────────────────────────────────
@given(any_date)
def test_the_goal_is_ten_a_week_from_the_start_rounded_down(start):
    days_left = (dt.date(start.year, 12, 31) - start).days + 1
    got = pace.pace_goal(start)
    assert isinstance(got, int)
    assert got == math.floor(Fraction(520 * days_left, diy(start.year)))
    assert got <= Fraction(520 * days_left, diy(start.year)) < got + 1
    assert 1 <= got <= 520
    assert (got == 520) == (start.month == 1 and start.day == 1)


@given(any_date, st.integers(0, 365))
def test_a_later_start_never_raises_the_goal(start, later):
    moved = min(start + dt.timedelta(days=later), dt.date(start.year, 12, 31))
    assert pace.pace_goal(moved) <= pace.pace_goal(start)


# ── pace_from_totals ─────────────────────────────────────────────────────────────────────────
@given(completed_counts, any_date, st.booleans(), st.data())
def test_the_object_follows_the_date_and_the_start(completed, day, as_text, data):
    start = data.draw(start_texts(day))
    got = pace.pace_from_totals(completed, day.isoformat() if as_text else day, start)
    begin = pace.effective_start(start, day)
    assert got["year"] == day.year and got["as_of"] == day.isoformat()
    assert got["start"] == begin.isoformat() and got["completed"] == completed
    assert set(got) == {"year", "as_of", "start", "annual_target", "required_to_date", "completed",
                        "done_before_crm", "target_total", "pct", "delta", "state", "label"}
    assert got["annual_target"] == 520 and got["done_before_crm"] == 0
    assert got["target_total"] == pace.pace_goal(begin)


@given(completed_counts, any_date, st.integers(0, 600), st.data())
def test_done_before_crm_adds_its_number_only_in_the_year_of_the_stored_start(completed, day, before, data):
    """#1014: the number joins the count, and so moves pct, delta and state like Done rows would, but only
    while the stored start is a real date in today's year. Otherwise the object is the one without it."""
    start = data.draw(start_texts(day))
    got = pace.pace_from_totals(completed, day, start, before)
    own_year = pace.effective_start(start, day).isoformat() == start
    extra = before if own_year else 0
    assert got["done_before_crm"] == extra == pace.done_before_crm(start, day, before)
    assert got == dict(pace.pace_from_totals(completed + extra, day, start), done_before_crm=extra)


@given(completed_counts, any_date, st.data())
def test_required_to_date_is_the_rounded_daily_share_inside_the_goal(completed, day, data):
    start = data.draw(start_texts(day))
    got = pace.pace_from_totals(completed, day, start)
    begin = pace.effective_start(start, day)
    so_far = (day - begin).days + 1 if begin <= day else 0
    share = Fraction(pace.js_round(Fraction(10 * 520 * so_far, diy(day.year))), 10)
    required = exact(got["required_to_date"])
    assert required == min(share, got["target_total"])
    assert 0 <= required <= got["target_total"]
    assert (required * 10).denominator == 1                   # one decimal, nothing finer
    if begin > day:
        assert required == 0 and got["delta"] == completed    # nothing due yet


@given(st.integers(2024, 2030), st.integers(1, 366), st.integers(1, 366), st.data())
def test_required_to_date_never_goes_down_as_the_year_goes_on(year, a, b, data):
    ndays = diy(year)
    early, late = sorted((min(a, ndays), min(b, ndays)))
    d1 = dt.date(year, 1, 1) + dt.timedelta(days=early - 1)
    d2 = dt.date(year, 1, 1) + dt.timedelta(days=late - 1)
    start = data.draw(start_texts(d1))
    assert pace.pace_from_totals(0, d1, start)["required_to_date"] <= pace.pace_from_totals(0, d2, start)["required_to_date"]


@given(completed_counts, st.integers(2024, 2030), st.data())
def test_on_the_last_day_of_the_year_the_whole_goal_is_due(completed, year, data):
    day = dt.date(year, 12, 31)
    got = pace.pace_from_totals(completed, day, data.draw(start_texts(day)))
    assert exact(got["required_to_date"]) == got["target_total"]
    assert got["delta"] == math.floor(completed - Fraction(got["target_total"]))


@given(completed_counts, any_date, st.data())
def test_delta_rounds_down_and_pct_is_the_javascript_rounding(completed, day, data):
    got = pace.pace_from_totals(completed, day, data.draw(start_texts(day)))
    assert got["delta"] == math.floor(completed - exact(got["required_to_date"]))
    # delta and its label never contradict the state: under Today's pace (close or behind) is at least 1
    # behind; ahead is 0 ("right on pace") or more.
    assert (got["delta"] < 0) == (got["state"] != "ahead")
    assert ("behind pace" in got["label"]) == (got["state"] != "ahead")
    assert got["pct"] == pace.js_round(Fraction(100 * completed, got["target_total"]))
    assert isinstance(got["delta"], int) and isinstance(got["pct"], int) and got["pct"] >= 0


@given(completed_counts, any_date, st.data())
def test_the_state_is_ahead_close_or_behind_by_the_exact_rule(completed, day, data):
    got = pace.pace_from_totals(completed, day, data.draw(start_texts(day)))
    due = exact(got["required_to_date"])
    if completed >= due:
        want = "ahead"
    elif completed > due * Fraction(9, 10):                   # less than 10% under
        want = "close"
    else:
        want = "behind"                                       # exactly 10% under, or further
    assert got["state"] == want


RANK = {"behind": 0, "close": 1, "ahead": 2}


@given(completed_counts, st.integers(0, 50), any_date, st.data())
def test_more_done_never_makes_the_state_worse(completed, more, day, data):
    start = data.draw(start_texts(day))
    a = pace.pace_from_totals(completed, day, start)
    b = pace.pace_from_totals(completed + more, day, start)
    assert RANK[a["state"]] <= RANK[b["state"]]
    assert a["pct"] <= b["pct"]


@given(completed_counts, any_date)
def test_the_label_has_exactly_three_shapes(completed, day):
    got = pace.pace_from_totals(completed, day)
    head = "%d BD Pace: %d%% %s " % (day.year, got["pct"], DASH)
    assert got["label"].startswith(head)
    tail = got["label"][len(head):]
    assert re.fullmatch(r"right on pace|1 company (ahead of|behind) pace|\d+ companies (ahead of|behind) pace",
                        tail), tail


@given(st.integers(1900, 2999), st.integers(0, 100_000))
def test_the_label_says_company_for_exactly_one_and_companies_for_two_or_more(year, pct):
    d = "%d BD Pace: %d%% %s " % (year, pct, DASH)
    assert pace.pace_label(year, pct, 1) == d + "1 company ahead of pace"
    assert pace.pace_label(year, pct, -1) == d + "1 company behind pace"
    assert pace.pace_label(year, pct, 2) == d + "2 companies ahead of pace"
    assert pace.pace_label(year, pct, -2) == d + "2 companies behind pace"
    assert pace.pace_label(year, pct, 0) == d + "right on pace"


# ── pace(): the full port against an oracle that counts for itself ───────────────────────────
# How a done_at is written, and how many days it moves the CENTRAL day:
#   T10:00:00-06:00             10:00 or 11:00 in Central, the same day (winter or summer);
#   T12:00:00Z                  06:00 or 07:00 in Central, the same day;
#   T03:00:00Z                  21:00 or 22:00 in Central, the day BEFORE.
shapes = st.sampled_from([("%sT10:00:00-06:00", 0), ("%sT12:00:00Z", 0), ("%sT03:00:00Z", -1)])
task_specs = st.lists(st.tuples(st.integers(0, 6),                       # company
                                st.integers(-60, 30),                    # the week, in weeks from today's
                                st.integers(0, 2),                       # which batch of that week
                                st.sampled_from(["new", "followup", "maintenance"]),
                                st.sampled_from(["done", "done", "open", "snoozed", "carried"]),
                                st.integers(0, 9), shapes),              # done this many days after Monday
                      max_size=30)


def build(specs, today):
    monday = today - dt.timedelta(days=today.weekday())
    tasks, central = [], []
    for company, wk, batch, kind, status, off, (fmt, shift) in specs:
        week = monday + dt.timedelta(weeks=wk)
        written = week + dt.timedelta(days=off)
        done = status == "done"
        tasks.append({"kind": kind, "batch_id": int(week.strftime("%Y%m%d")) * 10 + batch, "status": status,
                      "done_at": fmt % written.isoformat() if done else None,
                      "week_start": week.isoformat(), "company_id": company})
        central.append(written + dt.timedelta(days=shift) if done else None)
    return tasks, central


def oracle(tasks, central, begin, today):
    rows = {}
    for t, day in zip(tasks, central, strict=True):
        key = ("due", t["week_start"], t["company_id"]) if t["kind"] == "maintenance" else (t["batch_id"], t["company_id"])
        rows.setdefault(key, []).append((t, day))
    counted = set()
    for key, members in rows.items():
        status = company_facts.row_status([t["status"] for t, _ in members], due=key[0] == "due")
        if status != "done":
            continue
        when = max(day for t, day in members if t["status"] == "done")
        if begin <= when <= today:
            counted.add((members[0][0]["week_start"], members[0][0]["company_id"]))
    return len(counted)


@given(task_specs, any_date, st.data())
def test_pace_counts_the_done_rows_one_per_company_per_week(specs, today, data):
    start = data.draw(start_texts(today))
    tasks, central = build(specs, today)
    begin = pace.effective_start(start, today)
    done = oracle(tasks, central, begin, today)
    got = pace.pace(tasks, today, start)
    assert got["completed"] == done
    assert got == pace.pace_from_totals(done, today, start)
    assert pace.pace(tasks, today.isoformat(), start) == got        # text or date, same answer
    assert done <= len({(t["week_start"], t["company_id"]) for t in tasks})


@given(task_specs, any_date, st.integers(0, 6), st.sampled_from(["open", "snoozed", "carried"]))
def test_a_task_that_is_not_done_on_a_new_row_adds_nothing(specs, today, company, status):
    tasks, _ = build(specs, today)
    week = (today - dt.timedelta(days=today.weekday())).isoformat()
    extra = {"kind": "new", "batch_id": 1, "status": status, "done_at": None, "week_start": week,
             "company_id": 100 + company}
    assert pace.pace(tasks + [extra], today)["completed"] == pace.pace(tasks, today)["completed"]


@given(task_specs, any_date, st.data())
def test_undo_of_a_row_never_adds_one(specs, today, data):
    tasks, _ = build(specs, today)
    if not tasks:
        return
    k = data.draw(st.integers(0, len(tasks) - 1))
    batch, company = tasks[k]["batch_id"], tasks[k]["company_id"]
    undone = [dict(t, status="open", done_at=None) if (t["batch_id"], t["company_id"]) == (batch, company) else t
              for t in tasks]
    assert pace.pace(undone, today)["completed"] <= pace.pace(tasks, today)["completed"]


@given(task_specs, any_date)
def test_the_count_never_falls_as_today_moves_on_within_the_year(specs, today):
    tasks, _ = build(specs, today)
    later = dt.date(today.year, 12, 31)
    assert pace.pace(tasks, today)["completed"] <= pace.pace(tasks, later)["completed"]


def test_a_day_boundary_and_a_year_boundary_are_read_in_central_time():
    def one(done_at, today, start=None):
        return pace.pace([{"kind": "new", "batch_id": 1, "status": "done", "done_at": done_at,
                           "week_start": "2025-12-29", "company_id": 1}], today, start)["completed"]
    # 04:00Z on Jan 1 is 22:00 Central on Dec 31: last year's, even though UTC says 2026.
    assert one("2026-01-01T04:00:00Z", "2026-01-01") == 0
    assert one("2026-01-01T06:30:00Z", "2026-01-01") == 1
    assert one("2026-01-01T04:00:00Z", "2025-12-31") == 1
    # An unreadable or missing done_at is not counted and does not raise.
    assert one("not a date", "2026-06-01") == 0 and one(None, "2026-06-01") == 0
    assert pace.pace(None, "2026-06-01")["completed"] == 0


# ── weekly_progress ──────────────────────────────────────────────────────────────────────────
@given(st.lists(st.sampled_from(["done", "open", "snoozed", "carried", None]), max_size=30))
def test_weekly_progress_counts_done_tasks_and_keeps_everything_in_the_total(statuses):
    got = pace.weekly_progress([{"status": s} for s in statuses])
    assert got == {"done": statuses.count("done"), "total": len(statuses),
                   "label": "%d of %d done" % (statuses.count("done"), len(statuses))}
    assert 0 <= got["done"] <= got["total"]


def test_weekly_progress_of_nothing_and_of_a_generator():
    assert pace.weekly_progress(None) == {"done": 0, "total": 0, "label": "0 of 0 done"}
    got = pace.weekly_progress({"status": s} for s in ("done", "open", "done"))
    assert got == {"done": 2, "total": 3, "label": "2 of 3 done"}


@given(completed_counts, any_date, st.sampled_from(["T23:30:00Z", "T00:00:00-06:00", " ", "T10:00:00"]))
def test_a_timestamp_text_for_today_is_read_by_its_first_ten_characters(completed, day, tail):
    got = pace.pace_from_totals(completed, day.isoformat() + tail)
    assert got == pace.pace_from_totals(completed, day)
    assert got["as_of"] == day.isoformat()


# ── one batched node run against BDCore.pace ─────────────────────────────────────────────────
def a_start(day, kind):
    """A start of each kind for `day`: none, empty, last year's, next year's, Jan 1, Dec 7, mid-June."""
    return [None, "", "%d-12-07" % (day.year - 1), "%d-03-08" % (day.year + 1), "%d-01-01" % day.year,
            "%d-12-07" % day.year, "%d-06-15" % day.year][kind]


@settings(max_examples=5)
@given(st.lists(st.tuples(any_date, task_specs, st.integers(0, 6)), min_size=20, max_size=60))
def test_pace_agrees_with_bd_core_js_on_a_generated_batch(batch):
    cases = []
    for k, (day, specs, kind) in enumerate(batch):
        tasks, _ = build(specs, day)
        cases.append({"id": "gen:%d" % k, "fn": "pace", "args": [tasks, day.isoformat(), a_start(day, kind)]})
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "cases.json"
        path.write_text(json.dumps(cases), encoding="utf-8")
        proc = run_node(HARNESS, CORE, path)
    assert proc.returncode == 0, proc.stderr
    js = last_json_line(proc.stdout)["results"]
    diffs = []
    for case in cases:
        got = pace.pace(*case["args"])
        if got != js[case["id"]]:
            diffs.append("%s: python %r != js %r" % (case["id"], got, js[case["id"]]))
    assert not diffs, "\n".join(diffs[:10])
