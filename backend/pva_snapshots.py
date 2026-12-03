"""Plan vs Actual snapshots (#784): one row per listed row (a Project, or its Punch) per Central
day, after a good run.

After every GOOD refresh (the 8:00 AM daily run or "Refresh now": the calendar read without an
error or a stale copy, and Raken read and kept), plan_vs_actual hands its listed rows to write(),
which keeps each row's figures in the `pva_snapshots` table of the data store, so
trends can be shown later (showing them is not part of #784). The words are GLOSSARY.md's.

  pva_snapshots (project_key text, snap_date date, figures jsonb, ran_at timestamptz,
                 primary key (project_key, snap_date))

  * project_key is the row's own key ("job:<Job number>", "name:<name>", "punch:..."), the one the
    page and the list already use.
  * snap_date is the day in Central the run belongs to; a second good run that day REPLACES the row
    (an upsert on the primary key), so a day keeps its last good figures.
  * ran_at is when Raken was read (raken_actuals' "as of", Central with its offset).
  * figures are the row's computed figures, the plan and the Raken side with its statuses: never the
    day-by-day, the Mobilizations, or the Raken projects' names. Planned hours, Planned hours
    ahead, Projected total hours and Over/under are kept at both ends of the Hours a day (#896: the
    plain key the low end, "_high" the high end), with the range they were built with
    ("hours_a_day": {"low", "high"}), since an admin can change it. A snapshot kept before #896
    has one number, "hours_per_workday", and no "_high" figures. They also keep Claude's note on a
    Behind or Over budget job (#880, "note"), which comes a little after the run: the day's rows
    are written again with it.

The DDL is backend/ops/pva_snapshots.sql (also in supabase_schema.sql and staging/schema_pg.sql),
applied by hand on each database. Until it is, write() logs one fixed line, once, and the page
carries on as before: a snapshot is never worth a failed refresh or a 500. Never raises.

Logs carry literal text and counts only, never anything read from Raken, Google or the store
(CodeQL py/clear-text-logging-sensitive-data).
"""
from __future__ import annotations

import datetime as _dt
import logging
import threading
from typing import Any, Dict, Iterable, List, Optional

from supabase_client import get_client, table_missing

log = logging.getLogger("treadwell.pva_snapshots")

TABLE = "pva_snapshots"
ON_CONFLICT = "project_key,snap_date"

# A row's figures that a snapshot keeps, and of its Raken side the same.
ROW_FIGURES = ("job_number", "name", "is_punch", "work_type", "foreman", "start", "deadline",
               "timing", "workdays_left", "workdays_so_far", "crew_size", "planned_hours",
               "planned_hours_high", "planned_hours_ahead", "planned_hours_ahead_high",
               "crew_size_missing", "statuses")
RAKEN_FIGURES = ("state", "reason", "days_booked", "days_clocked", "avg_on_site", "actual_hours",
                 "last_week_hours", "budget", "budgeted_hours", "projected_total_hours",
                 "projected_total_hours_high", "over_under", "over_under_high", "through")
# Of the row's own budget (#877, backend/pva_budget.py), linked to Raken or not: how its estimate
# was found and its Budgeted hours. Never the estimates' names or the suggestion.
BUDGET_FIGURES = ("state", "how", "budgeted_hours", "reason")

_LOCK = threading.Lock()
_MISSING_LOGGED = {"done": False}


def figures(row: Dict[str, Any],
            hours_a_day: Optional[Dict[str, int]] = None) -> Dict[str, Any]:
    """The figures one snapshot keeps for one listed row, with the Hours a day they were built
    with ({"low", "high"})."""
    out = {k: row.get(k) for k in ROW_FIGURES}
    out["hours_a_day"] = dict(hours_a_day) if isinstance(hours_a_day, dict) else None
    side = row.get("raken") if isinstance(row.get("raken"), dict) else {}
    out["raken"] = {k: side[k] for k in RAKEN_FIGURES if k in side}
    budget = row.get("budget") if isinstance(row.get("budget"), dict) else {}
    out["budget"] = {k: budget.get(k) for k in BUDGET_FIGURES} if budget else None
    if budget.get("looking"):
        # Dropbox was still being read when the daily run stopped waiting (#903): kept as such,
        # never as a job with no estimate.
        out["budget"]["looking"] = True
    # Claude's one line on a Behind or Over budget job (#880, backend/pva_claude.py), when it has
    # written one: the run keeps the day's snapshot again once it comes.
    note = row.get("note")
    out["note"] = note if isinstance(note, str) and note else None
    return out


def rows_for(projects: Iterable[Dict[str, Any]], snap_date: _dt.date,
             ran_at: Optional[str],
             hours_a_day: Optional[Dict[str, int]] = None) -> List[Dict[str, Any]]:
    """One snapshot row per listed Project with a key (the last one wins should two share it)."""
    by_key: Dict[str, Dict[str, Any]] = {}
    for p in projects:
        key = p.get("key") if isinstance(p, dict) else None
        if isinstance(key, str) and key:
            by_key[key] = {"project_key": key, "snap_date": snap_date.isoformat(),
                           "figures": figures(p, hours_a_day), "ran_at": ran_at}
    return list(by_key.values())


def write(projects: Iterable[Dict[str, Any]], snap_date: _dt.date, ran_at: Optional[str],
          hours_a_day: Optional[Dict[str, int]] = None) -> int:
    """Keep today's snapshot of every listed Project, replacing any kept earlier the same day.
    `hours_a_day` is the Hours a day the figures were built with. Answers how many rows were
    written (0 when none could be). Never raises."""
    batch = rows_for(projects, snap_date, ran_at, hours_a_day)
    if not batch:
        return 0
    try:
        get_client().table(TABLE).upsert(batch, on_conflict=ON_CONFLICT).execute()
    except Exception as exc:  # noqa: BLE001 - a snapshot never fails the refresh
        if table_missing(exc):
            with _LOCK:
                first = not _MISSING_LOGGED["done"]
                _MISSING_LOGGED["done"] = True
            if first:
                log.warning("pva snapshots: the pva_snapshots table is not on this database yet "
                            "(backend/ops/pva_snapshots.sql); no snapshots are kept until it is")
            return 0
        log.warning("pva snapshots: %d row(s) not kept (%s)", len(batch), type(exc).__name__)
        return 0
    log.info("pva snapshots: kept %d row(s)", len(batch))
    return len(batch)


def reset_for_tests() -> None:
    with _LOCK:
        _MISSING_LOGGED["done"] = False
