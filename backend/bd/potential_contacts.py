"""Potential BD Contacts (#1024, spec #1022): the people the tool sent a proposal to who are not in BD yet.

    from bd import potential_contacts
    potential_contacts.listing(since=None, state="all")
        -> {"items": [person, ...], "total": N, "freshness": word, "since": date}
    potential_contacts.correct(email_key, {"name"?, "company"?, "phone"?}) -> person     (#1026)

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
    `phone_e164` as any phone on the person's lines or the phone typed on their card. Any category, archived or not, at a merged-away
    account too. Those people are not listed. (Archived accounts get their own card in #1029: until
    then every match is a match, so nobody is ever added twice; `in_bd` hands back the matching
    contacts for that.)
  * THE CARD: name and phone as typed on the card, else from the newest line that has one; the
    proposals newest first; people newest proposal first. The company, its source ("typed" first) and
    the "<Company> is already in BD" note are bd/potential_company.py's (#1025, #1026).
  * DECISIONS AND CORRECTIONS live in bd.potential_contacts (migration 023), one row per person, made
    only once somebody corrects or decides about them: an untouched person has no row, and a skipped
    address never gets one. A row's state is the person's (`state_of`): to_review, added or
    not_a_bd_contact; an added person whose BD contact was deleted for good reads as never decided
    (spec decision 14). 023 copied the old per-project review's decisions in; the old candidates table
    is read by nothing here. Add to BD and Not a BD contact, and the decided tabs' snapshots when the
    proposal side is down, are #1027 and #1028's; today a decided person shows on their tab only while
    they are in the window.
  * A CORRECTION (`correct`, #1026): the name, company and phone typed on a To review card, saved for
    everyone. Only for a person on the list (or with a row, while the proposal list is offline); never a
    skipped address. A blank clears what was typed, so it needs something typed to clear.

THE PROPOSAL SIDE IS READ WITH NO BD CONNECTION HELD: the provider may wait on the portal, and BD's pool
is small, so `listing` and `correct` ask it first and only then check out a connection for the BD side.

Nothing here logs an email, a phone, a name, a company or a project: a list logs its counts and the
freshness word, a correction the names of the fields it changed. The provider's own failures are logged by bd/sent_proposals.py, by type only.
"""
from __future__ import annotations

import datetime as _dt
import logging
import re
from typing import Any, Iterable, Optional

from . import auth, bizdate, db, normalize, potential_company, sent_proposals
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


# ── already in BD ──────────────────────────────────────────────────────────────────────────────────
def in_bd(conn, emails: Iterable[str], phones: Iterable[str]) -> list:
    """The BD contacts any of these emails (lower-cased) or E.164 phones belong to: every category,
    archived or not, at any account (a merged-away one too). [{"id", "email_lower", "phone_e164",
    "archived_at", "company_id"}]."""
    emails, phones = sorted(set(emails)), sorted(set(phones))
    if not emails and not phones:
        return []
    return conn.execute(
        "select id, email_lower, phone_e164, archived_at, company_id from contacts"
        " where email_lower = any(%s) or phone_e164 = any(%s)", (emails, phones)).fetchall()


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


def _people(rows: list, cut: _dt.datetime, own_domains: tuple, logins: set) -> dict:
    """{key: [(sent, row), ...] newest first} for the rows inside the window, skipped addresses out."""
    by_key: dict = {}
    for r in rows:
        key = person_key(r.get("email"))
        sent = _sent(r.get("sent_at"))
        if key is None or sent is None or sent < cut or skipped(key, own_domains, logins):
            continue
        by_key.setdefault(key, []).append((sent, r))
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
def _card(key: str, lines: list, decision: Optional[dict], accounts) -> dict:
    """One person's card from their lines in the window ([(sent, row)] newest first, maybe none) and their
    row in bd.potential_contacts (or None). What a person typed comes first."""
    rows = [r for _s, r in lines]
    company, source, account = potential_company.card_company(key, accounts, typed=_typed(decision, "company"))
    state = state_of(decision)
    card = {"email": key, "name": _typed(decision, "name") or _first(rows, "name"),
            "phone": _typed(decision, "phone") or _first(rows, "phone"),
            "company": company, "company_source": source, "company_note": potential_company.note(account),
            "state": state, "proposals": [_proposal(r, s) for s, r in lines]}
    # added_by, decided_at and contact unset are serialize.potential_contact's empty values (one place)
    if state != TO_REVIEW:
        card["decided_at"] = decision["decided_at"]
    if state == ADDED:
        card["added_by"] = ({"id": decision["decided_by"], "name": decision["decided_by_name"]}
                            if decision["decided_by"] is not None else None)
        card["contact"] = {"id": decision["contact_id"], "name": decision["contact_name"]}
    return card


def _phones(lines: list, decision: Optional[dict]) -> set:
    """The person's phones as BD matches them (E.164): every line's, and the one typed on the card."""
    raw = [r.get("phone") for _s, r in lines] + [_typed(decision, "phone")]
    return {p for p in (to_e164(v) for v in raw if v) if p}


# ── the list ───────────────────────────────────────────────────────────────────────────────────────
def listing(since: _dt.date | None = None, state: str = ALL) -> dict:
    """The page's list (see the module's docstring). `since` is a date (that day's start, Central).
    The provider is asked BEFORE any BD connection is checked out (see the module's docstring)."""
    since = since or default_since()
    cut = bizdate.central_midnight(since)
    answer = sent_proposals.people(since=since)
    with db.connect() as conn:
        by_key = _people(answer["rows"], cut, _own_domains(), _logins(conn))
        decisions = _decisions(conn, by_key)
        phones = {k: _phones(lines, decisions.get(k)) for k, lines in by_key.items()}
        matches = in_bd(conn, by_key, set().union(*phones.values()) if phones else ())
        # nobody to list: BD's accounts are not read
        accounts = (potential_company.Accounts.load(conn, {normalize.email_domain(k) for k in by_key})
                    if by_key else None)
    known_emails = {m["email_lower"] for m in matches if m["email_lower"]}
    known_phones = {m["phone_e164"] for m in matches if m["phone_e164"]}
    items = [_card(key, lines, decisions.get(key), accounts) for key, lines in by_key.items()
             if key not in known_emails and not phones[key] & known_phones]
    items.sort(key=lambda p: p["email"])
    items.sort(key=lambda p: p["proposals"][0]["sent_at"], reverse=True)
    log.info("potential BD contacts: %d listed (%d decided), %d already in BD, provider %s",
             len(items), sum(1 for p in items if p["state"] != TO_REVIEW), len(by_key) - len(items),
             answer["freshness"])
    shown = [p for p in items if state == ALL or p["state"] == state]
    return {"items": shown, "total": len(shown), "freshness": answer["freshness"], "since": since}


# ── a correction (#1026) ───────────────────────────────────────────────────────────────────────────
CORRECTABLE = ("name", "company", "phone")


def correct(key: str, changes: dict) -> tuple[dict, bool]:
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
    to_review. The provider is asked first, with no BD connection held."""
    from . import errors

    since = default_since()
    answer = sent_proposals.people(since=since)
    with db.connect() as conn:
        logins = _logins(conn)
        if skipped(key, _own_domains(), logins):
            raise errors.not_found(NOT_ON_LIST)
        lines = _people(answer["rows"], bizdate.central_midnight(since), _own_domains(), logins).get(key, [])
        decision = conn.execute("select * from potential_contacts where email = %s for update", (key,)).fetchone()
        if state_of(decision) == ADDED:
            raise errors.conflict(ALREADY_ADDED)
        if state_of(decision) == NOT_A_BD_CONTACT:
            raise errors.conflict(ALREADY_SET_ASIDE)
        if decision is None or answer["freshness"] != "offline":
            if not lines or in_bd(conn, [key], _phones(lines, decision)):
                raise errors.not_found(NOT_ON_LIST)
        blanked = {k: CANT_BLANK for k, v in changes.items() if v is None and _typed(decision, k) is None}
        if blanked:
            raise errors.bad_request("Some fields need fixing.", blanked)
        _save(conn, key, changes)
        decision = _decisions(conn, [key])[key]
        now_in_bd = bool(in_bd(conn, [key], _phones(lines, decision)))
        accounts = potential_company.Accounts.load(conn, {normalize.email_domain(key)})
    log.info("potential BD contact corrected: %s%s", ", ".join(sorted(changes)), " (now in BD)" if now_in_bd else "")
    return _card(key, lines, decision, accounts), now_in_bd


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
