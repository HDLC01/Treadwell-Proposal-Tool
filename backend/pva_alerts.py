"""Project Analytics: Over budget and Behind, on the bell (#978, spec #967, decisions 3, 4 and 5).

The words are GLOSSARY.md's (Over budget, Behind, How far off, Foreman, Foreman directory, Bell,
Urgent, Normal).

WHEN AN ALERT CAN FIRE. Only after a SCHEDULED 7:30 AM Daily refresh (pva_refresh_worker.run_once
calls after_daily_run) that read Raken fresh: its Raken block connected, not stale, read today
(Central), and the calendar read without an error or a stale copy. A run that kept Raken numbers
from an earlier day's read (or numbers that stop before yesterday) fires nothing, and leaves every
job's flags as they were, so the next fresh read
still tells the change. "Refresh now" never fires anything: it never calls in here. But one pressed
before 7:30 counts as that day's check (Hanz, 2026-12-28): inside raken_actuals' cooldown the 7:30
run takes its read instead of reading Raken again, the read is today's and fresh, and the run
compares it, once. Pressed earlier, the 7:30 run reads Raken again and compares that read; if that
read fails, the press's read (today's, through yesterday) is the one compared, so the day is still
checked once (fresh_read).

ONE ALERT PER CHANGE (decision 4). Each listed job's flags (Behind, Over budget) are compared with
the flags last told for it (kept in notification_sources, row "pva_flags"). One Urgent event goes out
when a flag is ADDED: a job going Behind or Over budget, a second flag joining the first, or a flag
that had cleared coming back. How far off growing is not a change.

BACK ON TRACK (Hanz, 2026-12-28). A job that had a flag and now has neither is one Info event
("Back on track"), to the same people, through the same path, held on a weekend like the alert. One
flag clearing while the other stays tells nobody. Either way the clearing is remembered, so a return
is news, and staying on track the next morning tells nothing.

What is not known is not a cleared flag: a job whose Budget was not read keeps its Over budget as
it was, and a job not linked keeps both. A Budget read with no estimate found is known: not Over
budget. A job left off one read keeps its flags, so coming back with the same flags is not news; one
left off for more than KEEP_DAYS is forgotten.

ONE ALERT, EVEN IF THE SAVE FAILS. An alert's source key is the job, its flags before and after, and
the stamp of the last saved state. The alerts are recorded before the state is saved, so a save that
fails (or a process that dies between the two) leaves the state where it was, and the next run makes
the same key for the same change: the store's unique source key drops it.

WHO. The Company owner, the Estimating head (the role lists) and the job's Foreman: the row's
Foreman (the plan's Foreman, else the Foreman on the job's latest calendar bar, plan_vs_actual), found
in the Foreman directory by its name ignoring case and spaces, or by one of its other spellings. A
Foreman the directory marks as having no sign-in is emailed at once (notification_store's no-sign-in
row, sent by bell_email on the next worker tick) and has no bell row; one with a sign-in gets the card
like anyone else. A name that matches nothing is a Normal item for the System alerts list (the
admin), once per name, on one card, so the directory can be filled in.

THE WEEKEND (decision 5). A weekend run's jobs are HELD, not told: the newest weekend read replaces
any earlier one, and at Monday 7 AM Central (release_held, from the Daily refresh's own five-minute
tick, and first thing in any later run) it is compared and told, with the card showing when the read
really was. So a job Over budget on Saturday and back on plan on Sunday tells nobody.

LAUNCH (spec story 86). The first run ever records what is already flagged as seen, with no email.

THE SWITCHES. BELL_PVA_ALERTS_ENABLED on | off (default ON; staging's compose keeps it OFF unless
the box's .env switches it on). BELL_PVA_ALERTS_NEEDS_ONLY on | off (default OFF; staging's compose
sets it ON, not as a ${...} value): when on, nothing is recorded unless BELL_WORKER_ONLY names the
fixture users, and only they get anything. The Urgent email itself has its own switches (bell_email).

THE MANUAL TRIGGER (run_for_test, POST /api/bell/pva-alerts/run, admin only), made for testing on
staging, where the Daily refresh is off: the same comparison on the read Project Analytics already
keeps (no Raken call), whatever the time, the day or the freshness of the read, and never the launch
baseline. It answers only on a server limited to fixture users (BELL_WORKER_ONLY set) with the switch
on, so prod refuses it.

Never raises into the Daily refresh. Logs carry fixed text and counts, never a name, an email or a
job.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
from datetime import datetime
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple
from urllib.parse import quote

import notification_routing as routing
import notification_store as store
import project_facts
import pva_allowance

log = logging.getLogger("proposal_tool.pva_alerts")

SOURCE = "pva_alerts"
STATE = "pva_flags"                 # the notification_sources row: each job's flags last told
RULE = "over_budget_behind"
BACK = "back_on_track"              # Info: every flag the job had has cleared
UNKNOWN = "foreman_unknown"
SUBJECT = "pva_job"                 # a Project Analytics job, keyed on its row key
PAGE = "/project-calendar.html"
DIRECTORY_PAGE = "/notifications.html"
BEHIND, OVER = "behind", "over_budget"
FLAGS = (BEHIND, OVER)              # the status chips' order
_WORDS = {BEHIND: ("Behind", "behind"), OVER: ("Over budget", "over")}

KEEP_DAYS = 30                      # a job left off the list this long is forgotten
_LOCK = threading.Lock()            # the Daily refresh thread and the manual trigger


class Refused(Exception):
    """The manual trigger may not run on this server (the plain reason is its message)."""


# ── the switches ─────────────────────────────────────────────────────────────
def _on(name: str, default: str) -> bool:
    return (os.environ.get(name) or default).strip().lower() not in ("off", "0", "false", "no", "")


def enabled() -> bool:
    return _on("BELL_PVA_ALERTS_ENABLED", "on")


def _only() -> Optional[set]:
    import bell                      # here: bell imports what imports this module
    return bell.only_people()


def _blocked() -> bool:
    return not enabled() or (_on("BELL_PVA_ALERTS_NEEDS_ONLY", "off") and _only() is None)


# ── what the Daily refresh read ──────────────────────────────────────────────
def fresh_read(body: Mapping[str, Any], now: datetime) -> bool:
    """Did this run read Raken fresh, today, and the calendar without an error or a stale copy?

    A Raken block marked stale only because the 7:30 read failed still counts when the read it
    kept was taken today and runs through yesterday: that is a "Refresh now" pressed before 7:30
    (nothing else reads Raken earlier the same day), and it counts as that day's check (Hanz,
    2026-12-28). Numbers that stop before yesterday, or with no "through" at all, do not."""
    raken = body.get("raken") if isinstance(body.get("raken"), Mapping) else {}
    if raken.get("state") != "connected":
        return False
    today = project_facts.biz_today(now)
    as_of = project_facts.to_central(raken.get("as_of"))
    if as_of is None or as_of.date() != today:
        return False
    if raken.get("stale") and not _through_yesterday(raken.get("through"), today):
        return False
    return bool(body.get("connected")) and not body.get("stale") and not body.get("error")


def _through_yesterday(through: Any, today) -> bool:
    """The kept read's numbers reach yesterday, the last day a read made today can hold."""
    try:
        last = datetime.strptime(str(through or ""), "%Y-%m-%d").date()
    except ValueError:
        return False
    return (today - last).days <= 1


def jobs_of(body: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Each listed job as the comparison reads it: its key, name, Job number and Foreman, the flags
    it carries, whether its Over budget and its flags are known at all, and its How far off."""
    out = []
    for r in body.get("projects") or []:
        if not isinstance(r, Mapping) or not r.get("key"):
            continue
        raken = r.get("raken") if isinstance(r.get("raken"), Mapping) else {}
        statuses = [s for s in (r.get("statuses") or []) if isinstance(s, str)]
        linked = raken.get("state") == "linked"
        off = raken.get("how_far_off") if isinstance(raken.get("how_far_off"), Mapping) else {}
        out.append({
            "key": str(r["key"]), "name": str(r.get("name") or ""),
            "job_number": str(r.get("job_number") or ""),
            "foreman": str(r.get("foreman") or "").strip(),
            "linked": linked,
            # "shown" and "none" (read, no estimate found) are known; "not_read" and a budget
            # still being read from Dropbox are not.
            "over_known": linked and raken.get("budget") in ("shown", "none")
            and not pva_allowance.of(r).looking,
            # Where its allowance came from (#1163): carried for the words, not yet said.
            "budget_source": pva_allowance.of(r).source,
            "flags": [f for f in FLAGS if f in statuses],
            "how_far_off": {f: dict(off[f]) for f in FLAGS if isinstance(off.get(f), Mapping)},
        })
    return out


# ── the Foreman directory ────────────────────────────────────────────────────
def name_key(value: Any) -> str:
    """A Foreman's name as matched: case and every space ignored ("  Juan  Ortiz" = "JuanOrtiz")."""
    return re.sub(r"\s+", "", str(value or "")).lower()


def find_foreman(name: str, directory: Iterable[Mapping[str, Any]]) -> Optional[Mapping[str, Any]]:
    want = name_key(name)
    if not want:
        return None
    for entry in directory:
        if want in {name_key(entry.get("name"))} | {name_key(s) for s in
                                                    entry.get("other_spellings") or ()}:
            return entry
    return None


# ── the card's words ─────────────────────────────────────────────────────────
def _round(n: float) -> int:
    return int(math.floor(n + 0.5))           # as the page's Math.round, never banker's


def _pct(n: Any) -> str:
    if not isinstance(n, (int, float)) or isinstance(n, bool) or not math.isfinite(n):
        return ""
    r = _round(n)
    return ("<1" if n > 0 and r == 0 else "{:,}".format(r)) + "%"


def _hours(n: Any) -> str:
    if not isinstance(n, (int, float)) or isinstance(n, bool) or not math.isfinite(n):
        return ""
    r = _round(n)
    return ("<1" if n > 0 and r == 0 else "{:,}".format(r)) + " h"


def off_text(flag: str, off: Optional[Mapping[str, Any]]) -> str:
    """How far off, worded as Project Analytics words it: "9% behind · 48 h", "3% over · 12 h"; the
    hours alone with no percent ("12 h over"); "" with no figure."""
    if not isinstance(off, Mapping):
        return ""
    word = _WORDS[flag][1]
    pc, hrs = _pct(off.get("percent")), _hours(off.get("hours"))
    if pc:
        return " · ".join(x for x in (pc + " " + word, hrs) if x)
    return " ".join(x for x in (hrs, word) if hrs)


def _job_label(job: Mapping[str, Any]) -> str:
    return " ".join(x for x in (job.get("job_number"), job.get("name")) if x) or "A job"


def _words(job: Mapping[str, Any], flags: List[str], prev: List[str]) -> Tuple[str, str]:
    if not flags:                    # back on track: name what it is no longer
        title = "Back on track: %s" % _job_label(job)
        lines = ["No longer %s." % " and ".join(_WORDS[f][0] for f in prev)]
    else:
        title = "%s: %s" % (" and ".join(_WORDS[f][0] for f in flags), _job_label(job))
        lines = []
    for f in flags:
        how = off_text(f, (job.get("how_far_off") or {}).get(f))
        lines.append("%s: %s." % (_WORDS[f][0], how) if how else "%s." % _WORDS[f][0])
    if job.get("foreman"):
        lines.append("Foreman: %s." % job["foreman"])
    return title, " ".join(lines)


def _link(job: Mapping[str, Any]) -> str:
    q = job.get("job_number") or job.get("name") or ""
    return PAGE + ("?q=" + quote(str(q), safe="") if q else "")


# ── the event ────────────────────────────────────────────────────────────────
def _event(job: Mapping[str, Any], prev: List[str], flags: List[str], at: datetime, stamp: str,
           foreman: Optional[Mapping[str, Any]], roles: Mapping[str, List[str]]) -> Dict[str, Any]:
    """The alert (a flag added), or back on track (`flags` empty: every flag in `prev` cleared)."""
    import bell                      # here: bell imports what imports this module
    rule = RULE if flags else BACK
    email = str((foreman or {}).get("email") or "").strip().lower()
    email_only = email if email and not (foreman or {}).get("has_sign_in") else ""
    routed = routing.route(rule, routing.Facts(roles=roles, foreman=email))
    signed_in = [p for p in routed if p[0] != email_only]
    staff = bell.staff_or_none()
    to = bell.only_staff(signed_in, staff)
    no_sign_in = bell._email_only(signed_in, staff)
    only = _only()
    if email_only and (only is None or email_only in only) and email_only not in no_sign_in:
        no_sign_in.append(email_only)
    title, text = _words(job, flags, prev)
    return {
        "type": rule, "level": routing.level_of(rule),
        "subject_kind": SUBJECT, "subject_key": job["key"],
        "actor_kind": "system", "occurred_at": at.isoformat(), "source": SOURCE,
        # The change itself and the saved state it was made from: a replay before the state
        # moves on is the same key, so the store drops it.
        "source_key": "pva:%s:%s>%s:%s" % (job["key"], "+".join(prev), "+".join(flags), stamp),
        "data": {"title": title, "body": text, "icon": "warning" if flags else "check",
                 "link": _link(job), "rule": rule, "page": PAGE, "flags": list(flags),
                 "email_only": no_sign_in},
        "is_test": False,
        "to": to,
    }


def _note_unknown(jobs: Iterable[Mapping[str, Any]], directory: List[Mapping[str, Any]],
                  now: datetime) -> int:
    """A Normal item for the admin for each Foreman name that matches nothing, once per name."""
    import system_alerts
    missing: Dict[str, Tuple[str, Mapping[str, Any]]] = {}
    for job in jobs:
        name = job.get("foreman") or ""
        key = name_key(name)
        if not key or key in missing or find_foreman(name, directory) is not None:
            continue
        missing["foreman_unknown:" + key] = (name, job)
    if not missing:
        return 0
    told, known = 0, store.known_keys(missing)        # raised already: not looked at again
    for source_key, (name, job) in missing.items():
        if source_key in known:
            continue
        told += system_alerts.note(
            UNKNOWN, "foreman_directory", source_key,
            "Foreman not in the Foreman directory",
            "%s is the Foreman on %s, but no Foreman in the directory has that name. Add them on "
            "Notification Sending so they get Over budget and Behind alerts." % (name, _job_label(job)),
            now=now, link=DIRECTORY_PAGE)
    return told


# ── the comparison ───────────────────────────────────────────────────────────
def _load() -> Tuple[bool, Dict[str, Any]]:
    """(is this the first run ever, the saved state). Raises NotSetUp."""
    row = store.source(STATE)
    if row is None:
        return True, {"jobs": {}, "held": None, "stamp": ""}
    try:
        saved = json.loads(row.get("read_cursor") or "{}")
    except ValueError:
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    jobs = saved.get("jobs") if isinstance(saved.get("jobs"), dict) else {}
    held = saved.get("held") if isinstance(saved.get("held"), dict) else None
    return False, {"jobs": jobs, "held": held, "stamp": str(saved.get("stamp") or "")}


def _save(state: Mapping[str, Any], now: datetime) -> None:
    store.save_source(STATE, now=now, read_cursor=json.dumps(
        {"jobs": state.get("jobs") or {}, "held": state.get("held"), "stamp": now.isoformat()},
        sort_keys=True))


def _kept(entry: Any, today) -> bool:
    """A job left off this read: still remembered, if it was last listed within KEEP_DAYS."""
    if not isinstance(entry, Mapping):
        return False
    try:
        seen = datetime.strptime(str(entry.get("seen") or ""), "%Y-%m-%d").date()
    except ValueError:
        return False
    return (today - seen).days <= KEEP_DAYS


def _compare(jobs: List[Mapping[str, Any]], state: Dict[str, Any], at: datetime, now: datetime, *,
             seen: bool) -> Dict[str, int]:
    """Compare `jobs` (read at `at`) with each job's flags last told, record the alerts, and move
    `state["jobs"]` on. Raises NotSetUp."""
    before = state.get("jobs") or {}
    stamp = str(state.get("stamp") or "")
    directory = store.foremen()
    import bell
    roles = bell._roles()
    today = project_facts.biz_now(at).date()
    listed = {job["key"] for job in jobs}
    after: Dict[str, Any] = {k: v for k, v in before.items()
                             if k not in listed and _kept(v, today)}
    out: List[Dict[str, Any]] = []
    for job in jobs:
        prev = set((before.get(job["key"]) or {}).get("flags") or ()) & set(FLAGS)
        if not job["linked"]:
            cur = set(prev)
        else:
            cur = {BEHIND} if BEHIND in job["flags"] else set()
            if (OVER in job["flags"]) if job["over_known"] else (OVER in prev):
                cur.add(OVER)
        after[job["key"]] = {"flags": [f for f in FLAGS if f in cur], "seen": today.isoformat()}
        if cur - prev or (prev and not cur):
            out.append(_event(job, [f for f in FLAGS if f in prev], [f for f in FLAGS if f in cur],
                              at, stamp, find_foreman(job.get("foreman") or "", directory),
                              roles))
    made = store.record(out, seen=seen, now=now) if out else 0
    state["jobs"] = after
    unknown = _note_unknown(jobs, directory, now)
    return {"alerts": made, "unknown_foremen": unknown, "jobs": len(jobs)}


def _release(state: Dict[str, Any], now: datetime) -> int:
    """Tell a held weekend read once its Monday 7 AM has come. Raises NotSetUp."""
    held = state.get("held")
    if not held:
        return 0
    due = project_facts.to_central(held.get("release_at"))
    if due is not None and now < due:
        return 0
    at = project_facts.to_central(held.get("at")) or now
    done = _compare(list(held.get("jobs") or []), state, at, now, seen=False)
    state["held"] = None
    return done["alerts"]


def _weekend(now: datetime) -> bool:
    return project_facts.biz_now(now).weekday() >= 5


def after_daily_run(body: Mapping[str, Any], now: Optional[datetime] = None) -> Dict[str, Any]:
    """The scheduled 7:30 AM run has finished (pva_refresh_worker.run_once). Never raises."""
    now = now or project_facts.now_utc()
    if _blocked():
        return {"fired": False, "why": "off"}
    try:
        with _LOCK:
            first, state = _load()
            released = _release(state, now)
            if not fresh_read(body, now):
                if released:
                    _save(state, now)
                log.info("pva alerts: the run did not read Raken fresh, nothing compared")
                return {"fired": False, "why": "stale", "alerts": released}
            jobs = jobs_of(body)
            if _weekend(now) and not first:
                state["held"] = {"at": now.isoformat(), "jobs": jobs,
                                 "release_at": project_facts.after_quiet_hours(now).isoformat()}
                _save(state, now)
                log.info("pva alerts: a weekend read of %d job(s) held until Monday", len(jobs))
                return {"fired": False, "why": "weekend", "alerts": released}
            done = _compare(jobs, state, now, now, seen=first)
            state["held"] = None
            _save(state, now)
        log.info("pva alerts: %d job(s) compared, %d alert(s), %d unknown Foreman name(s)%s",
                 done["jobs"], done["alerts"], done["unknown_foremen"], " (launch)" if first else "")
        return dict(done, fired=True, alerts=done["alerts"] + released)
    except store.NotSetUp:
        return {"fired": False, "why": "not_set_up"}
    except Exception as exc:  # noqa: BLE001 - the refresh outcome stands either way
        log.warning("pva alerts: not compared (%s)", type(exc).__name__)
        return {"fired": False, "why": "error"}


def release_held(now: Optional[datetime] = None) -> int:
    """Monday 7 AM: tell the newest weekend read, if one is held. Never raises."""
    now = now or project_facts.now_utc()
    if _blocked():
        return 0
    try:
        with _LOCK:
            _first, state = _load()
            if not state.get("held"):
                return 0
            told = _release(state, now)
            if state.get("held") is None:
                _save(state, now)
        return told
    except store.NotSetUp:
        return 0
    except Exception as exc:  # noqa: BLE001 - tried again on the next tick
        log.warning("pva alerts: the weekend read was not told (%s)", type(exc).__name__)
        return 0


def run_for_test(body: Mapping[str, Any], now: Optional[datetime] = None) -> Dict[str, Any]:
    """The manual trigger: the comparison on `body` (the kept read), now, whatever the day or the
    read's age, never the launch baseline. Raises Refused off a fixture-only server, NotSetUp."""
    now = now or project_facts.now_utc()
    if not enabled():
        raise Refused("Over budget and Behind alerts are switched off on this server "
                      "(BELL_PVA_ALERTS_ENABLED).")
    if _only() is None:
        raise Refused("The test trigger works only on a server limited to fixture users "
                      "(BELL_WORKER_ONLY).")
    with _LOCK:
        _first, state = _load()
        done = _compare(jobs_of(body), state, now, now, seen=False)
        state["held"] = None
        _save(state, now)
    return done
