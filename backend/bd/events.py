"""The audit log, which is also the contact timeline's "event" items.

    from bd.events import log_event
    log_event(conn, "confirmed", actor=user, contact_id=8)
    log_event(conn, "owner_changed", actor=user, contact_id=8, detail="Now Greg")
    log_event(conn, "frequency_changed", user, 2, {"from": 4, "to": 6}, detail="4 a year to 6 a year")

`kind` is the timeline's event.action. The contract's words (docs/bd/api-contract.md, labelled by
the page's VERB map): created, confirmed, unconfirmed, duplicate_cleared, owner_changed,
frequency_changed, merged, archived, restored, added_from_quote, email_drafted (a follow-up email
saved in the person's Gmail drafts: never an interaction, never a touch), email_found and phone_found
(#999: a person pressed Use this email / Use this phone on a Find email found detail; "data" holds the
value, its source_url and whether it was found on that page, and the timeline shows the page),
contact_made_primary and contact_primary_removed (#1015: "Made a primary contact", "No longer a primary
contact"), and the Unconfirmed value lines (#1066, spec #1064): email_search_filled / phone_search_filled (the
Nightly search put a value into the field, no person), email_checked / phone_checked (a person pressed Confirmed)
and email_wrong / phone_wrong (a person pressed Wrong, remove), each carrying the page the same way, and
no_answer_email_drafted (#990: a No-answer email saved in its owner's Gmail drafts, "No-answer email drafted":
never an interaction, never a touch, never pace; "data" holds the no_answer_emails row, the try that reached the
count and Gmail's draft id), and the Custom cadence lines (#1107, bd/return_weeks.py): return_week_set,
return_week_changed, return_week_cleared and return_week_dropped (the Friday batch could not give the company
its return row: no actor), each with a `detail` sentence and "data" {company_id, owner_id, week_start}. None of them
is "confirmed" or "unconfirmed", which are about the contact ("still the right person?"). Other kinds
(settings_changed, user_added, interaction_deleted, ...) are fine for audit rows without a contact; the timeline
shows only rows with a contact_id, and never AUDIT_ONLY_KINDS.

`actor` is a users row (dict with "id"), a user id, or None (the system). `data` is any
JSON-serialisable dict. Runs inside the caller's transaction: nothing is logged if it rolls back.
Returns the new event id. Ported from BD's events.py (#807) unchanged.
"""
from __future__ import annotations

import json
from typing import Any

TIMELINE_KINDS = ("created", "confirmed", "unconfirmed", "duplicate_cleared", "owner_changed",
                  "frequency_changed", "merged", "archived", "restored", "added_from_quote", "email_drafted",
                  "email_found", "phone_found", "contact_made_primary", "contact_primary_removed",
                  "email_search_filled", "phone_search_filled", "email_checked", "phone_checked", "email_wrong",
                  "phone_wrong", "no_answer_email_drafted", "return_week_set", "return_week_changed",
                  "return_week_cleared", "return_week_dropped")
# Rows with a contact_id that stay in the audit log and off the timeline: the old person star's (#861,
# before Primary contacts replaced it, #1015).
AUDIT_ONLY_KINDS = ("contact_starred", "contact_unstarred")
# A found detail a person used (Find email, #999): the timeline's event carries its source_url and found.
FOUND_ON_THE_WEB = ("email_found", "phone_found")
# Every line about a found detail (#999, #1066): the timeline adds its page and whether it was found there.
CARRIES_A_PAGE = FOUND_ON_THE_WEB + ("email_search_filled", "phone_search_filled", "email_checked", "phone_checked",
                                     "email_wrong", "phone_wrong")


def actor_id(actor: Any) -> Any:
    """The users id of `actor` (a users row, a bare id, or None for the system). interactions_service
    reads an interaction's user_id with it too."""
    if actor is None:
        return None
    if isinstance(actor, dict):
        return actor.get("id")
    return int(actor)


def log_event(conn: Any, kind: str, actor: Any = None, contact_id: int | None = None, data: dict | None = None, *,
              detail: str | None = None, at: Any = None) -> int:
    if not kind or not isinstance(kind, str):
        raise ValueError("an event needs a kind")
    payload = dict(data or {})
    if detail is None and isinstance(payload.get("detail"), str):
        detail = payload["detail"]
    if at is None:
        row = conn.execute(
            "insert into events (kind, actor_id, contact_id, detail, data)"
            " values (%s, %s, %s, %s, %s::jsonb) returning id",
            (kind, actor_id(actor), contact_id, detail, json.dumps(payload, default=str))).fetchone()
    else:
        row = conn.execute(
            "insert into events (kind, actor_id, contact_id, detail, data, at)"
            " values (%s, %s, %s, %s, %s::jsonb, %s) returning id",
            (kind, actor_id(actor), contact_id, detail, json.dumps(payload, default=str), at)).fetchone()
    return row["id"] if isinstance(row, dict) else row[0]
