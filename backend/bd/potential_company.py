"""The company on a Potential BD Contacts card, and whether BD already has it (#1025, spec #1022).

    from bd import potential_company
    accounts = potential_company.Accounts.load(conn, domains)    # once per list, inside the BD connection
    company, source, account = potential_company.card_company(email, accounts)
    potential_company.note(account)                              # "<Account> is already in BD", or None

THE COMPANY, the first that applies (the spec's "Company on the card"):
  * typed on the card (#1026, source "typed") and the project's Company box (#1030, source "intake")
    come with their own tickets and go in front of the rest, in `card_company`;
  * "bd": the BD account whose people use the same email domain, following merges to the account a
    merged-away one was merged into. Every person counts, any category, archived or not (a match is a
    match, spec decision 2). Two accounts on one domain: the one with more people there, then the older;
  * "email": a name made from the email's domain, best effort ("Acme Builders" from acmebuilders.com,
    "Switchgrass" from switchgrass.example.com);
  * "none": blank, for the person to type.
FREE MAIL NEVER GUESSES (spec decision 7): a free mail domain (normalize.FREE_MAIL_DOMAINS, which holds
every one the spec lists) gives neither a BD account nor a name. A project's name is never the company,
not even a Direct job's (decided 4): nothing here reads one.

ALREADY IN BD: the company, cleaned the way Likely duplicate accounts cleans names (normalize.account_key:
"Cedarcrest Concrete" is "Cedar Crest Concrete", "Tallgrass Const" is "Tallgrass Construction, LLC"), is
the name of
  1. an account not merged away (the one with the very same normalized name first, then the oldest), else
  2. a merged-away account, which leads to the account it was merged into, however many merges on, else
  3. a name a merge that still stands renamed its survivor away from (the merge's event, as Add contact
     follows it in contacts_service).
`account` is that BD account, {"id", "name"}; the note names it as BD has it now, so whoever adds the
person sees the account they will join. (An Archived account's "is archived in BD" is #1029's: `note` is
where it goes.)

Reads only. Nothing here logs: a company name can name a person.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Optional

from . import contacts_service, normalize

TYPED, INTAKE, BD, EMAIL, NONE = "typed", "intake", "bd", "email", "none"
SOURCES = (TYPED, INTAKE, BD, EMAIL, NONE)

_MAX_HOPS = 100

# ── a name from an email domain ────────────────────────────────────────────────────────────────────
# RFC 2606's test domains: the name is the label in front of them (the fixtures' "switchgrass.example.com").
_RESERVED_SUFFIXES = (("example", "com"), ("example", "net"), ("example", "org"))
# A country's second level ("harborfloors.co.uk") and a state's ("kdot.ks.gov").
_SECOND_LEVEL = frozenset({"co", "com", "org", "net", "gov", "edu", "ac", "ltd", "plc"})

# Words split off the end of a run-together domain name ("acmebuilders" is "acme builders"), longest
# first. A best effort for the trades and the owners Treadwell bids to; a word only splits off when at
# least two letters are left in front of it.
_TAIL_WORDS = sorted({
    "builders", "builder", "building", "buildings", "construction", "constructors", "contracting",
    "contractors", "contractor", "group", "homes", "home", "development", "developers", "properties",
    "property", "realty", "partners", "enterprises", "industries", "management", "services", "solutions",
    "systems", "engineering", "engineers", "architects", "architecture", "design", "electric", "electrical",
    "mechanical", "plumbing", "roofing", "concrete", "flooring", "floors", "floor", "coatings", "coating",
    "paving", "painting", "logistics", "storage", "brewing", "brewery", "foods", "farms", "holdings",
    "investments", "capital", "ventures", "companies", "company", "schools", "school", "district",
    "church", "hospital", "health", "medical", "dental", "clinic", "university", "college", "county",
    "city", "restaurants", "restaurant", "hotels", "hotel", "apartments", "living",
    "llc", "pllc", "inc", "corp", "ltd",
}, key=len, reverse=True)
_SAID_AS = {"llc": "LLC", "pllc": "PLLC", "inc": "Inc", "corp": "Corp", "ltd": "Ltd"}
_RUN = re.compile(r"[a-z0-9]+")
_VOWEL = re.compile(r"[aeiouy]")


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
        else:
            labels = labels[:-1]
    return labels[-1] if labels else None


def _split(run: str) -> list:
    tail: list = []
    while True:
        for word in _TAIL_WORDS:
            if run.endswith(word) and len(run) - len(word) >= 2:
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
    if not domain or domain in normalize.FREE_MAIL_DOMAINS:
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
        self._by_id = {r["id"]: r for r in companies}
        self._live: dict = {}
        self._merged: dict = {}
        for r in sorted(self._by_id.values(), key=lambda r: r["id"]):
            key = normalize.account_key(r["name"])
            if key:
                (self._live if r["merged_into"] is None else self._merged).setdefault(key, []).append(r)
        # [(the name's key, survivor id)], newest merge first
        self._renamed = [(normalize.account_key(r["name_before"]), int(r["into_id"])) for r in renamed
                         if str(r["into_id"] or "").isdigit()]
        self._domains: dict = {}
        for r in on_domains:
            survivor = self._survivor(r["company_id"])
            if survivor is not None:
                counts = self._domains.setdefault(r["domain"], {})
                counts[survivor["id"]] = counts.get(survivor["id"], 0) + r["n"]

    @classmethod
    def load(cls, conn, domains: Iterable[str]) -> "Accounts":
        """`domains`: the email domains the list's people use (a free mail one is never looked up)."""
        wanted = sorted({d for d in domains if d and d not in normalize.FREE_MAIL_DOMAINS})
        companies = conn.execute("select id, name, normalized_name, merged_into from companies").fetchall()
        renamed = conn.execute(
            "select e.data->>'name_before' as name_before, e.data->>'into' as into_id from events e"
            " where e.kind = %s and e.data->>'name_before' is distinct from e.data->>'name_after'"
            " and not exists (select 1 from events x where x.kind = %s and (x.data->>'merge_id')::bigint = e.id)"
            " order by e.id desc", (contacts_service.MERGED_EVENT, contacts_service.UNDONE_EVENT)).fetchall()
        on_domains = conn.execute(
            "select substring(email_lower from '@([^@]+)$') as domain, company_id, count(*)::integer as n"
            " from contacts where substring(email_lower from '@([^@]+)$') = any(%s) group by 1, 2",
            (wanted,)).fetchall() if wanted else []
        return cls(companies, renamed, on_domains)

    def _survivor(self, company_id: Any) -> Optional[dict]:
        row, hops = self._by_id.get(company_id), 0
        while row is not None and row["merged_into"] is not None and hops < _MAX_HOPS:
            row, hops = self._by_id.get(row["merged_into"]), hops + 1
        return None if row is None or row["merged_into"] is not None else row

    @staticmethod
    def _ref(row: Optional[dict]) -> Optional[dict]:
        return None if row is None else {"id": row["id"], "name": row["name"]}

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
def card_company(email: str, accounts: Accounts) -> tuple:
    """(company, source, account) for the person at `email` (a person_key): see the module's docstring.
    #1026's typed company and #1030's Company box go first, here, and are looked up with accounts.named."""
    domain = normalize.email_domain(email)
    if not domain or domain in normalize.FREE_MAIL_DOMAINS:
        return None, NONE, None
    account = accounts.on_domain(domain)
    if account is not None:
        return account["name"], BD, account
    guess = name_from_domain(domain)
    if guess:
        return guess, EMAIL, accounts.named(guess)
    return None, NONE, None


def note(account: Optional[dict]) -> Optional[str]:
    """The card's line about the company: "<Account> is already in BD", or None when BD has no such
    account."""
    return None if account is None else account["name"] + " is already in BD"
