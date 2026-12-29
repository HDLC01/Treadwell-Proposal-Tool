"""What the contacts and companies routers share, and what the routers that move later will use (the
review "Add", the importer): the duplicate check, finding or making a company, a contact's field
checks, and making a contact (#808).

    from bd import contacts_service as cs
    cs.find_duplicates(conn, company, email, phone, except_id=None) -> [duplicate_match dicts]
    cs.resolve_company(conn, spec, extra=None) -> {"id", "name", "city", "industry"}
    cs.insert_company(conn, name, city=None, industry=None) -> the same, always a new row
    cs.live_company(conn, normalized_name) -> the account a person with that company name joins, or None
    cs.company_by_id(conn, id) -> the account a person given that id joins (404 when unknown)
    cs.lock_companies(conn, ids) -> {id: row}, locked FOR NO KEY UPDATE in id order (404 when one is unknown)
    cs.create_contact(conn, actor, body, source="manual") -> (Contact dict, possible_duplicates)
    cs.erase_contact(conn, contact_id) -> the ids of their unused Call clicks (#853, delete for good)
    cs.merged_family(conn, id) -> [id, the ids of the accounts merged into it] (#904)
    cs.people_at(conn, ids, lock=False) -> [{id, name}] of everyone at those accounts (#904)
    cs.delete_check(family, people) -> the check an account's delete must carry: who the dialog named (#904)
    cs.erase_company(conn, family, people) -> their unused Call clicks (#904, an account deleted for good)
    cs.account_block(conn, company_id) -> the contact page's `account`: owner, people, its archive (#1017)
    cs.archived_company_of(conn, contact_id) -> (company id, name) when that person's company is archived
    cs.archived_name(conn, company_id) -> the company's name when it is an Archived account, else None
    cs.restore_first(name, field=None) -> the 409 "Restore <Company> first." (#1019's sleep-mode guards)

Ported from BD's routers/contacts.py, where these lived; here because no BD router imports another
(tests/test_bd_app_shell.py), so bd/routers/companies.py cannot take them from the contacts router.
The words are BD's (docs/bd/api-contract.md "Contacts", "Companies"); where the contract is silent
they follow BD's retired mock API (api.js), as BD did. Every write runs on the caller's connection,
inside its transaction.
"""
from __future__ import annotations

import hashlib
import math
from decimal import ROUND_HALF_UP, Decimal
from . import appsettings, bizdate, errors, matching, paging, serialize
from .events import log_event
from .normalize import clean_name, lock_company_name, normalize_company
from .phone import to_e164

CONTACT_NOT_FOUND = "That contact does not exist."
COMPANY_NOT_FOUND = "That company does not exist."
ALREADY_MERGED = "This account is already merged into another."
# What anything that would wake or change an Archived account answers (#1017, GLOSSARY.md "Archived
# account"): the task buttons on its rows now, and the sleep-mode guards (#1019).
RESTORE_FIRST = "Restore %s first."
FIX = "Some fields need fixing."

CATEGORIES = ("bd", "maintenance")
SOURCES = ("workbook", "manual", "proposal_tool", "import")

# Free-text columns a client may set (value: str or null). lead_source and notes are NOT NULL.
TEXT_FIELDS = ("title", "email", "phone", "city", "industry", "lead_source", "stage", "account_type",
               "next_step", "notes")
DATE_FIELDS = ("next_step_date", "promised_date")

# Size limits on stored text (Hanz, 2026-11-11: "do all"; chosen far above real use). A contact's
# notes match an interaction's summary (interactions_service.SUMMARY_MAX); every other short field,
# the name and the company name stop at 200 characters (an email at 254, the address standard).
TEXT_MAX = {"notes": 20000, "next_step": 500, "email": 254}
TEXT_DEFAULT_MAX = 200
NAME_MAX = 200
TAGS_MAX = 50   # tags on one contact
TAG_MAX = 60    # characters in one tag

BD_FREQUENCY_SENTENCE = "BD contacts follow the BD cadence. Set a follow-up override instead."

_CREATED_EVENT = {
    "manual": ("created", "Added by hand"),
    "workbook": ("created", "Added by hand"),
    "import": ("created", "Imported from a file"),
    # Potential BD Contacts' Add to BD (#1027) names the proposal: "Added from a proposal: <project>".
    "proposal_tool": ("added_from_quote", "Added from a proposal"),
}


# ── small helpers ─────────────────────────────────────────────────────────────────────────────
def as_int(value):
    """An int from a JSON number (6 or 6.0); None for anything else (bools and strings too)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _round_half_up(value) -> int:
    return int(Decimal(str(value)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def default_frequency(settings: dict, category: str) -> int:
    """The stored frequency a person takes in `category` when nobody gives one: a BD contact's comes
    from the one BD cadence (the view derives it again live, so this stored number is only a record),
    anyone else's from that category's default. Creating a contact, a contact's category flip and a
    company move (bd/routers/accounts.py) all use this one rule."""
    if category == "bd":
        return int(appsettings.CADENCE_FREQ.get(settings.get("bd_cadence") or "", 4))
    return int((settings.get("default_frequency") or {}).get(category) or 3)


def clamp_frequency(value, fallback: int) -> int:
    """api.js clampFrequency: 1-52, or the default when missing, 0 or negative."""
    if value is None:
        return int(fallback) if int(fallback or 0) > 0 else 4
    n = _round_half_up(value)
    if n <= 0:
        return int(fallback) if int(fallback or 0) > 0 else 4
    return min(52, n)


def _is_date(value) -> bool:
    try:
        bizdate.parse_date(value)
        return isinstance(value, str)
    except (TypeError, ValueError):
        return False


def too_long(limit: int) -> str:
    return "Keep this to %d characters or fewer." % limit


def check_text(body: dict, key: str, fields: dict) -> None:
    if key in body and body[key] is not None and not isinstance(body[key], str):
        fields[key] = "Use text."
    elif isinstance(body.get(key), str) and len(body[key]) > TEXT_MAX.get(key, TEXT_DEFAULT_MAX):
        fields[key] = too_long(TEXT_MAX.get(key, TEXT_DEFAULT_MAX))


def check_date(body: dict, key: str, fields: dict) -> None:
    v = body.get(key)
    if key in body and v is not None and v != "" and not _is_date(v):
        fields[key] = "Use a date (YYYY-MM-DD)."


def check_tags(body: dict, fields: dict) -> None:
    v = body.get("tags")
    if "tags" in body and v is not None and not (isinstance(v, list) and all(isinstance(t, str) for t in v)):
        fields["tags"] = "Use a list of words."
    elif isinstance(v, list) and (len(v) > TAGS_MAX or any(len(t) > TAG_MAX for t in v)):
        fields["tags"] = "Use at most %d tags of %d characters or fewer." % (TAGS_MAX, TAG_MAX)


def tags(value) -> list:
    """Tags as sent (the page trims and splits them), like the mock."""
    return list(value or [])


def user_exists(conn, user_id) -> dict | None:
    return conn.execute("select id, name from users where id = %s", (user_id,)).fetchone()


# ── duplicates and companies ──────────────────────────────────────────────────────────────────
def find_duplicates(conn, company=None, email=None, phone=None, except_id=None) -> list:
    """api.js findDuplicates: every active contact at the same normalized company, else with the
    same email, else the same phone, in id order. Each match carries its first reason. An Unconfirmed
    email or phone is empty here (bd/matching.py, #1070): a guess nobody checked never names a duplicate.

    "The same company" is every account the name stands for: those with that normalized name, and
    the account each merged-away one was merged into, or, when no account has the name, the
    survivor a renaming merge took it from (#811). After a merge the warning still names the people
    at the account a person typing that name joins."""
    key = normalize_company(company) if company else ""
    mail = str(email).strip().lower() if email else ""
    tel = to_e164(phone) if phone else None
    tests = []
    if key:
        tests.append(("co.id = any(%s)", _accounts_named(conn, key), "Same company name"))
    if mail:
        tests.append(("(c.email_lower = %s and not " + matching.email_unconfirmed("c") + ")", mail, "Same email"))
    if tel:
        tests.append(("(c.phone_e164 = %s and not " + matching.phone_unconfirmed("c") + ")", tel, "Same phone"))
    if not tests:
        return []
    case_sql = "case " + " ".join("when " + cond + " then %s::text" for cond, _v, _r in tests) + " end"
    params = []
    for _cond, value, reason in tests:
        params += [value, reason]
    where = ["co.archived_at is null"]       # nobody at an Archived account (#1017) is a duplicate
    params_where = []
    if except_id is not None:
        where.append("c.id <> %s")
        params_where.append(except_id)
    where.append("(" + " or ".join(cond for cond, _v, _r in tests) + ")")
    params_where += [v for _c, v, _r in tests]
    rows = conn.execute(
        "select c.id, c.name, co.name as company_name, c.city, " + case_sql + " as reason"
        " from contacts c join companies co on co.id = c.company_id"
        " where " + " and ".join(where) + " order by c.id",
        params + params_where).fetchall()
    return [serialize.duplicate_match(r, r["reason"]) for r in rows]


# A merged-away account (#811) is hidden, so nobody may join it: the find-or-create and an id both
# lead to the account it was merged into, followed to the end. A chain can never loop (nothing merges
# into a merged account), so the hop limit is only a guard.
#
# Every read that picks the account a person is written to takes the row FOR SHARE. A merge holds
# both accounts FOR UPDATE until it commits, so a person being added or moved at that moment waits
# for it, then reads the committed row, sees the mark and follows it; and a merge that starts after
# the read waits until the person is written, then moves them with everyone else. A plain read would
# hand back the losing account's id, and the person would land on a hidden account (review, #811).
# The duplicate warning (find_duplicates) is only a hint, so it reads without the lock.
#
# A merge that gives the survivor the other account's name (`name_from`) leaves the survivor's old
# name on no account. That name still leads to the survivor, through the merge's event, while the
# merge stands, so Add contact and the import do not make a new duplicate of it (verifier, #811).
# An account that really has the name always wins over that trail.
_COMPANY_COLUMNS = "id, name, city, industry, normalized_name, merged_into"
MAX_MERGE_HOPS = 100          # how far a chain of merges is followed (bd/potential_company.py too)
MERGED_EVENT = "company_merged"
UNDONE_EVENT = "company_merge_undone"


def _company_row(conn, company_id, lock=True):
    return conn.execute("select " + _COMPANY_COLUMNS + " from companies where id = %s"
                        + (" for share" if lock else ""), (company_id,)).fetchone()


def _survivor(conn, row, lock=True):
    hops = 0
    while row is not None and row["merged_into"] is not None and hops < MAX_MERGE_HOPS:
        row = _company_row(conn, row["merged_into"], lock)
        hops += 1
    return row


def merge_renames(conn) -> list:
    """Every merge that still stands (not undone) and renamed its survivor, newest first:
    [(name_before, survivor id)]. The one reading of the rename trail: Add contact follows it here
    and Potential BD Contacts' "already in BD" note follows it in bd/potential_company.py, so the two
    never disagree on where an old name leads."""
    rows = conn.execute(
        "select e.data->>'into' as into_id, e.data->>'name_before' as name_before from events e"
        " where e.kind = %s and e.data->>'name_before' is distinct from e.data->>'name_after'"
        " and not exists (select 1 from events x where x.kind = %s and (x.data->>'merge_id')::bigint = e.id)"
        " order by e.id desc", (MERGED_EVENT, UNDONE_EVENT)).fetchall()
    return [(r["name_before"], int(r["into_id"])) for r in rows if str(r["into_id"] or "").isdigit()]


def _renamed_into(conn, normalized_name: str):
    """The survivor's id of the newest merge, not undone, that renamed its survivor away from this
    normalized name; None when there is none."""
    for name_before, into in merge_renames(conn):
        if normalize_company(name_before) == normalized_name:
            return into
    return None


def _accounts_named(conn, normalized_name: str) -> list:
    """The ids of every account a company name stands for, read without a lock (find_duplicates)."""
    rows = conn.execute("select " + _COMPANY_COLUMNS + " from companies where normalized_name = %s",
                        (normalized_name,)).fetchall()
    if not rows:
        into = _renamed_into(conn, normalized_name)
        rows = [] if into is None else [_company_row(conn, into, lock=False)]
    ids = {r["id"] for r in (_survivor(conn, row, lock=False) for row in rows) if r is not None}
    return sorted(ids)


def lock_companies(conn, ids) -> dict:
    """Lock these companies FOR NO KEY UPDATE, in id order (so two callers never wait on each other in a
    ring), and return them by id: {id, name, normalized_name, merged_into, merged_at, archived_at}. 404 when
    one does not exist. A company move and a merge, Undo or Keep separate (#810, #811) take it first, and so does
    marking a Primary contact (#1015).

    NO KEY: a logged entry's insert takes a key share on the company (interactions.company_id, 037) while it holds
    its person FOR UPDATE; a full FOR UPDATE here would deadlock with it when the holder then moves or locks that
    person. Everything else this lock keeps out (moves, merges, a FOR SHARE read) still waits."""
    want = sorted(set(ids))
    rows = conn.execute("select id, name, normalized_name, merged_into, merged_at, archived_at"
                        " from companies where id = any(%s) order by id for no key update",
                        (want,)).fetchall()
    if len(rows) != len(want):
        raise errors.not_found(COMPANY_NOT_FOUND)
    return {r["id"]: r for r in rows}


def live_company(conn, normalized_name: str):
    """The oldest account with this normalized name that is not merged away; else, when only a
    merged-away account has the name, the account its merge leads to; else, when no account has it,
    the survivor a standing merge renamed away from it; else None.
    {id, name, city, industry, normalized_name}."""
    row = conn.execute("select " + _COMPANY_COLUMNS + " from companies where normalized_name = %s"
                       " order by merged_into is not null, id limit 1 for share", (normalized_name,)).fetchone()
    if row is None:
        into = _renamed_into(conn, normalized_name)
        row = None if into is None else _company_row(conn, into)
    row = _survivor(conn, row)
    return None if row is None else {k: row[k] for k in ("id", "name", "city", "industry", "normalized_name")}


def company_by_id(conn, company_id):
    cid = as_int(company_id)
    if paging.as_id(cid) is None:
        raise errors.not_found(COMPANY_NOT_FOUND)
    row = _survivor(conn, _company_row(conn, cid))
    if row is None:
        raise errors.not_found(COMPANY_NOT_FOUND)
    return {k: row[k] for k in ("id", "name", "city", "industry")}


def insert_company(conn, name: str, city=None, industry=None) -> dict:
    row = conn.execute(
        "insert into companies (name, normalized_name, city, industry) values (%s, %s, %s, %s)"
        " returning id, name, city, industry",
        (name, normalize_company(name), city or None, industry or None)).fetchone()
    return dict(row)


def resolve_company(conn, spec, extra=None) -> dict:
    """api.js resolveCompany: {"id": n} is that company (404 when unknown); {"name": "..."} is the
    company with the same normalized name, else a new one (city and industry from `extra`). A
    merged-away account is never the answer: either way leads to the account it was merged into."""
    if not isinstance(spec, dict):
        raise errors.bad_request("Pick or type a company.", {"company": "Required."})
    if spec.get("id") is not None:
        return company_by_id(conn, spec["id"])
    name = clean_name(spec.get("name")) if isinstance(spec.get("name"), str) else ""
    if not name:
        raise errors.bad_request("Pick or type a company.", {"company": "Required."})
    norm = normalize_company(name)
    # Find-or-create under a per-name lock, so concurrent adds never make two companies with one
    # normalized name (review finding DATA-2). The lock lasts until this transaction commits.
    lock_company_name(conn, norm)
    hit = live_company(conn, norm)
    if hit:
        return {k: hit[k] for k in ("id", "name", "city", "industry")}
    extra = extra or {}
    city = extra.get("city") if isinstance(extra.get("city"), str) else None
    industry = extra.get("industry") if isinstance(extra.get("industry"), str) else None
    return insert_company(conn, name, city, industry)


def company_spec_ok(spec) -> bool:
    if not isinstance(spec, dict):
        return False
    if spec.get("id") is not None:
        return as_int(spec["id"]) is not None
    return isinstance(spec.get("name"), str) and bool(clean_name(spec["name"]))


# ── create ────────────────────────────────────────────────────────────────────────────────────
def _default_owner(conn, actor):
    """api.js createContact: me when I am a salesperson, else the first salesperson, else me."""
    if actor and actor.get("role") == "salesperson":
        return actor["id"]
    row = conn.execute("select id from users where role = 'salesperson' and active order by id limit 1").fetchone()
    if row:
        return row["id"]
    return actor["id"] if actor else None


def validate_new(body: dict) -> dict:
    """The 400 fields of a new contact (POST /api/bd/contacts), {} when it is fine."""
    fields = {}
    if not isinstance(body.get("name"), str) or not body["name"].strip():
        fields["name"] = "Type the person's name."
    elif len(body["name"].strip()) > NAME_MAX:
        fields["name"] = too_long(NAME_MAX)
    if not company_spec_ok(body.get("company")):
        fields["company"] = "Pick or type a company."
    elif isinstance(body["company"].get("name"), str) and len(body["company"]["name"].strip()) > NAME_MAX:
        fields["company"] = too_long(NAME_MAX)
    cat = body.get("category") or "bd"
    if cat not in CATEGORIES:
        fields["category"] = "Use bd or maintenance."
    for key in TEXT_FIELDS:
        check_text(body, key, fields)
    for key in DATE_FIELDS + ("last_quote_date",):
        check_date(body, key, fields)
    check_tags(body, fields)
    f = body.get("frequency_per_year")
    if "frequency_per_year" in body and cat == "bd":
        # The key itself is refused, even as null (the mock reads it the same way).
        fields["frequency_per_year"] = BD_FREQUENCY_SENTENCE
    elif f is not None and (isinstance(f, bool) or not isinstance(f, (int, float))
                            or (isinstance(f, float) and not math.isfinite(f))):
        # 1e999 is a JSON number Python reads as infinity; the rounding below cannot take it.
        fields["frequency_per_year"] = "Use a number from 1 to 52."
    imp = body.get("importance")
    if imp not in (None, 0) and as_int(imp) not in (1, 2, 3):
        fields["importance"] = "Use 1, 2 or 3."
    if "confirmed" in body and body["confirmed"] is not None and not isinstance(body["confirmed"], bool):
        fields["confirmed"] = "Use true or false."
    for key in ("owner_id", "co_owner_id"):
        if body.get(key) is not None and as_int(body[key]) is None:
            fields[key] = "Pick a user."
    return fields


def create_contact(conn, actor, body: dict, source: str = "manual", detail: str | None = None,
                   account_industry: bool = True):
    """Insert a contact the way POST /api/bd/contacts does (validation, the duplicate hint, the
    company found or created, settings defaults, the "created" event). Returns
    (Contact, possible_duplicates). `source` is set by the caller, never by the request.

    A company that is an Archived account (found by id or by name, or the survivor a merged-away one leads
    to) is 409 "Restore <Company> first." with fields.company, and nothing is written (#1019): nobody joins
    a sleeping company. Every caller inherits it: Add contact, and Potential BD Contacts' Add to BD.

    `detail` replaces the history line's words for `source` (Add to BD, #1027: "Added from a
    proposal: <project>"). `account_industry=False` leaves the industry blank unless the body sends
    one, instead of copying the account's (Add to BD: spec #1022 decision 15)."""
    fields = validate_new(body)
    if fields:
        raise errors.bad_request(FIX, fields)
    if source not in SOURCES:
        raise ValueError("unknown contact source %r" % (source,))
    spec = body["company"]
    dup_company = spec.get("name") if isinstance(spec.get("name"), str) and spec.get("name").strip() else None
    if dup_company is None:
        dup_company = company_by_id(conn, spec.get("id"))["name"]
    dups = find_duplicates(conn, dup_company, body.get("email"), body.get("phone"), None)
    co = resolve_company(conn, spec, body)
    asleep = archived_name(conn, co["id"])
    if asleep is not None:
        raise restore_first(asleep, "company")

    owner_id = as_int(body.get("owner_id")) if body.get("owner_id") is not None else _default_owner(conn, actor)
    if body.get("owner_id") is not None and not user_exists(conn, owner_id):
        raise errors.bad_request("That owner does not exist.", {"owner_id": "Pick a user."})
    co_owner_id = as_int(body.get("co_owner_id")) if body.get("co_owner_id") is not None else None
    if co_owner_id is not None and not user_exists(conn, co_owner_id):
        raise errors.bad_request("That co-owner does not exist.", {"co_owner_id": "Pick a user."})

    cat = body.get("category") or "bd"
    settings = appsettings.load(conn)
    if cat == "bd":
        # A BD contact's number comes from the one BD cadence (the view derives it again live, so a
        # later change of the setting moves every BD contact; this stored value is only a record).
        freq = default_frequency(settings, "bd")
    else:
        freq = clamp_frequency(body.get("frequency_per_year"), default_frequency(settings, cat))
    dup_id, dup_reason = (dups[0]["contact_id"], dups[0]["reason"]) if dups else (None, None)
    raw_email = body.get("email")
    email = raw_email.strip() if raw_email else None

    row = conn.execute(
        "insert into contacts (company_id, name, title, email, phone, city, industry, lead_source, stage,"
        " category, account_type, owner_id, co_owner_id, frequency_per_year, confirmed, importance,"
        " next_step, next_step_date, promised_date, last_quote_date, duplicate_of, duplicate_reason,"
        " source, tags, notes)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,"
        " %s, %s, %s) returning id",
        (co["id"], body["name"].strip(), body.get("title") or None, email, body.get("phone") or None,
         body.get("city") or co.get("city") or None,
         body.get("industry") or (co.get("industry") if account_industry else None) or None,
         body.get("lead_source") or "Other/Misc", body.get("stage") or None, cat,
         body.get("account_type") or None, owner_id, co_owner_id, freq, body.get("confirmed") is True,
         as_int(body.get("importance")) or 1, body.get("next_step") or None,
         body.get("next_step_date") or None, body.get("promised_date") or None,
         body.get("last_quote_date") or None, dup_id, dup_reason, source,
         tags(body.get("tags")), body.get("notes") or "")).fetchone()
    kind, words = _CREATED_EVENT[source]
    log_event(conn, kind, actor=actor, contact_id=row["id"], detail=detail or words,
              data={"source": source, "company_id": co["id"]})
    return serialize.fetch_contact(conn, row["id"]), dups


# ── delete for good (#853) ────────────────────────────────────────────────────────────────────
# The kind of the one audit line a delete leaves (events.kind). recorder.py finds a deleted contact's
# unused Call clicks by it.
CONTACT_DELETED_KIND = "contact_deleted"
CLEARED_WITH_SOMEONE_DELETED = "Was flagged with a contact who was later deleted"


def erase_contact(conn, contact_id: int) -> list:
    """Erase a contact and everything that belongs only to them, on the caller's connection and in its
    transaction (DELETE /api/bd/contacts/{id} holds the locks, checks who may, and writes the audit
    line). Children first: the unknown calls attached to their calls (those hold the call's words), their
    missed-call drafts, suggestions, tasks (on any week's list), timeline events, call intents and calls
    (a call's summary bookkeeping goes with it, ON DELETE CASCADE), Find email's found details and runs
    (#998), the Potential BD Contacts row Add to BD made them from (#1027), then the contact. Anyone flagged as
    their possible duplicate loses the flag. The company stays, even with nobody left: its counts and
    dates are worked out from the people at it whenever they are read, so nothing is stored to
    recompute. An upload's integration event stays with its call link nulled by the schema: it holds no
    word of the call and keeps a resend from being filed again.

    The audit line names them beside their id, so nothing else may lead back to them by id or name: the
    audit rows that carry them only in data.contact_id (a call deleted earlier, a next step the call
    summary set) go too, and a "Not a duplicate" line on someone else's timeline keeps its event but
    loses their name and id.

    Returns the ids of their Call clicks not used yet, read before the erase, for the audit line."""
    params = {"contact_id": contact_id, "contact_id_text": str(contact_id),
              "cleared": CLEARED_WITH_SOMEONE_DELETED}
    unused_intent_ids = [r["id"] for r in conn.execute(
        "select id from call_intents where contact_id = %(contact_id)s and used_at is null order by id",
        params).fetchall()]
    conn.execute("delete from unmatched_calls where attached_interaction_id in"
                 " (select id from interactions where contact_id = %(contact_id)s)", params)
    conn.execute("delete from followup_drafts where contact_id = %(contact_id)s", params)
    conn.execute("delete from ai_recommendations where contact_id = %(contact_id)s", params)
    conn.execute("delete from tasks where contact_id = %(contact_id)s", params)
    conn.execute("delete from events where contact_id = %(contact_id)s", params)
    conn.execute("delete from events where contact_id is null and data->>'contact_id' = %(contact_id_text)s",
                 params)
    conn.execute("update events set detail = %(cleared)s, data = data - 'duplicate_of'"
                 " where kind = 'duplicate_cleared' and data->>'duplicate_of' = %(contact_id_text)s", params)
    conn.execute("delete from call_intents where contact_id = %(contact_id)s", params)
    conn.execute("delete from interactions where contact_id = %(contact_id)s", params)
    conn.execute("delete from found_details where contact_id = %(contact_id)s", params)
    conn.execute("delete from find_runs where contact_id = %(contact_id)s", params)
    # Potential BD Contacts' row for the person Add to BD made them from (#1027): their email, what was
    # typed, who added them and a snapshot with their name and projects. It goes, so their card is
    # untouched again (spec #1022 decision 14), rather than kept by ON DELETE SET NULL.
    conn.execute("delete from potential_contacts where contact_id = %(contact_id)s", params)
    conn.execute("update contacts set duplicate_of = null, duplicate_reason = null"
                 " where duplicate_of = %(contact_id)s", params)
    conn.execute("delete from contacts where id = %(contact_id)s", params)
    return unused_intent_ids


# ── delete an account and its people for good (#904) ─────────────────────────────────────────
# The kind of the one audit line an account's delete leaves. recorder.py reads it beside a contact's.
COMPANY_DELETED_KIND = "company_deleted"


def merged_family(conn, company_id: int) -> list:
    """[company_id] and then the ids of every account merged into it, directly or through another account
    merged into one of those (a merged-away account holds nobody since its merge), in id order. Only
    once they are all locked can no merge into one of them, or Undo of one, change the answer."""
    rows = conn.execute(
        "with recursive fam(id) as (select %s::bigint union select c.id from companies c join fam f"
        " on c.merged_into = f.id) select id from fam order by id <> %s, id", (company_id, company_id)).fetchall()
    return [r["id"] for r in rows]


def people_at(conn, company_ids: list, lock: bool = False) -> list:
    """Everyone at these accounts, archived and maintenance people too, whoever owns them: [{id, name}],
    by name, then id. With `lock`, FOR UPDATE, so an edit, move or delete of one of them waits."""
    return [{"id": r["id"], "name": r["name"]} for r in conn.execute(
        "select id, name from contacts where company_id = any(%s) order by lower(name) collate \"C\", id"
        + (" for update" if lock else ""), (list(company_ids),)).fetchall()]


def delete_check(family: list, people: list) -> str:
    """Who an account's delete takes, as one short token: the accounts (`family`, merged_family's) and
    the people (people_at's rows), by id. GET .../people hands it to the dialog and the DELETE must carry
    it back, so someone swapped for someone else (the count the same) stops the delete. Not a secret:
    anyone who may delete may ask for it."""
    who = "%s|%s" % (",".join(str(i) for i in sorted(family)), ",".join(str(p["id"]) for p in sorted(
        people, key=lambda p: p["id"])))
    return hashlib.sha256(who.encode("ascii")).hexdigest()[:32]


def erase_company(conn, family: list, people: list) -> list:
    """Erase an account (family[0]), the accounts merged into it (the rest of `family`) and every person
    at them (`people`, people_at's rows), on the caller's connection and in its transaction
    (DELETE /api/bd/contacts/accounts/{id} holds the locks, checks who may and writes the audit line).
    Each person goes as a contact deleted for good does (erase_contact). Then what is the accounts' own:
    their kept "not a duplicate" pairs, and the audit rows with no contact that name one of them by id
    and no account outside them (data.company_id and data.into: its merges and their Undo, its moves,
    stars and start weeks), so a merge's renamed-away name never leads Add contact to an account that is
    gone. A row that also names an account still there (a merge with it, undone) is that account's
    history too and stays. The audit lines of earlier deletes stay: each is the record of that delete.
    Returns the ids of the people's Call clicks not used yet, for the audit line."""
    unused = []
    for person in people:
        unused += erase_contact(conn, person["id"])
    ids = [str(i) for i in family]
    conn.execute("delete from account_pairs_kept where account_a = any(%(f)s) or account_b = any(%(f)s)",
                 {"f": list(family)})
    conn.execute("delete from events where contact_id is null and kind <> all(%(keep)s)"
                 " and (data->>'company_id' = any(%(ids)s) or data->>'into' = any(%(ids)s))"
                 " and coalesce(data->>'company_id', %(me)s) = any(%(ids)s) and coalesce(data->>'into', %(me)s) = any(%(ids)s)",
                 {"keep": [CONTACT_DELETED_KIND, COMPANY_DELETED_KIND], "ids": ids, "me": ids[0]})
    conn.execute("delete from companies where id = any(%s)", (list(family),))
    return sorted(unused)


# ── who owns an account (#810 Q33, Q41) ─────────────────────────────────────────────────────────
def pick_owner(people: list, talks: dict, sellers: set) -> tuple:
    """(owner UserRef or None, other_owners) of one account's people (contacts_summary rows). Only
    salespeople own an account (Q33): `sellers` is the ids of the salespeople among the owners.
    `talks` is {user_id: latest live talk they logged at the account}."""
    counts: dict = {}
    names: dict = {}
    for p in people:
        if p["owner_id"] in sellers:
            counts[p["owner_id"]] = counts.get(p["owner_id"], 0) + 1
            names[p["owner_id"]] = p["owner_name"]
    if not counts:
        return None, 0
    top = max(counts.values())
    tied = [uid for uid, n in counts.items() if n == top]
    talked = [uid for uid in tied if talks.get(uid) is not None]
    if talked:
        owner = max(talked, key=lambda uid: (talks[uid], -uid))
    else:
        owner = min(tied, key=lambda uid: (str(names[uid] or "").lower(), uid))
    return serialize.user_ref(owner, names[owner]), len(counts) - 1


def account_owners(conn, ids: list, category: str) -> dict:
    """{company id: (owner UserRef or None, other_owners, [contacts_summary row])}: each account's people
    on the `category` tab (by name, then id) and who owns the account (pick_owner). An Archived account
    (#1017) is worked out from everyone there all the same, so its owner can restore it: an archive is the
    company's, never one person's, so nobody there is left out for it."""
    people: dict = {i: [] for i in ids}
    talks: dict = {i: {} for i in ids}
    if ids:
        for p in conn.execute(
                serialize.CONTACT_SELECT + " where cs.company_id = any(%s)"
                " and cs.category = %s order by lower(cs.name) collate \"C\", cs.id", (ids, category)).fetchall():
            people[p["company_id"]].append(p)
        for t in conn.execute(
                "select c.company_id, i.user_id, max(i.occurred_at) as at from interactions i"
                " join contacts c on c.id = i.contact_id where c.company_id = any(%s)"
                " and i.counts_as_touch and i.user_id is not null and bd_date(i.occurred_at) <= bd_today()"
                " group by c.company_id, i.user_id", (ids,)).fetchall():
            talks[t["company_id"]][t["user_id"]] = t["at"]
    owners = sorted({p["owner_id"] for ps in people.values() for p in ps if p["owner_id"] is not None})
    sellers = {u["id"] for u in conn.execute(
        "select id from users where id = any(%s) and role = 'salesperson'", (owners,)).fetchall()} if owners else set()
    out = {}
    for i in ids:
        owner, others = pick_owner(people[i], talks[i], sellers)
        out[i] = (owner, others, people[i])
    return out


def account_owner_refs(conn, ids) -> dict:
    """{company id: the account's owner as a UserRef, or None}. The owner its BD tab row names, or its
    Maintenance tab row's when nobody there is on the BD tab (pick_owner); an Archived account's the same
    way, from everyone there (#1017). Account
    delete (#904), the Start week (#866), This Week's rows and the contact page all read it here, so the
    page offers an account's actions exactly to whom the routes let act."""
    ids = sorted(set(ids))
    bd = account_owners(conn, ids, "bd")
    maintenance = account_owners(conn, [i for i in ids if not bd[i][2]], "maintenance")
    return {i: bd[i][0] if bd[i][2] else maintenance[i][0] for i in ids}


def account_owner(conn, company_id) -> dict | None:
    """The account's owner as a UserRef, or None (account_owner_refs)."""
    return account_owner_refs(conn, [company_id])[company_id]


# ── an account's archive (#1017) ────────────────────────────────────────────────────────────────
def account_block(conn, company_id) -> dict:
    """The contact page's `account` (#1017): {"id", "name", "owner" (account_owner), "people" (everyone
    at it: the confirm's "<N> people"), "archived_at", "archived_by" (UserRef or null), "archive_reason"}."""
    row = conn.execute(
        "select co.id, co.name, co.archived_at, co.archived_by, u.name as archived_by_name, co.archive_reason,"
        " (select count(*) from contacts c where c.company_id = co.id)::integer as people"
        " from companies co left join users u on u.id = co.archived_by where co.id = %s", (company_id,)).fetchone()
    return {"id": row["id"], "name": row["name"], "owner": account_owner(conn, row["id"]), "people": row["people"],
            "archived_at": serialize.ts(row["archived_at"]),
            "archived_by": serialize.user_ref(row["archived_by"], row["archived_by_name"])
            if row["archived_by"] is not None else None,
            "archive_reason": row["archive_reason"]}


def archived_company_of(conn, contact_id):
    """(company id, name) when this person's company is an Archived account, else None."""
    row = conn.execute("select co.id, co.name from contacts c join companies co on co.id = c.company_id"
                       " where c.id = %s and co.archived_at is not null", (contact_id,)).fetchone()
    return (row["id"], row["name"]) if row else None


def archived_name(conn, company_id):
    """The company's name when it is an Archived account, else None. The callers hold the company FOR SHARE
    or FOR UPDATE already (resolve_company, lock_companies), so an archive cannot commit in between."""
    row = conn.execute("select name from companies where id = %s and archived_at is not null",
                       (company_id,)).fetchone()
    return row["name"] if row else None


def restore_first(name, field=None) -> errors.ApiError:
    """The 409 of a sleep-mode guard (#1019): "Restore <Company> first.", with `field` (when given) naming
    the control it belongs under, so a page shows it there and reads the contact again instead of
    offering to try once more."""
    message = RESTORE_FIRST % name
    return errors.ApiError(409, message, fields={field: message} if field else None)
