"""System alerts, and the admin's other items (#977, spec #967, decisions 6, 10, 11 and 22).

The words are GLOSSARY.md's (System alert, Bell, Urgent, Normal, Info).

A SYSTEM ALERT is Urgent, goes to the System alerts role list only (the admin), and is emailed at once,
day or night, through the tool's own email path (notification_routing's "system" rule, bell_email,
system_email), so it reaches the admin even with the portal down. One per OUTAGE of one source:

  claude           the Claude sign-in (CLAUDE_CODE_OAUTH_TOKEN) was refused: Autofill, Lead scoring,
                   the digest, Call summaries and BD's Find email stop. main._autofill_via_cli and
                   claude_web_runner say so (claude_ran).
  raken            the Raken sign-in was refused at renewal (raken.access_token).
  google           the Google calendar sign-in for Project Analytics was refused (project_calendar).
  basisboard       BasisBoard answered "too many requests" again 10 minutes or more after it first
                   did, with nothing good in between (basisboard_client): a short burst is not a
                   cut-off.
  basisboard_down  BasisBoard has not answered for 30 minutes (server errors, timeouts, its key
                   refused; decision 10, the same as the portal): the Lead inbox reads it too.
  followup_worker  the portal's follow-up worker has not stamped its heartbeat for 3 of its ticks
                   (at least 30 minutes) while it is switched on (check_followup_worker).
  backup           a scheduled backup run has left no success stamp (check_backup).
  portal           the portal has not answered for 30 minutes (decision 10; the worker's health).

trouble(source) is called wherever the failure is seen; ok(source) wherever it works again. The first
trouble starts the outage; the alert is recorded once the outage is `after` old (at once for a
refused sign-in). With a `gap`, a failure seen that long after the last one, before any alert,
starts the outage again: a source read only in office hours does not carry last night's failure into
the morning. ok() ends it: the alert is marked read by the system and the admin gets an Info "working
again" line on the same card. A later failure is a new outage and a new alert. The state is kept in
notification_sources ("alert:<source>": first_failure_at, and which alert was raised in
read_cursor), so a restart neither forgets an outage nor alerts it twice, and in this process's
memory, so ok() on a hot path (every BasisBoard request) costs nothing while nothing is wrong.

LOCKS. Each source has its own lock, taken only when its outage starts, is alerted or ends (never on
the hot path), so one slow store write never holds up another source. The callers that keep their own
lock (raken's renewal lock, the calendar's mint lock) call in after releasing it. A store read that
fails is not remembered: the source is asked again a minute later, never taken as "no outage".

THE BACKUP (decision 11, measured against the real schedule): the backup runs at 12 PM and 4 PM
Central on weekdays (BELL_BACKUP_SLOTS), and each run that finishes writes its time to a stamp file
(BELL_BACKUP_STAMP, default /app/data/backup_last_ok). The alert is due when the newest run that should
have finished BELL_BACKUP_GRACE_HOURS (2) ago has no stamp from it or later. A flat 14 hours would
alert every weekday morning (4 PM to noon is 20 hours) and all weekend. No stamp file: not set up,
never an alert.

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
import time as _time
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

import notification_routing as routing
import notification_store as store
import project_facts

log = logging.getLogger("proposal_tool.system_alerts")

SOURCE = "system"
ADMIN_PAGE = "/admin.html"
ALERT = "system_alert"
RECOVERED = "system_recovered"

# source -> (the card's title, its line). {since} and {due} are Central times.
WORDS: Dict[str, tuple] = {
    "claude": ("Claude sign-in expired",
               "Autofill, Lead scoring, the 6 AM digest, Call summaries and Find email are "
               "stopped. Mint a new token with claude setup-token and put it in the server's "
               "settings."),
    "raken": ("Raken sign-in expired",
              "Project Analytics can't read Raken. Connect Raken again on Project Analytics."),
    "google": ("Google calendar sign-in expired",
               "Project Analytics can't read the Treadwell Projects calendar until it is "
               "connected again."),
    "basisboard": ("BasisBoard cut us off",
                   "BasisBoard is refusing our requests (too many). The Lead inbox, the Bid "
                   "Calendar and Analytics are paused until it lets us back in."),
    "basisboard_down": ("Can't reach BasisBoard",
                        "BasisBoard has not answered since {since}. The Lead inbox, the Bid "
                        "Calendar and Analytics may be out of date."),
    "followup_worker": ("The portal's follow-up worker stopped",
                        "Customer follow-ups are not going out. It last ran {since}."),
    "backup": ("Backup failed",
               "No backup has finished since {since}. The {due} backup did not finish."),
    "portal": ("Can't reach the portal",
               "The bell has not heard from the portal since {since}. Customer news, follow-ups "
               "and team emails may be missing."),
}
RECOVERED_WORDS: Dict[str, str] = {
    "claude": "The Claude sign-in works again",
    "raken": "The Raken sign-in works again",
    "google": "The Google calendar sign-in works again",
    "basisboard": "BasisBoard answers again",
    "basisboard_down": "BasisBoard answers again",
    "followup_worker": "The portal's follow-up worker is running again",
    "backup": "A backup has finished again",
    "portal": "The portal answers again",
}

FOLLOWUP_MIN_SILENCE = timedelta(minutes=30)
BACKUP_STAMP_DEFAULT = "/app/data/backup_last_ok"
BACKUP_SLOTS_DEFAULT = "12:00,16:00"
BACKUP_GRACE_DEFAULT = 2
UNREAD_RETRY_S = 60.0                 # a store read that failed is tried again after this

_LOCK = threading.Lock()              # guards the three dicts below; never held across the store
_LOCKS: Dict[str, threading.Lock] = {}
_STATE: Dict[str, Dict[str, Any]] = {}   # source -> {"first", "alerted", "last"}
_UNREAD_UNTIL: Dict[str, float] = {}     # source -> monotonic time its next store read may run


class _Unread(RuntimeError):
    """The store could not be read: nothing is decided until it can be."""


def reset_for_tests() -> None:
    with _LOCK:
        _STATE.clear()
        _LOCKS.clear()
        _UNREAD_UNTIL.clear()


def _row_name(source: str) -> str:
    return "alert:" + source


def _source_lock(source: str) -> threading.Lock:
    with _LOCK:
        return _LOCKS.setdefault(source, threading.Lock())


def _peek(source: str) -> Optional[Dict[str, Any]]:
    with _LOCK:
        return _STATE.get(source)


def _waiting(source: str) -> bool:
    """Is a failed store read still being waited out?"""
    with _LOCK:
        return _time.monotonic() < _UNREAD_UNTIL.get(source, 0.0)


def _state(source: str) -> Dict[str, Any]:
    """What this process knows of one source's outage, loaded from the store once. Call with the
    source's lock held. A store that is not set up reads as no outage; any other failed read raises
    _Unread and is not remembered, so the next call asks again (after UNREAD_RETRY_S)."""
    known = _peek(source)
    if known is not None:
        return known
    found: Dict[str, Any] = {"first": None, "alerted": None, "last": None}
    try:
        row = store.source(_row_name(source)) or {}
        found["first"] = project_facts.to_central(row.get("first_failure_at"))
        saved = json.loads(row.get("read_cursor") or "{}")
        if isinstance(saved, dict):
            if saved.get("alerted"):
                found["alerted"] = str(saved["alerted"])
            found["last"] = project_facts.to_central(saved.get("last"))
    except store.NotSetUp:
        pass
    except Exception as exc:  # noqa: BLE001 - see the docstring
        with _LOCK:
            _UNREAD_UNTIL[source] = _time.monotonic() + UNREAD_RETRY_S
        log.warning("system alert: the %s state could not be read (%s)", source,
                    type(exc).__name__)
        raise _Unread(source) from None
    with _LOCK:
        return _STATE.setdefault(source, found)


def _save(source: str, first: Optional[datetime], alerted: Optional[str],
          last: Optional[datetime], now: datetime) -> None:
    store.save_source(_row_name(source), now=now,
                      first_failure_at=first.isoformat() if first else None,
                      read_cursor=json.dumps({"alerted": alerted,
                                              "last": last.isoformat() if last else None}))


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


def _starts_over(st: Mapping[str, Any], now: datetime, gap: Optional[timedelta]) -> bool:
    """A failure seen `gap` after the last one, with no alert yet: a new outage, not this one."""
    if gap is None or st.get("first") is None or st.get("alerted"):
        return False
    last = st.get("last") or st.get("first")
    return now - last > gap


def trouble(source: str, now: Optional[datetime] = None, *,
            after: timedelta = timedelta(0), since: Optional[datetime] = None,
            due: Optional[datetime] = None, gap: Optional[timedelta] = None) -> bool:
    """A failure of `source` was seen. Records its System alert once the outage is `after` old,
    once per outage. `since` is what the line says it last worked (default: the outage's start);
    `due` the backup run that is missing. Answers whether an alert was recorded now. Never
    raises."""
    if source not in WORDS:
        return False
    now = now or project_facts.now_utc()
    known = _peek(source)
    if known is not None and known["first"] is not None and not _starts_over(known, now, gap) \
            and (known["alerted"] or now - known["first"] < after):
        known["last"] = now          # nothing to write: the outage is known, or not old enough
        return False
    if _waiting(source):
        return False
    try:
        with _source_lock(source):
            st = _state(source)
            if st["first"] is None or _starts_over(st, now, gap):
                _save(source, now, None, now, now)
                st["first"], st["alerted"] = now, None
            st["last"] = now
            if st["alerted"] or now - st["first"] < after:
                return False
            key = "system:%s:%s" % (source, st["first"].isoformat())
            title, body = WORDS[source]
            body = body.format(since=_clock(since or st["first"], now), due=_clock(due, now))
            store.record([_event(ALERT, source, key, title, body, now)], now=now)
            st["alerted"] = key      # before the save: this process never raises it twice
            _save(source, st["first"], key, now, now)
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
    known = _peek(source)
    if known is not None and known.get("first") is None:
        return False
    if _waiting(source):
        return False
    now = now or project_facts.now_utc()
    try:
        with _source_lock(source):
            st = _state(source)
            if st["first"] is None:
                return False
            alerted = st.get("alerted")
            if alerted:
                found = store.find_events([ALERT], source=SOURCE, source_key=alerted)
                store.close_events([e["id"] for e in found if e.get("source_key") == alerted],
                                   now=now)
                title = RECOVERED_WORDS.get(source, "Working again")
                store.record([_event(RECOVERED, source, alerted + ":recovered", title,
                                     "Down since %s." % _clock(st["first"], now), now)], now=now)
            _save(source, None, None, None, now)
            st["first"], st["alerted"], st["last"] = None, None, None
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
    once under `key`. Nobody gets one for what they did themselves (`actor`), and an item nobody
    gets is not recorded at all (the admin's own change is not news on All team either). Answers how
    many were new. Never raises."""
    now = now or project_facts.now_utc()
    try:
        ev = _event(rule, subject_key, key, title, body, now, actor=actor, link=link)
        if not ev["to"] and not ev["data"].get("email_only"):
            return 0
        return store.record([ev], now=now)
    except store.NotSetUp:
        return 0
    except Exception as exc:  # noqa: BLE001 - see the docstring
        log.warning("system alert: a %s item was not recorded (%s)", rule, type(exc).__name__)
        return 0


# ── the Claude sign-in, from either place that runs the CLI ──────────────────
# What the Claude CLI prints when its sign-in is the problem, not the request: an expired or revoked
# CLAUDE_CODE_OAUTH_TOKEN, or no sign-in at all. Matched in lower case.
CLAUDE_SIGN_IN_MARKERS = ("invalid api key", "oauth token has expired", "token has expired",
                          "authentication_error", "authentication failed", "please run /login",
                          "not logged in", "invalid bearer token", "401 unauthorized",
                          "oauth token revoked")


def claude_sign_in_refused(out: str, err: str) -> bool:
    text = ((out or "") + "\n" + (err or "")).lower()
    return any(m in text for m in CLAUDE_SIGN_IN_MARKERS)


def claude_ran(returncode: int, out: str, err: str) -> None:
    """One run of the Claude CLI: a refused sign-in raises the claude alert, a run that worked ends
    it, any other failure says nothing about the sign-in. Never raises."""
    try:
        if returncode == 0:
            ok("claude")
        elif claude_sign_in_refused(out, err):
            trouble("claude")
    except Exception as exc:  # noqa: BLE001 - the alert is not worth the request
        log.warning("system alert: the claude run was not noted (%s)", type(exc).__name__)


# ── the checks the notification worker runs ──────────────────────────────────
def check_followup_worker(beat_state: Any, now: datetime) -> None:
    """The portal's follow-up worker, from the heartbeat its status read carries: stopped when it is
    switched on and has not ticked for 3 of its ticks (at least 30 minutes). No heartbeat at all (an
    older portal, or a worker switched off) is not an alert."""
    if not isinstance(beat_state, Mapping) or not beat_state.get("enabled"):
        return
    beat = project_facts.to_central(beat_state.get("heartbeat_at"))
    if beat is None:
        return
    try:
        tick = max(60, int(beat_state.get("tick_seconds") or 900))
    except (TypeError, ValueError):
        tick = 900
    if now - beat > max(FOLLOWUP_MIN_SILENCE, timedelta(seconds=3 * tick)):
        trouble("followup_worker", now, since=beat)
    else:
        ok("followup_worker", now)


def backup_slots() -> List[time]:
    """BELL_BACKUP_SLOTS: the Central times a weekday backup starts ("12:00,16:00")."""
    out: List[time] = []
    for part in (os.environ.get("BELL_BACKUP_SLOTS") or BACKUP_SLOTS_DEFAULT).split(","):
        try:
            hour, _, minute = part.strip().partition(":")
            out.append(time(int(hour), int(minute or 0)))
        except ValueError:
            continue
    return sorted(set(out)) or [time(12), time(16)]


def backup_grace() -> timedelta:
    """BELL_BACKUP_GRACE_HOURS: how long a run may take before its stamp is missed (2, 1 to 48)."""
    try:
        hours = int(os.environ.get("BELL_BACKUP_GRACE_HOURS") or BACKUP_GRACE_DEFAULT)
    except (TypeError, ValueError):
        hours = BACKUP_GRACE_DEFAULT
    return timedelta(hours=max(1, min(48, hours)))


def backup_due(now: datetime) -> Optional[datetime]:
    """The start of the newest weekday backup run that should have finished by `now` (its start plus
    the grace), in Central. None when there is none in the last two weeks."""
    cutoff = project_facts.biz_now(now) - backup_grace()
    slots = backup_slots()
    day = cutoff.date()
    for _ in range(15):
        if day.weekday() < 5:
            for slot in reversed(slots):
                start = datetime(day.year, day.month, day.day, slot.hour, slot.minute,
                                 tzinfo=project_facts.biz_tz())
                if start <= cutoff:
                    return start
        day -= timedelta(days=1)
    return None


def _backup_stamp() -> Optional[datetime]:
    """When the last backup finished: the stamp file's first line (an ISO time; one with no offset
    is UTC, the server's clock), else its time on disk. None when there is no stamp (the backup
    script has not been taught to leave one yet)."""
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
    """Decision 11, against the schedule: the newest run that should have finished has no stamp from
    it or later, a System alert. No stamp file at all is "not set up", never an alert."""
    stamp = _backup_stamp()
    if stamp is None:
        return
    due = backup_due(now)
    if due is not None and stamp < due:
        trouble("backup", now, since=stamp, due=due)
    else:
        ok("backup", now)
