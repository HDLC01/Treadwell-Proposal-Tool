"""Archive company and Restore (#1017, spec #1009 decided 14 to 16; GLOSSARY.md "Archived account").

    POST /api/bd/contacts/accounts/{id}/archive   {"archived": true | false (default true), "reason"?: text}

Archive puts a whole COMPANY to sleep, never one person (the per-person archive route is gone): the
company leaves every list until it is restored. It is stored on the company (companies.archived_at,
archived_by, archive_reason, migration 028), and the contact summary view's archived_at reads it, so
every reader of the view sees everyone there as archived at once.

WHO (decided 15): the account's owner (contacts_service.account_owner, worked out from everyone there even
while it is archived, so the owner can restore it) or a BD admin, by auth.may_archive_company; any other
salesperson is 403 NOT_YOURS, and the assistant and the manager are 403 at the door. An account nobody owns
is the admins'.

CHECKS, in order: the role door (403), the body (400: `archived` true or false, `reason` text of at most
200 characters, the confirm's optional "Why?", decided 14), the account (404 unknown or deleted; 409 merged
into another: it holds nobody, and its survivor is the one to archive), then who (403).

LOCKS: the company (contacts_service.lock_companies, as a company move, a merge and account delete take it
first), then the lists of everyone there (weekly.lock_lists, as a build takes it before its carry-over), so
a Friday build and an archive never cross.

ARCHIVE: every OPEN task of every person there on this week's list or a later one (next week's, once the
Friday run has made it) is snoozed with closed_by_archive, so This Week reads the row as taken off
"Archived" (WeekRow.taken_off) and it stays in the week's total, not done. Done rows stay done. Its Custom
cadence return weeks are deleted (#1107), on every list. A company already archived changes nothing and logs
nothing.
RESTORE: clears the archive and stores the Central restore day in companies.cadence_from (#1018 starts the
cadence from it). The tasks the archive took off on this week's list or a later one open again (an earlier
week's stay off, still marked, so that week still reads "Archived"); once next week's Friday batch is built
a row reopened on this week goes to its top, carried (weekly.carry_reopened, #1012 decided 9). A company
that is not archived changes nothing and logs nothing.
EVENTS: one audit row on the account, kind "company_archived" / "company_restored" (no contact; data
{"company_id", "people", "tasks"} and the archive's "reason"), and one timeline line on each person there,
kind "archived" / "restored", detail "Archived <Company>" / "Restored <Company>".

The answer: {"ok", "account": {id, name, archived_at, archived_by (UserRef or null), archive_reason,
cadence_from}, "people": N (everyone there), "taken_off": tasks the archive took off, "reopened": tasks the
restore opened again (or carried)}.
"""
from __future__ import annotations

from typing import Any

from fastapi import Body, Depends, Path

from .. import auth, bizdate, db, errors, paging, return_weeks, serialize, web, weekly
from ..bizdate import iso_date
from ..contacts_service import (ALREADY_MERGED, COMPANY_NOT_FOUND, FIX, TEXT_DEFAULT_MAX, account_owner,
                                lock_companies, too_long)
from ..events import log_event

router = web.make_router()

ARCHIVE_ROLES = ("salesperson",)        # and admins; a salesperson only on the account they own
NOT_YOURS = "Only the account's owner or a BD admin can archive or restore it."
ARCHIVED, RESTORED = "company_archived", "company_restored"


def _body(body) -> tuple:
    """(archive?, reason or None) from {"archived"?, "reason"?}; 400 naming each bad field."""
    data = paging.json_object(body)
    fields = {}
    if data.get("archived") is not None and not isinstance(data["archived"], bool):
        fields["archived"] = "Use true or false."
    reason = data.get("reason")
    if reason is not None and not isinstance(reason, str):
        fields["reason"] = "Use text."
    elif isinstance(reason, str) and len(reason.strip()) > TEXT_DEFAULT_MAX:
        fields["reason"] = too_long(TEXT_DEFAULT_MAX)
    if fields:
        raise errors.bad_request(FIX, fields)
    return data.get("archived") is not False, ((reason or "").strip() or None)


def _state(conn, cid) -> dict:
    row = conn.execute(
        "select co.id, co.name, co.archived_at, co.archived_by, u.name as archived_by_name, co.archive_reason,"
        " co.cadence_from from companies co left join users u on u.id = co.archived_by where co.id = %s",
        (cid,)).fetchone()
    return {"id": row["id"], "name": row["name"], "archived_at": serialize.ts(row["archived_at"]),
            "archived_by": serialize.user_ref(row["archived_by"], row["archived_by_name"])
            if row["archived_by"] is not None else None,
            "archive_reason": row["archive_reason"], "cadence_from": iso_date(row["cadence_from"])}


def _log(conn, me, kind: str, line: str, company: dict, ids: list, tasks: list, reason=None) -> None:
    data = {"company_id": company["id"], "people": len(ids), "tasks": tasks}
    if reason:
        data["reason"] = reason
    log_event(conn, kind, actor=me, contact_id=None, data=data)
    for cid in ids:
        log_event(conn, line, actor=me, contact_id=cid, detail="%s %s" % (line.capitalize(), company["name"]),
                  data={"company_id": company["id"]})


@router.post("/api/bd/contacts/accounts/{id}/archive")
def archive_account(company_id: str = Path(alias="id"), body: Any = Body(None),
                    me: dict = Depends(auth.require_role(*ARCHIVE_ROLES))):
    on, reason = _body(body)
    cid = paging.path_id(company_id, COMPANY_NOT_FOUND)
    today = bizdate.today_central()
    this_week = bizdate.week_start(today)
    with db.connect() as conn:
        company = lock_companies(conn, [cid])[cid]
        if company["merged_into"] is not None:
            raise errors.conflict(ALREADY_MERGED)
        owner = account_owner(conn, cid)
        if not auth.may_archive_company(me, owner["id"] if owner else None):
            raise errors.forbidden(NOT_YOURS)
        archived = conn.execute("select archived_at is not null as a from companies where id = %s",
                                (cid,)).fetchone()["a"]
        ids = [r["id"] for r in conn.execute("select id from contacts where company_id = %s order by id",
                                             (cid,)).fetchall()]
        taken_off: list = []
        reopened: list = []
        if on and not archived:
            weekly.lock_lists(conn, ids, today)
            conn.execute("update companies set archived_at = bd_now(), archived_by = %s, archive_reason = %s"
                         " where id = %s", (me["id"], reason, cid))
            taken_off = [r["id"] for r in conn.execute(
                "update tasks t set status = 'snoozed', closed_by_archive = true from task_batches b"
                " where b.id = t.batch_id and t.contact_id = any(%s) and t.status = 'open' and b.week_start >= %s"
                " returning t.id", (ids, this_week)).fetchall()]
            # Its Custom cadence return weeks go with it (#1107): Restore starts fresh from the restore day. A row
            # Custom cadence took off would still say "Back the week of" a week that no longer comes, so the
            # archive takes it as its own: it reads "Archived", and Restore opens it like the rest.
            taken_off += [r["id"] for r in conn.execute(
                "update tasks t set closed_by_archive = true, custom_cadence = false from task_batches b"
                " where b.id = t.batch_id and t.contact_id = any(%s) and t.status = 'snoozed' and t.custom_cadence"
                " and b.week_start >= %s returning t.id", (ids, this_week)).fetchall()]
            return_weeks.delete(conn, cid)
            _log(conn, me, ARCHIVED, "archived", company, ids, sorted(taken_off), reason)
        elif not on and archived:
            back = [r["id"] for r in conn.execute(
                "select t.id from tasks t join task_batches b on b.id = t.batch_id where t.contact_id = any(%s)"
                " and t.closed_by_archive and t.status = 'snoozed' and b.week_start >= %s", (ids, this_week)).fetchall()]
            weekly.lock_lists(conn, ids, today, task_ids=back)
            conn.execute("update companies set archived_at = null, archived_by = null, archive_reason = null,"
                         " cadence_from = bd_today() where id = %s", (cid,))
            # What the archive took off on this week's list or a later one opens again; an earlier week's
            # stays off and keeps its mark. Once next week's Friday batch is built a row reopened on this
            # week goes to its top, carried (#1012, decided 9).
            reopened = [r["id"] for r in conn.execute(
                "update tasks set status = 'open', snoozed_until = null, closed_by_archive = false"
                " where id = any(%s) and status = 'snoozed' returning id", (back,)).fetchall()]
            weekly.carry_reopened(conn, reopened, today)
            _log(conn, me, RESTORED, "restored", company, ids, sorted(reopened))
        return {"ok": True, "account": _state(conn, cid), "people": len(ids),
                "taken_off": len(taken_off), "reopened": len(reopened)}
