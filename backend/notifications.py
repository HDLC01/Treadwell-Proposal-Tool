"""Basisboard and the Lead inbox, as bell items (#973, #974; the bell is backend/bell.py).

WHAT IS LEFT HERE, AND WHY. This file used to be the whole old bell: a JSON state file on the data
volume holding one team-wide "last seen", a snapshot of the portal's pipeline diffed every minute to
guess a Customer's steps, a cache of the portal's messages and follow-up tasks, the audit log read
back, and feed caps of 800, 500 and 60. The bell now keeps everything in the notification store
(notification_store), the Customer's steps come from the portal's staff-event outbox with their
actor and their real time (bell_outbox), what staff do is recorded the moment it happens
(bell.on_tool_event), and bid dates come from the Project scan. All of that is gone from here.

Basisboard has no events API and no webhook, so "an opportunity moved" and "a Lead arrived" can
only be "this differs from the last read". That diff is all this file still does:

  * the board (get_pipeline): a new opportunity, one Awarded, one moved to another stage;
  * the Lead inbox (get_inbox): a bid invite whose id was not there last read.

Each snapshot is kept in the store (notification_sources, one row each, as JSON in its cursor),
whole, with no cap: the bell's worker reads Basisboard on its own clock (notification_worker), and
the snapshot is saved only AFTER the items it produced are recorded (collect_items hands back the
saves), so a failed record means the same items again on the next read, never lost ones. A first
read, or one the worker marks as a baseline, records the snapshot and announces nothing. A copy the
Basisboard client serves because Basisboard would not answer (`stale`) is not a read: it is neither
diffed nor kept.

Logs carry fixed text and exception types, never a name or an email.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Callable, Collection, Dict, List, Optional, Tuple
from urllib.parse import quote

import basisboard_client
import notification_store as store

log = logging.getLogger("proposal_tool.notifications")

PIPELINE_SNAPSHOT = "basisboard_pipeline"     # the board's last read, in notification_sources
INBOX_SNAPSHOT = "lead_inbox"                  # the Lead inbox's last read

Save = Callable[[], None]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now().isoformat()


def _load(name: str) -> Optional[Any]:
    """A snapshot as saved, or None before its first read. Raises NotSetUp."""
    row = store.source(name)
    if not row or row.get("read_cursor") in (None, ""):
        return None
    try:
        return json.loads(row["read_cursor"])
    except (TypeError, ValueError):
        log.warning("bell: a saved Basisboard snapshot could not be read; starting again")
        return None


def _saver(name: str, value: Any, now_iso: str) -> Save:
    def save() -> None:
        store.save_source(name, read_cursor=json.dumps(value), last_good_at=now_iso)
    return save


# ── the board ──────────────────────────────────────────────────────────
def _snapshot(projects: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    return {
        str(p["id"]): {
            "stage_id": p.get("stage_id"),
            "stage_name": p.get("stage_name"),
            "awarded": bool(p.get("awarded")),
            "name": p.get("name"),
        }
        for p in projects if p.get("id")
    }


def _diff_pipeline(prev: Dict[str, Any], projects: List[Dict[str, Any]],
                   now_iso: str) -> List[Dict[str, Any]]:
    """The items for what changed since the previous snapshot."""
    changes: List[Dict[str, Any]] = []
    for p in projects:
        pid = p.get("id")
        if not pid:
            continue
        old = prev.get(str(pid))
        name = p.get("name") or "A bid"
        if old is None:                                     # appeared since the last read
            changes.append({
                "id": f"pl:new:{pid}:{now_iso}", "kind": "pipeline_new", "icon": "star",
                "ref": pid, "ts": now_iso, "link": "/crm.html", "title": name,
                "body": f"New bid in the pipeline · {p.get('stage_name') or 'Unstaged'}",
            })
            continue
        if bool(p.get("awarded")) and not old.get("awarded"):
            changes.append({
                "id": f"pl:award:{pid}:{now_iso}", "kind": "pipeline_awarded",
                "icon": "check-circle", "ref": pid, "ts": now_iso, "link": "/crm.html",
                "title": name, "body": "Bid awarded",
            })
        elif p.get("stage_id") != old.get("stage_id"):
            frm = old.get("stage_name")
            changes.append({
                "id": f"pl:stage:{pid}:{now_iso}", "kind": "pipeline_stage",
                "icon": "arrow-right", "ref": pid, "stage": p.get("stage_name") or "a new stage",
                "ts": now_iso, "link": "/crm.html", "title": name,
                "body": (f"Moved to {p.get('stage_name') or 'a new stage'}"
                         + (f" (from {frm})" if frm else "")),
            })
    return changes


def _read_pipeline(baseline: bool, found: Optional[Dict[str, Any]]
                   ) -> Tuple[List[Dict[str, Any]], List[Save]]:
    data = basisboard_client.get_pipeline()
    if not data.get("ok") or data.get("stale"):
        return [], []
    projects = data.get("projects") or []
    if found is not None:
        found["pipeline"] = projects
    now_iso = _now_iso()
    prev = None if baseline else _load(PIPELINE_SNAPSHOT)
    items = _diff_pipeline(prev, projects, now_iso) if isinstance(prev, dict) else []
    return items, [_saver(PIPELINE_SNAPSHOT, _snapshot(projects), now_iso)]


# ── the Lead inbox ─────────────────────────────────────────────────────
# Only non-spam bid invites count: addenda, replies and platform noise are a page to browse, not
# something worth a bell.
def _lead_ids(messages: List[Dict[str, Any]]) -> List[str]:
    return [str(m.get("id")) for m in messages
            if m.get("id") and not m.get("isSpam")
            and str(m.get("communicationType") or "") == "bid_invite"]


def _lead_items(messages: List[Dict[str, Any]], now_iso: str) -> List[Dict[str, Any]]:
    """Items for newly arrived Leads. `ts` is when we noticed, not the email's own time: a message
    Basisboard backfills a day late is still news."""
    out: List[Dict[str, Any]] = []
    for m in messages:
        proj = m.get("project") or {}
        company = ((m.get("company") or {}).get("name") or "").strip()
        out.append({
            "id": f"lead:new:{m.get('id')}", "kind": "lead_new", "icon": "inbox",
            "ref": m.get("id"), "ts": now_iso,
            # The Lead itself (#973): the Leads page opens the one named in `open`.
            "link": "/leads.html?open=" + quote(str(m.get("id") or ""), safe=""),
            "title": str(proj.get("name") or m.get("subject") or "New lead"),
            "body": "New lead" + (f" · {company}" if company else ""),
        })
    return out


def _read_inbox(baseline: bool, found: Optional[Dict[str, Any]]
                ) -> Tuple[List[Dict[str, Any]], List[Save]]:
    data = basisboard_client.get_inbox()
    if not data.get("ok") or data.get("stale"):
        return [], []
    messages = data.get("messages") or []
    if found is not None:
        found["inbox"] = data
    ids = _lead_ids(messages)
    now_iso = _now_iso()
    prev = None if baseline else _load(INBOX_SNAPSHOT)
    items: List[Dict[str, Any]] = []
    # `is not None`, not truthiness: an empty inbox at the first read is still a baseline.
    if isinstance(prev, list):
        arrived = set(ids) - set(prev)
        items = _lead_items([m for m in messages if str(m.get("id")) in arrived], now_iso)
    return items, [_saver(INBOX_SNAPSHOT, ids, now_iso)]


def collect_items(*, basisboard: bool, baseline: Collection[str] = (),
                  found: Optional[Dict[str, Any]] = None
                  ) -> Tuple[List[Dict[str, Any]], List[Save]]:
    """Read Basisboard and the Lead inbox (only when `basisboard`: the worker decides, on its
    office-hours clock and daily budget) and answer (the new items, the snapshot saves to run once
    those items are recorded). `baseline` names the reads that are a first read ("pipeline",
    "inbox": nothing announced), and `found` is given what was read (`pipeline`: the
    opportunities, `inbox`: the inbox answer). A Basisboard that fails costs this read and nothing
    else. Raises NotSetUp."""
    if not basisboard or not basisboard_client.is_configured():
        return [], []
    items: List[Dict[str, Any]] = []
    saves: List[Save] = []
    for read, name in ((_read_pipeline, "pipeline"), (_read_inbox, "inbox")):
        try:
            got, save = read(name in baseline, found)
        except store.NotSetUp:
            raise
        except Exception as exc:  # noqa: BLE001 - never let Basisboard break the bell
            log.warning("bell: the Basisboard %s read failed (%s)", name, type(exc).__name__)
            continue
        items.extend(got)
        saves.extend(save)
    return items, saves
