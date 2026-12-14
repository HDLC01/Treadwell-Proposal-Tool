"""Potential BD Contacts (#1024, spec #1022): the routes. The rules are bd/potential_contacts.py's.

    GET /api/bd/review/candidates   any BD role: one item per person the tool sent a proposal to in the
                                    window who is not in BD yet, with the provider's freshness word

Query: `state` (to_review | added | not_a_bd_contact | all, default all: the page reads its three tabs in
one load), `since` (YYYY-MM-DD, default 90 days ago, Central). No email, name or company ever travels in
a query string: the page searches and filters what it loaded. The route holds no BD connection while the
proposal side is read (potential_contacts.listing checks one out after). Add to BD and Not a BD contact
are still placeholders (bd/routers/pending.py) until #1027 and #1028.
"""
from __future__ import annotations

from fastapi import Depends, Request

from .. import auth, bizdate, errors, potential_contacts, serialize, web

router = web.make_router()

STATE_WORDS = "Use to_review, added, not_a_bd_contact or all."


@router.get("/api/bd/review/candidates")
def list_potential_contacts(request: Request, user: dict = Depends(auth.current_user)):
    q = request.query_params
    fields: dict = {}
    state = q.get("state") or potential_contacts.ALL
    if state not in potential_contacts.STATES + (potential_contacts.ALL,):
        fields["state"] = STATE_WORDS
    since = None
    if q.get("since") is not None:
        since = bizdate.exact_date(q.get("since"))
        if since is None:
            fields["since"] = "Use a date (YYYY-MM-DD)."
    if fields:
        raise errors.bad_request("Some fields need fixing.", fields)
    out = potential_contacts.listing(since=since, state=state)
    return {"ok": True, "items": [serialize.potential_contact(p) for p in out["items"]], "total": out["total"],
            "freshness": out["freshness"], "since": bizdate.iso_date(out["since"])}
