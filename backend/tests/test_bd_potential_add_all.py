"""Potential BD 4/4 (#1094, spec #1089): Add all to BD and Add all as maintenance on a project box. At the HTTP
seam: the real app, a real Postgres, the proposal side faked at the provider BD holds (bd/sent_proposals.py), as
tests/test_bd_potential_add.py and tests/test_bd_potential_add_maintenance.py do.

    POST /api/bd/review/candidates/add-all     body {project_id, emails, owner_id?, as_maintenance?}

  * ONE request per box: every person named who is on that proposal and still To review is added, each the
    way a single Add adds them (owner rule, lead source "Proposal", source, history line, last quote date,
    possible-duplicate flag, the account joined as it is or made BD / Maintenance by the button pressed).
  * Skipped, with the reason, and the others still added: a blank name or company, a person at an Archived
    account, a person the single Add would stop on because they are in BD now (their email or phone is a BD
    contact's), and anyone added or set aside meanwhile. A person not on that proposal is skipped too.
  * Who may press it and the owner are checked once, before anyone is added: a refusal adds nobody.
  * A double press, or two people pressing at once, never adds anyone twice.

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
ADD = LIST + "/add"
ADD_ALL = LIST + "/add-all"
SET_ASIDE = LIST + "/set-aside"
NOT_ON_LIST = "That person is not on the review list."
ALREADY_ADDED = "Already added to BD."
ALREADY_SET_ASIDE = "Already marked as not a BD contact."
IN_BD = "Already in BD."
NO_NAME = "No name yet. Edit their card first."
NO_COMPANY = "No company yet. Edit their card first."
OFFLINE = "The proposal list can't be reached right now. Nobody was added."

MIA = "mia.thornton@switchgrass.example.com"      # a new company, Switchgrass
LEE = "lee.tran@switchgrass.example.com"          # the same new company
JO = "jo.park@bluestem.example.com"               # Bluestem Logistics, a BD account
PAT = "pat.lund@kawvalley.example.com"            # Kaw Valley Cold Storage, a Maintenance account
ANN = "ann.roe@kawriver.example.com"              # no name on the proposal
SAM = "sam.owner@gmail.com"                       # free mail: no company
ELI = "eli.marchetti@brightwater.example.com"     # on another proposal only
BLUESTEM, KAW = 16, 17
AVERY, BLAIR, CASEY, DEVON, EMERY, FRANKIE = 1, 2, 3, 4, 5, 6
BOX = [MIA, LEE, JO, PAT, ANN, SAM]               # everyone on p-1, Warehouse 2 Sealer
ADDABLE = [MIA, LEE, JO, PAT]


def row(email, sent_at="2026-10-20T15:00:00+00:00", **kw):
    out = {"project_id": "p-1", "project_name": "Warehouse 2 Sealer", "scope_name": None, "pipeline": "direct",
           "bid": 42800.0, "sent_at": sent_at, "outcome": "Waiting", "email": email, "name": None, "phone": None}
    out.update(kw)
    return out


ROWS = [
    # p-1, Warehouse 2 Sealer: sent late on Oct 16 in Central (01:30 UTC on the 17th)
    row(MIA, "2026-10-17T01:30:00+00:00", name="Mia Thornton", phone="816-555-0182"),
    row(LEE, "2026-10-17T01:30:00+00:00", name="Lee Tran"),
    row(JO, "2026-10-17T01:30:00+00:00", name="Jo Park", phone="913-555-0150"),
    row(PAT, "2026-10-17T01:30:00+00:00", name="Pat Lund", phone="785-555-0160"),
    row(ANN, "2026-10-17T01:30:00+00:00"),
    row(SAM, "2026-10-17T01:30:00+00:00", name="Sam Owner"),
    # p-2, Shop Floor: Mia again, and Eli
    row(MIA, "2026-09-02T15:00:00+00:00", project_id="p-2", project_name="Shop Floor", name="Mia Thornton"),
    row(ELI, "2026-09-02T15:00:00+00:00", project_id="p-2", project_name="Shop Floor", name="Eli Marchetti"),
]


class FakeProvider:
    def __init__(self, rows=(), freshness="live"):
        self.rows, self.freshness = list(rows), freshness
        self.calls = 0

    def __call__(self, since=None, project_id=None):
        self.calls += 1
        return {"rows": [dict(r) for r in self.rows if project_id is None or r["project_id"] == project_id],
                "freshness": self.freshness}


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


def add_all(bd_as_user, who="salesperson", emails=BOX, project_id="p-1", **extra):
    return bd_as_user(who).post(ADD_ALL, json=dict({"project_id": project_id, "emails": list(emails)}, **extra))


def skips(body):
    return {s["email"]: s["reason"] for s in body["skipped"]}


def items(body):
    return {i["email"]: i for i in body["items"]}


def contacts(bd_db, email):
    return bd_db.execute("select * from bd.contacts where email_lower = %s order by id", (email,)).fetchall()


def contact(bd_db, email):
    rows = contacts(bd_db, email)
    assert len(rows) == 1, rows
    return rows[0]


def count(bd_db, table):
    return bd_db.execute("select count(*) as n from bd." + table).fetchone()["n"]


def stored(bd_db, email):
    return bd_db.execute("select * from bd.potential_contacts where email = %s", (email,)).fetchone()


def card(bd_as_user, email, who="salesperson"):
    found = [i for i in ok(bd_as_user(who).get(LIST))["items"] if i["email"] == email]
    return found[0] if found else None


# ── one press adds everyone who can be added ─────────────────────────────────────────────────────────
def test_add_all_to_bd_adds_everyone_each_under_their_own_company(bd_seeded, bd_db, bd_as_user, provide):
    """Mia and Lee make ONE new BD account, Switchgrass; Jo joins Bluestem (a BD account) and Pat joins Kaw
    Valley (a Maintenance account) as they are. Each the way a single Add does it."""
    provide()
    people, accounts, events = count(bd_db, "contacts"), count(bd_db, "companies"), count(bd_db, "events")
    body = ok(add_all(bd_as_user))
    assert sorted(body["added"]) == sorted(ADDABLE)
    assert (count(bd_db, "contacts"), count(bd_db, "companies")) == (people + 4, accounts + 1)
    sw = bd_db.execute("select id from bd.companies where name = 'Switchgrass'").fetchall()
    assert len(sw) == 1, "the box's two Switchgrass people make one account"
    want = {MIA: (sw[0]["id"], "bd"), LEE: (sw[0]["id"], "bd"), JO: (BLUESTEM, "bd"), PAT: (KAW, "maintenance")}
    for email, (company_id, category) in want.items():
        c = contact(bd_db, email)
        assert (c["company_id"], c["category"], c["owner_id"], c["lead_source"], c["source"],
                c["last_quote_date"].isoformat(), c["account_type"], c["industry"]) == (
            company_id, category, AVERY, "Proposal", "proposal_tool", "2026-10-16", None, None), email
        line = bd_db.execute("select detail from bd.events where contact_id = %s and kind = 'added_from_quote'",
                             (c["id"],)).fetchall()
        assert [e["detail"] for e in line] == ["Added from a proposal: Warehouse 2 Sealer"], email
        assert stored(bd_db, email)["state"] == "added"
    assert count(bd_db, "events") >= events + 4
    got = items(body)
    assert {e: (got[e]["state"], got[e]["added_as"]) for e in ADDABLE} == {
        MIA: ("added", "bd"), LEE: ("added", "bd"), JO: ("added", "bd"), PAT: ("added", "maintenance")}
    assert got[MIA]["added_by"]["id"] == AVERY and got[MIA]["contact"]["id"] == contact(bd_db, MIA)["id"]


def test_add_all_as_maintenance_makes_a_new_company_a_maintenance_account(bd_seeded, bd_db, bd_as_user, provide):
    """The button pressed decides a NEW company's kind; a company already in BD is joined as it is."""
    provide()
    body = ok(add_all(bd_as_user, as_maintenance=True))
    assert sorted(body["added"]) == sorted(ADDABLE)
    cats = {e: (contact(bd_db, e)["category"], contact(bd_db, e)["frequency_per_year"]) for e in ADDABLE}
    assert cats[MIA] == cats[LEE] == ("maintenance", 3)
    assert cats[JO][0] == "bd", "Bluestem is a BD account: Jo joins it as it is"
    assert cats[PAT][0] == "maintenance"
    assert {e: items(body)[e]["added_as"] for e in ADDABLE} == {
        MIA: "maintenance", LEE: "maintenance", JO: "bd", PAT: "maintenance"}
    assert len(bd_db.execute("select id from bd.companies where name = 'Switchgrass'").fetchall()) == 1


def test_the_possible_duplicate_flag_is_a_single_adds_and_the_answer_counts_them(bd_seeded, bd_db, bd_as_user,
                                                                                 provide):
    """Jo joins Bluestem, where Lena Ortiz (27) is: flagged the way a single Add flags, and still added."""
    provide()
    body = ok(add_all(bd_as_user, emails=[JO, MIA]))
    assert sorted(body["added"]) == [JO, MIA]
    assert (contact(bd_db, JO)["duplicate_of"], contact(bd_db, JO)["duplicate_reason"]) == (27, "Same company name")
    assert contact(bd_db, MIA)["duplicate_of"] is None
    assert body["possible_duplicates"] == 1


# ── skipped, with the reason, and the rest still added ───────────────────────────────────────────────
def test_a_blank_name_or_company_is_skipped_with_the_reason_and_the_rest_are_added(bd_seeded, bd_db, bd_as_user,
                                                                                   provide):
    provide()
    body = ok(add_all(bd_as_user))
    assert skips(body) == {ANN: NO_NAME, SAM: NO_COMPANY}
    assert contacts(bd_db, ANN) == [] and contacts(bd_db, SAM) == []
    assert stored(bd_db, ANN) is None and stored(bd_db, SAM) is None
    assert items(body)[ANN]["state"] == "to_review" and items(body)[SAM]["state"] == "to_review"
    assert {s["email"]: s["name"] for s in body["skipped"]} == {ANN: None, SAM: "Sam Owner"}


def test_a_person_at_an_archived_account_is_skipped_restore_first(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    ok(bd_as_user("admin").post("/api/bd/contacts/accounts/%d/archive" % KAW, json={"archived": True}))
    when = bd_db.execute("select archived_at from bd.companies where id = %s", (KAW,)).fetchone()["archived_at"]
    body = ok(add_all(bd_as_user, emails=[PAT, MIA]))
    assert body["added"] == [MIA]
    assert skips(body) == {PAT: "Restore Kaw Valley Cold Storage first."}
    assert contacts(bd_db, PAT) == [] and stored(bd_db, PAT) is None
    assert bd_db.execute("select archived_at from bd.companies where id = %s", (KAW,)).fetchone()["archived_at"] == when


def test_people_added_or_set_aside_meanwhile_are_skipped_with_the_pages_words(bd_seeded, bd_db, bd_as_user, provide):
    """The page was loaded before Blair added Lee and set Jo aside: Add all skips both and answers their cards as
    they are now, so the page moves them to their tabs."""
    provide()
    ok(bd_as_user("admin").post(ADD, json={"email": LEE, "owner_id": BLAIR}), 201)
    ok(bd_as_user("assistant").post(SET_ASIDE, json={"email": JO}))
    lee_before = contact(bd_db, LEE)
    body = ok(add_all(bd_as_user, emails=[MIA, LEE, JO]))
    assert body["added"] == [MIA]
    assert skips(body) == {LEE: ALREADY_ADDED, JO: ALREADY_SET_ASIDE}
    assert contact(bd_db, LEE)["id"] == lee_before["id"] and contacts(bd_db, JO) == []
    got = items(body)
    assert (got[LEE]["state"], got[LEE]["added_by"]["id"], got[JO]["state"]) == ("added", EMERY, "not_a_bd_contact")


def test_a_person_the_single_add_stops_on_because_they_are_in_bd_now_is_skipped(bd_seeded, bd_db, bd_as_user,
                                                                               provide):
    """Jo became a BD contact by hand after the page loaded (same email): a single Add says they are not on the
    list; Add all skips them as in BD and adds nobody twice."""
    provide()
    bd_db.execute("insert into bd.contacts (company_id, name, email, category, owner_id, frequency_per_year, source)"
                  " values (%s, 'Jo Park', %s, 'bd', 2, 4, 'manual')", (BLUESTEM, JO))
    body = ok(add_all(bd_as_user, emails=[JO, MIA]))
    assert body["added"] == [MIA]
    assert skips(body) == {JO: IN_BD}
    assert JO not in items(body), "they are off the list now, so the page drops their card"
    assert len(contacts(bd_db, JO)) == 1


def test_two_people_on_one_phone_the_second_is_in_bd_once_the_first_is_added(bd_seeded, bd_db, bd_as_user, provide):
    """Lee's line has Mia's phone (an office line): once one of them is added, the other is in BD by that phone,
    which is where a single Add stops too. One is added, one skipped, never both."""
    rows = [dict(r, phone="816-555-0182") if r["email"] == LEE else r for r in ROWS]
    provide(rows)
    body = ok(add_all(bd_as_user, emails=[LEE, MIA]))
    assert body["added"] == [LEE]
    assert skips(body) == {MIA: IN_BD}
    assert contacts(bd_db, MIA) == []


def test_a_person_not_on_that_proposal_is_skipped(bd_seeded, bd_db, bd_as_user, provide):
    """Eli is on Shop Floor, not Warehouse 2 Sealer; an address on no proposal is nobody: both skipped, Mia added."""
    provide()
    body = ok(add_all(bd_as_user, emails=[ELI, "nobody@else.example.com", MIA]))
    assert body["added"] == [MIA]
    assert skips(body) == {ELI: NOT_ON_LIST, "nobody@else.example.com": NOT_ON_LIST}
    assert contacts(bd_db, ELI) == [] and stored(bd_db, ELI) is None
    # Eli is still To review (Shop Floor), so his card comes back and the page keeps him; nobody@ is no card
    assert items(body)[ELI]["state"] == "to_review" and "nobody@else.example.com" not in items(body)


def test_a_name_too_long_is_skipped_with_its_own_words_not_no_name(bd_seeded, bd_db, bd_as_user, provide):
    """A name is there, just over 200 characters: the reason says so, rather than "No name yet"."""
    provide([dict(r, name="M" * 201) if r["email"] == MIA else r for r in ROWS])
    body = ok(add_all(bd_as_user, emails=[MIA, LEE]))
    assert body["added"] == [LEE]
    assert skips(body) == {MIA: "Name: Keep this to 200 characters or fewer. Edit their card first."}
    assert contacts(bd_db, MIA) == []


def test_with_the_proposal_list_down_nobody_is_added(bd_seeded, bd_db, bd_as_user, provide):
    """Nobody is on the list while it is offline: a 503 before anyone is touched, so the page reloads and says
    the list is down, rather than reading a box of "not on the list" skips as people gone from it."""
    provide([], freshness="offline")
    before = count(bd_db, "contacts")
    r = add_all(bd_as_user, emails=[MIA, LEE])
    assert r.status_code == 503, r.text
    assert r.json()["message"] == OFFLINE
    assert count(bd_db, "contacts") == before and count(bd_db, "potential_contacts") == 0


def test_the_proposal_side_is_read_once_for_the_box(bd_seeded, bd_as_user, provide):
    fake = provide()
    ok(add_all(bd_as_user))
    assert fake.calls == 1, "one read for the whole box, not one per person"


# ── a person on two projects ─────────────────────────────────────────────────────────────────────────
def test_a_person_on_two_projects_is_added_once_and_shows_added_under_both(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    ok(add_all(bd_as_user, emails=[MIA]))
    mia = card(bd_as_user, MIA)
    assert mia["state"] == "added" and {p["project_id"] for p in mia["proposals"]} == {"p-1", "p-2"}
    body = ok(add_all(bd_as_user, project_id="p-2", emails=[MIA, ELI]))
    assert body["added"] == [ELI] and skips(body) == {MIA: ALREADY_ADDED}
    assert len(contacts(bd_db, MIA)) == 1


# ── never twice ──────────────────────────────────────────────────────────────────────────────────────
def test_a_second_press_adds_nobody_twice(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    ok(add_all(bd_as_user))
    before = count(bd_db, "contacts")
    for who in ("salesperson", "assistant", "admin"):
        body = ok(add_all(bd_as_user, who))
        assert body["added"] == []
        assert {e: skips(body)[e] for e in ADDABLE} == {e: ALREADY_ADDED for e in ADDABLE}
    assert count(bd_db, "contacts") == before


def test_two_people_pressing_at_once_never_add_anyone_twice(bd_seeded, bd_db, bd_db_url, bd_as_user, provide):
    """Avery and Emery press Add all on the same box at once (Mia's lock held so both are in flight): each person
    is added by exactly one of them, and every addable person is added."""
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
            i, c.post(ADD_ALL, json={"project_id": "p-1", "emails": [MIA, LEE, JO, PAT]})))
            for i, c in enumerate(callers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(1.5)
        assert all(t.is_alive() for t in threads), "both wait on Mia's lock"
        holder.rollback()
        for t in threads:
            t.join(30)
    finally:
        holder.close()
    bodies = [ok(answers[i]) for i in range(2)]
    a, b = set(bodies[0]["added"]), set(bodies[1]["added"])
    assert a.isdisjoint(b) and a | b == set(ADDABLE)
    for email in ADDABLE:
        contact(bd_db, email)


# ── who may press it, and the owner ──────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("who,extra,owner", [
    ("salesperson", {}, AVERY),
    ("assistant", {}, AVERY),                          # the first active salesperson, the box's picker's start
    ("admin", {}, AVERY),
    ("assistant", {"owner_id": BLAIR}, BLAIR),
    ("admin", {"owner_id": BLAIR}, BLAIR),
    ("admin", {"owner_id": EMERY}, EMERY),             # an admin may name themselves
    ("super_admin", {"owner_id": BLAIR}, BLAIR),
], ids=["salesperson", "assistant", "admin", "assistant-picks", "admin-picks", "admin-self", "super-admin"])
def test_who_may_press_it_and_everyone_gets_the_owner(bd_seeded, bd_db, bd_as_user, provide, who, extra, owner):
    provide()
    ok(add_all(bd_as_user, who, **extra))
    assert {contact(bd_db, e)["owner_id"] for e in ADDABLE} == {owner}


@pytest.mark.parametrize("who,owner", [("salesperson", BLAIR), ("assistant", EMERY), ("admin", DEVON),
                                       ("admin", 999)],
                         ids=["salesperson-other", "assistant-admin", "admin-manager", "admin-nobody"])
def test_an_owner_the_rule_refuses_is_400_and_nobody_is_added(bd_seeded, bd_db, bd_as_user, provide, who, owner):
    provide()
    before = count(bd_db, "contacts")
    r = add_all(bd_as_user, who, owner_id=owner)
    assert r.status_code == 400 and set(r.json()["fields"]) == {"owner_id"}, r.text
    assert count(bd_db, "contacts") == before and count(bd_db, "potential_contacts") == 0


def test_with_no_active_salesperson_an_assistant_is_told_and_nobody_is_added(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    bd_db.execute("update bd.users set active = false where role = 'salesperson'")
    r = add_all(bd_as_user, "assistant")
    assert r.status_code == 400 and r.json()["fields"] == {"owner_id": "There is no active salesperson to own them."}
    assert count(bd_db, "potential_contacts") == 0


def test_a_manager_is_403_and_nobody_is_added(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    before = count(bd_db, "contacts")
    assert add_all(bd_as_user, "manager").status_code == 403
    assert count(bd_db, "contacts") == before and count(bd_db, "potential_contacts") == 0


def test_no_bd_login_is_refused(bd_seeded, bd_db, bd_client, provide):
    from _bd_conftest import bd_token_headers

    provide()
    r = bd_client.post(ADD_ALL, json={"project_id": "p-1", "emails": [MIA]},
                       headers=bd_token_headers("stranger@example.com"))
    assert r.status_code == 403
    assert count(bd_db, "potential_contacts") == 0


# ── a bad body ───────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("body,field", [
    ({"emails": [MIA]}, "project_id"),
    ({"project_id": "p 1", "emails": [MIA]}, "project_id"),
    ({"project_id": "p-1"}, "emails"),
    ({"project_id": "p-1", "emails": []}, "emails"),
    ({"project_id": "p-1", "emails": MIA}, "emails"),
    ({"project_id": "p-1", "emails": ["Mia <%s>" % MIA]}, "emails"),
    ({"project_id": "p-1", "emails": [7]}, "emails"),
    ({"project_id": "p-1", "emails": ["p%d@x.example.com" % i for i in range(51)]}, "emails"),
    ({"project_id": "p-1", "emails": [MIA], "as_maintenance": "yes"}, "as_maintenance"),
], ids=["no-project", "bad-project", "no-emails", "empty", "not-a-list", "display-string", "not-text", "too-many",
        "maintenance-not-bool"])
def test_a_bad_body_is_400_and_nobody_is_added(bd_seeded, bd_db, bd_as_user, provide, body, field):
    provide()
    r = bd_as_user("salesperson").post(ADD_ALL, json=body)
    assert r.status_code == 400 and field in (r.json().get("fields") or {}), r.text
    assert count(bd_db, "potential_contacts") == 0


def test_the_same_email_twice_is_one_person(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    body = ok(add_all(bd_as_user, emails=[MIA, MIA.upper(), " " + MIA]))
    assert body["added"] == [MIA] and body["skipped"] == []
    assert len(contacts(bd_db, MIA)) == 1


# ── the Added cards, with the proposal side down ─────────────────────────────────────────────────────
def test_each_snapshot_keeps_its_kind_for_the_added_card(bd_seeded, bd_db, bd_as_user, provide):
    provide()
    ok(add_all(bd_as_user, as_maintenance=True))
    provide([], freshness="offline")
    got = {i["email"]: i for i in ok(bd_as_user("manager").get(LIST))["items"]}
    assert {e: (got[e]["state"], got[e]["added_as"]) for e in ADDABLE} == {
        MIA: ("added", "maintenance"), LEE: ("added", "maintenance"), JO: ("added", "bd"),
        PAT: ("added", "maintenance")}
    for e in ADDABLE:
        snap = stored(bd_db, e)["snapshot"]
        assert "email" not in snap and "phone" not in snap


# ── what is logged ───────────────────────────────────────────────────────────────────────────────────
def test_add_all_logs_no_email_phone_name_company_or_project(bd_seeded, bd_db, bd_as_user, provide, caplog):
    caplog.set_level(logging.DEBUG)
    provide()
    ok(bd_as_user("admin").post("/api/bd/contacts/accounts/%d/archive" % KAW, json={"archived": True}))
    ok(add_all(bd_as_user, "admin", owner_id=BLAIR))
    ok(add_all(bd_as_user))                    # everyone skipped
    text = "\n".join(r.getMessage() for r in caplog.records).lower()
    for secret in BOX + ["816-555-0182", "8165550182", "785-555-0160", "913-555-0150", "thornton", "lee tran",
                         "pat lund", "jo park", "sam owner", "switchgrass", "kaw valley", "bluestem",
                         "warehouse 2 sealer", "p-1"]:
        assert secret.lower() not in text, secret
    assert "added from one proposal" in text
