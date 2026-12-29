"""Apollo lookups (#1145, spec #1144): the one way the tool calls Apollo.

Apollo can match a person by name and company and answer with a work email, a mobile and their
current employer. Every match spends the team's credits and Apollo cannot put a limit on a key, so
every call goes through this one careful client (modelled on raken.py).

THREE CALLS AND NO OTHER. Each request is checked against the allow-list before anything is built:
the person match, the poll for a phone that arrives later, and the free credit usage call (always
allowed). Anything else raises NotAllowed and nothing is sent. The bulk match is left off until
something uses it: one call of it can spend many credits.

WHAT IS SENT (match_request): the person's first and last name, the BD account's name, and the
domain of the company's email pattern when there is one. Never a title, city, email or phone, and
personal emails are never asked for.

THE KEY is read only from the server environment (BD_APOLLO_API_KEY, bd/config.py). It never goes
into the database, a log line, an error message or a page.

THE STAND-IN (BD_APOLLO_STAND_IN, staging only) answers from apollo_stand_in.py instead of the
network and needs no key. Selected with a real key set, nothing runs at all.

ONE CALL AT A TIME under _CALL_LOCK with CALL_PAUSE_S between them. A 429 waits BACKOFF_S[i] and is
retried at most twice. Nothing else is retried: a timed-out match may already have been charged.

LOGS HOLD COUNTS AND STATUS CODES ONLY: never the key, a name, a reply or an address that carries
them. Apollo takes the match's fields in the address, and httpx logs every address it calls, so
those httpx lines are dropped (_not_apollo).

The client only reads Apollo's answers into one plain shape. It does not decide what fills.

THE SEAMS for tests: TRANSPORT (an httpx.MockTransport standing in for Apollo), `sleep` and
`monotonic` (the clock), and reset_for_tests() (a restart).
"""
from __future__ import annotations

import logging
import re
import threading
import time
from typing import Any

import httpx

from . import apollo_stand_in, config

log = logging.getLogger("bd.apollo")

API_BASE = "https://api.apollo.io/api/v1"
RECORD_URL = "https://app.apollo.io/#/people/"
CALL_PAUSE_S = 0.5             # the fixed pause between two Apollo calls
BACKOFF_S = (2.0, 6.0)         # the waits before the first and second retry of a 429
_CONNECT_TIMEOUT_S = 5.0       # far inside the 10 minutes a Find email run is given
_READ_TIMEOUT_S = 20.0
NOT_ALLOWED_MESSAGE = "That is not an Apollo call this tool makes, so it was not sent."
NO_KEY_MESSAGE = "Apollo is not set up on this server."
STAND_IN_WITH_KEY_MESSAGE = "The stand-in Apollo does not run beside a real key, so nothing was sent."
RATE_LIMITED_MESSAGE = "Apollo is limiting requests right now."
UNREACHABLE_MESSAGE = "Apollo could not be reached."
REFUSED_MESSAGE = "Apollo did not answer that request."

TRANSPORT: Any = None
sleep = time.sleep
monotonic = time.monotonic


class ApolloError(RuntimeError):
    """A call that did not work. `status` is Apollo's status code (None when it never answered) and
    `code` its error code when it gave one. Neither the message nor these carry any of the reply."""

    def __init__(self, message: str, status: int | None = None, code: str = ""):
        super().__init__(message)
        self.message, self.status, self.code = message, status, code


class NotAllowed(ApolloError):
    def __init__(self):
        super().__init__(NOT_ALLOWED_MESSAGE)


def _not_apollo(record: logging.LogRecord) -> bool:
    """httpx logs "HTTP Request: POST <address>". Apollo's addresses carry names, so drop them."""
    return "api.apollo.io" not in record.getMessage()


logging.getLogger("httpx").addFilter(_not_apollo)


# ── the switch ───────────────────────────────────────────────────────────────────────────────────
def enabled() -> bool:
    """BD_APOLLO_ENABLED (default off) and a key or the stand-in (never both), with the Nightly search
    on (which itself needs its own switch, Find email's and BD's)."""
    from . import nightly_search   # here, not at the top: Find email will import this module
    return (bool(config.BD_APOLLO_ENABLED) and bool(config.BD_APOLLO_API_KEY) != bool(config.BD_APOLLO_STAND_IN)
            and nightly_search.enabled())


# ── the client ───────────────────────────────────────────────────────────────────────────────────
_ALLOWED = frozenset({("POST", "/people/match"), ("POST", "/usage_stats/credit_usage_stats")})
# The phone answer. The request id is a signed 64-bit number sent as text, so only digits pass,
# never anything that could add a segment or a query.
_ANSWER_PATH = re.compile(r"/webhook_result/-?[0-9]{1,20}")
_CODE_SHAPE = re.compile(r"[A-Z_.]{1,80}")

_CALL_LOCK = threading.Lock()
_LAST_CALL = {"at": float("-inf")}


def _is_allowed(method: str, path: str) -> bool:
    if (method, path) in _ALLOWED:
        return True
    return method == "GET" and _ANSWER_PATH.fullmatch(path) is not None


def _path_name(path: str) -> str:
    """The path as a log line may name it: without the request id Apollo sent."""
    return "/webhook_result/{id}" if path.startswith("/webhook_result/") else path


def _error_code(resp) -> str:
    try:
        code = resp.json()["error_details"]["code"]
    except Exception:  # noqa: BLE001 - no body, not JSON, or another shape
        return ""
    return code if isinstance(code, str) and _CODE_SHAPE.fullmatch(code) else ""


def request(method: str, path: str, params: dict | None = None) -> Any:
    """The one way a request reaches Apollo. Only an allowed call passes. Returns the decoded reply;
    raises ApolloError (or NotAllowed) with a plain message."""
    if not isinstance(path, str) or not _is_allowed(method, path):
        log.warning("apollo: refused a call that is not on the allow-list")
        raise NotAllowed()
    key, stand_in = config.BD_APOLLO_API_KEY, config.BD_APOLLO_STAND_IN
    if stand_in and key:
        log.warning("apollo: the stand-in is selected and a key is set, so nothing was sent")
        raise ApolloError(STAND_IN_WITH_KEY_MESSAGE)
    if not (stand_in or key):
        raise ApolloError(NO_KEY_MESSAGE)
    name = _path_name(path)
    with _CALL_LOCK:
        transport = TRANSPORT
        if stand_in:
            apollo_stand_in.SHARED.balance = stand_in
            transport = httpx.MockTransport(apollo_stand_in.SHARED.handle)
        tries_429 = 0
        while True:   # bounded: at most len(BACKOFF_S) retries, then it raises
            wait = _LAST_CALL["at"] + CALL_PAUSE_S - monotonic()
            if wait > 0:
                sleep(wait)
            try:
                with httpx.Client(timeout=httpx.Timeout(_READ_TIMEOUT_S, connect=_CONNECT_TIMEOUT_S),
                                  transport=transport) as http:
                    resp = http.request(method, API_BASE + path, params=params or None,
                                        headers={"x-api-key": key or "stand-in", "Accept": "application/json"})
            except Exception as exc:  # noqa: BLE001
                log.warning("apollo: %s %s unreachable (%s)", method, name, type(exc).__name__)
                raise ApolloError(UNREACHABLE_MESSAGE) from None
            finally:
                _LAST_CALL["at"] = monotonic()
            log.info("apollo: %s %s answered %d", method, name, resp.status_code)
            if resp.status_code == 429:
                if tries_429 >= len(BACKOFF_S):
                    raise ApolloError(RATE_LIMITED_MESSAGE, 429)
                sleep(BACKOFF_S[tries_429])
                tries_429 += 1
                continue
            if resp.status_code != 200:
                raise ApolloError(REFUSED_MESSAGE, resp.status_code, _error_code(resp))
            try:
                return resp.json()
            except ValueError:
                raise ApolloError(UNREACHABLE_MESSAGE, 200) from None


# ── what is sent ─────────────────────────────────────────────────────────────────────────────────
# Words in a name that are no part of it: titles before it, endings and credentials after it. Each is
# only dropped from its own end, so a first name such as "Md" stays. Compared without dots.
_NAME_TITLES = frozenset({"mr", "mrs", "ms", "miss", "dr"})
_NAME_ENDINGS = frozenset({"jr", "sr", "ii", "iii", "iv", "phd", "md", "pe", "esq", "cpa", "leed", "ap", "bd+c"})
# A nickname: in brackets, in double quotes, or one word in single quotes (never the apostrophe
# inside O'Neil). Straight and curly quotes both.
_NICKNAME = re.compile("\\([^)]*\\)|\"[^\"]*\"|\u201c[^\u201d]*\u201d|(?<!\\S)['\u2018][^\\s'\u2019]*['\u2019](?![^\\s,])")


def _bare(word: str) -> str:
    return word.replace(".", "").lower()


def _first_last(name: Any) -> tuple:
    """(first, last) as the person writes them: no nickname, no Dr. or Jr. or P.E., no middle
    initial. The last name is "" when there is only one word."""
    words = [w for w in re.split(r"[\s,]+", _NICKNAME.sub(" ", str(name or ""))) if w]
    while words and _bare(words[0]) in _NAME_TITLES:
        del words[0]
    while len(words) > 1 and _bare(words[-1]) in _NAME_ENDINGS:
        del words[-1]
    if not words:
        return "", ""
    rest = [w for w in words[1:-1] if len(w.strip(".")) > 1] + words[1:][-1:]
    return words[0], " ".join(rest)


def match_request(contact: Any, patterns: Any = (), phone: bool = False) -> dict:
    """The person match's parameters for one contact. `patterns` is find_email.company_patterns():
    the first one's domain is sent. `phone` asks for the mobile too, which arrives later and is
    polled for (no webhook)."""
    first, last = _first_last(contact.get("name"))
    company = " ".join(str(contact.get("company_name") or "").split())
    domain = next((p["domain"] for p in patterns if p.get("domain")), "")
    out = {k: v for k, v in (("first_name", first), ("last_name", last), ("organization_name", company),
                             ("domain", domain)) if v}
    out["reveal_personal_emails"] = False
    if phone:
        out["reveal_phone_number"] = True
        out["poll_only"] = True
    return out


# ── what comes back ──────────────────────────────────────────────────────────────────────────────
def _dict(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


def _list(v: Any) -> list:
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _word(v: Any) -> str:
    return v.strip() if isinstance(v, str) else ""


def _phones(rows: Any) -> list:
    """Apollo names these fields one way in a match (type, dnc_status) and another in a polled
    answer (type_cd, dnc_status_cd, confidence_cd). Any Do Not Call status but "not_found" (not on
    the list) counts as on it: the safe way to be wrong."""
    out = []
    for p in _list(rows):
        number = _word(p.get("sanitized_number")) or _word(p.get("raw_number"))
        if not number:
            continue
        dnc = _word(p.get("dnc_status_cd") or p.get("dnc_status")).lower()
        out.append({"number": number,
                    "type": _word(p.get("type_cd") or p.get("type")).lower(),
                    "do_not_call": dnc not in ("", "not_found"),
                    "confidence": _word(p.get("confidence_cd")).lower()})
    return out


def read_match(body: Any) -> dict:
    """One match reply in the shape the rest of the code uses. An empty person_id means Apollo
    matched nobody. request_id is set only while a phone is on its way."""
    body = _dict(body)
    person = _dict(body.get("person"))
    person_id = _word(person.get("id"))
    org = _dict(person.get("organization"))
    employer = _word(org.get("name")) or next(
        (_word(j.get("organization_name")) for j in _list(person.get("employment_history"))
         if j.get("current") is True), "")
    pending = _word(_dict(body.get("phone_enrichment")).get("status")).lower() == "pending"
    # request_id_str, not request_id: the number is too big for some readers to keep exactly.
    return {"person_id": person_id,
            "record_url": RECORD_URL + person_id if person_id else "",
            "confidence": _word(person.get("match_confidence")).lower(),
            "email": _word(person.get("email")).lower(),
            "email_status": _word(person.get("email_status")).lower(),
            "phones": _phones(_dict(person.get("contact")).get("phone_numbers")),
            "employer_name": employer,
            "employer_domain": _word(org.get("primary_domain")).lower(),
            "request_id": _word(body.get("request_id_str")) if pending else ""}


def match(params: dict) -> dict:
    """The person match (match_request's parameters) read by read_match."""
    return read_match(request("POST", "/people/match", params))


_PENDING_CODE = "WEBHOOK_RESULT.NOT_FOUND.RESULT_PENDING"
_FINISHED = ("success", "skipped", "failed")   # webhook_status once the answer is in
# No answer will ever come for these: stop asking.
_GONE_CODES = frozenset("WEBHOOK_RESULT." + c for c in (
    "NOT_FOUND.REQUEST_ID_UNKNOWN", "NOT_FOUND.REQUEST_ID_ROUNDED", "NOT_FOUND.REQUEST_ID_EXPIRED",
    "VALIDATION.REQUEST_ID_INVALID"))


def phone_answer(request_id: str) -> dict:
    """Ask for a phone that was on its way: {"pending": True, "phones": []} while it still is, else
    {"pending": False, "phones": [...]} (none when Apollo has none or has dropped the request).
    A reply that does not say it is finished counts as pending, so a phone already paid for is
    never written off; the caller's give-up time ends the wait."""
    try:
        body = _dict(request("GET", "/webhook_result/%s" % request_id))
    except ApolloError as e:
        if e.code == _PENDING_CODE:
            return {"pending": True, "phones": []}
        if e.code in _GONE_CODES:
            return {"pending": False, "phones": []}
        raise
    if body.get("webhook_status") not in _FINISHED:
        return {"pending": True, "phones": []}
    people = _list(_dict(body.get("webhook_result")).get("people"))
    return {"pending": False, "phones": [ph for p in people for ph in _phones(p.get("phone_numbers"))]}


def credit_usage() -> dict:
    """The team's credit balance (a free call): {"limit", "used", "left", "renews_on"}. A number
    Apollo did not give is None, never 0."""
    body = _dict(request("POST", "/usage_stats/credit_usage_stats"))
    lead = _dict(_dict(body.get("credit_usage_stats")).get("lead_credit"))

    def count(key):
        v = lead.get(key)
        return v if isinstance(v, int) and not isinstance(v, bool) else None

    return {"limit": count("limit"), "used": count("consumed"), "left": count("left_over"),
            "renews_on": _word(_dict(body.get("current_credit_cycle")).get("end_date")) or None}


def reset_for_tests() -> None:
    """Forget everything held in memory, as a restart does."""
    _LAST_CALL["at"] = float("-inf")
    apollo_stand_in.SHARED.reset()
