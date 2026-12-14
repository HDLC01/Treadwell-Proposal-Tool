"""Special permissions: one TAB granted to one named person.

Hanz, 2026-10-27, on the Admin page's "What each role can see" matrix: a plain member sometimes
needs something only admins can do (Marisol editing an item's price breaks, bulk cost and coverage
basis) and making her an admin to get it hands her the users table, the bans and the tab policy
too. So: "a list of names and then the checkboxes".

ONE CHECKBOX PER TAB (Hanz, the same day: "why is special permissions only linked to items and
assemblies? It should be for the whole tab as well."). The first cut granted six separate abilities;
this replaces them. Ticking a tab for a person gives them:
  (a) THE TAB: it shows in their sidebar and its page opens even when their ROLE is unticked for it
      on the matrix - main.py subtracts these from the role's denied tabs for that one person; and
  (b) EVERY ADMIN-ONLY EDIT INSIDE IT: each grantable route names its tab in _require_grant.

THE KEYS ARE nav_access.TABS hrefs, every tab except the Admin page itself, in the matrix's order and
with its labels, followed by the ABILITIES that are not a tab (see the last paragraph). Users, roles, bans, the tab policy, these grants themselves, the digest, health and
stats stay admin-only and are not grantable on purpose: each of them is either a way to grant
yourself more, or a way to lock somebody else out.

SAME SHAPE AND POSTURE AS nav_access.py. A file on the data volume, not a table, so the recovery
for a grant given by mistake is one command with no SQL:

    docker exec treadwell-proposal-tool rm -f /app/data/special_permissions.json

An absent, empty or garbled file means NOBODY has a grant - which is exactly the behaviour before
this module existed. Unlike nav_access, the fail-safe direction here is CLOSED: a grant widens
access, so an unreadable file must not.

A failed WRITE raises (SpecialPermissionsWriteError), for nav_access's reason: an admin who thinks
they gave or took away a tab and did not has no way to find out.

A FILE SAVED BY THE SIX-ABILITY VERSION STILL WORKS: sanitize() reads each old ability key as the tab
it lived on (LEGACY_KEYS), so a grant ticked on staging before this change keeps its meaning.

ONE GRANT THAT IS NOT A TAB: "See full bank numbers" (#981, the 2026-12-14 privacy check). Any
signed-in account could reveal a customer's full routing and account numbers from the drawer, and
billing (Kylene) needs them while nobody else does. It cannot be a tab - the numbers live on the
Direct Projects board everybody works - so it is an ABILITY: one more column on the same card, after
the tabs, keyed by a plain word (BANK_NUMBERS) rather than an href. It opens no tab and no page; the
nav policy only ever subtracts tab hrefs, so the key passes through it untouched.
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
import os
import threading
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Dict, List, Tuple

import atomic_json
import nav_access

log = logging.getLogger("treadwell.special_permissions")

_DATA_DIR = Path(os.environ.get("DRAFTS_DB_PATH", "/app/data/drafts.db")).parent
_FILE = _DATA_DIR / "special_permissions.json"

_LOCK = threading.Lock()
_VERSION = 2

# Never grantable: the page where users, roles, the tab policy and these grants are edited.
NOT_GRANTABLE: Tuple[str, ...] = ("/admin.html",)

# The grantable tabs, in the matrix's own order.
TAB_KEYS: Tuple[str, ...] = tuple(h for h in nav_access.TABS if h not in NOT_GRANTABLE)

# The grants that are not a tab, after the tabs: the card's column header for each, and the words
# its tooltip shows in place of the href a tab column has.
BANK_NUMBERS = "bank_numbers"      # reveal a customer's full routing and account numbers (#981)
ABILITIES: Dict[str, str] = {BANK_NUMBERS: "See full bank numbers"}
ABILITY_HINTS: Dict[str, str] = {
    BANK_NUMBERS: "Press Show on a customer's deposit to see its full routing and account numbers",
}

# Everything grantable: the Admin page draws one checkbox column per entry, in this order.
KEYS: Tuple[str, ...] = TAB_KEYS + tuple(ABILITIES)

# Where each route group's admin-only edits live: the tab whose grant opens them. main.py passes the
# tab href to _require_grant; this is the one place that says which group belongs to which tab.
LIBRARY = "/library.html"          # item price breaks / bulk cost / coverage basis, the lists,
                                   # labor lines and calculator, condition defaults
MARKUP = "/markup.html"            # markup rules
NOTIFICATIONS = "/notifications.html"  # the Notification Sending roster
PROJECTS = "/portal.html"          # Delete a project (the Direct Projects board's drawer)

# The six abilities of the first cut, read as the tab each one lived on.
LEGACY_KEYS: Dict[str, str] = {
    "items_pricing": LIBRARY,
    "library_lists": LIBRARY,
    "condition_defaults": LIBRARY,
    "markup": MARKUP,
    "notify_recipients": NOTIFICATIONS,
    "delete_projects": PROJECTS,
}

EMPTY: Dict[str, Any] = {"version": _VERSION, "grants": {}, "updated_at": None, "updated_by": None}


class SpecialPermissionsWriteError(RuntimeError):
    """The grants could not be persisted, so nothing may act as though they were."""


def catalog() -> List[Dict[str, str]]:
    """Everything grantable, for the Admin page's column headers: each tab's label with its href as
    key, then each ability's words with its own key, no href (it opens no page) and a hint."""
    return ([{"key": href, "label": nav_access.TABS[href]["label"], "href": href}
             for href in TAB_KEYS]
            + [{"key": key, "label": label, "href": None, "hint": ABILITY_HINTS[key]}
               for key, label in ABILITIES.items()])


def _norm_email(value: Any) -> str:
    return str(value or "").strip().lower()


def _norm_key(value: Any) -> str:
    """A stored key as a grantable key, or "" - old ability keys and moved hrefs included."""
    raw = str(value or "").strip()
    if raw in LEGACY_KEYS:
        return LEGACY_KEYS[raw]
    if raw.lower() in ABILITIES:
        return raw.lower()
    href = raw.lower()
    if href and not href.startswith("/"):
        href = "/" + href
    href = nav_access.LEGACY_HREFS.get(href, href)
    return href if href in KEYS else ""


def sanitize(grants: Any) -> Dict[str, List[str]]:
    """The one authority on what a grants map may hold. Never raises; drops what it cannot use.

    Blank emails, unknown keys and duplicates go; an email with nothing left is dropped entirely.
    Old ability keys become their tab. Keys come back in KEYS order so a saved file is stable
    regardless of tick order.
    """
    out: Dict[str, List[str]] = {}
    if not isinstance(grants, dict):
        return out
    for email, keys in grants.items():
        who = _norm_email(email)
        if not who or isinstance(keys, (str, bytes)) or not isinstance(keys, Iterable):
            continue
        wanted = {_norm_key(k) for k in keys} | set(out.get(who, []))
        keep = [k for k in KEYS if k in wanted]
        if keep:
            out[who] = keep
    return out


def _read() -> Dict[str, Any]:
    if not _FILE.is_file():
        return dict(EMPTY, grants={})
    try:
        raw = json.loads(_FILE.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("not an object")
        return {"version": _VERSION, "grants": sanitize(raw.get("grants")),
                "updated_at": raw.get("updated_at") or None,
                "updated_by": raw.get("updated_by") or None}
    except Exception as exc:  # noqa: BLE001 - a bad file grants nothing; it never breaks a page
        log.warning("special permissions unreadable (%s); nobody has a grant", exc)
        return dict(EMPTY, grants={})


def load() -> Dict[str, Any]:
    """The whole store. Always a full dict; nobody granted anything when unset or unusable."""
    with _LOCK:
        return _read()


def save(grants: Any, by: str = "") -> Dict[str, Any]:
    """Persist a grants map and return the stored copy. Raises SpecialPermissionsWriteError."""
    clean = sanitize(grants)
    out = {"version": _VERSION, "grants": clean,
           "updated_at": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "updated_by": (by or "").strip() or None}
    with _LOCK:
        try:
            _DATA_DIR.mkdir(parents=True, exist_ok=True)
            atomic_json.write_json(_FILE, out, make_parent=False)
        except Exception as exc:  # noqa: BLE001
            raise SpecialPermissionsWriteError(str(exc)) from exc
    log.info("special permissions set by %s: %s", out["updated_by"] or "?",
             json.dumps(clean) if clean else "(none)")
    return out


def grants_for(email: Any) -> List[str]:
    """The keys this person holds (tab hrefs, then abilities), in KEYS order. [] for anyone not
    listed."""
    who = _norm_email(email)
    if not who:
        return []
    return list(load()["grants"].get(who, []))


def has(email: Any, key: str) -> bool:
    return key in KEYS and key in grants_for(email)
