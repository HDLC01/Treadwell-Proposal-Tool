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
    marks the Project's Customer questions and escalations read for everyone, and records a
    "Marked handled" line per Proposal at that moment (no recipients). A question asked at or
    before that line is handled, so it is never raised (or raised again). The portal's oldest
    unanswered time stays on it until somebody types a reply, so after a Handled line the clock
    runs from the first Customer question line after it: a new question gets its own 4 office
    hours. The button is offered (handle_cards) on a card holding a question or escalation line its
    person has not read, or one they have read while the last scan saw that question still waiting.
  * A DEPOSIT NOT IN (decision 10): an approved Proposal whose deposit has not arrived 7 days after
    approval is one Normal event for Billing. Not arrived is the digest's reading
    (digest_worker._deposit_outstanding: anything but received, and never a job that takes no
    deposit unless an invoice was raised anyway). A status row that does not say whether a deposit
    is due (a portal from before #975) chases nothing. Keyed on the approval, so a Revision that
    clears the approval and a new approval later is a new clock. Received, or the approval
    cleared, and the system marks it read.
  * THE FIRST RUN IS THE LAUNCH BASELINE (story 86): what is already overdue then is recorded read,
    by the system, so launch day pins nothing, counts nothing and emails nobody.

Logs carry fixed text, counts and exception types, never an email, a name or a card's text.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set, Tuple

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
HANDLED = "question_handled"     # Handled pressed on one Proposal: never raised, no recipients
QUESTION = "customer_question"   # the outbox's line for a Customer question (bell_outbox)
HANDLE_KINDS = (QUESTION, ESCALATION)   # the lines a Handled button clears
WINDOW_HOURS = 4                 # decision 1: office hours before a question is raised again
DEPOSIT_DAYS = 7                 # decision 10: days after approval before a deposit is chased
# The portal stamps a question's outbox line a moment after the message itself, from another
# clock: a line is "older than the oldest question still waiting" only by more than this. And a
# line this new is never closed on a status read that says nothing waits: the read may have been
# made before that question was saved.
SKEW = timedelta(seconds=60)

# What the last scan in this process saw (the worker runs inside the app's own process):
#   waiting  {Proposal id: when its question still waiting was asked}, for each Proposal with one
#            that is neither answered nor handled: where the Handled button is offered;
#   live     {Proposal id: the source keys of the timers' facts that still hold on it}: what
#            retention keeps (anything else of this source may go once it is 90 days old).
# Both None before the first scan (the worker off, or the app just restarted).
_STATE: Dict[str, Any] = {"waiting": None, "live": None}
_STATE_LOCK = threading.Lock()


def reset_for_tests() -> None:
    with _STATE_LOCK:
        _STATE.update(waiting=None, live=None)


def waiting() -> Optional[Dict[str, datetime]]:
    with _STATE_LOCK:
        found = _STATE["waiting"]
        return None if found is None else dict(found)


def live_keys() -> Optional[Set[str]]:
    """The source keys of this source that retention must keep, or None before the first scan
    (then it keeps them all)."""
    with _STATE_LOCK:
        found = _STATE["live"]
        return None if found is None else {k for keys in found.values() for k in keys}


def _utc(when: datetime) -> str:
    return when.astimezone(timezone.utc).isoformat()


def question_key(pid: str, asked: datetime) -> str:
    return "unanswered:%s:%s" % (pid, _utc(asked))


def deposit_key(pid: str, approved: datetime) -> str:
    return "%s:%s:%s" % (DEPOSIT, pid, _utc(approved))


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


def _handled_at(pids: Iterable[str]) -> Dict[str, Tuple[datetime, str]]:
    """{Proposal id: (when Handled was last pressed on it, that line's source key)}."""
    out: Dict[str, Tuple[datetime, str]] = {}
    for ev in store.find_events((HANDLED,), source=SOURCE, proposal_ids=list(pids)):
        pid = str(ev.get("proposal_id") or "")
        at = project_facts.to_central(ev.get("occurred_at"))
        if pid and at is not None and (pid not in out or at > out[pid][0]):
            out[pid] = (at, str(ev.get("source_key") or ""))
    return out


def _waiting_since(asked: Mapping[str, Optional[datetime]]
                   ) -> Tuple[Dict[str, Optional[datetime]], Dict[str, str]]:
    """({Proposal id: when the question that waits for a reply was asked, or None}, {Proposal id:
    the Handled line that question time rests on}). The portal's oldest unanswered time, unless
    Handled was pressed on that Proposal at or after it: then the first Customer question line
    after the press, or None when the Customer has asked nothing since."""
    out = dict(asked)
    pending = [pid for pid, when in asked.items() if when is not None]
    marks = _handled_at(pending) if pending else {}
    handled = {pid: marks[pid][0] for pid in pending
               if pid in marks and asked[pid] <= marks[pid][0]}
    if handled:
        later: Dict[str, datetime] = {}
        for ev in store.find_events((QUESTION,), source=bell_outbox.SOURCE,
                                    proposal_ids=list(handled)):
            pid = str(ev.get("proposal_id") or "")
            at = project_facts.to_central(ev.get("occurred_at"))
            if pid in handled and at is not None and at > handled[pid] \
                    and (pid not in later or at < later[pid]):
                later[pid] = at
        for pid in handled:
            out[pid] = later.get(pid)
    return out, {pid: marks[pid][1] for pid in handled}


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
    since, marks = _waiting_since(asked)
    late = {pid: (when, project_facts.add_office_hours(when, WINDOW_HOURS))
            for pid, when in since.items() if when is not None}
    late = {pid: v for pid, v in late.items() if now >= v[1]}
    unpaid = _unpaid(rows, now)
    keys = {pid: question_key(pid, when) for pid, (when, _due) in late.items()}
    dkeys = {pid: deposit_key(pid, at) for pid, at in unpaid.items()}
    # Only what is not recorded yet is built: building reads the Projects list, and a fact can
    # hold for weeks (a deposit never marked received), every few minutes.
    have = store.known_keys(list(keys.values()) + list(dkeys.values()))
    todo = sorted({p for p, k in keys.items() if k not in have}
                  | {p for p, k in dkeys.items() if k not in have})
    events: List[Dict[str, Any]] = []
    if todo:
        found, groups = bell_outbox.summaries_for(todo)
        roles, staff = bell._roles(), bell._staff_or_none()
        for pid, (when, due) in late.items():
            if keys[pid] in have:
                continue
            events.append(_event(
                pid, ESCALATION, found.get(pid), groups, rows=rows, roles=roles, staff=staff,
                rost=rost, at=due, key=keys[pid],
                body="No staff reply in %d office hours · asked %s" % (WINDOW_HOURS,
                                                                       _asked_words(when)),
                link=bell_outbox.tab_link(pid, found.get(pid), "chat")))
        for pid, at in unpaid.items():
            if dkeys[pid] in have:
                continue
            row = rows[pid]
            on_way = str(row.get("deposit_status") or "") == "submitted"
            events.append(_event(
                pid, DEPOSIT, found.get(pid), groups, rows=rows, roles=roles, staff=staff,
                rost=rost, at=at + timedelta(days=DEPOSIT_DAYS), key=dkeys[pid],
                body="Deposit not in yet %d days after approval%s · approved %s" % (
                    DEPOSIT_DAYS, " · details sent, not received" if on_way else "",
                    _day_words(at)),
                link=bell._board_link(pid, found.get(pid))))
    new = store.record(events, seen=first, now=now)
    still = set(keys.values()) | set(dkeys.values())
    opened = store.open_events(SOURCE, (ESCALATION, DEPOSIT))
    stale = [e["id"] for e in opened
             if first or str(e.get("source_key") or "") not in still and _clears(e, rows, known)]
    stale += _answered(store.open_events(bell_outbox.SOURCE, (QUESTION,)), since, known, now)
    if stale:
        store.close_events(stale, now=now)
    if first:
        store.save_source(SOURCE, now=now, baseline_at=now.isoformat(),
                          last_good_at=now.isoformat())
    _remember(rows, known, since, keys, dkeys, marks,
              [e for e in opened if e["id"] not in set(stale)])
    return new


def _remember(rows: Mapping[str, Any], known: set, since: Mapping[str, Optional[datetime]],
              keys: Mapping[str, str], dkeys: Mapping[str, str], marks: Mapping[str, str],
              left_open: List[Mapping[str, Any]]) -> None:
    """Keep what this scan saw (_STATE). A Proposal whose row could not say what is unanswered
    keeps what the scan before saw of its question: unknown is not answered. (Its deposit is read
    from the row either way.)"""
    live: Dict[str, Set[str]] = {}
    for found in (keys, dkeys, marks):
        for pid, key in found.items():
            live.setdefault(pid, set()).add(key)
    for e in left_open:
        live.setdefault(str(e.get("proposal_id") or ""), set()).add(str(e.get("source_key") or ""))
    wait = {pid: when for pid, when in since.items() if when is not None}
    with _STATE_LOCK:
        before_wait, before_live = _STATE["waiting"] or {}, _STATE["live"] or {}
        for pid in rows:
            if pid not in known:
                if pid in before_wait:
                    wait[pid] = before_wait[pid]
                asked_keys = {k for k in before_live.get(pid, ()) if not k.startswith(DEPOSIT)}
                if asked_keys:
                    live.setdefault(pid, set()).update(asked_keys)
        _STATE.update(waiting=wait, live=live)


def _clears(ev: Mapping[str, Any], rows: Mapping[str, Mapping[str, Any]], known: set) -> bool:
    """May this open timer event be closed now that its fact is no longer true? Not an
    escalation whose status row could not say what is unanswered (that is not knowing, not an
    answer). A Proposal no longer on the read (deleted) has nothing left to chase."""
    pid = str(ev.get("proposal_id") or "")
    if str(ev.get("type") or "") == ESCALATION and pid in rows and pid not in known:
        return False
    return True


def _answered(open_questions: List[Mapping[str, Any]], since: Mapping[str, Optional[datetime]],
              known: set, now: datetime) -> List[Any]:
    """The open Customer question lines that have since been answered (or handled): on a Proposal
    with nothing waiting, every line from before this tick, less the last SKEW; on one still
    waiting, every line older than the question that waits."""
    out: List[Any] = []
    for ev in open_questions:
        pid = str(ev.get("proposal_id") or "")
        at = project_facts.to_central(ev.get("occurred_at"))
        if pid not in known or at is None:
            continue
        oldest = since.get(pid)
        if (oldest is None and at < now - SKEW) or (oldest is not None and at < oldest - SKEW):
            out.append(ev["id"])
    return out


# ── the Handled button ───────────────────────────────────────────────────────
def _question_lines(events: Iterable[Mapping[str, Any]]) -> List[Mapping[str, Any]]:
    """The Customer question lines (the outbox's) and their escalations (ours) among these."""
    return [e for e in events
            if (e.get("type") == QUESTION and e.get("source") == bell_outbox.SOURCE)
            or (e.get("type") == ESCALATION and e.get("source") == SOURCE)]


def handle_cards(person: str, cards: Iterable[Mapping[str, Any]]) -> Set[str]:
    """Which of this person's own Project cards offer Handled: those holding a Customer question
    or its escalation that they have not read yet, and those holding one, read or not, on a
    Proposal whose question the last scan saw still waiting (neither answered nor handled): the
    estimator who read the question and then called the Customer can still press it. The newest
    line on the card does not matter. Raises NotSetUp."""
    mine = {str(c.get("id")): c for c in cards
            if c.get("mine", True) and c.get("subject_kind") == "project" and c.get("id")}
    if not mine:
        return set()
    keys = [store.split_card_id(cid)[1] for cid, c in mine.items()
            if c.get("unread") and store.split_card_id(cid)]
    held: Set[str] = set()
    if keys:
        lines = _question_lines(store.find_events(HANDLE_KINDS, project_keys=keys))
        held = store.cards_holding(person, [e["id"] for e in lines], unread_only=True)
    wait = waiting()
    if wait:
        lines = _question_lines(store.find_events(HANDLE_KINDS, proposal_ids=list(wait)))
        held |= store.cards_holding(person, [e["id"] for e in lines])
    return held & set(mine)


def handle(person: str, card: Optional[str], now: Optional[datetime] = None) -> bool:
    """The Handled button on a Project's card (decision 20 on #967): the Project's Customer
    questions and their escalations are marked read, by the system, for everyone they went to,
    and a "Marked handled" line is recorded on each of its Proposals at this moment, so a question
    asked before it is never raised (or raised again). Only for a person who was given a question
    or an escalation on that card: a card held for another line (Billing's deposit) is not
    enough. Answers whether they were. Raises NotSetUp."""
    person = (person or "").strip().lower()
    subject = store.split_card_id(card)
    if not person or not subject or subject[0] != "project":
        return False
    key = subject[1]
    lines = _question_lines(store.find_events(HANDLE_KINDS, project_keys=[key]))
    if not lines or card not in store.cards_holding(person, [e["id"] for e in lines]):
        return False
    now = now or project_facts.now_utc()
    pids = sorted({str(e.get("proposal_id") or "") for e in lines} - {""})
    newest = max(lines, key=lambda e: int(e.get("id") or 0)).get("data") or {}
    marks = [{
        "type": HANDLED, "level": routing.INFO, "subject_kind": "project",
        "subject_key": key, "project_key": key, "proposal_id": pid,
        "actor_kind": "staff", "actor_email": person, "occurred_at": now.isoformat(),
        "source": SOURCE, "source_key": "handled:%s:%s" % (pid, _utc(now)),
        "data": {"title": str(newest.get("title") or "A project"),
                 "body": "Question marked handled by " + bell.person_name(person),
                 "icon": "check", "rule": HANDLED,
                 "link": str(newest.get("link") or bell._board_link(pid, None)),
                 "page": str(newest.get("page") or "/portal.html")},
        "to": [],
    } for pid in pids]
    store.record(marks, now=now)
    closed = store.close_events([e["id"] for e in lines], now=now)
    with _STATE_LOCK:
        if _STATE["waiting"] is not None:
            _STATE["waiting"] = {p: w for p, w in _STATE["waiting"].items() if p not in pids}
    log.info("bell: a question was marked handled (%d line(s) read)", closed)
    return True
