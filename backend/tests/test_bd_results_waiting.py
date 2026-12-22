"""Results waiting (#1104, spec #1102 S1; GLOSSARY.md "Results waiting") at the HTTP seam: the real app, a real
Postgres, Claude faked at the runner (test_bd_find_email.py's FakeClaude, never called here).

A contact's email (or phone) is "results waiting" when the field is empty and the contact has at least one
Found detail of that kind still shown: not used, not Not them, not filled. It is worked out from found details
on every read, never stored on the contact, like the Unconfirmed state, and served per field as
`results_waiting_email` / `results_waiting_phone` on all four contact shapes (Contact, ContactCompact,
AccountPerson, WeekRowPerson) and in the search state the results box reads (GET .../find-email).

Each test writes what the Nightly search leaves behind straight into the database, as the Unconfirmed values
tests do: an automatic search run that finished, and Found details on it.

The fixture seed (bd/ops/fixture_seed.py), Wed 2026-11-04. Avery Quill (1, salesperson), Casey Moret (3,
assistant), Devon Hale (4, manager), Emery Stoll (5, admin).
    21 Dana Whitlow (Avery's), Prairie Ridge Builders LLC (10), on Avery's This Week (task 302)
    23 Marisa Cole (Avery's), Cottonwood & Sons Paving (12)
Everything is made up: example.com addresses, 555-01xx phones.
"""
from __future__ import annotations

import pytest

from test_bd_find_email import AVERY, CASEY, DEVON, EMERY, ok  # noqa: F401
from test_bd_unconfirmed_values import filled, find_on, remove_url, seeded  # noqa: F401

DANA, MARISA = 21, 23
TEAM_PAGE = "https://prairieridgebuilders.example.com/about/team"
EMAIL_A = "dana.whitlow@prairieridgebuilders.example.com"
EMAIL_B = "dwhitlow@prairieridgebuilders.example.com"
INFO = "info@prairieridgebuilders.example.com"
PHONE_A = "+19135550142"
PHONE_B = "+19135550143"


def found(bd_db, cid, kind, value, status="shown", found_on_page=True):
    """One Found detail on the contact's automatic search (made once per contact, as the Nightly search
    leaves it). Returns the detail id."""
    run = bd_db.execute("select id from bd.find_runs where contact_id = %s and automatic and state = 'done'",
                        (cid,)).fetchone()
    rid = run["id"] if run else bd_db.execute(
        "insert into bd.find_runs (contact_id, started_by, automatic, state, started_at, finished_at)"
        " values (%s, null, true, 'done', bd_now(), bd_now()) returning id", (cid,)).fetchone()["id"]
    return bd_db.execute(
        "insert into bd.found_details (contact_id, run_id, kind, value, source_url, found, reason, status)"
        " values (%s, %s, %s, %s, %s, %s, 'From the search.', %s) returning id",
        (cid, rid, kind, value, TEAM_PAGE if found_on_page else None, found_on_page, status)).fetchone()["id"]


def blank(bd_db, cid, *kinds):
    """Empty the contact's email and/or phone (a fixture contact made eligible, as the Nightly search tests do)."""
    for kind in kinds:
        bd_db.execute("update bd.contacts set " + kind + " = null where id = %s", (cid,))


def waiting(obj):
    return obj["results_waiting_email"], obj["results_waiting_phone"]


def shapes(client, cid, company):
    """The contact `cid` in every shape the server serves it: full, listed (full), compact, account person,
    This Week person (each copy the week holds), and the search state."""
    out = {"full": ok(client.get("/api/bd/contacts/%d" % cid))["contact"]}
    out["listed"] = [c for c in ok(client.get("/api/bd/contacts?limit=200"))["items"] if c["id"] == cid][0]
    out["compact"] = [c for c in ok(client.get("/api/bd/companies/%d" % company))["contacts"] if c["id"] == cid][0]
    accounts = ok(client.get("/api/bd/contacts/accounts?category=bd&limit=100"))["items"]
    out["account"] = [p for a in accounts if a["id"] == company for p in a["people"] if p["id"] == cid][0]
    return out


def week_people(client, cid):
    week = ok(client.get("/api/bd/week"))["week"]
    return [p for r in week["rows"] for p in r["people"] if p["id"] == cid]


def state(client, cid):
    return ok(client.get("/api/bd/contacts/%d/find-email" % cid))["find_email"]


def every(client, cid, company=10, week=True):
    """{shape name: (email waiting, phone waiting)} for all four shapes and the search state."""
    got = {k: waiting(v) for k, v in shapes(client, cid, company).items()}
    if week:
        people = week_people(client, cid)
        assert people, "the contact is on This Week"
        got.update({"week%d" % i: waiting(p) for i, p in enumerate(people)})
    got["state"] = waiting(state(client, cid))
    return got


def all_are(got, want):
    return {k: v for k, v in got.items() if v != want} == {}


# ── served on all four shapes and in the search state ────────────────────────────────────────────
def test_an_empty_field_with_a_shown_found_detail_reads_waiting_in_every_shape(seeded, find_on, bd_as_user, bd_db):
    blank(bd_db, DANA, "email", "phone")
    found(bd_db, DANA, "email", EMAIL_A)
    found(bd_db, DANA, "phone", PHONE_A, found_on_page=False)
    got = every(bd_as_user(AVERY), DANA)
    assert all_are(got, (True, True)), got


def test_per_field_an_email_waiting_and_a_phone_with_nothing_found(seeded, find_on, bd_as_user, bd_db):
    blank(bd_db, DANA, "email", "phone")
    found(bd_db, DANA, "email", INFO)            # a generic address the fill passed over is still a result
    got = every(bd_as_user(AVERY), DANA)
    assert all_are(got, (True, False)), got


def test_a_contact_nothing_was_found_for_reads_plain_empty_in_every_shape(seeded, find_on, bd_as_user, bd_db):
    blank(bd_db, DANA, "email", "phone")
    found(bd_db, DANA, "profile", "https://www.linkedin.com/in/dana-whitlow-example")   # a link is no value
    got = every(bd_as_user(AVERY), DANA)
    assert all_are(got, (False, False)), got


def test_before_any_search_every_contact_reads_false(seeded, find_on, bd_as_user, bd_db):
    blank(bd_db, DANA, "email", "phone")
    avery = bd_as_user(AVERY)
    got = every(avery, DANA)
    assert all_are(got, (False, False)), got
    accounts = ok(avery.get("/api/bd/contacts/accounts?category=bd&limit=100"))["items"]
    people = [p for a in accounts for p in a["people"]]
    assert people and all(waiting(p) == (False, False) for p in people)


def test_a_field_holding_a_confirmed_value_is_never_waiting(seeded, find_on, bd_as_user, bd_db):
    """Dana's own email and phone (the fixture's, typed in) stay; the found ones wait in the box only."""
    found(bd_db, DANA, "email", EMAIL_A)
    found(bd_db, DANA, "phone", PHONE_A)
    got = every(bd_as_user(AVERY), DANA)
    assert all_are(got, (False, False)), got


def test_a_field_holding_an_unconfirmed_value_is_never_waiting(seeded, find_on, bd_as_user, bd_db):
    filled(bd_db, DANA, "email", EMAIL_A)
    filled(bd_db, DANA, "phone", PHONE_A)
    found(bd_db, DANA, "email", EMAIL_B)
    found(bd_db, DANA, "phone", PHONE_B)
    avery = bd_as_user(AVERY)
    got = every(avery, DANA)
    assert all_are(got, (False, False)), got
    c = ok(avery.get("/api/bd/contacts/%d" % DANA))["contact"]
    assert c["unconfirmed_email"] is not None and c["unconfirmed_phone"] is not None


@pytest.mark.parametrize("status", ["used", "not_them", "filled"])
def test_an_empty_field_whose_every_detail_is_used_not_them_or_filled_reads_plain(seeded, find_on, bd_as_user,
                                                                                   bd_db, status):
    blank(bd_db, DANA, "email", "phone")
    found(bd_db, DANA, "email", EMAIL_A, status=status)
    found(bd_db, DANA, "email", EMAIL_B, status=status)
    found(bd_db, DANA, "phone", PHONE_A, status=status)
    got = every(bd_as_user(AVERY), DANA)
    assert all_are(got, (False, False)), got


def test_one_shown_detail_among_settled_ones_is_enough(seeded, find_on, bd_as_user, bd_db):
    blank(bd_db, DANA, "phone")
    found(bd_db, DANA, "phone", PHONE_A, status="not_them")
    found(bd_db, DANA, "phone", PHONE_B)
    got = every(bd_as_user(AVERY), DANA)
    assert all_are(got, (False, True)), got


def test_a_blank_string_field_counts_as_empty(seeded, find_on, bd_as_user, bd_db):
    bd_db.execute("update bd.contacts set email = '  ' where id = %s", (DANA,))
    found(bd_db, DANA, "email", EMAIL_A)
    got = every(bd_as_user(AVERY), DANA)
    assert all_are(got, (True, False)), got


def test_another_contacts_found_details_never_count(seeded, find_on, bd_as_user, bd_db):
    blank(bd_db, DANA, "email")
    found(bd_db, MARISA, "email", EMAIL_A)
    assert all_are(every(bd_as_user(AVERY), DANA), (False, False))


def test_with_find_emails_switch_off_nothing_reads_waiting(seeded, bd_as_user, bd_db):
    """With the switch off there is no results box and Use is refused: nothing can be picked, so every shape
    reads false (the page shows plain "None"). An Unconfirmed value still shows."""
    blank(bd_db, DANA, "email", "phone")
    found(bd_db, DANA, "email", EMAIL_A)
    found(bd_db, DANA, "phone", PHONE_A)
    avery = bd_as_user(AVERY)
    assert ok(avery.get("/api/bd/contacts/%d" % DANA))["find_email"] is None
    got = {k: waiting(v) for k, v in shapes(avery, DANA, 10).items()}
    got.update({"week%d" % i: waiting(p) for i, p in enumerate(week_people(avery, DANA))})
    assert all_are(got, (False, False)), got


def test_a_bd_manager_reads_it_too(seeded, find_on, bd_as_user, bd_db):
    blank(bd_db, DANA, "email", "phone")
    found(bd_db, DANA, "email", EMAIL_A)
    found(bd_db, DANA, "phone", PHONE_A)
    devon = bd_as_user(DEVON)
    got = {k: waiting(v) for k, v in shapes(devon, DANA, 10).items()}
    got["state"] = waiting(state(devon, DANA))
    assert all_are(got, (True, True)), got


# ── what changes it ──────────────────────────────────────────────────────────────────────────────
def test_clearing_a_field_in_details_makes_it_waiting_and_use_ends_it(seeded, find_on, bd_as_user, bd_db):
    found(bd_db, DANA, "email", EMAIL_A)
    pid = found(bd_db, DANA, "phone", PHONE_A)
    avery = bd_as_user(AVERY)
    assert all_are(every(avery, DANA), (False, False))

    ok(avery.patch("/api/bd/contacts/%d" % DANA, json={"email": "", "phone": ""}))
    assert all_are(every(avery, DANA), (True, True))

    got = ok(avery.post("/api/bd/contacts/%d/found-details/%d/use" % (DANA, pid), json={}))
    assert waiting(got["contact"]) == (True, False)
    assert waiting(got["find_email"]) == (True, False)
    assert got["contact"]["unconfirmed_phone"] is None           # Use writes a confirmed value
    assert all_are(every(avery, DANA), (True, False))


def test_typing_a_value_in_details_ends_it(seeded, find_on, bd_as_user, bd_db):
    blank(bd_db, DANA, "email")
    found(bd_db, DANA, "email", EMAIL_A)
    avery = bd_as_user(AVERY)
    ok(avery.patch("/api/bd/contacts/%d" % DANA, json={"email": "dana@elsewhere.example.com"}))
    assert all_are(every(avery, DANA), (False, False))


def test_not_them_on_the_last_shown_detail_ends_it(seeded, find_on, bd_as_user, bd_db):
    blank(bd_db, DANA, "email")
    did = found(bd_db, DANA, "email", EMAIL_A)
    avery = bd_as_user(AVERY)
    got = ok(avery.post("/api/bd/contacts/%d/found-details/%d/not-them" % (DANA, did)))
    assert waiting(got["find_email"]) == (False, False)
    assert all_are(every(avery, DANA), (False, False))


def test_after_wrong_remove_with_others_left_it_reads_waiting_then_use_ends_it(seeded, find_on, bd_as_user, bd_db):
    """Spec S2: the other results stay; the field points at them; Use on one saves a confirmed value."""
    did = filled(bd_db, DANA, "email", EMAIL_A)
    other = found(bd_db, DANA, "email", EMAIL_B, found_on_page=False)
    avery = bd_as_user(AVERY)

    got = ok(avery.post(remove_url(DANA, did)))
    assert got["contact"]["email"] is None
    assert waiting(got["contact"]) == (True, False)
    assert all_are(every(avery, DANA), (True, False))

    got = ok(avery.post("/api/bd/contacts/%d/found-details/%d/use" % (DANA, other), json={}))
    assert got["contact"]["email"] == EMAIL_B and got["contact"]["unconfirmed_email"] is None
    assert all_are(every(avery, DANA), (False, False))


def test_after_wrong_remove_with_nothing_left_it_reads_plain_empty(seeded, find_on, bd_as_user, bd_db):
    did = filled(bd_db, DANA, "phone", PHONE_A)
    found(bd_db, DANA, "email", EMAIL_B)              # a result of the other kind does not count for the phone
    bd_db.execute("update bd.contacts set email = 'dana.whitlow@prairieridge.example.com' where id = %s", (DANA,))
    got = ok(bd_as_user(CASEY).post(remove_url(DANA, did)))
    assert got["contact"]["phone"] is None
    assert waiting(got["contact"]) == (False, False)
    assert all_are(every(bd_as_user(AVERY), DANA), (False, False))
