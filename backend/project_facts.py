"""Three facts about a Project, decided in one place (#968; used by the board and the bell, #967).

WHOSE IS IT?  The Project's estimator: the assigned estimator, else whoever created the Project,
else whoever published its Proposal. This is the order the board has always shown (crm-core.js
`estimatorOf` over the rows main.py builds, and the portal's own
`coalesce(assigned_estimator, owner_email, published_by)` for a sent row). The assignment is kept
in two places: the Project's own saved data, and the portal's row once the Proposal is published.
An unsent Project only has the first copy, so it is read from there; a sent one is read off the
portal's row, which is where an assignment made from the board lands.

WHICH PROJECT?  The Project key: the scope group when there is one, else the parent Proposal a
child Proposal was made from (Create Multiple Proposals), else the Proposal itself. Everything on
one Project has the same key. A portal event arrives keyed on a single Proposal and is mapped to
its Project this way.

WHAT TIME IS IT?  Central (America/Chicago), the business's clock. A date a person sees is a
Central date, never the server's or UTC's; stamps are compared as times, never as text.

No reads and no writes here: callers pass what they already hold.
"""
from __future__ import annotations

from datetime import date, datetime, timezone, tzinfo
from typing import Any, Mapping, Optional

BIZ_TZ_NAME = "America/Chicago"


# ── what time is it ───────────────────────────────────────────────────────
def biz_tz() -> tzinfo:
    """Central. UTC only if the zone database is missing, which the container's tzdata rules out."""
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(BIZ_TZ_NAME)
    except Exception:                  # pragma: no cover - tzdata missing
        return timezone.utc


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def biz_now(now: Optional[datetime] = None) -> datetime:
    """`now` (default: the real clock) in Central."""
    return (now or now_utc()).astimezone(biz_tz())


def biz_today(now: Optional[datetime] = None) -> date:
    """Today's date in Central."""
    return biz_now(now).date()


def to_central(stamp: Any) -> Optional[datetime]:
    """An ISO stamp as the real moment in Central, or None when it cannot be read. Takes "Z" and
    any offset; a stamp with no offset is read as UTC, which is how the data store writes them."""
    if not isinstance(stamp, str) or not stamp.strip():
        return None
    text = stamp.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(biz_tz())


# ── whose is it ───────────────────────────────────────────────────────────
def _email(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def fallback_estimator(creator: Any = None, publisher: Any = None) -> str:
    """Who the Project is with when nobody has been assigned: its creator, else its publisher."""
    return _email(creator) or _email(publisher)


def project_estimator(assigned: Any = None, creator: Any = None, publisher: Any = None) -> str:
    """The Project's estimator: assigned, else creator, else publisher; "" when there is nobody."""
    return _email(assigned) or fallback_estimator(creator, publisher)


def estimator_of(draft: Optional[Mapping[str, Any]],
                 portal_row: Optional[Mapping[str, Any]] = None) -> str:
    """The Project's estimator from what the caller holds.

    `draft` is the Project's own data or its drafts-list summary (`assigned_estimator`,
    `owner_email`). `portal_row` is the portal's row once the Proposal is published: its
    `assigned_estimator`, then its `estimator_email`, which is the portal's own coalesce of the
    assignment, the creator and the publisher. With a portal row, the row decides."""
    if portal_row is not None:
        return project_estimator(portal_row.get("assigned_estimator"),
                                 portal_row.get("estimator_email"),
                                 portal_row.get("published_by"))
    d = draft or {}
    return project_estimator(d.get("assigned_estimator"), d.get("owner_email"))


# ── which project ─────────────────────────────────────────────────────────
def _group_id(scope_group: Any) -> str:
    if isinstance(scope_group, Mapping):
        scope_group = scope_group.get("id")
    return scope_group.strip() if isinstance(scope_group, str) else ""


def project_key(proposal_id: Any, scope_group: Any = None, proposal_of: Any = None) -> str:
    """The Project key of one Proposal. `scope_group` is the group id or the saved
    `{id, label}`; `proposal_of` the parent a child Proposal was made from. Group keys and
    Proposal keys are kept apart by their prefix, so the two id spaces can never meet."""
    gid = _group_id(scope_group)
    if gid:
        return "group:" + gid
    parent = proposal_of.strip() if isinstance(proposal_of, str) else ""
    return "proposal:" + (parent or str(proposal_id or "").strip())


def project_key_of(item: Mapping[str, Any]) -> str:
    """The Project key of a drafts-list summary (`id`, `scope_group_id`, `proposal_of`), a
    Project's saved data with its id (`scope_group`: {id, label}), or a board card once main.py
    has stamped it. Never a raw portal row: its `scope_group` can be stale, and the drafts decide
    who is in a group (main._stamp_scopes)."""
    gid = item.get("scope_group_id") or item.get("scope_group")
    return project_key(item.get("id") or item.get("proposal_id"), gid, item.get("proposal_of"))
