"""The notification worker (#972, spec #967): the server reads the bell's sources on its own clock.

One daemon thread, started from a startup hook like the 6 AM digest and the 7:30 AM Daily refresh
(backend/digest_worker.py, backend/pva_refresh_worker.py), because the bell must hear a Customer's
10 PM question whether or not anybody has a tab open. The words are GLOSSARY.md's.

EVERY MINUTE, one tick:
  * reads the portal: the Notification Sending roster and the sent Proposals' rows (its slim
    status read, /api/admin/proposal-status, #974), on this thread and never on a request;
  * pulls the portal's staff-event outbox after its cursor (bell_outbox.pull, #974): every
    Customer step and every staff action in the portal, with its actor and its real time, routed
    and recorded;
  * records today's items (bell.record_todays_items): Basisboard and the Lead inbox when they are
    due (below); after a Basisboard read, the Bid Calendar's
    opportunities with no Project (bell.scan_basisboard), and the Lead autopilot is handed the
    inbox it read, and started (leads_worker);
  * keeps the portal's health: when it last answered, and since when it has not;
  * every 5 minutes, and at each Central day boundary, runs the Project scan (bell.scan_projects):
    bid dates, "No bid date set" and holds ending, over every Project. Only with the portal's
    answer from that same tick: only the portal knows what is sent, so while it can't be reached,
    or answers without its rows, the scan waits (it never treats everything as unsent, which would
    raise "Overdue" on sent jobs). The timers run beside it, on the same answer (#975,
    bell_timers.scan): a Customer question with no staff reply for 4 office hours, a deposit not in
    7 days after approval, and the system marking read what has since been answered or paid;
  * once a Central day, the retention job (#974, decision 12 on #967): events and read rows older
    than 90 days are deleted, unread rows of people no longer active are closed
    (notification_store.retention), and the portal is asked to delete the outbox rows the cursor
    passed 30 days ago (bell_outbox.prune_portal);
  * once a Central office day, from 7 AM, the BD morning list (#979, bell_bd.calls_due): one Normal
    item for each salesperson listing their This Week calls due, read from BD's own database (never
    BasisBoard) on a connection closed before anything is recorded. A read that fails waits
    BD_RETRY (15 minutes) before the next try.

SYSTEM ALERTS (#977, system_alerts): the portal down for 30 minutes is one Urgent System alert for
the admin (decision 10), and an Info line when it answers again; every tick also checks the portal
follow-up worker's heartbeat (from the same status read) and the backup's success stamp (decision
11). The alerts are emailed at the end of the tick, at once, through the tool's own path.

THE FEED NEVER CALLS A SOURCE. It reads the store, plus the plain lines this module gives it
(source_lines): "Can't reach the portal since 2:14 PM; items may be missing" once the portal has
failed for 15 minutes (decision 10 on #967), "The bell stopped updating at 9:05 AM" when this thread
has not ticked for 15 minutes, and "News from the portal and Basisboard is switched off" when the
switch is off (the tool's own events, assign, trash, On hold, still record: those are not this
thread's).

BASISBOARD ON ITS OWN CLOCK, WITHIN A DAILY BUDGET (#973, decision 10 on #967; basisboard-429-
outage, basisboard-quota-is-self-inflicted). The account has 10,000 requests a day, and our own
polling once spent them by mid-afternoon. A tick reads Basisboard and the Lead inbox only:
  * in Central office hours (Monday to Friday, 7 AM to 5 PM; project_facts.in_office_hours),
  * BELL_BASISBOARD_EVERY_MIN (15) minutes after its last read, and
  * while the day's spend plus the last read's cost stays within BELL_BASISBOARD_DAILY_BUDGET
    (1,000). The spend is counted in real requests, the worker's own only
    (basisboard_client.metered: a read the board's 60-second cache answers costs nothing, and a
    page or the Analytics refresh asking at the same moment is not charged here), and kept in the
    store (notification_sources, source "basisboard"), so a restart does not start the day again.
    A spent budget is a plain line on the bell until the next Central day (source_lines).
An office day is 40 reads of about 20 requests. No tab, visible or hidden, causes a read, and the
Lead autopilot no longer reads the inbox itself: it works from this read (leads_worker.offer_inbox).
The reads go through the same basisboard_client calls, with their breaker, caches and pacer. The
first read is a baseline: what Basisboard holds then is not news. The board and the Lead inbox
each take their own: one that did not answer then takes it at its next answer (FIRST_READS).

THE SWITCHES:
  BELL_WORKER_ENABLED  on | off  (default ON: the bell gets nothing new without it, and no Urgent
                                  email goes out. It reads only what the feed used to read.)
  BELL_WORKER_ONLY     emails    (bell.only_people: when set, only these people get bell rows, for
                                  staging's fixture users)
  BELL_BASISBOARD_ENABLED       on | off  (default ON: Basisboard and the Lead inbox on the clock
                                           above, and the Lead autopilot started. OFF, or the
                                           worker off, means no Lead is scored by the autopilot:
                                           it works only from this worker's read)
  BELL_BASISBOARD_EVERY_MIN     minutes between reads (default 15, 5 to 240)
  BELL_BASISBOARD_DAILY_BUDGET  requests a Central day (default 1000, 0 to 10000)
  BELL_URGENT_EMAIL_ENABLED     on | off  (default ON: each tick ends by emailing the Urgent rows
                                           whose time has come, through the portal's staff
                                           alert endpoint (#976, bell_email). Staging's
                                           compose defaults it to OFF: it would email real
                                           people)
  BELL_URGENT_EMAIL_NEEDS_ONLY  on | off  (default OFF. Staging's compose sets it ON: the Urgent
                                           email sends nothing unless BELL_WORKER_ONLY names
                                           the fixture users)
  BELL_BD_MORNING_ENABLED       on | off  (default ON: the BD morning list above. Staging's compose
                                           keeps it OFF, whatever its .env says: staging's BD data
                                           holds RJ's real contacts)
Staging's compose keeps the worker and Basisboard off unless the box's .env switches them on:
staging shares prod's Basisboard key, so its reads spend prod's quota.

ONE PROCESS. The Dockerfile runs uvicorn with `--workers 1`: one process, one thread, and the
in-process clock below. A restart forgets it, which costs one early scan and nothing else: every
event has a unique source key. NEVER A THREAD UNDER PYTEST: the tests call tick() directly with a
fake clock.

Logs carry fixed text, counts and exception types, never an email, a name or a card's text.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional

import basisboard_client
import bell
import bell_bd
import bell_email
import bell_outbox
import bell_timers
import leads_worker
import notification_store as store
import project_facts
import system_alerts

log = logging.getLogger("proposal_tool.notification_worker")

TICK_S = 60                                   # the portal's news about every minute
BOOT_DELAY_S = 25                             # let startup finish before the first tick
SCAN_EVERY = timedelta(minutes=5)             # the Project scan, and at each Central day boundary
DOWN_LINE_AFTER = timedelta(minutes=15)       # decision 10: the source-down line after 15 minutes
DOWN_ALERT_AFTER = timedelta(minutes=30)      # decision 10: the admin's System alert after 30
STALLED_AFTER = timedelta(minutes=15)         # no tick for this long: the bell says it stopped
BD_RETRY = timedelta(minutes=15)              # a BD morning list that could not be read waits this long
PORTAL = "portal"                             # the portal, as a source in notification_sources
BASISBOARD = bell.BASISBOARD_SOURCE           # Basisboard: the first read's baseline, today's spend
FIRST_READS = ("pipeline", "inbox")           # each takes its own baseline (_first_reads)

OFF_LINE = ("News from the portal and BasisBoard is switched off on this server; "
            "items may be missing.")
PAUSED_LINE = ("News from BasisBoard and the Lead inbox is paused until tomorrow: today's "
               "request budget is spent.")

_LOCK = threading.Lock()
_TICK_LOCK = threading.Lock()
_START_LOCK = threading.Lock()
_THREAD: Optional[threading.Thread] = None
_CLOCK: Dict[str, Any] = {}                   # see reset_for_tests
_HEALTH: Dict[str, Dict[str, Any]] = {}       # source -> {"first_failure_at": datetime or None}


def reset_for_tests() -> None:
    bell_timers.reset_for_tests()
    system_alerts.reset_for_tests()
    with _LOCK:
        _CLOCK.clear()
        # bb: Basisboard's read clock, loaded from the store once (_bb_state).
        # bd_day: the Central day the BD morning list was read (bd_morning_due); bd_retry_at: not
        # before this moment, after a read that failed or found BD's database behind its code.
        _CLOCK.update(bb=None, scan_at=None, scan_day=None, tick_at=None, bd_day=None,
                      bd_retry_at=None, retention_day=None)
        _HEALTH.clear()


reset_for_tests()


# ── the switch ────────────────────────────────────────────────────────────────
def enabled() -> bool:
    """ON unless switched off (see the module docstring)."""
    return (os.environ.get("BELL_WORKER_ENABLED") or "on").strip().lower() not in (
        "off", "0", "false", "no")


# ── Basisboard: office hours, every 15 minutes, within the day's budget ──────
def _int_env(name: str, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(os.environ.get(name) or default)))
    except (TypeError, ValueError):
        return default


def basisboard_enabled() -> bool:
    """BELL_BASISBOARD_ENABLED: ON unless switched off (staging's compose switches it off)."""
    return (os.environ.get("BELL_BASISBOARD_ENABLED") or "on").strip().lower() not in (
        "off", "0", "false", "no")


def basisboard_every() -> timedelta:
    return timedelta(minutes=_int_env("BELL_BASISBOARD_EVERY_MIN", 15, 5, 240))


def basisboard_budget() -> int:
    return _int_env("BELL_BASISBOARD_DAILY_BUDGET", 1000, 0, 10000)


def _bb_state() -> Dict[str, Any]:
    """Basisboard's read clock: when it was last read, the Central day and that day's spend, the
    last read's cost, which of FIRST_READS have taken their baseline, and when both had. Loaded
    from the store once (a restart keeps the day's spend), then kept here. Raises NotSetUp, and
    whatever reading the store raises."""
    with _LOCK:
        known = _CLOCK["bb"]
    if known is not None:
        return known
    row = store.source(BASISBOARD) or {}
    try:
        saved = json.loads(row.get("read_cursor") or "{}")
    except (TypeError, ValueError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    based = saved.get("based")
    if not isinstance(based, list):
        based = list(FIRST_READS) if row.get("baseline_at") else []
    found = {"at": project_facts.to_central(saved.get("at")), "day": str(saved.get("day") or ""),
             "spent": int(saved.get("spent") or 0), "cost": int(saved.get("cost") or 0),
             "based": [b for b in based if b in FIRST_READS], "baseline_at": row.get("baseline_at")}
    with _LOCK:
        if _CLOCK["bb"] is None:
            _CLOCK["bb"] = found
        return _CLOCK["bb"]


def basisboard_due(now: datetime) -> bool:
    """May this tick read Basisboard and the Lead inbox? Switched on, configured, inside office
    hours, BELL_BASISBOARD_EVERY_MIN after the last read, and the day's spend plus the last read's
    cost within the day's budget (a read that would pass it waits for tomorrow). Raises NotSetUp."""
    if not (basisboard_enabled() and basisboard_client.is_configured()
            and project_facts.in_office_hours(now)):
        return False
    st = _bb_state()
    at = st["at"]
    if at is not None and at <= now < at + basisboard_every():
        return False
    return not _budget_spent(st, now)


def _budget_spent(st: Dict[str, Any], now: datetime) -> bool:
    """Would one more read, costing what the last one did, pass today's budget?"""
    spent = st["spent"] if st["day"] == project_facts.biz_today(now).isoformat() else 0
    return spent + max(st["cost"], 1) > basisboard_budget()


def _first_reads() -> frozenset:
    """Which of FIRST_READS this read takes its baseline for: those that have not yet answered a
    read of this worker. Raises NotSetUp."""
    based = set(_bb_state()["based"])
    return frozenset(s for s in FIRST_READS if s not in based)


def _note_read(now: datetime, cost: int, based: Iterable[str]) -> None:
    """Keep one read on the clock and in the store: the day's spend, and which sources have taken
    their baseline. The clock is kept here first, so a store that fails to save it still holds the
    worker to its interval and its budget until a restart. Raises NotSetUp."""
    st = dict(_bb_state())
    day = project_facts.biz_today(now).isoformat()
    spent = (st["spent"] if st["day"] == day else 0) + max(cost, 0)
    done = sorted(set(st["based"]) | set(based))
    st.update(at=now, day=day, spent=spent, cost=max(cost, 0), based=done)
    fields: Dict[str, Any] = {"read_cursor": json.dumps(
        {"at": now.isoformat(), "day": day, "spent": spent, "cost": st["cost"], "based": done})}
    if not st.get("baseline_at") and set(done) >= set(FIRST_READS):
        st["baseline_at"] = now.isoformat()
        fields["baseline_at"] = st["baseline_at"]
    with _LOCK:
        _CLOCK["bb"] = st
    try:
        store.save_source(BASISBOARD, now=now, **fields)
    except store.NotSetUp:
        raise
    except Exception as exc:  # noqa: BLE001 - kept in memory above; saved again on the next read
        log.warning("bell: Basisboard's read clock was not saved (%s)", type(exc).__name__)
    if _budget_spent(st, now):
        log.warning("bell: Basisboard's daily budget is spent (%d requests); next read tomorrow",
                    spent)


def _after_basisboard_read(now: datetime, found: Dict[str, Any], first: frozenset,
                           cost: int) -> int:
    """After a Basisboard read (`found`: what it read, `first`: which of FIRST_READS it was a
    baseline for, `cost`: its own requests): the Bid Calendar's opportunities with no Project, the
    Lead autopilot handed the inbox and started, and the read kept on the clock. Answers how many
    events were new. Raises NotSetUp."""
    new = 0
    if "pipeline" in found:
        try:
            new += bell.scan_basisboard(found["pipeline"], now, first="pipeline" in first)
        except store.NotSetUp:
            raise
        except Exception as exc:  # noqa: BLE001 - tried again on the next read
            log.warning("bell: the Bid Calendar check failed (%s)", type(exc).__name__)
    if "inbox" in found:
        leads_worker.offer_inbox(found["inbox"])
        try:
            leads_worker.ensure_started()
        except Exception as exc:  # noqa: BLE001 - the autopilot is not worth the tick
            log.warning("bell: the Lead autopilot did not start (%s)", type(exc).__name__)
    _note_read(now, cost, based=first & set(found))
    return new


# ── the BD morning list: once a Central office day ───────────────────────────
def bd_morning_enabled() -> bool:
    """BELL_BD_MORNING_ENABLED: ON unless switched off (staging's compose switches it off)."""
    return (os.environ.get("BELL_BD_MORNING_ENABLED") or "on").strip().lower() not in (
        "off", "0", "false", "no")


def bd_morning_due(now: datetime) -> bool:
    """Is the BD morning list due this tick? Switched on, inside Central office hours (a weekday,
    from 7 AM: before then the day's list is not "this morning", and the weekend has no calls), and
    not yet read today, and not waiting out BD_RETRY after a read that failed. Read once a day by
    this process; a restart reads it again and tells nothing twice (each item's source key is its
    person and its day)."""
    if not (bd_morning_enabled() and project_facts.in_office_hours(now)):
        return False
    with _LOCK:
        retry_at = _CLOCK.get("bd_retry_at")
        return _CLOCK["bd_day"] != project_facts.biz_today(now) and (retry_at is None or now >= retry_at)


def _bd_morning(now: datetime) -> int:
    """Read the BD morning list (bell_bd.calls_due). A failed read, or a BD database behind its code,
    waits BD_RETRY before the next try: a BD outage from 7 AM is a try and a warning every quarter
    hour, never one a minute. Behind its code is a deploy half done, so it waits without a warning."""
    try:
        new = bell_bd.calls_due(now)
    except store.NotSetUp:
        raise
    except bell_bd.NotReady:
        with _LOCK:
            _CLOCK["bd_retry_at"] = now + BD_RETRY
        return 0
    except Exception as exc:  # noqa: BLE001 - tried again after BD_RETRY
        with _LOCK:
            _CLOCK["bd_retry_at"] = now + BD_RETRY
        log.warning("bell: the BD morning list was not read (%s)", type(exc).__name__)
        return 0
    with _LOCK:
        _CLOCK["bd_day"] = project_facts.biz_today(now)
        _CLOCK["bd_retry_at"] = None
    return new


# ── the Project scan's own clock ─────────────────────────────────────────────
def scan_due(now: datetime) -> bool:
    """Every SCAN_EVERY, and at each Central day boundary (a bid date step starts at midnight
    Central), not on every tick."""
    with _LOCK:
        at, day = _CLOCK["scan_at"], _CLOCK["scan_day"]
    return (at is None or now - at >= SCAN_EVERY or now < at
            or project_facts.biz_today(now) != day)


# ── a source's health ────────────────────────────────────────────────────────
def _health(source: str) -> Dict[str, Any]:
    """What this process knows of a source's health, loaded once from the store (a restart keeps
    an outage's start). Raises NotSetUp."""
    with _LOCK:
        known = _HEALTH.get(source)
    if known is not None:
        return known
    row = store.source(source) or {}
    found = {"first_failure_at": project_facts.to_central(row.get("first_failure_at"))}
    with _LOCK:
        _HEALTH.setdefault(source, found)
        return _HEALTH[source]


def note_health(source: str, answered: Optional[bool], now: datetime) -> None:
    """Keep a source's health: since when it has failed, cleared when it answers again. Written to
    the store only when that changes, never on every tick. `answered` None: not asked this tick.
    Down for DOWN_ALERT_AFTER is the admin's System alert, its line naming this same start;
    answering again ends it (#977)."""
    if answered is None:
        return
    first = _health(source).get("first_failure_at")
    if answered and first is not None:
        store.save_source(source, now=now, first_failure_at=None, last_good_at=now.isoformat())
        log.info("bell: the %s answers again", source)
        first = None
    elif not answered and first is None:
        store.save_source(source, now=now, first_failure_at=now.isoformat())
        log.warning("bell: the %s did not answer", source)
        first = project_facts.to_central(now.isoformat())
    with _LOCK:
        _HEALTH[source] = {"first_failure_at": first}
    if answered:
        system_alerts.ok(source, now)
    else:
        system_alerts.trouble(source, now, after=DOWN_ALERT_AFTER, since=first)


def _clock_words(when: datetime, now: datetime) -> str:
    """"2:14 PM" today (Central), "Dec 15, 2:14 PM" before."""
    when, now = project_facts.biz_now(when), project_facts.biz_now(now)
    clock = when.strftime("%I:%M %p").lstrip("0")
    if when.date() == now.date():
        return clock
    return "%s %d, %s" % (when.strftime("%b"), when.day, clock)


def source_lines(now: Optional[datetime] = None) -> List[Dict[str, str]]:
    """The plain lines the bell shows above the cards: the switch off, this worker stopped, the
    portal down for DOWN_LINE_AFTER, or Basisboard's daily budget spent (office hours). Read from
    this process's own knowledge (and the store once).
    Raises NotSetUp."""
    now = now or project_facts.now_utc()
    if not enabled():
        return [{"source": "worker", "line": OFF_LINE}]
    out: List[Dict[str, str]] = []
    with _LOCK:
        last = _CLOCK["tick_at"]
    if last is not None and now - last >= STALLED_AFTER:
        out.append({"source": "worker", "line": "The bell stopped updating at %s; items may be "
                    "missing." % _clock_words(last, now)})
    first = _health(PORTAL).get("first_failure_at")
    if first is not None and now - first >= DOWN_LINE_AFTER:
        out.append({"source": PORTAL, "line": "Can't reach the portal since %s; items may be "
                    "missing." % _clock_words(first, now)})
    if basisboard_enabled() and basisboard_client.is_configured() and \
            project_facts.in_office_hours(now):
        try:
            if _budget_spent(_bb_state(), now):
                out.append({"source": BASISBOARD, "line": PAUSED_LINE})
        except store.NotSetUp:
            raise
        except Exception as exc:  # noqa: BLE001 - a line is not worth the feed
            log.warning("bell: Basisboard's read clock could not be read (%s)",
                        type(exc).__name__)
    return out


# ── one tick ─────────────────────────────────────────────────────────────────
def tick(now: Optional[datetime] = None, scan: Optional[bool] = None) -> Dict[str, Any]:
    """One turn of the worker (the thread runs it every TICK_S; tests drive it with a fake clock).
    `scan` True runs the Project scan now, False never, None on its own clock (scan_due). Never
    raises: a missing table is "not set up" and the worker idles."""
    if not enabled():
        return {"ran": False, "set_up": None}
    now = now or project_facts.now_utc()
    with _TICK_LOCK:
        with _LOCK:
            _CLOCK["tick_at"] = now
        try:
            return _tick(now, scan)
        except store.NotSetUp:
            return {"ran": True, "set_up": False}


def _tick(now: datetime, scan: Optional[bool]) -> Dict[str, Any]:
    configured = bell._portal_configured()
    rost_ok, rost = bell._ROSTER.read_now()
    rows_ok, rows = bell._SENT_ROWS.read_now()
    if rows is None:
        # Before the portal's first answer, the board's cached copy if somebody has opened it.
        rows = bell._portal_rows(refresh=False)
    if not configured:
        rost = rost if rost is not None else dict(bell._EMPTY_ROSTER)
    try:
        wants_basisboard = basisboard_due(now)
        first: frozenset = _first_reads() if wants_basisboard else frozenset()
    except store.NotSetUp:
        raise
    except Exception as exc:  # noqa: BLE001 - not read without knowing the day's spend
        log.warning("bell: Basisboard's read clock could not be read (%s)", type(exc).__name__)
        wants_basisboard, first = False, frozenset()
    found: Dict[str, Any] = {}
    new = 0
    with basisboard_client.metered() as meter:
        try:
            new = bell.record_todays_items(basisboard=wants_basisboard, rost=rost, rows=rows,
                                           baseline=first, found=found)
        except store.NotSetUp:
            raise
        except Exception as exc:  # noqa: BLE001 - the scan and the health still run
            log.warning("bell: today's items were not recorded (%s)", type(exc).__name__)
    if wants_basisboard:
        new += _after_basisboard_read(now, found, first, meter["n"])
    outbox_ok: Optional[bool] = None
    try:
        outbox_ok, got = bell_outbox.pull(now, rost=rost, rows=rows)
        new += got
    except store.NotSetUp:
        raise
    except Exception as exc:  # noqa: BLE001 - the cursor stays; the next tick reads again
        log.warning("bell: the outbox was not recorded (%s)", type(exc).__name__)
        outbox_ok = False
    if configured:
        note_health(PORTAL, rost_ok and rows_ok and outbox_ok is not False, now)
    if rows_ok:
        # The portal's follow-up worker, from the heartbeat on the status read just made (#977).
        system_alerts.check_followup_worker(bell.followup_worker_state(), now)
    system_alerts.check_backup(now)
    scanned = False
    # rows_ok is a real answer with its rows in it: an answer without them is a failed read
    # (bell._read_sent_rows, main._pipeline_read's `strict`), never "nothing is sent".
    if rows_ok and (scan is True or (scan is None and scan_due(now))):
        try:
            new += bell.scan_projects(now, rows or {}, rost)
            scanned = True
            with _LOCK:
                _CLOCK.update(scan_at=now, scan_day=project_facts.biz_today(now))
        except store.NotSetUp:
            raise
        except Exception as exc:  # noqa: BLE001 - tried again on the next tick
            log.warning("bell: the Project scan failed (%s)", type(exc).__name__)
        try:
            new += bell_timers.scan(now, rows or {}, rost)
        except store.NotSetUp:
            raise
        except Exception as exc:  # noqa: BLE001 - tried again on the next scan
            log.warning("bell: the timers failed (%s)", type(exc).__name__)
    if bd_morning_due(now):
        new += _bd_morning(now)
    try:
        # After everything new is recorded: an Urgent row's email (#976, bell_email).
        bell_email.send_due(now)
    except store.NotSetUp:
        raise
    except Exception as exc:  # noqa: BLE001 - the rows wait for the next tick
        log.warning("bell: the Urgent email failed (%s)", type(exc).__name__)
    tidied = retention_due(now) and _retention(now)
    return {"ran": True, "set_up": True, "new": new, "scanned": scanned,
            "basisboard": wants_basisboard, "retention": bool(tidied)}


def retention_due(now: datetime) -> bool:
    """Once a Central day (a restart runs it again, which deletes nothing twice)."""
    with _LOCK:
        return _CLOCK.get("retention_day") != project_facts.biz_today(now)


def _retention(now: datetime) -> bool:
    """The daily tidy-up (notification_store.retention, then the portal's outbox). Only with the
    staff list read: closing "everyone not active" on a failed read would close everybody's rows.
    A failure is tried again on the next tick's day check, so it waits for tomorrow only when it
    worked. Raises NotSetUp."""
    try:
        active = bell.active_staff()
    except Exception as exc:  # noqa: BLE001 - tried again tomorrow
        log.warning("bell: retention skipped, the staff list could not be read (%s)",
                    type(exc).__name__)
        active = []
    try:
        # The scan's events stay while their fact can still hold: deleting one would raise the
        # same overdue bid date again as news. So do the timers' whose fact the last scan saw
        # still holding (a question still late, a deposit still not in, the Handled line a
        # waiting question rests on); before any scan in this process, all of the timers'.
        live = bell_timers.live_keys()
        if live is None:
            store.retention(active, now=now, keep_sources=(bell.SCAN_SOURCE, bell_timers.SOURCE))
        else:
            store.retention(active, now=now, keep_sources=(bell.SCAN_SOURCE,),
                            keep_keys=sorted(live))
    except store.NotSetUp:
        raise
    except Exception as exc:  # noqa: BLE001 - tried again on the next tick
        log.warning("bell: retention failed (%s)", type(exc).__name__)
        return False
    bell_outbox.prune_portal(now)
    with _LOCK:
        _CLOCK["retention_day"] = project_facts.biz_today(now)
    return True


# ── the thread ───────────────────────────────────────────────────────────────
def _run() -> None:
    time.sleep(BOOT_DELAY_S)
    while True:
        try:
            tick()
        except Exception as exc:  # noqa: BLE001 - the loop outlives every failure
            log.warning("bell: worker tick failed (%s)", type(exc).__name__)
        time.sleep(TICK_S)


def ensure_started() -> bool:
    """Start the thread, once, from the app's startup hook. Never under pytest, never with the
    switch off. Never raises: a bell that cannot start must not take the app down with it."""
    global _THREAD
    if "pytest" in sys.modules or not enabled():
        return False
    if _THREAD is not None and _THREAD.is_alive():
        return True
    try:
        with _START_LOCK:
            if _THREAD is not None and _THREAD.is_alive():
                return True
            _THREAD = threading.Thread(target=_run, name="bell-worker", daemon=True)
            _THREAD.start()
        log.info("bell: notification worker started (every %ds)", TICK_S)
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("bell: notification worker failed to start (%s)", type(exc).__name__)
        return False
