"""The annual pace bar and the "N of 10" headline: a port of BDCore.pace / weeklyProgress
(frontend/bd/js/bd-core.js). The two must give the same answers; tests/test_bd_pace.py runs the same
case table as tests/test_bd_core_js.py, plus random cases through node against bd-core.js itself.

    pace(contacts, interactions, today, start)        the full port (dicts in, the Pace object out)
    pace_from_totals(annual, completed, today, start) the same numbers from SQL sums (GET /api/week)
    effective_start(stored, today)                    the day a person's pace counts from
    weekly_progress(tasks)                            {"done", "total", "label"}

The rules (api-contract.md, WeekView; #941 gave each person their own start date, and Hanz, 2026-12-14,
kept every touch of the year in the count: the start moves only the goal and the due figure):
    start             the person's stored "pace counts from" date when it is in today's Central year,
                      else January 1 of today's year (no date, or a date from an earlier or a later
                      year). A date later than today is kept: nothing is due until it.
    annual_target     sum of every owned contact's frequency (missing, 0 or bad = the category
                      default: 4 bd, 3 maintenance): the whole year
    target_total      the goal from `start` to Dec 31: annual x days(start..Dec 31) / days_in_year, a whole
                      number of touches (half up) unless start is January 1, when it is annual itself
    required_to_date  annual x days(start..today) / days_in_year, one decimal (Central day), 0 before
                      `start`, and never above target_total (a rounded goal must not be passed by its own
                      due figure on Dec 31)
    completed         touches (live call, meeting, hosted) dated January 1 of today's year through today,
                      whatever `start` is (touches before the start are never dropped)
    pct               round(100 x completed / target_total), 0 when there is no goal
    delta             round(completed - required_to_date)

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

MAINTENANCE_TOUCHES = 3
DEFAULT_FREQUENCY_BD = 4
DASH = "—"


def js_round(x: Any) -> int:
    """JavaScript's Math.round on an exact number: floor(x + 1/2)."""
    return math.floor(Fraction(x) + Fraction(1, 2))


def _number(v: Any) -> Any:
    """JavaScript's Number(v) for the values a frequency can hold; None for NaN."""
    if v is None:
        return 0
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        return None if isinstance(v, float) and math.isnan(v) else v
    try:
        text = str(v).strip()
        if text == "":
            return 0
        f = float(text)
    except (TypeError, ValueError):
        return None
    if math.isnan(f):
        return None
    return int(f) if f.is_integer() else f


def freq_of(contact: Any) -> int | float:
    """Live talks a year this contact needs (BDCore.freqOf)."""
    f = _number((contact or {}).get("frequency_per_year"))
    if f is not None and f > 0:
        return f
    return MAINTENANCE_TOUCHES if (contact or {}).get("category") == "maintenance" else DEFAULT_FREQUENCY_BD


def is_touch(i: Any) -> bool:
    """The one counting rule (BDCore.isTouch); a `counts_as_touch` flag is never trusted."""
    if not i:
        return False
    kind = i.get("kind")
    if kind in ("meeting", "hosted"):
        return True
    return kind == "call" and i.get("outcome") in ("answered", "meeting_set")


def _day(today: Any) -> _dt.date:
    return bizdate.parse_date(today if isinstance(today, _dt.date) else str(today)[:10])


def _biz_date_or_none(v: Any) -> _dt.date | None:
    try:
        return bizdate.biz_date(v)
    except (TypeError, ValueError):
        return None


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


def pace_label(year: int, pct: int, delta: int) -> str:
    head = "%d BD Pace: %d%% %s " % (year, pct, DASH)
    if delta == 0:
        return head + "right on pace"
    n = abs(delta)
    return head + "%d %s" % (n, "interaction" if n == 1 else "interactions") + (
        " ahead of pace" if delta > 0 else " behind pace")


def _plain(x: Any) -> Any:
    """An int for a whole value, else a float (JSON numbers, as JavaScript would print them)."""
    if isinstance(x, Fraction):
        return int(x) if x.denominator == 1 else float(x)
    return x


def pace_from_totals(annual: Any, completed: Any, today: Any, start: Any = None) -> dict:
    """The Pace object from Σ frequency (the whole year's target) and the touches this year through
    today (both already counted). `start` is their stored "pace counts from" date, or None (see
    effective_start); it moves the goal and the due figure, never `completed`, which must already be
    every touch from January 1 of today's year through today."""
    day = _day(today)
    year = day.year
    begin = effective_start(start, day)
    diy = bizdate.days_in_year(year)
    annual_q = Fraction(annual or 0)
    completed = int(completed or 0)                              # the year's touches, whatever the start
    days_left = (_dt.date(year, 12, 31) - begin).days + 1       # start..Dec 31, both ends counted
    days_so_far = (day - begin).days + 1 if begin <= day else 0  # start..today, both ends counted
    if begin == _dt.date(year, 1, 1):
        goal = annual_q                                          # the whole year, as it always was
    else:
        goal = Fraction(js_round(annual_q * days_left / diy))    # a share of the year: whole touches
    required = min(Fraction(js_round(10 * annual_q * days_so_far / diy), 10), goal)
    pct = js_round(100 * Fraction(completed) / goal) if goal > 0 else 0
    delta = js_round(completed - required)
    return {
        "year": year,
        "as_of": day.isoformat(),
        "start": begin.isoformat(),
        "annual_target": _plain(annual_q),
        "required_to_date": float(required),
        "completed": completed,
        "target_total": _plain(goal),
        "pct": pct,
        "delta": delta,
        "label": pace_label(year, pct, delta),
    }


def pace(contacts: Any, interactions: Any, today: Any, start: Any = None) -> dict:
    """BDCore.pace: `contacts` are the owner's contacts, `interactions` any interactions (only
    those of these contacts, that are touches, dated January 1 of today's year up to today, count).
    `start` (effective_start: January 1 without one) moves only the goal and the due figure."""
    day = _day(today)
    jan_first = _dt.date(day.year, 1, 1)
    ids: set[Any] = set()
    target = Fraction(0)
    for c in contacts or []:
        ids.add(c.get("id"))
        target += Fraction(freq_of(c))
    completed = 0
    for i in interactions or []:
        if not is_touch(i) or i.get("contact_id") not in ids:
            continue
        d = _biz_date_or_none(i.get("occurred_at"))
        if d is not None and jan_first <= d <= day:
            completed += 1
    return pace_from_totals(target, completed, day, start)


def weekly_progress(tasks: Any) -> dict:
    """BDCore.weeklyProgress: done / total of a list of tasks (snoozed ones stay in the total)."""
    items = list(tasks or [])
    done = sum(1 for t in items if t.get("status") == "done")
    return {"done": done, "total": len(items), "label": "%d of %d done" % (done, len(items))}
