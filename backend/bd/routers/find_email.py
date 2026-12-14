"""Find email (#998, spec #947): the routes. The rules are bd/find_email.py's; the search is the worker's.

    POST /api/bd/contacts/{id}/find-email   salesperson, assistant, admin (the edit-contact rule, no owner
                                            check): start a search, or find the open one
    GET  /api/bd/contacts/{id}/find-email   any BD role (a BD manager reads the results, decision 10): the
                                            search's state and what it found

Both answer {"ok": true, "find_email": FindEmail}; POST adds "started" (false when a search was already
open). With the switch off (BD_FIND_EMAIL_ENABLED) both are 409 "Find email is not turned on." after the
role check, and GET /api/bd/contacts/{id} carries "find_email": null, so the contact page shows no button.
"""
from __future__ import annotations

from fastapi import Depends

from .. import auth, db, find_email, web
from ..contacts_service import CONTACT_NOT_FOUND
from ..paging import path_id

router = web.make_router()


@router.post("/api/bd/contacts/{id}/find-email")
def start_find(id: str, user: dict = Depends(auth.require_role("salesperson", "assistant"))):
    cid = path_id(id, CONTACT_NOT_FOUND)
    find_email.require_on()
    with db.connect() as conn:
        found, started = find_email.start(conn, user, cid)
    return {"ok": True, "started": started, "find_email": found}


@router.get("/api/bd/contacts/{id}/find-email")
def read_find(id: str, user: dict = Depends(auth.current_user)):
    cid = path_id(id, CONTACT_NOT_FOUND)
    find_email.require_on()
    with db.connect() as conn:
        find_email.contact_or_404(conn, cid)
        return {"ok": True, "find_email": find_email.state(conn, cid)}
