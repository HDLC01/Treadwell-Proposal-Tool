"""Connect Raken (#781): the tool's own sign-in to Raken, and the one way it calls Raken's API.

Project Analytics compares what the Treadwell Projects calendar planned with what Raken recorded
(#777). This module is the Raken half's foundation: an admin connects the tool once, the server keeps
that sign-in, renews it by itself, and every Raken call goes through one careful client. It never
writes anything to Raken.

THE SIGN-IN is Raken's OAuth 2.0 authorization-code flow (developer.rakenapp.com/api/docs):
  1. An admin presses "Connect Raken". GET /api/raken/connect (admin-only) answers with Raken's
     Allow-page address, which carries a STATE: this admin's email and a one-time nonce, encrypted
     and signed with RAKEN_TOKEN_KEY (a Fernet token, so it also carries its own age). The page
     navigates there. (The page cannot simply navigate to /api/raken/connect: this app has no
     cookies, the only credential is the Authorization header, so a navigation carries no identity.)
  2. Raken sends the browser back to RAKEN_REDIRECT_URI, which is /api/raken/callback. That GET
     carries no identity either, so it does NOTHING but bounce the code and state to the Project
     Analytics page (main.py lists it as a public GET for that reason).
  3. The page hands them to POST /api/raken/callback (admin-only). The state must decrypt with our
     key, be under STATE_TTL_S old, name THIS admin, and not have been used already; anything else
     is refused before Raken is asked. Then the code is exchanged for tokens. "Used already" is
     remembered in memory, so it holds for the life of the process: a restart inside STATE_TTL_S
     forgets it. That gap is narrow (only the same admin's own state passes the other checks) and
     Raken's code is single-use anyway.

THE STORED SIGN-IN is one JSON file on the data volume (TOKEN_FILE), written through
atomic_json.write_json, holding the refresh token encrypted with RAKEN_TOKEN_KEY. The key lives only
in the server environment, never on the volume (which is backed up off the box twice a day). The
access token (about 10 hours) is kept in memory only. The file also holds a random id made at each
Connect Raken and kept through every renewal (signin_id()), so raken_actuals can tell the time
cards one sign-in read from another's (#929) without asking Raken who is signed in.

RENEWAL. Raken may hand back a NEW refresh token on any renewal and then refuses the old one with
400 {"error": "invalid_grant"}. So the refresh token from EVERY token response is written to the file
before the access token that came with it is used, and every renewal runs under _RENEW_LOCK, so two
renewals can never send the same refresh token. The container runs ONE uvicorn worker (Dockerfile),
so a process lock is enough; a second worker would need a file lock here. invalid_grant marks the
sign-in expired in the file (the dead token is dropped), and the page says EXPIRED_MESSAGE until an
admin connects again; Raken is not asked again with a token that is known to be dead.

THE CLIENT. Raken limits requests per second, concurrent requests and requests per day, all with a
429, and publishes no figures (they depend on the plan). So calls run ONE AT A TIME under _CALL_LOCK
with CALL_PAUSE_S between them; a 429 waits BACKOFF_S[i] and is retried at most twice, then the call
fails with a plain RakenError. A 429 that says the daily quota is used up is not retried at all.
Every call attempt counts toward the day's call budget (#928, "the day's call count" below).
Nothing loops: paging stops at _PAGE_CAP pages. A caller that must have every page (whole=True) or
may only spend so many calls (stop_at_calls, against calls_made()) gets ListingTooLong instead of
part of a listing; one whose last page names a totalElements larger than what was read gets
RakenError(UNREACHABLE_MESSAGE), since paging trusts nextOffset alone otherwise.

READ-ONLY (#927). Every data request goes through request(), which refuses anything but GET of
/userInfo, /projects, /projects/{uuid}, /timeCards or /budgets before a token is fetched or a request built.
The only POSTs are to the fixed token and revoke addresses. The admin status check is one GET
/userInfo (which account, and its Raken role), its answer kept for RAKEN_STATUS_TTL_S, failures
included. Disconnect Raken revokes the sign-in at Raken, then deletes the stored one.

SECRETS. The client id, client secret, redirect address and key come only from the environment
(RAKEN_CLIENT_ID, RAKEN_CLIENT_SECRET, RAKEN_REDIRECT_URI, RAKEN_TOKEN_KEY). No token, code, secret,
key or response body is ever logged or returned; log lines carry counts and status codes only.

THE SEAMS for tests: TRANSPORT (an httpx.MockTransport standing in for Raken), TOKEN_FILE (a
temporary folder), `sleep` and `monotonic` (the clock), and reset_for_tests() (a restart).
"""
from __future__ import annotations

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

from atomic_json import write_json

log = logging.getLogger("treadwell.raken")

AUTHORIZE_URL = "https://app.rakenapp.com/oauth/authorize"
TOKEN_URL = "https://app.rakenapp.com/oauth/token"
REVOKE_URL = "https://app.rakenapp.com/oauth/revoke"
API_BASE = "https://developer.rakenapp.com/api"

_DATA_DIR = Path(os.environ.get("DRAFTS_DB_PATH", "/app/data/drafts.db")).parent
TOKEN_FILE = _DATA_DIR / "raken_signin.json"

# The address the page lands on after the callback bounce.
LANDING_PAGE = "/project-calendar.html"

STATE_TTL_S = 15 * 60          # how long an admin has on Raken's Allow page
CALL_PAUSE_S = 0.25            # the fixed pause between two Raken calls
BACKOFF_S = (2.0, 6.0)         # the waits before the first and second retry of a 429
_TOKEN_SLACK_S = 120           # renew this long before Raken says the access token expires
_PAGE_SIZE = 100
_PAGE_CAP = 50                 # at most this many pages of one listing, so paging can never loop
_CONNECT_TIMEOUT_S = 5.0
_READ_TIMEOUT_S = 20.0

STATE_CONNECTED = "connected"
STATE_NOT_CONNECTED = "not_connected"
STATE_EXPIRED = "expired"
# Signed in, but Raken refuses every data call: Raken has not turned its Public API on for the
# company's account. Only Raken can change that; the sign-in itself is fine and is kept.
STATE_NOT_PROVISIONED = "not_provisioned"

EXPIRED_MESSAGE = "Raken sign-in has expired. An admin must Connect Raken again."
NOT_SET_UP_MESSAGE = "Raken is not set up on this server yet."
NOT_CONNECTED_MESSAGE = "Raken is not connected."
# Either sign-in (the Public API's or the MCP's, backend/raken_mcp.py) can raise these two, so they
# name no button: "Connect Raken" is the Public API's wherever the server has one.
BAD_STATE_MESSAGE = ("That Raken sign-in did not start here, or took too long. "
                     "Start the sign-in again.")
CODE_REFUSED_MESSAGE = "Raken did not accept that sign-in. Start the sign-in again."
RATE_LIMITED_MESSAGE = "Raken is limiting requests right now. Try again later."
QUOTA_MESSAGE = "Raken's daily request limit is used up. Try again tomorrow."
UNREACHABLE_MESSAGE = "Raken could not be reached."
NOT_SAVED_MESSAGE = "Raken sign-in could not be saved."
NOT_PROVISIONED_MESSAGE = ("Raken has not turned on its Public API for Treadwell's account yet. "
                           "Raken has to enable it; nothing needs to change here.")
TOO_LONG_MESSAGE = "Raken has more records than one read takes."
NOT_A_READ_MESSAGE = "This tool only reads from Raken, so that request was not sent."
NOT_REMOVED_MESSAGE = "Raken sign-in could not be removed."

# Replaced by tests.
TRANSPORT: Any = None
sleep = time.sleep
monotonic = time.monotonic


class RakenError(RuntimeError):
    """A plain, showable reason a Raken step failed. Its text never holds a secret."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.message = message
        self.status = status


class SignInExpired(RakenError):
    def __init__(self):
        super().__init__(EXPIRED_MESSAGE, 409)


class ListingTooLong(RakenError):
    """A listing stopped before its last page: it reached its caller's call budget, or _PAGE_CAP
    pages when the caller needs every page. Nothing it read is returned."""

    def __init__(self):
        super().__init__(TOO_LONG_MESSAGE, 502)


class NotProvisioned(RakenError):
    """Raken answered 403 with code API_KEY_NOT_FOUND: the account has no Public API access."""

    def __init__(self):
        super().__init__(NOT_PROVISIONED_MESSAGE, 503)


class NotARead(RakenError):
    """A data request that is not a read request() allows (_is_read). It is refused before a token is
    fetched or a request is built, so it never reaches Raken; it can only come from a bug here."""

    def __init__(self):
        super().__init__(NOT_A_READ_MESSAGE, 500)


# ─── config ───────────────────────────────────────────────────────────────────
def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def _fernet():
    """The Fernet built from RAKEN_TOKEN_KEY, or None when the key is missing or not a Fernet key.
    Generate one with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    """
    from cryptography.fernet import Fernet
    key = _env("RAKEN_TOKEN_KEY")
    if not key:
        return None
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        return None


def is_configured() -> bool:
    """All four settings present and the key usable. Logs nothing about which one is missing: the
    names include ..._SECRET, which CodeQL treats as sensitive in a log line."""
    return all(_env(n) for n in ("RAKEN_CLIENT_ID", "RAKEN_CLIENT_SECRET", "RAKEN_REDIRECT_URI")) \
        and _fernet() is not None


def _require_configured():
    if not is_configured():
        raise RakenError(NOT_SET_UP_MESSAGE, 503)


# ─── the state (who started the sign-in) ──────────────────────────────────────
_STATE_SHAPE = re.compile(r"[A-Za-z0-9_-]{40,4096}={0,2}")
_USED_NONCES: Dict[str, float] = {}
_NONCE_LOCK = threading.Lock()


def make_state(admin_email: str, **extra: str) -> str:
    """A fresh one-time state for this admin: their email, a nonce and `extra` (the MCP sign-in,
    raken_mcp.py, adds its kind and its PKCE verifier), encrypted and signed with RAKEN_TOKEN_KEY."""
    payload = json.dumps(dict(extra, e=(admin_email or "").strip().lower(),
                              n=secrets.token_urlsafe(16)))
    return _fernet().encrypt(payload.encode("utf-8")).decode("ascii")


def start_url(admin_email: str) -> str:
    """Raken's Allow-page address for this admin, carrying a fresh one-time state."""
    _require_configured()
    return AUTHORIZE_URL + "?" + urllib.parse.urlencode({
        "response_type": "code",
        "client_id": _env("RAKEN_CLIENT_ID"),
        "redirect_uri": _env("RAKEN_REDIRECT_URI"),
        "state": make_state(admin_email),
    })


def _open_state(state: str) -> Dict[str, Any]:
    """The state's contents when this server made it in the last STATE_TTL_S. Raises
    RakenError(400) otherwise. Marks nothing used."""
    from cryptography.fernet import InvalidToken
    state = str(state or "")
    # Exactly one Fernet token and nothing after it: base64 decoding stops at the padding, so a
    # state with characters appended would otherwise decrypt as the original.
    if not _STATE_SHAPE.fullmatch(state) or _fernet() is None:
        raise RakenError(BAD_STATE_MESSAGE, 400)
    try:
        raw = _fernet().decrypt(state.encode("ascii"), ttl=STATE_TTL_S)
        data = json.loads(raw.decode("utf-8"))
    except (InvalidToken, ValueError, UnicodeEncodeError, TypeError):
        raise RakenError(BAD_STATE_MESSAGE, 400) from None
    if not isinstance(data, dict):
        raise RakenError(BAD_STATE_MESSAGE, 400)
    return data


def state_kind(state: str) -> str:
    """Which sign-in a state belongs to: "mcp" for Raken's MCP (raken_mcp.py), "" for the Public
    API's, or for a state this server did not make (whose own finish refuses it)."""
    try:
        kind = _open_state(state).get("k")
    except RakenError:
        return ""
    return kind if kind == "mcp" else ""


def check_state(state: str, admin_email: str) -> Dict[str, Any]:
    """The state's contents, refusing one this server did not hand to this admin in the last
    STATE_TTL_S, or one already used. Raises RakenError(400)."""
    data = _open_state(state)
    who = str(data.get("e") or "").encode("utf-8")
    me = (admin_email or "").strip().lower().encode("utf-8")
    if not who or not secrets.compare_digest(who, me):
        raise RakenError(BAD_STATE_MESSAGE, 400)
    nonce = str(data.get("n") or "")
    now = time.time()
    with _NONCE_LOCK:
        for n, until in list(_USED_NONCES.items()):
            if until < now:
                del _USED_NONCES[n]
        if not nonce or nonce in _USED_NONCES:
            raise RakenError(BAD_STATE_MESSAGE, 400)
        _USED_NONCES[nonce] = now + STATE_TTL_S
    return data


def landing_for(params: Dict[str, str]) -> str:
    """Where the callback bounce sends the browser: the page, with ONLY the code, state and error
    Raken sent, renamed so they cannot collide with the page's own parameters."""
    out = {}
    for name in ("code", "state", "error"):
        v = params.get(name)
        if v:
            out["raken_" + name] = str(v)[:2048]
    return LANDING_PAGE + ("?" + urllib.parse.urlencode(out) if out else "")


# ─── the stored sign-in ───────────────────────────────────────────────────────
# In memory: the access token and when to stop using it. The refresh token lives only in the file.
_ACCESS: Dict[str, Any] = {"token": None, "until": 0.0}
_RENEW_LOCK = threading.Lock()
_FILE_LOCK = threading.Lock()


def _read_file() -> Dict[str, Any]:
    try:
        data = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        log.warning("raken: the stored sign-in is unreadable (%s)", type(exc).__name__)
        return {"expired": True}
    return data if isinstance(data, dict) else {"expired": True}


def _write_file(refresh_token: Optional[str], expired: bool = False,
                signin_id: Optional[str] = None) -> None:
    """Save the sign-in. A volume that cannot be written (full, read-only, a bad path) raises
    RakenError(NOT_SAVED_MESSAGE, 503), so a route says so plainly instead of answering 500.
    `signin_id`: a new sign-in's id (finish_sign_in); without one, the stored sign-in's id is kept,
    since a renewal is the same sign-in."""
    payload: Dict[str, Any] = {"version": 1, "expired": bool(expired),
                               "saved_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    sid = signin_id or _read_file().get("signin_id")
    if isinstance(sid, str) and sid:
        payload["signin_id"] = sid
    if refresh_token:
        payload["refresh_token"] = _fernet().encrypt(refresh_token.encode("utf-8")).decode("ascii")
    with _FILE_LOCK:
        try:
            write_json(TOKEN_FILE, payload)
        except OSError as exc:
            log.warning("raken: the sign-in could not be saved (%s)", type(exc).__name__)
            raise RakenError(NOT_SAVED_MESSAGE, 503) from None


def _stored_refresh_token() -> Tuple[str, Optional[str]]:
    """(state, refresh token or None) from the file."""
    from cryptography.fernet import InvalidToken
    data = _read_file()
    enc = data.get("refresh_token")
    if data.get("expired") or (data and not enc):
        return STATE_EXPIRED, None
    if not enc:
        return STATE_NOT_CONNECTED, None
    try:
        return STATE_CONNECTED, _fernet().decrypt(str(enc).encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError, UnicodeEncodeError):
        # The key changed since it was saved: only a new sign-in can fix that.
        log.warning("raken: the stored sign-in cannot be read with the current key")
        return STATE_EXPIRED, None


def signin_state() -> str:
    if not is_configured():
        return STATE_NOT_CONNECTED
    return _stored_refresh_token()[0]


def signin_id() -> Optional[str]:
    """The stored sign-in's id, made at Connect Raken and kept through every renewal, or None (no
    sign-in, or one saved before ids were). Read from the file: never a call to Raken."""
    sid = _read_file().get("signin_id")
    return sid if isinstance(sid, str) and sid else None


def _http():
    import httpx
    return httpx.Client(timeout=httpx.Timeout(_READ_TIMEOUT_S, connect=_CONNECT_TIMEOUT_S),
                        transport=TRANSPORT)


def _oauth_error(resp) -> str:
    """The OAuth `error` code of a token response, "" when there is none. Nothing else is read."""
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001 - not JSON
        return ""
    err = body.get("error") if isinstance(body, dict) else None
    return err if isinstance(err, str) else ""


def _token_request(form: Dict[str, str]) -> Dict[str, Any]:
    """POST the token endpoint. Answers its JSON body, raises RakenError or SignInExpired."""
    form = dict(form, client_id=_env("RAKEN_CLIENT_ID"), client_secret=_env("RAKEN_CLIENT_SECRET"))
    try:
        with _http() as http:
            resp = http.post(TOKEN_URL, data=form)
    except Exception as exc:  # noqa: BLE001 - any network failure is "unreachable"
        log.warning("raken: token endpoint unreachable (%s)", type(exc).__name__)
        raise RakenError(UNREACHABLE_MESSAGE) from None
    if resp.status_code != 200:
        code = _oauth_error(resp)
        # Fixed text only. The response answers a request that carried the client secret, so
        # CodeQL treats anything read from it as secret; the log names a known code by literal.
        if code == "invalid_grant":
            log.warning("raken: token endpoint refused the sign-in (invalid_grant)")
        elif code == "invalid_client":
            log.warning("raken: token endpoint refused the app's id or secret (invalid_client)")
        elif code == "invalid_request":
            log.warning("raken: token endpoint refused the request (invalid_request)")
        else:
            log.warning("raken: token endpoint answered with an error")
        if resp.status_code == 400 and code == "invalid_grant":
            raise SignInExpired()
        raise RakenError(UNREACHABLE_MESSAGE)
    try:
        body = resp.json()
    except ValueError:
        body = None
    if not isinstance(body, dict) or not body.get("access_token"):
        log.warning("raken: token endpoint answered without an access token")
        raise RakenError(UNREACHABLE_MESSAGE)
    return body


def _keep_access(body: Dict[str, Any]) -> str:
    try:
        lifetime = float(body.get("expires_in") or 0)
    except (TypeError, ValueError):
        lifetime = 0.0
    _ACCESS["token"] = str(body["access_token"])
    _ACCESS["until"] = monotonic() + lifetime - _TOKEN_SLACK_S
    return _ACCESS["token"]


def finish_sign_in(code: str, state: str, admin_email: str) -> None:
    """Check the state, exchange the code, save the refresh token. Raises RakenError."""
    _require_configured()
    if check_state(state, admin_email).get("k"):
        raise RakenError(BAD_STATE_MESSAGE, 400)       # another sign-in's state (raken_mcp.py)
    if not code:
        raise RakenError(CODE_REFUSED_MESSAGE, 400)
    with _RENEW_LOCK:
        try:
            body = _token_request({"grant_type": "authorization_code", "code": str(code),
                                   "redirect_uri": _env("RAKEN_REDIRECT_URI")})
        except SignInExpired:
            raise RakenError(CODE_REFUSED_MESSAGE, 400) from None
        refresh = body.get("refresh_token")
        if not refresh:
            log.warning("raken: the sign-in answered without a refresh token")
            raise RakenError(CODE_REFUSED_MESSAGE, 400)
        # A new sign-in may be another Raken account: a new id, so cards the last one read are
        # not topped up as if they were this one's (raken_actuals, #929).
        # Saved BEFORE the access token is used.
        _write_file(str(refresh), signin_id=secrets.token_hex(8))
        _keep_access(body)
    _forget_summary()
    log.info("raken: connected")
    _system_alert(False)


def _system_alert(refused: bool) -> None:
    """The admin's System alert for the Raken sign-in (#977): raised when Raken refuses it, ended
    when it is renewed or connected again. Called with _RENEW_LOCK released (access_token,
    finish_sign_in): the bell's store write never holds up a renewal. Never raises."""
    try:
        import system_alerts
        if refused:
            system_alerts.trouble("raken")
        else:
            system_alerts.ok("raken")
    except Exception as exc:  # noqa: BLE001 - the alert is not worth the read
        log.warning("raken: the system alert was not kept (%s)", type(exc).__name__)


def _renew() -> str:
    """A fresh access token from the stored refresh token. Call with _RENEW_LOCK held."""
    state, refresh = _stored_refresh_token()
    if state != STATE_CONNECTED or not refresh:
        _ACCESS["token"] = None
        if state == STATE_EXPIRED:
            raise SignInExpired()
        raise RakenError(NOT_CONNECTED_MESSAGE, 409)
    try:
        body = _token_request({"grant_type": "refresh_token", "refresh_token": refresh})
    except SignInExpired:
        _ACCESS["token"] = None
        try:
            _write_file(None, expired=True)
        except RakenError:
            pass   # logged in _write_file; the sign-in is dead either way, and the admin is told so
        log.warning("raken: the sign-in was refused at renewal; an admin must connect again")
        raise
    # Raken may rotate it; when it does not, the one we sent stays good.
    _write_file(str(body.get("refresh_token") or refresh))   # saved BEFORE the access token is used
    log.info("raken: sign-in renewed (refresh token %s)",
             "rotated" if body.get("refresh_token") and body.get("refresh_token") != refresh
             else "kept")
    return _keep_access(body)


def access_token() -> str:
    """A usable access token, renewing under the lock when the one in memory is stale. A second
    caller that waited on the lock reuses the token the first one got, never renewing again with
    the refresh token the first one already spent."""
    _require_configured()
    try:
        with _RENEW_LOCK:
            token = _ACCESS.get("token")
            if token and monotonic() < _ACCESS["until"]:
                return token
            token = _renew()
    except SignInExpired:
        _system_alert(True)         # the admin's System alert (#977), with the lock released
        raise
    _system_alert(False)
    return token


# ─── the day's call count (#928) ──────────────────────────────────────────────
# Raken's daily allowance is the whole company's, and the Public API and the MCP (raken_mcp.py)
# draw on it alike, so every data call attempt through either one (429 retries included; token
# calls are not data calls) adds to ONE count per UTC day, Raken's day as its query times are.
# The count is kept beside the sign-in (CALLS_FILE_NAME next to TOKEN_FILE) so a restart does not
# forget it. Once it reaches RAKEN_DAILY_CALL_BUDGET a call fails BEFORE anything is sent, with
# BUDGET_MESSAGE (status 429, so nothing falls back to the other way in). Raken's own daily-quota
# answer means the day is spent whatever we counted, so it sets the count to the budget.
CALLS_FILE_NAME = "raken_calls.json"
DEFAULT_DAILY_CALL_BUDGET = 3000
BUDGET_MESSAGE = "Raken calls for today are used up. Project Analytics reads Raken again tomorrow."
_DAY: Dict[str, Any] = {"file": None, "day": "", "n": 0}
_DAY_LOCK = threading.Lock()


def utc_today() -> str:
    """Today's UTC date, yyyy-mm-dd. Replaced by tests."""
    return time.strftime("%Y-%m-%d", time.gmtime())


def call_budget() -> int:
    """RAKEN_DAILY_CALL_BUDGET, or DEFAULT_DAILY_CALL_BUDGET when it is unset or not a number."""
    try:
        return max(0, int(_env("RAKEN_DAILY_CALL_BUDGET") or DEFAULT_DAILY_CALL_BUDGET))
    except ValueError:
        return DEFAULT_DAILY_CALL_BUDGET


def _day_count() -> Dict[str, Any]:
    """The day's count, read from the file the first time (or when TOKEN_FILE moved) and started
    again at 0 on a new UTC day. Call with _DAY_LOCK held."""
    path = TOKEN_FILE.with_name(CALLS_FILE_NAME)
    if _DAY["file"] != str(path):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}
        except (OSError, ValueError) as exc:
            log.warning("raken: the day's call count is unreadable (%s)", type(exc).__name__)
            data = {}
        n = data.get("n") if isinstance(data, dict) else None
        day = data.get("day") if isinstance(data, dict) else None
        ok = isinstance(n, int) and not isinstance(n, bool) and n >= 0 and isinstance(day, str)
        _DAY.update(file=str(path), day=day if ok else "", n=n if ok else 0)
    today = utc_today()
    if _DAY["day"] != today:
        _DAY["day"], _DAY["n"] = today, 0
    return _DAY


def _save_day() -> None:
    """Keep the count on the volume. Call with _DAY_LOCK held. A volume that cannot be written is
    logged; the count still holds in memory until a restart, and the call goes ahead."""
    try:
        write_json(Path(_DAY["file"]), {"version": 1, "day": _DAY["day"], "n": _DAY["n"]})
    except OSError as exc:
        log.warning("raken: the day's call count could not be saved (%s)", type(exc).__name__)


def calls_today() -> int:
    """Raken data calls made today (UTC), through the Public API and the MCP together."""
    with _DAY_LOCK:
        return _day_count()["n"]


def check_budget() -> None:
    """Raise RakenError(BUDGET_MESSAGE, 429) when today's calls have reached the budget. Called
    before each data call is sent."""
    if calls_today() >= call_budget():
        log.warning("raken: the day's call budget is used up, nothing sent")
        raise RakenError(BUDGET_MESSAGE, 429)


def count_call() -> None:
    """One more data call today."""
    with _DAY_LOCK:
        _day_count()["n"] += 1
        _save_day()


def spend_the_day() -> None:
    """Raken said its daily quota is used up: nothing more is sent until the next UTC day."""
    with _DAY_LOCK:
        day = _day_count()
        day["n"] = max(day["n"], call_budget())
        _save_day()


# ─── the client ───────────────────────────────────────────────────────────────
_CALL_LOCK = threading.Lock()
_LAST_CALL: Dict[str, float] = {"at": float("-inf")}
_CALLS: Dict[str, int] = {"n": 0}


def calls_made() -> int:
    """Every Raken data call this process has made (each attempt, 429 retries included), for
    callers that cap or count their own share. Calls from other callers count too."""
    return _CALLS["n"]


def _is_quota(resp) -> bool:
    try:
        text = resp.text or ""
    except Exception:  # noqa: BLE001
        return False
    return "limit exceeded" in text.lower()


def _is_not_provisioned(resp) -> bool:
    """True only for Raken's 403 {"code": "API_KEY_NOT_FOUND"} ("This account is not provisioned
    for the Public API"). The code is compared against the literal and nothing else is read, so no
    part of the body can reach a log line or a message."""
    if resp.status_code != 403:
        return False
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001 - not JSON
        return False
    return isinstance(body, dict) and body.get("code") == "API_KEY_NOT_FOUND"


def _path_name(path: str) -> str:
    """The path as a log line may name it: a literal chosen here, never the path itself, since a
    path can carry an id read from a Raken response (CodeQL py/clear-text-logging-sensitive-data)."""
    if path == "/projects":
        return "/projects"
    if path == "/userInfo":
        return "/userInfo"
    if path == "/timeCards":
        return "/timeCards"
    if path == "/budgets":
        return "/budgets"
    if path.startswith("/projects/") and path.endswith("/productionInsights"):
        return "/projects/{uuid}/productionInsights"
    if path.startswith("/projects/") and path.count("/") == 2:
        return "/projects/{uuid}"
    return "a Raken path"


# READ-ONLY (#927). Raken's Public API can change data and asks for no confirmation (unlike its
# MCP, whose read-tool list raken_mcp.READ_TOOLS mirrors this one). So every data request is
# checked against the reads the tool makes before a token is fetched or a request is built: method
# GET, and one of these paths exactly. A project uuid goes in the path, so only the standard uuid
# shape passes, never anything that could add a segment or a query.
_READ_PATHS = frozenset({"/userInfo", "/projects", "/timeCards", "/budgets"})
_PROJECT_PATH = re.compile(
    r"/projects/[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")


def _is_read(method: str, path: str) -> bool:
    if method != "GET" or not isinstance(path, str):
        return False
    return path in _READ_PATHS or _PROJECT_PATH.fullmatch(path) is not None


def get(path: str, params: Optional[Dict[str, Any]] = None) -> Any:
    """GET one Raken API path: request("GET", path, params)."""
    return request("GET", path, params)


def request(method: str, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
    """The one way a Raken data request is made. Only a read passes (_is_read); anything else
    raises NotARead before Raken is called. One call at a time with CALL_PAUSE_S between calls. A
    401 renews the sign-in and tries once more; a 429 is retried at most len(BACKOFF_S) times.
    Raises RakenError (or SignInExpired) with a plain message."""
    if not _is_read(method, path):
        log.warning("raken: refused a request that is not a read of an allowed path")
        raise NotARead()
    with _CALL_LOCK:
        renewed = False
        tries_429 = 0
        while True:   # bounded: at most one renewal and len(BACKOFF_S) retries, then it raises
            check_budget()
            token = access_token()
            wait = _LAST_CALL["at"] + CALL_PAUSE_S - monotonic()
            if wait > 0:
                sleep(wait)
            try:
                with _http() as http:
                    resp = http.get(API_BASE + path, params=params or {},
                                    headers={"Authorization": "Bearer " + token,
                                             "Accept": "application/json"})
            except Exception as exc:  # noqa: BLE001
                log.warning("raken: GET %s unreachable (%s)", _path_name(path), type(exc).__name__)
                raise RakenError(UNREACHABLE_MESSAGE) from None
            finally:
                _LAST_CALL["at"] = monotonic()
                _CALLS["n"] += 1
                count_call()
            if resp.status_code == 401 and not renewed:
                renewed = True
                with _RENEW_LOCK:
                    if _ACCESS.get("token") == token:
                        _ACCESS["token"] = None
                continue
            if resp.status_code == 429:
                if _is_quota(resp):
                    log.warning("raken: GET %s refused, daily quota used up", _path_name(path))
                    spend_the_day()
                    raise RakenError(QUOTA_MESSAGE, 429)
                if tries_429 >= len(BACKOFF_S):
                    log.warning("raken: GET %s still 429 after %d retries", _path_name(path),
                                tries_429)
                    raise RakenError(RATE_LIMITED_MESSAGE, 429)
                sleep(BACKOFF_S[tries_429])
                tries_429 += 1
                continue
            if _is_not_provisioned(resp):
                log.warning("raken: GET %s refused, the account has no Public API access",
                            _path_name(path))
                raise NotProvisioned()
            if resp.status_code != 200:
                log.warning("raken: GET %s answered %s", _path_name(path), resp.status_code)
                raise RakenError(UNREACHABLE_MESSAGE)
            try:
                return resp.json()
            except ValueError:
                raise RakenError(UNREACHABLE_MESSAGE) from None


def list_all(path: str, params: Optional[Dict[str, Any]] = None, *,
             stop_at_calls: Optional[int] = None, whole: bool = False) -> List[Dict[str, Any]]:
    """Every item of a paged Raken collection ({"page": {...nextOffset}, "collection": [...]}),
    page after page, never in parallel, at most _PAGE_CAP pages. With `stop_at_calls`, no page is
    asked for once calls_made() has reached it (a page's own 429 retries can still pass it by at
    most len(BACKOFF_S) + 1); with `whole`, reaching _PAGE_CAP raises too. Either raises
    ListingTooLong rather than answer with part of the listing. With `whole`, a last page whose
    totalElements is more than was read raises RakenError(UNREACHABLE_MESSAGE) (#876)."""
    items: List[Dict[str, Any]] = []
    offset = 0
    for _ in range(_PAGE_CAP):
        if stop_at_calls is not None and _CALLS["n"] >= stop_at_calls:
            log.warning("raken: GET %s stopped at its call budget", _path_name(path))
            raise ListingTooLong()
        body = get(path, dict(params or {}, limit=_PAGE_SIZE, offset=offset))
        got, nxt = read_page(body, offset)
        items.extend(got)
        if nxt is None:
            if whole and ends_short(body, len(items)):
                log.warning("raken: GET %s ended short of its total", _path_name(path))
                raise RakenError(UNREACHABLE_MESSAGE)
            return items
        offset = nxt
    log.warning("raken: GET %s stopped after %d pages", _path_name(path), _PAGE_CAP)
    if whole:
        raise ListingTooLong()
    return items


def _whole_number(v: Any) -> Optional[int]:
    """A count or offset from Raken's envelope: an int, or a string of ASCII digits (Raken's docs
    show nextOffset as "10"). "²".isdigit() is True but int("²") raises, hence isascii()."""
    if isinstance(v, str):
        text = v.strip()
        v = int(text) if text.isascii() and text.isdigit() else None
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def read_page(body: Any, offset: int) -> Tuple[List[Dict[str, Any]], Optional[int]]:
    """(the items, the next page's offset or None) of one page of Raken's envelope
    ({"page": {...nextOffset}, "collection": [...]}), which the Public API and the MCP share. A
    next offset that does not move forward ends the paging, so it can never loop."""
    coll = body.get("collection") if isinstance(body, dict) else None
    items = [x for x in (coll if isinstance(coll, list) else []) if isinstance(x, dict)]
    page = body.get("page") if isinstance(body, dict) else None
    nxt = _whole_number(page.get("nextOffset") if isinstance(page, dict) else None)
    if nxt is None or nxt <= offset:
        return items, None
    return items, nxt


def ends_short(body: Any, count: int) -> bool:
    """True when a listing's last page says it holds more records (page.totalElements) than the
    `count` read: the paging stopped early, so the listing is partial. No total, no claim."""
    page = body.get("page") if isinstance(body, dict) else None
    total = _whole_number(page.get("totalElements") if isinstance(page, dict) else None)
    return total is not None and count < total


# ─── status, for the Connect Raken control ────────────────────────────────────
_SUMMARY: Dict[str, Any] = {"at": float("-inf"), "body": None}
_SUMMARY_LOCK = threading.Lock()


def _summary_ttl_s() -> float:
    try:
        return max(0.0, float(os.environ.get("RAKEN_STATUS_TTL_S") or 600))
    except (TypeError, ValueError):
        return 600.0


def _forget_summary() -> None:
    with _SUMMARY_LOCK:
        _SUMMARY["at"], _SUMMARY["body"] = float("-inf"), None


# Raken's role names, as GET /userInfo spells them. Only a name of this shape is passed on; the page
# warns for every role but ROLE_USER (Raken's view-only member), a missing one included.
_ROLE_SHAPE = re.compile(r"ROLE_[A-Z_]{1,40}")


def _text_field(user: Dict[str, Any], key: str) -> str:
    v = user.get(key)
    return v.strip() if isinstance(v, str) else ""


def _account_summary() -> Dict[str, Any]:
    """Which Raken account the sign-in is, from ONE GET /userInfo (#927), Raken's own connection
    test. Answers the status fields, failures included, and keeps them for RAKEN_STATUS_TTL_S, so
    page loads during an outage do not call Raken again. Only the name (or email) and the role are
    read from the answer."""
    with _SUMMARY_LOCK:
        if _SUMMARY["body"] is not None and monotonic() - _SUMMARY["at"] < _summary_ttl_s():
            return dict(_SUMMARY["body"])
    try:
        user = get("/userInfo")
        user = user if isinstance(user, dict) else {}
        name = " ".join(n for n in (_text_field(user, "firstName"), _text_field(user, "lastName"))
                        if n) or _text_field(user, "email")
        role = user.get("role")
        role = role if isinstance(role, str) and _ROLE_SHAPE.fullmatch(role) else None
        body = {"state": STATE_CONNECTED, "signed_in_as": name or None, "role": role,
                "message": "Connected as %s." % name if name else "Connected."}
    except SignInExpired:
        body = {"state": STATE_EXPIRED, "message": EXPIRED_MESSAGE}
    except NotProvisioned:
        body = {"state": STATE_NOT_PROVISIONED, "message": NOT_PROVISIONED_MESSAGE}
    except RakenError as exc:
        body = {"state": STATE_CONNECTED, "message": "Connected.", "error": exc.message}
    with _SUMMARY_LOCK:
        _SUMMARY["at"], _SUMMARY["body"] = monotonic(), dict(body)
    return body


def status() -> Dict[str, Any]:
    """The sign-in's status (_signin_status), with today's Raken calls and the day's budget (#928)
    for the admin's Connect Raken line. Never raises."""
    return dict(_signin_status(), calls_today=calls_today(), call_budget=call_budget())


def _signin_status() -> Dict[str, Any]:
    """connected / not_connected / expired / not_provisioned, with a plain message, and when
    connected which Raken account it is (signed_in_as) and its Raken role. Never raises: every
    failure, a sign-in that cannot be saved included, is a RakenError. not_provisioned means signed
    in but Raken has not turned its Public API on for the account; the stored sign-in is kept. Any
    other failed read keeps state "connected" and says why in `error`."""
    if not is_configured():
        return {"ok": True, "configured": False, "state": STATE_NOT_CONNECTED,
                "message": NOT_SET_UP_MESSAGE}
    state = signin_state()
    if state == STATE_NOT_CONNECTED:
        return {"ok": True, "configured": True, "state": state, "message": NOT_CONNECTED_MESSAGE}
    if state == STATE_EXPIRED:
        return {"ok": True, "configured": True, "state": state, "message": EXPIRED_MESSAGE}
    return dict(_account_summary(), ok=True, configured=True)


# ─── Disconnect Raken ─────────────────────────────────────────────────────────
def _revoke(token: str) -> None:
    """POST the token to Raken's revoke endpoint, which ends the whole authorization (both tokens).
    Raken answers 200 whether or not the token existed, so a 200 only means Raken took the request;
    its body is never read. No answer, or any other status, raises RakenError(UNREACHABLE_MESSAGE)."""
    try:
        with _http() as http:
            resp = http.post(REVOKE_URL, data={"token": token})
    except Exception as exc:  # noqa: BLE001 - any network failure is "unreachable"
        log.warning("raken: revoke endpoint unreachable (%s)", type(exc).__name__)
        raise RakenError(UNREACHABLE_MESSAGE) from None
    if resp.status_code != 200:
        log.warning("raken: revoke endpoint answered %s", resp.status_code)
        raise RakenError(UNREACHABLE_MESSAGE)


def disconnect() -> Dict[str, Any]:
    """Disconnect Raken (#927): end the sign-in at Raken, then forget it here. The stored refresh
    token (or, without one, the access token held in memory) is sent to Raken's revoke endpoint.
    Only once Raken has taken it is the stored sign-in deleted, so a revoke that did not go through
    leaves a sign-in an admin can disconnect again, never one still live at Raken that the tool no
    longer knows about. An expired or absent sign-in has nothing to revoke and is just forgotten.
    Runs under _RENEW_LOCK, so no renewal can save a fresh refresh token behind it. Raises
    RakenError."""
    _require_configured()
    with _RENEW_LOCK:
        _state, refresh = _stored_refresh_token()
        token = refresh or _ACCESS.get("token")
        if token:
            _revoke(str(token))
        _ACCESS["token"], _ACCESS["until"] = None, 0.0
        with _FILE_LOCK:
            try:
                TOKEN_FILE.unlink(missing_ok=True)
            except OSError as exc:
                log.warning("raken: the sign-in could not be removed (%s)", type(exc).__name__)
                raise RakenError(NOT_REMOVED_MESSAGE, 503) from None
    _forget_summary()
    log.info("raken: disconnected (%s)", "revoked at Raken" if token else "nothing to revoke")
    return {"ok": True, "configured": True, "state": STATE_NOT_CONNECTED,
            "message": NOT_CONNECTED_MESSAGE}


def reset_for_tests() -> None:
    """Forget everything held in memory, as a restart does. The file stays."""
    _ACCESS["token"], _ACCESS["until"] = None, 0.0
    _LAST_CALL["at"] = float("-inf")
    _CALLS["n"] = 0
    with _DAY_LOCK:
        _DAY.update(file=None, day="", n=0)
    with _NONCE_LOCK:
        _USED_NONCES.clear()
    _forget_summary()
