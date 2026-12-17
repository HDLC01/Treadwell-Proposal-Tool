"""The notification worker (#972, spec #967): the server reads the bell's sources on its own clock.

One daemon thread, started from a startup hook like the 6 AM digest and the 7:30 AM Daily refresh
(backend/digest_worker.py, backend/pva_refresh_worker.py), because the bell must hear a Customer's
10 PM question whether or not anybody has a tab open. The words are GLOSSARY.md's.

EVERY MINUTE, one tick:
  * reads the portal: the Notification Sending roster and the sent Proposals' rows (the pipeline
    endpoint, the board's one read path), on this thread and never on a request;
  * runs today's item builder (bell.record_todays_items): the portal's messages, its CRM steps and
    follow-up tasks, and Basisboard and the Lead inbox when they are due (below), and records what
    is new, routed, in the notification store;
  * keeps the portal's health: when it last answered, and since when it has not;
  * every 5 minutes, and at each Central day boundary, runs the Project scan (bell.scan_projects):
    bid dates, "No bid date set" and holds ending, over every Project. Only with the portal's
    answer from that same tick: only the portal knows what is sent, so while it can't be reached,
    or answers without its rows, the scan waits (it never treats everything as unsent, which would
    raise "Overdue" on sent jobs).

THE FEED NEVER CALLS A SOURCE. It reads the store, plus the plain lines this module gives it
(source_lines): "Can't reach the portal since 2:14 PM; items may be missing" once the portal has
failed for 15 minutes (decision 10 on #967), "The bell stopped updating at 9:05 AM" when this thread
has not ticked for 15 minutes, and "News from the portal and Basisboard is switched off" when the
switch is off (the tool's own events, assign, trash, On hold, still record: those are not this
thread's).

BASISBOARD IS NEVER ASKED MORE OFTEN THAN BEFORE (basisboard-429-outage, basisboard-quota-is-self-
inflicted). Before this, Basisboard and the Lead inbox were read by the bell's visible check itself,
at most every 55 seconds, and only while somebody had a tab in view. This keeps exactly that: the
route notes each visible check (note_visible_check, never a hidden tab's), and a tick reads
Basisboard only when a visible check has come in since its last read, within the last 2 minutes,
and a minute has passed since its last read. Every read answers at least one visible check and the
reads are a minute apart, so a day of this asks Basisboard no more often than a day of the old feed
(counted in tests/test_bell_worker.py), and not at all at night. It goes through the same
basisboard_client calls, with their breaker, caches and pacer. #973 replaces this with a fixed
15-minute office-hours clock and a daily budget.

THE SWITCH:
  BELL_WORKER_ENABLED  on | off  (default ON: the bell gets nothing new without it. It sends no
                                  email yet, and reads only what the feed used to read.)
  BELL_WORKER_ONLY     emails    (bell.only_people: when set, only these people get bell rows, for
                                  staging's fixture users)
Staging's compose keeps the worker off unless the box's .env switches it on.

ONE PROCESS. The Dockerfile runs uvicorn with `--workers 1`: one process, one thread, and the
in-process clock below. A restart forgets it, which costs one early scan and nothing else: every
event has a unique source key. NEVER A THREAD UNDER PYTEST: the tests call tick() directly with a
fake clock.

Logs carry fixed text, counts and exception types, never an email, a name or a card's text.
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import bell
import notification_store as store
import project_facts

log = logging.getLogger("proposal_tool.notification_worker")

TICK_S = 60                                   # the portal's news about every minute
BOOT_DELAY_S = 25                             # let startup finish before the first tick
SCAN_EVERY = timedelta(minutes=5)             # the Project scan, and at each Central day boundary
VISIBLE_WINDOW = timedelta(minutes=2)         # a visible check this recent asks for Basisboard
BASISBOARD_EVERY = timedelta(seconds=60)      # never two Basisboard reads closer than this
DOWN_LINE_AFTER = timedelta(minutes=15)       # decision 10: the source-down line after 15 minutes
STALLED_AFTER = timedelta(minutes=15)         # no tick for this long: the bell says it stopped
PORTAL = "portal"                             # the portal, as a source in notification_sources

OFF_LINE = ("News from the portal and BasisBoard is switched off on this server; "
            "items may be missing.")

_LOCK = threading.Lock()
_TICK_LOCK = threading.Lock()
_START_LOCK = threading.Lock()
_THREAD: Optional[threading.Thread] = None
_CLOCK: Dict[str, Any] = {}                   # see reset_for_tests
_HEALTH: Dict[str, Dict[str, Any]] = {}       # source -> {"first_failure_at": datetime or None}


def reset_for_tests() -> None:
    with _LOCK:
        _CLOCK.clear()
        # visible_n counts visible checks; read_n is the count the last Basisboard read answered.
        _CLOCK.update(visible_at=None, visible_n=0, basisboard_at=None, read_n=0, scan_at=None,
                      scan_day=None, tick_at=None)
        _HEALTH.clear()


reset_for_tests()


# ── the switch ────────────────────────────────────────────────────────────────
def enabled() -> bool:
    """ON unless switched off (see the module docstring)."""
    return (os.environ.get("BELL_WORKER_ENABLED") or "on").strip().lower() not in (
        "off", "0", "false", "no")


# ── Basisboard, only for somebody looking ────────────────────────────────────
def note_visible_check(now: Optional[datetime] = None) -> None:
    """A tab in view has just checked the bell (never a hidden tab's check). The next tick may read
    Basisboard and the Lead inbox for it."""
    with _LOCK:
        _CLOCK["visible_at"] = now or project_facts.now_utc()
        _CLOCK["visible_n"] += 1


def _take_basisboard(now: datetime) -> bool:
    """May this tick read Basisboard? Only for a visible check made since the last read (counted,
    not timed: a check and a read can share a clock reading) and within VISIBLE_WINDOW, and never
    within BASISBOARD_EVERY of the last read. A yes is the read: it answers every check so far."""
    with _LOCK:
        seen, last = _CLOCK["visible_at"], _CLOCK["basisboard_at"]
        if seen is None or now - seen > VISIBLE_WINDOW or _CLOCK["visible_n"] <= _CLOCK["read_n"]:
            return False
        if last is not None and now - last < BASISBOARD_EVERY:
            return False
        _CLOCK.update(basisboard_at=now, read_n=_CLOCK["visible_n"])
        return True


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
    the store only when that changes, never on every tick. `answered` None: not asked this tick."""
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


def _clock_words(when: datetime, now: datetime) -> str:
    """"2:14 PM" today (Central), "Dec 15, 2:14 PM" before."""
    when, now = project_facts.biz_now(when), project_facts.biz_now(now)
    clock = when.strftime("%I:%M %p").lstrip("0")
    if when.date() == now.date():
        return clock
    return "%s %d, %s" % (when.strftime("%b"), when.day, clock)


def source_lines(now: Optional[datetime] = None) -> List[Dict[str, str]]:
    """The plain lines the bell shows above the cards: the switch off, this worker stopped, or the
    portal down for DOWN_LINE_AFTER. Read from this process's own knowledge (and the store once).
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
    wants_basisboard = _take_basisboard(now)
    health: Dict[str, Any] = {}
    new = 0
    try:
        new = bell.record_todays_items(basisboard=wants_basisboard, rost=rost, rows=rows,
                                       health=health)
    except store.NotSetUp:
        raise
    except Exception as exc:  # noqa: BLE001 - the scan and the health still run
        log.warning("bell: today's items were not recorded (%s)", type(exc).__name__)
    if configured:
        note_health(PORTAL, rost_ok and rows_ok and health.get("portal") is not False, now)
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
    return {"ran": True, "set_up": True, "new": new, "scanned": scanned,
            "basisboard": wants_basisboard}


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
