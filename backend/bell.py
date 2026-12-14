"""The bell's feed (#969, spec #967): today's items, recorded once, read per person.

THIS TICKET IS THE TRACER. Each person gets their own read state; nothing else about WHAT the bell
says changes yet:

  * today's item builder (notifications.collect_items) still runs on the feed request, and each
    item goes into the notification store under a unique source key (its item id), so asking
    again never records it twice;
  * every item goes to every active staff member, as today. Routing by the Project's estimator
    and the role lists is #970;
  * the first run records everything as already seen, so launch day is quiet;
  * the old /api/notifications and /api/notifications/seen routes are untouched, for tabs opened
    before this shipped.

The person is always the verified sign-in (main.py passes it from the auth gate); an email the
browser sends is never read. Levels follow the routing tables of #967 so the badge counts what it
will count once routing lands: a Customer's message, an approval and a bid date today or overdue
are Urgent; an opened Proposal, a deposit received, contacts, a follow-up decision, a bid date
within 7 days, a Basisboard award and an estimate drafted from a Lead are Normal; everything else
is Info and never counted.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Mapping, Optional

import drafts as drafts_mod
import notification_store as store
import notifications
import profiles
import project_facts

log = logging.getLogger("proposal_tool.bell")

SOURCE = "bell_items"           # today's item builder, as one source in the store
NOT_SET_UP = "The bell isn't set up on this server yet. Nothing is lost: it starts once it is."

_URGENT, _NORMAL, _INFO = store.URGENT, store.NORMAL, store.INFO

# kind -> level, for the kinds whose level does not depend on which step it is.
_KIND_LEVEL = {
    "portal_message": _URGENT,      # a Customer's question, or deposit details
    "deadline_overdue": _URGENT,
    "deadline_today": _URGENT,
    "deadline_soon": _NORMAL,
    "deadline_none": _INFO,
    "followup_task": _NORMAL,       # Decide the other scopes
    "pipeline_awarded": _NORMAL,
    "pipeline_stage": _INFO,
    "pipeline_new": _INFO,
    "lead_new": _INFO,
    "lead_estimate": _NORMAL,
    "to_dropbox": _INFO,
}
# A CRM step's level is the step's: the item id carries the field and the value.
_STEP_LEVEL = {
    "crm:proposal_status:viewed:": _NORMAL,
    "crm:proposal_status:approved:": _URGENT,
    "crm:deposit_status:received:": _NORMAL,
    "crm:contacts_status:received:": _NORMAL,
}
_CUSTOMER_STEPS = ("crm:proposal_status:viewed:", "crm:proposal_status:approved:",
                   "crm:contacts_status:received:")


def level_of(item: Mapping[str, Any]) -> str:
    kind = str(item.get("kind") or "")
    if kind == "crm_step":
        iid = str(item.get("id") or "")
        for prefix, level in _STEP_LEVEL.items():
            if iid.startswith(prefix):
                return level
        return _INFO
    return _KIND_LEVEL.get(kind, _INFO)


# A bid date item, recorded once: when it started (days from the bid date) and words that stay
# true after that day. The builder's own words count days ("Overdue by 1 day"), which a line
# recorded once would freeze.
_DEADLINE_LINE = {
    "deadline_soon": (-7, "Due soon ({day})"),
    "deadline_today": (0, "Due today ({day})"),
    "deadline_overdue": (1, "Overdue (bid date {day})"),
}


def _due(item: Mapping[str, Any]) -> Optional[date]:
    try:
        return date.fromisoformat(str(item.get("due") or "")[:10])
    except ValueError:
        return None


def _actor_kind(item: Mapping[str, Any]) -> str:
    iid = str(item.get("id") or "")
    if item.get("kind") == "portal_message" or iid.startswith(_CUSTOMER_STEPS):
        return "customer"
    if iid.startswith(("dev:", "dbx:")):
        return "staff"
    return "system"


def to_events(items: Iterable[Mapping[str, Any]],
              summaries: Iterable[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Today's items as store events. All news on one Project shares its Project key (scope group,
    else parent Proposal, else the Proposal), so it lands on one card; a Basisboard opportunity and
    a Lead are their own subjects; anything else is its own card."""
    summaries = list(summaries)
    by_id = {str(s.get("id")): s for s in summaries if s.get("id")}
    groups = project_facts.scope_groups(summaries)
    now = project_facts.now_utc()
    out: List[Dict[str, Any]] = []
    for it in items:
        key = str(it.get("id") or "")
        if not key:
            continue
        pid = str(it.get("proposal_id") or "").strip()
        ref = str(it.get("ref") or "").strip()
        summary = by_id.get(pid) if pid else None
        project_key = ""
        if pid:
            project_key = project_facts.project_key_of(summary or {"id": pid}, groups)
        kind = str(it.get("kind") or "")
        if project_key:
            subject = ("project", project_key)
        elif ref and kind.startswith("pipeline_"):
            subject = ("basisboard", ref)
        elif ref and kind == "lead_new":
            subject = ("lead", ref)
        else:
            subject = ("item", key)
        occurred = project_facts.to_central(it.get("ts")) or now
        body = it.get("body") or ""
        due = _due(it) if kind in _DEADLINE_LINE else None
        if due is not None:
            # A bid date is a calendar day in Central, never UTC midnight (the evening before).
            # The date is in the key, so a moved bid date is new news on the same card.
            offset, words = _DEADLINE_LINE[kind]
            occurred = project_facts.to_central((due + timedelta(days=offset)).isoformat())
            body = words.format(day="%s %d" % (due.strftime("%b"), due.day))
            key = "%s:%s" % (key, due.isoformat())
        out.append({
            "type": kind or "item",
            "level": level_of(it),
            "subject_kind": subject[0],
            "subject_key": subject[1],
            "project_key": project_key or None,
            "proposal_id": pid or None,
            "actor_kind": _actor_kind(it),
            "occurred_at": occurred.isoformat(),
            "source": SOURCE,
            "source_key": key,
            "data": {"title": it.get("title") or "", "body": body,
                     "icon": it.get("icon") or "info", "link": it.get("link") or ""},
            "is_test": bool((summary or {}).get("is_test")),
        })
    return out


# ── who gets today's items: every active staff member ─────────────────────
_STAFF_TTL_S = 60
_STAFF: Dict[str, Any] = {"at": 0.0, "emails": None}
_STAFF_LOCK = threading.Lock()


def active_staff() -> List[str]:
    """Every active staff account's email (not paused, not banned), read at most once a minute."""
    with _STAFF_LOCK:
        if _STAFF["emails"] is not None and time.monotonic() - _STAFF["at"] < _STAFF_TTL_S:
            return list(_STAFF["emails"])
    rows = profiles.list_users()
    emails = sorted({(u.get("email") or "").strip().lower() for u in rows
                     if (u.get("status") or "active") == "active" and not u.get("banned_at")
                     and (u.get("email") or "").strip()})
    with _STAFF_LOCK:
        _STAFF.update(at=time.monotonic(), emails=emails)
    return list(emails)


def reset_for_tests() -> None:
    with _STAFF_LOCK:
        _STAFF.update(at=0.0, emails=None)


# ── the feed ──────────────────────────────────────────────────────────────
def _record_todays_items(person: str) -> None:
    """Run today's builder and record what is new. The first run is the baseline: everything that
    already exists is recorded as seen, so nobody's badge starts at sixty. Raises NotSetUp."""
    first = store.source(SOURCE) is None
    try:
        summaries = drafts_mod.list_drafts()
    except Exception as exc:  # noqa: BLE001 - the bell shows what it has
        log.warning("bell: the drafts list could not be read (%s)", type(exc).__name__)
        summaries = []
    items, _ = notifications.collect_items(summaries)
    people = set(active_staff())
    people.add(person)
    store.record(to_events(items, summaries), sorted(people), seen=first)
    if first:
        now = project_facts.now_utc()
        store.save_source(SOURCE, now=now, baseline_at=now.isoformat(),
                          last_good_at=now.isoformat())


def not_set_up() -> Dict[str, Any]:
    return {"ok": True, "set_up": False, "note": NOT_SET_UP, "cards": [], "badge": 0}


def feed(person: str, now: Optional[datetime] = None) -> Dict[str, Any]:
    """The bell for one signed-in person. Never raises for a missing table: that is "not set up"."""
    person = (person or "").strip().lower()
    try:
        try:
            _record_todays_items(person)
        except store.NotSetUp:
            raise
        except Exception as exc:  # noqa: BLE001 - a builder failure still shows the stored cards
            log.warning("bell: today's items were not recorded (%s)", type(exc).__name__)
        out = store.feed(person, now=now)
    except store.NotSetUp:
        return not_set_up()
    return {"ok": True, "set_up": True, **out}
