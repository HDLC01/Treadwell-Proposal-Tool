"""Potential BD Contacts 7/9 (#1029, spec #1022 decided 1): people at an Archived account still show, with
"Restore <Company> first". At the HTTP seam: the real app, a real Postgres, the proposal side faked at the
provider BD holds (bd/sent_proposals.py), as tests/test_bd_potential_add.py does. The archive and the
restore go through the real route (POST /api/bd/contacts/accounts/{id}/archive, #1017).

    A BD contact at an Archived account, and a new person whose company (by name or email domain) is an
    Archived account, both show on To review marked "<Company> is archived in BD". Neither can be added:
    Add is refused with "Restore <Company> first." and writes nothing, and Add never restores the company.
    Only Add is refused (spec decision 1): both can still be corrected, set aside and moved back.
    The card names the account (`archived_account`: id, name, and its owner, so the page links to the
    Archived tab for the owner and BD admins only) and, for a person already in BD, their BD contact
    (`archived_contact`). After a restore the person already in BD drops off as In BD and a new person's
    Add works. A person who also matches a BD contact at a live account is In BD as before.

The fixture seed (bd/ops/fixture_seed.py), Wed 2026-11-04, so the window opens on Thu 2026-08-06, Central.
    12 Cottonwood & Sons Paving: 23 Marisa Cole, marisa@cottonwoodpaving.example.com, 816.555.0103 (Avery's,
       alone there). 13 Cottonwood Sons Paving Co.: 24 Theo Banks on the same domain, so the domain's
       account is the older, 12.
    10 Prairie Ridge Builders LLC: 21 Dana Whitlow; 11 Prairie Ridge Builders, Inc.: 33 D. Whitlow, the
       same email.
    18 Osage Plains Brewing: 32 Wes Calder, owned by nobody.
    BD logins: 1 Avery Quill and 2 Blair Fenn (salespeople), 3 Casey Moret (assistant), 4 Devon Hale
    (manager), 5 Emery Stoll (admin).
Everything is made up: example.com addresses, 555-01xx phones.
"""
from __future__ import annotations

import logging

import pytest

from bd import sent_proposals

LIST = "/api/bd/review/candidates"
EDIT = LIST + "/edit"
ADD = LIST + "/add"
SET_ASIDE = LIST + "/set-aside"
MOVE_BACK = LIST + "/move-back"
NOT_ON_LIST = "That person is not on the review list."
COTTON, COTTON_NAME = 12, "Cottonwood & Sons Paving"
RESTORE = "Restore Cottonwood & Sons Paving first."
ARCHIVED_NOTE = "Cottonwood & Sons Paving is archived in BD"
ALREADY_NOTE = "Cottonwood & Sons Paving is already in BD"
MARISA = "marisa@cottonwoodpaving.example.com"        # BD contact 23 at Cottonwood & Sons Paving
MARISA_HOME = "mcole.home@a.example.com"              # not her email, but her phone
IVY = "ivy.ruiz@cottonwoodpaving.example.com"         # nobody in BD, at the account's email domain
KIT = "kit.lane@gmail.com"                            # free mail: no company until one is typed
DANA = "dana.whitlow@prairieridge.example.com"        # BD contacts 21 (account 10) and 33 (account 11)
WES = "wes@osageplains.example.com"                   # BD contact 32 at Osage Plains, owned by nobody
AVERY, BLAIR, CASEY, DEVON, EMERY = 1, 2, 3, 4, 5
AVERY_REF = {"id": AVERY, "name": "Avery Quill"}


def row(email, sent_at="2026-10-20T15:00:00+00:00", **kw):
    out = {"project_id": kw.pop("project_id", "p-" + str(sent_at)[:10]), "project_name": "Yard Resurface",
           "scope_name": None, "pipeline": "direct", "bid": 42800.0, "sent_at": sent_at, "outcome": "Waiting",
           "email": email, "name": None, "phone": None}
    out.update(kw)
    return out


ROWS = [
    row(MARISA, "2026-10-21T15:00:00+00:00", project_id="p-1", name="Marisa Cole"),
    row(MARISA_HOME, "2026-10-22T15:00:00+00:00", project_id="p-2", name="M. Cole", phone="(816) 555-0103"),
    row(IVY, "2026-10-23T15:00:00+00:00", project_id="p-3", name="Ivy Ruiz", phone="816-555-0190"),
    row(KIT, "2026-10-24T15:00:00+00:00", project_id="p-4", name="Kit Lane"),
    row(DANA, "2026-10-25T15:00:00+00:00", project_id="p-5", name="Dana Whitlow"),
    row(WES, "2026-10-26T15:00:00+00:00", project_id="p-6", name="Wes Calder"),
]


class FakeProvider:
    def __init__(self, rows=()):
        self.rows = list(rows)

    def __call__(self, since=None, project_id=None):
        return {"rows": [dict(r) for r in self.rows if project_id is None or r["project_id"] == project_id],
                "freshness": "live"}


@pytest.fixture
def provide(monkeypatch):
    def _set(rows=ROWS):
        monkeypatch.setattr(sent_proposals, "_PROVIDER", FakeProvider(rows))
    monkeypatch.setattr(sent_proposals, "_PROVIDER", None)
    return _set


def ok(r, status=200):
    assert r.status_code == status, r.text
    body = r.json()
    assert body["ok"] is True, body
    return body


def refused(r, status, words):
    assert r.status_code == status, r.text
    assert r.json()["message"] == words, r.json()
    return r.json()


def archive(bd_as_user, company_id=COTTON, archived=True):
    ok(bd_as_user("admin").post("/api/bd/contacts/accounts/%d/archive" % company_id, json={"archived": archived}))


def listing(bd_as_user, who="salesperson", extra=""):
    return ok(bd_as_user(who).get(LIST + extra))


def card(bd_as_user, email, who="salesperson"):
    items = [i for i in listing(bd_as_user, who)["items"] if i["email"] == email]
    return items[0] if items else None


def contacts_of(bd_db, email=None, phone=None):
    return bd_db.execute("select id, company_id from bd.contacts where email_lower = %s or phone_e164 = %s order by id",
                         (email, phone)).fetchall()


def everyone(bd_db):
    return bd_db.execute("select count(*) as n from bd.contacts").fetchone()["n"]


def stored(bd_db, email):
    return bd_db.execute("select * from bd.potential_contacts where email = %s", (email,)).fetchone()


def archived_at(bd_db, company_id=COTTON):
    return bd_db.execute("select archived_at from bd.companies where id = %s", (company_id,)).fetchone()["archived_at"]


# ── the card ──────────────────────────────────────────────────────────────────────────────────────
def test_a_bd_contact_at_an_archived_account_is_listed_with_the_archived_note(bd_seeded, bd_as_user, provide):
    provide()
    assert card(bd_as_user, MARISA) is None, "a live BD contact is In BD, not listed"
    archive(bd_as_user)
    marisa = card(bd_as_user, MARISA)
    assert marisa is not None, "Dec 8: a sleeping contact we just sent a proposal to still shows"
    assert (marisa["state"], marisa["company"], marisa["company_source"], marisa["company_note"]) == (
        "to_review", COTTON_NAME, "bd", ARCHIVED_NOTE)
    assert marisa["archived_account"] == {"id": COTTON, "name": COTTON_NAME, "owner": AVERY_REF}
    assert marisa["archived_contact"] == {"id": 23, "name": "Marisa Cole"}
    assert [p["project_id"] for p in marisa["proposals"]] == ["p-1"]


def test_a_bd_contact_matched_by_phone_at_an_archived_account_is_listed_the_same_way(bd_seeded, bd_as_user, provide):
    provide()
    assert card(bd_as_user, MARISA_HOME) is None
    archive(bd_as_user)
    home = card(bd_as_user, MARISA_HOME)
    assert (home["company"], home["company_note"], home["archived_contact"]) == (
        COTTON_NAME, ARCHIVED_NOTE, {"id": 23, "name": "Marisa Cole"})


def test_a_new_person_whose_company_is_an_archived_account_by_its_email_domain_is_marked(bd_seeded, bd_as_user, provide):
    provide()
    before = card(bd_as_user, IVY)
    assert (before["company"], before["company_note"], before["archived_account"]) == (COTTON_NAME, ALREADY_NOTE, None)
    archive(bd_as_user)
    ivy = card(bd_as_user, IVY)
    assert (ivy["state"], ivy["company"], ivy["company_note"]) == ("to_review", COTTON_NAME, ARCHIVED_NOTE)
    assert ivy["archived_account"] == {"id": COTTON, "name": COTTON_NAME, "owner": AVERY_REF}
    assert ivy["archived_contact"] is None, "not a BD contact: nobody to name"


def test_a_typed_company_that_is_an_archived_account_marks_the_card(bd_seeded, bd_as_user, provide):
    provide()
    archive(bd_as_user)
    body = ok(bd_as_user("salesperson").post(EDIT, json={"email": KIT, "company": "Cottonwood and Sons Paving"}))
    assert (body["item"]["company_note"], body["item"]["archived_account"]["id"]) == (ARCHIVED_NOTE, COTTON)
    kit = card(bd_as_user, KIT)
    assert (kit["company"], kit["company_source"], kit["company_note"]) == (
        "Cottonwood and Sons Paving", "typed", ARCHIVED_NOTE)


def test_the_card_follows_the_accounts_state_on_each_load(bd_seeded, bd_as_user, provide):
    provide()
    archive(bd_as_user)
    assert card(bd_as_user, MARISA)["company_note"] == ARCHIVED_NOTE
    archive(bd_as_user, archived=False)
    assert card(bd_as_user, MARISA) is None, "restored: she is In BD again and drops off"
    ivy = card(bd_as_user, IVY)
    assert (ivy["company_note"], ivy["archived_account"]) == (ALREADY_NOTE, None)
    archive(bd_as_user)
    assert card(bd_as_user, IVY)["company_note"] == ARCHIVED_NOTE


@pytest.mark.parametrize("who", ["salesperson", "assistant", "manager", "admin"])
def test_every_bd_role_reads_the_archived_card_and_its_owner(bd_seeded, bd_as_user, provide, who):
    provide()
    archive(bd_as_user)
    marisa = card(bd_as_user, MARISA, who)
    assert marisa["archived_account"]["owner"] == AVERY_REF, "the page shows the link to the owner and admins"


def test_an_archived_account_nobody_owns_has_no_owner_on_the_card(bd_seeded, bd_as_user, provide):
    provide()
    archive(bd_as_user, 18)
    wes = card(bd_as_user, WES)
    assert wes["archived_account"] == {"id": 18, "name": "Osage Plains Brewing", "owner": None}
    assert wes["company_note"] == "Osage Plains Brewing is archived in BD"


def test_a_person_who_also_matches_a_contact_at_a_live_account_stays_in_bd(bd_seeded, bd_as_user, provide):
    provide()
    archive(bd_as_user, 10)                     # Dana's account 10; D. Whitlow (33, same email) is at live 11
    assert card(bd_as_user, DANA) is None


def test_the_drawer_sends_no_archived_account_on_an_in_bd_row(bd_seeded, bd_as_user, provide):
    # Dana's email domain is account 10's, archived; her BD match 33 is at live 11: In BD, nothing archived
    provide()
    archive(bd_as_user, 10)
    dana = [p for p in ok(bd_as_user("salesperson").get(LIST + "?project_id=p-5"))["items"] if p["email"] == DANA][0]
    assert dana["state"] == "in_bd"
    assert (dana["archived_account"], dana["archived_contact"]) == (None, None)


def test_a_live_card_carries_no_archived_account(bd_seeded, bd_as_user, provide):
    provide()
    kit = card(bd_as_user, KIT)
    assert (kit["archived_account"], kit["archived_contact"]) == (None, None)


# ── Add is refused, and writes nothing ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("email", [MARISA, MARISA_HOME, IVY])
def test_add_on_a_person_at_an_archived_account_is_refused_and_creates_nothing(bd_seeded, bd_db, bd_as_user, provide,
                                                                              email):
    provide()
    archive(bd_as_user)
    before, when = everyone(bd_db), archived_at(bd_db)
    refused(bd_as_user("salesperson").post(ADD, json={"email": email}), 409, RESTORE)
    refused(bd_as_user("admin").post(ADD, json={"email": email, "owner_id": AVERY}), 409, RESTORE)
    assert everyone(bd_db) == before, "nobody made"
    assert stored(bd_db, email) is None, "no decision written"
    assert archived_at(bd_db) == when, "Add never restores the company"
    assert card(bd_as_user, email)["state"] == "to_review"


def test_a_bd_contact_at_an_archived_account_is_never_re_created_whatever_company_was_typed(bd_seeded, bd_db,
                                                                                           bd_as_user, provide):
    provide()
    # a company typed on her card earlier (a row bd.potential_contacts keeps), which Add would otherwise find
    # or create: the BD contact she already is wins
    bd_db.execute("insert into bd.potential_contacts (email, company) values (%s, 'Fresh Start Paving')", (MARISA_HOME,))
    archive(bd_as_user)
    refused(bd_as_user("salesperson").post(ADD, json={"email": MARISA_HOME}), 409, RESTORE)
    assert [c["id"] for c in contacts_of(bd_db, MARISA_HOME, "+18165550103")] == [23], "no second contact by phone"
    assert [c["id"] for c in contacts_of(bd_db, MARISA)] == [23], "no second contact by email"
    assert bd_db.execute("select count(*) as n from bd.companies where name = 'Fresh Start Paving'").fetchone()["n"] == 0


def test_a_bd_contact_at_an_archived_account_can_be_set_aside_moved_back_and_corrected_but_never_added(
        bd_seeded, bd_db, bd_as_user, provide):
    # spec decision 1 replaces Add to BD only: anyone with review_potential can still clear the card
    provide()
    archive(bd_as_user)
    blair = bd_as_user("salesperson")
    fixed = ok(blair.post(EDIT, json={"email": MARISA, "name": "M Cole"}))["item"]
    assert (fixed["name"], fixed["archived_contact"]["id"], fixed["company_note"]) == ("M Cole", 23, ARCHIVED_NOTE)
    aside = ok(blair.post(SET_ASIDE, json={"email": MARISA}))["item"]
    assert (aside["state"], aside["company"]) == ("not_a_bd_contact", COTTON_NAME), "the account she is at"
    assert stored(bd_db, MARISA)["snapshot"]["company"] == COTTON_NAME
    back = ok(blair.post(MOVE_BACK, json={"email": MARISA}))
    assert (back["listed"], back["item"]["archived_contact"]["id"]) == (True, 23)
    refused(blair.post(ADD, json={"email": MARISA}), 409, RESTORE)
    assert [c["id"] for c in contacts_of(bd_db, MARISA)] == [23]


def test_a_typo_that_matches_a_bd_contact_at_an_archived_account_can_be_corrected_back(bd_seeded, bd_db, bd_as_user,
                                                                                      provide):
    provide()
    archive(bd_as_user)
    blair = bd_as_user("salesperson")
    typo = ok(blair.post(EDIT, json={"email": IVY, "phone": "816-555-0103"}))["item"]       # Marisa's phone
    assert typo["archived_contact"] == {"id": 23, "name": "Marisa Cole"}
    back = ok(blair.post(EDIT, json={"email": IVY, "phone": "816-555-0190"}))["item"]
    assert (back["archived_contact"], back["archived_account"]["id"]) == (None, COTTON), "a new person again"


def test_a_new_person_at_an_archived_account_can_still_be_set_aside_moved_back_and_corrected(bd_seeded, bd_db,
                                                                                            bd_as_user, provide):
    provide()
    archive(bd_as_user)
    aside = ok(bd_as_user("salesperson").post(SET_ASIDE, json={"email": IVY}))["item"]
    assert aside["state"] == "not_a_bd_contact"
    back = ok(bd_as_user("salesperson").post(MOVE_BACK, json={"email": IVY}))
    assert (back["listed"], back["item"]["company_note"]) == (True, ARCHIVED_NOTE)
    fixed = ok(bd_as_user("salesperson").post(EDIT, json={"email": IVY, "company": "Ruiz Coatings"}))["item"]
    assert (fixed["company_note"], fixed["archived_account"]) == (None, None), "a company of their own: Add is back"
    made = ok(bd_as_user("salesperson").post(ADD, json={"email": IVY}), 201)["contact"]
    co = bd_db.execute("select name, archived_at from bd.companies where id = %s", (made["company"]["id"],)).fetchone()
    assert (co["name"], co["archived_at"]) == ("Ruiz Coatings", None)
    assert archived_at(bd_db) is not None, "Cottonwood stays archived"


# ── after a restore ───────────────────────────────────────────────────────────────────────────────
def test_after_a_restore_the_contact_drops_off_and_a_new_persons_add_succeeds(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    archive(bd_as_user)
    refused(bd_as_user("salesperson").post(ADD, json={"email": IVY}), 409, RESTORE)
    archive(bd_as_user, archived=False)
    assert card(bd_as_user, MARISA) is None and card(bd_as_user, MARISA_HOME) is None, "In BD again"
    refused(bd_as_user("salesperson").post(ADD, json={"email": MARISA}), 404, NOT_ON_LIST)
    made = ok(bd_as_user("salesperson").post(ADD, json={"email": IVY}), 201)
    assert made["contact"]["company"]["id"] == COTTON, "joins the restored account"
    assert made["item"]["state"] == "added"
    assert [c["id"] for c in contacts_of(bd_db, MARISA)] == [23]


# ── the drawer (#1031) ────────────────────────────────────────────────────────────────────────────
def test_the_drawer_marks_people_at_an_archived_account_and_refuses_their_add(bd_seeded, bd_db, bd_as_user, provide):
    provide([row(MARISA, project_id="p-9", name="Marisa Cole"), row(IVY, project_id="p-9", name="Ivy Ruiz")])
    before = ok(bd_as_user("salesperson").get(LIST + "?project_id=p-9"))["items"]
    assert [p["state"] for p in before] == ["in_bd", "to_review"]
    archive(bd_as_user)
    items = ok(bd_as_user("salesperson").get(LIST + "?project_id=p-9"))["items"]
    assert [(p["email"], p["state"], p["company_note"]) for p in items] == [
        (MARISA, "to_review", ARCHIVED_NOTE), (IVY, "to_review", ARCHIVED_NOTE)]
    assert items[0]["archived_contact"] == {"id": 23, "name": "Marisa Cole"}
    assert items[1]["archived_account"]["owner"] == AVERY_REF
    before_n = everyone(bd_db)
    refused(bd_as_user("salesperson").post(ADD, json={"email": IVY, "project_id": "p-9"}), 409, RESTORE)
    assert everyone(bd_db) == before_n


# ── nothing logged ────────────────────────────────────────────────────────────────────────────────
def test_an_archived_list_and_refusal_log_no_email_phone_or_name(bd_seeded, bd_as_user, provide, caplog):
    provide()
    archive(bd_as_user)
    caplog.set_level(logging.DEBUG)
    listing(bd_as_user)
    bd_as_user("salesperson").post(ADD, json={"email": MARISA})
    bd_as_user("salesperson").post(ADD, json={"email": IVY})
    text = "\n".join(r.getMessage() for r in caplog.records)
    for secret in (MARISA, IVY, "Marisa", "Ivy Ruiz", "555-0103", "555-0190", "Cottonwood"):
        assert secret not in text, secret
