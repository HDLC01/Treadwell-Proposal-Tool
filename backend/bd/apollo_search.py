"""Apollo in the Nightly search (#1148, spec #1144; GLOSSARY.md "Apollo lookup", "Credit week"): who is
looked up, and what is kept of Apollo's answer. bd/apollo.py makes the calls; this module never does more
than ask it.

    apollo_search.pick(conn, night, owners, night_start, night_end)   # nightly_search's look: who next
    apollo_search.step(run, contact, wanted)                          # find_email.run_one: Apollo first

THE CREDIT WEEK runs Saturday to Friday in Central time. Its list is the This Week list of the Monday two
days after it starts: the one built on the Friday before.

WHO. The first person on that list who is missing an email and has no Apollo lookup yet: salesperson by
salesperson, rows as This Week shows them (the Weekly 10, Due now, then Extra companies), people by
weekly.lead_first, and only the ones the salesperson owns. Archived accounts, Possible duplicates and owners
the Nightly search may not touch are passed over, as is anyone with a search open or an Apollo run already
this night (so a failed call is not made again until a later night).

WHAT IS KEPT. One apollo_lookups row per answered call, first, on its own: the credit was spent whatever
happens next. Then a verified or guessed email becomes a found detail (provider 'apollo', the Apollo record
as its source); find_email._fill lets only a verified one at the same company into an empty field. One at
another company is marked moved: never filled, never offered.

LOGS name a run and a contact by id. Never a name, an email or Apollo's reply.
"""
from __future__ import annotations

import datetime as _dt
import logging
from typing import Any

from . import apollo, bizdate, db, find_email, normalize, serialize

log = logging.getLogger("bd.apollo_search")

_SECTIONS = {"ten": 0, "due": 1, "more": 2}     # This Week's order; a replaced Friday's rows are not on it


def list_week(day: _dt.date) -> _dt.date:
    """The Monday of the This Week list that `day`'s credit week belongs to."""
    saturday = day - _dt.timedelta(days=(day.weekday() - 5) % 7)
    return saturday + _dt.timedelta(days=2)


def _people(conn, owner_id: int, week: _dt.date) -> list:
    """The contact ids of the salesperson's own people on their list for `week`, in the order This Week
    shows them."""
    from psycopg import sql

    from .routers.week import week_rows                  # the page's own rows, so the order is its order

    batches = [serialize.task_batch(r) for r in conn.execute(
        serialize.BATCH_SELECT + " where b.owner_id = %s and b.week_start = %s order by b.id",
        (owner_id, week)).fetchall()]
    tasks = serialize.fetch_tasks(conn, sql.SQL("b.owner_id = %s and b.week_start = %s"), (owner_id, week),
                                  "batch", serialize.MAX_LIMIT)
    rows = [r for r in week_rows(conn, owner_id, tasks, batches) if r["section"] in _SECTIONS]
    rows.sort(key=lambda r: _SECTIONS[r["section"]])
    return [p["id"] for r in rows for p in r["people"] if p["owner"] and p["owner"]["id"] == owner_id]


_ELIGIBLE = (
    "select c.id from contacts c join companies co on co.id = c.company_id left join users u on u.id = c.owner_id"
    " where c.id = any(%(ids)s) and btrim(coalesce(c.email, '')) = '' and co.archived_at is null"
    " and c.duplicate_of is null"
    " and (%(everyone)s or lower(u.email) = any(%(owners)s::text[]))"
    " and not exists (select 1 from apollo_lookups a where a.contact_id = c.id)"
    " and not exists (select 1 from find_runs r where r.contact_id = c.id and r.state in ('queued', 'running'))"
    " and not exists (select 1 from find_runs r where r.contact_id = c.id and r.apollo_queued"
    "      and r.created_at >= %(night_start)s and r.created_at < %(night_end)s)"
)


def pick(conn, night: _dt.date, owners: Any, night_start: Any, night_end: Any) -> int | None:
    """The contact Apollo looks up next, or None. `owners` is nightly_search.allowed_owners()."""
    week = list_week(night)
    everyone = isinstance(owners, str)
    args = {"everyone": everyone, "owners": [] if everyone else sorted(owners),
            "night_start": night_start, "night_end": night_end}
    for row in conn.execute("select distinct owner_id from task_batches where week_start = %s order by owner_id",
                            (week,)).fetchall():
        ids = _people(conn, row["owner_id"], week)
        eligible = {r["id"] for r in conn.execute(_ELIGIBLE, dict(args, ids=ids)).fetchall()}
        found = next((i for i in ids if i in eligible), None)
        if found is not None:
            return found
    return None


def same_company(company: Any, patterns: Any, match: Any) -> bool:
    """Apollo's current employer is the BD account: by domain when both sides have one, else by name, cleaned
    as Likely duplicate accounts cleans it, one containing the other's whole words counting. Unknown is the
    same."""
    ours = {p["domain"] for p in patterns if p.get("domain")}
    if ours and match["employer_domain"]:
        return match["employer_domain"] in ours
    a, b = normalize.account_words(company), normalize.account_words(match["employer_name"])
    short, long = sorted((a, b), key=len)
    return (not short or "".join(a) == "".join(b)
            or any(long[i:i + len(short)] == short for i in range(len(long) - len(short) + 1)))


def step(run: Any, contact: Any, wanted: list) -> list:
    """Apollo first, on a run its order queued: ask for the email, keep the answer, and return what Claude is
    still to be asked. Anything that goes wrong returns `wanted` as it was: Claude carries on."""
    if not apollo.enabled() or contact is None or "email" not in find_email.missing(contact):
        return wanted
    run_id, contact_id = run["id"], run["contact_id"]
    try:
        with db.connect() as conn:
            patterns = find_email.company_patterns(conn, contact_id)
        match = apollo.match(apollo.match_request(contact, patterns))
        return _keep(run, contact, wanted, patterns, match)
    except Exception as exc:  # noqa: BLE001  Apollo's trouble never stops the search
        log.warning("find run %s: the Apollo lookup failed (%s)", run_id, type(exc).__name__)
        return wanted


def _keep(run: Any, contact: Any, wanted: list, patterns: list, match: dict) -> list:
    run_id, contact_id = run["id"], run["contact_id"]
    status = match["email_status"]
    email = find_email.email_value(match["email"]) if status in ("verified", "guessed") else None
    moved = email is not None and not same_company(contact["company_name"], patterns, match)
    came_back = []
    if email:
        came_back.append("may_have_moved" if moved else status + "_email")
        if match["confidence"] == "low":
            came_back.append("low_confidence")
    person_id = match["person_id"][:100] or None
    with db.connect() as conn:          # on its own, first: the credit is spent whatever happens next
        lookup = conn.execute(
            "insert into apollo_lookups (contact_id, night, lookup_group, asked, came_back, credits_reserved,"
            " credits_charged, apollo_person_id) values ((select id from contacts where id = %s), %s, 'this_week',"
            " array['email'], %s, 1, %s, %s) returning id",
            (contact_id, bizdate.biz_date(run["created_at"]), came_back or ["nothing_found"],
             1 if person_id else 0, person_id)).fetchone()["id"]
    with db.connect() as conn:
        if conn.execute("select 1 from find_runs where id = %s and state = 'running' for update",
                        (run_id,)).fetchone() is None:
            return wanted
        if conn.execute("select 1 from contacts where id = %s for update", (contact_id,)).fetchone() is None:
            return wanted
        old = detail = None
        if email:
            old = conn.execute("select id, found, status, provider from found_details where contact_id = %s"
                               " and kind = 'email' and value = %s", (contact_id, email)).fetchone()
        if email and old is None:
            detail = conn.execute(
                "insert into found_details (contact_id, run_id, kind, value, source_url, found, reason, provider,"
                " apollo_person_id, email_status, match_confidence, employer_name, employer_domain, moved)"
                " values (%s, %s, 'email', %s, %s, %s, '', 'apollo', %s, %s, %s, %s, %s, %s) returning id",
                (contact_id, run_id, email, find_email.http_link(match["record_url"]), status == "verified",
                 person_id, status, match["confidence"][:40] or None,
                 match["employer_name"][:300] or None, match["employer_domain"][:300] or None, moved)).fetchone()["id"]
        elif (old is not None and status == "verified" and not moved and old["status"] == "shown"
              and old["provider"] == "claude"):
            detail = old["id"]          # Claude offered it before; Apollo now verifies it, so it may fill
            if not old["found"]:        # only a guess until now: the row becomes Apollo's
                conn.execute(
                    "update found_details set provider = 'apollo', found = true, reason = '', source_url = %s,"
                    " apollo_person_id = %s, email_status = %s, match_confidence = %s, employer_name = %s,"
                    " employer_domain = %s where id = %s",
                    (find_email.http_link(match["record_url"]), person_id, status, match["confidence"][:40] or None,
                     match["employer_name"][:300] or None, match["employer_domain"][:300] or None, detail))
        if detail is not None:
            conn.execute("update apollo_lookups set email_detail_id = %s, updated_at = bd_now() where id = %s",
                         (detail, lookup))
            find_email._fill(conn, run_id, contact_id, [detail], ["email"], only={detail})
        now = conn.execute("select email from contacts where id = %s", (contact_id,)).fetchone()
        left = [k for k in wanted if k != "email" or not str(now["email"] or "").strip()]
        # What Claude is asked: a field it is not asked for starts no wait of its own.
        conn.execute("update find_runs set wanted = %s where id = %s", (left, run_id))
    return left
