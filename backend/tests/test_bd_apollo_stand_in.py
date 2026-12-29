"""bd/apollo_stand_in.py (#1147, spec #1144): the canned Apollo staging runs against.

Driven through the client's public functions, as test_bd_apollo.py does. The claims that cost
something when they are wrong:

  * THE STAND-IN NEVER OPENS A NETWORK CONNECTION.
  * IT REFUSES TO RUN WHEN A REAL KEY IS SET, and prod's compose file cannot select it.

Later tickets' tests can use the same StandIn as their fake Apollo
(`httpx.MockTransport(apollo_stand_in.StandIn().handle)`), so tests and staging agree.
PUBLIC REPO: every person, company and number here is made up.
"""
from __future__ import annotations

import pathlib
import socket

import httpx
import pytest

from bd import apollo, apollo_stand_in, config

REPO = pathlib.Path(__file__).resolve().parents[2]


@pytest.fixture
def stand_in(monkeypatch):
    """Selected the way staging selects it: the setting, no key. Any connection fails the test."""
    opened = []

    def refuse(*a, **k):
        opened.append(a)
        raise AssertionError("the stand-in opened a network connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)
    monkeypatch.setattr(config, "BD_APOLLO_STAND_IN", "plenty")
    monkeypatch.setattr(config, "BD_APOLLO_API_KEY", "")
    monkeypatch.setenv("BD_TODAY", "2026-12-30")
    monkeypatch.setattr(apollo, "TRANSPORT", None)
    monkeypatch.setattr(apollo, "sleep", lambda s: None)
    apollo.reset_for_tests()
    yield monkeypatch
    apollo.reset_for_tests()
    assert opened == []


def look_up(last, phone=False, company="Example Builders", domain=""):
    contact = {"name": "Dana " + last, "company_name": company}
    patterns = [{"domain": domain}] if domain else []
    return apollo.match(apollo.match_request(contact, patterns, phone=phone))


def polls(request_id):
    return [apollo.phone_answer(request_id) for _ in range(3)]


# ── the canned people ────────────────────────────────────────────────────────────────────────────
def test_a_verified_email_at_the_same_company(stand_in):
    got = look_up("Verified", domain="examplebuilders.test")
    assert (got["email"], got["email_status"]) == ("dana.verified@examplebuilders.test", "verified")
    assert (got["employer_name"], got["confidence"]) == ("Example Builders", "high")
    assert got["person_id"].startswith("standin-") and got["record_url"].endswith(got["person_id"])
    assert got["phones"] == [] and got["request_id"] == ""


def test_with_no_domain_sent_the_email_is_on_a_reserved_domain(stand_in):
    assert look_up("Verified")["email"] == "dana.verified@examplebuilders.example.com"


@pytest.mark.parametrize("last, status", [("Guessed", "guessed"), ("Unavailable", "unavailable")])
def test_a_guessed_and_an_unavailable_email(stand_in, last, status):
    assert look_up(last)["email_status"] == status


def test_a_mobile_arrives_after_two_polls(stand_in):
    got = look_up("Mobile", phone=True)
    assert got["email_status"] == "verified" and got["phones"] == [] and got["request_id"].isdigit()
    first, second, third = polls(got["request_id"])
    assert first == second == {"pending": True, "phones": []}
    (ph,) = third["phones"]
    assert third["pending"] is False and ph["type"] == "mobile" and not ph["do_not_call"]
    assert ph["number"].startswith("+181655501") and ph["confidence"] == "high"


def test_an_email_lookup_asks_for_no_phone_and_gets_none(stand_in):
    for last in ("Mobile", "Mainline", "Donotcall"):
        got = look_up(last)
        assert got["phones"] == [] and got["request_id"] == "", last


def test_a_company_line(stand_in):
    (ph,) = look_up("Mainline", phone=True)["phones"]
    assert ph["type"] == "work_hq" and not ph["do_not_call"]


def test_a_do_not_call_mobile(stand_in):
    got = polls(look_up("Donotcall", phone=True)["request_id"])[-1]
    assert [(p["type"], p["do_not_call"]) for p in got["phones"]] == [("mobile", True)]


def test_a_moved_person(stand_in):
    got = look_up("Moved", phone=True, domain="examplebuilders.test")
    assert got["employer_name"] == "Northwind Example Co" and got["employer_domain"] == "northwind.example.com"
    assert got["email"] == "dana.moved@northwind.example.com"
    assert polls(got["request_id"])[-1]["phones"]


def test_a_low_confidence_match(stand_in):
    got = look_up("Unsure", phone=True)
    assert got["confidence"] == "low"
    assert [p["confidence"] for p in polls(got["request_id"])[-1]["phones"]] == ["low"]


@pytest.mark.parametrize("last", ["Nobody", "Anyoneelse"])
def test_no_match_which_is_also_the_answer_for_any_other_name(stand_in, last):
    got = look_up(last, phone=True)
    assert got["person_id"] == "" and got["phones"] == [] and got["request_id"] == ""


def test_a_match_with_nothing_in_it(stand_in):
    got = look_up("Blank", phone=True)
    assert got["person_id"] and got["email"] == got["employer_name"] == got["request_id"] == ""
    assert got["phones"] == []


def test_out_of_credits(stand_in):
    with pytest.raises(apollo.ApolloError) as e:
        look_up("Nocredits")
    assert e.value.status == 402


def test_a_rate_limit(stand_in):
    with pytest.raises(apollo.ApolloError) as e:
        look_up("Busy")
    assert e.value.status == 429


def test_two_people_get_different_numbers_and_the_same_one_keeps_theirs(stand_in):
    def number(company):
        return look_up("Mainline", phone=True, company=company)["phones"][0]["number"]

    assert number("Example Builders") == number("Example Builders") != number("Sample Works")


def test_a_poll_for_a_request_it_never_made_is_final(stand_in):
    assert apollo.phone_answer("9999999990") == {"pending": False, "phones": []}


# ── the balance ──────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("word, left", [("plenty", 180), ("under50", 40), ("empty", 0), ("made-up", 180)])
def test_the_credit_usage_answers(stand_in, word, left):
    stand_in.setattr(config, "BD_APOLLO_STAND_IN", word)
    got = apollo.credit_usage()
    assert (got["limit"], got["left"], got["renews_on"]) == (200, left, "2027-01-09")


def test_an_empty_balance_refuses_a_match_too(stand_in):
    stand_in.setattr(config, "BD_APOLLO_STAND_IN", "empty")
    with pytest.raises(apollo.ApolloError) as e:
        look_up("Verified")
    assert e.value.status == 402


def test_the_balance_check_can_be_forbidden(stand_in):
    stand_in.setattr(config, "BD_APOLLO_STAND_IN", "forbidden")
    with pytest.raises(apollo.ApolloError) as e:
        apollo.credit_usage()
    assert e.value.status == 403
    assert look_up("Verified")["email"]


# ── how it is selected ───────────────────────────────────────────────────────────────────────────
def test_with_a_real_key_set_it_refuses_and_nothing_is_sent(stand_in):
    sent = []
    stand_in.setattr(apollo, "TRANSPORT", httpx.MockTransport(lambda r: sent.append(r) or httpx.Response(200)))
    stand_in.setattr(apollo_stand_in.SHARED, "handle", lambda r: sent.append(r) or httpx.Response(200))
    stand_in.setattr(config, "BD_APOLLO_API_KEY", "made-up-apollo-key-771")
    for call in (apollo.credit_usage, lambda: look_up("Verified")):
        with pytest.raises(apollo.ApolloError) as e:
            call()
        assert e.value.message == apollo.STAND_IN_WITH_KEY_MESSAGE
    assert sent == []


@pytest.mark.parametrize("word, key, on", [("plenty", "", True), ("plenty", "made-up-key", False),
                                           ("", "", False), ("", "made-up-key", True)])
def test_the_stand_in_counts_as_the_key_and_never_beside_one(monkeypatch, word, key, on):
    for name in ("BD_APOLLO_ENABLED", "BD_FIND_EMAIL_ENABLED", "BD_NIGHTLY_SEARCH_ENABLED", "BD_ENABLED"):
        monkeypatch.setattr(config, name, True)
    monkeypatch.setattr(config, "BD_APOLLO_STAND_IN", word)
    monkeypatch.setattr(config, "BD_APOLLO_API_KEY", key)
    assert apollo.enabled() is on


@pytest.mark.parametrize("value, want", [(None, ""), ("", ""), ("off", ""), ("0", ""), ("FALSE", ""), ("no", ""),
                                         (" Under50 ", "under50"), ("on", "on")])
def test_the_setting_is_read_as_off_or_a_word(monkeypatch, value, want):
    if value is None:
        monkeypatch.delenv("BD_APOLLO_STAND_IN", raising=False)
    else:
        monkeypatch.setenv("BD_APOLLO_STAND_IN", value)
    config.reload()
    try:
        assert config.BD_APOLLO_STAND_IN == want
    finally:
        monkeypatch.undo()
        config.reload()


def _text(name):
    return (REPO / name).read_text(encoding="utf-8").replace("\r\n", "\n")


def test_prod_cannot_select_it():
    """A literal in `environment:` wins over the env file, so nothing in prod's .env can turn it on."""
    text = _text("docker-compose.yml")
    assert "- BD_APOLLO_STAND_IN=off\n" in text and text.count("BD_APOLLO_STAND_IN") == 1


def test_staging_selects_it_with_no_key_and_only_the_listed_owners():
    text = _text("docker-compose.staging.yml")
    assert "- BD_APOLLO_STAND_IN=${BD_APOLLO_STAND_IN:-plenty}\n" in text
    assert "- BD_APOLLO_API_KEY=\n" in text
    assert "- BD_NIGHTLY_SEARCH_OWNERS=${BD_NIGHTLY_SEARCH_OWNERS:-}\n" in text
