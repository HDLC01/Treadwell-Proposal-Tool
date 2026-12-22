"""Custom cadence's return weeks (#1107, spec #1106; GLOSSARY.md "Custom cadence", "Return week").

    parse(value, row_week, today) -> date                       the Monday a Custom cadence choice means (400)
    current(conn, company_id, owner_id) -> row | None           the return week of a company on one list
    set_week(conn, company_id, owner_id, week, contact_id, actor, keep_prev=False) -> "set" | "changed"
    clear(conn, company_id, owner_id, actor, contact_id) -> date | None   Clear (#1108): gone, with a history line
    view(conn, company_id, owner_id) -> row | None              current() with the owner's and setter's names
    may_change(me, owner) -> bool                               that salesperson or a BD admin (#1108)
    for_companies(conn, company_ids) -> {company_id: [row]}     every list's return week at these companies
    undo(conn, company_id, owner_id, row_week, actor, contact_id) -> date | None   Undo of a Custom cadence
    delete(conn, company_id, owner_id=None) -> None             no history line (the caller has one)
    drop(conn, rw, why) -> None                                 cannot have its row: deleted, with a history line
    note_step(conn, contact_id, day) -> None                    a person saved a next step / promised call

Custom cadence on a This Week row takes the company's row off this week's list and names the week it comes
back: its RETURN WEEK, one per company and list owner (bd.return_weeks, migration 033). A This Week row is one
salesperson's week at one company, so the date belongs to the company on that salesperson's list; the person
it was pressed on only carries its history lines. bd/weekly.py's Friday batch puts the company on that week's
list for sure and then deletes the return week (RETURN WEEKS there); until then the company is held off the
picks for that owner, unless a person saves a next step or promised call dated in an earlier week (note_step:
early_from). A date the company's people on that list already had when the return week was chosen (old_steps)
is not a step set after it: the pages send old dates again on saves that do not change them. Nothing here
emails or sends anything.

THE CHOICES (parse), Central dates, weeks Monday to Sunday like the rest of This Week:
    "1_week" / "2_weeks"      the Mondays one and two weeks after the row's week
    "1_month" / "3_months"    today plus that many months (bizdate.add_months, clamped), kept as its week's Monday
    "YYYY-MM-DD"              a picked day, kept as its week's Monday; it must be in a later week than the row's
                              week, and no more than a year after today (MAX_AHEAD_MONTHS: a guard against a
                              typo, not something Hanz decided)

UNDO (undo): a choice that replaced another return week (prev) puts that one back as it was, its early week
and old steps too; else the return week is cleared.

HISTORY LINES (events, on the timeline of the person it was chosen on): return_week_set, return_week_changed
(set again while one was set, or put back by Undo), return_week_cleared (Undo of a choice that replaced
nothing, or Clear on the contact page or the Contacts list, #1108), return_week_dropped (it could not have its
row: drop, from bd/weekly.py).

WHERE RJ SEES IT (#1108): the contact page reads the return week of the contact's owner's list, the Contacts
list every list's return week at a company row, the Done tab the one on its line's list (view, for_companies).
Change and Clear there go through PUT /api/bd/contacts/accounts/{id}/return-week
(bd/routers/account_return_week.py).
"""
from __future__ import annotations

import datetime as _dt
import json
from typing import Any

from . import bizdate, errors
from .auth import has_role, is_admin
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


def _old_steps(conn: Any, company_id: Any, owner_id: Any) -> Any:
    """{"<contact id>": [next step date, promised date]} of the company's people on the owner's list now."""
    return conn.execute(
        "select coalesce(jsonb_object_agg(id::text, jsonb_build_array(next_step_date, promised_date)),"
        " '{}'::jsonb) as s from contacts where company_id = %s and owner_id = %s",
        (company_id, owner_id)).fetchone()["s"]


def set_week(conn: Any, company_id: Any, owner_id: Any, week: Any, contact_id: Any, actor: Any,
             keep_prev: bool = False) -> str:
    """Set (or change) the return week of a company on one owner's list to the Monday `week`, chosen on
    `contact_id` by `actor`. A new choice starts with no early week and remembers the step dates its people
    have now (old_steps) and the return week it replaced (prev, for Undo). With `keep_prev` (#1108: a Change
    that takes no row off, from the contact page or the Contacts list) it keeps the prev it had instead: Undo
    is only on a taken-off row, and it undoes that row's choice, never a Change made after it. Returns "set"
    or "changed"."""
    had = current(conn, company_id, owner_id)
    if had is None:
        prev = None
    elif keep_prev:
        prev = json.dumps(had["prev"]) if had["prev"] is not None else None
    else:
        prev = json.dumps({
            "week_start": bizdate.iso_date(had["week_start"]), "early_from": bizdate.iso_date(had["early_from"]),
            "old_steps": had["old_steps"] or {}})
    conn.execute(
        "insert into return_weeks (company_id, owner_id, week_start, early_from, contact_id, set_by, set_at,"
        " old_steps, prev) values (%s, %s, %s, null, %s, %s, bd_now(), %s::jsonb, %s::jsonb)"
        " on conflict (company_id, owner_id) do update set"
        " week_start = excluded.week_start, early_from = null, contact_id = excluded.contact_id,"
        " set_by = excluded.set_by, set_at = excluded.set_at, old_steps = excluded.old_steps, prev = excluded.prev",
        (company_id, owner_id, week, contact_id, actor["id"] if isinstance(actor, dict) else actor,
         json.dumps(_old_steps(conn, company_id, owner_id)), prev))
    kind = "return_week_changed" if had else "return_week_set"
    data = {"company_id": company_id, "owner_id": owner_id, "week_start": bizdate.iso_date(week)}
    if had:
        data["from"] = bizdate.iso_date(had["week_start"])
    log_event(conn, kind, actor, contact_id, data, detail=_words(week))
    return "changed" if had else "set"


def undo(conn: Any, company_id: Any, owner_id: Any, row_week: Any, actor: Any, contact_id: Any) -> Any:
    """Undo of a Custom cadence on a row of the week starting `row_week` (UNDO above), with a history line on
    `contact_id`. Returns the Monday of the return week put back, else None (cleared, or there was none)."""
    row = current(conn, company_id, owner_id)
    if row is None:
        return None
    prev = row["prev"] if isinstance(row["prev"], dict) else None
    back = bizdate.parse_date(prev["week_start"]) if prev and prev.get("week_start") else None
    data = {"company_id": company_id, "owner_id": owner_id, "week_start": bizdate.iso_date(row["week_start"])}
    if back is None or back <= bizdate.parse_date(row_week):
        delete(conn, company_id, owner_id)
        log_event(conn, "return_week_cleared", actor, contact_id, data,
                  detail="Return week of %s cleared" % bizdate.day_words(row["week_start"]))
        return None
    early = bizdate.parse_date(prev["early_from"]) if prev.get("early_from") else None
    conn.execute("update return_weeks set week_start = %s, early_from = %s, old_steps = %s::jsonb, prev = null"
                 " where company_id = %s and owner_id = %s",
                 (back, early if early is not None and early < back else None, json.dumps(prev.get("old_steps") or {}),
                  company_id, owner_id))
    data.update({"from": data["week_start"], "week_start": bizdate.iso_date(back), "undo": True})
    log_event(conn, "return_week_changed", actor, contact_id, data, detail=_words(back))
    return back


def clear(conn: Any, company_id: Any, owner_id: Any, actor: Any, contact_id: Any) -> Any:
    """Clear (#1108, the contact page's and the Contacts list's): the return week of a company on one owner's
    list is deleted, with a history line on `contact_id` (return_week_cleared). Nothing reopens: the caller
    leaves every taken-off row off. Returns the Monday it had, else None (nothing was set: no line)."""
    row = current(conn, company_id, owner_id)
    if row is None:
        return None
    delete(conn, company_id, owner_id)
    log_event(conn, "return_week_cleared", actor, contact_id,
              {"company_id": company_id, "owner_id": owner_id, "week_start": bizdate.iso_date(row["week_start"])},
              detail="Return week of %s cleared" % bizdate.day_words(row["week_start"]))
    return row["week_start"]


_VIEW = ("select rw.*, o.name as owner_name, s.name as set_by_name from return_weeks rw"
         " join users o on o.id = rw.owner_id left join users s on s.id = rw.set_by")


def view(conn: Any, company_id: Any, owner_id: Any) -> Any:
    """current() with the owner's name (owner_name) and the setter's (set_by_name), for serialize.return_week."""
    if owner_id is None:
        return None
    return conn.execute(_VIEW + " where rw.company_id = %s and rw.owner_id = %s", (company_id, owner_id)).fetchone()


def for_companies(conn: Any, company_ids: Any) -> dict:
    """{company id: [view rows]} of every list's return week at these companies, soonest first (ties by owner
    id); a company with none is left out."""
    out: dict = {}
    ids = sorted(set(company_ids or ()))
    if not ids:
        return out
    for r in conn.execute(_VIEW + " where rw.company_id = any(%s) order by rw.company_id, rw.week_start, rw.owner_id",
                          (ids,)).fetchall():
        out.setdefault(r["company_id"], []).append(r)
    return out


def may_change(me: Any, owner: Any) -> bool:
    """May `me` set, change or clear a return week on `owner`'s list (a users row, or None)? Only a
    salesperson has a list; that salesperson or a BD admin (#1108, PUT .../accounts/{id}/return-week)."""
    if not owner or owner.get("role") != "salesperson" or not has_role(me, "salesperson"):
        return False
    return is_admin(me) or owner.get("id") == (me or {}).get("id")


def delete(conn: Any, company_id: Any, owner_id: Any = None) -> None:
    """Delete the return week of a company on one owner's list, or on every list (owner_id None), with no
    history line: the caller writes its own (the archive's, a placed row's)."""
    if owner_id is None:
        conn.execute("delete from return_weeks where company_id = %s", (company_id,))
    else:
        conn.execute("delete from return_weeks where company_id = %s and owner_id = %s", (company_id, owner_id))


def drop(conn: Any, rw: Any, why: str) -> None:
    """A return week that cannot have its row (#1107): deleted, with a history line on the person it was chosen
    on (system: nobody pressed anything). `rw` is its return_weeks row."""
    delete(conn, rw["company_id"], rw["owner_id"])
    log_event(conn, "return_week_dropped", None, rw.get("contact_id"),
              {"company_id": rw["company_id"], "owner_id": rw["owner_id"],
               "week_start": bizdate.iso_date(rw["week_start"]), "why": why},
              detail="Return week of %s dropped: %s" % (bizdate.day_words(rw["week_start"]), why))


def note_step(conn: Any, contact_id: Any, day: Any) -> None:
    """A PERSON saved a next step or promised call dated `day` on `contact_id` (the contact edit, the call
    sheet's confirm, the tray's confirm; never a step still waiting to be confirmed). When the company has a
    return week on that person's owner's list in a later week, the company is scored normally again from
    `day`'s week (early_from, the earliest such week); the return week still holds. A date this person already
    had when the return week was chosen (old_steps) changes nothing: it is an old step sent again (the step's
    wording edited, the Undo of "Clear next step", the call sheet putting back the kept step). Provisional
    default of spec #1106's open question."""
    if day is None:
        return
    day = bizdate.parse_date(day)
    week = bizdate.week_start(day)
    conn.execute(
        "update return_weeks rw set early_from = least(coalesce(rw.early_from, %(wk)s), %(wk)s)"
        " from contacts c where c.id = %(cid)s and rw.company_id = c.company_id and rw.owner_id = c.owner_id"
        " and rw.week_start > %(wk)s"
        " and not (coalesce(rw.old_steps -> c.id::text, '[]'::jsonb) @> to_jsonb(%(day)s::text))",
        {"wk": week, "cid": contact_id, "day": bizdate.iso_date(day)})
