"""Project Analytics' own settings (#878): the Hours a day, one number.

GLOSSARY.md, Hours a day: a crew member's Workday is counted as the Hours a day, 8 until an admin
changes it (Hanz, 2026-12-04: Treadwell's rule is that over 8 hours a day, or 40 a week, is
overtime). The one number drives Budgeted hours so far, each day's plan in the job detail, Last
week's Budgeted hours for the week and Projected total hours, so the page never says x 8 in one
place and x 10 in another. The 8-to-10 range of #896 is gone: every figure is single again.

KEPT on the data volume (SETTINGS_FILE, through atomic_json.write_json, as pva_budget keeps its
confirmed links): {"version": 1, "hours_per_workday": n, "by": the admin's email, "at": when, in
Central}. A file kept while the range was live ({"version": 2, "hours_a_day_low": n,
"hours_a_day_high": m}) reads as its LOW end, n: what Treadwell aims for. A file that is missing or
unreadable, or a value that is not a whole number from MIN_HOURS to MAX_HOURS, reads as
DEFAULT_HOURS. A whole number keeps every planned figure a whole number of hours, as it always was.

Only an admin changes it (PUT /api/project-analytics/settings); everyone reads it in the Plan vs
Actual response ("hours_per_workday"). Logs carry exception class names only.
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, Optional

import project_calendar as pc
from atomic_json import write_json

log = logging.getLogger("treadwell.pva_settings")

_DATA_DIR = Path(os.environ.get("DRAFTS_DB_PATH", "/app/data/drafts.db")).parent
SETTINGS_FILE = _DATA_DIR / "pva_settings.json"

DEFAULT_HOURS = 8
MIN_HOURS = 1
MAX_HOURS = 24
BAD_HOURS_MESSAGE = "Hours a day must be a whole number from %d to %d." % (MIN_HOURS, MAX_HOURS)
NOT_SAVED_MESSAGE = "The setting could not be saved just now. Try again in a minute."

_LOCK = threading.Lock()
_MEMO: Dict[str, Any] = {"loaded": False, "hours": DEFAULT_HOURS}


class SettingsError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _whole_hours(value: Any) -> Optional[int]:
    """`value` as a whole number of hours from MIN_HOURS to MAX_HOURS, else None. 9 and 9.0 and
    "9" are 9; 7.5, "eight", True, 30 and digits other than 0 to 9 (full-width, Arabic-Indic) are
    not."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.strip()
        if not (value.isascii() and value.isdigit()):
            return None
        value = int(value)
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, int) and MIN_HOURS <= value <= MAX_HOURS:
        return value
    return None


def _kept_hours(data: Any) -> Optional[int]:
    """The hours a day a kept file holds: its "hours_per_workday", else (a file kept while the
    Hours a day were a range, #896) its low end. None when it holds neither as a whole number from
    MIN_HOURS to MAX_HOURS."""
    if not isinstance(data, dict):
        return None
    if "hours_per_workday" in data:
        return _whole_hours(data.get("hours_per_workday"))
    return _whole_hours(data.get("hours_a_day_low"))


def hours_per_workday() -> int:
    """The hours a day: the admin's setting, else DEFAULT_HOURS. Memory first, else the file."""
    with _LOCK:
        if _MEMO["loaded"]:
            return _MEMO["hours"]
    hours = DEFAULT_HOURS
    try:
        data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        got = _kept_hours(data)
        hours = DEFAULT_HOURS if got is None else got
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        log.warning("pva settings: the kept settings are unreadable (%s)", type(exc).__name__)
    with _LOCK:
        if not _MEMO["loaded"]:
            _MEMO["loaded"], _MEMO["hours"] = True, hours
        return _MEMO["hours"]


def _central_stamp() -> str:
    return _dt.datetime.now(_dt.timezone.utc).astimezone(pc.CENTRAL).replace(
        microsecond=0).isoformat()


def save_hours_per_workday(value: Any, email: str) -> int:
    """Keep the admin's hours a day. SettingsError(400) for a value that is not a whole number
    from MIN_HOURS to MAX_HOURS, SettingsError(503) when the volume cannot be written (the old
    setting stays)."""
    hours = _whole_hours(value)
    if hours is None:
        raise SettingsError(400, BAD_HOURS_MESSAGE)
    with _LOCK:
        try:
            write_json(SETTINGS_FILE, {"version": 1, "hours_per_workday": hours,
                                       "by": str(email or ""), "at": _central_stamp()})
        except OSError as exc:
            log.warning("pva settings: not saved (%s)", type(exc).__name__)
            raise SettingsError(503, NOT_SAVED_MESSAGE) from None
        _MEMO["loaded"], _MEMO["hours"] = True, hours
    return hours


def reset_for_tests() -> None:
    """Forget what is held in memory, as a restart does. The file stays."""
    with _LOCK:
        _MEMO["loaded"], _MEMO["hours"] = False, DEFAULT_HOURS
