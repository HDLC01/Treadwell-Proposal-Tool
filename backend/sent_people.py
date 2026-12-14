"""The sent-proposal people provider (#1023, spec #1022): who the tool has sent a proposal to.

BD's Potential BD Contacts lists the people on sent proposals. Only this app can read the drafts and
the portal's pipeline, so main.py registers `main._sent_proposal_people` with bd/sent_proposals.py at
startup, and BD calls it inside a request. This module is the provider's body; main.py hands it the
two reads (the board's pipeline snapshot, and drafts.sent_people_fields).

ONE ROW PER (PROPOSAL, PERSON), in the portal's order, each recipient in the portal's order (the
primary first):

    project_id, project_name, scope_name, pipeline, bid, sent_at, outcome, email, name, phone

  * THE PIPELINE IS READ ONCE, from the board's own snapshot (main._pipeline_read: one portal call
    for the whole board, its cache on a blip). Never a portal call per proposal.
  * THE DRAFTS ARE LOOKED UP BY ID (drafts.sent_people_fields), never through the board's list,
    which is capped at the 300 most recently updated.
  * LEFT OUT: a proposal still waiting for its project's combined scope email (`scope_send_pending`),
    one whose draft is in the Trash or cannot be found (nobody can say it is not a Test project), and
    a Test project by the shared rule (drafts.draft_is_test: the flag wins both ways, else the name).
  * THE SENT DATE is the pipeline's `sent_at`, which the portal fills with the LATEST send (decided
    3). The "sent since" cut reads the same field; a date is that day's start in Central time.
  * THE OUTCOME is the board's: `outcome` below ports crm-core.js isLost / isWon.
  * NAMES AND PHONES: only the draft's own contact has a phone. A name is the draft contact's name
    for the draft contact's email, else the portal's `customer_name` for the portal's
    `customer_email`, else none. Never guessed off the address.
  * THE BID is the approved total when there is one, else the draft's Bid (the card's figure).

Freshness: "live", "stale" (the portal is down and the board's cache answered) or "offline" (no
cache, or the drafts could not be read: then no rows at all). It never raises for either service,
and it writes nothing: rows are built fresh, and the cache's row objects are only read.

Log lines carry the freshness word and an exception's TYPE, never its text, an email, a phone or a
name.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, time, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import drafts
import pipelines

log = logging.getLogger("sent_people")

CENTRAL = ZoneInfo("America/Chicago")

WON, LOST, WAITING = "Won", "Lost", "Waiting"
LIVE, STALE, OFFLINE = "live", "stale", "offline"


# ── Won / Lost / Waiting: crm-core.js isLost / isWon, ported ──────────────────────────────────────
# tests/test_sent_proposal_people.py runs both over one fixture list. Keep them the same: JavaScript's
# truthiness is spelled out where Python's would differ.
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
    return _status(p) == "approved" or _js_truthy(p.get("approved_at"))


def _deposit_satisfied(p: Dict[str, Any]) -> bool:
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
def _as_utc(v: Any) -> Optional[datetime]:
    """A moment, from a datetime, a date (its start in Central time) or an ISO string."""
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    if isinstance(v, date):
        return datetime.combine(v, time.min, tzinfo=CENTRAL).astimezone(timezone.utc)
    try:
        s = str(v).strip().replace("Z", "+00:00")
        if len(s) == 10:
            return _as_utc(date.fromisoformat(s))
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _key(email: Any) -> str:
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
        k = _key(e)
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
    """{"rows": [...], "freshness": word}. `project_id` picks one proposal and ignores `since`."""
    rows, freshness, error_type = read_pipeline()
    if freshness != LIVE:
        log.warning("sent-proposal people: portal pipeline %s (%s)", freshness, error_type)
    cut = None if project_id else _as_utc(since)
    wanted: List[Dict[str, Any]] = []
    for row in rows or []:
        pid = row.get("proposal_id")
        if not pid:
            continue
        if project_id is not None and str(pid) != str(project_id):
            continue
        if row.get("scope_send_pending"):
            continue
        if cut is not None:
            sent = _as_utc(row.get("sent_at"))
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
        d = fields.get(str(row["proposal_id"]))
        if not d or d.get("trashed"):
            continue
        name = d.get("project_name") or _clean(row.get("project_name"))
        if drafts.draft_is_test({"is_test": d.get("is_test"), "project_name": name}):
            continue
        judged = dict(row)
        judged["won_at"] = d.get("won_at")          # the by-hand mark lives on the draft
        result = outcome(judged)
        approved = row.get("approved_total")
        bid = approved if approved is not None else d.get("total")
        contact = _key(d.get("contact_email"))
        customer = _key(row.get("customer_email"))
        for email in _recipients(row):
            k = _key(email)
            person = None
            phone = None
            if contact and k == contact:
                person = _clean(d.get("contact_name"))
                phone = _clean(d.get("contact_phone"))
            if person is None and customer and k == customer:
                person = _clean(row.get("customer_name"))
            out.append({
                "project_id": row["proposal_id"],
                "project_name": name,
                "scope_name": d.get("scope_label") if d.get("scope_group_id") else None,
                "pipeline": pipelines.pipeline_of(d.get("audience")),
                "bid": bid,
                "sent_at": row.get("sent_at"),
                "outcome": result,
                "email": email,
                "name": person,
                "phone": phone,
            })
    return {"rows": out, "freshness": freshness}
