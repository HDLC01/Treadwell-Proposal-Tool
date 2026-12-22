"""The notification store (#969, spec #967): each person's own bell.

Nothing else writes these tables. The words are GLOSSARY.md's (Bell, Notification card, Urgent,
Normal, Info). The design follows excid3/noticed's two tables (an event, then a row per person)
and Gitea's stored card per subject that comes back to the top.

  notification_events   one row per thing that happened. `source_key` is unique, so recording
                        the same thing twice (a replay, a retry, two tabs asking at once) is a
                        no-op: record() is idempotent on it.
  notifications         one row per (event, person): its level, read at, emailed at. Its id only
                        grows, and "seen" is up to one of those ids, never a time, because an
                        event found late can be older than items already seen and must still
                        count as new.
  notification_cards    one card per (person, subject). A Project's subject is its Project key
                        (project_facts), so all news on one Project is one card. A new event on
                        the card marks it unseen and unread, clears a dismiss, and brings it to
                        the top; the card keeps its unread count ("and N more") and the highest
                        unread level.
  notification_sources  each source's cursor and health, and the first-run baseline.
  notification_roles,   the role lists and the Foreman directory (#978: foremen, save_foreman,
  notification_foremen  delete_foreman), both edited from the Notification Sending page.

THE BADGE is the number of cards with something Urgent or Normal unread that the person has not
yet seen. Info is listed and never counted.

URGENT (#971): a card holding an unread Urgent row is pinned above every other card. Its POP-UP
CANDIDATES are the person's cards with an Urgent row they have neither read nor seen, newest first.
Closing a pop-up marks that ONE card seen (mark_card_seen); opening it marks it read.

THE URGENT EMAIL (#976, decision 2 on #967): each Urgent row carries when it is due an email
(email_due_at) and when it was emailed (emailed_at). Due EMAIL_AFTER (15 minutes) after the bell got
it, or at 7 AM Central when that falls in quiet hours (project_facts.after_quiet_hours); none at all
for a person the portal already emailed about the same moment (the event's `emailed` list) and none
for the first run's baseline. bell_email sends what is due while the row is still unread, once.
TWO RULES ARE TIMED DIFFERENTLY (#977, the rule's `email`, notification_routing): a "night" rule
(ACH refused, a signed contract not built) is due at once in quiet hours (decision 9: nobody is
watching the bell to read it first) and 15 minutes unread in the day, never held; a "system" rule
(a System alert) is due at once, day or night, and bell_email sends it through the tool's own email
path.
A RECIPIENT WITH NO SIGN-IN (the event's `email_only` list: an Urgent recipient with no account at
all, bell._email_only) gets a row due at once (quiet hours still hold it) and NO card, so nothing of
theirs is ever on a bell; the row is the email's ledger, closed once the email has gone or been
dropped, and by retention when it never could go.

A MISSING TABLE IS "BELL NOT SET UP" (NotSetUp), never a crash: the DDL is applied by hand to two
databases (backend/ops/notifications.sql), so for a while one of them may not have it.

Reached through the tool's service-role connection only. Logs carry fixed text and counts, never a
person's email or a card's text.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import notification_routing as routing
import project_facts
from supabase_client import get_client, table_missing

log = logging.getLogger("proposal_tool.notification_store")

EVENTS = "notification_events"
ROWS = "notifications"
CARDS = "notification_cards"
SOURCES = "notification_sources"
ROLES = "notification_roles"
FOREMEN = "notification_foremen"
TABLES = (EVENTS, ROWS, CARDS, SOURCES, ROLES, FOREMEN)

URGENT, NORMAL, INFO = "urgent", "normal", "info"
LEVELS = (INFO, NORMAL, URGENT)                    # lowest first
_RANK = {lvl: i for i, lvl in enumerate(LEVELS)}
COUNTED = (URGENT, NORMAL)                         # what the badge counts

CARD_CONFLICT = "person_email,subject_kind,subject_key"
# Every card column, so each row of one batched upsert carries the same keys (PostgREST refuses a
# batch whose objects differ).
CARD_COLUMNS = ("person_email", "subject_kind", "subject_key", "newest_event_id", "newest_row_id",
                "counted_row_id", "unread_count", "level", "last_changed_at", "seen_up_to",
                "read_at", "dismissed_at", "pinned")
_CHUNK = 100                                       # ids per `in` filter, to keep URLs short
EMAIL_AFTER = timedelta(minutes=15)                # decision 2: unread this long, then an email
# A no-sign-in ledger row still unsent this long after the bell got it can never be sent (a whole
# weekend of quiet hours plus bell_email.STALE_AFTER is under 72 hours): retention closes it.
EMAIL_LEDGER_AFTER = timedelta(days=3)
_WRITE_CHUNK = 500                                 # rows per insert or upsert
_FEED_LIMIT = 200                                  # cards one feed read returns

# One app process serves the tool (uvicorn --workers 1), so one lock makes "is this event already
# recorded" and "record it" a single step for every request in it; the unique source key is the
# backstop. Every write to a card takes it too: recording reads a person's card and writes the whole
# row back, so a seen, read or dismiss landing in between would be undone. Re-entrant, because
# dismiss marks read.
_LOCK = threading.RLock()


class NotSetUp(Exception):
    """A bell table is not on this database yet (backend/ops/notifications.sql not applied)."""


# ── small helpers ─────────────────────────────────────────────────────────
def _run(query):
    """Execute, turning "that table does not exist" into NotSetUp. Any other failure is raised as
    it is: a timeout is a database that HAS the table and failed to answer."""
    try:
        return query.execute()
    except Exception as exc:  # noqa: BLE001 - re-raised, only the missing-table case is renamed
        if table_missing(exc):
            raise NotSetUp() from exc
        raise


def _email(value: Any) -> str:
    return value.strip().lower() if isinstance(value, str) else ""


def _iso(when: datetime) -> str:
    return when.isoformat()


def _when(stamp: Any) -> Optional[datetime]:
    """A stored stamp as a real moment (Central), compared as a time and never as text."""
    return project_facts.to_central(stamp) if isinstance(stamp, str) else None


def _higher(a: Optional[str], b: Optional[str]) -> Optional[str]:
    if a is None:
        return b
    if b is None:
        return a
    return a if _RANK.get(a, 0) >= _RANK.get(b, 0) else b


def _chunks(values: Sequence[Any], size: int = _CHUNK) -> Iterable[List[Any]]:
    values = list(values)
    for i in range(0, len(values), size):
        yield values[i:i + size]


def _insert(sb, table: str, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Insert in batches (the first run records every item that exists, for every person), and
    answer the rows as written, ids included."""
    made: List[Dict[str, Any]] = []
    for part in _chunks(rows, _WRITE_CHUNK):
        made.extend(_run(sb.table(table).insert(part)).data or [])
    return made


def card_id(subject_kind: str, subject_key: str) -> str:
    """The id a card has in the feed and in the read and dismiss actions."""
    return "%s|%s" % (subject_kind, subject_key)


def split_card_id(value: Any) -> Optional[Tuple[str, str]]:
    if not isinstance(value, str) or "|" not in value:
        return None
    kind, key = value.split("|", 1)
    return (kind, key) if kind and key else None


# ── record ────────────────────────────────────────────────────────────────
def _event_row(ev: Mapping[str, Any], now_iso: str) -> Dict[str, Any]:
    level = ev.get("level") if ev.get("level") in _RANK else INFO
    return {
        "type": str(ev.get("type") or "item"),
        "level": level,
        "subject_kind": str(ev["subject_kind"]),
        "subject_key": str(ev["subject_key"]),
        "project_key": ev.get("project_key") or None,
        "proposal_id": ev.get("proposal_id") or None,
        "actor_kind": ev.get("actor_kind") if ev.get("actor_kind") in ("customer", "staff", "system")
        else "system",
        "actor_email": _email(ev.get("actor_email")) or None,
        "occurred_at": ev.get("occurred_at") or now_iso,
        "detected_at": now_iso,
        "source": str(ev.get("source") or "unknown"),
        "source_key": str(ev["source_key"]),
        "data": dict(ev.get("data") or {}),
        "is_test": bool(ev.get("is_test")),
    }


def _recipients(ev: Mapping[str, Any], everyone: List[str]) -> List[Tuple[str, str]]:
    """Who one event goes to, and at what level: its own `to` list [(person, level)] when routing
    gave it one (#970), else everyone in `people` at the event's level."""
    level = ev.get("level") if ev.get("level") in _RANK else INFO
    if "to" in ev:
        out, seen = [], set()
        for pair in ev.get("to") or ():
            person, lvl = _email(pair[0]), pair[1] if pair[1] in _RANK else level
            if person and person not in seen:
                seen.add(person)
                out.append((person, lvl))
        return out
    return [(p, level) for p in everyone]


def record(events: Iterable[Mapping[str, Any]], people: Iterable[str] = (), *, seen: bool = False,
           now: Optional[datetime] = None) -> int:
    """Record each event once and give it to its people, updating each person's card for its
    subject. An event carries its own recipients as `to`: [(person, level)], routing's answer
    (notification_routing); an event without one goes to every one of `people`. An event whose
    source key is already recorded is skipped, whoever asks and however often. `seen` records the
    new rows as already seen (the first-run baseline: what exists at launch must not arrive as a
    flood of new items). Answers how many events were new. Raises NotSetUp when a table is
    missing."""
    now = now or project_facts.now_utc()
    now_iso = _iso(now)
    who = sorted({e for e in (_email(p) for p in people) if e})
    wanted: Dict[str, Mapping[str, Any]] = {}
    for ev in events:
        key = str(ev.get("source_key") or "")
        if key and ev.get("subject_kind") and ev.get("subject_key") and key not in wanted:
            wanted[key] = ev
    if not wanted:
        return 0
    sb = get_client()
    with _LOCK:
        known = _known(sb, list(wanted))
        fresh = [ev for key, ev in wanted.items() if key not in known]
        if not fresh:
            return 0
        # Oldest first, so within one batch the newest thing gets the highest row id and ends up
        # as its card's newest line.
        fresh.sort(key=lambda ev: (_when(ev.get("occurred_at")) or now))
        made = _insert(sb, EVENTS, [_event_row(ev, now_iso) for ev in fresh])
        by_key = {str(r.get("source_key")): r for r in made}
        events_in_order = [by_key[str(ev["source_key"])] for ev in fresh
                           if str(ev["source_key"]) in by_key]
        to = {str(ev["source_key"]): _recipients(ev, who) for ev in fresh}
        # A person with no sign-in is given a row too (#976): an Urgent event only for them is
        # still emailed, though nobody's bell shows it.
        if events_in_order and (any(to.values()) or any(
                _people_in(ev, "email_only") for ev in events_in_order)):
            _give(sb, events_in_order, to, seen=seen, now_iso=now_iso)
    log.info("notification store: %d new event(s)", len(events_in_order))
    return len(events_in_order)


def _known(sb, keys: List[str]) -> set:
    known = set()
    for part in _chunks(keys):
        res = _run(sb.table(EVENTS).select("source_key").in_("source_key", part))
        known.update(str(r.get("source_key")) for r in (res.data or []))
    return known


def known_keys(keys: Iterable[Any]) -> set:
    """Which of these source keys are already recorded: a caller with work to do before it can
    record an event (reading one Project on its own) does it only for the new ones. Raises
    NotSetUp."""
    wanted = [k for k in dict.fromkeys(str(k or "") for k in keys) if k]
    if not wanted:
        return set()
    return _known(get_client(), wanted)


def _people_in(ev: Mapping[str, Any], key: str) -> List[str]:
    found = (ev.get("data") or {}).get(key)
    return [e for e in (_email(x) for x in found or ()) if e] if isinstance(found, list) else []


def email_due(level: str, now: datetime, way: str = "") -> Optional[datetime]:
    """When an Urgent row is due its email: EMAIL_AFTER after the bell got it, held to 7 AM Central
    by quiet hours. A "night" rule is due at once in quiet hours and never held, a "system" rule is
    due at once (#977). None for any other level."""
    if level != URGENT:
        return None
    if way == "system":
        return now
    if way == "night":
        return now if project_facts.in_quiet_hours(now) else now + EMAIL_AFTER
    return project_facts.after_quiet_hours(now + EMAIL_AFTER)


def _way(ev: Mapping[str, Any]) -> str:
    """How one recorded event's Urgent email goes, from its rule."""
    return routing.email_way(str((ev.get("data") or {}).get("rule") or ev.get("type") or ""))


def _due_iso(when: Optional[datetime]) -> Optional[str]:
    return when.astimezone(timezone.utc).isoformat() if when else None


def _give(sb, events: List[Dict[str, Any]], to: Mapping[str, List[Tuple[str, str]]], *,
          seen: bool, now_iso: str) -> None:
    now = _when(now_iso) or project_facts.now_utc()
    rows: List[Dict[str, Any]] = []
    for ev in events:
        emailed = set(_people_in(ev, "emailed"))
        pairs = list(to.get(str(ev["source_key"]), ()))
        given = {p for p, _ in pairs}
        way = _way(ev)
        for p, lvl in pairs:
            due = None if seen or p in emailed else email_due(lvl, now, way)
            rows.append({"event_id": ev["id"], "person_email": p, "level": lvl,
                         "subject_kind": ev["subject_kind"], "subject_key": ev["subject_key"],
                         "email_due_at": _due_iso(due), "created_at": now_iso})
        if seen or ev.get("level") != URGENT:
            continue
        for p in _people_in(ev, "email_only"):
            if p in emailed or p in given:
                continue
            rows.append({"event_id": ev["id"], "person_email": p, "level": URGENT,
                         "subject_kind": ev["subject_kind"], "subject_key": ev["subject_key"],
                         "email_due_at": _due_iso(now if way in ("system", "night")
                                                  else project_facts.after_quiet_hours(now)),
                         "created_at": now_iso})
    if not rows:
        return
    email_only = {(ev["id"], p) for ev in events for p in _people_in(ev, "email_only")}
    people = {r["person_email"] for r in rows}
    made = _insert(sb, ROWS, rows)
    # A person with no sign-in has no card: their row is only the email's ledger.
    made = [r for r in made if (r.get("event_id"), r.get("person_email")) not in email_only]
    made.sort(key=lambda r: int(r.get("id") or 0))
    # The cards these rows touch, read once.
    subjects = {(ev["subject_kind"], ev["subject_key"]) for ev in events}
    cards: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for part in _chunks(sorted({key for _, key in subjects})):
        res = _run(sb.table(CARDS).select("*").in_("subject_key", part))
        for c in res.data or []:
            k = (c.get("person_email"), c.get("subject_kind"), c.get("subject_key"))
            if (k[1], k[2]) in subjects and k[0] in people:
                cards[k] = dict(c)
    event_of = {ev["id"]: ev for ev in events}
    touched: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for row in made:
        ev = event_of.get(row.get("event_id"))
        if ev is None:
            continue
        k = (row["person_email"], row["subject_kind"], row["subject_key"])
        card = cards.get(k) or {"person_email": k[0], "subject_kind": k[1], "subject_key": k[2],
                                "newest_row_id": 0, "counted_row_id": 0, "unread_count": 0,
                                "level": None, "seen_up_to": 0}
        unread_before = int(card.get("unread_count") or 0)
        card["newest_event_id"] = ev["id"]
        card["newest_row_id"] = row["id"]
        if row["level"] in COUNTED:
            card["counted_row_id"] = row["id"]
        card["unread_count"] = unread_before + 1
        card["level"] = _higher(card.get("level") if unread_before else None, row["level"])
        card["pinned"] = card["level"] == URGENT
        card["last_changed_at"] = now_iso
        card["read_at"] = None
        card["dismissed_at"] = None
        if seen:
            card["seen_up_to"] = max(int(card.get("seen_up_to") or 0), int(row["id"]))
        cards[k] = card
        touched[k] = card
    rows_out = [{col: card.get(col) for col in CARD_COLUMNS} for card in touched.values()]
    for part in _chunks(rows_out, _WRITE_CHUNK):
        _run(sb.table(CARDS).upsert(part, on_conflict=CARD_CONFLICT))


# ── read ──────────────────────────────────────────────────────────────────
def _is_unseen(card: Mapping[str, Any]) -> bool:
    return int(card.get("counted_row_id") or 0) > int(card.get("seen_up_to") or 0)


def _counts(card: Mapping[str, Any]) -> bool:
    """Does this card count in the badge: something Urgent or Normal unread and not yet seen."""
    return (not card.get("dismissed_at") and int(card.get("unread_count") or 0) > 0
            and card.get("level") in COUNTED and _is_unseen(card))


def _group(occurred: Optional[datetime], today) -> str:
    if occurred is None:
        return "earlier"
    days = (today - occurred.date()).days
    return "today" if days <= 0 else "yesterday" if days == 1 else "earlier"


def _time_label(occurred: Optional[datetime], group: str) -> str:
    """When it really happened, in Central: "2:14 PM" today, "Yesterday 2:14 PM", else "Dec 12"."""
    if occurred is None:
        return ""
    clock = occurred.strftime("%I:%M %p").lstrip("0")
    if group == "today":
        return clock
    if group == "yesterday":
        return "Yesterday " + clock
    return "%s %d" % (occurred.strftime("%b"), occurred.day)


def _person_cards(sb, person: str) -> List[Dict[str, Any]]:
    res = _run(sb.table(CARDS).select("*").eq("person_email", person)
               .order("last_changed_at", desc=True).limit(1000))
    return [dict(c) for c in (res.data or [])]


def badge(person: str) -> int:
    """The person's badge on its own (after an action). Raises NotSetUp."""
    return sum(1 for c in _person_cards(get_client(), _email(person)) if _counts(c))


def feed(person: str, now: Optional[datetime] = None) -> Dict[str, Any]:
    """One person's cards, newest news first, with their badge. Order: unread Urgent (pinned),
    then unread, then read; within each, by when the card last changed, so an event found late
    still comes to the top as new while its line shows when it really happened. Dismissed cards
    are left out until something new happens on them. Raises NotSetUp."""
    person = _email(person)
    today = project_facts.biz_today(now)
    sb = get_client()
    cards = [c for c in _person_cards(sb, person) if not c.get("dismissed_at")]
    ids = sorted({int(c["newest_event_id"]) for c in cards if c.get("newest_event_id")})
    events: Dict[int, Dict[str, Any]] = {}
    for part in _chunks(ids):
        res = _run(sb.table(EVENTS).select("*").in_("id", part))
        for ev in res.data or []:
            events[int(ev["id"])] = ev

    def order(c):
        changed = _when(c.get("last_changed_at"))
        return (0 if c.get("pinned") and int(c.get("unread_count") or 0) else 1,
                0 if int(c.get("unread_count") or 0) else 1,
                -(changed.timestamp() if changed else 0.0),
                -int(c.get("newest_row_id") or 0))

    cards.sort(key=order)
    # Every card the badge counts is in the panel, even below a long pinned list: a count the
    # person cannot open, and that opening the panel never clears, is worse than a longer list.
    shown = cards[:_FEED_LIMIT] + [c for c in cards[_FEED_LIMIT:] if _counts(c)]
    out = [_card_out(c, events.get(int(c.get("newest_event_id") or 0)) or {}, today)
           for c in shown]
    popups = _popups(sb, person, cards)
    return {"cards": out, "badge": sum(1 for c in cards if _counts(c)),
            "urgent": sum(1 for c in cards if _is_pinned(c)),
            "popups": [cid for cid, _ in popups], "popup_rows": dict(popups)}


def _is_pinned(card: Mapping[str, Any]) -> bool:
    """An unread Urgent card: pinned above everything else, and red (#971)."""
    return (not card.get("dismissed_at") and bool(card.get("pinned"))
            and int(card.get("unread_count") or 0) > 0)


def _popups(sb, person: str, cards: List[Dict[str, Any]]) -> List[Tuple[str, int]]:
    """The pop-up candidates (#971): (card id, newest unseen Urgent row id) for each of this
    person's cards holding an Urgent row they have neither read nor seen, the newest Urgent row
    first. The page keys a Close on both, so a newer Urgent row on a closed card pops up again, and
    sends the row back so Close marks seen no further than what it showed. "Seen" is the card's own
    watermark, which Close moves for that one card (mark_card_seen) and opening the panel moves for
    every card it showed. Judged on the Urgent ROWS, not the card's newest line: a Normal line
    arriving on a card whose Urgent item was already closed is news for the badge, not a second
    pop-up.

    It runs on every check of every tab, so it reads only what it could offer: the pinned cards
    with any row past their seen mark, and only their rows past the lowest of those marks, newest
    first. Urgent rows already seen (the launch baseline, closed pop-ups) are never read again."""
    live = {(c.get("subject_kind"), c.get("subject_key")): c for c in cards
            if _is_pinned(c) and int(c.get("newest_row_id") or 0) > int(c.get("seen_up_to") or 0)}
    if not live:
        return []
    floor = min(int(c.get("seen_up_to") or 0) for c in live.values())
    newest: Dict[Tuple[Any, Any], int] = {}
    for part in _chunks(sorted({str(key) for _, key in live})):
        res = _run(sb.table(ROWS).select("id,subject_kind,subject_key").eq("person_email", person)
                   .eq("level", URGENT).is_("read_at", "null").gt("id", floor)
                   .in_("subject_key", part).order("id", desc=True).limit(1000))
        for r in res.data or []:
            k = (r.get("subject_kind"), r.get("subject_key"))
            card = live.get(k)
            rid = int(r.get("id") or 0)
            if card is not None and rid > int(card.get("seen_up_to") or 0):
                newest[k] = max(newest.get(k, 0), rid)
    order = sorted(newest.items(), key=lambda kv: -kv[1])
    return [(card_id(str(k[0]), str(k[1])), rid) for k, rid in order]


def _card_out(c: Mapping[str, Any], ev: Mapping[str, Any], today, *, more: Optional[int] = None,
              mine: bool = True, team_line: bool = False) -> Dict[str, Any]:
    """One card as the panel draws it. `c` is the person's own stored card, or {} for a card on
    All team that is not theirs (never unread, never counted: it is not their news). `team_line`:
    the event is not one this person was given, so it is told the way the team sees it ("Assigned
    to RJ", not "Assigned to you") when the event has such a line."""
    data = ev.get("data") or {}
    body = (team_line and data.get("team_body")) or data.get("body") or ""
    occurred = _when(ev.get("occurred_at"))
    group = _group(occurred, today)
    unread = int(c.get("unread_count") or 0)
    return {
        "id": card_id(ev.get("subject_kind") or c.get("subject_kind"),
                      ev.get("subject_key") or c.get("subject_key")),
        "subject_kind": ev.get("subject_kind") or c.get("subject_kind"),
        "kind": ev.get("type") or "",
        "event_id": ev.get("id"),
        "level": c.get("level") if unread else (ev.get("level") or INFO),
        "unread": unread > 0,
        "unseen": _is_unseen(c) and unread > 0,
        "pinned": bool(c.get("pinned")) and unread > 0,
        "more": max(unread - 1, 0) if more is None else more,
        "row_id": int(c.get("newest_row_id") or 0),
        "title": str(data.get("title") or ""),
        "body": str(body),
        "icon": str(data.get("icon") or "info"),
        "link": str(data.get("link") or ""),
        "is_test": bool(ev.get("is_test")),
        "occurred_at": ev.get("occurred_at"),
        "group": group,
        "time_label": _time_label(occurred, group),
        "mine": mine,
    }


_TEAM_WINDOW = 500                                 # the newest events All team looks through


def team_feed(person: str, may_see: Callable[[Mapping[str, Any]], bool],
              now: Optional[datetime] = None) -> Dict[str, Any]:
    """All team: the newest news on every subject whose page this person may open (`may_see`
    answers that for one event), one card per subject, newest change first. A card that is also
    on the person's own Bell shows their own read state; any other is listed and never unread. The
    badge is the person's own and nothing here changes it. Raises NotSetUp."""
    person = _email(person)
    today = project_facts.biz_today(now)
    sb = get_client()
    res = _run(sb.table(EVENTS).select("*").order("id", desc=True).limit(_TEAM_WINDOW))
    recent = sorted((dict(e) for e in (res.data or [])), key=lambda e: -int(e.get("id") or 0))
    recent = recent[:_TEAM_WINDOW]
    newest: Dict[Tuple[str, str], Dict[str, Any]] = {}
    count: Dict[Tuple[str, str], int] = {}
    for ev in recent:
        if not may_see(ev):
            continue
        k = (str(ev.get("subject_kind")), str(ev.get("subject_key")))
        newest.setdefault(k, ev)
        count[k] = count.get(k, 0) + 1
    own_all = _person_cards(sb, person)
    own = {(c.get("subject_kind"), c.get("subject_key")): c for c in own_all}
    out = []
    for k, ev in newest.items():          # newest first: `recent` is in id order, newest first
        card = own.get(k)
        if card is not None and int(card.get("newest_event_id") or 0) in (0, int(ev["id"])):
            out.append(_card_out(card, ev, today))
        else:
            # Not theirs, or theirs with newer team news on it than they were given: the team's
            # newest line, with their own card's read state when they have one.
            out.append(_card_out(card or {}, ev, today, more=count[k] - 1, mine=card is not None,
                                 team_line=True))
        if len(out) >= _FEED_LIMIT:
            break
    return {"cards": out, "badge": sum(1 for c in own_all if _counts(c))}


# ── actions ───────────────────────────────────────────────────────────────
def mark_seen(person: str, up_to: int) -> int:
    """Seen, up to the newest row id the panel actually showed. Never moves backwards, so a stale
    tab cannot make cards unseen again. Answers the new badge. Raises NotSetUp."""
    person = _email(person)
    sb = get_client()
    if person and int(up_to) > 0:
        with _LOCK:
            _run(sb.table(CARDS).update({"seen_up_to": int(up_to)})
                 .eq("person_email", person).lt("seen_up_to", int(up_to)))
    return badge(person)


def mark_card_seen(person: str, card: Optional[str], up_to: int = 0) -> bool:
    """Seen, for ONE card: what closing its pop-up does (#971). The card stays unread and pinned; it
    is no longer a pop-up candidate, in this tab or any other, and no longer counts in the badge
    until something new happens on it. A card id and never a global row watermark: seen up to this
    card's row would also mark every older card seen. `up_to` is the Urgent row the pop-up showed:
    seen goes no further, so a newer row recorded on the card while the pop-up was up (by anyone's
    check) still pops up (the mark-seen race, spec #967). 0 means up to the card's newest row.
    Answers whether the person has such a card. Raises NotSetUp."""
    person = _email(person)
    subject = split_card_id(card)
    if not person or not subject:
        return False
    kind, key = subject
    sb = get_client()
    with _LOCK:
        found = _run(sb.table(CARDS).select("newest_row_id,seen_up_to").eq("person_email", person)
                     .eq("subject_kind", kind).eq("subject_key", key)).data
        if not found:
            return False
        newest = int(found[0].get("newest_row_id") or 0)
        if int(up_to or 0) > 0:
            newest = min(newest, int(up_to))
        if newest > int(found[0].get("seen_up_to") or 0):
            _run(sb.table(CARDS).update({"seen_up_to": newest}).eq("person_email", person)
                 .eq("subject_kind", kind).eq("subject_key", key))
    return True


def _recount(sb, person: str, kind: str, key: str, now_iso: str) -> None:
    """Put a card's unread count, level and pin back in step with its unread rows."""
    res = _run(sb.table(ROWS).select("id,level").eq("person_email", person)
               .eq("subject_kind", kind).eq("subject_key", key).is_("read_at", "null"))
    left = res.data or []
    level = None
    for r in left:
        level = _higher(level, r.get("level"))
    patch = {"unread_count": len(left), "level": level, "pinned": level == URGENT}
    if not left:
        patch["read_at"] = now_iso
    _run(sb.table(CARDS).update(patch).eq("person_email", person)
         .eq("subject_kind", kind).eq("subject_key", key))


def mark_read(person: str, card: Optional[str] = None, event_id: Optional[int] = None,
              by: str = "person", now: Optional[datetime] = None) -> bool:
    """Mark one card (all its rows) or one event read, for this person only. Answers whether
    there was such a card or event of theirs. Raises NotSetUp."""
    with _LOCK:
        return _mark_read(_email(person), card, event_id, by, now)


def _mark_read(person: str, card: Optional[str], event_id: Optional[int], by: str,
               now: Optional[datetime]) -> bool:
    now_iso = _iso(now or project_facts.now_utc())
    stamp = {"read_at": now_iso, "read_by": by if by in ("person", "system") else "person"}
    sb = get_client()
    if card is not None:
        subject = split_card_id(card)
        if not subject:
            return False
        kind, key = subject
        found = _run(sb.table(CARDS).select("subject_key").eq("person_email", person)
                     .eq("subject_kind", kind).eq("subject_key", key)).data
        if not found:
            return False
        _run(sb.table(ROWS).update(stamp).eq("person_email", person).eq("subject_kind", kind)
             .eq("subject_key", key).is_("read_at", "null"))
        _recount(sb, person, kind, key, now_iso)
        return True
    if event_id is None:
        return False
    rows = _run(sb.table(ROWS).select("id,subject_kind,subject_key").eq("person_email", person)
                .eq("event_id", int(event_id))).data or []
    if not rows:
        return False
    row = rows[0]
    _run(sb.table(ROWS).update(stamp).eq("id", row["id"]).is_("read_at", "null"))
    _recount(sb, person, row["subject_kind"], row["subject_key"], now_iso)
    return True


def dismiss(person: str, card: str, now: Optional[datetime] = None) -> bool:
    """Take a card off this person's list (and read it) until something new happens on it."""
    person = _email(person)
    subject = split_card_id(card)
    if not subject:
        return False
    kind, key = subject
    with _LOCK:
        if not mark_read(person, card=card, now=now):
            return False
        _run(get_client().table(CARDS)
             .update({"dismissed_at": _iso(now or project_facts.now_utc())})
             .eq("person_email", person).eq("subject_kind", kind).eq("subject_key", key))
    return True


# ── source cursors ────────────────────────────────────────────────────────
def source(name: str) -> Optional[Dict[str, Any]]:
    """A source's saved row (cursor, baseline, health), or None before its first run."""
    res = _run(get_client().table(SOURCES).select("*").eq("source", name))
    return dict(res.data[0]) if res.data else None


def save_source(name: str, now: Optional[datetime] = None, **fields: Any) -> None:
    row = {"source": name, "updated_at": _iso(now or project_facts.now_utc())}
    row.update(fields)
    _run(get_client().table(SOURCES).upsert([row], on_conflict="source"))


# ── events whose fact has cleared ─────────────────────────────────────────
_PAGE = 1000          # rows per request: PostgREST (Supabase) answers at most 1,000 at a time


def _paged(build: Callable[[], Any]) -> List[Dict[str, Any]]:
    """Every row a query matches, a page at a time: `build` makes the query afresh (ordered, so
    the pages do not overlap), and the database's cap on one answer is no cap here."""
    out: List[Dict[str, Any]] = []
    start = 0
    while True:
        rows = _run(build().range(start, start + _PAGE - 1)).data or []
        out.extend(dict(r) for r in rows)
        if len(rows) < _PAGE:
            return out
        start += _PAGE


def open_events(source: str, types: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """The events of one source (of these types, when given) that somebody has still not read
    (#972: a bid date alert whose Proposal has since been sent, Lost, archived or marked Test is
    closed by the system). Reads the source's events first, a page at a time, then which of them
    still have an unread row: never the unread rows of every source, which only grow (seen is not
    read) and would pass the database's cap on one answer. Raises NotSetUp."""
    sb = get_client()
    types = sorted({str(t) for t in types if t})

    def events():
        q = (sb.table(EVENTS)
             .select("id,type,source,source_key,project_key,proposal_id,occurred_at,data")
             .eq("source", source))
        if types:
            q = q.in_("type", types)
        return q.order("id")
    found = [e for e in _paged(events) if e.get("source") == source
             and (not types or str(e.get("type")) in types)]
    unread = set()
    for part in _chunks(sorted({int(e["id"]) for e in found})):
        rows = _paged(lambda part=part: sb.table(ROWS).select("id,event_id")
                      .in_("event_id", part).is_("read_at", "null").order("id"))
        unread.update(int(r["event_id"]) for r in rows if r.get("event_id") is not None)
    return [e for e in found if int(e["id"]) in unread]


_EVENT_COLUMNS = "id,type,source,source_key,project_key,proposal_id,occurred_at,data"


def find_events(types: Iterable[str], *, source: Optional[str] = None,
                proposal_ids: Optional[Iterable[Any]] = None,
                project_keys: Optional[Iterable[Any]] = None,
                source_key: Optional[str] = None) -> List[Dict[str, Any]]:
    """Every event of these types, read or not (of one source, when given, and with one source_key,
    when given: #977's System alert), on these Proposals or these Project keys (#975: a Handled
    marker, a Customer question on one Project). An empty list of Proposals or Project keys finds
    nothing; neither given reads every event of the types.
    Raises NotSetUp."""
    sb = get_client()
    types = sorted({str(t) for t in types if t})
    if not types:
        return []
    column, values = ("proposal_id", proposal_ids) if proposal_ids is not None \
        else ("project_key", project_keys) if project_keys is not None else ("", None)
    wanted = None if values is None else sorted({str(v) for v in values if v})
    if wanted is not None and not wanted:
        return []

    def build(part=None):
        q = sb.table(EVENTS).select(_EVENT_COLUMNS).in_("type", types)
        if source:
            q = q.eq("source", source)
        if source_key:
            q = q.eq("source_key", source_key)
        if part is not None:
            q = q.in_(column, part)
        return q.order("id")
    if wanted is None:
        found = _paged(build)
    else:
        found = []
        for part in _chunks(wanted):
            found.extend(_paged(lambda part=part: build(part)))
    return [e for e in found if str(e.get("type")) in types
            and (not source or e.get("source") == source)
            and (wanted is None or str(e.get(column) or "") in wanted)]


def cards_holding(person: str, event_ids: Iterable[Any], *, unread_only: bool = False) -> set:
    """The card ids on this person's own Bell that hold a row of one of these events (an unread
    one, with `unread_only`): who may press Handled, and on which card (#975). Raises NotSetUp."""
    person = _email(person)
    ids = sorted({int(i) for i in event_ids if i is not None})
    if not person or not ids:
        return set()
    sb = get_client()
    out = set()
    for part in _chunks(ids):
        q = (sb.table(ROWS).select("id,event_id,subject_kind,subject_key")
             .eq("person_email", person).in_("event_id", part))
        if unread_only:
            q = q.is_("read_at", "null")
        for r in _run(q).data or []:
            if r.get("subject_kind") and r.get("subject_key"):
                out.add(card_id(str(r["subject_kind"]), str(r["subject_key"])))
    return out


def close_events(event_ids: Iterable[Any], now: Optional[datetime] = None) -> int:
    """Read, by the system, every unread row of these events: what the bell does when the fact
    behind them clears. Each card touched is put back in step (unread count, level, pin); a card
    left with nothing unread is read, not dismissed. Answers how many rows it closed. Raises
    NotSetUp."""
    ids = sorted({int(i) for i in event_ids if i is not None})
    if not ids:
        return 0
    now_iso = _iso(now or project_facts.now_utc())
    sb = get_client()
    closed = 0
    with _LOCK:
        touched = set()
        for part in _chunks(ids):
            rows = _run(sb.table(ROWS).select("id,person_email,subject_kind,subject_key")
                        .in_("event_id", part).is_("read_at", "null")).data or []
            for r in rows:
                touched.add((r["person_email"], r["subject_kind"], r["subject_key"]))
            closed += len(rows)
            if rows:
                _run(sb.table(ROWS).update({"read_at": now_iso, "read_by": "system"})
                     .in_("event_id", part).is_("read_at", "null"))
        for person, kind, key in sorted(touched):
            _recount(sb, person, kind, key, now_iso)
    return closed


# ── the Urgent email (#976) ───────────────────────────────────────────────
_DUE_LIMIT = 200                                   # rows one pass may email


def due_emails(now: datetime, limit: int = _DUE_LIMIT) -> List[Dict[str, Any]]:
    """The Urgent rows due their email now: unread, not yet emailed, their time come. Each comes
    with its `event` (the card's words, the rule, who the portal emailed, who has no sign-in).
    Oldest first. Raises NotSetUp."""
    sb = get_client()
    cut = _due_iso(now + timedelta(seconds=1))
    found = _run(sb.table(ROWS).select("id,event_id,person_email,level,email_due_at,created_at")
                 .eq("level", URGENT).is_("read_at", "null").is_("emailed_at", "null")
                 .lt("email_due_at", cut).order("id").limit(int(limit))).data or []
    rows = [dict(r) for r in found if r.get("email_due_at") and r.get("level") == URGENT
            and (_when(r.get("email_due_at")) or now) <= now]
    ids = sorted({int(r["event_id"]) for r in rows})
    events: Dict[int, Dict[str, Any]] = {}
    for part in _chunks(ids):
        for ev in _run(sb.table(EVENTS).select("*").in_("id", part)).data or []:
            events[int(ev["id"])] = dict(ev)
    out = []
    for r in rows:
        ev = events.get(int(r["event_id"]))
        if ev is not None:
            r["event"] = ev
            out.append(r)
    return out


def mark_emailed(row_ids: Iterable[Any], now: datetime, *, close: Iterable[Any] = ()) -> None:
    """These rows were emailed (once: never chosen again). `close`: the rows of people with no
    sign-in among them, read by the system now, since the email was all there was for them.
    Raises NotSetUp."""
    ids = sorted({int(i) for i in row_ids})
    shut = sorted({int(i) for i in close} & set(ids))
    sb = get_client()
    now_iso = _iso(now)
    for part in _chunks(ids):
        _run(sb.table(ROWS).update({"emailed_at": now_iso}).in_("id", part)
             .is_("emailed_at", "null"))
    for part in _chunks(shut):
        _run(sb.table(ROWS).update({"read_at": now_iso, "read_by": "system"}).in_("id", part)
             .is_("read_at", "null"))


def put_off_email(row_ids: Iterable[Any], until: datetime) -> None:
    """Try these rows' email again at `until` (the portal did not take it). Raises NotSetUp."""
    ids = sorted({int(i) for i in row_ids})
    sb = get_client()
    for part in _chunks(ids):
        _run(sb.table(ROWS).update({"email_due_at": _due_iso(until)}).in_("id", part)
             .is_("emailed_at", "null"))


def drop_email(row_ids: Iterable[Any], now: datetime, *, close: Iterable[Any] = ()) -> None:
    """No email for these rows after all (too late, or a person this server may not email). The
    card stays as it is; `close` (people with no sign-in) are read by the system, since nothing
    else will ever read them. Raises NotSetUp."""
    ids = sorted({int(i) for i in row_ids})
    shut = sorted({int(i) for i in close} & set(ids))
    sb = get_client()
    for part in _chunks(ids):
        _run(sb.table(ROWS).update({"email_due_at": None}).in_("id", part)
             .is_("emailed_at", "null"))
    now_iso = _iso(now)
    for part in _chunks(shut):
        _run(sb.table(ROWS).update({"read_at": now_iso, "read_by": "system"}).in_("id", part)
             .is_("read_at", "null"))


# ── retention (#974, decision 12 on #967) ──────────────────────────────────
KEEP_DAYS = 90


def retention(active: Iterable[str], now: Optional[datetime] = None,
              days: int = KEEP_DAYS, keep_sources: Iterable[str] = (),
              keep_keys: Iterable[str] = ()) -> Dict[str, int]:
    """The daily tidy-up, run by the notification worker once a Central day. In this order:

      1. Close (read, by the system) every unread row of a person who is no longer active staff
         (`active`: the active accounts' emails; an empty list closes nothing, because "nobody is
         active" is a failed read, never a fact). Unread Urgent rows are kept until read, but only
         for people who can read them: a departed estimator's rows would otherwise grow forever.
         A no-sign-in ledger row (#976) has no card to find it by, so an Urgent row of someone
         not active that is EMAIL_LEDGER_AFTER old is closed too.
      2. Delete every row read more than `days` ago.
      3. Delete every event detected more than `days` ago that has no unread row left (its read
         rows go with it). Not the events of `keep_sources`, nor those whose source key starts
         with one of `keep_keys`: a fact that can still hold (the Project scan's overdue bid date,
         a "Decide the other scopes" task still waiting) would be recorded again as news. Those
         are one per Project and fact. A card that pointed at a deleted event is pointed at its
         newest surviving line for that person, so an unread card is never left blank.
      4. Delete every card with nothing unread that has not changed in `days`.

    Answers what it did, by step. Raises NotSetUp."""
    now = now or project_facts.now_utc()
    now_iso = _iso(now)
    cutoff = _iso(now - timedelta(days=int(days)))
    keep = {e for e in (_email(p) for p in active) if e}
    sb = get_client()
    done = {"closed": 0, "rows": 0, "events": 0, "cards": 0}
    with _LOCK:
        if keep:
            people = {_email(c.get("person_email")) for c in _paged(
                lambda: sb.table(CARDS).select("person_email").gt("unread_count", 0)
                .order("person_email"))}
            for person in sorted(p for p in people if p and p not in keep):
                done["closed"] += len(_run(sb.table(ROWS).select("id").eq("person_email", person)
                                           .is_("read_at", "null")).data or [])
                _run(sb.table(ROWS).update({"read_at": now_iso, "read_by": "system"})
                     .eq("person_email", person).is_("read_at", "null"))
                _run(sb.table(CARDS).update({"unread_count": 0, "level": None, "pinned": False,
                                             "read_at": now_iso})
                     .eq("person_email", person).gt("unread_count", 0))
            # The ledger rows of people with no sign-in (#976) have no card to lead here. One
            # the email never took (switched off, no portal) is closed once it is too late to
            # send, or its event could never be deleted.
            late = _iso(now - EMAIL_LEDGER_AFTER)
            shut = [int(r["id"]) for r in _paged(
                lambda: sb.table(ROWS).select("id,person_email").eq("level", URGENT)
                .is_("read_at", "null").lt("created_at", late).order("id"))
                if _email(r.get("person_email")) not in keep]
            for part in _chunks(shut):
                _run(sb.table(ROWS).update({"read_at": now_iso, "read_by": "system"})
                     .in_("id", part).is_("read_at", "null"))
            done["closed"] += len(shut)
        res = _run(sb.table(ROWS).delete().lt("read_at", cutoff))
        done["rows"] = len(res.data or [])
        kept = {str(s) for s in keep_sources}
        prefixes = tuple(str(k) for k in keep_keys if k)
        old = [int(e["id"]) for e in _paged(
            lambda: sb.table(EVENTS).select("id,source,source_key").lt("detected_at", cutoff)
            .order("id"))
            if str(e.get("source") or "") not in kept
            and not (prefixes and str(e.get("source_key") or "").startswith(prefixes))]
        repoint = set()
        for part in _chunks(old):
            busy = {int(r["event_id"]) for r in (_run(
                sb.table(ROWS).select("event_id").in_("event_id", part)
                .is_("read_at", "null")).data or [])}
            gone = [i for i in part if i not in busy]
            if not gone:
                continue
            for c in _run(sb.table(CARDS).select("person_email,subject_kind,subject_key")
                          .in_("newest_event_id", gone)).data or []:
                repoint.add((c["person_email"], c["subject_kind"], c["subject_key"]))
            _run(sb.table(CARDS).update({"newest_event_id": None}).in_("newest_event_id", gone))
            _run(sb.table(ROWS).delete().in_("event_id", gone))
            res = _run(sb.table(EVENTS).delete().in_("id", gone))
            done["events"] += len(res.data or [])
        for person, kind, key in sorted(repoint):
            left = _run(sb.table(ROWS).select("id,event_id").eq("person_email", person)
                        .eq("subject_kind", kind).eq("subject_key", key)
                        .order("id", desc=True).limit(1)).data or []
            if left:
                _run(sb.table(CARDS).update({"newest_event_id": left[0]["event_id"],
                                             "newest_row_id": left[0]["id"]})
                     .eq("person_email", person).eq("subject_kind", kind).eq("subject_key", key))
        res = _run(sb.table(CARDS).delete().eq("unread_count", 0).lt("last_changed_at", cutoff))
        done["cards"] = len(res.data or [])
    log.info("notification store: retention closed %d row(s), deleted %d row(s), %d event(s), "
             "%d card(s)", done["closed"], done["rows"], done["events"], done["cards"])
    return done


# ── closing a Project's cards ─────────────────────────────────────────────
def close_proposal(proposal_id: str, now: Optional[datetime] = None) -> int:
    """A Proposal purged from the Trash: everybody's rows about it are read (by the system), and a
    card that was about that Proposal alone is dismissed. The trash already raised its item, so the
    purge itself is not news. A scope group's card stays, for its other Proposals. Answers how
    many cards it closed. Raises NotSetUp."""
    pid = str(proposal_id or "").strip()
    if not pid:
        return 0
    now_iso = _iso(now or project_facts.now_utc())
    sb = get_client()
    with _LOCK:
        evs = _run(sb.table(EVENTS).select("id,subject_kind,subject_key")
                   .eq("proposal_id", pid)).data or []
        ids = [int(e["id"]) for e in evs]
        touched = set()
        for part in _chunks(ids):
            rows = _run(sb.table(ROWS).select("id,person_email,subject_kind,subject_key")
                        .in_("event_id", part).is_("read_at", "null")).data or []
            for r in rows:
                touched.add((r["person_email"], r["subject_kind"], r["subject_key"]))
            _run(sb.table(ROWS).update({"read_at": now_iso, "read_by": "system"})
                 .in_("event_id", part).is_("read_at", "null"))
        for person, kind, key in sorted(touched):
            _recount(sb, person, kind, key, now_iso)
        own = {(e["subject_kind"], e["subject_key"]) for e in evs
               if e.get("subject_key") in ("proposal:" + pid, pid)}
        closed = 0
        for kind, key in sorted(own):
            res = _run(sb.table(CARDS).update({"dismissed_at": now_iso})
                       .eq("subject_kind", kind).eq("subject_key", key))
            closed += len(res.data or [])
    return closed


# ── the role lists ────────────────────────────────────────────────────────
def roles() -> Dict[str, List[str]]:
    """{role: [email, ...]} for every role list (notification_roles), each sorted. Raises
    NotSetUp."""
    res = _run(get_client().table(ROLES).select("role,email"))
    out: Dict[str, List[str]] = {}
    for r in res.data or []:
        email = _email(r.get("email"))
        if email:
            out.setdefault(str(r.get("role")), []).append(email)
    return {k: sorted(set(v)) for k, v in out.items()}


def _role_people(sb, role: str) -> List[str]:
    res = _run(sb.table(ROLES).select("email").eq("role", role))
    return sorted({e for e in (_email(r.get("email")) for r in res.data or []) if e})


def _apply_role(sb, role: str, have: Iterable[str], want: Iterable[str]) -> List[str]:
    """Move one role list from `have` to `want`: the new people go in FIRST, then only the ones
    taken off come out, so a write that fails halfway leaves the list as it was or longer, never
    empty (an empty Billing list means approvals reach no Billing person)."""
    have, want = set(have), sorted(set(want))
    new = [e for e in want if e not in have]
    if new:
        _insert(sb, ROLES, [{"role": role, "email": e} for e in new])
    gone = sorted(have - set(want))
    if gone:
        _run(sb.table(ROLES).delete().eq("role", role).in_("email", gone))
    return want


def set_role(role: str, emails: Iterable[str]) -> List[str]:
    """Replace one role list with `emails`. Answers the list as saved. Raises NotSetUp."""
    people = {e for e in (_email(x) for x in emails) if e}
    sb = get_client()
    with _LOCK:
        return _apply_role(sb, role, _role_people(sb, role), people)


def change_role(role: str, *, add: Iterable[str] = (), remove: Iterable[str] = (),
                most: Optional[int] = None, full: type = ValueError) -> List[str]:
    """Put `add` on one role list and take `remove` off it, against the list as stored (two tabs
    saving at once keep both changes). Raises `full` when the list would hold more than `most`.
    Answers the list as saved. Raises NotSetUp."""
    plus = {e for e in (_email(x) for x in add) if e}
    minus = {e for e in (_email(x) for x in remove) if e}
    sb = get_client()
    with _LOCK:
        have = _role_people(sb, role)
        want = (set(have) | plus) - minus
        if most is not None and len(want) > most:
            raise full("a role list holds at most %d people" % most)
        return _apply_role(sb, role, have, want)

# ── the Foreman directory (#978) ──────────────────────────────────────────
def foremen() -> List[Dict[str, Any]]:
    """Every Foreman in the directory: {name, email, other_spellings, has_sign_in}, by name. Raises
    NotSetUp."""
    res = _run(get_client().table(FOREMEN).select("name,email,other_spellings,has_sign_in"))
    out = []
    for r in res.data or []:
        name = str(r.get("name") or "").strip()
        if not name:
            continue
        out.append({"name": name, "email": _email(r.get("email")),
                    "has_sign_in": bool(r.get("has_sign_in")),
                    "other_spellings": [str(x) for x in (r.get("other_spellings") or [])
                                        if isinstance(x, str) and x.strip()]})
    return sorted(out, key=lambda f: f["name"].lower())


def save_foreman(entry: Mapping[str, Any], *, replaces: Iterable[str] = (),
                 now: Optional[datetime] = None) -> Dict[str, Any]:
    """Put one Foreman in the directory, keyed on the name as written on the calendar bar.
    `replaces`: other stored names that are the same Foreman (the same name in another case or
    spacing), taken out once this one is saved. Answers the entry as saved. Raises NotSetUp."""
    row = {"name": str(entry["name"]), "email": _email(entry.get("email")) or None,
           "other_spellings": list(entry.get("other_spellings") or []),
           "has_sign_in": bool(entry.get("has_sign_in")),
           "updated_at": _iso(now or project_facts.now_utc())}
    sb = get_client()
    with _LOCK:
        _run(sb.table(FOREMEN).upsert([row], on_conflict="name"))
        gone = sorted({str(n) for n in replaces if n and str(n) != row["name"]})
        if gone:
            _run(sb.table(FOREMEN).delete().in_("name", gone))
    return {"name": row["name"], "email": row["email"] or "",
            "other_spellings": row["other_spellings"], "has_sign_in": row["has_sign_in"]}


def delete_foreman(name: str) -> bool:
    """Take one Foreman out of the directory. Answers whether there was one. Raises NotSetUp."""
    with _LOCK:
        res = _run(get_client().table(FOREMEN).delete().eq("name", str(name)))
    return bool(res.data)
