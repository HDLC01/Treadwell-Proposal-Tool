"""Project Analytics: what a job's Budgeted hours are (#1163, #1165, spec #1162). THE ONE PLACE
that answers it.

The rows, the job detail, the strip totals, the Foremen figures, the Download, the snapshots and
the Over budget alerts all take a job's allowance from here: of(row) gives its state, its hours and
its source. The only source is Raken's budget (every cost code added up), from the read the last
refresh kept (backend/raken_actuals.py): never a call to Raken here, and never our estimates.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, NamedTuple, Optional

log = logging.getLogger("treadwell.pva_allowance")

# The allowance's state, as the page reads it (raken_actuals' BUDGET_* are these).
SHOWN = "shown"
NONE = "none"           # Raken was asked and has no budget (or cost codes adding up to 0)
NOT_READ = "not_read"   # not known

SOURCE_RAKEN = "raken"


class Allowance(NamedTuple):
    state: str
    hours: Optional[float]    # only when shown
    source: Optional[str]     # where the hours came from; only when shown


def of(row: Any) -> Allowance:
    """The allowance of a row (or a Foremen candidate) whose budget has been set."""
    b = row.get("budget") if isinstance(row, dict) else None
    b = b if isinstance(b, dict) else {}
    hours = b.get("budgeted_hours")
    if (b.get("state") == SHOWN and isinstance(hours, (int, float))
            and not isinstance(hours, bool)):
        return Allowance(SHOWN, hours, b.get("source"))
    if b.get("state") == NONE:
        return Allowance(NONE, None, None)
    return Allowance(NOT_READ, None, None)


def apply(rows: Iterable[Dict[str, Any]], extra: Iterable[Dict[str, Any]] = ()) -> None:
    """Set the allowance on every row, then on the Foremen candidates Plan vs Actual does not list
    (`extra`): row["budget"] ({"state", "budgeted_hours", "source"}, or None for a job Not linked
    to Raken, which has no budget) and row["budget_source"]."""
    import raken_actuals        # here: raken_actuals names this module's states as it loads
    rows, extra = list(rows), list(extra)
    try:
        look = raken_actuals.budget_lookup()
    except Exception as exc:  # noqa: BLE001 - the calendar side must still show
        log.warning("pva allowance: the budgets could not be looked up (%s)", type(exc).__name__)
        look = None
    for r in rows + extra:
        r["budget"] = look(r) if look else None
        r["budget_source"] = of(r).source
