"""The Apollo lookup in the Nightly search (#1148, spec #1144; GLOSSARY.md "Apollo lookup", "Credit week") at
the worker seam: the real nightly look and Find email's worker on a real Postgres, Apollo answered by the
stand-in (bd/apollo_stand_in.py) behind an httpx.MockTransport, Claude by FakeClaude, the clock set.

The stand-in answers by the contact's LAST NAME, so each test renames a fixture contact ("Marisa Verified").
The fixture seed's This Week rows are on Mon 2026-11-02: 301 Hal 30, 302 Dana 21, 303 Priya 25 (Avery's),
304 Rory 22, 305 Sam 28 (Blair's). Thu 2026-11-05 is in the credit week of Sat 10-31, whose list is that one.
Everything is made up.
"""
from __future__ import annotations

import datetime as dt

import httpx
import pytest

from bd import apollo, apollo_search, apollo_stand_in, config as bd_config, db, find_email, nightly_search
from test_bd_find_email import FakeClaude
from test_bd_nightly_search import (  # noqa: F401  the fixtures
    DANA, HAL, NOTHING, PRIYA, RORY, SAM, at, auto_runs, blank, contact_row, details, finish, night, page_email,
    queue)

GONE = 402


class Apollo:
    """The stand-in behind the transport, remembering what was asked; `fail` answers every match with it."""

    def __init__(self):
        self.stand_in = apollo_stand_in.StandIn()
        self.matches, self.fail = [], None

    def handle(self, request):
        if request.url.path.endswith("/people/match"):
            self.matches.append(dict(request.url.params))
            if isinstance(self.fail, Exception):
                raise self.fail
            if self.fail:
                return httpx.Response(self.fail, json={})
        return self.stand_in.handle(request)


@pytest.fixture
def fake(night, monkeypatch):
    f = Apollo()
    monkeypatch.setattr(bd_config, "BD_APOLLO_ENABLED", True)
    monkeypatch.setattr(bd_config, "BD_APOLLO_API_KEY", "made-up-apollo-key-148")
    monkeypatch.setattr(bd_config, "BD_APOLLO_STAND_IN", "")
    monkeypatch.setattr(apollo, "TRANSPORT", httpx.MockTransport(f.handle))
    monkeypatch.setattr(apollo, "sleep", lambda s: None)
    apollo.reset_for_tests()
    yield f
    apollo.reset_for_tests()


def name(bd_db, cid, last, phone=True):
    """Give the contact the stand-in's last name and take their email off (and their phone, phone=False)."""
    bd_db.execute("update bd.contacts set name = split_part(name, ' ', 1) || ' ' || %s, email = null where id = %s",
                  (last, cid))
    if not phone:
        blank(bd_db, "phone", cid)


def lookups(bd_db):
    return bd_db.execute("select * from bd.apollo_lookups order by id").fetchall()


def apollo_details(bd_db, cid):
    return bd_db.execute("select * from bd.found_details where contact_id = %s and provider = 'apollo' order by id",
                         (cid,)).fetchall()


def searched_before(bd_db, cid, when="2026-11-01 07:00:00+00"):
    """A finished automatic search that found nothing: both fields are inside Claude's 90-day wait."""
    bd_db.execute("insert into bd.find_runs (contact_id, automatic, created_at, state, started_at, finished_at,"
                  " wanted) values (%s, true, %s, 'done', %s, %s, array['email', 'phone'])", (cid, when, when, when))


def one_search(clock, claude):
    made = queue(clock)
    assert made is not None
    finish(claude)
    return made["contact_id"]


@pytest.mark.parametrize("day, list_monday", [
    ("2026-10-31", "2026-11-02"),       # Saturday opens the week
    ("2026-11-02", "2026-11-02"),
    ("2026-11-06", "2026-11-02"),       # Friday closes it
    ("2026-11-07", "2026-11-09"),       # the next Saturday: the new list
    ("2026-11-08", "2026-11-09"),
])
def test_the_credit_week_runs_saturday_to_friday_and_belongs_to_the_list_two_days_on(day, list_monday):
    assert apollo_search.list_week(dt.date.fromisoformat(day)).isoformat() == list_monday


def test_apollo_is_asked_first_fills_the_email_and_claude_is_not_asked(fake, night, bd_db):
    name(bd_db, DANA, "Verified")
    claude = FakeClaude(NOTHING)
    assert one_search(night, claude) == DANA
    value = contact_row(bd_db, DANA)["email"]
    assert value.startswith("dana.verified@") and claude.calls == []
    [d] = apollo_details(bd_db, DANA)
    assert (d["value"], d["status"], d["found"], d["email_status"]) == (value, "filled", True, "verified")
    assert d["source_url"] == apollo.RECORD_URL + d["apollo_person_id"]
    [run] = auto_runs(bd_db, DANA)
    assert run["apollo_queued"] and run["wanted"] == [] and run["state"] == "done"
    [row] = lookups(bd_db)
    assert (row["lookup_group"], row["asked"], row["came_back"], row["credits_charged"], row["night"]) == (
        "this_week", ["email"], ["verified_email"], 1, dt.date(2026, 11, 5))
    assert row["email_detail_id"] == d["id"] and row["apollo_person_id"] == d["apollo_person_id"]
    [event] = bd_db.execute("select * from bd.events where contact_id = %s and kind = 'email_search_filled'",
                            (DANA,)).fetchall()
    assert event["actor_id"] is None and event["data"]["provider"] == "apollo"


def test_claude_is_asked_only_for_what_apollo_left_and_the_email_wait_does_not_start(fake, night, bd_db):
    name(bd_db, DANA, "Verified", phone=False)
    claude = FakeClaude(NOTHING)
    one_search(night, claude)
    [call] = claude.calls
    assert "Missing: phone number\n" in call["input"]
    [run] = auto_runs(bd_db, DANA)
    assert run["wanted"] == ["phone"]
    assert "reveal_phone_number" not in fake.matches[0]


def test_a_person_inside_claudes_wait_still_gets_apollo_and_claude_is_not_asked(fake, night, bd_db):
    name(bd_db, DANA, "Nobody", phone=False)
    searched_before(bd_db, DANA)
    claude = FakeClaude(NOTHING)
    assert one_search(night, claude) == DANA
    assert claude.calls == [] and auto_runs(bd_db, DANA)[-1]["wanted"] == []
    [row] = lookups(bd_db)
    assert (row["came_back"], row["credits_charged"]) == (["nothing_found"], 0)


def test_apollos_run_does_not_count_in_the_nights_ten(fake, night, bd_db, monkeypatch):
    name(bd_db, DANA, "Verified")
    blank(bd_db, "email", 23)                                    # not on a list: the Nightly search's own
    monkeypatch.setattr(nightly_search, "PER_NIGHT", 1)
    claude = FakeClaude(NOTHING)
    assert [one_search(night, claude), one_search(night, claude)] == [DANA, 23]
    assert [r["apollo_queued"] for r in auto_runs(bd_db)] == [True, False]
    assert queue(night) is None


def test_rows_are_taken_in_this_week_order_one_lookup_each(fake, night, bd_db):
    for cid in (SAM, PRIYA, DANA, HAL):
        name(bd_db, cid, "Nobody")
    claude = FakeClaude(NOTHING)
    looked = [one_search(night, claude) for _ in range(4)]
    assert looked == [HAL, DANA, PRIYA, SAM]                     # Avery's rows 301, 302, 303, then Blair's
    assert [r["contact_id"] for r in lookups(bd_db)] == looked
    assert queue(night) is None


def test_apollo_keeps_to_the_owners_the_search_may_touch(fake, night, bd_db, monkeypatch):
    name(bd_db, DANA, "Verified")
    name(bd_db, RORY, "Verified")
    monkeypatch.setattr(bd_config, "BD_NIGHTLY_SEARCH_OWNERS", "blair.fenn@example.com")
    assert one_search(night, FakeClaude(NOTHING)) == RORY
    assert queue(night) is None


def test_a_guess_stays_in_the_box_and_never_fills_and_claude_still_looks(fake, night, bd_db):
    name(bd_db, DANA, "Guessed")
    claude = FakeClaude(NOTHING)
    one_search(night, claude)
    assert contact_row(bd_db, DANA)["email"] is None
    [d] = apollo_details(bd_db, DANA)
    assert (d["status"], d["found"], d["email_status"]) == ("shown", False, "guessed")
    assert "Missing: email address\n" in claude.calls[0]["input"]
    assert auto_runs(bd_db, DANA)[-1]["wanted"] == ["email"]
    assert lookups(bd_db)[0]["came_back"] == ["guessed_email"]


def test_a_guess_claude_then_finds_on_a_page_fills_as_claudes(fake, night, bd_db):
    name(bd_db, DANA, "Guessed")
    bd_db.execute("update bd.contacts set email = null where company_id = (select company_id from bd.contacts"
                  " where id = %s)", (DANA,))
    value = "dana.guessed@prairieridgebuildersllc.example.com"
    one_search(night, FakeClaude({"results": [page_email(value)]}))
    assert contact_row(bd_db, DANA)["email"] == value
    assert details(bd_db, DANA) == [("email", value, "filled")] and apollo_details(bd_db, DANA) == []


@pytest.mark.parametrize("last", ["Unavailable", "Blank"])
def test_any_other_email_status_is_dropped(fake, night, bd_db, last):
    name(bd_db, DANA, last)
    one_search(night, FakeClaude(NOTHING))
    assert details(bd_db, DANA) == [] and contact_row(bd_db, DANA)["email"] is None
    assert (lookups(bd_db)[0]["came_back"], lookups(bd_db)[0]["credits_charged"]) == (["nothing_found"], 1)


def test_a_person_apollo_puts_at_another_company_is_never_filled_or_offered(fake, night, bd_db):
    name(bd_db, DANA, "Moved")
    bd_db.execute("update bd.contacts set email = null where company_id = (select company_id from bd.contacts"
                  " where id = %s)", (DANA,))
    claude = FakeClaude(NOTHING)
    one_search(night, claude)
    assert contact_row(bd_db, DANA)["email"] is None and len(claude.calls) == 1
    [d] = apollo_details(bd_db, DANA)
    assert d["moved"] and d["status"] == "shown" and d["employer_name"] == apollo_stand_in.MOVED_TO
    assert lookups(bd_db)[0]["came_back"] == ["may_have_moved"]
    with db.connect() as conn:
        state = find_email.state(conn, DANA)
    assert state["details"] == [] and state["results_waiting_email"] is False


@pytest.mark.parametrize("domain, employer, employer_domain, ours", [
    ([], "Acme Builders of Kansas City", "", True),
    ([], "ACME Builders, LLC", "", True),
    ([], "", "", True),
    ([], "Northwind Example Co", "", False),
    ([], "Acme Build", "", False),                              # part of a word is not the company
    ([], "Me Builders", "", False),                             # nor across the words run together
    ([], "AcmeBuilders", "", True),
    (["acme.example.com"], "Acme Holdings", "acme.example.com", True),
    (["acme.example.com"], "Acme Builders", "northwind.example.com", False),
])
def test_the_same_company_by_domain_else_by_name(domain, employer, employer_domain, ours):
    patterns = [{"domain": d} for d in domain]
    assert apollo_search.same_company("Acme Builders Inc", patterns,
                                      {"employer_name": employer, "employer_domain": employer_domain}) is ours


def test_a_generic_address_from_apollo_is_passed_over(fake, night, bd_db, monkeypatch):
    name(bd_db, DANA, "Verified")
    real = apollo.match
    monkeypatch.setattr(apollo, "match", lambda params: dict(real(params), email="info@prairie.example.com"))
    one_search(night, FakeClaude(NOTHING))
    assert contact_row(bd_db, DANA)["email"] is None
    assert details(bd_db, DANA) == [("email", "info@prairie.example.com", "shown")]


def test_a_value_marked_not_them_never_comes_back(fake, night, bd_db):
    name(bd_db, DANA, "Verified")
    bd_db.execute("update bd.contacts set email = null where company_id = (select company_id from bd.contacts"
                  " where id = %s)", (DANA,))
    value = "dana.verified@prairieridgebuildersllc.example.com"
    bd_db.execute("insert into bd.find_runs (contact_id, state, started_at, finished_at)"
                  " values (%s, 'done', bd.bd_now(), bd.bd_now())", (DANA,))
    bd_db.execute("insert into bd.found_details (contact_id, run_id, kind, value, found, reason, status)"
                  " select %s, max(id), 'email', %s, false, '', 'not_them' from bd.find_runs", (DANA, value))
    one_search(night, FakeClaude(NOTHING))
    assert contact_row(bd_db, DANA)["email"] is None
    assert details(bd_db, DANA) == [("email", value, "not_them")]


def test_a_value_typed_while_apollo_answers_is_never_replaced(fake, night, bd_db, monkeypatch):
    name(bd_db, DANA, "Verified")
    real = apollo.match

    def typed_meanwhile(params):
        bd_db.execute("update bd.contacts set email = 'typed@example.com' where id = %s", (DANA,))
        return real(params)

    monkeypatch.setattr(apollo, "match", typed_meanwhile)
    claude = FakeClaude(NOTHING)
    one_search(night, claude)
    assert contact_row(bd_db, DANA)["email"] == "typed@example.com" and claude.calls == []


@pytest.mark.parametrize("fail", [httpx.ReadTimeout("slow"), 500, 429, GONE], ids=["slow", "error", "busy", "gone"])
def test_an_apollo_failure_skips_apollo_that_night_and_claude_carries_on(fake, night, bd_db, fail):
    name(bd_db, DANA, "Verified")
    fake.fail = fail
    claude = FakeClaude(NOTHING)
    assert one_search(night, claude) == DANA
    assert "Missing: email address\n" in claude.calls[0]["input"]
    [run] = auto_runs(bd_db, DANA)
    assert run["state"] == "done" and run["wanted"] == ["email"]
    assert lookups(bd_db) == [] and queue(night) is None


def test_failed_apollo_runs_count_in_the_nights_ten(fake, night, bd_db, monkeypatch):
    for cid in (HAL, DANA, PRIYA):
        name(bd_db, cid, "Verified")
    blank(bd_db, "email", 23)
    fake.fail = 500                                              # a bad key or an outage
    monkeypatch.setattr(nightly_search, "PER_NIGHT", 2)
    claude = FakeClaude(NOTHING)
    assert [one_search(night, claude), one_search(night, claude)] == [HAL, DANA]
    assert queue(night) is None and len(claude.calls) == 2


@pytest.mark.parametrize("found", [True, False], ids=["on-a-page", "a-guess"])
def test_an_email_claude_offered_before_fills_once_apollo_verifies_it(fake, night, bd_db, found):
    name(bd_db, DANA, "Verified")
    value = "dana.verified@prairieridgebuildersllc.example.com"
    bd_db.execute("update bd.contacts set email = null where company_id = (select company_id from bd.contacts"
                  " where id = %s)", (DANA,))
    bd_db.execute("insert into bd.find_runs (contact_id, state, started_at, finished_at)"
                  " values (%s, 'done', bd.bd_now(), bd.bd_now())", (DANA,))
    bd_db.execute("insert into bd.found_details (contact_id, run_id, kind, value, source_url, found, reason)"
                  " select %s, max(id), 'email', %s, %s, %s, '' from bd.find_runs",
                  (DANA, value, "https://prairieridge.example.com/team" if found else None, found))
    one_search(night, FakeClaude(NOTHING))
    assert contact_row(bd_db, DANA)["email"] == value
    assert details(bd_db, DANA) == [("email", value, "filled")]
    [d] = bd_db.execute("select * from bd.found_details where contact_id = %s", (DANA,)).fetchall()
    assert (d["provider"], d["found"]) == ("claude" if found else "apollo", True)   # a page's word is kept
    assert lookups(bd_db)[0]["email_detail_id"] == d["id"]


def test_a_guess_both_apollo_and_claude_make_fills_as_claudes(fake, night, bd_db):
    name(bd_db, DANA, "Guessed")
    bd_db.execute("update bd.contacts set email = null where company_id = (select company_id from bd.contacts"
                  " where id = %s)", (DANA,))
    value = "dana.guessed@prairieridgebuildersllc.example.com"
    guess = dict(page_email(value), found=False, source_url="")
    one_search(night, FakeClaude({"results": [guess]}))
    assert contact_row(bd_db, DANA)["email"] == value
    assert details(bd_db, DANA) == [("email", value, "filled")] and apollo_details(bd_db, DANA) == []


def test_apollos_email_is_kept_when_claude_then_fails(fake, night, bd_db):
    name(bd_db, DANA, "Verified", phone=False)
    one_search(night, FakeClaude(RuntimeError("no")))
    assert contact_row(bd_db, DANA)["email"].startswith("dana.verified@")
    [run] = auto_runs(bd_db, DANA)
    assert run["state"] == "failed" and run["wanted"] == ["phone"]


def test_switched_off_apollo_does_nothing(fake, night, bd_db, monkeypatch):
    monkeypatch.setattr(bd_config, "BD_APOLLO_ENABLED", False)
    name(bd_db, DANA, "Verified")
    claude = FakeClaude(NOTHING)
    one_search(night, claude)
    assert fake.matches == [] and lookups(bd_db) == [] and len(claude.calls) == 1
    assert [r["apollo_queued"] for r in auto_runs(bd_db)] == [False]
