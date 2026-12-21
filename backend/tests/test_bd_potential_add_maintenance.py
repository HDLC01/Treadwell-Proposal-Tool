"""Potential BD 2/3 (#1091, spec #1089): Add as maintenance beside Add to BD. At the HTTP seam: the real app, a
real Postgres, the proposal side faked at the provider BD holds (bd/sent_proposals.py), as
tests/test_bd_potential_add.py does.

    POST /api/bd/review/candidates/add     body {email, owner_id?, as_maintenance?}

  * A company NOT in BD: as_maintenance makes the company with the person under it in the Maintenance
    category (that is what makes an account a Maintenance account), with the Maintenance default follow-up,
    on the Contacts page's Maintenance tab; account type and industry blank.
  * A company ALREADY in BD (any kind): the choice is ignored and the person joins the account as it is,
    taking its kind (BD when anyone there is on the BD tab, else Maintenance). The list carries that kind on
    the card (`account_kind`), so the page shows one "Add to <Company>" with a note naming it.
  * Everything else is Add to BD's: roles, owner rule, Possible duplicate flag, lead source, source, history
    line, last quote date, 404 / 409 words and the Archived-account refusal.
  * The decision's snapshot keeps the kind (`added_as`), so the Added card says which kind with the
    proposal side down too.

The fixture seed (bd/ops/fixture_seed.py), Wed 2026-11-04, so the window opens on Thu 2026-08-06, Central.
    BD logins: 1 Avery Quill and 2 Blair Fenn (salespeople), 3 Casey Moret (assistant), 4 Devon Hale
    (manager), 5 Emery Stoll (admin), 6 Frankie Oduya (super admin).
    16 Bluestem Logistics: a BD account (27 Lena Ortiz first), people at bluestem.example.com.
    17 Kaw Valley Cold Storage: a Maintenance account (30 Hal Brecken, 31 Nora Lindqvist), kawvalley.example.com.
Everything is made up: example.com addresses, 555-01xx phones.
"""
from __future__ import annotations

import logging
import threading

import pytest

from bd import db, sent_proposals

LIST = "/api/bd/review/candidates"
EDIT = LIST + "/edit"
ADD = LIST + "/add"
NOT_ON_LIST = "That person is not on the review list."
MIA = "mia.thornton@switchgrass.example.com"      # a new company, Switchgrass
LEE = "lee.tran@switchgrass.example.com"          # the same new company
JO = "jo.park@bluestem.example.com"               # Bluestem Logistics, a BD account
PAT = "pat.lund@kawvalley.example.com"            # Kaw Valley Cold Storage, a Maintenance account
ANN = "ann.roe@kawriver.example.com"              # no name on the proposal
SAM = "sam.owner@gmail.com"                       # free mail: no company
BLUESTEM, KAW = 16, 17
AVERY, BLAIR, CASEY, DEVON, EMERY, FRANKIE = 1, 2, 3, 4, 5, 6


def row(email, sent_at="2026-10-20T15:00:00+00:00", **kw):
    out = {"project_id": kw.pop("project_id", "p-" + str(sent_at)[:10]), "project_name": "Warehouse 2 Sealer",
           "scope_name": None, "pipeline": "direct", "bid": 42800.0, "sent_at": sent_at, "outcome": "Waiting",
           "email": email, "name": None, "phone": None}
    out.update(kw)
    return out


ROWS = [
    row(MIA, "2026-09-02T15:00:00+00:00", project_id="p-2", project_name="Shop Floor", name="Mia Thornton"),
    # Mia's newest: late on Oct 16 in Central (01:30 UTC on the 17th), so her last quote date is the 16th
    row(MIA, "2026-10-17T01:30:00+00:00", project_id="p-1", project_name="Warehouse 2 Sealer", name="Mia Thornton",
        phone="816-555-0182", outcome="Won"),
    row(LEE, "2026-10-18T15:00:00+00:00", project_id="p-5", project_name="Mezzanine", name="Lee Tran"),
    row(JO, "2026-10-25T15:00:00+00:00", project_id="p-8", project_name="Dock Floor", name="Jo Park",
        phone="913-555-0150"),
    row(PAT, "2026-10-26T15:00:00+00:00", project_id="p-6", project_name="Freezer Floor", name="Pat Lund",
        phone="785-555-0160"),
    row(ANN, "2026-10-01T15:00:00+00:00", project_id="p-4", project_name="Clinic Lobby"),
    row(SAM, "2026-10-24T15:00:00+00:00", project_id="p-9", project_name="Owner Storage", name="Sam Owner"),
]


class FakeProvider:
    def __init__(self, rows=(), freshness="live"):
        self.rows, self.freshness = list(rows), freshness

    def __call__(self, since=None, project_id=None):
        return {"rows": [dict(r) for r in self.rows if project_id is None or r["project_id"] == project_id],
                "freshness": self.freshness}


@pytest.fixture
def provide(monkeypatch):
    def _set(rows=ROWS, **kw):
        monkeypatch.setattr(sent_proposals, "_PROVIDER", FakeProvider(rows, **kw))
    monkeypatch.setattr(sent_proposals, "_PROVIDER", None)
    return _set


def ok(r, status=200):
    assert r.status_code == status, r.text
    body = r.json()
    assert body["ok"] is True, body
    return body


def add(bd_as_user, email, who="salesperson", **extra):
    return bd_as_user(who).post(ADD, json=dict({"email": email}, **extra))


def add_mt(bd_as_user, email, who="salesperson", **extra):
    return add(bd_as_user, email, who, as_maintenance=True, **extra)


def card(bd_as_user, email, who="salesperson"):
    items = [i for i in ok(bd_as_user(who).get(LIST))["items"] if i["email"] == email]
    return items[0] if items else None


def contact(bd_db, email):
    rows = bd_db.execute("select * from bd.contacts where email_lower = %s order by id", (email,)).fetchall()
    assert len(rows) == 1, rows
    return rows[0]


def count(bd_db, table):
    return bd_db.execute("select count(*) as n from bd." + table).fetchone()["n"]


def stored(bd_db, email):
    return bd_db.execute("select * from bd.potential_contacts where email = %s", (email,)).fetchone()


def tab_ids(bd_as_user, tab):
    return {a["id"] for a in ok(bd_as_user("manager").get("/api/bd/contacts/accounts?category=" + tab))["items"]}


def tab_people(bd_as_user, tab):
    return {c["id"] for c in ok(bd_as_user("manager").get("/api/bd/contacts?limit=500&category=" + tab))["items"]}


# ── a company not in BD yet ───────────────────────────────────────────────────────────────────────
def test_add_as_maintenance_on_a_new_company_makes_one_maintenance_account(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    people, accounts = count(bd_db, "contacts"), count(bd_db, "companies")
    body = ok(add_mt(bd_as_user, MIA), 201)
    assert (count(bd_db, "contacts"), count(bd_db, "companies")) == (people + 1, accounts + 1), "exactly one of each"
    c = contact(bd_db, MIA)
    co = bd_db.execute("select * from bd.companies where id = %s", (c["company_id"],)).fetchone()
    assert (c["category"], c["frequency_per_year"], c["lead_source"], c["source"], c["owner_id"], co["name"],
            c["name"], c["phone"], c["last_quote_date"].isoformat()) == (
        "maintenance", 3, "Proposal", "proposal_tool", AVERY, "Switchgrass", "Mia Thornton", "816-555-0182",
        "2026-10-16")
    assert (c["account_type"], c["industry"], co["industry"]) == (None, None, None), "left blank"
    events = bd_db.execute("select kind, actor_id, detail from bd.events where contact_id = %s", (c["id"],)).fetchall()
    assert [(e["kind"], e["actor_id"], e["detail"]) for e in events] == [
        ("added_from_quote", AVERY, "Added from a proposal: Warehouse 2 Sealer")]
    assert body["contact"]["category"] == "maintenance" and body["contact"]["id"] == c["id"]
    item = body["item"]
    assert (item["state"], item["added_as"], item["added_by"], item["contact"]) == (
        "added", "maintenance", {"id": AVERY, "name": "Avery Quill"}, {"id": c["id"], "name": "Mia Thornton"})
    # the Contacts page: on the Maintenance tab, not the BD tab
    assert c["company_id"] in tab_ids(bd_as_user, "maintenance")
    assert c["company_id"] not in tab_ids(bd_as_user, "bd")
    assert c["id"] in tab_people(bd_as_user, "maintenance") and c["id"] not in tab_people(bd_as_user, "bd")


def test_the_maintenance_follow_up_is_whatever_the_admins_set(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    ok(bd_as_user("super_admin").put("/api/bd/admin/settings", json={"default_frequency": {"maintenance": 6}}))
    ok(add_mt(bd_as_user, MIA), 201)
    assert contact(bd_db, MIA)["frequency_per_year"] == 6


def test_a_plain_add_on_a_new_company_is_still_a_bd_account(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    item = ok(add(bd_as_user, MIA), 201)["item"]
    c = contact(bd_db, MIA)
    assert (c["category"], item["added_as"]) == ("bd", "bd")
    assert c["company_id"] in tab_ids(bd_as_user, "bd") and c["company_id"] not in tab_ids(bd_as_user, "maintenance")


@pytest.mark.parametrize("choice", [False, None], ids=["false", "null"])
def test_as_maintenance_false_or_null_is_a_plain_add(bd_seeded, bd_db, bd_as_user, provide, choice):
    provide()
    ok(add(bd_as_user, MIA, as_maintenance=choice), 201)
    assert contact(bd_db, MIA)["category"] == "bd"


@pytest.mark.parametrize("choice", ["yes", 1, "true", [], {}], ids=["yes", "one", "text-true", "list", "object"])
def test_as_maintenance_must_be_true_or_false(bd_seeded, bd_db, bd_as_user, provide, choice):
    provide()
    before = count(bd_db, "contacts")
    r = add(bd_as_user, MIA, as_maintenance=choice)
    assert r.status_code == 400 and r.json()["fields"] == {"as_maintenance": "Use true or false."}, r.text
    assert count(bd_db, "contacts") == before and stored(bd_db, MIA) is None


def test_a_second_person_at_the_new_maintenance_account_joins_it_as_maintenance(bd_seeded, bd_db, bd_as_user, provide):
    """Once Mia made Switchgrass a Maintenance account, Lee's card names it with its kind, and a plain add
    puts Lee there as maintenance too: one company, never split across the two tabs."""
    provide()
    ok(add_mt(bd_as_user, MIA), 201)
    lee = card(bd_as_user, LEE)
    assert (lee["company_note"], lee["account_kind"]) == ("Switchgrass is already in BD", "maintenance")
    item = ok(add(bd_as_user, LEE), 201)["item"]
    assert item["added_as"] == "maintenance"
    assert contact(bd_db, LEE)["category"] == "maintenance"
    assert contact(bd_db, LEE)["company_id"] == contact(bd_db, MIA)["company_id"]
    assert len(bd_db.execute("select id from bd.companies where name = 'Switchgrass'").fetchall()) == 1


# ── a company already in BD: joined as it is ──────────────────────────────────────────────────────
@pytest.mark.parametrize("as_mt", [True, False], ids=["as-maintenance", "plain"])
def test_at_a_bd_account_either_button_makes_a_bd_person_there(bd_seeded, bd_db, bd_as_user, provide, as_mt):
    provide()
    accounts = count(bd_db, "companies")
    item = ok(add(bd_as_user, JO, as_maintenance=as_mt), 201)["item"]
    c = contact(bd_db, JO)
    assert (c["company_id"], c["category"], item["added_as"]) == (BLUESTEM, "bd", "bd")
    assert count(bd_db, "companies") == accounts, "no second company"


@pytest.mark.parametrize("as_mt", [True, False], ids=["as-maintenance", "plain"])
def test_at_a_maintenance_account_either_button_makes_a_maintenance_person_there(bd_seeded, bd_db, bd_as_user,
                                                                                 provide, as_mt):
    provide()
    accounts = count(bd_db, "companies")
    item = ok(add(bd_as_user, PAT, as_maintenance=as_mt), 201)["item"]
    c = contact(bd_db, PAT)
    assert (c["company_id"], c["category"], c["frequency_per_year"], item["added_as"]) == (
        KAW, "maintenance", 3, "maintenance")
    assert count(bd_db, "companies") == accounts, "no second company"
    assert c["id"] in tab_people(bd_as_user, "maintenance")


def test_an_account_with_bd_and_maintenance_people_is_a_bd_account(bd_seeded, bd_db, bd_as_user, provide):
    """The kind is the tab the Contacts page shows it on: BD when anyone there is on the BD tab."""
    provide()
    bd_db.execute("update bd.contacts set category = 'bd' where id = 30")      # Hal at Kaw Valley
    assert card(bd_as_user, PAT)["account_kind"] == "bd"
    ok(add_mt(bd_as_user, PAT), 201)
    assert contact(bd_db, PAT)["category"] == "bd"


def test_an_account_with_nobody_at_it_takes_the_choice(bd_seeded, bd_db, bd_as_user, provide):
    """An account everyone was deleted from is on no tab: the card has no kind (both buttons), and the
    person joins the account with the category pressed."""
    provide()
    sw = bd_db.execute("insert into bd.companies (name, normalized_name) values ('Switchgrass', 'switchgrass')"
                       " returning id").fetchone()["id"]
    mia = card(bd_as_user, MIA)
    assert (mia["company_note"], mia["account_kind"]) == ("Switchgrass is already in BD", None)
    ok(add_mt(bd_as_user, MIA), 201)
    assert (contact(bd_db, MIA)["company_id"], contact(bd_db, MIA)["category"]) == (sw, "maintenance")


# ── the list carries the account's kind ───────────────────────────────────────────────────────────
def test_the_list_names_the_kind_of_an_account_already_in_bd(bd_seeded, bd_as_user, provide):
    provide()
    for who in ("salesperson", "manager"):
        items = {i["email"]: i for i in ok(bd_as_user(who).get(LIST))["items"]}
        assert {k: items[k]["account_kind"] for k in (MIA, JO, PAT, SAM)} == {
            MIA: None, JO: "bd", PAT: "maintenance", SAM: None}, who
        assert {k: items[k]["account_name"] for k in (MIA, JO, PAT, SAM)} == {
            MIA: None, JO: "Bluestem Logistics", PAT: "Kaw Valley Cold Storage", SAM: None}, who
        assert items[JO]["company_note"] == "Bluestem Logistics is already in BD"
        assert items[PAT]["company_note"] == "Kaw Valley Cold Storage is already in BD"
        assert all(i["added_as"] is None for i in items.values()), "nobody added yet"


def test_a_typed_company_that_is_an_account_gives_its_kind(bd_seeded, bd_as_user, provide):
    provide()
    item = ok(bd_as_user("salesperson").post(EDIT, json={"email": SAM, "company": "Kaw Valley Cold Storage"}))["item"]
    assert item["account_kind"] == "maintenance"


def test_a_company_spelled_another_way_gives_the_accounts_own_name(bd_seeded, bd_db, bd_as_user, provide):
    """Sam's typed "Kaw Valley Cold Storage LLC" is the account Kaw Valley Cold Storage: the card names the
    account the person will join, so the page's one button reads "Add to Kaw Valley Cold Storage"."""
    provide()
    item = ok(bd_as_user("salesperson").post(EDIT, json={"email": SAM, "company": "Kaw Valley Cold Storage LLC"}))["item"]
    assert (item["company"], item["account_name"], item["account_kind"]) == (
        "Kaw Valley Cold Storage LLC", "Kaw Valley Cold Storage", "maintenance")
    ok(add(bd_as_user, SAM), 201)
    assert (contact(bd_db, SAM)["company_id"], contact(bd_db, SAM)["category"]) == (KAW, "maintenance")


def test_an_archived_account_gives_no_kind(bd_seeded, bd_as_user, provide):
    provide()
    ok(bd_as_user("admin").post("/api/bd/contacts/accounts/%d/archive" % KAW, json={"archived": True}))
    pat = card(bd_as_user, PAT)
    assert (pat["archived_account"]["id"], pat["account_kind"], pat["account_name"]) == (KAW, None, None)


def test_an_added_card_has_no_kind_only_what_it_was_added_as(bd_seeded, bd_as_user, provide):
    provide()
    ok(add(bd_as_user, PAT), 201)
    pat = card(bd_as_user, PAT)
    assert (pat["state"], pat["account_kind"], pat["account_name"], pat["added_as"], pat["company_note"]) == (
        "added", None, None, "maintenance", None)


def test_the_drawer_list_carries_the_kind_too(bd_seeded, bd_as_user, provide):
    provide()
    items = ok(bd_as_user("salesperson").get(LIST + "?project_id=p-6"))["items"]
    assert [(i["email"], i["account_kind"]) for i in items] == [(PAT, "maintenance")]


# ── decided at the moment of the add ──────────────────────────────────────────────────────────────
def test_a_company_added_a_moment_earlier_is_joined_as_it_is(bd_seeded, bd_db, bd_as_user, provide):
    """Mia's card was read when Switchgrass was new (two buttons). Lee is added to BD first; Mia's Add as
    maintenance then joins Switchgrass as the BD account it now is."""
    provide()
    assert card(bd_as_user, MIA)["account_kind"] is None
    ok(add(bd_as_user, LEE, "admin"), 201)
    item = ok(add_mt(bd_as_user, MIA), 201)["item"]
    assert (contact(bd_db, MIA)["category"], item["added_as"]) == ("bd", "bd")
    assert len(bd_db.execute("select id from bd.companies where name = 'Switchgrass'").fetchall()) == 1


def test_a_company_being_made_while_the_add_runs_is_joined_as_it_is(bd_seeded, bd_db, bd_db_url, bd_as_user,
                                                                    provide):
    """While another transaction is making Switchgrass as a BD account (holding the company's lock), Mia's
    Add as maintenance waits for it, then joins it as BD: the kind is decided under the company's lock."""
    import _bd_db
    from bd import contacts_service, normalize

    provide()
    avery = bd_as_user("salesperson")
    holder = db.direct(_bd_db.app_login_url(bd_db_url), autocommit=False)
    answer = {}
    try:
        normalize.lock_company_name(holder, normalize.normalize_company("Switchgrass"))
        co = contacts_service.insert_company(holder, "Switchgrass", None, None)
        holder.execute("insert into contacts (company_id, name, email, category, owner_id, frequency_per_year,"
                       " source) values (%s, 'Lee Tran', %s, 'bd', 2, 4, 'manual')", (co["id"], LEE))
        t = threading.Thread(target=lambda: answer.setdefault("r", avery.post(ADD, json={"email": MIA,
                                                                                        "as_maintenance": True})))
        t.start()
        t.join(1.5)
        assert t.is_alive(), "the add waits on the company's lock"
        holder.commit()
        t.join(20)
    finally:
        holder.close()
    assert answer["r"].status_code == 201, answer["r"].text
    c = contact(bd_db, MIA)
    assert (c["company_id"], c["category"], answer["r"].json()["item"]["added_as"]) == (co["id"], "bd", "bd")


def _while_the_account_is_held(bd_db_url, bd_as_user, company_id, change, email, **body):
    """Another transaction holds the account's row (as an add or a company move does: lock_companies) and
    runs `change` on it; the add for `email` starts meanwhile, must wait for it, and runs after it commits.
    Answers the add's response."""
    import _bd_db
    from bd import contacts_service

    avery = bd_as_user("salesperson")
    holder = db.direct(_bd_db.app_login_url(bd_db_url), autocommit=False)
    answer = {}
    try:
        contacts_service.lock_companies(holder, [company_id])
        change(holder)
        t = threading.Thread(target=lambda: answer.setdefault("r", avery.post(ADD, json=dict({"email": email},
                                                                                             **body))))
        t.start()
        t.join(1.5)
        assert t.is_alive(), "the add waits on the account's row"
        holder.commit()
        t.join(20)
    finally:
        holder.close()
    assert answer["r"].status_code == 201, answer["r"].text
    return answer["r"]


def test_two_adds_at_an_account_with_nobody_at_it_never_split_it(bd_seeded, bd_db, bd_db_url, bd_as_user,
                                                                  provide):
    """Switchgrass is an account with nobody at it. While Lee's Add as maintenance holds it, Mia's plain Add
    waits, then joins it as the Maintenance account it now is: one account is never BD and Maintenance."""
    provide()
    sw = bd_db.execute("insert into bd.companies (name, normalized_name) values ('Switchgrass', 'switchgrass')"
                       " returning id").fetchone()["id"]
    assert card(bd_as_user, MIA)["account_kind"] is None
    r = _while_the_account_is_held(
        bd_db_url, bd_as_user, sw,
        lambda h: h.execute("insert into contacts (company_id, name, email, category, owner_id, frequency_per_year,"
                            " source) values (%s, 'Lee Tran', %s, 'maintenance', 1, 3, 'proposal_tool')", (sw, LEE)),
        MIA)
    c = contact(bd_db, MIA)
    assert (c["company_id"], c["category"], r.json()["item"]["added_as"]) == (sw, "maintenance", "maintenance")


def test_an_add_during_a_company_move_joins_the_account_as_it_was_moved(bd_seeded, bd_db, bd_db_url, bd_as_user,
                                                                       provide):
    """Bluestem is being moved to Maintenance (the move holds its row). Jo's plain Add waits, then joins it as
    the Maintenance account it now is, so the move is never partly undone by a BD person landing after it."""
    provide()
    assert card(bd_as_user, JO)["account_kind"] == "bd"
    r = _while_the_account_is_held(
        bd_db_url, bd_as_user, BLUESTEM,
        lambda h: h.execute("update contacts set category = 'maintenance' where company_id = %s", (BLUESTEM,)),
        JO)
    c = contact(bd_db, JO)
    assert (c["company_id"], c["category"], r.json()["item"]["added_as"]) == (BLUESTEM, "maintenance", "maintenance")


# ── Add to BD's rules ─────────────────────────────────────────────────────────────────────────────
def test_the_possible_duplicate_flag_is_add_to_bds(bd_seeded, bd_db, bd_as_user, provide):
    """Pat joins Kaw Valley, where Hal Brecken (30) and Nora Lindqvist (31) are: Add contact's flag names them."""
    provide()
    body = ok(add_mt(bd_as_user, PAT), 201)
    c = contact(bd_db, PAT)
    assert (c["duplicate_of"], c["duplicate_reason"]) == (30, "Same company name")
    assert [(d["contact_id"], d["reason"]) for d in body["possible_duplicates"]] == [
        (30, "Same company name"), (31, "Same company name")]
    mia = ok(add_mt(bd_as_user, MIA), 201)
    assert mia["possible_duplicates"] == [] and contact(bd_db, MIA)["duplicate_of"] is None


@pytest.mark.parametrize("first,second", [(True, True), (True, False), (False, True)],
                         ids=["maintenance-twice", "maintenance-then-bd", "bd-then-maintenance"])
def test_a_second_press_is_409_and_makes_nothing(bd_seeded, bd_db, bd_as_user, provide, first, second):
    provide()
    ok(add(bd_as_user, MIA, as_maintenance=first), 201)
    for who in ("salesperson", "assistant", "admin"):
        r = add(bd_as_user, MIA, who, as_maintenance=second)
        assert r.status_code == 409 and r.json()["message"] == "Already added to BD.", r.text
    assert contact(bd_db, MIA)["category"] == ("maintenance" if first else "bd")


def test_two_presses_at_once_make_one_contact(bd_seeded, bd_db, bd_db_url, bd_as_user, provide):
    import _bd_db
    from bd import potential_contacts

    provide()
    callers = [bd_as_user("salesperson"), bd_as_user("admin")]
    holder = db.direct(_bd_db.app_login_url(bd_db_url), autocommit=False)
    answers = {}
    try:
        holder.execute("select pg_advisory_xact_lock(%s::integer, hashtext(%s::text))",
                       (potential_contacts.PERSON_LOCK_NS, MIA))
        threads = [threading.Thread(target=lambda i=i, c=c: answers.setdefault(
            i, c.post(ADD, json={"email": MIA, "as_maintenance": True}))) for i, c in enumerate(callers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(1.5)
        holder.rollback()
        for t in threads:
            t.join(20)
    finally:
        holder.close()
    assert sorted(a.status_code for a in answers.values()) == [201, 409]
    contact(bd_db, MIA)


@pytest.mark.parametrize("email,fields", [
    (ANN, {"name": "Type the person's name."}),
    (SAM, {"company": "Pick or type a company."}),
], ids=["no-name", "no-company"])
def test_a_blank_name_or_company_is_400_with_add_contacts_words(bd_seeded, bd_db, bd_as_user, provide, email, fields):
    provide()
    people, accounts = count(bd_db, "contacts"), count(bd_db, "companies")
    r = add_mt(bd_as_user, email)
    assert r.status_code == 400 and r.json()["fields"] == fields, r.text
    assert (count(bd_db, "contacts"), count(bd_db, "companies")) == (people, accounts)
    assert stored(bd_db, email) is None


@pytest.mark.parametrize("email,company,name", [
    (PAT, KAW, "Kaw Valley Cold Storage"),           # a new person at an Archived Maintenance account
    (JO, BLUESTEM, "Bluestem Logistics"),            # a new person at an Archived BD account
])
def test_a_person_at_an_archived_account_is_409_restore_first_and_nothing_is_written(bd_seeded, bd_db, bd_as_user,
                                                                                    provide, email, company, name):
    provide()
    ok(bd_as_user("admin").post("/api/bd/contacts/accounts/%d/archive" % company, json={"archived": True}))
    people, accounts = count(bd_db, "contacts"), count(bd_db, "companies")
    when = bd_db.execute("select archived_at from bd.companies where id = %s", (company,)).fetchone()["archived_at"]
    for who, extra in (("salesperson", {}), ("admin", {"owner_id": AVERY})):
        r = add_mt(bd_as_user, email, who, **extra)
        assert r.status_code == 409 and r.json()["message"] == "Restore %s first." % name, r.text
        assert set(r.json()["fields"]) == {"company"}
    assert (count(bd_db, "contacts"), count(bd_db, "companies")) == (people, accounts)
    assert stored(bd_db, email) is None
    assert bd_db.execute("select archived_at from bd.companies where id = %s", (company,)).fetchone()["archived_at"] == when


def test_a_person_not_on_the_list_is_404(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    r = add_mt(bd_as_user, "nobody@else.example.com")
    assert r.status_code == 404 and r.json()["message"] == NOT_ON_LIST, r.text
    provide([], freshness="offline")
    r = add_mt(bd_as_user, MIA)
    assert r.status_code == 404 and r.json()["message"] == NOT_ON_LIST, r.text
    assert count(bd_db, "potential_contacts") == 0


def test_a_manager_is_403_and_nothing_is_written(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    before = count(bd_db, "contacts")
    assert add_mt(bd_as_user, MIA, "manager").status_code == 403
    assert count(bd_db, "contacts") == before and stored(bd_db, MIA) is None


@pytest.mark.parametrize("who,extra,owner", [
    ("salesperson", {}, AVERY),
    ("assistant", {}, AVERY),                          # no owner named: the first active salesperson (#1090)
    ("admin", {}, AVERY),
    ("assistant", {"owner_id": BLAIR}, BLAIR),
    ("admin", {"owner_id": BLAIR}, BLAIR),
    ("admin", {"owner_id": EMERY}, EMERY),             # an admin may name themselves
], ids=["salesperson", "assistant", "admin", "assistant-picks", "admin-picks", "admin-self"])
def test_who_may_press_it_and_who_owns_the_person(bd_seeded, bd_db, bd_as_user, provide, who, extra, owner):
    provide()
    ok(add_mt(bd_as_user, MIA, who, **extra), 201)
    c = contact(bd_db, MIA)
    assert (c["owner_id"], c["category"]) == (owner, "maintenance")


@pytest.mark.parametrize("who,owner", [("salesperson", BLAIR), ("assistant", EMERY), ("admin", DEVON)],
                         ids=["salesperson-other", "assistant-admin", "admin-manager"])
def test_an_owner_the_rule_refuses_is_400_and_nothing_is_written(bd_seeded, bd_db, bd_as_user, provide, who, owner):
    provide()
    before = count(bd_db, "contacts")
    r = add_mt(bd_as_user, MIA, who, owner_id=owner)
    assert r.status_code == 400 and set(r.json()["fields"]) == {"owner_id"}, r.text
    assert count(bd_db, "contacts") == before and stored(bd_db, MIA) is None


# ── the Added card says which kind ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("email,as_mt,kind", [
    (MIA, True, "maintenance"), (MIA, False, "bd"), (PAT, False, "maintenance"), (JO, True, "bd")],
    ids=["new-maintenance", "new-bd", "maintenance-account", "bd-account"])
def test_the_snapshot_keeps_the_kind_and_the_added_card_reads_it_with_the_provider_down(bd_seeded, bd_db, bd_as_user,
                                                                                       provide, email, as_mt, kind):
    provide()
    live = ok(add(bd_as_user, email, as_maintenance=as_mt), 201)["item"]
    assert live["added_as"] == kind
    snap = stored(bd_db, email)["snapshot"]
    assert snap["added_as"] == kind and "email" not in snap and "phone" not in snap
    provide([], freshness="offline")
    body = ok(bd_as_user("manager").get(LIST))
    assert body["freshness"] == "offline"
    item = [i for i in body["items"] if i["email"] == email][0]
    assert (item["state"], item["added_as"], item["added_by"], item["contact"]) == (
        "added", kind, live["added_by"], live["contact"])


def test_an_add_made_before_this_ticket_reads_as_added_to_bd(bd_seeded, bd_db, bd_as_user, provide):
    """Every add before #1091 was a BD add, and its snapshot has no kind."""
    provide([], freshness="offline")
    bd_db.execute(
        "insert into bd.potential_contacts (email, state, contact_id, decided_by, decided_at, snapshot) values"
        " ('dana.whitlow@prairieridge.example.com', 'added', 21, 1, '2026-10-01 15:00+00', %s::jsonb)",
        ('{"name": "Dana Whitlow", "company": "Prairie Ridge Builders LLC", "proposals": []}',))
    dana = ok(bd_as_user("salesperson").get(LIST))["items"][0]
    assert (dana["state"], dana["added_as"]) == ("added", "bd")


# ── what is logged ────────────────────────────────────────────────────────────────────────────────
def test_an_add_as_maintenance_logs_no_email_phone_name_or_company(bd_seeded, bd_as_user, provide, caplog):
    caplog.set_level(logging.DEBUG)
    provide()
    ok(add_mt(bd_as_user, MIA), 201)
    ok(add_mt(bd_as_user, PAT, "admin", owner_id=BLAIR), 201)
    ok(add_mt(bd_as_user, JO, "assistant"), 201)
    add_mt(bd_as_user, MIA)                    # 409
    add_mt(bd_as_user, SAM)                    # 400
    ok(bd_as_user("manager").get(LIST))
    text = "\n".join(r.getMessage() for r in caplog.records).lower()
    assert "added" in text and "maintenance" in text, "an add logs that it happened, and as which kind"
    for secret in (MIA, PAT, JO, SAM, "816-555-0182", "8165550182", "785-555-0160", "913-555-0150", "thornton",
                   "pat lund", "jo park", "sam owner", "switchgrass", "kaw valley", "bluestem", "warehouse 2 sealer",
                   "freezer floor", "dock floor"):
        assert secret.lower() not in text, secret
