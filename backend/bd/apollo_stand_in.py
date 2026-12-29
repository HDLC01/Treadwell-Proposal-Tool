"""A stand-in Apollo (#1147, spec #1144): canned answers, so staging can run every Apollo path without
a real credit being spent. It never opens a connection: bd/apollo.py hands it each request through an
httpx.MockTransport instead of the network. Tests use the same StandIn, so tests and staging agree.

SELECTED BY BD_APOLLO_STAND_IN (bd/config.py), which only staging's compose file turns on; prod's
forces it off. apollo.py refuses to run when it is selected and a real key is set too. The setting's
word is the balance the credit usage call answers with: plenty, under50, empty (0 left, and every
match is refused) or forbidden. Any other word reads as plenty.

WHO GETS WHAT is keyed on the contact's LAST NAME, so a staging check is a fixture contact with that
name ("Dana Mobile") at any company:

    Verified      a verified work email
    Guessed       a guessed email
    Unavailable   an email Apollo calls unavailable
    Mobile        a verified email, and a mobile that arrives after two polls
    Mainline      a verified email, and the company line
    Donotcall     a verified email, and a mobile on the Do Not Call list
    Moved         now at Northwind Example Co, with the email and mobile there
    Unsure        a low-confidence match with an email and a mobile
    Blank         a match with nothing in it
    Nocredits     out of credits
    Busy          rate limited
    Nobody        no match, as is every name not listed here

Phones are only given when the lookup asks for one. Every number is in the range kept for fiction
(816-555-01xx), and emails are on the domain that was sent, else under example.com.
"""
from __future__ import annotations

import re
import zlib

import httpx

from . import bizdate

MOVED_TO, MOVED_DOMAIN = "Northwind Example Co", "northwind.example.com"
_LEFT = {"plenty": 180, "under50": 40, "empty": 0}
_MATCHED = ("verified", "guessed", "unavailable", "mobile", "mainline", "donotcall", "moved", "unsure",
            "blank")
# A mobile on its way: the request id's last digit says whose kind it is, so a restart loses nothing
# but the count of polls.
_LATE = {"mobile": 1, "donotcall": 2, "moved": 3, "unsure": 4}
_PENDING_POLLS = 2


def _slug(text: str, sep: str = "") -> str:
    return re.sub(r"[^a-z0-9]+", sep, text.lower()).strip(sep)


def _number(seed: int) -> str:
    return "+181655501%02d" % (seed % 100)


def _error(status: int, code: str) -> httpx.Response:
    return httpx.Response(status, json={"error_details": {"code": code}})


class StandIn:
    def __init__(self):
        self.balance = "plenty"
        self.polls: dict = {}     # request id -> how often it has been asked for

    def reset(self) -> None:
        self.polls.clear()

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v1")
        if path == "/people/match":
            return self._match(request.url.params)
        if path == "/usage_stats/credit_usage_stats":
            return self._usage()
        if path.startswith("/webhook_result/"):
            return self._answer(path.rsplit("/", 1)[1])
        return _error(404, "")

    def _usage(self) -> httpx.Response:
        if self.balance == "forbidden":
            return httpx.Response(403, json={"error": "Need Master API Key"})
        left = _LEFT.get(self.balance, _LEFT["plenty"])
        return httpx.Response(200, json={
            "credit_usage_stats": {"lead_credit": {"limit": 200, "consumed": 200 - left, "left_over": left}},
            "current_credit_cycle": {"end_date": bizdate.add_days(bizdate.today_central(), 10).isoformat()}})

    def _match(self, params) -> httpx.Response:
        first, last = params.get("first_name", ""), params.get("last_name", "")
        company = params.get("organization_name", "")
        kind = last.lower()
        if kind == "busy":
            return _error(429, "")
        if kind == "nocredits" or self.balance == "empty":
            return _error(402, "")
        if kind not in _MATCHED:
            return httpx.Response(200, json={"person": None})
        seed = zlib.crc32(("%s|%s|%s" % (first, last, company)).lower().encode("utf-8"))
        person = {"id": "standin-%08x" % seed, "match_confidence": "low" if kind == "unsure" else "high"}
        if kind == "blank":
            return httpx.Response(200, json={"person": person})
        domain = params.get("domain") or (_slug(company) or "nowhere") + ".example.com"
        if kind == "moved":
            company, domain = MOVED_TO, MOVED_DOMAIN
        person["organization"] = {"name": company, "primary_domain": domain}
        person["email"] = "%s@%s" % (".".join(p for p in (_slug(first, "-"), _slug(last, "-")) if p), domain)
        person["email_status"] = kind if kind in ("guessed", "unavailable") else "verified"
        body = {"person": person}
        if params.get("reveal_phone_number") == "true":
            if kind == "mainline":
                person["contact"] = {"phone_numbers": [
                    {"sanitized_number": _number(seed), "type": "work_hq", "dnc_status": None}]}
            elif kind in _LATE:
                request_id = str(seed * 10 + _LATE[kind])
                self.polls.pop(request_id, None)      # a new lookup waits from the start
                body["request_id_str"] = request_id
                body["phone_enrichment"] = {"status": "pending"}
        return httpx.Response(200, json=body)

    def _answer(self, request_id: str) -> httpx.Response:
        seed, digit = divmod(int(request_id), 10)
        kind = next((k for k, d in _LATE.items() if d == digit), None)
        if kind is None or seed > 0xFFFFFFFF:
            return _error(404, "WEBHOOK_RESULT.NOT_FOUND.REQUEST_ID_UNKNOWN")
        asked = self.polls[request_id] = self.polls.get(request_id, 0) + 1
        if asked <= _PENDING_POLLS:
            return _error(404, "WEBHOOK_RESULT.NOT_FOUND.RESULT_PENDING")
        phone = {"sanitized_number": _number(seed), "type_cd": "mobile",
                 "dnc_status_cd": "found" if kind == "donotcall" else "not_found",
                 "confidence_cd": "low" if kind == "unsure" else "high"}
        return httpx.Response(200, json={"webhook_status": "success",
                                         "webhook_result": {"people": [{"phone_numbers": [phone]}]}})


SHARED = StandIn()      # the one staging's server answers from
