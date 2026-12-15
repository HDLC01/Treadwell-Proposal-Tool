"""Potential BD Contacts 4/9 (#1026, spec #1022): the name, company and phone on a To review card can be
corrected, for everyone. At the HTTP seam: the real app, a real Postgres, the proposal side faked at the
provider BD holds (bd/sent_proposals.py), as tests/test_bd_potential_contacts.py does.

    POST /api/bd/review/candidates/edit     salesperson, assistant, admin. Body {email, name?, company?, phone?}

A person is their lower-cased email, sent in the body (never a path or a query string). Their row in
bd.potential_contacts (migration 023) exists only once somebody corrects or decides about them: the
first correction makes it, in state "to_review". A typed company is the card's company, source "typed",
ahead of every guess, and is looked up in BD like any other ("<Account> is already in BD"). The old
review's decisions (copied by 023) keep their people off To review.

The fixture seed (bd/ops/fixture_seed.py), Wed 2026-11-04, so the window opens on Thu 2026-08-06, Central.
    21 Dana Whitlow, dana.whitlow@prairieridge.example.com, 913-555-0101 (BD); 27 Lena Ortiz, Bluestem
    Logistics, 913-555-0107. BD logins: avery.quill@ (salesperson), casey.moret@ (assistant),
    devon.hale@ (manager), emery.stoll@ (admin).
Everything is made up: example.com addresses, 555-01xx phones.
"""
from __future__ import annotations

import logging
import pathlib
import re

import pytest

from bd import db, sent_proposals

LIST = "/api/bd/review/candidates"
EDIT = "/api/bd/review/candidates/edit"
NOT_ON_LIST = "That person is not on the review list."
MIA = "mia.thornton@switchgrass.example.com"
ELI = "eli.marchetti@brightwater.example.com"


def row(email, sent_at="2026-10-20T15:00:00+00:00", **kw):
    out = {"project_id": kw.pop("project_id", "p-" + str(sent_at)[:10]), "project_name": "Warehouse 2 Sealer",
           "scope_name": None, "pipeline": "direct", "bid": 42800.0, "sent_at": sent_at, "outcome": "Waiting",
           "email": email, "name": None, "phone": None}
    out.update(kw)
    return out


ROWS = [row(MIA, "2026-10-16T14:30:00+00:00", project_id="p-1", name="Mia Thornton", phone="816-555-0182"),
        row(ELI, "2026-10-30T15:00:00+00:00", project_id="p-3", pipeline="gc", name="Eli Marchetti")]


class FakeProvider:
    def __init__(self, rows=(), freshness="live"):
        self.rows, self.freshness, self.held = list(rows), freshness, []

    def __call__(self, since=None, project_id=None):
        self.held.append(getattr(db._slot_state, "depth", 0))
        return {"rows": [dict(r) for r in self.rows], "freshness": self.freshness}


@pytest.fixture
def provide(monkeypatch):
    def _set(rows=ROWS, **kw):
        fake = FakeProvider(rows, **kw)
        monkeypatch.setattr(sent_proposals, "_PROVIDER", fake)
        return fake
    monkeypatch.setattr(sent_proposals, "_PROVIDER", None)
    return _set


def ok(r):
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True, body
    return body


def card(bd_as_user, email, who="salesperson"):
    items = [i for i in ok(bd_as_user(who).get(LIST))["items"] if i["email"] == email]
    return items[0] if items else None


def stored(bd_db, email=None):
    if email is None:
        return bd_db.execute("select * from bd.potential_contacts order by email").fetchall()
    return bd_db.execute("select * from bd.potential_contacts where email = %s", (email,)).fetchone()


def edit(bd_as_user, body, who="salesperson"):
    return bd_as_user(who).post(EDIT, json=body)


# ── a correction, for everyone ────────────────────────────────────────────────────────────────────
def test_a_correction_for_a_person_with_no_row_makes_one_in_to_review(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    assert stored(bd_db) == [], "nobody has a row before anyone corrects them"
    body = ok(edit(bd_as_user, {"email": "  Mia.Thornton@Switchgrass.example.com ", "name": "Mia R. Thornton",
                                "company": "Switchgrass Holdings", "phone": "(816) 555-0199"}))
    item = body["item"]
    assert (item["email"], item["name"], item["company"], item["company_source"], item["phone"], item["state"]) == (
        MIA, "Mia R. Thornton", "Switchgrass Holdings", "typed", "(816) 555-0199", "to_review")
    assert [p["project_id"] for p in item["proposals"]] == ["p-1"], "the card comes back whole"
    r = stored(bd_db, MIA)
    assert (r["state"], r["name"], r["company"], r["phone"], r["contact_id"], r["decided_at"]) == (
        "to_review", "Mia R. Thornton", "Switchgrass Holdings", "(816) 555-0199", None, None)


@pytest.mark.parametrize("who", ["salesperson", "assistant", "admin"])
def test_a_correction_shows_to_everyone_on_the_next_load(bd_seeded, bd_as_user, provide, who):
    provide()
    ok(edit(bd_as_user, {"email": MIA, "company": "Switchgrass Holdings"}, who))
    for reader in ("salesperson", "assistant", "manager", "admin"):
        mia = card(bd_as_user, MIA, reader)
        assert (mia["company"], mia["company_source"], mia["state"]) == ("Switchgrass Holdings", "typed", "to_review")


def test_a_correction_for_a_person_with_a_row_changes_only_what_was_sent(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    ok(edit(bd_as_user, {"email": MIA, "name": "Mia R. Thornton", "company": "Switchgrass Holdings"}))
    item = ok(edit(bd_as_user, {"email": MIA, "phone": "816-555-0199"}, "assistant"))["item"]
    assert (item["name"], item["company"], item["phone"]) == ("Mia R. Thornton", "Switchgrass Holdings", "816-555-0199")
    item = ok(edit(bd_as_user, {"email": MIA, "company": "Switchgrass Farms"}))["item"]
    assert (item["name"], item["company"], item["phone"]) == ("Mia R. Thornton", "Switchgrass Farms", "816-555-0199")
    assert len(stored(bd_db)) == 1


def test_a_blank_correction_puts_back_what_the_proposal_says(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    ok(edit(bd_as_user, {"email": MIA, "name": "Mia R. Thornton", "company": "Switchgrass Holdings",
                         "phone": "816-555-0199"}))
    item = ok(edit(bd_as_user, {"email": MIA, "name": "  ", "company": "", "phone": None}))["item"]
    assert (item["name"], item["company"], item["company_source"], item["phone"]) == (
        "Mia Thornton", "Switchgrass", "email", "816-555-0182")
    r = stored(bd_db, MIA)
    assert (r["name"], r["company"], r["phone"]) == (None, None, None)


def test_a_typed_company_is_trimmed_and_comes_first_with_its_bd_note(bd_seeded, bd_as_user, provide):
    """Jo's email domain is Bluestem Logistics' (source "bd"); typing another account's name wins, and the
    note names that account as BD has it."""
    provide(ROWS + [row("jo.park@bluestem.example.com", project_id="p-8", name="Jo Park")])
    assert card(bd_as_user, "jo.park@bluestem.example.com")["company_source"] == "bd"
    item = ok(edit(bd_as_user, {"email": "jo.park@bluestem.example.com", "company": "  cedar creek   concrete "}))["item"]
    assert (item["company"], item["company_source"], item["company_note"]) == (
        "cedar creek concrete", "typed", "Cedar Creek Concrete is already in BD")
    item = ok(edit(bd_as_user, {"email": MIA, "company": "Switchgrass Holdings"}))["item"]
    assert item["company_note"] is None, "a company BD has never seen has no note"


def test_a_typed_company_beats_free_mail(bd_seeded, bd_as_user, provide):
    provide(ROWS + [row("sam.owner@gmail.com", project_id="p-9", name="Sam Owner")])
    assert card(bd_as_user, "sam.owner@gmail.com")["company_source"] == "none"
    item = ok(edit(bd_as_user, {"email": "sam.owner@gmail.com", "company": "Owner Storage LLC"}))["item"]
    assert (item["company"], item["company_source"]) == ("Owner Storage LLC", "typed")


def test_a_typed_phone_that_is_a_bd_contacts_takes_the_person_off_the_list(bd_seeded, bd_as_user, provide):
    """Already in BD is the same email, or failing that the same phone: the typed phone is the person's.
    The answer says so (`in_bd`), so the page can say why the card leaves rather than "Saved" and a card
    that is gone on the next load."""
    provide()
    assert ok(edit(bd_as_user, {"email": MIA, "company": "Switchgrass Holdings"}))["in_bd"] is False
    assert ok(edit(bd_as_user, {"email": MIA, "phone": "913.555.0107"}))["in_bd"] is True
    assert card(bd_as_user, MIA) is None
    r = edit(bd_as_user, {"email": MIA, "name": "Mia R. Thornton"})
    assert r.status_code == 404 and r.json()["message"] == NOT_ON_LIST, "off the list: no more corrections"


# ── a blank puts back the proposal's, so it needs something typed to clear ────────────────────────
CANT_BLANK = "This came from the proposal, so it can't be left blank. Type a new one instead."


@pytest.mark.parametrize("field", ["name", "company", "phone"])
def test_blanking_what_the_proposal_says_is_refused_and_writes_nothing(bd_seeded, bd_db, bd_as_user, provide, field):
    """Mia's proposal gives her name, phone and (a guess from the email) company: nothing is typed, so a
    blank would save an empty row and still show the proposal's value under "Saved"."""
    provide()
    r = edit(bd_as_user, {"email": MIA, field: ""})
    assert r.status_code == 400 and r.json()["fields"] == {field: CANT_BLANK}, r.text
    assert stored(bd_db) == [], "an untouched person still has no row"
    ok(edit(bd_as_user, {"email": MIA, "company" if field != "company" else "name": "Typed"}))
    before = dict(stored(bd_db, MIA))
    r = edit(bd_as_user, {"email": MIA, field: None, "company" if field != "company" else "name": "Typed Again"})
    assert r.status_code == 400 and r.json()["fields"] == {field: CANT_BLANK}, r.text
    assert dict(stored(bd_db, MIA)) == before, "nothing of a refused correction is written"


# ── who may ───────────────────────────────────────────────────────────────────────────────────────
def test_a_manager_may_not_correct(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    r = edit(bd_as_user, {"email": MIA, "company": "Switchgrass Holdings"}, "manager")
    assert r.status_code == 403, r.text
    assert stored(bd_db) == []


def test_no_bd_login_is_refused(bd_seeded, bd_db, bd_client, provide):
    from _bd_conftest import bd_token_headers

    provide()
    r = bd_client.post(EDIT, json={"email": MIA, "company": "X"}, headers=bd_token_headers("stranger@example.com"))
    assert r.status_code == 403
    assert stored(bd_db) == []


# ── not on the list ───────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("email", [
    "nobody@else.example.com",                       # never sent a proposal
    "dana.whitlow@prairieridge.example.com",         # already in BD
    "old@switchgrass.example.com",                   # sent before the 90 days
])
def test_a_person_not_on_the_list_and_never_decided_is_404(bd_seeded, bd_db, bd_as_user, provide, email):
    provide(ROWS + [row("dana.whitlow@prairieridge.example.com", project_id="p-6"),
                    row("old@switchgrass.example.com", "2026-07-01T15:00:00+00:00", project_id="p-0")])
    r = edit(bd_as_user, {"email": email, "company": "Anything"})
    assert r.status_code == 404 and r.json()["message"] == NOT_ON_LIST, r.text
    assert stored(bd_db) == []


@pytest.mark.parametrize("email", ["team@buildingconnected.com", "noreply@switchgrass.example.com",
                                   "kyle@wetreadwell.com", "avery.quill@example.com"])
def test_a_skipped_address_is_never_written(bd_seeded, bd_db, bd_as_user, provide, email):
    provide(ROWS + [row(email, project_id="p-7")])
    r = edit(bd_as_user, {"email": email, "name": "Somebody", "company": "Anything"})
    assert r.status_code == 404 and r.json()["message"] == NOT_ON_LIST, r.text
    assert stored(bd_db) == []


def test_an_untouched_person_has_no_row(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    ok(bd_as_user("salesperson").get(LIST))
    ok(edit(bd_as_user, {"email": MIA, "company": "Switchgrass Holdings"}))
    assert [r["email"] for r in stored(bd_db)] == [MIA], "Eli was listed but nobody touched him"


def test_a_person_with_a_row_can_be_corrected_while_the_proposal_list_is_down(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    ok(edit(bd_as_user, {"email": MIA, "company": "Switchgrass Holdings"}))
    provide([], freshness="offline")
    item = ok(edit(bd_as_user, {"email": MIA, "name": "Mia R. Thornton"}))["item"]
    assert (item["name"], item["company"], item["proposals"]) == ("Mia R. Thornton", "Switchgrass Holdings", [])
    r = edit(bd_as_user, {"email": ELI, "name": "Eli M."})
    assert r.status_code == 404 and r.json()["message"] == NOT_ON_LIST


@pytest.mark.parametrize("left", ["window", "in_bd"])
def test_a_person_with_a_row_who_has_left_the_list_is_404(bd_seeded, bd_db, bd_as_user, provide, left):
    """While the proposal list answers, a row is no pass: a person no longer listed is not corrected."""
    provide()
    ok(edit(bd_as_user, {"email": MIA, "company": "Switchgrass Holdings"}))
    if left == "window":
        provide([r for r in ROWS if r["email"] != MIA])
    else:
        bd_db.execute("update bd.contacts set email = %s where id = 27", (MIA,))
    r = edit(bd_as_user, {"email": MIA, "name": "Mia R. Thornton"})
    assert r.status_code == 404 and r.json()["message"] == NOT_ON_LIST, r.text
    assert stored(bd_db, MIA)["name"] is None


def test_a_row_whose_address_became_a_bd_login_is_never_written_even_offline(bd_seeded, bd_db, bd_as_user, provide):
    """A skipped address is 404 before anything else, even with a row and the proposal list down."""
    provide([], freshness="offline")
    bd_db.execute("insert into bd.potential_contacts (email) values ('avery.quill@example.com')")
    r = edit(bd_as_user, {"email": "avery.quill@example.com", "name": "Somebody"})
    assert r.status_code == 404 and r.json()["message"] == NOT_ON_LIST, r.text
    assert stored(bd_db, "avery.quill@example.com")["name"] is None


def test_a_decision_that_lands_mid_save_answers_with_its_own_words(bd_seeded, bd_db, provide):
    """_save never touches a decided row; its 409 names the decision the row holds now."""
    from bd import db as bd_db_mod, errors, potential_contacts

    _decide(bd_db, ELI, "not_a_bd_contact")
    with bd_db_mod.connect() as conn, pytest.raises(errors.ApiError) as raised:
        potential_contacts._save(conn, ELI, {"name": "Eli M."})
    assert raised.value.status == 409 and raised.value.message == "Already marked as not a BD contact."
    assert stored(bd_db, ELI)["name"] is None


def test_the_proposal_side_is_read_with_no_bd_connection_held(bd_seeded, bd_as_user, provide):
    fake = provide()
    ok(edit(bd_as_user, {"email": MIA, "company": "Switchgrass Holdings"}))
    assert fake.held == [0]


# ── decided people ────────────────────────────────────────────────────────────────────────────────
def _decide(bd_db, email, state, contact_id=None, by=1):
    bd_db.execute("insert into bd.potential_contacts (email, state, contact_id, decided_by, decided_at, snapshot)"
                  " values (%s, %s, %s, %s, '2026-10-01 15:00+00', '{}'::jsonb)", (email, state, contact_id, by))


def test_people_whose_copied_state_is_added_or_not_a_bd_contact_are_not_on_to_review(bd_seeded, bd_db, bd_as_user,
                                                                                       provide):
    """023 copies the old review's decisions. Dana's old add made contact 21, whose email has since changed,
    so only the decision keeps Mia off To review."""
    provide()
    _decide(bd_db, MIA, "added", contact_id=21)
    _decide(bd_db, ELI, "not_a_bd_contact", by=3)
    body = ok(bd_as_user("salesperson").get(LIST))
    assert [(i["email"], i["state"]) for i in body["items"]] == [(ELI, "not_a_bd_contact"), (MIA, "added")]
    assert ok(bd_as_user("salesperson").get(LIST + "?state=to_review"))["items"] == []
    mia = card(bd_as_user, MIA)
    assert mia["added_by"] == {"id": 1, "name": "Avery Quill"} and mia["contact"] == {"id": 21, "name": "Dana Whitlow"}
    assert mia["decided_at"] == "2026-10-01T10:00:00-05:00"
    eli = card(bd_as_user, ELI)
    assert eli["decided_at"] == "2026-10-01T10:00:00-05:00" and eli["contact"] is None


def test_an_added_person_whose_bd_contact_is_gone_is_back_on_to_review(bd_seeded, bd_db, bd_as_user, provide):
    """Spec decision 14: with no BD contact left the person reads as never decided."""
    provide()
    _decide(bd_db, MIA, "added", contact_id=None)
    mia = card(bd_as_user, MIA)
    assert (mia["state"], mia["added_by"], mia["decided_at"], mia["contact"]) == ("to_review", None, None, None)
    item = ok(edit(bd_as_user, {"email": MIA, "company": "Switchgrass Holdings"}))["item"]
    assert item["state"] == "to_review"
    r = stored(bd_db, MIA)
    assert (r["state"], r["decided_at"], r["decided_by"], r["company"]) == ("to_review", None, None,
                                                                            "Switchgrass Holdings")


@pytest.mark.parametrize("state,words", [("added", "Already added to BD."),
                                         ("not_a_bd_contact", "Already marked as not a BD contact.")])
def test_a_decided_person_is_not_corrected(bd_seeded, bd_db, bd_as_user, provide, state, words):
    provide()
    _decide(bd_db, MIA, state, contact_id=21 if state == "added" else None)
    r = edit(bd_as_user, {"email": MIA, "company": "Switchgrass Holdings"})
    assert r.status_code == 409 and r.json()["message"] == words, r.text
    assert stored(bd_db, MIA)["company"] is None


# ── what a correction must say ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("body,fields", [
    ({"company": "X"}, {"email": "Use one email address."}),
    ({"email": "Mia <mia@switchgrass.example.com>", "company": "X"}, {"email": "Use one email address."}),
    ({"email": 7, "company": "X"}, {"email": "Use one email address."}),
    ({"email": "m" * 250 + "@switchgrass.example.com", "company": "X"}, {"email": "Use one email address."}),
    ({"email": MIA, "name": 5}, {"name": "Use text."}),
    ({"email": MIA, "company": ["X"]}, {"company": "Use text."}),
    ({"email": MIA, "name": "x" * 201}, {"name": "Keep this to 200 characters or fewer."}),
    ({"email": MIA, "company": "x" * 201}, {"company": "Keep this to 200 characters or fewer."}),
    ({"email": MIA, "phone": "1" * 41}, {"phone": "Keep this to 40 characters or fewer."}),
], ids=["no-email", "display-string", "not-text", "too-long", "name-type", "company-type", "long-name",
        "long-company", "long-phone"])
def test_a_bad_correction_is_400_with_its_field(bd_seeded, bd_db, bd_as_user, provide, body, fields):
    provide()
    r = edit(bd_as_user, body)
    assert r.status_code == 400 and r.json()["fields"] == fields, r.text
    assert stored(bd_db) == []


def test_a_correction_must_carry_something_to_save(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    for body in ({"email": MIA}, {"email": MIA, "owner_id": 1}):
        r = edit(bd_as_user, body)
        assert r.status_code == 400 and r.json()["message"] == "Send a name, a company or a phone to save.", r.text
    r = bd_as_user("salesperson").post(EDIT, json=["not", "an", "object"])
    assert r.status_code == 400
    assert stored(bd_db) == []


# ── nothing about a person reaches a log ──────────────────────────────────────────────────────────
def test_a_correction_logs_no_email_phone_name_or_company(bd_seeded, bd_as_user, provide, caplog):
    caplog.set_level(logging.DEBUG)
    provide()
    ok(edit(bd_as_user, {"email": MIA, "name": "Mia Rosalind Thornton", "company": "Quillfeather Holdings",
                         "phone": "816-555-0199"}))
    edit(bd_as_user, {"email": "nobody@else.example.com", "company": "Quillfeather Holdings"})
    edit(bd_as_user, {"email": MIA, "company": "x" * 201})
    text = "\n".join(r.getMessage() for r in caplog.records).lower()
    assert caplog.records, "a correction logs what changed"
    for secret in (MIA, "nobody@else.example.com", "816-555-0199", "8165550199", "rosalind", "quillfeather",
                   "switchgrass", "thornton"):
        assert secret.lower() not in text, secret


# ── the old per-project candidates table ──────────────────────────────────────────────────────────
def test_no_code_reads_the_old_candidates_table_and_no_migration_drops_it():
    backend = pathlib.Path(__file__).resolve().parents[1]
    # The cut-over copy and the fixture seed still carry it as a table (it still exists); nothing else names it.
    allowed = {backend / "bd" / "ops" / "cutover.py", backend / "bd" / "ops" / "fixture_seed.py"}
    uses = re.compile(r"\b(from|join|into|update|table)\s+(bd\.)?candidates\b", re.I)
    for path in (backend / "bd").rglob("*.py"):
        if path not in allowed:
            assert not uses.search(path.read_text(encoding="utf-8")), path
    for path in (backend / "bd" / "migrations").glob("*.sql"):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"\b(drop|truncate|delete\s+from|update|alter)\s+(table\s+)?(bd\.)?candidates\b", text,
                             re.I), path
