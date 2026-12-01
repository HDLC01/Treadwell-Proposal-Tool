"""The recorder's two CRM routes (docs/bd/api-contract.md, "Call recorder (#846)"):

    GET  /api/bd/recorder/intent   the poll, which is also the heartbeat
    POST /api/bd/recorder/calls    a finished call's words

Both are signed with the recorder key as `Authorization: Bearer <key>`. The key lives in this
object's header only: never in its repr, an error message or the log.

Errors: `Offline` when the CRM can't be reached at all; `ApiError(status, message)` when it answered
no (the message is the CRM's own words, with any field hints). 400 and 413 mean the call can never be
taken as sent; anything else may work later.
"""
from __future__ import annotations

import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from http.client import HTTPException

from . import __version__

INTENT_PATH = "/api/bd/recorder/intent"
CALLS_PATH = "/api/bd/recorder/calls"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
NEVER_TAKEN = {400, 413}


class Offline(Exception):
    """The CRM could not be reached (no network, DNS, timeout, refused)."""


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__("%s %s" % (status, message))
        self.status = status
        self.message = message

    @property
    def never_taken(self) -> bool:
        """The CRM will refuse this exact request every time (a bad field, too big)."""
        return self.status in NEVER_TAKEN


def base_url(raw: str) -> str:
    """The CRM's address as scheme://host[:port]. https only (the key travels in a header), except
    plain http to this PC for testing. A pasted page address keeps just its site."""
    text = (raw or "").strip()
    parts = urllib.parse.urlsplit(text)
    if not parts.scheme or not parts.hostname:
        raise ValueError("Use the CRM's address, starting with https://")
    if parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in LOCAL_HOSTS):
        return "%s://%s" % (parts.scheme, parts.netloc)
    raise ValueError("Use the CRM's address, starting with https://")


def _message(status: int, raw: bytes) -> str:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return "The CRM answered %d." % status
    if not isinstance(data, dict):
        return "The CRM answered %d." % status
    msg = str(data.get("message") or data.get("detail") or "The CRM answered %d." % status)
    fields = data.get("fields")
    if isinstance(fields, dict) and fields:
        msg += " " + "; ".join("%s: %s" % (k, v) for k, v in fields.items())
    return msg


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the key to another address (and turn the upload into a GET): refuse it."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


class CrmClient:
    def __init__(self, url: str, key: str, timeout: float = 10.0) -> None:
        self.base_url = base_url(url)
        self._headers = {"Authorization": "Bearer " + key, "Accept": "application/json",
                         "User-Agent": "TreadwellCallRecorder/" + __version__}
        self.timeout = timeout

    def __repr__(self) -> str:
        return "CrmClient(%r)" % self.base_url

    def poll_intent(self) -> dict:
        """`{"ok", "user": {id, name}, "call_intent": CallIntent | None}`."""
        return self._call("GET", INTENT_PATH, None, timeout=min(self.timeout, 5.0))

    def upload_call(self, body: dict) -> dict:
        """`{"ok", "result", "duplicate", "outcome", "interaction_id", "unmatched_call_id"}`."""
        return self._call("POST", CALLS_PATH, body)

    def _call(self, method: str, path: str, body: dict | None, timeout: float | None = None) -> dict:
        headers = dict(self._headers)
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = urllib.request.Request(self.base_url + path, data=data, method=method, headers=headers)
        try:
            with _OPENER.open(req, timeout=timeout or self.timeout) as resp:
                status, raw = resp.status, resp.read()
        except urllib.error.HTTPError as e:
            raw = e.read() if e.fp else b""
            if 300 <= e.code < 400:
                raise ApiError(e.code, "The CRM sent the recorder elsewhere: check the CRM address in Settings.") from None
            raise ApiError(e.code, _message(e.code, raw)) from None
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, HTTPException, OSError) as e:
            reason = getattr(e, "reason", e)
            raise Offline("Can't reach the CRM (%s)." % reason.__class__.__name__) from None
        try:
            answer = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            answer = None
        if not isinstance(answer, dict):
            raise ApiError(502, "The CRM's answer was not readable (a Wi-Fi sign-in page?).")
        return answer
