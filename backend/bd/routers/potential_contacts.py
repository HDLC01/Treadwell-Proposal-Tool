"""Potential BD Contacts (#1024, spec #1022): the routes. The rules are bd/potential_contacts.py's.

    GET /api/bd/review/candidates         any BD role: one item per person the tool sent a proposal to in
                                          the window who is not in BD yet, with the provider's freshness word.
                                          With `project_id` (#1031, the project drawer's Add to BD): that one
                                          proposal's people in the portal's order, whatever its age, people
                                          in BD (`in_bd`) and skipped addresses (`not_a_person`) included
    POST /api/bd/review/candidates/edit   salesperson, assistant (and admins; auth.can's review_potential):
                                          the name, company and phone typed on a To review card, for
                                          everyone. Body {email, name?, company?, phone?}; answers the card
                                          and `in_bd` (a typed phone made them a BD contact's match)
    POST /api/bd/review/candidates/add    the same roles (#1027): Add to BD. Body {email, owner_id?,
                                          as_maintenance?} (#1091: Add as maintenance, for a company not in
                                          BD yet); 201 with the card (now Added), the new Contact and its
                                          possible duplicates
    POST /api/bd/review/candidates/add-all   the same roles (#1094): a project box's Add all to BD / Add
                                          all as maintenance. Body {project_id, emails, owner_id?,
                                          as_maintenance?}; 200 with `added` (emails), `skipped` ({email,
                                          name, reason}), `items` (each person's card now) and
                                          `possible_duplicates` (how many were flagged)
    POST /api/bd/review/candidates/set-aside   the same roles (#1028): Not a BD contact. Body {email}; the
                                          card, now on Not added for good (until Move back)
    POST /api/bd/review/candidates/move-back   the same roles (#1028): Move back. Body {email}; the card, back
                                          on To review with what was typed kept, `listed` (on To review now),
                                          `in_bd` (a BD contact matches them, so never) and `freshness`

Query: `state` (to_review | added | not_a_bd_contact | all, default all: the page reads its three tabs in
one load), `since` (YYYY-MM-DD, default 90 days ago, Central), or `project_id` (a draft id; `state` and
`since` are then ignored). No email, name or company ever travels in a query string: the page searches and
filters what it loaded. Every POST takes the drawer's `project_id` in its body too, so a person on a
proposal older than the window can be decided from its drawer (decided 8). The route holds no BD connection while the
proposal side is read (potential_contacts.listing checks one out after).

A person is their email, in the BODY of a correction, never in its path: a person nobody has decided
about has no row and so no id, and an email in a path would reach nginx's access log.
"""
from __future__ import annotations

import re
from typing import Any, Optional

from fastapi import Body, Depends, Request

from .. import auth, bizdate, contacts_service, errors, paging, potential_contacts, serialize, web

router = web.make_router()

STATE_WORDS = "Use to_review, added, not_a_bd_contact or all."
ONE_EMAIL = "Use one email address."
NOTHING_TO_SAVE = "Send a name, a company or a phone to save."
TRUE_OR_FALSE = "Use true or false."
A_PROJECT = "Use a project id."
SOME_EMAILS = "Send the people's emails, 1 to %d of them."
_PROJECT_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")
# The longest name and company Add contact takes (Add to BD, #1027, writes them), and a phone.
LIMITS = {"name": contacts_service.NAME_MAX, "company": contacts_service.NAME_MAX, "phone": 40}


@router.get("/api/bd/review/candidates")
def list_potential_contacts(request: Request, user: dict = Depends(auth.current_user)):
    q = request.query_params
    if q.get("project_id") is not None:
        project_id = _project_id(q.get("project_id"))
        out = potential_contacts.for_project(project_id)
        return {"ok": True, "items": [serialize.potential_contact(p) for p in out["items"]], "total": out["total"],
                "freshness": out["freshness"], "since": None, "project_id": project_id}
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


def _project_id(v: Any) -> str:
    """A drawer's project id (a draft id: letters, digits, - and _), else 400 with `fields`."""
    if not isinstance(v, str) or not _PROJECT_ID.fullmatch(v):
        raise errors.bad_request("Some fields need fixing.", {"project_id": A_PROJECT})
    return v


def _drawer(body: dict) -> Optional[str]:
    """The body's `project_id` (the drawer's, #1031), or None when it sends none (or null)."""
    return None if body.get("project_id") is None else _project_id(body["project_id"])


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
    project_id = _drawer(body)
    changes = _corrections(body)
    if not changes:
        raise errors.bad_request(NOTHING_TO_SAVE)
    card, now_in_bd = potential_contacts.correct(key, changes, project_id=project_id)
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
    add. `as_maintenance` (#1091, true or false; null is false) is Add as maintenance: it makes a company not
    in BD yet a Maintenance account, and is ignored for a company already in BD, which the person joins as
    it is."""
    body = paging.json_object(body)
    key = _person(body)
    project_id = _drawer(body)
    as_maintenance = body.get("as_maintenance")
    if as_maintenance is not None and not isinstance(as_maintenance, bool):
        raise errors.bad_request("Some fields need fixing.", {"as_maintenance": TRUE_OR_FALSE})
    card, contact, dups = potential_contacts.add(key, user, body.get("owner_id"), project_id=project_id,
                                                 as_maintenance=as_maintenance is True)
    return {"ok": True, "item": serialize.potential_contact(card), "contact": contact, "possible_duplicates": dups}


@router.post("/api/bd/review/candidates/add-all")
def add_all_potential_contacts(body: Any = Body(None),
                               user: dict = Depends(auth.require_role("salesperson", "assistant"))):
    """Add all to BD and Add all as maintenance on one project box (#1094): `project_id` is the box's
    proposal, `emails` the people the page shows To review in it (each once, at most MAX_BOX). The server
    checks who may, the owner, and each person again (potential_contacts.add_all holds the rules); a person
    who cannot be added is skipped with the reason, never the whole box. With the proposal list offline it
    is 503 and nobody is added."""
    body = paging.json_object(body)
    fields: dict = {}
    project_id = body.get("project_id")
    if not isinstance(project_id, str) or not _PROJECT_ID.fullmatch(project_id):
        fields["project_id"] = A_PROJECT
    keys = _people_in(body.get("emails"))
    if keys is None:
        fields["emails"] = SOME_EMAILS % potential_contacts.MAX_BOX
    as_maintenance = body.get("as_maintenance")
    if as_maintenance is not None and not isinstance(as_maintenance, bool):
        fields["as_maintenance"] = TRUE_OR_FALSE
    if fields:
        raise errors.bad_request("Some fields need fixing.", fields)
    out = potential_contacts.add_all(project_id, keys, user, body.get("owner_id"),
                                     as_maintenance=as_maintenance is True)
    return {"ok": True, "added": out["added"], "skipped": out["skipped"],
            "items": [serialize.potential_contact(p) for p in out["items"]],
            "possible_duplicates": out["possible_duplicates"]}


def _people_in(v: Any) -> Optional[list]:
    """The body's `emails` as person keys, each once in the order sent, or None when it is not a list of
    1 to MAX_BOX single addresses."""
    if not isinstance(v, list) or not 0 < len(v) <= potential_contacts.MAX_BOX:
        return None
    keys: list = []
    for e in v:
        key = potential_contacts.person_key(e) if isinstance(e, str) else None
        if key is None:
            return None
        if key not in keys:
            keys.append(key)
    return keys


@router.post("/api/bd/review/candidates/set-aside")
def set_aside_potential_contact(body: Any = Body(None),
                                user: dict = Depends(auth.require_role("salesperson", "assistant"))):
    """Not a BD contact (#1028): the person on a To review card goes to Not added for good, until Move back
    (potential_contacts.set_aside holds the rules)."""
    body = paging.json_object(body)
    key = _person(body)
    card = potential_contacts.set_aside(key, user, project_id=_drawer(body))
    return {"ok": True, "item": serialize.potential_contact(card)}


@router.post("/api/bd/review/candidates/move-back")
def move_back_potential_contact(body: Any = Body(None),
                                user: dict = Depends(auth.require_role("salesperson", "assistant"))):
    """Move back (#1028): a person set aside goes back to To review with what was typed kept. `listed` says
    whether they are on To review now (a proposal in the window, not in BD); when it is false, `in_bd` and
    `freshness` say why (a BD contact matches them, or the proposal list is offline, else no proposal in
    the window)."""
    body = paging.json_object(body)
    key = _person(body)
    card, why = potential_contacts.move_back(key, project_id=_drawer(body))
    return {"ok": True, "item": serialize.potential_contact(card), **why}
