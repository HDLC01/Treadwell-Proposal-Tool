"""Potential BD Contacts (#1024, spec #1022): the routes. The rules are bd/potential_contacts.py's.

    GET /api/bd/review/candidates         any BD role: one item per person the tool sent a proposal to in
                                          the window who is not in BD yet, with the provider's freshness word
    POST /api/bd/review/candidates/edit   salesperson, assistant (and admins; auth.can's review_potential):
                                          the name, company and phone typed on a To review card, for
                                          everyone. Body {email, name?, company?, phone?}; answers the card
                                          and `in_bd` (a typed phone made them a BD contact's match)
    POST /api/bd/review/candidates/add    the same roles (#1027): Add to BD. Body {email, owner_id?}; 201 with
                                          the card (now Added), the new Contact and its possible duplicates
    POST /api/bd/review/candidates/set-aside   the same roles (#1028): Not a BD contact. Body {email}; the
                                          card, now on Not added for good (until Move back)
    POST /api/bd/review/candidates/move-back   the same roles (#1028): Move back. Body {email}; the card, back
                                          on To review with what was typed kept, `listed` (on To review now),
                                          `in_bd` (a BD contact matches them, so never) and `freshness`

Query: `state` (to_review | added | not_a_bd_contact | all, default all: the page reads its three tabs in
one load), `since` (YYYY-MM-DD, default 90 days ago, Central). No email, name or company ever travels in
a query string: the page searches and filters what it loaded. The route holds no BD connection while the
proposal side is read (potential_contacts.listing checks one out after).

A person is their email, in the BODY of a correction, never in its path: a person nobody has decided
about has no row and so no id, and an email in a path would reach nginx's access log.
"""
from __future__ import annotations

from typing import Any

from fastapi import Body, Depends, Request

from .. import auth, bizdate, contacts_service, errors, paging, potential_contacts, serialize, web

router = web.make_router()

STATE_WORDS = "Use to_review, added, not_a_bd_contact or all."
ONE_EMAIL = "Use one email address."
NOTHING_TO_SAVE = "Send a name, a company or a phone to save."
# The longest name and company Add contact takes (Add to BD, #1027, writes them), and a phone.
LIMITS = {"name": contacts_service.NAME_MAX, "company": contacts_service.NAME_MAX, "phone": 40}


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


def _corrections(body: dict) -> dict:
    """{field: trimmed text or None} for the name, company and phone in the body (blank is None: the
    card shows the proposal's again). A name or company's runs of spaces become one. 400 with `fields`."""
    fields: dict = {}
    out: dict = {}
    for key in potential_contacts.CORRECTABLE:
        if key not in body:
            continue
        v = body[key]
        if v is not None and not isinstance(v, str):
            fields[key] = "Use text."
            continue
        v = " ".join((v or "").split()) if key != "phone" else (v or "").strip()
        if len(v) > LIMITS[key]:
            fields[key] = contacts_service.too_long(LIMITS[key])
            continue
        out[key] = v or None
    if fields:
        raise errors.bad_request("Some fields need fixing.", fields)
    return out


@router.post("/api/bd/review/candidates/edit")
def correct_potential_contact(body: Any = Body(None),
                              user: dict = Depends(auth.require_role("salesperson", "assistant"))):
    body = paging.json_object(body)
    key = _person(body)
    changes = _corrections(body)
    if not changes:
        raise errors.bad_request(NOTHING_TO_SAVE)
    card, now_in_bd = potential_contacts.correct(key, changes)
    return {"ok": True, "item": serialize.potential_contact(card), "in_bd": now_in_bd}


def _person(body: dict) -> str:
    """The person a body names (its `email`, as person_key reads it), else 400."""
    key = potential_contacts.person_key(body.get("email")) if isinstance(body.get("email"), str) else None
    if key is None:
        raise errors.bad_request("Some fields need fixing.", {"email": ONE_EMAIL})
    return key


@router.post("/api/bd/review/candidates/add", status_code=201)
def add_potential_contact(body: Any = Body(None),
                          user: dict = Depends(auth.require_role("salesperson", "assistant"))):
    """Add to BD (#1027): the person on a To review card becomes a BD contact (potential_contacts.add holds
    the rules). `owner_id` is an admin's or an assistant's pick on the card; a salesperson owns what they
    add."""
    body = paging.json_object(body)
    card, contact, dups = potential_contacts.add(_person(body), user, body.get("owner_id"))
    return {"ok": True, "item": serialize.potential_contact(card), "contact": contact, "possible_duplicates": dups}


@router.post("/api/bd/review/candidates/set-aside")
def set_aside_potential_contact(body: Any = Body(None),
                                user: dict = Depends(auth.require_role("salesperson", "assistant"))):
    """Not a BD contact (#1028): the person on a To review card goes to Not added for good, until Move back
    (potential_contacts.set_aside holds the rules)."""
    body = paging.json_object(body)
    card = potential_contacts.set_aside(_person(body), user)
    return {"ok": True, "item": serialize.potential_contact(card)}


@router.post("/api/bd/review/candidates/move-back")
def move_back_potential_contact(body: Any = Body(None),
                                user: dict = Depends(auth.require_role("salesperson", "assistant"))):
    """Move back (#1028): a person set aside goes back to To review with what was typed kept. `listed` says
    whether they are on To review now (a proposal in the window, not in BD); when it is false, `in_bd` and
    `freshness` say why (a BD contact matches them, or the proposal list is offline, else no proposal in
    the window)."""
    body = paging.json_object(body)
    card, why = potential_contacts.move_back(_person(body))
    return {"ok": True, "item": serialize.potential_contact(card), **why}
