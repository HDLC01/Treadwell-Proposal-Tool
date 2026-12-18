"""Draft email waits until the email is confirmed (#1068, spec #1064 decision 7 and settled question 8), at the
HTTP seam: the real app, a real Postgres, Google and Claude faked (test_bd_gmail_api.py's fakes and fixtures).

While a contact's email is an Unconfirmed email (GLOSSARY.md: a 'filled' Found detail the field still holds),
every BD route that would put a draft To that address answers 409 gd.CONFIRM_FIRST ("Confirm the email
first."), BEFORE Claude is asked and before Google is reached:

    POST /api/bd/contacts/{id}/gmail-draft/preview        the header's Draft email
    POST /api/bd/contacts/{id}/gmail-draft                its save
    POST /api/bd/interactions/{id}/gmail-draft/preview    a call's Draft follow-up email
    POST /api/bd/interactions/{id}/gmail-draft            its save
    POST /api/bd/contacts/{id}/gmail-compose              the envelope's blank draft (400, as its other address
                                                          problems are: a 409 there always means Gmail)

The check reads the contact at each request, so a value confirmed between the preview and the save is
allowed at the save. It is not in the shared draft maker (gd.make_draft), so a Project's Write email to a
portal contact whose address is also an Unconfirmed BD email is not affected.

The fixture seed (bd/ops/fixture_seed.py): 1 Avery Quill (salesperson); 21 Dana Whitlow,
dana.whitlow@prairieridge.example.com, her call 101 ("Talked through the spring floor schedule.");
25 Priya Nandan, priya@cedarcreek.example.com. Everything is made up.
"""
from __future__ import annotations

import pytest

from bd import gmail_drafts as gd
from test_bd_gmail_api import (AVERY, DANA, DANA_CALL, DANA_EMAIL, PRIYA, REPLY, claude, connect,  # noqa: F401
                               google, ok, on, refused)
from test_bd_unconfirmed_values import confirm_url, filled, remove_url

GUESS = "dana.whitlow@prairieridgebuilders.example.com"
SAVE_BODY = {"subject": REPLY["subject"], "body": REPLY["body"]}


def contact_preview(cid):
    return "/api/bd/contacts/%d/gmail-draft/preview" % cid


def contact_save(cid):
    return "/api/bd/contacts/%d/gmail-draft" % cid


def call_preview(iid):
    return "/api/bd/interactions/%d/gmail-draft/preview" % iid


def call_save(iid):
    return "/api/bd/interactions/%d/gmail-draft" % iid


def compose(cid):
    return "/api/bd/contacts/%d/gmail-compose" % cid


# Every route that drafts To the contact's address: (path, body, the status its refusal answers).
ROUTES = [
    pytest.param(contact_preview(DANA), None, 409, id="header_preview"),
    pytest.param(contact_save(DANA), dict(SAVE_BODY, interaction_id=DANA_CALL), 409, id="header_save"),
    pytest.param(call_preview(DANA_CALL), None, 409, id="call_preview"),
    pytest.param(call_save(DANA_CALL), SAVE_BODY, 409, id="call_save"),
    pytest.param(compose(DANA), None, 400, id="envelope"),
]


@pytest.fixture
def avery(on, bd_as_user, bd_client):
    """Avery, with her Gmail connected, so a refusal is never "Connect your Gmail first"."""
    client = bd_as_user(AVERY)
    connect(bd_client, client)
    on["google"].seen.clear()
    return client


def unconfirmed(bd_db, value=DANA_EMAIL, field=None):
    """Dana's email as the Nightly search leaves it: a 'filled' Found detail the field still holds."""
    return filled(bd_db, DANA, "email", value, field=field)


def drafts_made(on):
    return [u for _m, u, _f, _a in on["google"].seen if u.endswith("/drafts")]


def test_the_refusal_says_confirm_the_email_first():
    assert gd.CONFIRM_FIRST.startswith("Confirm the email first")


@pytest.mark.parametrize("path,body,status", ROUTES)
def test_every_draft_route_refuses_an_unconfirmed_email_before_claude_or_google(avery, on, bd_db, path, body,
                                                                               status):
    unconfirmed(bd_db)
    events = bd_db.execute("select count(*) as n from bd.events").fetchone()["n"]
    got = refused(avery.post(path, json=body), status, gd.CONFIRM_FIRST)
    assert got["fields"] == {"to": gd.CONFIRM_FIRST}
    assert on["claude"].calls == [], "checked before Claude is asked"
    assert on["google"].seen == [], "and before Google is reached"
    assert bd_db.execute("select count(*) as n from bd.events").fetchone()["n"] == events, "no history line"


@pytest.mark.parametrize("path,body,status", ROUTES)
def test_the_email_is_compared_in_lower_case_without_spaces(avery, bd_db, path, body, status):
    """The field reads unconfirmed the way CONTACT_SELECT works it out: trimmed and lower-cased."""
    unconfirmed(bd_db, GUESS, field="  Dana.Whitlow@PrairieRidgeBuilders.example.com ")
    refused(avery.post(path, json=body), status, gd.CONFIRM_FIRST)


@pytest.mark.parametrize("path,body,status", ROUTES)
def test_a_confirmed_email_drafts_as_today(avery, on, bd_db, path, body, status):
    did = unconfirmed(bd_db)
    ok(avery.post(confirm_url(DANA, did)))
    ok(avery.post(path, json=body))


def test_a_value_confirmed_between_the_preview_and_the_save_is_allowed_at_the_save(avery, on, bd_db):
    """A stale page: the preview is refused, somebody confirms in another tab, and the save is judged on the
    contact as it is now, not on what the preview saw."""
    did = unconfirmed(bd_db)
    refused(avery.post(contact_preview(DANA)), 409, gd.CONFIRM_FIRST)
    refused(avery.post(call_preview(DANA_CALL)), 409, gd.CONFIRM_FIRST)
    ok(avery.post(confirm_url(DANA, did)))
    got = ok(avery.post(contact_save(DANA), json=dict(SAVE_BODY, interaction_id=DANA_CALL)))
    assert got["draft"]["to"] == DANA_EMAIL
    assert ok(avery.post(call_save(DANA_CALL), json=SAVE_BODY))["draft"]["to"] == DANA_EMAIL
    assert len(drafts_made(on)) == 2


def test_a_preview_made_while_confirmed_cannot_be_saved_once_the_email_is_unconfirmed(avery, on, bd_db):
    """The other way round: each request reads the contact again, so the save is never let through on the
    preview's word."""
    ok(avery.post(contact_preview(DANA)))
    unconfirmed(bd_db)
    refused(avery.post(contact_save(DANA), json=SAVE_BODY), 409, gd.CONFIRM_FIRST)
    assert drafts_made(on) == []


def test_a_different_email_typed_over_it_drafts_as_today(avery, bd_db):
    unconfirmed(bd_db, GUESS)
    ok(avery.patch("/api/bd/contacts/%d" % DANA, json={"email": DANA_EMAIL}))
    ok(avery.post(contact_preview(DANA)))
    ok(avery.post(contact_save(DANA), json=SAVE_BODY))


def test_after_wrong_remove_the_reason_is_no_email(avery, bd_db):
    did = unconfirmed(bd_db)
    ok(avery.post(remove_url(DANA, did)))
    refused(avery.post(contact_preview(DANA)), 409, gd.NO_EMAIL)


@pytest.mark.parametrize("status", ["shown", "used", "not_them"])
def test_only_a_filled_detail_blocks_the_draft(avery, bd_db, status):
    did = unconfirmed(bd_db)
    bd_db.execute("update bd.found_details set status = %s where id = %s", (status, did))
    ok(avery.post(contact_preview(DANA)))


def test_a_filled_detail_the_field_no_longer_holds_does_not_block(avery, bd_db):
    unconfirmed(bd_db, GUESS, field=DANA_EMAIL)       # the field already reads another address
    ok(avery.post(contact_preview(DANA)))
    ok(avery.post(compose(DANA)))


def test_an_unconfirmed_phone_does_not_block_the_email(avery, bd_db):
    filled(bd_db, DANA, "phone", "+19135550142")
    ok(avery.post(contact_preview(DANA)))
    ok(avery.post(call_preview(DANA_CALL)))


def test_another_contacts_unconfirmed_email_does_not_block_this_one(avery, bd_db):
    filled(bd_db, PRIYA, "email", "priya@cedarcreek.example.com")
    ok(avery.post(contact_preview(DANA)))
    refused(avery.post(contact_preview(PRIYA)), 409, gd.CONFIRM_FIRST)


def test_the_refusal_names_no_email_in_any_log(avery, bd_db, caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    unconfirmed(bd_db)
    for path, body in ((contact_preview(DANA), None), (call_save(DANA_CALL), SAVE_BODY), (compose(DANA), None)):
        avery.post(path, json=body)
    assert DANA_EMAIL not in caplog.text and "Dana" not in caplog.text


# ── a Project's Write email (#957) is not BD's Draft email ───────────────────────────────────────
def test_the_shared_draft_maker_does_not_refuse_an_unconfirmed_bd_address(avery, on, bd_db):
    """gd.make_draft is what a Project's Write email calls, To the Proposal's portal contacts: the refusal
    sits in BD's own contact checks, never in it."""
    unconfirmed(bd_db)
    made, sender = gd.make_draft({"id": AVERY, "email": "avery.quill@example.com", "name": "Avery Quill"},
                                 {"contact_name": "", "contact_email": [DANA_EMAIL]}, "Maple Street", "Hi Dana,")
    assert made["id"] and sender
    assert len(drafts_made(on)) == 1
