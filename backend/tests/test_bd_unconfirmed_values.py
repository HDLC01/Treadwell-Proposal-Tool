"""Unconfirmed email and Unconfirmed phone (#1066, spec #1064; GLOSSARY.md "Unconfirmed email", "Unconfirmed
phone", "Nightly search") at the HTTP seam: the real app, a real Postgres, Claude faked at the runner
(test_bd_find_email.py's FakeClaude).

The Nightly search (#1069) is not built yet, so each test writes what it will leave behind straight into the
database: an automatic search run (no starter), a Found detail with status 'filled', and the same value in the
contact's Email or Phone. A field is unconfirmed while it holds a 'filled' detail's value (an email compared
in lower case, a phone in E.164); nothing is stored on the contact, so any writer of a different value ends
it on its own.

    POST /api/bd/contacts/{id}/found-details/{detail_id}/confirm-value   Confirmed
    POST /api/bd/contacts/{id}/found-details/{detail_id}/remove-value    Wrong, remove

The fixture seed (bd/ops/fixture_seed.py), Wed 2026-11-04. Avery Quill (1, salesperson), Blair Fenn (2,
salesperson), Casey Moret (3, assistant), Devon Hale (4, manager), Emery Stoll (5, admin).
    21 Dana Whitlow (Avery's), Prairie Ridge Builders LLC (10), on Avery's This Week (task 302)
    23 Marisa Cole (Avery's), Cottonwood & Sons Paving (12)
    32 Wes Calder (nobody's), Osage Plains Brewing (18): unmatched call 801 came from 913-555-0199
Everything is made up: example.com addresses, 555-01xx phones.
"""
from __future__ import annotations

import pytest

from bd import config as bd_config
from bd import find_email
from test_bd_find_email import (AVERY, BLAIR, CASEY, DEVON, EMERY, FakeClaude, ok, queued_search, refused,  # noqa: F401
                                tick, url)

DANA, MARISA, WES = 21, 23, 32
NOW = "2026-11-04T10:30:00-06:00"
TEAM_PAGE = "https://prairieridgebuilders.example.com/about/team"
GUESS_EMAIL = "dana.whitlow@prairieridgebuilders.example.com"
FOUND_PHONE = "+19135550142"
ROLES = {AVERY: "avery.quill@example.com"}


@pytest.fixture
def seeded(bd_seeded, bd_today, monkeypatch):
    """BD's clock at 10:30 on the fixture day. Find email's switch stays as the test sets it (off)."""
    monkeypatch.setenv("BD_NOW", NOW)
    bd_today("2026-11-04")
    yield
    monkeypatch.delenv("BD_NOW", raising=False)


@pytest.fixture
def find_on(monkeypatch):
    monkeypatch.setattr(bd_config, "BD_FIND_EMAIL_ENABLED", True)


def filled(bd_db, cid, kind, value, field=None, source=None, found=False, reason="Built from the pattern."):
    """What the Nightly search leaves behind: an automatic run that finished, a 'filled' Found detail, and
    `field` (default: the value as Use writes it) in the contact's Email or Phone. Returns the detail id."""
    # One automatic search per contact (migration 027): a second field filled is the same run's.
    run = bd_db.execute("select id from bd.find_runs where contact_id = %s and automatic and state = 'done'",
                        (cid,)).fetchone()
    rid = run["id"] if run else bd_db.execute(
        "insert into bd.find_runs (contact_id, started_by, automatic, state, started_at, finished_at)"
        " values (%s, null, true, 'done', bd_now(), bd_now()) returning id", (cid,)).fetchone()["id"]
    did = bd_db.execute(
        "insert into bd.found_details (contact_id, run_id, kind, value, source_url, found, reason, status)"
        " values (%s, %s, %s, %s, %s, %s, %s, 'filled') returning id",
        (cid, rid, kind, value, source, found, reason)).fetchone()["id"]
    if field is None:
        field = value if kind == "email" else "913-555-0142"
    bd_db.execute("update bd.contacts set " + kind + " = %s where id = %s", (field, cid))
    return did


def contact(client, cid):
    return ok(client.get("/api/bd/contacts/%d" % cid))["contact"]


def marks(c):
    return c["unconfirmed_email"], c["unconfirmed_phone"]


def confirm_url(cid, did):
    return "/api/bd/contacts/%d/found-details/%d/confirm-value" % (cid, did)


def remove_url(cid, did):
    return "/api/bd/contacts/%d/found-details/%d/remove-value" % (cid, did)


def events(client, cid, action):
    items = ok(client.get("/api/bd/contacts/%d/interactions" % cid))["items"]
    return [i["event"] for i in items if i["type"] == "event" and i["event"]["action"] == action]


def detail_row(bd_db, did):
    return bd_db.execute("select status, status_by from bd.found_details where id = %s", (did,)).fetchone()


# ── the state, in all four contact shapes ────────────────────────────────────────────────────────
def test_a_filled_email_and_phone_read_unconfirmed_in_all_four_contact_shapes(seeded, bd_as_user, bd_db):
    # The email is compared in lower case, the phone in its international form.
    de = filled(bd_db, DANA, "email", GUESS_EMAIL, field="Dana.Whitlow@PrairieRidgeBuilders.example.com")
    dp = filled(bd_db, DANA, "phone", FOUND_PHONE, field="(913) 555-0142", source=TEAM_PAGE, found=True)
    email = {"found_detail_id": de, "source_url": None, "found": False}
    phone = {"found_detail_id": dp, "source_url": TEAM_PAGE, "found": True}
    avery = bd_as_user(AVERY)

    full = contact(avery, DANA)
    assert marks(full) == (email, phone)
    listed = [c for c in ok(avery.get("/api/bd/contacts?q=Whitlow"))["items"] if c["id"] == DANA]
    assert [marks(c) for c in listed] == [(email, phone)]

    compact = [c for c in ok(avery.get("/api/bd/companies/10"))["contacts"] if c["id"] == DANA]
    assert [marks(c) for c in compact] == [(email, phone)]

    accounts = ok(avery.get("/api/bd/contacts/accounts?category=bd&limit=100"))["items"]
    people = [p for a in accounts if a["id"] == 10 for p in a["people"] if p["id"] == DANA]
    assert [marks(p) for p in people] == [(email, phone)]

    week = ok(avery.get("/api/bd/week"))["week"]
    persons = [p for r in week["rows"] for p in r["people"] if p["id"] == DANA]
    assert persons and all(marks(p) == (email, phone) for p in persons)

    # Nobody else is unconfirmed: a plain contact reads null in every shape.
    assert marks(contact(avery, MARISA)) == (None, None)
    others = [p for a in accounts for p in a["people"] if p["id"] != DANA]
    assert others and all(marks(p) == (None, None) for p in others)


@pytest.mark.parametrize("status", ["shown", "used", "not_them"])
def test_only_a_filled_detail_makes_a_field_unconfirmed(seeded, bd_as_user, bd_db, status):
    did = filled(bd_db, DANA, "phone", FOUND_PHONE)
    bd_db.execute("update bd.found_details set status = %s where id = %s", (status, did))
    assert marks(contact(bd_as_user(AVERY), DANA)) == (None, None)


def test_the_state_is_served_with_find_emails_switch_off(seeded, bd_as_user, bd_db):
    """Turning Find email off never hides a value nobody checked."""
    assert find_email.enabled() is False
    did = filled(bd_db, MARISA, "email", "marisa.cole@cottonwoodpaving.example.com")
    assert contact(bd_as_user(AVERY), MARISA)["unconfirmed_email"]["found_detail_id"] == did


# ── writing the field ────────────────────────────────────────────────────────────────────────────
def test_details_a_different_value_ends_it_the_same_value_keeps_it_and_clearing_ends_it(seeded, bd_as_user, bd_db):
    de = filled(bd_db, DANA, "email", GUESS_EMAIL)
    filled(bd_db, DANA, "phone", FOUND_PHONE)
    avery = bd_as_user(AVERY)
    patch = "/api/bd/contacts/%d" % DANA

    # Saved unchanged (Details sends every field back): still unconfirmed.
    ok(avery.patch(patch, json={"email": GUESS_EMAIL.upper(), "phone": "913.555.0142", "title": "Senior PM"}))
    c = contact(avery, DANA)
    assert c["unconfirmed_email"]["found_detail_id"] == de and c["unconfirmed_phone"] is not None

    # A different email: normal. The phone, untouched, stays unconfirmed.
    ok(avery.patch(patch, json={"email": "dana@prairieridgebuilders.example.com"}))
    assert marks(contact(avery, DANA))[0] is None
    assert contact(avery, DANA)["unconfirmed_phone"] is not None
    assert detail_row(bd_db, de)["status"] == "filled"           # nothing written on the detail

    # Cleared: no warning on an empty field.
    ok(avery.patch(patch, json={"phone": ""}))
    assert marks(contact(avery, DANA)) == (None, None)

    # The same value typed back after clearing reads unconfirmed again (accepted, spec #1064).
    ok(avery.patch(patch, json={"email": GUESS_EMAIL}))
    assert contact(avery, DANA)["unconfirmed_email"]["found_detail_id"] == de


def test_use_with_replace_writes_a_normal_value_over_an_unconfirmed_one(seeded, find_on, bd_as_user, bd_db):
    """Settled question 12: Use replaces an unconfirmed value without asking, and the old filled detail
    goes back to a normal Found detail (not Not them)."""
    de = filled(bd_db, MARISA, "email", "mcole@cottonwoodpaving.example.com")
    avery = bd_as_user(AVERY)
    rid = bd_db.execute("insert into bd.find_runs (contact_id, started_by, state, started_at, finished_at)"
                        " values (%s, %s, 'done', bd_now(), bd_now()) returning id", (MARISA, AVERY)).fetchone()["id"]
    other = bd_db.execute(
        "insert into bd.found_details (contact_id, run_id, kind, value, source_url, found, reason)"
        " values (%s, %s, 'email', 'marisa.cole@cottonwoodpaving.example.com', %s, true, 'On the team page.')"
        " returning id", (MARISA, rid, TEAM_PAGE)).fetchone()["id"]

    got = ok(avery.post("/api/bd/contacts/%d/found-details/%d/use" % (MARISA, other), json={}))
    assert got["contact"]["email"] == "marisa.cole@cottonwoodpaving.example.com"
    assert got["contact"]["unconfirmed_email"] is None
    assert detail_row(bd_db, de)["status"] == "shown"
    assert detail_row(bd_db, other)["status"] == "used"


def test_the_unmatched_call_attach_with_save_number_ends_it(seeded, bd_as_user, bd_db):
    filled(bd_db, WES, "phone", "+19135550112", field="913-555-0112")
    assert contact(bd_as_user(AVERY), WES)["unconfirmed_phone"] is not None
    ok(bd_as_user(CASEY).post("/api/bd/admin/unmatched-calls/801/attach",
                              json={"contact_id": WES, "save_number": True, "outcome": "answered"}))
    c = contact(bd_as_user(AVERY), WES)
    assert c["phone"] == "913-555-0199" and c["unconfirmed_phone"] is None


def test_the_unmatched_call_attach_without_save_number_keeps_it(seeded, bd_as_user, bd_db):
    filled(bd_db, WES, "phone", "+19135550112", field="913-555-0112")
    ok(bd_as_user(CASEY).post("/api/bd/admin/unmatched-calls/801/attach",
                              json={"contact_id": WES, "save_number": False, "outcome": "answered"}))
    assert contact(bd_as_user(AVERY), WES)["unconfirmed_phone"] is not None


# ── Confirmed ────────────────────────────────────────────────────────────────────────────────────
def test_confirmed_turns_the_value_normal_and_leaves_the_right_person_mark_alone(seeded, find_on, bd_as_user, bd_db):
    did = filled(bd_db, DANA, "phone", FOUND_PHONE, source=TEAM_PAGE, found=True)
    before = bd_db.execute("select confirmed, importance, phone from bd.contacts where id = %s", (DANA,)).fetchone()
    blair = bd_as_user(BLAIR)                                    # not Dana's owner: anyone who can edit her

    got = ok(blair.post(confirm_url(DANA, did)))
    assert got["contact"]["unconfirmed_phone"] is None and got["contact"]["phone"] == "913-555-0142"
    assert [(d["id"], d["status"], d["unconfirmed"]) for d in got["find_email"]["details"]] == [(did, "used", False)]
    assert tuple(detail_row(bd_db, did).values()) == ("used", BLAIR)
    after = bd_db.execute("select confirmed, importance, phone from bd.contacts where id = %s", (DANA,)).fetchone()
    assert after == before                                       # "still the right person?" untouched
    assert events(blair, DANA, "confirmed") == [] and events(blair, DANA, "unconfirmed") == []

    [line] = events(blair, DANA, "phone_checked")
    assert line["by"] == {"id": BLAIR, "name": "Blair Fenn"}
    assert line["detail"] == "913-555-0142"
    assert line["source_url"] == TEAM_PAGE and line["found"] is True
    assert marks(contact(blair, DANA)) == (None, None)


def test_confirmed_answers_without_find_emails_switch(seeded, bd_as_user, bd_db):
    did = filled(bd_db, DANA, "email", GUESS_EMAIL)
    got = ok(bd_as_user(AVERY).post(confirm_url(DANA, did)))
    assert got["contact"]["unconfirmed_email"] is None and got["find_email"] is None
    [line] = events(bd_as_user(AVERY), DANA, "email_checked")
    assert line["by"]["name"] == "Avery Quill" and line["source_url"] is None and line["found"] is False


# ── Wrong, remove ────────────────────────────────────────────────────────────────────────────────
def test_wrong_remove_empties_the_field_marks_it_not_them_and_queues_no_search(seeded, find_on, bd_as_user, bd_db):
    did = filled(bd_db, MARISA, "email", "mcole@cottonwoodpaving.example.com")
    casey = bd_as_user(CASEY)
    runs_before = bd_db.execute("select count(*) as n from bd.find_runs").fetchone()["n"]

    got = ok(casey.post(remove_url(MARISA, did)))
    assert got["contact"]["email"] is None and got["contact"]["unconfirmed_email"] is None
    assert got["find_email"]["details"] == []                    # Not them is never listed
    assert tuple(detail_row(bd_db, did).values()) == ("not_them", CASEY)
    assert bd_db.execute("select email from bd.contacts where id = %s", (MARISA,)).fetchone()["email"] is None
    assert bd_db.execute("select count(*) as n from bd.find_runs").fetchone()["n"] == runs_before
    [line] = events(casey, MARISA, "email_wrong")
    assert line["by"] == {"id": CASEY, "name": "Casey Moret"} and line["detail"] == "mcole@cottonwoodpaving.example.com"

    # A later search (the Nightly search's, after 90 days): Claude is told the value, and the server drops it.
    queued_search(MARISA, by=None)
    claude = FakeClaude({"results": [
        {"kind": "email", "value": "mcole@cottonwoodpaving.example.com", "source": TEAM_PAGE, "found": True,
         "reason": "x"}]})
    tick(claude)
    assert "mcole@cottonwoodpaving.example.com" in claude.calls[0]["input"].split("Never offer them again:")[1]
    assert ok(bd_as_user(AVERY).get(url(MARISA)))["find_email"]["details"] == []


def shown(bd_db, did, kind, value, source=None, found=False):
    """Another result of the same search as found detail `did`, still shown in the box. Returns its id."""
    return bd_db.execute(
        "insert into bd.found_details (contact_id, run_id, kind, value, source_url, found, reason)"
        " select contact_id, run_id, %s, %s, %s, %s, 'Another result.' from bd.found_details where id = %s"
        " returning id", (kind, value, source, found, did)).fetchone()["id"]


def test_after_wrong_remove_the_other_results_stay_and_use_on_one_saves_a_confirmed_value(seeded, find_on,
                                                                                          bd_as_user, bd_db):
    """Spec #1102 S2 (kept by #1103): Wrong, remove marks only that value Not them; the search's other results stay
    in the box, and the pick is the existing Use, which saves a normal, confirmed value straight away."""
    did = filled(bd_db, MARISA, "email", "mcole@cottonwoodpaving.example.com")
    page = shown(bd_db, did, "email", "marisa.cole@cottonwoodpaving.example.com", TEAM_PAGE, True)
    guess = shown(bd_db, did, "email", "marisa@cottonwoodpaving.example.com")
    profile = shown(bd_db, did, "profile", "https://www.linkedin.com/in/marisa-cole-example")
    avery = bd_as_user(AVERY)

    got = ok(avery.post(remove_url(MARISA, did)))
    assert got["contact"]["email"] is None
    assert [(d["id"], d["status"], d["unconfirmed"]) for d in got["find_email"]["details"]] == [
        (page, "shown", False), (guess, "shown", False), (profile, "shown", False)]

    got = ok(avery.post("/api/bd/contacts/%d/found-details/%d/use" % (MARISA, page), json={}))
    assert got["contact"]["email"] == "marisa.cole@cottonwoodpaving.example.com"
    assert got["contact"]["unconfirmed_email"] is None                 # a value picked is never Unconfirmed
    assert [(d["id"], d["status"]) for d in got["find_email"]["details"]] == [
        (page, "used"), (guess, "shown"), (profile, "shown")]
    assert tuple(detail_row(bd_db, did).values()) == ("not_them", AVERY)
    [line] = events(avery, MARISA, "email_found")
    assert line["by"] == {"id": AVERY, "name": "Avery Quill"}
    # Draft email reads the contact's email as a normal one now: nothing left to confirm.
    assert contact(avery, MARISA)["unconfirmed_email"] is None


def test_wrong_remove_on_a_phone_empties_the_phone(seeded, bd_as_user, bd_db):
    did = filled(bd_db, DANA, "phone", FOUND_PHONE)
    got = ok(bd_as_user(EMERY).post(remove_url(DANA, did)))
    assert got["contact"]["phone"] is None and got["contact"]["phone_e164"] is None
    assert got["contact"]["email"] == "dana.whitlow@prairieridge.example.com"     # the other field untouched
    [line] = events(bd_as_user(AVERY), DANA, "phone_wrong")
    assert line["by"]["name"] == "Emery Stoll"


# ── who may, and what is refused ─────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("who", [AVERY, BLAIR, CASEY, EMERY], ids=["owner", "other-salesperson", "assistant", "admin"])
@pytest.mark.parametrize("act", [confirm_url, remove_url], ids=["confirm", "remove"])
def test_anyone_who_can_edit_a_contact_may_confirm_or_remove(seeded, bd_as_user, bd_db, who, act):
    did = filled(bd_db, DANA, "phone", FOUND_PHONE)
    ok(bd_as_user(who).post(act(DANA, did)))


@pytest.mark.parametrize("act", [confirm_url, remove_url], ids=["confirm", "remove"])
def test_a_bd_manager_is_refused_and_nothing_changes(seeded, bd_as_user, bd_db, act):
    did = filled(bd_db, DANA, "phone", FOUND_PHONE)
    r = bd_as_user(DEVON).post(act(DANA, did))
    assert r.status_code == 403, r.text
    assert tuple(detail_row(bd_db, did).values()) == ("filled", None)
    assert contact(bd_as_user(AVERY), DANA)["unconfirmed_phone"]["found_detail_id"] == did


@pytest.mark.parametrize("act", [confirm_url, remove_url], ids=["confirm", "remove"])
def test_a_value_no_longer_in_details_is_refused(seeded, bd_as_user, bd_db, act):
    """Someone typed over it meanwhile: the field is normal already, and Wrong, remove must not empty it."""
    did = filled(bd_db, DANA, "email", GUESS_EMAIL)
    bd_db.execute("update bd.contacts set email = 'dana@typed.example.com' where id = %s", (DANA,))
    refused(bd_as_user(AVERY).post(act(DANA, did)), 409, "Details no longer holds that email.")
    assert bd_db.execute("select email from bd.contacts where id = %s", (DANA,)).fetchone()["email"] \
        == "dana@typed.example.com"
    assert detail_row(bd_db, did)["status"] == "filled"


@pytest.mark.parametrize("act", [confirm_url, remove_url], ids=["confirm", "remove"])
def test_a_detail_the_nightly_search_did_not_fill_is_refused(seeded, bd_as_user, bd_db, act):
    did = filled(bd_db, DANA, "email", GUESS_EMAIL)
    bd_db.execute("update bd.found_details set status = 'shown' where id = %s", (did,))
    refused(bd_as_user(AVERY).post(act(DANA, did)), 409, "That value was not filled in by the nightly search.")


@pytest.mark.parametrize("first,second", [(confirm_url, remove_url), (remove_url, confirm_url),
                                          (confirm_url, confirm_url)], ids=["confirm-then-remove",
                                                                            "remove-then-confirm", "twice"])
def test_a_value_somebody_already_settled_says_so(seeded, bd_as_user, bd_db, first, second):
    """Two tabs: one presses Confirmed, the other Wrong, remove. The second hears it was settled, not that the
    search never filled it."""
    did = filled(bd_db, DANA, "email", GUESS_EMAIL)
    ok(bd_as_user(AVERY).post(first(DANA, did)))
    refused(bd_as_user(BLAIR).post(second(DANA, did)), 409, "Somebody already settled that value.")


@pytest.mark.parametrize("kind,value", [("email", GUESS_EMAIL), ("phone", FOUND_PHONE)])
def test_not_them_on_a_value_still_unconfirmed_is_refused_and_nothing_changes(seeded, find_on, bd_as_user, bd_db,
                                                                              kind, value):
    """A stale page or a direct call: Not them would hide the detail and leave the wrong value in the field,
    reading normal. Only Wrong, remove may settle it."""
    did = filled(bd_db, DANA, kind, value)
    r = bd_as_user(AVERY).post("/api/bd/contacts/%d/found-details/%d/not-them" % (DANA, did))
    refused(r, 409, find_email.STILL_UNCONFIRMED[kind])
    assert tuple(detail_row(bd_db, did).values()) == ("filled", None)
    assert marks(contact(bd_as_user(AVERY), DANA))[0 if kind == "email" else 1]["found_detail_id"] == did


@pytest.mark.parametrize("kind,value", [("email", GUESS_EMAIL), ("phone", FOUND_PHONE)])
def test_use_on_a_value_still_unconfirmed_is_refused_and_nothing_changes(seeded, find_on, bd_as_user, bd_db,
                                                                         kind, value):
    """Use on the very detail in the field would read as "used by" with no Confirmed line: Confirmed does that."""
    did = filled(bd_db, DANA, kind, value)
    r = bd_as_user(AVERY).post("/api/bd/contacts/%d/found-details/%d/use" % (DANA, did), json={})
    refused(r, 409, find_email.STILL_UNCONFIRMED[kind])
    assert tuple(detail_row(bd_db, did).values()) == ("filled", None)
    assert events(bd_as_user(AVERY), DANA, kind + "_found") == []


def test_not_them_on_a_filled_detail_no_longer_in_the_field_still_works(seeded, find_on, bd_as_user, bd_db):
    """Typed over: the detail is just an old suggestion now, and Not them hides it as before."""
    did = filled(bd_db, DANA, "email", GUESS_EMAIL)
    bd_db.execute("update bd.contacts set email = 'dana@typed.example.com' where id = %s", (DANA,))
    ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/found-details/%d/not-them" % (DANA, did)))
    assert detail_row(bd_db, did)["status"] == "not_them"


@pytest.mark.parametrize("act", [confirm_url, remove_url], ids=["confirm", "remove"])
def test_another_contacts_detail_or_a_missing_one_is_404(seeded, bd_as_user, bd_db, act):
    did = filled(bd_db, DANA, "email", GUESS_EMAIL)
    refused(bd_as_user(AVERY).post(act(MARISA, did)), 404, "That found detail does not exist.")
    refused(bd_as_user(AVERY).post(act(DANA, did + 999)), 404, "That found detail does not exist.")
    refused(bd_as_user(AVERY).post(act(999999, did)), 404, "That contact does not exist.")


def test_an_archived_contact_is_refused(seeded, bd_as_user, bd_db):
    did = filled(bd_db, DANA, "email", GUESS_EMAIL)
    # An archive is the company's (#1017): Dana's Prairie Ridge.
    bd_db.execute("update bd.companies set archived_at = bd_now() where id ="
                  " (select company_id from bd.contacts where id = %s)", (DANA,))
    refused(bd_as_user(AVERY).post(confirm_url(DANA, did)), 409, "This contact is archived. Restore them first.")


# ── what the Find email box and the history read ─────────────────────────────────────────────────
def test_the_find_email_box_marks_the_filled_detail_while_it_is_in_the_field(seeded, find_on, bd_as_user, bd_db):
    did = filled(bd_db, MARISA, "email", "mcole@cottonwoodpaving.example.com")
    avery = bd_as_user(AVERY)
    [d] = ok(avery.get(url(MARISA)))["find_email"]["details"]
    assert (d["id"], d["status"], d["unconfirmed"]) == (did, "filled", True)
    bd_db.execute("update bd.contacts set email = 'marisa@typed.example.com' where id = %s", (MARISA,))
    [d] = ok(avery.get(url(MARISA)))["find_email"]["details"]
    assert (d["status"], d["unconfirmed"]) == ("filled", False)


def test_the_fill_line_shows_in_the_history_with_no_person_and_its_page(seeded, bd_as_user, bd_db):
    """The Nightly search (#1069) logs these; the timeline already reads them."""
    bd_db.execute("insert into bd.events (kind, actor_id, contact_id, detail, data) values"
                  " ('email_search_filled', null, %s, %s, %s::jsonb)",
                  (DANA, GUESS_EMAIL, '{"source_url": "%s", "found": false}' % TEAM_PAGE))
    [line] = events(bd_as_user(AVERY), DANA, "email_search_filled")
    assert line["by"] is None and line["source_url"] == TEAM_PAGE and line["found"] is False


# ── the Workbook import's phone update ───────────────────────────────────────────────────────────
from test_bd_import_workbook import (BD_ROWS, casey, contact_by_name, ok_import, upload, users,  # noqa: E402,F401
                                     workbook_bytes)


def test_the_workbook_import_phone_update_ends_it_and_the_same_phone_keeps_it(casey, bd_db):
    ok_import(upload(casey, workbook_bytes(), dry_run="false"))
    omar = contact_by_name(bd_db, "Omar Feld")
    did = filled(bd_db, omar["id"], "phone", FOUND_PHONE, field="913-555-0142")
    assert contact_by_name(bd_db, "Omar Feld")["unconfirmed_phone"]["found_detail_id"] == did

    rows = [dict(r) for r in BD_ROWS]
    rows[1]["Phone"] = "(913) 555-0142"                          # the same number: not a change
    ok_import(upload(casey, workbook_bytes(bd=rows), dry_run="false"))
    assert contact_by_name(bd_db, "Omar Feld")["unconfirmed_phone"]["found_detail_id"] == did

    rows[1]["Phone"] = "913-555-0148"
    ok_import(upload(casey, workbook_bytes(bd=rows), dry_run="false"))
    omar = contact_by_name(bd_db, "Omar Feld")
    assert omar["phone"] == "913-555-0148" and omar["unconfirmed_phone"] is None
