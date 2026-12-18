"""The company on a Potential BD Contacts card, and whether BD already has it (#1025, spec #1022).

    from bd import potential_company
    accounts = potential_company.Accounts.load(conn, domains)    # once per list, inside the BD connection
    company, source, account = potential_company.card_company(email, accounts)
    potential_company.note(account)            # "<Account> is already in BD" / "... is archived in BD", or None

THE COMPANY, the first that applies (the spec's "Company on the card"):
  * "typed": the company a person typed on the card (#1026, bd.potential_contacts), whatever the
    email says, free mail too. BD looks it up like any other name (`Accounts.named`) for the note, but
    the card shows it as typed;
  * "intake": the project's Company box (#1030), for the people bd.potential_contacts says it describes
    (the draft's own contact, and recipients of that proposal at the same non-free email domain), shown
    as typed on the intake and looked up like a typed company (`Accounts.named`) for the note;
  * "bd": the BD account whose people use the same email domain, following merges to the account a
    merged-away one was merged into. Every person counts, any category, archived or not (a match is a
    match, spec decision 2). Two accounts on one domain: the one with more people there, then the older.
    Also "bd": the name made from the domain (below) when it is a BD account's name (ALREADY IN BD):
    the card then shows the account as BD spells it, so Add to BD (#1027), which finds the company by
    that name the way Add contact does, joins that account and never makes a second one (story 32);
  * "email": a name made from the email's domain, best effort ("Acme Builders" from acmebuilders.com,
    "Switchgrass" from switchgrass.example.com), that BD has no account for;
  * "none": blank, for the person to type.
FREE MAIL NEVER GUESSES (spec decision 7): a free mail domain gives neither a BD account nor a name
(`free_mail`: normalize.FREE_MAIL_DOMAINS, which holds every one the spec lists and the KS/MO internet
providers, any address under one of them, and the big free providers in other countries, gmail.co.uk).
A project's name is never the company, not even a Direct job's (decided 4): nothing here reads one.

ALREADY IN BD: the company, cleaned the way Likely duplicate accounts cleans names (normalize.account_key:
"Cedarcrest Concrete" is "Cedar Crest Concrete", "Tallgrass Const" is "Tallgrass Construction, LLC"), is
the name of
  1. an account not merged away (the one with the very same normalized name first, then the oldest), else
  2. a merged-away account, which leads to the account it was merged into, however many merges on, else
  3. a name a merge that still stands renamed its survivor away from (the merge's event, as Add contact
     follows it in contacts_service).
`account` is that BD account, {"id", "name", "archived"}; the note names it as BD has it now, so whoever
adds the person sees the account they will join. A typed company (#1026) and the Company box (#1030) are
looked up the same way (`Accounts.named`).

AN ARCHIVED ACCOUNT (#1017) is found like any other (its people still name it by their email domain), and
`archived` is true: the note says "<Account> is archived in BD" instead (#1029, spec decision 1), and
bd.potential_contacts offers "Restore <Account> first" in place of Add to BD.

Reads only. Nothing here logs: a company name can name a person.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Optional

from . import contacts_service, matching, normalize

TYPED, INTAKE, BD, EMAIL, NONE = "typed", "intake", "bd", "email", "none"
SOURCES = (TYPED, INTAKE, BD, EMAIL, NONE)

# ── a name from an email domain ────────────────────────────────────────────────────────────────────
# RFC 2606's test domains: the name is the label in front of them (the fixtures' "switchgrass.example.com").
_RESERVED_SUFFIXES = (("example", "com"), ("example", "net"), ("example", "org"))
# A country's second level ("harborfloors.co.uk") and a state's ("kdot.ks.gov").
_SECOND_LEVEL = frozenset({"co", "com", "org", "net", "gov", "edu", "ac", "ltd", "plc"})

# Words split off the end of a run-together domain name ("acmebuilders" is "acme builders"), longest
# first. A best effort for the trades and the owners Treadwell bids to. A word only splits off when what
# is left in front is a word of three letters or more, or initials ("kc", "a1"), so "redesign" and
# "mainc" stay whole. Words that end too many real words ("city": velocity, electricity; "school":
# preschool; "dental": occidental) are left out.
_TAIL_WORDS = sorted({
    "builders", "builder", "building", "buildings", "construction", "constructors", "contracting",
    "contractors", "contractor", "group", "homes", "home", "development", "developers", "properties",
    "property", "realty", "partners", "enterprises", "industries", "management", "services", "solutions",
    "systems", "engineering", "engineers", "architects", "architecture", "design", "electric", "electrical",
    "mechanical", "plumbing", "roofing", "concrete", "flooring", "floors", "floor", "coatings", "coating",
    "paving", "painting", "logistics", "storage", "brewing", "brewery", "foods", "farms", "holdings",
    "investments", "capital", "ventures", "companies", "company", "schools", "district",
    "church", "hospital", "health", "medical", "clinic", "university", "college", "county",
    "restaurants", "restaurant", "hotels", "hotel", "apartments", "living",
    "llc", "pllc", "inc", "corp", "ltd",
}, key=len, reverse=True)
_SAID_AS = {"llc": "LLC", "pllc": "PLLC", "inc": "Inc", "corp": "Corp", "ltd": "Ltd"}
_RUN = re.compile(r"[a-z0-9]+")
_VOWEL = re.compile(r"[aeiouy]")
# The big free providers by the name they register in every country: gmail.co.uk, outlook.de, live.ca.
_FREE_MAIL_NAMES = frozenset({"gmail", "googlemail", "yahoo", "ymail", "hotmail", "outlook", "live", "msn", "aol",
                              "icloud", "protonmail", "gmx", "yandex"})


def _registered_label(domain: str) -> Optional[str]:
    """The name a domain was registered under: "acmebuilders" for mail.acmebuilders.com."""
    labels = [part for part in domain.split(".") if part]
    for suffix in _RESERVED_SUFFIXES:
        if tuple(labels[-len(suffix):]) == suffix:
            labels = labels[:-len(suffix)]
            break
    else:
        if len(labels) >= 3 and (len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL
                                 or labels[-1] in ("gov", "us") and len(labels[-2]) == 2):
            labels = labels[:-2]
            if len(labels) >= 2 and labels[-1] == "k12":          # olathe.k12.ks.us: the district
                labels = labels[:-1]
        else:
            labels = labels[:-1]
    return labels[-1] if labels else None


def free_mail(domain: Any) -> bool:
    """True for a free mail domain, which never gives a company: one on normalize.FREE_MAIL_DOMAINS, an
    address under one of them (mo.rr.com under rr.com), or a big free provider in another country."""
    labels = [part for part in str(domain or "").strip().lower().split(".") if part]
    if any(".".join(labels[i:]) in normalize.FREE_MAIL_DOMAINS for i in range(max(len(labels) - 1, 0))):
        return True
    return _registered_label(".".join(labels)) in _FREE_MAIL_NAMES if labels else False


def _splits_off(front: str) -> bool:
    return len(front) >= 3 or len(front) == 2 and (not front.isalpha() or not _VOWEL.search(front))


def _split(run: str) -> list:
    tail: list = []
    while True:
        for word in _TAIL_WORDS:
            if run.endswith(word) and _splits_off(run[:-len(word)]):
                tail.insert(0, word)
                run = run[:-len(word)]
                break
        else:
            return [run] + tail


def _said(word: str) -> str:
    if word in _SAID_AS:
        return _SAID_AS[word]
    if word.isalpha() and len(word) <= 4 and not _VOWEL.search(word):
        return word.upper()                       # "kc", "jb": initials
    return word[:1].upper() + word[1:]


def name_from_domain(domain: Any) -> Optional[str]:
    """A company name made from an email domain, or None (a free mail domain, or too little to go on)."""
    domain = str(domain or "").strip().lower()
    if not domain or free_mail(domain):
        return None
    label = _registered_label(domain)
    runs = _RUN.findall(label or "")
    if sum(len(r) for r in runs) < 2:
        return None
    return " ".join(_said(w) for run in runs for w in _split(run))


# ── BD's accounts ──────────────────────────────────────────────────────────────────────────────────
class Accounts:
    """BD's accounts as one list reads them: by cleaned name (following merges) and by the email domains
    of their people. Load once per list, with the BD connection the list holds."""

    def __init__(self, companies: Iterable, renamed: Iterable, on_domains: Iterable):
        """companies: rows {id, name, normalized_name, merged_into, archived_at?}; renamed: contacts_service.merge_renames;
        on_domains: rows {domain, company_id, n}, how many people of each account use each domain."""
        self._by_id = {r["id"]: r for r in companies}
        self._live: dict = {}
        self._merged: dict = {}
        for r in sorted(self._by_id.values(), key=lambda r: r["id"]):
            key = normalize.account_key(r["name"])
            if key:
                (self._live if r["merged_into"] is None else self._merged).setdefault(key, []).append(r)
        # [(the name's key, survivor id)], newest merge first
        self._renamed = [(normalize.account_key(before), into) for before, into in renamed]
        self._domains: dict = {}
        for r in on_domains:
            survivor = self._survivor(r["company_id"])
            if survivor is not None:
                counts = self._domains.setdefault(r["domain"], {})
                counts[survivor["id"]] = counts.get(survivor["id"], 0) + r["n"]

    @classmethod
    def load(cls, conn, domains: Iterable[str]) -> "Accounts":
        """`domains`: the email domains the list's people use (a free mail one is never looked up)."""
        wanted = sorted({d for d in domains if d and not free_mail(d)})
        companies = conn.execute("select id, name, normalized_name, merged_into, archived_at from companies").fetchall()
        # the domain as normalize.email_domain reads it: email_lower trims spaces only, so a stored tab or
        # line break after the address is left out here too. An Unconfirmed email names no account
        # (bd/matching.py, #1070).
        domain = "substring(c.email_lower from '@([^@[:space:]]+)[[:space:]]*$')"
        on_domains = conn.execute(
            "select " + domain + " as domain, c.company_id, count(*)::integer as n from contacts c"
            " where " + domain + " = any(%s) and not " + matching.email_unconfirmed("c") + " group by 1, 2",
            (wanted,)).fetchall() if wanted else []
        return cls(companies, contacts_service.merge_renames(conn), on_domains)

    def _survivor(self, company_id: Any) -> Optional[dict]:
        row, hops = self._by_id.get(company_id), 0
        while row is not None and row["merged_into"] is not None and hops < contacts_service.MAX_MERGE_HOPS:
            row, hops = self._by_id.get(row["merged_into"]), hops + 1
        return None if row is None or row["merged_into"] is not None else row

    @staticmethod
    def _ref(row: Optional[dict]) -> Optional[dict]:
        return None if row is None else {"id": row["id"], "name": row["name"],
                                         "archived": row.get("archived_at") is not None}

    def on_domain(self, domain: Optional[str]) -> Optional[dict]:
        """The account whose people use this email domain most (then the oldest), or None."""
        counts = self._domains.get(domain or "")
        if not counts:
            return None
        best = min(counts, key=lambda cid: (-counts[cid], cid))
        return self._ref(self._by_id[best])

    def named(self, name: Any) -> Optional[dict]:
        """The BD account a company name is (see the module's docstring), or None."""
        key = normalize.account_key(name)
        if not key:
            return None
        live = self._live.get(key)
        if live:
            same = [r for r in live if r["normalized_name"] == normalize.normalize_company(name)]
            return self._ref((same or live)[0])
        for r in self._merged.get(key, ()):
            survivor = self._survivor(r["id"])
            if survivor is not None:
                return self._ref(survivor)
        for before, into in self._renamed:
            if before == key:
                survivor = self._survivor(into)
                if survivor is not None:
                    return self._ref(survivor)
        return None


# ── the card ───────────────────────────────────────────────────────────────────────────────────────
def card_company(email: str, accounts: Accounts, typed: Optional[str] = None,
                 intake: Optional[str] = None) -> tuple:
    """(company, source, account) for the person at `email` (a person_key): see the module's docstring.
    `typed` (a company typed on the card, #1026) goes first; `intake` (the project's Company box, #1030,
    when it describes this person) right after it, looked up with accounts.named the same way."""
    if typed:
        return typed, TYPED, accounts.named(typed)
    if intake:
        return intake, INTAKE, accounts.named(intake)
    domain = normalize.email_domain(email)
    if not domain or free_mail(domain):
        return None, NONE, None
    account = accounts.on_domain(domain)
    if account is not None:
        return account["name"], BD, account
    guess = name_from_domain(domain)
    if not guess:
        return None, NONE, None
    account = accounts.named(guess)
    if account is not None:        # the account as BD spells it: Add by this name joins it (story 32)
        return account["name"], BD, account
    return guess, EMAIL, None


def note(account: Optional[dict]) -> Optional[str]:
    """The card's line about the company: "<Account> is already in BD", "<Account> is archived in BD" when
    it is an Archived account (#1029), or None when BD has no such account."""
    if account is None:
        return None
    return account["name"] + (" is archived in BD" if account.get("archived") else " is already in BD")
