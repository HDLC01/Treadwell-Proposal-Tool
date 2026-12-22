"""The Urgent email (#976, spec #967, decisions 2 and 9). The words are GLOSSARY.md's.

The notification worker calls send_due() on every tick, after it has recorded what is new. Each
Urgent row (notification_store) carries the time its email is due:

  * a person with a sign-in: 15 minutes after the bell got it (notification_store.EMAIL_AFTER), and
    only if the card is still unread then. Read within 15 minutes means no email. A pop-up closed
    without opening the card is seen, not read, and is still emailed;
  * a person with no sign-in (on a role list, with no Treadwell account at all; a paused or banned
    account is somebody who has left and gets nothing): at once, since there is no card to read.
    Their row is only the email's ledger, closed by the system once the email goes;
  * nobody the portal already emailed about the same moment (the outbox row's "emailed" list, where
    a night-time email the portal is holding counts as emailed);
  * QUIET HOURS (project_facts.in_quiet_hours): a weekday 8 PM to 7 AM Central and the whole
    weekend. An email due in them waits until the next weekday 7 AM, and goes then only if the card
    is still unread. The card always shows the real time.

Each row is emailed ONCE: its emailed at is stamped, and it is never chosen again. The email itself
is sent by the portal, which owns the Resend key and the From address: one POST to its staff alert
endpoint (/api/admin/staff-alert) per event and per MAX_PEOPLE people, naming the notify step the
item belongs to (a rule with no step, such as an overdue bid date, is the "bell_alert" step), and
which of them have no sign-in (the portal words their email without "your bell"). The portal sends
one email per person and answers who it reached:

  * a person it did not reach, or a portal that did not answer, is tried again RETRY (15 minutes)
    later;
  * an address it refused as no address, or a request it refused outright (400 or 422), is dropped
    at once: asking again cannot change the answer, and must not hold up anyone else;
  * an email still not sent STALE_AFTER (12 hours) past the time it was first due is dropped. That
    time is counted from the MOMENT itself (the event's occurred at), when it is older than the
    bell's own record of it, so the worker off for a day never sends yesterday's news when it
    catches up, while a Friday-night question still goes on Monday at 7 AM.

SYSTEM ALERTS (#977, decision 22): the rows of a "system" rule (notification_routing) are due at
once, day or night, and are sent through the tool's own email path (system_email), one email per
person, whether or not the portal answers: "Can't reach the portal" must not wait on the portal.
They follow the same once-only, retry and 12-hour rules. A "night" rule (ACH refused, a signed
contract not built) goes through the portal like any other, but at once in Quiet hours and never
held by them, and a failed send is tried again 15 minutes later, not at 7 AM.

Launch day stays quiet: the rows recorded as the first run's baseline are given as seen and never
carry a due time.

THE SWITCHES: BELL_URGENT_EMAIL_ENABLED on | off (default ON; staging's compose keeps it OFF unless
the box's .env switches it on): the emails through the portal. BELL_SYSTEM_EMAIL_ENABLED
(system_email; default ON, staging OFF): the System alerts through the tool's own path.
BELL_URGENT_EMAIL_NEEDS_ONLY on | off (default OFF; staging's compose sets it ON): when on, nothing
is sent (either path) unless BELL_WORKER_ONLY names the people this server may email, so switching
the email on there without the fixture list emails nobody. The worker off
(BELL_WORKER_ENABLED) sends nothing either, and BELL_WORKER_ONLY limits the email to those people
too: anyone else's row is dropped, never sent.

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
import system_email

log = logging.getLogger("treadwell.bell_email")

PATH = "/api/admin/staff-alert"
ALERT_STEP = "bell_alert"
RETRY = timedelta(minutes=15)
STALE_AFTER = timedelta(hours=12)
MAX_PEOPLE = 20                        # the portal's limit on one alert request
_REFUSED = (400, 422)                  # the portal refused the request itself: never asked again


def _on(name: str, default: str) -> bool:
    return (os.environ.get(name) or default).strip().lower() not in ("off", "0", "false", "no", "")


def enabled() -> bool:
    """ON unless switched off (see the module docstring)."""
    return _on("BELL_URGENT_EMAIL_ENABLED", "on")


def needs_only() -> bool:
    """BELL_URGENT_EMAIL_NEEDS_ONLY: OFF unless switched on (staging's compose switches it on)."""
    return _on("BELL_URGENT_EMAIL_NEEDS_ONLY", "off")


def _when(value: Any) -> Optional[datetime]:
    return project_facts.to_central(value) if value else None


def _step(ev: Mapping[str, Any]) -> str:
    data = ev.get("data") or {}
    rule = routing.RULES.get(str(data.get("rule") or ev.get("type") or ""))
    return (rule.step if rule and rule.step else None) or ALERT_STEP


def _way(ev: Mapping[str, Any]) -> str:
    data = ev.get("data") or {}
    return routing.email_way(str(data.get("rule") or ev.get("type") or ""))


def _first_due(row: Mapping[str, Any], email_only: bool) -> Optional[datetime]:
    """When this row's email was first due, before any retry: the stale clock runs from here. From
    the moment itself when the bell recorded it late (a catch-up), else from the bell's record."""
    made = _when(row.get("created_at"))
    happened = _when((row.get("event") or {}).get("occurred_at"))
    if happened is not None and (made is None or happened < made):
        made = happened
    if made is None:
        return _when(row.get("email_due_at"))
    way = _way(row.get("event") or {})
    if email_only:
        return made if way in ("system", "night") else project_facts.after_quiet_hours(made)
    return store.email_due(store.URGENT, made, way)


def _payload(ev: Mapping[str, Any], to: List[str], no_sign_in: List[str]) -> Dict[str, Any]:
    data = ev.get("data") or {}
    return {"step": _step(ev), "to": to, "no_sign_in": no_sign_in,
            "title": str(data.get("title") or "A project"),
            "body": str(data.get("body") or ""),
            "link": str(data.get("link") or ""),
            "proposal_id": ev.get("proposal_id") or None,
            "is_test": bool(ev.get("is_test") or data.get("is_test"))}


def _groups(rows: List[Dict[str, Any]]) -> List[List[Dict[str, Any]]]:
    """One event's rows, at most MAX_PEOPLE people a request."""
    by_person: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        by_person.setdefault(r["person_email"], []).append(r)
    people = sorted(by_person)
    return [[r for p in people[i:i + MAX_PEOPLE] for r in by_person[p]]
            for i in range(0, len(people), MAX_PEOPLE)]


def send_due(now: datetime) -> Dict[str, int]:
    """Email every Urgent row whose time has come (see the module docstring). Answers counts.
    Raises NotSetUp; any other failure leaves the rows for the next tick."""
    out = {"emailed": 0, "put_off": 0, "dropped": 0}
    via_portal, via_tool = enabled(), system_email.enabled()
    if not (via_portal or via_tool):
        return out
    only = bell.only_people()
    if only is None and needs_only():
        return out
    portal = bell._HOOKS.get("portal")
    via_portal = via_portal and portal is not None and bell._portal_configured()
    rows = store.due_emails(now)
    if not rows:
        return out
    by_event: Dict[int, List[Dict[str, Any]]] = {}
    system: List[Dict[str, Any]] = []
    drop: List[Any] = []
    drop_close: List[Any] = []

    def _drop(group: List[Dict[str, Any]]) -> None:
        drop.extend(r["id"] for r in group)
        drop_close.extend(r["id"] for r in group if r["outside"])

    for r in rows:
        ev = r["event"]
        outside = r["person_email"] in set((ev.get("data") or {}).get("email_only") or [])
        r["outside"] = outside
        first = _first_due(r, outside)
        if (only is not None and r["person_email"] not in only) or (
                first is not None and now > first + STALE_AFTER):
            _drop([r])
            continue
        if _way(ev) == "system":
            if via_tool:
                system.append(r)
        elif via_portal:
            by_event.setdefault(int(r["event_id"]), []).append(r)
    for r in system:
        data = r["event"].get("data") or {}
        if system_email.send(r["person_email"], str(data.get("title") or "System alert"),
                             str(data.get("body") or ""), str(data.get("link") or "")):
            store.mark_emailed([r["id"]], now, close=[r["id"]] if r["outside"] else [])
            out["emailed"] += 1
        else:
            store.put_off_email([r["id"]], now + RETRY)     # never held by quiet hours
            out["put_off"] += 1
    again = project_facts.after_quiet_hours(now + RETRY)
    for rows_of_event in by_event.values():
        for group in _groups(rows_of_event):
            ev = group[0]["event"]
            later = now + RETRY if _way(ev) == "night" else again
            to = sorted({r["person_email"] for r in group})
            no_sign_in = sorted({r["person_email"] for r in group if r["outside"]})
            try:
                answer = portal(PATH, "POST", _payload(ev, to, no_sign_in)) or {}
            except Exception as exc:  # noqa: BLE001 - asked again after RETRY, unless refused
                if getattr(exc, "status_code", None) in _REFUSED:
                    log.warning("bell: the portal refused an Urgent email (%s)",
                                getattr(exc, "status_code", ""))
                    _drop(group)
                    continue
                log.warning("bell: the Urgent email was not sent (%s)", type(exc).__name__)
                answer = None
            if not answer or answer.get("switched_off") or not answer.get("ok", True):
                store.put_off_email([r["id"] for r in group], later)
                out["put_off"] += len(group)
                continue
            reached = {str(e).strip().lower() for e in answer.get("emailed") or []}
            refused = {str(e).strip().lower() for e in answer.get("invalid") or []} - reached
            sent = [r for r in group if r["person_email"] in reached]
            _drop([r for r in group if r["person_email"] in refused])
            rest = [r["id"] for r in group
                    if r["person_email"] not in reached and r["person_email"] not in refused]
            if sent:
                store.mark_emailed([r["id"] for r in sent], now,
                                   close=[r["id"] for r in sent if r["outside"]])
                out["emailed"] += len(sent)
            if rest:
                store.put_off_email(rest, later)
                out["put_off"] += len(rest)
    if drop:
        store.drop_email(drop, now, close=drop_close)
        out["dropped"] = len(drop)
    if out["put_off"] or out["dropped"]:
        log.info("bell: Urgent email emailed=%d put_off=%d dropped=%d",
                 out["emailed"], out["put_off"], out["dropped"])
    return out
