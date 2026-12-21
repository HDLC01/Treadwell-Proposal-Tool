"""The Nightly search (#1069, spec #1064; GLOSSARY.md "Nightly search", "Unconfirmed email", "Unconfirmed phone"):
overnight, with nobody pressing it, Find email's own search runs for BD and Maintenance contacts missing an
email or a phone, and its best result goes into each still-empty field as an Unconfirmed value.

    from bd import nightly_search
    nightly_search.Worker(clock=...).tick()        # one look: queue the next automatic run, or nothing
    nightly_search.queue_next(conn, now, owners)   # the look's step, inside one transaction

THIS MODULE ONLY QUEUES. Each look records at most one automatic find run (find_runs.automatic, no starter,
migration 027), and Find email's worker (bd/find_email_worker.py) runs it exactly as it runs a person's: the
same web-only Claude call, the same checks, the same found details. The choice and the fill happen in the
transaction that keeps the results (find_email._keep and _fill), so they see the contact as it is then.

WHEN. A look queues only inside the night's window, in Central time: from BD_NIGHTLY_SEARCH_START_HOUR (1 AM)
until BD_NIGHTLY_SEARCH_END_HOUR (5 AM), judged against an injectable clock (bizdate.now_central by default,
the business clock: never the machine's, which runs ~13 hours ahead). Nothing is queued after the end hour,
and a missed night is not made up during the day. The night is the Central date of the start hour.

HOW MANY. At most PER_NIGHT (10) automatic runs are created in one night. The count lives in the database
(automatic runs whose created_at falls in the night; created_at is the look's own moment), so a restart
mid-night never doubles a night. One automatic run at a time: a look queues the next only after the last one
ended, so a person who presses Find email at night waits behind at most one, and no automatic run waits long
enough to be failed as stale. A transaction advisory lock (LOCK) makes two processes take turns, so two looks
at the same moment still make one run.

WHO (decision 1, settled questions 2, 3 and 15; _PICK below). A contact is picked when its email or its phone is
blank (empty or only spaces, Find email's own test), its BD account is not archived (companies.archived_at,
Archived account, #1017; the person's own archive column is inert since 028), it is not a Possible duplicate, it
has no finished automatic search (migration 027's index holds at most one), it has fewer than FAILED_TRIES
failed automatic tries (a failed or stopped one does not use up its search; after 3 it is left for a person),
it had no automatic run this night (a failed one waits for a later night), no search is open on it, and its
owner is allowed. A person's own earlier searches do not take it out (settled question 3 (b)). Order: contacts
on a row of this week's list first, then BD before Maintenance, then the oldest contact first, so a new contact
goes to the back.

THE SWITCHES. It runs only with BD_ENABLED, BD_FIND_EMAIL_ENABLED and BD_NIGHTLY_SEARCH_ENABLED all on (the
last off by default), and only for the owners BD_NIGHTLY_SEARCH_OWNERS allows: "everyone", or a comma-separated
list of contact-owner sign-in emails. It FAILS CLOSED: with the list empty (or holding nothing that reads as
an email) nothing runs, switch or not. Staging lists only the fixture users, because staging's BD data holds
RJ's real contacts.

THE WORKER is built like BD's other workers (bd/weekly_worker.py, bd/find_email_worker.py): started from a
startup hook (main._start_bd_nightly_search), never under pytest (the tests make a Worker and call tick()),
one per process, every INTERVAL seconds. It starts only when Find email's worker has its web-only runner
(main.py hands it over first), so no automatic run is queued for a worker that cannot run it. A database behind
the code queues nothing; a look that raises is logged by the error's class only and the next look tries again.

LOGS name a run and a contact by id. Never a name, an email, a phone or Claude's words.
"""
from __future__ import annotations

import datetime as _dt
import logging
import sys
import threading
from collections.abc import Callable
from typing import Any

from . import bizdate, config, db, find_email, find_email_worker, ledger

log = logging.getLogger("bd.nightly_search")

PER_NIGHT = 10              # automatic runs created in one night, at most (decision 2)
FAILED_TRIES = 3            # failed automatic tries before a contact is left for a person (settled question 2)
INTERVAL = 60.0             # seconds between looks
BOOT_DELAY_S = 45.0         # ensure_started(): let start-up (and Find email's worker) settle first
LOCK = 0x0BDC1069           # pg_try_advisory_xact_lock(LOCK): one look at a time, across processes
EVERYONE = "everyone"

_lock = threading.Lock()
_current: Worker | None = None


# ── the switches ─────────────────────────────────────────────────────────────────────────────────
def enabled() -> bool:
    """BD_NIGHTLY_SEARCH_ENABLED on (default off), with Find email's switch and BD's own on."""
    return find_email.enabled() and bool(config.BD_NIGHTLY_SEARCH_ENABLED)


def allowed_owners() -> Any:
    """Whose contacts it may touch: EVERYONE, a frozenset of lower-case sign-in emails, or None (nobody:
    nothing runs). Only the exact word "everyone" means everyone; a token that is not an email is dropped."""
    text = str(config.BD_NIGHTLY_SEARCH_OWNERS or "").strip()
    if text.lower() == EVERYONE:
        return EVERYONE
    emails = frozenset(t.strip().lower() for t in text.split(",") if "@" in t.strip())
    return emails or None


# ── the night ────────────────────────────────────────────────────────────────────────────────────
def night_bounds(night: _dt.date, start_hour: int) -> tuple:
    """(the night's start, the next night's start), aware, Central: the night's runs were created between."""
    start = _dt.datetime.combine(night, _dt.time(start_hour)).replace(tzinfo=bizdate.BIZ_TZ)
    following = _dt.datetime.combine(night + _dt.timedelta(days=1), _dt.time(start_hour)).replace(tzinfo=bizdate.BIZ_TZ)
    return start, following


def tonight(now: Any) -> _dt.date | None:
    """The night `now` falls in (its Central date), or None outside the window."""
    moment = bizdate.parse_ts(now).astimezone(bizdate.BIZ_TZ)
    start, end = int(config.BD_NIGHTLY_SEARCH_START_HOUR), int(config.BD_NIGHTLY_SEARCH_END_HOUR)
    if not start <= moment.hour < end:
        return None
    return moment.date()


# ── a look ───────────────────────────────────────────────────────────────────────────────────────
_PICK = (
    "select c.id from contacts c"
    " join companies co on co.id = c.company_id"
    " left join users u on u.id = c.owner_id"
    " where (btrim(coalesce(c.email, '')) = '' or btrim(coalesce(c.phone, '')) = '')"
    " and co.archived_at is null"
    " and c.duplicate_of is null"
    " and not exists (select 1 from find_runs r where r.contact_id = c.id and r.automatic and r.state = 'done')"
    " and (select count(*) from find_runs r where r.contact_id = c.id and r.automatic"
    "      and r.state = 'failed') < %(tries)s"
    " and not exists (select 1 from find_runs r where r.contact_id = c.id and r.automatic"
    "      and r.created_at >= %(night_start)s and r.created_at < %(night_end)s)"
    " and not exists (select 1 from find_runs r where r.contact_id = c.id and r.state in ('queued', 'running'))"
    " and (%(everyone)s or lower(u.email) = any(%(owners)s::text[]))"
    " order by exists (select 1 from tasks t join task_batches b on b.id = t.batch_id"
    "                   where t.contact_id = c.id and b.week_start = %(week)s) desc,"
    " (c.category = 'bd') desc, c.created_at, c.id"
    " limit 1"
)


def queue_next(conn, now: Any, owners: Any) -> dict | None:
    """Queue the next automatic run, inside the caller's transaction: {"run_id", "contact_id"}, or None (outside
    the window, another look holds the lock, an automatic run is still open, the night's 10 are made, or nobody
    is left)."""
    night = tonight(now)
    if night is None or owners is None:
        return None
    if not conn.execute("select pg_try_advisory_xact_lock(%s) as got", (LOCK,)).fetchone()["got"]:
        return None
    if conn.execute("select 1 from find_runs where automatic and state in ('queued', 'running') limit 1"
                    ).fetchone() is not None:
        return None
    start, end = night_bounds(night, int(config.BD_NIGHTLY_SEARCH_START_HOUR))
    made = conn.execute("select count(*) as n from find_runs where automatic and created_at >= %s and created_at < %s",
                        (start, end)).fetchone()["n"]
    if made >= PER_NIGHT:
        return None
    everyone = owners == EVERYONE
    pick = conn.execute(_PICK, {
        "tries": FAILED_TRIES, "night_start": start, "night_end": end, "everyone": everyone,
        "owners": [] if everyone else sorted(owners), "week": bizdate.week_start(night)}).fetchone()
    if pick is None:
        return None
    run = conn.execute(
        "insert into find_runs (contact_id, automatic, created_at) values (%s, true, %s)"
        " on conflict (contact_id) where state in ('queued', 'running') do nothing returning id",
        (pick["id"], bizdate.parse_ts(now))).fetchone()
    if run is None:
        return None                   # a person pressed Find email on it at this very moment
    log.info("nightly search queued run %s for contact %s (%s of %s tonight)", run["id"], pick["id"], made + 1,
             PER_NIGHT)
    return {"run_id": run["id"], "contact_id": pick["id"]}


# ── the worker ───────────────────────────────────────────────────────────────────────────────────
def _under_pytest() -> bool:
    return "pytest" in sys.modules


class Worker:
    """One daemon thread. `clock` returns the moment to judge the night by (default bizdate.now_central);
    `interval` is the wait between looks; `boot_delay` the wait before the first one."""

    def __init__(self, interval: float = INTERVAL, clock: Callable[[], Any] | None = None, boot_delay: float = 0.0):
        self.interval = float(interval)
        self.clock = clock or bizdate.now_central
        self.boot_delay = float(boot_delay)
        self.ticks = 0
        self.failures = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> Worker:
        if self.running:
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="bd-nightly-search-worker", daemon=True)
        self._thread.start()
        log.info("nightly search worker started (every %ss)", self.interval)
        return self

    def stop(self, timeout: float = 30.0) -> None:
        self._stop.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(timeout)
            if t.is_alive():
                log.warning("nightly search worker did not stop within %ss", timeout)
        self._thread = None
        log.info("nightly search worker stopped")

    def tick(self) -> dict | None:
        """One look: queue the next automatic run. Returns queue_next's answer (None when switched off, with no
        owner allowed, outside the window, with the database behind the code, or when the look failed).
        Never raises; switched off it never opens the database."""
        try:
            if not enabled():
                return None
            owners = allowed_owners()
            if owners is None:
                return None
            now = self.clock()
            if tonight(now) is None:
                return None
            with db.connect() as conn:
                if ledger.ledger_behind(conn):
                    log.warning("nightly search worker: BD's database is not up to date; queueing nothing")
                    return None
                return queue_next(conn, now, owners)
        except Exception as exc:  # noqa: BLE001  the worker must never take the app down
            self.failures += 1
            log.warning("nightly search look failed (%s); trying again in %ss", type(exc).__name__, self.interval)
            return None
        finally:
            self.ticks += 1

    def _loop(self) -> None:
        if self.boot_delay > 0 and self._stop.wait(self.boot_delay):
            return
        while not self._stop.is_set():
            self.tick()
            self._stop.wait(self.interval)


def start(interval: float = INTERVAL, clock: Callable[[], Any] | None = None, boot_delay: float = 0.0) -> Worker:
    """Start this process's worker (or return the one already running)."""
    global _current
    with _lock:
        if _current is not None and _current.running:
            return _current
        _current = Worker(interval, clock, boot_delay).start()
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
    """Start the worker, once, from the app's startup hook. False under pytest, when switched off, before Find
    email's worker has its runner, or when it could not start. Never raises. The owner list is read on every
    look, so an empty one keeps a started worker idle rather than unstarted."""
    if _under_pytest() or not enabled() or find_email_worker.runner() is None:
        return False
    try:
        start(boot_delay=BOOT_DELAY_S)
    except Exception as exc:  # noqa: BLE001
        log.warning("nightly search worker failed to start (%s)", type(exc).__name__)
        return False
    log.info("BD Nightly search on (%s to %s, Central)", config.BD_NIGHTLY_SEARCH_START_HOUR,
             config.BD_NIGHTLY_SEARCH_END_HOUR)
    return True
