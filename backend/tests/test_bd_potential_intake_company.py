"""Potential BD Contacts 8/9 (#1030, spec #1022): the intake's Company box fills the card's company. At the
HTTP seam: the real app, a real Postgres, the proposal side faked at the provider BD holds
(bd/sent_proposals.py), as tests/test_bd_potential_contacts.py does.

The provider passes the project's Company box (`company`) and the email domain of the draft's own contact
(`contact_domain`) on every row of a proposal, and marks that contact's own row (`is_contact`). BD decides who the box describes: the draft's own contact (free mail
too: they typed it for that person), and any other recipient of the same proposal at the SAME NON-FREE
email domain as that contact. Nobody else. On the card it comes right after a company typed on the card
(source "typed") and before every guess from the email (source "intake"), and is looked up in BD like any
other name for the "<Account> is already in BD" note. Add to BD uses it as it uses any card company.

The fixture seed (bd/ops/fixture_seed.py), Wed 2026-11-04, so the window opens on Thu 2026-08-06, Central.
    Accounts: 15 Cedar Crest Concrete, 16 Bluestem Logistics (three people on bluestem.example.com).
    BD logins: avery.quill@ (salesperson).
Everything is made up: example.com addresses, 555-01xx phones.
"""
from __future__ import annotations

import logging

import pytest

from bd import sent_proposals

LIST = "/api/bd/review/candidates"
EDIT = LIST + "/edit"
ADD = LIST + "/add"

PAT = "pat.owner@switchgrass.example.com"         # the draft's own contact on p-1
PM = "pm@switchgrass.example.com"                 # another recipient, the same domain
GC = "est@brightwater.example.com"                # another recipient, another domain
JO = "jo.park@bluestem.example.com"               # Bluestem Logistics (16) has people on this domain
SAM = "sam.owner@gmail.com"                       # a free mail contact
KIM = "kim@gmail.com"                             # another free mail recipient of Sam's proposal


def row(email, sent_at="2026-10-20T15:00:00+00:00", **kw):
    out = {"project_id": kw.pop("project_id", "p-" + str(sent_at)[:10]), "project_name": "Warehouse 2 Sealer",
           "scope_name": None, "pipeline": "direct", "bid": 42800.0, "sent_at": sent_at, "outcome": "Waiting",
           "email": email, "name": None, "phone": None, "company": None, "is_contact": False}
    out.update(kw)
    return out


def domain(email):
    return email.rsplit("@", 1)[1]


def proposal(pid, box, contact, *others, sent_at="2026-10-20T15:00:00+00:00", **kw):
    """One proposal's rows as the provider hands them: the box and the contact's domain on every row, the
    contact's own row marked."""
    kw = dict(kw, project_id=pid, company=box, contact_domain=domain(contact))
    return [row(contact, sent_at, is_contact=True, **kw)] + [row(e, sent_at, **kw) for e in others]


def proposal_without_its_contact(pid, box, contact, *recipients, sent_at="2026-10-20T15:00:00+00:00"):
    """A proposal whose draft contact is not among its recipients (changed in the portal, or never cc'd):
    every row carries the contact's domain, none is marked."""
    return [row(e, sent_at, project_id=pid, company=box, contact_domain=domain(contact)) for e in recipients]


class FakeProvider:
    def __init__(self, rows=(), freshness="live"):
        self.rows, self.freshness = list(rows), freshness

    def __call__(self, since=None, project_id=None):
        return {"rows": [dict(r) for r in self.rows], "freshness": self.freshness}


@pytest.fixture
def provide(monkeypatch):
    def _set(rows, **kw):
        fake = FakeProvider(rows, **kw)
        monkeypatch.setattr(sent_proposals, "_PROVIDER", fake)
        return fake
    monkeypatch.setattr(sent_proposals, "_PROVIDER", None)
    return _set


def ok(r, status=200):
    assert r.status_code == status, r.text
    body = r.json()
    assert body["ok"] is True, body
    return body


def cards(bd_as_user, who="salesperson"):
    return {i["email"]: i for i in ok(bd_as_user(who).get(LIST))["items"]}


def company_of(card):
    return card["company"], card["company_source"], card["company_note"]


# ── who the box describes ───────────────────────────────────────────────────────────────────────────
def test_the_box_beats_the_domain_guess_for_the_contact_and_a_same_domain_recipient_not_another_domain(
        bd_seeded, bd_as_user, provide):
    provide(proposal("p-1", "Prairie Switch Partners", PAT, PM, GC))
    got = cards(bd_as_user)
    assert company_of(got[PAT]) == ("Prairie Switch Partners", "intake", None)
    assert company_of(got[PM]) == ("Prairie Switch Partners", "intake", None)
    # another domain: the box is not theirs, the email's guess stands
    assert company_of(got[GC]) == ("Brightwater", "email", None)


def test_the_box_beats_a_bd_account_on_the_domain_too(bd_seeded, bd_as_user, provide):
    """The domain says Bluestem Logistics (16 has people there); the project says the company outright."""
    provide(proposal("p-1", "Bluestem Cold Chain", JO))
    assert company_of(cards(bd_as_user)[JO]) == ("Bluestem Cold Chain", "intake", None)


def test_a_box_naming_a_bd_account_says_it_is_already_in_bd(bd_seeded, bd_as_user, provide):
    """Looked up like any company name, cleaned as Likely duplicate accounts cleans names: shown as typed,
    the note names the account as BD has it."""
    provide(proposal("p-1", "Cedarcrest Concrete", PAT))
    assert company_of(cards(bd_as_user)[PAT]) == ("Cedarcrest Concrete", "intake",
                                                  "Cedar Crest Concrete is already in BD")


def test_free_mail_the_contacts_box_is_theirs_but_free_mail_is_never_a_shared_domain(bd_seeded, bd_as_user,
                                                                                      provide):
    provide(proposal("p-9", "Owner Storage LLC", SAM, KIM))
    got = cards(bd_as_user)
    assert company_of(got[SAM]) == ("Owner Storage LLC", "intake", None)
    assert company_of(got[KIM]) == (None, "none", None)


def test_a_recipient_at_the_contacts_domain_on_another_proposal_does_not_get_this_ones_box(bd_seeded, bd_as_user,
                                                                                          provide):
    """The box is one proposal's: it reaches the same-domain people OF THAT PROPOSAL only."""
    provide(proposal("p-1", "Prairie Switch Partners", PAT)
            + [row(PM, project_id="p-2", company=None, is_contact=False)]
            + proposal("p-3", "Riverbend Co", "owner@riverbend.example.com", PM))
    got = cards(bd_as_user)
    # PM is on p-3, whose box describes riverbend people only; p-1's box describes switchgrass people,
    # but PM is not on p-1. Neither box is PM's.
    assert company_of(got[PM]) == ("Switchgrass", "email", None)
    assert company_of(got["owner@riverbend.example.com"]) == ("Riverbend Co", "intake", None)


def test_the_box_reaches_the_contacts_colleagues_when_the_contact_was_not_a_recipient(bd_seeded, bd_as_user,
                                                                                     provide):
    """The intake's contact is pat@, but the proposal went to pm@ and est@: the box still describes the
    people at pat's domain (the spec's "a recipient at the same non-free email domain")."""
    provide(proposal_without_its_contact("p-1", "Prairie Switch Partners", PAT, PM, GC))
    got = cards(bd_as_user)
    assert PAT not in got
    assert company_of(got[PM]) == ("Prairie Switch Partners", "intake", None)
    assert company_of(got[GC]) == ("Brightwater", "email", None)


def test_a_free_mail_contact_who_was_not_a_recipient_shares_the_box_with_nobody(bd_seeded, bd_as_user, provide):
    provide(proposal_without_its_contact("p-9", "Owner Storage LLC", SAM, KIM))
    assert company_of(cards(bd_as_user)[KIM]) == (None, "none", None)


@pytest.mark.parametrize("blank", [None, ""])
def test_leaving_the_box_blank_changes_nothing(bd_seeded, bd_as_user, provide, blank):
    provide(proposal("p-1", blank, PAT, PM, JO))
    got = cards(bd_as_user)
    assert company_of(got[PAT]) == ("Switchgrass", "email", None)
    assert company_of(got[PM]) == ("Switchgrass", "email", None)
    assert company_of(got[JO]) == ("Bluestem Logistics", "bd", "Bluestem Logistics is already in BD")


def test_rows_with_no_company_keys_at_all_read_as_before(bd_seeded, bd_as_user, provide):
    """A provider row from before #1030 (no `company`, no `is_contact`) is a card with no box."""
    bare = row(PAT, project_id="p-1")
    del bare["company"], bare["is_contact"]
    provide([bare])
    assert company_of(cards(bd_as_user)[PAT]) == ("Switchgrass", "email", None)


def test_the_newest_proposal_with_a_box_for_the_person_wins(bd_seeded, bd_as_user, provide):
    provide(proposal("p-old", "Old Name Co", PAT, sent_at="2026-09-01T15:00:00+00:00")
            + proposal("p-mid", "Prairie Switch Partners", PAT, sent_at="2026-10-01T15:00:00+00:00")
            + proposal("p-new", None, PAT, sent_at="2026-10-30T15:00:00+00:00"))
    assert company_of(cards(bd_as_user)[PAT]) == ("Prairie Switch Partners", "intake", None)


def test_a_company_typed_on_the_card_beats_the_box(bd_seeded, bd_as_user, provide):
    provide(proposal("p-1", "Prairie Switch Partners", PAT))
    item = ok(bd_as_user("salesperson").post(EDIT, json={"email": PAT, "company": "Grassland Co"}))["item"]
    assert company_of(item) == ("Grassland Co", "typed", None)
    assert company_of(cards(bd_as_user)[PAT]) == ("Grassland Co", "typed", None)
    # clearing what was typed brings the box back
    item = ok(bd_as_user("salesperson").post(EDIT, json={"email": PAT, "company": None}))["item"]
    assert company_of(item) == ("Prairie Switch Partners", "intake", None)


# ── Add to BD ───────────────────────────────────────────────────────────────────────────────────────
def test_add_makes_the_contact_at_the_boxs_company_and_keeps_its_source_on_added(bd_seeded, bd_db, bd_as_user,
                                                                                provide):
    provide(proposal("p-1", "Prairie Switch Partners", PAT, name="Pat Owner"))
    body = ok(bd_as_user("salesperson").post(ADD, json={"email": PAT}), 201)
    contact = bd_db.execute("select c.name from bd.contacts k join bd.companies c on c.id = k.company_id"
                            " where k.email_lower = %s", (PAT,)).fetchone()
    assert contact["name"] == "Prairie Switch Partners"
    assert company_of(body["item"]) == ("Prairie Switch Partners", "intake", None)
    assert company_of(cards(bd_as_user)[PAT]) == ("Prairie Switch Partners", "intake", None)


def test_add_with_a_box_naming_a_bd_account_joins_that_account(bd_seeded, bd_db, bd_as_user, provide):
    before = bd_db.execute("select count(*) as n from bd.companies").fetchone()["n"]
    provide(proposal("p-1", "Cedarcrest Concrete", PAT, name="Pat Owner"))
    ok(bd_as_user("salesperson").post(ADD, json={"email": PAT}), 201)
    made = bd_db.execute("select company_id from bd.contacts where email_lower = %s", (PAT,)).fetchone()
    assert made["company_id"] == 15
    assert bd_db.execute("select count(*) as n from bd.companies").fetchone()["n"] == before


# ── privacy ─────────────────────────────────────────────────────────────────────────────────────────
def test_the_box_never_reaches_a_log(bd_seeded, bd_as_user, provide, caplog):
    provide(proposal("p-1", "Prairie Switch Partners", PAT, PM, name="Pat Owner"))
    with caplog.at_level(logging.DEBUG):
        cards(bd_as_user)
        ok(bd_as_user("salesperson").post(ADD, json={"email": PAT}), 201)
    text = caplog.text
    for secret in ("Prairie Switch Partners", PAT, PM):
        assert secret not in text, secret
