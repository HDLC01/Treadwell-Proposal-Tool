"""Write email on a Project's Follow-up tab (#957, spec #955), at the HTTP seam: the real app, Google
and the customer portal faked.

    POST /api/gmail/draft   {proposal_id, subject, body}

saves a NEW Gmail draft in the presser's OWN Gmail: To every contact on the Proposal (ticked under
"Who gets chased" or not, primary first), From their connected address, with their Gmail signature,
the Customer's portal link put where "[Link to your proposal]" is (or at the end when the spot was
deleted), and no attachment. Then the server logs "Email draft saved to Gmail" through the portal's
follow-up log as a NOTE by the presser. Nothing is ever sent, and the portal link (which holds the
Customer's portal key) never comes back to the page.

Google is the httpx.MockTransport of test_bd_gmail_api.py; the portal is main._portal_call swapped
out, as in test_followup_tasks_proxy.py. The first block needs no database. The rest needs BD's
Postgres (BD_TEST_DATABASE_URL), where the connections live: skipped locally without it, run by every
CI shard. Everything is made up (example.com addresses, a token that says it is not real).
"""
from __future__ import annotations

import base64
import email
import email.policy
import logging

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import main
from bd import config as bd_config
from bd import db as bd_dbmod
from bd import gmail_drafts as gd
from test_bd_gmail_api import (ACCESS, CODE, HEADERS, REFRESH, SIGNATURE, claude, google, ok,  # noqa: F401
                               on, refused)
from test_bd_gmail_per_person import (AVERY_EMAIL, BOARD, as_person, board_connect,  # noqa: F401
                                      gmail_set_up, no_bd_database, tool_client)

DRAFT = "/api/gmail/draft"
PID = "prop-7c1e"
OTHER_PID = "prop-9a40"
TOKEN = "NOT-A-REAL-PORTAL-KEY-0000000000000"
PORTAL_LINK = "https://portal.example.com/p/" + TOKEN
PRIMARY = "dana.whitlow@prairieridge.example.com"
SITE = "site.lead@prairieridge.example.com"            # un-ticked under "Who gets chased"
SPOT = "[Link to your proposal]"
WRITTEN = {"proposal_id": PID, "subject": "Maple Street Warehouse",
           "body": "Hi Dana,\n\nHere is the proposal again: " + SPOT + "\n\nAny questions, call me."}
NOTE = "Email draft saved to Gmail"


def proposal_payload(pid=PID):
    """/api/admin/proposal/<id> as the portal answers it: the link and its key are in there."""
    return {"ok": True,
            "proposal": {"proposal_id": pid, "token": TOKEN, "url": PORTAL_LINK,
                         "customer_email": PRIMARY, "customer_name": "Dana Whitlow",
                         "project_name": "Maple Street Warehouse", "proposal_status": "viewed"},
            "recipients": [PRIMARY, SITE],
            "recipient_activity": [{"email": PRIMARY, "name": "Dana", "followups": True},
                                   {"email": SITE, "name": "Site", "followups": False}],
            "followups": [], "messages": []}


class FakePortal:
    """main._portal_call: the drawer's proposal read and the follow-up log, recording every call."""

    def __init__(self):
        self.calls = []
        self.read = (200, proposal_payload())
        self.log = (200, {"ok": True, "followup": {"kind": "staff_note"}})

    def __call__(self, path, method="GET", body=None):
        self.calls.append({"path": path, "method": method, "body": body})
        answer = self.read if method == "GET" else self.log
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def posts(self):
        return [c for c in self.calls if c["method"] != "GET"]


@pytest.fixture
def portal(monkeypatch):
    fake = FakePortal()
    monkeypatch.setattr(main, "_portal_call", fake)
    return fake


def saved_message(google):
    """The draft Gmail was asked to create, as an email message."""
    raw = google.draft_body["message"]["raw"]
    return email.message_from_bytes(base64.urlsafe_b64decode(raw), policy=email.policy.default)


def parts(msg):
    return {p.get_content_type(): p.get_content() for p in msg.walk() if not p.is_multipart()}


# ── the message builder (no database) ────────────────────────────────────────────────────────────
def test_the_bd_message_builder_takes_several_to_addresses():
    raw = gd.build_message("Avery Quill", AVERY_EMAIL, "", [PRIMARY, SITE], "Subject", "Hi all,", "")
    msg = email.message_from_bytes(base64.urlsafe_b64decode(raw), policy=email.policy.default)
    assert [a.addr_spec for a in msg["To"].addresses] == [PRIMARY, SITE]


def test_a_bd_draft_to_one_contact_reads_exactly_as_before():
    raw = gd.build_message("Avery Quill", AVERY_EMAIL, "Dana Whitlow", PRIMARY, "Spring floor", "Hi Dana,", SIGNATURE)
    msg = email.message_from_bytes(base64.urlsafe_b64decode(raw), policy=email.policy.default)
    assert str(msg["To"]) == "Dana Whitlow <%s>" % PRIMARY
    assert str(msg["From"]) == "Avery Quill <%s>" % AVERY_EMAIL
    got = parts(msg)
    assert got["text/plain"].startswith("Hi Dana,\n\n-- \nAvery Quill")
    assert "<a " not in got["text/html"], "a BD draft gains no link"


# ── no database needed ───────────────────────────────────────────────────────────────────────────
def test_a_server_with_gmail_not_set_up_says_so_and_asks_nobody(tool_client, no_bd_database, portal, monkeypatch):
    monkeypatch.setattr(bd_config, "BD_GMAIL_CLIENT_ID", "")
    assert refused(tool_client.post(DRAFT, json=WRITTEN), 409, gd.OFF)["fields"] == {"gmail": gd.OFF}
    assert portal.calls == [] and no_bd_database == []


@pytest.mark.parametrize("change,field,message", [
    ({"subject": "  "}, "subject", "Type a subject."),
    ({"body": ""}, "body", "Type the email."),
    ({"body": "x" * (gd.BODY_MAX + 1)}, "body", "Use at most %d characters." % gd.BODY_MAX),
    ({"proposal_id": "../followups"}, "proposal_id", "Open a sent Proposal first."),
    ({"proposal_id": None}, "proposal_id", "Open a sent Proposal first."),
    # A trailing line break: "^...$" let it through, so the portal's address could carry it (CodeQL
    # py/partial-ssrf on #966). The whole value must match.
    ({"proposal_id": "p-1\n"}, "proposal_id", "Open a sent Proposal first."),
], ids=["no_subject", "no_body", "long_body", "bad_id", "no_id", "trailing_line_break"])
def test_what_needs_fixing_is_said_per_field_and_nothing_is_asked(tool_client, gmail_set_up, no_bd_database,
                                                                    portal, monkeypatch, change, field, message):
    monkeypatch.setattr(bd_dbmod, "is_configured", lambda: True)          # a server that is set up
    got = refused(tool_client.post(DRAFT, json=dict(WRITTEN, **change)), 400, "Some fields need fixing.")
    assert got["fields"][field] == message
    assert portal.calls == [] and no_bd_database == []


def test_write_email_needs_the_tools_sign_in(tool_client, monkeypatch, real_verify_identity, portal):
    import supabase_client

    monkeypatch.setattr(supabase_client, "verify_identity", real_verify_identity)
    r = tool_client.post(DRAFT, json=WRITTEN)
    assert r.status_code == 401 and portal.calls == []


# ── with BD's database ───────────────────────────────────────────────────────────────────────────
@pytest.fixture
def avery(on, bd_client, as_person):
    """Avery, signed in to the tool, with her Gmail connected from a board."""
    person = as_person(AVERY_EMAIL)
    board_connect(person, bd_client)
    return person


def test_the_draft_goes_to_every_contact_from_my_gmail_with_my_signature_and_the_portal_link(avery, portal, on):
    got = ok(avery.post(DRAFT, json=WRITTEN))
    msg = saved_message(on["google"])
    assert [a.addr_spec for a in msg["To"].addresses] == [PRIMARY, SITE], "primary first, the un-ticked one too"
    assert msg["From"].addresses[0].addr_spec == AVERY_EMAIL
    assert str(msg["Subject"]) == "Maple Street Warehouse"
    assert msg["In-Reply-To"] is None and msg["References"] is None, "a new email, not a reply"
    body = parts(msg)
    assert set(body) == {"text/plain", "text/html"}, "no attachment"
    assert "Here is the proposal again: " + PORTAL_LINK in body["text/plain"]
    assert SPOT not in body["text/plain"]
    assert '<a href="%s">%s</a>' % (PORTAL_LINK, PORTAL_LINK) in body["text/html"]
    assert "Avery Quill" in body["text/plain"] and SIGNATURE in body["text/html"], "my Gmail signature"
    draft = got["draft"]
    assert draft["gmail_url"].startswith("https://mail.google.com/mail/?authuser=" + AVERY_EMAIL)
    assert (draft["from"], draft["to"], draft["subject"]) == (AVERY_EMAIL, [PRIMARY, SITE], "Maple Street Warehouse")
    assert got["logged"] is True


def test_a_deleted_link_spot_puts_the_link_at_the_end(avery, portal, on):
    ok(avery.post(DRAFT, json=dict(WRITTEN, body="Hi Dana,\n\nJust checking in on the floor.")))
    text = parts(saved_message(on["google"]))["text/plain"]
    assert text.startswith("Hi Dana,\n\nJust checking in on the floor.\n\n" + PORTAL_LINK + "\n")


def test_the_portal_key_never_comes_back_to_the_page_nor_reaches_a_log(avery, portal, caplog):
    caplog.set_level(logging.DEBUG)
    r = avery.post(DRAFT, json=WRITTEN)
    assert r.status_code == 200
    assert TOKEN not in r.text and "portal.example.com" not in r.text
    for secret in (TOKEN, REFRESH, ACCESS, CODE):
        assert secret not in caplog.text, secret


def test_saving_logs_one_note_by_the_presser_and_nothing_else(avery, portal):
    ok(avery.post(DRAFT, json=WRITTEN))
    assert [(c["method"], c["path"]) for c in portal.calls] == [
        ("GET", "/api/admin/proposal/" + PID), ("POST", "/api/admin/proposal/%s/followups" % PID)]
    [log] = portal.posts()
    assert log["body"] == {"kind": "note", "note": NOTE, "by": AVERY_EMAIL}
    assert not any("send" in c["path"] or "followup-task" in c["path"] for c in portal.calls)


def test_a_history_line_that_cannot_be_written_still_keeps_the_saved_draft(avery, portal, on):
    portal.log = (502, {"error": "Portal error."})
    got = ok(avery.post(DRAFT, json=WRITTEN))
    assert got["logged"] is False and got["draft"]["gmail_url"]
    assert got["message"] == "The draft is in your Gmail, but its line under \"What has been done\" couldn't be added."
    assert on["google"].draft_body, "the draft stands"


def test_a_portal_that_cannot_be_reached_for_the_log_is_the_same_plain_line(avery, portal):
    portal.log = HTTPException(502, "Could not reach the customer portal.")
    got = ok(avery.post(DRAFT, json=WRITTEN))
    assert got["logged"] is False and "couldn't be added" in got["message"]


def test_a_portal_that_is_not_responding_saves_nothing(avery, portal, on):
    portal.read = HTTPException(502, "Could not reach the customer portal.")
    got = refused(avery.post(DRAFT, json=WRITTEN), 503,
                  "The customer portal isn't responding, so the email can't get its link. Nothing was saved.")
    assert got["ok"] is False
    assert not getattr(on["google"], "draft_body", None) and portal.posts() == []


def test_a_proposal_the_portal_does_not_have_is_a_404(avery, portal):
    portal.read = (404, {"ok": False, "error": "not_found"})
    refused(avery.post(DRAFT, json=WRITTEN), 404, "That Proposal isn't in the customer portal.")
    assert portal.posts() == []


def test_not_connected_says_connect_first_and_asks_nobody(on, bd_client, as_person, portal):
    r = as_person("riley.park@example.com").post(DRAFT, json=WRITTEN)
    assert refused(r, 409, gd.CONNECT_FIRST)["fields"] == {"gmail": gd.CONNECT_FIRST}
    assert portal.calls == [] and not getattr(on["google"], "draft_body", None)


def test_a_dropped_connection_says_connect_again_and_logs_nothing(avery, portal, on):
    on["google"].revoked.add(REFRESH)                       # Google dropped it
    refused(avery.post(DRAFT, json=WRITTEN), 409, gd.ENDED)
    assert portal.posts() == []
    assert ok(avery.get("/api/gmail"))["gmail"]["dropped"] is True


def test_gmail_down_says_so_and_logs_nothing(avery, portal, on):
    on["google"].drafts_status = 500
    refused(avery.post(DRAFT, json=WRITTEN), 503, gd.GMAIL_DOWN)
    assert portal.posts() == []


def test_a_busy_gmail_store_says_try_again(avery, portal, monkeypatch):
    def busy(*a, **k):
        raise bd_dbmod.Busy("made up for the test")

    monkeypatch.setattr(bd_dbmod, "connect", busy)
    refused(avery.post(DRAFT, json=WRITTEN), 503, "Gmail drafts are busy right now. Try again in a moment.")
    assert portal.calls == []


def test_each_scope_gets_its_own_contacts_and_its_own_link(avery, portal, on):
    other = proposal_payload(OTHER_PID)
    other["proposal"]["url"] = "https://portal.example.com/p/NOT-A-REAL-OTHER-KEY-1111"
    other["recipients"] = ["owner@lab.example.com"]
    portal.read = (200, other)
    ok(avery.post(DRAFT, json=dict(WRITTEN, proposal_id=OTHER_PID)))
    msg = saved_message(on["google"])
    assert [a.addr_spec for a in msg["To"].addresses] == ["owner@lab.example.com"]
    assert "NOT-A-REAL-OTHER-KEY-1111" in parts(msg)["text/plain"] and TOKEN not in parts(msg)["text/plain"]
    assert portal.calls[0]["path"] == "/api/admin/proposal/" + OTHER_PID


def test_a_proposal_with_no_contact_email_is_refused(avery, portal, on):
    bare = proposal_payload()
    bare["recipients"] = ["", "not-an-address"]
    portal.read = (200, bare)
    refused(avery.post(DRAFT, json=WRITTEN), 409, "This Proposal has no contact with an email address.")
    assert not getattr(on["google"], "draft_body", None)


def test_an_address_a_draft_cannot_carry_is_left_out_and_the_rest_still_get_it(avery, portal, on):
    """An accent or a comma in an address can't go on Gmail's To line: that contact is left out
    (the pop-up's To line leaves them out too), and the draft still goes to everyone else."""
    odd = proposal_payload()
    odd["recipients"] = [PRIMARY, "jos\u00e9@prairieridge.example.com", "a,b@prairieridge.example.com", SITE]
    portal.read = (200, odd)
    got = ok(avery.post(DRAFT, json=WRITTEN))
    assert got["draft"]["to"] == [PRIMARY, SITE]
    assert [a.addr_spec for a in saved_message(on["google"])["To"].addresses] == [PRIMARY, SITE]


def test_a_proposal_whose_only_address_a_draft_cannot_carry_is_refused_in_plain_words(avery, portal, on):
    odd = proposal_payload()
    odd["recipients"] = ["jos\u00e9@prairieridge.example.com"]
    portal.read = (200, odd)
    refused(avery.post(DRAFT, json=WRITTEN), 409, "This Proposal has no contact with an email address.")
    assert not getattr(on["google"], "draft_body", None)


def test_a_portal_contact_whose_address_is_an_unconfirmed_bd_email_still_gets_the_draft(avery, portal, on, bd_db):
    """BD's "Confirm the email first" (#1068) is in BD's own Draft email checks, not in the draft maker this
    route shares: a Proposal's contacts are the portal's, so the BD contact with the same address being an
    Unconfirmed email changes nothing here (spec #1064 decision 7)."""
    from test_bd_unconfirmed_values import filled

    filled(bd_db, 21, "email", PRIMARY)              # Dana Whitlow's BD email, as the Nightly search left it
    got = ok(avery.post(DRAFT, json=WRITTEN))
    assert got["draft"]["to"] == [PRIMARY, SITE]
