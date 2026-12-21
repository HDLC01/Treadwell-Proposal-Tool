"""Find email's Use this email / Use this phone and Not them (#999, spec #947) at the HTTP seam: the real
app, a real Postgres, Claude faked at the runner (test_bd_find_email.py's FakeClaude and fixtures).

    POST /api/bd/contacts/{id}/found-details/{detail_id}/use        fill the contact's email or phone
    POST /api/bd/contacts/{id}/found-details/{detail_id}/not-them   hide that one found detail for good

Nothing a search brings back reaches the contact until a person presses Use. Use writes the value, marks
the found detail used, logs "Email found on the web" / "Phone found on the web" with who and the source
page, and runs the possible-duplicate check Details runs. Not them hides one found detail, never marks
the contact "Not the right person", and a later search can never bring it back: Claude is told every
value marked Not them, and the server drops it again from what Claude returns.

The fixture seed (bd/ops/fixture_seed.py), Wed 2026-11-04: see test_bd_find_email.py. Also used here:
Dana Whitlow (21, Avery's) holds dana.whitlow@prairieridge.example.com and 913-555-0101.
"""
from __future__ import annotations

import pytest

from bd import config as bd_config
from bd import find_email
from test_bd_find_email import (AVERY, BLAIR, CASEY, DEVON, EMERY, FOUND_EMAIL, GOOD, MARISA, RORY,  # noqa: F401
                                TEAM_PAGE, FakeClaude, contact_row, ok, on, refused, tick, url)

DANA_EMAIL = "dana.whitlow@prairieridge.example.com"
CONTACT_PAGE = "https://prairieridgebuilders.example.com/contact"
PROFILE = "https://www.linkedin.com/in/marisa-cole-example"
RORYS = {"results": [
    {"kind": "phone", "value": "(913) 555-0142", "source": CONTACT_PAGE, "found": True,
     "reason": "The estimating desk's number."},
    {"kind": "email", "value": "rory.sandell@prairieridgebuilders.example.com", "source": None, "found": False,
     "reason": "Built from the company's address pattern."},
]}


def use_url(cid, did):
    return "/api/bd/contacts/%d/found-details/%d/use" % (cid, did)


def not_them_url(cid, did):
    return "/api/bd/contacts/%d/found-details/%d/not-them" % (cid, did)


def searched(bd_as_user, cid, reply):
    """A finished search for the contact that brought back `reply`: its found details by value."""
    ok(bd_as_user(AVERY).post(url(cid)))
    tick(FakeClaude(reply))
    return {d["value"]: d for d in ok(bd_as_user(AVERY).get(url(cid)))["find_email"]["details"]}


def timeline_events(client, cid, action):
    items = ok(client.get("/api/bd/contacts/%d/interactions" % cid))["items"]
    return [i["event"] for i in items if i["type"] == "event" and i["event"]["action"] == action]


def statuses(bd_db, cid):
    return {r["value"]: (r["status"], r["status_by"]) for r in bd_db.execute(
        "select value, status, status_by from bd.found_details where contact_id = %s", (cid,)).fetchall()}


# ── Use this email / Use this phone ──────────────────────────────────────────────────────────────
def test_use_this_email_fills_the_contact_marks_it_used_and_writes_the_history_line(on, bd_as_user, bd_db):
    found = searched(bd_as_user, MARISA, GOOD)
    avery = bd_as_user(AVERY)
    got = ok(avery.post(use_url(MARISA, found[FOUND_EMAIL]["id"]), json={}))

    assert got["contact"]["email"] == FOUND_EMAIL
    assert contact_row(bd_db, MARISA)["email"] == FOUND_EMAIL
    assert got["possible_duplicates"] == []
    shown = {d["value"]: d["status"] for d in got["find_email"]["details"]}
    assert shown == {FOUND_EMAIL: "used", PROFILE: "shown"}
    assert statuses(bd_db, MARISA)[FOUND_EMAIL] == ("used", AVERY)

    [event] = timeline_events(avery, MARISA, "email_found")
    assert event["by"] == {"id": AVERY, "name": "Avery Quill"}
    assert event["detail"] == FOUND_EMAIL
    assert event["source_url"] == TEAM_PAGE and event["found"] is True
    # The contact read and its Draft email now see the address.
    assert ok(avery.get("/api/bd/contacts/%d" % MARISA))["contact"]["email"] == FOUND_EMAIL


def test_use_this_phone_fills_the_phone_the_way_the_crm_shows_phones_and_writes_its_history_line(
        on, bd_as_user, bd_db):
    found = searched(bd_as_user, RORY, RORYS)
    casey = bd_as_user(CASEY)
    got = ok(casey.post(use_url(RORY, found["+19135550142"]["id"]), json={}))
    assert got["contact"]["phone"] == "913-555-0142" and got["contact"]["phone_e164"] == "+19135550142"
    assert contact_row(bd_db, RORY)["email"] is None, "only the phone was used"
    [event] = timeline_events(casey, RORY, "phone_found")
    assert event["by"] == {"id": CASEY, "name": "Casey Moret"}
    assert event["detail"] == "913-555-0142" and event["source_url"] == CONTACT_PAGE
    assert timeline_events(casey, RORY, "email_found") == []


def test_a_used_guess_says_so_in_the_history_with_no_source_page(on, bd_as_user):
    found = searched(bd_as_user, RORY, RORYS)
    avery = bd_as_user(AVERY)
    ok(avery.post(use_url(RORY, found["rory.sandell@prairieridgebuilders.example.com"]["id"]), json={}))
    [event] = timeline_events(avery, RORY, "email_found")
    assert event["source_url"] is None and event["found"] is False


def test_a_found_email_that_belongs_to_another_contact_is_flagged_as_a_possible_duplicate(on, bd_as_user, bd_db):
    found = searched(bd_as_user, MARISA, {"results": [
        {"kind": "email", "value": DANA_EMAIL, "source": TEAM_PAGE, "found": True, "reason": "x"}]})
    got = ok(bd_as_user(AVERY).post(use_url(MARISA, found[DANA_EMAIL]["id"]), json={}))
    # Dana, and D. Whitlow (33), who holds the same address in other letters.
    assert [(d["contact_id"], d["reason"]) for d in got["possible_duplicates"]] == [(21, "Same email"),
                                                                                    (33, "Same email")]
    assert got["contact"]["duplicate_of"]["contact_id"] == 21
    row = contact_row(bd_db, MARISA)
    assert (row["duplicate_of"], row["duplicate_reason"]) == (21, "Same email")


def test_a_found_phone_that_belongs_to_another_contact_is_flagged_too(on, bd_as_user, bd_db):
    found = searched(bd_as_user, RORY, {"results": [
        {"kind": "phone", "value": "913-555-0101", "source": CONTACT_PAGE, "found": True, "reason": "x"}]})
    got = ok(bd_as_user(AVERY).post(use_url(RORY, found["+19135550101"]["id"]), json={}))
    assert [(d["contact_id"], d["reason"]) for d in got["possible_duplicates"]] == [(21, "Same phone")]
    assert contact_row(bd_db, RORY)["duplicate_of"] == 21


def test_use_asks_before_replacing_a_value_typed_in_meanwhile_and_replaces_only_on_yes(on, bd_as_user, bd_db):
    found = searched(bd_as_user, MARISA, GOOD)
    did = found[FOUND_EMAIL]["id"]
    avery = bd_as_user(AVERY)
    # Someone typed an email into Details while the search ran.
    ok(avery.patch("/api/bd/contacts/%d" % MARISA, json={"email": "marisa@typed.example.com"}))

    for body in ({}, {"replace": False}):
        r = avery.post(use_url(MARISA, did), json=body)
        assert r.status_code == 409, r.text
        assert r.json()["fields"]["replace"] == "Details already has marisa@typed.example.com."
    assert contact_row(bd_db, MARISA)["email"] == "marisa@typed.example.com"
    assert statuses(bd_db, MARISA)[FOUND_EMAIL] == ("shown", None)
    assert timeline_events(avery, MARISA, "email_found") == []

    got = ok(avery.post(use_url(MARISA, did), json={"replace": True}))
    assert got["contact"]["email"] == FOUND_EMAIL
    assert statuses(bd_db, MARISA)[FOUND_EMAIL] == ("used", AVERY)
    assert len(timeline_events(avery, MARISA, "email_found")) == 1


def test_a_profile_link_is_never_used_and_a_found_detail_is_used_once(on, bd_as_user, bd_db):
    found = searched(bd_as_user, MARISA, GOOD)
    avery = bd_as_user(AVERY)
    refused(avery.post(use_url(MARISA, found[PROFILE]["id"]), json={}), 409,
            "Only a found email or phone can be used.")
    ok(avery.post(use_url(MARISA, found[FOUND_EMAIL]["id"]), json={}))
    refused(avery.post(use_url(MARISA, found[FOUND_EMAIL]["id"]), json={"replace": True}), 409,
            "That found detail was already used.")
    assert len(timeline_events(avery, MARISA, "email_found")) == 1


def test_a_found_detail_is_only_used_on_its_own_contact(on, bd_as_user, bd_db):
    found = searched(bd_as_user, MARISA, GOOD)
    refused(bd_as_user(AVERY).post(use_url(RORY, found[FOUND_EMAIL]["id"]), json={}), 404,
            "That found detail does not exist.")
    refused(bd_as_user(AVERY).post(not_them_url(RORY, found[FOUND_EMAIL]["id"])), 404,
            "That found detail does not exist.")
    assert contact_row(bd_db, RORY)["email"] is None
    assert statuses(bd_db, MARISA)[FOUND_EMAIL] == ("shown", None)


def test_an_archived_contact_takes_nothing_from_the_box(on, bd_as_user, bd_db):
    found = searched(bd_as_user, MARISA, GOOD)
    bd_db.execute("update bd.companies set archived_at = bd_now() where id = 12")     # Marisa's (#1017)
    refused(bd_as_user(AVERY).post(use_url(MARISA, found[FOUND_EMAIL]["id"]), json={}), 409,
            "This contact is archived. Restore them first.")
    refused(bd_as_user(AVERY).post(not_them_url(MARISA, found[FOUND_EMAIL]["id"])), 409,
            "This contact is archived. Restore them first.")
    assert contact_row(bd_db, MARISA)["email"] is None


# ── Not them ─────────────────────────────────────────────────────────────────────────────────────
def test_not_them_hides_the_result_and_never_marks_the_contact_not_the_right_person(on, bd_as_user, bd_db):
    found = searched(bd_as_user, MARISA, GOOD)
    before = contact_row(bd_db, MARISA)
    avery = bd_as_user(AVERY)
    got = ok(avery.post(not_them_url(MARISA, found[FOUND_EMAIL]["id"])))
    assert [d["value"] for d in got["find_email"]["details"]] == [PROFILE]
    assert [d["value"] for d in ok(avery.get(url(MARISA)))["find_email"]["details"]] == [PROFILE]
    assert statuses(bd_db, MARISA)[FOUND_EMAIL] == ("not_them", AVERY)
    after = contact_row(bd_db, MARISA)
    assert after["confirmed"] == before["confirmed"] and after["email"] is None
    assert bd_db.execute("select count(*) as n from bd.events where contact_id = %s and kind = 'unconfirmed'",
                         (MARISA,)).fetchone()["n"] == 0


def test_a_value_marked_not_them_reaches_claude_and_a_later_search_never_shows_it_again(on, bd_as_user, bd_db):
    found = searched(bd_as_user, MARISA, GOOD)
    avery = bd_as_user(AVERY)
    ok(avery.post(not_them_url(MARISA, found[FOUND_EMAIL]["id"])))
    ok(avery.post(not_them_url(MARISA, found[PROFILE]["id"])))

    ok(avery.post(url(MARISA)))
    again = "m.cole@cottonwoodpaving.example.com"
    claude = FakeClaude({"results": [
        {"kind": "email", "value": FOUND_EMAIL.upper(), "source": TEAM_PAGE, "found": True, "reason": "x"},
        {"kind": "profile", "value": PROFILE + "/", "source": None, "found": False, "reason": "x"},
        {"kind": "email", "value": again, "source": TEAM_PAGE, "found": False,
         "reason": "A guess from the team page's addresses."},
    ]})
    tick(claude)
    [call] = claude.calls
    assert FOUND_EMAIL in call["input"] and PROFILE in call["input"], "Claude is told what is Not them"
    assert [d["value"] for d in ok(avery.get(url(MARISA)))["find_email"]["details"]] == [again]


def test_every_value_marked_not_them_reaches_claude_even_after_many_rejected_searches(on, bd_as_user, bd_db):
    # Seven searches of ten results, every one marked Not them: the oldest is still named to Claude.
    found = searched(bd_as_user, MARISA, GOOD)
    run_id = found[FOUND_EMAIL]["run_id"]
    rejected = ["wrong.%02d@cottonwoodpaving.example.com" % n for n in range(70)]
    for value in rejected:
        bd_db.execute("insert into bd.found_details (contact_id, run_id, kind, value, found, status, status_by,"
                      " status_at) values (%s, %s, 'email', %s, false, 'not_them', %s, bd_now())",
                      (MARISA, run_id, value, AVERY))

    ok(bd_as_user(AVERY).post(url(MARISA)))
    claude = FakeClaude({"results": []})
    tick(claude)
    [call] = claude.calls
    missed = [v for v in rejected if v not in call["input"]]
    assert missed == [], "Claude is told every value marked Not them"


def test_the_message_to_claude_names_every_value_marked_not_them():
    # The same, at the message the runner is handed (runs with no database).
    rejected = [("email", "wrong.%02d@cottonwoodpaving.example.com" % n) for n in range(70)]
    message = find_email.find_input({"name": "Marisa Cole"}, ["email"], rejected)
    assert [v for _, v in rejected if v not in message] == []


def test_search_again_keeps_the_statuses_of_earlier_results(on, bd_as_user, bd_db):
    found = searched(bd_as_user, RORY, {"results": RORYS["results"] + [
        {"kind": "email", "value": "rsandell@prairieridgebuilders.example.com", "source": None, "found": False,
         "reason": "Another pattern."}]})
    avery = bd_as_user(AVERY)
    ok(avery.post(use_url(RORY, found["+19135550142"]["id"]), json={}))
    ok(avery.post(not_them_url(RORY, found["rory.sandell@prairieridgebuilders.example.com"]["id"])))

    ok(avery.post(url(RORY)))
    tick(FakeClaude({"results": [
        {"kind": "email", "value": "rory.sandell@prairieridgebuilders.example.com", "source": None,
         "found": False, "reason": "x"},
        {"kind": "email", "value": "rsandell@prairieridgebuilders.example.com", "source": CONTACT_PAGE,
         "found": True, "reason": "Now it is on a page."},
        {"kind": "email", "value": "rory@prairieridgebuilders.example.com", "source": None, "found": False,
         "reason": "x"},
    ]}))
    assert statuses(bd_db, RORY) == {
        "+19135550142": ("used", AVERY),
        "rory.sandell@prairieridgebuilders.example.com": ("not_them", AVERY),
        "rsandell@prairieridgebuilders.example.com": ("shown", None),
        "rory@prairieridgebuilders.example.com": ("shown", None),
    }
    assert contact_row(bd_db, RORY)["phone"] == "913-555-0142"


def test_not_them_on_a_used_detail_is_refused_and_twice_is_harmless(on, bd_as_user, bd_db):
    found = searched(bd_as_user, MARISA, GOOD)
    avery = bd_as_user(AVERY)
    ok(avery.post(use_url(MARISA, found[FOUND_EMAIL]["id"]), json={}))
    refused(avery.post(not_them_url(MARISA, found[FOUND_EMAIL]["id"])), 409, "That found detail was already used.")
    ok(avery.post(not_them_url(MARISA, found[PROFILE]["id"])))
    ok(avery.post(not_them_url(MARISA, found[PROFILE]["id"])))
    assert statuses(bd_db, MARISA) == {FOUND_EMAIL: ("used", AVERY), PROFILE: ("not_them", AVERY)}


# ── who may ──────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("who", [AVERY, CASEY, EMERY], ids=["salesperson", "assistant", "admin"])
def test_salesperson_assistant_and_admin_use_and_not_them_on_someone_elses_contact(on, bd_as_user, bd_db, who):
    """Rory is Blair's: the edit-contact rule has no owner check."""
    found = searched(bd_as_user, RORY, RORYS)
    client = bd_as_user(who)
    ok(client.post(use_url(RORY, found["+19135550142"]["id"]), json={}))
    ok(client.post(not_them_url(RORY, found["rory.sandell@prairieridgebuilders.example.com"]["id"])))
    assert statuses(bd_db, RORY) == {"+19135550142": ("used", who),
                                    "rory.sandell@prairieridgebuilders.example.com": ("not_them", who)}


def test_a_bd_manager_is_refused_use_and_not_them(on, bd_as_user, bd_db):
    found = searched(bd_as_user, MARISA, GOOD)
    devon = bd_as_user(DEVON)
    refused(devon.post(use_url(MARISA, found[FOUND_EMAIL]["id"]), json={"replace": True}), 403,
            "Your role can't do that.")
    refused(devon.post(not_them_url(MARISA, found[FOUND_EMAIL]["id"])), 403, "Your role can't do that.")
    assert contact_row(bd_db, MARISA)["email"] is None
    assert statuses(bd_db, MARISA)[FOUND_EMAIL] == ("shown", None)


def test_with_the_switch_off_use_and_not_them_refuse(on, bd_as_user, bd_db, monkeypatch):
    found = searched(bd_as_user, MARISA, GOOD)
    monkeypatch.setattr(bd_config, "BD_FIND_EMAIL_ENABLED", False)
    refused(bd_as_user(AVERY).post(use_url(MARISA, found[FOUND_EMAIL]["id"]), json={}), 409,
            "Find email is not turned on.")
    refused(bd_as_user(AVERY).post(not_them_url(MARISA, found[FOUND_EMAIL]["id"])), 409,
            "Find email is not turned on.")
    assert contact_row(bd_db, MARISA)["email"] is None
