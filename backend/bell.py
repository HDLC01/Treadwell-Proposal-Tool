"""The bell's feed (#969, #970, spec #967): each person's own notifications.

WHAT THIS MODULE DOES:

  * Today's items run on the notification worker's clock (#972, backend/notification_worker.py,
    record_todays_items), never on a feed request: Basisboard and the Lead inbox
    (notifications.collect_items). Each item goes into
    the notification store under a unique source key (its item id), so running it again never
    records it twice. THE FEED READS THE STORE AND NOTHING ELSE.
  * A Customer's steps, and what staff do in the portal, come from the portal's staff-event outbox
    (#974, bell_outbox): one row per moment, with its actor and its real time. Nothing is guessed
    from a diff of the portal's rows any more. So do the portal follow-up worker's "Follow-ups
    done" and each "Decide the other scopes" reminder (#975): the bell no longer reads the
    follow-up task list.
  * The worker's timers (#975, bell_timers): a Customer question with no staff reply for 4 office
    hours, raised again as Urgent, and a deposit still not in 7 days after approval.
  * The worker's Project scan (scan_projects), over every Project: bid dates (unsent only, one per
    Project, within 7 days, today and overdue, each raised once, closed by the system when the fact
    clears), "No bid date set", and holds ending.
  * Each event is ROUTED (#970): notification_routing turns it into the people it goes to and their
    level. A Customer's question goes to the Project's estimator, an approval to the estimator,
    Billing and the Company owner, a Basisboard move to the Estimating head, and so on. The facts
    routing needs are gathered here: the Project's estimator (project_facts: the Project's own data
    for an unsent Project, the portal's row for a sent one), the role lists, and the Notification
    Sending roster's step opt-ins and per-project adds and mutes.
  * The portal is read AWAY from every request (_PortalRead): the worker reads it on its own thread
    (read_now), and the tool's own event sites route on the last answer. Until the portal has
    answered once, an item that needs it (a roster step, the Project's estimator) waits for a later
    tick instead of being recorded with nobody on it: an item is recorded once, so a miss would be
    for good. A Project the drafts list leaves out (past its 300, or in the Trash) is read on its
    own.
  * What staff do in this tool is recorded THE MOMENT IT HAPPENS, with the real time and who did it:
    every drafts event reaches on_tool_event (drafts.add_event_listener). That replaces reading the last 100 audit events back
    on every poll. Nobody gets a row for their own action.
  * Mine is the person's own cards. All team is the newest news on every page the person may open
    (the tool's page-access list, the BD role, the system-alerts list), and it never changes the
    person's badge.
  * "No bid date set" is raised once per Project, half an hour after it was made (no_bid_date_events),
    not on the intake's first autosave, which comes before the bid date is typed.
  * The first run records everything as already seen, so launch day is quiet.
  * Mine names the unread Urgent count and the pop-up candidates (#971).
  * The old /api/notifications and /api/notifications/seen routes answer in their old shape from
    this store (old_feed, old_mark_seen), for tabs opened before the bell shipped. They go in the
    release after (#980).

The person is always the verified sign-in (main.py passes it from the auth gate); an email the
browser sends is never read. Logs carry fixed text and exception types, never an email or a card.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any, Callable, Collection, Dict, Iterable, List, Mapping, Optional, Tuple
from urllib.parse import quote

import drafts as drafts_mod
import notification_routing as routing
import notification_store as store
import notifications
import pipelines
import profiles
import project_facts

log = logging.getLogger("proposal_tool.bell")

SOURCE = "bell_items"           # today's item builder, as one source in the store
TOOL_SOURCE = "tool"            # what staff do in this tool, recorded as it happens
NOT_SET_UP = "The bell isn't set up on this server yet. Nothing is lost: it starts once it is."
MINE, TEAM = "mine", "team"

# What the main app lends this module (set_hooks): the portal call, and the board's cached copy of
# the portal's rows (None until someone has opened the board, never [] for "not known"). Both
# optional: without them routing reads the Project's own data and the roster is empty.
# `portal_ready` (tests) says whether there is a portal to ask; by default, whether its address and
# token are set.
_HOOKS: Dict[str, Optional[Callable[..., Any]]] = {"portal": None, "portal_rows": None,
                                                   "portal_ready": None}


def set_hooks(portal: Optional[Callable[..., Any]] = None,
              portal_rows: Optional[Callable[[], Optional[List[Dict[str, Any]]]]] = None) -> None:
    if portal is not None:
        _HOOKS["portal"] = portal
    if portal_rows is not None:
        _HOOKS["portal_rows"] = portal_rows


# ── which rule one of today's items is ─────────────────────────────────────
# A Customer's steps are not here: they come from the portal's outbox (bell_outbox). Bid dates are
# the Project scan's (#972, scan_projects).
_KIND_RULE = {
    "pipeline_awarded": "basisboard_awarded",
    "pipeline_sweep": "basisboard_moved",          # one sweep's moves and new ones (#973)
    "pipeline_stage": "basisboard_moved",
    "pipeline_new": "basisboard_new",
    "lead_new": "lead_new",
    "lead_estimate": "lead_estimate",
}


def rule_of(item: Mapping[str, Any]) -> str:
    """The routing rule for one of today's items, "" for any other kind."""
    return _KIND_RULE.get(str(item.get("kind") or ""), "")


def level_of(item: Mapping[str, Any]) -> str:
    return routing.level_of(rule_of(item))


def _day(value: Any) -> Optional[date]:
    """A stored calendar day ("2026-12-15", or a stamp whose first ten characters are one)."""
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def _day_words(day: date) -> str:
    return "%s %d" % (day.strftime("%b"), day.day)


# ── the facts routing needs ───────────────────────────────────────────────
_TTL_S = 60
_CACHE: Dict[str, Any] = {"staff_at": 0.0, "staff": None, "accounts": None}
_CACHE_LOCK = threading.Lock()


def _read_profiles() -> Tuple[List[str], List[str]]:
    """(active staff, every account whatever its status), read at most once a minute."""
    with _CACHE_LOCK:
        if _CACHE["staff"] is not None and time.monotonic() - _CACHE["staff_at"] < _TTL_S:
            return list(_CACHE["staff"]), list(_CACHE["accounts"] or [])
    rows = profiles.list_users()
    emails = sorted({(u.get("email") or "").strip().lower() for u in rows
                     if (u.get("status") or "active") == "active" and not u.get("banned_at")
                     and (u.get("email") or "").strip()})
    accounts = sorted({(u.get("email") or "").strip().lower() for u in rows
                       if (u.get("email") or "").strip()})
    with _CACHE_LOCK:
        _CACHE.update(staff_at=time.monotonic(), staff=emails, accounts=accounts)
    return list(emails), list(accounts)


def active_staff() -> List[str]:
    """Every active staff account's email (not paused, not banned), read at most once a minute."""
    return _read_profiles()[0]


def all_accounts() -> List[str]:
    """Every account's email, active, paused or banned: who HAS a sign-in (#976). A paused account
    is somebody who has left, never a person with no sign-in."""
    return _read_profiles()[1]


_EMPTY_ROSTER: Dict[str, Any] = {"opt_ins": {}, "adds": {}, "mutes": {}}
_DEPOSIT_STEPS = ("deposit_submitted", "deposit_received")


def _portal_configured() -> bool:
    """Is there a portal to ask? A server with none (local work) has an empty roster and no sent
    Proposals: that is known, not "not read yet"."""
    ready = _HOOKS.get("portal_ready")
    if ready is not None:
        return bool(ready())
    return bool((os.environ.get("PORTAL_ADMIN_URL") or "").strip()
                and (os.environ.get("SERVICE_TOKEN") or "").strip())


def _spawn(read: Callable[[], None]) -> None:
    """Run one portal read in the background (tests run it at once, or hold it)."""
    threading.Thread(target=read, name="bell-portal-read", daemon=True).start()


class _PortalRead:
    """One thing the bell reads from the portal, read AWAY from the feed request (#967: a slow
    portal must never hold the bell). A poll gets the last answer at once; a stale one (a minute
    old) starts ONE background read, never two at a time, however many tabs poll. A failed read
    keeps the last good answer and is tried again a minute later. `get` is None until the portal
    has answered once, which callers read as "not known yet", never as "nobody"."""

    def __init__(self, name: str, read: Callable[[], Any]) -> None:
        self._name, self._read = name, read
        self._lock = threading.Lock()
        self._value: Any = None
        self._at: Optional[float] = None
        self._busy = False

    def reset(self) -> None:
        with self._lock:
            self._value, self._at, self._busy = None, None, False

    def get(self, refresh: bool = True) -> Any:
        with self._lock:
            start = refresh and not self._busy and (
                self._at is None or time.monotonic() - self._at >= _TTL_S)
            if start:
                self._busy = True
        if start:
            try:
                _spawn(self._refresh)
            except Exception as exc:  # noqa: BLE001 - no thread: try again on the next poll
                log.warning("bell: the %s read did not start (%s)", self._name, type(exc).__name__)
                with self._lock:
                    self._busy = False
        with self._lock:
            return self._value

    def _refresh(self) -> None:
        try:
            value = self._read()
        except Exception as exc:  # noqa: BLE001 - keep the last good answer
            log.warning("bell: the %s could not be read (%s)", self._name, type(exc).__name__)
            value = None
        with self._lock:
            if value is not None:
                self._value = value
            self._at = time.monotonic()
            self._busy = False

    def read_now(self) -> Tuple[bool, Any]:
        """Read it here and now: the notification worker's own read (#972), on its thread, away
        from every request. Answers (answered, value): True and the fresh answer, or False and the
        last good one (None when there never was one). The answer is kept for the tool's own event
        sites, which route on what is held and never ask the portal themselves."""
        try:
            value = self._read()
        except Exception as exc:  # noqa: BLE001 - keep the last good answer
            log.warning("bell: the %s could not be read (%s)", self._name, type(exc).__name__)
            with self._lock:
                return False, self._value
        with self._lock:
            ok = value is not None
            if ok:
                self._value = value
                self._at = time.monotonic()
            return ok, self._value


def _read_roster() -> Dict[str, Any]:
    """The Notification Sending roster, as routing reads it: each step's opt-ins (an explicit ON
    cell; the team floor is the portal's email list, not a bell rule), and each Project's adds and
    mutes. Two portal calls; any failure raises, so the last good roster is kept."""
    out: Dict[str, Any] = {"opt_ins": {}, "adds": {}, "mutes": {}}
    portal = _HOOKS.get("portal")
    if portal is None or not _portal_configured():
        return out
    rows = (portal("/api/admin/notify-recipients", "GET") or {}).get("recipients") or []
    for r in rows:
        kind = str(r.get("kind") or "")
        if not r.get("enabled", True) or kind == "general":
            continue
        for step in (_DEPOSIT_STEPS if kind == "deposit" else (kind,)):
            out["opt_ins"].setdefault(step, []).append(str(r.get("email") or ""))
    over = (portal("/api/admin/notify-overrides", "GET") or {}).get("overrides") or []
    for o in over:
        mode = "adds" if o.get("mode") == "add" else "mutes" if o.get("mode") == "mute" else ""
        if mode:
            out[mode].setdefault(str(o.get("proposal_id")), []).append(str(o.get("email") or ""))
    return out


STATUS_PATH = "/api/admin/proposal-status"
# The portal's follow-up worker as its status read last described it (#977): {"enabled",
# "heartbeat_at", "tick_seconds"}, or None from a portal that does not say.
_FOLLOWUP_WORKER: Dict[str, Any] = {"state": None}


def followup_worker_state() -> Optional[Mapping[str, Any]]:
    """The portal's follow-up worker heartbeat, from its last status read (#977), or None."""
    found = _FOLLOWUP_WORKER.get("state")
    return found if isinstance(found, Mapping) else None


def _read_sent_rows() -> Dict[str, Mapping[str, Any]]:
    """The portal's row of every SENT Proposal, by Proposal id, from its slim status read (#974),
    never the whole board: where a sent Project's estimator is read (an assignment made from the
    board lands on the row only), what the bid date check leaves out, and a sent Proposal's pause.
    A scope waiting for its group's combined email is not sent yet (`sent` false), and a deleted
    Proposal is not on the read at all."""
    portal = _HOOKS.get("portal")
    if not _portal_configured() or portal is None:
        return {}
    found = portal(STATUS_PATH, "GET") or {}
    rows = found.get("proposals")
    if not isinstance(rows, list):
        raise ValueError("the portal's status read came back without its proposals")
    worker = found.get("followup_worker")
    _FOLLOWUP_WORKER["state"] = dict(worker) if isinstance(worker, Mapping) else None
    return {str(r.get("proposal_id")): r for r in rows
            if isinstance(r, Mapping) and r.get("proposal_id") and r.get("sent", True)}


_ROSTER = _PortalRead("notification roster", _read_roster)
_SENT_ROWS = _PortalRead("portal rows", _read_sent_rows)


def roster(refresh: bool = True) -> Optional[Dict[str, Any]]:
    """The Notification Sending roster (_read_roster), or None until the portal has answered."""
    found = _ROSTER.get(refresh)
    if found is None and not _portal_configured():
        return dict(_EMPTY_ROSTER)
    return found


def reset_for_tests() -> None:
    with _CACHE_LOCK:
        _CACHE.update(staff_at=0.0, staff=None, accounts=None)
    _ROSTER.reset()
    _SENT_ROWS.reset()
    _FOLLOWUP_WORKER["state"] = None


def _portal_rows(refresh: bool = True) -> Optional[Dict[str, Mapping[str, Any]]]:
    """The portal's rows of sent Proposals by Proposal id. The bell's own read (a minute old at
    most) first; before it has answered, the board's cached copy if someone has opened the board;
    None when neither is known yet."""
    own = _SENT_ROWS.get(refresh)
    if own is not None:
        return own
    reader = _HOOKS.get("portal_rows")
    board = None
    if reader is not None:
        try:
            board = reader()
        except Exception as exc:  # noqa: BLE001 - as good as not known yet
            log.warning("bell: the board's portal rows could not be read (%s)", type(exc).__name__)
    if board is not None:
        return {str(r.get("proposal_id")): r for r in board
                if r.get("proposal_id") and not r.get("scope_send_pending")}
    return None if _portal_configured() else {}


def _roles() -> Dict[str, List[str]]:
    try:
        return store.roles()
    except store.NotSetUp:
        raise
    except Exception as exc:  # noqa: BLE001 - nobody on a role list this time, not a crash
        log.warning("bell: the role lists could not be read (%s)", type(exc).__name__)
        return {}


def _picks(summary: Optional[Mapping[str, Any]]) -> Tuple[List[str], List[str]]:
    """An unsent Project's own adds and mutes (drafts.set_notify_picks), when the caller holds them."""
    picks = (summary or {}).get("notify_picks") or {}
    if not isinstance(picks, Mapping):
        return [], []
    return list(picks.get("add") or []), list(picks.get("mute") or [])


def _facts(pid: str, summary: Optional[Mapping[str, Any]], rows: Mapping[str, Mapping[str, Any]],
           roles: Mapping[str, List[str]], rost: Mapping[str, Any], *, actor: str = "",
           new_estimator: str = "") -> routing.Facts:
    portal_row = rows.get(pid) if pid else None
    adds, mutes = _picks(summary)
    if pid:
        adds += list(rost["adds"].get(pid, []))
        mutes += list(rost["mutes"].get(pid, []))
    return routing.Facts(
        estimator=project_facts.estimator_of(summary, portal_row) if (summary or portal_row)
        else "",
        creator=str((summary or {}).get("owner_email") or ""),
        new_estimator=new_estimator, actor=actor, roles=roles,
        step_opt_ins=rost["opt_ins"], project_adds=adds, project_mutes=mutes)


def _key_of(pid: str, summary: Optional[Mapping[str, Any]],
            groups: Mapping[str, List[Mapping[str, Any]]]) -> str:
    """The Project key, as the board draws it. A scope the drafts list does not hold (just trashed,
    the list a moment behind, or a Project past its 300) is judged as the board would judge it were
    it there: still in its group when the group's live-member rule keeps it."""
    s = dict(summary or {})
    s.setdefault("id", pid)
    key = project_facts.project_key_of(s, groups)
    gid = str(s.get("scope_group_id") or "")
    members = groups.get(gid) if gid else None
    if members and not any(str(m.get("id")) == pid for m in members):
        live = drafts_mod.live_scope_members([dict(m) for m in members] + [s])
        if any(str(m.get("id")) == pid for m in live):
            return project_facts.project_key(pid, gid)
    return key or ("proposal:" + pid if pid else "")


def only_people() -> Optional[set]:
    """BELL_WORKER_ONLY: the people the bell may give rows to on this server (staging's fixture
    users, #972), or None for everybody. Comma-separated emails, any case."""
    raw = (os.environ.get("BELL_WORKER_ONLY") or "").strip()
    if not raw:
        return None
    return {e.strip().lower() for e in raw.split(",") if e.strip()}


def _only_staff(pairs: List[Tuple[str, str]], staff: Iterable[str]) -> List[Tuple[str, str]]:
    """Leave out paused and removed accounts, when the staff list could be read at all, and anyone
    BELL_WORKER_ONLY leaves out."""
    staff = set(staff)
    only = only_people()
    return [p for p in pairs if (not staff or p[0] in staff) and (only is None or p[0] in only)]


def _email_only(pairs: List[Tuple[str, str]], staff: Iterable[str]) -> List[str]:
    """The Urgent recipients with no sign-in (#976): routed to, with no account at all, when the
    staff list could be read, and allowed by BELL_WORKER_ONLY. They get the email at once and no
    bell card (notification_store). A Normal or Info item for such a person is not sent anywhere.
    A paused or banned account is NOT one of them: that person has left, and _only_staff leaves
    them out of the bell, so they are left out of the email too."""
    if not set(staff):
        return []
    try:
        accounts = set(all_accounts())
    except Exception as exc:  # noqa: BLE001 - nobody is emailed on a list that can't be read
        log.warning("bell: the account list could not be read (%s)", type(exc).__name__)
        return []
    if not accounts:
        return []
    only = only_people()
    return [p for p, lvl in pairs if lvl == store.URGENT and p not in accounts
            and (only is None or p in only)]


def _page(subject_kind: str, rule: str, summary: Optional[Mapping[str, Any]]) -> str:
    """The page an event belongs to, which decides who sees it on All team."""
    if subject_kind == "project":
        return pipelines.BOARD_PAGE[pipelines.pipeline_of((summary or {}).get("audience"))]
    if subject_kind == "basisboard" or rule.startswith("basisboard_"):
        return "/crm.html"
    if subject_kind == "lead" or rule.startswith("lead_"):
        return "/leads.html"
    return "/portal.html"


# ── today's items as events ───────────────────────────────────────────────
_NO_ROWS: Mapping[str, Mapping[str, Any]] = {}


def to_events(items: Iterable[Mapping[str, Any]], summaries: Iterable[Mapping[str, Any]],
              *, roles: Optional[Mapping[str, List[str]]] = None,
              rost: Optional[Mapping[str, Any]] = _EMPTY_ROSTER,
              rows: Optional[Mapping[str, Mapping[str, Any]]] = _NO_ROWS,
              staff: Iterable[str] = (),
              extra: Optional[Mapping[str, Mapping[str, Any]]] = None) -> List[Dict[str, Any]]:
    """Today's items as routed store events. All news on one Project shares its Project key (scope
    group, else parent Proposal, else the Proposal), so it lands on one card; a Basisboard
    opportunity and a Lead are their own subjects; anything else is its own card.

    NOT KNOWN YET IS NOT NOBODY. `rost` None (the roster not read yet) holds back a roster step's
    items, and `rows` None (the sent Proposals not read yet) the items that go to the Project's
    estimator: they come back on the next poll, where recording them now would record them once,
    for good, without the people they are for. `extra` is {Proposal id: summary} for Projects the
    drafts list leaves out."""
    summaries = list(summaries)
    by_id = {str(s.get("id")): s for s in summaries if s.get("id")}
    groups = project_facts.scope_groups(summaries)
    roles = roles or {}
    extra = extra or {}
    staff = list(staff)
    now = project_facts.now_utc()
    out: List[Dict[str, Any]] = []
    for it in items:
        key = str(it.get("id") or "")
        rule = rule_of(it)
        found = routing.RULES.get(rule)
        if not key or found is None:
            continue
        pid = str(it.get("proposal_id") or "").strip()
        if found.step and rost is None:
            continue                       # the roster is not read yet: next poll
        if pid and rows is None and routing.ESTIMATOR in found.to:
            continue                       # whose Project it is is not known yet: next poll
        ref = str(it.get("ref") or "").strip()
        summary = (by_id.get(pid) or extra.get(pid)) if pid else None
        project_key = _key_of(pid, summary, groups) if pid else ""
        kind = str(it.get("kind") or "")
        if project_key:
            subject = ("project", project_key)
        elif ref and kind.startswith("pipeline_"):
            subject = ("basisboard", ref)
        elif ref and kind == "lead_new":
            subject = ("lead", ref)
        else:
            subject = ("item", key)
        occurred = project_facts.to_central(it.get("ts")) or now
        body = it.get("body") or ""
        facts = _facts(pid, summary, rows or _NO_ROWS, roles, rost or _EMPTY_ROSTER)
        routed = routing.route(rule, facts)
        out.append({
            "type": kind or "item",
            "level": routing.level_of(rule),
            "subject_kind": subject[0],
            "subject_key": subject[1],
            "project_key": project_key or None,
            "proposal_id": pid or None,
            "actor_kind": "system",
            "occurred_at": occurred.isoformat(),
            "source": SOURCE,
            "source_key": key,
            "data": {"title": it.get("title") or "", "body": body,
                     "icon": it.get("icon") or "info", "link": it.get("link") or "",
                     "rule": rule, "page": _page(subject[0], rule, summary),
                     "email_only": _email_only(routed, staff)},
            "is_test": bool((summary or {}).get("is_test")),
            "to": _only_staff(routed, staff),
        })
    return out


# ── what staff do in this tool, recorded as it happens ─────────────────────
_ACTION_RULE = {
    "assigned": "assigned",
    "trashed": "trashed",
    "won": "won_by_hand",
    "handed_off": "handed_off",
    "on_hold": "on_hold",
    "brought_back": "brought_back",
    "closed_lost": "closed_lost",
    "reactivated": "reactivated",
    "to_dropbox": "to_dropbox",
    "marked_test": "marked_test",
    "marked_real": "marked_real",
}
_ACTION_ICON = {
    "assigned": "user-plus", "trashed": "trash", "won_by_hand": "check-circle",
    "handed_off": "arrow-right", "on_hold": "pause", "brought_back": "undo",
    "closed_lost": "x", "reactivated": "undo", "to_dropbox": "folder",
    "marked_test": "flag", "marked_real": "flag", "no_bid_date": "clock",
    "bid_date_soon": "clock", "bid_date_today": "clock", "bid_date_overdue": "clock",
    "hold_ended": "play",
}


def person_name(email: Any) -> str:
    """"will.smith@wetreadwell.com" -> "Will Smith": the name a card gives a teammate."""
    local = str(email or "").split("@")[0]
    words = [w for w in re.split(r"[._-]+", local) if w]
    # Two letters are initials ("rj@" is RJ, not "Rj").
    return " ".join(w.upper() if len(w) <= 2 else w[:1].upper() + w[1:]
                    for w in words) or "A teammate"


def _one_summary(pid: str) -> Optional[Dict[str, Any]]:
    """One Project read on its own, in the drafts list's shape (plus its own adds and mutes): for a
    Project the list leaves out, or holds a moment behind. None when it can't be read."""
    try:
        row = drafts_mod.load_draft(pid)
    except Exception as exc:  # noqa: BLE001 - route on what the list has
        log.warning("bell: a Project could not be read (%s)", type(exc).__name__)
        return None
    if row is None:
        return None
    found = drafts_mod._summary(dict(row, deleted_at=None))
    found["notify_picks"] = (row.get("data") or {}).get("notify_picks")
    return found


def _summary_for(pid: str) -> Tuple[Optional[Dict[str, Any]], Dict[str, List[Mapping[str, Any]]]]:
    """A Project's summary and the scope groups (for its Project key). The Project is read on its
    own, because the list can be a moment behind (log_event runs before the list's cache is
    cleared) and leaves out a Project in the Trash; the list's own summary is the fallback."""
    try:
        summaries = drafts_mod.list_drafts()
    except Exception as exc:  # noqa: BLE001 - read the one Project instead
        log.warning("bell: the drafts list could not be read (%s)", type(exc).__name__)
        summaries = []
    groups = project_facts.scope_groups(summaries)
    listed = next((dict(s) for s in summaries if str(s.get("id")) == pid), None)
    return _one_summary(pid) or listed, groups


def _projects_outside_the_list(items: Iterable[Mapping[str, Any]],
                               summaries: Iterable[Mapping[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """{Proposal id: summary} for the NEW items about a Project the drafts list leaves out (one past
    its 300, or one in the Trash), each read on its own: whose it is, and which board it is on
    (a GC Project's news is the GC board's). Only for items not recorded yet, so a poll does not
    read the same old Project again and again."""
    listed = {str(s.get("id")) for s in summaries if s.get("id")}
    want: Dict[str, List[str]] = {}
    for it in items:
        pid = str(it.get("proposal_id") or "").strip()
        if pid and pid not in listed and it.get("id") and rule_of(it):
            want.setdefault(pid, []).append(str(it.get("id")))
    if not want:
        return {}
    known = store.known_keys(k for keys in want.values() for k in keys)
    out: Dict[str, Dict[str, Any]] = {}
    for pid, keys in want.items():
        if all(k in known for k in keys):
            continue
        found = _one_summary(pid)
        if found is not None:
            out[pid] = found
    return out


def on_tool_event(project_id: Optional[str], actor_email: Optional[str], action: str,
                  detail: Mapping[str, Any], at: str) -> None:
    """drafts.log_event's listener: what staff just did to a Project, as a bell event with the real
    time and who did it. Best-effort: a bell that can't record never fails the action, and a bell
    that isn't set up yet records nothing."""
    pid = str(project_id or "").strip()
    if not pid:
        if action in _ACCESS_WORDS:
            _record_access_change(actor_email or "", action, detail or {}, at)
        return
    try:
        if action == "purged_project":
            store.close_proposal(pid)
            return
        rule = _ACTION_RULE.get(action)
        if rule:
            _record_action(pid, rule, actor_email or "", detail or {}, at)
    except store.NotSetUp:
        return
    except Exception as exc:  # noqa: BLE001 - see the docstring
        log.warning("bell: a tool event was not recorded (%s)", type(exc).__name__)


# A role or access change (#977): Info for the System alerts list, never for whoever made it.
_ACCESS_WORDS = {
    "role_changed": "Role changed",
    "status_changed": "Account status changed",
    "banned": "Account banned",
    "unbanned": "Account unbanned",
    "deleted_user": "Account removed",
    "nav_access_changed": "Page access changed for a role",
    "special_permissions_changed": "Special permissions changed",
    # Who hears what: a Notification Sending role list, the System alerts list among them.
    "bell_role_changed": "Notification role list changed",
}
_NOBODY_NAMED = ("nav_access_changed", "special_permissions_changed", "bell_role_changed")


def _target_name(detail: Mapping[str, Any]) -> str:
    """Whose account changed, as a name: the change's own email, else the account it names."""
    email = str(detail.get("email") or "")
    if not email and detail.get("target"):
        try:
            email = str((profiles.get_by_id(str(detail.get("target"))) or {}).get("email") or "")
        except Exception as exc:  # noqa: BLE001 - the line names nobody instead
            log.warning("bell: an account could not be read (%s)", type(exc).__name__)
    return person_name(email) if email else ""


def _record_access_change(actor: str, action: str, detail: Mapping[str, Any], at: str) -> None:
    import system_alerts              # here: it imports this module
    words = _ACCESS_WORDS[action]
    who = _target_name(detail) if action not in _NOBODY_NAMED else ""
    extra = ""
    if action == "bell_role_changed" and detail.get("role"):
        role = str(detail.get("role") or "").strip().lower()
        extra = ": " + routing.ROLE_LABELS.get(role, role)
    elif action == "role_changed" and detail.get("role"):
        extra = " to " + str(detail.get("role"))
    elif action == "status_changed" and detail.get("status"):
        extra = " to " + str(detail.get("status"))
    body = words + (" for " + who if who else "") + extra + (
        " · by " + person_name(actor) if actor else "")
    # Whose change, in the key too: two changes in the same instant are two items, not one.
    whose = "|".join(str(detail.get(k) or "") for k in ("target", "email", "role"))
    system_alerts.note("access_changed", "access",
                       "access:%s:%s:%s:%s" % (action, actor, at, whose),
                       "Access changed", body, now=project_facts.to_central(at), actor=actor)


def _tool_event(pid: str, rule: str, summary: Optional[Mapping[str, Any]],
                groups: Mapping[str, List[Mapping[str, Any]]], *, actor: str, at: str,
                source_key: str, body: str, link: str, new_estimator: str = "",
                team_body: str = "") -> Dict[str, Any]:
    """One staff action as a routed event. Recorded once, the moment it happens, with what the bell
    knows then: the portal is never asked from here (the action's own request must not wait on
    it)."""
    rost = (roster(refresh=False) or _EMPTY_ROSTER) if routing.RULES[rule].step else _EMPTY_ROSTER
    ev = _project_event(pid, rule, summary, _key_of(pid, summary, groups), roles=_roles(),
                        rost=rost, rows=_portal_rows(refresh=False) or _NO_ROWS,
                        staff=_staff_or_none(), actor=actor, at=at, source_key=source_key,
                        body=body, link=link, new_estimator=new_estimator)
    if team_body:
        ev["data"]["team_body"] = team_body
    return ev


def _project_event(pid: str, rule: str, summary: Optional[Mapping[str, Any]], key: str, *,
                   roles: Mapping[str, List[str]], rost: Mapping[str, Any],
                   rows: Mapping[str, Mapping[str, Any]], staff: Iterable[str], actor: str,
                   at: str, source_key: str, body: str, link: str,
                   new_estimator: str = "") -> Dict[str, Any]:
    facts = _facts(pid, summary, rows, roles, rost, actor=actor, new_estimator=new_estimator)
    routed = routing.route(rule, facts)
    return {
        "type": rule, "level": routing.level_of(rule),
        "subject_kind": "project", "subject_key": key, "project_key": key, "proposal_id": pid,
        "actor_kind": "staff" if actor else "system", "actor_email": actor or None,
        "occurred_at": at, "source": TOOL_SOURCE, "source_key": source_key,
        "data": {"title": str((summary or {}).get("project_name") or "A project"), "body": body,
                 "icon": _ACTION_ICON.get(rule, "info"), "link": link, "rule": rule,
                 "page": _page("project", rule, summary),
                 "email_only": _email_only(routed, staff)},
        "is_test": bool((summary or {}).get("is_test")),
        "to": _only_staff(routed, staff),
    }


def _staff_or_none() -> List[str]:
    try:
        return active_staff()
    except Exception as exc:  # noqa: BLE001 - nobody is left out when the list can't be read
        log.warning("bell: the staff list could not be read (%s)", type(exc).__name__)
        return []


def _board_link(pid: str, summary: Optional[Mapping[str, Any]]) -> str:
    page = pipelines.BOARD_PAGE[pipelines.pipeline_of((summary or {}).get("audience"))]
    return "%s?open=%s" % (page, pid)


def _record_action(pid: str, rule: str, actor: str, detail: Mapping[str, Any], at: str) -> None:
    summary, groups = _summary_for(pid)
    words = routing.RULES[rule].words
    who = person_name(actor) if actor else ""
    new_estimator = str(detail.get("to") or "") if rule == "assigned" else ""
    team_body = ""
    if rule == "assigned":
        body = words + (" by " + who if who else "")
        # "Assigned to you" is the new estimator's line; anyone else's All team says who.
        if new_estimator:
            team_body = "Assigned to " + person_name(new_estimator) + (" by " + who if who else "")
    else:
        extra = ""
        if rule == "to_dropbox" and detail.get("label"):
            extra = " · " + str(detail.get("label"))
        reason = detail.get("reason")
        if rule in ("closed_lost", "on_hold") and reason:
            extra = " · " + str(reason).replace("_", " ")
        body = words + extra + (" · by " + who if who else "")
    if rule == "trashed":
        link = "/trash.html"
    elif rule == "to_dropbox" and str(detail.get("folder_url") or "").startswith("https://"):
        link = str(detail.get("folder_url"))
    else:
        link = _board_link(pid, summary)
    ev = _tool_event(pid, rule, summary, groups, actor=actor, at=at,
                     source_key="tool:%s:%s:%s" % (rule, pid, at), body=body, link=link,
                     new_estimator=new_estimator, team_body=team_body)
    store.record([ev])


# "No bid date set" (Info, the Project's estimator), once per Project. NOT at the first save: the
# intake autosaves a couple of seconds after the first keystroke, usually before the bid date is
# typed, and a line raised then stays on the bell saying something false about a Project that has
# its bid date a minute later. It is raised when the Project is this old and still has none.
NO_BID_DATE_AFTER = timedelta(minutes=30)


def _projects(summaries: Iterable[Mapping[str, Any]]) -> Dict[str, List[Mapping[str, Any]]]:
    """{Project key: its Proposals' summaries}, as the board groups them, archived ones left out."""
    summaries = list(summaries)
    groups = project_facts.scope_groups(summaries)
    projects: Dict[str, List[Mapping[str, Any]]] = {}
    for s in summaries:
        if s.get("id") and not s.get("archived"):
            projects.setdefault(_key_of(str(s["id"]), s, groups), []).append(s)
    return projects


def _first(members: List[Mapping[str, Any]]) -> Mapping[str, Any]:
    """A Project's FIRST Proposal: its oldest live scope, or the estimate the others were made from.
    It stays the same when the Project later gains a scope, so a Project is told once."""
    return sorted(members, key=lambda m: (str(m.get("created_at") or ""), str(m.get("id"))))[0]


def no_bid_date_events(summaries: Iterable[Mapping[str, Any]], *,
                       rows: Mapping[str, Mapping[str, Any]], roles: Mapping[str, List[str]],
                       staff: Iterable[str], now: datetime,
                       since: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """One "No bid date set" event for each Project that has had none for NO_BID_DATE_AFTER.

    One per Project: Scopes and the proposals made from one estimate share its bid date, so the
    Project has one when any of them has. The event is keyed on the Project's first Proposal
    (_first). Left out, as the bid date rules leave them (#967): archived, Test, closed Lost and
    sent Projects, and any made before `since` (the bell's launch: what the old bell already showed
    is not news)."""
    staff = list(staff)
    out: List[Dict[str, Any]] = []
    for key, members in _projects(summaries).items():
        if any(m.get("deadline") for m in members):
            continue
        if any(drafts_mod.draft_is_test(dict(m)) or m.get("closed_lost_reason")
               or str(m.get("id")) in rows for m in members):
            continue
        first = _first(members)
        made = project_facts.to_central(first.get("created_at"))
        if made is None or now - made < NO_BID_DATE_AFTER or (since is not None and made < since):
            continue
        pid = str(first["id"])
        out.append(_project_event(
            pid, "no_bid_date", first, key, roles=roles, rost=_EMPTY_ROSTER, rows=rows,
            staff=staff, actor="", at=(made + NO_BID_DATE_AFTER).isoformat(),
            source_key="no_bid_date:" + pid, body=routing.RULES["no_bid_date"].words,
            link="/?d=%s&edit=1" % pid))
    return out


# ── the Project scan (#972): bid dates and holds ending ────────────────────
# Run by the notification worker (backend/notification_worker.py) every few minutes and at each
# Central day boundary, over EVERY Project (drafts.list_all_drafts), never the board's 300, and only
# with the portal's answer of what is sent from that same tick: only the portal knows what is sent,
# so while it can't be reached the scan waits rather than take a sent job for an unsent one.
SCAN_SOURCE = "project_scan"        # the scan, as one source in the store, with its own baseline
SOON_DAYS = 7                       # a bid date this many days off, or fewer, is "soon"
HOLD_NEWS_DAYS = 7                  # a hold that ended longer ago than this is not news
BID_RULES = ("bid_date_soon", "bid_date_today", "bid_date_overdue")
_BID_WORDS = {
    "bid_date_soon": "Bid date soon: {day}",
    "bid_date_today": "Bid date today: {day}",
    "bid_date_overdue": "Bid date overdue: {day}",
}


def bid_step(due: date, today: date) -> Optional[Tuple[str, date]]:
    """The bid date step a Project is on today (Central), and the day that step started: soon from
    7 days before, today on the day, overdue from the day after. None further off than 7 days."""
    days = (due - today).days
    if days < 0:
        return "bid_date_overdue", due + timedelta(days=1)
    if days == 0:
        return "bid_date_today", due
    if days <= SOON_DAYS:
        return "bid_date_soon", due - timedelta(days=SOON_DAYS)
    return None


def _start_of(day: date) -> str:
    """The moment a Central calendar day starts, as a stamp: a bid date is a day, never UTC
    midnight (6 PM the evening before in Central)."""
    found = project_facts.to_central(day.isoformat())
    return found.isoformat() if found else ""


def bid_date_events(summaries: Iterable[Mapping[str, Any]], *,
                    rows: Mapping[str, Mapping[str, Any]], roles: Mapping[str, List[str]],
                    staff: Iterable[str], now: datetime,
                    rost: Mapping[str, Any] = _EMPTY_ROSTER
                    ) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """The bid date events for the step each Project is on now, and {first Proposal's id: its
    Project's bid date} for every Project on a step.

    Only an unsent Project (no portal row for any of its Proposals), never one Won, Handed off,
    closed Lost, archived or Test (decision Q10 on #967). One per Project: its Scopes and the
    proposals made from one estimate share the Project's card, and the Project's bid date is the
    soonest one among them. Each step is keyed on the Project's FIRST Proposal (_first), the step
    and the date, so it is raised once, dated from the Central moment it started, and a moved bid
    date is new news. Never on the Project key: that changes when a scope is added or trashed
    (proposal:A becomes group:G), and the same step would be raised a second time. The card is
    still the Project's. `rost` carries the portal's per-project mutes (decision 7)."""
    today = project_facts.biz_today(now)
    staff = list(staff)
    out: List[Dict[str, Any]] = []
    on_step: Dict[str, str] = {}
    for key, members in _projects(summaries).items():
        if any(drafts_mod.draft_is_test(dict(m)) or m.get("closed_lost_reason") or m.get("won_at")
               or m.get("handed_off_at") or str(m.get("id")) in rows for m in members):
            continue
        dues = sorted(d for d in (_day(m.get("deadline")) for m in members) if d is not None)
        step = bid_step(dues[0], today) if dues else None
        if step is None:
            continue
        rule, started = step
        due = dues[0]
        first = _first(members)
        pid = str(first["id"])
        on_step[pid] = due.isoformat()
        ev = _project_event(
            pid, rule, first, key, roles=roles, rost=rost, rows=rows, staff=staff,
            actor="", at=_start_of(started), source_key="bid_date:%s:%s:%s" % (rule, pid, due),
            body=_BID_WORDS[rule].format(day=_day_words(due)), link="/?d=%s&edit=1" % pid)
        ev["source"] = SCAN_SOURCE
        ev["data"]["due"] = due.isoformat()
        out.append(ev)
    return out, on_step


def hold_end_events(summaries: Iterable[Mapping[str, Any]], *,
                    rows: Mapping[str, Mapping[str, Any]], roles: Mapping[str, List[str]],
                    staff: Iterable[str], now: datetime,
                    rost: Mapping[str, Any] = _EMPTY_ROSTER) -> List[Dict[str, Any]]:
    """A Normal event for the Project's estimator when an On hold until-date has ended: an unsent
    Project's hold (its saved `on_hold.until`), or a sent Proposal's pause (the portal row's
    `followup_state.paused_until`). The until-date is the last day of the hold, as the board's
    "Paused to" chip reads it, so it has ended from the start of the next Central day. Once per
    hold, and once per Project: Scopes paused to the same day are one item, keyed on the
    Project's first Proposal like the bid dates. One that ended more than HOLD_NEWS_DAYS ago is not
    news, and a Test or closed-Lost Project gets none, as the bid date rules leave them out."""
    today = project_facts.biz_today(now)
    summaries = list(summaries)
    by_id = {str(s.get("id")): s for s in summaries if s.get("id")}
    groups = project_facts.scope_groups(summaries)
    first_of: Dict[str, str] = {}
    for members in _projects(summaries).values():
        head = str(_first(members)["id"])
        for m in members:
            first_of[str(m["id"])] = head
    staff = list(staff)
    out: List[Dict[str, Any]] = []

    def add(pid: str, summary: Mapping[str, Any], until: Optional[date], words: str,
            where: str) -> None:
        if until is None:
            return
        ended = until + timedelta(days=1)
        if ended > today or (today - ended).days > HOLD_NEWS_DAYS:
            return
        if drafts_mod.draft_is_test(dict(summary)) or summary.get("closed_lost_reason"):
            return
        key = _key_of(pid, summary, groups)
        ev = _project_event(
            pid, "hold_ended", summary, key, roles=roles, rost=rost, rows=rows,
            staff=staff, actor="", at=_start_of(ended),
            source_key="hold_ended:%s:%s:%s" % (where, first_of.get(pid, pid), until),
            body=words.format(day=_day_words(until)), link=_board_link(pid, summary))
        ev["source"] = SCAN_SOURCE
        out.append(ev)

    for s in summaries:
        pid = str(s.get("id") or "")
        if pid and not s.get("archived") and s.get("on_hold_reason") and pid not in rows:
            add(pid, s, _day(s.get("on_hold_until")), "Hold ended (it was until {day})", "draft")
    for pid, row in rows.items():
        summary = by_id.get(str(pid))
        if summary is None or summary.get("archived"):
            continue
        if str(row.get("proposal_status") or "") in ("closed_lost", "approved"):
            continue
        state = row.get("followup_state") if isinstance(row.get("followup_state"), Mapping) else {}
        add(str(pid), summary, _day(state.get("paused_until")),
            "Pause ended (it was until {day})", "portal")
    return out


DEADLINE_KINDS = ("deadline_none", "deadline_overdue", "deadline_today", "deadline_soon")


def scan_projects(now: datetime, rows: Mapping[str, Mapping[str, Any]],
                  rost: Optional[Mapping[str, Any]] = None) -> int:
    """One Project scan: every Project's bid date step, "No bid date set", and holds ending, routed
    and recorded. `rows` is the portal's rows of sent Proposals FROM THIS TICK (the caller does not
    scan without them); `rost` the roster the worker holds, for the per-project mutes. The scan's
    first run records what already exists as seen, with no badge, and its bid date alerts as read:
    seen alone would still pin every long-forgotten unsent bid as an Urgent "overdue" card at
    launch, which must be quiet (story 86).

    It then closes, by the system, every bid date alert whose fact has cleared: the Project was
    sent, Won, Lost, archived, marked Test, trashed, or its bid date moved. The builder's old
    per-Proposal deadline items (#969) are closed too: the scan's one card per Project replaces
    them. Raises NotSetUp, and whatever reading every Project raises (the next tick tries again:
    a scan with no list must never read it as "no Projects" and close every alert)."""
    summaries = drafts_mod.list_all_drafts()
    first = store.source(SCAN_SOURCE) is None
    roles, staff = _roles(), _staff_or_none()
    rost = rost or _EMPTY_ROSTER
    bids, on_step = bid_date_events(summaries, rows=rows, roles=roles, staff=staff, now=now,
                                    rost=rost)
    events = bids + hold_end_events(summaries, rows=rows, roles=roles, staff=staff, now=now,
                                    rost=rost)
    launched = project_facts.to_central((store.source(SOURCE) or {}).get("baseline_at"))
    events += no_bid_date_events(summaries, rows=rows, roles=roles, staff=staff, now=now,
                                 since=launched)
    new = store.record(events, seen=first, now=now)
    # Judged by the first Proposal the alert was raised on, never the Project key (see
    # bid_date_events). At the first scan every bid date alert is closed: the launch baseline.
    stale = [e["id"] for e in store.open_events(SCAN_SOURCE, BID_RULES)
             if first or on_step.get(str(e.get("proposal_id") or ""))
             != (e.get("data") or {}).get("due")]
    stale += [e["id"] for e in store.open_events(SOURCE, DEADLINE_KINDS)]
    if stale:
        store.close_events(stale, now=now)
    if first:
        store.save_source(SCAN_SOURCE, now=now, baseline_at=now.isoformat(),
                          last_good_at=now.isoformat())
    return new


drafts_mod.add_event_listener(on_tool_event)


# ── today's items, recorded by the worker ──────────────────────────────────
def record_todays_items(*, basisboard: bool, rost: Optional[Mapping[str, Any]],
                        rows: Optional[Mapping[str, Mapping[str, Any]]],
                        baseline: Collection[str] = (),
                        found: Optional[Dict[str, Any]] = None) -> int:
    """Record today's items, routed: the notification worker's job on its own clock (#972), never a
    feed request's. Basisboard and the Lead inbox when `basisboard` says this run reads them (the
    worker decides, on its office-hours clock, #973; `baseline` names the reads that are a first
    read, `found` is given what was read: notifications.collect_items). `rost` and `rows` are the
    roster and the sent Proposals' rows as the worker holds them (None: not known yet, see
    to_events). The portal's follow-up decision tasks are no longer read here: each reminder is
    its own outbox row (#975, bell_outbox).
    A sweep's Basisboard moves and new opportunities are one item (group_sweeps). Basisboard's
    snapshots are saved only after their items are recorded.

    The first run is the baseline: everything that already exists is recorded as seen, so nobody's
    badge starts high; it waits for the portal's first answer, or it would miss items. Answers how
    many events were new. Raises NotSetUp."""
    src = store.source(SOURCE)
    first = src is None
    if first and (rost is None or rows is None):
        # Before Basisboard is read: a read this run would throw away spends the shared daily
        # quota.
        return 0
    items, saves = notifications.collect_items(basisboard=basisboard, baseline=baseline,
                                               found=found)
    items = list(items)
    try:
        summaries = drafts_mod.list_drafts()
    except Exception as exc:  # noqa: BLE001 - the items still record, routed on what is known
        log.warning("bell: the drafts list could not be read (%s)", type(exc).__name__)
        summaries = []
    items = group_sweeps(items)
    events = to_events(items, summaries, roles=_roles(), rost=rost, rows=rows,
                       staff=_staff_or_none(), extra=_projects_outside_the_list(items, summaries))
    new = store.record(events, seen=first)
    for save in saves:
        save()
    if first:
        now = project_facts.now_utc()
        store.save_source(SOURCE, now=now, baseline_at=now.isoformat(),
                          last_good_at=now.isoformat())
    return new


# ── an estimate drafted from a Lead (the Lead autopilot) ─────────────────────
def record_lead_estimate(draft_id: str, title: str, body: str = "") -> int:
    """The Lead autopilot drafted an estimate from a Lead: one Normal item for the Estimating head,
    on the new Project's card, recorded at once (nothing about the inbox changes when a draft is
    made, so no read would ever notice it). Keyed on the draft: recorded once. Never raises into
    the autopilot's sweep; answers how many events were new."""
    did = str(draft_id or "").strip()
    if not did:
        return 0
    try:
        summary, groups = _summary_for(did)
        item = {"id": "lead:est:" + did, "kind": "lead_estimate", "icon": "calculator",
                "proposal_id": did, "ts": project_facts.now_utc().isoformat(),
                "link": "/?d=%s&edit=1" % did, "title": title or "A lead",
                "body": body or "Estimate drafted from a lead"}
        events = to_events([item], [summary] if summary else [], roles=_roles(), rost=None,
                           rows=_NO_ROWS, staff=_staff_or_none())
        return store.record(events)
    except store.NotSetUp:
        return 0
    except Exception as exc:  # noqa: BLE001 - a bell item is not worth the sweep
        log.warning("bell: the lead estimate item was not recorded (%s)", type(exc).__name__)
        return 0


# ── Basisboard and Leads (#973) ─────────────────────────────────────────────
# Read by the notification worker every 15 minutes in office hours (notification_worker). A sweep's
# stage moves and new opportunities are ONE Info item, so twenty moves take one line and never
# count in the badge; Awarded stays its own Normal item. An opportunity on the Bid Calendar whose
# bid date is NO_PROJECT_WITHIN days out or closer, with no Project in the tool, is a Normal item
# (scan_basisboard). A Lead scored "pursue" is a Normal item (record_lead_pursue). All of it is the
# Estimating head's.
BASISBOARD_SOURCE = "basisboard"   # the events below, and the worker's read of Basisboard
_SWEEP_KINDS = ("pipeline_stage", "pipeline_new")
_SWEEP_SHOWN = 3                   # opportunities a sweep's line names before "plus N others"
NO_PROJECT = "basisboard_no_project"
NO_PROJECT_WITHIN = 7              # days: the same window as a Project's "Bid date soon"
LEAD_PURSUE = "lead_pursue"


def _plural(n: int, word: str) -> str:
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def _sweep_item(ts: str, members: List[Mapping[str, Any]]) -> Dict[str, Any]:
    """One sweep's moves and new opportunities as one item, its own card. A sweep of one keeps that
    opportunity's own line, on that opportunity's card (where its Awarded or no-Project item goes
    too); more read "BasisBoard: 20 moves, 2 new" and name the first few."""
    ref = "sweep:" + ts
    if len(members) == 1:
        title, body = str(members[0].get("title") or ""), str(members[0].get("body") or "")
        ref = str(members[0].get("ref") or "") or ref
    else:
        moves = [m for m in members if m.get("kind") == "pipeline_stage"]
        new = [m for m in members if m.get("kind") == "pipeline_new"]
        parts = ([_plural(len(moves), "move")] if moves else []) + (
            ["%d new" % len(new)] if new else [])
        title = "BasisBoard: " + ", ".join(parts)
        named = ["%s to %s" % (m.get("title") or "A bid", m.get("stage") or "a new stage")
                 for m in moves] + ["%s new" % (m.get("title") or "A bid") for m in new]
        body = ", ".join(named[:_SWEEP_SHOWN])
        if len(named) > _SWEEP_SHOWN:
            body += ", plus %s" % _plural(len(named) - _SWEEP_SHOWN, "other")
    return {"id": "pl:sweep:" + ts, "kind": "pipeline_sweep", "icon": "arrow-right",
            "ref": ref, "ts": ts, "link": "/crm.html", "title": title, "body": body}


def group_sweeps(items: Iterable[Mapping[str, Any]]) -> List[Mapping[str, Any]]:
    """Today's items with each Basisboard sweep's moves and new opportunities folded into one item
    (a sweep's changes share their detection time). A sweep whose changes the bell already recorded
    one row per opportunity, before #973, is left out rather than announced again. Raises
    NotSetUp."""
    rest: List[Mapping[str, Any]] = []
    sweeps: Dict[str, List[Mapping[str, Any]]] = {}
    for it in items:
        if str(it.get("kind") or "") in _SWEEP_KINDS and it.get("ts") and it.get("id"):
            sweeps.setdefault(str(it["ts"]), []).append(it)
        else:
            rest.append(it)
    if not sweeps:
        return rest
    known = store.known_keys(str(m["id"]) for ms in sweeps.values() for m in ms)
    for ts, members in sweeps.items():
        if not any(str(m["id"]) in known for m in members):
            rest.append(_sweep_item(ts, members))
    return rest


def _name_key(name: Any) -> str:
    """A name as compared for "is there a Project for it": lower case, letters and digits only."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", str(name or "").lower()).split())


def _has_project(name: str, projects: Iterable[str]) -> bool:
    """Is there a Project of this opportunity's name: the same words, or one name holding the other
    as whole words ("Riverside Clinic" and "Riverside Clinic Phase 2"), when the shorter one is long
    enough to mean something. An opportunity with no name is never raised.

    A guess, because nothing links an opportunity to a Project today (an open question on #967).
    It errs both ways: a Project filed under another name (the GC's, an address) leaves the item
    raised, and an older Project whose name holds this one ("Walmart" in "Walmart Remodel Topeka")
    hides it. Only the board's newest opportunities (basisboard_client._max_projects, 300) are
    checked, not the Bid Calendar's whole history: reading that would cost Basisboard requests."""
    if not name:
        return True
    for other in projects:
        short, long_ = sorted((name, other), key=len)
        if short == long_ or (len(short) >= 6 and (" %s " % short) in (" %s " % long_)):
            return True
    return False


def scan_basisboard(opportunities: Iterable[Mapping[str, Any]], now: datetime, *,
                    first: bool = False) -> int:
    """The Bid Calendar's opportunities with no Project: each one whose bid date is
    NO_PROJECT_WITHIN days out or closer (Central), not Awarded, submitted, Lost or archived, and
    with no Project in the tool of its name, is one Normal item for the Estimating head, raised
    once. `opportunities` is what the worker's read found THIS TICK (never a copy kept from an
    outage). `first`: the first read's baseline, recorded as seen. An item whose opportunity has
    since got a Project, been decided, or passed its date is read by the system. Raises NotSetUp,
    and whatever reading every Project raises (then nothing is raised and nothing closed)."""
    projects = {_name_key(s.get("project_name")) for s in drafts_mod.list_all_drafts()} - {""}
    today = project_facts.biz_today(now)
    due: Dict[str, Tuple[Mapping[str, Any], date]] = {}
    for o in opportunities:
        oid = str(o.get("id") or "").strip()
        when = project_facts.to_central(o.get("bid_deadline_at"))
        if not oid or when is None or any(o.get(k) for k in ("awarded", "submitted", "lost",
                                                             "archived")):
            continue
        if 0 <= (when.date() - today).days <= NO_PROJECT_WITHIN and \
                not _has_project(_name_key(o.get("name")), projects):
            due[oid] = (o, when.date())
    roles, staff = _roles(), _staff_or_none()
    to = _only_staff(routing.route(NO_PROJECT, routing.Facts(roles=roles)), staff)
    events = [{
        "type": NO_PROJECT, "level": routing.level_of(NO_PROJECT),
        "subject_kind": "basisboard", "subject_key": oid, "actor_kind": "system",
        "occurred_at": now.isoformat(), "source": BASISBOARD_SOURCE,
        "source_key": "bb:no_project:" + oid,
        "data": {"title": str(o.get("name") or "A bid"),
                 "body": "Bid date %s on the Bid Calendar, no Project started" % _day_words(day),
                 # Its page is the one it opens, so All team shows it only to people who may.
                 "icon": "calendar", "link": "/calendar.html", "rule": NO_PROJECT,
                 "page": "/calendar.html", "ref": oid},
        "to": to,
    } for oid, (o, day) in due.items()]
    new = store.record(events, seen=first, now=now)
    cleared = [e["id"] for e in store.open_events(BASISBOARD_SOURCE, [NO_PROJECT])
               if str((e.get("data") or {}).get("ref") or "") not in due]
    if cleared:
        store.close_events(cleared, now=now)
    return new


def record_lead_pursue(msg: Mapping[str, Any], ai: Mapping[str, Any],
                       actor_email: Optional[str] = "") -> None:
    """A Lead scored "pursue" (main._prequalify_lead: the Score button and the Lead autopilot) is a
    Normal item for the Estimating head, on the Lead's own card, once per Lead. Nobody gets it for a
    score they asked for themselves; the autopilot is the system. Best-effort: a bell that can't
    record never fails the score."""
    if str((ai or {}).get("recommendation") or "").strip().lower() != "pursue":
        return
    mid = str((msg or {}).get("id") or "").strip()
    if not mid:
        return
    try:
        actor = str(actor_email or "").strip().lower()
        person = actor if "@" in actor else ""
        company = str(((msg.get("company") or {}).get("name") or "")).strip()
        body = "Scored pursue"
        try:
            body += " · fit %d" % int(float(ai.get("fit_score")))
        except (TypeError, ValueError):
            pass
        if company:
            body += " · " + company
        title = str((msg.get("project") or {}).get("name") or msg.get("subject") or "A lead")
        store.record([{
            "type": LEAD_PURSUE, "level": routing.level_of(LEAD_PURSUE),
            "subject_kind": "lead", "subject_key": mid,
            "actor_kind": "staff" if person else "system", "actor_email": person or None,
            "occurred_at": project_facts.now_utc().isoformat(), "source": TOOL_SOURCE,
            "source_key": "lead:pursue:" + mid,
            "data": {"title": title, "body": body, "icon": "star",
                     "link": "/leads.html?open=" + quote(mid, safe=""), "rule": LEAD_PURSUE,
                     "page": _page("lead", LEAD_PURSUE, None)},
            "to": _only_staff(routing.route(LEAD_PURSUE, routing.Facts(roles=_roles(),
                                                                       actor=person)),
                              _staff_or_none()),
        }])
    except store.NotSetUp:
        return
    except Exception as exc:  # noqa: BLE001 - see the docstring
        log.warning("bell: a Lead score was not recorded (%s)", type(exc).__name__)


# ── for other recorders (bell_bd.py) ─────────────────────────────────────
# Public names for the helpers another module's items lean on. Each calls the private one at call
# time, so a test that replaces the private helper still reaches it, and renaming the private one
# breaks here, at import, rather than silently inside bd/notify.py's best-effort catch.
def only_staff(pairs: List[Tuple[str, str]], staff: Iterable[str]) -> List[Tuple[str, str]]:
    """Leave out paused and removed accounts, and anyone BELL_WORKER_ONLY leaves out."""
    return _only_staff(pairs, staff)


def staff_or_none() -> List[str]:
    """The active staff list, or [] (nobody left out) when it can't be read."""
    return _staff_or_none()


def plural(n: int, word: str) -> str:
    """"1 call", "5 calls"."""
    return _plural(n, word)


# ── the feed ──────────────────────────────────────────────────────────────
def not_set_up() -> Dict[str, Any]:
    return {"ok": True, "set_up": False, "note": NOT_SET_UP, "cards": [], "badge": 0,
            "urgent": 0, "popups": [], "popup_rows": {}, "sources": []}


def has_bd_role(email: str) -> bool:
    """Does this person hold an active BD login (bd.users)? False whenever BD is off or can't be
    asked: BD items are shown only to people known to hold a BD role."""
    try:
        from bd import db as bd_db
        from bd import web as bd_web
        if not (bd_web.is_enabled() and bd_db.is_configured()):
            return False
        with bd_db.connect() as conn:
            row = conn.execute("select active from users where email = %s",
                               ((email or "").strip().lower(),)).fetchone()
        return bool(row and row["active"])
    except Exception as exc:  # noqa: BLE001 - see the docstring
        log.warning("bell: the BD role could not be read (%s)", type(exc).__name__)
        return False


def team_filter(person: str, denied_pages: Iterable[str], *, bd_role: bool,
                roles: Mapping[str, List[str]]) -> Callable[[Mapping[str, Any]], bool]:
    """Which events All team shows this person: those on a page they may open. BD items need a BD
    role, system alerts the system-alerts list, and a Gmail connection's item is its owner's alone
    (#979: nobody else's business); every other item is judged by its page against the pages the
    person's role is denied (a GC Project's page is the GC board)."""
    denied = {str(p).lower() for p in denied_pages}
    alerts = {e.lower() for e in roles.get(routing.SYSTEM_ALERTS, [])}

    def may_see(ev: Mapping[str, Any]) -> bool:
        kind = str(ev.get("subject_kind") or "")
        if kind.startswith("bd"):
            return bd_role
        if kind == "system":
            return person in alerts
        if kind == "gmail":
            return bool(person) and str(ev.get("subject_key") or "").lower() == person
        data = ev.get("data") or {}
        # Events recorded before #970 carry no page: judged by what they are about.
        page = str(data.get("page") or _page(kind, str(data.get("rule") or ""), None)).lower()
        return page not in denied
    return may_see


def feed(person: str, now: Optional[datetime] = None, *, view: str = MINE,
         denied_pages: Iterable[str] = (), bd_role: Optional[bool] = None) -> Dict[str, Any]:
    """The bell for one signed-in person: Mine (their own cards, the unread Urgent count and the
    pop-up candidates) or All team, with the plain lines that say a source is down (`sources`).

    READS THE STORE AND NOTHING ELSE (#972). The notification worker reads the sources on its own
    clock and records what is new; this never calls the portal, Basisboard, the Lead inbox or the
    Projects list, so a slow source can never hold the bell. Never raises for a missing table: that
    is "not set up"."""
    import bell_timers              # here: both import this module
    import notification_worker
    person = (person or "").strip().lower()
    try:
        if view == TEAM:
            may_see = team_filter(person, denied_pages,
                                  bd_role=has_bd_role(person) if bd_role is None else bd_role,
                                  roles=_roles())
            out = store.team_feed(person, may_see, now=now)
        else:
            out = store.feed(person, now=now)
        lines = notification_worker.source_lines(now)
        # The Handled button (#975, decision 20 on #967): a card of your own holding a Customer
        # question, or its 4-office-hour escalation, while that question still waits for a reply
        # (bell_timers.handle_cards), whatever the card's newest line and read or not.
        offers = bell_timers.handle_cards(person, out.get("cards") or [])
    except store.NotSetUp:
        return not_set_up()
    for card in out.get("cards") or []:
        card["handle"] = card.get("id") in offers
    return {"ok": True, "set_up": True, "view": TEAM if view == TEAM else MINE, **out,
            "sources": lines}


# ── the old routes, for one release (#974; removed by #980) ───────────────────
# /api/notifications and /api/notifications/seen, as a tab opened before the bell shipped still
# calls them (the old sign-in script): the same shape as before, served from THIS store and for the
# signed-in person only. The old JSON state file and its one team-wide "last seen" are gone.
_OLD_SEVERITY = {store.URGENT: "high", store.NORMAL: "medium", store.INFO: "info"}


def old_feed(person: str, now: Optional[datetime] = None) -> Dict[str, Any]:
    """{"notifications": [...], "unread": n, "last_seen_at": stamp}: the person's own cards as the
    old panel drew its items, newest news first, and their badge as the count. `last_seen_at` is
    now, so the old panel's own "newer than last seen" test toasts nothing a second time. Raises
    NotSetUp."""
    person = (person or "").strip().lower()
    now = now or project_facts.now_utc()
    if not person:
        return {"notifications": [], "unread": 0, "last_seen_at": now.isoformat()}
    found = store.feed(person, now=now)
    items = [{"id": c["id"], "kind": c.get("kind") or "", "icon": c.get("icon") or "info",
              "severity": _OLD_SEVERITY.get(c.get("level"), "info"), "title": c.get("title") or "",
              "body": c.get("body") or "", "link": c.get("link") or "",
              "ts": c.get("occurred_at") or "", "proposal_id": None}
             for c in found["cards"]]
    return {"notifications": items, "unread": int(found.get("badge") or 0),
            "last_seen_at": now.isoformat()}


def old_mark_seen(person: str) -> int:
    """The old "seen" (it cleared the whole team's badge): now this person's own cards, seen up to
    their newest row, exactly what the new panel's seen does once it is open. Answers the badge.
    Raises NotSetUp."""
    person = (person or "").strip().lower()
    if not person:
        return 0
    newest = max([int(c.get("row_id") or 0) for c in store.feed(person)["cards"]] or [0])
    return store.mark_seen(person, newest)


# ── the role lists (the Notification Sending page) ─────────────────────────
def role_lists() -> Dict[str, Any]:
    """Every role list with its label, for the Notification Sending page. Raises NotSetUp."""
    saved = store.roles()
    return {"roles": [{"role": r, "label": routing.ROLE_LABELS[r], "emails": saved.get(r, [])}
                      for r in routing.ROLES]}


class RoleListFull(ValueError):
    """A change would put more than ROLE_LIST_MAX people on one role list."""


ROLE_LIST_MAX = 50


def set_role_list(role: str, emails: Iterable[str]) -> List[str]:
    if role not in routing.ROLES:
        raise ValueError("unknown role")
    return store.set_role(role, emails)


def change_role_list(role: str, *, add: Iterable[str] = (),
                     remove: Iterable[str] = ()) -> List[str]:
    """One tab's change to a role list (people put on, people taken off), applied to the list as
    stored, so two people saving at once keep both changes. Answers the list as saved."""
    if role not in routing.ROLES:
        raise ValueError("unknown role")
    return store.change_role(role, add=add, remove=remove, most=ROLE_LIST_MAX, full=RoleListFull)
