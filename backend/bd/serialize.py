"""Database rows -> the contract's JSON objects (docs/bd/api-contract.md "Core objects"). EVERY router
builds its answers with these, so a field name, a type or a null-vs-missing can only be wrong in
one place.

Rows are dicts (db.connect() uses dict_row). Each function documents the columns it reads; the
*_SELECT constants are SQL that produces exactly those columns, to be extended with a WHERE /
ORDER BY by the caller (values always as parameters):

    rows = conn.execute(INTERACTION_SELECT + " where i.contact_id = %s order by i.occurred_at desc", (cid,))
    items = [interaction(r) for r in rows]

Objects and the functions that make them:
    UserRef            user_ref(id, name)            {"id", "name"}  (id may be None: a workbook co-owner)
    User               user(row)                     users row
    (users list item)  user_compact(row)             {"id", "name", "role"}  GET /api/users
    Company            company(row)                  COMPANY_SELECT row
    {id, name}         company_ref(id, name)
    Contact            contact(row)                  contacts_summary row ("select * from contacts_summary")
    ContactCompact     contact_compact(row)          contacts_summary row
    (contact ref)      contact_ref(row)              {"id", "name", "company": {id, name}}
    (dup match)        duplicate_match(row, reason)  {"contact_id","name","company","city","reason"}
    Account            account(row, category, ...)   one Contacts-page tab row (bd/routers/accounts.py)
    AccountPerson      account_person(row)           contacts_summary row
    (Done tab line)    done_account(...)             a Done tab line (#1020, bd/done_tab.py)
    (company move)     account_move(...)             what POST /api/bd/contacts/accounts/{id}/move answers
    Interaction        interaction(row, viewer)      INTERACTION_SELECT row (+ the signed-in user, #1096)
    (call check)       call_check(row, viewer)       INTERACTION_SELECT row: a Recorded call's check, or None
    TaskBatch          task_batch(row)               BATCH_SELECT row
    Task               task(row, contact)            tasks row + an already-serialised ContactCompact
    WeekRow            week_row(...)                 one company row of This Week (#828)
    WeekRowPerson      week_row_person(row, ...)     contacts_summary row: one person on a company row
    Recommendation     recommendation(row)           RECOMMENDATION_SELECT row
    FollowupDraft      followup_draft(row)           followup_drafts row
    PotentialContact   potential_contact(person)     bd/potential_contacts.py's person dict
    Import             import_record(row)            IMPORT_SELECT row
    (unmatched call)   unmatched_call(row)           UNMATCHED_SELECT row
    RecorderKey        recorder_key(row)             recorder.key_rows row (never the key or its hash)
    CallIntent         call_intent(row)              CALL_INTENT_SELECT row
    Settings           appsettings.load(conn)        (already the contract's object)

Fetch helpers: fetch_contact(conn, id), fetch_contacts(conn, where, params, order, limit),
fetch_interaction(conn, id), fetch_tasks(conn, where, params, order, limit), fetch_company(conn, id).
A list fetch takes its filter as psycopg's sql.Composable written in code (values in `params`), its
order as a KEY from CONTACT_ORDERS / TASK_ORDERS and at most MAX_LIMIT rows, so nothing a request
sends can become SQL text.

Timestamps go out as ISO 8601 in Central with that moment's offset ("2026-10-30T16:00:00-05:00");
dates as "YYYY-MM-DD"; money (numeric) as a float.

One deliberate quirk, copied from the mock: a Contact carries `archived_at` ONLY when it is
archived (mock-data.js contacts have no such key; the mock adds it on archive).
"""
from __future__ import annotations

import datetime as _dt
import decimal
from collections.abc import Mapping
from typing import Any

from .auth import may_change_entry
from .call_check import redo_state
from .bizdate import iso_date, to_iso_central
from .matching import filled_detail

ts = to_iso_central

# A database row (psycopg dict_row) or any mapping with the same keys.
Row = Mapping[str, Any]


def _num(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, decimal.Decimal):
        return float(v)
    return v


# ── people ───────────────────────────────────────────────────────────────────────────────────
def user_ref(user_id: Any, name: Any) -> dict | None:
    """UserRef, or None when there is nobody (no id and no name)."""
    if user_id is None and not name:
        return None
    return {"id": user_id, "name": name}


def user(row: Row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "email": row["email"],
        "role": row["role"],
        "active": bool(row["active"]),
        "last_seen_at": ts(row.get("last_seen_at")),
    }


def user_compact(row: Row) -> dict:
    return {"id": row["id"], "name": row["name"], "role": row["role"]}


# ── companies ────────────────────────────────────────────────────────────────────────────────
COMPANY_SELECT = (
    "select co.id, co.name, co.city, co.industry, co.created_at,"
    # Nobody counts at an Archived account (#1017): its people are archived with it.
    " (select count(*) from contacts c where c.company_id = co.id and co.archived_at is null)::integer"
    " as contact_count from companies co"
)


def company_ref(company_id: Any, name: Any) -> dict:
    return {"id": company_id, "name": name}


def company(row: Row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "city": row.get("city"),
        "industry": row.get("industry"),
        "created_at": ts(row.get("created_at")),
        "contact_count": int(row.get("contact_count") or 0),
    }


# ── contacts ─────────────────────────────────────────────────────────────────────────────────
# `primary` in the payloads (#1015, GLOSSARY.md "Primary contact") is the view's is_primary (migration 026,
# contacts.primary_at): a flag on the person, several per company, cleared when they move company.
#
# Unconfirmed email / Unconfirmed phone (#1066, spec #1064; GLOSSARY.md): the field holds the value of a Found
# detail the Nightly search filled in (found_details.status 'filled', migration 027). Worked out here, never
# stored on the contact: the email compared in lower case, the phone in E.164 (contacts.phone_e164), so any
# writer of a different value (Details, Use, the Workbook import, the Unmatched call attach) ends it on its
# own, and an empty field is never unconfirmed. The test is matching.filled_detail, the one every match reads
# (#1070), so the page never calls a value unconfirmed that a match treats as confirmed, or the other way.
# The lateral and Results waiting columns carry names of their own (ue_*, up_*, rw_*), so a WHERE or ORDER BY written against
# contacts_summary's columns never reads one of them by mistake.
_FILLED = ("select fd.id as {p}_id, fd.source_url as {p}_source_url, fd.found as {p}_found from found_details fd"
           " where {where} order by fd.id desc limit 1")
#
# Results waiting (#1104, spec #1102 S1; GLOSSARY.md "Results waiting"): the field is empty and the contact has a
# Found detail of that kind still shown (not used, not Not them, not filled), so the page says results are
# waiting to be picked instead of "None". Worked out here on every read, never stored, like the unconfirmed
# state; find_email.state reads the same SQL (results_waiting_sql), so the results box and the field agree.
# An empty field is null or only spaces; the phone is the text the person sees, not phone_e164.


def results_waiting_sql(c: str, kind: str) -> str:
    """SQL, true while contact `c`'s email (kind "email") or phone ("phone") is "results waiting". `c` is the
    alias of a contacts or contacts_summary row in the caller's query (a constant of the caller's own)."""
    return ("(nullif(btrim(" + c + "." + kind + "), '') is null and exists (select 1 from found_details fdw"
            " where fdw.contact_id = " + c + ".id and fdw.kind = '" + kind + "' and fdw.status = 'shown'"
            " and not fdw.moved))")


CONTACT_SELECT = ("select cs.*,"
                  " ue.ue_id, ue.ue_source_url, ue.ue_found, up.up_id, up.up_source_url, up.up_found,"
                  " " + results_waiting_sql("cs", "email") + " as rw_email,"
                  " " + results_waiting_sql("cs", "phone") + " as rw_phone"
                  " from contacts_summary cs"
                  " left join lateral (" + _FILLED.format(p="ue", where=filled_detail("fd", "cs", "email"))
                  + ") ue on true"
                  " left join lateral (" + _FILLED.format(p="up", where=filled_detail("fd", "cs", "phone"))
                  + ") up on true")


def unconfirmed(row: Row, kind: str) -> dict | None:
    """{"found_detail_id", "source_url", "found"} when the contact's email (kind "email") or phone ("phone") is
    unconfirmed (CONTACT_SELECT's ue_* / up_* columns), else None. `found` true: "Found on <page>"; false
    with a page: a guess from the company website's pattern; false with none: a guess from co-workers' emails."""
    p = "ue" if kind == "email" else "up"
    if row.get(p + "_id") is None:
        return None
    return {"found_detail_id": row[p + "_id"], "source_url": row.get(p + "_source_url"),
            "found": bool(row.get(p + "_found"))}


def _unconfirmed_pair(row: Row) -> dict:
    """The Unconfirmed marks and, beside them, the Results waiting flags (#1104): every contact shape has both.
    Results waiting is false with Find email's switch off: there is no results box then and Use is refused, so
    nothing can be picked (an Unconfirmed value still shows: Confirmed and Wrong, remove work with it off)."""
    from . import find_email    # here, not at the top: find_email imports this module
    on = find_email.enabled()
    return {"unconfirmed_email": unconfirmed(row, "email"), "unconfirmed_phone": unconfirmed(row, "phone"),
            "results_waiting_email": on and bool(row.get("rw_email")),
            "results_waiting_phone": on and bool(row.get("rw_phone"))}


def _co_owner(row: Row) -> dict | None:
    if row.get("co_owner_id") is None and not row.get("co_owner_name"):
        return None
    return user_ref(row.get("co_owner_id"), row.get("co_owner_name"))


def _duplicate_of(row: Row) -> dict | None:
    if row.get("duplicate_of") is None:
        return None
    return {
        "contact_id": row["duplicate_of"],
        "name": row.get("duplicate_name"),
        "company": row.get("duplicate_company"),
        "reason": row.get("duplicate_reason") or "Same company name",
    }


def contact(row: Row) -> dict:
    """The full Contact from a contacts_summary row. `frequency_per_year` is the view's derived one
    (BD: from the cadence; maintenance: stored); `cadence_override` / `_until` are the stored
    values, still shown after the override has lapsed (`cadence_source` says whether it applies)."""
    out = {
        "id": row["id"],
        "company": company_ref(row["company_id"], row["company_name"]),
        "name": row["name"],
        "title": row.get("title"),
        "email": row.get("email"),
        "phone": row.get("phone"),
        "phone_e164": row.get("phone_e164"),
        "city": row.get("city"),
        "industry": row.get("industry"),
        "lead_source": row.get("lead_source"),
        "stage": row.get("stage"),
        "category": row["category"],
        "owner": user_ref(row.get("owner_id"), row.get("owner_name")) if row.get("owner_id") is not None else None,
        "co_owner": _co_owner(row),
        "frequency_per_year": int(row["frequency_per_year"]),
        "cadence": row.get("cadence"),
        "cadence_source": row.get("cadence_source"),
        "cadence_override": row.get("cadence_override"),
        "cadence_override_until": iso_date(row.get("cadence_override_until")),
        "confirmed": bool(row["confirmed"]),
        "importance": int(row["importance"]),
        "next_step": row.get("next_step"),
        "next_step_date": iso_date(row.get("next_step_date")),
        "promised_date": iso_date(row.get("promised_date")),
        "last_quote_date": iso_date(row.get("last_quote_date")),
        "duplicate_of": _duplicate_of(row),
        "source": row["source"],
        "tags": list(row.get("tags") or []),
        "notes": row.get("notes") if row.get("notes") is not None else "",
        "account_type": row.get("account_type"),
        "created_at": ts(row.get("created_at")),
        "last_live_at": ts(row.get("last_live_at")),
        "last_attempt_at": ts(row.get("last_attempt_at")),
        "last_followup_at": ts(row.get("last_followup_at")),
        "last_connection_at": ts(row.get("last_connection_at")),
        "attempts_since_live": int(row.get("attempts_since_live") or 0),
        "touches_this_year": int(row.get("touches_this_year") or 0),
        "next_due_date": iso_date(row.get("next_due_date")),
        "cadence_status": row["cadence_status"],
        "maintenance_due_date": iso_date(row.get("maintenance_due_date")),
        "maintenance_due": bool(row.get("maintenance_due")),
        "start_week": iso_date(row.get("start_week")),
        "cadence_from": iso_date(row.get("cadence_from")),
        "primary": bool(row.get("is_primary")),
        **_unconfirmed_pair(row),
    }
    if row.get("archived_at") is not None:
        out["archived_at"] = ts(row["archived_at"])
    return out


def contact_compact(row: Row) -> dict:
    """ContactCompact (tasks, company pages) from a contacts_summary row."""
    return {
        "id": row["id"],
        "name": row["name"],
        "title": row.get("title"),
        "company": company_ref(row["company_id"], row["company_name"]),
        "phone": row.get("phone"),
        "phone_e164": row.get("phone_e164"),
        "email": row.get("email"),
        "category": row["category"],
        "confirmed": bool(row["confirmed"]),
        "lead_source": row.get("lead_source"),
        "last_live_at": ts(row.get("last_live_at")),
        "cadence_status": row["cadence_status"],
        "primary": bool(row.get("is_primary")),
        **_unconfirmed_pair(row),
    }


def contact_ref(row: Row) -> dict:
    """{"id", "name", "company": {"id", "name"}} from a contacts_summary row (or any row with
    id, name, company_id, company_name)."""
    return {"id": row["id"], "name": row["name"], "company": company_ref(row["company_id"], row["company_name"])}


def duplicate_match(row: Row, reason: str) -> dict:
    """One `possible_duplicates` / GET /api/contacts/duplicates item, from a contacts_summary row."""
    return {"contact_id": row["id"], "name": row["name"], "company": row["company_name"],
            "city": row.get("city"), "reason": reason}


# ── BD accounts (the Contacts page, #810) ────────────────────────────────────────────────────
def account_person(row: Row) -> dict:
    """One person under an account row, from a contacts_summary row: who they are, how to reach
    them, and what their status pill and cadence pill read (BD.statusPill)."""
    return {
        "id": row["id"],
        "name": row["name"],
        "title": row.get("title"),
        "phone": row.get("phone"),
        "phone_e164": row.get("phone_e164"),
        "email": row.get("email"),
        "category": row["category"],
        "confirmed": bool(row["confirmed"]),
        "importance": int(row["importance"]),
        "owner": user_ref(row.get("owner_id"), row.get("owner_name")) if row.get("owner_id") is not None else None,
        "duplicate_of": _duplicate_of(row),
        "lead_source": row.get("lead_source"),
        "last_live_at": ts(row.get("last_live_at")),
        "last_followup_at": ts(row.get("last_followup_at")),
        "last_connection_at": ts(row.get("last_connection_at")),
        "cadence_status": row["cadence_status"],
        "cadence": row.get("cadence"),
        "cadence_source": row.get("cadence_source"),
        "cadence_override_until": iso_date(row.get("cadence_override_until")),
        "maintenance_due": bool(row.get("maintenance_due")),
        "maintenance_due_date": iso_date(row.get("maintenance_due_date")),
        "primary": bool(row.get("is_primary")),
        **_unconfirmed_pair(row),
    }


def return_week(row: Row | None) -> dict | None:
    """A return week (#1107, #1108; bd/return_weeks.py view): the Monday the company comes back on one
    salesperson's This Week, whose list (`owner`), who chose it (`set_by`, null once that login is gone) and
    when. None for no row."""
    if row is None:
        return None
    return {
        "week_start": iso_date(row["week_start"]),
        "owner": user_ref(row["owner_id"], row.get("owner_name")),
        "set_by": user_ref(row["set_by"], row.get("set_by_name")) if row.get("set_by") is not None else None,
        "set_at": ts(row.get("set_at")),
    }


def account(row: Row, category: str, owner: dict | None, other_owners: int, people: list,
            account_owner: dict | None = None, return_weeks: list | None = None) -> dict:
    """An account row of one tab (`category`): the company, its people on that tab, the owner,
    how many other people own someone there ("+N"), the last live talk and the Last connection
    with anyone there, its Start week (#866; null when it has none), the account's owner
    (`account_owner`, contacts_service.account_owner_refs: who may delete it besides a BD admin) and every
    list's return week at it (#1108, `return_weeks`: bd/return_weeks.py for_companies rows, soonest first)."""
    return {
        "id": row["id"],
        "name": row["name"],
        "city": row.get("city"),
        "industry": row.get("industry"),
        "category": category,
        "people_count": len(people),
        "owner": owner,
        "other_owners": int(other_owners),
        "last_live_at": ts(row.get("last_live_at")),
        "last_connection_at": ts(row.get("last_connection_at")),
        "start_week": iso_date(row.get("start_week")),
        "account_owner": account_owner,
        "people": [account_person(p) for p in people],
        "return_weeks": [return_week(r) for r in (return_weeks or [])],
    }


def archived_account(row: Row, owner: dict | None, other_owners: int, people: list) -> dict:
    """An Archived tab row (#1017): an account (the Archived tab's `category`, "archived"), with everyone
    there as `people`, its owner (the account's owner, worked out from everyone there), and its archive:
    when, by whom (UserRef or null), why (the confirm's "Why?", or null) and the tabs it came from
    (`tabs`, from its people's categories, BD first), where Restore puts it back."""
    out = account(row, "archived", owner, other_owners, people, owner)
    out.update({
        "archived_at": ts(row["archived_at"]),
        "archived_by": user_ref(row["archived_by"], row.get("archived_by_name")) if row.get("archived_by") is not None
        else None,
        "archive_reason": row.get("archive_reason"),
        "tabs": [t for t in ("bd", "maintenance") if t in (row.get("tabs") or [])],
    })
    return out


def done_account(row: Row, tab: str, owner: dict | None, other_owners: int, people: list,
                 account_owner: dict | None, back: dict, undo: bool, no_answer_email: dict | None = None,
                 return_weeks: list | None = None) -> dict:
    """A Done tab line (#1020, bd/done_tab.py): an account (the Done tab's `category`, "done") with its people on
    `tab` (the done row's tab, "bd" or "maintenance", or the other one when the company was moved after its Done
    and nobody is left on the row's tab), the row Undo reopens (`task_id`, `week_start`, whose list:
    `week_owner`), who pressed Done and when, when it comes back (`back_week` for maintenance, `due_again_from`
    for BD, `waiting` once that week has come or that date has passed), whether the asker gets Undo, and the
    company's No-answer email (#991: NoAnswer or None; it stays due after Done, so the line says "Email to write"),
    and `return_week` (#1108): the return week on the line's list (`week_owner`), else null; when set it is when
    the company comes back, and the line is not waiting."""
    out = account(row, "done", owner, other_owners, people, account_owner, return_weeks)
    mine = next((r for r in (return_weeks or []) if r["owner_id"] == row["owner_id"]), None)
    out.update({
        "tab": tab,
        "task_id": row["task_id"],
        "week_start": iso_date(row["week_start"]),
        "week_owner": user_ref(row["owner_id"], row.get("week_owner_name")),
        "done_at": ts(row["done_at"]),
        "done_by": user_ref(row["done_by"], row.get("done_by_name")) if row.get("done_by") is not None else None,
        "done_by_name": row.get("done_by_name") if row.get("done_by") is not None else None,
        "back_week": iso_date(back["back_week"]),
        "due_again_from": iso_date(back["due_again_from"]),
        "waiting": bool(back["waiting"]) and mine is None,
        "return_week": iso_date(mine["week_start"]) if mine is not None else None,
        "undo": bool(undo),
        "no_answer_email": no_answer_email,
    })
    return out


def account_move(move_id: Any, company_row: Row, to: str, people: int, calls_off: int, due: int,
                 at: Any, undo_seconds: int) -> dict:
    """What a company move answers: its id (for Undo), the company, where it went, how many people,
    how many calls came off this week's lists, how many follow-ups are due and will come up on a
    Friday list (#859: nothing is added mid-week), and until when Undo works."""
    return {
        "id": move_id,
        "company": company_ref(company_row["id"], company_row["name"]),
        "to": to,
        "people": int(people),
        "calls_off": int(calls_off),
        "due": int(due),
        "undo_until": ts(at + _dt.timedelta(seconds=int(undo_seconds))),
    }


def account_pair(a: Row, b: Row, phones: Any, email_domains: Any) -> dict:
    """A likely duplicate pair of BD accounts (#811): both sides, lower id first, each with its people
    who are not archived, and what they share (a hint only, never the reason for the pair)."""
    def side(r: Row) -> dict:
        return {"id": r["id"], "name": r["name"], "city": r["city"], "people_count": int(r["people_count"])}
    return {"a": side(a), "b": side(b),
            "hints": {"phones": sorted(phones), "email_domains": sorted(email_domains)}}


def account_merge(merge_id: Any, account: dict, into: dict, name_before: Any, people: Any,
                  people_count: Any, at: Any, by: Any) -> dict:
    """One merge (#811), as POST .../merge answers it and as Recently merged lists it: its id (for
    Undo), the account merged away and the survivor (CompanyRefs; the survivor by its name now), the
    survivor's name before, how many people moved and how many the survivor holds now (neither counts
    the archived), when, and by whom."""
    return {"id": merge_id, "account": account, "into": into, "name_before": name_before,
            "people": None if people is None else int(people), "people_count": int(people_count),
            "at": ts(at), "by": by}


def merge_undone(merge_id: Any, account: dict, into: dict, people: Any) -> dict:
    return {"id": merge_id, "account": account, "into": into, "people": people}


def kept_pair(a: dict, b: dict, decided_by: Any, decided_at: Any) -> dict:
    """A pair kept as two accounts (#811): both CompanyRefs, lower id first, who decided and when."""
    return {"a": a, "b": b, "decided_by": decided_by, "decided_at": ts(decided_at)}


# ── interactions ─────────────────────────────────────────────────────────────────────────────
INTERACTION_SELECT = (
    "select i.id, i.contact_id, c.name as contact_name, c.company_id, co.name as company_name,"
    " i.kind, i.direction, i.counts_as_touch, i.occurred_at, i.duration_s, i.outcome, i.summary,"
    " i.transcript, i.recording_url, i.provider, i.external_id, i.user_id, u.name as user_name,"
    " i.followup_status, i.followup_at, i.created_at,"
    " cr.format as recording_format, cr.size_bytes as recording_size, cr.duration_s as recording_duration_s,"
    " cr.audio_deleted_at as recording_deleted_at, cr.transcribed_at as recording_transcribed_at,"
    " cr.outcome_picked_at as recording_outcome_picked_at,"
    " cc.interaction_id as check_id, cc.accepted_at as check_accepted_at, cc.accepted_by as check_accepted_by,"
    " ab.name as check_accepted_by_name, cc.edited_at as check_edited_at, cc.edited_by as check_edited_by,"
    " eb.name as check_edited_by_name, cc.first_transcript as check_first_transcript,"
    " cc.transcript_changed as check_transcript_changed, cc.redo_at as check_redo_at,"
    " hs.id as held_id, hs.action as held_action, hs.due_date as held_due_date, hs.reason as held_reason,"
    " hs.promised as held_promised, sr.done_at as summary_done_at"
    " from interactions i"
    " join contacts c on c.id = i.contact_id"
    " join companies co on co.id = c.company_id"
    " left join users u on u.id = i.user_id"
    " left join call_recordings cr on cr.interaction_id = i.id"
    " left join call_checks cc on cc.interaction_id = i.id"
    " left join users ab on ab.id = cc.accepted_by"
    " left join users eb on eb.id = cc.edited_by"
    " left join call_summary_runs sr on sr.interaction_id = i.id"
    " left join lateral (select r.id, r.action, r.due_date, r.reason, r.promised from ai_recommendations r"
    " where r.interaction_id = i.id and r.status = 'held' order by r.id desc limit 1) hs on true"
)


def recording_url(interaction_id) -> str:
    """Play's address for a call's recording (GET /api/bd/interactions/{id}/recording). The page plays
    what it is given here and never builds it."""
    return "/api/bd/interactions/%d/recording" % int(interaction_id)


def recording(row: Row) -> dict | None:
    """A call's recording made with Record a Call (#884), from INTERACTION_SELECT's recording_* columns:
    {url (Play's address, null once the server copy is deleted), format, duration_s, size_bytes,
    transcribed_at (when its transcript was made, #885; null until then, and the page offers Make
    transcript), outcome_picked_at (when a person picked how it went, #993; null until then)}, or None for a
    call with no recording (every other entry). With both times null its outcome is not confirmed yet, so it is
    no Unanswered try (bd_no_answer_walk, migration 036) and History offers the pick."""
    if not row.get("recording_format"):
        return None
    return {"url": None if row.get("recording_deleted_at") is not None else recording_url(row["id"]),
            "format": row["recording_format"], "duration_s": row.get("recording_duration_s"),
            "size_bytes": row.get("recording_size"), "transcribed_at": ts(row.get("recording_transcribed_at")),
            "outcome_picked_at": ts(row.get("recording_outcome_picked_at"))}


def call_check(row: Row, viewer: Any = None) -> dict | None:
    """A Recorded call's check (#1096), from INTERACTION_SELECT's check_* and held_* columns, or None for an
    entry with no check (anything that is not a Recorded call). `can_check`: may `viewer` (the signed-in BD
    user) Accept or edit it (the rule for editing a logged call). `held_step`: Claude's step held until
    Accept, else None. `summary_coming`: Claude's summary is still to be written (a transcript, no summary,
    and the summary worker not done with the call). `edited_by` / `edited_at`: the last person to edit its summary,
    held step or transcript, and when (#1097, "Edited by"); `first_transcript`: the transcript as the machine made
    it, kept the first time a person changed it, else None. Both are for everyone who can read the call.
    `redoing`: the summary still to be written was asked for with Redo summary (#1098), so the call says Claude is
    writing a NEW summary. `can_redo`: may `viewer` press Redo summary now (they may edit the call, and its
    transcript was edited since the summary worker last finished with it: call_check.redo_state "ready")."""
    if row.get("check_id") is None:
        return None
    held = None
    state = redo_state(row.get("transcript"), row.get("summary"), row.get("summary_done_at"),
                       bool(row.get("check_transcript_changed")))
    can_check = may_change_entry(viewer, row.get("user_id"))
    if row.get("held_id") is not None:
        held = {"id": row["held_id"], "action": row["held_action"], "due_date": iso_date(row.get("held_due_date")),
                "reason": row.get("held_reason") or "", "promised": bool(row.get("held_promised"))}
    return {
        "state": "checked" if row.get("check_accepted_at") is not None else "waiting",
        "accepted_at": ts(row.get("check_accepted_at")),
        "accepted_by": user_ref(row["check_accepted_by"], row.get("check_accepted_by_name"))
        if row.get("check_accepted_by") is not None else None,
        "edited_at": ts(row.get("check_edited_at")),
        "edited_by": user_ref(row["check_edited_by"], row.get("check_edited_by_name"))
        if row.get("check_edited_by") is not None else None,
        "first_transcript": row.get("check_first_transcript") or None,
        "can_check": can_check,
        "held_step": held,
        "summary_coming": state == "queued",
        "redoing": state == "queued" and row.get("check_redo_at") is not None,
        "can_redo": can_check and state == "ready",
    }


def interaction(row: Row, viewer: Any = None) -> dict:
    """An Interaction. `viewer` is the signed-in BD user the answer is for: a Recorded call's `check` says
    whether they may check it (None: nobody may)."""
    return {
        "id": row["id"],
        "contact_id": row["contact_id"],
        "contact": {"id": row["contact_id"], "name": row["contact_name"],
                    "company": company_ref(row["company_id"], row["company_name"])},
        "kind": row["kind"],
        "direction": row.get("direction"),
        "counts_as_touch": bool(row["counts_as_touch"]),
        "occurred_at": ts(row["occurred_at"]),
        "duration_s": row.get("duration_s"),
        "outcome": row.get("outcome"),
        "summary": row.get("summary"),
        "transcript": row.get("transcript"),
        "recording_url": row.get("recording_url"),
        "recording": recording(row),
        "provider": row["provider"],
        "external_id": row.get("external_id"),
        "user": user_ref(row["user_id"], row.get("user_name")) if row.get("user_id") is not None else None,
        "check": call_check(row, viewer),
    }


# ── the weekly 10 ────────────────────────────────────────────────────────────────────────────
BATCH_SELECT = (
    "select b.id, b.kind, b.owner_id, u.name as owner_name, b.week_start, b.generated_at"
    " from task_batches b join users u on u.id = b.owner_id"
)


def task_batch(row: Row) -> dict:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "owner": user_ref(row["owner_id"], row.get("owner_name")),
        "week_start": iso_date(row["week_start"]),
        "generated_at": ts(row["generated_at"]),
    }


def task(row: Row, contact: Any = None) -> dict:
    """Task from a tasks row; `contact` is the ContactCompact (serialised) or None. `done_by_name` is
    who pressed Done (#1011: the row's done_by_name column, fetch_tasks joins it), null for an open or
    snoozed task and for one a logged call closed before #1011. `carried_from_week` (#1012) is the
    Monday of the week a carried-over copy came from (the carried_from_week column fetch_tasks joins),
    else null. `closed_by_archive` (#1017): a snoozed task its company's archive took off."""
    return {
        "id": row["id"],
        "batch_id": row["batch_id"],
        "contact": contact,
        "kind": row["kind"],
        "reason": row.get("reason") or "",
        "reasons": list(row.get("reasons") or []),
        "score": int(row.get("score") or 0),
        "status": row["status"],
        "done_at": ts(row.get("done_at")),
        "done_by_name": row.get("done_by_name") if row.get("done_by") is not None else None,
        "snoozed_until": iso_date(row.get("snoozed_until")),
        "carried_from_week": iso_date(row.get("carried_from_week")) if row.get("carried_from_task_id") is not None else None,
        # Taken off by its company's archive (#1017): the week reads its row "Archived".
        "closed_by_archive": bool(row.get("closed_by_archive")),
        # Taken off with Custom cadence (#1107): snoozed until its return week's Monday (snoozed_until).
        "custom_cadence": bool(row.get("custom_cadence")),
    }


def week_row_person(row: Row, task_id: Any, not_right_person: bool, score: Any = 0) -> dict:
    """One person on a This Week company row (#828), from a contacts_summary row: how to reach them,
    their own last live talk, tries and Last connection, any promised call or next step, the task
    this row holds for them (or None), whether they were marked not the right person on this row,
    whether they are a Primary contact and who owns them (#1015: the page's primary star), whether they
    are a maintenance contact due now, and their priority `score` now (scored as the Friday build scores
    them): these order the row's people (weekly.lead_first, BDCore.leadFirst)."""
    return {
        "id": row["id"],
        "name": row["name"],
        "title": row.get("title"),
        "phone": row.get("phone"),
        "phone_e164": row.get("phone_e164"),
        "email": row.get("email"),
        "confirmed": bool(row["confirmed"]),
        "last_live_at": ts(row.get("last_live_at")),
        "attempts_since_live": int(row.get("attempts_since_live") or 0),
        "last_connection_at": ts(row.get("last_connection_at")),
        "promised_date": iso_date(row.get("promised_date")),
        "next_step": row.get("next_step"),
        "next_step_date": iso_date(row.get("next_step_date")),
        "task_id": task_id,
        "not_right_person": bool(not_right_person),
        "primary": bool(row.get("is_primary")),
        "maintenance_due": bool(row.get("maintenance_due")),
        "score": score,
        "owner": user_ref(row.get("owner_id"), row.get("owner_name")) if row.get("owner_id") is not None else None,
        **_unconfirmed_pair(row),
    }


def _taken_off(status: str, tasks: list) -> str | None:
    """Why a snoozed row is off (week_row's `taken_off`): its archive first, then Custom cadence."""
    if status != "snoozed":
        return None
    if any(t.get("closed_by_archive") for t in tasks):
        return "archived"
    return "custom_cadence" if any(t.get("custom_cadence") for t in tasks if t["status"] == "snoozed") else None


def week_row(section: str, tasks: list, status: str, company: dict, facts: Any, people: list,
             account_owner: dict | None = None, category: str = "bd", no_answer: dict | None = None) -> dict:
    """A company row of This Week (#828). `tasks` are the row's Task objects in list order (the first
    is the person suggested first: the row's id, kind, reason and score are its), `company` a
    company_ref, `facts` company_facts.load's Facts, `people` serialised WeekRowPersons,
    `account_owner` the account's owner (not always the week's owner: account delete goes by it), and
    `category` the row's tab ("maintenance" for a "Due now" row, else "bd"), and `no_answer` the company's
    entry of no_answer.load ({"tries", "email"}, #990): its Unanswered tries and its No-answer email."""
    first = tasks[0]
    facts = facts or {}
    # The done task the row reads: one with a name first (#1011). In the week #1011 ships, a row can hold
    # a task the old auto-close shut (no name) beside one somebody pressed Done on; the line follows the
    # pressed one, its name and its day together.
    done = [t for t in tasks if t["status"] == "done" and t["done_at"]]
    pressed = next((t for t in done if t.get("done_by_name")), done[0] if done else None)
    return {
        "id": first["id"],
        "section": section,
        "batch_id": first["batch_id"],
        "task_ids": [t["id"] for t in tasks],
        "kind": first["kind"],
        "status": status,
        "done_at": pressed["done_at"] if pressed else None,
        # Who pressed Done (#1011), beside its done_at; null when nobody is recorded.
        "done_by_name": pressed.get("done_by_name") if pressed else None,
        "snoozed_until": next((t["snoozed_until"] for t in tasks if t["status"] == "snoozed" and t["snoozed_until"]),
                              None),
        # The week a carried-over row came from (#1012; the page's "From last week"), else null.
        "carried_from_week": next((t.get("carried_from_week") for t in tasks if t.get("carried_from_week")), None),
        # Why a snoozed row is off: "archived" when its company's archive took it off (#1017: the page reads
        # "Archived"), "custom_cadence" when Custom cadence did (#1107: "Back the week of <date>"), else null
        # (an old "Not this week").
        "taken_off": _taken_off(status, tasks),
        # The week it comes back (#1107): the Monday a Custom cadence took it off until, else null.
        "return_week": next((t["snoozed_until"] for t in tasks if t["status"] == "snoozed" and t.get("custom_cadence")),
                            None) if status == "snoozed" else None,
        "reason": first["reason"],
        "reasons": list(first["reasons"]),
        "score": first["score"],
        "company": company,
        "misses": int(facts.get("misses") or 0),
        "last_live_at": ts(facts.get("last_live_at")),
        "last_connection_at": ts(facts.get("last_connection_at")),
        "account_owner": account_owner,
        "category": category,
        "people": people,
        # The company's Unanswered tries ({count, needed}, or null where nothing is counted) and its No-answer
        # email (#990, spec #988): the row's status still moves only on Done or Custom cadence (#1011, #1107).
        "tries": (no_answer or {}).get("tries"),
        "no_answer_email": (no_answer or {}).get("email"),
    }


# ── AI next actions and follow-ups ───────────────────────────────────────────────────────────
RECOMMENDATION_SELECT = (
    "select r.id, r.contact_id, r.interaction_id, r.action, r.due_date, r.reason, r.source, r.status,"
    " r.created_at, r.decided_at, r.decided_by, du.name as decided_by_name"
    " from ai_recommendations r left join users du on du.id = r.decided_by"
)


def recommendation(row: Row) -> dict:
    return {
        "id": row["id"],
        "contact_id": row["contact_id"],
        "interaction_id": row.get("interaction_id"),
        "action": row["action"],
        "due_date": iso_date(row.get("due_date")),
        "reason": row.get("reason") or "",
        "source": row["source"],
        "status": row["status"],
        "created_at": ts(row["created_at"]),
        "decided_at": ts(row.get("decided_at")),
        "decided_by": user_ref(row["decided_by"], row.get("decided_by_name")) if row.get("decided_by") is not None else None,
    }


def followup_draft(row: Row) -> dict:
    return {
        "id": row["id"],
        "contact_id": row["contact_id"],
        "interaction_id": row.get("interaction_id"),
        "channel": row["channel"],
        "to": row.get("to_address"),
        "subject": row.get("subject"),
        "body": row.get("body") or "",
        "source": row["source"],
        "status": row["status"],
    }


# ── Potential BD Contacts (#1024) ────────────────────────────────────────────────────────────────────────
# One person (bd/potential_contacts.py builds the dict), keyed by the lower-cased email. The old
# per-project candidates table is no longer read (spec #1022).
def potential_proposal(p: Mapping[str, Any]) -> dict:
    return {
        "project_id": p.get("project_id"),
        "project_name": p.get("project_name"),
        "scope_name": p.get("scope_name"),
        "pipeline": p.get("pipeline"),
        "bid": _num(p.get("bid")),
        "sent_at": ts(p.get("sent_at")),
        "outcome": p.get("outcome"),
    }


def potential_contact(person: Mapping[str, Any]) -> dict:
    return {
        "email": person["email"],
        "name": person.get("name"),
        "company": person.get("company"),
        "company_source": person.get("company_source") or "none",
        "company_note": person.get("company_note"),
        "phone": person.get("phone"),
        "state": person["state"],
        "added_by": person.get("added_by"),
        "set_aside_by": person.get("set_aside_by"),
        "decided_at": ts(person.get("decided_at")),
        "contact": person.get("contact"),
        # #1029: the Archived account the person is at ({id, name, owner}) and, when they are a BD contact
        # there, that contact ({id, name}); else null. The page offers "Restore <Company> first" instead of Add.
        "archived_account": person.get("archived_account"),
        "archived_contact": person.get("archived_contact"),
        # #1091: the kind ("bd" | "maintenance") of the live account the company note names, so the page offers
        # one "Add to <Company>"; null when the company is not in BD. On an Added card, what Add made them.
        "account_kind": person.get("account_kind"),
        "account_name": person.get("account_name"),
        "added_as": person.get("added_as"),
        "proposals": [potential_proposal(p) for p in person.get("proposals") or ()],
    }


# ── admin ────────────────────────────────────────────────────────────────────────────────────
IMPORT_SELECT = (
    "select im.*, u.name as by_name from imports im left join users u on u.id = im.by_id"
)


def import_record(row: Row) -> dict:
    return {
        "id": row["id"],
        "file_name": row["file_name"],
        "dry_run": bool(row["dry_run"]),
        "started_at": ts(row["started_at"]),
        "by": user_ref(row["by_id"], row.get("by_name")) if row.get("by_id") is not None else None,
        "rows_read": int(row.get("rows_read") or 0),
        "created": int(row.get("created") or 0),
        "updated": int(row.get("updated") or 0),
        "skipped": int(row.get("skipped") or 0),
        "possible_duplicates": int(row.get("possible_duplicates") or 0),
        "errors": list(row.get("errors") or []),
    }


# A call recorded by the Call recorder (#846) keeps who recorded it and its automatic outcome in its
# integration event (provider 'treadwell-recorder', event_id = the unmatched call's external_id; the
# provider is spelled out because recorder.py imports this module). Any other provider's call has
# neither: recorded_by_id and recorded_outcome are null.
UNMATCHED_SELECT = (
    "select uc.*, rb.id as recorded_by_id, rb.name as recorded_by_name, e.payload->>'outcome' as recorded_outcome"
    " from unmatched_calls uc"
    " left join integration_events e on uc.provider = 'treadwell-recorder' and e.provider = uc.provider"
    " and e.event_id = uc.external_id"
    " left join users rb on rb.id = (e.payload->>'user_id')::bigint"
)
TRANSCRIPT_PREVIEW = 200


def unmatched_call(row: Row) -> dict:
    """An unmatched call as the Admin page lists it. `user` (who recorded it), `outcome` (how the call
    went, by the recorder's rule) and `transcript_preview` (its first words) help tell a recorded
    call apart; a phone-system call has null for the first two."""
    text = row.get("transcript")
    return {
        "id": row["id"],
        "provider": row["provider"],
        "external_id": row.get("external_id"),
        "direction": row.get("direction"),
        "from_e164": row.get("from_e164"),
        "occurred_at": ts(row["occurred_at"]),
        "duration_s": row.get("duration_s"),
        "summary": row.get("summary"),
        "status": row["status"],
        "user": user_ref(row.get("recorded_by_id"), row.get("recorded_by_name")),
        "outcome": row.get("recorded_outcome"),
        "transcript_preview": text[:TRANSCRIPT_PREVIEW] if text else None,
    }



# ── the Call recorder (#846) ─────────────────────────────────────────────────────────────────
def recorder_key(row: Row) -> dict:
    """A recorder key as the BD Admin page lists it: whose, which computer, seen when, and how it is
    doing (`status`, decided by bd/recorder.py's key_status, with the `computer_name` its recorder
    last reported). A row of recorder.key_rows. Never the key (shown once, when it is made) and
    never its hash."""
    return {
        "id": row["id"],
        "user": user_ref(row["user_id"], row["user_name"]),
        "label": row["label"],
        "hint": row["hint"],
        "active": row["turned_off_at"] is None,
        "created_at": ts(row["created_at"]),
        "last_seen_at": ts(row["last_seen_at"]),
        "turned_off_at": ts(row["turned_off_at"]),
        "status": row["status"],
        "computer_name": row.get("computer_name"),
    }


CALL_INTENT_SELECT = (
    "select ci.id, ci.contact_id, c.name as contact_name, c.company_id, co.name as company_name, ci.phone,"
    " ci.created_at from call_intents ci join contacts c on c.id = ci.contact_id"
    " join companies co on co.id = c.company_id"
)


def call_intent(row: Row) -> dict:
    return {
        "id": row["id"],
        "contact_id": row["contact_id"],
        "contact": {"id": row["contact_id"], "name": row["contact_name"],
                    "company": company_ref(row["company_id"], row["company_name"])},
        "phone": row["phone"],
        "created_at": ts(row["created_at"]),
    }

# ── fetch helpers ────────────────────────────────────────────────────────────────────────────
DEFAULT_LIMIT = 500
MAX_LIMIT = 500
CONTACT_ORDERS = {"id": "cs.id", "id_desc": "cs.id desc", "name": "cs.name, cs.id",
                  "name_desc": "cs.name desc, cs.id desc"}
# "batch": a batch's carried-over copies first (#1012: a copy a weekend Undo puts back is on top too,
# though its id is newer), then its tasks in id order.
TASK_ORDERS = {"id": "t.id", "id_desc": "t.id desc", "batch": "b.id, t.carried_from_task_id is null, t.id"}


def _list_sql(head: str, where: Any, order: str, orders: dict, limit: Any) -> Any:
    """head + where + an allowed order + a bounded limit, as one sql.Composed."""
    from psycopg import sql

    if not isinstance(where, sql.Composable):
        raise TypeError("where must be psycopg.sql.Composable (SQL written in code), not %s"
                        % type(where).__name__)
    if order not in orders:
        raise ValueError("unknown order %r (one of %s)" % (order, ", ".join(sorted(orders))))
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_LIMIT:
        raise ValueError("limit must be a whole number from 1 to %d" % MAX_LIMIT)
    return sql.SQL(" ").join([sql.SQL(head), sql.SQL("where"), where, sql.SQL("order by " + orders[order]),
                              sql.SQL("limit {}").format(sql.Literal(limit))])


def _true() -> Any:
    from psycopg import sql

    return sql.SQL("true")


def fetch_contact(conn: Any, contact_id: Any) -> dict | None:
    """The full Contact, or None."""
    row = conn.execute(CONTACT_SELECT + " where cs.id = %s", (contact_id,)).fetchone()
    return contact(row) if row else None


def fetch_contacts(conn: Any, where: Any = None, params: Any = (), order: str = "id",
                   limit: int = DEFAULT_LIMIT) -> list[dict]:
    """Full Contacts. `where` is a psycopg sql.Composable on contacts_summary as `cs` (None: every
    row), with its values in `params`; `order` is a CONTACT_ORDERS key."""
    query = _list_sql(CONTACT_SELECT, _true() if where is None else where, order, CONTACT_ORDERS, limit)
    return [contact(r) for r in conn.execute(query, params).fetchall()]


def fetch_company(conn: Any, company_id: Any) -> dict | None:
    row = conn.execute(COMPANY_SELECT + " where co.id = %s", (company_id,)).fetchone()
    return company(row) if row else None


def fetch_interaction(conn: Any, interaction_id: Any, viewer: Any = None) -> dict | None:
    row = conn.execute(INTERACTION_SELECT + " where i.id = %s", (interaction_id,)).fetchone()
    return interaction(row, viewer) if row else None


def fetch_tasks(conn: Any, where: Any = None, params: Any = (), order: str = "id",
                limit: int = DEFAULT_LIMIT) -> list[dict]:
    """Tasks with their ContactCompact. `where` is a psycopg sql.Composable on the tasks table as `t`
    and task_batches as `b` (None: every row), with its values in `params`; `order` is a
    TASK_ORDERS key."""
    query = _list_sql("select t.*, du.name as done_by_name, fb.week_start as carried_from_week"
                      " from tasks t join task_batches b on b.id = t.batch_id"
                      " left join users du on du.id = t.done_by"
                      " left join tasks ft on ft.id = t.carried_from_task_id"
                      " left join task_batches fb on fb.id = ft.batch_id",
                      _true() if where is None else where, order, TASK_ORDERS, limit)
    rows = conn.execute(query, params).fetchall()
    if not rows:
        return []
    ids = sorted({r["contact_id"] for r in rows})
    contacts = {r["id"]: contact_compact(r) for r in
                conn.execute(CONTACT_SELECT + " where cs.id = any(%s)", (ids,)).fetchall()}
    return [task(r, contacts.get(r["contact_id"])) for r in rows]
