"""The Urgent email (#976, spec #967, decisions 2 and 9). The words are GLOSSARY.md's.

The notification worker calls send_due() on every tick, after it has recorded what is new. Each
Urgent row (notification_store) carries the time its email is due:

  * a person with a sign-in: 15 minutes after the bell got it (notification_store.EMAIL_AFTER), and
    only if the card is still unread then. Read within 15 minutes means no email. A pop-up closed
    without opening the card is seen, not read, and is still emailed;
  * a person with no sign-in (on a role list, with no Treadwell account): at once, since there is no
    card to read. Their row is only the email's ledger, closed by the system once the email goes;
  * nobody the portal already emailed about the same moment (the outbox row's "emailed" list, where
    a night-time email the portal is holding counts as emailed);
  * QUIET HOURS (project_facts.in_quiet_hours): a weekday 8 PM to 7 AM Central and the whole
    weekend. An email due in them waits until the next weekday 7 AM, and goes then only if the card
    is still unread. The card always shows the real time.

Each row is emailed ONCE: its emailed at is stamped, and it is never chosen again. The email itself
is sent by the portal, which owns the Resend key and the From address: one POST to its staff alert
endpoint (/api/admin/staff-alert) per event, naming the notify step the item belongs to (a rule with
no step, such as an overdue bid date, is the "bell_alert" step). The portal sends one email per
person and answers who it reached. A person it did not reach, or a portal that did not answer, is
tried again RETRY (15 minutes) later. An email still not sent STALE_AFTER (12 hours) past its time
is dropped: the worker off for a day never sends yesterday's news. Launch day stays quiet: the rows
recorded as the first run's baseline are given as seen and never carry a due time.

THE SWITCH: BELL_URGENT_EMAIL_ENABLED on | off (default ON; staging's compose keeps it OFF unless the
box's .env switches it on). The worker off (BELL_WORKER_ENABLED) sends nothing either, and
BELL_WORKER_ONLY limits the email to those people too: anyone else's row is dropped, never sent.

Logs carry fixed text, counts and exception types, never an email, a name or a card's text.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta
from typing import Any, Dict, List, Mapping, Optional

import bell
import notification_routing as routing
import notification_store as store
import project_facts

log = logging.getLogger("treadwell.bell_email")

PATH = "/api/admin/staff-alert"
ALERT_STEP = "bell_alert"
RETRY = timedelta(minutes=15)
STALE_AFTER = timedelta(hours=12)


def enabled() -> bool:
    """ON unless switched off (see the module docstring)."""
    return (os.environ.get("BELL_URGENT_EMAIL_ENABLED") or "on").strip().lower() not in (
        "off", "0", "false", "no")


def _when(value: Any) -> Optional[datetime]:
    return project_facts.to_central(value) if value else None


def _step(ev: Mapping[str, Any]) -> str:
    data = ev.get("data") or {}
    rule = routing.RULES.get(str(data.get("rule") or ev.get("type") or ""))
    return (rule.step if rule and rule.step else None) or ALERT_STEP


def _first_due(row: Mapping[str, Any], email_only: bool) -> Optional[datetime]:
    """When this row's email was first due, before any retry: the stale clock runs from here."""
    made = _when(row.get("created_at"))
    if made is None:
        return _when(row.get("email_due_at"))
    if email_only:
        return project_facts.after_quiet_hours(made)
    return store.email_due(store.URGENT, made)


def _payload(ev: Mapping[str, Any], to: List[str]) -> Dict[str, Any]:
    data = ev.get("data") or {}
    return {"step": _step(ev), "to": to,
            "title": str(data.get("title") or "A project"),
            "body": str(data.get("body") or ""),
            "link": str(data.get("link") or ""),
            "proposal_id": ev.get("proposal_id") or None,
            "is_test": bool(ev.get("is_test") or data.get("is_test"))}


def send_due(now: datetime) -> Dict[str, int]:
    """Email every Urgent row whose time has come (see the module docstring). Answers counts.
    Raises NotSetUp; any other failure leaves the rows for the next tick."""
    out = {"emailed": 0, "put_off": 0, "dropped": 0}
    if not enabled():
        return out
    portal = bell._HOOKS.get("portal")
    if portal is None or not bell._portal_configured():
        return out
    rows = store.due_emails(now)
    if not rows:
        return out
    only = bell.only_people()
    by_event: Dict[int, List[Dict[str, Any]]] = {}
    drop: List[Any] = []
    drop_close: List[Any] = []
    for r in rows:
        ev = r["event"]
        outside = r["person_email"] in set((ev.get("data") or {}).get("email_only") or [])
        r["outside"] = outside
        first = _first_due(r, outside)
        if (only is not None and r["person_email"] not in only) or (
                first is not None and now > first + STALE_AFTER):
            drop.append(r["id"])
            if outside:
                drop_close.append(r["id"])
            continue
        by_event.setdefault(int(r["event_id"]), []).append(r)
    if drop:
        store.drop_email(drop, now, close=drop_close)
        out["dropped"] = len(drop)
    again = project_facts.after_quiet_hours(now + RETRY)
    for group in by_event.values():
        ev = group[0]["event"]
        to = sorted({r["person_email"] for r in group})
        try:
            answer = portal(PATH, "POST", _payload(ev, to)) or {}
        except Exception as exc:  # noqa: BLE001 - asked again after RETRY
            log.warning("bell: the Urgent email was not sent (%s)", type(exc).__name__)
            answer = None
        if not answer or answer.get("switched_off") or not answer.get("ok", True):
            store.put_off_email([r["id"] for r in group], again)
            out["put_off"] += len(group)
            continue
        reached = {str(e).strip().lower() for e in answer.get("emailed") or []}
        sent = [r for r in group if r["person_email"] in reached]
        rest = [r["id"] for r in group if r["person_email"] not in reached]
        if sent:
            store.mark_emailed([r["id"] for r in sent], now,
                               close=[r["id"] for r in sent if r["outside"]])
            out["emailed"] += len(sent)
        if rest:
            store.put_off_email(rest, again)
            out["put_off"] += len(rest)
    if out["put_off"] or out["dropped"]:
        log.info("bell: Urgent email emailed=%d put_off=%d dropped=%d",
                 out["emailed"], out["put_off"], out["dropped"])
    return out
