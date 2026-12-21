"""Three facts about a Project, decided in one place (#968; used by the board and the bell, #967).

WHOSE IS IT?  The Project's estimator: the assigned estimator, else whoever created the Project,
else whoever published its Proposal. This is the order the board has always shown (crm-core.js
`estimatorOf` over the rows main.py builds, and the portal's own
`coalesce(assigned_estimator, owner_email, published_by)` for a sent row). The assignment is kept
in two places: the Project's own saved data, and the portal's row once the Proposal is published.
An unsent Project only has the first copy, so it is read from there; a sent one is read off the
portal's row, which is where an assignment made from the board lands.

WHICH PROJECT?  The Project key: the scope group when the Proposal is a live member of one, else
the parent Proposal a child Proposal was made from (Create Multiple Proposals), else the Proposal
itself. Everything on one Project has the same key. A portal event arrives keyed on a single
Proposal and is mapped to its Project this way. Who is a live member is the board's rule,
`scope_groups` (drafts.live_scope_members): an archived scope, or a Test scope in a real Project,
is an ordinary Proposal with its own key, exactly as the board draws it.

WHAT TIME IS IT?  Central (America/Chicago), the business's clock. A date a person sees is a
Central date, never the server's or UTC's; stamps are compared as times, never as text.

No reads and no writes here: callers pass what they already hold.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Any, Dict, Iterable, List, Mapping, Optional

import drafts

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


# Office hours (GLOSSARY.md, decision 1 on #967): Monday to Friday, 7 AM to 5 PM Central. Holidays
# count, for now. Not "Workday", which is a weekday inside a job's Duration.
OFFICE_OPENS, OFFICE_CLOSES = 7, 17


def in_office_hours(now: Optional[datetime] = None) -> bool:
    """Is `now` (default: the real clock) inside Central office hours?"""
    local = biz_now(now)
    return local.weekday() < 5 and OFFICE_OPENS <= local.hour < OFFICE_CLOSES


def _opening(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, OFFICE_OPENS, tzinfo=biz_tz())


def add_office_hours(start: datetime, hours: float) -> datetime:
    """The moment `hours` office hours after `start`, in Central (#975: a Customer question
    unanswered for 4 office hours). Time outside office hours does not count: a question at
    4:30 PM Friday has used half an hour by closing and reaches 4 hours at 10:30 AM Monday, and
    one at 7 PM Friday starts counting at 7 AM Monday. Office hours are wall-clock hours in
    Central, so a daylight-saving change (at 2 AM, outside them) moves nothing."""
    at = biz_now(start)
    left = timedelta(hours=hours)
    while True:
        day = at.date()
        if at.weekday() >= 5 or at.hour >= OFFICE_CLOSES:
            nxt = day + timedelta(days=1)
            while nxt.weekday() >= 5:
                nxt += timedelta(days=1)
            at = _opening(nxt)
            continue
        if at.hour < OFFICE_OPENS:
            at = _opening(day)
        closing = datetime(day.year, day.month, day.day, OFFICE_CLOSES, tzinfo=biz_tz())
        room = closing - at
        if left <= room:
            return at + left
        left -= room
        at = closing


# Quiet hours (GLOSSARY.md, decision 9 on #967; #976): a weekday 8 PM to 7 AM Central, and the whole
# weekend, Friday 8 PM to Monday 7 AM. The bell's own Urgent email waits them out, and so do the
# portal's staff emails about a Customer's message (its held-email queue). The bell row always
# shows the real time.
QUIET_FROM, QUIET_UNTIL = 20, 7


def in_quiet_hours(now: Optional[datetime] = None) -> bool:
    """Is `now` inside quiet hours, in Central?"""
    local = biz_now(now)
    return local.weekday() >= 5 or local.hour >= QUIET_FROM or local.hour < QUIET_UNTIL


def after_quiet_hours(when: datetime) -> datetime:
    """`when` itself outside quiet hours, else the next weekday 7 AM Central after it. A wall-clock
    time in Central, so a daylight-saving change in the night moves nothing."""
    if not in_quiet_hours(when):
        return when
    local = biz_now(when)
    day = local.date()
    if local.hour >= QUIET_UNTIL or local.weekday() >= 5:
        day += timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return datetime(day.year, day.month, day.day, QUIET_UNTIL, tzinfo=biz_tz())


def to_central(stamp: Any) -> Optional[datetime]:
    """An ISO stamp as the real moment in Central, or None when it cannot be read. Takes "Z" and
    any offset; a time with no offset is read as UTC. A plain date ("2026-12-15": a deadline, a
    pause-until date) is that calendar day in Central, from its midnight there, never the evening
    before, as the bell's own date checks read it."""
    if not isinstance(stamp, str) or not stamp.strip():
        return None
    text = stamp.strip()
    if len(text) == 10:
        try:
            day = date.fromisoformat(text)
        except ValueError:
            return None
        return datetime(day.year, day.month, day.day, tzinfo=biz_tz())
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


def scope_groups(summaries: Iterable[Mapping[str, Any]]) -> Dict[str, List[Mapping[str, Any]]]:
    """{group id: its live scopes' summaries, oldest first}, from the drafts list alone. The board's
    rule (main._scope_groups is this): the drafts decide who is in a group, and of a group's drafts
    only the live members count (drafts.live_scope_members: not archived, and never a Test scope in
    a real Project or the reverse). A group with no live member is left out."""
    out: Dict[str, List[Mapping[str, Any]]] = {}
    for s in summaries:
        gid = s.get("scope_group_id")
        if gid:
            out.setdefault(gid, []).append(s)
    live = {gid: drafts.live_scope_members(members) for gid, members in out.items()}
    return {gid: members for gid, members in live.items() if members}


def project_key(proposal_id: Any, scope_group: Any = None, proposal_of: Any = None) -> str:
    """The Project key of one Proposal, "" when there is no id to key it on. `scope_group` is the
    id (or the saved `{id, label}`) of a group the Proposal is already known to be a LIVE member
    of; callers holding raw data use `project_key_of`, which applies that rule. `proposal_of` is
    the parent a child Proposal was made from. Group keys and Proposal keys are kept apart by
    their prefix, so the two id spaces can never meet."""
    gid = _group_id(scope_group)
    if gid:
        return "group:" + gid
    parent = proposal_of.strip() if isinstance(proposal_of, str) else ""
    own = parent or str(proposal_id or "").strip()
    return "proposal:" + own if own else ""


def project_key_of(item: Mapping[str, Any], groups: Mapping[str, List[Mapping[str, Any]]]) -> str:
    """The Project key of a drafts-list summary (`id`, `scope_group_id`, `proposal_of`), a
    Project's saved data with its id (`scope_group`: {id, label}), or a board card (`proposal_id`,
    `scope_group`). `groups` is `scope_groups` over the drafts list: the item counts as in its group
    only when it is one of that group's live members, so the answer is the board's for every shape,
    a raw portal row's stale `scope_group` included. "" when the item has no id."""
    pid = str(item.get("id") or item.get("proposal_id") or "").strip()
    gid = _group_id(item.get("scope_group_id") or item.get("scope_group"))
    members = groups.get(gid) if gid else None
    if not (pid and members and any(str(m.get("id")) == pid for m in members)):
        gid = ""
    return project_key(pid, gid, item.get("proposal_of"))
