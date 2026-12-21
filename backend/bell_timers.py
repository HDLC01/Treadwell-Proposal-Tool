"""The bell's timers (#975, spec #967): what the bell raises because time passed and nobody acted.

Run by the notification worker (backend/notification_worker.py) on the Project scan's clock, every
few minutes and at each Central day boundary, and only with the portal's slim status read FROM
THAT SAME TICK (bell._read_sent_rows): only the portal knows what a Customer asked and what was
paid, so while it cannot be read nothing is raised and nothing is cleared. The words are
GLOSSARY.md's.

  * AN UNANSWERED QUESTION (decisions 1 and 20 on #967). The status read names, per Proposal, when
    the oldest Customer question with no later staff reply was asked (`oldest_unanswered_at`; the
    portal leaves out an out-of-office and never counts its signed-contract row as an answer).
    Once that is 4 office hours old (project_facts.add_office_hours: Monday to Friday, 7 AM to
    5 PM Central, so a question at 4:30 PM Friday is due at 10:30 AM Monday), it is ONE Urgent
    event, for the Project's estimator and the Estimating head, on the Project's card. It is keyed
    on the Proposal and that question's time, so it is raised once, and a later question that
    waits again is new news.
  * A TYPED STAFF REPLY CLEARS IT. When the status read no longer names that question, the system
    marks the escalation read, and the Customer's own question lines too ("the system marks a card
    read when the fact behind it clears"). A question older than the oldest one still waiting has
    been answered: it is read; the one still waiting is not.
  * THE HANDLED BUTTON CLEARS IT TOO (decision 20: a phone call leaves no reply row). handle()
    marks the card's open questions and escalations read for everyone, and records the
    escalation's key as taken (a "Marked handled" line with no recipients), so the same question
    is never raised again, before or after its 4 hours. A NEW question after that rings on its own
    (its outbox line is Urgent); the portal's oldest-unanswered time stays the first one, so that
    new question gets no 4-hour escalation of its own until a reply clears the first.
  * A DEPOSIT NOT IN (decision 10): an approved Proposal whose deposit has not arrived 7 days after
    approval is one Normal event for Billing. Not arrived is the digest's reading
    (digest_worker._deposit_outstanding: anything but received, and never a job that takes no
    deposit unless an invoice was raised anyway). A status row that does not say whether a deposit
    is due (a portal from before #975) chases nothing. Keyed on the approval, so a Revision that clears
    the approval and a new approval later is a new clock. Received, or the approval cleared, and
    the system marks it read.
  * THE FIRST RUN IS THE LAUNCH BASELINE (story 86): what is already overdue then is recorded read,
    by the system, so launch day pins nothing, counts nothing and emails nobody.

Logs carry fixed text, counts and exception types, never an email, a name or a card's text.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Mapping, Optional, Tuple

import bell
import bell_outbox
import digest_worker
import notification_routing as routing
import notification_store as store
import project_facts

log = logging.getLogger("proposal_tool.bell_timers")

SOURCE = "bell_timers"           # these events, and the timers' first-run baseline
ESCALATION = "question_unanswered"
DEPOSIT = "deposit_unpaid"
HANDLED = "question_handled"     # a key taken by the Handled button: never raised, no recipients
QUESTION = "customer_question"   # the outbox's line for a Customer question (bell_outbox)
WINDOW_HOURS = 4                 # decision 1: office hours before a question is raised again
DEPOSIT_DAYS = 7                 # decision 10: days after approval before a deposit is chased
# The portal stamps a question's outbox line a moment after the message itself, from another
# clock: a line is "older than the oldest question still waiting" only by more than this.
SKEW = timedelta(seconds=60)


def _utc(when: datetime) -> str:
    return when.astimezone(timezone.utc).isoformat()


def question_key(pid: str, asked: datetime) -> str:
    return "unanswered:%s:%s" % (pid, _utc(asked))


def _clock(when: datetime) -> str:
    return when.strftime("%I:%M %p").lstrip("0")


def _asked_words(when: datetime) -> str:
    """"Fri Dec 18, 4:30 PM", in Central."""
    local = project_facts.biz_now(when)
    return "%s %s %d, %s" % (local.strftime("%a"), local.strftime("%b"), local.day, _clock(local))


def _day_words(when: datetime) -> str:
    local = project_facts.biz_now(when)
    return "%s %d" % (local.strftime("%b"), local.day)


def _known(row: Mapping[str, Any]) -> bool:
    """Does this status row say what is unanswered? A portal that could not count it answers
    `unanswered` None: then nothing is raised or cleared on it this time."""
    return isinstance(row.get("unanswered"), int) and not isinstance(row.get("unanswered"), bool)


def _asked(rows: Mapping[str, Mapping[str, Any]]) -> Tuple[Dict[str, Optional[datetime]], set]:
    """({Proposal id: when its oldest unanswered question was asked, or None}, the ids whose
    status row could say), for every row that could."""
    out: Dict[str, Optional[datetime]] = {}
    for pid, row in rows.items():
        if _known(row):
            out[str(pid)] = project_facts.to_central(row.get("oldest_unanswered_at"))
    return out, set(out)


def _unpaid(rows: Mapping[str, Mapping[str, Any]], now: datetime) -> Dict[str, datetime]:
    """{Proposal id: when it was approved} for each approved Proposal whose deposit is still not
    in DEPOSIT_DAYS after approval."""
    out: Dict[str, datetime] = {}
    for pid, row in rows.items():
        if str(row.get("proposal_status") or "") != "approved":
            continue
        if "deposit_required" not in row:
            continue        # an older portal's read: unknown is never "due"
        at = project_facts.to_central(row.get("approved_at"))
        if at is None or not digest_worker._deposit_outstanding(dict(row)):
            continue
        if now >= at + timedelta(days=DEPOSIT_DAYS):
            out[str(pid)] = at
    return out


def _event(pid: str, rule: str, summary: Optional[Mapping[str, Any]], groups: Any, *,
           rows: Mapping[str, Mapping[str, Any]], roles: Any, staff: Any, rost: Mapping[str, Any],
           at: datetime, key: str, body: str, link: str) -> Dict[str, Any]:
    ev = bell._project_event(pid, rule, summary, bell._key_of(pid, summary, groups), roles=roles,
                             rost=rost, rows=rows, staff=staff, actor="", at=at.isoformat(),
                             source_key=key, body=body, link=link)
    ev["source"] = SOURCE
    if not summary and (rows.get(pid) or {}).get("project_name"):
        ev["data"]["title"] = str(rows[pid]["project_name"])
    return ev


def scan(now: datetime, rows: Mapping[str, Mapping[str, Any]],
         rost: Optional[Mapping[str, Any]] = None) -> int:
    """One run of the timers over the portal's status rows of sent Proposals FROM THIS TICK
    (`rows`; the caller never runs it without them). Raises the questions past their 4 office
    hours and the deposits past their 7 days, then marks read whatever has cleared: an escalation
    whose question was answered (or handled), a Customer question line older than the oldest one
    still waiting, a deposit that arrived or an approval that was cleared. Answers how many events
    were new. Raises NotSetUp."""
    first = store.source(SOURCE) is None
    rost = rost or bell._EMPTY_ROSTER
    asked, known = _asked(rows)
    late = {pid: (when, project_facts.add_office_hours(when, WINDOW_HOURS))
            for pid, when in asked.items() if when is not None}
    late = {pid: v for pid, v in late.items() if now >= v[1]}
    unpaid = _unpaid(rows, now)
    events: List[Dict[str, Any]] = []
    pids = sorted(set(late) | set(unpaid))
    if pids:
        found, groups = bell_outbox.summaries_for(pids)
        roles, staff = bell._roles(), bell._staff_or_none()
        for pid, (when, due) in late.items():
            events.append(_event(
                pid, ESCALATION, found.get(pid), groups, rows=rows, roles=roles, staff=staff,
                rost=rost, at=due, key=question_key(pid, when),
                body="No staff reply in %d office hours · asked %s" % (WINDOW_HOURS,
                                                                       _asked_words(when)),
                link=bell_outbox.tab_link(pid, found.get(pid), "chat")))
        for pid, at in unpaid.items():
            row = rows[pid]
            on_way = str(row.get("deposit_status") or "") == "submitted"
            events.append(_event(
                pid, DEPOSIT, found.get(pid), groups, rows=rows, roles=roles, staff=staff,
                rost=rost, at=at + timedelta(days=DEPOSIT_DAYS),
                key="deposit_unpaid:%s:%s" % (pid, _utc(at)),
                body="Deposit not in yet %d days after approval%s · approved %s" % (
                    DEPOSIT_DAYS, " · details sent, not received" if on_way else "",
                    _day_words(at)),
                link=bell._board_link(pid, found.get(pid))))
    new = store.record(events, seen=first, now=now)
    still = {e["source_key"] for e in events}
    stale = [e["id"] for e in store.open_events(SOURCE, (ESCALATION, DEPOSIT))
             if first or str(e.get("source_key") or "") not in still
             and _clears(e, rows, known)]
    stale += _answered(store.open_events(bell_outbox.SOURCE, (QUESTION,)), asked, known, now)
    if stale:
        store.close_events(stale, now=now)
    if first:
        store.save_source(SOURCE, now=now, baseline_at=now.isoformat(),
                          last_good_at=now.isoformat())
    return new


def _clears(ev: Mapping[str, Any], rows: Mapping[str, Mapping[str, Any]], known: set) -> bool:
    """May this open timer event be closed now that its fact is no longer true? Not an
    escalation whose status row could not say what is unanswered (that is not knowing, not an
    answer). A Proposal no longer on the read (deleted) has nothing left to chase."""
    pid = str(ev.get("proposal_id") or "")
    if str(ev.get("type") or "") == ESCALATION and pid in rows and pid not in known:
        return False
    return True


def _answered(open_questions: List[Mapping[str, Any]], asked: Mapping[str, Optional[datetime]],
              known: set, now: datetime) -> List[Any]:
    """The open Customer question lines that have since been answered: on a Proposal whose status
    row says nothing is waiting, every line from before this tick; on one still waiting, every
    line older than the oldest question still waiting."""
    out: List[Any] = []
    for ev in open_questions:
        pid = str(ev.get("proposal_id") or "")
        at = project_facts.to_central(ev.get("occurred_at"))
        if pid not in known or at is None:
            continue
        oldest = asked.get(pid)
        if (oldest is None and at < now) or (oldest is not None and at < oldest - SKEW):
            out.append(ev["id"])
    return out


# ── the Handled button ───────────────────────────────────────────────────────
def handle(person: str, card: Optional[str], now: Optional[datetime] = None) -> bool:
    """The Handled button on a Project's card (decision 20 on #967): its open Customer questions
    and their escalations are marked read, by the system, for everyone they went to, and each
    question still waiting has its escalation key taken, so it is never raised (or raised again).
    Only for a person whose own card it is. Answers whether it was theirs. Raises NotSetUp."""
    person = (person or "").strip().lower()
    subject = store.split_card_id(card)
    if not person or not subject or subject[0] != "project" or not store.has_card(person, card):
        return False
    key = subject[1]
    now = now or project_facts.now_utc()
    mine = [e for e in store.open_events(bell_outbox.SOURCE, (QUESTION,))
            + store.open_events(SOURCE, (ESCALATION,))
            if str(e.get("project_key") or "") == key]
    held = bell._portal_rows(refresh=False) or {}
    taken: List[Dict[str, Any]] = []
    for pid in sorted({str(e.get("proposal_id") or "") for e in mine} - {""}):
        row = held.get(pid) or {}
        when = project_facts.to_central(row.get("oldest_unanswered_at")) if _known(row) else None
        if when is None:
            continue
        data = next(((e.get("data") or {}) for e in mine if str(e.get("proposal_id")) == pid), {})
        taken.append({
            "type": HANDLED, "level": routing.INFO, "subject_kind": "project",
            "subject_key": key, "project_key": key, "proposal_id": pid,
            "actor_kind": "staff", "actor_email": person, "occurred_at": now.isoformat(),
            "source": SOURCE, "source_key": question_key(pid, when),
            "data": {"title": str(row.get("project_name") or "A project"),
                     "body": "Question marked handled by " + bell.person_name(person),
                     "icon": "check", "rule": HANDLED,
                     "link": str(data.get("link") or bell._board_link(pid, None)),
                     "page": str(data.get("page") or "/portal.html")},
            "to": [],
        })
    if taken:
        store.record(taken, now=now)
    if mine:
        store.close_events([e["id"] for e in mine], now=now)
    log.info("bell: a question was marked handled (%d line(s) read)", len(mine))
    return True
