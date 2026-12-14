"""The people on the proposal tool's sent proposals, as BD reads them (#1023, spec #1022).

Potential BD Contacts lists everyone the tool has sent a proposal to. Only the proposal tool's main
app can read its drafts and the portal's sent proposals (BD's database login cannot), so main.py
hands BD a PROVIDER at startup (set_provider(main._sent_proposal_people)), the way it hands the call
summary worker its Claude runner. BD never imports main.py. BD calls it inside a request: no HTTP hop
and no service token between the two.

    from bd import sent_proposals
    sent_proposals.people(since=<date or datetime>)   # or project_id=<draft id>, which ignores since

answers {"rows": [...], "freshness": "live" | "stale" | "offline"}, one row per (proposal, person):
project_id, project_name, scope_name, pipeline ("direct" or "gc"), bid, sent_at (the latest send),
outcome ("Won", "Lost" or "Waiting"), email, name, phone. The provider reads only; it writes nothing.

With nothing registered (a BD-only test, a start-up that has not run), or a provider that raises, the
answer is empty and "offline", so a page built on it shows its note instead of breaking. The log line
for that carries the exception's TYPE only: an error's text can quote a row, and no email, phone or
name may reach a log.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Optional

log = logging.getLogger("bd.sent_proposals")

_PROVIDER: Optional[Callable[..., Dict[str, Any]]] = None

OFFLINE = "offline"


def set_provider(fn: Optional[Callable[..., Dict[str, Any]]]) -> None:
    """main.py's provider: fn(since=None, project_id=None) -> {"rows": [...], "freshness": word}."""
    global _PROVIDER
    _PROVIDER = fn


def provider() -> Optional[Callable[..., Dict[str, Any]]]:
    return _PROVIDER


def _empty() -> Dict[str, Any]:
    return {"rows": [], "freshness": OFFLINE}


def people(since: Any = None, project_id: Optional[str] = None) -> Dict[str, Any]:
    """The sent-proposal people since `since` (a date is that day's start in Central time), or on one
    project. Never raises."""
    fn = _PROVIDER
    if fn is None:
        return _empty()
    try:
        out = fn(since=since, project_id=project_id)
    except Exception as exc:  # noqa: BLE001 (BD's page matters more than the proposal side)
        log.warning("sent-proposal people unavailable, answering %s: %s", OFFLINE,
                    type(exc).__name__)
        return _empty()
    if not isinstance(out, dict):
        return _empty()
    return {"rows": list(out.get("rows") or []), "freshness": out.get("freshness") or OFFLINE}
