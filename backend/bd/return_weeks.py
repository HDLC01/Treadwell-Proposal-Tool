"""Custom cadence's return weeks (#1107, spec #1106; GLOSSARY.md "Custom cadence", "Return week").

    parse(value, row_week, today) -> date                       the Monday a Custom cadence choice means (400)
    current(conn, company_id, owner_id) -> row | None           the return week of a company on one list
    set_week(conn, company_id, owner_id, week, contact_id, actor) -> "set" | "changed"
    clear(conn, company_id, owner_id, actor, contact_id) -> bool
    note_step(conn, contact_id, day) -> None                    a person saved a next step / promised call

Custom cadence on a This Week row takes the company's row off this week's list and names the week it comes
back: its RETURN WEEK, one per company and list owner (bd.return_weeks, migration 033). A This Week row is one
salesperson's week at one company, so the date belongs to the company on that salesperson's list; the person
it was pressed on only carries its history lines. bd/weekly.py's Friday batch puts the company on that week's
list for sure and then deletes the return week (RETURN WEEKS there); until then the company is held off the
picks for that owner, unless a person saves a next step or promised call dated in an earlier week (note_step:
early_from). Nothing here emails or sends anything.

THE CHOICES (parse), Central dates, weeks Monday to Sunday like the rest of This Week:
    "1_week" / "2_weeks"      the Mondays one and two weeks after the row's week
    "1_month" / "3_months"    today plus that many months (bizdate.add_months, clamped), kept as its week's Monday
    "YYYY-MM-DD"              a picked day, kept as its week's Monday; it must be in a later week than the row's
                              week, and no more than a year after today (MAX_AHEAD_MONTHS: a guard against a
                              typo, not something Hanz decided)

HISTORY LINES (events, on the timeline of the person it was chosen on): return_week_set, return_week_changed
(set again while one was set), return_week_cleared (Undo, which clears it), return_week_dropped (the Friday
batch could not give it a row: bd/weekly.py _drop_return).
"""
from __future__ import annotations

import datetime as _dt
from typing import Any

from . import bizdate, errors
from .events import log_event

CHOICES = {"1_week": ("weeks", 1), "2_weeks": ("weeks", 2), "1_month": ("months", 1), "3_months": ("months", 3)}
MAX_AHEAD_MONTHS = 12
FIX = "Some fields need fixing."
FIELD = "return_week"
PICK = "Pick when it comes back: 1 week, 2 weeks, 1 month, 3 months or a date."
LATER = "Pick a day after this row's week."
WITHIN_A_YEAR = "Pick a day within a year from today."


def _bad(words: str) -> errors.ApiError:
    return errors.bad_request(FIX, {FIELD: words})


def parse(value: Any, row_week: Any, today: Any) -> _dt.date:
    """The Monday of the return week a Custom cadence `value` means for a row of the week starting
    `row_week`, on Central day `today` (THE CHOICES above). 400 with the field's words otherwise."""
    if not isinstance(value, str) or not value.strip():
        raise _bad(PICK)
    value = value.strip()
    base = bizdate.parse_date(row_week)
    day = bizdate.parse_date(today)
    if value in CHOICES:
        unit, n = CHOICES[value]
        if unit == "weeks":
            return bizdate.add_days(base, 7 * n)
        return bizdate.week_start(bizdate.add_months(day, n))
    picked = bizdate.exact_date(value)
    if picked is None:
        raise _bad(PICK)
    week = bizdate.week_start(picked)
    if week <= base:
        raise _bad(LATER)
    if picked > bizdate.add_months(day, MAX_AHEAD_MONTHS):
        raise _bad(WITHIN_A_YEAR)
    return week


def current(conn: Any, company_id: Any, owner_id: Any) -> Any:
    """The return_weeks row of a company on one owner's list, or None."""
    return conn.execute("select * from return_weeks where company_id = %s and owner_id = %s",
                        (company_id, owner_id)).fetchone()


def _words(week: Any) -> str:
    return "Custom cadence: back on This Week the week of %s" % bizdate.day_words(week)


def set_week(conn: Any, company_id: Any, owner_id: Any, week: Any, contact_id: Any, actor: Any) -> str:
    """Set (or change) the return week of a company on one owner's list to the Monday `week`, chosen on
    `contact_id` by `actor`. A new choice starts with no early week. Returns "set" or "changed"."""
    had = current(conn, company_id, owner_id)
    conn.execute(
        "insert into return_weeks (company_id, owner_id, week_start, early_from, contact_id, set_by, set_at)"
        " values (%s, %s, %s, null, %s, %s, bd_now()) on conflict (company_id, owner_id) do update set"
        " week_start = excluded.week_start, early_from = null, contact_id = excluded.contact_id,"
        " set_by = excluded.set_by, set_at = excluded.set_at",
        (company_id, owner_id, week, contact_id, actor["id"] if isinstance(actor, dict) else actor))
    kind = "return_week_changed" if had else "return_week_set"
    data = {"company_id": company_id, "owner_id": owner_id, "week_start": bizdate.iso_date(week)}
    if had:
        data["from"] = bizdate.iso_date(had["week_start"])
    log_event(conn, kind, actor, contact_id, data, detail=_words(week))
    return "changed" if had else "set"


def clear(conn: Any, company_id: Any, owner_id: Any, actor: Any, contact_id: Any) -> bool:
    """Delete the return week of a company on one owner's list, with a history line on `contact_id`.
    Returns whether there was one."""
    row = conn.execute("delete from return_weeks where company_id = %s and owner_id = %s returning week_start",
                       (company_id, owner_id)).fetchone()
    if row is None:
        return False
    log_event(conn, "return_week_cleared", actor, contact_id,
              {"company_id": company_id, "owner_id": owner_id, "week_start": bizdate.iso_date(row["week_start"])},
              detail="Return week of %s cleared" % bizdate.day_words(row["week_start"]))
    return True


def note_step(conn: Any, contact_id: Any, day: Any) -> None:
    """A PERSON saved a next step or promised call dated `day` on `contact_id` (the contact edit, the call
    sheet's confirm, the tray's confirm; never a step still waiting to be confirmed). When the company has a
    return week on that person's owner's list in a later week, the company is scored normally again from
    `day`'s week (early_from, the earliest such week); the return week still holds. Provisional default of
    spec #1106's open question."""
    if day is None:
        return
    week = bizdate.week_start(bizdate.parse_date(day))
    conn.execute(
        "update return_weeks rw set early_from = least(coalesce(rw.early_from, %(wk)s), %(wk)s)"
        " from contacts c where c.id = %(cid)s and rw.company_id = c.company_id and rw.owner_id = c.owner_id"
        " and rw.week_start > %(wk)s", {"wk": week, "cid": contact_id})
