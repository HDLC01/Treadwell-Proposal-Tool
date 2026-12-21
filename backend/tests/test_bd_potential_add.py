"""Potential BD Contacts 5/9 (#1027, spec #1022): Add to BD turns a card into a BD contact, with lead source
Proposal. At the HTTP seam: the real app, a real Postgres, the proposal side faked at the provider BD holds
(bd/sent_proposals.py), as tests/test_bd_potential_corrections.py does.

    POST /api/bd/review/candidates/add     salesperson, assistant, admin. Body {email, owner_id?}

Add goes through BD's own create-contact path (contacts_service.create_contact): category BD, source
"proposal_tool", lead source "Proposal", the card's company found or created (joining the account the card
named when BD already has it), the card's email and phone, last quote date the person's latest send, a
history line "Added from a proposal: <project>" and the usual possible-duplicate flag. The owner is always
sent explicitly: a salesperson owns what they add; an admin's and an assistant's add naming no owner goes to
the first active salesperson by id (#1090; an admin's was the admin until then), and either may name any
active salesperson, an admin themselves too.

The fixture seed (bd/ops/fixture_seed.py), Wed 2026-11-04, so the window opens on Thu 2026-08-06, Central.
    BD logins: 1 Avery Quill and 2 Blair Fenn (salespeople), 3 Casey Moret (assistant), 4 Devon Hale
    (manager), 5 Emery Stoll (admin), 6 Frankie Oduya (super admin), 7 Gale Ward (a salesperson, turned
    off). Accounts: 14 Cedar Creek Concrete, 15 Cedar Crest Concrete, 16 Bluestem Logistics (27 Lena Ortiz,
    lena.ortiz@bluestem.example.com, 913-555-0107). 21 Dana Whitlow is dana.whitlow@prairieridge.example.com.
Everything is made up: example.com addresses, 555-01xx phones.
"""
from __future__ import annotations

import logging

import pytest

from bd import db, sent_proposals

LIST = "/api/bd/review/candidates"
EDIT = LIST + "/edit"
ADD = LIST + "/add"
NOT_ON_LIST = "That person is not on the review list."
MIA = "mia.thornton@switchgrass.example.com"
ELI = "eli.marchetti@brightwater.example.com"
JO = "jo.park@bluestem.example.com"
ANN = "ann.roe@kawriver.example.com"
SAM = "sam.owner@gmail.com"
AVERY, BLAIR, CASEY, DEVON, EMERY, FRANKIE, GALE = 1, 2, 3, 4, 5, 6, 7


def row(email, sent_at="2026-10-20T15:00:00+00:00", **kw):
    out = {"project_id": kw.pop("project_id", "p-" + str(sent_at)[:10]), "project_name": "Warehouse 2 Sealer",
           "scope_name": None, "pipeline": "direct", "bid": 42800.0, "sent_at": sent_at, "outcome": "Waiting",
           "email": email, "name": None, "phone": None}
    out.update(kw)
    return out


ROWS = [
    row(MIA, "2026-09-02T15:00:00+00:00", project_id="p-2", project_name="Shop Floor", name="Mia Thornton"),
    # Mia's newest: sent late on Oct 16 in Central (01:30 UTC on the 17th), so its date is the 16th
    row(MIA, "2026-10-17T01:30:00+00:00", project_id="p-1", project_name="Warehouse 2 Sealer", name="Mia Thornton",
        phone="816-555-0182", outcome="Won"),
    row(ELI, "2026-10-30T15:00:00+00:00", project_id="p-3", pipeline="gc", name="Eli Marchetti",
        project_name="Tasting Room Floor"),
    row(JO, "2026-10-25T15:00:00+00:00", project_id="p-8", project_name="Dock Floor", name="Jo Park",
        phone="913-555-0150"),
    row(ANN, "2026-10-01T15:00:00+00:00", project_id="p-4", project_name="Clinic Lobby"),        # no name
    row(SAM, "2026-10-24T15:00:00+00:00", project_id="p-9", project_name="Owner Storage", name="Sam Owner"),
]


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


def ok(r, status=200):
    assert r.status_code == status, r.text
    body = r.json()
    assert body["ok"] is True, body
    return body


def add(bd_as_user, body, who="salesperson"):
    if isinstance(body, str):
        body = {"email": body}
    return bd_as_user(who).post(ADD, json=body)


def listing(bd_as_user, who="salesperson"):
    return ok(bd_as_user(who).get(LIST))


def card(bd_as_user, email, who="salesperson"):
    items = [i for i in listing(bd_as_user, who)["items"] if i["email"] == email]
    return items[0] if items else None


def contacts_with(bd_db, email):
    return bd_db.execute("select * from bd.contacts where email_lower = %s order by id", (email,)).fetchall()


def everyone(bd_db):
    return bd_db.execute("select * from bd.contacts order by id").fetchall()


def companies(bd_db):
    return bd_db.execute("select * from bd.companies order by id").fetchall()


def stored(bd_db, email):
    return bd_db.execute("select * from bd.potential_contacts where email = %s", (email,)).fetchone()


def history(bd_db, contact_id):
    return bd_db.execute("select kind, actor_id, detail, data from bd.events where contact_id = %s order by id",
                         (contact_id,)).fetchall()


# ── Add by a salesperson ──────────────────────────────────────────────────────────────────────────
def test_add_by_a_salesperson_makes_exactly_one_contact_owned_by_them(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    before = len(everyone(bd_db))
    body = ok(add(bd_as_user, "  Mia.Thornton@Switchgrass.example.com "), 201)
    made = contacts_with(bd_db, MIA)
    assert len(made) == 1 and len(everyone(bd_db)) == before + 1, "exactly one new contact"
    c = made[0]
    co = bd_db.execute("select name, industry from bd.companies where id = %s", (c["company_id"],)).fetchone()
    assert (c["owner_id"], c["lead_source"], c["source"], c["category"], co["name"], c["email"], c["phone"],
            c["last_quote_date"].isoformat(), c["name"]) == (
        AVERY, "Proposal", "proposal_tool", "bd", "Switchgrass", MIA, "816-555-0182", "2026-10-16", "Mia Thornton")
    assert (c["industry"], c["account_type"]) == (None, None), "decided 15: both left blank"
    assert [(h["kind"], h["actor_id"], h["detail"]) for h in history(bd_db, c["id"])] == [
        ("added_from_quote", AVERY, "Added from a proposal: Warehouse 2 Sealer")], "the newest proposal names it"
    assert body["contact"]["id"] == c["id"] and body["contact"]["owner"] == {"id": AVERY, "name": "Avery Quill"}
    item = body["item"]
    assert (item["email"], item["state"], item["added_by"], item["contact"]) == (
        MIA, "added", {"id": AVERY, "name": "Avery Quill"}, {"id": c["id"], "name": "Mia Thornton"})
    assert item["decided_at"] and [p["project_id"] for p in item["proposals"]] == ["p-1", "p-2"]
    r = stored(bd_db, MIA)
    assert (r["state"], r["contact_id"], r["decided_by"]) == ("added", c["id"], AVERY)


def test_the_card_moves_to_added_for_everyone(bd_seeded, bd_as_user, provide):
    provide()
    ok(add(bd_as_user, MIA), 201)
    for who in ("salesperson", "assistant", "manager", "admin"):
        mia = card(bd_as_user, MIA, who)
        assert (mia["state"], mia["added_by"]["name"], mia["contact"]["name"]) == ("added", "Avery Quill",
                                                                                   "Mia Thornton"), who
    assert ok(bd_as_user("salesperson").get(LIST + "?state=to_review"))["total"] == 4
    assert [i["email"] for i in ok(bd_as_user("salesperson").get(LIST + "?state=added"))["items"]] == [MIA]


def test_what_was_typed_on_the_card_is_what_bd_gets(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    ok(bd_as_user("salesperson").post(EDIT, json={"email": ANN, "name": "Ann Roe", "company": "Kaw River Clinic",
                                                  "phone": "785-555-0144"}))
    ok(add(bd_as_user, ANN), 201)
    c = contacts_with(bd_db, ANN)[0]
    co = bd_db.execute("select name from bd.companies where id = %s", (c["company_id"],)).fetchone()
    assert (c["name"], co["name"], c["phone"]) == ("Ann Roe", "Kaw River Clinic", "785-555-0144")
    r = stored(bd_db, ANN)
    assert (r["name"], r["company"], r["phone"]) == ("Ann Roe", "Kaw River Clinic", "785-555-0144"), "kept"


# ── who owns it ───────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("who,owner", [("admin", AVERY), ("assistant", AVERY), ("super_admin", AVERY)])
def test_an_admin_or_an_assistant_naming_no_owner_gives_it_to_the_first_salesperson(bd_seeded, bd_db, bd_as_user,
                                                                                    provide, who, owner):
    """#1090: an admin's add with no owner named goes to the first active salesperson by id, as an
    assistant's always has (it was the admin themselves)."""
    provide()
    ok(add(bd_as_user, MIA, who), 201)
    assert contacts_with(bd_db, MIA)[0]["owner_id"] == owner


@pytest.mark.parametrize("who", ["admin", "assistant", "super_admin"])
def test_with_the_first_salespersons_login_off_no_owner_named_goes_to_the_next_by_id(bd_seeded, bd_db, bd_as_user,
                                                                                    provide, who):
    provide()
    bd_db.execute("update bd.users set active = false where id = %s", (AVERY,))
    ok(add(bd_as_user, MIA, who), 201)
    assert contacts_with(bd_db, MIA)[0]["owner_id"] == BLAIR


@pytest.mark.parametrize("who", ["admin", "assistant", "super_admin"])
def test_an_admin_or_an_assistant_may_name_any_active_salesperson(bd_seeded, bd_db, bd_as_user, provide, who):
    provide()
    ok(add(bd_as_user, {"email": MIA, "owner_id": BLAIR}, who), 201)
    assert contacts_with(bd_db, MIA)[0]["owner_id"] == BLAIR


def test_an_admin_may_name_themselves(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    ok(add(bd_as_user, {"email": MIA, "owner_id": EMERY}, "admin"), 201)
    assert contacts_with(bd_db, MIA)[0]["owner_id"] == EMERY


def test_a_salesperson_naming_themselves_is_fine(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    ok(add(bd_as_user, {"email": MIA, "owner_id": AVERY}), 201)
    assert contacts_with(bd_db, MIA)[0]["owner_id"] == AVERY


@pytest.mark.parametrize("who,owner", [
    ("admin", GALE),            # a salesperson whose login is off
    ("admin", DEVON),           # a manager
    ("admin", CASEY),           # an assistant
    ("admin", FRANKIE),         # another admin: only the admin themselves
    ("admin", 999),             # nobody
    ("admin", "Blair"),         # not an id
    ("admin", True),
    ("assistant", CASEY),       # the assistant themselves is no salesperson
    ("assistant", EMERY),       # an admin is no salesperson
    ("super_admin", EMERY),
    ("salesperson", BLAIR),     # a salesperson owns what they add
], ids=["off", "manager", "assistant", "other-admin", "nobody", "text", "bool", "assistant-self", "assistant-admin",
        "super-other-admin", "salesperson-other"])
def test_an_owner_who_is_not_an_active_salesperson_is_400_and_nothing_is_written(bd_seeded, bd_db, bd_as_user,
                                                                                 provide, who, owner):
    """Never the create path's silent first-salesperson default."""
    provide()
    before = everyone(bd_db)
    r = add(bd_as_user, {"email": MIA, "owner_id": owner}, who)
    assert r.status_code == 400 and set(r.json()["fields"]) == {"owner_id"}, r.text
    assert everyone(bd_db) == before
    assert stored(bd_db, MIA) is None


@pytest.mark.parametrize("who", ["assistant", "admin", "super_admin"])
def test_an_admin_or_an_assistant_with_no_active_salesperson_must_be_told(bd_seeded, bd_db, bd_as_user, provide, who):
    """#1090: an admin's add naming no owner is refused too now, with today's words, and nothing is written."""
    provide()
    bd_db.execute("update bd.users set active = false where role = 'salesperson'")
    r = add(bd_as_user, MIA, who)
    assert r.status_code == 400 and r.json()["fields"] == {"owner_id": "There is no active salesperson to own them."}, r.text
    assert contacts_with(bd_db, MIA) == [] and stored(bd_db, MIA) is None


def test_with_no_active_salesperson_an_admin_may_still_name_themselves(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    bd_db.execute("update bd.users set active = false where role = 'salesperson'")
    ok(add(bd_as_user, {"email": MIA, "owner_id": EMERY}, "admin"), 201)
    assert contacts_with(bd_db, MIA)[0]["owner_id"] == EMERY


# ── refusals ──────────────────────────────────────────────────────────────────────────────────────
def test_a_second_add_is_409_and_makes_no_second_contact(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    ok(add(bd_as_user, MIA), 201)
    for who in ("salesperson", "assistant", "admin"):
        r = add(bd_as_user, MIA, who)
        assert r.status_code == 409 and r.json()["message"] == "Already added to BD.", r.text
    assert len(contacts_with(bd_db, MIA)) == 1


def test_add_on_a_person_set_aside_is_409_with_its_words(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    bd_db.execute("insert into bd.potential_contacts (email, state, decided_by, decided_at)"
                  " values (%s, 'not_a_bd_contact', 1, bd_now())", (ELI,))
    r = add(bd_as_user, ELI)
    assert r.status_code == 409 and r.json()["message"] == "Already marked as not a BD contact.", r.text
    assert contacts_with(bd_db, ELI) == []


@pytest.mark.parametrize("email,fields", [
    (ANN, {"name": "Type the person's name."}),                 # a GC recipient with only an address
    (SAM, {"company": "Pick or type a company."}),              # free mail: no company guess
], ids=["no-name", "no-company"])
def test_a_blank_name_or_company_is_400_with_add_contacts_words(bd_seeded, bd_db, bd_as_user, provide, email, fields):
    provide()
    before = everyone(bd_db)
    r = add(bd_as_user, email)
    assert r.status_code == 400 and r.json()["fields"] == fields, r.text
    assert everyone(bd_db) == before and stored(bd_db, email) is None


@pytest.mark.parametrize("email", [
    "nobody@else.example.com",                       # never sent a proposal
    "dana.whitlow@prairieridge.example.com",         # already in BD
    "old@switchgrass.example.com",                   # sent before the 90 days
    "team@buildingconnected.com",                    # a relay: never listed
    "avery.quill@example.com",                       # a BD login's
])
def test_a_person_not_on_the_list_is_404(bd_seeded, bd_db, bd_as_user, provide, email):
    provide(ROWS + [row("dana.whitlow@prairieridge.example.com", project_id="p-6"),
                    row("old@switchgrass.example.com", "2026-07-01T15:00:00+00:00", project_id="p-0", name="Old"),
                    row("team@buildingconnected.com", project_id="p-7", name="Team"),
                    row("avery.quill@example.com", project_id="p-10", name="Avery")])
    before = everyone(bd_db)
    r = add(bd_as_user, email)
    assert r.status_code == 404 and r.json()["message"] == NOT_ON_LIST, r.text
    assert everyone(bd_db) == before
    assert bd_db.execute("select count(*) as n from bd.potential_contacts").fetchone()["n"] == 0


def test_with_the_proposal_list_down_nobody_can_be_added(bd_seeded, bd_db, bd_as_user, provide):
    provide([], freshness="offline")
    r = add(bd_as_user, MIA)
    assert r.status_code == 404 and r.json()["message"] == NOT_ON_LIST, r.text
    assert contacts_with(bd_db, MIA) == []


@pytest.mark.parametrize("body", [{}, {"email": "Mia <mia@switchgrass.example.com>"}, {"email": 7}, ["x"]],
                         ids=["no-email", "display-string", "not-text", "not-an-object"])
def test_a_bad_body_is_400(bd_seeded, bd_db, bd_as_user, provide, body):
    provide()
    r = bd_as_user("salesperson").post(ADD, json=body)
    assert r.status_code == 400, r.text
    assert contacts_with(bd_db, MIA) == []


# ── the company ───────────────────────────────────────────────────────────────────────────────────
def test_add_to_an_existing_account_joins_it_with_the_usual_duplicate_flag(bd_seeded, bd_db, bd_as_user, provide):
    """Jo's email domain is Bluestem Logistics' (Lena Ortiz, contact 27, and her colleagues): Jo joins
    account 16, no second company, and Add contact's possible-duplicate flag names the people there."""
    provide()
    before = companies(bd_db)
    at_bluestem = [r["id"] for r in bd_db.execute("select id from bd.contacts where company_id = 16"
                                                  " and archived_at is null order by id").fetchall()]
    body = ok(add(bd_as_user, JO), 201)
    c = contacts_with(bd_db, JO)[0]
    assert c["company_id"] == 16 and companies(bd_db) == before, "joined, nothing new made or changed"
    assert (c["duplicate_of"], c["duplicate_reason"]) == (27, "Same company name")
    assert [(d["contact_id"], d["reason"]) for d in body["possible_duplicates"]] == [
        (i, "Same company name") for i in at_bluestem]
    assert body["contact"]["duplicate_of"]["contact_id"] == 27
    assert c["industry"] is None, "decided 15: not the account's Warehousing"


def test_a_typed_company_that_cleans_to_an_account_joins_that_account(bd_seeded, bd_db, bd_as_user, provide):
    """ "Cedarcrest Concrete" is Cedar Crest Concrete (15) the way Likely duplicate accounts cleans names: the
    card says so, and Add joins it rather than making a near-copy."""
    provide()
    item = ok(bd_as_user("salesperson").post(EDIT, json={"email": ELI, "company": "Cedarcrest Concrete"}))["item"]
    assert item["company_note"] == "Cedar Crest Concrete is already in BD"
    before = companies(bd_db)
    ok(add(bd_as_user, ELI), 201)
    assert contacts_with(bd_db, ELI)[0]["company_id"] == 15 and companies(bd_db) == before


def test_add_to_a_new_company_creates_it_once(bd_seeded, bd_db, bd_as_user, provide):
    lee = "lee.tran@switchgrass.example.com"
    provide(ROWS + [row(lee, project_id="p-11", name="Lee Tran")])
    n = len(companies(bd_db))
    ok(add(bd_as_user, MIA), 201)
    ok(add(bd_as_user, lee), 201)
    made = bd_db.execute("select id, name from bd.companies where name = 'Switchgrass'").fetchall()
    assert len(made) == 1 and len(companies(bd_db)) == n + 1, "the second person joins the first's new account"
    assert {c["company_id"] for c in contacts_with(bd_db, MIA) + contacts_with(bd_db, lee)} == {made[0]["id"]}


def test_add_to_a_new_company_waits_for_the_company_lock(bd_seeded, bd_db_url, bd_as_user, provide):
    """The find-or-create of a new company takes the lock every find-or-create takes (Add contact, the
    import): while another transaction holds the name's lock, Add waits, then finishes."""
    import threading

    import _bd_db
    from bd import db as dbmod, normalize

    provide()
    avery = bd_as_user("salesperson")
    holder = dbmod.direct(_bd_db.app_login_url(bd_db_url), autocommit=False)
    answer = {}
    try:
        normalize.lock_company_name(holder, normalize.normalize_company("Switchgrass"))
        t = threading.Thread(target=lambda: answer.setdefault("r", avery.post(ADD, json={"email": MIA})))
        t.start()
        t.join(1.5)
        assert t.is_alive(), "Add waits while someone else is making the same company"
        holder.rollback()
        t.join(20)
    finally:
        holder.close()
    assert answer["r"].status_code == 201, answer["r"].text


def test_two_adds_of_one_person_at_once_make_one_contact(bd_seeded, bd_db, bd_db_url, bd_as_user, provide):
    """Nobody has decided about Mia yet, so there is no row to lock: Add takes a lock per person. While
    another transaction holds it, both presses wait; once it is let go, one adds her and the other is told
    she is already added."""
    import threading

    import _bd_db
    from bd import db as dbmod, potential_contacts

    provide()
    callers = [bd_as_user("salesperson"), bd_as_user("admin")]
    holder = dbmod.direct(_bd_db.app_login_url(bd_db_url), autocommit=False)
    answers = {}
    try:
        holder.execute("select pg_advisory_xact_lock(%s::integer, hashtext(%s::text))",
                       (potential_contacts.PERSON_LOCK_NS, MIA))
        threads = [threading.Thread(target=lambda i=i, c=c: answers.setdefault(i, c.post(ADD, json={"email": MIA})))
                   for i, c in enumerate(callers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(1.5)
        assert all(t.is_alive() for t in threads), "both presses wait on the person's lock"
        holder.rollback()
        for t in threads:
            t.join(20)
    finally:
        holder.close()
    assert sorted(a.status_code for a in answers.values()) == [201, 409]
    assert len(contacts_with(bd_db, MIA)) == 1


def test_a_correction_waits_for_the_persons_lock_so_it_never_races_an_add(bd_seeded, bd_db, bd_db_url, bd_as_user,
                                                                          provide):
    """A correction takes the same per-person lock as Add. Without it, a company typed on an untouched card
    while Add runs is uncommitted when Add reads the card: Add would make the contact at the old company
    and both would answer as if they had won. With it, one waits for the other."""
    import threading

    import _bd_db
    from bd import db as dbmod, potential_contacts

    provide()
    kyle = bd_as_user("admin")
    holder = dbmod.direct(_bd_db.app_login_url(bd_db_url), autocommit=False)
    answer = {}
    try:
        holder.execute("select pg_advisory_xact_lock(%s::integer, hashtext(%s::text))",
                       (potential_contacts.PERSON_LOCK_NS, MIA))
        t = threading.Thread(target=lambda: answer.setdefault("r", kyle.post(EDIT, json={"email": MIA,
                                                                                        "company": "Acme Floors"})))
        t.start()
        t.join(1.5)
        assert t.is_alive(), "the correction waits on the person's lock"
        assert stored(bd_db, MIA) is None, "nothing written while it waits"
        holder.rollback()
        t.join(20)
    finally:
        holder.close()
    assert answer["r"].status_code == 200, answer["r"].text
    ok(add(bd_as_user, MIA), 201)
    assert bd_db.execute("select c.name from bd.contacts k join bd.companies c on c.id = k.company_id"
                         " where k.email_lower = %s", (MIA,)).fetchone()["name"] == "Acme Floors"


# ── the lead source ───────────────────────────────────────────────────────────────────────────────
def test_proposal_is_written_even_when_the_saved_list_does_not_hold_it(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    bd_db.execute("insert into bd.settings (key, value) values ('lead_sources', '[\"Referral\", \"Other/Misc\"]')"
                  " on conflict (key) do update set value = excluded.value")
    ok(add(bd_as_user, MIA), 201)
    assert contacts_with(bd_db, MIA)[0]["lead_source"] == "Proposal"


def test_proposal_is_in_the_default_lead_source_list(bd_seeded, bd_as_user):
    from bd import appsettings

    assert "Proposal" in appsettings.defaults()["lead_sources"]
    assert "Proposal" in ok(bd_as_user("manager").get("/api/bd/settings"))["settings"]["lead_sources"]


# ── roles ─────────────────────────────────────────────────────────────────────────────────────────
def test_a_manager_gets_403_and_nothing_is_written(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    r = add(bd_as_user, MIA, "manager")
    assert r.status_code == 403, r.text
    assert contacts_with(bd_db, MIA) == [] and stored(bd_db, MIA) is None


def test_no_bd_login_is_refused(bd_seeded, bd_db, bd_client, provide):
    from _bd_conftest import bd_token_headers

    provide()
    r = bd_client.post(ADD, json={"email": MIA}, headers=bd_token_headers("stranger@example.com"))
    assert r.status_code == 403
    assert contacts_with(bd_db, MIA) == []


def test_me_tells_the_page_who_may_add(bd_seeded, bd_as_user):
    for who, may in (("salesperson", True), ("assistant", True), ("admin", True), ("manager", False)):
        assert ok(bd_as_user(who).get("/api/bd/me"))["can"]["review_potential"] is may, who


# ── BD stays the truth ────────────────────────────────────────────────────────────────────────────
def test_a_person_added_by_hand_in_bd_drops_off_to_review(bd_seeded, bd_as_user, provide):
    provide()
    assert card(bd_as_user, ELI)["state"] == "to_review"
    ok(bd_as_user("salesperson").post("/api/bd/contacts", json={"name": "Eli Marchetti", "email": ELI.upper(),
                                                               "company": {"name": "Brightwater"}}), 201)
    assert card(bd_as_user, ELI) is None


def test_an_added_person_whose_contact_is_deleted_for_good_is_back_on_to_review(bd_seeded, bd_db, bd_as_user,
                                                                                 provide):
    """Decided 14: as if never decided. Whoever deleted them may then add them again."""
    provide()
    cid = ok(add(bd_as_user, MIA), 201)["contact"]["id"]
    assert bd_as_user("salesperson").delete("/api/bd/contacts/%d" % cid).status_code == 200
    mia = card(bd_as_user, MIA)
    assert (mia["state"], mia["added_by"], mia["decided_at"], mia["contact"]) == ("to_review", None, None, None)
    assert ok(bd_as_user("salesperson").get(LIST + "?state=added"))["items"] == []
    again = ok(add(bd_as_user, MIA), 201)
    assert again["item"]["state"] == "added" and len(contacts_with(bd_db, MIA)) == 1


@pytest.mark.parametrize("how", ["contact", "account"])
def test_deleting_an_added_contact_for_good_leaves_nothing_of_them_on_the_review_side(bd_seeded, bd_db, bd_as_user,
                                                                                    provide, how):
    """Delete for good promises nothing in BD leads back to them by id or name: the review row (their
    email, what was typed, who added them, the snapshot with their name and projects) goes with the
    contact, whether the contact or their whole account is deleted. Their card is untouched again."""
    provide()
    ok(bd_as_user("salesperson").post(EDIT, json={"email": MIA, "name": "Mia R. Thornton", "company": "Grassland"}))
    contact = ok(add(bd_as_user, MIA), 201)["contact"]
    assert stored(bd_db, MIA)["snapshot"]["name"] == "Mia R. Thornton"
    admin = bd_as_user("admin")
    if how == "contact":
        assert admin.delete("/api/bd/contacts/%d" % contact["id"]).status_code == 200
    else:
        cid = contact["company"]["id"]
        who = ok(admin.get("/api/bd/contacts/accounts/%d/people" % cid))
        r = admin.delete("/api/bd/contacts/accounts/%d?people=%d&check=%s" % (cid, len(who["people"]), who["check"]))
        assert r.status_code == 200, r.text
    assert stored(bd_db, MIA) is None
    mia = card(bd_as_user, MIA)
    assert (mia["state"], mia["name"], mia["company"]) == ("to_review", "Mia Thornton", "Switchgrass")


def test_existing_bd_contacts_and_accounts_are_never_changed(bd_seeded, bd_db, bd_as_user, provide):
    """Decided 11: Jo joins Bluestem, where Lena Ortiz is; Lena's row, and every other contact's and
    account's, is exactly as it was."""
    provide()
    people, accounts = everyone(bd_db), companies(bd_db)
    for email in (MIA, JO, ELI):
        ok(add(bd_as_user, email), 201)
    old = {c["id"] for c in people}
    assert [c for c in everyone(bd_db) if c["id"] in old] == people
    assert [c for c in companies(bd_db) if c["id"] in {a["id"] for a in accounts}] == accounts


# ── the Added tab when the proposal side is down ──────────────────────────────────────────────────
def test_the_added_tab_reads_from_its_snapshot_when_the_proposal_list_is_down(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    live = ok(add(bd_as_user, MIA), 201)["item"]
    snap = stored(bd_db, MIA)["snapshot"]
    assert set(snap) >= {"name", "company", "proposals"} and "phone" not in snap and "email" not in snap
    provide([], freshness="offline")
    body = listing(bd_as_user)
    assert body["freshness"] == "offline"
    assert [(i["email"], i["state"]) for i in body["items"]] == [(MIA, "added")]
    mia = body["items"][0]
    assert (mia["name"], mia["company"], mia["added_by"], mia["contact"], mia["decided_at"]) == (
        "Mia Thornton", "Switchgrass", live["added_by"], live["contact"], live["decided_at"])
    assert mia["proposals"] == live["proposals"], "the newest proposals as they were at the add"


@pytest.mark.parametrize("email", [MIA, JO], ids=["new account", "existing account"])
def test_an_added_card_reads_the_same_after_a_reload(bd_seeded, bd_as_user, provide, email):
    """The company an Added card shows is the one it was added with. The person's own new contact must not
    turn it into "<Company> is already in BD" on the next load: that note is for people not in BD."""
    provide()
    item = ok(add(bd_as_user, email), 201)["item"]
    again = card(bd_as_user, email)
    assert again["company_note"] is None and item["company_note"] is None
    assert (again["company"], again["company_source"]) == (item["company"], item["company_source"])


def test_an_added_person_out_of_the_window_stays_on_added(bd_seeded, bd_as_user, provide):
    provide()
    ok(add(bd_as_user, MIA), 201)
    provide([r for r in ROWS if r["email"] != MIA])
    mia = card(bd_as_user, MIA)
    assert (mia["state"], mia["contact"]["name"], [p["project_id"] for p in mia["proposals"]]) == (
        "added", "Mia Thornton", ["p-1", "p-2"])


def test_a_snapshot_keeps_at_most_the_newest_five_proposals(bd_seeded, bd_db, bd_as_user, provide):
    rows = [row(MIA, "2026-10-%02dT15:00:00+00:00" % d, project_id="p-%d" % d, name="Mia Thornton") for d in range(1, 8)]
    provide(rows)
    ok(add(bd_as_user, MIA), 201)
    assert [p["project_id"] for p in stored(bd_db, MIA)["snapshot"]["proposals"]] == ["p-7", "p-6", "p-5", "p-4", "p-3"]


def test_an_old_reviews_snapshot_with_dates_reads_too(bd_seeded, bd_db, bd_as_user, provide):
    """023's copied snapshots carry a date (YYYY-MM-DD) and no outcome."""
    provide([], freshness="offline")
    bd_db.execute(
        "insert into bd.potential_contacts (email, state, contact_id, decided_by, decided_at, snapshot) values"
        " ('dana.whitlow@prairieridge.example.com', 'added', 21, null, '2026-06-01 15:00+00', %s::jsonb)",
        ('{"name": "Dana Whitlow", "company": "Prairie Ridge Builders LLC", "proposals": [{"project_id": "q-1",'
         ' "project_name": "Dock Floor", "scope_name": null, "pipeline": "direct", "bid": 9800, "sent_at": "2026-05-20",'
         ' "outcome": null}]}',))
    dana = listing(bd_as_user)["items"][0]
    assert (dana["state"], dana["added_by"], dana["contact"]["id"]) == ("added", None, 21)
    assert dana["proposals"][0]["sent_at"].startswith("2026-05-20") and dana["proposals"][0]["outcome"] is None


# ── what is held and what is logged ───────────────────────────────────────────────────────────────
def test_the_proposal_side_is_read_with_no_bd_connection_held(bd_seeded, bd_as_user, provide):
    fake = provide()
    ok(add(bd_as_user, MIA), 201)
    assert fake.held == [0]


def test_an_add_logs_no_email_phone_name_company_or_project(bd_seeded, bd_as_user, provide, caplog):
    caplog.set_level(logging.DEBUG)
    provide()
    ok(add(bd_as_user, MIA), 201)
    ok(add(bd_as_user, {"email": JO, "owner_id": BLAIR}, "admin"), 201)
    ok(add(bd_as_user, ELI, "admin"), 201)  # no owner named: the first salesperson (#1090)
    add(bd_as_user, MIA)                    # 409
    add(bd_as_user, SAM)                    # 400
    add(bd_as_user, "nobody@else.example.com")
    provide([], freshness="offline")
    listing(bd_as_user)
    text = "\n".join(r.getMessage() for r in caplog.records).lower()
    assert "added" in text, "an add logs that it happened, by id"
    for secret in (MIA, JO, SAM, "nobody@else", "816-555-0182", "8165550182", "913-555-0150", "thornton",
                   "jo park", "switchgrass", "bluestem", "warehouse 2 sealer", "dock floor", "sam owner",
                   ELI, "marchetti", "brightwater", "tasting room floor"):
        assert secret.lower() not in text, secret
