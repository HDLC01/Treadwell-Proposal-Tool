"""BD items on the bell (#979, spec #967): what the BD CRM puts on one salesperson's own bell.

The words are GLOSSARY.md's (Bell, Notification card, Normal, Info, This Week, Weekly 10).

    Normal  bd_calls_due          one morning item listing a salesperson's This Week calls due
                                  (decision 17: every salesperson, each for their own)
            bd_contact_given      a BD contact given to a new salesperson, for that salesperson
            gmail_ended           a Gmail connection Google ended, for whoever owns it (decision 21: a
                                  BD salesperson, or an estimator using the Follow-up tab's drafts)
    Info    bd_friday_built       the Friday batch built a salesperson's next Weekly 10
            bd_next_step_pending  a call summary left a suggested next step waiting under the
                                  salesperson's own step (Confirm / Change / Dismiss)

EACH GOES TO ITS ONE PERSON (notification_routing's PERSON) and nobody else, so a BD item never
fills an estimator's Mine, and nobody gets one for what they did themselves (an admin building their
own batch, a salesperson taking a contact). BELL_WORKER_ONLY (staging's fixture users) applies too.
On All team a BD item shows only to someone with a BD role (bell.team_filter: its subject kind starts
with "bd"); a Gmail item only to its owner.

ONE CARD EACH: a salesperson's This Week (subject bd_week, their BD login's id) holds the morning
list and the Friday batch; a BD contact (subject bd_contact, its id) holds what happened to it; a
person's Gmail (subject gmail, their sign-in email). Today's morning list reads yesterday's morning
list as done (by the system), so an old list never piles up under today's as "and 1 more". The
Friday batch's Info item is left as it is: on Monday morning the card leads with the calls due and
counts that item in its "and N more" until it is read.

HOW BD WRITES HERE (spec #967: "BD writes into this bell, but not in the same transaction"). The BD
CRM keeps its data in its own schema under its own login, which has no rights on the tool's tables.
BD code calls this module only through bd/notify.py, AFTER its own transaction has committed and its
connection is closed, and this module writes through the notification store (the tool's service-role
connection). A crash between the two can lose a notification, never the BD change. The morning list
is the same the other way round: read_calls_due reads BD's database and closes the connection, then
the items are recorded. A BD database behind its code (bd/ledger.py, a deploy half done) is not read
at all: read_calls_due raises NotReady, and the worker waits quietly and tries again later.

THE MORNING LIST is built by the notification worker once a Central office day, from 7 AM
(notification_worker.bd_morning_due), behind its own switch BELL_BD_MORNING_ENABLED (default on;
staging's compose turns it off, because staging's BD data holds RJ's real contacts). It reads BD's
own database and nothing else: no BasisBoard request, ever. A read that fails is tried again a
quarter of an hour later, not every minute (notification_worker.BD_RETRY).

Logs carry fixed text and exception types, never an email, a name or a card's words.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional

import bell
import notification_routing as routing
import notification_store as store
import project_facts

log = logging.getLogger("proposal_tool.bell_bd")

SOURCE = "bd"
CALLS_DUE, CONTACT_GIVEN, GMAIL_ENDED = "bd_calls_due", "bd_contact_given", "gmail_ended"
FRIDAY_BUILT, NEXT_STEP_PENDING = "bd_friday_built", "bd_next_step_pending"
CALLS_SHOWN = 3                     # companies the morning list names before "plus N others"
BD_HOME = "/bd/"                    # This Week
BOARD = "/portal.html"              # where an estimator with no BD login reconnects Gmail
_ICON = {CALLS_DUE: "phone", CONTACT_GIVEN: "user", GMAIL_ENDED: "mail", FRIDAY_BUILT: "list",
         NEXT_STEP_PENDING: "star"}


class NotReady(Exception):
    """BD's database is behind its code (its migrations ledger): the morning list waits."""


def _email(value: Any) -> str:
    return value.strip().lower() if isinstance(value, str) else ""


def _at(at: Optional[str]) -> str:
    return at or project_facts.now_utc().isoformat()


def _day(value: Any) -> Optional[date]:
    try:
        return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _day_words(value: Any) -> str:
    """"2026-12-21" -> "Dec 21"."""
    day = _day(value)
    if day is None:
        return str(value or "")
    return "%s %d" % (day.strftime("%b"), day.day)


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _week_words(week_start: Any, this_week: Any, at: str) -> str:
    """Which list the Friday batch built, against the Monday of the week it was built in (Central):
    "Next week's list, the week of Dec 21, is ready", "This week's list, ..." (an admin's run on a
    Wednesday), or "The list for the week of Dec 7 is ready" for any other week."""
    week = _day_words(week_start)
    start, monday = _day(week_start), _day(this_week)
    if monday is None:
        monday = _monday(project_facts.biz_today(datetime.fromisoformat(at)))
    if start == monday + timedelta(days=7):
        return "Next week's list, the week of %s, is ready" % week
    if start == monday:
        return "This week's list, the week of %s, is ready" % week
    return "The list for the week of %s is ready" % week


def _contact_link(contact_id: Any) -> str:
    return "/bd/contact.html?id=%d" % int(contact_id)


def _event(rule: str, *, subject_kind: str, subject_key: Any, source_key: str, person: str,
           title: str, body: str, link: str, at: str, actor: str = "", team_body: str = "",
           **data: Any) -> Dict[str, Any]:
    """One BD item as a routed store event: to its one person (and not to whoever caused it)."""
    actor = _email(actor)
    to = routing.route(rule, routing.Facts(person=_email(person), actor=actor))
    payload = {"title": title, "body": body, "icon": _ICON.get(rule, "info"), "link": link,
               "rule": rule, "page": BD_HOME if subject_kind.startswith("bd") else link}
    if team_body:
        payload["team_body"] = team_body
    payload.update(data)
    return {
        "type": rule, "level": routing.level_of(rule),
        "subject_kind": subject_kind, "subject_key": str(subject_key),
        "actor_kind": "staff" if actor else "system", "actor_email": actor or None,
        "occurred_at": at, "source": SOURCE, "source_key": source_key, "data": payload,
        "to": bell.only_staff(to, bell.staff_or_none()),
    }


def _record(events: List[Dict[str, Any]], now: Optional[datetime] = None) -> int:
    events = [e for e in events if e["to"]]
    return store.record(events, now=now) if events else 0


# ── what BD hands over (bd/notify.py), each after its commit ─────────────────
def contact_given(*, contact_id: Any, contact_name: Any, company_name: Any, to_email: Any,
                  to_name: Any = "", actor_email: Any = "", actor_name: Any = "",
                  at: Optional[str] = None) -> int:
    """A BD contact given to a new salesperson (PATCH /api/bd/contacts/{id} with a new owner_id): a
    Normal item for that salesperson, on the contact's card. Raises NotSetUp."""
    at = _at(at)
    by = (" by " + str(actor_name)) if actor_name else ""
    company = (" · " + str(company_name)) if company_name else ""
    return _record([_event(
        CONTACT_GIVEN, subject_kind="bd_contact", subject_key=int(contact_id),
        source_key="bd:given:%d:%s:%s" % (int(contact_id), _email(to_email), at),
        person=to_email, actor=actor_email, at=at, title=str(contact_name or "A contact"),
        body="Given to you" + by + company, link=_contact_link(contact_id),
        team_body="Given to " + str(to_name or "a salesperson") + by)])


def friday_built(*, owner_id: Any, owner_email: Any, owner_name: Any = "", week_start: Any,
                 batch_id: Any, tasks_created: Any, actor_email: Any = "", this_week: Any = None,
                 at: Optional[str] = None) -> int:
    """The Friday batch built a salesperson's Weekly 10 (the Friday worker, or an admin's "Run
    Friday batch now", which can build this week's): an Info item for them, on their This Week card.
    `this_week` is the Monday of BD's own today (its clock); without it, the Monday of `at` in
    Central. Raises NotSetUp."""
    n = int(tasks_created or 0)
    at = _at(at)
    week = _day_words(week_start)
    return _record([_event(
        FRIDAY_BUILT, subject_kind="bd_week", subject_key=int(owner_id),
        source_key="bd:friday:%d:%s:%s" % (int(owner_id), str(week_start)[:10], batch_id),
        person=owner_email, actor=actor_email, at=at, title="Your Weekly 10",
        body="%s: %s" % (_week_words(week_start, this_week, at), bell.plural(n, "row")),
        link=BD_HOME,
        team_body="%s's list for the week of %s is ready" % (owner_name or "A salesperson", week))])


def next_step_pending(*, contact_id: Any, contact_name: Any, person_email: Any, action: Any,
                      interaction_id: Any, at: Optional[str] = None) -> int:
    """A call summary left its suggested next step pending, under the salesperson's own step: an
    Info item for that salesperson, on the contact's card. Raises NotSetUp."""
    words = str(action or "").strip().rstrip(".")
    body = ("The call summary suggests a next step: %s. Confirm, change or dismiss it." % words
            if words else "The call summary suggests a next step. Confirm, change or dismiss it.")
    return _record([_event(
        NEXT_STEP_PENDING, subject_kind="bd_contact", subject_key=int(contact_id),
        source_key="bd:next_step:%d" % int(interaction_id), person=person_email, at=_at(at),
        title=str(contact_name or "A contact"), body=body, link=_contact_link(contact_id),
        team_body="A call summary suggests a next step")])


def gmail_ended(*, email: Any, bd_login: bool, at: Optional[str] = None) -> int:
    """Google ended a Gmail connection (a refused grant on a save): a Normal item for whoever owns
    it. A BD salesperson reconnects from the BD CRM; anyone else from a Project's Follow-up tab on
    the board. Raises NotSetUp."""
    person = _email(email)
    if not person:
        return 0
    at = _at(at)
    return _record([_event(
        GMAIL_ENDED, subject_kind="gmail", subject_key=person,
        source_key="gmail:ended:%s:%s" % (person, at), person=person, at=at, title="Gmail",
        body="Your Gmail connection ended. Connect Gmail again so your next email draft saves.",
        link=BD_HOME if bd_login else BOARD)])


# ── the morning list ─────────────────────────────────────────────────────────
def read_calls_due(day: date) -> Optional[List[Dict[str, Any]]]:
    """Every salesperson's calls due on `day`'s This Week (bd/calls_due.py), read on BD's own
    connection, which is closed before this returns. None when BD is off or has no database. Raises
    NotReady when BD's database is behind its code (bd/ledger.py), without reading it."""
    from bd import calls_due as bd_calls_due
    from bd import db as bd_db
    from bd import ledger as bd_ledger
    from bd import web as bd_web
    if not (bd_web.is_enabled() and bd_db.is_configured()):
        return None
    with bd_db.connect() as conn:
        if bd_ledger.ledger_behind(conn):
            raise NotReady()
        found = bd_calls_due.calls_due(conn, day)
    return found


_read_calls_due = read_calls_due     # the seam the tests fake


def _calls_words(companies: Iterable[Any]) -> str:
    names = [str(c) for c in companies]
    head = ", ".join(names[:CALLS_SHOWN])
    if len(names) > CALLS_SHOWN:
        head += ", plus %s" % bell.plural(len(names) - CALLS_SHOWN, "other")
    return "%s due: %s" % (bell.plural(len(names), "call"), head)


def calls_due(now: datetime) -> int:
    """The morning list: one Normal item for each salesperson with calls due on This Week today
    (Central), once a day (its source key is the person and the day), and yesterday's list read by
    the system. Answers how many items were new. Raises NotSetUp, NotReady, and whatever reading BD
    raises (then nothing is recorded and the worker tries again later)."""
    day = project_facts.biz_today(now)
    lists = _read_calls_due(day)
    if lists is None:
        return 0
    at = now.isoformat()
    events = [_event(
        CALLS_DUE, subject_kind="bd_week", subject_key=int(x["owner_id"]),
        source_key="bd:calls_due:%d:%s" % (int(x["owner_id"]), day.isoformat()),
        person=x.get("email"), at=at, title="This Week", body=_calls_words(x["companies"]),
        link=BD_HOME,
        team_body="%s has %s" % (x.get("name") or "A salesperson",
                                 bell.plural(len(x["companies"]), "call") + " due today"),
        day=day.isoformat())
        for x in lists if x.get("companies") and x.get("owner_id") is not None]
    new = _record(events, now=now)
    stale = [e["id"] for e in store.open_events(SOURCE, [CALLS_DUE])
             if str((e.get("data") or {}).get("day") or "") != day.isoformat()]
    if stale:
        store.close_events(stale, now=now)
    return new
