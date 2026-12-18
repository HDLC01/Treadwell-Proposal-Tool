"""Find email's worker (#998, spec #947): a background thread that runs the searches people asked for,
one at a time. The search itself (the ask, the checks, what is kept) is bd/find_email.py.

Built like the call summary's worker (bd/call_summary_worker.py), for the same reasons:

  * STARTED FROM A STARTUP HOOK (main._start_bd_find_email calls set_runner() and then
    ensure_started()), never from a lifespan.
  * ensure_started() NEVER RAISES, and never starts a thread under pytest (the tests make a Worker and
    call tick() themselves).
  * A MODULE LOCK keeps it to one worker per process. The image runs one uvicorn worker, so one search
    runs at a time.
  * It runs only when BD_FIND_EMAIL_ENABLED (default off) and BD itself (BD_ENABLED) are on.
  * Claude runs with no database connection held (find_email.run_one).

One deliberate difference: NOTHING IS RETRIED ON ITS OWN. A person pressed Find email, so a failed run
is marked failed with a plain reason and waits for them to press Search again. The Nightly search's
automatic runs (bd/nightly_search.py, #1069) are run here too, the same way, oldest first beside people's;
it is the nightly worker, not this one, that may queue a failed contact again on a later night.

THE RUNNER is handed in by main.py at startup (set_runner(main._bd_find_email_via_cli)): BD never
imports main.py. It is the web-only runner (backend/claude_web_runner.py): web search and web page
reading and nothing else, social sites denied, no MCP servers, a scrubbed environment, the input on
stdin and the reply kept out of the log. Never the no-tools runner the call summary uses. Without a
runner the worker does nothing. The model is BD_FIND_EMAIL_MODEL (default sonnet), read from
bd/config.py on every run.

Every INTERVAL seconds a tick checks the migrations ledger (a database behind the code searches
nothing) and then runs the queued searches, oldest first, at most PER_TICK. A tick that raises (the
database is down) is logged by the error's class only.
"""
from __future__ import annotations

import logging
import sys
import threading
from typing import Any, Callable, Dict

from . import config, db, find_email, ledger

log = logging.getLogger("bd.find_email")

INTERVAL = 4.0           # seconds between looks: a person is waiting on the contact page
BOOT_DELAY_S = 20.0      # ensure_started(): let start-up finish before the first look
PER_TICK = 5             # searches one look may run, one after another

_lock = threading.Lock()
_current: "Worker | None" = None
_RUNNER: Callable[..., Any] | None = None


def enabled() -> bool:
    """BD_FIND_EMAIL_ENABLED on (default off), with the BD switch on."""
    return find_email.enabled()


def set_runner(fn: Callable[..., Any] | None) -> None:
    """main.py's web-only Claude runner: fn(user_input, system_prompt, model) -> the parsed JSON reply."""
    global _RUNNER
    _RUNNER = fn


def runner() -> Callable[..., Any] | None:
    return _RUNNER


def run(user_input: str, system_prompt: str) -> Dict[str, Any]:
    """Ask Claude, through the runner main.py handed over, with the model from BD_FIND_EMAIL_MODEL.
    Raises RuntimeError when no runner was handed in (tests, or a process that never ran startup)."""
    fn = _RUNNER
    if fn is None:
        raise RuntimeError("Find email has no Claude runner.")
    return fn(user_input, system_prompt, config.BD_FIND_EMAIL_MODEL)


def _under_pytest() -> bool:
    return "pytest" in sys.modules


class Worker:
    """One daemon thread. `runner` replaces the one main.py set (tests); `interval` is the wait between
    looks; `boot_delay` the wait before the first one."""

    def __init__(self, interval: float = INTERVAL, runner: Callable[..., Any] | None = None,
                 boot_delay: float = 0.0):
        self.interval = float(interval)
        self.runner = runner
        self.boot_delay = float(boot_delay)
        self.ticks = 0
        self.failures = 0                # failed looks plus failed searches
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> "Worker":
        if self.running:
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="bd-find-email-worker", daemon=True)
        self._thread.start()
        log.info("find email worker started (every %ss)", self.interval)
        return self

    def stop(self, timeout: float = 30.0) -> None:
        self._stop.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout)
            if t.is_alive():
                log.warning("find email worker did not stop within %ss", timeout)
        self._thread = None
        log.info("find email worker stopped")

    def tick(self) -> list:
        """One look: run what waits, one search at a time. Returns run_one's answers ([] when switched
        off, without a runner, with nothing waiting, or when the look failed). Never raises."""
        done: list = []
        try:
            fn = self.runner or _RUNNER
            if not enabled() or fn is None:
                return []
            with db.connect() as conn:
                if ledger.ledger_behind(conn):
                    log.warning("find email worker: BD's database is not up to date; searching nothing")
                    return []
            for _ in range(PER_TICK):
                if self._stop.is_set():
                    break
                out = find_email.run_one(fn, config.BD_FIND_EMAIL_MODEL)
                if out is None:
                    break
                done.append(out)
                if out["result"] == "failed":
                    self.failures += 1
            return done
        except Exception as exc:  # noqa: BLE001  the worker must never take the app down
            self.failures += 1
            log.warning("find email worker look failed (%s); trying again in %ss", type(exc).__name__,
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
        log.warning("find email worker failed to start (%s)", type(exc).__name__)
        return False
    log.info("BD Find email on (model %s)", config.BD_FIND_EMAIL_MODEL)
    return True
