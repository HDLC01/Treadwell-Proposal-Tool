"""Sleep-mode guards (#1019, spec #1009 decided 16; GLOSSARY.md "Archived account"), through the BD HTTP API
against the test Postgres: nothing can quietly wake or grow an Archived account.

THE RULES (bd/contacts_service.py, bd/routers/contacts.py, bd/routers/account_merge.py,
bd/account_pairs_service.py, bd/routers/accounts.py):
  * Add a person: POST /api/bd/contacts at an archived company, by id or by name, and PATCH a person's
    company to an archived one, answer 409 "Restore <Company> first." with fields.company (the Add page and
    the edit sheet show it under the company). A merged-away company follows its survivor as before, so a
    survivor that is archived refuses too. Nothing is written.
  * Merge (decided 16): an archived account on either side is 409, and so is Undo of a merge whose survivor
    is archived since (it would split live people out of a sleeping company). "Same company?" leaves
    archived accounts out.
  * Moves (decided 16): moving it to Maintenance or to BD is 409, and so is Undo of a move made before the
    archive (it would reopen rows at a sleeping company).
  * Still allowed: the Start week and Delete for good.
The Gmail guards are in test_bd_gmail_api.py (the fake Gmail lives there) and the import's in
test_bd_import_workbook.py.

THE FIXTURE SEED (bd/ops/fixture_seed.py), today Wed 2026-11-04: Prairie Ridge Builders LLC (10: Dana 21,
Avery's) and Prairie Ridge Builders, Inc. (11: Rory 22, D. Whitlow 33) are a "Same company?" pair, as are
Cottonwood & Sons Paving (12) and Cottonwood Sons Paving Co. (13). Kaw Valley Cold Storage (17) is a
maintenance account (Hal 30, Nora 31), Avery's. Cedar Creek Concrete (14: Priya 25). All data is made up.
"""
from __future__ import annotations

import pytest

AVERY, BLAIR, CASEY, DEVON, EMERY = 1, 2, 3, 4, 5
PRAIRIE, PRAIRIE_INC, KAW = 10, 11, 17
RESTORE_PRAIRIE = "Restore Prairie Ridge Builders LLC first."
RESTORE_KAW = "Restore Kaw Valley Cold Storage first."


def archive(client, cid, archived=True):
    r = client.post("/api/bd/contacts/accounts/%d/archive" % cid, json={"archived": archived})
    assert r.status_code == 200, r.text


def refused(r, message, fields=None):
    assert r.status_code == 409, r.text
    body = r.json()
    assert body["ok"] is False and body["message"] == message, body
    assert body.get("fields") == fields, body
    return body


def count(db, sql, *args):
    return db.execute(sql, args).fetchone()["n"]


def contacts(db):
    return count(db, "select count(*) as n from bd.contacts")


def company_of(db, contact_id):
    return db.execute("select company_id from bd.contacts where id = %s", (contact_id,)).fetchone()["company_id"]


# ── add a person ─────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("spec", [{"id": PRAIRIE}, {"name": "Prairie Ridge Builders LLC"},
                                  {"name": "  prairie ridge   builders llc "}], ids=["by_id", "by_name", "spelled"])
def test_adding_a_person_at_an_archived_company_is_refused(bd_seeded, bd_as_user, bd_db, spec):
    archive(bd_as_user(AVERY), PRAIRIE)
    before, companies = contacts(bd_db), count(bd_db, "select count(*) as n from bd.companies")
    events = count(bd_db, "select count(*) as n from bd.events")
    for who in (AVERY, CASEY, EMERY):
        r = bd_as_user(who).post("/api/bd/contacts", json={"company": spec, "name": "Morgan Example"})
        refused(r, RESTORE_PRAIRIE, {"company": RESTORE_PRAIRIE})
    assert contacts(bd_db) == before and count(bd_db, "select count(*) as n from bd.companies") == companies
    assert count(bd_db, "select count(*) as n from bd.events") == events, "nothing is written"


def test_a_restored_company_takes_new_people_again(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    archive(avery, PRAIRIE)
    archive(avery, PRAIRIE, archived=False)
    r = bd_as_user(CASEY).post("/api/bd/contacts", json={"company": {"id": PRAIRIE}, "name": "Morgan Example"})
    assert r.status_code == 201, r.text
    assert r.json()["contact"]["company"]["id"] == PRAIRIE


def test_a_merged_away_company_follows_its_survivor_into_the_refusal(bd_seeded, bd_as_user, bd_db):
    """Inc. (11) merged into LLC (10), as before: a person given 11 joins 10. Once 10 is archived, 11 by id
    and by its old name both lead there and are refused in the survivor's name."""
    r = bd_as_user(CASEY).post("/api/bd/contacts/accounts/%d/merge" % PRAIRIE_INC,
                               json={"into": PRAIRIE, "name_from": PRAIRIE})
    assert r.status_code == 200, r.text
    joined = bd_as_user(CASEY).post("/api/bd/contacts", json={"company": {"id": PRAIRIE_INC}, "name": "Pat One"})
    assert joined.status_code == 201 and joined.json()["contact"]["company"]["id"] == PRAIRIE
    archive(bd_as_user(EMERY), PRAIRIE)
    before = contacts(bd_db)
    for spec in ({"id": PRAIRIE_INC}, {"name": "Prairie Ridge Builders, Inc."}):
        r = bd_as_user(CASEY).post("/api/bd/contacts", json={"company": spec, "name": "Pat Two"})
        refused(r, RESTORE_PRAIRIE, {"company": RESTORE_PRAIRIE})
    assert contacts(bd_db) == before


@pytest.mark.parametrize("spec", [{"id": PRAIRIE}, {"name": "Prairie Ridge Builders LLC"}], ids=["by_id", "by_name"])
def test_moving_a_person_to_an_archived_company_is_refused(bd_seeded, bd_as_user, bd_db, spec):
    archive(bd_as_user(AVERY), PRAIRIE)
    events = count(bd_db, "select count(*) as n from bd.events")
    r = bd_as_user(AVERY).patch("/api/bd/contacts/25", json={"company": spec, "title": "Owner"})   # Priya
    refused(r, RESTORE_PRAIRIE, {"company": RESTORE_PRAIRIE})
    row = bd_db.execute("select company_id, title from bd.contacts where id = 25").fetchone()
    assert row["company_id"] == 14 and row["title"] != "Owner", "nothing in the patch is saved"
    assert count(bd_db, "select count(*) as n from bd.events") == events


def test_moving_a_person_to_a_restored_company_works(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    archive(avery, PRAIRIE)
    archive(avery, PRAIRIE, archived=False)
    r = avery.patch("/api/bd/contacts/25", json={"company": {"id": PRAIRIE}})
    assert r.status_code == 200, r.text
    assert company_of(bd_db, 25) == PRAIRIE


# ── merge ────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("loser,into", [(PRAIRIE_INC, PRAIRIE), (PRAIRIE, PRAIRIE_INC)], ids=["into_it", "from_it"])
def test_a_merge_with_an_archived_account_on_either_side_is_refused(bd_seeded, bd_as_user, bd_db, loser, into):
    archive(bd_as_user(AVERY), PRAIRIE)
    for name_from in (loser, into):
        r = bd_as_user(CASEY).post("/api/bd/contacts/accounts/%d/merge" % loser, json={"into": into, "name_from": name_from})
        refused(r, RESTORE_PRAIRIE)
    assert company_of(bd_db, 21) == PRAIRIE and company_of(bd_db, 22) == PRAIRIE_INC
    assert count(bd_db, "select count(*) as n from bd.companies where merged_into is not null") == 0
    assert count(bd_db, "select count(*) as n from bd.events where kind = 'company_merged'") == 0


def test_undo_of_a_merge_into_a_company_archived_since_is_refused(bd_seeded, bd_as_user, bd_db):
    r = bd_as_user(CASEY).post("/api/bd/contacts/accounts/%d/merge" % PRAIRIE_INC,
                               json={"into": PRAIRIE, "name_from": PRAIRIE})
    mid = r.json()["merge"]["id"]
    archive(bd_as_user(EMERY), PRAIRIE)
    refused(bd_as_user(CASEY).post("/api/bd/contacts/accounts/merges/%d/undo" % mid), RESTORE_PRAIRIE)
    assert company_of(bd_db, 22) == PRAIRIE, "Rory stays asleep at the survivor"
    archive(bd_as_user(EMERY), PRAIRIE, archived=False)
    assert bd_as_user(CASEY).post("/api/bd/contacts/accounts/merges/%d/undo" % mid).status_code == 200
    assert company_of(bd_db, 22) == PRAIRIE_INC


def test_recently_merged_leaves_out_a_merge_whose_survivor_is_archived(bd_seeded, bd_as_user, bd_db):
    """BD Admin's "Recently merged" lists the merges Undo may still take, so not one into a sleeping company."""
    casey = bd_as_user(CASEY)
    mid = casey.post("/api/bd/contacts/accounts/%d/merge" % PRAIRIE_INC,
                     json={"into": PRAIRIE, "name_from": PRAIRIE}).json()["merge"]["id"]

    def merges():
        r = casey.get("/api/bd/contacts/accounts/duplicates")
        assert r.status_code == 200, r.text
        return [m["id"] for m in r.json()["merges"]]
    assert merges() == [mid]
    archive(bd_as_user(EMERY), PRAIRIE)
    assert merges() == []
    archive(bd_as_user(EMERY), PRAIRIE, archived=False)
    assert merges() == [mid]


def test_undo_says_changed_since_before_restore_first(bd_seeded, bd_as_user, bd_db):
    """A merge Undo can never take says so first: a restore would gain the person nothing."""
    casey = bd_as_user(CASEY)
    mid = casey.post("/api/bd/contacts/accounts/%d/merge" % PRAIRIE_INC,
                     json={"into": PRAIRIE, "name_from": PRAIRIE}).json()["merge"]["id"]
    r = bd_as_user(EMERY).patch("/api/bd/contacts/22", json={"company": {"id": 14}})         # Rory leaves
    assert r.status_code == 200, r.text
    archive(bd_as_user(EMERY), PRAIRIE)
    refused(casey.post("/api/bd/contacts/accounts/merges/%d/undo" % mid),
            "Something changed since this merge, so it can't be undone.")


def test_same_company_leaves_archived_accounts_out(bd_seeded, bd_as_user, bd_db):
    casey = bd_as_user(CASEY)

    def pairs():
        r = casey.get("/api/bd/contacts/accounts/duplicates")
        assert r.status_code == 200, r.text
        return [(p["a"]["id"], p["b"]["id"]) for p in r.json()["items"]]
    assert pairs() == [(12, 13), (PRAIRIE, PRAIRIE_INC)]
    archive(bd_as_user(AVERY), PRAIRIE)
    assert pairs() == [(12, 13)], "the archived side takes its pair with it"
    archive(bd_as_user(AVERY), PRAIRIE, archived=False)
    archive(bd_as_user(EMERY), PRAIRIE_INC)
    assert pairs() == [(12, 13)], "on either side"


# ── moves ────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("cid,to,message", [(PRAIRIE, "maintenance", RESTORE_PRAIRIE), (KAW, "bd", RESTORE_KAW)],
                         ids=["to_maintenance", "to_bd"])
def test_moving_an_archived_account_is_refused(bd_seeded, bd_as_user, bd_db, cid, to, message):
    archive(bd_as_user(AVERY), cid)
    before = bd_db.execute("select id, category, frequency_per_year from bd.contacts order by id").fetchall()
    for who in (AVERY, DEVON, EMERY):
        refused(bd_as_user(who).post("/api/bd/contacts/accounts/%d/move" % cid, json={"to": to}), message)
    assert bd_db.execute("select id, category, frequency_per_year from bd.contacts order by id").fetchall() == before
    assert count(bd_db, "select count(*) as n from bd.events where kind = 'company_moved'") == 0


def test_undo_of_a_move_made_before_the_archive_is_refused(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    r = avery.post("/api/bd/contacts/accounts/%d/move" % PRAIRIE, json={"to": "maintenance"})
    assert r.status_code == 200, r.text
    mid = r.json()["move"]["id"]
    archive(avery, PRAIRIE)
    refused(avery.post("/api/bd/contacts/accounts/moves/%d/undo" % mid), RESTORE_PRAIRIE)
    assert bd_db.execute("select category from bd.contacts where id = 21").fetchone()["category"] == "maintenance"
    assert bd_db.execute("select status from bd.tasks where id = 302").fetchone()["status"] == "snoozed"


# ── still allowed ────────────────────────────────────────────────────────────────────────────────
def test_the_start_week_still_works_on_an_archived_account(bd_seeded, bd_as_user, bd_db):
    archive(bd_as_user(AVERY), KAW)
    for who in (AVERY, EMERY):
        r = bd_as_user(who).put("/api/bd/contacts/accounts/%d/start-week" % KAW, json={"start_week": "2027-01-04"})
        assert r.status_code == 200, r.text
    assert str(bd_db.execute("select start_week from bd.companies where id = %s", (KAW,)).fetchone()["start_week"]) \
        == "2027-01-04"


def test_delete_for_good_still_works_on_an_archived_account(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    archive(avery, PRAIRIE)
    shown = avery.get("/api/bd/contacts/accounts/%d/people" % PRAIRIE).json()
    r = avery.delete("/api/bd/contacts/accounts/%d?people=%d&check=%s" % (PRAIRIE, len(shown["people"]), shown["check"]))
    assert r.status_code == 200, r.text
    assert count(bd_db, "select count(*) as n from bd.companies where id = %s", PRAIRIE) == 0
    assert count(bd_db, "select count(*) as n from bd.contacts where id = 21") == 0
