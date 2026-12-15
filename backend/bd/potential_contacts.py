"""Potential BD Contacts (#1024, spec #1022): the people the tool sent a proposal to who are not in BD yet.

    from bd import potential_contacts
    potential_contacts.listing(since=None, state="all")
        -> {"items": [person, ...], "total": N, "freshness": word, "since": date}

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
    `phone_e164` as any phone on the person's lines. Any category, archived or not, at a merged-away
    account too. Those people are not listed. (Archived accounts get their own card in #1029: until
    then every match is a match, so nobody is ever added twice; `in_bd` hands back the matching
    contacts for that.)
  * THE CARD: name and phone from the newest line that has one; the proposals newest first; people
    newest proposal first. The company, its source and the "<Company> is already in BD" note are
    bd/potential_company.py's (#1025). Every person is `to_review` here; the decisions (Added, Not a
    BD contact) come with their own tickets (#1026 to #1028).

THE PROPOSAL SIDE IS READ WITH NO BD CONNECTION HELD: the provider may wait on the portal, and BD's pool
is small, so `listing` asks it first and only then checks out a connection for the BD side.

Nothing here logs an email, a phone, a name, a company or a project: one line with the counts and the
freshness word. The provider's own failures are logged by bd/sent_proposals.py, by type only.
"""
from __future__ import annotations

import datetime as _dt
import logging
import re
from typing import Any, Iterable

from . import auth, bizdate, db, normalize, potential_company, sent_proposals
from .phone import to_e164

log = logging.getLogger("bd.potential_contacts")

WINDOW_DAYS = 90

TO_REVIEW, ADDED, NOT_A_BD_CONTACT = "to_review", "added", "not_a_bd_contact"
STATES = (TO_REVIEW, ADDED, NOT_A_BD_CONTACT)
ALL = "all"

# Spec decision 7. Fixed in code, not a setting: Hanz adds a platform here.
SKIP_DOMAINS = ("buildingconnected.com", "isqft.com", "constructconnect.com", "planhub.com", "smartbidnet.com",
                "procore.com")
TREADWELL_DOMAIN = "wetreadwell.com"
SKIP_LOCAL_PARTS = frozenset({"noreply", "no-reply", "donotreply", "do-not-reply", "mailer-daemon",
                              "notifications", "notification"})
_NOT_IN_AN_ADDRESS = re.compile(r"[\s<>,;\"()\[\]]")


# ── who a row is ───────────────────────────────────────────────────────────────────────────────────
def person_key(email: Any) -> str | None:
    """The card's key: the address trimmed and lower-cased, or None when it is not one address (a
    display string or a list is not)."""
    s = str(email or "").strip().lower()
    at = s.rfind("@")
    return s if 0 < at < len(s) - 1 and not _NOT_IN_AN_ADDRESS.search(s) else None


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


# ── the list ───────────────────────────────────────────────────────────────────────────────────────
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


def listing(since: _dt.date | None = None, state: str = ALL) -> dict:
    """The page's list (see the module's docstring). `since` is a date (that day's start, Central).
    The provider is asked BEFORE any BD connection is checked out (see the module's docstring)."""
    since = since or default_since()
    cut = bizdate.central_midnight(since)
    answer = sent_proposals.people(since=since)
    with db.connect() as conn:
        by_key = _people(answer["rows"], cut, _own_domains(), _logins(conn))
        phones = {k: {p for p in (to_e164(r.get("phone")) for _s, r in lines) if p} for k, lines in by_key.items()}
        matches = in_bd(conn, by_key, set().union(*phones.values()) if phones else ())
        # nobody to list: BD's accounts are not read
        accounts = (potential_company.Accounts.load(conn, {normalize.email_domain(k) for k in by_key})
                    if by_key else None)
    known_emails = {m["email_lower"] for m in matches if m["email_lower"]}
    known_phones = {m["phone_e164"] for m in matches if m["phone_e164"]}
    items = []
    for key, lines in by_key.items():
        if key in known_emails or phones[key] & known_phones:
            continue
        rows = [r for _s, r in lines]
        company, source, account = potential_company.card_company(key, accounts)
        # added_by, decided_at and contact are left unset: serialize.potential_contact holds their empty
        # values (one place) until #1026 to #1028 fill them.
        items.append({"email": key, "name": _first(rows, "name"), "phone": _first(rows, "phone"),
                      "company": company, "company_source": source, "company_note": potential_company.note(account),
                      "state": TO_REVIEW, "proposals": [_proposal(r, s) for s, r in lines]})
    items.sort(key=lambda p: p["email"])
    items.sort(key=lambda p: p["proposals"][0]["sent_at"], reverse=True)
    log.info("potential BD contacts: %d to review, %d already in BD, provider %s",
             len(items), len(by_key) - len(items), answer["freshness"])
    shown = [p for p in items if state == ALL or p["state"] == state]
    return {"items": shown, "total": len(shown), "freshness": answer["freshness"], "since": since}
