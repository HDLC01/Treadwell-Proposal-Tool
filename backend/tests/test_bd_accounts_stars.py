"""Starring a BD account (#860): PUT / DELETE /api/bd/contacts/accounts/{id}/star, and `starred` in the
payloads. Seam 2 of the ticket.

On the fixture seed (bd/ops/fixture_seed.py, today Wed 2026-11-04) Avery (1) owns five accounts: 10
Prairie Ridge Builders LLC, 12 Cottonwood & Sons Paving, 14 Cedar Creek Concrete, 16 Bluestem
Logistics (Blair has someone there too; Avery is the owner by name) and 17 Kaw Valley Cold Storage
(maintenance). Blair (2) owns 11, 13 and 15. Nobody owns anyone at 18 Osage Plains Brewing.

    salesperson  Avery (1), Blair (2)   assistant  Casey (3)   manager  Devon (4)
    admin        Emery (5)              super admin  Frankie (6)

The account's owner and the BD admins star and unstar; any other salesperson is refused, and the
assistant and the manager at the door. A star belongs to the account's owner, whoever pressed it. Five
at most per salesperson; the sixth is refused with the owner's sentence. A star changes no list this
week (it counts from the next Friday list). Everything here is made up.
"""
from __future__ import annotations

import pytest

from bd import weekly

AVERY, BLAIR, CASEY, DEVON, EMERY, FRANKIE = 1, 2, 3, 4, 5, 6
PRAIRIE, COTTONWOOD, CEDAR, BLUESTEM, KAW, OSAGE = 10, 12, 14, 16, 17, 18
BLAIRS = 11
URL = "/api/bd/contacts/accounts/%s/star"
NOT_YOURS = "Only the account's owner or a BD admin can star it."
TOO_MANY = "You can star up to 5 companies. Take a star off first."
NO_OWNER = "Nobody owns anyone at this company yet, so it has no list to be on."
AVERY_REF = {"id": AVERY, "name": "Avery Quill"}
BLAIR_REF = {"id": BLAIR, "name": "Blair Fenn"}
MERGE_URL = "/api/bd/contacts/accounts/%s/merge"
UNDO_URL = "/api/bd/contacts/accounts/merges/%s/undo"


def star(client, company):
    return client.put(URL % company)


def unstar(client, company):
    return client.delete(URL % company)


def stored(db, company):
    r = db.execute("select starred_by, starred_at from bd.companies where id = %s", (company,)).fetchone()
    return r["starred_by"], r["starred_at"] is not None


def account_row(client, company, category="bd"):
    r = client.get("/api/bd/contacts/accounts?category=%s&limit=100" % category)
    assert r.status_code == 200, r.text
    return {a["id"]: a for a in r.json()["items"]}[company]


def test_the_owner_stars_an_account(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    assert account_row(avery, BLUESTEM)["starred"] is False
    r = star(avery, BLUESTEM)
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "company": {"id": BLUESTEM, "name": "Bluestem Logistics"}, "starred": True,
                        "owner": AVERY_REF, "stars": 1}
    assert stored(bd_db, BLUESTEM) == (AVERY, True)
    assert account_row(avery, BLUESTEM)["starred"] is True
    assert account_row(avery, PRAIRIE)["starred"] is False
    ev = bd_db.execute("select kind, actor_id, contact_id, data from bd.events where kind like 'account_%' order by id").fetchall()
    assert [(e["kind"], e["actor_id"], e["contact_id"], e["data"]) for e in ev] == [
        ("account_starred", AVERY, None, {"company_id": BLUESTEM, "owner_id": AVERY})]


def test_starring_again_changes_nothing(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    assert star(avery, BLUESTEM).status_code == 200
    at = bd_db.execute("select starred_at from bd.companies where id = %s", (BLUESTEM,)).fetchone()["starred_at"]
    r = star(avery, BLUESTEM)
    assert r.status_code == 200 and r.json()["stars"] == 1
    assert bd_db.execute("select starred_at from bd.companies where id = %s", (BLUESTEM,)).fetchone()["starred_at"] == at
    assert bd_db.execute("select count(*) as n from bd.events where kind = 'account_starred'").fetchone()["n"] == 1


@pytest.mark.parametrize("who", [EMERY, FRANKIE])
def test_a_bd_admin_stars_it_for_the_owner(bd_seeded, bd_as_user, bd_db, who):
    r = star(bd_as_user(who), KAW)
    assert r.status_code == 200, r.text
    assert r.json()["owner"] == AVERY_REF and r.json()["starred"] is True
    assert stored(bd_db, KAW) == (AVERY, True), "the star is the owner's, not the admin's"
    assert account_row(bd_as_user(AVERY), KAW, "maintenance")["starred"] is True
    r = unstar(bd_as_user(who), KAW)
    assert r.status_code == 200 and r.json()["starred"] is False
    assert stored(bd_db, KAW) == (None, False)


def test_another_salesperson_is_refused_and_nothing_changes(bd_seeded, bd_as_user, bd_db):
    blair = bd_as_user(BLAIR)
    r = star(blair, BLUESTEM)
    assert r.status_code == 403 and r.json()["message"] == NOT_YOURS
    assert stored(bd_db, BLUESTEM) == (None, False)
    assert star(bd_as_user(AVERY), BLUESTEM).status_code == 200
    r = unstar(blair, BLUESTEM)
    assert r.status_code == 403 and r.json()["message"] == NOT_YOURS
    assert stored(bd_db, BLUESTEM) == (AVERY, True)


@pytest.mark.parametrize("who", [CASEY, DEVON])
def test_the_assistant_and_the_manager_are_refused_at_the_door(bd_seeded, bd_as_user, bd_db, who):
    client = bd_as_user(who)
    assert star(client, BLUESTEM).status_code == 403
    assert unstar(client, BLUESTEM).status_code == 403
    assert stored(bd_db, BLUESTEM) == (None, False)


@pytest.mark.parametrize("company", ["99999", "abc", "0"])
def test_an_unknown_account_is_404(bd_seeded, bd_as_user, company):
    avery = bd_as_user(AVERY)
    assert star(avery, company).status_code == 404
    assert unstar(avery, company).status_code == 404


def test_a_merged_away_account_is_refused(bd_seeded, bd_as_user, bd_db):
    bd_db.execute("update bd.companies set merged_into = %s, merged_at = bd_now(), merged_by = %s where id = %s",
                  (PRAIRIE + 1, EMERY, PRAIRIE))
    r = star(bd_as_user(EMERY), PRAIRIE)
    assert r.status_code == 409 and r.json()["message"] == "This account is already merged into another."


@pytest.mark.parametrize("who", [EMERY, AVERY])
def test_an_account_nobody_owns_cannot_be_starred(bd_seeded, bd_as_user, bd_db, who):
    """The contract's 409 for a salesperson too, not a 403 that says only the owner may (review #6)."""
    r = star(bd_as_user(who), OSAGE)
    assert r.status_code == 409 and r.json()["message"] == NO_OWNER
    assert stored(bd_db, OSAGE) == (None, False)


def test_the_sixth_star_is_refused_with_the_owners_sentence(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    for n, co in enumerate((PRAIRIE, COTTONWOOD, CEDAR, BLUESTEM, KAW), start=1):
        r = star(avery, co)
        assert r.status_code == 200 and r.json()["stars"] == n, r.text
    bd_db.execute("update bd.contacts set owner_id = %s where id = 32", (AVERY,))       # Osage is Avery's now
    r = star(avery, OSAGE)
    assert r.status_code == 409 and r.json()["message"] == TOO_MANY
    assert stored(bd_db, OSAGE) == (None, False)
    r = star(bd_as_user(EMERY), OSAGE)
    assert r.status_code == 409 and r.json()["message"] == TOO_MANY, "an admin cannot go past five either"
    assert star(avery, KAW).status_code == 200, "starring one already starred is not a sixth"
    assert unstar(avery, KAW).json() == {"ok": True, "company": {"id": KAW, "name": "Kaw Valley Cold Storage"},
                                          "starred": False, "owner": AVERY_REF, "stars": 4}
    r = star(avery, OSAGE)
    assert r.status_code == 200 and r.json()["stars"] == 5
    assert star(bd_as_user(BLAIR), BLAIRS).status_code == 200, "Blair's five are his own"


def test_taking_a_star_off_that_is_not_there_is_fine(bd_seeded, bd_as_user, bd_db):
    r = unstar(bd_as_user(AVERY), BLUESTEM)
    assert r.status_code == 200 and r.json()["starred"] is False and r.json()["stars"] == 0
    assert bd_db.execute("select count(*) as n from bd.events where kind like 'account_%'").fetchone()["n"] == 0


def test_whoever_holds_an_old_star_can_still_take_it_off(bd_seeded, bd_as_user, bd_db):
    """The account changed hands after Blair starred it: the star still counts as his, so he may take
    it off; the new owner may too."""
    bd_db.execute("update bd.companies set starred_by = %s, starred_at = bd_now() where id = %s", (BLAIR, BLUESTEM))
    r = unstar(bd_as_user(BLAIR), BLUESTEM)
    assert r.status_code == 200 and r.json()["starred"] is False
    assert stored(bd_db, BLUESTEM) == (None, False)


def test_a_star_changes_nothing_on_this_weeks_list(bd_seeded, bd_as_user, bd_db):
    before = bd_db.execute("select id, batch_id, contact_id, status from bd.tasks order by id").fetchall()
    assert star(bd_as_user(AVERY), BLUESTEM).status_code == 200
    assert unstar(bd_as_user(AVERY), CEDAR).status_code == 200
    assert bd_db.execute("select id, batch_id, contact_id, status from bd.tasks order by id").fetchall() == before


# ── `starred` in the payloads ────────────────────────────────────────────────────────────────
def test_the_contact_answer_says_whether_the_account_is_starred_and_whose_it_is(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    got = avery.get("/api/bd/contacts/27").json()
    assert got["account"] == {"id": BLUESTEM, "starred": False, "owner": AVERY_REF, "starred_by": None}
    assert star(avery, BLUESTEM).status_code == 200
    assert avery.get("/api/bd/contacts/27").json()["account"]["starred"] is True
    assert avery.get("/api/bd/contacts/27").json()["account"]["starred_by"] == AVERY_REF
    assert bd_as_user(CASEY).get("/api/bd/contacts/32").json()["account"] == {
        "id": OSAGE, "starred": False, "owner": None, "starred_by": None}
    bd_db.execute("update bd.companies set starred_by = %s where id = %s", (BLAIR, BLUESTEM))
    assert avery.get("/api/bd/contacts/27").json()["account"]["starred_by"] == BLAIR_REF


def test_this_weeks_rows_say_starred_and_the_account_tab(bd_seeded, bd_as_user):
    avery = bd_as_user(AVERY)
    assert star(avery, CEDAR).status_code == 200
    rows = {r["company"]["id"]: r for r in avery.get("/api/bd/week").json()["week"]["rows"]}
    assert {co: r["starred"] for co, r in rows.items()} == {KAW: False, PRAIRIE: False, CEDAR: True}
    assert {co: r["category"] for co, r in rows.items()} == {KAW: "maintenance", PRAIRIE: "bd", CEDAR: "bd"}


def test_a_week_row_names_the_accounts_owner_not_the_weeks_owner(bd_seeded, bd_as_user, bd_db):
    """Review #1 and #2. Blair's week holds Bluestem (Sam 28), but Bluestem is Avery's account: its star
    would be Avery's, so the row says so (`account_owner`) and the page offers Blair no button. A star
    Blair still holds there (the account changed hands) is his to take off: the row says whose star it
    is (`starred_by`)."""
    blair = bd_as_user(BLAIR)

    def rows():
        return {r["company"]["id"]: r for r in blair.get("/api/bd/week").json()["week"]["rows"]}

    got = rows()
    assert (got[BLUESTEM]["account_owner"], got[BLUESTEM]["starred_by"]) == (AVERY_REF, None)
    assert got[BLAIRS]["account_owner"] == BLAIR_REF
    assert star(blair, BLUESTEM).status_code == 403
    bd_db.execute("update bd.companies set starred_by = %s, starred_at = bd_now() where id = %s", (BLAIR, BLUESTEM))
    assert rows()[BLUESTEM]["starred_by"] == BLAIR_REF
    assert unstar(blair, BLUESTEM).status_code == 200


def test_an_account_row_names_whose_star_it_would_be_and_whose_it_is(bd_seeded, bd_as_user, bd_db):
    """Review #2 and #5. Nora (31) moves to Kaw Valley's BD tab as Blair's: the BD tab now names Blair,
    so the star would be Blair's on both tabs, though the Maintenance tab's row still names Avery as its
    `owner`. A star Avery still holds there is his to take off."""
    bd_db.execute("update bd.contacts set category = 'bd', owner_id = %s where id = 31", (BLAIR,))
    avery = bd_as_user(AVERY)
    maint = account_row(avery, KAW, "maintenance")
    assert (maint["owner"], maint["account_owner"], maint["starred_by"]) == (AVERY_REF, BLAIR_REF, None)
    assert account_row(avery, KAW)["account_owner"] == BLAIR_REF
    assert account_row(avery, PRAIRIE)["account_owner"] == AVERY_REF
    assert star(avery, KAW).status_code == 403
    bd_db.execute("update bd.companies set starred_by = %s, starred_at = bd_now() where id = %s", (AVERY, KAW))
    assert account_row(avery, KAW, "maintenance")["starred_by"] == AVERY_REF
    assert account_row(avery, KAW)["starred_by"] == AVERY_REF
    assert unstar(avery, KAW).status_code == 200


def test_a_bd_row_whose_person_moved_to_maintenance_mid_week_stays_a_bd_row(bd_seeded, bd_as_user, bd_db):
    """Review #7 (#870: a move mid-week changes nothing on the week). Only a row the build put there for
    a star takes its first person's tab; Dana's Prairie Ridge row stays a BD row."""
    bd_db.execute("update bd.contacts set category = 'maintenance' where id = 21")
    rows = {r["company"]["id"]: r for r in bd_as_user(AVERY).get("/api/bd/week").json()["week"]["rows"]}
    assert rows[PRAIRIE]["category"] == "bd"


def test_a_starred_maintenance_account_row_shows_its_maintenance_people(bd_seeded, bd_as_user, bd_db, bd_today):
    """Built on Friday Nov 6 for Nov 9 with Kaw Valley starred: one star row (a BD kind, so it is done as
    a BD row is), its tab is maintenance, and it shows the account's maintenance people."""
    bd_db.execute("update bd.companies set starred_by = %s, starred_at = bd_now() where id = %s", (AVERY, KAW))
    bd_today("2026-11-06")
    weekly.build_batch(bd_db, AVERY, "2026-11-06")
    week = bd_as_user(AVERY).get("/api/bd/week?week_start=2026-11-09").json()["week"]
    first = week["rows"][0]
    assert (first["company"]["id"], first["starred"], first["category"], first["section"]) == (KAW, True, "maintenance", "ten")
    assert first["kind"] != "maintenance" and first["reasons"][0] == "Starred account"
    assert sorted(p["id"] for p in first["people"]) == [30, 31]
    assert week["due_count"] == 0, "a star is not a maintenance follow-up"


@pytest.mark.parametrize("who, can", [(AVERY, True), (BLAIR, True), (CASEY, False), (DEVON, False),
                                      (EMERY, True), (FRANKIE, True)])
def test_can_star_account_is_true_exactly_when_the_route_lets_the_person_in(bd_seeded, bd_as_user, who, can):
    client = bd_as_user(who)
    assert client.get("/api/bd/me").json()["can"]["star_account"] is can
    # The door: only a salesperson and the admins get past it (Blair then is refused as not the owner).
    assert (star(client, BLUESTEM).json().get("message") != "Your role can't do that.") is can


# ── a merge carries the star (review #4: "a star never ends on its own") ──────────────────────────
def starred_at(db, company):
    return db.execute("select starred_at from bd.companies where id = %s", (company,)).fetchone()["starred_at"]


def merge(client, loser, into):
    r = client.post(MERGE_URL % loser, json={"into": into, "name_from": into})
    assert r.status_code == 200, r.text
    return r.json()["merge"]["id"]


def undo(client, merge_id):
    r = client.post(UNDO_URL % merge_id)
    assert r.status_code == 200, r.text


def test_a_merge_carries_the_star_to_the_account_kept_and_undo_puts_it_back(bd_seeded, bd_as_user, bd_db):
    avery, casey = bd_as_user(AVERY), bd_as_user(CASEY)
    assert star(avery, PRAIRIE).status_code == 200
    at = starred_at(bd_db, PRAIRIE)
    mid = merge(casey, PRAIRIE, COTTONWOOD)
    assert stored(bd_db, COTTONWOOD) == (AVERY, True) and starred_at(bd_db, COTTONWOOD) == at
    assert stored(bd_db, PRAIRIE) == (None, False)
    assert weekly.load_stars(bd_db, AVERY) == [COTTONWOOD]
    assert star(avery, CEDAR).json()["stars"] == 2, "the star moved; it was not lost nor doubled"
    undo(casey, mid)
    assert stored(bd_db, PRAIRIE) == (AVERY, True) and starred_at(bd_db, PRAIRIE) == at
    assert stored(bd_db, COTTONWOOD) == (None, False)
    assert weekly.load_stars(bd_db, AVERY) == [PRAIRIE, CEDAR]


def test_a_merge_into_a_starred_account_keeps_that_star(bd_seeded, bd_as_user, bd_db):
    avery, casey = bd_as_user(AVERY), bd_as_user(CASEY)
    assert star(avery, PRAIRIE).status_code == 200 and star(avery, COTTONWOOD).status_code == 200
    mid = merge(casey, PRAIRIE, COTTONWOOD)
    assert weekly.load_stars(bd_db, AVERY) == [COTTONWOOD]
    undo(casey, mid)
    assert weekly.load_stars(bd_db, AVERY) == [PRAIRIE, COTTONWOOD]


def test_undo_leaves_a_star_off_that_was_taken_off_since(bd_seeded, bd_as_user, bd_db):
    avery, casey = bd_as_user(AVERY), bd_as_user(CASEY)
    assert star(avery, PRAIRIE).status_code == 200
    mid = merge(casey, PRAIRIE, COTTONWOOD)
    assert unstar(avery, COTTONWOOD).status_code == 200
    undo(casey, mid)
    assert stored(bd_db, PRAIRIE) == (None, False) and stored(bd_db, COTTONWOOD) == (None, False)
