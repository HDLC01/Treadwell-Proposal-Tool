"""The Gmail client of the follow-up drafts: the ONLY BD code that talks to Google.

    from bd import gmail
    gmail.auth_url(client_id, redirect_uri, state, challenge, login_hint)   # the browser's Connect page
    gmail.exchange_code(client_id, secret, code, verifier, redirect_uri)    # -> Grant
    gmail.access_token(client_id, secret, refresh_token)                     # -> str
    gmail.signature_html(token)                                              # the default send-as signature
    gmail.create_draft(token, raw_message)                                   # -> {"id", "message_id"}
    gmail.revoke(token)                                                      # Disconnect

DRAFTS ONLY, NEVER SENT (Hanz, 2026-12-08). Every request goes through _request(), which refuses any
(method, URL) not in ALLOWED before a byte leaves the process: Google's token endpoint, its revoke
endpoint, READING the send-as list (for the signature) and creating a draft. So sending a message,
sending a draft, any settings write and any other Gmail URL raise NotAllowed, whatever a caller asks.
tests/test_bd_gmail_client.py pins the list and scans the BD package for any other Google URL.

The browser's consent page (AUTH_URL) is never requested from here: it is only a link the person opens.

Scopes, exactly: gmail.compose (create the draft), gmail.settings.basic (READ the signature: the code
never writes a setting, see ALLOWED), and openid + email (the id token names the Gmail address, so no
userinfo call is needed).

Failures:
  * GrantEnded  Google refused the refresh token (invalid_grant: revoked, expired, password changed) or
                the Gmail API refused the grant itself (a 401, or a 403 for a missing scope): the
                connection is over, connect again.
  * GoogleError anything else (a network error, a timeout, a 5xx, a 429, a 403 for a rate limit, the
                Gmail API not enabled or a domain policy, a reply that is not what was asked). The
                connection is kept.
Neither message ever holds a token, a code or a reply body; logs name the failure by its kind only.

httpx is the only transport; tests hand one in with set_transport(httpx.MockTransport(...)).
"""
from __future__ import annotations

import base64
import json
import logging
import urllib.parse
from dataclasses import dataclass
from typing import Any

import httpx

log = logging.getLogger("bd.gmail")

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
SEND_AS_URL = "https://gmail.googleapis.com/gmail/v1/users/me/settings/sendAs"
DRAFTS_URL = "https://gmail.googleapis.com/gmail/v1/users/me/drafts"

SCOPE_COMPOSE = "https://www.googleapis.com/auth/gmail.compose"
SCOPE_SETTINGS_READ = "https://www.googleapis.com/auth/gmail.settings.basic"
SCOPES = ("openid", "email", SCOPE_COMPOSE, SCOPE_SETTINGS_READ)
NEEDED_SCOPES = (SCOPE_COMPOSE, SCOPE_SETTINGS_READ)

# The whole of what this client may do. Nothing else is ever requested.
ALLOWED = frozenset({
    ("POST", TOKEN_URL),      # code -> tokens, refresh token -> access token
    ("POST", REVOKE_URL),     # Disconnect Gmail
    ("GET", SEND_AS_URL),     # READ the default send-as signature
    ("POST", DRAFTS_URL),     # users.drafts.create
})

TIMEOUT_S = 15.0
_transport: httpx.BaseTransport | None = None


class NotAllowed(RuntimeError):
    """A request outside ALLOWED. Never caught by this module: it is a bug, and it stops the call."""


class GoogleError(Exception):
    """Google did not do what was asked (network, timeout, 5xx, an unexpected reply)."""


class GrantEnded(GoogleError):
    """Google no longer honours this person's connection: they must connect again."""


@dataclass(frozen=True)
class Grant:
    """What the code exchange gave: the refresh token, the scopes granted and the Gmail address."""
    refresh_token: str
    scopes: tuple
    email: str


def set_transport(transport: httpx.BaseTransport | None) -> None:
    """Tests: answer every request with this transport (httpx.MockTransport). None: the network."""
    global _transport
    _transport = transport


def _request(method: str, url: str, *, data: dict | None = None, json_body: Any = None,
             token: str | None = None) -> httpx.Response:
    """The one door to Google. Refuses anything outside ALLOWED (exact method and URL, no query)."""
    method = method.upper()
    if (method, url) not in ALLOWED:
        raise NotAllowed("the Gmail client may not call %s %s" % (method, url))
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    try:
        with httpx.Client(timeout=TIMEOUT_S, transport=_transport, follow_redirects=False) as client:
            return client.request(method, url, data=data, json=json_body, headers=headers)
    except httpx.HTTPError as exc:
        log.info("gmail: %s %s failed (%s)", method, _short(url), type(exc).__name__)
        raise GoogleError(type(exc).__name__) from None


def _short(url: str) -> str:
    return urllib.parse.urlsplit(url).path


def _json(resp: httpx.Response) -> dict:
    try:
        body = resp.json()
    except ValueError:
        body = None
    return body if isinstance(body, dict) else {}


# A Gmail API 403 that means THIS PERSON's grant no longer covers the call (a scope taken away).
# Every other 403 (a rate limit, the Gmail API not enabled in the Cloud project, a Workspace policy)
# says nothing about the grant, so it must never end a good connection.
_GRANT_REASONS = frozenset({"insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"})


def _api_reasons(body: dict) -> list:
    """The reasons in a Google API error body: error.errors[].reason and error.details[].reason."""
    err = body.get("error")
    if not isinstance(err, dict):
        return []
    reasons = []
    for key in ("errors", "details"):
        items = err.get(key)
        for item in items if isinstance(items, list) else []:
            reason = item.get("reason") if isinstance(item, dict) else None
            if isinstance(reason, str) and reason:
                reasons.append(reason)
    return reasons


def _fail(resp: httpx.Response, what: str) -> GoogleError:
    """The error for a refused request: GrantEnded only when the person's grant is the reason (Google's
    invalid_grant, a Gmail API 401, or a 403 for a missing scope). Anything else, a rate limit, the API
    not enabled or a domain policy among them, is a plain GoogleError that keeps the connection."""
    body = _json(resp)
    if resp.status_code in (400, 401) and body.get("error") == "invalid_grant":
        log.info("gmail: %s refused, the grant ended (invalid_grant)", what)
        return GrantEnded("invalid_grant")
    if what != "token":
        reasons = _api_reasons(body)
        if resp.status_code == 401 or (resp.status_code == 403 and _GRANT_REASONS.intersection(reasons)):
            log.info("gmail: %s refused (%s), the grant no longer covers it", what, resp.status_code)
            return GrantEnded("http %d" % resp.status_code)
        # Name Google's reason (never the body): accessNotConfigured is a setup problem to fix once.
        safe = [r for r in reasons if r.isascii() and r.replace("_", "").isalnum()][:3]
        log.info("gmail: %s failed (%s %s)", what, resp.status_code, ",".join(safe) or "no reason")
        return GoogleError("http %d" % resp.status_code)
    log.info("gmail: %s failed (%s)", what, resp.status_code)
    return GoogleError("http %d" % resp.status_code)


# ── the browser's consent page ──────────────────────────────────────────────────────────────────
def auth_url(client_id: str, redirect_uri: str, state: str, challenge: str, login_hint: str | None = None) -> str:
    """The Google consent page Connect sends the browser to: the authorization code flow, offline
    (a refresh token), consent asked every time (so Google always hands one back), PKCE S256."""
    q = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if login_hint:
        q["login_hint"] = login_hint
    return AUTH_URL + "?" + urllib.parse.urlencode(q, quote_via=urllib.parse.quote)


def _id_token_email(id_token: Any) -> str:
    """The verified email in the id token Google's token endpoint just handed us (over TLS, from the
    token endpoint itself, so its signature need not be checked: OpenID Connect Core 3.1.3.7)."""
    if not isinstance(id_token, str) or id_token.count(".") != 2:
        return ""
    part = id_token.split(".")[1]
    try:
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (ValueError, TypeError):
        return ""
    if not isinstance(claims, dict) or claims.get("email_verified") not in (True, "true"):
        return ""
    email = claims.get("email")
    return email.strip().lower() if isinstance(email, str) and "@" in email else ""


def exchange_code(client_id: str, client_secret: str, code: str, verifier: str, redirect_uri: str) -> Grant:
    """The callback's code for this person's tokens. GoogleError when Google refuses or the reply has
    no refresh token or no verified email (the person connects again)."""
    resp = _request("POST", TOKEN_URL, data={
        "grant_type": "authorization_code", "code": code, "client_id": client_id,
        "client_secret": client_secret, "redirect_uri": redirect_uri, "code_verifier": verifier})
    if resp.status_code != 200:
        raise _fail(resp, "token")
    body = _json(resp)
    refresh = body.get("refresh_token")
    email = _id_token_email(body.get("id_token"))
    if not isinstance(refresh, str) or not refresh or not email:
        log.info("gmail: the code exchange gave no refresh token or no verified email")
        raise GoogleError("incomplete grant")
    scopes = tuple(sorted(set(str(body.get("scope") or "").split())))
    return Grant(refresh_token=refresh, scopes=scopes, email=email)


def access_token(client_id: str, client_secret: str, refresh_token: str) -> str:
    """A fresh access token for one save. GrantEnded on invalid_grant."""
    resp = _request("POST", TOKEN_URL, data={
        "grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": client_id,
        "client_secret": client_secret})
    if resp.status_code != 200:
        raise _fail(resp, "token")
    token = _json(resp).get("access_token")
    if not isinstance(token, str) or not token:
        raise GoogleError("no access token")
    return token


def signature_html(token: str) -> str:
    """The signature HTML of the person's default send-as address ("" when they have none). Read only."""
    resp = _request("GET", SEND_AS_URL, token=token)
    if resp.status_code != 200:
        raise _fail(resp, "sendAs.list")
    items = _json(resp).get("sendAs")
    items = [x for x in items if isinstance(x, dict)] if isinstance(items, list) else []
    pick = (next((x for x in items if x.get("isDefault")), None)
            or next((x for x in items if x.get("isPrimary")), None)
            or (items[0] if items else None))
    sig = pick.get("signature") if pick else None
    return sig if isinstance(sig, str) else ""


def create_draft(token: str, raw: str) -> dict:
    """users.drafts.create with the base64url message: a NEW draft (no threadId). {"id", "message_id"}."""
    resp = _request("POST", DRAFTS_URL, token=token, json_body={"message": {"raw": raw}})
    if resp.status_code != 200:
        raise _fail(resp, "drafts.create")
    body = _json(resp)
    did = body.get("id")
    if not isinstance(did, str) or not did:
        raise GoogleError("no draft id")
    message = body.get("message") if isinstance(body.get("message"), dict) else {}
    mid = message.get("id")
    return {"id": did, "message_id": mid if isinstance(mid, str) and mid else None}


def revoke(token: str) -> bool:
    """Ask Google to forget this grant (Disconnect). True when Google confirmed it; never raises for
    Google's answer (the connection is ended here either way), only NotAllowed could."""
    try:
        resp = _request("POST", REVOKE_URL, data={"token": token})
    except GoogleError:
        return False
    if resp.status_code != 200:
        log.info("gmail: revoke answered %s", resp.status_code)
        return False
    return True


def drafts_link(address: str, message_id: str | None) -> str:
    """"Open in Gmail": that account's drafts, opened on the new draft when its message id is known."""
    base = "https://mail.google.com/mail/?authuser=" + urllib.parse.quote(address, safe="@")
    if message_id and message_id.isalnum():
        return base + "#drafts?compose=" + message_id
    return base + "#drafts"
