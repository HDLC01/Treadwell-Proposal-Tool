"""The bell's feed (#969, #970, spec #967): each person's own notifications.

WHAT THIS MODULE DOES:

  * Today's item builder (notifications.collect_items) still runs on the feed request (#972 moves it
    to a worker), and each item goes into the notification store under a unique source key (its
    item id), so asking again never records it twice.
  * Each event is ROUTED (#970): notification_routing turns it into the people it goes to and their
    level. A Customer's question goes to the Project's estimator, an approval to the estimator,
    Billing and the Company owner, a Basisboard move to the Estimating head, and so on. The facts
    routing needs are gathered here: the Project's estimator (project_facts: the Project's own data
    for an unsent Project, the portal's row for a sent one), the role lists, and the Notification
    Sending roster's step opt-ins and per-project adds and mutes.
  * The portal is read AWAY from the feed request (_PortalRead): a poll takes the last answer and a
    stale one starts one background read. Until the portal has answered once, an item that needs
    it (a roster step, the Project's estimator) waits for a later poll instead of being recorded
    with nobody on it: an item is recorded once, so a miss would be for good. A Project the drafts
    list leaves out (past its 300, or in the Trash) is read on its own.
  * What staff do in this tool is recorded THE MOMENT IT HAPPENS, with the real time and who did it:
    every drafts event reaches on_tool_event (drafts.add_event_listener). That replaces reading the last 100 audit events back
    on every poll. Nobody gets a row for their own action.
  * Mine is the person's own cards. All team is the newest news on every page the person may open
    (the tool's page-access list, the BD role, the system-alerts list), and it never changes the
    person's badge.
  * "No bid date set" is raised once per Project, half an hour after it was made (no_bid_date_events),
    not on the intake's first autosave, which comes before the bid date is typed.
  * The first run records everything as already seen, so launch day is quiet.
  * Mine names the unread Urgent count and the pop-up candidates (#971). A hidden tab's check
    (`basisboard=False`) runs today's builder without Basisboard or the Lead inbox, so a tab left
    open overnight adds no Basisboard calls.
  * The old /api/notifications and /api/notifications/seen routes are untouched, for tabs opened
    before this shipped.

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
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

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

# What the main app lends this module (set_hooks): the portal call; the board's cached copy of the
# portal's rows (None until someone has opened the board, never [] for "not known"); and the app's
# one pipeline read (`pipeline`: the sent Proposals' rows, raising when the portal did not answer),
# which the bell's minute read goes through instead of a second fetch of its own. All optional:
# without them routing reads the Project's own data and the roster is empty. `portal_ready`
# (tests) says whether there is a portal to ask; by default, whether its address and token are set.
_HOOKS: Dict[str, Optional[Callable[..., Any]]] = {"portal": None, "portal_rows": None,
                                                   "pipeline": None, "portal_ready": None}


def set_hooks(portal: Optional[Callable[..., Any]] = None,
              portal_rows: Optional[Callable[[], Optional[List[Dict[str, Any]]]]] = None,
              pipeline: Optional[Callable[[], List[Dict[str, Any]]]] = None) -> None:
    if portal is not None:
        _HOOKS["portal"] = portal
    if portal_rows is not None:
        _HOOKS["portal_rows"] = portal_rows
    if pipeline is not None:
        _HOOKS["pipeline"] = pipeline


# ── which rule an item of today's builder is ───────────────────────────────
_KIND_RULE = {
    "deadline_overdue": "bid_date_overdue",
    "deadline_today": "bid_date_today",
    "deadline_soon": "bid_date_soon",
    "followup_task": "decide_scopes",
    "pipeline_awarded": "basisboard_awarded",
    "pipeline_stage": "basisboard_moved",
    "pipeline_new": "basisboard_new",
    "lead_new": "lead_new",
    "lead_estimate": "lead_estimate",
}
# A CRM step's rule: the item id carries the field and the value.
_STEP_RULE = {
    "crm:sent:": "proposal_sent",
    "crm:proposal_status:viewed:": "proposal_viewed",
    "crm:proposal_status:approved:": "proposal_approved",
    "crm:proposal_status:closed_lost:": "proposal_lost",
    "crm:deposit_status:requested:": "deposit_invoice",
    "crm:deposit_status:received:": "deposit_received",
    "crm:contacts_status:received:": "contacts_received",
}
_CUSTOMER_RULES = ("customer_question", "deposit_details", "proposal_viewed", "proposal_approved",
                   "contacts_received")


def rule_of(item: Mapping[str, Any]) -> str:
    """The routing rule for one of today's items, "" for one the bell no longer takes from the
    builder: what staff did (closed Lost, reopened, filed to Dropbox) is recorded when it happens
    (on_tool_event), and "No bid date set" once per Project (no_bid_date_events)."""
    kind = str(item.get("kind") or "")
    if kind == "portal_message":
        return "deposit_details" if item.get("msg_type") == "deposit_submitted" \
            else "customer_question"
    if kind == "crm_step":
        iid = str(item.get("id") or "")
        for prefix, rule in _STEP_RULE.items():
            if iid.startswith(prefix):
                return rule
        return ""
    return _KIND_RULE.get(kind, "")


def level_of(item: Mapping[str, Any]) -> str:
    return routing.level_of(rule_of(item))


# A bid date item, recorded once: when it started (days from the bid date) and words that stay
# true after that day. The builder's own words count days ("Overdue by 1 day"), which a line
# recorded once would freeze.
_DEADLINE_LINE = {
    "deadline_soon": (-7, "Due soon ({day})"),
    "deadline_today": (0, "Due today ({day})"),
    "deadline_overdue": (1, "Overdue (bid date {day})"),
}


def _due(item: Mapping[str, Any]) -> Optional[date]:
    try:
        return date.fromisoformat(str(item.get("due") or "")[:10])
    except ValueError:
        return None


# ── the facts routing needs ───────────────────────────────────────────────
_TTL_S = 60
_CACHE: Dict[str, Any] = {"staff_at": 0.0, "staff": None}
_CACHE_LOCK = threading.Lock()


def active_staff() -> List[str]:
    """Every active staff account's email (not paused, not banned), read at most once a minute."""
    with _CACHE_LOCK:
        if _CACHE["staff"] is not None and time.monotonic() - _CACHE["staff_at"] < _TTL_S:
            return list(_CACHE["staff"])
    rows = profiles.list_users()
    emails = sorted({(u.get("email") or "").strip().lower() for u in rows
                     if (u.get("status") or "active") == "active" and not u.get("banned_at")
                     and (u.get("email") or "").strip()})
    with _CACHE_LOCK:
        _CACHE.update(staff_at=time.monotonic(), staff=emails)
    return list(emails)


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


def _read_sent_rows() -> Dict[str, Mapping[str, Any]]:
    """The portal's row of every sent Proposal, by Proposal id: where a sent Project's estimator is
    read (an assignment made from the board lands on the row only)."""
    if not _portal_configured():
        return {}
    pipeline, portal = _HOOKS.get("pipeline"), _HOOKS.get("portal")
    if pipeline is not None:
        rows = pipeline()
    elif portal is not None:
        rows = (portal("/api/admin/pipeline", "GET") or {}).get("proposals")
    else:
        return {}
    if not isinstance(rows, list):
        raise ValueError("the pipeline came back without its proposals")
    return {str(r.get("proposal_id")): r for r in rows
            if isinstance(r, Mapping) and r.get("proposal_id")}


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
        _CACHE.update(staff_at=0.0, staff=None)
    _ROSTER.reset()
    _SENT_ROWS.reset()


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
        return {str(r.get("proposal_id")): r for r in board if r.get("proposal_id")}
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


def _only_staff(pairs: List[Tuple[str, str]], staff: Iterable[str]) -> List[Tuple[str, str]]:
    """Leave out paused and removed accounts, when the staff list could be read at all."""
    staff = set(staff)
    return [p for p in pairs if not staff or p[0] in staff]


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
        due = _due(it) if kind in _DEADLINE_LINE else None
        if due is not None:
            # A bid date is a calendar day in Central, never UTC midnight (the evening before).
            # The date is in the key, so a moved bid date is new news on the same card.
            offset, words = _DEADLINE_LINE[kind]
            occurred = project_facts.to_central((due + timedelta(days=offset)).isoformat())
            body = words.format(day="%s %d" % (due.strftime("%b"), due.day))
            key = "%s:%s" % (key, due.isoformat())
        facts = _facts(pid, summary, rows or _NO_ROWS, roles, rost or _EMPTY_ROSTER)
        out.append({
            "type": kind or "item",
            "level": routing.level_of(rule),
            "subject_kind": subject[0],
            "subject_key": subject[1],
            "project_key": project_key or None,
            "proposal_id": pid or None,
            "actor_kind": "customer" if rule in _CUSTOMER_RULES else "system",
            "occurred_at": occurred.isoformat(),
            "source": SOURCE,
            "source_key": key,
            "data": {"title": it.get("title") or "", "body": body,
                     "icon": it.get("icon") or "info", "link": it.get("link") or "",
                     "rule": rule, "page": _page(subject[0], rule, summary)},
            "is_test": bool((summary or {}).get("is_test")),
            "to": _only_staff(routing.route(rule, facts), staff),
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
    return {
        "type": rule, "level": routing.level_of(rule),
        "subject_kind": "project", "subject_key": key, "project_key": key, "proposal_id": pid,
        "actor_kind": "staff" if actor else "system", "actor_email": actor or None,
        "occurred_at": at, "source": TOOL_SOURCE, "source_key": source_key,
        "data": {"title": str((summary or {}).get("project_name") or "A project"), "body": body,
                 "icon": _ACTION_ICON.get(rule, "info"), "link": link, "rule": rule,
                 "page": _page("project", rule, summary)},
        "is_test": bool((summary or {}).get("is_test")),
        "to": _only_staff(routing.route(rule, facts), staff),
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


def no_bid_date_events(summaries: Iterable[Mapping[str, Any]], *,
                       rows: Mapping[str, Mapping[str, Any]], roles: Mapping[str, List[str]],
                       staff: Iterable[str], now: datetime,
                       since: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """One "No bid date set" event for each Project that has had none for NO_BID_DATE_AFTER.

    One per Project: Scopes and the proposals made from one estimate share its bid date, so the
    Project has one when any of them has. The event is keyed on the Project's FIRST Proposal (its
    oldest live scope, or the estimate the other proposals were made from), which stays the same
    when the Project later gains a scope, so a Project is told once. Left out, as the bid date
    rules leave them (#967): archived, Test, closed Lost and sent Projects, and any made before
    `since` (the bell's launch: what the old bell already showed is not news)."""
    summaries = list(summaries)
    groups = project_facts.scope_groups(summaries)
    projects: Dict[str, List[Mapping[str, Any]]] = {}
    for s in summaries:
        if s.get("id") and not s.get("archived"):
            projects.setdefault(_key_of(str(s["id"]), s, groups), []).append(s)
    staff = list(staff)
    out: List[Dict[str, Any]] = []
    for key, members in projects.items():
        if any(m.get("deadline") for m in members):
            continue
        if any(drafts_mod.draft_is_test(dict(m)) or m.get("closed_lost_reason")
               or str(m.get("id")) in rows for m in members):
            continue
        first = sorted(members, key=lambda m: (str(m.get("created_at") or ""), str(m.get("id"))))[0]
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


drafts_mod.add_event_listener(on_tool_event)


# ── the feed ──────────────────────────────────────────────────────────────
def _record_todays_items(basisboard: bool = True) -> None:
    """Run today's builder and record what is new, routed. The first run is the baseline:
    everything that already exists is recorded as seen, so nobody's badge starts at sixty.
    `basisboard` False (a hidden tab's check, #971) leaves Basisboard and the Lead inbox unread:
    their items already recorded stay, and the next visible check reads them. Raises NotSetUp."""
    src = store.source(SOURCE)
    first = src is None
    try:
        summaries = drafts_mod.list_drafts()
    except Exception as exc:  # noqa: BLE001 - the bell shows what it has
        log.warning("bell: the drafts list could not be read (%s)", type(exc).__name__)
        summaries = []
    items, _ = notifications.collect_items(summaries, from_audit_log=False,
                                           basisboard=basisboard)
    rost, rows = roster(), _portal_rows()
    if first and (rost is None or rows is None):
        return            # the baseline waits for the portal's first answer, or it misses items
    roles = _roles()
    staff = _staff_or_none()
    events = to_events(items, summaries, roles=roles, rost=rost, rows=rows, staff=staff,
                       extra=_projects_outside_the_list(items, summaries))
    if rows is not None:
        events += no_bid_date_events(summaries, rows=rows, roles=roles, staff=staff,
                                     now=project_facts.now_utc(),
                                     since=project_facts.to_central((src or {}).get("baseline_at")))
    store.record(events, seen=first)
    if first:
        now = project_facts.now_utc()
        store.save_source(SOURCE, now=now, baseline_at=now.isoformat(),
                          last_good_at=now.isoformat())


def not_set_up() -> Dict[str, Any]:
    return {"ok": True, "set_up": False, "note": NOT_SET_UP, "cards": [], "badge": 0,
            "urgent": 0, "popups": [], "popup_rows": {}}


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
    role, system alerts the system-alerts list; every other item is judged by its page against
    the pages the person's role is denied (a GC Project's page is the GC board)."""
    denied = {str(p).lower() for p in denied_pages}
    alerts = {e.lower() for e in roles.get(routing.SYSTEM_ALERTS, [])}

    def may_see(ev: Mapping[str, Any]) -> bool:
        kind = str(ev.get("subject_kind") or "")
        if kind.startswith("bd"):
            return bd_role
        if kind == "system":
            return person in alerts
        data = ev.get("data") or {}
        # Events recorded before #970 carry no page: judged by what they are about.
        page = str(data.get("page") or _page(kind, str(data.get("rule") or ""), None)).lower()
        return page not in denied
    return may_see


def feed(person: str, now: Optional[datetime] = None, *, view: str = MINE,
         denied_pages: Iterable[str] = (), bd_role: Optional[bool] = None,
         basisboard: bool = True) -> Dict[str, Any]:
    """The bell for one signed-in person: Mine (their own cards, the unread Urgent count and the
    pop-up candidates) or All team. `basisboard` False is a hidden tab's check, which never asks
    Basisboard or the Lead inbox. Never raises for a missing table: that is "not set up"."""
    person = (person or "").strip().lower()
    try:
        try:
            _record_todays_items(basisboard=basisboard)
        except store.NotSetUp:
            raise
        except Exception as exc:  # noqa: BLE001 - a builder failure still shows the stored cards
            log.warning("bell: today's items were not recorded (%s)", type(exc).__name__)
        if view == TEAM:
            may_see = team_filter(person, denied_pages,
                                  bd_role=has_bd_role(person) if bd_role is None else bd_role,
                                  roles=_roles())
            out = store.team_feed(person, may_see, now=now)
        else:
            out = store.feed(person, now=now)
    except store.NotSetUp:
        return not_set_up()
    return {"ok": True, "set_up": True, "view": TEAM if view == TEAM else MINE, **out}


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
