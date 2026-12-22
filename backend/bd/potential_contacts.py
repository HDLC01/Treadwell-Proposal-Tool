"""Potential BD Contacts (#1024, spec #1022): the people the tool sent a proposal to who are not in BD yet.

    from bd import potential_contacts
    potential_contacts.listing(since=None, state="all")
        -> {"items": [person, ...], "total": N, "freshness": word, "since": date}
    potential_contacts.correct(email_key, {"name"?, "company"?, "phone"?}) -> person     (#1026)
    potential_contacts.add(email_key, actor, owner_id=None, as_maintenance=False)
        -> (person, Contact, possible duplicates)                                           (#1027, #1091)
    potential_contacts.add_all(project_id, [email_key, ...], actor, owner_id=None, as_maintenance=False)
        -> {"added", "skipped", "items", "possible_duplicates"}                             (#1094)
    potential_contacts.set_aside(email_key, actor) -> person                              (#1028)
    potential_contacts.move_back(email_key) -> (person, {"listed", "in_bd", "freshness"})  (#1028)
    potential_contacts.for_project(project_id) -> {"items", "total", "freshness"}           (#1031)
    (add, correct, set_aside and move_back take `project_id=` too: the drawer's, #1031)

The rows come from the sent-proposal people provider (bd/sent_proposals.py, which main.py registers at
startup): one row per (proposal, person). This module turns them into ONE CARD PER PERSON:

  * A PERSON is a lower-cased, trimmed email address (`email`, the card's key). A row with no usable
    address is nobody, and nor is a display string ("Mia <mia@...>") or a list of addresses.
  * THE WINDOW: proposals sent since `since` (default 90 days before today, Central), by the row's
    `sent_at` (the latest send). BD asks the provider for that window AND cuts the rows itself, so a
    provider that sends more never widens the list. A row whose `sent_at` cannot be read is left out.
  * SKIPPED (spec decision 7), never listed and never stored: a bid platform's or a notification
    sender's domain (SKIP_DOMAINS, a subdomain too), Treadwell's own domain and the tool's sign-in
    domain (every tool login is on it; exactly those, not their subdomains), a no-reply local part
    (SKIP_LOCAL_PARTS, "+tag" ignored), and
    the email of any BD login, active or not. A shared mailbox at a real company (estimating@, bids@)
    is kept: it reaches real people.
  * ALREADY IN BD (`in_bd`): a BD contact with the same email (case ignored), or failing that the same
    `phone_e164` as any phone on the person's lines or the phone typed on their card. Any category, at a
    merged-away account too. Those people are not listed. ONE rule, `_matches`, that every tab and every
    button reads. A contact's Unconfirmed email or phone (#1070,
    bd/matching.py) is no match: a person whose only match is a Nightly search guess stays in To review,
    and Add to BD makes a second contact with no flag. The flag comes when the guess is Confirmed, which
    runs the Possible duplicate check.
  * AN ARCHIVED ACCOUNT (#1029, spec decision 1, GLOSSARY.md "Archived account"): a person whose every
    BD match is at an Archived account is NOT in BD for this page (a match at a live account still makes
    them In BD). They show on To review, their card naming the account they are at ("<Company> is
    archived in BD", `archived_account`) and the BD contact they are (`archived_contact`). A new person
    whose card's company (typed, the Company box, or the email's domain) is an Archived account shows the
    same note and `archived_account`. `archived_account` carries the account's owner, so the page links
    "Restore <Company> first" to the Contacts page's Archived tab for the owner and BD admins only. Add to
    BD is refused for both with 409 "Restore <Company> first.", writing nothing (a BD contact's own check
    here, so a typed company never makes them a second contact; a new person's from create_contact, #1019),
    and Add never restores the company. Only Add is refused (spec decision 1 replaces Add to BD and nothing
    else): both may be set aside, moved back and corrected, so anyone with review_potential can clear the
    card or fix a typo. For a new person a company typed that is not archived brings Add back. After a
    restore the next load lists the BD contact as In BD again (off the page), and a new person's Add works.
  * THE CARD: name and phone as typed on the card, else from the newest line that has one; the
    proposals newest first; people newest proposal first. The company, its source ("typed" first) and
    the "<Company> is already in BD" note are bd/potential_company.py's (#1025, #1026).
  * THE COMPANY BOX (#1030): the provider passes the project's Company box on every row of a proposal
    and marks the draft's own contact's row (`is_contact`). It describes that contact (free mail too: the
    estimator typed it for them) and any other recipient of THAT proposal whose email is at the contact's
    domain, when that domain is no free mail one (_intake_for); nobody else. On the card it comes right
    after a typed company, from the newest proposal whose box describes the person (source "intake").
  * DECISIONS AND CORRECTIONS live in bd.potential_contacts (migration 023), one row per person, made
    only once somebody corrects or decides about them: an untouched person has no row, and a skipped
    address never gets one. A row's state is the person's (`state_of`): to_review, added or
    not_a_bd_contact. Deleting an added person's BD contact for good deletes their row too
    (contacts_service.erase_contact), so they read as never decided (spec decision 14); a row left added
    with no contact still reads so (state_of). 023 copied the old per-project review's decisions in; the old candidates table
    is read by nothing here.
  * AN ADDED PERSON (#1027) is listed whatever BD holds (their own BD contact matches them): in the
    window from their lines, else (out of the window, or the provider down) from the SNAPSHOT their add
    saved (`snapshot`: name, company, the newest five proposals; never a phone or an email).
  * A PERSON SET ASIDE (Not a BD contact, #1028) stays on Not added whatever is sent to them later, until
    Move back: in the window from their live lines (a new proposal shows on their card, and never puts
    them on To review), else from the snapshot the set-aside saved. Unlike an added person they are
    matched against BD like anyone: one who becomes a BD contact another way drops off Not added. From
    their lines that is by email, a line's phone or the typed phone; from their snapshot by email or the
    typed phone only, since a snapshot keeps no phone (spec "What BD stores").
  * A CORRECTION (`correct`, #1026): the name, company and phone typed on a To review card, saved for
    everyone. Only for a person on the list (or with a row, while the proposal list is offline); never a
    skipped address. A blank clears what was typed, so it needs something typed to clear.
  * ADD TO BD (`add`, #1027): BD's create-contact path makes the person a BD contact (owner `owner_for`:
    the first active salesperson by id unless the add names one, #1090,
    lead source "Proposal", the card's name, email, phone and company), and their row becomes added.
  * ADD AS MAINTENANCE (#1091, spec #1089): the same add with `as_maintenance`. On a company not in BD the
    person is made in the Maintenance category, which is what makes the new company a Maintenance account.
    On a company already in BD (the account the card's note names) the choice is ignored: the person joins
    the account as it is and takes its KIND (`account_kinds`: "bd" when anyone there is on the Contacts
    page's BD tab, else "maintenance"), decided inside the add under the company's lock. The card carries
    that kind (`account_kind`) so the page offers one "Add to <Company>" with a note naming it, and the
    decision's snapshot keeps what the person was added as (`added_as`) for the Added card.
  * ADD ALL (`add_all`, #1094, spec #1089): a project box's Add all to BD or Add all as maintenance, one
    request for the box. Each person named who is on that proposal is added the way one Add adds them
    (`_add_one`), each in their own transaction under their own lock, with the one owner the box picked;
    whoever a single Add would refuse is skipped with the reason, and the rest are still added.

THE PROJECT DRAWER (#1031, decided 8): a sent project's drawer on Direct Projects and GC Projects lists
that ONE proposal's people (`for_project`), whatever its age: the provider is asked for the window and,
when the project is not in it, for that one project too (`_read`), and the window widens back to the
project's send. Every person on it shows, in the portal's order, with their BD state: the page's three,
`in_bd` (a BD contact matches them, by the same rule, `_in_bd_contacts`; the card names that contact) and
`not_a_person` (a skipped address; nothing else about them is read, and nothing is stored). Add, a
correction, Not a BD contact and Move back take the drawer's `project_id` and widen the same way, so a
person on an old proposal can be decided from its drawer, and the page shows the decision (an added or
set-aside person shows from their snapshot when no proposal of theirs is in the window).

THE PROPOSAL SIDE IS READ WITH NO BD CONNECTION HELD: the provider may wait on the portal, and BD's pool
is small, so `listing`, `correct` and `add` ask it first and only then check out a connection for the BD
side.

Nothing here logs an email, a phone, a name, a company or a project: a list logs its counts and the
freshness word, a correction the names of the fields it changed, an add the ids of the new contact and
its owner. The provider's own failures are logged by bd/sent_proposals.py, by type only.
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
import re
from typing import Any, Iterable, Optional

from . import auth, bizdate, db, matching, normalize, potential_company, sent_proposals
from .phone import to_e164

log = logging.getLogger("bd.potential_contacts")

WINDOW_DAYS = 90

TO_REVIEW, ADDED, NOT_A_BD_CONTACT = "to_review", "added", "not_a_bd_contact"
STATES = (TO_REVIEW, ADDED, NOT_A_BD_CONTACT)
ALL = "all"

# The page's own words (spec "Errors keep the page's words").
NOT_ON_LIST = "That person is not on the review list."
ALREADY_ADDED = "Already added to BD."
ALREADY_SET_ASIDE = "Already marked as not a BD contact."
CANT_BLANK = "This came from the proposal, so it can't be left blank. Type a new one instead."
# One lock per person (pg_advisory_xact_lock's first key, next to normalize.COMPANY_LOCK_NS), taken by
# everything that changes a person's row (_lock_person): a person nobody decided about has no row to lock,
# and an Add, a correction, a set-aside and a Move back of one person must run one after the other.
PERSON_LOCK_NS = 728_100_323

# Spec decision 7. Fixed in code, not a setting: Hanz adds a platform here.
SKIP_DOMAINS = ("buildingconnected.com", "isqft.com", "constructconnect.com", "planhub.com", "smartbidnet.com",
                "procore.com")
TREADWELL_DOMAIN = "wetreadwell.com"
SKIP_LOCAL_PARTS = frozenset({"noreply", "no-reply", "donotreply", "do-not-reply", "mailer-daemon",
                              "notifications", "notification"})
_NOT_IN_AN_ADDRESS = re.compile(r"[\s<>,;\"()\[\]]")
MAX_EMAIL = 254   # the longest address there is; bd.potential_contacts' check holds the same


# ── who a row is ───────────────────────────────────────────────────────────────────────────────────
def person_key(email: Any) -> str | None:
    """The card's key: the address trimmed and lower-cased, or None when it is not one address (a
    display string, a list, or longer than any address can be is not)."""
    s = str(email or "").strip().lower()
    at = s.rfind("@")
    return s if 0 < at < len(s) - 1 and len(s) <= MAX_EMAIL and not _NOT_IN_AN_ADDRESS.search(s) else None


def _on_domain(domain: str, root: str) -> bool:
    return bool(root) and (domain == root or domain.endswith("." + root))


def skipped(key: str, own_domains: Iterable[str], logins: set) -> bool:
    """A relay, no-reply, Treadwell or BD-login address: never a Potential BD contact."""
    if key in logins:
        return True
    local, _, domain = key.rpartition("@")
    if local.split("+", 1)[0] in SKIP_LOCAL_PARTS:
        return True
    return domain in own_domains or any(_on_domain(domain, d) for d in SKIP_DOMAINS)


def _own_domains() -> tuple:
    return tuple({TREADWELL_DOMAIN, auth.sign_in_domain()} - {""})


def _logins(conn) -> set:
    return {r["email"] for r in conn.execute("select email from users").fetchall()}


# ── the window ─────────────────────────────────────────────────────────────────────────────────────
def default_since() -> _dt.date:
    return bizdate.add_days(bizdate.today_central(), -WINDOW_DAYS)


def _sent(v: Any) -> _dt.datetime | None:
    try:
        return bizdate.parse_ts(v) if v else None
    except (TypeError, ValueError, OverflowError):
        return None


_WORSE = {sent_proposals.LIVE: 0, sent_proposals.STALE: 1, sent_proposals.OFFLINE: 2}


def _read(project_id: Optional[str] = None, page_since: Optional[_dt.date] = None) -> tuple[list, _dt.date, str]:
    """The provider's rows, the window's first day and the freshness word, asked with no BD connection
    held. The window is the page's 90 days (`page_since`, else default_since); with a drawer's
    `project_id` (#1031, decided 8) the project's rows are in too (asked for on their own only when the
    window did not hold them, so a recent project costs one read) and the window opens on its oldest
    send, so its people are never cut. Two reads give the worse freshness word."""
    since = page_since or default_since()
    answer = sent_proposals.people(since=since)
    rows, freshness = answer["rows"], answer["freshness"]
    if project_id is None:
        return rows, since, freshness
    mine = [r for r in rows if str(r.get("project_id")) == project_id]
    if not mine:
        more = sent_proposals.people(project_id=project_id)
        mine = [r for r in more["rows"] if str(r.get("project_id")) == project_id]
        rows = rows + mine
        freshness = max(freshness, more["freshness"], key=_WORSE.__getitem__)
    for r in mine:
        sent = _sent(r.get("sent_at"))
        if sent is not None:
            since = min(since, bizdate.biz_date(sent))
    return rows, since, freshness


def _on_page(lines: list, page_since: _dt.date) -> bool:
    """Whether any of a person's lines is inside the page's own 90 days, from `page_since`: the same day
    the lines were read for, so a call that straddles Central midnight reads one window (a drawer's add or
    Move back widens the window for itself, never for the page)."""
    cut = bizdate.central_midnight(page_since)
    return any(sent >= cut for sent, _r in lines)


# ── already in BD ──────────────────────────────────────────────────────────────────────────────────
def in_bd(conn, emails: Iterable[str], phones: Iterable[str]) -> list:
    """The BD contacts any of these emails (lower-cased) or E.164 phones belong to: every category,
    archived or not, at any account (a merged-away one too). [{"id", "name", "email_lower", "phone_e164",
    "archived_at" (their company's, #1017), "company_id", "company_name"}]. An Unconfirmed email or phone is empty here
    (bd/matching.py, #1070): it reads null, so a guess nobody checked never hides a person, even on a row
    fetched for its other value (the caller matches each person against these columns)."""
    emails, phones = sorted(set(emails)), sorted(set(phones))
    if not emails and not phones:
        return []
    return conn.execute(
        "select c.id, c.name, " + matching.email("c") + " as email_lower, " + matching.phone("c") + " as phone_e164,"
        " co.archived_at, c.company_id, co.name as company_name from contacts c"
        " join companies co on co.id = c.company_id"
        " where c.email_lower = any(%s) or c.phone_e164 = any(%s)", (emails, phones)).fetchall()


def _matches(conn, people: dict) -> tuple[dict, dict]:
    """THE rule for "already in BD" (spec decisions 1 and 2), the one every tab, every button and the
    drawer read. Of `people` ({email key: their E.164 phones}), the keys whose email, or one of whose
    phones, is a BD contact's (in_bd), split in two:
      * in BD: {key: the BD contact {"id", "name"}} when any of those contacts is at a live account;
      * asleep (#1029): {key: {"id", "name", "company": {"id", "name"}}} when every one of them is at an
        Archived account: the person still shows, marked, and nobody adds them.
    The email's contact first, else a phone's; of several, the lowest id."""
    if not people:
        return {}, {}
    matches = sorted(in_bd(conn, people, set().union(*people.values())), key=lambda m: m["id"])
    live: dict = {}
    asleep: dict = {}
    for k, phones in people.items():
        mine = ([m for m in matches if m["email_lower"] == k]
                + [m for m in matches if m["phone_e164"] and m["phone_e164"] in phones])
        awake = [m for m in mine if m["archived_at"] is None]
        if awake:
            live[k] = {"id": awake[0]["id"], "name": awake[0]["name"]}
        elif mine:
            asleep[k] = {"id": mine[0]["id"], "name": mine[0]["name"],
                         "company": {"id": mine[0]["company_id"], "name": mine[0]["company_name"]}}
    return live, asleep


def _in_bd_contacts(conn, people: dict) -> dict:
    """Of `people`, {key: the BD contact} for the keys in BD (_matches, the one rule)."""
    return _matches(conn, people)[0]


def _in_bd_keys(conn, people: dict) -> set:
    """The keys of `people` already in BD (_matches, the one rule)."""
    return set(_in_bd_contacts(conn, people))


def _with_account_details(conn, cards: list) -> list:
    """Fills each card's `archived_account` with the account's owner (contacts_service.account_owner_refs,
    worked out from everyone there even while it is archived, the rule Restore itself checks): the page
    links "Restore <Company> first" to the Archived tab for the owner and BD admins only. Then each card's
    `account_kind` (#1091): the kind of the account its "<Company> is already in BD" note names
    (account_kinds), or None when it names none (or the account has nobody at it)."""
    from . import contacts_service

    ids = sorted({c["archived_account"]["id"] for c in cards if c.get("archived_account")})
    if ids:
        owners = contacts_service.account_owner_refs(conn, ids)
        for c in cards:
            if c.get("archived_account"):
                c["archived_account"]["owner"] = owners.get(c["archived_account"]["id"])
    live = sorted({c[_ACCOUNT_ID] for c in cards if c.get(_ACCOUNT_ID) is not None})
    kinds = account_kinds(conn, live) if live else {}
    for c in cards:
        c["account_kind"] = kinds.get(c.get(_ACCOUNT_ID))
    return cards


# ── an account's kind (#1091) ──────────────────────────────────────────────────────────────────────
BD_KIND, MAINTENANCE_KIND = "bd", "maintenance"
KINDS = (BD_KIND, MAINTENANCE_KIND)
# The card's private note of the live BD account its company note names (never serialized): _with_account_details
# reads it for `account_kind`.
_ACCOUNT_ID = "_account_id"


def account_kinds(conn, ids: Iterable[int]) -> dict:
    """{company id: its kind} for these accounts: "bd" when anyone there is on the Contacts page's BD tab
    (category bd), else "maintenance" (everyone there is on the Maintenance tab: that is what makes a
    Maintenance account, as a company move does). An account with nobody at it is on no tab and has no
    kind (None)."""
    ids = sorted(set(ids))
    if not ids:
        return {}
    rows = conn.execute("select company_id, bool_or(category = 'bd') as bd from contacts"
                        " where company_id = any(%s) group by company_id", (ids,)).fetchall()
    found = {r["company_id"]: (BD_KIND if r["bd"] else MAINTENANCE_KIND) for r in rows}
    return {i: found.get(i) for i in ids}


# ── the people in the window ───────────────────────────────────────────────────────────────────────
def _proposal(r: dict, sent: _dt.datetime) -> dict:
    return {"project_id": r.get("project_id"), "project_name": r.get("project_name"),
            "scope_name": r.get("scope_name"), "pipeline": r.get("pipeline"), "bid": r.get("bid"),
            "sent_at": sent, "outcome": r.get("outcome")}


def _first(lines: list, key: str) -> Any:
    for line in lines:
        v = str(line.get(key) or "").strip()
        if v:
            return v
    return None


def _contact_domains(rows: list) -> dict:
    """{project_id: the email domain of that proposal's draft contact}: the provider's `contact_domain`,
    on every row of the proposal whether or not the contact was a recipient, else the domain of the row
    it marks `is_contact`."""
    out: dict = {}
    for r in rows:
        pid = r.get("project_id")
        if pid is None:
            continue
        domain = str(r.get("contact_domain") or "").strip().lower() or None
        if domain is None and r.get("is_contact") is True:
            key = person_key(r.get("email"))
            domain = normalize.email_domain(key) if key is not None else None
        if domain:
            out[pid] = domain
    return out


def _intake_for(key: str, r: dict, contact_domains: dict) -> Optional[str]:
    """The project's Company box (#1030) when it describes the person at `key` on this proposal: they are
    the draft's own contact (free mail too: the estimator typed it for them), or their email is at the
    contact's domain and that domain is no free mail one. Anyone else gets None."""
    box = " ".join(str(r.get("company") or "").split())
    if not box:
        return None
    if r.get("is_contact") is True:
        return box
    domain = normalize.email_domain(key)
    if domain and not potential_company.free_mail(domain) and contact_domains.get(r.get("project_id")) == domain:
        return box
    return None


def _people(rows: list, cut: _dt.datetime, own_domains: tuple, logins: set) -> dict:
    """{key: [(sent, row), ...] newest first} for the rows inside the window, skipped addresses out. Each
    row is a copy carrying `intake`: the project's Company box when it describes this person (_intake_for),
    else None."""
    contact_domains = _contact_domains(rows)
    by_key: dict = {}
    for r in rows:
        key = person_key(r.get("email"))
        sent = _sent(r.get("sent_at"))
        if key is None or sent is None or sent < cut or skipped(key, own_domains, logins):
            continue
        by_key.setdefault(key, []).append((sent, dict(r, intake=_intake_for(key, r, contact_domains))))
    for key, lines in by_key.items():
        seen, kept = set(), []
        for sent, r in sorted(lines, key=lambda x: (x[0], str(x[1].get("project_id"))), reverse=True):
            pid = r.get("project_id")
            if pid is not None and pid in seen:
                continue
            seen.add(pid)
            kept.append((sent, r))
        by_key[key] = kept
    return by_key


# ── decisions (migration 023) ──────────────────────────────────────────────────────────────────────
def _decisions(conn, keys: Iterable[str]) -> dict:
    """{email: row} of bd.potential_contacts for these people, with the decider's and the BD contact's
    names. Only people somebody corrected or decided about have a row."""
    keys = sorted(set(keys))
    if not keys:
        return {}
    rows = conn.execute(
        "select p.*, u.name as decided_by_name, c.name as contact_name from potential_contacts p"
        " left join users u on u.id = p.decided_by left join contacts c on c.id = p.contact_id"
        " where p.email = any(%s)", (keys,)).fetchall()
    return {r["email"]: r for r in rows}


def state_of(decision: Optional[dict]) -> str:
    """A person's state. No row, or only a correction: to_review. An added person whose BD contact was
    deleted for good reads as never decided (spec decision 14): the Added card would point at nothing."""
    if decision is None or (decision["state"] == ADDED and decision["contact_id"] is None):
        return TO_REVIEW
    return decision["state"]


def _typed(decision: Optional[dict], key: str) -> Optional[str]:
    return (decision or {}).get(key) or None


# ── the card ───────────────────────────────────────────────────────────────────────────────────────
def _company_of(key: str, lines: list, decision: Optional[dict], accounts) -> tuple:
    """(company, source, account) for the card (bd/potential_company.card_company): what was typed on the
    card, then the newest of the person's proposals whose Company box describes them (#1030), then the
    guesses from the email."""
    return potential_company.card_company(key, accounts, typed=_typed(decision, "company"),
                                          intake=_first([r for _s, r in lines], "intake"))


def _card(key: str, lines: list, decision: Optional[dict], accounts, asleep: Optional[dict] = None) -> dict:
    """One person's card from their lines in the window ([(sent, row)] newest first, maybe none) and their
    row in bd.potential_contacts (or None). What a person typed comes first. `accounts` None (a card read
    from its snapshot, _snapshot_card) leaves the company to the caller. `asleep` (_matches, #1029): the
    BD contact at an Archived account the person is; the card names that account, whatever was typed or
    guessed. `archived_account` is filled with its owner by _with_account_details."""
    rows = [r for _s, r in lines]
    company, source, account = (_company_of(key, lines, decision, accounts)
                                if accounts is not None else (None, potential_company.NONE, None))
    state = state_of(decision)
    if asleep is not None and state != ADDED:
        company, source = asleep["company"]["name"], potential_company.BD
        account = dict(asleep["company"], archived=True)
    note = potential_company.note(account)
    if state == ADDED:
        # The company they were added with (their snapshot's), with no "<Company> is already in BD" note:
        # their own new contact would otherwise give the email's domain that account on the next load.
        snap = decision.get("snapshot") if isinstance(decision.get("snapshot"), dict) else {}
        if snap.get("company"):
            company = snap["company"]
            source = snap["company_source"] if snap.get("company_source") in potential_company.SOURCES else source
        note = None
    card = {"email": key, "name": _typed(decision, "name") or _first(rows, "name"),
            "phone": _typed(decision, "phone") or _first(rows, "phone"),
            "company": company, "company_source": source, "company_note": note,
            "state": state, "proposals": [_proposal(r, s) for s, r in lines]}
    if state != ADDED and account is not None and account.get("archived"):
        card["archived_account"] = {"id": account["id"], "name": account["name"], "owner": None}
        if asleep is not None:
            card["archived_contact"] = {"id": asleep["id"], "name": asleep["name"]}
    elif state != ADDED and account is not None:
        card[_ACCOUNT_ID] = account["id"]          # its kind is filled in by _with_account_details (#1091)
        card["account_name"] = account["name"]     # "Add to <Account>" names the account the person joins
    # added_by, set_aside_by, decided_at and contact unset are serialize.potential_contact's empty values
    # (one place)
    if state != TO_REVIEW:
        card["decided_at"] = decision["decided_at"]
        by = ({"id": decision["decided_by"], "name": decision.get("decided_by_name")}
              if decision["decided_by"] is not None else None)
        card["added_by" if state == ADDED else "set_aside_by"] = by
    if state == ADDED:
        card["contact"] = {"id": decision["contact_id"], "name": decision["contact_name"]}
        # What they were added as (#1091), from the snapshot the add saved; an add made before #1091 was
        # always a BD add, and its snapshot (or 023's copy of the old review) has no kind.
        snap = decision.get("snapshot") if isinstance(decision.get("snapshot"), dict) else {}
        card["added_as"] = snap.get("added_as") if snap.get("added_as") in KINDS else BD_KIND
    return card


def _phones(lines: list, decision: Optional[dict]) -> set:
    """The person's phones as BD matches them (E.164): every line's, and the one typed on the card."""
    raw = [r.get("phone") for _s, r in lines] + [_typed(decision, "phone")]
    return {p for p in (to_e164(v) for v in raw if v) if p}


# ── a decided card from its snapshot (#1027, #1028) ───────────────────────────────────────────────────
SNAPSHOT_PROPOSALS = 5     # the newest proposal lines a snapshot keeps (spec "What BD stores")
# The decided states whose people show from their snapshot when they are not in the window, or the
# proposal side is down: added people (#1027) and people set aside (#1028).
SNAPSHOT_STATES = (ADDED, NOT_A_BD_CONTACT)


def snapshot(card: dict) -> dict:
    """What a decision keeps of the card, so its tab reads when the proposal side is down: the name, the
    company and its source, and the newest SNAPSHOT_PROPOSALS proposals (sent_at as ISO text). Never a
    phone or an email (migration 023). An add also keeps `added_as` (#1091): "bd" or "maintenance"."""
    def money(v):
        try:
            return None if v is None or isinstance(v, bool) else float(v)
        except (TypeError, ValueError):
            return None

    return {"name": card.get("name"), "company": card.get("company"), "company_source": card.get("company_source"),
            "proposals": [dict(p, sent_at=bizdate.to_iso_central(p["sent_at"]), bid=money(p.get("bid")))
                          for p in card.get("proposals", ())[:SNAPSHOT_PROPOSALS]]}


def _snapshot_sent(v: Any) -> _dt.datetime | None:
    """A snapshot line's sent_at: an ISO timestamp, or (023's copy of the old review) a date, read as
    that day's start in Central."""
    day = bizdate.exact_date(v)
    return bizdate.central_midnight(day) if day is not None else _sent(v)


def _snapshot_card(decision: dict) -> dict:
    """A decided person's card when the provider gives no lines for them: what a person typed first,
    then the snapshot. The company's "already in BD" note is a live lookup, so it is left out here."""
    snap = decision.get("snapshot") if isinstance(decision.get("snapshot"), dict) else {}
    lines = []
    for p in snap.get("proposals") or ():
        sent = _snapshot_sent(p.get("sent_at")) if isinstance(p, dict) else None
        if sent is not None:
            lines.append((sent, p))
    lines.sort(key=lambda x: x[0], reverse=True)
    typed = _typed(decision, "company")
    company = typed or snap.get("company") or None
    source = potential_company.TYPED if typed else snap.get("company_source")
    card = _card(decision["email"], [], decision, None)
    card.update(name=_typed(decision, "name") or snap.get("name") or None, phone=_typed(decision, "phone"),
                company=company, company_note=None,
                company_source=source if source in potential_company.SOURCES and company else potential_company.NONE,
                proposals=[_proposal(p, s) for s, p in lines])
    return card


def _held_elsewhere(conn, listed: Iterable[str], own_domains: tuple, logins: set) -> list:
    """The people decided into SNAPSHOT_STATES who are not among `listed` (out of the window, or the
    provider down), with the decider's and the BD contact's names. An added row whose BD contact is
    gone is no longer added (state_of); a skipped address is never shown; a person set aside who is in BD
    now (_in_bd_keys, by their email or the phone typed on their card: a snapshot keeps no phone) is not
    shown either (#1028)."""
    rows = conn.execute(
        "select p.*, u.name as decided_by_name, c.name as contact_name from potential_contacts p"
        " left join users u on u.id = p.decided_by left join contacts c on c.id = p.contact_id"
        " where p.state = any(%s) and not (p.email = any(%s))", (list(SNAPSHOT_STATES), sorted(set(listed)))).fetchall()
    rows = [r for r in rows if state_of(r) in SNAPSHOT_STATES and not skipped(r["email"], own_domains, logins)]
    gone = _in_bd_keys(conn, {r["email"]: _phones([], r) for r in rows if r["state"] == NOT_A_BD_CONTACT})
    return [r for r in rows if r["email"] not in gone]


def _newest(card: dict) -> _dt.datetime:
    props = card.get("proposals") or ()
    return props[0]["sent_at"] if props else (card.get("decided_at") or _dt.datetime.min.replace(tzinfo=_dt.timezone.utc))


# ── the list ───────────────────────────────────────────────────────────────────────────────────────
def listing(since: _dt.date | None = None, state: str = ALL) -> dict:
    """The page's list (see the module's docstring). `since` is a date (that day's start, Central).
    The provider is asked BEFORE any BD connection is checked out (see the module's docstring).

    An ADDED person is listed whatever BD holds (their own BD contact matches them); everyone else who
    matches a BD contact is in BD and not listed, a person set aside too (#1028). Decided people the
    provider gives no lines for (out of the window, or the provider down) show from their snapshot
    (#1027, #1028)."""
    since = since or default_since()
    cut = bizdate.central_midnight(since)
    answer = sent_proposals.people(since=since)
    own = _own_domains()
    with db.connect() as conn:
        logins = _logins(conn)
        by_key = _people(answer["rows"], cut, own, logins)
        decisions = _decisions(conn, by_key)
        known, asleep = _matches(conn, {k: _phones(lines, decisions.get(k)) for k, lines in by_key.items()})
        # nobody to list: BD's accounts are not read
        accounts = (potential_company.Accounts.load(conn, {normalize.email_domain(k) for k in by_key})
                    if by_key else None)
        held = _held_elsewhere(conn, by_key, own, logins)
        items = _with_account_details(conn, [_card(key, lines, decisions.get(key), accounts, asleep.get(key))
                                    for key, lines in by_key.items()
                                    if state_of(decisions.get(key)) == ADDED or key not in known])
    from_snapshots = [_snapshot_card(d) for d in held]
    items += from_snapshots
    items.sort(key=lambda p: p["email"])
    items.sort(key=_newest, reverse=True)
    log.info("potential BD contacts: %d listed (%d decided, %d from a snapshot), %d already in BD, provider %s",
             len(items), sum(1 for p in items if p["state"] != TO_REVIEW), len(from_snapshots),
             len(by_key) - (len(items) - len(from_snapshots)), answer["freshness"])
    shown = [p for p in items if state == ALL or p["state"] == state]
    return {"items": shown, "total": len(shown), "freshness": answer["freshness"], "since": since}


# ── one project's people, for its drawer (#1031) ─────────────────────────────────────────────────
IN_BD, NOT_A_PERSON = "in_bd", "not_a_person"      # the drawer's two states beside the page's three


def for_project(project_id: str) -> dict:
    """The people a sent proposal went to, for Add to BD on its drawer: every one of them, in the
    portal's order (the primary first), whatever the proposal's age (decided 8), each marked. The page's
    states (to_review, added, not_a_bd_contact) as the page reads them; `in_bd` for a person already in
    BD (_in_bd_contacts, so a set-aside person who became a BD contact too; `contact` names the one they
    match, for its link); `not_a_person` for a skipped address (relay, no-reply, Treadwell's own, a BD
    login's), of whom only the email and the proposal's name for them are shown. A project the provider
    does not answer for (a Test, trashed or unknown one) lists nobody. Reads only."""
    rows, since, freshness = _read(project_id)
    own = _own_domains()
    order: list = []
    names: dict = {}
    for r in rows:
        key = person_key(r.get("email")) if str(r.get("project_id")) == project_id else None
        if key is not None and key not in names:
            order.append(key)
            names[key] = _first([r], "name")
    with db.connect() as conn:
        logins = _logins(conn)
        mine = set(order)
        by_key = _people([r for r in rows if person_key(r.get("email")) in mine],
                         bizdate.central_midnight(since), own, logins)
        decisions = _decisions(conn, by_key)
        matches, asleep = _matches(conn, {k: _phones(lines, decisions.get(k)) for k, lines in by_key.items()})
        accounts = (potential_company.Accounts.load(conn, {normalize.email_domain(k) for k in by_key})
                    if by_key else None)
        cards = _with_account_details(conn, [_card(key, lines, decisions.get(key), accounts, asleep.get(key))
                                    for key, lines in by_key.items()])
    cards = {c["email"]: c for c in cards}
    items = []
    for key in order:
        if skipped(key, own, logins):
            items.append({"email": key, "name": names[key], "company": None, "company_source": potential_company.NONE,
                          "company_note": None, "phone": None, "state": NOT_A_PERSON, "proposals": []})
            continue
        if key not in by_key:
            continue                     # a line whose send date cannot be read: nobody can be added from it
        decision = decisions.get(key)
        card = cards[key]
        if state_of(decision) != ADDED and key in matches:
            # the pop-up shows only the BD contact it links to: no phone, company guess or proposals,
            # which any BD role (a manager too) reads here
            card.update(state=IN_BD, contact=matches[key], decided_at=None, added_by=None, set_aside_by=None,
                        phone=None, company=None, company_source=potential_company.NONE, company_note=None,
                        proposals=[], archived_account=None, archived_contact=None, account_kind=None)
        items.append(card)
    log.info("potential BD contacts on one project: %d people (%d in BD, %d not a person), provider %s",
             len(items), sum(1 for p in items if p["state"] == IN_BD),
             sum(1 for p in items if p["state"] == NOT_A_PERSON), freshness)
    return {"items": items, "total": len(items), "freshness": freshness}


# ── the guard every change to a person takes ───────────────────────────────────────────────────────
def _lock_person(conn, key: str, rows: list, since: _dt.date, own: tuple) -> tuple[list, Optional[dict]]:
    """What every change to a person takes first (Add, a correction, a set-aside and Move back), on the
    caller's transaction: a skipped address is 404 NOT_ON_LIST; then the person's lock (PERSON_LOCK_NS),
    so two changes to one person run one after the other even when there is no row yet to lock; then
    their lines in the window (`rows`, the provider's, read before the connection) and their row FOR
    UPDATE. Answers (lines, row or None)."""
    from . import errors

    logins = _logins(conn)
    if skipped(key, own, logins):
        raise errors.not_found(NOT_ON_LIST)
    conn.execute("select pg_advisory_xact_lock(%s::integer, hashtext(%s::text))", (PERSON_LOCK_NS, key))
    lines = _people(rows, bizdate.central_midnight(since), own, logins).get(key, [])
    decision = conn.execute("select * from potential_contacts where email = %s for update", (key,)).fetchone()
    return lines, decision


def _hold(conn, key: str, rows: list, since: _dt.date, own: tuple) -> tuple[list, Optional[dict]]:
    """What Add, a correction and a set-aside (#1028) check first: _lock_person, then a decided person is
    409 with the page's words (an added person whose BD contact is gone reads as never decided). Answers
    (lines, row or None)."""
    from . import errors

    lines, decision = _lock_person(conn, key, rows, since, own)
    if state_of(decision) == ADDED:
        raise errors.conflict(ALREADY_ADDED)
    if state_of(decision) == NOT_A_BD_CONTACT:
        raise errors.conflict(ALREADY_SET_ASIDE)
    return lines, decision


# ── Add to BD (#1027) ──────────────────────────────────────────────────────────────────────────────
LEAD_SOURCE = "Proposal"           # written on every add, whatever the admins' list holds (decided 10)
HISTORY = "Added from a proposal: %s"
OWN_ADD = "A salesperson owns the people they add."
PICK_SALESPERSON = "Pick an active salesperson."
NO_SALESPERSON = "There is no active salesperson to own them."


def _sellers(conn) -> list:
    return [r["id"] for r in conn.execute(
        "select id from users where role = 'salesperson' and active order by id").fetchall()]


def owner_for(conn, actor: dict, owner_id: Any = None) -> int:
    """Who owns the contact Add makes, always an explicit id for the create path:
      * a salesperson: themselves (naming anyone else is 400);
      * an admin (or the super admin) or an assistant naming no owner: the first active salesperson by
        id (RJ today; the next one when his login is off), the one the page's Owner picker starts on
        (#1090, spec #1089: an admin's used to be the admin themselves);
      * an admin may name themselves or any active salesperson; an assistant any active salesperson.
    400 with `owner_id` for anyone else named, an id that is not one, or no active salesperson to pick."""
    from . import contacts_service, errors

    me = actor["id"]
    role = actor.get("role")
    if owner_id is None:
        if role == "salesperson":
            return me
        sellers = _sellers(conn)
        if not sellers:
            raise errors.bad_request(contacts_service.FIX, {"owner_id": NO_SALESPERSON})
        return sellers[0]
    oid = contacts_service.as_int(owner_id)
    if role == "salesperson":
        if oid != me:
            raise errors.bad_request(contacts_service.FIX, {"owner_id": OWN_ADD})
        return me
    if oid is not None and (oid in _sellers(conn) or (auth.is_admin(actor) and oid == me)):
        return oid
    raise errors.bad_request(contacts_service.FIX, {"owner_id": PICK_SALESPERSON})


def add(key: str, actor: dict, owner_id: Any = None, project_id: Optional[str] = None,
        as_maintenance: bool = False) -> tuple[dict, dict, list]:
    """Add to BD: makes the person on a To review card a BD contact through BD's create-contact path
    (contacts_service.create_contact, so the account's find-or-create under its lock, the
    possible-duplicate flag and the history line behave as Add contact does), and moves the card to
    Added. Answers (the card, the new Contact, the possible duplicates).

      * owner: owner_for; category: _join_target; source "proposal_tool"; lead source "Proposal"; the card's name,
        email (the key), phone and company. The company is the BD account the card named ("<Account> is
        already in BD", found by its cleaned name or the email domain) when there is one, so the person
        joins it; else the card's company by name, found or created. Industry and account type stay blank
        (decided 15); last quote date is the latest send (Central); the history line names the newest
        proposal's project.
      * refused, writing nothing: a skipped address or a person not on the list now 404 NOT_ON_LIST (with
        the provider down nobody is on it); a decided person 409 with the page's words (an added person
        whose BD contact is gone reads as never decided, and may be added again); a blank name or company
        400 with Add contact's field words; an owner owner_for refuses 400.
      * a person at an Archived account (#1029) is 409 "Restore <Company> first." with fields.company,
        writing nothing, and the company stays archived: a BD contact there (_matches' asleep) here, before
        anything else, so whatever company was typed on their card they are never made a second contact; a
        new person whose card's company is an Archived account by create_contact itself (#1019).

    THE CATEGORY (#1091, `_join_target`): a company already in BD gives its kind, whatever `as_maintenance`
    says: the person joins the account as it is. A company not in BD (or an account with nobody at it)
    takes the choice: "maintenance" with `as_maintenance`, else "bd". For a company the card names but BD
    does not have, the company's lock (the one create_contact's find-or-create takes) is held first and
    BD's accounts read again under it, so a company someone made a moment earlier, or is making right
    now, is joined with its kind, never made twice or split across the BD and Maintenance tabs. For an
    account, its row is locked before its kind is read, so a second add or a company move waits. A
    Maintenance person's follow-up is the per-category default (create_contact, 3 a year unless the admins
    changed it).

    Existing BD contacts are never changed (decided 11). The provider is asked first, with no BD
    connection held; one advisory lock per person makes a double press one contact and one 409. A
    drawer's `project_id` (#1031) widens the window to that proposal (_read), so a person on a proposal of
    any age is on the list for this add."""
    rows, since, _freshness = _read(project_id)
    with db.connect() as conn:
        card, contact, dups, category = _add_one(conn, key, actor, owner_id, rows, since, as_maintenance)
    # The owner is left out: it came in on the request (CodeQL py/log-injection), and the contact id leads to
    # it. The kind is one of two fixed words.
    log.info("potential BD contact added as %s: contact %d, %d possible duplicate(s)",
             MAINTENANCE_KIND if category == MAINTENANCE_KIND else BD_KIND, contact["id"], len(dups))
    return card, contact, dups


def _add_one(conn, key: str, actor: dict, owner_id: Any, rows: list, since: _dt.date, as_maintenance: bool,
             in_bd: str = NOT_ON_LIST) -> tuple[dict, dict, list, str]:
    """One person's add on the caller's transaction, every rule `add` lists (the provider's `rows` read
    before the connection, for the window from `since`). Answers (the card, the new Contact, the possible
    duplicates, the category). A person in BD now (their email or phone is a live BD contact's) is 404
    with `in_bd`'s words: a single Add keeps the page's NOT_ON_LIST, Add all says why (#1094)."""
    from . import contacts_service, errors

    lines, decision = _hold(conn, key, rows, since, _own_domains())
    live, asleep = _matches(conn, {key: _phones(lines, decision)}) if lines else ({}, {})
    if not lines:
        raise errors.not_found(NOT_ON_LIST)
    if key in live:
        raise errors.not_found(in_bd)
    if key in asleep:
        # a BD contact at an Archived account (#1029): never a second contact, the company stays archived
        raise contacts_service.restore_first(asleep[key]["company"]["name"], "company")
    owner = owner_for(conn, actor, owner_id)
    card, account, category, accounts = _join_target(conn, key, lines, decision, as_maintenance)
    newest = lines[0][1]
    body = {"name": card["name"],
            "company": {"id": account["id"]} if account else {"name": card["company"]},
            "email": key, "phone": card["phone"], "category": category, "lead_source": LEAD_SOURCE,
            "owner_id": owner, "last_quote_date": bizdate.iso_date(lines[0][0])}
    project = " ".join(str(newest.get("project_name") or "").split()) or "Untitled project"
    contact, dups = contacts_service.create_contact(conn, actor, body, source="proposal_tool",
                                                    detail=HISTORY % project, account_industry=False)
    conn.execute(
        "insert into potential_contacts (email, state, contact_id, decided_by, decided_at, snapshot)"
        " values (%s, 'added', %s, %s, bd_now(), %s::jsonb)"
        " on conflict (email) do update set state = 'added', contact_id = excluded.contact_id,"
        " decided_by = excluded.decided_by, decided_at = excluded.decided_at, snapshot = excluded.snapshot,"
        " updated_at = bd_now()",
        (key, contact["id"], actor["id"], json.dumps(dict(snapshot(card), added_as=category))))
    decision = _decisions(conn, [key])[key]
    return _card(key, lines, decision, accounts), contact, dups, category


# ── Add all, one project box at once (#1094) ─────────────────────────────────────────────────────────
MAX_BOX = 50                       # the most people one Add all names (a proposal goes to a handful)
IN_BD_NOW = "Already in BD."
NO_NAME = "No name yet. Edit their card first."
NO_COMPANY = "No company yet. Edit their card first."
LIST_DOWN = "The proposal list can't be reached right now. Nobody was added."
FIELD_WORDS = {"name": "Name", "company": "Company", "phone": "Phone", "email": "Email"}
EDIT_FIRST = "Edit their card first."


def _skip_words(e) -> str:
    """Why a person was skipped, in the page's words, from the refusal a single Add would give. A blank name
    or company has its own words; any other field (one too long, a phone Add contact refuses) names the
    field and says what Add contact said about it."""
    from . import contacts_service

    fields = e.fields or {}
    if e.status == 400:
        name, company = fields.get("name"), fields.get("company")
        if name is not None and name == contacts_service.validate_new({}).get("name"):
            return NO_NAME
        if company is not None and company == contacts_service.validate_new({}).get("company"):
            return NO_COMPANY
        for key, label in FIELD_WORDS.items():
            if fields.get(key):
                return "%s: %s %s" % (label, fields[key], EDIT_FIRST)
    if "owner_id" in fields:
        return fields["owner_id"]
    return e.message


def _current_card(conn, key: str, rows: list, since: _dt.date) -> Optional[dict]:
    """A skipped person's card as it is now (decided meanwhile, or still To review), read the way the list
    reads it; None for someone the list does not show: a skipped address, a person with neither a line in
    the window nor a decision, or one who is in BD now and was not added from the list (_matches)."""
    own = _own_domains()
    logins = _logins(conn)
    if skipped(key, own, logins):
        return None
    lines = _people(rows, bizdate.central_midnight(since), own, logins).get(key, [])
    decision = _decisions(conn, [key]).get(key)
    if not lines:
        return _snapshot_card(decision) if decision is not None and state_of(decision) in SNAPSHOT_STATES else None
    live, asleep = _matches(conn, {key: _phones(lines, decision)})
    if key in live and state_of(decision) != ADDED:
        return None
    accounts = potential_company.Accounts.load(conn, {normalize.email_domain(key)})
    return _with_account_details(conn, [_card(key, lines, decision, accounts, asleep.get(key))])[0]


def add_all(project_id: str, keys: list, actor: dict, owner_id: Any = None, as_maintenance: bool = False) -> dict:
    """Add all to BD / Add all as maintenance on one project box: every person in `keys` (person_keys, in
    the page's order, each once) who is on that proposal and still To review is added the way `add` adds one
    (_add_one: the same checks, owner, lead source, history line and account rule), each under their own
    company, everyone with the one owner. Answers {"added": [keys], "skipped": [{"email", "name",
    "reason"}], "items": [each person's card as it is now], "possible_duplicates": N}.

      * The provider is read ONCE, with no BD connection held; `project_id` widens the window (_read). With the
        proposal list offline nobody is on the list: 503 LIST_DOWN before anyone is touched.
      * The owner is checked first, on its own: a refusal is 400 and nobody is added.
      * Each person is their own transaction, under their own lock (_hold), so a double press or two people
        pressing at once add each person once: the second finds them added and skips them. A person's
        refusal rolls back only that person, and is a skip with the reason (_skip_words): a blank name or
        company, an Archived account, in BD now (IN_BD_NOW, where a single Add stops), added or set aside
        meanwhile. A key not on that proposal (in the window) is skipped NOT_ON_LIST, untouched, with their
        card as it is now when they are still a card (on another proposal), so the page keeps them."""
    from . import errors

    rows, since, freshness = _read(project_id)
    if freshness == sent_proposals.OFFLINE:
        raise errors.unavailable(LIST_DOWN)
    cut = bizdate.central_midnight(since)
    box = {person_key(r.get("email")) for r in rows
           if str(r.get("project_id")) == project_id and (_sent(r.get("sent_at")) or cut) >= cut}
    with db.connect() as conn:
        owner = owner_for(conn, actor, owner_id)
    added: list = []
    skipped_people: list = []
    cards: list = []
    dups = 0
    kinds = {BD_KIND: 0, MAINTENANCE_KIND: 0}
    for key in keys:
        if key not in box:
            with db.connect() as conn:
                card = _current_card(conn, key, rows, since)
            skipped_people.append({"email": key, "name": (card or {}).get("name"), "reason": NOT_ON_LIST})
            if card is not None:
                cards.append(card)
            continue
        try:
            with db.connect() as conn:
                card, _contact, found, category = _add_one(conn, key, actor, owner, rows, since, as_maintenance,
                                                           in_bd=IN_BD_NOW)
        except errors.ApiError as e:
            if e.status not in (400, 404, 409):
                raise
            with db.connect() as conn:
                card = _current_card(conn, key, rows, since)
            skipped_people.append({"email": key, "name": (card or {}).get("name"), "reason": _skip_words(e)})
            if card is not None:
                cards.append(card)
            continue
        added.append(key)
        cards.append(card)
        dups += 1 if found else 0
        kinds[MAINTENANCE_KIND if category == MAINTENANCE_KIND else BD_KIND] += 1
    log.info("potential BD contacts added from one proposal: %d added (%d as maintenance), %d skipped,"
             " %d possible duplicate(s)", len(added), kinds[MAINTENANCE_KIND], len(skipped_people), dups)
    return {"added": added, "skipped": skipped_people, "items": cards, "possible_duplicates": dups}


def _join_target(conn, key: str, lines: list, decision: Optional[dict], as_maintenance: bool) -> tuple:
    """(card, account or None, category, accounts) for an add (see add's THE CATEGORY). `account` is the BD
    account the person joins, by id; None makes create_contact find or create the card's company by name.
    `accounts` is BD's accounts as last read (potential_company.Accounts). Accounts.named reads every company
    (archived and merged-away ones too) by a looser key than its normalized name, so a company the card names
    that BD has is always found here.

    A company BD does not have yet: its name's lock first (the one create_contact's find-or-create takes),
    then BD's accounts read again under it. An account: its row locked FOR UPDATE (the lock a company move,
    a merge and another add take, contacts_service.lock_companies) before its kind is read, so two adds at
    an account with nobody at it, or an add during a company move, run one after the other and never split
    it across the BD and Maintenance tabs. Lock order: the person's, the company name's, the company row."""
    from . import contacts_service

    domain = {normalize.email_domain(key)}
    accounts = potential_company.Accounts.load(conn, domain)
    card = _card(key, lines, decision, accounts)
    _company, _source, account = _company_of(key, lines, decision, accounts)
    name = contacts_service.clean_name(card["company"]) if isinstance(card["company"], str) else ""
    if account is None and name:
        normalize.lock_company_name(conn, normalize.normalize_company(name))   # create_contact takes it again
        accounts = potential_company.Accounts.load(conn, domain)
        card = _card(key, lines, decision, accounts)
        _company, _source, account = _company_of(key, lines, decision, accounts)
    kind = None
    if account is not None:
        contacts_service.lock_companies(conn, [account["id"]])
        kind = account_kinds(conn, [account["id"]])[account["id"]]
    return card, account, kind or (MAINTENANCE_KIND if as_maintenance else BD_KIND), accounts


# ── a correction (#1026) ───────────────────────────────────────────────────────────────────────────
CORRECTABLE = ("name", "company", "phone")


def correct(key: str, changes: dict, project_id: Optional[str] = None) -> tuple[dict, bool]:
    """Saves what a person typed on a To review card, for everyone: `changes` holds some of name,
    company and phone, each a trimmed string or None (None clears what was typed, and the card shows the
    proposal's again). `key` is a person_key. Answers (the person's card, whether they now match a BD
    contact): a typed phone can be a BD contact's, and then the person leaves the list on the next load.

    A skipped address is 404 NOT_ON_LIST, always. A decided person is 409 with the page's words; an added
    person whose BD contact is gone reads as never decided, and the correction puts their row back to
    to_review. Otherwise the person must be on the list now (in the window, not in BD), else 404; only a
    person with a row may be corrected while the proposal list is offline (their card comes back with no
    proposals). A blank for a field with nothing typed is 400 CANT_BLANK: it would change nothing and
    say "Saved". Nothing is written on any refusal. The first correction makes the person's row, in
    to_review. The provider is asked first, with no BD connection held; the person's lock (_hold) makes a
    correction and an Add of one person run one after the other, so Add never reads a card a correction is
    still changing. A drawer's `project_id` (#1031) widens the window to that proposal (_read)."""
    from . import errors

    rows, since, freshness = _read(project_id)
    with db.connect() as conn:
        lines, decision = _hold(conn, key, rows, since, _own_domains())
        if decision is None or freshness != sent_proposals.OFFLINE:
            if not lines or key in _in_bd_keys(conn, {key: _phones(lines, decision)}):
                raise errors.not_found(NOT_ON_LIST)
        blanked = {k: CANT_BLANK for k, v in changes.items() if v is None and _typed(decision, k) is None}
        if blanked:
            raise errors.bad_request("Some fields need fixing.", blanked)
        _save(conn, key, changes)
        decision = _decisions(conn, [key])[key]
        live, asleep = _matches(conn, {key: _phones(lines, decision)})
        now_in_bd = key in live
        accounts = potential_company.Accounts.load(conn, {normalize.email_domain(key)})
        card = _with_account_details(conn, [_card(key, lines, decision, accounts, asleep.get(key))])[0]
    log.info("potential BD contact corrected: %s%s", ", ".join(sorted(changes)), " (now in BD)" if now_in_bd else "")
    return card, now_in_bd


def _save(conn, key: str, changes: dict) -> None:
    """Insert or update the person's row with `changes`, back in to_review (the row was to_review, or an
    added row whose BD contact is gone). Never touches a decided row: a decision that lands between the
    check and here leaves the row as it is, and the 409 names the decision the row holds."""
    from psycopg import sql

    from . import errors

    cols = [c for c in CORRECTABLE if c in changes]
    statement = sql.SQL(
        "insert into potential_contacts (email, {cols}) values (%(email)s, {vals})"
        " on conflict (email) do update set {sets}, state = 'to_review', contact_id = null, decided_by = null,"
        " decided_at = null, snapshot = null, updated_at = bd_now()"
        " where potential_contacts.state = 'to_review'"
        " or (potential_contacts.state = 'added' and potential_contacts.contact_id is null)"
        " returning email").format(
        cols=sql.SQL(", ").join(sql.Identifier(c) for c in cols),
        vals=sql.SQL(", ").join(sql.Placeholder(c) for c in cols),
        sets=sql.SQL(", ").join(sql.SQL("{c} = excluded.{c}").format(c=sql.Identifier(c)) for c in cols))
    if conn.execute(statement, {"email": key, **{c: changes[c] for c in cols}}).fetchone() is None:
        held = conn.execute("select state from potential_contacts where email = %s", (key,)).fetchone()
        raise errors.conflict(ALREADY_SET_ASIDE if held and held["state"] == NOT_A_BD_CONTACT else ALREADY_ADDED)


# ── Not a BD contact and Move back (#1028) ─────────────────────────────────────────────────────────
ALREADY_ON_TO_REVIEW = "That person is already on To review."


def set_aside(key: str, actor: dict, project_id: Optional[str] = None) -> dict:
    """Not a BD contact: the person on a To review card goes to Not added for good (GLOSSARY "Not a BD
    contact"). Their row becomes not_a_bd_contact with who (`actor`) and when, and a snapshot of the card
    (name, company, the newest five proposals; never a phone or an email) so the Not added tab reads when
    the proposal side is down. What was typed on the card stays. A later proposal to them never brings them
    back to To review (`listing`); only Move back does. Answers the card, now on Not added.

    Refused, writing nothing, as Add is (_hold, then the list): a skipped address or a person not on the
    list now 404 NOT_ON_LIST (no proposal in the window, already in BD, or the proposal list offline); a
    decided person 409 with the page's words. A person at an Archived account may be set aside (#1029: only
    Add is refused); a BD contact there keeps the account's name on the card it saves. The provider
    is asked first, with no BD connection held; the person's lock makes it wait for an Add or a correction
    of the same person. A drawer's `project_id` (#1031) widens the window to that proposal (_read)."""
    from . import errors

    rows, since, _freshness = _read(project_id)
    with db.connect() as conn:
        lines, decision = _hold(conn, key, rows, since, _own_domains())
        live, asleep = _matches(conn, {key: _phones(lines, decision)}) if lines else ({}, {})
        if not lines or key in live:
            raise errors.not_found(NOT_ON_LIST)
        accounts = potential_company.Accounts.load(conn, {normalize.email_domain(key)})
        card = _card(key, lines, decision, accounts, asleep.get(key))
        conn.execute(
            "insert into potential_contacts (email, state, decided_by, decided_at, snapshot)"
            " values (%s, 'not_a_bd_contact', %s, bd_now(), %s::jsonb)"
            " on conflict (email) do update set state = 'not_a_bd_contact', contact_id = null,"
            " decided_by = excluded.decided_by, decided_at = excluded.decided_at, snapshot = excluded.snapshot,"
            " updated_at = bd_now()",
            (key, actor["id"], json.dumps(snapshot(card))))
        decision = _decisions(conn, [key])[key]
        card = _with_account_details(conn, [_card(key, lines, decision, accounts, asleep.get(key))])[0]
    log.info("potential BD contact set aside: %d proposal(s) on the card", len(lines))
    return card


def move_back(key: str, project_id: Optional[str] = None) -> tuple[dict, dict]:
    """Move back: a person set aside goes back to To review, as if never decided, with what was typed on
    their card kept (their row back to to_review with no decider, date or snapshot; with nothing typed
    the row goes, since an untouched person has none). Answers (their card, {"listed", "in_bd",
    "freshness"}): `listed`, whether they are on To review now (a proposal in the window and not in BD);
    `in_bd`, whether they match a BD contact (_in_bd_keys), so never will be; and the provider's freshness
    word. With the proposal list offline, or out of the window, they come back with no proposals and are
    not listed until a proposal in the window lists them again.

    Refused, writing nothing: a skipped address 404 NOT_ON_LIST; an added person 409 ALREADY_ADDED; a
    person not set aside 409 ALREADY_ON_TO_REVIEW when they are on the list now, else 404 NOT_ON_LIST.
    The provider is asked first, with no BD connection held; the person's lock (_lock_person). A drawer's
    `project_id` (#1031) widens the window to that proposal (_read); `listed` is still the page's To review,
    so a person only on a proposal older than its 90 days comes back to the drawer and not the page."""
    from . import errors

    page_since = default_since()
    rows, since, freshness = _read(project_id, page_since)
    with db.connect() as conn:
        lines, decision = _lock_person(conn, key, rows, since, _own_domains())
        state = state_of(decision)
        if state == ADDED:
            raise errors.conflict(ALREADY_ADDED)
        if state != NOT_A_BD_CONTACT:
            if lines and key not in _in_bd_keys(conn, {key: _phones(lines, decision)}):
                raise errors.conflict(ALREADY_ON_TO_REVIEW)
            raise errors.not_found(NOT_ON_LIST)
        if any(_typed(decision, k) for k in CORRECTABLE):
            conn.execute("update potential_contacts set state = 'to_review', contact_id = null, decided_by = null,"
                         " decided_at = null, snapshot = null, updated_at = bd_now() where email = %s", (key,))
        else:
            conn.execute("delete from potential_contacts where email = %s", (key,))
        decision = _decisions(conn, [key]).get(key)
        live, asleep = _matches(conn, {key: _phones(lines, decision)})
        now_in_bd = key in live
        listed = _on_page(lines, page_since) and not now_in_bd
        accounts = potential_company.Accounts.load(conn, {normalize.email_domain(key)})
        card = _with_account_details(conn, [_card(key, lines, decision, accounts, asleep.get(key))])[0]
    log.info("potential BD contact moved back: %s", "on To review" if listed
             else "in BD" if now_in_bd else "not listed until a new proposal")
    return card, {"listed": listed, "in_bd": now_in_bd, "freshness": freshness}
