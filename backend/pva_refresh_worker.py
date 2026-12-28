"""Plan vs Actual, the daily refresh (#784): at 7:30 AM Central, the "Refresh now" step by itself.

One daemon thread. Once a day, from 7:30 AM Central, it calls plan_vs_actual.refresh(), the very
step "Refresh now" runs: it reads the Treadwell Projects calendar and Raken, keeps the read on the
data volume (raken_actuals.json), and after a good read keeps one snapshot of each listed Project's
figures (backend/pva_snapshots.py). The words are GLOSSARY.md's.

BUILT LIKE THE 6 AM DIGEST (backend/digest_worker.py), for the same reasons:
  * STARTED FROM A STARTUP HOOK, never lazily on a first request: nobody may open a page by 7:30 AM, so a
    lazy start would read Raken only once somebody signed in.
  * AT MOST ONCE A DAY. `last_run` in pva_refresh_state.json, on the same Docker volume as the
    drafts DB, is the whole idempotency story: a container restarted at 10:15 still runs that day
    (7:30 has passed and today is not stamped), and one restarted at 7:35 having already run does
    not. The day is stamped BEFORE the run: a run that fails (a 429 that persisted, the daily Raken
    quota used up, Raken or Google down) is not tried again every few minutes, which would only
    spend more of the company's shared Raken allowance. The last good numbers stay on the page with
    their "as of" time, and "Refresh now" is still there.
  * NEVER A THREAD UNDER PYTEST. The tests call should_run() and run_once() directly.

7:30 AM IS CENTRAL'S, worked out with zoneinfo from a UTC instant, never from the machine's clock
(the dev box runs ~13 hours ahead of Central), so both daylight-saving changes land on the right hour.

A RUN ALREADY GOING IS WAITED FOR, NOT DOUBLED. A "Refresh now" pressed just before 7:30 holds
plan_vs_actual's one refresh lock; the daily run waits for it to finish and takes its outcome
instead of reading Raken a second time (plan_vs_actual.refresh_for_daily_run()). A "Refresh now"
pressed while the daily run is going answers at once saying a refresh is running, and the page
polls until it is done, exactly as for two presses.

SUNDAY'S RUN IS A FULL READ (#929). The other mornings read only the time cards changed since the
last read; once a week, every date of the span is read again, so anything a changed read missed
heals itself. A "Refresh now" never asks for a full read, but a good one minutes before does not
hold Sunday's back; and when Sunday's is missed (a press running, Raken failing), the first read
once the last full one is a week old is full by itself (raken_actuals.read_cards).

ONE PROCESS. The Dockerfile runs uvicorn with `--workers 1`: one process, one refresh lock, one
thread. The stamp file is not a cross-process lock; with a second worker process both could run at
7:30 AM.

  PVA_REFRESH_ENABLED  on | off   (default ON: it only reads Raken and the calendar, and writes
                                   nothing outside the tool)

OVER BUDGET AND BEHIND (#978). After each daily run, and only the daily run, pva_alerts compares each
listed job's flags with the flags last told and puts one Urgent alert on the bell when a flag is
added, and one Info "Back on track" item when every flag a job had has cleared
(backend/pva_alerts.py, its own switches). A run that did not read Raken fresh fires nothing.
Weekend runs are held, and every tick from Monday 7 AM Central tells the newest one
(pva_alerts.release_held). "Refresh now" never fires an alert itself, but a "Refresh now" pressed
before 7:30 counts as that day's check (Hanz, 2026-12-28): pressed inside the cooldown, the run
takes its read (plan_vs_actual.refresh_for_daily_run) and the alerts use it.

Circular imports: this module never imports main; main starts it from a startup hook.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

import atomic_json

log = logging.getLogger("treadwell.pva_refresh_worker")

try:                                        # py3.9+ stdlib; matches the rest of the app
    from zoneinfo import ZoneInfo
except ImportError:                         # pragma: no cover
    ZoneInfo = None  # type: ignore

BIZ_TZ = "America/Chicago"
RUN_HOUR = 7                                # 7:30 AM Central (Hanz, 2026-12-11; was 8:00)
RUN_MINUTE = 30

_DATA_DIR = Path(os.environ.get("DRAFTS_DB_PATH", "/app/data/drafts.db")).parent
_STATE_FILE = _DATA_DIR / "pva_refresh_state.json"
_MEM_STATE: Dict[str, Any] = {}             # fallback when the volume is not writable

_TICK_S = 300                               # 5 min: the hour boundary is the trigger
_BOOT_DELAY_S = 30                          # let startup finish before the first look

_START_LOCK = threading.Lock()
_THREAD: Optional[threading.Thread] = None


# ── config ────────────────────────────────────────────────────────────────────
def enabled() -> bool:
    """ON unless switched off. The run reads Raken and the calendar and writes only the tool's own
    files and snapshot rows, so being on by mistake costs one read of the company's Raken allowance
    a day, and being off by mistake leaves the numbers a day old."""
    return (os.environ.get("PVA_REFRESH_ENABLED") or "on").strip().lower() not in (
        "off", "0", "false", "no")


# ── time ──────────────────────────────────────────────────────────────────────
def _biz_tz():
    return ZoneInfo(BIZ_TZ) if ZoneInfo else timezone.utc


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def biz_now(now: Optional[datetime] = None) -> datetime:
    return (now or now_utc()).astimezone(_biz_tz())


# ── state ─────────────────────────────────────────────────────────────────────
def load_state() -> Dict[str, Any]:
    """The stamp file, with the in-process stamp winning when it is later. A stamp that could not
    be saved (a full or read-only volume) leaves yesterday's file in place; trusting the file then
    would run the day again on every tick and spend the company's Raken allowance. ISO dates
    compare correctly as strings."""
    state: Dict[str, Any] = dict(_MEM_STATE)
    try:
        if _STATE_FILE.is_file():
            data = json.loads(_STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                state = data
    except Exception as exc:  # noqa: BLE001 - a garbled file must not stop the run
        log.warning("pva refresh: the day stamp is unreadable (%s)", type(exc).__name__)
    mem_last = str(_MEM_STATE.get("last_run") or "")
    if mem_last > str(state.get("last_run") or ""):
        state["last_run"] = mem_last
    return state


def save_state(state: Dict[str, Any]) -> None:
    global _MEM_STATE
    _MEM_STATE = dict(state)                 # the in-process copy is always current
    try:
        if _DATA_DIR.is_dir() and os.access(_DATA_DIR, os.W_OK):
            atomic_json.write_json(_STATE_FILE, state, make_parent=False)
    except Exception as exc:  # noqa: BLE001
        log.warning("pva refresh: the day stamp could not be saved (%s)", type(exc).__name__)


def should_run(state: Dict[str, Any], now: Optional[datetime] = None) -> bool:
    """Has 7:30 AM Central passed today, and today's run not happened?

    "Has passed" rather than "is now": a container down at 7:30 and back at 10:15 still runs the
    morning's refresh. It is late, not void."""
    b = biz_now(now)
    if (b.hour, b.minute) < (RUN_HOUR, RUN_MINUTE):
        return False
    return str(state.get("last_run") or "") != b.date().isoformat()


# ── one run ───────────────────────────────────────────────────────────────────
def run_once(now: Optional[datetime] = None) -> Dict[str, Any]:
    """Stamp today, then run the "Refresh now" step, waiting for one already going. Answers what
    plan_vs_actual.refresh() answers. The stamp goes first so a run that fails or crashes is not
    retried every tick (see the module docstring)."""
    import plan_vs_actual                   # here, not at the top: it imports the calendar stack
    state = load_state()
    state["last_run"] = biz_now(now).date().isoformat()
    save_state(state)
    # Sunday's run reads every date of the span (#929): the other mornings read only the time
    # cards changed since the last read, and a weekly full read heals anything those missed.
    day = biz_now(now).date().isoformat()
    try:
        body = plan_vs_actual.refresh_for_daily_run(full_read=biz_now(now).weekday() == 6)
    except Exception:
        _tell_admin(day, now, "The morning refresh stopped with an error.")
        raise
    raken = body.get("raken") or {}
    raken_state = str(raken.get("state") or "")
    if raken_state in ("expired", "unreachable") or (
            raken.get("stale") and raken_state not in ("not_connected", "not_provisioned")):
        # Raken was not read fresh this morning: Project Analytics shows an earlier read (#977).
        # A Raken never connected on this server is not a failure.
        _tell_admin(day, now, "Raken could not be read this morning: Project Analytics shows the "
                              "numbers from an earlier read.")
    # Literal text and counts only: nothing read from Raken or Google reaches the log.
    log.info("pva refresh: daily run done, %d project(s) listed, Raken numbers %s",
             len(body.get("projects") or []),
             "kept from an earlier read" if raken.get("stale") else "as read")
    _alert(body, now)
    return body


def _alert(body: Dict[str, Any], now: Optional[datetime]) -> None:
    """Over budget and Behind on the bell (#978): only after this, the scheduled run. Never
    raises."""
    try:
        import pva_alerts
        pva_alerts.after_daily_run(body, now)
    except Exception as exc:  # noqa: BLE001 - the refresh outcome stands either way
        log.warning("pva refresh: the alerts were not compared (%s)", type(exc).__name__)


def _tell_admin(day: str, now: Optional[datetime], line: str) -> None:
    """A Normal item for the System alerts list (#977, story 70): the 7:30 AM refresh failed. Once a
    day. Never raises."""
    try:
        import system_alerts
        system_alerts.note("raken_refresh_failed", "raken_refresh", "raken_refresh:" + day,
                           "Morning Raken refresh failed", line, now=now,
                           link="/project-calendar.html")
    except Exception as exc:  # noqa: BLE001 - the refresh outcome stands either way
        log.warning("pva refresh: the admin was not told (%s)", type(exc).__name__)


# ── the thread ────────────────────────────────────────────────────────────────
def _tick(now: Optional[datetime] = None) -> None:
    if not enabled():
        return
    try:
        import pva_alerts
        pva_alerts.release_held(now)        # a held weekend read, from Monday 7 AM (#978)
    except Exception as exc:  # noqa: BLE001 - the daily run still runs
        log.warning("pva refresh: the weekend alerts were not looked at (%s)", type(exc).__name__)
    if not should_run(load_state(), now):
        return
    run_once(now)


def _run() -> None:
    time.sleep(_BOOT_DELAY_S)
    while True:
        try:
            _tick()
        except Exception as exc:  # noqa: BLE001 - the loop outlives every failure
            log.warning("pva refresh: tick failed (%s)", type(exc).__name__)
        time.sleep(_TICK_S)


def ensure_started() -> bool:
    """Start the daily thread, once, from the app's startup hook. Never raises: a refresh that
    cannot start must not take the app down with it."""
    global _THREAD
    import sys
    # Under pytest a background thread reaching for Google and Raken would race every test that
    # fakes them. The tests call should_run(), _tick() and run_once() directly.
    if "pytest" in sys.modules or not enabled():
        return False
    if _THREAD is not None and _THREAD.is_alive():
        return True
    try:
        with _START_LOCK:
            if _THREAD is not None and _THREAD.is_alive():
                return True
            _THREAD = threading.Thread(target=_run, name="pva-refresh", daemon=True)
            _THREAD.start()
        log.info("Plan vs Actual daily refresh started (%d:%02d %s)", RUN_HOUR, RUN_MINUTE, BIZ_TZ)
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("Plan vs Actual daily refresh failed to start (%s)", type(exc).__name__)
        return False
