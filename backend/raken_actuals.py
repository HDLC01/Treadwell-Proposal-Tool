"""Plan vs Actual, the Raken side (#782, #783): what Raken's time cards recorded for each listed job,
and the Budget pair, whose Budgeted hours are Raken's budget for the job (#1165).

backend/plan_vs_actual.py builds each Project's plan from the Treadwell Projects calendar. This
module reads Raken when someone presses "Refresh now" and at 7:30 AM Central every day (#784, the
same step: backend/pva_refresh_worker.py), keeps that read on the data volume, and sets it beside
the plan on every GET. A GET never calls Raken. The words are GLOSSARY.md's: Job number,
Workday, Actual hours, Actual workdays, Actual crew size, Behind, Not linked, In Raken, not on
the calendar, Budgeted hours, Projected total hours, Over/under, Over budget, On plan.

WHAT IS READ (developer.rakenapp.com/api/docs, "List Projects" and "List Time Cards", read
2026-11-16, with Raken's Postman collection). Every call
goes through raken.get / raken.list_all: one call at a time, a fixed pause,
a bounded 429 back-off, NotProvisioned for 403 API_KEY_NOT_FOUND. One refresh asks for no page once
CALL_CAP calls have been made since it began, /projects included (raken.list_all's stop_at_calls;
the last page's own 429 retries can pass it by two or three). A /projects or /timeCards listing
that would need more, or more than raken's page cap, fails the whole refresh with TOO_MANY_MESSAGE
and keeps the last good
read: part of a read would undercount Actual hours and show jobs Behind that are not. Each run logs
how many calls it made. A refresh within REFRESH_COOLDOWN_S of the last good one, or of the last
failed one (#928), does not read Raken again (plan_vs_actual.refresh), since the daily allowance is
the whole company's; the 7:30 AM run is held by a good read only. Every call also counts toward the
day's call budget (raken.check_budget), whose BUDGET_MESSAGE the page shows like any failure.
  * GET /projects with statuses ACTIVE and INACTIVE (a job finished last week may already be set
    Inactive), every page. A project's Project Number is its "number" field; its "uuid" and
    "name" are kept too. Raken's own `query` search is a substring match, so it is not used: the
    tool compares numbers itself.
  * GET /timeCards with fromDate and toDate (yyyy-MM-dd), which Raken caps at 31 days apart, so
    the span is read in back-to-back pieces of PIECE_DAYS days, each piece page by page. No project
    filter: one read serves every job and the Raken-only section. Approved and unapproved cards are
    both counted (the card's "approved" is not read); a card with "deletedAt" set is skipped. A
    card's day is its "date", its worker "worker"."uuid", its project "project"."uuid", and its
    hours "totalHours", else the sum of its "timeEntries"[]."hours". Work logs are never read: they
    repeat the same hours. That is a FULL read. After one, a refresh asks only for what changed
    (#929, read_cards): changedSince (the kept checkpoint less ten minutes) and changedUntil (now,
    UTC), then deletedFrom/deletedTo over the same window, and merges the answers into the kept
    cards by uuid. A full read still happens with no kept cards (a version 1 file), a window over
    Raken's 31 days, on the Sunday 7:30 AM run, once the last full read is FULL_EVERY old (so a missed
    Sunday heals the next morning), and after a change of sign-in or source (the kept "producer"),
    since the kept cards may then be another Raken account's. While the last checkpoint can still
    be trusted, a full read carries over the kept cards dated after the span (entered ahead) and
    starts the next changed read no later than that checkpoint; otherwise it drops them. A span
    that starts earlier than the kept read reads only the earlier dates in pieces, then what
    changed.
  * GET /projects/{uuid}, once for each project uuid the time cards name that the /projects
    listing left out (name_unlisted). Raken's listing leaves out some ACTIVE projects that this
    answers (seen live 2026-12-04), and its `query` search finds none of them either; unnamed, their
    hours could not link and showed as an unnamed Raken-only project. One call at a time, in uuid
    order, inside the same CALL_CAP budget (a budget used up leaves the rest unnamed, never fails
    the read); only a uuid of the standard shape is asked (it goes in the path). A project Raken
    cannot answer for (not found or an error) stays unnamed and the next one is asked; a 429, an
    expired sign-in or an API not turned on stops the asking, and the time cards read are kept.
    What is named is kept with the read ("resolved", with the Central day it was named), so a later
    read asks only for a uuid it has not named, or named RESOLVED_MAX_AGE_DAYS or more ago (a number
    corrected in Raken then reaches the link). Only an answer that is the project asked for (its
    uuid) and has a number is kept as named; any other answer leaves it unnamed and asked again
    next read. A failed lookup keeps a week-old name as it was. A uuid Raken never answers for (a
    deleted project's old time cards) costs one call on every read, inside the budget. Log lines
    carry counts only, never a uuid: nothing derived from a response is logged.
  * GET /budgets (#1165), after the time cards, the Foremen figures' longer read and the names:
    the Raken projects that the Job numbers asked for (the listed rows' and the Foremen
    candidates') link to, by the one link rule, BUDGET_GROUP to a call (sent as repeated
    projectUuids keys), page by page, one call at a time, inside the same CALL_CAP and daily
    budget. The listed rows' are asked on every refresh; a Foremen-only project only until it has
    been read on that Central day, its kept budget carrying forward after (#1166). A project's
    budget is every one of its cost codes' budgetedHours added up; a total of
    0, or no cost code, is no budget. Entries that come back with none readable are a failed read.
    A failed read (an error, out of calls, or the MCP, which cannot read budgets) never fails the
    time-card read: the budgets already known are kept, the rest are not read, and the reason is
    kept for the page. The log carries counts only.
    Raken's production insights are not read (#877).
  THROUGH RAKEN'S MCP (#876). Raken has not turned the Public API on for Treadwell, so the same
  two listings can be read through Raken's MCP instead (backend/raken_mcp.py: its own sign-in, the
  read tools list_projects, list_time_cards and get_project with the same arguments (get_project's
  is projectUuid), one call at a time, a
  rate-limit or daily-allowance answer stopping the refresh at once). The Public API is asked first
  whenever it is signed in; when it gives no answer (not turned on, its sign-in expired, unreachable
  or an error, but never a 429: the limits are the company's) and the MCP is signed in, the MCP is
  read, and the kept read says which ("source", on the admin's Connect Raken line). When Raken
  last said the Public API is not turned on ("public_api_off"), an expired MCP sign-in shows as
  expired on everyone's page, since nothing else can be read; a refresh still asks the Public API
  (can_refresh()), so the page reads it by itself once Raken turns it on.
  The paging envelope is {"page": {..., "nextOffset": "10"}, "collection": [...]}; the docs' example
  gives nextOffset as a STRING. These field names come from the docs and their example responses;
  they are NOT yet checked against a live response, because Raken has not turned its Public API on
  for Treadwell's account (raken.NOT_PROVISIONED_MESSAGE). The first real refresh should be checked
  against Raken's own screens.

THE SPAN. From the earliest Start among the listed Projects (capped at READ_BACK_DAYS before today),
or RECENT_DAYS before today if that is earlier (the Raken-only section needs the last RECENT_DAYS),
through YESTERDAY in Central. When the calendar could not be read, there are no listed Projects to
say how far back, so the span reaches back at least as far as the kept read did: a refresh during a
Google outage never shrinks the numbers already on screen.

WHAT IS KEPT (STORE_FILE, through atomic_json.write_json, so a restart keeps it): the Raken
projects (uuid, name, number), those GET /projects/{uuid} named among them ("resolved", each with
the Central day it was named, which the next read reuses for a week), and for each project each
day's hours and the distinct workers who
had hours that day; the span read; and when it was read, in Central. Since version 2 (#929), also
each card ("cards": {card uuid: [project uuid, day, worker uuid, hours]}), from which the days are
built, the UTC time the next changed read starts from ("changed_through"), the UTC time of the
last full read ("full_at"), the budgets ("budgets": {"projects": {project uuid: {"h": the total
or None, "codes": how many cost codes, "on": the Central day it was read}}, "at": when last read
well, "failure": why the last read failed, or None}; a project present was asked, one absent is
not read), and which source and
sign-in read them ("producer": the source, then
raken.signin_id() or raken_mcp.signin_id(), each read from its own file). A failed refresh
keeps the last good read and records why (one of raken.py's fixed messages), so the page can say
how old the numbers are.

THE FIGURES, worked out on every GET against the CURRENT calendar rows (apply()):
  * a row links when exactly one Raken project's number, trimmed and upper-cased, equals its Job
    number the same way (job_number(): a "G" prefix is part of the number; blank is none). No Job
    number, no such project, or two of them: Not linked (reason "no_job_number", "no_raken_project"
    or "duplicate", the duplicates named). A Not linked row has no other status. (A job with a
    Punch is left out of the list, plan_vs_actual, Hanz 2026-12-04, so no listed row has a Punch
    whose Raken hours could join it);
  * days booked = the row's Budgeted workdays, cut to the days the read covered (so a read from an
    earlier day never counts a day it did not read as missed); Actual workdays = those days with any
    hours; Actual crew size = the distinct workers on each of those days, added up, divided by the
    Actual workdays; Actual hours = every hour read up to the read's last day;
  * the day-by-day (#789): each of the row's booked Workdays the read covered (up to its last day)
    gets that day's distinct people with hours (on_site) and its hours, and "missed" when nobody
    clocked in. The kept "days" already hold both per project per day, so nothing more is kept and
    a GET still never calls Raken. Days before the read and from today on keep the plan only, as
    does every day of a row that is not linked;
  * the Budget pair (#877, #1165): Budgeted hours are the row's own budget (row["budget"], set
    by backend/pva_allowance.py before this runs, from budget_lookup()): "shown" when Raken has
    one, "none" when it was asked and has none, "not_read" when it was not read. Projected total hours are Treadwell's own (#878): the
    row's Actual hours plus its booked hours ahead (plan_vs_actual.hours_ahead: the Workdays from
    today on every bar with its Job number, phases and Punches included, x Crew size x the hours a
    day), budget or not. Actual hours stop at yesterday, so today is one of the days ahead. A read
    from an earlier day stops before yesterday, so the plan of each Workday after its last day and
    before today (the day-by-day's own figure) is added too: those days are in neither Actual hours
    nor the days ahead. Every one of those days counts at its own bar's Crew size, from the
    calendar alone (Hanz, 2026-12-14, #945): the people on site never change the projection (the
    Recent crew of #936/#937, which counted the bar running today at the people on site lately,
    is gone; a crew bigger than booked shows once its hours are clocked). Projected additional
    hours (Hanz, 2026-12-14) are the hours still to come: Projected total hours minus Actual
    hours, sent beside them so the page and the Download never work them out again, None exactly
    when Projected total hours are None; whole hours, as every term is Crew size x the hours a
    day, so the page's tenths of Actual hours plus them are its tenths of the total. Over/under =
    Budgeted - Projected, in hours, only with Budgeted hours shown; Over budget when it is below
    zero;
  * last_week_hours (#788): every hour the row's Raken projects' time cards put on last_week()'s
    Monday to Friday, booked or not; None when the read does not cover all five days;
  * statuses are flags: ["not_linked"] alone; else "behind" when Actual workdays < days booked and
    "over_budget" when Over/under < 0, both when both; ["on_plan"] when neither, unless the
    Budget pair was not read (it could be Over budget): then no status at all;
  * how far off a flagged row is (Hanz, 2026-12-04, the list's "How far off" column and the
    Download's four numbers, "how_far_off"): for a Behind row, the booked days missed (booked and
    not clocked in) as a percent of the days booked, and the hours those days were planned for:
    each missed day's own plan (the day-by-day's planned crew x the hours a day), added up, with
    the days grouped by crew for the job detail's working ("by_crew"; a missed day with no Crew
    size adds nothing and is counted in "days_no_crew"). For an Over budget row, Projected total
    hours minus Budgeted hours, in hours and as a percent of Budgeted hours. None for a flag the
    row does not carry. Worked out here, once, so the page and the Download say the same;
  * not_read_hours: the plan of the days the read stopped short of, which Projected total hours
    adds; carried so the job detail's working is built from the server's own numbers;
  * Raken-only: Raken projects with hours in the last RECENT_DAYS of the read whose project is not
    linked to any listed row and whose number is the Job number of no job on the calendar (the
    year read, not only the listed rows).
  * When the figures cannot be worked out, unavailable() answers the same block, saying so.

SECRETS AND LOGS. Nothing read from a Raken response is ever logged or worded into a message (CodeQL
py/clear-text-logging-sensitive-data): log lines carry literal text and counts only, and names reach
the page as data, worded there.
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
import math
import os
import re
import threading
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

import project_calendar as pc
import pva_allowance
import raken
import raken_mcp
from atomic_json import write_json

log = logging.getLogger("treadwell.raken_actuals")

_DATA_DIR = Path(os.environ.get("DRAFTS_DB_PATH", "/app/data/drafts.db")).parent
STORE_FILE = _DATA_DIR / "raken_actuals.json"

PIECE_DAYS = 31            # Raken caps fromDate at 31 days before toDate; a piece spans 31 days
READ_BACK_DAYS = 365
RECENT_DAYS = 14
# The most Raken calls one refresh may make, /projects and /timeCards together. A year of time
# cards is 12 pieces of a few pages each, which 300 covered (#782); the rest is room to spare.
# A read that needs more than this stops plainly instead of spending the company's daily allowance.
CALL_CAP = 400
# How long a project GET /projects/{uuid} named is kept before it is asked for again, so a number
# corrected in Raken reaches the link within a week.
RESOLVED_MAX_AGE_DAYS = 7
# How long after a good read "Refresh now" answers from it instead of reading Raken again.
REFRESH_COOLDOWN_S = 10 * 60
TOO_MANY_MESSAGE = "Raken has more time cards than one refresh reads. Ask for the limit to be raised."
BUDGET_GROUP = 10          # Raken takes at most this many projectUuids in one /budgets call
BUDGETS_FAILED_MESSAGE = "Raken budgets could not be read just now."
BUDGETS_MCP_MESSAGE = ("Raken budgets cannot be read through Raken's MCP; they need its Public "
                       "API.")
# When the kept read cannot be set beside the calendar rows. A fixed sentence about Raken's side.
NOT_SHOWN_MESSAGE = "Raken's numbers could not be shown just now."
# The only sentences a failure may carry to the page: raken.py's fixed messages and this module's.
# A RakenError whose text is not one of these is shown as raken.UNREACHABLE_MESSAGE, so no text
# from a response can ever reach a message (CodeQL py/clear-text-logging-sensitive-data).
_FIXED = (TOO_MANY_MESSAGE, raken.UNREACHABLE_MESSAGE, raken.RATE_LIMITED_MESSAGE, raken.QUOTA_MESSAGE,
          raken.NOT_SAVED_MESSAGE, raken.NOT_CONNECTED_MESSAGE, raken.NOT_SET_UP_MESSAGE,
          raken.BUDGET_MESSAGE)

# A row's Raken state. The page names the same values (js/project-calendar-core.js, P.RAKEN);
# tests/test_project_calendar_core_js.py holds the two sides together.
STATE_NOT_CONNECTED = raken.STATE_NOT_CONNECTED     # also: not set up on this server
STATE_EXPIRED = raken.STATE_EXPIRED
STATE_NOT_PROVISIONED = raken.STATE_NOT_PROVISIONED
STATE_UNREACHABLE = "unreachable"                     # also: rate limited, daily quota used up
STATE_NOT_REFRESHED = "not_refreshed"                 # connected, never read yet
STATE_LINKED = "linked"
STATE_NOT_LINKED = "not_linked"
ROW_STATES = (STATE_NOT_CONNECTED, STATE_EXPIRED, STATE_NOT_PROVISIONED, STATE_UNREACHABLE,
              STATE_NOT_REFRESHED, STATE_LINKED, STATE_NOT_LINKED)
# The response's own Raken state: the connection's, or this when the numbers are there to show.
STATE_CONNECTED = raken.STATE_CONNECTED

STATUS_BEHIND = "behind"
STATUS_OVER_BUDGET = "over_budget"
STATUS_ON_PLAN = "on_plan"
STATUS_NOT_LINKED = "not_linked"
STATUSES = (STATUS_BEHIND, STATUS_OVER_BUDGET, STATUS_ON_PLAN, STATUS_NOT_LINKED)

# A linked row's Budget pair (#783, #1165): shown (Raken's Budgeted hours); none (Raken has no
# budget for the job); not read (Raken's budget was not read).
BUDGET_SHOWN = pva_allowance.SHOWN
BUDGET_NONE = pva_allowance.NONE
BUDGET_NOT_READ = pva_allowance.NOT_READ
BUDGET_STATES = (BUDGET_SHOWN, BUDGET_NONE, BUDGET_NOT_READ)

# Which way a read reached Raken (#876): its Public API, or its MCP (backend/raken_mcp.py) when the
# Public API does not answer. The page names the same values (js/project-calendar-core.js).
SOURCE_PUBLIC_API = "public_api"
SOURCE_MCP = "mcp"

REASON_NO_JOB_NUMBER = "no_job_number"
REASON_NO_RAKEN_PROJECT = "no_raken_project"
REASON_DUPLICATE = "duplicate"

_DAY = _dt.timedelta(days=1)

# Replaced by tests.
def now_utc() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


# ─── reading Raken ────────────────────────────────────────────────────────────
def pieces(first: _dt.date, last: _dt.date) -> List[Tuple[_dt.date, _dt.date]]:
    """Back-to-back inclusive pieces of at most PIECE_DAYS days covering [first, last]."""
    out = []
    cur = first
    while cur <= last:
        end = min(cur + _dt.timedelta(days=PIECE_DAYS - 1), last)
        out.append((cur, end))
        cur = end + _DAY
    return out


def _text(v: Any) -> Optional[str]:
    s = str(v).strip() if isinstance(v, (str, int, float)) else ""
    return s or None


def _number(v: Any) -> Optional[float]:
    """A finite number, or None. NaN and Infinity (JSON's literals, the strings, an overflowing
    "1e999") are no figure: JSON cannot carry them, and the kept file would keep them."""
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return None
    try:
        n = float(v.strip() if isinstance(v, str) else v)
    except (ValueError, OverflowError):
        return None
    return n if math.isfinite(n) else None


def _hours(c: Dict[str, Any]) -> float:
    total = _number(c.get("totalHours"))
    if total is not None:
        return max(total, 0.0)
    entries = c.get("timeEntries")
    s = 0.0
    for e in entries if isinstance(entries, list) else []:
        h = _number(e.get("hours")) if isinstance(e, dict) else None
        if h is not None and h > 0:
            s += h
    return s


def _uuid_of(obj: Any) -> Optional[str]:
    return _text(obj.get("uuid")) if isinstance(obj, dict) else None


def _list(source: str, what: str, params: Dict[str, Any],
          stop_at_calls: int) -> List[Dict[str, Any]]:
    """Every item of one listing through the source: the Public API's path, or the MCP's read
    tool of the same name and arguments (the envelope and the records are the same)."""
    if source == SOURCE_MCP:
        tool = {"projects": "list_projects", "time_cards": "list_time_cards"}[what]
        return raken_mcp.list_all(tool, params, stop_at_calls=stop_at_calls, whole=True)
    path = {"projects": "/projects", "time_cards": "/timeCards"}[what]
    return raken.list_all(path, params, stop_at_calls=stop_at_calls, whole=True)


def _calls_made(source: str) -> int:
    return raken_mcp.calls_made() if source == SOURCE_MCP else raken.calls_made()


def read_projects(stop_at_calls: int, source: str = SOURCE_PUBLIC_API) -> List[Dict[str, Any]]:
    out = []
    for p in _list(source, "projects", {"statuses": ["ACTIVE", "INACTIVE"]}, stop_at_calls):
        uuid = _text(p.get("uuid"))
        if uuid:
            out.append({"uuid": uuid, "name": _text(p.get("name")),
                        "number": _text(p.get("number"))})
    return out


def _card_record(c: Dict[str, Any]) -> Optional[List[Any]]:
    """A time card as the kept read holds it (#929): [project uuid, day, worker uuid or None,
    hours]. None for a card that adds nothing: deleted, or with no project, no readable day or no
    hours. An edited card that adds nothing any more must replace its old record by nothing."""
    if c.get("deletedAt"):
        return None
    proj = _uuid_of(c.get("project"))
    day = str(c.get("date") or "")[:10]
    try:
        _dt.date.fromisoformat(day)
    except ValueError:
        return None
    hours = _hours(c)
    if not proj or hours <= 0:
        return None
    return [proj, day, _uuid_of(c.get("worker")), hours]


def read_time_cards(first: _dt.date, last: _dt.date, stop_at_calls: int,
                    source: str = SOURCE_PUBLIC_API) -> Dict[str, List[Any]]:
    """{card uuid: _card_record()} for the cards dated [first, last], read in date pieces. A card
    with no uuid is left out: a later changed read could never replace or remove it."""
    lo, hi = first.isoformat(), last.isoformat()
    cards: Dict[str, List[Any]] = {}
    for a, b in pieces(first, last):
        for c in _list(source, "time_cards", {"fromDate": a.isoformat(), "toDate": b.isoformat()},
                       stop_at_calls):
            cid, rec = _text(c.get("uuid")), _card_record(c)
            # A card a piece's edge returned twice is kept once, by its uuid.
            if cid and rec is not None and lo <= rec[1] <= hi:
                cards[cid] = rec
    return cards


def days_from_cards(cards: Dict[str, List[Any]], first: _dt.date,
                    last: _dt.date) -> Dict[str, Dict[str, Dict[str, Any]]]:
    """{project uuid: {day: {"h": hours, "w": [worker uuids]}}} for [first, last], the shape
    apply() reads, built from the kept cards."""
    lo, hi = first.isoformat(), last.isoformat()
    days: Dict[str, Dict[str, Dict[str, Any]]] = {}
    workers: Dict[Tuple[str, str], Set[str]] = {}
    for rec in cards.values():
        proj, day, who, hours = rec
        if not (lo <= day <= hi):
            continue
        slot = days.setdefault(proj, {}).setdefault(day, {"h": 0.0, "w": []})
        slot["h"] += hours
        if who:
            workers.setdefault((proj, day), set()).add(who)
    for (proj, day), ws in workers.items():
        days[proj][day]["w"] = sorted(ws)
    for per_day in days.values():
        for slot in per_day.values():
            slot["h"] = round(slot["h"], 2)
    return days


# ─── changed-only reads (#929) ────────────────────────────────────────────────
# After one full read, a refresh asks Raken only for the time cards changed, then those deleted,
# since the last read (the checkpoint, "changed_through", UTC), and merges them into the kept cards
# by uuid. A full read (date pieces, as before) still happens when the kept read has no cards (none
# yet, or a version 1 file, or read through another source or sign-in: read_and_keep), when the
# window since the checkpoint would pass Raken's 31-day cap, on the Sunday 7:30 AM run, which heals
# anything a changed read could have missed, and once the last full read is FULL_EVERY old, so a
# Sunday run that was skipped or failed is made up by the next read instead of a week later.
READ_FULL = "full"
READ_EARLIER = "earlier"            # the earlier dates a widened span needs, then a changed read
READ_CHANGED = "changed"
# A changed read starts this long before the checkpoint, so a card saved at the very moment of the
# last read is not missed.
CHANGED_OVERLAP = _dt.timedelta(minutes=10)
CHANGED_MAX = _dt.timedelta(days=31)  # Raken's cap on changedSince/changedUntil and deletedFrom/To
FULL_EVERY = _dt.timedelta(days=7)    # the oldest the last full read may be before the next is full
_RAKEN_TIME = "%Y-%m-%dT%H:%M:%SZ"


def _raken_time(at: _dt.datetime) -> str:
    return at.astimezone(_dt.timezone.utc).strftime(_RAKEN_TIME)


def _from_raken_time(s: Any) -> Optional[_dt.datetime]:
    try:
        return _dt.datetime.strptime(str(s), _RAKEN_TIME).replace(tzinfo=_dt.timezone.utc)
    except ValueError:
        return None


def _full_read_checkpoint(last: _dt.date, now: _dt.datetime,
                          trusted: Optional[_dt.datetime]) -> _dt.datetime:
    """Where the changed reads after a full read start: the first moment of the day after `last`
    in Central (today, the span ending yesterday), or now if that is earlier. A full read reads
    dates through `last` only, so a card for today entered before it is not in it; starting the
    next changed read at today's first moment reads that card before it enters the span.

    With a `trusted` checkpoint (the last read's, _trusted_checkpoint), no later than that either.
    The cards dated after `last` are carried over unread (_cards_ahead), so an edit or delete made
    to one between the last read and today's first moment, or a card entered ahead in that time,
    would otherwise be in neither read. A changed read over that stretch costs a page or two."""
    after = min(_dt.datetime.combine(last + _DAY, _dt.time(), tzinfo=pc.CENTRAL)
                .astimezone(_dt.timezone.utc), now)
    return after if trusted is None else min(after, trusted)


def _trusted_checkpoint(kept: Dict[str, Any], now: _dt.datetime) -> Optional[_dt.datetime]:
    """The kept read's checkpoint when a changed read could start from it now: the kept read has
    cards, and the window from the checkpoint (less CHANGED_OVERLAP) to now is one Raken answers.
    None otherwise: then nothing says which edits the kept cards have missed."""
    at = _from_raken_time(kept.get("changed_through"))
    if not isinstance(kept.get("cards"), dict) or at is None:
        return None
    return at if _dt.timedelta(0) <= now - (at - CHANGED_OVERLAP) <= CHANGED_MAX else None


def _read_changed(cards: Dict[str, List[Any]], since: _dt.datetime, until: _dt.datetime,
                  stop_at_calls: int, source: str) -> None:
    """Merge into `cards` what changed in Raken over [since, until): every changed card replaces
    its record (or removes it, when it adds nothing now or carries deletedAt), then every card the
    deleted pass names is removed. No fromDate/toDate: Raken would read those instead."""
    window = {"changedSince": _raken_time(since), "changedUntil": _raken_time(until)}
    for c in _list(source, "time_cards", window, stop_at_calls):
        cid = _text(c.get("uuid"))
        if cid:
            rec = _card_record(c)
            if rec is None:
                cards.pop(cid, None)
            else:
                cards[cid] = rec
    deleted = {"deletedFrom": window["changedSince"], "deletedTo": window["changedUntil"]}
    for c in _list(source, "time_cards", deleted, stop_at_calls):
        cid = _text(c.get("uuid"))
        if cid:
            cards.pop(cid, None)


def _kept_record(v: Any) -> bool:
    """A kept card record of _card_record()'s shape; anything else in the file is passed over."""
    return (isinstance(v, list) and len(v) == 4 and isinstance(v[0], str) and isinstance(v[1], str)
            and (v[2] is None or isinstance(v[2], str)) and isinstance(v[3], (int, float))
            and not isinstance(v[3], bool) and math.isfinite(v[3]))


def _cards_ahead(old: Any, last: _dt.date) -> Dict[str, List[Any]]:
    """The kept cards dated after `last` (today or later, entered ahead), which a full read
    carries over while the kept checkpoint is trusted. It reads dates through `last` only, so a
    card entered ahead is not in it, and a changed read returns it only if it changes again:
    dropped, it would stay missing until a later full read covered its day, up to a week. Its
    checkpoint then starts no later than the kept one (_full_read_checkpoint), so an edit to a
    carried card is never lost between the two reads."""
    if not isinstance(old, dict):
        return {}
    hi = last.isoformat()
    return {k: v for k, v in old.items() if _kept_record(v) and v[1] > hi}


def read_cards(kept: Dict[str, Any], first: _dt.date, last: _dt.date, stop_at_calls: int,
               source: str, full_read: bool = False
               ) -> Tuple[Dict[str, List[Any]], str, str, int, str]:
    """(the cards for the span, the new checkpoint as Raken writes a time, which read ran, how many
    date pieces it read, when the last full read was as Raken writes a time). `kept` is the last
    good read through the same source and sign-in (read_and_keep passes {} otherwise); nothing in
    it is changed, so a read that raises leaves it as it was.
    Cards dated before `first` are dropped; those after `last` (today's or later) are kept for the
    day they come into the span, since a changed read will not return them again unless they
    change. A full read keeps them too while the kept checkpoint is trusted (_cards_ahead); with
    none to trust it drops them, since nothing says which edits they missed, and each comes back
    when a full read reaches its day."""
    now = now_utc().replace(microsecond=0)
    old = kept.get("cards")
    trusted = _trusted_checkpoint(kept, now)
    full_at = _from_raken_time(kept.get("full_at"))
    try:
        kept_from: Optional[_dt.date] = _dt.date.fromisoformat(str(kept.get("read_from")))
    except ValueError:
        kept_from = None
    # The Sunday run's full read can be missed (a press already running, Raken failing, the server
    # down), so any read once the last full one is a week old is full itself.
    week_old = full_at is None or not _dt.timedelta(0) <= now - full_at < FULL_EVERY
    if full_read or week_old or trusted is None or kept_from is None:
        ahead = _cards_ahead(old, last) if trusted is not None else {}
        # What the full read returns wins over a carried card of the same uuid: it is newer.
        cards = {**ahead, **read_time_cards(first, last, stop_at_calls, source)}
        return (cards, _raken_time(_full_read_checkpoint(last, now, trusted)), READ_FULL,
                len(pieces(first, last)), _raken_time(now))
    cards = {k: v for k, v in old.items() if _kept_record(v)}
    mode, read = READ_CHANGED, 0
    if first < kept_from:
        cards.update(read_time_cards(first, kept_from - _DAY, stop_at_calls, source))
        mode, read = READ_EARLIER, len(pieces(first, kept_from - _DAY))
    _read_changed(cards, trusted - CHANGED_OVERLAP, now, stop_at_calls, source)
    lo = first.isoformat()
    return ({k: v for k, v in cards.items() if v[1] >= lo}, _raken_time(now), mode, read,
            _raken_time(full_at))


# A Raken uuid: the only shape asked for by itself, since it goes in GET /projects/{uuid}'s path.
_UUID_SHAPE = re.compile(r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")


def _get_project(source: str, uuid: str) -> Any:
    """One project by its uuid through the source: GET /projects/{uuid}, or the MCP's
    get_project."""
    if source == SOURCE_MCP:
        return raken_mcp.call_tool("get_project", {"projectUuid": uuid})
    return raken.get("/projects/" + uuid)


def _project_record(body: Any, uuid: str, named_on: str) -> Optional[Dict[str, Any]]:
    """{uuid, name, number, named_on} from a single-project answer (the project itself, or under
    "project", "data" or "result"), or None unless it is the project asked for (its own uuid says
    so) and it has a number: anything else could never link, and kept as named it would never be
    asked for again."""
    p = body
    if isinstance(p, dict) and not p.get("uuid"):
        p = next((p[k] for k in ("project", "data", "result") if isinstance(p.get(k), dict)), p)
    if not isinstance(p, dict) or (_text(p.get("uuid")) or "").lower() != uuid.lower():
        return None
    number = _text(p.get("number"))
    if not job_number(number):
        return None
    return {"uuid": uuid, "name": _text(p.get("name")), "number": number, "named_on": named_on}


def _young(rec: Dict[str, Any], today: _dt.date) -> bool:
    """A kept name named less than RESOLVED_MAX_AGE_DAYS ago (one with no date is not)."""
    try:
        named = _dt.date.fromisoformat(str(rec.get("named_on")))
    except ValueError:
        return False
    return 0 <= (today - named).days < RESOLVED_MAX_AGE_DAYS


def name_unlisted(projects: List[Dict[str, Any]], days: Dict[str, Any], source: str,
                  stop_at_calls: int, known: Iterable[Any] = ()) -> List[Dict[str, Any]]:
    """The projects the time cards name that `projects` (the listing) left out, each named by the
    kept read (`known`, the last read's "resolved") while that name is under RESOLVED_MAX_AGE_DAYS
    old, or else by GET /projects/{uuid}: one call at a time, in uuid order, no call once
    calls_made() reaches `stop_at_calls`. Each answer replaces the kept name; one that is not the
    project asked for, or has no number, leaves it unnamed (so the next read asks again). A lookup
    that fails (not found, an error, the budget used up) keeps a week-old name as it was, else the
    project stays unnamed (left out here) and is asked for again on every read: one call each, no
    more. A 429, an expired sign-in, an API not turned on or anything that is not a RakenError
    stops the asking. Never raises: the time cards already read are kept either way."""
    today = now_utc().astimezone(pc.CENTRAL).date()
    named_on = today.isoformat()
    listed = {p["uuid"] for p in projects}
    kept = {p["uuid"]: p for p in known
            if isinstance(p, dict) and isinstance(p.get("uuid"), str)}
    missing = sorted(u for u in days if u not in listed and _UUID_SHAPE.fullmatch(u))
    out = [kept[u] for u in missing if u in kept and _young(kept[u], today)]
    asked = unnamed = 0
    stopped = False
    for uuid in (u for u in missing if not (u in kept and _young(kept[u], today))):
        rec: Optional[Dict[str, Any]] = None
        answered = False
        if not stopped and _calls_made(source) >= stop_at_calls:
            stopped = True
            log.warning("raken actuals: the call budget was used up before every project was named")
        if not stopped:
            asked += 1
            try:
                rec = _project_record(_get_project(source, uuid), uuid, named_on)
                answered = True
            except raken.RakenError as exc:
                if exc.status == 429 or isinstance(exc, (raken.SignInExpired, raken.NotProvisioned)):
                    stopped = True
                    log.warning("raken actuals: naming projects stopped, Raken refused a lookup")
            except Exception as exc:  # noqa: BLE001 - never fail the read over a name
                stopped = True
                log.warning("raken actuals: naming projects stopped (%s)", type(exc).__name__)
        if rec is None and not answered:
            rec = kept.get(uuid)
        if rec is None:
            unnamed += 1
        else:
            out.append(rec)
    if missing:
        log.info("raken actuals: %d projects the listing left out: %d asked for, %d unnamed",
                 len(missing), asked, unnamed)
    return sorted(out, key=lambda r: r["uuid"])


def span(listed: Iterable[Dict[str, Any]], today: _dt.date,
         keep_last: bool = False) -> Tuple[_dt.date, _dt.date]:
    """The days the refresh reads: from the earliest listed Start (no further back than
    READ_BACK_DAYS), or RECENT_DAYS back if that is earlier, through yesterday. With `keep_last`
    (the calendar could not be read, so `listed` says nothing), from no later than the kept read's
    first day either."""
    floor = today - _dt.timedelta(days=READ_BACK_DAYS)
    first = today - _dt.timedelta(days=RECENT_DAYS)
    starts = [p.get("start") for p in listed]
    if keep_last:
        starts.append((load().get("result") or {}).get("read_from"))
    for s in starts:
        try:
            first = min(first, _dt.date.fromisoformat(str(s)))
        except ValueError:
            continue
    return max(first, floor), today - _DAY


# ─── the kept result ──────────────────────────────────────────────────────────
_LOCK = threading.Lock()
_MEMO: Dict[str, Any] = {"loaded": False, "store": {}}


def _central_stamp() -> str:
    return now_utc().astimezone(pc.CENTRAL).replace(microsecond=0).isoformat()


def load() -> Dict[str, Any]:
    """{"result": {...} or None, "failure": {...} or None, "public_api_off": bool, "foremen":
    {...} or None, "foremen_failure": {...} or None}: memory first, else the file. public_api_off:
    the last time the Public API was asked, Raken answered that it is not turned on (#876), so the
    MCP is what is read. foremen and foremen_failure: the Foremen figures' own longer read (#951,
    read_and_keep), kept apart from Plan vs Actual's."""
    with _LOCK:
        if _MEMO["loaded"]:
            return dict(_MEMO["store"])
    try:
        data = json.loads(STORE_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    except (OSError, ValueError) as exc:
        log.warning("raken actuals: the kept result is unreadable (%s)", type(exc).__name__)
        data = {}
    store = {"result": data.get("result") if isinstance(data, dict) else None,
             "failure": data.get("failure") if isinstance(data, dict) else None,
             "public_api_off": isinstance(data, dict) and data.get("public_api_off") is True,
             "foremen": data.get("foremen") if isinstance(data, dict) else None,
             "foremen_failure": data.get("foremen_failure") if isinstance(data, dict) else None}
    for k in ("result", "failure", "foremen", "foremen_failure"):
        if not isinstance(store[k], dict):
            store[k] = None
    with _LOCK:
        # A save that landed while the file was being read is newer than what was read: keep it.
        if not _MEMO["loaded"]:
            _MEMO["loaded"], _MEMO["store"] = True, store
        return dict(_MEMO["store"])


def _save(store: Dict[str, Any]) -> None:
    """Keep it in memory, then on the volume. A volume that cannot be written is logged; the
    result still serves until a restart."""
    with _LOCK:
        _MEMO["loaded"], _MEMO["store"] = True, dict(store)
    try:
        # Version 2 (#929): the result holds each card and the changed-read checkpoint. A
        # version 1 result has neither, so its next refresh is a full read.
        write_json(STORE_FILE, {"version": 2, **store})
    except OSError as exc:
        log.warning("raken actuals: the result could not be saved (%s)", type(exc).__name__)


def read_and_keep(first: _dt.date, last: _dt.date, full_read: bool = False,
                  foremen_from: Optional[_dt.date] = None,
                  budget_numbers: Iterable[Any] = (),
                  daily_budget_numbers: Iterable[Any] = ()) -> bool:
    """Read Raken over [first, last] and keep the result, or keep why it failed. True when a good
    read was kept (a snapshot may follow, #784), False when the last good read stays. Never
    raises. `full_read`: read every date of the span, never only what changed (read_cards); the
    Sunday 7:30 AM run asks for it, a "Refresh now" never does. `budget_numbers`: the Job numbers
    whose budgets are read last (_read_budgets_and_keep), which never fails the refresh;
    `daily_budget_numbers`: those read only once a Central day (the Foremen-only jobs, #1166).

    `foremen_from` (#951): the earliest Start of this year's finished jobs, for the Foremen
    figures. When it is before `first`, [foremen_from, last] is read AFTER a good read of
    [first, last], apart from it, on the same source and the same CALL_CAP (_read_foremen_and_keep):
    when that read fails, runs past the cap or the day's call budget, Plan vs Actual's read stands,
    its answer is still True, and the Foremen figures keep their last good read. Plan vs Actual's
    own figures never read the dates before `first` (decision 12 on #946).

    The source (#876): the Public API when it is signed in and answers; Raken's MCP when the Public
    API is not signed in, or gives no answer (not turned on, its sign-in expired, unreachable or an
    error; never a 429) and the MCP is signed in."""
    before = {SOURCE_PUBLIC_API: raken.calls_made(), SOURCE_MCP: raken_mcp.calls_made()}
    # Taken before anything is read, so a Connect Raken during the read marks it as the old
    # sign-in's, and the read after it starts again.
    signins = {SOURCE_PUBLIC_API: raken.signin_id(), SOURCE_MCP: raken_mcp.signin_id()}
    store = load()
    source = SOURCE_PUBLIC_API
    try:
        source, projects, stop_at = _projects_from_first_source(store)
        producer = "%s:%s" % (source, signins[source] or "")
        kept = store.get("result") or {}
        if kept.get("producer") != producer:
            # The kept cards, checkpoint and names were read through the other source or another
            # sign-in, perhaps another Raken account (Disconnect Raken's warning, #927, tells an
            # admin to connect as one): a changed read on top of them would mix two accounts'
            # time cards. Start again with a full read, and name nothing from them.
            kept = {}
        cards, changed_through, mode, read, full_at = read_cards(kept, first, last, stop_at,
                                                                 source, full_read)
        days = days_from_cards(cards, first, last)
        resolved = name_unlisted(projects, days, source, stop_at, kept.get("resolved") or [])
    except raken.SignInExpired as exc:
        # raken.py has marked the stored sign-in expired; the page reads that from the file. The
        # failure is recorded all the same, so the next press waits out the cooldown (#928), but
        # apply() never shows it: it would outlive a new Connect Raken. The last numbers stay.
        # What the Public API answered is kept, so connection() knows which sign-in is in use.
        _fail(store, STATE_EXPIRED, exc.message)     # whose sign-in: the Public API's or the MCP's
        log.warning("raken actuals: refresh stopped, the sign-in has expired")
        return False
    except raken.NotProvisioned:
        _fail(store, STATE_NOT_PROVISIONED, raken.NOT_PROVISIONED_MESSAGE)
        log.warning("raken actuals: refresh stopped, Raken's Public API is not on for the account")
        return False
    except raken.ListingTooLong:
        _fail(store, STATE_UNREACHABLE, TOO_MANY_MESSAGE)
        log.warning("raken actuals: refresh stopped at the cap of %d calls or the page cap, "
                    "after %d calls", CALL_CAP, _spent(before))
        return False
    except raken.RakenError as exc:
        # exc.message is one of raken.py's fixed sentences, never text from a response.
        msg = exc.message if exc.message in _FIXED else raken.UNREACHABLE_MESSAGE
        _fail(store, STATE_UNREACHABLE, msg)
        log.warning("raken actuals: refresh failed after %d calls", _spent(before))
        return False
    except Exception as exc:  # noqa: BLE001 - a refresh must never 500 the page
        _fail(store, STATE_UNREACHABLE, raken.UNREACHABLE_MESSAGE)
        log.warning("raken actuals: refresh failed (%s)", type(exc).__name__)
        return False
    result = {"as_of": _central_stamp(), "read_from": first.isoformat(),
              "through": last.isoformat(), "projects": projects + [_public(r) for r in resolved],
              "resolved": resolved, "days": days, "source": source,
              "cards": cards, "changed_through": changed_through, "full_at": full_at,
              "producer": producer, "budgets": kept.get("budgets")}
    store = dict(store, result=result, failure=None,
                 public_api_off=bool(store.get("public_api_off")))
    _save(store)
    # The read that ran, and counts of date pieces and calls only: nothing derived from the
    # response is logged. A changed read reads no date pieces.
    log.info("raken actuals: %s refresh through %s read %d pieces in %d calls", mode,
             "the MCP" if source == SOURCE_MCP else "the Public API", read, _spent(before))
    if foremen_from is not None and foremen_from < first:
        _read_foremen_and_keep(store, foremen_from, last, source, projects, stop_at, full_read,
                               producer, resolved)
    elif foremen_from is not None and store.get("foremen_failure"):
        # Plan vs Actual's own read reaches every Foremen job's Start now: an old failure of the
        # longer read says nothing about the figures shown. (With no Foremen jobs known, as when
        # the calendar could not be read, the longer read is kept as it is.)
        _save(dict(store, foremen_failure=None))
    _read_budgets_and_keep(budget_numbers, daily_budget_numbers, source, stop_at)
    return True


# ─── budgets (#1165) ──────────────────────────────────────────────────────────
def _names(store: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The Raken projects the kept reads name: Plan vs Actual's, then any only the Foremen figures'
    longer read named."""
    result = store.get("result") if isinstance(store.get("result"), dict) else {}
    longer = store.get("foremen") if isinstance(store.get("foremen"), dict) else {}
    names = {p["uuid"]: p for p in (result.get("projects") or [])
             if isinstance(p, dict) and p.get("uuid")}
    for p in longer.get("resolved") or []:
        if isinstance(p, dict) and p.get("uuid"):
            names.setdefault(p["uuid"], _public(p))
    return list(names.values())


def _kept_budgets(result: Any) -> Dict[str, Any]:
    b = result.get("budgets") if isinstance(result, dict) else None
    b = b if isinstance(b, dict) else {}
    projects = b.get("projects") if isinstance(b.get("projects"), dict) else {}
    return {"projects": {u: v for u, v in projects.items() if isinstance(v, dict)},
            "at": b.get("at"), "failure": b.get("failure")}


def _cost_code_hours(entry: Dict[str, Any]) -> Optional[float]:
    """One /budgets entry's budgeted hours, or None when they cannot be read. An explicit null is
    a cost code with no hours (materials only)."""
    if "budgetedHours" in entry and entry["budgetedHours"] is None:
        return 0.0
    n = _number(entry.get("budgetedHours"))
    return n if n is not None and n >= 0 else None


def parse_budgets(entries: List[Dict[str, Any]], asked: List[str]
                  ) -> Tuple[Dict[str, Dict[str, Any]], bool]:
    """({project uuid: {"h": every cost code's hours added up, or None for no budget, "codes": how
    many}}, whether any could not be read) for the `asked` projects. A project with no entry has
    no budget; one with any unreadable entry is left out, never a partial total. Entries for
    projects not asked are ignored. Entries with none readable at all raise: the shape changed."""
    by_low = {u.lower(): u for u in asked}
    sums: Dict[str, List[float]] = {}
    bad: Set[str] = set()
    for e in entries:
        uuid = by_low.get((_text(e.get("projectUuid")) or "").lower())
        if uuid is None:
            continue
        hours = _cost_code_hours(e)
        if hours is None:
            bad.add(uuid)
        else:
            sums.setdefault(uuid, []).append(hours)
    if entries and not sums:
        raise raken.RakenError(BUDGETS_FAILED_MESSAGE)
    out = {}
    for uuid in asked:
        if uuid in bad:
            continue
        hours = sums.get(uuid)
        total = round(sum(hours or []), 2)
        out[uuid] = {"h": total if total > 0 else None, "codes": len(hours or [])}
    return out, len(out) < len(asked)


def _read_budgets_and_keep(numbers: Iterable[Any], daily: Iterable[Any], source: str,
                           stop_at: int) -> None:
    """Read the budgets of the projects `numbers` and `daily` link to and keep them beside the read
    just kept. A project linked only by `daily` is not asked again once it has been read on this
    Central day: its kept budget carries forward. A failure keeps the budgets already known and
    says why. Never raises."""
    try:
        store = load()
        result = store.get("result")
        if not isinstance(result, dict):
            return
        index = _by_number(_names(store))

        def linked(some: Iterable[Any]) -> Set[str]:
            found = (index.get(job_number(n)) or [] for n in some if job_number(n))
            return {f[0]["uuid"] for f in found if len(f) == 1}

        budgets = _kept_budgets(result)
        today = now_utc().astimezone(pc.CENTRAL).date().isoformat()
        asked = linked(numbers) | {u for u in linked(daily)
                                   if (budgets["projects"].get(u) or {}).get("on") != today}
        if not asked:
            return
        failure = None
        answered = 0
        if source == SOURCE_MCP:
            failure = BUDGETS_MCP_MESSAGE
        else:
            ordered = sorted(asked)
            for i in range(0, len(ordered), BUDGET_GROUP):
                group = ordered[i:i + BUDGET_GROUP]
                try:
                    entries = raken.list_all("/budgets", {"projectUuids": group},
                                             stop_at_calls=stop_at, whole=True)
                    got, partial = parse_budgets(entries, group)
                except Exception as exc:  # noqa: BLE001 - the time cards read stands
                    log.warning("raken actuals: the budget read stopped (%s)", type(exc).__name__)
                    failure = BUDGETS_FAILED_MESSAGE
                    break
                budgets["projects"].update({u: dict(v, on=today) for u, v in got.items()})
                answered += len(got)
                if partial:
                    failure = BUDGETS_FAILED_MESSAGE
        budgets["failure"] = failure
        if failure is None:
            budgets["at"] = _central_stamp()
        _save(dict(store, result=dict(result, budgets=budgets)))
        log.info("raken actuals: budgets: asked for %d project(s), %d answered", len(asked),
                 answered)
    except Exception as exc:  # noqa: BLE001 - budgets never fail a refresh
        log.warning("raken actuals: the budgets were not kept (%s)", type(exc).__name__)


def budget_lookup() -> Callable[[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """A function giving a row's budget from the kept read, never a call to Raken: {"state",
    "budgeted_hours", "source"} for a row the one link rule links, else None (a job Not linked,
    or nothing to show, has no budget)."""
    store = load() if connection()[0] == STATE_CONNECTED else {}
    result = store.get("result")
    index = _by_number(_names(store)) if isinstance(result, dict) else {}
    projects = _kept_budgets(result)["projects"]

    def look(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        linked = _link(row, index)[2]
        if linked is None:
            return None
        entry = projects.get(linked[0]["uuid"])
        hours = _number(entry.get("h")) if entry is not None else None
        if entry is None:
            state = BUDGET_NOT_READ
        else:
            state = BUDGET_SHOWN if hours is not None and hours > 0 else BUDGET_NONE
        shown = state == BUDGET_SHOWN
        return {"state": state, "budgeted_hours": hours if shown else None,
                "source": pva_allowance.SOURCE_RAKEN if shown else None}

    return look


# ─── the Foremen figures' longer read (#951) ──────────────────────────────────
# The Foremen figures cover every job finished this year, back to its own Start (decision 1 on
# #946), so they need dates before Plan vs Actual's span. They have a read of their own, kept apart
# ("foremen") from Plan vs Actual's ("result"), over [the earliest such Start, yesterday], with its
# own cards, checkpoint and full read, and a failure of its own ("foremen_failure"). Reading it
# can never fail Plan vs Actual's refresh nor move a Plan vs Actual figure (decisions 12 and 16 on
# #946), and a failed day keeps the last good read whole, whatever day Plan vs Actual's own span
# starts on. It runs after Plan vs Actual's read, on the same source, inside the same CALL_CAP and
# daily call budget, with the same changed-only read (read_cards).


def _read_foremen_and_keep(store: Dict[str, Any], first: _dt.date, last: _dt.date, source: str,
                           projects: List[Dict[str, Any]], stop_at: int, full_read: bool,
                           producer: str, known: Iterable[Dict[str, Any]]) -> None:
    """Read [first, last] for the Foremen figures and keep it as "foremen" beside Plan vs Actual's
    read (which `store` already holds), or keep why it failed as "foremen_failure", the last good
    "foremen" staying. The projects the cards name that the listing left out are named as
    read_and_keep names them, Plan vs Actual's names (`known`) reused. Never raises."""
    kept = store.get("foremen") if isinstance(store.get("foremen"), dict) else {}
    if kept.get("producer") != producer:
        kept = {}
    before = {SOURCE_PUBLIC_API: raken.calls_made(), SOURCE_MCP: raken_mcp.calls_made()}
    try:
        cards, changed_through, mode, read, full_at = read_cards(kept, first, last, stop_at,
                                                                 source, full_read)
        days = days_from_cards(cards, first, last)
        resolved = name_unlisted(projects, days, source, stop_at,
                                 list(kept.get("resolved") or []) + list(known))
    except raken.ListingTooLong:
        message = TOO_MANY_MESSAGE
    except raken.RakenError as exc:
        # exc.message is one of raken.py's fixed sentences, never text from a response.
        message = exc.message if exc.message in _FIXED else raken.UNREACHABLE_MESSAGE
    except Exception as exc:  # noqa: BLE001 - Plan vs Actual's read must stand
        log.warning("raken actuals: the Foremen read failed (%s)", type(exc).__name__)
        message = raken.UNREACHABLE_MESSAGE
    else:
        foremen = {"as_of": _central_stamp(), "read_from": first.isoformat(),
                   "through": last.isoformat(), "days": days, "resolved": resolved,
                   "cards": cards, "changed_through": changed_through, "full_at": full_at,
                   "producer": producer}
        _save(dict(store, foremen=foremen, foremen_failure=None))
        log.info("raken actuals: %s Foremen read read %d pieces in %d calls", mode, read,
                 _spent(before))
        return
    _save(dict(store, foremen_failure={"message": message, "at": _central_stamp()}))
    log.warning("raken actuals: the Foremen read stopped after %d calls; Plan vs Actual's read "
                "stands", _spent(before))


def _spent(before: Dict[str, int]) -> int:
    return sum(_calls_made(s) - n for s, n in before.items())


def _public_signed_in() -> bool:
    return raken.is_configured() and raken.signin_state() == raken.STATE_CONNECTED


def _mcp_signed_in() -> bool:
    return raken_mcp.is_configured() and raken_mcp.signin_state() == raken_mcp.STATE_CONNECTED


def _no_answer(exc: raken.RakenError) -> bool:
    """The Public API gave no answer to read: Raken has not turned it on, its sign-in expired, or
    it could not be reached or answered with an error. Never a 429 (the rate limit and the daily
    quota are the whole company's, so the MCP must not be asked instead) nor a listing too long."""
    if isinstance(exc, (raken.NotProvisioned, raken.SignInExpired)):
        return True
    return (not isinstance(exc, raken.ListingTooLong) and exc.status != 429
            and exc.message == raken.UNREACHABLE_MESSAGE)


def _projects_from_first_source(store: Dict[str, Any]) -> Tuple[str, List[Dict[str, Any]], int]:
    """(the source, its Raken projects, the call count its refresh stops at). The Public API first
    when it is signed in; when it gives no answer (_no_answer), the MCP is read instead if it is
    signed in. Otherwise the refusal stands. Notes in `store["public_api_off"]` whether Raken
    answered that its Public API is not turned on, for connection()."""
    if _public_signed_in() or not _mcp_signed_in():
        stop_at = raken.calls_made() + CALL_CAP
        try:
            projects = read_projects(stop_at, SOURCE_PUBLIC_API)
            store["public_api_off"] = False
            return SOURCE_PUBLIC_API, projects, stop_at
        except raken.RakenError as exc:
            if isinstance(exc, raken.NotProvisioned):
                store["public_api_off"] = True
                if raken_mcp.is_configured() and raken_mcp.signin_state() == STATE_EXPIRED:
                    # Nothing can be read, and the reason to show is the MCP's: an admin must
                    # Connect Raken again (connection()), not that Raken must turn the API on.
                    raise raken_mcp.McpSignInExpired() from None
            if not _no_answer(exc) or not _mcp_signed_in():
                raise
            log.info("raken actuals: the Public API did not answer; reading through Raken's MCP")
    stop_at = raken_mcp.calls_made() + CALL_CAP
    return SOURCE_MCP, read_projects(stop_at, SOURCE_MCP), stop_at


def fresh(after_failure: bool = True) -> bool:
    """True when the kept read is a good one taken less than REFRESH_COOLDOWN_S ago, so a refresh
    now would spend Raken's shared allowance to read the same numbers again. A failed read holds a
    refresh for the same REFRESH_COOLDOWN_S from when it failed (#928), since it spent the
    allowance too, unless `after_failure` is False: the 7:30 AM run's
    (plan_vs_actual.refresh_for_daily_run), which a press that failed just before must not cancel.

    An expired sign-in holds only while connection() still says so. Once an admin connects again,
    the press right after is the one that has to read, and the page would give no reason for the
    wait (apply() never shows an expired failure). While connection() says expired, the hold still
    matters when the Public API was last found off: can_refresh() lets a press ask it again."""
    store = load()
    failure = store.get("failure")
    if failure:
        if failure.get("state") == STATE_EXPIRED and connection()[0] == STATE_CONNECTED:
            return False
        return after_failure and _within_cooldown(failure.get("at"))
    result = store.get("result")
    if not isinstance(result, dict):
        return False
    return _within_cooldown(result.get("as_of"))


def _within_cooldown(stamp: Any) -> bool:
    """True when `stamp` (an ISO time with its offset) is less than REFRESH_COOLDOWN_S ago."""
    try:
        at = _dt.datetime.fromisoformat(str(stamp))
    except ValueError:
        return False
    if at.tzinfo is None:
        return False
    return 0 <= (now_utc() - at).total_seconds() < REFRESH_COOLDOWN_S


def last_read() -> Optional[Dict[str, Any]]:
    """When Raken was last read well, in Central, and through which source; None before the
    first good read. From the kept read: never a call to Raken."""
    result = load().get("result")
    if not isinstance(result, dict) or not result.get("as_of"):
        return None
    return {"as_of": result.get("as_of"), "source": result.get("source") or SOURCE_PUBLIC_API}


def _fail(store: Dict[str, Any], state: str, message: str) -> None:
    _save(dict(store, result=store.get("result"),
               failure={"state": state, "message": message, "at": _central_stamp()},
               public_api_off=bool(store.get("public_api_off"))))


def reset_for_tests() -> None:
    """Forget what is held in memory, as a restart does. The file stays."""
    with _LOCK:
        _MEMO["loaded"], _MEMO["store"] = False, {}


# ─── setting the result beside the plan ───────────────────────────────────────
def connection() -> Tuple[str, Optional[str]]:
    """(state, message) of the sign-ins, from the server's own files: never a call to Raken.
    Connected when either the Public API or the MCP (#876) is signed in; else expired when either
    sign-in has expired; else not connected (or not set up, when neither can be). One exception:
    when Raken last answered that the Public API is not turned on, the MCP is what is read, so an
    expired MCP sign-in is expired for everyone, however signed in the Public API is."""
    public = raken.signin_state() if raken.is_configured() else None
    mcp = raken_mcp.signin_state() if raken_mcp.is_configured() else None
    if mcp == STATE_EXPIRED and public == STATE_CONNECTED and load().get("public_api_off"):
        return STATE_EXPIRED, raken_mcp.EXPIRED_MESSAGE
    if STATE_CONNECTED in (public, mcp):
        return STATE_CONNECTED, None
    if public == STATE_EXPIRED:
        return STATE_EXPIRED, raken.EXPIRED_MESSAGE
    if mcp == STATE_EXPIRED:
        return STATE_EXPIRED, raken_mcp.EXPIRED_MESSAGE
    if public is None and mcp is None:
        return STATE_NOT_CONNECTED, raken.NOT_SET_UP_MESSAGE
    return STATE_NOT_CONNECTED, raken.NOT_CONNECTED_MESSAGE


def can_refresh() -> bool:
    """Whether a refresh may try to read Raken: connected, or the Public API is signed in. The
    second is for connection()'s exception: with the MCP sign-in expired and the Public API last
    found off, the page says expired, but the Public API is still asked, so the page reads it
    on its own once Raken turns it on (#875: nobody has to change anything)."""
    return connection()[0] == STATE_CONNECTED or _public_signed_in()


def _workdays(first: _dt.date, last: _dt.date) -> List[str]:
    out, d = [], first
    while d <= last:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += _DAY
    return out


def _booked(row: Dict[str, Any], lo: _dt.date, hi: _dt.date) -> Set[str]:
    """The row's booked Workdays inside [lo, hi]."""
    out: Set[str] = set()
    for m in list(row.get("mobilizations") or []) + list(row.get("punches") or []):
        try:
            a = max(_dt.date.fromisoformat(m["start"]), lo)
            b = min(_dt.date.fromisoformat(m["last_day"]), hi)
        except (KeyError, TypeError, ValueError):
            continue
        out.update(_workdays(a, b))
    return out


def job_number(n: Any) -> str:
    """A Job number as the link compares it: trimmed and upper-cased, a "G" (Gyp) prefix kept as
    part of the number ("g26.108" is "G26.108", never "26.108"). Blank is no number at all."""
    return n.strip().upper() if isinstance(n, str) else ""


def _by_number(projects: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = {}
    for p in projects:
        n = job_number(p.get("number"))
        if n:
            out.setdefault(n, []).append(p)
    return out


def _public(p: Dict[str, Any]) -> Dict[str, Any]:
    return {"uuid": p.get("uuid"), "name": p.get("name"), "number": p.get("number")}


def last_week(today: _dt.date) -> Tuple[_dt.date, _dt.date]:
    """Last week (#788): the latest Monday to Friday that is over, in Central. Monday to Friday,
    this week is still running, so it is the week before; on Saturday and Sunday this week's
    Monday to Friday is over, so it is this week's (Hanz, Q14: the week is not complete until Friday)."""
    monday = today - _dt.timedelta(days=today.weekday() + (7 if today.weekday() < 5 else 0))
    return monday, monday + _dt.timedelta(days=4)


def _row(row: Dict[str, Any], result: Dict[str, Any], index: Dict[str, List[Dict[str, Any]]],
         lo: _dt.date, hi: _dt.date,
         week: Tuple[_dt.date, _dt.date]) -> Tuple[Dict[str, Any], List[str], Set[str]]:
    """(the row's Raken side, its statuses, the Raken projects it took). `week` is last_week()'s
    Monday and Friday: the side's last_week_hours are every hour its Raken projects' time cards
    put on those five days, booked or not, or None when the read does not cover all five."""
    number, found, linked = _link(row, index)
    if not number:
        return {"state": STATE_NOT_LINKED, "reason": REASON_NO_JOB_NUMBER}, [STATUS_NOT_LINKED], set()
    if linked is None:
        side: Dict[str, Any] = {"state": STATE_NOT_LINKED,
                                "reason": REASON_DUPLICATE if found else REASON_NO_RAKEN_PROJECT}
        if found:
            side["duplicates"] = [_public(p) for p in found]
        return side, [STATUS_NOT_LINKED], {p["uuid"] for p in found}
    uuids = {p["uuid"] for p in linked}
    days = result.get("days") or {}
    hours: Dict[str, float] = {}
    workers: Dict[str, Set[str]] = {}
    lo_s, hi_s = lo.isoformat(), hi.isoformat()
    for u in uuids:
        for day, slot in (days.get(u) or {}).items():
            if not (lo_s <= day <= hi_s) or not isinstance(slot, dict):
                continue
            hours[day] = hours.get(day, 0.0) + float(slot.get("h") or 0)
            workers.setdefault(day, set()).update(slot.get("w") or [])
    booked = _booked(row, lo, hi)
    clocked = sorted(d for d in booked if hours.get(d, 0) > 0)
    avg = (round(sum(len(workers.get(d, ())) for d in clocked) / len(clocked), 1)
           if clocked else None)
    actual = round(sum(hours.values()), 2)
    _fill_days(row, hours, workers, lo_s, hi_s)
    mon, fri = week
    in_week = (round(sum(h for d, h in hours.items() if mon.isoformat() <= d <= fri.isoformat()), 2)
               if lo <= mon and fri <= hi else None)
    side = {"state": STATE_LINKED, "projects": [_public(p) for p in linked],
            "days_booked": len(booked), "days_clocked": len(clocked), "avg_on_site": avg,
            "actual_hours": actual, "last_week_hours": in_week, "through": hi_s}
    side.update(_budget(row, actual, hi_s))
    statuses = []
    if len(clocked) < len(booked):
        statuses.append(STATUS_BEHIND)
    if side["over_under"] is not None and side["over_under"] < 0:
        statuses.append(STATUS_OVER_BUDGET)
    if not statuses and side["budget"] != BUDGET_NOT_READ:
        # A Budget pair not read could be Over budget, so it is not On plan: no chip, and the
        # row's note says the Raken budget was not read.
        statuses.append(STATUS_ON_PLAN)
    side["how_far_off"] = {
        "behind": (_behind_by(row, sorted(booked - set(clocked)), len(booked))
                   if STATUS_BEHIND in statuses else None),
        "over_budget": _over_by(side) if STATUS_OVER_BUDGET in statuses else None}
    return side, statuses, uuids


def _behind_by(row: Dict[str, Any], missed: List[str], booked: int) -> Dict[str, Any]:
    """How far Behind a row is: its `missed` days (booked, nobody clocked in) out of the `booked`
    days the read covered, as a percent, and the hours those days were planned for. Each missed
    day counts at its own plan in the day-by-day (that day's planned crew x the hours a day), never
    at the booked days clocked in; the days are grouped by planned crew for the working. A missed
    day with no Crew size (or none in the day-by-day) adds nothing and is counted apart."""
    plan = {e.get("date"): e for e in row.get("day_by_day") or [] if isinstance(e, dict)}
    groups: Dict[int, Dict[str, Any]] = {}
    no_crew = 0
    for day in missed:
        e = plan.get(day) or {}
        crew, hours = e.get("planned_crew"), _number(e.get("planned_hours"))
        if not isinstance(crew, int) or isinstance(crew, bool) or hours is None:
            no_crew += 1
            continue
        g = groups.setdefault(crew, {"days": 0, "crew": crew, "hours": 0})
        g["days"] += 1
        g["hours"] = round(g["hours"] + hours, 2)
    by_crew = [groups[c] for c in sorted(groups)]
    return {"days_missed": len(missed), "days_booked": booked,
            "percent": round(len(missed) / booked * 100, 2) if booked else None,
            "hours": round(sum(g["hours"] for g in by_crew), 2), "by_crew": by_crew,
            "days_no_crew": no_crew}


def _over_by(side: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """How far Over budget a row is: Projected total hours minus Budgeted hours, in hours and as
    a percent of Budgeted hours. None without both figures."""
    budgeted = _number(side.get("budgeted_hours"))
    projected = _number(side.get("projected_total_hours"))
    if budgeted is None or projected is None:
        return None
    over = projected - budgeted
    return {"budgeted_hours": budgeted, "projected_total_hours": projected,
            "percent": round(over / budgeted * 100, 2) if budgeted > 0 else None,
            "hours": round(over, 2)}


def _fill_days(row: Dict[str, Any], hours: Dict[str, float], workers: Dict[str, Set[str]],
               lo_s: str, hi_s: str) -> None:
    """A linked row's day-by-day (#789), each booked Workday the read covered: the distinct people
    with hours that day (on_site), the hours, and missed when there were none. A day the read did
    not cover (before its first day, or from today on) keeps the plan only."""
    for entry in row.get("day_by_day") or []:
        day = entry.get("date") if isinstance(entry, dict) else None
        if not isinstance(day, str) or not (lo_s <= day <= hi_s) or entry.get("future"):
            continue
        h = round(hours.get(day, 0.0), 2)
        entry.update(on_site=len(workers.get(day, ())) if h > 0 else 0, hours=h, missed=h <= 0)


def _clear_days(row: Dict[str, Any]) -> None:
    """The plan only, on every day: what a row shows with no Raken numbers beside it."""
    for entry in row.get("day_by_day") or []:
        if isinstance(entry, dict):
            entry.update(on_site=None, hours=None, missed=False)


def _link(row: Dict[str, Any], index: Dict[str, List[Dict[str, Any]]]
          ) -> Tuple[str, List[Dict[str, Any]], Optional[List[Dict[str, Any]]]]:
    """(the row's Job number trimmed, the Raken projects carrying it, the Raken projects the row
    links to). The last is None when the row is Not linked: no Job number, no Raken project
    carrying it, or two; else the one found. The one place the link rule lives."""
    number = job_number(row.get("job_number"))
    found = (index.get(number) or []) if number else []
    if len(found) != 1:
        return number, found, None
    return number, found, [found[0]]


def _planned_not_read(row: Dict[str, Any], through: str) -> float:
    """The plan of the row's Workdays after `through` (the read's last day) and before today: the
    day-by-day's own planned hours, which a read from an earlier day left out of Actual hours, and
    which are not ahead either. A day with no Crew size adds nothing, as it does ahead."""
    total = 0.0
    for entry in row.get("day_by_day") or []:
        if not isinstance(entry, dict) or entry.get("future"):
            continue
        day, planned = entry.get("date"), _number(entry.get("planned_hours"))
        if isinstance(day, str) and day > through and planned is not None:
            total += max(planned, 0.0)
    return total


def projected_total(actual: float, ahead: Any, not_read: float = 0.0) -> Optional[float]:
    """Projected total hours (#878): Actual hours so far plus the hours still to come on the job's
    calendar bars: those ahead from today (the plan side's row["planned_hours_ahead"],
    plan_vs_actual.hours_ahead) and `not_read`, the plan of any day the Raken read stopped short of
    (_planned_not_read). No figure when the row carries no hours ahead."""
    more = _number(ahead)
    return None if more is None else round(actual + max(more, 0.0) + not_read, 2)


def _budget(row: Dict[str, Any], actual: float, through: str) -> Dict[str, Any]:
    """A linked row's Budget pair (#877, #878): Budgeted hours are the row's allowance
    (pva_allowance.of): shown; none; or not read (also when the row carries no budget at all).
    Projected total hours are Treadwell's own (projected_total), with or without a budget; Projected
    additional hours = Projected - Actual, the hours still to come (the days ahead and the days not
    read), so the row reads Actual + additional = Projected total; None with no projection.
    Over/under = Budgeted - Projected, in hours, only when Budgeted hours are shown. `through` is
    the Raken read's last day. Every day ahead and not read counts at its bar's Crew size, from the
    calendar alone (#945)."""
    allowance = pva_allowance.of(row)
    hours = _number(allowance.hours)
    not_read = _planned_not_read(row, through)
    projected = projected_total(actual, row.get("planned_hours_ahead"), not_read)
    out: Dict[str, Any] = {"budget": BUDGET_NONE, "budgeted_hours": None, "budget_source": None,
                           "projected_total_hours": projected,
                           "projected_additional_hours": (
                               None if projected is None else round(projected - actual, 2)),
                           "over_under": None, "not_read_hours": round(not_read, 2)}
    if allowance.state == pva_allowance.SHOWN and hours is not None:
        out.update(budget=BUDGET_SHOWN, budgeted_hours=round(hours, 2),
                   budget_source=allowance.source)
        if projected is not None:
            out["over_under"] = round(hours - projected, 2)
    elif allowance.state != pva_allowance.NONE:
        out["budget"] = BUDGET_NOT_READ
    return out


def _block(state: str, message: Optional[str]) -> Dict[str, Any]:
    """The response's Raken block, before any read is set in it. The one place its shape is made.
    `refreshing` is set by plan_vs_actual while a "Refresh now" is running."""
    return {"state": state, "message": message, "as_of": None, "through": None,
            "read_from": None, "stale": False, "refreshing": False, "source": None,
            "budget_message": None}


def _without_numbers(rows: List[Dict[str, Any]], block: Dict[str, Any]) -> Dict[str, Any]:
    for r in rows:
        r["raken"] = {"state": block["state"]}
        r["statuses"] = []
        _clear_days(r)
    return {"raken": block, "raken_only": []}


def unavailable(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """What apply() answers when the figures could not be worked out: every row and the block say
    so, in the same shape, with NOT_SHOWN_MESSAGE."""
    return _without_numbers(rows, _block(STATE_UNREACHABLE, NOT_SHOWN_MESSAGE))


def apply(rows: List[Dict[str, Any]], today: _dt.date,
          calendar_numbers: Iterable[str] = ()) -> Dict[str, Any]:
    """Fill every row's "raken" and "statuses" from the kept result. Answers the response's Raken
    block and the Raken-only list: {"raken": {...}, "raken_only": [...]}. `calendar_numbers` are
    the Job numbers of every job on the calendar read, listed or not: none of them is Raken-only."""
    state, message = connection()
    store = load() if state == STATE_CONNECTED else {"result": None, "failure": None}
    result, failure = store.get("result"), store.get("failure")
    if failure and failure.get("state") == STATE_EXPIRED:
        failure = None      # kept for the cooldown only: connection() says whether it is expired
    block = _block(state, message)
    if state == STATE_CONNECTED and result is None:
        if failure:
            block["state"], block["message"] = failure.get("state"), failure.get("message")
            if block["state"] not in ROW_STATES:
                block["state"] = STATE_UNREACHABLE
        else:
            block["state"] = STATE_NOT_REFRESHED
    if state != STATE_CONNECTED or result is None:
        return _without_numbers(rows, block)

    yesterday = today - _DAY
    try:
        lo = _dt.date.fromisoformat(result["read_from"])
        hi = min(_dt.date.fromisoformat(result["through"]), yesterday)
    except (KeyError, TypeError, ValueError):
        lo, hi = yesterday, yesterday - _DAY      # an unreadable result reads as nothing
    block.update(as_of=result.get("as_of"), through=hi.isoformat(), read_from=lo.isoformat(),
                 stale=bool(failure) or hi < yesterday,
                 source=SOURCE_MCP if result.get("source") == SOURCE_MCP else SOURCE_PUBLIC_API)
    if failure:
        block["message"] = failure.get("message")
    block["budget_message"] = _kept_budgets(result)["failure"]
    projects = [p for p in result.get("projects") or [] if isinstance(p, dict) and p.get("uuid")]
    index = _by_number(projects)
    taken: Set[str] = set()
    numbers: Set[str] = {job_number(n) for n in calendar_numbers if job_number(n)}
    week = last_week(today)
    for r in rows:
        _clear_days(r)
        r["raken"], r["statuses"], used = _row(r, result, index, lo, hi, week)
        taken |= used
        for m in [r] + list(r.get("mobilizations") or []) + list(r.get("punches") or []):
            n = job_number(m.get("job_number"))
            if n:
                numbers.add(n)
    return {"raken": block, "raken_only": _raken_only(result, projects, taken, numbers, hi)}


def _raken_only(result: Dict[str, Any], projects: List[Dict[str, Any]], taken: Set[str],
                numbers: Set[str], hi: _dt.date) -> List[Dict[str, Any]]:
    recent_from = (hi - _dt.timedelta(days=RECENT_DAYS - 1)).isoformat()
    hi_s = hi.isoformat()
    known = {p["uuid"]: p for p in projects}
    out = []
    for uuid, per_day in (result.get("days") or {}).items():
        if uuid in taken or not isinstance(per_day, dict):
            continue
        p = known.get(uuid) or {"uuid": uuid, "name": None, "number": None}
        if job_number(p.get("number")) in numbers:
            continue
        in_range = {d: s for d, s in per_day.items() if d <= hi_s and isinstance(s, dict)}
        recent = [d for d, s in in_range.items() if d >= recent_from and float(s.get("h") or 0) > 0]
        if not recent:
            continue
        out.append(dict(_public(p),
                        actual_hours=round(sum(float(s.get("h") or 0) for s in in_range.values()), 2),
                        last_day=max(recent)))
    out.sort(key=lambda x: ((x.get("name") or "").lower(), x.get("number") or "", x["uuid"]))
    return out


# ─── the Foremen figures' Raken side (#951) ───────────────────────────────────
# A Foremen job's Raken side: linked, with its Actual hours; Not linked (the one link rule,
# _link); or its hours not read, when the reads kept do not reach back to its Start.
FOREMEN_HOURS_NOT_READ = "hours_not_read"


def _stamp(value: Any) -> Optional[_dt.datetime]:
    try:
        at = _dt.datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return at if at.tzinfo is not None else None


def _day_of(value: Any) -> Optional[_dt.date]:
    try:
        return _dt.date.fromisoformat(str(value))
    except ValueError:
        return None


def foremen_side(rows: List[Dict[str, Any]], today: _dt.date,
                 listed: Iterable[str] = ()) -> Dict[str, Any]:
    """The Raken side of the Foremen figures, from the kept reads: never a call to Raken.

    {"read": whether a read is there to show, "raken": the block (state, message, as_of,
    read_from, through, stale), "jobs": {row key: side}}. A row (one of
    pva_foremen.candidates()) links by the one link rule. Its Actual hours are every hour read on
    its Raken projects through the read's last day, as Plan vs Actual's are, from Plan vs Actual's
    own read when that covers the row from its Start through its Deadline (always, for the rows
    Plan vs Actual lists, `listed`: a job reads the same on both, decision 12 on #946), else from
    the Foremen read (_read_foremen_and_keep) when that covers it. A row neither covers, its Start
    before the read's first day or its Deadline after the read's last (a read failing for more than
    the 14 days Plan vs Actual keeps a job), is FOREMEN_HOURS_NOT_READ: never shown on part of its
    hours.

    The block's "as of" is the older of the reads used; a failure of either is its message and
    makes it stale, while the last good read of each is used."""
    state, message = connection()
    store = load() if state == STATE_CONNECTED else {}
    result, failure = store.get("result"), store.get("failure")
    if failure and failure.get("state") == STATE_EXPIRED:
        failure = None
    block: Dict[str, Any] = {"state": state, "message": message, "as_of": None,
                             "read_from": None, "through": None, "stale": False}
    if state == STATE_CONNECTED and result is None:
        if failure:
            block["state"], block["message"] = failure.get("state"), failure.get("message")
            if block["state"] not in ROW_STATES:
                block["state"] = STATE_UNREACHABLE
        else:
            block["state"] = STATE_NOT_REFRESHED
    if state != STATE_CONNECTED or result is None:
        return {"read": False, "raken": block, "jobs": {}}

    yesterday = today - _DAY
    lo, through = _day_of(result.get("read_from")), _day_of(result.get("through"))
    if lo is None or through is None:
        lo, hi = yesterday, yesterday - _DAY      # an unreadable result reads as nothing
    else:
        hi = min(through, yesterday)
    longer = store.get("foremen") if isinstance(store.get("foremen"), dict) else {}
    l_lo, l_to = _day_of(longer.get("read_from")), _day_of(longer.get("through"))
    l_hi = min(l_to, yesterday) if l_to is not None else None
    longer_failure = store.get("foremen_failure")

    names = {p["uuid"]: p for p in (result.get("projects") or [])
             if isinstance(p, dict) and p.get("uuid")}
    for p in longer.get("resolved") or []:
        if isinstance(p, dict) and p.get("uuid"):
            names.setdefault(p["uuid"], _public(p))
    index = _by_number(list(names.values()))
    listed = set(listed)
    floor = today - _dt.timedelta(days=READ_BACK_DAYS)
    used = [(result, lo, hi)]
    jobs: Dict[str, Any] = {}
    for r in rows:
        number, found, linked = _link(r, index)
        if linked is None:
            jobs[r["key"]] = {"state": STATE_NOT_LINKED,
                              "reason": (REASON_DUPLICATE if found else REASON_NO_RAKEN_PROJECT)
                              if number else REASON_NO_JOB_NUMBER}
            continue
        start = max(_day_of(r.get("start")) or floor, floor)
        end = _day_of(r.get("deadline")) or yesterday
        if r["key"] in listed or (start >= lo and end <= hi):
            read, a, b = result, lo, hi
        elif l_lo is not None and l_hi is not None and start >= l_lo and end <= l_hi:
            read, a, b = longer, l_lo, l_hi
            if len(used) == 1:
                used.append((longer, l_lo, l_hi))
        else:
            jobs[r["key"]] = {"state": FOREMEN_HOURS_NOT_READ}
            continue
        a_s, b_s = a.isoformat(), b.isoformat()
        days = read.get("days") or {}
        hours = sum(float(slot.get("h") or 0)
                    for u in {p["uuid"] for p in linked}
                    for day, slot in (days.get(u) or {}).items()
                    if a_s <= day <= b_s and isinstance(slot, dict))
        jobs[r["key"]] = {"state": STATE_LINKED, "actual_hours": round(hours, 2)}

    stamps = [(_stamp(rd.get("as_of")), rd.get("as_of")) for rd, _a, _b in used]
    known = [x for x in stamps if x[0] is not None]
    trouble = failure or longer_failure
    block.update(state=STATE_CONNECTED,
                 as_of=min(known)[1] if known else result.get("as_of"),
                 read_from=min(a for _r, a, _b in used).isoformat(),
                 through=min(b for _r, _a, b in used).isoformat(),
                 stale=bool(trouble) or any(b < yesterday for _r, _a, b in used),
                 message=(trouble or {}).get("message"))
    return {"read": True, "raken": block, "jobs": jobs}
