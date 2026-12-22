"""Routing (#970, spec #967): who gets one event, and at what level.

One event in, a list of (person, level) out. Nothing here reads a database, calls the portal or
sends anything: the caller (backend/bell.py) gathers the facts and hands them over, so every rule
below can be read, and tested, as a table.

THE RULE NAMES are the events the bell knows today. Each has its level (GLOSSARY: Urgent, Normal,
Info), who it goes to, and the Notification Sending step it belongs to, if any. The recipients are
the spec's routing tables:

  estimator        the Project's estimator (assigned, else creator, else publisher: project_facts)
  creator          whoever created the Project
  new_estimator    the person a Project has just been assigned to
  person           the one person a BD item is about (#979): the salesperson whose list, contact or
                   suggestion it is, or whoever owns the Gmail connection that ended
  billing, company_owner, estimating_head, bd, system_alerts
                   the role lists, kept on the Notification Sending page

THREE RULES ON TOP OF THE TABLE (decisions 7 and 19 on #967):

  * A step's opt-ins on the Notification Sending roster are added to that step's bell events, at the
    event's level, and so are the people added to that one Project.
  * A per-project mute removes that person's Normal and Info rows. It never removes an Urgent one.
  * Nobody gets a row for something they did themselves. The person who caused a staff action is
    left out (their own failures will be the exception, when there are failures to route).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

URGENT, NORMAL, INFO = "urgent", "normal", "info"
_RANK = {INFO: 0, NORMAL: 1, URGENT: 2}

# The role lists (notification_roles.role). Each is a list of people, edited by an admin.
BILLING, COMPANY_OWNER, ESTIMATING_HEAD, BD, SYSTEM_ALERTS = (
    "billing", "company_owner", "estimating_head", "bd", "system_alerts")
ROLES: Tuple[str, ...] = (BILLING, COMPANY_OWNER, ESTIMATING_HEAD, BD, SYSTEM_ALERTS)
ROLE_LABELS: Dict[str, str] = {
    BILLING: "Billing",
    COMPANY_OWNER: "Company owner",
    ESTIMATING_HEAD: "Estimating head",
    BD: "BD",
    SYSTEM_ALERTS: "System alerts",
}

ESTIMATOR, CREATOR, NEW_ESTIMATOR, PERSON = "estimator", "creator", "new_estimator", "person"


@dataclass(frozen=True)
class Rule:
    level: str
    to: Tuple[str, ...]
    step: Optional[str] = None       # the Notification Sending step it belongs to
    words: str = ""                  # the card's line, for the events this tool records itself


# rule name -> Rule. The rule names a Customer step after what the Customer did.
RULES: Dict[str, Rule] = {
    # ── from the Customer, and staff's portal actions, through the portal's outbox (#974) ──
    "customer_question": Rule(URGENT, (ESTIMATOR,), "question"),
    "deposit_details": Rule(URGENT, (BILLING, ESTIMATOR), "deposit_submitted"),
    "proposal_approved": Rule(URGENT, (ESTIMATOR, BILLING, COMPANY_OWNER), "approved"),
    "proposal_viewed": Rule(NORMAL, (ESTIMATOR,), "viewed"),
    "proposal_sent": Rule(INFO, (ESTIMATOR,), "sent"),
    "revision_sent": Rule(INFO, (ESTIMATOR,), "sent"),
    "proposal_lost": Rule(INFO, (ESTIMATOR,), words="Closed Lost by staff"),
    "proposal_reopened": Rule(INFO, (ESTIMATOR,), words="Reopened by staff"),
    "customer_back_on": Rule(URGENT, (ESTIMATOR,), "status_change"),
    "customer_delayed": Rule(NORMAL, (ESTIMATOR,), "status_change"),
    "customer_not_moving": Rule(NORMAL, (ESTIMATOR,), "status_change"),
    "proposal_deleted": Rule(NORMAL, (ESTIMATOR, CREATOR),
                             words="Proposal deleted in the portal"),
    "deposit_invoice": Rule(INFO, (BILLING,)),
    "deposit_received": Rule(NORMAL, (ESTIMATOR, BILLING, COMPANY_OWNER), "deposit_received"),
    "contacts_received": Rule(NORMAL, (ESTIMATOR, COMPANY_OWNER), "contacts"),
    # ── chasing (#975): the portal's follow-up worker, and a Revision over an approval ──
    "decide_scopes": Rule(NORMAL, (ESTIMATOR,)),             # each "Decide the other scopes"
    "followups_done": Rule(NORMAL, (ESTIMATOR,)),            # "Follow-ups done, call them now"
    "approval_cleared": Rule(NORMAL, (ESTIMATOR, BILLING)),  # a deposit was already in
    # ── the worker's timers (#975, bell_timers) ──
    "question_unanswered": Rule(URGENT, (ESTIMATOR, ESTIMATING_HEAD)),  # 4 office hours
    "deposit_unpaid": Rule(NORMAL, (BILLING,)),              # 7 days after approval
    # ── bid dates ──
    "bid_date_soon": Rule(NORMAL, (ESTIMATOR,)),
    "bid_date_today": Rule(URGENT, (ESTIMATOR,)),
    "bid_date_overdue": Rule(URGENT, (ESTIMATOR,)),
    "no_bid_date": Rule(INFO, (ESTIMATOR,), words="No bid date set"),
    # ── a pause or an On hold until-date has ended (#972) ──
    "hold_ended": Rule(NORMAL, (ESTIMATOR,)),
    # ── Basisboard and Leads (#973: read on the worker's office-hours clock) ──
    "basisboard_awarded": Rule(NORMAL, (ESTIMATING_HEAD,)),
    "basisboard_moved": Rule(INFO, (ESTIMATING_HEAD,)),         # one item per sweep, new ones too
    "basisboard_new": Rule(INFO, (ESTIMATING_HEAD,)),
    "basisboard_no_project": Rule(NORMAL, (ESTIMATING_HEAD,)),  # on the Bid Calendar, no Project
    "lead_new": Rule(INFO, (ESTIMATING_HEAD,)),
    "lead_pursue": Rule(NORMAL, (ESTIMATING_HEAD,)),            # a Lead scored "pursue"
    "lead_estimate": Rule(NORMAL, (ESTIMATING_HEAD,)),
    # ── what staff do in this tool, recorded the moment it happens ──
    "assigned": Rule(NORMAL, (NEW_ESTIMATOR,), words="Assigned to you"),
    "trashed": Rule(NORMAL, (ESTIMATOR, CREATOR), words="Moved to the Trash"),
    "won_by_hand": Rule(NORMAL, (COMPANY_OWNER,), words="Marked Won"),
    "handed_off": Rule(NORMAL, (COMPANY_OWNER,), words="Handed off"),
    "on_hold": Rule(NORMAL, (COMPANY_OWNER,), words="Put On hold"),
    "brought_back": Rule(INFO, (ESTIMATOR,), words="Brought back by staff"),
    "closed_lost": Rule(INFO, (ESTIMATOR,), words="Closed Lost before it was sent"),
    "reactivated": Rule(INFO, (ESTIMATOR,), words="Reopened by staff"),
    "to_dropbox": Rule(INFO, (ESTIMATOR,), words="Filed to Dropbox"),
    "marked_test": Rule(INFO, (ESTIMATOR,), words="Filed as a Test Project"),
    "marked_real": Rule(INFO, (ESTIMATOR,), words="Filed back with the real bids"),
    # ── the BD CRM (#979): each to its one person, never anyone else (decisions 17 and 21) ──
    "bd_calls_due": Rule(NORMAL, (PERSON,)),          # the morning list of This Week's calls due
    "bd_contact_given": Rule(NORMAL, (PERSON,)),      # PERSON: the new salesperson
    "gmail_ended": Rule(NORMAL, (PERSON,)),           # PERSON: whoever owns the connection
    "bd_friday_built": Rule(INFO, (PERSON,)),
    "bd_next_step_pending": Rule(INFO, (PERSON,)),    # a call summary's suggestion waits
}


def level_of(rule: str) -> str:
    """A rule's level; Info for anything this table does not know."""
    found = RULES.get(rule)
    return found.level if found else INFO


@dataclass
class Facts:
    """What routing needs to know about one event, gathered by the caller."""
    estimator: str = ""
    creator: str = ""
    new_estimator: str = ""
    person: str = ""                                  # a BD item's one person (#979)
    actor: str = ""                                   # the staff member who caused it, if any
    roles: Mapping[str, Sequence[str]] = field(default_factory=dict)
    step_opt_ins: Mapping[str, Sequence[str]] = field(default_factory=dict)  # step -> people
    project_adds: Sequence[str] = ()                  # people added to this one Project
    project_mutes: Sequence[str] = ()                 # people muted on this one Project


def _email(value: object) -> str:
    return value.strip().lower() if isinstance(value, str) else ""


def _people(values: Iterable[object]) -> List[str]:
    return [e for e in (_email(v) for v in values or ()) if e]


def route(rule: str, facts: Facts) -> List[Tuple[str, str]]:
    """[(person, level)] for one event under `rule`, each person once, in a stable order. An
    unknown rule reaches nobody: a new kind of event has to be given recipients on purpose."""
    found = RULES.get(rule)
    if found is None:
        return []
    named = {ESTIMATOR: [facts.estimator], CREATOR: [facts.creator],
             NEW_ESTIMATOR: [facts.new_estimator], PERSON: [facts.person]}
    who: List[str] = []
    for to in found.to:
        who.extend(_people(named.get(to, facts.roles.get(to, ()))))
    if found.step:
        who.extend(_people(facts.step_opt_ins.get(found.step, ())))
        who.extend(_people(facts.project_adds))
    muted = set(_people(facts.project_mutes))
    actor = _email(facts.actor)
    out: List[Tuple[str, str]] = []
    seen = set()
    for person in who:
        if person in seen:
            continue
        seen.add(person)
        if actor and person == actor:
            continue                      # your own action is not news to you
        if person in muted and _RANK[found.level] < _RANK[URGENT]:
            continue                      # a mute silences Normal and Info, never Urgent
        out.append((person, found.level))
    return out
