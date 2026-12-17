"""The pace bar and the "N of 10" headline: a port of BDCore.pace / paceGoal / paceState / rowStatus /
weeklyProgress (frontend/bd/js/bd-core.js). The two must give the same answers; tests/test_bd_pace.py runs
the same case tables as tests/test_bd_core_js.py, plus random cases through node against bd-core.js itself.

    pace(tasks, today, start, before)         the full port (task dicts in, the Pace object out)
    pace_from_totals(completed, today, start, before)  the same object from a count of Done rows already made
    done_before_crm(start, today, before)     how many of a person's "Done before the CRM" count today
    pace_goal(start)                          the goal from an (effective) start to Dec 31
    pace_state(completed, required_tenths)    "ahead" | "close" | "behind"
    effective_start(stored, today)            the day a person's pace counts from
    weekly_progress(tasks)                    {"done", "total", "label"}

The rules (api-contract.md, WeekView; #941 gave each person their own start date; #1013, spec #1009 P1 to
P3 and P8, Hanz 2026-12-15: "we are not ahead", so the pace counts companies marked Done, not touches):
    start             the person's stored "pace counts from" date when it is in today's Central year,
                      else January 1 of today's year (no date, or a date from an earlier or a later
                      year). A date later than today is kept: nothing is due and nothing counts until it.
    completed         the owner's ROWS marked Done with a done date from `start` to today (Central), one
                      per company per week (a company Done in two weeks counts twice; on the Friday list
                      and a Give me another list of the same week, once). A task's row is its company on
                      its batch; a maintenance task's is its company in its week, on any batch (the "Due
                      now" row, routers/week.py _row_key). A row is done by company_facts.row_status, and
                      its done date is the latest Central done_at of its done tasks. Undo (open again) and
                      "Not this week", an archive or a carry (snoozed, carried) never count. Touches,
                      logged or imported, never count. Plus done_before_crm.
    done_before_crm   #1014 (spec #1009 P7): the person's "Done before the CRM" number (users.done_before_crm,
                      set by a BD admin), added to the Done rows while the stored "pace counts from" date is
                      a real date in today's Central year. No stored date, or one from another year, adds 0:
                      RJ's 20 count for 2026 and stop on Jan 1, 2027. A value that is not a whole number of 0
                      or more adds 0. The Pace object says how many it added, 0 when none.
    annual_target     520: ten companies a week for a whole year
    target_total      the goal from `start` to Dec 31: floor(520 x days(start..Dec 31) / days_in_year),
                      rounded DOWN (55 from Nov 23, 2026: 55.6; 35 from Dec 7; 520 from January 1)
    required_to_date  "Today's pace": 520 x days(start..today) / days_in_year, one decimal (half up), 0
                      before `start`, and never above target_total
    pct               round(100 x completed / target_total)
    delta             floor(completed - required_to_date): whole companies over Today's pace, rounded DOWN, so
                      it is negative exactly when the state is close or behind and the label never says
                      "right on pace" under it (4 done of 4.3 due is -1, not 0)
    state             ahead (completed >= required_to_date), close (less than 10% under it), behind
                      (10% under or more), compared in whole tenths so float noise never moves it

Every round() is JavaScript's Math.round, i.e. floor(x + 1/2): halves go UP, towards +infinity,
so -14.5 is -14 (Decimal's ROUND_HALF_UP would give -15, Python's round() gives -14 only by its
half-to-even luck). The arithmetic is exact (fractions), so float noise never moves a result.
"""
from __future__ import annotations

import datetime as _dt
import math
from fractions import Fraction
from typing import Any

from . import bizdate
from .company_facts import row_status

GOAL_PER_YEAR = 520          # ten companies a week (P8)
DASH = "—"


def js_round(x: Any) -> int:
    """JavaScript's Math.round on an exact number: floor(x + 1/2)."""
    return math.floor(Fraction(x) + Fraction(1, 2))


def _day(today: Any) -> _dt.date:
    return bizdate.parse_date(today if isinstance(today, _dt.date) else str(today)[:10])


def _biz_date_or_none(v: Any) -> _dt.date | None:
    if v is None or v == "":
        return None
    try:
        return bizdate.biz_date(v)
    except (TypeError, ValueError):
        return None


def _week_text(v: Any) -> str:
    return v.isoformat() if isinstance(v, _dt.date) else str(v or "")[:10]


def effective_start(stored: Any, today: Any) -> _dt.date:
    """The day a person's pace counts from, as of Central `today`: `stored` (their "pace counts from"
    date: a date, an exact "YYYY-MM-DD" or nothing) when it falls in today's year, else January 1 of
    today's year. A stored date later than today is kept (nothing is due until it); one from an
    earlier year, from a later year, or that is not a real date is January 1."""
    day = _day(today)
    jan_first = _dt.date(day.year, 1, 1)
    if isinstance(stored, _dt.datetime):
        stored = bizdate.biz_date(stored)                          # the Central day, not the naive or UTC one
    if isinstance(stored, str):
        stored = bizdate.exact_date(stored)
    if isinstance(stored, _dt.date) and stored.year == day.year:
        return stored
    return jan_first


def pace_goal(start: _dt.date) -> int:
    """The goal from `start` (already effective) to Dec 31 of its year: ten companies a week, rounded
    down (BDCore.paceGoal)."""
    days_left = (_dt.date(start.year, 12, 31) - start).days + 1
    return math.floor(Fraction(GOAL_PER_YEAR * days_left, bizdate.days_in_year(start.year)))


def pace_state(completed: int, required_tenths: int) -> str:
    """ahead at or above Today's pace, close when less than 10% under it, else behind. Today's pace is
    given in whole tenths (128 for 12.8), so the comparison is exact (BDCore.paceState)."""
    if 10 * completed >= required_tenths:
        return "ahead"
    if 100 * completed > 9 * required_tenths:
        return "close"
    return "behind"


def pace_label(year: int, pct: int, delta: int) -> str:
    head = "%d BD Pace: %d%% %s " % (year, pct, DASH)
    if delta == 0:
        return head + "right on pace"
    n = abs(delta)
    return head + "%d %s" % (n, "company" if n == 1 else "companies") + (
        " ahead of pace" if delta > 0 else " behind pace")


def _whole_or_zero(n: Any) -> int:
    """`n` when it is a whole number of 0 or more (20.0 is 20, as in JSON; true is not a number), else 0
    (BDCore.paceBeforeCrm's own check)."""
    if isinstance(n, bool):
        return 0
    if isinstance(n, float) and n.is_integer():
        n = int(n)
    return n if isinstance(n, int) and n >= 0 else 0


def done_before_crm(start: Any, today: Any, before: Any) -> int:
    """How many of the person's "Done before the CRM" (`before`) the pace adds as of Central `today`: all of
    them while their stored "pace counts from" date (`start`) is a real date in today's year, else none
    (BDCore.paceBeforeCrm)."""
    day = _day(today)
    if isinstance(start, _dt.datetime):
        start = bizdate.biz_date(start)
    if isinstance(start, str):
        start = bizdate.exact_date(start)
    if not isinstance(start, _dt.date) or start.year != day.year:
        return 0
    return _whole_or_zero(before)


def pace_from_totals(completed: Any, today: Any, start: Any = None, before: Any = 0) -> dict:
    """The Pace object from the count of Done rows already made from the start to today. `start` is the
    stored "pace counts from" date, or None (see effective_start); `before` the person's "Done before the
    CRM" number (see done_before_crm), added to the count."""
    day = _day(today)
    year = day.year
    begin = effective_start(start, day)
    extra = done_before_crm(start, day, before)
    completed = int(completed or 0) + extra
    goal = pace_goal(begin)
    days_so_far = (day - begin).days + 1 if begin <= day else 0  # start..today, both ends counted
    tenths = min(js_round(Fraction(10 * GOAL_PER_YEAR * days_so_far, bizdate.days_in_year(year))), 10 * goal)
    required = Fraction(tenths, 10)
    pct = js_round(Fraction(100 * completed, goal)) if goal > 0 else 0
    delta = (10 * completed - tenths) // 10   # floor, in whole tenths: exact
    return {
        "year": year,
        "as_of": day.isoformat(),
        "start": begin.isoformat(),
        "annual_target": GOAL_PER_YEAR,
        "required_to_date": float(required),
        "completed": completed,
        "done_before_crm": extra,
        "target_total": goal,
        "pct": pct,
        "delta": delta,
        "state": pace_state(completed, tenths),
        "label": pace_label(year, pct, delta),
    }


def done_rows(tasks: Any, begin: _dt.date, day: _dt.date) -> int:
    """How many rows of `tasks` (dicts with kind, batch_id, status, done_at, week_start, company_id) are
    done with a done date from `begin` to `day`, one per company per week."""
    rows: dict = {}
    for t in tasks or []:
        week = _week_text(t.get("week_start"))
        if t.get("kind") == "maintenance":
            key = ("due", week, t.get("company_id"))
        else:
            key = ("batch", t.get("batch_id"), t.get("company_id"))
        rows.setdefault(key, []).append(t)
    counted = set()
    for key, row in rows.items():
        if row_status((t.get("status") for t in row), due=key[0] == "due") != "done":
            continue
        days = [d for d in (_biz_date_or_none(t.get("done_at")) for t in row if t.get("status") == "done") if d]
        if days and begin <= max(days) <= day:
            counted.add((_week_text(row[0].get("week_start")), row[0].get("company_id")))
    return len(counted)


def pace(tasks: Any, today: Any, start: Any = None, before: Any = 0) -> dict:
    """BDCore.pace: `tasks` are the tasks on the owner's lists (see done_rows); `start` is their stored
    "pace counts from" date (effective_start: January 1 without one); `before` their "Done before the CRM"
    number (done_before_crm)."""
    day = _day(today)
    begin = effective_start(start, day)
    return pace_from_totals(done_rows(tasks, begin, day), day, start, before)


def weekly_progress(tasks: Any) -> dict:
    """BDCore.weeklyProgress: done / total of a list of tasks (snoozed and carried ones stay in the total)."""
    items = list(tasks or [])
    done = sum(1 for t in items if t.get("status") == "done")
    return {"done": done, "total": len(items), "label": "%d of %d done" % (done, len(items))}
