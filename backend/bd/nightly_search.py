"""The Nightly search (#1069, spec #1064; GLOSSARY.md "Nightly search", "Unconfirmed email", "Unconfirmed phone"):
overnight, with nobody pressing it, Find email's own search runs for BD and Maintenance contacts missing an
email or a phone, and its best result goes into each still-empty field as an Unconfirmed value.

    from bd import nightly_search
    nightly_search.Worker(clock=...).tick()        # one look: queue the next automatic run, or nothing
    nightly_search.queue_next(conn, now, owners)   # the look's step, inside one transaction
    nightly_search.looks_again(conn, contact_id)   # when it looks again for an empty field (#1105)

THIS MODULE ONLY QUEUES. Each look records at most one automatic find run (find_runs.automatic, no starter,
migration 027; find_runs.wanted, the fields it is for, migration 034), and Find email's worker
(bd/find_email_worker.py) runs it: the web-only Claude call, the checks, the found details. Since #1103 nobody
searches by hand, so this is the only search. The choice and the fill happen in the transaction that keeps the
results (find_email._keep and _fill), so they see the contact as it is then.

WHEN. A look queues only inside the night's window, in Central time: from BD_NIGHTLY_SEARCH_START_HOUR (1 AM)
until BD_NIGHTLY_SEARCH_END_HOUR (5 AM), judged against an injectable clock (bizdate.now_central by default,
the business clock: never the machine's, which runs ~13 hours ahead). Nothing is queued after the end hour,
and a missed night is not made up during the day. The night is the Central date of the start hour.

APOLLO FIRST (#1148, spec #1144; bd/apollo_search.py). With Apollo on, a look first takes the next person on the
credit week's This Week list who is missing an email and has had no Apollo lookup, and marks the run Apollo's
(find_runs.apollo_queued). That run is outside the night's 10, and its `wanted` (what Claude may be asked) may be
empty: a person inside Claude's wait still gets Apollo.

HOW MANY. At most PER_NIGHT (10) automatic runs are created in one night. The count lives in the database
(automatic runs whose created_at falls in the night; created_at is the look's own moment), so a restart
mid-night never doubles a night. One automatic run at a time: a look queues the next only after the last one
ended, so no automatic run waits long enough to be failed as stale. A transaction advisory lock (LOCK) makes
two processes take turns, so two looks at the same moment still make one run.

WHO (decision 1, settled questions 2, 3 and 15; #1105, spec #1102 S3; _PICK and due_sql below). The rule is per
field. A field is due when it is blank (empty or only spaces, Find email's own test), no found detail of its kind is
still shown (that is Results waiting, #1104: it waits for a person to pick), and the night is past its wait
(next_look_sql): RETRY_DAYS (90) after the Central date of the latest finished automatic search that looked for the
field, or of a later Wrong, remove of that field, and, after every FAILED_TRIES (3) failed automatic tries for the
field in a row since that search, 90 days after the last of them. A run looks for a field when its find_runs.wanted
lists it (a run from before 034 looked for every empty field), so a phone-only retry never moves the email's wait.
A field no automatic search has finished on, with fewer than 3 failed tries, has no wait. So a field the search
filled is never due while it holds the value (it is not blank), a filled value removed as wrong with no other result
of its kind left waits 90 days from the removal, and a failed or stopped try does not use up the search. Only automatic runs count: a person's searches from before #1103 start no
wait (settled question 3 (b)). The run records the due fields (find_runs.wanted), and Find email's worker asks
Claude only for those and fills only those, so a field with results waiting keeps them for a person.

A contact is picked when at least one field is due, its BD account is not archived (companies.archived_at,
Archived account, #1017; the person's own archive column is inert since 028), it is not a Possible duplicate, it
had no automatic run this night (a failed one waits for a later night), no search is open on it, and its owner is
allowed. Order: contacts no automatic search has finished on first, then the ones due again; inside each group,
contacts on a row of this week's list first, then BD before Maintenance, then the oldest contact first, so a new
contact goes to the back of its group. A contact with only failed tries counts as never searched.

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

from . import apollo, bizdate, config, db, find_email, find_email_worker, ledger

log = logging.getLogger("bd.nightly_search")

PER_NIGHT = 10              # automatic runs created in one night, at most (decision 2)
FAILED_TRIES = 3            # failed automatic tries in a row, then a wait of RETRY_DAYS (settled question 2; #1105)
RETRY_DAYS = 90            # a field the search found nothing for waits this long (#1105, spec #1102 S3)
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


# ── who is due (#1105, spec #1102 S3) ────────────────────────────────────────────────────────────
# SQL of the contact alias `c` (this module's own queries) and a kind from KINDS, never a value from outside. Time
# zone and event kinds are this code's own constants. Everything is PER FIELD: a run counts for a field only when it
# looked for it (_searched_for), so a phone-only retry never moves the email's wait.
_TZ = bizdate.BIZ_TZ_NAME
KINDS = ("email", "phone")


def _searched_for(kind: str) -> str:
    """SQL, true for a find_runs row `r` that looked for `kind`: its wanted lists it, or it is from before 034
    (wanted null), when a run looked for every empty field."""
    return "(r.wanted is null or '" + kind + "' = any(r.wanted))"


def _per_kind(template: str) -> str:
    return ", ".join(template.format(k=k, s=_searched_for(k)) for k in KINDS)


# The laterals each due/next-look expression reads, worked out once per contact:
#   rd.done_id_<kind>, rd.done_at_<kind>  its latest finished automatic search that looked for the field
#   rf.fails_<kind>                       failed automatic tries for the field since that search
#   rf.last_fail_<kind>                   the last failed automatic try for the field
#   rw.wrong_<kind>                       its latest Wrong, remove of the field
_RUNS = (
    " cross join lateral (select "
    + _per_kind("max(r.id) filter (where r.state = 'done' and {s}) as done_id_{k},"
                " max(coalesce(r.finished_at, r.created_at)) filter (where r.state = 'done' and {s}) as done_at_{k}")
    + " from find_runs r where r.contact_id = c.id and r.automatic) rd"
    " cross join lateral (select "
    + _per_kind("count(*) filter (where r.state = 'failed' and {s} and r.id > coalesce(rd.done_id_{k}, 0))"
                " as fails_{k}, max(r.created_at) filter (where r.state = 'failed' and {s}) as last_fail_{k}")
    + " from find_runs r where r.contact_id = c.id and r.automatic) rf"
    " cross join lateral (select "
    + ", ".join("max(e.at) filter (where e.kind = '" + find_email.WRONG_EVENT[k] + "') as wrong_" + k for k in KINDS)
    + " from events e where e.contact_id = c.id and e.kind in ("
    + ", ".join("'" + find_email.WRONG_EVENT[k] + "'" for k in KINDS) + ")) rw"
)


def field_open_sql(kind: str) -> str:
    """SQL, true while contact `c`'s field is one a search may look for: empty (only spaces counts as empty, Find
    email's own test), with no found detail of that kind still shown (that would be Results waiting, #1104)."""
    return ("(btrim(coalesce(c." + kind + ", '')) = '' and not exists (select 1 from found_details fdo"
            " where fdo.contact_id = c.id and fdo.kind = '" + kind + "' and fdo.status = 'shown' and not fdo.moved))")


def next_look_sql(kind: str) -> str:
    """SQL (reads _RUNS), the Central date the field waits out before the Nightly search looks for it again, or
    null when it need not wait. The later of: RETRY_DAYS after the latest finished automatic search that looked
    for the field, or after a later Wrong, remove of it (settled #1105 question 1); and, after every FAILED_TRIES
    failed automatic tries for it since that search, RETRY_DAYS after the last of them (question 2). Only
    automatic runs count: a person's search from before #1103 starts no wait. A date, so "looks again after
    <date>" holds: the search looks on a night later than it."""
    days, tries = str(int(RETRY_DAYS)), str(int(FAILED_TRIES))
    return ("greatest("
            "case when rd.done_at_{k} is not null then (greatest(rd.done_at_{k}, rw.wrong_{k}) at time zone '{tz}')"
            "::date + {days} end, "
            "case when rf.fails_{k} > 0 and mod(rf.fails_{k}, {tries}) = 0 then (rf.last_fail_{k} at time zone"
            " '{tz}')::date + {days} end)").format(k=kind, tz=_TZ, days=days, tries=tries)


def nothing_found_sql(kind: str) -> str:
    """SQL (reads _RUNS), true when a finished automatic search looked for the field and no value of that kind
    found by any search is in use or waiting for Confirmed (found_details used / filled): the foot's "Nothing found
    yet". False after failed tries alone, and for a found value a person then cleared."""
    return ("(rd.done_id_" + kind + " is not null and not exists (select 1 from found_details fdn"
            " where fdn.contact_id = c.id and fdn.kind = '" + kind + "' and fdn.status in ('used', 'filled')))")


def due_sql(kind: str, night: str) -> str:
    """SQL, true when the field is due on `night` (a SQL date expression, a placeholder of the caller's)."""
    return "(" + field_open_sql(kind) + " and coalesce(" + next_look_sql(kind) + " < " + night + ", true))"


_PICK = (
    "select x.id, x.due_email, x.due_phone from ("
    " select c.id, c.category, c.created_at,"
    " " + due_sql("email", "%(night)s::date") + " as due_email,"
    " " + due_sql("phone", "%(night)s::date") + " as due_phone,"
    " (rd.done_id_email is not null or rd.done_id_phone is not null) as retry,"
    " exists (select 1 from tasks t join task_batches b on b.id = t.batch_id"
    "         where t.contact_id = c.id and b.week_start = %(week)s) as this_week"
    " from contacts c"
    " join companies co on co.id = c.company_id"
    " left join users u on u.id = c.owner_id"
    + _RUNS +
    " where (btrim(coalesce(c.email, '')) = '' or btrim(coalesce(c.phone, '')) = '')"
    " and co.archived_at is null"
    " and c.duplicate_of is null"
    " and not exists (select 1 from find_runs r where r.contact_id = c.id and r.automatic"
    "      and r.created_at >= %(night_start)s and r.created_at < %(night_end)s)"
    " and not exists (select 1 from find_runs r where r.contact_id = c.id and r.state in ('queued', 'running'))"
    " and (%(everyone)s or lower(u.email) = any(%(owners)s::text[]))"
    ") x where x.due_email or x.due_phone"
    " order by x.retry, x.this_week desc, (x.category = 'bd') desc, x.created_at, x.id"
    " limit 1"
)


# The fields due for one contact: what Claude is asked on a run Apollo's order queues (#1148).
_DUE_ONE = (
    "select " + ", ".join(due_sql(k, "%(night)s::date") + " as due_" + k for k in KINDS)
    + " from contacts c join companies co on co.id = c.company_id left join users u on u.id = c.owner_id" + _RUNS
    + " where c.id = %(id)s"
)


_LOOKS_AGAIN = (
    "select " + _per_kind("case when " + field_open_sql("{k}") + " then " + next_look_sql("{k}") + " end as after_{k},"
                          " " + nothing_found_sql("{k}") + " as nothing_{k}")
    + " from contacts c join companies co on co.id = c.company_id left join users u on u.id = c.owner_id" + _RUNS
    + " where c.id = %(id)s and co.archived_at is null and c.duplicate_of is null"
    " and (%(everyone)s or lower(u.email) = any(%(owners)s::text[]))"
)


def looks_again(conn, contact_id: int) -> dict:
    """{"email": {"after": date, "nothing_found": bool} | None, "phone": the same}: for each empty field with nothing
    of its kind left to pick that waits (next_look_sql), the Central date after which the Nightly search looks for
    it again (the results box's foot), and whether a finished search found nothing for it (nothing_found_sql: the
    foot's "Nothing found yet"). None for a field with no wait (no automatic search looked for it, or it holds a
    value, or results wait), and both None whenever the Nightly search would not look: switched off, the contact's
    owner not allowed, its account archived, or a Possible duplicate."""
    none = {"email": None, "phone": None}
    owners = allowed_owners() if enabled() else None
    if owners is None:
        return none
    everyone = owners == EVERYONE
    row = conn.execute(_LOOKS_AGAIN, {"id": contact_id, "everyone": everyone,
                                      "owners": [] if everyone else sorted(owners)}).fetchone()
    if row is None:
        return none
    return {k: ({"after": row["after_" + k], "nothing_found": bool(row["nothing_" + k])}
                if row["after_" + k] is not None else None) for k in KINDS}


# ── a look ───────────────────────────────────────────────────────────────────────────────────────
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
    # A run in Apollo's order whose lookup failed was Claude's search after all: it is one of the night's 10.
    failed = conn.execute("select count(*) as n from find_runs r where r.automatic and r.apollo_queued"
                          " and cardinality(r.wanted) > 0 and r.created_at >= %s and r.created_at < %s"
                          " and not exists (select 1 from apollo_lookups a where a.contact_id = r.contact_id)",
                          (start, end)).fetchone()["n"]
    if apollo.enabled() and failed < PER_NIGHT:     # Apollo's order first (#1148), outside the night's 10
        from . import apollo_search
        contact_id = apollo_search.pick(conn, night, owners, start, end)
        if contact_id is not None:
            due = conn.execute(_DUE_ONE, {"id": contact_id, "night": night}).fetchone()
            return _queue(conn, now, contact_id, [k for k in KINDS if due["due_" + k]], by_apollo=True)
    made = conn.execute("select count(*) as n from find_runs where automatic and not apollo_queued"
                        " and created_at >= %s and created_at < %s", (start, end)).fetchone()["n"] + failed
    if made >= PER_NIGHT:
        return None
    everyone = owners == EVERYONE
    pick = conn.execute(_PICK, {
        "night": night, "night_start": start, "night_end": end, "everyone": everyone,
        "owners": [] if everyone else sorted(owners), "week": bizdate.week_start(night)}).fetchone()
    if pick is None:
        return None
    made_now = _queue(conn, now, pick["id"], [kind for kind in KINDS if pick["due_" + kind]])
    if made_now is not None:
        log.info("nightly search queued run %s for contact %s (%s of %s tonight)", made_now["run_id"], pick["id"],
                 made + 1, PER_NIGHT)
    return made_now


def _queue(conn, now: Any, contact_id: int, wanted: list, by_apollo: bool = False) -> dict | None:
    """Record the automatic run, or None when another search opened on the contact at this very moment."""
    run = conn.execute(
        "insert into find_runs (contact_id, automatic, created_at, wanted, apollo_queued) values (%s, true, %s, %s, %s)"
        " on conflict (contact_id) where state in ('queued', 'running') do nothing returning id",
        (contact_id, bizdate.parse_ts(now), wanted, by_apollo)).fetchone()
    if run is None:
        return None
    if by_apollo:
        log.info("nightly search queued run %s for contact %s (Apollo's order)", run["id"], contact_id)
    return {"run_id": run["id"], "contact_id": contact_id}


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
