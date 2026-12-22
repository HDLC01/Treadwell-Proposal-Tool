"""The portal's staff-event outbox, as bell events (#974, spec #967).

The portal writes ONE row for each moment staff need to hear about, where it happens, with its
actor (customer, staff or system), its real time, and the people the portal already emailed about
it (the portal's staff_events.py says which moments, and which it never writes: an out-of-office,
the signed-contract message, a restore). This module pulls those rows with the service token and
records each one as a routed event. Nothing is diffed: the old bell guessed a Customer's steps by
comparing the portal's rows with a snapshot, which said "Approved" when staff reopened a Lost job
that had once been approved, "sent" on a restore and on a send that reached nobody, and announced
the oldest Proposals again every minute past its 800-row cap.

HOW IT READS. The notification worker calls pull() each tick, after it has read the roster and the
sent Proposals' rows (routing needs both: see bell.to_events, NOT KNOWN YET IS NOT NOBODY). The
cursor is the highest outbox id recorded, kept in notification_sources ("portal_outbox") with the
first read's id as its floor. Each read starts OVERLAP ids before it (never below the floor), because two portal requests can commit their rows out of id
order, and a row that commits just after a read must not be skipped; every row's source key is
"outbox:<id>", so reading one again is a no-op. Pages of PAGE rows, at most MAX_PAGES a tick.

THE FIRST READ starts at the outbox's current highest id and records nothing (#974: "starting at
its current highest id"; #967's launch baseline, story 86: what happened before the bell was
listening is not news). The portal ships first, so rows it wrote before the tool's deploy are
passed over; the old bell announced those as they happened.

Each row maps to one routing rule (RULES). A type this table does not know reaches nobody and the
cursor still passes it: a new kind of row is given recipients on purpose, in both repos. A row this
module cannot turn into an event (a detail a later portal writes in another shape) is passed over
on its own, logged by its id: one bad row must never stop every Customer step after it.

FAILURES (#977) come the same way: a delivery that failed, a bounce or a spam complaint (Resend's
webhook), a staff reply's email that failed, the deposit invoice that failed on approval, a signed
contract not built or saved, an ACH payment refused, a Customer's email lost on the way in, a team
email that failed, and follow-up emails that keep failing. A failure of a staff member's own action
goes to them too (routing's `own`). A row about no one Proposal (a team email, an email that could
not be placed) has an empty proposal id and lands on a System card of its own (SYSTEM_SUBJECT), for
the System alerts list.

"Proposal deleted in the portal" is told only when the tool did not trash the same Project: the
tool's own delete hides the portal row first and then trashes the draft, which raises "Moved to the
Trash" for the same people, so recording both would be two lines for one action.

Logs carry fixed text, counts and exception types, never an email, a name or a card's text.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional, Tuple
from urllib.parse import quote

import bell
import drafts as drafts_mod
import notification_routing as routing
import notification_store as store
import project_facts

log = logging.getLogger("proposal_tool.bell_outbox")

SOURCE = "portal_outbox"
PATH = "/api/admin/staff-events"
PRUNE_PATH = "/api/admin/staff-events/prune"
PAGE = 500
MAX_PAGES = 20
OVERLAP = 50

# The portal's event type -> the bell's routing rule.
RULES = {
    "proposal_sent": "proposal_sent",
    "revision_sent": "revision_sent",
    "proposal_opened": "proposal_viewed",
    "proposal_approved": "proposal_approved",
    "proposal_reopened": "proposal_reopened",
    "proposal_lost": "proposal_lost",
    "customer_delayed": "customer_delayed",
    "customer_back_on": "customer_back_on",
    "customer_not_moving": "customer_not_moving",
    "deposit_details": "deposit_details",
    "deposit_received": "deposit_received",
    "deposit_invoice_issued": "deposit_invoice",
    "contacts_received": "contacts_received",
    "customer_message": "customer_question",
    "proposal_deleted": "proposal_deleted",
    # #975: the portal's follow-up worker, and a Revision that cleared an approval with money in
    "followups_done": "followups_done",
    "scope_decision": "decide_scopes",
    "approval_cleared": "approval_cleared",
    # #977: failures
    "delivery_failed": "delivery_failed",
    "email_bounced": "delivery_failed",
    "email_complained": "delivery_failed",
    "reply_email_failed": "reply_email_failed",
    "deposit_invoice_failed": "deposit_invoice_failed",
    "contract_failed": "contract_failed",
    "ach_refused": "ach_refused",
    "inbound_lost": "inbound_lost",
    "team_email_failed": "team_email_failed",
    "followup_email_failing": "followup_email_failing",
}
# A failure row about no one Proposal: its System card (#977). Only rules for role lists may be.
SYSTEM_SUBJECT = {"inbound_lost": "portal_inbound", "team_email_failed": "portal_email",
                  "followup_email_failing": "portal_followups"}
_ICON = {
    "proposal_sent": "send", "revision_sent": "send", "proposal_viewed": "eye",
    "proposal_approved": "check-circle", "proposal_reopened": "undo", "proposal_lost": "x",
    "customer_delayed": "pause", "customer_back_on": "play", "customer_not_moving": "x",
    "deposit_details": "cash", "deposit_received": "cash", "deposit_invoice": "file",
    "contacts_received": "users", "customer_question": "message", "proposal_deleted": "trash",
    "followups_done": "phone", "decide_scopes": "mail", "approval_cleared": "undo",
    "delivery_failed": "warning", "reply_email_failed": "warning", "deposit_invoice_failed": "warning",
    "contract_failed": "warning", "ach_refused": "warning", "inbound_lost": "warning",
    "team_email_failed": "warning", "followup_email_failing": "warning",
}
# The drawer tab a card opens on (spec #967: "each card opens the Project drawer on the right tab").
_TAB = {"followups_done": "followup", "decide_scopes": "followup"}
_FOLLOWUP_STEP_WORDS = {"not_opened": "they haven't opened it",
                        "opened": "they opened it but haven't decided"}
_DEPOSIT_WORDS = {"received": "the deposit was received",
                  "submitted": "the deposit details were sent"}


# The Customer's own words: the card names who wrote them, as the old message feed did.
_WRITTEN_BY_CUSTOMER = ("customer_question", "deposit_details")


def _by(who: Any) -> str:
    return bell.person_name(who) if who and "@" in str(who) else str(who or "")


def _int(value: Any) -> int:
    """A whole number from an outbox detail, or 0 when it is missing or not a number."""
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _money(value: Any) -> str:
    try:
        return "${:,.0f}".format(float(value))
    except (TypeError, ValueError):
        return ""


def _contacts(n: int) -> str:
    return "%d contact%s" % (n, "" if n == 1 else "s")


def _failure_words(rule: str, kind: str, d: Mapping[str, Any], by: str) -> str:
    """The line for a failure row (#977)."""
    if rule == "delivery_failed":
        to = str(d.get("to") or "")
        if kind == "email_bounced":
            return "Email bounced" + (" · " + to if to else "") + (
                " · " + str(d["reason"]) if d.get("reason") else "")
        if kind == "email_complained":
            return "Customer marked our email as spam" + (" · " + to if to else "")
        rev = _int(d.get("revision_no"))
        doc = ("Revision %d" % rev) if rev > 1 else "The proposal"
        n = _int(d.get("failed"))
        reached = _int(d.get("reached"))
        return (doc + (" reached nobody" if not reached else
                       " did not reach " + _contacts(n) if n else " did not reach everyone")
                + (" · " + to if to else "") + by)
    if rule == "reply_email_failed":
        n = _int(d.get("failed"))
        return "Your reply was saved, but its email did not reach " + (
            _contacts(n) if n else "the customer")
    if rule == "deposit_invoice_failed":
        return "The deposit invoice failed to issue on approval"
    if rule == "contract_failed":
        return ("Signed contract not saved" if d.get("step") == "not_saved"
                else "Signed contract not built")
    if rule == "ach_refused":
        return "A bank transfer (ACH) payment was refused: bank transfer is not available"
    if rule == "inbound_lost":
        who = str(d.get("from") or "")
        return "A customer email could not be filed" + (" · from " + who if who else "")
    if rule == "team_email_failed":
        n = _int(d.get("missed"))
        step = str(d.get("step") or "").replace("_", " ")
        return ("A team email did not reach " + ("%d of the team" % n if n else "everyone")
                + (" · " + step if step else ""))
    if rule == "followup_email_failing":
        n = _int(d.get("tries"))
        return "Follow-up emails keep failing" + (" (%d tries in a row)" % n if n else "")
    return ""


def words(rule: str, row: Mapping[str, Any]) -> str:
    """The card's line for one outbox row: what happened and, for staff, who did it. Plain words."""
    d = row.get("detail") if isinstance(row.get("detail"), Mapping) else {}
    staff = _by(d.get("by") or row.get("actor_email"))
    by = (" · by " + staff) if staff else ""
    if routing.RULES.get(rule) and _ICON.get(rule) == "warning":
        return _failure_words(rule, str(row.get("event_type") or ""), d, by)
    if rule == "customer_question":
        return " ".join(str(d.get("preview") or "").split()) or "New message"
    if rule == "deposit_details":
        method = {"ach": "bank transfer", "check": "check"}.get(str(d.get("method") or ""), "")
        return "Submitted deposit details" + (" · " + method if method else "")
    if rule == "proposal_approved":
        parts = ["Approved the proposal"]
        if d.get("options"):
            parts.append(str(d["options"]))
        if _money(d.get("total")):
            parts.append(_money(d.get("total")))
        if _int(d.get("batch_count")) > 1:
            parts.append("one of %d approved together" % _int(d.get("batch_count")))
        return " · ".join(parts)
    if rule == "proposal_viewed":
        rev = _int(d.get("revision_no"))
        return ("Opened revision %d" % rev) if rev > 1 else "Opened the proposal"
    if rule == "proposal_sent":
        return "Proposal sent" + by
    if rule == "revision_sent":
        return "Revision %d sent" % (_int(d.get("revision_no")) or 2) + by
    if rule == "proposal_lost":
        return routing.RULES[rule].words + (" · " + str(d["reason"]) if d.get("reason") else "") + by
    if rule in ("proposal_reopened", "proposal_deleted"):
        return routing.RULES[rule].words + by
    if rule == "customer_delayed":
        months = _int(d.get("months"))
        until = bell._day(d.get("until"))
        return ("Customer says it is delayed"
                + (" · about %d month%s" % (months, "" if months == 1 else "s") if months else "")
                + (", until " + bell._day_words(until) if until else ""))
    if rule == "customer_back_on":
        return "Customer says it is back on"
    if rule == "customer_not_moving":
        reason = str(d.get("reason") or "").replace("_", " ")
        return "Customer is not moving forward" + (" · " + reason if reason else "")
    if rule == "deposit_received":
        return "Deposit received" + by
    if rule == "deposit_invoice":
        # Written when the invoice is issued, before its email goes out: "issued", never "sent".
        no = str(d.get("invoice_no") or "")
        how = (" issued again" + by) if d.get("how") == "resend" else " issued automatically"
        return "Deposit invoice" + (" " + no if no else "") + how
    if rule == "contacts_received":
        n = _int(d.get("count"))
        return "Project contacts sent" + (" (%d)" % n if n else "")
    if rule == "followups_done":
        step = _FOLLOWUP_STEP_WORDS.get(str(d.get("step") or ""), "")
        return "Follow-ups done, call them now" + (" · " + step if step else "")
    if rule == "decide_scopes":
        scopes = [str(s) for s in (d.get("scopes") or []) if str(s or "").strip()]
        n = _int(d.get("reminder"))
        return ("Decide the other scopes" + (": " + ", ".join(scopes) if scopes else "")
                + (" · reminder %d" % n if n > 0 else ""))
    if rule == "approval_cleared":
        rev = _int(d.get("revision_no"))
        money = _DEPOSIT_WORDS.get(str(d.get("deposit_status") or ""), "")
        return ((("Revision %d" % rev) if rev else "A revision") + " cleared the approval"
                + (" · " + money if money else "") + by)
    return ""


def summaries_for(pids: List[str]) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """({Proposal id: summary}, the scope groups) for these Proposals: the drafts list, and any it
    leaves out (past its 300, or in the Trash) read on its own. Also bell_timers'."""
    try:
        listed = drafts_mod.list_drafts()
    except Exception as exc:  # noqa: BLE001 - read each Project on its own instead
        log.warning("bell: the drafts list could not be read (%s)", type(exc).__name__)
        listed = []
    out = {str(s.get("id")): dict(s) for s in listed if s.get("id")}
    for pid in pids:
        if pid not in out:
            found = bell._one_summary(pid)
            if found is not None:
                out[pid] = found
    return out, project_facts.scope_groups(listed)


def _in_the_trash(pids: List[str]) -> set:
    """Which of these Proposals are in the tool's Trash. A failed read answers none: told twice is
    better than never told."""
    if not pids:
        return set()
    try:
        res = drafts_mod.get_client().table("drafts").select("id,deleted_at") \
            .in_("id", sorted(set(pids))).execute()
    except Exception as exc:  # noqa: BLE001 - the row is recorded, at worst beside the trash line
        log.warning("bell: the Trash could not be read (%s)", type(exc).__name__)
        return set()
    return {str(r.get("id")) for r in (res.data or []) if r.get("deleted_at")}


def to_events(rows: List[Mapping[str, Any]], *, rost: Mapping[str, Any],
              portal_rows: Mapping[str, Mapping[str, Any]], now: datetime
              ) -> List[Dict[str, Any]]:
    """One routed event per outbox row this table knows, on its Project's card. A row that cannot
    be turned into an event is passed over on its own (logged by its id and the exception type)."""
    wanted = [r for r in rows if RULES.get(str(r.get("event_type") or ""))
              and (str(r.get("proposal_id") or "").strip()
                   or RULES[str(r.get("event_type"))] in SYSTEM_SUBJECT)]
    trashed = _in_the_trash([str(r["proposal_id"]).strip() for r in wanted
                             if r.get("event_type") == "proposal_deleted"])
    wanted = [r for r in wanted if not (r.get("event_type") == "proposal_deleted"
                                        and str(r["proposal_id"]).strip() in trashed)]
    if not wanted:
        return []
    pids = sorted({str(r.get("proposal_id") or "").strip() for r in wanted} - {""})
    found, groups = summaries_for(pids) if pids else ({}, {})
    roles, staff = bell._roles(), bell._staff_or_none()
    out: List[Dict[str, Any]] = []
    for r in wanted:
        try:
            if not str(r.get("proposal_id") or "").strip():
                out.append(_system_event(r, roles=roles, staff=staff, now=now))
                continue
            out.append(_one_event(r, found, groups, roles=roles, staff=staff, rost=rost,
                                  portal_rows=portal_rows, now=now))
        except (TypeError, ValueError, KeyError, AttributeError, IndexError) as exc:
            log.warning("bell: outbox row %s was passed over (%s)", r.get("id"),
                        type(exc).__name__)
    return out


def _system_event(r: Mapping[str, Any], *, roles: Any, staff: Any, now: datetime
                  ) -> Dict[str, Any]:
    """A failure row about no one Proposal (#977), on its System card for the System alerts list."""
    rule = RULES[str(r["event_type"])]
    routed = routing.route(rule, routing.Facts(roles=roles))
    at = project_facts.to_central(r.get("occurred_at")) or now
    return {
        "type": rule, "level": routing.level_of(rule),
        "subject_kind": "system", "subject_key": SYSTEM_SUBJECT[rule],
        "actor_kind": "system", "actor_email": None,
        "occurred_at": at.isoformat(), "source": SOURCE, "source_key": "outbox:%s" % r.get("id"),
        "data": {"title": "The portal", "body": words(rule, r), "icon": _ICON.get(rule, "warning"),
                 "link": "/admin.html", "rule": rule, "page": "/admin.html",
                 "email_only": bell._email_only(routed, staff), "outbox_id": r.get("id"),
                 "emailed": [str(e) for e in (r.get("emailed") or []) if e]},
        "is_test": False,
        "to": bell._only_staff(routed, staff),
    }


def _one_event(r: Mapping[str, Any], found: Mapping[str, Dict[str, Any]], groups: Any, *,
               roles: Any, staff: Any, rost: Mapping[str, Any],
               portal_rows: Mapping[str, Mapping[str, Any]], now: datetime) -> Dict[str, Any]:
    """One outbox row as a routed event on its Project's card."""
    rule = RULES[str(r["event_type"])]
    pid = str(r["proposal_id"]).strip()
    summary = found.get(pid)
    kind = r.get("actor_kind") if r.get("actor_kind") in ("customer", "staff", "system") \
        else "system"
    actor = str(r.get("actor_email") or "") if kind == "staff" else ""
    detail = r.get("detail") if isinstance(r.get("detail"), Mapping) else {}
    if not actor and routing.RULES[rule].own and detail.get("sender"):
        # A bounce is the system's row, but whoever sent that proposal is its SENDER (#977): routed
        # to them, while the card's line and its actor stay the system's.
        actor = str(detail.get("sender") or "").strip().lower()
    at = project_facts.to_central(r.get("occurred_at")) or now
    ev = bell._project_event(
        pid, rule, summary, bell._key_of(pid, summary, groups), roles=roles,
        rost=rost if routing.RULES[rule].step else bell._EMPTY_ROSTER, rows=portal_rows,
        staff=staff, actor=actor, at=at.isoformat(), source_key="outbox:%s" % r.get("id"),
        body=words(rule, r), link=bell._board_link(pid, summary))
    ev["actor_kind"] = kind
    ev["actor_email"] = str(r.get("actor_email") or "") or None
    ev["source"] = SOURCE
    if not summary and r.get("project_name"):
        ev["data"]["title"] = str(r["project_name"])
    if rule in _WRITTEN_BY_CUSTOMER:
        # A Customer's own words carry the name of the person who wrote them (story 26: a
        # question from the GC's PM does not show under the main Customer's name).
        d = r.get("detail") if isinstance(r.get("detail"), Mapping) else {}
        who = _by(d.get("author") or r.get("actor_email")) or "A customer"
        ev["data"]["title"] = who + " · " + ev["data"]["title"]
    ev["data"]["icon"] = _ICON.get(rule, "info")
    ev["data"]["outbox_id"] = r.get("id")
    tab = _TAB.get(rule)
    if tab:
        # A scope group's note opens a scope still open, which the portal names (its home scope
        # may be approved or paused, and an approved scope's drawer shows the deposit task
        # first); a Proposal on its own opens itself.
        d = r.get("detail") if isinstance(r.get("detail"), Mapping) else {}
        opens = str(d.get("link_proposal_id") or "").strip()
        ev["data"]["link"] = tab_link(opens or pid, found.get(opens) or summary, tab)
    # Who the portal already emailed about it: the staff email path (#976) reads this, so a
    # person is never emailed twice for one moment.
    ev["data"]["emailed"] = [str(e) for e in (r.get("emailed") or []) if e]
    return ev


def tab_link(pid: str, summary: Optional[Mapping[str, Any]], tab: str) -> str:
    """The Project's board, its drawer open on `tab` (chat, followup). The id is the portal's
    word, so it is quoted: it can never add a second query value of its own."""
    page = bell._board_link("", summary).split("?", 1)[0]
    return "%s?open=%s&sec=%s" % (page, quote(str(pid), safe=""), tab)


def _page(portal, after: int, limit: int = PAGE) -> Tuple[List[Mapping[str, Any]], int]:
    found = portal("%s?after=%d&limit=%d" % (PATH, after, limit), "GET") or {}
    rows = found.get("events")
    if not found.get("ok", True) or not isinstance(rows, list):
        raise ValueError("the portal's outbox came back without its events")
    return rows, int(found.get("max_id") or 0)


def _cursor_text(after: int, floor: int) -> str:
    return json.dumps({"after": int(after), "floor": int(floor)})


def _cursor() -> Tuple[Optional[int], int]:
    """(the highest id recorded, or None before the first read; the baseline's id, which the
    overlap never reads below: rows from before the bell was listening are not news)."""
    raw = (store.source(SOURCE) or {}).get("read_cursor")
    try:
        saved = json.loads(raw) if raw not in (None, "") else None
        if isinstance(saved, int):
            return saved, 0
        if isinstance(saved, dict):
            return int(saved["after"]), int(saved.get("floor") or 0)
    except (TypeError, ValueError, KeyError):
        log.warning("bell: the saved outbox cursor could not be read; starting again")
    return None, 0


def pull(now: datetime, *, rost: Optional[Mapping[str, Any]],
         rows: Optional[Mapping[str, Mapping[str, Any]]]) -> Tuple[Optional[bool], int]:
    """Read the outbox after the cursor and record what is new. Answers (did the portal answer:
    True, False, or None when it was not asked, how many events were new). Not asked while there
    is no portal, or while the roster or the sent rows are not known yet (the cursor waits, so
    nothing is recorded without the people it is for). Raises NotSetUp."""
    portal = bell._HOOKS.get("portal")
    if portal is None or not bell._portal_configured() or rost is None or rows is None:
        return None, 0
    cursor, floor = _cursor()
    try:
        if cursor is None:
            _, top = _page(portal, 0, 1)
            store.save_source(SOURCE, now=now, read_cursor=_cursor_text(top, top),
                              baseline_at=now.isoformat(), last_good_at=now.isoformat())
            log.info("bell: the outbox cursor starts at %d", top)
            return True, 0
        new, top, after = 0, cursor, max(floor, cursor - OVERLAP)
        for _ in range(MAX_PAGES):
            page, _newest = _page(portal, after)
            if page:
                known = store.known_keys("outbox:%s" % r.get("id") for r in page)
                fresh = [r for r in page if "outbox:%s" % r.get("id") not in known]
                if fresh:
                    new += store.record(to_events(fresh, rost=rost, portal_rows=rows, now=now),
                                        now=now)
                after = max(int(r.get("id") or 0) for r in page)
                top = max(top, after)
            if len(page) < PAGE:
                break
    except store.NotSetUp:
        raise
    except Exception as exc:  # noqa: BLE001 - the cursor stays; the next tick reads again
        log.warning("bell: the portal's outbox could not be read (%s)", type(exc).__name__)
        return False, 0
    if top != cursor:
        store.save_source(SOURCE, now=now, read_cursor=_cursor_text(top, floor),
                          last_good_at=now.isoformat())
    return True, new


def prune_portal(now: datetime) -> Optional[int]:
    """Ask the portal to delete the outbox rows this cursor has passed that are 30 days old (the
    portal keeps anything newer, and anything past the cursor). Answers how many went, or None when
    it could not be asked."""
    portal = bell._HOOKS.get("portal")
    if portal is None or not bell._portal_configured():
        return None
    cursor, _floor = _cursor()
    if cursor is None:
        return None
    try:
        return int((portal(PRUNE_PATH, "POST", {"through": cursor}) or {}).get("deleted") or 0)
    except Exception as exc:  # noqa: BLE001 - tried again tomorrow
        log.warning("bell: the portal's outbox was not pruned (%s)", type(exc).__name__)
        return None
