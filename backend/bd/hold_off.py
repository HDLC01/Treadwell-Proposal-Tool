"""The BD hold-off after the round's email (#995, spec #988: BD auto email 7/7; GLOSSARY.md "Give me another",
"Done tab", "Real conversation").

    from bd import hold_off
    hold_off.load(conn, company_ids, as_of=None) -> {company_id: date}   the BD accounts held off on `as_of` (default
                                                   the session's bd_today()), and the day each ends

RJ does not call a company again next Monday when he has just emailed it. After a BD account's round's email of any
kind (bd/no_answer.py: a saved No-answer email, a header Draft email, or our own "I sent it" email that reached the
count), the account is held off until the email's Central day plus the emailed person's own cadence (their override
as it stands now, if it ran through the email's day: nothing is stored, so an override changed later changes the
end), else the BD follow-up cadence (settings.bd_cadence, every 3 months by default). A Real conversation with anyone
there after the email ends it at once. priority.hold_off_until is the rule (BDCore.holdOffUntil is its twin, and
tests/test_bd_core_js.py holds them together); this module only reads its inputs, in a few queries for every company
at once, as of the session's bd_today():

  * the account's LATEST round's email: the latest saved one in no_answer_emails (no_answer.SAVED_SQL, so a claim
    Google never answered is no email), or the latest own round's email the walk finds (bd_no_answer_walk's `own`,
    migration 036), whichever is later, with the person it went To. Either kind counts only from the account's
    restore day on (companies.cadence_from, #1018: on restore the cadence starts fresh), as the walk counts tries.
    The walk runs only for an account with an "I sent it" email inside LOOKBACK_DAYS, the longest a hold-off can
    last: an older one cannot hold it off today;
  * that person's cadence override and its last day (contacts), or nobody when they were deleted;
  * the account's last Real conversation: a live talk (interactions.counts_as_touch) or an email or text they sent
    us, with anyone there, dated on or before today (the Last connection's rule and the walk's);
  * settings.bd_cadence, read as contacts_summary reads it.

WHO IS HELD OFF. A BD account only: a Maintenance account (anyone there in the maintenance category) waits on its
120 days instead (#994), and an Archived account is on no list. It answers only accounts held off on `as_of` (the end
is after it): on the end day the account is back. The day is the session's bd_today() unless the caller passes one: a
Friday batch passes the Monday its list starts (weekly.rank_owned), since that list is worked from that day.

WHAT IT STOPS. New picks only: weekly.rank_owned lays the end over every BD person of a held-off account as the
priority fact `held_off_until`, so the Friday batch and Give me another leave the account out. A row left open still
carries over (carried rows are not picked, #1012), and a Return week's row still comes back (the salesperson chose
that week, #1107). The Done tab shows the later of the cadence date and the end (bd/done_tab.py). Nothing is stored:
changing or deleting the entries changes the answer at once. No migration.
"""
from __future__ import annotations

import datetime as _dt
from typing import Any

from . import bizdate, priority
from .no_answer import SAVED_SQL

# The longest a hold-off lasts: the slowest cadence (4 a year) as floor(365 / 4) days. An "I sent it" email older
# than this cannot hold an account off today, so the walk never runs for it.
LOOKBACK_DAYS = 365 // min(priority.CADENCE_FREQ.values())

# BD accounts among %(ids)s: not archived, nobody there in the maintenance category.
_BD_ACCOUNTS = (
    "select co.id from companies co where co.id = any(%(ids)s) and co.archived_at is null"
    " and not exists (select 1 from contacts m where m.company_id = co.id and m.category = 'maintenance')")

# Each account's latest round's email, of either source, with the person it went To.
_EMAILS = (
    "with bd as (" + _BD_ACCOUNTS + "),"
    " saved as (select distinct on (e.company_id) e.company_id, e.saved_at as at, e.contact_id"
    "   from no_answer_emails e join bd on bd.id = e.company_id join companies co on co.id = e.company_id"
    "   where (co.cadence_from is null or bd_date(e.saved_at) >= co.cadence_from) and " + SAVED_SQL +
    "   order by e.company_id, e.saved_at desc, e.id desc),"
    " recent as (select bd.id from bd where exists (select 1 from contacts c join interactions i on i.contact_id = c.id"
    "   where c.company_id = bd.id and i.kind = 'email' and i.direction is distinct from 'in'"
    "   and bd_date(i.occurred_at) between bd_today() - %(back)s::integer and bd_today())),"
    " own as (select distinct on (recent.id) recent.id as company_id, w.try_at as at, w.person_id as contact_id"
    "   from recent cross join lateral bd_no_answer_walk(recent.id) w where w.own"
    "   order by recent.id, w.try_at desc, w.try_id desc)"
    " select distinct on (x.company_id) x.company_id, x.at, x.contact_id"
    " from (select * from saved union all select * from own) x order by x.company_id, x.at desc")

# The last Real conversation with anyone at each of %(ids)s, dated on or before today.
_REAL = (
    "select c.company_id, max(i.occurred_at) as at from contacts c join interactions i on i.contact_id = c.id"
    " where c.company_id = any(%(ids)s) and (i.counts_as_touch or (i.kind in ('email', 'sms') and i.direction = 'in'))"
    " and bd_date(i.occurred_at) <= bd_today() group by c.company_id")


def load(conn: Any, company_ids: Any, as_of: Any = None) -> dict:
    """{company_id: the date its hold-off ends} for the BD accounts among `company_ids` held off on `as_of` (a
    Central date; None: the session's bd_today()), the end after it."""
    ids = sorted({int(i) for i in (company_ids or []) if i is not None})
    if not ids:
        return {}
    emails = conn.execute(_EMAILS, {"ids": ids, "back": LOOKBACK_DAYS}).fetchall()
    if not emails:
        return {}
    held = [e["company_id"] for e in emails]
    real = {r["company_id"]: r["at"] for r in conn.execute(_REAL, {"ids": held}).fetchall()}
    to = sorted({e["contact_id"] for e in emails if e["contact_id"] is not None})
    people = {r["id"]: r for r in conn.execute(
        "select id, cadence_override, cadence_override_until from contacts where id = any(%s)", (to,)).fetchall()}
    row = conn.execute("select bd_today() as today, (select value #>> '{}' from settings where key = 'bd_cadence')"
                       " as cadence").fetchone()
    day = row["today"] if as_of is None else bizdate.parse_date(as_of)
    out = {}
    for e in emails:
        end = priority.hold_off_until(e["at"], people.get(e["contact_id"]), real.get(e["company_id"]), row["cadence"])
        if end is not None and _dt.date.fromisoformat(end) > day:
            out[e["company_id"]] = _dt.date.fromisoformat(end)
    return out
