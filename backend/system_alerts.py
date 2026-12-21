"""System alerts, and the admin's other items (#977, spec #967, decisions 6, 10, 11 and 22).

The words are GLOSSARY.md's (System alert, Bell, Urgent, Normal, Info).

A SYSTEM ALERT is Urgent, goes to the System alerts role list only (the admin), and is emailed at once,
day or night, through the tool's own email path (notification_routing's "system" rule, bell_email,
system_email), so it reaches the admin even with the portal down. One per OUTAGE of one source:

  claude           the Claude sign-in (CLAUDE_CODE_OAUTH_TOKEN) was refused: Autofill, Lead scoring,
                   the digest and Call summaries stop. main._autofill_via_cli says so.
  raken            the Raken sign-in was refused at renewal (raken._renew).
  google           the Google calendar sign-in for Project Analytics was refused (project_calendar).
  basisboard       BasisBoard answered "too many requests" again 10 minutes or more after it first
                   did, with nothing good in between (basisboard_client): a short burst is not a
                   cut-off.
  followup_worker  the portal's follow-up worker has not stamped its heartbeat for 3 of its ticks
                   (at least 30 minutes) while it is switched on (check_followup_worker).
  backup           the twice-daily backup has left no success stamp for BELL_BACKUP_STALE_HOURS
                   (14, decision 11; check_backup).
  portal           the portal has not answered for 30 minutes (decision 10; the worker's health).

trouble(source) is called wherever the failure is seen; ok(source) wherever it works again. The first
trouble starts the outage; the alert is recorded once the outage is `after` old (at once for a
refused sign-in). ok() ends it: the alert is marked read by the system and the admin gets an Info
"working again" line on the same card. A later failure is a new outage and a new alert. The state
is kept in notification_sources ("alert:<source>": first_failure_at, and which alert was raised in
read_cursor), so a restart neither forgets an outage nor alerts it twice, and in this process's
memory, so ok() on a hot path (every BasisBoard request) costs nothing while nothing is wrong.

THE ADMIN'S OTHER ITEMS (note): Normal for a morning Raken refresh that failed (pva_refresh_worker)
and a new staff account's first sign-in (main.api_me); Info for a role or access change
(bell.on_tool_event). Each is recorded once under its own key; nobody gets one for their own change.

Never raises: a bell that cannot record must not fail the sign-in, the refresh or the request that
saw the failure. Logs carry fixed text and exception types, never an email, a name or a card's text.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

import notification_routing as routing
import notification_store as store
import project_facts

log = logging.getLogger("proposal_tool.system_alerts")

SOURCE = "system"
ADMIN_PAGE = "/admin.html"
ALERT = "system_alert"
RECOVERED = "system_recovered"

# source -> (the card's title, its line). {since} is a Central time, {hours} the backup window.
WORDS: Dict[str, tuple] = {
    "claude": ("Claude sign-in expired",
               "Autofill, Lead scoring, the 6 AM digest and Call summaries are stopped. Mint a "
               "new token with claude setup-token and put it in the server's settings."),
    "raken": ("Raken sign-in expired",
              "Project Analytics can't read Raken. Connect Raken again on Project Analytics."),
    "google": ("Google calendar sign-in expired",
               "Project Analytics can't read the Treadwell Projects calendar until it is "
               "connected again."),
    "basisboard": ("BasisBoard cut us off",
                   "BasisBoard is refusing our requests (too many). The Lead inbox, the Bid "
                   "Calendar and Analytics are paused until it lets us back in."),
    "followup_worker": ("The portal's follow-up worker stopped",
                        "Customer follow-ups are not going out. It last ran {since}."),
    "backup": ("Backup failed",
               "No backup has finished since {since} ({hours} hours or more)."),
    "portal": ("Can't reach the portal",
               "The bell has not heard from the portal since {since}. Customer news, follow-ups "
               "and team emails may be missing."),
}
RECOVERED_WORDS: Dict[str, str] = {
    "claude": "The Claude sign-in works again",
    "raken": "The Raken sign-in works again",
    "google": "The Google calendar sign-in works again",
    "basisboard": "BasisBoard answers again",
    "followup_worker": "The portal's follow-up worker is running again",
    "backup": "A backup has finished again",
    "portal": "The portal answers again",
}

FOLLOWUP_MIN_SILENCE = timedelta(minutes=30)
BACKUP_STAMP_DEFAULT = "/app/data/backup_last_ok"

_LOCK = threading.RLock()
_STATE: Dict[str, Dict[str, Any]] = {}       # source -> {"first": datetime|None, "alerted": key}


def reset_for_tests() -> None:
    with _LOCK:
        _STATE.clear()


def _row_name(source: str) -> str:
    return "alert:" + source


def _state(source: str) -> Dict[str, Any]:
    """What this process knows of one source's outage, loaded from the store once. A store that
    can't be read reads as no outage (and is not asked again by this process)."""
    with _LOCK:
        known = _STATE.get(source)
        if known is not None:
            return known
    found: Dict[str, Any] = {"first": None, "alerted": None}
    try:
        row = store.source(_row_name(source)) or {}
        found["first"] = project_facts.to_central(row.get("first_failure_at"))
        saved = json.loads(row.get("read_cursor") or "{}")
        if isinstance(saved, dict) and saved.get("alerted"):
            found["alerted"] = str(saved["alerted"])
    except store.NotSetUp:
        pass
    except Exception as exc:  # noqa: BLE001 - see the docstring
        log.warning("system alert: the %s state could not be read (%s)", source,
                    type(exc).__name__)
    with _LOCK:
        return _STATE.setdefault(source, found)


def _save(source: str, st: Dict[str, Any], now: datetime) -> None:
    first = st.get("first")
    store.save_source(_row_name(source), now=now,
                      first_failure_at=first.isoformat() if first else None,
                      read_cursor=json.dumps({"alerted": st.get("alerted")}))


def _clock(when: Optional[datetime], now: datetime) -> str:
    """"2:14 PM" today, "Dec 15, 2:14 PM" before, in Central."""
    if when is None:
        return "a while ago"
    when, now = project_facts.biz_now(when), project_facts.biz_now(now)
    clock = when.strftime("%I:%M %p").lstrip("0")
    if when.date() == now.date():
        return clock
    return "%s %d, %s" % (when.strftime("%b"), when.day, clock)


def _event(rule: str, subject_key: str, key: str, title: str, body: str, at: datetime, *,
           actor: str = "", link: str = ADMIN_PAGE) -> Dict[str, Any]:
    """One event for the System alerts list, on the card (system, subject_key)."""
    import bell                      # here: bell imports what imports this module
    staff = bell.staff_or_none()
    routed = routing.route(rule, routing.Facts(roles=bell._roles(), actor=actor))
    return {
        "type": rule, "level": routing.level_of(rule),
        "subject_kind": "system", "subject_key": subject_key,
        "actor_kind": "staff" if actor else "system", "actor_email": actor or None,
        "occurred_at": at.isoformat(), "source": SOURCE, "source_key": key,
        "data": {"title": title, "body": body, "icon": "warning", "link": link, "rule": rule,
                 "page": ADMIN_PAGE, "email_only": bell._email_only(routed, staff)},
        "is_test": False,
        "to": bell.only_staff(routed, staff),
    }


def trouble(source: str, now: Optional[datetime] = None, *,
            after: timedelta = timedelta(0), since: Optional[datetime] = None,
            hours: Optional[int] = None) -> bool:
    """A failure of `source` was seen. Records its System alert once the outage is `after` old,
    once per outage. `since` is what the line says it last worked (default: the outage's start).
    Answers whether an alert was recorded now. Never raises."""
    if source not in WORDS:
        return False
    now = now or project_facts.now_utc()
    try:
        with _LOCK:
            st = _state(source)
            if st["first"] is None:
                st["first"] = now
                _save(source, st, now)
            if st["alerted"] or now - st["first"] < after:
                return False
            key = "system:%s:%s" % (source, st["first"].isoformat())
            title, body = WORDS[source]
            body = body.format(since=_clock(since or st["first"], now), hours=hours or "")
            store.record([_event(ALERT, source, key, title, body, now)], now=now)
            st["alerted"] = key
            _save(source, st, now)
        log.warning("system alert: %s", source)
        return True
    except store.NotSetUp:
        return False
    except Exception as exc:  # noqa: BLE001 - see the docstring
        log.warning("system alert: %s was not recorded (%s)", source, type(exc).__name__)
        return False


def ok(source: str, now: Optional[datetime] = None) -> bool:
    """`source` works. Ends an open outage: its alert is read by the system and the admin gets an
    Info line that it recovered. Answers whether an outage ended. Never raises; costs nothing
    while there is no outage."""
    with _LOCK:
        known = _STATE.get(source)
        if known is not None and known.get("first") is None:
            return False
    now = now or project_facts.now_utc()
    try:
        with _LOCK:
            st = _state(source)
            if st["first"] is None:
                return False
            alerted = st.get("alerted")
            if alerted:
                found = store.find_events([ALERT], source=SOURCE)
                store.close_events([e["id"] for e in found if e.get("source_key") == alerted],
                                   now=now)
                title = RECOVERED_WORDS.get(source, "Working again")
                store.record([_event(RECOVERED, source, alerted + ":recovered", title,
                                     "Down since %s." % _clock(st["first"], now), now)], now=now)
            st["first"], st["alerted"] = None, None
            _save(source, st, now)
        log.info("system alert: %s works again", source)
        return True
    except store.NotSetUp:
        return False
    except Exception as exc:  # noqa: BLE001 - tried again the next time it works
        log.warning("system alert: %s recovery was not recorded (%s)", source, type(exc).__name__)
        return False


def note(rule: str, subject_key: str, key: str, title: str, body: str = "", *,
         now: Optional[datetime] = None, actor: str = "", link: str = ADMIN_PAGE) -> int:
    """One of the admin's other items (a Normal or Info rule of the System alerts list), recorded
    once under `key`. Nobody gets one for what they did themselves (`actor`). Answers how many were
    new. Never raises."""
    now = now or project_facts.now_utc()
    try:
        return store.record([_event(rule, subject_key, key, title, body, now, actor=actor,
                                    link=link)], now=now)
    except store.NotSetUp:
        return 0
    except Exception as exc:  # noqa: BLE001 - see the docstring
        log.warning("system alert: a %s item was not recorded (%s)", rule, type(exc).__name__)
        return 0


# ── the checks the notification worker runs ──────────────────────────────────
def check_followup_worker(state: Any, now: datetime) -> None:
    """The portal's follow-up worker, from the heartbeat its status read carries: stopped when it is
    switched on and has not ticked for 3 of its ticks (at least 30 minutes). No heartbeat at all (an
    older portal, or a worker switched off) is not an alert."""
    if not isinstance(state, Mapping) or not state.get("enabled"):
        return
    beat = project_facts.to_central(state.get("heartbeat_at"))
    if beat is None:
        return
    try:
        tick = max(60, int(state.get("tick_seconds") or 900))
    except (TypeError, ValueError):
        tick = 900
    if now - beat > max(FOLLOWUP_MIN_SILENCE, timedelta(seconds=3 * tick)):
        trouble("followup_worker", now, since=beat)
    else:
        ok("followup_worker", now)


def backup_stale_hours() -> int:
    try:
        return max(1, min(24 * 14, int(os.environ.get("BELL_BACKUP_STALE_HOURS") or 14)))
    except (TypeError, ValueError):
        return 14


def _backup_stamp() -> Optional[datetime]:
    """When the last backup finished: the stamp file's first line (an ISO time), else its time on
    disk. None when there is no stamp (the backup script has not been taught to leave one yet)."""
    path = Path((os.environ.get("BELL_BACKUP_STAMP") or BACKUP_STAMP_DEFAULT).strip())
    try:
        if not path.is_file():
            return None
        text = path.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        found = project_facts.to_central(text[0].strip()) if text else None
        if found is not None:
            return found
        return project_facts.to_central(
            datetime.fromtimestamp(path.stat().st_mtime, tz=project_facts.biz_tz()).isoformat())
    except OSError as exc:
        log.warning("system alert: the backup stamp could not be read (%s)", type(exc).__name__)
        return None


def check_backup(now: datetime) -> None:
    """Decision 11: each backup run leaves a success stamp; none for BELL_BACKUP_STALE_HOURS is a
    System alert. No stamp file at all is "not set up", never an alert."""
    stamp = _backup_stamp()
    if stamp is None:
        return
    hours = backup_stale_hours()
    if now - stamp > timedelta(hours=hours):
        trouble("backup", now, since=stamp, hours=hours)
    else:
        ok("backup", now)
