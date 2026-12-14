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
  * What staff do in this tool is recorded THE MOMENT IT HAPPENS, with the real time and who did it:
    drafts.log_event calls on_tool_event. That replaces reading the last 100 audit events back
    on every poll. Nobody gets a row for their own action.
  * Mine is the person's own cards. All team is the newest news on every page the person may open
    (the tool's page-access list, the BD role, the system-alerts list), and it never changes the
    person's badge.
  * The first run records everything as already seen, so launch day is quiet.
  * The old /api/notifications and /api/notifications/seen routes are untouched, for tabs opened
    before this shipped.

The person is always the verified sign-in (main.py passes it from the auth gate); an email the
browser sends is never read. Logs carry fixed text and exception types, never an email or a card.
"""
from __future__ import annotations

import logging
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

# What the main app lends this module (set_hooks): the portal call, and the board's cached copy of
# the portal's rows (where a sent Project's estimator is read). Both optional: without them routing
# reads the Project's own data and the roster is empty.
_HOOKS: Dict[str, Optional[Callable[..., Any]]] = {"portal": None, "portal_rows": None}


def set_hooks(portal: Optional[Callable[..., Any]] = None,
              portal_rows: Optional[Callable[[], List[Dict[str, Any]]]] = None) -> None:
    if portal is not None:
        _HOOKS["portal"] = portal
    if portal_rows is not None:
        _HOOKS["portal_rows"] = portal_rows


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
    (on_tool_event), and "No bid date set" once, when the Project is created."""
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
_CACHE: Dict[str, Any] = {"staff_at": 0.0, "staff": None, "roster_at": 0.0, "roster": None}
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


def roster() -> Dict[str, Any]:
    """The Notification Sending roster, as routing reads it: each step's opt-ins (an explicit ON
    cell; the team floor is the portal's email list, not a bell rule), and each Project's adds and
    mutes. Read through the portal at most once a minute; a portal that can't answer is an empty
    roster for that minute, never an error and never a stall on every event."""
    with _CACHE_LOCK:
        if _CACHE["roster"] is not None and time.monotonic() - _CACHE["roster_at"] < _TTL_S:
            return _CACHE["roster"]
    out: Dict[str, Any] = {"opt_ins": {}, "adds": {}, "mutes": {}}
    portal = _HOOKS.get("portal")
    if portal is not None:
        try:
            rows = (portal("/api/admin/notify-recipients", "GET") or {}).get("recipients") or []
            for r in rows:
                kind = str(r.get("kind") or "")
                if not r.get("enabled", True) or kind == "general":
                    continue
                for step in (_DEPOSIT_STEPS if kind == "deposit" else (kind,)):
                    out["opt_ins"].setdefault(step, []).append(str(r.get("email") or ""))
            over = (portal("/api/admin/notify-overrides", "GET") or {}).get("overrides") or []
            for o in over:
                mode = "adds" if o.get("mode") == "add" else "mutes" if o.get("mode") == "mute" \
                    else ""
                if mode:
                    out[mode].setdefault(str(o.get("proposal_id")), []).append(
                        str(o.get("email") or ""))
        except Exception as exc:  # noqa: BLE001 - the roster only adds people; route without it
            log.warning("bell: the notification roster could not be read (%s)", type(exc).__name__)
            out = dict(_EMPTY_ROSTER)
    with _CACHE_LOCK:
        _CACHE.update(roster_at=time.monotonic(), roster=out)
    return out


def reset_for_tests() -> None:
    with _CACHE_LOCK:
        _CACHE.update(staff_at=0.0, staff=None, roster_at=0.0, roster=None)


def _portal_rows() -> Dict[str, Mapping[str, Any]]:
    """The board's cached portal rows by Proposal id: a sent Project's estimator is read there."""
    reader = _HOOKS.get("portal_rows")
    if reader is None:
        return {}
    try:
        return {str(r.get("proposal_id")): r for r in (reader() or []) if r.get("proposal_id")}
    except Exception as exc:  # noqa: BLE001 - routing falls back to the Project's own data
        log.warning("bell: the portal rows could not be read (%s)", type(exc).__name__)
        return {}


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
def to_events(items: Iterable[Mapping[str, Any]], summaries: Iterable[Mapping[str, Any]],
              *, roles: Optional[Mapping[str, List[str]]] = None,
              rost: Optional[Mapping[str, Any]] = None,
              rows: Optional[Mapping[str, Mapping[str, Any]]] = None,
              staff: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """Today's items as routed store events. All news on one Project shares its Project key (scope
    group, else parent Proposal, else the Proposal), so it lands on one card; a Basisboard
    opportunity and a Lead are their own subjects; anything else is its own card."""
    summaries = list(summaries)
    by_id = {str(s.get("id")): s for s in summaries if s.get("id")}
    groups = project_facts.scope_groups(summaries)
    roles = roles or {}
    rost = rost or _EMPTY_ROSTER
    rows = rows or {}
    staff = list(staff)
    now = project_facts.now_utc()
    out: List[Dict[str, Any]] = []
    for it in items:
        key = str(it.get("id") or "")
        rule = rule_of(it)
        if not key or not rule:
            continue
        pid = str(it.get("proposal_id") or "").strip()
        ref = str(it.get("ref") or "").strip()
        summary = by_id.get(pid) if pid else None
        project_key = ""
        if pid:
            project_key = project_facts.project_key_of(summary or {"id": pid}, groups)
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
        facts = _facts(pid, summary, rows, roles, rost)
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
    return " ".join(w[:1].upper() + w[1:] for w in words) or "A teammate"


def _summary_for(pid: str) -> Tuple[Optional[Dict[str, Any]], Dict[str, List[Mapping[str, Any]]]]:
    """A Project's drafts-list summary and the scope groups (for its Project key). A Project the
    list leaves out (it is in the Trash) is read on its own, and keyed on itself."""
    try:
        summaries = drafts_mod.list_drafts()
    except Exception as exc:  # noqa: BLE001 - read the one Project instead
        log.warning("bell: the drafts list could not be read (%s)", type(exc).__name__)
        summaries = []
    groups = project_facts.scope_groups(summaries)
    found = next((dict(s) for s in summaries if str(s.get("id")) == pid), None)
    row = None
    try:
        row = drafts_mod.load_draft(pid)
    except Exception as exc:  # noqa: BLE001 - the list's summary is enough to route
        log.warning("bell: a Project could not be read (%s)", type(exc).__name__)
    if row is not None:
        data = row.get("data") or {}
        base = found or {
            "id": pid, "project_name": data.get("project_name"),
            "audience": data.get("audience"), "is_test": data.get("is_test"),
            "deadline": data.get("deadline"), "assigned_estimator": data.get("assigned_estimator"),
            "proposal_of": data.get("proposal_of")}
        base.setdefault("owner_email", row.get("owner_email"))
        base["owner_email"] = base.get("owner_email") or row.get("owner_email")
        base["notify_picks"] = data.get("notify_picks")
        base["deadline_missing"] = not data.get("deadline")
        found = base
    return found, groups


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
        if action == "created":
            _record_created(pid, at)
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
                source_key: str, body: str, link: str, new_estimator: str = "") -> Dict[str, Any]:
    roles = _roles()
    rost = roster() if routing.RULES[rule].step else _EMPTY_ROSTER
    facts = _facts(pid, summary, _portal_rows(), roles, rost, actor=actor,
                   new_estimator=new_estimator)
    key = project_facts.project_key_of(summary or {"id": pid}, groups) or "proposal:" + pid
    return {
        "type": rule, "level": routing.level_of(rule),
        "subject_kind": "project", "subject_key": key, "project_key": key, "proposal_id": pid,
        "actor_kind": "staff" if actor else "system", "actor_email": actor or None,
        "occurred_at": at, "source": TOOL_SOURCE, "source_key": source_key,
        "data": {"title": str((summary or {}).get("project_name") or "A project"), "body": body,
                 "icon": _ACTION_ICON.get(rule, "info"), "link": link, "rule": rule,
                 "page": _page("project", rule, summary)},
        "is_test": bool((summary or {}).get("is_test")),
        "to": _only_staff(routing.route(rule, facts), _staff_or_none()),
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
    if rule == "assigned":
        body = words + (" by " + who if who else "")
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
                     new_estimator=new_estimator)
    store.record([ev])


def _record_created(pid: str, at: str) -> None:
    """"No bid date set", once per Project, when it is created without one: the system noticed it,
    so the Project's estimator (its creator) gets it. Keyed on the Project key, so the proposals
    made from one estimate (they share its bid date) do not each raise it again."""
    summary, groups = _summary_for(pid)
    if summary is None or not summary.get("deadline_missing"):
        return
    key = project_facts.project_key_of(summary, groups) or "proposal:" + pid
    ev = _tool_event(pid, "no_bid_date", summary, groups, actor="", at=at,
                     source_key="no_bid_date:%s" % key, body=routing.RULES["no_bid_date"].words,
                     link="/?d=%s&edit=1" % pid)
    store.record([ev])


drafts_mod.add_event_listener(on_tool_event)


# ── the feed ──────────────────────────────────────────────────────────────
def _record_todays_items() -> None:
    """Run today's builder and record what is new, routed. The first run is the baseline:
    everything that already exists is recorded as seen, so nobody's badge starts at sixty. Raises
    NotSetUp."""
    first = store.source(SOURCE) is None
    try:
        summaries = drafts_mod.list_drafts()
    except Exception as exc:  # noqa: BLE001 - the bell shows what it has
        log.warning("bell: the drafts list could not be read (%s)", type(exc).__name__)
        summaries = []
    items, _ = notifications.collect_items(summaries, from_audit_log=False)
    roles = _roles()
    events = to_events(items, summaries, roles=roles, rost=roster(), rows=_portal_rows(),
                       staff=_staff_or_none())
    store.record(events, seen=first)
    if first:
        now = project_facts.now_utc()
        store.save_source(SOURCE, now=now, baseline_at=now.isoformat(),
                          last_good_at=now.isoformat())


def not_set_up() -> Dict[str, Any]:
    return {"ok": True, "set_up": False, "note": NOT_SET_UP, "cards": [], "badge": 0}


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
        page = str((ev.get("data") or {}).get("page") or "/portal.html").lower()
        return page not in denied
    return may_see


def feed(person: str, now: Optional[datetime] = None, *, view: str = MINE,
         denied_pages: Iterable[str] = (), bd_role: Optional[bool] = None) -> Dict[str, Any]:
    """The bell for one signed-in person: Mine (their own cards) or All team. Never raises for a
    missing table: that is "not set up"."""
    person = (person or "").strip().lower()
    try:
        try:
            _record_todays_items()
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


def set_role_list(role: str, emails: Iterable[str]) -> List[str]:
    if role not in routing.ROLES:
        raise ValueError("unknown role")
    return store.set_role(role, emails)
