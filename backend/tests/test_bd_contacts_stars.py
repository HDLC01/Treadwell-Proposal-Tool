"""Starring a contact (#861): PUT / DELETE /api/bd/contacts/{id}/star, and `starred` in the payloads.
Seam 2 of the ticket.

On the fixture seed (bd/ops/fixture_seed.py, today Wed 2026-11-04): Bluestem Logistics (16) holds Lena
Ortiz 27 (Avery's), Sam Achebe 28 (Blair's) and Ines Varga 29 (Devon's); Kaw Valley Cold Storage (17)
holds Hal Brecken 30 and Nora Lindqvist 31 (Avery's, maintenance). Avery's This Week holds Kaw Valley
(Hal's task 301, Due now), Prairie Ridge (Dana 21, task 302) and Cedar Creek (Priya 25, done).

    salesperson  Avery (1), Blair (2)   assistant  Casey (3)   manager  Devon (4)
    admin        Emery (5)              super admin  Frankie (6)

The contact's owner and the BD admins star and unstar; any other salesperson is refused, and the
assistant and the manager at the door. One per company: starring someone else there moves the star
in the same change. A star puts no company on any list. Everything here is made up.
"""
from __future__ import annotations

import pytest

AVERY, BLAIR, CASEY, DEVON, EMERY, FRANKIE = 1, 2, 3, 4, 5, 6
DANA, LENA, SAM, INES, HAL, NORA = 21, 27, 28, 29, 30, 31
PRAIRIE, BLUESTEM, KAW = 10, 16, 17
URL = "/api/bd/contacts/%s/star"
NOT_YOURS = "Only the contact's owner or a BD admin can star them."
MERGE_URL = "/api/bd/contacts/accounts/%s/merge"
UNDO_URL = "/api/bd/contacts/accounts/merges/%s/undo"


def star(client, contact):
    return client.put(URL % contact)


def unstar(client, contact):
    return client.delete(URL % contact)


def lead(db, company):
    return db.execute("select starred_contact_id from bd.companies where id = %s", (company,)).fetchone()["starred_contact_id"]


def contact(client, cid):
    r = client.get("/api/bd/contacts/%s" % cid)
    assert r.status_code == 200, r.text
    return r.json()["contact"]


def events(db):
    return [(e["kind"], e["actor_id"], e["contact_id"], e["data"]) for e in db.execute(
        "select kind, actor_id, contact_id, data from bd.events where kind like 'contact_%star%' order by id").fetchall()]


def test_the_owner_stars_a_contact(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    assert contact(avery, LENA)["starred"] is False
    r = star(avery, LENA)
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "contact": {"id": LENA, "name": "Lena Ortiz"},
                        "company": {"id": BLUESTEM, "name": "Bluestem Logistics"}, "starred": True, "moved_from": None}
    assert lead(bd_db, BLUESTEM) == LENA
    assert contact(avery, LENA)["starred"] is True
    assert contact(avery, SAM)["starred"] is False
    assert events(bd_db) == [("contact_starred", AVERY, LENA, {"company_id": BLUESTEM, "moved_from": None})]


def test_starring_someone_else_there_moves_the_star(bd_seeded, bd_as_user, bd_db):
    assert star(bd_as_user(AVERY), LENA).status_code == 200
    r = star(bd_as_user(BLAIR), SAM)
    assert r.status_code == 200, r.text
    assert r.json()["moved_from"] == {"id": LENA, "name": "Lena Ortiz"} and r.json()["starred"] is True
    assert lead(bd_db, BLUESTEM) == SAM
    avery = bd_as_user(AVERY)
    assert (contact(avery, LENA)["starred"], contact(avery, SAM)["starred"]) == (False, True), "one per company"
    assert events(bd_db)[-1] == ("contact_starred", BLAIR, SAM, {"company_id": BLUESTEM, "moved_from": LENA})


def test_starring_again_changes_nothing(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    assert star(avery, LENA).status_code == 200
    r = star(avery, LENA)
    assert r.status_code == 200 and r.json()["starred"] is True and r.json()["moved_from"] is None
    assert len(events(bd_db)) == 1


def test_the_owner_takes_the_star_off(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    assert star(avery, LENA).status_code == 200
    r = unstar(avery, LENA)
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "contact": {"id": LENA, "name": "Lena Ortiz"},
                        "company": {"id": BLUESTEM, "name": "Bluestem Logistics"}, "starred": False, "moved_from": None}
    assert lead(bd_db, BLUESTEM) is None
    assert events(bd_db)[-1] == ("contact_unstarred", AVERY, LENA, {"company_id": BLUESTEM})


def test_taking_a_star_off_someone_without_one_leaves_the_companys_star_alone(bd_seeded, bd_as_user, bd_db):
    assert star(bd_as_user(BLAIR), SAM).status_code == 200
    r = unstar(bd_as_user(AVERY), LENA)
    assert r.status_code == 200 and r.json()["starred"] is False
    assert lead(bd_db, BLUESTEM) == SAM
    assert [e[0] for e in events(bd_db)] == ["contact_starred"]


@pytest.mark.parametrize("who", [EMERY, FRANKIE])
def test_a_bd_admin_stars_and_unstars_anyones_contact(bd_seeded, bd_as_user, bd_db, who):
    admin = bd_as_user(who)
    assert star(admin, INES).status_code == 200
    assert lead(bd_db, BLUESTEM) == INES
    assert unstar(admin, INES).status_code == 200
    assert lead(bd_db, BLUESTEM) is None


def test_another_salesperson_is_refused_and_nothing_changes(bd_seeded, bd_as_user, bd_db):
    blair = bd_as_user(BLAIR)
    r = star(blair, LENA)
    assert r.status_code == 403 and r.json()["message"] == NOT_YOURS
    assert lead(bd_db, BLUESTEM) is None
    assert star(bd_as_user(AVERY), LENA).status_code == 200
    r = unstar(blair, LENA)
    assert r.status_code == 403 and r.json()["message"] == NOT_YOURS
    assert lead(bd_db, BLUESTEM) == LENA


@pytest.mark.parametrize("who", [CASEY, DEVON])
def test_the_assistant_and_the_manager_are_refused_at_the_door(bd_seeded, bd_as_user, bd_db, who):
    client = bd_as_user(who)
    assert star(client, INES).status_code == 403
    assert unstar(client, INES).status_code == 403
    assert lead(bd_db, BLUESTEM) is None


@pytest.mark.parametrize("cid", ["99999", "abc", "0"])
def test_an_unknown_contact_is_404(bd_seeded, bd_as_user, cid):
    avery = bd_as_user(AVERY)
    assert star(avery, cid).status_code == 404
    assert unstar(avery, cid).status_code == 404


def test_a_star_puts_no_company_on_any_list(bd_seeded, bd_as_user, bd_db):
    before = bd_db.execute("select count(*) as n from bd.tasks").fetchone()["n"]
    assert star(bd_as_user(AVERY), LENA).status_code == 200
    assert bd_db.execute("select count(*) as n from bd.tasks").fetchone()["n"] == before
    rows = bd_as_user(AVERY).get("/api/bd/week").json()["week"]["rows"]
    assert BLUESTEM not in [r["company"]["id"] for r in rows]


# ── the payloads ─────────────────────────────────────────────────────────────────────────────
def week_rows(client):
    return {r["company"]["id"]: r for r in client.get("/api/bd/week").json()["week"]["rows"]}


def test_this_weeks_row_leads_with_the_starred_person_at_once(bd_seeded, bd_as_user):
    """Kaw Valley's row is Hal's (task 301); Nora starred mid-week leads it now, so Call and Next up dial
    her. The row itself (its id, kind and reasons) is the same row."""
    avery = bd_as_user(AVERY)
    before = week_rows(avery)[KAW]
    assert [p["id"] for p in before["people"]] == [HAL, NORA]
    assert [p["starred"] for p in before["people"]] == [False, False]
    assert before["people"][0]["owner"] == {"id": AVERY, "name": "Avery Quill"}
    assert star(avery, NORA).status_code == 200
    after = week_rows(avery)[KAW]
    assert [p["id"] for p in after["people"]] == [NORA, HAL]
    assert [p["starred"] for p in after["people"]] == [True, False]
    assert (after["id"], after["kind"], after["reasons"]) == (before["id"], before["kind"], before["reasons"])
    assert [p["task_id"] for p in after["people"]] == [None, 301]
    assert unstar(avery, NORA).status_code == 200
    assert [p["id"] for p in week_rows(avery)[KAW]["people"]] == [HAL, NORA], "back to the task's person first"


def test_a_starred_person_marked_not_the_right_one_does_not_lead(bd_seeded, bd_as_user):
    avery = bd_as_user(AVERY)
    r = avery.post("/api/bd/tasks/301/not-right-person", json={"contact_id": NORA})
    assert r.status_code == 200, r.text
    assert star(avery, NORA).status_code == 200
    assert [p["id"] for p in week_rows(avery)[KAW]["people"]] == [HAL, NORA]


def test_the_contacts_page_rows_say_who_is_starred(bd_seeded, bd_as_user):
    avery = bd_as_user(AVERY)
    assert star(avery, NORA).status_code == 200
    accounts = avery.get("/api/bd/contacts/accounts?category=maintenance&limit=100").json()["items"]
    kaw = {a["id"]: a for a in accounts}[KAW]
    assert {p["id"]: p["starred"] for p in kaw["people"]} == {HAL: False, NORA: True}
    listed = {c["id"]: c["starred"] for c in avery.get("/api/bd/contacts?limit=100").json()["items"]}
    assert listed[NORA] is True and listed[HAL] is False and listed[DANA] is False


# ── merges ───────────────────────────────────────────────────────────────────────────────────
def merge(client, loser, into):
    r = client.post(MERGE_URL % loser, json={"into": into, "name_from": into})
    assert r.status_code == 200, r.text
    return r.json()["merge"]["id"]


def undo(client, merge_id):
    r = client.post(UNDO_URL % merge_id)
    assert r.status_code == 200, r.text


def test_a_merge_carries_the_starred_contact_and_undo_puts_it_back(bd_seeded, bd_as_user, bd_db):
    """Prairie Ridge (Dana starred) merges into Bluestem, which has none: Dana leads Bluestem. Undo takes
    Dana back to Prairie Ridge, starred there, and Bluestem has none again."""
    avery, casey = bd_as_user(AVERY), bd_as_user(CASEY)
    assert star(avery, DANA).status_code == 200
    mid = merge(casey, PRAIRIE, BLUESTEM)
    assert lead(bd_db, BLUESTEM) == DANA and contact(avery, DANA)["starred"] is True
    undo(casey, mid)
    assert lead(bd_db, PRAIRIE) == DANA and contact(avery, DANA)["starred"] is True
    assert lead(bd_db, BLUESTEM) is None


def test_a_merge_into_a_company_with_a_starred_contact_keeps_that_one(bd_seeded, bd_as_user, bd_db):
    avery, casey = bd_as_user(AVERY), bd_as_user(CASEY)
    assert star(avery, DANA).status_code == 200 and star(avery, LENA).status_code == 200
    mid = merge(casey, PRAIRIE, BLUESTEM)
    assert lead(bd_db, BLUESTEM) == LENA
    assert (contact(avery, DANA)["starred"], contact(avery, LENA)["starred"]) == (False, True)
    undo(casey, mid)
    assert (lead(bd_db, PRAIRIE), lead(bd_db, BLUESTEM)) == (DANA, LENA)


def test_undo_leaves_a_starred_contact_off_that_was_taken_off_since(bd_seeded, bd_as_user, bd_db):
    avery, casey = bd_as_user(AVERY), bd_as_user(CASEY)
    assert star(avery, DANA).status_code == 200
    mid = merge(casey, PRAIRIE, BLUESTEM)
    assert unstar(avery, DANA).status_code == 200
    undo(casey, mid)
    assert (lead(bd_db, PRAIRIE), lead(bd_db, BLUESTEM)) == (None, None)


def test_undo_takes_off_a_star_put_on_someone_it_moves_back(bd_seeded, bd_as_user, bd_db):
    """After the merge the star at Bluestem moves from Lena (its own) to Dana; Undo takes Dana back to
    Prairie Ridge, so Bluestem's star on her comes off (it would count nowhere there)."""
    avery, casey = bd_as_user(AVERY), bd_as_user(CASEY)
    assert star(avery, LENA).status_code == 200
    mid = merge(casey, PRAIRIE, BLUESTEM)
    assert star(avery, DANA).json()["moved_from"] == {"id": LENA, "name": "Lena Ortiz"}
    undo(casey, mid)
    assert lead(bd_db, BLUESTEM) is None
