"""Find email (#998, #999, spec #947): the routes. The rules are bd/find_email.py's; the search is the worker's.

    POST /api/bd/contacts/{id}/find-email   any BD role: always refused (#1103, spec #1102). The Nightly search
                                            is the only search; nobody starts one by hand
    GET  /api/bd/contacts/{id}/find-email   any BD role (a BD manager reads the results, decision 10): the
                                            search's state and what it found

    POST /api/bd/contacts/{id}/found-details/{detail_id}/use        salesperson, assistant, admin: Use this
                                            email / Use this phone. Body {"replace"?: bool}
    POST /api/bd/contacts/{id}/found-details/{detail_id}/not-them   salesperson, assistant, admin: Not them

    POST /api/bd/contacts/{id}/found-details/{detail_id}/confirm-value  salesperson, assistant, admin: Confirmed,
                                            on an Unconfirmed email or phone (#1066)
    POST /api/bd/contacts/{id}/found-details/{detail_id}/remove-value   salesperson, assistant, admin: Wrong,
                                            remove, on one (#1066)

The search's POST answers 409 find_email.NIGHTLY_ONLY ("Search runs by itself overnight now. What it finds
shows in Details.") for every role and records no find run: an old open page or a script cannot start a
search. It reads no contact, so it says the same for any numeric id (a malformed id gets the usual 404).
The other routes answer {"ok": true, "find_email": FindEmail}; use adds "contact" (the full Contact) and
"possible_duplicates". With the switch off (BD_FIND_EMAIL_ENABLED) the search's POST, its GET, use and
not-them are 409 "Find email is not turned on." after the role check (the search's POST has none), and
GET /api/bd/contacts/{id} carries "find_email": null, so the contact page shows no results box. Confirmed and Wrong, remove answer with the switch off too
("find_email": null then), and add "contact" (the full Contact): an unconfirmed value must never be stranded
by turning the search off.
"""
from __future__ import annotations

from typing import Any

from fastapi import Body, Depends

from .. import auth, db, errors, find_email, paging, serialize, web
from ..contacts_service import CONTACT_NOT_FOUND, FIX
from ..paging import path_id

router = web.make_router()


@router.post("/api/bd/contacts/{id}/find-email")
def start_find(id: str, user: dict = Depends(auth.current_user)):
    """Refused, always (#1103): the switch's own sentence first, then NIGHTLY_ONLY. Nothing is recorded."""
    path_id(id, CONTACT_NOT_FOUND)
    find_email.require_on()
    find_email.refuse_manual()


@router.get("/api/bd/contacts/{id}/find-email")
def read_find(id: str, user: dict = Depends(auth.current_user)):
    cid = path_id(id, CONTACT_NOT_FOUND)
    find_email.require_on()
    with db.connect() as conn:
        find_email.contact_or_404(conn, cid)
        return {"ok": True, "find_email": find_email.state(conn, cid)}


@router.post("/api/bd/contacts/{id}/found-details/{detail_id}/use")
def use_found(id: str, detail_id: str, body: Any = Body(None),
              user: dict = Depends(auth.require_role("salesperson", "assistant"))):
    cid = path_id(id, CONTACT_NOT_FOUND)
    did = path_id(detail_id, find_email.DETAIL_NOT_FOUND)
    find_email.require_on()
    body = paging.json_object(body)
    if "replace" in body and not isinstance(body["replace"], bool):
        raise errors.bad_request(FIX, {"replace": "Use true or false."})
    with db.connect() as conn:
        dups = find_email.use(conn, user, cid, did, replace=body.get("replace") is True)
        return {"ok": True, "contact": serialize.fetch_contact(conn, cid), "possible_duplicates": dups,
                "find_email": find_email.state(conn, cid)}


@router.post("/api/bd/contacts/{id}/found-details/{detail_id}/not-them")
def not_them(id: str, detail_id: str, user: dict = Depends(auth.require_role("salesperson", "assistant"))):
    cid = path_id(id, CONTACT_NOT_FOUND)
    did = path_id(detail_id, find_email.DETAIL_NOT_FOUND)
    find_email.require_on()
    with db.connect() as conn:
        find_email.not_them(conn, user, cid, did)
        return {"ok": True, "find_email": find_email.state(conn, cid)}


def _settled(conn, cid: int) -> dict:
    return {"ok": True, "contact": serialize.fetch_contact(conn, cid),
            "find_email": find_email.state(conn, cid) if find_email.enabled() else None}


@router.post("/api/bd/contacts/{id}/found-details/{detail_id}/confirm-value")
def confirm_value(id: str, detail_id: str, user: dict = Depends(auth.require_role("salesperson", "assistant"))):
    cid = path_id(id, CONTACT_NOT_FOUND)
    did = path_id(detail_id, find_email.DETAIL_NOT_FOUND)
    with db.connect() as conn:
        dups = find_email.confirm_value(conn, user, cid, did)
        return dict(_settled(conn, cid), possible_duplicates=dups)


@router.post("/api/bd/contacts/{id}/found-details/{detail_id}/remove-value")
def remove_value(id: str, detail_id: str, user: dict = Depends(auth.require_role("salesperson", "assistant"))):
    cid = path_id(id, CONTACT_NOT_FOUND)
    did = path_id(detail_id, find_email.DETAIL_NOT_FOUND)
    with db.connect() as conn:
        find_email.remove_value(conn, user, cid, did)
        return _settled(conn, cid)
