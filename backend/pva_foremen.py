"""Project Analytics, the Foremen figures (#951, spec #946): who brought finished jobs in under budget.

Plan vs Actual drops a job 14 days after its Deadline. The Foremen tab looks at the whole Central
year: every finished job whose Actual hours came in below its Budget, credited to one Foreman, and
every job left out, with its Deadline and why. The page (ticket 2) filters them by period, adds
them up and sorts; the rules live here, worked out on every GET from the calendar read Plan vs
Actual already made and the kept Raken reads, with no Raken call. The words are GLOSSARY.md's:
Foreman, Deadline, Budget, Actual hours, Budgeted workdays, Punch, Not linked, Hours under, % under.

WHICH JOBS. The calendar's bars are grouped into jobs exactly as Plan vs Actual groups them
(plan_vs_actual._group, handed in); a Punch that matches no job is no job and is not counted
(decision 8 on #946). A job's Start is its first bar's first day and its Deadline its last
non-Punch bar's last day. A job is a candidate when its Deadline is in today's Central year and
today is after it. In order, a candidate is:
  * left out, REASON_PUNCH, when it has a Punch anywhere on the calendar read;
  * left out, REASON_NOT_LINKED, when it is not linked to Raken (raken_actuals' one link rule);
  * left out, REASON_NO_BUDGET, with no found or confirmed Budget: a suggestion, no estimate, or
    an estimate with no man-hours; REASON_BUDGET_BEING_READ when the estimates could not be read
    or Dropbox is still being looked in (decision 7: its own line, never "no Budget");
  * left out, REASON_HOURS_NOT_READ, when the Raken reads kept do not cover it from its Start
    through its Deadline, so it is never shown on part of its hours. A sixth reason beside the
    five the ticket names (the GLOSSARY's Foremen entry lists it): the longer Raken read has not
    reached the job yet, or has been failing for longer than Plan vs Actual keeps a job;
  * neither shown nor counted when its Actual hours are equal to or above its Budget;
  * left out, REASON_NO_FOREMAN, when none of its bars names a Foreman (decision 2);
  * otherwise shown, with its Budget, Actual hours, Hours under (Budget - Actual hours) and % under
    (Hours under / Budget x 100). Unrounded to the hundredth: the page rounds (decision 10).

WHOSE JOB. Each Foreman named on the job's bars has the distinct Workdays of their own bars (a day
on two of their bars counted once). The most wins the whole job. A tie goes to the Foreman of the
latest bar naming one of the tied Foremen (latest last day, then latest start; decision 3). Names
are matched ignoring capitals and extra spaces; the row shows the spelling used most on the
calendar read (decision 4), of equal counts the first in sort order.

THE BUDGET. The job's Budget is its allowance (pva_allowance), by the same rules as Plan vs
Actual's. A job Plan vs Actual lists takes its row's budget; the others are set by
pva_allowance.apply's `extra` (needs_budget says which), after Plan vs Actual's rows, and are never
handed to pva_claude: the Foremen jobs' budget lookup asks Claude nothing (decision 17). An admin's
confirmed link counts on the next GET. A job left out for no Budget carries its budget and Work
type, so an admin confirms or picks its estimate from the Foremen tab with Plan vs Actual's own
confirm (#953, decision 6): the budget-link route, admin-only, which answers with these figures
worked out again.
"""
from __future__ import annotations

import collections
import datetime as _dt
import logging
from typing import Any, Dict, Iterable, List, Optional, Set

import pva_allowance
import raken_actuals

log = logging.getLogger("treadwell.pva_foremen")

ERR_BUILD = "The Foremen figures could not be worked out just now."

# Why a job is left out. The page names the same values (ticket 2).
REASON_PUNCH = "punch"
REASON_NOT_LINKED = "not_linked"
REASON_NO_BUDGET = "no_budget"
REASON_BUDGET_BEING_READ = "budget_being_read"
REASON_HOURS_NOT_READ = raken_actuals.FOREMEN_HOURS_NOT_READ
REASON_NO_FOREMAN = "no_foreman"
REASONS = (REASON_PUNCH, REASON_NOT_LINKED, REASON_NO_BUDGET, REASON_BUDGET_BEING_READ,
           REASON_HOURS_NOT_READ, REASON_NO_FOREMAN)

_DAY = _dt.timedelta(days=1)


def name_key(name: Any) -> str:
    """A Foreman's name as compared: capitals and extra spaces ignored. "" for none."""
    return " ".join(str(name or "").split()).lower()


def _day(value: str) -> _dt.date:
    return _dt.date.fromisoformat(value)


def _workdays(first: _dt.date, last: _dt.date) -> Set[_dt.date]:
    out, d = set(), first
    while d <= last:
        if d.weekday() < 5:
            out.add(d)
        d += _DAY
    return out


def _spellings(groups: List[Dict[str, Any]]) -> Dict[str, str]:
    """Each Foreman's spelling used most on the calendar read's bars (Punches aside), of equal
    counts the first in sort order."""
    counts: Dict[str, collections.Counter] = {}
    for g in groups:
        for m in g["mobs"]:
            k = name_key(m.get("foreman"))
            if k:
                counts.setdefault(k, collections.Counter())[" ".join(str(m["foreman"]).split())] += 1
    return {k: min(c, key=lambda s: (-c[s], s)) for k, c in counts.items()}


def _credit(mobs: List[Dict[str, Any]], floor: _dt.date) -> Optional[str]:
    """The name key of the Foreman with the most Budgeted workdays on the job's bars, a tie going
    to the latest bar naming one of the tied; None when no bar names one."""
    days: Dict[str, Set[_dt.date]] = {}
    for m in mobs:
        k = name_key(m.get("foreman"))
        if k:
            days.setdefault(k, set()).update(
                _workdays(max(_day(m["start"]), floor), _day(m["last_day"])))
    if not days:
        return None
    most = max(len(v) for v in days.values())
    tied = {k for k, v in days.items() if len(v) == most}
    if len(tied) == 1:
        return tied.pop()
    last = max((m for m in mobs if name_key(m.get("foreman")) in tied),
               key=lambda m: (m["last_day"], m["start"], str(m.get("id") or "")))
    return name_key(last["foreman"])


def candidates(groups: Iterable[Dict[str, Any]], today: _dt.date,
               floor: _dt.date) -> List[Dict[str, Any]]:
    """Every job (plan_vs_actual._group's groups) whose Deadline is in today's Central year and
    before today, Deadline first, then name: {"key", "job_number", "name", "work_type", "start",
    "deadline", "punch", "foreman"}. `floor` is the calendar read's first day: no Workday before
    it is counted."""
    groups = [g for g in groups if g["mobs"] and not g["punch_row"]]
    spelling = _spellings(groups)
    out = []
    for g in groups:
        mobs = sorted(g["mobs"], key=lambda m: (m["start"], m["last_day"], str(m.get("id") or "")))
        deadline = max(_day(m["last_day"]) for m in mobs)
        if deadline.year != today.year or deadline >= today:
            continue
        credited = _credit(mobs, floor)
        out.append({"key": g["key"], "job_number": g["job_number"], "name": mobs[-1]["name"],
                    "work_type": mobs[-1]["work_type"], "start": mobs[0]["start"],
                    "deadline": deadline.isoformat(), "punch": bool(g["punches"]),
                    "foreman": spelling.get(credited) if credited else None})
    out.sort(key=lambda j: (j["deadline"], str(j["name"]).lower(), j["key"]))
    return out


def read_from(jobs: Iterable[Dict[str, Any]], floor: _dt.date) -> Optional[_dt.date]:
    """How far back the Raken read must reach for the Foremen figures: the earliest Start of the
    candidates that can be counted (a Job number, no Punch), no earlier than `floor` (365 days
    back). None when there are none."""
    starts = [_day(j["start"]) for j in jobs if j.get("job_number") and not j.get("punch")]
    return max(min(starts), floor) if starts else None


def needs_budget(jobs: Iterable[Dict[str, Any]], listed: Iterable[str],
                 side: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The candidates whose Budget must be looked up for the Foremen figures (pva_allowance.apply's
    `extra`): no Punch, linked to Raken (its hours read or not), and not listed on Plan vs Actual (a listed job takes its
    row's budget). A job left out before its Budget counts needs no lookup."""
    listed = set(listed)
    sides = side.get("jobs") or {}
    return [j for j in jobs if not j["punch"] and j["key"] not in listed
            and (sides.get(j["key"]) or {}).get("state") in (raken_actuals.STATE_LINKED,
                                                             REASON_HOURS_NOT_READ)]


def _budget_reason(allowance: pva_allowance.Allowance) -> Optional[str]:
    """None when the allowance counts (shown, with hours), else why it does not."""
    if allowance.state == pva_allowance.SHOWN and allowance.hours > 0:
        return None
    if allowance.state == pva_allowance.NOT_READ or allowance.looking:
        return REASON_BUDGET_BEING_READ
    return REASON_NO_BUDGET


def figures(jobs: Iterable[Dict[str, Any]], listed_rows: Iterable[Dict[str, Any]],
            side: Dict[str, Any]) -> Dict[str, Any]:
    """The response's "foremen": {"raken": the Raken block (raken_actuals.foremen_side), "jobs":
    the jobs shown, "left_out": the jobs left out, each with its Deadline and reason, and one left
    out for no Budget with its "budget" and "work_type" (#953)}. `jobs` are
    the candidates, the extra ones with their budget set; `listed_rows` Plan vs Actual's rows,
    whose budget a listed job takes. Nothing is shown until Raken has been read. "budget_sources"
    gives each shown job's allowance source by its key (#1163)."""
    out: Dict[str, Any] = {"raken": side["raken"], "jobs": [], "left_out": [],
                           "budget_sources": {}}
    if not side.get("read"):
        return out
    listed = {r["key"]: r for r in listed_rows}
    sides = side.get("jobs") or {}

    def leave(j: Dict[str, Any], reason: str, budget: Any = None) -> None:
        row = {"key": j["key"], "job_number": j["job_number"], "name": j["name"],
               "deadline": j["deadline"], "reason": reason}
        if reason == REASON_NO_BUDGET:
            # What an admin needs to confirm or pick its estimate from the Foremen tab (#953):
            # the budget as Plan vs Actual's row carries it (its link key, the suggestion, why
            # none) and the Work type the picker reads a Dropbox workbook on.
            row.update(budget=budget, work_type=j.get("work_type"))
        out["left_out"].append(row)

    for j in jobs:
        if j["punch"]:
            leave(j, REASON_PUNCH)
            continue
        r = sides.get(j["key"]) or {}
        if r.get("state") not in (raken_actuals.STATE_LINKED, REASON_HOURS_NOT_READ):
            leave(j, REASON_NOT_LINKED)
            continue
        of_row = listed.get(j["key"], j)
        allowance = pva_allowance.of(of_row)
        why = _budget_reason(allowance)
        if why:
            leave(j, why, of_row.get("budget"))
            continue
        if r["state"] == REASON_HOURS_NOT_READ:
            leave(j, REASON_HOURS_NOT_READ)
            continue
        allowed, actual = float(allowance.hours), float(r["actual_hours"])
        if actual >= allowed:
            continue                                   # on or over budget: neither shown nor counted
        if not j["foreman"]:
            leave(j, REASON_NO_FOREMAN)
            continue
        under = round(allowed - actual, 2)
        out["budget_sources"][j["key"]] = allowance.source
        out["jobs"].append({"key": j["key"], "job_number": j["job_number"], "name": j["name"],
                            "deadline": j["deadline"], "foreman": j["foreman"],
                            "budget_hours": round(allowed, 2), "actual_hours": round(actual, 2),
                            "hours_under": under, "percent_under": round(under / allowed * 100, 2)})
    return out


def unavailable(side: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """What the response carries when the figures could not be worked out: no job, and the
    reason in the block's message."""
    block = dict((side or {}).get("raken") or {"state": raken_actuals.STATE_UNREACHABLE,
                                                 "as_of": None, "read_from": None,
                                                 "through": None, "stale": False})
    block["message"] = ERR_BUILD
    return {"raken": block, "jobs": [], "left_out": [], "budget_sources": {}}
