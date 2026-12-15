"""The sent-proposal people provider (#1023, spec #1022): who the tool has sent a proposal to.

BD's Potential BD Contacts lists the people on sent proposals. Only this app can read the drafts and
the portal's pipeline, so main.py registers `main._sent_proposal_people` with bd/sent_proposals.py at
startup, and BD calls it inside a request. This module is the provider's body; main.py hands it the
two reads (the board's pipeline snapshot, and drafts.sent_proposal_fields).

ONE ROW PER (PROPOSAL, PERSON), in the portal's order, each recipient in the portal's order (the
primary first):

    project_id, project_name, scope_name, pipeline, bid, sent_at, outcome, email, name, phone, company,
    contact_domain, is_contact

  * THE PIPELINE IS READ ONCE, from the board's own snapshot (main._pipeline_read: one portal call
    for the whole board, its cache on a blip). Never a portal call per proposal.
  * THE DRAFTS ARE LOOKED UP BY ID (drafts.sent_proposal_fields), never through the board's list,
    which is capped at the 300 most recently updated.
  * LEFT OUT: a proposal still waiting for its project's combined scope email, one whose draft is in
    the Trash or cannot be found (nobody can say it is not a Test project), and a Test project by the
    shared rule (drafts.draft_is_test: the flag wins both ways, else the name).
  * SCOPES AS THE BOARD SEES THEM (main._stamp_scopes): the DRAFTS decide who is in a group, by
    drafts.live_scope_members. A scope that is no live member of its group (taken out of it,
    archived, a Test scope beside real ones) is an ordinary proposal: its portal row's stale
    `scope_send_pending` is ignored. A scope is named only when its group has more than one live
    member, as the board's card names it (portal.js: scope_count > 1).
  * THE SENT DATE is the pipeline's `sent_at`, which the portal fills with the LATEST send (decided
    3). The "sent since" cut reads the same field. `since` is a date (that day's start in Central
    time), a datetime or an ISO string; one with no offset is Central wall-clock time (BD's rule,
    bd/bizdate.parse_ts). A `since` that cannot be read raises ValueError: it never quietly turns
    into "since the beginning".
  * THE OUTCOME is the board's: `outcome` below ports crm-core.js isLost / isWon.
  * NAMES AND PHONES: only the draft's own contact has a phone. A name is the draft contact's name
    for the draft contact's email, else the portal's `customer_name` for the portal's
    `customer_email`, else none. Never guessed off the address.
  * THE BID is the approved total when there is one, else the draft's Bid (the card's figure).
  * THE COMPANY BOX (#1030): `company` is the project's Company box (the intake's `contact_company`),
    trimmed, None when blank, and `contact_domain` the email domain of the draft's own contact (lower
    case, None with no usable contact email), both on EVERY row of the proposal, so the box can reach
    the contact's colleagues when the contact was not a recipient; `is_contact` is True on the draft's
    own contact's row. Who the box describes (that contact, and anyone at the same non-free email
    domain) is BD's to decide (bd/potential_contacts.py), not this module's.

Freshness (bd/sent_proposals' words): "live", "stale" (the portal is down and the board's cache
answered) or "offline" (no cache, or the drafts could not be read: then no rows at all). It never
raises for either service, and it writes nothing: rows are built fresh, and the cache's row objects
are only read.

Log lines carry the freshness word and an exception's TYPE, never its text, an email, a phone or a
name.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, time
from typing import Any, Callable, Dict, List, Optional, Tuple

import drafts
import pipelines
from bd import bizdate
from bd.sent_proposals import LIVE, OFFLINE

log = logging.getLogger("sent_proposal_people")

WON, LOST, WAITING = "Won", "Lost", "Waiting"


# ── Won / Lost / Waiting: crm-core.js isLost / isWon, ported ──────────────────────────────────────
# tests/test_sent_proposal_people.py runs both over one fixture list. Keep them the same: JavaScript's
# truthiness is spelled out where Python's would differ. migrate_won_to_handed_off.py uses these too.
def _js_truthy(v: Any) -> bool:
    if isinstance(v, (list, dict)):
        return True                              # [] and {} are truthy in JavaScript
    return bool(v)


def _status(p: Dict[str, Any]) -> str:
    return str(p.get("proposal_status") or "")


def is_lost(p: Dict[str, Any]) -> bool:
    """crm-core isLost: the portal's status is closed lost."""
    return _status(p) == "closed_lost"


def _approved_in_portal(p: Dict[str, Any]) -> bool:
    """crm-core approvedInPortal. The stamp as well as the status, because closed_lost REPLACES
    'approved' in the portal's one terminal column while `approved_at` survives it."""
    return _status(p) == "approved" or _js_truthy(p.get("approved_at"))


def _deposit_satisfied(p: Dict[str, Any]) -> bool:
    """crm-core depositSatisfied. A job that collects no deposit is settled, unless an invoice
    actually went out, which means money is outstanding whatever the flag says."""
    return (p.get("deposit_status") == "received"
            or (p.get("deposit_required") is False and not _js_truthy(p.get("deposit_requested_at"))))


def is_won(p: Dict[str, Any]) -> bool:
    """crm-core isWon: a by-hand Won mark, or approved in the portal with the deposit settled. So an
    approved job with a deposit still owed is NOT won (it reads Waiting)."""
    if _js_truthy(p.get("won_at")):
        return True
    return _approved_in_portal(p) and _deposit_satisfied(p)


def outcome(p: Dict[str, Any]) -> str:
    """Lost first, as every board reader asks it, then Won, else Waiting."""
    p = p or {}
    if is_lost(p):
        return LOST
    if is_won(p):
        return WON
    return WAITING


# ── dates ────────────────────────────────────────────────────────────────────────────────────────
def _moment(v: Any) -> datetime:
    """An aware moment from a date (its start in Central time), a datetime or an ISO string. No
    offset means Central (bd/bizdate.parse_ts). ValueError on anything else; the message never
    quotes the value."""
    if isinstance(v, date) and not isinstance(v, datetime):
        return datetime.combine(v, time.min, tzinfo=bizdate.BIZ_TZ)
    if isinstance(v, str) and len(v.strip()) == 10:
        return _moment(date.fromisoformat(v.strip()))
    if not isinstance(v, (str, datetime)):
        raise ValueError("not a date or a moment")
    return bizdate.parse_ts(v)


def _since_cut(since: Any) -> Optional[datetime]:
    """The "sent since" moment, or None for no cut (since None or ""). Raises ValueError for a value
    it cannot read, so a typo never lists every proposal ever sent."""
    if since is None or since == "":
        return None
    try:
        return _moment(since)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("since is not a date or a moment") from None


def _sent_moment(v: Any) -> Optional[datetime]:
    """A pipeline row's sent_at, or None when it has none or it cannot be read."""
    try:
        return _moment(v) if v else None
    except (TypeError, ValueError, OverflowError):
        return None


# ── people ───────────────────────────────────────────────────────────────────────────────────────
def _email_key(email: Any) -> str:
    """An address as two addresses compare: trimmed, case ignored."""
    return str(email or "").strip().lower()


def _recipients(row: Dict[str, Any]) -> List[str]:
    """The portal's recipients in its order, the primary first; its customer email when it sends no
    list. One per address."""
    raw = row.get("recipients")
    if not isinstance(raw, list) or not raw:
        raw = [row.get("customer_email")]
    out: List[str] = []
    seen = set()
    for e in raw:
        if not isinstance(e, str):
            continue
        k = _email_key(e)
        if k and k not in seen:
            seen.add(k)
            out.append(e.strip())
    return out


def _clean(v: Any) -> Optional[str]:
    s = str(v or "").strip()
    return s or None


# ── the provider ─────────────────────────────────────────────────────────────────────────────────
PipelineRead = Callable[[], Tuple[List[Dict[str, Any]], str, Optional[str]]]
FieldsRead = Callable[[List[str]], Dict[str, Dict[str, Any]]]


def provide(read_pipeline: PipelineRead, read_fields: FieldsRead,
            since: Any = None, project_id: Optional[str] = None) -> Dict[str, Any]:
    """{"rows": [...], "freshness": word}. `project_id` picks one proposal and ignores `since`.
    Raises ValueError, before reading anything, for a `since` it cannot read."""
    cut = None if project_id is not None else _since_cut(since)
    rows, freshness, error_type = read_pipeline()
    if freshness != LIVE:
        log.warning("sent-proposal people: portal pipeline %s (%s)", freshness, error_type)
    wanted: List[Dict[str, Any]] = []
    for row in rows or []:
        pid = row.get("proposal_id")
        if not pid:
            continue
        if project_id is not None and str(pid) != str(project_id):
            continue
        if cut is not None:
            sent = _sent_moment(row.get("sent_at"))
            if sent is None or sent < cut:
                continue
        wanted.append(row)
    if not wanted:
        return {"rows": [], "freshness": freshness}
    try:
        fields = read_fields([str(r["proposal_id"]) for r in wanted])
    except Exception as exc:  # noqa: BLE001 (no Test check is possible without the drafts)
        log.warning("sent-proposal people: drafts unreadable, answering %s (%s)", OFFLINE,
                    type(exc).__name__)
        return {"rows": [], "freshness": OFFLINE}
    out: List[Dict[str, Any]] = []
    for row in wanted:
        draft = fields.get(str(row["proposal_id"]))
        if not draft or draft.get("trashed"):
            continue
        name = draft.get("project_name") or _clean(row.get("project_name"))
        if drafts.draft_is_test({"is_test": draft.get("is_test"), "project_name": name}):
            continue
        members = draft.get("scope_members") or []
        in_group = draft.get("id") in members
        if row.get("scope_send_pending") and in_group:
            continue                             # waiting for the project's one combined email
        for_outcome = dict(row)
        for_outcome["won_at"] = draft.get("won_at")      # the by-hand mark lives on the draft
        result = outcome(for_outcome)
        approved = row.get("approved_total")
        bid = approved if approved is not None else draft.get("total")
        contact = _email_key(draft.get("contact_email"))
        customer = _email_key(row.get("customer_email"))
        box = _clean(draft.get("contact_company"))
        at = contact.rfind("@")
        contact_domain = contact[at + 1:] if 0 < at < len(contact) - 1 else None
        for email in _recipients(row):
            k = _email_key(email)
            person = None
            phone = None
            if contact and k == contact:
                person = _clean(draft.get("contact_name"))
                phone = _clean(draft.get("contact_phone"))
            if person is None and customer and k == customer:
                person = _clean(row.get("customer_name"))
            out.append({
                "project_id": row["proposal_id"],
                "project_name": name,
                "scope_name": draft.get("scope_label") if in_group and len(members) > 1 else None,
                "pipeline": pipelines.pipeline_of(draft.get("audience")),
                "bid": bid,
                "sent_at": row.get("sent_at"),
                "outcome": result,
                "email": email,
                "name": person,
                "phone": phone,
                "company": box,
                "contact_domain": contact_domain,
                "is_contact": bool(contact) and k == contact,
            })
    return {"rows": out, "freshness": freshness}
