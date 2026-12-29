"""Project Analytics: what a job's allowance is (#1163, spec #1162). THE ONE PLACE that answers it.

The rows, the job detail, the strip totals, the Foremen figures, the Download, the snapshots and
the Over budget alerts all take a job's allowance from here: of(row) gives its state, its hours and
its source. The only source for now is the estimate matching (backend/pva_budget.py), which sets
row["budget"]; how an estimate was matched (the suggestion, the reason) is still read from there.
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, NamedTuple, Optional

import pva_budget

# The allowance's state, as the page reads it (raken_actuals' BUDGET_* are these).
SHOWN = "shown"
NONE = "none"           # read, and the job has none (an unsure match is none until confirmed)
NOT_READ = "not_read"   # not known

SOURCE_ESTIMATE = "estimate"


class Allowance(NamedTuple):
    state: str
    hours: Optional[float]    # only when shown
    source: Optional[str]     # where the hours came from; only when shown
    looking: bool             # still being read from Dropbox, so `state` may yet change


def of(row: Any) -> Allowance:
    """The allowance of a row (or a Foremen candidate) whose budget has been set."""
    b = row.get("budget") if isinstance(row, dict) else None
    b = b if isinstance(b, dict) else {}
    looking = bool(b.get("looking"))
    hours = b.get("budgeted_hours")
    if (b.get("state") == pva_budget.STATE_FOUND and isinstance(hours, (int, float))
            and not isinstance(hours, bool)):
        return Allowance(SHOWN, hours, SOURCE_ESTIMATE, looking)
    if b.get("state") in (pva_budget.STATE_NONE, pva_budget.STATE_SUGGESTED):
        return Allowance(NONE, None, None, looking)
    return Allowance(NOT_READ, None, None, looking)


def apply(rows: Iterable[Dict[str, Any]], numbers: Iterable[Any] = (),
          extra: Iterable[Dict[str, Any]] = ()) -> None:
    """Set the allowance on every row, then on the Foremen candidates Plan vs Actual does not list
    (`extra`): row["budget"] (pva_budget.apply, whose arguments these are) and
    row["budget_source"]."""
    rows, extra = list(rows), list(extra)
    pva_budget.apply(rows, numbers, extra)
    for r in rows + extra:
        r["budget_source"] = of(r).source


def settle(rows: List[Dict[str, Any]], numbers: Iterable[Any], wait_s: float) -> bool:
    """For the daily run: wait, at most `wait_s`, for what the rows' allowances still need read
    (pva_budget.settle, whose answer this returns)."""
    return pva_budget.settle(rows, numbers, wait_s)
