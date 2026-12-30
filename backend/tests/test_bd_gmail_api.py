"""Gmail follow-up drafts at the HTTP seam: the real app, a real Postgres, Google and Claude faked.

    GET  /api/bd/gmail                                   the person's connection
    POST /api/bd/gmail/connect  ->  GET /api/bd/gmail/callback   Connect, with a signed single-use state
    POST /api/bd/gmail/disconnect
    POST /api/bd/interactions/{id}/gmail-draft/preview    Claude writes it; nothing saved
    POST /api/bd/interactions/{id}/gmail-draft            saved in the person's Gmail drafts, never sent
    POST /api/bd/contacts/{id}/gmail-draft/preview        the header's Draft email: the newest call, or a check-in
    POST /api/bd/contacts/{id}/gmail-draft                saved the same way
    POST /api/bd/contacts/{id}/gmail-compose              the envelope: a BLANK draft, opened in Gmail

Google is an httpx.MockTransport behind bd/gmail.py (the one door, with its allowlist); Claude is a
runner handed to bd/gmail_drafts.set_runner, the way main.py hands the call summary's runner over.

The fixture seed (bd/ops/fixture_seed.py): 1 Avery Quill (salesperson), 3 Casey Moret (assistant),
5 Emery Stoll (admin); 21 Dana Whitlow of Prairie Ridge Builders LLC, dana.whitlow@prairieridge.example.com,
notes "Prefers a call before nine.", her call 101 (Avery's, answered, "Talked through the spring floor
schedule.") and voicemail 102; 25 Priya Nandan's call 104 has no summary. Everything is made up.
"""
from __future__ import annotations

import base64
import email
import json
import logging
import urllib.parse

import httpx
import pytest
from cryptography.fernet import Fernet

from bd import config as bd_config
from bd import gmail
from bd import gmail_drafts as gd

AVERY, CASEY, EMERY = 1, 3, 5
DANA, PRIYA, WES = 21, 25, 32
DANA_CALL, DANA_VOICEMAIL, PRIYA_CALL = 101, 102, 104
DANA_EMAIL = "dana.whitlow@prairieridge.example.com"
GMAIL_ADDRESS = "avery.quill@example.com"
REFRESH = "rt-avery-0001-very-secret"
ACCESS = "at-avery-0001-secret"
CODE = "4/good-code-secret"
SIGNATURE = '<div dir="ltr"><b>Avery Quill</b><br>Treadwell<br>816-555-0100</div>'
TRANSCRIPT = "Them: My budget is forty thousand and the gate code is 4471."
REPLY = {"subject": "Spring floor schedule",
         "body": "Hi Dana,\n\nThanks for talking through the spring floor schedule. I'll send the board this week."}
STATUS = "/api/bd/gmail"
CONNECT = "/api/bd/gmail/connect"
CALLBACK = "/api/bd/gmail/callback"
DISCONNECT = "/api/bd/gmail/disconnect"


def preview_url(iid):
    return "/api/bd/interactions/%d/gmail-draft/preview" % iid


def save_url(iid):
    return "/api/bd/interactions/%d/gmail-draft" % iid


def ok(r):
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True, body
    return body


def refused(r, status, message):
    assert r.status_code == status, r.text
    body = r.json()
    assert body["ok"] is False and body["message"] == message, body
    return body


def _id_token(claims):
    return "h." + base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=") + ".s"


class FakeGoogle:
    """Google's token, revoke, send-as and drafts endpoints, recording every request."""

    def __init__(self):
        self.seen = []
        self.revoked = set()
        self.scope = "openid email %s %s" % gmail.NEEDED_SCOPES
        self.drafts_status = 200
        self.drafts_reason = None           # a Gmail API error reason with drafts_status (403 ...)
        self.draft_raw = None
        self.email = GMAIL_ADDRESS          # the Google account that said yes at the consent page

    def __call__(self, request: httpx.Request):
        url = str(request.url)
        form = dict(httpx.QueryParams(request.content.decode())) if request.method == "POST" and \
            request.headers.get("content-type", "").startswith("application/x-www-form") else {}
        self.seen.append((request.method, url, form, request.headers.get("authorization")))
        if url == gmail.TOKEN_URL and form.get("grant_type") == "authorization_code":
            if form.get("code") != CODE:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json={
                "access_token": ACCESS, "refresh_token": REFRESH, "scope": self.scope,
                "id_token": _id_token({"email": self.email, "email_verified": True})})
        if url == gmail.TOKEN_URL and form.get("grant_type") == "refresh_token":
            if form.get("refresh_token") != REFRESH or REFRESH in self.revoked:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(200, json={"access_token": ACCESS, "expires_in": 3599})
        if url == gmail.REVOKE_URL:
            self.revoked.add(form.get("token"))
            return httpx.Response(200, json={})
        if url == gmail.SEND_AS_URL:
            return httpx.Response(200, json={"sendAs": [
                {"sendAsEmail": GMAIL_ADDRESS, "isPrimary": True, "isDefault": True, "signature": SIGNATURE}]})
        if url == gmail.DRAFTS_URL:
            if self.drafts_status != 200:
                err = {"code": self.drafts_status}
                if self.drafts_reason:
                    err.update(errors=[{"domain": "global", "reason": self.drafts_reason}],
                               status="PERMISSION_DENIED" if self.drafts_status == 403 else "UNKNOWN")
                return httpx.Response(self.drafts_status, json={"error": err})
            self.draft_body = json.loads(request.content)
            return httpx.Response(200, json={"id": "r-5571", "message": {"id": "18c2f3a9b7d4e1f0",
                                                                         "threadId": "18c2f3a9b7d4e1f0"}})
        return httpx.Response(404, json={})

    def calls(self):
        return [(m, u) for m, u, _f, _a in self.seen]


class FakeClaude:
    def __init__(self, answer=REPLY):
        self.answer = answer
        self.calls = []

    def __call__(self, user_input, system_prompt, model):
        self.calls.append({"input": user_input, "prompt": system_prompt, "model": model})
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


@pytest.fixture
def google():
    fake = FakeGoogle()
    gmail.set_transport(httpx.MockTransport(fake))
    yield fake
    gmail.set_transport(None)
    assert set(fake.calls()) <= gmail.ALLOWED, "only the allowlist ever reached Google"
    sent = [u for _m, u in fake.calls() if "send" in urllib.parse.urlsplit(u).path.split("/")]
    assert not sent, "nothing was ever sent"


@pytest.fixture
def claude():
    fake = FakeClaude()
    gd.set_runner(fake)
    gd._previews.clear()
    yield fake
    gd.set_runner(None)
    gd._previews.clear()


@pytest.fixture
def on(monkeypatch, bd_seeded, google, claude):
    """The feature on: a Google client and a Fernet key."""
    monkeypatch.setattr(bd_config, "BD_GMAIL_CLIENT_ID", "cid.apps.example.com")
    monkeypatch.setattr(bd_config, "BD_GMAIL_CLIENT_SECRET", "client-secret-value")
    monkeypatch.setattr(bd_config, "BD_GMAIL_TOKEN_KEY", Fernet.generate_key().decode())
    return {"google": google, "claude": claude}


HEADERS = {"x-forwarded-proto": "https", "x-forwarded-host": "staging.proposals.example.com"}


def start(client, return_to="/bd/contact.html?id=21"):
    r = client.post(CONNECT, json={"return_to": return_to}, headers=HEADERS)
    return dict(httpx.URL(ok(r)["url"]).params)


def come_back(bd_client, params):
    return bd_client.get(CALLBACK, params=params, follow_redirects=False)


def connect(bd_client, client, return_to="/bd/contact.html?id=21"):
    q = start(client, return_to)
    r = come_back(bd_client, {"code": CODE, "state": q["state"]})
    assert r.status_code == 303, r.text
    return q, r


def gmail_row(bd_db, uid=AVERY):
    return bd_db.execute("select * from bd.gmail_connections where user_id = %s", (uid,)).fetchone()


def count(bd_db, sql, *args):
    return bd_db.execute(sql, args).fetchone()["n"]


# ── off ──────────────────────────────────────────────────────────────────────────────────────────
def test_with_the_feature_off_every_route_says_so_and_google_is_never_called(bd_seeded, bd_as_user, google, claude):
    avery = bd_as_user(AVERY)
    assert ok(avery.get(STATUS))["gmail"] == {"available": False, "connected": False, "email": None,
                                              "connected_at": None, "message": gd.OFF, "dropped": False}
    for r in (avery.post(CONNECT, json={}), avery.post(preview_url(DANA_CALL)),
              avery.post(save_url(DANA_CALL), json=REPLY)):
        assert refused(r, 409, gd.OFF)["fields"] == {"gmail": gd.OFF}
    assert ok(avery.post(DISCONNECT))["gmail"]["available"] is False
    assert google.seen == [] and claude.calls == []


def test_a_key_that_is_not_a_fernet_key_keeps_it_off(on, bd_as_user, monkeypatch):
    monkeypatch.setattr(bd_config, "BD_GMAIL_TOKEN_KEY", "not-a-key")
    assert ok(bd_as_user(AVERY).get(STATUS))["gmail"]["message"] == gd.OFF


# ── Connect and the callback ─────────────────────────────────────────────────────────────────────
def test_connect_sends_the_browser_to_google_and_the_callback_keeps_the_token_encrypted(
        on, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    assert ok(avery.get(STATUS))["gmail"] == {"available": True, "connected": False, "email": None,
                                              "connected_at": None, "message": gd.CONNECT_FIRST, "dropped": False}
    q, r = connect(bd_client, avery)
    assert q["redirect_uri"] == "https://staging.proposals.example.com/api/bd/gmail/callback"
    assert (q["client_id"], q["access_type"], q["prompt"], q["login_hint"]) == (
        "cid.apps.example.com", "offline", "consent", "avery.quill@example.com")
    assert r.headers["location"] == "/bd/contact.html?id=21&gmail=connected"
    # The code went to Google with the same redirect address and the PKCE verifier.
    [(_m, _u, form, _a)] = [s for s in on["google"].seen if s[2].get("grant_type") == "authorization_code"]
    assert form["redirect_uri"] == q["redirect_uri"] and form["code_verifier"]
    row = gmail_row(bd_db)
    assert row["gmail_address"] == GMAIL_ADDRESS and row["disconnected_at"] is None
    assert REFRESH not in row["refresh_token_enc"]
    assert Fernet(bd_config.BD_GMAIL_TOKEN_KEY.encode()).decrypt(row["refresh_token_enc"].encode()).decode() == REFRESH
    got = ok(avery.get(STATUS))["gmail"]
    assert (got["connected"], got["email"], got["message"]) == (True, GMAIL_ADDRESS, None) and got["connected_at"]
    assert count(bd_db, "select count(*) as n from bd.gmail_connect_states") == 0, "the state was used up"


def test_the_callback_needs_no_sign_in_but_only_for_get(on, bd_as_user, bd_client, monkeypatch, real_verify_identity):
    import supabase_client

    q = start(bd_as_user(AVERY))
    monkeypatch.setattr(supabase_client, "verify_identity", real_verify_identity)
    r = bd_client.post(CALLBACK, params={"code": CODE, "state": q["state"]})
    assert r.status_code == 401
    r = come_back(bd_client, {"code": CODE, "state": q["state"]})
    assert r.status_code == 303 and r.headers["location"].endswith("gmail=connected")


def test_a_state_is_used_once(on, bd_as_user, bd_client, bd_db):
    q, _ = connect(bd_client, bd_as_user(AVERY))
    bd_db.execute("delete from bd.gmail_connections")
    r = come_back(bd_client, {"code": CODE, "state": q["state"]})
    assert r.headers["location"] == "/bd/contact.html?id=21&gmail=expired"
    assert gmail_row(bd_db) is None


@pytest.mark.parametrize("state", ["", "x", "a.b", "not-signed.at-all-really"], ids=["empty", "word", "dot", "junk"])
def test_a_state_this_server_did_not_sign_goes_nowhere(on, bd_client, bd_db, state):
    r = come_back(bd_client, {"code": CODE, "state": state})
    assert (r.status_code, r.headers["location"]) == (303, "/bd/?gmail=expired")
    assert on["google"].seen == [] and gmail_row(bd_db) is None


def test_a_tampered_state_cannot_change_who_or_where(on, bd_as_user, bd_client, bd_db):
    q = start(bd_as_user(AVERY))
    body, sig = q["state"].split(".")
    data = json.loads(gd._unb64(body))
    for change in ({"m": "someone.else@example.com"}, {"r": "/bd/admin.html"}):
        forged = gd._b64(json.dumps(dict(data, **change), separators=(",", ":")).encode()) + "." + sig
        r = come_back(bd_client, {"code": CODE, "state": forged})
        assert r.headers["location"] == "/bd/?gmail=expired"
    assert on["google"].seen == [] and count(bd_db, "select count(*) as n from bd.gmail_connections") == 0


def test_a_state_older_than_ten_minutes_is_refused(on, bd_as_user, bd_client, bd_db, monkeypatch):
    q = start(bd_as_user(AVERY))
    real = gd._now
    monkeypatch.setattr(gd, "_now", lambda: real() + gd.STATE_TTL_S + 1)
    r = come_back(bd_client, {"code": CODE, "state": q["state"]})
    # A state this server signed goes back to the page it named (so a board says so too), even
    # once it has run out; only an unsigned or tampered one falls back to /bd/.
    assert r.headers["location"] == "/bd/contact.html?id=21&gmail=expired" and gmail_row(bd_db) is None


def test_saying_no_at_google_keeps_nothing(on, bd_as_user, bd_client, bd_db):
    q = start(bd_as_user(AVERY), "/bd/")
    r = come_back(bd_client, {"error": "access_denied", "state": q["state"]})
    assert r.headers["location"] == "/bd/?gmail=denied"
    assert gmail_row(bd_db) is None and on["google"].seen == []


def test_an_unticked_permission_keeps_nothing_and_gives_the_grant_back(on, bd_as_user, bd_client, bd_db):
    on["google"].scope = "openid email " + gmail.SCOPE_COMPOSE
    q, r = connect(bd_client, bd_as_user(AVERY))
    assert r.headers["location"].endswith("gmail=missing_permission")
    assert gmail_row(bd_db) is None and REFRESH in on["google"].revoked


@pytest.mark.parametrize("other", ["someone.else@example.com", "avery.quill@personal.example.net"],
                         ids=["a_colleague", "a_second_account"])
def test_a_google_account_that_is_not_the_logins_own_keeps_nothing(on, bd_as_user, bd_client, bd_db, other):
    """The state proves who STARTED Connect, not who finished it: a consent link handed to a colleague
    (or a second Google account picked by mistake) never puts that mailbox on this login."""
    on["google"].email = other
    q, r = connect(bd_client, bd_as_user(AVERY))
    assert r.headers["location"] == "/bd/contact.html?id=21&gmail=wrong_account"
    assert gmail_row(bd_db) is None and REFRESH in on["google"].revoked
    assert count(bd_db, "select count(*) as n from bd.events where kind = 'gmail_connected'") == 0


def test_the_logins_own_account_matches_whatever_its_case(on, bd_as_user, bd_client, bd_db):
    on["google"].email = "Avery.Quill@Example.com"
    q, r = connect(bd_client, bd_as_user(AVERY))
    assert r.headers["location"].endswith("gmail=connected")
    assert gmail_row(bd_db)["gmail_address"] == GMAIL_ADDRESS


def test_a_login_turned_off_before_the_callback_is_not_connected(on, bd_as_user, bd_client, bd_db):
    q = start(bd_as_user(AVERY))
    bd_db.execute("update bd.users set active = false where id = %s", (AVERY,))
    r = come_back(bd_client, {"code": CODE, "state": q["state"]})
    assert r.headers["location"].endswith("gmail=not_allowed") and gmail_row(bd_db) is None


def test_a_bad_code_is_failed(on, bd_as_user, bd_client, bd_db):
    q = start(bd_as_user(AVERY))
    r = come_back(bd_client, {"code": "4/someone-elses", "state": q["state"]})
    assert r.headers["location"].endswith("gmail=failed") and gmail_row(bd_db) is None


@pytest.mark.parametrize("value", ["https://evil.example.com/bd/", "//evil.example.com/", "/api/bd/me", "/bd/../x"])
def test_connect_returns_only_to_a_bd_page(on, bd_as_user, value):
    r = bd_as_user(AVERY).post(CONNECT, json={"return_to": value}, headers=HEADERS)
    assert refused(r, 400, "Some fields need fixing.")["fields"] == {"return_to": gd.BAD_RETURN}


def test_connect_refuses_a_host_it_cannot_name(on, bd_as_user):
    r = bd_as_user(AVERY).post(CONNECT, json={}, headers={"x-forwarded-host": "evil.example.com/path?x="})
    assert r.status_code == 400


# ── BD Admin's People table ──────────────────────────────────────────────────────────────────────
def test_the_people_table_shows_who_is_connected(on, bd_as_user, bd_client):
    connect(bd_client, bd_as_user(AVERY))
    items = ok(bd_as_user(EMERY).get("/api/bd/admin/users"))["items"]
    by_id = {u["id"]: u["gmail"] for u in items}
    assert by_id[AVERY]["email"] == GMAIL_ADDRESS and by_id[AVERY]["connected_at"]
    assert all(v is None for k, v in by_id.items() if k != AVERY)
    ok(bd_as_user(AVERY).post(DISCONNECT))
    assert all(u["gmail"] is None for u in ok(bd_as_user(EMERY).get("/api/bd/admin/users"))["items"])


# ── Disconnect ───────────────────────────────────────────────────────────────────────────────────
def test_disconnect_ends_it_here_and_at_google(on, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    got = ok(avery.post(DISCONNECT))["gmail"]
    assert (got["connected"], got["message"]) == (False, gd.CONNECT_FIRST)
    row = gmail_row(bd_db)
    assert (row["refresh_token_enc"], row["disconnected_reason"]) == (None, "disconnected")
    assert REFRESH in on["google"].revoked
    refused(avery.post(save_url(DANA_CALL), json=REPLY), 409, gd.CONNECT_FIRST)
    assert ok(avery.post(DISCONNECT))["gmail"]["connected"] is False, "disconnecting twice is fine"


# ── Claude writes it ─────────────────────────────────────────────────────────────────────────────
def test_the_preview_reads_the_summary_and_notes_never_the_transcript_and_saves_nothing(on, bd_as_user, bd_db):
    bd_db.execute("update bd.interactions set transcript = %s where id = %s", (TRANSCRIPT, DANA_CALL))
    events = count(bd_db, "select count(*) as n from bd.events")
    got = ok(bd_as_user(AVERY).post(preview_url(DANA_CALL)))["email"]
    assert got == {"interaction_id": DANA_CALL, "contact_id": DANA, "to": DANA_EMAIL,
                   "subject": REPLY["subject"], "body": REPLY["body"]}
    [c] = on["claude"].calls
    assert "Talked through the spring floor schedule." in c["input"]
    assert "Dana Whitlow" in c["input"] and "Prairie Ridge Builders" in c["input"] and "Avery Quill" in c["input"]
    assert "Prefers a call before nine." in c["input"] and "Left a message." in c["input"]
    assert "forty thousand" not in c["input"] and "4471" not in c["input"], "never the transcript"
    assert "forty thousand" not in c["prompt"] and "JSON" in c["prompt"] and "signature" in c["prompt"]
    assert c["model"] == bd_config.BD_CALL_SUMMARY_MODEL
    assert count(bd_db, "select count(*) as n from bd.events") == events, "a preview saves nothing"
    assert on["google"].seen == [], "a preview never reaches Google"


def test_the_preview_refuses_plainly(on, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    refused(avery.post(preview_url(999999)), 404, gd.NO_CALL)
    refused(avery.post(preview_url(DANA_VOICEMAIL)), 409, gd.NOT_A_CALL)
    refused(avery.post(preview_url(PRIYA_CALL)), 409, gd.NO_SUMMARY)
    bd_db.execute("update bd.contacts set email = null where id = %s", (DANA,))
    assert refused(avery.post(preview_url(DANA_CALL)), 409, gd.NO_EMAIL)["fields"] == {"to": gd.NO_EMAIL}
    bd_db.execute("update bd.contacts set email = 'a@example.com, b@example.com' where id = %s", (DANA,))
    refused(avery.post(preview_url(DANA_CALL)), 409, gd.BAD_EMAIL)
    assert on["claude"].calls == []


def test_claude_failing_is_a_plain_503(on, bd_as_user):
    on["claude"].answer = RuntimeError("the CLI timed out")
    refused(bd_as_user(AVERY).post(preview_url(DANA_CALL)), 503, gd.CLAUDE_FAILED)
    on["claude"].answer = {"subject": "Only a subject"}
    refused(bd_as_user(AVERY).post(preview_url(DANA_CALL)), 503, gd.CLAUDE_FAILED)


def test_no_claude_on_the_server_is_a_plain_503(on, bd_as_user, monkeypatch):
    from bd import call_summary_worker

    gd.set_runner(None)
    monkeypatch.setattr(call_summary_worker, "_RUNNER", None)
    refused(bd_as_user(AVERY).post(preview_url(DANA_CALL)), 503, gd.CLAUDE_MISSING)


def test_too_many_previews_in_a_minute(on, bd_as_user):
    avery = bd_as_user(AVERY)
    for _ in range(gd.PREVIEWS_PER_MINUTE):
        ok(avery.post(preview_url(DANA_CALL)))
    assert avery.post(preview_url(DANA_CALL)).status_code == 429


# ── Save to Gmail drafts ─────────────────────────────────────────────────────────────────────────
def test_save_makes_a_new_draft_with_the_signature_and_a_quiet_history_line(on, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    on["google"].seen.clear()
    before_contact = bd_db.execute("select * from bd.contacts_summary where id = %s", (DANA,)).fetchone()
    interactions = count(bd_db, "select count(*) as n from bd.interactions")
    body = {"subject": "Spring floor schedule (edited)", "body": "Hi Dana,\n\nThanks for the call.\nTalk Friday."}
    got = ok(avery.post(save_url(DANA_CALL), json=body))
    assert got["draft"] == {"id": "r-5571", "interaction_id": DANA_CALL, "contact_id": DANA, "from": GMAIL_ADDRESS,
                            "to": DANA_EMAIL, "subject": body["subject"],
                            "gmail_url": "https://mail.google.com/mail/?authuser=avery.quill@example.com"
                                         "#drafts?compose=18c2f3a9b7d4e1f0"}
    assert got["event"]["action"] == "email_drafted" and got["event"]["by"] == {"id": AVERY, "name": "Avery Quill"}
    # Exactly: a fresh access token, READ the signature, create the draft. Never a send.
    assert on["google"].calls() == [("POST", gmail.TOKEN_URL), ("GET", gmail.SEND_AS_URL), ("POST", gmail.DRAFTS_URL)]
    assert on["google"].seen[1][3] == "Bearer " + ACCESS
    sent = on["google"].draft_body
    assert set(sent) == {"message"} and set(sent["message"]) == {"raw"}, "a new email: no threadId"
    msg = email.message_from_bytes(base64.urlsafe_b64decode(sent["message"]["raw"]))
    assert msg["To"] == "Dana Whitlow <%s>" % DANA_EMAIL and msg["From"] == "Avery Quill <%s>" % GMAIL_ADDRESS
    assert msg["Subject"] == body["subject"] and msg["In-Reply-To"] is None and msg["References"] is None
    text, rich = [p.get_payload(decode=True).decode() for p in msg.get_payload()]
    assert text.startswith(body["body"]) and text.rstrip().endswith("-- \nAvery Quill\nTreadwell\n816-555-0100")
    assert "<b>Avery Quill</b>" in rich and "Talk Friday." in rich
    # The history line: an event, by Avery; never an interaction, never a touch.
    items = ok(avery.get("/api/bd/contacts/%d/interactions" % DANA))["items"]
    assert items[0]["type"] == "event" and items[0]["event"] == {
        "action": "email_drafted", "by": {"id": AVERY, "name": "Avery Quill"}, "detail": None,
        "contact": {"id": DANA, "name": "Dana Whitlow", "company": {"id": 10, "name": "Prairie Ridge Builders LLC"}}}
    assert count(bd_db, "select count(*) as n from bd.interactions") == interactions
    after_contact = bd_db.execute("select * from bd.contacts_summary where id = %s", (DANA,)).fetchone()
    assert after_contact == before_contact, "pace, cadence and the last touch never move"


def test_save_checks_the_subject_and_body(on, bd_as_user):
    avery = bd_as_user(AVERY)
    got = refused(avery.post(save_url(DANA_CALL), json={"subject": " ", "body": ""}), 400, "Some fields need fixing.")
    assert got["fields"] == {"subject": "Type a subject.", "body": "Type the email."}
    got = refused(avery.post(save_url(DANA_CALL), json={"subject": "s" * 201, "body": "b" * 10001}), 400,
                  "Some fields need fixing.")
    assert set(got["fields"]) == {"subject", "body"}
    assert on["google"].seen == []


def test_save_before_connecting_says_connect_first(on, bd_as_user):
    got = refused(bd_as_user(AVERY).post(save_url(DANA_CALL), json=REPLY), 409, gd.CONNECT_FIRST)
    assert got["fields"] == {"gmail": gd.CONNECT_FIRST} and on["google"].seen == []


def test_a_connection_google_ended_says_connect_again(on, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    on["google"].revoked.add(REFRESH)            # revoked at Google (myaccount.google.com, a password change)
    events = count(bd_db, "select count(*) as n from bd.events where kind = 'email_drafted'")
    assert refused(avery.post(save_url(DANA_CALL), json=REPLY), 409, gd.ENDED)["fields"] == {"gmail": gd.ENDED}
    row = gmail_row(bd_db)
    assert (row["refresh_token_enc"], row["disconnected_reason"]) == (None, "expired")
    assert ok(avery.get(STATUS))["gmail"]["message"] == gd.ENDED
    calls = len(on["google"].seen)
    refused(avery.post(save_url(DANA_CALL), json=REPLY), 409, gd.ENDED)
    assert len(on["google"].seen) == calls, "an ended connection makes no Google call"
    assert count(bd_db, "select count(*) as n from bd.events where kind = 'email_drafted'") == events
    # Connecting again puts it right.
    connect(bd_client, avery)
    on["google"].revoked.discard(REFRESH)
    ok(avery.post(save_url(DANA_CALL), json=REPLY))


def test_a_gmail_403_for_a_missing_scope_ends_the_connection_too(on, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    on["google"].drafts_status, on["google"].drafts_reason = 403, "insufficientPermissions"
    refused(avery.post(save_url(DANA_CALL), json=REPLY), 409, gd.ENDED)
    assert gmail_row(bd_db)["disconnected_reason"] == "expired"


@pytest.mark.parametrize("status, reason", [(403, "userRateLimitExceeded"), (403, "rateLimitExceeded"),
                                            (403, "accessNotConfigured"), (403, None), (429, "rateLimitExceeded")],
                         ids=["user_rate", "rate", "api_not_enabled", "no_reason", "429"])
def test_a_gmail_refusal_that_is_not_about_the_grant_keeps_the_connection(on, bd_as_user, bd_client, bd_db,
                                                                          status, reason):
    """A rate limit, the Gmail API not enabled in the Cloud project or a policy block is not the
    person's grant ending: it says Gmail isn't answering, keeps the token, and the next save works."""
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    on["google"].drafts_status, on["google"].drafts_reason = status, reason
    refused(avery.post(save_url(DANA_CALL), json=REPLY), 503, gd.GMAIL_DOWN)
    row = gmail_row(bd_db)
    assert row["disconnected_at"] is None and row["refresh_token_enc"]
    assert ok(avery.get(STATUS))["gmail"]["connected"] is True
    on["google"].drafts_status = 200
    ok(avery.post(save_url(DANA_CALL), json=REPLY))


def test_gmail_down_is_a_503_and_keeps_the_connection(on, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    on["google"].drafts_status = 500
    refused(avery.post(save_url(DANA_CALL), json=REPLY), 503, gd.GMAIL_DOWN)
    assert gmail_row(bd_db)["disconnected_at"] is None
    assert count(bd_db, "select count(*) as n from bd.events where kind = 'email_drafted'") == 0


def test_a_new_key_cannot_read_the_old_token_so_it_asks_to_connect_again(on, bd_as_user, bd_client, bd_db,
                                                                       monkeypatch):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    monkeypatch.setattr(bd_config, "BD_GMAIL_TOKEN_KEY", Fernet.generate_key().decode())
    on["google"].seen.clear()
    refused(avery.post(save_url(DANA_CALL), json=REPLY), 409, gd.ENDED)
    assert on["google"].seen == []


def test_a_contact_with_no_email_cannot_be_drafted_to(on, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    bd_db.execute("update bd.contacts set email = '' where id = %s", (DANA,))
    on["google"].seen.clear()
    refused(avery.post(save_url(DANA_CALL), json=REPLY), 409, gd.NO_EMAIL)
    assert on["google"].seen == []


# ── who ──────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("uid", [CASEY, 4], ids=["assistant", "manager"])
def test_only_people_who_can_send_may_use_it(on, bd_as_user, uid):
    who = bd_as_user(uid)
    for r in (who.get(STATUS), who.post(CONNECT, json={}), who.post(DISCONNECT), who.post(preview_url(DANA_CALL)),
              who.post(save_url(DANA_CALL), json=REPLY)):
        refused(r, 403, "Your role can't do that.")
    assert on["claude"].calls == [] and on["google"].seen == []


def test_an_admin_may(on, bd_as_user, bd_client):
    emery = bd_as_user(EMERY)
    ok(emery.post(preview_url(DANA_CALL)))
    q = start(emery)
    assert q["login_hint"] == "emery.stoll@example.com"


# ── Draft email from the contact page's header (per contact, not per call) ───────────────────────
def contact_preview_url(cid):
    return "/api/bd/contacts/%d/gmail-draft/preview" % cid


def contact_save_url(cid):
    return "/api/bd/contacts/%d/gmail-draft" % cid


def add_call(bd_db, cid, summary, at, kind="call"):
    return bd_db.execute(
        "insert into bd.interactions (contact_id, user_id, kind, direction, outcome, occurred_at, summary)"
        " values (%s, 1, %s, 'out', %s, %s::timestamptz, %s) returning id",
        (cid, kind, "answered" if kind == "call" else None, at, summary)).fetchone()["id"]


def test_the_header_draft_writes_from_the_newest_call_with_a_summary(on, bd_as_user, bd_db):
    """Dana's newest call with words wins: a newer call with no summary and a newer voicemail are passed
    over, an older call too. The prompt is the per-call one, so the email is the same follow-up."""
    older = add_call(bd_db, DANA, "An older call about the parking lot.", "2026-09-01 10:00:00-05")
    newest = add_call(bd_db, DANA, "Agreed to walk the warehouse floor next week.", "2026-10-30 10:00:00-05")
    add_call(bd_db, DANA, "", "2026-11-03 10:00:00-06")                      # newer, but no words
    events = count(bd_db, "select count(*) as n from bd.events")
    got = ok(bd_as_user(AVERY).post(contact_preview_url(DANA)))["email"]
    assert got == {"interaction_id": newest, "contact_id": DANA, "to": DANA_EMAIL,
                   "subject": REPLY["subject"], "body": REPLY["body"]}
    [c] = on["claude"].calls
    assert c["prompt"] == gd.SYSTEM_PROMPT
    assert "<summary>\nAgreed to walk the warehouse floor next week.\n</summary>" in c["input"]
    assert "An older call about the parking lot." in c["input"], "the older call is in the recent entries"
    assert "Prefers a call before nine." in c["input"] and "Dana Whitlow" in c["input"]
    assert older != newest
    assert count(bd_db, "select count(*) as n from bd.events") == events and on["google"].seen == []


def test_with_no_call_that_has_a_summary_it_writes_a_check_in_and_says_there_was_no_call(on, bd_as_user, bd_db):
    """Priya's one call (104, the phone system's missed call) has no words: Claude writes a short check-in
    from her name, company and notes, told plainly that there was no call."""
    bd_db.execute("update bd.contacts set notes = 'Asked about sealing the shop floor.' where id = %s", (PRIYA,))
    on["claude"].answer = {"subject": "Checking in", "body": "Hi Priya,\n\nI wanted to check in about the shop floor."}
    got = ok(bd_as_user(AVERY).post(contact_preview_url(PRIYA)))["email"]
    assert got == {"interaction_id": None, "contact_id": PRIYA, "to": "priya@cedarcreek.example.com",
                   "subject": "Checking in", "body": "Hi Priya,\n\nI wanted to check in about the shop floor."}
    [c] = on["claude"].calls
    assert c["prompt"] == gd.CHECKIN_PROMPT and c["prompt"] != gd.SYSTEM_PROMPT
    assert "no phone call" in c["prompt"].lower() and "never thank them for a call" in c["prompt"].lower()
    assert "invent" in c["prompt"] and "3 to 6" in c["prompt"] and "JSON" in c["prompt"]
    assert "Priya Nandan" in c["input"] and "Cedar Creek Concrete" in c["input"] and "Avery Quill" in c["input"]
    assert "Asked about sealing the shop floor." in c["input"]
    assert "No phone call has been logged with a summary" in c["input"]
    assert "<summary>" not in c["input"] and "The call:" not in c["input"]
    assert c["model"] == bd_config.BD_CALL_SUMMARY_MODEL


def test_a_check_in_may_mention_a_logged_meeting_as_written_and_never_denies_it(on, bd_as_user, bd_db):
    """Priya has no call with words, but a logged meeting ("Walked the lot."). The check-in gets the
    meeting in her entries, and the prompt lets Claude mention it as written: it rules out only a phone
    call, never a meeting that is logged (the two must not contradict each other)."""
    add_call(bd_db, PRIYA, "Walked the lot.", "2026-10-28 10:00:00-05", kind="meeting")
    ok(bd_as_user(AVERY).post(contact_preview_url(PRIYA)))
    [c] = on["claude"].calls
    assert c["prompt"] == gd.CHECKIN_PROMPT
    assert "<history>\n- 2026-10-28, meeting: Walked the lot.\n</history>" in c["input"]
    assert "did happen, exactly as written" in c["input"]
    prompt = c["prompt"].lower()
    assert "never thank them for a call" in prompt and "never make up a call" in prompt
    assert "a meeting, an email, a text" in prompt and "only as it is written there" in prompt
    for denial in ("never say you spoke or met", "never recap a conversation", "there was no phone call:"):
        assert denial not in prompt, denial


def test_a_contact_with_no_entries_at_all_gets_a_check_in(on, bd_as_user):
    got = ok(bd_as_user(AVERY).post(contact_preview_url(WES)))["email"]
    assert got["interaction_id"] is None and got["to"] == "wes@osageplains.example.com"
    assert on["claude"].calls[0]["prompt"] == gd.CHECKIN_PROMPT


def test_the_header_draft_refuses_plainly(on, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    refused(avery.post(contact_preview_url(999999)), 404, gd.NO_CONTACT)
    refused(avery.post(contact_save_url(999999), json=REPLY), 404, gd.NO_CONTACT)
    refused(avery.post("/api/bd/contacts/abc/gmail-draft/preview"), 404, gd.NO_CONTACT)
    bd_db.execute("update bd.contacts set email = null where id = %s", (DANA,))
    assert refused(avery.post(contact_preview_url(DANA)), 409, gd.NO_EMAIL)["fields"] == {"to": gd.NO_EMAIL}
    bd_db.execute("update bd.contacts set email = 'a@example.com, b@example.com' where id = %s", (DANA,))
    refused(avery.post(contact_preview_url(DANA)), 409, gd.BAD_EMAIL)
    assert on["claude"].calls == [] and on["google"].seen == []


def test_the_header_draft_shares_the_rate_limit_and_claudes_failures(on, bd_as_user):
    avery = bd_as_user(AVERY)
    for n in range(gd.PREVIEWS_PER_MINUTE):
        ok(avery.post((contact_preview_url(DANA) if n % 2 else preview_url(DANA_CALL))))
    assert avery.post(contact_preview_url(DANA)).status_code == 429
    gd._previews.clear()
    on["claude"].answer = RuntimeError("the CLI timed out")
    refused(avery.post(contact_preview_url(PRIYA)), 503, gd.CLAUDE_FAILED)


def test_the_header_save_writes_the_same_draft_and_names_the_call_it_came_from(on, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    on["google"].seen.clear()
    before_contact = bd_db.execute("select * from bd.contacts_summary where id = %s", (DANA,)).fetchone()
    interactions = count(bd_db, "select count(*) as n from bd.interactions")
    body = {"subject": "Spring floor schedule", "body": "Hi Dana,\n\nThanks for the call.", "interaction_id": DANA_CALL}
    got = ok(avery.post(contact_save_url(DANA), json=body))
    assert got["draft"] == {"id": "r-5571", "interaction_id": DANA_CALL, "contact_id": DANA, "from": GMAIL_ADDRESS,
                            "to": DANA_EMAIL, "subject": body["subject"],
                            "gmail_url": "https://mail.google.com/mail/?authuser=avery.quill@example.com"
                                         "#drafts?compose=18c2f3a9b7d4e1f0"}
    assert got["event"]["action"] == "email_drafted" and got["event"]["by"] == {"id": AVERY, "name": "Avery Quill"}
    assert on["google"].calls() == [("POST", gmail.TOKEN_URL), ("GET", gmail.SEND_AS_URL), ("POST", gmail.DRAFTS_URL)]
    sent = on["google"].draft_body
    assert set(sent) == {"message"} and set(sent["message"]) == {"raw"}, "a new email: no threadId"
    msg = email.message_from_bytes(base64.urlsafe_b64decode(sent["message"]["raw"]))
    assert msg["To"] == "Dana Whitlow <%s>" % DANA_EMAIL and msg["In-Reply-To"] is None
    text, _rich = [p.get_payload(decode=True).decode() for p in msg.get_payload()]
    assert text.rstrip().endswith("-- \nAvery Quill\nTreadwell\n816-555-0100"), "the signature is appended"
    row = bd_db.execute("select actor_id, contact_id, data from bd.events where kind = 'email_drafted'"
                        " order by id desc limit 1").fetchone()
    assert (row["actor_id"], row["contact_id"]) == (AVERY, DANA)
    assert row["data"] == {"interaction_id": DANA_CALL, "gmail_draft_id": "r-5571", "company_id": 10}
    assert count(bd_db, "select count(*) as n from bd.interactions") == interactions
    assert bd_db.execute("select * from bd.contacts_summary where id = %s", (DANA,)).fetchone() == before_contact, \
        "never a touch"


def test_a_check_in_saves_with_no_call(on, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    for extra in ({}, {"interaction_id": None}):
        got = ok(avery.post(contact_save_url(PRIYA), json=dict({"subject": "Checking in", "body": "Hi Priya."}, **extra)))
        assert got["draft"]["interaction_id"] is None and got["draft"]["to"] == "priya@cedarcreek.example.com"
        row = bd_db.execute("select data from bd.events where kind = 'email_drafted' order by id desc limit 1").fetchone()
        assert row["data"] == {"interaction_id": None, "gmail_draft_id": "r-5571", "company_id": 14}


@pytest.mark.parametrize("value", ["101", True, 1.5], ids=["text", "bool", "float"])
def test_the_header_save_refuses_a_call_that_is_not_an_id(on, bd_as_user, bd_client, value):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    on["google"].seen.clear()
    got = refused(avery.post(contact_save_url(DANA), json=dict(REPLY, interaction_id=value)), 400,
                  "Some fields need fixing.")
    assert set(got["fields"]) == {"interaction_id"}
    assert on["google"].seen == []


@pytest.mark.parametrize("value", [DANA_VOICEMAIL, PRIYA_CALL, 999999],
                         ids=["a_voicemail", "another_contacts_call", "no_such_call"])
def test_a_call_that_is_not_one_of_this_contacts_saves_as_a_check_in(on, bd_as_user, bd_client, bd_db, value):
    """Kept words name the call the preview wrote from; when that is no longer one of this contact's
    logged calls, the email is still saved (the words are the person's), and the history names no call."""
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    got = ok(avery.post(contact_save_url(DANA), json=dict(REPLY, interaction_id=value)))
    assert got["draft"]["interaction_id"] is None and got["draft"]["to"] == DANA_EMAIL
    row = bd_db.execute("select contact_id, data from bd.events where kind = 'email_drafted'"
                        " order by id desc limit 1").fetchone()
    assert row["contact_id"] == DANA and row["data"] == {"interaction_id": None, "gmail_draft_id": "r-5571",
                                                       "company_id": 10}


def test_kept_words_from_a_call_deleted_since_the_preview_still_save(on, bd_as_user, bd_client, bd_db):
    """The preview wrote from Dana's newest call; the words were kept; the call was deleted. The save
    neither fails nor names the deleted call."""
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    gone = add_call(bd_db, DANA, "Agreed to walk the warehouse floor next week.", "2026-10-30 10:00:00-05")
    assert ok(avery.post(contact_preview_url(DANA)))["email"]["interaction_id"] == gone
    bd_db.execute("delete from bd.interactions where id = %s", (gone,))
    got = ok(avery.post(contact_save_url(DANA), json=dict(REPLY, interaction_id=gone)))
    assert got["draft"]["interaction_id"] is None


def test_the_header_save_before_connecting_says_connect_first(on, bd_as_user):
    got = refused(bd_as_user(AVERY).post(contact_save_url(DANA), json=REPLY), 409, gd.CONNECT_FIRST)
    assert got["fields"] == {"gmail": gd.CONNECT_FIRST} and on["google"].seen == []


def test_the_header_save_checks_the_subject_and_body(on, bd_as_user):
    got = refused(bd_as_user(AVERY).post(contact_save_url(DANA), json={"subject": "", "body": " "}), 400,
                  "Some fields need fixing.")
    assert got["fields"] == {"subject": "Type a subject.", "body": "Type the email."}


def test_the_header_routes_are_off_with_the_feature_off(bd_seeded, bd_as_user, google, claude):
    avery = bd_as_user(AVERY)
    for r in (avery.post(contact_preview_url(DANA)), avery.post(contact_save_url(DANA), json=REPLY)):
        assert refused(r, 409, gd.OFF)["fields"] == {"gmail": gd.OFF}
    assert google.seen == [] and claude.calls == []


@pytest.mark.parametrize("uid", [CASEY, 4], ids=["assistant", "manager"])
def test_only_people_who_can_send_may_draft_from_the_header(on, bd_as_user, uid):
    who = bd_as_user(uid)
    for r in (who.post(contact_preview_url(DANA)), who.post(contact_save_url(DANA), json=REPLY)):
        refused(r, 403, "Your role can't do that.")
    assert on["claude"].calls == [] and on["google"].seen == []


def test_an_admin_may_draft_from_the_header(on, bd_as_user):
    ok(bd_as_user(EMERY).post(contact_preview_url(DANA)))


# ── The envelope: a blank email in the person's own Gmail (Hanz, 2026-12-09) ─────────────────────
# "Why is it not in my gmail its only the draft": the envelope's full-page Gmail window is not the
# person's Gmail. With Gmail connected, the envelope saves a BLANK draft To the contact (their
# signature in it, nothing written) and opens it in their normal Gmail, as the AI draft's Open in Gmail
# does. The person writes this email themselves, so it is no "email_drafted" history line.
def compose_url(cid):
    return "/api/bd/contacts/%d/gmail-compose" % cid


GMAIL_DRAFT_LINK = "https://mail.google.com/mail/?authuser=avery.quill@example.com#drafts?compose=18c2f3a9b7d4e1f0"


def test_the_envelope_saves_a_blank_draft_to_the_contact_and_opens_it_in_gmail(on, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    on["google"].seen.clear()
    before_contact = bd_db.execute("select * from bd.contacts_summary where id = %s", (DANA,)).fetchone()
    interactions = count(bd_db, "select count(*) as n from bd.interactions")
    events = count(bd_db, "select count(*) as n from bd.events")
    history = ok(avery.get("/api/bd/contacts/%d/interactions" % DANA))["items"]
    got = ok(avery.post(compose_url(DANA)))
    assert got == {"ok": True, "draft": {"id": "r-5571", "contact_id": DANA, "from": GMAIL_ADDRESS,
                                         "to": DANA_EMAIL, "gmail_url": GMAIL_DRAFT_LINK}}
    # Exactly the AI save's three calls: a fresh access token, READ the signature, create the draft.
    assert on["google"].calls() == [("POST", gmail.TOKEN_URL), ("GET", gmail.SEND_AS_URL), ("POST", gmail.DRAFTS_URL)]
    sent = on["google"].draft_body
    assert set(sent) == {"message"} and set(sent["message"]) == {"raw"}, "a new email: no threadId"
    msg = email.message_from_bytes(base64.urlsafe_b64decode(sent["message"]["raw"]))
    assert msg["To"] == "Dana Whitlow <%s>" % DANA_EMAIL and msg["From"] == "Avery Quill <%s>" % GMAIL_ADDRESS
    assert msg["Subject"] is None, "no subject: the person types it in Gmail"
    assert msg["In-Reply-To"] is None and msg["References"] is None
    text, rich = [p.get_payload(decode=True).decode() for p in msg.get_payload()]
    assert text.strip() == "-- \nAvery Quill\nTreadwell\n816-555-0100", "nothing written, only the signature"
    assert "<p>" not in rich and 'class="gmail_signature"' in rich and "<b>Avery Quill</b>" in rich
    # Never a history line: no event at all, no interaction, never a touch.
    assert count(bd_db, "select count(*) as n from bd.events") == events
    assert count(bd_db, "select count(*) as n from bd.interactions") == interactions
    assert ok(avery.get("/api/bd/contacts/%d/interactions" % DANA))["items"] == history
    assert bd_db.execute("select * from bd.contacts_summary where id = %s", (DANA,)).fetchone() == before_contact


def test_the_envelope_with_no_signature_is_an_empty_email(on, bd_as_user, bd_client, monkeypatch):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    monkeypatch.setattr(gmail, "signature_html", lambda token: "")
    ok(avery.post(compose_url(DANA)))
    msg = email.message_from_bytes(base64.urlsafe_b64decode(on["google"].draft_body["message"]["raw"]))
    text, rich = [p.get_payload(decode=True).decode() for p in msg.get_payload()]
    assert text.strip() == "" and rich.strip() == '<div dir="ltr"></div>'


# ── an Archived account (#1019, spec #1009: "Restore <Company> first.") ────────────────────────────
# Nothing is written To anyone at a company put to sleep: Claude's Draft email (preview and save), a call's
# Draft follow-up email (preview and save) and the envelope's blank draft are all 409, naming the company,
# with fields.company (the page reads the contact again instead of offering Ask Claude again or the
# Gmail window). Claude and Google are never asked. A restored company drafts again.
RESTORE_PRAIRIE = "Restore Prairie Ridge Builders LLC first."


def archive_prairie(client, archived=True):
    """Dana's company (10), through the archive route, as its owner Avery."""
    r = client.post("/api/bd/contacts/accounts/10/archive", json={"archived": archived})
    assert r.status_code == 200, r.text


def test_every_draft_to_someone_at_an_archived_company_is_refused(on, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    on["google"].seen.clear()
    archive_prairie(avery)
    events = count(bd_db, "select count(*) as n from bd.events")
    for r in (avery.post(contact_preview_url(DANA)), avery.post(contact_save_url(DANA), json=REPLY),
              avery.post(preview_url(DANA_CALL)), avery.post(save_url(DANA_CALL), json=REPLY),
              avery.post(compose_url(DANA))):
        assert refused(r, 409, RESTORE_PRAIRIE)["fields"] == {"company": RESTORE_PRAIRIE}
    assert on["claude"].calls == [] and on["google"].seen == [], "neither Claude nor Gmail is asked"
    assert count(bd_db, "select count(*) as n from bd.events") == events, "no history line"


def test_the_company_is_checked_before_the_address(on, bd_as_user, bd_client, bd_db):
    """With no email as well, the archive is what the person is told: fixing the address would not help."""
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    archive_prairie(avery)
    bd_db.execute("update bd.contacts set email = null where id = %s", (DANA,))
    for r in (avery.post(contact_preview_url(DANA)), avery.post(preview_url(DANA_CALL)), avery.post(compose_url(DANA))):
        refused(r, 409, RESTORE_PRAIRIE)


def test_a_restored_company_drafts_again(on, bd_as_user, bd_client):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    archive_prairie(avery)
    archive_prairie(avery, archived=False)
    assert ok(avery.post(contact_preview_url(DANA)))["email"]["to"] == DANA_EMAIL
    assert ok(avery.post(preview_url(DANA_CALL)))["email"]["to"] == DANA_EMAIL
    assert ok(avery.post(save_url(DANA_CALL), json=REPLY))["draft"]["to"] == DANA_EMAIL
    assert ok(avery.post(contact_save_url(DANA), json=REPLY))["draft"]["to"] == DANA_EMAIL
    assert ok(avery.post(compose_url(DANA)))["draft"]["to"] == DANA_EMAIL


def test_the_envelope_before_connecting_says_connect_first(on, bd_as_user):
    got = refused(bd_as_user(AVERY).post(compose_url(DANA)), 409, gd.CONNECT_FIRST)
    assert got["fields"] == {"gmail": gd.CONNECT_FIRST} and on["google"].seen == []


def test_the_envelope_on_a_connection_google_ended_says_connect_again(on, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    on["google"].revoked.add(REFRESH)
    assert refused(avery.post(compose_url(DANA)), 409, gd.ENDED)["fields"] == {"gmail": gd.ENDED}
    assert gmail_row(bd_db)["disconnected_reason"] == "expired"
    calls = len(on["google"].seen)
    refused(avery.post(compose_url(DANA)), 409, gd.ENDED)
    assert len(on["google"].seen) == calls, "an ended connection makes no Google call"


def test_the_envelope_with_gmail_down_is_a_503_and_keeps_the_connection(on, bd_as_user, bd_client, bd_db):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    on["google"].drafts_status = 500
    refused(avery.post(compose_url(DANA)), 503, gd.GMAIL_DOWN)
    assert gmail_row(bd_db)["disconnected_at"] is None


@pytest.mark.parametrize("value", ["", "dana at prairie ridge"], ids=["no_email", "bad_email"])
def test_the_envelope_needs_a_usable_email(on, bd_as_user, bd_client, bd_db, value):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    bd_db.execute("update bd.contacts set email = %s where id = %s", (value, DANA))
    on["google"].seen.clear()
    want = gd.NO_EMAIL if not value else gd.BAD_EMAIL
    assert refused(avery.post(compose_url(DANA)), 400, want)["fields"] == {"to": want}
    assert on["google"].seen == []


@pytest.mark.parametrize("path", [compose_url(999999), "/api/bd/contacts/abc/gmail-compose"], ids=["no_such", "not_an_id"])
def test_the_envelope_for_a_contact_that_does_not_exist_is_a_404(on, bd_as_user, bd_client, path):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    on["google"].seen.clear()
    refused(avery.post(path), 404, gd.NO_CONTACT)
    assert on["google"].seen == []


def test_the_envelope_route_is_off_with_the_feature_off(bd_seeded, bd_as_user, google, claude):
    assert refused(bd_as_user(AVERY).post(compose_url(DANA)), 409, gd.OFF)["fields"] == {"gmail": gd.OFF}
    assert google.seen == []


@pytest.mark.parametrize("uid", [CASEY, 4], ids=["assistant", "manager"])
def test_only_people_who_can_send_may_open_a_blank_draft(on, bd_as_user, uid):
    refused(bd_as_user(uid).post(compose_url(DANA)), 403, "Your role can't do that.")
    assert on["google"].seen == []


def test_an_admin_may_use_the_envelope_too(on, bd_as_user):
    """Past the role check: Emery has not connected Gmail, so the server asks for that."""
    refused(bd_as_user(EMERY).post(compose_url(DANA)), 409, gd.CONNECT_FIRST)


def test_the_ai_draft_message_is_unchanged_by_the_blank_one():
    """build_message learned an empty subject and body for the envelope; a written email is built
    exactly as before (a Subject header, the body's paragraphs, the signature after both)."""
    raw = gd.build_message("Avery Quill", GMAIL_ADDRESS, "Dana Whitlow", DANA_EMAIL, "Hello", "Hi Dana,\n\nThanks.", SIGNATURE)
    msg = email.message_from_bytes(base64.urlsafe_b64decode(raw))
    assert msg.get_all("Subject") == ["Hello"]
    text, rich = [p.get_payload(decode=True).decode() for p in msg.get_payload()]
    assert text == "Hi Dana,\n\nThanks.\n\n-- \nAvery Quill\nTreadwell\n816-555-0100\n"
    assert rich.startswith('<div dir="ltr"><p>Hi Dana,</p><p>Thanks.</p><div><br></div><div class="gmail_signature"')


# ── never a token in a log or an answer ──────────────────────────────────────────────────────────
def test_no_token_code_or_secret_reaches_a_log_or_an_answer(on, bd_as_user, bd_client, caplog):
    caplog.set_level(logging.DEBUG)
    avery = bd_as_user(AVERY)
    q, r = connect(bd_client, avery)
    answers = [r.text, avery.get(STATUS).text, avery.post(save_url(DANA_CALL), json=REPLY).text,
               avery.post(compose_url(DANA)).text,
               bd_as_user(EMERY).get("/api/bd/admin/users").text, avery.post(DISCONNECT).text]
    secrets_ = (REFRESH, ACCESS, CODE, "client-secret-value", bd_config.BD_GMAIL_TOKEN_KEY)
    for s in secrets_:
        assert s not in caplog.text, s
        assert all(s not in a for a in answers), s
    assert urllib.parse.quote(REFRESH) not in caplog.text
