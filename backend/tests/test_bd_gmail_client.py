"""bd/gmail.py: the Gmail client of the follow-up drafts. DRAFTS ONLY, NEVER SENT (Hanz, 2026-12-08).

    the allowlist     every request goes through _request, which refuses anything but the token and
                      revoke endpoints, READING the send-as list and creating a draft. messages.send,
                      drafts.send and every settings write raise before a byte leaves the process
    the package scan  no other BD module names a Google URL, and no BD code names a send endpoint
    the message       a new email (no In-Reply-To / References / threadId), text + HTML, the signature
                      appended to both

No network: Google is an httpx.MockTransport. Everything is made up (example.com).
"""
from __future__ import annotations

import base64
import email
import json
import pathlib
import re

import httpx
import pytest

from bd import gmail
from bd import gmail_drafts as gd

BD = pathlib.Path(__file__).resolve().parents[1] / "bd"


@pytest.fixture
def google():
    """A fake Google that records every request and answers from `answers[(method, url)]`."""
    seen = []
    answers = {}

    def handler(request: httpx.Request):
        key = (request.method, str(request.url))
        seen.append({"method": request.method, "url": str(request.url), "body": request.content,
                     "auth": request.headers.get("authorization")})
        status, body = answers.get(key, (500, {}))
        return httpx.Response(status, json=body)

    gmail.set_transport(httpx.MockTransport(handler))
    yield type("G", (), {"seen": seen, "answers": answers})
    gmail.set_transport(None)


# ── the allowlist ────────────────────────────────────────────────────────────────────────────────
def test_the_allowlist_is_exactly_the_four_requests():
    assert gmail.ALLOWED == {
        ("POST", "https://oauth2.googleapis.com/token"),
        ("POST", "https://oauth2.googleapis.com/revoke"),
        ("GET", "https://gmail.googleapis.com/gmail/v1/users/me/settings/sendAs"),
        ("POST", "https://gmail.googleapis.com/gmail/v1/users/me/drafts"),
    }


FORBIDDEN = [
    ("POST", "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"),
    ("POST", "https://gmail.googleapis.com/upload/gmail/v1/users/me/messages/send"),
    ("POST", "https://gmail.googleapis.com/gmail/v1/users/me/drafts/send"),
    ("POST", "https://gmail.googleapis.com/upload/gmail/v1/users/me/drafts/send"),
    ("PUT", "https://gmail.googleapis.com/gmail/v1/users/me/settings/sendAs/a@example.com"),
    ("PATCH", "https://gmail.googleapis.com/gmail/v1/users/me/settings/sendAs/a@example.com"),
    ("POST", "https://gmail.googleapis.com/gmail/v1/users/me/settings/sendAs"),
    ("PUT", "https://gmail.googleapis.com/gmail/v1/users/me/settings/vacation"),
    ("POST", "https://gmail.googleapis.com/gmail/v1/users/me/settings/filters"),
    ("POST", "https://gmail.googleapis.com/gmail/v1/users/me/settings/forwardingAddresses"),
    ("PUT", "https://gmail.googleapis.com/gmail/v1/users/me/drafts/r123"),
    ("DELETE", "https://gmail.googleapis.com/gmail/v1/users/me/drafts/r123"),
    ("GET", "https://gmail.googleapis.com/gmail/v1/users/me/messages"),
    ("POST", "https://gmail.googleapis.com/gmail/v1/users/me/messages/import"),
    ("POST", "https://gmail.googleapis.com/gmail/v1/users/me/drafts?uploadType=media"),
    ("GET", "https://gmail.googleapis.com/gmail/v1/users/me/drafts"),
    ("POST", "https://gmail.googleapis.com/gmail/v1/users/me/settings/sendAs/../../messages/send"),
    ("GET", "https://openidconnect.googleapis.com/v1/userinfo"),
    ("POST", "https://evil.example.com/gmail/v1/users/me/drafts"),
]


@pytest.mark.parametrize("method,url", FORBIDDEN, ids=["%s %s" % f for f in FORBIDDEN])
def test_anything_else_raises_before_a_request_leaves(google, method, url):
    with pytest.raises(gmail.NotAllowed):
        gmail._request(method, url, token="t")
    assert google.seen == [], "nothing reached Google"


def test_the_package_names_no_send_endpoint_and_no_other_google_url():
    """Only bd/gmail.py talks to Google, and no BD code anywhere names a send endpoint."""
    urls = re.compile(r"https://[a-z0-9.-]*(google|googleapis)\.com[^\s\"')]*")
    for path in sorted(BD.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"messages/send|drafts/send|messages\.send|drafts\.send", text), path
        found = {m.group(0) for m in urls.finditer(text)}
        if path == BD / "gmail.py":
            assert found == {gmail.AUTH_URL, gmail.TOKEN_URL, gmail.REVOKE_URL, gmail.SEND_AS_URL, gmail.DRAFTS_URL,
                             "https://www.googleapis.com/auth/gmail.compose",
                             "https://www.googleapis.com/auth/gmail.settings.basic",
                             "https://mail.google.com/mail/?authuser="}, found
        else:
            assert not found, (path, found)


def test_the_scopes_are_exactly_compose_settings_read_and_the_email():
    assert gmail.SCOPES == ("openid", "email", "https://www.googleapis.com/auth/gmail.compose",
                            "https://www.googleapis.com/auth/gmail.settings.basic")
    url = gmail.auth_url("cid.apps.example.com", "https://tool.example.com/api/bd/gmail/callback", "st", "ch",
                         "avery@example.com")
    q = dict(httpx.URL(url).params)
    assert url.startswith(gmail.AUTH_URL + "?")
    assert q["scope"].split() == list(gmail.SCOPES)
    assert (q["access_type"], q["prompt"], q["response_type"]) == ("offline", "consent", "code")
    assert (q["state"], q["code_challenge"], q["code_challenge_method"]) == ("st", "ch", "S256")
    assert q["redirect_uri"] == "https://tool.example.com/api/bd/gmail/callback"
    assert q["login_hint"] == "avery@example.com"


# ── each call ────────────────────────────────────────────────────────────────────────────────────
def _id_token(claims):
    part = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return "h." + part + ".s"


def test_the_code_exchange_gives_the_refresh_token_scopes_and_verified_email(google):
    google.answers[("POST", gmail.TOKEN_URL)] = (200, {
        "access_token": "at", "refresh_token": "rt-1", "scope": "openid %s %s email" % gmail.NEEDED_SCOPES,
        "id_token": _id_token({"email": "Avery.Quill@example.com", "email_verified": True})})
    grant = gmail.exchange_code("cid", "secret", "code-1", "verifier", "https://x.example.com/cb")
    assert grant.refresh_token == "rt-1" and grant.email == "avery.quill@example.com"
    assert set(gmail.NEEDED_SCOPES) <= set(grant.scopes)
    sent = dict(httpx.QueryParams(google.seen[0]["body"].decode()))
    assert sent["grant_type"] == "authorization_code" and sent["code_verifier"] == "verifier"
    assert sent["redirect_uri"] == "https://x.example.com/cb"


def test_an_unverified_email_or_no_refresh_token_is_refused(google):
    google.answers[("POST", gmail.TOKEN_URL)] = (200, {
        "refresh_token": "rt", "id_token": _id_token({"email": "a@example.com", "email_verified": False})})
    with pytest.raises(gmail.GoogleError):
        gmail.exchange_code("cid", "secret", "c", "v", "https://x.example.com/cb")
    google.answers[("POST", gmail.TOKEN_URL)] = (200, {
        "id_token": _id_token({"email": "a@example.com", "email_verified": True})})
    with pytest.raises(gmail.GoogleError):
        gmail.exchange_code("cid", "secret", "c", "v", "https://x.example.com/cb")


def test_invalid_grant_means_the_connection_ended(google):
    google.answers[("POST", gmail.TOKEN_URL)] = (400, {"error": "invalid_grant"})
    with pytest.raises(gmail.GrantEnded):
        gmail.access_token("cid", "secret", "rt")
    google.answers[("POST", gmail.TOKEN_URL)] = (503, {})
    with pytest.raises(gmail.GoogleError) as e:
        gmail.access_token("cid", "secret", "rt")
    assert not isinstance(e.value, gmail.GrantEnded)


def _api_error(code, reason=None, detail=None, status="PERMISSION_DENIED"):
    err = {"code": code, "message": "made up", "status": status}
    if reason:
        err["errors"] = [{"domain": "global", "reason": reason, "message": "made up"}]
    if detail:
        err["details"] = [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": detail}]
    return {"error": err}


@pytest.mark.parametrize("code, body", [
    (401, _api_error(401, "authError", status="UNAUTHENTICATED")),
    (403, _api_error(403, "insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT")),
    (403, _api_error(403, None, "ACCESS_TOKEN_SCOPE_INSUFFICIENT")),
], ids=["401", "scope_403", "scope_403_details_only"])
def test_a_gmail_401_or_a_missing_scope_403_ends_the_connection(google, code, body):
    google.answers[("POST", gmail.DRAFTS_URL)] = (code, body)
    with pytest.raises(gmail.GrantEnded):
        gmail.create_draft("at", "cmF3")
    google.answers[("GET", gmail.SEND_AS_URL)] = (code, body)
    with pytest.raises(gmail.GrantEnded):
        gmail.signature_html("at")


@pytest.mark.parametrize("code, body", [
    (403, _api_error(403, "userRateLimitExceeded")),
    (403, _api_error(403, "rateLimitExceeded")),
    (403, _api_error(403, "accessNotConfigured", "SERVICE_DISABLED")),
    (403, _api_error(403, "domainPolicy")),
    (403, {"error": {"code": 403}}),
    (429, _api_error(429, "rateLimitExceeded", status="RESOURCE_EXHAUSTED")),
], ids=["user_rate", "rate", "api_not_enabled", "domain_policy", "no_reason", "429"])
def test_a_gmail_refusal_that_is_not_about_the_grant_is_a_plain_google_error(google, caplog, code, body):
    """Rate limits, the Gmail API not enabled in the Cloud project and a Workspace policy say nothing
    about the person's grant: never GrantEnded, so the connection is kept."""
    caplog.set_level("INFO", logger="bd.gmail")
    google.answers[("POST", gmail.DRAFTS_URL)] = (code, body)
    with pytest.raises(gmail.GoogleError) as e:
        gmail.create_draft("at", "cmF3")
    assert not isinstance(e.value, gmail.GrantEnded)
    google.answers[("GET", gmail.SEND_AS_URL)] = (code, body)
    with pytest.raises(gmail.GoogleError) as e:
        gmail.signature_html("at")
    assert not isinstance(e.value, gmail.GrantEnded)
    if "accessNotConfigured" in json.dumps(body):
        assert "accessNotConfigured" in caplog.text, "the setup problem is named in the log"
    assert "made up" not in caplog.text, "never the reply's own message"


def test_the_signature_is_the_default_send_as(google):
    google.answers[("GET", gmail.SEND_AS_URL)] = (200, {"sendAs": [
        {"sendAsEmail": "a@example.com", "isPrimary": True, "signature": "<b>Primary</b>"},
        {"sendAsEmail": "b@example.com", "isDefault": True, "signature": "<b>Avery Quill</b><br>Treadwell"}]})
    assert gmail.signature_html("at") == "<b>Avery Quill</b><br>Treadwell"
    assert google.seen[0]["auth"] == "Bearer at"
    google.answers[("GET", gmail.SEND_AS_URL)] = (200, {"sendAs": [{"sendAsEmail": "a@example.com"}]})
    assert gmail.signature_html("at") == ""


def test_a_draft_is_created_with_no_thread(google):
    google.answers[("POST", gmail.DRAFTS_URL)] = (200, {"id": "r-1", "message": {"id": "18c2f3a9", "threadId": "18c2f3a9"}})
    assert gmail.create_draft("at", "cmF3") == {"id": "r-1", "message_id": "18c2f3a9"}
    assert json.loads(google.seen[0]["body"]) == {"message": {"raw": "cmF3"}}


def test_a_network_error_is_a_google_error_and_never_quotes_the_request():
    def boom(request):
        raise httpx.ConnectError("connect failed to secret-host", request=request)

    gmail.set_transport(httpx.MockTransport(boom))
    try:
        with pytest.raises(gmail.GoogleError) as e:
            gmail.access_token("cid", "s3cret", "rt-secret")
        assert "secret" not in str(e.value)
    finally:
        gmail.set_transport(None)


def test_the_drafts_link():
    assert gmail.drafts_link("avery.quill@example.com", "18c2f3a9") == \
        "https://mail.google.com/mail/?authuser=avery.quill@example.com#drafts?compose=18c2f3a9"
    assert gmail.drafts_link("a+b@example.com", None) == "https://mail.google.com/mail/?authuser=a%2Bb@example.com#drafts"
    assert gmail.drafts_link("a@example.com", "x/../y").endswith("#drafts")


# ── the message ──────────────────────────────────────────────────────────────────────────────────
def _parse(raw):
    return email.message_from_bytes(base64.urlsafe_b64decode(raw))


def test_the_message_is_new_text_and_html_with_the_signature():
    raw = gd.build_message("Avery Quill", "avery.quill@example.com", "Dana Whitlow",
                           "dana.whitlow@prairieridge.example.com", "Spring floor schedule",
                           "Hi Dana,\n\nThanks for the call.\nI'll send the board <today>.",
                           '<div dir="ltr"><b>Avery Quill</b><br>Treadwell &amp; Co<br>816-555-0100</div>')
    msg = _parse(raw)
    assert msg["To"] == "Dana Whitlow <dana.whitlow@prairieridge.example.com>"
    assert msg["From"] == "Avery Quill <avery.quill@example.com>"
    assert msg["Subject"] == "Spring floor schedule"
    for header in ("In-Reply-To", "References", "Cc", "Bcc"):
        assert msg[header] is None
    assert msg.get_content_type() == "multipart/alternative"
    text, rich = [p.get_payload(decode=True).decode() for p in msg.get_payload()]
    assert text.startswith("Hi Dana,\n\nThanks for the call.\nI'll send the board <today>.")
    assert "\n-- \nAvery Quill\nTreadwell & Co\n816-555-0100" in text
    assert "<p>Hi Dana,</p><p>Thanks for the call.<br>I&#x27;ll send the board &lt;today&gt;.</p>" in rich
    assert 'class="gmail_signature"' in rich and "<b>Avery Quill</b>" in rich


def test_no_signature_leaves_the_body_alone():
    msg = _parse(gd.build_message("A", "a@example.com", "", "b@example.com", "S", "Hi.", ""))
    text, rich = [p.get_payload(decode=True).decode() for p in msg.get_payload()]
    assert text.strip() == "Hi." and "gmail_signature" not in rich


def test_a_subject_cannot_carry_a_header():
    subject, _ = gd.check_text("Hello\r\nBcc: x@example.com", "Body")
    assert "\n" not in subject and "\r" not in subject
    msg = _parse(gd.build_message("A", "a@example.com", "", "b@example.com", subject, "Body", ""))
    assert msg["Bcc"] is None


# ── the reply and the page to return to ──────────────────────────────────────────────────────────
def test_the_reply_is_cleaned_and_checked():
    got = gd.parse_reply({"subject": "  Spring\nfloor  ", "body": "Hi Dana,\r\n\r\n\r\n\r\nThanks — talk soon."})
    assert got == {"subject": "Spring floor", "body": "Hi Dana,\n\nThanks, talk soon."}
    for bad in (None, [], {"subject": "S"}, {"subject": "", "body": "B"}, {"subject": "S", "body": 3}):
        with pytest.raises(gd.ReplyError):
            gd.parse_reply(bad)


@pytest.mark.parametrize("value,want", [
    (None, "/bd/"), ("", "/bd/"), ("/bd/", "/bd/"), ("/bd", "/bd"),
    ("/bd/contact.html?id=21", "/bd/contact.html?id=21"), ("/bd/contact.html?id=21#calls", "/bd/contact.html?id=21"),
    ("https://evil.example.com/bd/", None), ("//evil.example.com/bd/", None), ("/bd//evil", None),
    ("/\\evil.example.com", None), ("/bdx/", None), ("/api/bd/me", None), ("/bd/../api/x", None),
    ("/bd/%2e%2e/api", None), ("javascript:alert(1)", None), ("/bd/\nx", None), ("/bd/ x", None),
    ("bd/contact.html", None), (["/bd/"], None), ("/bd/" + "a" * 600, None), ("/bd@evil.example.com/", None),
])
def test_only_a_bd_page_of_this_origin_is_a_place_to_return_to(value, want):
    assert gd.clean_return_to(value) == want


def test_the_result_rides_the_query():
    assert gd.with_result("/bd/contact.html?id=21&gmail=old", "connected") == "/bd/contact.html?id=21&gmail=connected"
    assert gd.with_result("/bd/", "denied") == "/bd/?gmail=denied"


def test_an_em_dash_reads_as_a_comma_and_a_long_run_of_spaces_stays_fast():
    """Claude's email: each em dash and the spaces around it become ", " (house style), done without
    a backtracking regex (CodeQL py/polynomial-redos), and ids in log lines lose any line break."""
    import time
    from bd import gmail_drafts
    dash = "\u2014"
    assert gmail_drafts._clean_text("Thanks " + dash + " talk soon") == "Thanks, talk soon"
    assert gmail_drafts._clean_text("a" + dash + "b  " + dash + " c") == "a, b, c"
    start = time.monotonic()
    gmail_drafts._clean_text(" " * 200_000 + "x")
    assert time.monotonic() - start < 1.0
    assert gmail_drafts._log_id("7\r\nfake line") == "7fake line"
