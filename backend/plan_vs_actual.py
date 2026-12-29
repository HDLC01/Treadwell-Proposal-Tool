"""Plan vs Actual, the calendar side (#780): one row per Project, built here, laid out by the page.

Project Analytics opens on Plan vs Actual. Each row sets a job's plan from the Treadwell Projects
calendar beside what Raken recorded for it. This module builds the PLAN side; backend/raken_actuals.py
sets the last "Refresh now" read of Raken beside every row (#782): each row's "raken" and
"statuses", the response's "raken" block (state, one plain message, the "as of" time in Central)
and "raken_only". A GET never calls Raken; refresh() does, one at a time, on "Refresh now" and by
itself at 7:30 AM Central (backend/pva_refresh_worker.py, #784), and after every good run it keeps
one snapshot of each listed row's figures (backend/pva_snapshots.py). The words are
GLOSSARY.md's: Project, Mobilization, Punch, Job number, Crew size, Foreman, Workday, Budgeted
workdays, Budgeted crew size, Budgeted hours so far, Deadline.

READING. The calendar is read from 365 days before today to READ_AHEAD_DAYS (120) after, through
project_calendar.read_range (its cache, its stale copies, its plain errors), in pieces of
project_calendar.MAX_SPAN_DAYS laid on a FIXED grid of days counted from GRID_ORIGIN. The pieces do
not move when the day does, so the first read of a new day finds the same cache entries as the day
before: if Google fails then, yesterday's copy is served, and the shared cache gains a new entry
only when the year reaches a new piece. The pieces cover a little more than the year, so what they
return is cut back to the year. An event that spans two pieces comes back from both and is kept once.
The calendar stays read-only and only PROJECT_CALENDAR_ID is ever read (ADR 0001): this module never
talks to Google itself.

GROUPING. Every event read is grouped into Projects, then only the Projects in the window are listed,
and of those, none with a Punch (below):
  * a Mobilization that is not a Punch groups by Job number, else by its name (case and spacing
    ignored);
  * a job half relabelled (#792): a group made by name joins the Job-number group whose name
    matches (case and spacing ignored), and the row is the Job number's, every Mobilization
    counted. When two Job numbers share the name, nothing is guessed: the name group stays its own
    row;
  * a Punch joins the Project with its Job number; with no Job number, or one that matches no job,
    the Project whose name equals the Punch's name with the word "Punch" removed (case and spacing
    ignored). When several Projects share that name, it joins the one whose work ended last before
    the Punch began, else the one that ends last. A Punch whose Job number matched no job may so
    join a Project grouped by name; that row then takes the Punch's Job number. A Punch that matches no
    Project is its own row, labelled Punch;
  * a Project's Start is its first non-Punch Mobilization's first day, and its Deadline the last day
    of its last non-Punch Mobilization. A Punch row's are its Punches' own.

A JOB WITH A PUNCH IS LEFT OUT (Hanz, 2026-12-04: "if a project comes or is labeled as punch, do not
include it in the project analytics... so it doesn't get mixed up"). A Project that has a Punch
anywhere in the read (one Job number's bars, a job grouped by name, or a Punch row of its own) is
never listed, whether its main work finished long ago or it is still running with its Punch booked
later. So it is in no count, no total, not in Last week, the Download, the snapshots or Claude's
notes, all of which are built from the listed rows. Its Job numbers are still "on the calendar", so
its Raken project is never "In Raken, not on the calendar". The response says how many such jobs
the window would have listed ("punch_left_out"), how many Punches that match no job it left out
apart from them ("punch_alone_left_out": such a Punch is no job, so it is never counted as one),
and their bars' event ids ("punch_left_out_ids"), so the page can say so plainly and the Schedule
can say why such a bar has no row.

ONLY ALL-DAY EVENTS ARE JOBS (Hanz, 2026-12-29: a weekly meeting on the calendar was listed as a
job). Every job bar is an all-day event, so one with a time of day is left out where the calendar is
read (_read_year): no row, count, total or anything built from them. The Schedule still shows it.

THE WINDOW. A Project is listed when today (Central) is between its Start and Deadline, its Deadline
was in the last 14 days, its Start is in the next 14 days, or one of its Punches has a Workday within
14 days either side of today. A listed Project's figures use EVERY Mobilization read, not only the
ones inside the window.

THE FIGURES ("so far" stops at yesterday, Central, so a mid-day read never sets half a day of time
cards against a full planned day):
  * Budgeted workdays: the distinct Workdays (Monday to Friday) of its Mobilizations, Punches
    included, up to yesterday;
  * Budgeted hours so far: the sum over its Mobilizations of each one's Workdays so far x its Crew
    size x the hours a day (backend/pva_settings.py: one number, 8 until an admin changes it, #878;
    the response states it as "hours_per_workday"). A Mobilization with no Crew size adds nothing,
    and the row says "Crew size missing" (crew_size_missing) rather than counting it as nobody on
    site. Each bar carries its own term ("planned_hours_so_far", None with no Crew size) and the
    row's figure is their sum, so the job detail's working is built from the same numbers;
  * Budgeted hours ahead (#878, hours_ahead): over every Mobilization and Punch, the Workdays FROM
    today up to its own last day x its Crew size x the hours a day (today is in no Raken read, so
    it is one of the days ahead and counts once). raken_actuals adds them to Actual hours for
    Projected total hours, every bar at its own Crew size, the one running today too (#945: the
    Recent crew of #936 is gone); a job whose bars have all ended has none ahead. The
    calendar is read READ_AHEAD_DAYS ahead so that a later phase of a job is
    in its projection, and in its Deadline, long before it comes into the window. Each bar carries
    its own Workdays from today ("workdays_ahead") and hours ("hours_ahead", None with no Crew
    size), and the row's figure is their sum;
  * the Budgeted crew size (the Crew pair's plan figure): the Crew size of the Mobilization
    running today, else the most recent one to have started, else the first one still to come;
  * Workdays left: Monday to Friday from today through the Deadline while the job runs; a job not
    started is TIMING_STARTS (the page says "Starts <date>"), a finished one TIMING_FINISHED.
  * the day-by-day (#789), the job detail's chart: one entry per Workday of its Mobilizations,
    Punches included, from the read's first day to DAY_BY_DAY_AHEAD_DAYS after today, in date
    order, with the Crew sizes booked that day added up (two
    Mobilizations can overlap) and that times the hours a day. A day from today on is "future"
    and carries the plan only; raken_actuals fills each earlier day's people on site, hours and
    "missed" for a linked row.

THE SUMMARY STRIP (#788), in the same response ("summary"), worked out once the Raken side is set:
  * the four counts (On plan, Behind, Over budget, Not linked) follow each row's own flags, so a job
    Behind and Over budget counts under both and the counts can add up to more than the jobs; a row
    whose Budget pair was not read carries no flag and is counted under none ("unflagged" says how
    many). With Raken not read ("raken_read" false) the counts are no figure, never zeros;
  * last week (raken_actuals.last_week, the previous Monday to Friday, Central): Budgeted hours for
    the week from the day-by-day of each booked Workday that week, against the Actual hours on those
    days' time cards, over the LINKED rows. With Raken not read, the plan of every row with a Job
    number and no Actual figure. "crew_size_missing" when a day that week has no Crew size
    (Budgeted hours for the week are short, or no figure when no day has one);
  * the Budget totals: Budgeted hours (#877, from the jobs' estimates) added up over the linked
    rows whose Budget pair shows them, against their Projected total hours (#878, Treadwell's own),
    with Over/under, and how many rows that is.

NEVER A 500. Not connected answers connected:false; a Google failure with nothing saved answers
ok:true, no projects and the plain error; a stale copy is served with stale:true.
"""
from __future__ import annotations

import datetime as _dt
import logging
import re
import threading
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

import project_calendar as pc
import pva_budget
import pva_claude
import pva_foremen
import pva_settings
import pva_snapshots
import raken_actuals

log = logging.getLogger("treadwell.plan_vs_actual")

ERR_BUILD = "Plan vs Actual could not be worked out just now."

READ_BACK_DAYS = 365
# Far enough ahead that a job's later phases count in its projection and its Deadline (#878): at
# most one more grid piece than two weeks ahead, as a piece is MAX_SPAN_DAYS (120) long.
READ_AHEAD_DAYS = 120
# The job detail's day-by-day looks two weeks ahead, however far the calendar is read.
DAY_BY_DAY_AHEAD_DAYS = 14
# Where the grid of read pieces is counted from. Any fixed day works; it must never move with today.
GRID_ORIGIN = _dt.date(2000, 1, 1)
WINDOW_DAYS = 14
# The hours a day are an admin setting now (#878, backend/pva_settings.py), the same for every Work
# type, Gyp included, until Operations says otherwise.

# The contract with the page (js/project-calendar-core.js names the same values as P.TIMING and
# P.RAKEN_NOT_CONNECTED; tests/test_project_calendar_core_js.py holds the two sides together).
# A row's timing: before its Start, between Start and Deadline, after its Deadline.
TIMING_STARTS = "starts"
TIMING_RUNNING = "running"
TIMING_FINISHED = "finished"
TIMINGS = (TIMING_STARTS, TIMING_RUNNING, TIMING_FINISHED)
# The Raken side of every row until Raken is connected: raken_actuals' own state, named once.
RAKEN_NOT_CONNECTED = raken_actuals.STATE_NOT_CONNECTED

_DAY = _dt.timedelta(days=1)
_PUNCH_WORD = re.compile(r"\bpunch\b", re.IGNORECASE)


def _raken() -> Dict[str, str]:
    """A row's Raken side as build() leaves it. _response() always overwrites it through
    raken_actuals.apply (or raken_actuals.unavailable); it is here so a row built on its own still
    has the key."""
    return {"state": RAKEN_NOT_CONNECTED}


def _response(connected: bool, today: _dt.date, projects: List[Dict[str, Any]], *, hours: int,
              stale: bool = False, fetched_at: Optional[str] = None,
              error: Optional[str] = None, notice: Optional[str] = None,
              numbers: Iterable[str] = (), punch_left_out_ids: Iterable[str] = (),
              punch_left_out: int = 0, punch_alone_left_out: int = 0,
              foremen_jobs: Iterable[Dict[str, Any]] = ()) -> Dict[str, Any]:
    """The whole response. The Raken side of every row, the response's Raken block (its state, one
    plain message, the "as of" time in Central, and whether a "Refresh now" is running) and the
    Raken-only list come from the last "Refresh now", set beside the rows here; Raken itself is
    never called from a GET. Each row's budget (#877, row["budget"]) is set first, from the
    estimates in the tool, whatever the state of Raken; the Raken side reads it back. `numbers`
    are the Job numbers of every job read from the calendar; `hours` the hours a day the rows were
    built with (pva_settings), stated as "hours_per_workday". `punch_left_out` is how many jobs with
    a Punch the window would have listed, `punch_alone_left_out` how many Punches that match no
    job, and `punch_left_out_ids` the bars' event ids of both. `foremen_jobs` are the Foremen
    figures' candidates (#951, pva_foremen.candidates): the response's "foremen" is worked out from
    them, beside the rows, from the same budget rules and kept Raken reads, and never changes a
    row."""
    first, last = read_window(today)
    numbers = list(numbers)
    foremen_jobs = list(foremen_jobs)
    foremen_side, extra = _foremen_side(foremen_jobs, projects, today)
    pva_budget.apply(projects, numbers, extra)
    # Claude's pick of a tie (#880), when it has answered: still a suggestion, never a budget. A
    # tie with no answer waits for the next refresh: a page view never asks Claude.
    pva_claude.apply_ties(projects)
    try:
        side = raken_actuals.apply(projects, today, numbers)
    except Exception as exc:  # noqa: BLE001 - the calendar side must still show
        log.warning("plan vs actual: Raken side not set (%s)", type(exc).__name__)
        side = raken_actuals.unavailable(projects)
    # Claude's note on a Behind or Over budget job (#880), while its figures are the ones the note
    # was written from.
    pva_claude.apply_notes(projects)
    side["raken"]["refreshing"] = _REFRESH_LOCK.locked()
    try:
        strip: Optional[Dict[str, Any]] = summarise(projects, side["raken"], today)
    except Exception as exc:  # noqa: BLE001 - no strip rather than a 500 or a wrong one
        log.warning("plan vs actual: summary strip not worked out (%s)", type(exc).__name__)
        strip = None
    try:
        foremen = (pva_foremen.figures(foremen_jobs, projects, foremen_side)
                   if foremen_side is not None
                   else pva_foremen.unavailable(None))
    except Exception as exc:  # noqa: BLE001 - Plan vs Actual must still show
        log.warning("plan vs actual: Foremen figures not worked out (%s)", type(exc).__name__)
        foremen = pva_foremen.unavailable(foremen_side)
    return {"ok": True, "connected": connected, "stale": stale, "fetched_at": fetched_at,
            "summary": strip, "foremen": foremen,
            "error": error, "notice": notice, "today": today.isoformat(),
            "so_far_through": (today - _DAY).isoformat(),
            "read_from": first.isoformat(), "read_to": last.isoformat(),
            "hours_per_workday": hours, "window_days": WINDOW_DAYS,
            "punch_left_out": punch_left_out, "punch_alone_left_out": punch_alone_left_out,
            "punch_left_out_ids": sorted(punch_left_out_ids),
            "work_types": [dict(w) for w in pc.WORK_TYPE_LEGEND], "raken": side["raken"],
            "raken_only": side["raken_only"], "projects": projects}


def _foremen_side(jobs: List[Dict[str, Any]], projects: List[Dict[str, Any]],
                  today: _dt.date) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
    """(the Foremen figures' Raken side from the kept reads, the candidates whose budget
    pva_budget.apply sets beside the rows' as `extra`). (None, []) when it cannot be worked out:
    the rows are set as ever."""
    try:
        listed = [p["key"] for p in projects]
        side = raken_actuals.foremen_side(jobs, today, listed)
        return side, pva_foremen.needs_budget(jobs, listed, side)
    except Exception as exc:  # noqa: BLE001 - Plan vs Actual must still show
        log.warning("plan vs actual: Foremen side not set (%s)", type(exc).__name__)
        return None, []


# ─── the summary strip (#788) ─────────────────────────────────────────────────
# The order the strip shows the counts in; each is a status a row can carry.
SUMMARY_COUNTS = (raken_actuals.STATUS_ON_PLAN, raken_actuals.STATUS_BEHIND,
                  raken_actuals.STATUS_OVER_BUDGET, raken_actuals.STATUS_NOT_LINKED)
# Last week's Actual hours (#788): read; Raken not read (no figure); or the kept read stops before
# the end of last week (no figure). js/project-calendar-core.js names the same values (P.LAST_WEEK).
LAST_WEEK_READ = "read"
LAST_WEEK_NOT_READ = "not_read"
LAST_WEEK_NOT_COVERED = "not_covered"
LAST_WEEK_STATES = (LAST_WEEK_READ, LAST_WEEK_NOT_READ, LAST_WEEK_NOT_COVERED)


def summarise(projects: List[Dict[str, Any]], raken_block: Dict[str, Any],
              today: _dt.date) -> Dict[str, Any]:
    """The summary strip, from the rows as the response carries them (their Raken side set).

    COUNTS follow each row's own flags: a row Behind and Over budget counts under both, so the
    counts can add up to more than `jobs`. A row whose Budget pair was not read, or whose budget
    is still being read from Dropbox (#954), carries no flag (it could be Over budget) and so is
    counted under none; `unflagged` says how many rows that
    is, so the strip can say why the counts fall short. With Raken not read (`raken_read` false)
    no row carries a flag, so the counts and `unflagged` are no figure (None), never zeros."""
    read = raken_block.get("state") == raken_actuals.STATE_CONNECTED
    counts: Optional[Dict[str, int]] = None
    unflagged: Optional[int] = None
    if read:
        counts = {s: 0 for s in SUMMARY_COUNTS}
        unflagged = 0
        for p in projects:
            flags = set(p.get("statuses") or []) & set(counts)
            unflagged += not flags
            for s in flags:
                counts[s] += 1
    linked = [p for p in projects
              if (p.get("raken") or {}).get("state") == raken_actuals.STATE_LINKED]
    # Unread, nothing says which rows are linked; a row with no Job number never can be.
    numbered = [p for p in projects if (p.get("job_number") or "").strip()]
    return {"jobs": len(projects), "raken_read": read, "counts": counts, "unflagged": unflagged,
            "last_week": _last_week(linked if read else numbered, read, today),
            "budget": _budget_totals(linked if read else [])}


def _budget_totals(linked: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Total Budgeted hours against total Projected total hours over the linked rows whose Budget
    pair shows Budgeted hours (raken_actuals.BUDGET_SHOWN), and how many rows that is. A row with no
    estimate found, or whose estimates were not read, is left out; with none left, the totals are no
    figure. Projected total hours and Over/under are no figure while any of those rows has no
    projection (#878 gives every linked row one; a row built without the plan side has none)."""
    shown = [p["raken"] for p in linked if p["raken"].get("budget") == raken_actuals.BUDGET_SHOWN]
    out: Dict[str, Any] = {"budgeted_hours": None, "projected_total_hours": None,
                           "over_under": None, "jobs": len(shown), "linked_jobs": len(linked)}
    if shown:
        budgeted = round(sum(r["budgeted_hours"] for r in shown), 2)
        out["budgeted_hours"] = budgeted
        projections = [r.get("projected_total_hours") for r in shown]
        if all(isinstance(n, (int, float)) for n in projections):
            projected = round(sum(projections), 2)
            out.update(projected_total_hours=projected, over_under=round(budgeted - projected, 2))
    return out


def _last_week(rows: List[Dict[str, Any]], read: bool, today: _dt.date) -> Dict[str, Any]:
    """Last week: Budgeted hours for the week against Actual hours (raken_actuals.last_week: the
    previous Monday to Friday). Budgeted hours for the week are the day-by-day's own figure for
    each booked Workday that week (that day's planned crew x the hours a day), added up; Actual
    hours every hour the rows' time cards put on those days. `rows` are the linked rows when Raken was
    read; when it was not, nothing says which rows are linked, so the plan of every row with a Job
    number (summarise() passes those) is shown and Actual hours are no figure
    (LAST_WEEK_NOT_READ), never 0. LAST_WEEK_NOT_COVERED when the kept read stops short of
    the week.

    `crew_size_missing` when any booked Mobilization that week has no Crew size: its days add
    nothing, so Budgeted hours for the week are short. When no day booked that week has a Crew size
    at all, Budgeted hours for the week are no figure (None), never 0."""
    mon, fri = raken_actuals.last_week(today)
    lo, hi = mon.isoformat(), fri.isoformat()
    days = [d for p in rows for d in p.get("day_by_day") or [] if lo <= d["date"] <= hi]
    known = [d["planned_hours"] for d in days if isinstance(d.get("planned_hours"), int)]
    planned: Optional[int] = sum(known) if known or not days else None
    missing = any(d.get("crew_size_missing") or d.get("planned_hours") is None for d in days)
    state, actual = LAST_WEEK_NOT_READ, None
    if read:
        week = [(p.get("raken") or {}).get("last_week_hours") for p in rows]
        if any(h is None for h in week):
            state = LAST_WEEK_NOT_COVERED
        else:
            state, actual = LAST_WEEK_READ, round(sum(week), 2)
    return {"from": lo, "to": hi, "planned_hours": planned, "actual_hours": actual,
            "crew_size_missing": missing, "jobs": len(rows), "raken": state}


# ─── the list as shown: the search box and the pressed count (#785) ───────────
# The page filters the list it has (js/project-calendar-core.js visibleProjects); the Excel download
# filters on the server, by this, the same rule written once more. tests/test_plan_vs_actual_xlsx.py
# runs both on the same inputs and checks they agree, so a change to one side alone fails there.
# The words the page shows for a row with no Work type, so searching "unknown" finds them
# (project-calendar-core.js WORK_TYPE_UNKNOWN_LABEL).
WORK_TYPE_UNKNOWN_LABEL = "Work type unknown"
# The most of the search text that is read, on the page as here (project-calendar-core.js
# SEARCH_MAX; the search box takes no more).
SEARCH_MAX = 200
# What JavaScript's \s matches, so the search splits into the same words on both sides. Written
# as escapes: the characters themselves are invisible in the source.
_JS_SPACE = re.compile("[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+")


def work_type_of(p: Dict[str, Any]) -> str:
    return str(p["work_type"]) if p.get("work_type") else WORK_TYPE_UNKNOWN_LABEL


def counts_known(data: Dict[str, Any]) -> bool:
    """Whether the strip's counts are known (Raken was read). Until then no row carries a status,
    so the page ignores a pressed count rather than empty the list (P.statusFilter)."""
    s = data.get("summary")
    return (isinstance(s, dict) and s.get("raken_read") is not False
            and isinstance(s.get("counts"), dict))


def status_filter(data: Dict[str, Any], status: Any) -> str:
    """The count the list is filtered by: `status` when it is one of the four counts, else none;
    none too while the counts are not known."""
    st = str(status or "")
    return st if counts_known(data) and st in raken_actuals.STATUSES else ""


# The Work type and Foreman filters (#819). The value "No foreman" stands for in the page's select,
# its address and the download's `foreman` (project-calendar-core.js FOREMAN_NONE).
FOREMAN_NONE = "(none)"
NO_FOREMAN_LABEL = "No foreman"
_JS_TRIM = re.compile("^%s|%s$" % (_JS_SPACE.pattern, _JS_SPACE.pattern))


def _key(value: Any) -> str:
    """A Foreman, a Work type or a filter value as compared: trimmed as JavaScript's trim() does,
    case ignored. "" for none (P.filterKey)."""
    return _JS_TRIM.sub("", "" if value is None else str(value)).lower()


def work_type_options(data: Dict[str, Any]) -> List[str]:
    """The page's Work type select (P.workTypeOptions): the colour-to-Work-type list the response
    carries, in its order, then the words for any other colour or none."""
    out: List[str] = []
    seen = set()
    listed = data.get("work_types") if isinstance(data.get("work_types"), list) else []
    for w in list(listed) + [{"name": WORK_TYPE_UNKNOWN_LABEL}]:
        name = _JS_TRIM.sub("", w["name"]) if isinstance(w, dict) and isinstance(
            w.get("name"), str) else ""
        if name and name.lower() not in seen:
            seen.add(name.lower())
            out.append(name)
    return out


def foreman_options(data: Dict[str, Any]) -> List[str]:
    """The page's Foreman select (P.foremanOptions): the distinct Foremen of the listed jobs
    (trimmed, case ignored, the spelling first met kept), sorted without regard to case, then
    FOREMAN_NONE when a job has none."""
    names: Dict[str, str] = {}
    none = False
    for p in data.get("projects") or []:
        if not isinstance(p, dict):
            continue
        name = _JS_TRIM.sub("", "" if p.get("foreman") is None else str(p.get("foreman")))
        if not name:
            none = True
        else:
            names.setdefault(name.lower(), name)
    out = [names[k] for k in sorted(names)]
    return out + [FOREMAN_NONE] if none else out


def _pick(options: List[str], value: Any) -> str:
    """The option `value` stands for, in the option's own spelling, else "" (P.pickOption)."""
    k = _key(str(value or "")[:SEARCH_MAX])
    return next((o for o in options if o.lower() == k), "") if k else ""


def work_type_filter(data: Dict[str, Any], value: Any) -> str:
    """The Work type the list is filtered by: `value` when the page's select offers it, else none."""
    return _pick(work_type_options(data), value)


def foreman_filter(data: Dict[str, Any], value: Any) -> str:
    """The Foreman the list is filtered by: `value` when the page's select offers it, else none."""
    return _pick(foreman_options(data), value)


def visible_projects(data: Dict[str, Any], q: Any, status: Any, work_type: Any = "",
                     foreman: Any = "") -> List[Dict[str, Any]]:
    """The rows the page lists for the search text `q`, the pressed count `status` and the Work
    type and Foreman filters: every word of `q` (case ignored) in the Job number, the name, the
    Foreman or the Work type; while the counts are known, `status` among the row's statuses; and,
    when the page offers them, the row's Work type and Foreman (FOREMAN_NONE: none)."""
    words = [w for w in _JS_SPACE.split(str(q or "")[:SEARCH_MAX].lower()) if w]
    st = status_filter(data, status)
    wt = work_type_filter(data, work_type).lower()
    fm = foreman_filter(data, foreman).lower()
    out = []
    for p in data.get("projects") or []:
        if not isinstance(p, dict):
            continue
        if words:
            hay = " \u0001 ".join("" if v is None else str(v).lower() for v in
                                  (p.get("job_number"), p.get("name"), p.get("foreman"),
                                   work_type_of(p)))
            if not all(w in hay for w in words):
                continue
        if st and st not in (p.get("statuses") or []):
            continue
        if wt and _key(work_type_of(p)) != wt:
            continue
        key = _key(p.get("foreman"))
        if fm == FOREMAN_NONE:
            if key:
                continue
        elif fm and key != fm:
            continue
        out.append(p)
    return out


# ─── reading ──────────────────────────────────────────────────────────────────
def read_window(today: _dt.date) -> Tuple[_dt.date, _dt.date]:
    return today - _dt.timedelta(days=READ_BACK_DAYS), today + _dt.timedelta(days=READ_AHEAD_DAYS)


def pieces(first: _dt.date, last: _dt.date) -> List[Tuple[_dt.date, _dt.date]]:
    """The grid pieces that cover [first, last]: consecutive, inclusive, MAX_SPAN_DAYS each, the
    first starting on the grid line at or before `first`. The same days always give the same
    pieces, whatever day the read starts on."""
    span = pc.MAX_SPAN_DAYS
    cur = GRID_ORIGIN + _dt.timedelta(days=((first - GRID_ORIGIN).days // span) * span)
    out = []
    while cur <= last:
        end = cur + _dt.timedelta(days=span - 1)
        out.append((cur, end))
        cur = end + _DAY
    return out


def _event_key(ev: Dict[str, Any]) -> Tuple[str, ...]:
    return ("id", ev["id"]) if ev.get("id") else ("t", ev["title"], ev["start"], ev["last_day"])


def _read_year(cal: str, source: Any, today: _dt.date) -> Dict[str, Any]:
    """Every piece read; one result as read_range gives it. `events` is None when ANY piece failed
    with nothing saved: a year with a hole in it would under-count every figure."""
    first, last = read_window(today)
    lo, hi = first.isoformat(), last.isoformat()
    seen = set()
    events: List[Dict[str, Any]] = []
    stale = False
    stamps: List[str] = []
    error: Optional[str] = None
    notice: Optional[str] = None
    for a, b in pieces(first, last):
        got = pc.read_range(cal, source, a, b)
        error = error or got["error"]
        notice = notice or got["notice"]
        if got["events"] is None:
            return {"events": None, "stale": False, "fetched_at": None, "error": error,
                    "notice": None}
        stale = stale or got["stale"]
        if got["fetched_at"]:
            stamps.append(got["fetched_at"])
        for ev in got["events"]:
            if ev["last_day"] < lo or ev["start"] > hi:
                continue                 # read with its piece, but outside the year
            if not ev["all_day"]:
                continue                 # a meeting, not a job
            k = _event_key(ev)
            if k not in seen:
                seen.add(k)
                events.append(dict(ev))
    # The oldest piece decides how fresh the whole list is.
    return {"events": events, "stale": stale, "fetched_at": min(stamps) if stamps else None,
            "error": error, "notice": notice}


# ─── grouping ─────────────────────────────────────────────────────────────────
def _fold(text: Any) -> str:
    """A name compared without regard to case or spacing."""
    return re.sub(r"\s+", "", str(text or "")).lower()


def _punch_parent_name(name: str) -> str:
    """The Punch's name with the word "Punch" removed, folded for comparison."""
    return _fold(pc.tidy(_PUNCH_WORD.sub(" ", name or "")))


def _day(value: str) -> _dt.date:
    return _dt.date.fromisoformat(value)


def _group(events: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Projects as {"key", "job_number", "mobs", "punches", "punch_row"}."""
    groups: Dict[str, Dict[str, Any]] = {}
    punches: List[Dict[str, Any]] = []
    for ev in events:
        if ev["is_punch"]:
            punches.append(ev)
            continue
        key = "job:" + ev["job_number"] if ev["job_number"] else "name:" + _fold(ev["name"])
        g = groups.setdefault(key, {"key": key, "job_number": ev["job_number"], "mobs": [],
                                    "punches": [], "punch_row": False})
        g["mobs"].append(ev)

    # A job half relabelled (#792): a name group joins THE Job-number group of the same name. When
    # two Job numbers share the name, it could be either, so it stays its own row.
    by_job_name = _groups_by_name(g for g in groups.values() if g["job_number"])
    for key in [k for k, g in groups.items() if not g["job_number"]]:
        matches = by_job_name.get(_fold(groups[key]["mobs"][0]["name"])) or []
        if len(matches) == 1:
            matches[0]["mobs"].extend(groups.pop(key)["mobs"])

    by_name = _groups_by_name(groups.values())

    for ev in punches:
        parent = None
        if ev["job_number"]:
            parent = groups.get("job:" + ev["job_number"])
        if parent is None:               # no Job number, or one that matches no job (#792)
            parent = _name_parent(by_name.get(_punch_parent_name(ev["name"])) or [], ev)
            if parent is not None and ev["job_number"] and not parent["job_number"]:
                # Only the Punch is relabelled yet: its Job number is the job's, so the row reads
                # under it. The groups dict is done being looked up by key, so renaming is safe.
                parent["job_number"] = ev["job_number"]
                parent["key"] = "job:" + ev["job_number"]
        if parent is None:
            key = ("punch:job:" + ev["job_number"] if ev["job_number"]
                   else "punch:name:" + _fold(ev["name"]))
            parent = groups.setdefault(key, {"key": key, "job_number": ev["job_number"],
                                             "mobs": [], "punches": [], "punch_row": True})
        parent["punches"].append(ev)
    return list(groups.values())


def _groups_by_name(groups: Iterable[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Each folded Mobilization name, with the Projects that have a Mobilization of that name."""
    out: Dict[str, List[Dict[str, Any]]] = {}
    for g in groups:
        for name in {_fold(m["name"]) for m in g["mobs"]}:
            out.setdefault(name, []).append(g)
    return out


def _name_parent(candidates: List[Dict[str, Any]], punch: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Of the Projects sharing the Punch's name, the one whose work ended last before the Punch
    began, else the one that ends last."""
    if not candidates:
        return None
    ends = [(max(m["last_day"] for m in g["mobs"]), g) for g in candidates]
    before = [e for e in ends if e[0] <= punch["start"]]
    return max(before or ends, key=lambda e: (e[0], e[1]["key"]))[1]


# ─── figures ──────────────────────────────────────────────────────────────────
def _workday_dates(first: _dt.date, last: _dt.date) -> List[_dt.date]:
    out = []
    d = first
    while d <= last:
        if d.weekday() < 5:
            out.append(d)
        d += _DAY
    return out


def _so_far(ev: Dict[str, Any], yesterday: _dt.date) -> int:
    start = _day(ev["start"])
    return pc.workdays(start, min(_day(ev["last_day"]), yesterday)) if start <= yesterday else 0


def _plan_mob(mobs: List[Dict[str, Any]], today: _dt.date) -> Optional[Dict[str, Any]]:
    """The Mobilization running today, else the most recent to have started, else the next."""
    iso = today.isoformat()
    running = [m for m in mobs if m["start"] <= iso <= m["last_day"]]
    if running:
        return max(running, key=lambda m: (m["start"], m["last_day"]))
    started = [m for m in mobs if m["start"] < iso]
    if started:
        return max(started, key=lambda m: (m["start"], m["last_day"]))
    return min(mobs, key=lambda m: (m["start"], m["last_day"])) if mobs else None


def _crew(m: Dict[str, Any]) -> Optional[int]:
    """A bar's Crew size when it counts toward Budgeted hours so far: a whole number above zero."""
    crew = m.get("crew_size")
    return crew if isinstance(crew, int) and not isinstance(crew, bool) and crew > 0 else None


def _bar_planned(m: Dict[str, Any], yesterday: _dt.date, hours: int) -> Optional[int]:
    """One bar's Budgeted hours so far: its Workdays up to yesterday x its Crew size x `hours`.
    None with no Crew size (it adds nothing)."""
    crew = _crew(m)
    return None if crew is None else _so_far(m, yesterday) * crew * hours


def _bar_ahead(m: Dict[str, Any], today: _dt.date, hours: int) -> Tuple[int, Optional[int]]:
    """(one bar's Workdays from today up to its own last day, those days x its Crew size x
    `hours`). The hours are None with no Crew size (they add nothing); a bar that has ended has
    no days ahead."""
    days = pc.workdays(max(_day(m["start"]), today), _day(m["last_day"]))
    crew = _crew(m)
    return days, None if crew is None else days * crew * hours


def _mob_out(ev: Dict[str, Any], today: _dt.date, hours: int) -> Dict[str, Any]:
    """One bar as the row carries it, with its own share of the row's figures (the job detail's
    working is built from them): Budgeted hours so far, and the Workdays and hours still ahead."""
    yesterday = today - _DAY
    ahead_days, ahead_hours = _bar_ahead(ev, today, hours)
    return {"id": ev["id"], "title": ev["title"], "name": ev["name"],
            "job_number": ev["job_number"], "start": ev["start"],
            "last_day": ev["last_day"], "workdays": ev["workdays"],
            "workdays_so_far": _so_far(ev, yesterday), "crew_size": ev["crew_size"],
            "planned_hours_so_far": _bar_planned(ev, yesterday, hours),
            "workdays_ahead": ahead_days, "hours_ahead": ahead_hours,
            "mobilization": ev["mobilization"], "foreman": ev["foreman"],
            "work_type": ev["work_type"], "color": ev["color"], "html_link": ev["html_link"]}


def _day_by_day(every: List[Dict[str, Any]], today: _dt.date, hours: int) -> List[Dict[str, Any]]:
    """One entry per Workday of the Project's Mobilizations, Punches included, in date order: the
    plan that day (the Crew sizes booked that day added up, and that times `hours`, the hours a day;
    None when no Mobilization booked that day has a Crew size, with crew_size_missing set when any
    has none) and whether the day is today or later ("future": the plan only). The Raken side of
    each entry (on_site, hours, missed) stays empty here: raken_actuals.apply fills it for a linked
    row, from the kept read, up to yesterday.

    Each Mobilization's days are clamped first, from the read's first day to DAY_BY_DAY_AHEAD_DAYS
    after today: a mistyped end year (2062 for 2026) still overlaps the year read, and unclamped it
    would put decades of columns in every GET (or, ending on date.max, step past it and lose the
    whole list to ERR_BUILD)."""
    first = read_window(today)[0]
    last = today + _dt.timedelta(days=DAY_BY_DAY_AHEAD_DAYS)
    crews: Dict[_dt.date, List[Optional[int]]] = {}
    for m in every:
        crew = m["crew_size"] if isinstance(m["crew_size"], int) else None
        for d in _workday_dates(max(_day(m["start"]), first), min(_day(m["last_day"]), last)):
            crews.setdefault(d, []).append(crew)
    out = []
    for d in sorted(crews):
        known = [c for c in crews[d] if c is not None]
        crew = sum(known) if known else None
        out.append({"date": d.isoformat(), "planned_crew": crew,
                    "planned_hours": None if crew is None else crew * hours,
                    "crew_size_missing": len(known) < len(crews[d]), "future": d >= today,
                    "on_site": None, "hours": None, "missed": False})
    return out


def hours_ahead(bars: Iterable[Dict[str, Any]], today: _dt.date, hours: int) -> int:
    """The labor hours still ahead on a job's calendar bars (#878): for each bar, its Workdays
    FROM TODAY up to its own last day x its Crew size x `hours` (the hours a day), added up.
    Actual hours stop at yesterday (a Raken read never covers today), so today is one of the days
    ahead and counts exactly once. A bar with no Crew size adds nothing (the row says "Crew size
    missing"); a bar that has ended adds nothing, so a job whose bars have all ended is projected
    at its Actual hours. Every bar counts, phases and Punches included: one job. The calendar is
    read READ_AHEAD_DAYS (120) after today, so only a phase starting later than that is left out
    until it comes within reach (a bar that started inside the read counts to its own last day,
    however far ahead). raken_actuals adds the plan of any day between its last read and today (a
    read from an earlier day), so no Workday falls between the two."""
    return sum(_bar_ahead(m, today, hours)[1] or 0 for m in bars)


def _in_window(start: _dt.date, deadline: _dt.date, punches: List[Dict[str, Any]],
               today: _dt.date) -> bool:
    lo, hi = today - _dt.timedelta(days=WINDOW_DAYS), today + _dt.timedelta(days=WINDOW_DAYS)
    if start <= today <= deadline:
        return True
    if lo <= deadline < today or today < start <= hi:
        return True
    for p in punches:
        a, b = max(_day(p["start"]), lo), min(_day(p["last_day"]), hi)
        if a <= b and _workday_dates(a, b):
            return True
    return False


def _project(g: Dict[str, Any], today: _dt.date, hours: int) -> Optional[Dict[str, Any]]:
    """The row for one Project, or None when it is outside the window."""
    yesterday = today - _DAY
    mobs = sorted(g["mobs"], key=lambda m: (m["start"], m["last_day"], m["id"]))
    punches = sorted(g["punches"], key=lambda m: (m["start"], m["last_day"], m["id"]))
    main_work = mobs or punches          # a Punch row's dates are its Punches' own
    start = _day(min(m["start"] for m in main_work))
    deadline = _day(max(m["last_day"] for m in main_work))
    if not _in_window(start, deadline, punches, today):
        return None

    every = mobs + punches
    booked = set()
    for m in every:
        if _day(m["start"]) <= yesterday:
            booked.update(_workday_dates(_day(m["start"]), min(_day(m["last_day"]), yesterday)))
    planned = sum(_bar_planned(m, yesterday, hours) or 0 for m in every)

    plan = _plan_mob(every, today)
    latest = main_work[-1]
    foreman = (plan or {}).get("foreman") or next(
        (m["foreman"] for m in reversed(every) if m["foreman"]), None)
    if today < start:
        timing, left = TIMING_STARTS, None
    elif today > deadline:
        timing, left = TIMING_FINISHED, None
    else:
        timing, left = TIMING_RUNNING, pc.workdays(today, deadline)

    return {
        "key": g["key"],
        "job_number": g["job_number"],
        "name": latest["name"],
        "is_punch": g["punch_row"],
        "label": "Punch" if g["punch_row"] else None,
        "work_type": latest["work_type"],
        "color": latest["color"],
        "foreman": foreman,
        "start": start.isoformat(),
        "deadline": deadline.isoformat(),
        "timing": timing,
        "workdays_left": left,
        "workdays_so_far": len(booked),
        "crew_size": (plan or {}).get("crew_size"),
        "planned_hours": planned,
        "planned_hours_ahead": hours_ahead(every, today, hours),
        "crew_size_missing": any(not isinstance(m["crew_size"], int) for m in every),
        "prevailing_wage": any(m["prevailing_wage"] for m in every),
        "night_work": any(m["night_work"] for m in every),
        "project": None,
        "mobilizations": [_mob_out(m, today, hours) for m in mobs],
        "punches": [_mob_out(m, today, hours) for m in punches],
        "day_by_day": _day_by_day(every, today, hours),
        "raken": _raken(),
        "statuses": [],
    }


def build(events: Iterable[Dict[str, Any]], today: _dt.date, hours: int) -> List[Dict[str, Any]]:
    """The listed Projects, Deadline first, then name. `hours` is the hours a day (pva_settings).
    A job with a Punch is never listed (_build)."""
    return _build(events, today, hours)[0]


def _build(events: Iterable[Dict[str, Any]], today: _dt.date,
           hours: int) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """(the listed Projects, the jobs with a Punch the window would have listed). A Project with a
    Punch in the read (its own Punch row included) is left out of the list, wherever its Punch
    falls: Hanz, 2026-12-04."""
    out: List[Dict[str, Any]] = []
    left_out: List[Dict[str, Any]] = []
    for g in _group(events):
        p = _project(g, today, hours)
        if p is None:
            continue
        (left_out if g["punches"] else out).append(p)
    out.sort(key=lambda p: (p["deadline"], p["name"].lower(), p["key"]))
    return out, left_out


def _bar_ids(rows: Iterable[Dict[str, Any]]) -> List[str]:
    """The event ids of every bar of `rows`."""
    return sorted({str(m["id"]) for p in rows
                   for m in list(p["mobilizations"]) + list(p["punches"]) if m.get("id")})


# ─── the one function the route calls ─────────────────────────────────────────
def _calendar_side(today: _dt.date,
                   hours: int) -> Tuple[bool, List[Dict[str, Any]], Dict[str, Any]]:
    """(connected, the listed rows, the read's stale/fetched_at/error/notice). `hours` is the hours
    a day the rows are built with. Never raises."""
    cal, source = pc.connection()
    if source is None:
        return False, [], {}
    got = _read_year(cal, source, today)
    if got["events"] is None:
        return True, [], {"error": got["error"]}
    # Every Job number on the calendar read, listed or not: none of them is Raken-only.
    numbers = sorted({ev["job_number"] for ev in got["events"] if ev.get("job_number")})
    try:
        projects, punch_jobs = _build(got["events"], today, hours)
    except Exception as exc:  # noqa: BLE001 — a fault here must never 500 the page
        log.warning("plan vs actual: list not built (%s)", type(exc).__name__)
        return True, [], {"error": ERR_BUILD, "numbers": numbers}
    # One query for the tool Projects the listed Job numbers belong to, as on the Schedule.
    projects = pc.link_projects(projects)
    # The Foremen figures (#951): this year's finished jobs, from the same read, grouped the same.
    try:
        foremen_jobs = pva_foremen.candidates(_group(got["events"]), today, read_window(today)[0])
    except Exception as exc:  # noqa: BLE001 - Plan vs Actual must still show
        log.warning("plan vs actual: Foremen jobs not found (%s)", type(exc).__name__)
        foremen_jobs = []
    return True, projects, {"stale": got["stale"], "fetched_at": got["fetched_at"],
                            "error": got["error"], "notice": got["notice"], "numbers": numbers,
                            "punch_left_out": sum(1 for p in punch_jobs if not p["is_punch"]),
                            "punch_alone_left_out": sum(1 for p in punch_jobs if p["is_punch"]),
                            "punch_left_out_ids": _bar_ids(punch_jobs),
                            "foremen_jobs": foremen_jobs}


def fetch() -> Dict[str, Any]:
    """The Plan vs Actual list, with the last Raken read beside it. Never raises, never calls
    Raken."""
    today = pc.today_central()
    # The hours a day, read once, so every figure in the response and the number it states agree.
    hours = pva_settings.hours_per_workday()
    connected, projects, meta = _calendar_side(today, hours)
    return _response(connected, today, projects, hours=hours, **meta)


# ─── "Refresh now" ────────────────────────────────────────────────────────────
# One refresh at a time, and no press ever waits for another: a Raken read can take minutes, and a
# request thread blocked on it is one the whole app's sync routes share. A press while a refresh
# runs answers at once as fetch() does, its Raken block saying refreshing: true, and the page polls
# the GET until it is done. A press within raken_actuals.REFRESH_COOLDOWN_S of a good read, or of a
# failed one (#928), answers from what is kept: Raken's daily allowance is shared by the whole
# company. The daily run is held by a good read only. Only the daily run
# (refresh_for_daily_run()) waits, on its own thread, for a refresh already going, and then answers
# that refresh's outcome without reading Raken again; it gives up waiting after REFRESH_WAIT_S.
_REFRESH_LOCK = threading.Lock()
REFRESH_WAIT_S = 30 * 60
# The daily run waits at most this long for the Dropbox reads the budgets ask for (#903), so the
# day's snapshot holds what Dropbox gives; a page never waits for Dropbox. A full read after a
# restart took about 160 seconds on prod (41 listings, 28 workbooks), so there is room for it.
DROPBOX_WAIT_S = 300.0


def refresh() -> Dict[str, Any]:
    """The "Refresh now" step: read Raken over the span the listed Projects need, keep the result,
    and answer as fetch() does. A refresh already going is answered at once (refreshing: true), never
    waited for. Never raises: a fault on the Raken side is logged, and the answer shows the kept
    read."""
    if not _REFRESH_LOCK.acquire(blocking=False):
        return fetch()
    return _refresh_locked()


def refresh_for_daily_run(full_read: bool = False) -> Dict[str, Any]:
    """The daily run's refresh (backend/pva_refresh_worker.py): the same step, but a refresh
    already going is waited for (up to REFRESH_WAIT_S) and its outcome answered, rather than
    answered at once or Raken read a second time. `full_read` (the Sunday run, #929) reads every
    date of the span instead of only the time cards changed since the last read. Never raises."""
    if not _REFRESH_LOCK.acquire(blocking=False):
        if _REFRESH_LOCK.acquire(timeout=REFRESH_WAIT_S):
            _REFRESH_LOCK.release()
        return fetch()
    return _refresh_locked(wait_for_dropbox=True, full_read=full_read)


def _calendar_good(connected: bool, meta: Dict[str, Any]) -> bool:
    """The calendar was read just now: connected, without an error, and not a stale copy."""
    return bool(connected and not meta.get("error") and not meta.get("stale"))


def _refresh_locked(wait_for_dropbox: bool = False, full_read: bool = False) -> Dict[str, Any]:
    """The refresh itself, entered holding _REFRESH_LOCK, which it releases. The daily run
    (`wait_for_dropbox`) first waits, at most DROPBOX_WAIT_S, for the budgets' Dropbox reads.
    `full_read`: raken_actuals.read_and_keep's."""
    read = False
    try:
        today = pc.today_central()
        hours = pva_settings.hours_per_workday()
        connected, projects, meta = _calendar_side(today, hours)
        try:
            # The daily run (`wait_for_dropbox`) is held by a good read only, never by a press
            # that failed just before it (#928); a press is held after either. Sunday's full read
            # is held by neither (#929): a changed read minutes before it is no stand-in for it.
            if raken_actuals.can_refresh() and (full_read or not raken_actuals.fresh(
                    after_failure=not wait_for_dropbox)):
                # No rows because the calendar could not be read: read at least as far back as
                # last time, so the numbers on screen never shrink during an outage.
                calendar_failed = not connected or (not projects and bool(meta.get("error")))
                first, last = raken_actuals.span(projects, today, keep_last=calendar_failed)
                # The Foremen figures' longer read (#951) is read apart, after Plan vs Actual's
                # own span: its failure never fails this refresh.
                foremen_from = pva_foremen.read_from(meta.get("foremen_jobs") or [],
                                                     read_window(today)[0])
                read = raken_actuals.read_and_keep(first, last, full_read=full_read,
                                                   foremen_from=foremen_from)
        except Exception as exc:  # noqa: BLE001 - "Refresh now" must never 500 the page
            log.warning("plan vs actual: Raken not refreshed (%s)", type(exc).__name__)
    finally:
        _REFRESH_LOCK.release()
    if wait_for_dropbox:
        # settle() runs the budgets once to ask Dropbox for what they need, then waits; _response
        # runs them again on what was read. Once a day, against Dropbox's minutes of reading. The
        # rows' reads only: the Foremen jobs' (#951) are asked for by _response, after the wait.
        try:
            pva_budget.settle(projects, meta.get("numbers") or (), DROPBOX_WAIT_S)
        except Exception as exc:  # noqa: BLE001 - the run goes on with what is known
            log.warning("plan vs actual: Dropbox not waited for (%s)", type(exc).__name__)
    body = _response(connected, today, projects, hours=hours, **meta)
    calendar_good = _calendar_good(connected, meta)
    _snapshot(body, today, read, calendar_good)
    # Ties among close estimates (#880) are asked about after a refresh, in the background, never
    # because someone opened the page.
    pva_claude.ask_waiting_ties()
    return body


def _snapshot(body: Dict[str, Any], today: _dt.date, read: bool, calendar_good: bool) -> None:
    """After a GOOD run, keep today's snapshot of every listed Project (backend/pva_snapshots.py):
    Raken read and kept just now, and the calendar read without an error or a stale copy. A run
    that only answered from the kept read (the cooldown, or one waited for) keeps none: the run
    that read did. Never raises."""
    if not (read and calendar_good) or body["raken"].get("state") != raken_actuals.STATE_CONNECTED:
        return
    as_of, hours = body["raken"].get("as_of"), body["hours_per_workday"]

    def write(rows: List[Dict[str, Any]]) -> None:
        try:
            pva_snapshots.write(rows, today, as_of, hours)
        except Exception as exc:  # noqa: BLE001 - a snapshot never fails the refresh
            log.warning("plan vs actual: snapshot not kept (%s)", type(exc).__name__)

    keep_with_notes = _SNAPSHOTS.keep_newest(write, body["projects"])
    # The new numbers' notes (#880): written in the background, and the day's snapshot kept again
    # with them, through keep_with_notes, while this run is still the newest. The refresh never
    # waits for it.
    pva_claude.schedule_notes(body["projects"], keep_with_notes)


class _SnapshotRuns:
    """The day's snapshot has two writers: a good run as it ends, and a little later its notes
    (#880), from the background. One write at a time, and the newest run's rows always win: a
    run's notes are kept only while no newer run has kept its own snapshot since, so an older
    run's notes can never be written over a newer run's figures."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._newest = 0

    def keep_newest(self, write: Callable[[List[Dict[str, Any]]], None],
                    rows: List[Dict[str, Any]]) -> Callable[[List[Dict[str, Any]]], None]:
        """Keep a new run's rows now, as the newest run's; answer how to keep its rows again
        (with their notes), which does nothing once a newer run has kept its own."""
        with self._lock:
            self._newest += 1
            run = self._newest
            write(rows)

        def again(noted: List[Dict[str, Any]]) -> None:
            with self._lock:
                if run == self._newest:
                    write(noted)

        return again


_SNAPSHOTS = _SnapshotRuns()
