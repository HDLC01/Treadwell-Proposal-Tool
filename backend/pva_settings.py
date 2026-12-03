"""Project Analytics' own settings (#878, #896): the Hours a day, a range.

GLOSSARY.md, Hours a day: how long one crew member works on a Workday, as a range, 8 to 10 hours
until an admin changes it (Operations, #895: crews work 8 to 10 hours a day, aiming for 8). The low
end is what Treadwell aims for, the high end what a long day comes to. The one range drives Planned
hours, each day's plan in the job detail, last week's Planned hours and Projected total hours, each
worked out at both ends, so the page never says x 8 in one place and x 10 in another. Both ends the
same give one figure and no job Might go over, as the single number of #878 did.

KEPT on the data volume (SETTINGS_FILE, through atomic_json.write_json, as pva_budget keeps its
confirmed links): {"version": 2, "hours_a_day_low": n, "hours_a_day_high": n, "by": the admin's
email, "at": when, in Central}. A file from #878 ({"version": 1, "hours_per_workday": n}) reads as
n to n: no migration. A file that is missing or unreadable, an end that is not a whole number from
MIN_HOURS to MAX_HOURS, or a low above the high, reads as DEFAULT_LOW to DEFAULT_HIGH. Whole numbers
keep every planned figure a whole number of hours, as it always was.

Only an admin changes it (PUT /api/project-analytics/settings); everyone reads it in the Plan vs
Actual response ("hours_a_day": {"low", "high"}). Logs carry exception class names only.
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, NamedTuple, Optional

import project_calendar as pc
from atomic_json import write_json

log = logging.getLogger("treadwell.pva_settings")

_DATA_DIR = Path(os.environ.get("DRAFTS_DB_PATH", "/app/data/drafts.db")).parent
SETTINGS_FILE = _DATA_DIR / "pva_settings.json"

DEFAULT_LOW = 8
DEFAULT_HIGH = 10
MIN_HOURS = 1
MAX_HOURS = 24
BAD_HOURS_MESSAGE = "Hours a day must be whole numbers from %d to %d." % (MIN_HOURS, MAX_HOURS)
BACKWARDS_MESSAGE = "The low hours a day can't be more than the high."
NOT_SAVED_MESSAGE = "The setting could not be saved just now. Try again in a minute."


class HoursADay(NamedTuple):
    """The Hours a day: the low end and the high end (equal for a single figure)."""
    low: int
    high: int

    def as_dict(self) -> Dict[str, int]:
        return {"low": self.low, "high": self.high}


DEFAULT = HoursADay(DEFAULT_LOW, DEFAULT_HIGH)

_LOCK = threading.Lock()
_MEMO: Dict[str, Any] = {"loaded": False, "hours": DEFAULT}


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


def _kept(data: Any) -> HoursADay:
    """The range a kept file holds: its low and high when both are whole numbers in bounds and the
    low is not above the high; a #878 single value as both ends; else the default."""
    if not isinstance(data, dict):
        return DEFAULT
    if "hours_a_day_low" in data or "hours_a_day_high" in data:
        low, high = _whole_hours(data.get("hours_a_day_low")), _whole_hours(
            data.get("hours_a_day_high"))
        return HoursADay(low, high) if low is not None and high is not None and low <= high \
            else DEFAULT
    single = _whole_hours(data.get("hours_per_workday"))
    return DEFAULT if single is None else HoursADay(single, single)


def hours_a_day() -> HoursADay:
    """The Hours a day: the admin's range, else 8 to 10. Memory first, else the file."""
    with _LOCK:
        if _MEMO["loaded"]:
            return _MEMO["hours"]
    hours = DEFAULT
    try:
        hours = _kept(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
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


def save_hours_a_day(low: Any, high: Any, email: str) -> HoursADay:
    """Keep the admin's Hours a day. SettingsError(400) when either end is not a whole number from
    MIN_HOURS to MAX_HOURS, or the low is above the high; SettingsError(503) when the volume cannot
    be written (the old setting stays)."""
    lo, hi = _whole_hours(low), _whole_hours(high)
    if lo is None or hi is None:
        raise SettingsError(400, BAD_HOURS_MESSAGE)
    if lo > hi:
        raise SettingsError(400, BACKWARDS_MESSAGE)
    hours = HoursADay(lo, hi)
    with _LOCK:
        try:
            write_json(SETTINGS_FILE, {"version": 2, "hours_a_day_low": lo, "hours_a_day_high": hi,
                                       "by": str(email or ""), "at": _central_stamp()})
        except OSError as exc:
            log.warning("pva settings: not saved (%s)", type(exc).__name__)
            raise SettingsError(503, NOT_SAVED_MESSAGE) from None
        _MEMO["loaded"], _MEMO["hours"] = True, hours
    return hours


def reset_for_tests() -> None:
    """Forget what is held in memory, as a restart does. The file stays."""
    with _LOCK:
        _MEMO["loaded"], _MEMO["hours"] = False, DEFAULT
