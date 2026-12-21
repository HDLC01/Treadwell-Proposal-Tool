"""Primary contacts (#1015, spec #1009): PUT / DELETE /api/bd/contacts/{id}/primary, `primary` in the
payloads, a company change, a merge and its Undo, and the history lines. Seam 1 of the spec (the BD HTTP
API against the test Postgres).

On the fixture seed (bd/ops/fixture_seed.py, today Wed 2026-11-04): Bluestem Logistics (16) holds Lena
Ortiz 27 (Avery's), Sam Achebe 28 (Blair's) and Ines Varga 29 (Devon's); Kaw Valley Cold Storage (17)
holds Hal Brecken 30 and Nora Lindqvist 31 (Avery's, maintenance). Avery's This Week holds Kaw Valley
(Hal's task 301, Due now), Prairie Ridge (Dana 21, task 302) and Cedar Creek (Priya 25, done).

    salesperson  Avery (1), Blair (2)   assistant  Casey (3)   manager  Devon (4)
    admin        Emery (5)              super admin  Frankie (6)

The contact's owner and the BD admins mark and unmark; any other salesperson is refused, and the
assistant and the manager at the door. An account may have several Primary contacts: marking one never
unmarks another. Being primary puts no company on any list. Everything here is made up.

Kaw Valley's row people scored by hand as the Friday build scores them (priority.py), on Nov 4:
    Nora 31  never followed up, so due: "Never contacted" 40 + not confirmed 8          = 48
    Hal 30   last live talk Aug 20 (76 days, 120-day maintenance cadence): 30 * 76 / 120 = 19
             + not confirmed 8 (not due until Dec 18, so scored with Kaw Valley's misses: 0) = 27
"""
from __future__ import annotations

import pytest

AVERY, BLAIR, CASEY, DEVON, EMERY, FRANKIE = 1, 2, 3, 4, 5, 6
DANA, LENA, SAM, INES, HAL, NORA = 21, 27, 28, 29, 30, 31
PRAIRIE, COTTONWOOD, BLUESTEM, KAW = 10, 12, 16, 17
URL = "/api/bd/contacts/%s/primary"
NOT_YOURS = "Only the contact's owner or a BD admin can mark a primary contact."
MERGE_URL = "/api/bd/contacts/accounts/%s/merge"
UNDO_URL = "/api/bd/contacts/accounts/merges/%s/undo"


def mark(client, contact):
    return client.put(URL % contact)


def unmark(client, contact):
    return client.delete(URL % contact)


def primaries(db, company=None):
    """{contact id: who marked them} of every Primary contact (at `company`)."""
    rows = db.execute("select id, primary_by from bd.contacts where primary_at is not null"
                      + (" and company_id = %s" if company else "") + " order by id",
                      (company,) if company else ()).fetchall()
    return {r["id"]: r["primary_by"] for r in rows}


def contact(client, cid):
    r = client.get("/api/bd/contacts/%s" % cid)
    assert r.status_code == 200, r.text
    return r.json()["contact"]


def events(db):
    return [(e["kind"], e["actor_id"], e["contact_id"], e["data"]) for e in db.execute(
        "select kind, actor_id, contact_id, data from bd.events where kind like 'contact_%primary%' order by id").fetchall()]


def test_the_owner_marks_a_primary_contact(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    assert contact(avery, LENA)["primary"] is False
    r = mark(avery, LENA)
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "contact": {"id": LENA, "name": "Lena Ortiz"},
                        "company": {"id": BLUESTEM, "name": "Bluestem Logistics"}, "primary": True}
    assert primaries(bd_db) == {LENA: AVERY}
    assert contact(avery, LENA)["primary"] is True
    assert contact(avery, SAM)["primary"] is False
    assert events(bd_db) == [("contact_made_primary", AVERY, LENA, {"company_id": BLUESTEM})]


def test_a_second_primary_at_the_same_company_leaves_the_first_set(bd_seeded, bd_as_user, bd_db):
    assert mark(bd_as_user(AVERY), LENA).status_code == 200
    r = mark(bd_as_user(BLAIR), SAM)
    assert r.status_code == 200, r.text
    assert r.json()["primary"] is True and "moved_from" not in r.json()
    assert primaries(bd_db, BLUESTEM) == {LENA: AVERY, SAM: BLAIR}
    avery = bd_as_user(AVERY)
    assert (contact(avery, LENA)["primary"], contact(avery, SAM)["primary"]) == (True, True), "several per company"
    assert [e[0] for e in events(bd_db)] == ["contact_made_primary", "contact_made_primary"]


def test_marking_again_changes_nothing(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    assert mark(avery, LENA).status_code == 200
    at = bd_db.execute("select primary_at from bd.contacts where id = %s", (LENA,)).fetchone()["primary_at"]
    r = mark(bd_as_user(EMERY), LENA)
    assert r.status_code == 200 and r.json()["primary"] is True
    assert len(events(bd_db)) == 1
    assert primaries(bd_db) == {LENA: AVERY}, "still marked by Avery"
    assert bd_db.execute("select primary_at from bd.contacts where id = %s", (LENA,)).fetchone()["primary_at"] == at


def test_the_owner_unmarks_and_only_that_one_goes(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    assert mark(avery, LENA).status_code == 200 and mark(bd_as_user(BLAIR), SAM).status_code == 200
    r = unmark(avery, LENA)
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "contact": {"id": LENA, "name": "Lena Ortiz"},
                        "company": {"id": BLUESTEM, "name": "Bluestem Logistics"}, "primary": False}
    assert primaries(bd_db) == {SAM: BLAIR}
    assert events(bd_db)[-1] == ("contact_primary_removed", AVERY, LENA, {"company_id": BLUESTEM})


def test_unmarking_someone_who_is_not_primary_changes_nothing(bd_seeded, bd_as_user, bd_db):
    assert mark(bd_as_user(BLAIR), SAM).status_code == 200
    r = unmark(bd_as_user(AVERY), LENA)
    assert r.status_code == 200 and r.json()["primary"] is False
    assert primaries(bd_db) == {SAM: BLAIR}
    assert [e[0] for e in events(bd_db)] == ["contact_made_primary"]


@pytest.mark.parametrize("who", [EMERY, FRANKIE])
def test_a_bd_admin_marks_and_unmarks_anyones_contact(bd_seeded, bd_as_user, bd_db, who):
    admin = bd_as_user(who)
    assert mark(admin, INES).status_code == 200
    assert primaries(bd_db) == {INES: who}
    assert unmark(admin, INES).status_code == 200
    assert primaries(bd_db) == {}


def test_another_salesperson_is_refused_and_nothing_changes(bd_seeded, bd_as_user, bd_db):
    blair = bd_as_user(BLAIR)
    r = mark(blair, LENA)
    assert r.status_code == 403 and r.json()["message"] == NOT_YOURS
    assert primaries(bd_db) == {}
    assert mark(bd_as_user(AVERY), LENA).status_code == 200
    r = unmark(blair, LENA)
    assert r.status_code == 403 and r.json()["message"] == NOT_YOURS
    assert primaries(bd_db) == {LENA: AVERY}
    assert len(events(bd_db)) == 1


@pytest.mark.parametrize("who", [CASEY, DEVON])
def test_the_assistant_and_the_manager_are_refused_at_the_door(bd_seeded, bd_as_user, bd_db, who):
    client = bd_as_user(who)
    assert mark(client, INES).status_code == 403
    assert unmark(client, INES).status_code == 403
    assert primaries(bd_db) == {}


@pytest.mark.parametrize("cid", ["99999", "abc", "0"])
def test_an_unknown_contact_is_404(bd_seeded, bd_as_user, cid):
    avery = bd_as_user(AVERY)
    assert mark(avery, cid).status_code == 404
    assert unmark(avery, cid).status_code == 404


def test_the_old_star_routes_are_gone(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    assert avery.put("/api/bd/contacts/%d/star" % LENA).status_code in (404, 405)
    assert avery.delete("/api/bd/contacts/%d/star" % LENA).status_code in (404, 405)
    assert primaries(bd_db) == {}


def test_a_primary_puts_no_company_on_any_list(bd_seeded, bd_as_user, bd_db):
    before = bd_db.execute("select count(*) as n from bd.tasks").fetchone()["n"]
    assert mark(bd_as_user(AVERY), LENA).status_code == 200
    assert bd_db.execute("select count(*) as n from bd.tasks").fetchone()["n"] == before
    rows = bd_as_user(AVERY).get("/api/bd/week").json()["week"]["rows"]
    assert BLUESTEM not in [r["company"]["id"] for r in rows]


# ── This Week: who a row leads with, at once ─────────────────────────────────────────────────
def week_rows(client):
    return {r["company"]["id"]: r for r in client.get("/api/bd/week").json()["week"]["rows"]}


def people(row):
    return [(p["id"], p["primary"], p["score"]) for p in row["people"]]


def test_a_rows_people_go_by_score_with_no_primary(bd_seeded, bd_as_user):
    """Kaw Valley's task is Hal's, but Nora scores 48 to his 27: the row leads with Nora, as the Friday
    build would give it. The row itself (its id, kind and reasons) is Hal's task."""
    row = week_rows(bd_as_user(AVERY))[KAW]
    assert people(row) == [(NORA, False, 48), (HAL, False, 27)]
    assert row["id"] == 301 and [p["task_id"] for p in row["people"]] == [None, 301]
    assert row["people"][0]["owner"] == {"id": AVERY, "name": "Avery Quill"}


def test_a_primary_leads_the_row_at_once_and_the_best_scoring_of_two_leads(bd_seeded, bd_as_user):
    avery = bd_as_user(AVERY)
    before = week_rows(avery)[KAW]
    assert mark(avery, HAL).status_code == 200
    after = week_rows(avery)[KAW]
    assert people(after) == [(HAL, True, 27), (NORA, False, 48)], "the primary first, whatever the score"
    assert (after["id"], after["kind"], after["reasons"]) == (before["id"], before["kind"], before["reasons"])
    assert mark(avery, NORA).status_code == 200
    assert people(week_rows(avery)[KAW]) == [(NORA, True, 48), (HAL, True, 27)], "two primaries: by score"
    assert unmark(avery, NORA).status_code == 200 and unmark(avery, HAL).status_code == 200
    assert people(week_rows(avery)[KAW]) == [(NORA, False, 48), (HAL, False, 27)]


def test_a_coworker_who_is_not_due_never_leads_a_due_row(bd_seeded, bd_as_user, bd_db):
    """Kaw Valley's "Due now" row is for Hal (task 301) and Nora (due). Avery's new coworker there, on
    the maintenance tab, was emailed two weeks ago, so is not due and holds no task: they score above
    Hal but come after both of the row's people, so neither the row's Call nor Next up's dials them."""
    x = bd_db.execute("insert into bd.contacts (company_id, name, category, owner_id, source)"
                      " values (%s, 'Wes Coworker', 'maintenance', %s, 'manual') returning id", (KAW, AVERY)).fetchone()["id"]
    bd_db.execute("insert into bd.interactions (contact_id, kind, occurred_at, summary)"
                  " values (%s, 'email', '2026-10-21T10:00:00-05:00', 'Test.')", (x,))
    row = week_rows(bd_as_user(AVERY))[KAW]
    got = {p["id"]: p for p in row["people"]}
    assert got[x]["score"] > got[HAL]["score"] and got[x]["maintenance_due"] is False
    assert got[NORA]["maintenance_due"] is True and got[HAL]["task_id"] == 301
    assert [p["id"] for p in row["people"]] == [NORA, HAL, x]


def test_a_primary_marked_not_the_right_one_does_not_lead(bd_seeded, bd_as_user):
    avery = bd_as_user(AVERY)
    assert mark(avery, NORA).status_code == 200
    r = avery.post("/api/bd/tasks/301/not-right-person", json={"contact_id": NORA})
    assert r.status_code == 200, r.text
    row = week_rows(avery)[KAW]
    assert [(p["id"], p["primary"], p["not_right_person"]) for p in row["people"]] == \
        [(HAL, False, False), (NORA, True, True)]


# ── the payloads ─────────────────────────────────────────────────────────────────────────────
def test_every_list_of_people_carries_primary(bd_seeded, bd_as_user):
    """The Contact, the Contacts page's account people and contact list items, Others at the company
    (GET /api/bd/companies/{id}), and This Week's people (above)."""
    avery = bd_as_user(AVERY)
    assert mark(avery, NORA).status_code == 200 and mark(avery, LENA).status_code == 200
    accounts = avery.get("/api/bd/contacts/accounts?category=maintenance&limit=100").json()["items"]
    kaw = {a["id"]: a for a in accounts}[KAW]
    assert {p["id"]: p["primary"] for p in kaw["people"]} == {HAL: False, NORA: True}
    listed = {c["id"]: c["primary"] for c in avery.get("/api/bd/contacts?limit=100").json()["items"]}
    assert listed[NORA] is True and listed[LENA] is True and listed[HAL] is False and listed[DANA] is False
    others = avery.get("/api/bd/companies/%d" % BLUESTEM).json()["contacts"]
    assert {o["id"]: o["primary"] for o in others} == {LENA: True, SAM: False, INES: False}
    assert contact(avery, NORA)["primary"] is True and "starred" not in contact(avery, NORA)


# ── moving company ───────────────────────────────────────────────────────────────────────────
def test_moving_to_another_company_clears_primary(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    assert mark(avery, LENA).status_code == 200
    r = avery.patch("/api/bd/contacts/%d" % LENA, json={"company": {"id": COTTONWOOD}})
    assert r.status_code == 200, r.text
    assert r.json()["contact"]["primary"] is False
    assert primaries(bd_db) == {}
    assert events(bd_db)[-1] == ("contact_primary_removed", AVERY, LENA,
                                 {"company_id": BLUESTEM, "moved_to": COTTONWOOD})
    r = avery.patch("/api/bd/contacts/%d" % LENA, json={"company": {"id": BLUESTEM}})
    assert r.status_code == 200 and r.json()["contact"]["primary"] is False, "moving back brings nothing back"


@pytest.mark.parametrize("stale", [False, True])
def test_a_move_logs_the_removal_from_the_locked_row_not_an_earlier_read(bd_seeded, bd_as_user, bd_db,
                                                                          monkeypatch, stale):
    """A mark or unmark that commits between the PATCH's first read and its update: the history follows
    the person as the move found them (their row locked), so it never ends on "Made a primary contact"
    for someone who is not one, and never logs a removal twice."""
    from bd.routers import contacts as route
    avery = bd_as_user(AVERY)
    if not stale:
        assert mark(avery, LENA).status_code == 200
    real = route._summary_row
    monkeypatch.setattr(route, "_summary_row", lambda conn, cid: dict(real(conn, cid), is_primary=stale))
    before = len(events(bd_db))
    r = avery.patch("/api/bd/contacts/%d" % LENA, json={"company": {"id": COTTONWOOD}})
    assert r.status_code == 200, r.text
    assert primaries(bd_db) == {}
    removed = [e for e in events(bd_db)[before:] if e[0] == "contact_primary_removed"]
    assert len(removed) == (0 if stale else 1)


def test_a_patch_that_keeps_the_company_keeps_primary(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    assert mark(avery, LENA).status_code == 200
    r = avery.patch("/api/bd/contacts/%d" % LENA, json={"company": {"id": BLUESTEM}, "title": "Facilities VP"})
    assert r.status_code == 200 and r.json()["contact"]["primary"] is True
    assert primaries(bd_db) == {LENA: AVERY}
    assert len(events(bd_db)) == 1


# ── merges ───────────────────────────────────────────────────────────────────────────────────
def merge(client, loser, into):
    r = client.post(MERGE_URL % loser, json={"into": into, "name_from": into})
    assert r.status_code == 200, r.text
    return r.json()["merge"]["id"]


def undo(client, merge_id):
    r = client.post(UNDO_URL % merge_id)
    assert r.status_code == 200, r.text


def stars(db):
    return {r["id"]: r["starred_contact_id"] for r in db.execute(
        "select id, starred_contact_id from bd.companies where id = any(%s) order by id",
        ([PRAIRIE, BLUESTEM],)).fetchall()}


def test_a_merge_keeps_every_primary_and_writes_no_star(bd_seeded, bd_as_user, bd_db):
    """Prairie Ridge (Dana primary) merges into Bluestem (Lena primary): Bluestem then has both. Undo
    takes Dana back to Prairie Ridge, still primary."""
    avery, casey = bd_as_user(AVERY), bd_as_user(CASEY)
    assert mark(avery, DANA).status_code == 200 and mark(avery, LENA).status_code == 200
    mid = merge(casey, PRAIRIE, BLUESTEM)
    assert primaries(bd_db, BLUESTEM) == {DANA: AVERY, LENA: AVERY}
    assert stars(bd_db) == {PRAIRIE: None, BLUESTEM: None}, "the old star column is left alone"
    event = bd_db.execute("select data from bd.events where id = %s", (mid,)).fetchone()["data"]
    assert "lead" not in event
    undo(casey, mid)
    assert primaries(bd_db, PRAIRIE) == {DANA: AVERY} and primaries(bd_db, BLUESTEM) == {LENA: AVERY}


def test_undo_of_an_old_merge_holding_a_lead_changes_nothing_about_primaries(bd_seeded, bd_as_user, bd_db):
    """A merge made before Primary contacts carried Prairie Ridge's Starred contact to Bluestem ("lead" in
    its event, and Bluestem's starred_contact_id). Its Undo moves the people back and touches neither."""
    avery, casey = bd_as_user(AVERY), bd_as_user(CASEY)
    assert mark(avery, LENA).status_code == 200
    mid = merge(casey, PRAIRIE, BLUESTEM)
    bd_db.execute("update bd.events set data = data || jsonb_build_object('lead', %s::bigint) where id = %s", (DANA, mid))
    bd_db.execute("update bd.companies set starred_contact_id = %s where id = %s", (DANA, BLUESTEM))
    before = primaries(bd_db)
    undo(casey, mid)
    assert primaries(bd_db) == before == {LENA: AVERY}
    assert stars(bd_db) == {PRAIRIE: None, BLUESTEM: DANA}, "Undo writes no star either way"
    assert bd_db.execute("select company_id from bd.contacts where id = %s", (DANA,)).fetchone()["company_id"] == PRAIRIE


# ── the history ──────────────────────────────────────────────────────────────────────────────
def timeline_events(client, cid):
    r = client.get("/api/bd/contacts/%d/interactions" % cid)
    assert r.status_code == 200, r.text
    return [i["event"] for i in r.json()["items"] if i["type"] == "event"]


def test_the_history_says_who_made_them_primary_and_who_took_it_off(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    bd_db.execute("insert into bd.events (kind, actor_id, contact_id, data) values"
                  " ('contact_starred', %s, %s, '{}'), ('contact_unstarred', %s, %s, '{}')", (AVERY, LENA, AVERY, LENA))
    assert mark(avery, LENA).status_code == 200
    assert unmark(bd_as_user(EMERY), LENA).status_code == 200
    got = [(e["action"], e["by"]) for e in timeline_events(avery, LENA)
           if e["action"].startswith("contact_")]
    assert got == [("contact_primary_removed", {"id": EMERY, "name": "Emery Stoll"}),
                   ("contact_made_primary", {"id": AVERY, "name": "Avery Quill"})], "newest first; old star rows stay off"
