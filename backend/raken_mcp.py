"""Raken through its MCP (#876): the tool's own sign-in to Raken's MCP server, and the one way it
calls it.

Raken has not turned its Public API on for Treadwell's account (raken.NOT_PROVISIONED_MESSAGE), but
its MCP server answers today with the same records. So Project Analytics reads Raken's projects and
time cards through the MCP, from our own server, with no AI in the loop: this module is a small MCP
client, not an agent. raken_actuals.py picks the source (the Public API when it answers, else this).
It reads list_projects and list_time_cards, then get_project (projectUuid) once for each project a
time card names that list_projects left out (raken_actuals.name_unlisted).

THE SIGN-IN is standard MCP OAuth 2.1, as Raken's MCP publishes it:
  * DISCOVERY. /.well-known/oauth-protected-resource names the authorization server, whose
    /.well-known/oauth-authorization-server names the authorize, token and registration endpoints.
    Every endpoint must be https on rakenapp.com (or a subdomain); anything else is refused, so a
    bad metadata answer can never send an admin, or a token, elsewhere.
  * DYNAMIC CLIENT REGISTRATION. The tool registers itself once (a public client, no secret, the
    redirect address RAKEN_REDIRECT_URI) and keeps the client id in TOKEN_FILE; a changed redirect
    address registers again.
  * PKCE (S256). "Connect Raken" makes a fresh verifier and sends only its SHA-256 challenge. The
    verifier rides inside the state (raken.make_state: encrypted and signed with RAKEN_TOKEN_KEY,
    its age checked), so nothing waits in memory for the admin to come back. The callback is the
    Public API sign-in's own address and route: main.py hands an MCP state (raken.state_kind) here.
  * The `resource` parameter (RFC 8707) names MCP_URL on the authorize and every token request.

THE STORED SIGN-IN is TOKEN_FILE on the data volume, through atomic_json.write_json: the client id,
the endpoints, the refresh token encrypted with RAKEN_TOKEN_KEY, and who connected it and when. The
access token is kept in memory only. Raken's MCP rotates refresh tokens, so the one from EVERY token
response is written before its access token is used, under _RENEW_LOCK (one uvicorn worker, as
raken.py says). A refused refresh token (invalid_grant) marks the sign-in expired and the page says
raken.EXPIRED_MESSAGE until an admin connects again. Right after a sign-in the tool asks Raken
once which account it is (get_user_info) and keeps its name, or its email when it has no name, as
signed_in_as for the Connect Raken line; never its user or company uuid. A failed ask leaves no
name and never undoes the sign-in; nothing asks again until the next sign-in.

THE CLIENT speaks MCP's streamable HTTP: JSON-RPC POSTs to MCP_URL (initialize, then
notifications/initialized, then tools/call), the answer either plain JSON or an SSE stream whose
event carries the JSON-RPC answer. initialize runs once per access token: the session id Raken
hands back on it, if any (sessions are optional in MCP), and the agreed protocol version go on every
later POST; a 404 for a session id starts a new session once.
  * ONLY READ TOOLS (READ_TOOLS). Any other name, Raken's write tools included, is refused with
    ToolRefused before anything is sent: nothing on this page can ever change Raken.
  * ONE CALL AT A TIME under _CALL_LOCK, with CALL_PAUSE_S between two requests. Raken's own rules:
    a rate limit shared by the whole company, a per-user daily allowance that resets at 00:00 UTC,
    and stop on a 429. So a 429, or a tool answer saying the rate limit or the daily allowance was
    hit, is NEVER retried: it raises at once (raken.RATE_LIMITED_MESSAGE / raken.QUOTA_MESSAGE).
    Each tools/call also counts toward the day's call budget it shares with the Public API
    (raken.check_budget / count_call, #928); the daily allowance answer spends the whole day.
  * list_all pages through Raken's envelope (raken.read_page, shared with the Public API) at most
    _PAGE_CAP pages; whole=True or a call budget raises raken.ListingTooLong rather than answer with
    part of a listing.

SECRETS AND LOGS. No token, code, verifier, response body or tool answer is ever logged or worded
into a message: log lines carry literals and counts, failures carry raken.py's fixed sentences.

THE SEAMS for tests: TRANSPORT (an httpx.MockTransport standing in for Raken's MCP), TOKEN_FILE,
`sleep` and `monotonic`, and reset_for_tests() (a restart).
"""
from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import raken
from atomic_json import write_json

log = logging.getLogger("treadwell.raken_mcp")

MCP_URL = "https://mcp.rakenapp.com/mcp"
RESOURCE_METADATA_URL = "https://mcp.rakenapp.com/.well-known/oauth-protected-resource"
PROTOCOL_VERSION = "2025-06-18"
CLIENT_NAME = "Treadwell Project Analytics"

_DATA_DIR = Path(os.environ.get("DRAFTS_DB_PATH", "/app/data/drafts.db")).parent
TOKEN_FILE = _DATA_DIR / "raken_mcp_signin.json"

# The only tools this module will ever call. Raken's MCP also has write tools (create_project,
# update_project, update_project_assignments, create_worker_employee, update_employee): never.
# get_user_info is the signed-in Raken account's own profile, asked once per sign-in (signed_in_as).
READ_TOOLS = frozenset({"list_projects", "get_project", "list_time_cards", "list_work_logs",
                        "get_user_info"})
_NAME_MAX = 100

CALL_PAUSE_S = 0.5
_TOKEN_SLACK_S = 120
_PAGE_SIZE = 100
_PAGE_CAP = 50
_CONNECT_TIMEOUT_S = 5.0
_READ_TIMEOUT_S = 30.0
_CENTRAL = ZoneInfo("America/Chicago")

TOOL_REFUSED_MESSAGE = "That Raken tool is not one Project Analytics may use."
METADATA_MESSAGE = "Raken's sign-in page could not be found. Try the sign-in again later."
# The MCP is the fallback (2026-12-10): "Connect Raken" signs in to the Public API wherever the
# server has one, so the MCP's own expiry says whose sign-in it is and names no button.
EXPIRED_MESSAGE = "The sign-in to Raken's MCP has expired. An admin must sign in to it again."

STATE_CONNECTED = raken.STATE_CONNECTED
STATE_NOT_CONNECTED = raken.STATE_NOT_CONNECTED
STATE_EXPIRED = raken.STATE_EXPIRED

# Replaced by tests.
TRANSPORT: Any = None
sleep = time.sleep
monotonic = time.monotonic


class ToolRefused(raken.RakenError):
    """A tool outside READ_TOOLS: refused before anything is sent."""

    def __init__(self):
        super().__init__(TOOL_REFUSED_MESSAGE, 400)


class McpSignInExpired(raken.SignInExpired):
    """The MCP sign-in was refused at renewal; an admin must sign in to the MCP again."""

    def __init__(self):
        super().__init__()
        self.message = EXPIRED_MESSAGE
        self.args = (EXPIRED_MESSAGE,)


# ─── config ───────────────────────────────────────────────────────────────────
def is_configured() -> bool:
    """The redirect address and a usable RAKEN_TOKEN_KEY. No client id or secret: the client
    registers itself with Raken's MCP."""
    return bool(raken._env("RAKEN_REDIRECT_URI")) and raken._fernet() is not None


def _require_configured() -> None:
    if not is_configured():
        raise raken.RakenError(raken.NOT_SET_UP_MESSAGE, 503)


def _raken_https(url: Any) -> bool:
    """An https address on rakenapp.com or one of its subdomains, and nothing else."""
    try:
        u = urllib.parse.urlsplit(str(url or ""))
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    return u.scheme == "https" and not u.username and not u.password \
        and (host == "rakenapp.com" or host.endswith(".rakenapp.com"))


# ─── the stored sign-in ───────────────────────────────────────────────────────
_ACCESS: Dict[str, Any] = {"token": None, "until": 0.0}
_RENEW_LOCK = threading.Lock()
_FILE_LOCK = threading.Lock()


def _read_file() -> Dict[str, Any]:
    try:
        data = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        log.warning("raken mcp: the stored sign-in is unreadable (%s)", type(exc).__name__)
        return {"expired": True}
    return data if isinstance(data, dict) else {"expired": True}


def _write_file(data: Dict[str, Any]) -> None:
    payload = dict(data, version=1, saved_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    with _FILE_LOCK:
        try:
            write_json(TOKEN_FILE, payload)
        except OSError as exc:
            log.warning("raken mcp: the sign-in could not be saved (%s)", type(exc).__name__)
            raise raken.RakenError(raken.NOT_SAVED_MESSAGE, 503) from None


def _encrypt(text: str) -> str:
    return raken._fernet().encrypt(text.encode("utf-8")).decode("ascii")


def _stored_refresh_token() -> Tuple[str, Optional[str]]:
    from cryptography.fernet import InvalidToken
    data = _read_file()
    if data.get("expired"):
        return STATE_EXPIRED, None
    enc = data.get("refresh_token")
    if not enc:
        return STATE_NOT_CONNECTED, None
    try:
        return STATE_CONNECTED, raken._fernet().decrypt(str(enc).encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeEncodeError, AttributeError):
        log.warning("raken mcp: the stored sign-in cannot be read with the current key")
        return STATE_EXPIRED, None


def signin_state() -> str:
    if not is_configured():
        return STATE_NOT_CONNECTED
    return _stored_refresh_token()[0]


def signin_id() -> Optional[str]:
    """The stored sign-in's id (finish_sign_in's, kept through every renewal), or None. Read from
    the file, never a call to Raken: raken_actuals keys its kept time cards to it (#929)."""
    sid = _read_file().get("signin_id")
    return sid if isinstance(sid, str) and sid else None


def status() -> Dict[str, Any]:
    """The MCP sign-in for the Connect Raken control, from the file alone: never a call to Raken
    (the daily allowance is the company's). Who connected it and when, in Central, and which Raken
    account it is signed in as (signed_in_as, None when get_user_info could not say)."""
    if not is_configured():
        return {"configured": False, "state": STATE_NOT_CONNECTED, "message": raken.NOT_SET_UP_MESSAGE}
    state = signin_state()
    out: Dict[str, Any] = {"configured": True, "state": state}
    if state == STATE_EXPIRED:
        out["message"] = EXPIRED_MESSAGE
    elif state == STATE_NOT_CONNECTED:
        out["message"] = raken.NOT_CONNECTED_MESSAGE
    else:
        data = _read_file()
        who = data.get("signed_in_as")
        out.update(message="Connected to Raken's MCP.",
                   connected_by=str(data.get("connected_by") or "") or None,
                   connected_at=str(data.get("connected_at") or "") or None,
                   signed_in_as=who if isinstance(who, str) and who else None)
    return out


# ─── HTTP ─────────────────────────────────────────────────────────────────────
def _http():
    import httpx
    return httpx.Client(timeout=httpx.Timeout(_READ_TIMEOUT_S, connect=_CONNECT_TIMEOUT_S),
                        transport=TRANSPORT)


def _get_json(url: str) -> Dict[str, Any]:
    try:
        with _http() as http:
            resp = http.get(url, headers={"Accept": "application/json"})
        body = resp.json() if resp.status_code == 200 else None
    except Exception as exc:  # noqa: BLE001 - any failure is "could not be found"
        log.warning("raken mcp: sign-in metadata unreachable (%s)", type(exc).__name__)
        raise raken.RakenError(METADATA_MESSAGE) from None
    if not isinstance(body, dict):
        log.warning("raken mcp: sign-in metadata answered without a usable body")
        raise raken.RakenError(METADATA_MESSAGE)
    return body


def _discover() -> Dict[str, str]:
    """The authorize, token and registration endpoints, from Raken's published metadata."""
    res = _get_json(RESOURCE_METADATA_URL)
    servers = res.get("authorization_servers")
    issuer = servers[0] if isinstance(servers, list) and servers else "https://mcp.rakenapp.com"
    if not _raken_https(issuer):
        log.warning("raken mcp: the authorization server is not on rakenapp.com; refused")
        raise raken.RakenError(METADATA_MESSAGE)
    meta = _get_json(str(issuer).rstrip("/") + "/.well-known/oauth-authorization-server")
    out = {}
    for key in ("authorization_endpoint", "token_endpoint", "registration_endpoint"):
        url = meta.get(key)
        if not _raken_https(url):
            log.warning("raken mcp: sign-in metadata names an endpoint off rakenapp.com; refused")
            raise raken.RakenError(METADATA_MESSAGE)
        out[key] = str(url)
    methods = meta.get("code_challenge_methods_supported")
    if isinstance(methods, list) and "S256" not in methods:
        log.warning("raken mcp: the authorization server does not take PKCE S256; refused")
        raise raken.RakenError(METADATA_MESSAGE)
    scopes = res.get("scopes_supported")
    if isinstance(scopes, list) and all(isinstance(s, str) for s in scopes) and scopes:
        out["scope"] = " ".join(scopes)
    return out


def _register(endpoints: Dict[str, str], redirect: str) -> Dict[str, Any]:
    """Register this tool with Raken's MCP as a public client. Answers {"id", "secret"?}."""
    try:
        with _http() as http:
            resp = http.post(endpoints["registration_endpoint"], json={
                "client_name": CLIENT_NAME, "redirect_uris": [redirect],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"], "token_endpoint_auth_method": "none"})
        body = resp.json() if resp.status_code in (200, 201) else None
    except Exception as exc:  # noqa: BLE001
        log.warning("raken mcp: client registration unreachable (%s)", type(exc).__name__)
        raise raken.RakenError(raken.UNREACHABLE_MESSAGE) from None
    cid = body.get("client_id") if isinstance(body, dict) else None
    if not isinstance(cid, str) or not cid:
        log.warning("raken mcp: client registration answered without a client id")
        raise raken.RakenError(raken.UNREACHABLE_MESSAGE)
    out: Dict[str, Any] = {"id": cid, "redirect_uri": redirect}
    secret = body.get("client_secret")
    if isinstance(secret, str) and secret:
        out["secret"] = _encrypt(secret)
    return out


def _client_secret(client: Dict[str, Any]) -> Optional[str]:
    enc = client.get("secret")
    if not enc:
        return None
    try:
        return raken._fernet().decrypt(str(enc).encode("ascii")).decode("utf-8")
    except Exception:  # noqa: BLE001 - a key change: the token request then fails plainly
        return None


# ─── sign-in ──────────────────────────────────────────────────────────────────
def _challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()) \
        .rstrip(b"=").decode("ascii")


def start_url(admin_email: str) -> str:
    """The MCP's Allow-page address for this admin, with a fresh PKCE challenge and state. Finds
    the endpoints and registers the client first when the file has none for this redirect."""
    _require_configured()
    redirect = raken._env("RAKEN_REDIRECT_URI")
    data = _read_file()
    endpoints = data.get("endpoints") if isinstance(data.get("endpoints"), dict) else None
    client = data.get("client") if isinstance(data.get("client"), dict) else None
    if not endpoints or not all(_raken_https(endpoints.get(k)) for k in
                                ("authorization_endpoint", "token_endpoint", "registration_endpoint")):
        endpoints, client = _discover(), None
    if not client or client.get("redirect_uri") != redirect or not client.get("id"):
        client = _register(endpoints, redirect)
    if endpoints != data.get("endpoints") or client != data.get("client"):
        # Merged into the file as it is NOW, under the renewal lock: a renewal may have rotated
        # the refresh token while Raken was asked above, and writing back `data` would save the
        # dead one. Nothing changed, nothing is written.
        with _RENEW_LOCK:
            _write_file(dict(_read_file(), endpoints=endpoints, client=client))
    verifier = secrets.token_urlsafe(48)
    query = {"response_type": "code", "client_id": client["id"], "redirect_uri": redirect,
             "code_challenge": _challenge(verifier), "code_challenge_method": "S256",
             "resource": MCP_URL, "state": raken.make_state(admin_email, k="mcp", v=verifier)}
    if endpoints.get("scope"):
        query["scope"] = endpoints["scope"]
    return endpoints["authorization_endpoint"] + "?" + urllib.parse.urlencode(query)


def _token_request(data: Dict[str, Any], form: Dict[str, str]) -> Dict[str, Any]:
    endpoints, client = data.get("endpoints") or {}, data.get("client") or {}
    url = endpoints.get("token_endpoint")
    if not _raken_https(url) or not client.get("id"):
        raise raken.RakenError(raken.BAD_STATE_MESSAGE, 400)
    form = dict(form, client_id=str(client["id"]), resource=MCP_URL)
    secret = _client_secret(client)
    if secret:
        form["client_secret"] = secret
    try:
        with _http() as http:
            resp = http.post(str(url), data=form, headers={"Accept": "application/json"})
    except Exception as exc:  # noqa: BLE001
        log.warning("raken mcp: token endpoint unreachable (%s)", type(exc).__name__)
        raise raken.RakenError(raken.UNREACHABLE_MESSAGE) from None
    if resp.status_code != 200:
        code = raken._oauth_error(resp)
        if code == "invalid_grant":
            log.warning("raken mcp: token endpoint refused the sign-in (invalid_grant)")
        else:
            log.warning("raken mcp: token endpoint answered with an error")
        if resp.status_code in (400, 401) and code == "invalid_grant":
            raise McpSignInExpired()
        raise raken.RakenError(raken.UNREACHABLE_MESSAGE)
    try:
        body = resp.json()
    except ValueError:
        body = None
    if not isinstance(body, dict) or not body.get("access_token"):
        log.warning("raken mcp: token endpoint answered without an access token")
        raise raken.RakenError(raken.UNREACHABLE_MESSAGE)
    return body


def _keep_access(body: Dict[str, Any]) -> str:
    try:
        lifetime = float(body.get("expires_in") or 0)
    except (TypeError, ValueError):
        lifetime = 0.0
    _ACCESS["token"] = str(body["access_token"])
    _ACCESS["until"] = monotonic() + lifetime - _TOKEN_SLACK_S
    _SESSION.update(id=None, ready=False, version=None)    # a new token starts a new session
    return _ACCESS["token"]


def _central_now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).astimezone(_CENTRAL).replace(microsecond=0).isoformat()


def finish_sign_in(code: str, state: str, admin_email: str) -> None:
    """Check the state, exchange the code with its PKCE verifier, save the refresh token."""
    _require_configured()
    st = raken.check_state(state, admin_email)
    verifier = st.get("v")
    if st.get("k") != "mcp" or not isinstance(verifier, str) or not verifier:
        raise raken.RakenError(raken.BAD_STATE_MESSAGE, 400)
    if not code:
        raise raken.RakenError(raken.CODE_REFUSED_MESSAGE, 400)
    with _RENEW_LOCK:
        data = _read_file()
        try:
            body = _token_request(data, {"grant_type": "authorization_code", "code": str(code),
                                         "redirect_uri": raken._env("RAKEN_REDIRECT_URI"),
                                         "code_verifier": verifier})
        except raken.SignInExpired:
            raise raken.RakenError(raken.CODE_REFUSED_MESSAGE, 400) from None
        refresh = body.get("refresh_token")
        if not refresh:
            # Without a refresh token the 8:00 AM run could not read Raken tomorrow.
            log.warning("raken mcp: the sign-in answered without a refresh token")
            raise raken.RakenError(raken.CODE_REFUSED_MESSAGE, 400)
        # A new sign-in may be another Raken account: the last one's name never carries over.
        # signin_id tells this sign-in from a later one (the refresh token rotates, so it cannot).
        signin_id = secrets.token_hex(8)
        data = {k: v for k, v in data.items() if k != "signed_in_as"}
        data = dict(data, expired=False, refresh_token=_encrypt(str(refresh)), signin_id=signin_id,
                    connected_by=(admin_email or "").strip().lower(), connected_at=_central_now())
        _write_file(data)                              # saved BEFORE the access token is used
        _keep_access(body)
    log.info("raken mcp: connected")
    _remember_who(signin_id)                           # outside the lock: call_tool takes it


def account_name(profile: Any) -> Optional[str]:
    """The Raken account's first and last name from get_user_info's answer, else its email, else
    None. Only those three fields are read: never the user's uuid (`sub`) or the company's."""
    if not isinstance(profile, dict):
        return None

    def text(key: str) -> str:
        v = profile.get(key)
        return " ".join(v.split()) if isinstance(v, str) else ""
    name = " ".join(p for p in (text("firstName"), text("lastName")) if p) or text("email")
    return name[:_NAME_MAX] or None


def _remember_who(signin_id: str) -> None:
    """Ask Raken once, right after a sign-in, which account it is (get_user_info) and keep the
    name with the sign-in, so the Connect Raken line can say it without another call. Any failure
    (a refusal, a 429, an odd answer, the file) is logged by kind only and leaves no name: it never
    undoes the sign-in, and nothing asks again until the next sign-in."""
    try:
        name = account_name(call_tool("get_user_info", {}))
        if not name:
            log.warning("raken mcp: get_user_info answered without a name or an email")
            return
        with _RENEW_LOCK:
            data = _read_file()
            # Only onto the sign-in that asked: not one that expired or was replaced meanwhile.
            if data.get("expired") or data.get("signin_id") != signin_id:
                return
            _write_file(dict(data, signed_in_as=name))
    except Exception as exc:  # noqa: BLE001 - the sign-in stands without the name
        log.warning("raken mcp: the signed-in Raken account could not be named (%s)",
                    type(exc).__name__)


def _renew() -> str:
    """A fresh access token from the stored refresh token. Call with _RENEW_LOCK held."""
    state, refresh = _stored_refresh_token()
    if state != STATE_CONNECTED or not refresh:
        _ACCESS["token"] = None
        if state == STATE_EXPIRED:
            raise McpSignInExpired()
        raise raken.RakenError(raken.NOT_CONNECTED_MESSAGE, 409)
    data = _read_file()
    try:
        body = _token_request(data, {"grant_type": "refresh_token", "refresh_token": refresh})
    except McpSignInExpired:
        _ACCESS["token"] = None
        try:
            _write_file({k: v for k, v in data.items() if k != "refresh_token"} | {"expired": True})
        except raken.RakenError:
            pass   # logged in _write_file; the sign-in is dead either way
        log.warning("raken mcp: the sign-in was refused at renewal; an admin must connect again")
        raise
    new = body.get("refresh_token")
    _write_file(dict(data, refresh_token=_encrypt(str(new or refresh))))   # BEFORE it is used
    log.info("raken mcp: sign-in renewed (refresh token %s)",
             "rotated" if new and new != refresh else "kept")
    return _keep_access(body)


def access_token() -> str:
    _require_configured()
    with _RENEW_LOCK:
        token = _ACCESS.get("token")
        if token and monotonic() < _ACCESS["until"]:
            return token
        return _renew()


# ─── the MCP client ───────────────────────────────────────────────────────────
_CALL_LOCK = threading.Lock()
_LAST_CALL: Dict[str, float] = {"at": float("-inf")}
_CALLS: Dict[str, int] = {"n": 0}
_SESSION: Dict[str, Any] = {"id": None, "ready": False, "version": None}
_VERSION_SHAPE = re.compile(r"\d{4}-\d{2}-\d{2}")      # MCP's protocol versions are dates
_IDS: Dict[str, int] = {"n": 0}


def calls_made() -> int:
    """Every tools/call this process has sent, for callers that cap their own share."""
    return _CALLS["n"]


class _Http(Exception):
    """An HTTP answer that is not a JSON-RPC answer: its status code only."""

    def __init__(self, status: int, quota: bool = False):
        super().__init__(status)
        self.status = status
        self.quota = quota


_QUOTA_WORDS = re.compile(r"\bdaily\s+(?:tool[- ]call\s+|request\s+|usage\s+)?"
                          r"(?:allowance|limit|quota)\b")


def _limit_kind(text: str) -> Optional[str]:
    """"quota" when a refusal says the daily allowance is used up, "rate" when it says the rate
    limit was hit, else None. Only these words are looked for; the text itself goes nowhere."""
    t = (text or "").lower()
    # "daily" right before the word, so a validation error that merely holds both words (a
    # "limit" argument on a daily report list) is never read as the allowance being used up.
    if _QUOTA_WORDS.search(t):
        return "quota"
    if "429" in t or "rate limit" in t or "rate-limit" in t or "too many requests" in t:
        return "rate"
    return None


def _decode(resp, msg_id: int) -> Dict[str, Any]:
    """The JSON-RPC answer carrying `msg_id`, from a JSON body or an SSE stream."""
    ctype = (resp.headers.get("content-type") or "").lower()
    if "text/event-stream" in ctype:
        for event in resp.text.replace("\r\n", "\n").split("\n\n"):
            data = "\n".join(line[5:].lstrip() for line in event.split("\n")
                             if line.startswith("data:"))
            if not data:
                continue
            try:
                msg = json.loads(data)
            except ValueError:
                continue
            if isinstance(msg, dict) and msg.get("id") == msg_id:
                return msg
        raise raken.RakenError(raken.UNREACHABLE_MESSAGE)
    try:
        msg = resp.json()
    except ValueError:
        raise raken.RakenError(raken.UNREACHABLE_MESSAGE) from None
    if isinstance(msg, list):     # a batch: take the one answering us
        msg = next((m for m in msg if isinstance(m, dict) and m.get("id") == msg_id), None)
    if not isinstance(msg, dict):
        raise raken.RakenError(raken.UNREACHABLE_MESSAGE)
    return msg


def _post(token: str, body: Dict[str, Any]):
    """One POST to MCP_URL after the pause. Answers the response; raises _Http for a status
    that is not 200/202, raken.RakenError when Raken cannot be reached."""
    wait = _LAST_CALL["at"] + CALL_PAUSE_S - monotonic()
    if wait > 0:
        sleep(wait)
    headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json",
               "Accept": "application/json, text/event-stream"}
    if _SESSION.get("id"):
        headers["Mcp-Session-Id"] = str(_SESSION["id"])
    if _SESSION.get("version"):
        headers["MCP-Protocol-Version"] = str(_SESSION["version"])
    try:
        with _http() as http:
            resp = http.post(MCP_URL, json=body, headers=headers)
    except Exception as exc:  # noqa: BLE001
        log.warning("raken mcp: the MCP server unreachable (%s)", type(exc).__name__)
        raise raken.RakenError(raken.UNREACHABLE_MESSAGE) from None
    finally:
        _LAST_CALL["at"] = monotonic()
    if resp.status_code == 429:
        try:
            text = resp.text or ""
        except Exception:  # noqa: BLE001
            text = ""
        raise _Http(429, quota=_limit_kind(text) == "quota")
    if resp.status_code not in (200, 202):
        raise _Http(resp.status_code)
    return resp


def _rpc(token: str, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
    _IDS["n"] += 1
    msg_id = _IDS["n"]
    resp = _post(token, {"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params})
    msg = _decode(resp, msg_id)
    if resp.headers.get("mcp-session-id") and method == "initialize":
        _SESSION["id"] = resp.headers.get("mcp-session-id")
    if "error" in msg:
        err = msg.get("error")
        kind = _limit_kind(str(err.get("message") or "") if isinstance(err, dict) else "")
        if kind == "quota":
            raken.spend_the_day()
            raise raken.RakenError(raken.QUOTA_MESSAGE, 429)
        if kind == "rate":
            raise raken.RakenError(raken.RATE_LIMITED_MESSAGE, 429)
        log.warning("raken mcp: %s answered a JSON-RPC error", "initialize"
                    if method == "initialize" else "a tool call")
        raise raken.RakenError(raken.UNREACHABLE_MESSAGE)
    result = msg.get("result")
    if not isinstance(result, dict):
        raise raken.RakenError(raken.UNREACHABLE_MESSAGE)
    return result


def _open_session(token: str) -> None:
    """initialize, then notifications/initialized. Sessions are optional in MCP: a server that
    hands back no session id is still initialized once, not before every call. Every request after
    initialize names the protocol version the server agreed to (ours when its answer is odd)."""
    _SESSION.update(id=None, ready=False, version=None)
    result = _rpc(token, "initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                                        "clientInfo": {"name": CLIENT_NAME, "version": "1"}})
    agreed = result.get("protocolVersion")
    _SESSION["version"] = agreed if isinstance(agreed, str) and _VERSION_SHAPE.fullmatch(agreed) \
        else PROTOCOL_VERSION
    _post(token, {"jsonrpc": "2.0", "method": "notifications/initialized"})
    _SESSION["ready"] = True


def _payload(result: Dict[str, Any]) -> Any:
    """A tool answer's data: its structuredContent, else its first text content read as JSON."""
    if result.get("isError"):
        texts = [c.get("text") for c in result.get("content") or []
                 if isinstance(c, dict) and isinstance(c.get("text"), str)]
        kind = _limit_kind(" ".join(texts))
        if kind == "quota":
            log.warning("raken mcp: a tool call was refused, the daily allowance is used up")
            raken.spend_the_day()
            raise raken.RakenError(raken.QUOTA_MESSAGE, 429)
        if kind == "rate":
            log.warning("raken mcp: a tool call was refused by the rate limit")
            raise raken.RakenError(raken.RATE_LIMITED_MESSAGE, 429)
        log.warning("raken mcp: a tool call answered with an error")
        raise raken.RakenError(raken.UNREACHABLE_MESSAGE)
    sc = result.get("structuredContent")
    if isinstance(sc, dict):
        return sc
    for c in result.get("content") or []:
        if isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str):
            try:
                return json.loads(c["text"])
            except ValueError:
                break
    log.warning("raken mcp: a tool call answered without readable data")
    raise raken.RakenError(raken.UNREACHABLE_MESSAGE)


def call_tool(name: str, arguments: Optional[Dict[str, Any]] = None) -> Any:
    """Call one READ tool and answer its data. A tool outside READ_TOOLS raises ToolRefused before
    anything is sent. One call at a time with CALL_PAUSE_S between requests. A 401 renews the
    sign-in and tries once more; an unknown session starts a new one once; a rate-limit or
    daily-allowance answer raises at once and is never retried."""
    if name not in READ_TOOLS:
        log.warning("raken mcp: refused a tool outside the read-only list")
        raise ToolRefused()
    with _CALL_LOCK:
        renewed = reopened = False
        while True:   # bounded: at most one renewal and one new session, then it raises
            raken.check_budget()            # the day's budget is shared with the Public API (#928)
            token = access_token()
            try:
                if not _SESSION.get("ready"):
                    _open_session(token)
                _CALLS["n"] += 1
                raken.count_call()
                result = _rpc(token, "tools/call", {"name": name, "arguments": dict(arguments or {})})
            except _Http as exc:
                if exc.status == 401 and not renewed:
                    renewed = True
                    _SESSION.update(id=None, ready=False)
                    with _RENEW_LOCK:
                        if _ACCESS.get("token") == token:
                            _ACCESS["token"] = None
                    continue
                if exc.status == 404 and not reopened and _SESSION.get("id"):
                    reopened = True
                    _SESSION.update(id=None, ready=False)
                    continue
                if exc.status == 429:
                    log.warning("raken mcp: answered 429, stopping (%s)",
                                "daily allowance" if exc.quota else "rate limit")
                    if exc.quota:
                        raken.spend_the_day()
                    raise raken.RakenError(raken.QUOTA_MESSAGE if exc.quota
                                           else raken.RATE_LIMITED_MESSAGE, 429) from None
                log.warning("raken mcp: the MCP server answered %s", exc.status)
                raise raken.RakenError(raken.UNREACHABLE_MESSAGE) from None
            return _payload(result)


def list_all(name: str, arguments: Optional[Dict[str, Any]] = None, *,
             stop_at_calls: Optional[int] = None, whole: bool = False) -> List[Dict[str, Any]]:
    """Every item of a paged tool's answer, page after page (limit _PAGE_SIZE, offset paging),
    never in parallel, at most _PAGE_CAP pages. With `stop_at_calls`, no page is asked for once
    calls_made() has reached it; with `whole`, reaching _PAGE_CAP raises too. Either raises
    raken.ListingTooLong rather than answer with part of the listing. With `whole`, a last page
    whose totalElements is more than was read raises raken.RakenError (raken.ends_short)."""
    items: List[Dict[str, Any]] = []
    offset = 0
    for _ in range(_PAGE_CAP):
        if stop_at_calls is not None and _CALLS["n"] >= stop_at_calls:
            log.warning("raken mcp: a listing stopped at its call budget")
            raise raken.ListingTooLong()
        body = call_tool(name, dict(arguments or {}, limit=_PAGE_SIZE, offset=offset))
        got, nxt = raken.read_page(body, offset)
        items.extend(got)
        if nxt is None:
            if whole and raken.ends_short(body, len(items)):
                log.warning("raken mcp: a listing ended short of its total")
                raise raken.RakenError(raken.UNREACHABLE_MESSAGE)
            return items
        offset = nxt
    log.warning("raken mcp: a listing stopped after %d pages", _PAGE_CAP)
    if whole:
        raise raken.ListingTooLong()
    return items


def reset_for_tests() -> None:
    """Forget everything held in memory, as a restart does. The file stays."""
    _ACCESS["token"], _ACCESS["until"] = None, 0.0
    _LAST_CALL["at"] = float("-inf")
    _CALLS["n"] = 0
    _SESSION.update(id=None, ready=False, version=None)
