"""The call summary's worker (#848): a background thread that summarises recorded calls, one at a time.

Built like the Friday worker (bd/weekly_worker.py), for the same reasons:

  * STARTED FROM A STARTUP HOOK (main._start_bd_call_summary calls set_runner() and then
    ensure_started()), never from a lifespan.
  * ensure_started() NEVER RAISES, and never starts a thread under pytest (the tests make a Worker and
    call tick() themselves).
  * A MODULE LOCK keeps it to one worker per process. The image runs one uvicorn worker, so one call is
    summarised at a time.
  * It runs only when BD_CALL_SUMMARY_ENABLED (default on) and BD itself (BD_ENABLED) are on.

THE RUNNER is handed in by main.py (set_runner(main._bd_call_summary_via_cli)): BD never imports
main.py, and the Claude CLI's one runner, with its no-tools and scrubbed-environment guards, lives
there. Without a runner the worker does nothing. The model is BD_CALL_SUMMARY_MODEL (default sonnet),
read here and passed to the runner on every call.

Every INTERVAL seconds a tick checks the migrations ledger (a database behind the code summarises
nothing) and then calls call_summary.run_one until nothing waits, at most PER_TICK calls, stopping at
the first failure: when Claude is down, one call learns it and the rest wait for the next tick (each
failed call also waits out its own backoff). Claude runs with no database connection held.

FAILURES never reach the app: a tick that raises (the database is down) is logged by the error's class
only, since a database error can quote a row and a row here holds a call's words. Plain logging on the
"bd.call_summary" logger.
"""
from __future__ import annotations

import logging
import sys
import threading
from collections.abc import Callable
from typing import Any

from . import call_summary, config, db, ledger

log = logging.getLogger("bd.call_summary")

INTERVAL = 20.0          # seconds between ticks: a call's summary shows within a minute or so
BOOT_DELAY_S = 30.0      # ensure_started(): let start-up finish before the first look
PER_TICK = 5             # calls one tick may summarise, one after another

_lock = threading.Lock()
_current: Worker | None = None
_RUNNER: Callable[..., Any] | None = None


def enabled() -> bool:
    """BD_CALL_SUMMARY_ENABLED on (the default), with the BD switch on."""
    return bool(config.BD_ENABLED) and bool(config.BD_CALL_SUMMARY_ENABLED)


def set_runner(fn: Callable[..., Any] | None) -> None:
    """main.py's Claude runner: fn(user_input, system_prompt, model) -> the parsed JSON reply."""
    global _RUNNER
    _RUNNER = fn


def runner() -> Callable[..., Any] | None:
    return _RUNNER


def _under_pytest() -> bool:
    return "pytest" in sys.modules


class Worker:
    """One daemon thread. `runner` replaces the one main.py set (tests); `interval` is the wait between
    ticks; `boot_delay` the wait before the first one."""

    def __init__(self, interval: float = INTERVAL, runner: Callable[..., Any] | None = None,
                 boot_delay: float = 0.0):
        self.interval = float(interval)
        self.runner = runner
        self.boot_delay = float(boot_delay)
        self.ticks = 0
        self.failures = 0                # failed ticks plus failed calls
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> Worker:
        if self.running:
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="bd-call-summary-worker", daemon=True)
        self._thread.start()
        log.info("call summary worker started (every %ss)", self.interval)
        return self

    def stop(self, timeout: float = 30.0) -> None:
        self._stop.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout)
            if t.is_alive():
                log.warning("call summary worker did not stop within %ss", timeout)
        self._thread = None
        log.info("call summary worker stopped")

    def tick(self) -> list:
        """One look: summarise what waits, one call at a time. Returns run_one's answers ([] when
        switched off, without a runner, with nothing waiting, or when the tick failed). Never raises."""
        done: list = []
        try:
            run = self.runner or _RUNNER
            if not enabled() or run is None:
                return []
            with db.connect() as conn:
                if ledger.ledger_behind(conn):
                    log.warning("call summary worker: BD's database is not up to date; summarising nothing")
                    return []
            for _ in range(PER_TICK):
                if self._stop.is_set():
                    break
                out = call_summary.run_one(run, config.BD_CALL_SUMMARY_MODEL)
                if out is None:
                    break
                done.append(out)
                if out["result"] == "failed":
                    self.failures += 1
                    break
            return done
        except Exception as exc:  # noqa: BLE001  the worker must never take the app down
            self.failures += 1
            log.warning("call summary worker tick failed (%s); trying again in %ss", type(exc).__name__,
                        self.interval)
            return done
        finally:
            self.ticks += 1

    def _loop(self) -> None:
        if self.boot_delay > 0 and self._stop.wait(self.boot_delay):
            return
        while not self._stop.is_set():
            self.tick()
            self._stop.wait(self.interval)


def start(interval: float = INTERVAL, boot_delay: float = 0.0) -> Worker:
    """Start this process's worker (or return the one already running)."""
    global _current
    with _lock:
        if _current is not None and _current.running:
            return _current
        _current = Worker(interval, None, boot_delay).start()
        return _current


def stop(timeout: float = 30.0) -> None:
    """Stop this process's worker, if one is running."""
    global _current
    with _lock:
        w, _current = _current, None
    if w is not None:
        w.stop(timeout)


def current() -> Worker | None:
    return _current


def ensure_started() -> bool:
    """Start the worker, once, from the app's startup hook. False under pytest, when switched off,
    without a runner, or when it could not start. Never raises."""
    if _under_pytest() or not enabled() or _RUNNER is None:
        return False
    try:
        start(boot_delay=BOOT_DELAY_S)
    except Exception as exc:  # noqa: BLE001
        log.warning("call summary worker failed to start (%s)", type(exc).__name__)
        return False
    log.info("BD call summary on (model %s)", config.BD_CALL_SUMMARY_MODEL)
    return True
