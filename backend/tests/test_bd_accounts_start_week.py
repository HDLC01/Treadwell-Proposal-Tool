"""Setting and clearing a Maintenance account's Start week (#866):
PUT /api/bd/contacts/accounts/{id}/start-week, and the field in the payloads.

On the fixture seed (bd/ops/fixture_seed.py, today Wed 2026-11-04): 17 Kaw Valley Cold Storage is the
maintenance account, Hal 30 and Nora 31, both Avery's, so Avery owns it. Nora was never followed up,
so she is due today; Hal was followed up Aug 20, due Dec 18, yet his maintenance follow-up 301 is open
on Avery's list this week (batch 201). 16 Bluestem Logistics is a BD account.

    salesperson  Avery (1, the owner), Blair (2)   assistant  Casey (3)   manager  Devon (4)
    admin        Emery (5)                        super admin  Frankie (6)

The owner and the BD admins may set or clear it; everyone else is refused and nothing changes. A date
that is not a Monday is moved to the Monday of its week. Everything here is made up.
"""
from __future__ import annotations

import pytest

AVERY, BLAIR, CASEY, DEVON, EMERY, FRANKIE = 1, 2, 3, 4, 5, 6
KAW, BLUESTEM = 17, 16
HAL, NORA = 30, 31
URL = "/api/bd/contacts/accounts/%s/start-week"
NOT_YOURS = "Only the account's owner or a BD admin can set its start week."


def put(client, body, company=KAW):
    return client.put(URL % company, json=body)


def maintenance_row(client, company=KAW):
    r = client.get("/api/bd/contacts/accounts?category=maintenance")
    assert r.status_code == 200, r.text
    return {a["id"]: a for a in r.json()["items"]}[company]


def stored(db, company=KAW):
    return db.execute("select start_week from bd.companies where id = %s", (company,)).fetchone()["start_week"]


def test_the_owner_sets_a_start_week_and_a_wednesday_moves_to_its_monday(bd_seeded, bd_as_user):
    avery = bd_as_user(AVERY)
    r = put(avery, {"start_week": "2026-12-16"})
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "company": {"id": KAW, "name": "Kaw Valley Cold Storage"},
                        "start_week": "2026-12-14", "calls_off": 1}
    row = maintenance_row(avery)
    assert row["start_week"] == "2026-12-14"
    # Before that week nobody there is due, whatever their history.
    assert {p["id"]: (p["maintenance_due"], p["maintenance_due_date"]) for p in row["people"]} == {
        HAL: (False, "2026-12-18"), NORA: (False, "2026-12-14")}
    contact = avery.get("/api/bd/contacts/%d" % NORA).json()["contact"]
    assert (contact["start_week"], contact["maintenance_due"], contact["maintenance_due_date"]) == \
        ("2026-12-14", False, "2026-12-14")


def test_clearing_it_makes_the_account_behave_as_before(bd_seeded, bd_as_user):
    avery = bd_as_user(AVERY)
    assert put(avery, {"start_week": "2026-12-07"}).status_code == 200
    r = put(avery, {"start_week": None})
    assert r.status_code == 200, r.text
    assert r.json()["start_week"] is None
    row = maintenance_row(avery)
    assert row["start_week"] is None
    assert {p["id"]: p["maintenance_due"] for p in row["people"]} == {HAL: False, NORA: True}


def test_an_account_with_no_start_week_says_so(bd_seeded, bd_as_user):
    row = maintenance_row(bd_as_user(AVERY))
    assert row["start_week"] is None
    bd_row = {a["id"]: a for a in bd_as_user(AVERY).get("/api/bd/contacts/accounts").json()["items"]}[BLUESTEM]
    assert bd_row["start_week"] is None


WHO = [(AVERY, 200), (EMERY, 200), (FRANKIE, 200), (BLAIR, 403), (CASEY, 403), (DEVON, 403)]


@pytest.mark.parametrize("who, status", WHO, ids=["avery", "emery", "frankie", "blair", "casey", "devon"])
def test_only_the_owner_and_the_bd_admins(bd_seeded, bd_as_user, bd_db, who, status):
    before = bd_db.execute("select count(*) as n from bd.events").fetchone()["n"]
    r = put(bd_as_user(who), {"start_week": "2026-12-07"})
    assert r.status_code == status, r.text
    if status == 403:
        message = NOT_YOURS if who == BLAIR else "Your role can't do that."
        assert r.json() == {"ok": False, "error": "forbidden", "message": message}
        assert stored(bd_db) is None
        assert bd_db.execute("select count(*) as n from bd.events").fetchone()["n"] == before
    else:
        assert str(stored(bd_db)) == "2026-12-07"


def test_each_change_is_one_event_with_ids_and_dates_only(bd_seeded, bd_as_user, bd_db):
    put(bd_as_user(EMERY), {"start_week": "2026-12-08"})
    put(bd_as_user(AVERY), {"start_week": None})
    rows = bd_db.execute("select kind, actor_id, contact_id, data from bd.events where kind = 'start_week_set'"
                         " order by id").fetchall()
    assert [(r["actor_id"], r["contact_id"], r["data"]) for r in rows] == [
        (EMERY, None, {"company_id": KAW, "from": None, "to": "2026-12-07", "tasks_off": [301]}),
        (AVERY, None, {"company_id": KAW, "from": "2026-12-07", "to": None, "tasks_off": []}),
    ]


def test_the_same_week_again_changes_nothing_and_logs_nothing(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    assert put(avery, {"start_week": None}).json() == {"ok": True, "company": {"id": KAW, "name": "Kaw Valley Cold Storage"},
                                                     "start_week": None, "calls_off": 0}
    assert put(avery, {"start_week": "2026-12-16"}).json()["calls_off"] == 1
    r = put(avery, {"start_week": "2026-12-18"})
    assert r.status_code == 200, r.text
    assert (r.json()["start_week"], r.json()["calls_off"]) == ("2026-12-14", 0)
    rows = bd_db.execute("select data from bd.events where kind = 'start_week_set' order by id").fetchall()
    assert [(r["data"]["from"], r["data"]["to"]) for r in rows] == [(None, "2026-12-14")]


@pytest.mark.parametrize("body", [{}, {"start_week": "next week"}, {"start_week": "2026-13-01"},
                                  {"start_week": 20261207}, {"start_week": "2026-12-07T00:00:00"}, []])
def test_a_body_that_is_not_a_date_or_null_is_refused(bd_seeded, bd_as_user, bd_db, body):
    r = bd_as_user(AVERY).put(URL % KAW, json=body)
    assert r.status_code == 400, r.text
    if isinstance(body, dict):
        assert r.json()["fields"] == {"start_week": "Use a date (YYYY-MM-DD), or null to clear it."}
    assert stored(bd_db) is None


def test_only_a_maintenance_account_has_one(bd_seeded, bd_as_user, bd_db):
    r = put(bd_as_user(EMERY), {"start_week": "2026-12-07"}, company=BLUESTEM)
    assert (r.status_code, r.json()["message"]) == (409, "Nobody at this company is a maintenance contact.")
    assert stored(bd_db, BLUESTEM) is None
    r = put(bd_as_user(EMERY), {"start_week": "2026-12-07"}, company=9999)
    assert (r.status_code, r.json()["message"]) == (404, "That company does not exist.")


def _task(db, task_id):
    r = db.execute("select status, snoozed_until from bd.tasks where id = %s", (task_id,)).fetchone()
    return r["status"], (str(r["snoozed_until"]) if r["snoozed_until"] else None)


def test_a_later_start_week_takes_the_account_off_this_weeks_list(bd_seeded, bd_as_user, bd_db):
    """Not on This Week before its start week: Hal's open follow-up 301 comes off as "Not this week"
    does (snoozed until next Monday). Nothing is ever added mid-week."""
    r = put(bd_as_user(AVERY), {"start_week": "2026-11-16"})
    assert r.json()["calls_off"] == 1
    assert _task(bd_db, 301) == ("snoozed", "2026-11-09")
    assert bd_db.execute("select count(*) as n from bd.tasks").fetchone()["n"] == 5


@pytest.mark.parametrize("week", ["2026-11-02", "2026-10-05", None])
def test_this_week_or_an_earlier_one_or_clearing_takes_nothing_off(bd_seeded, bd_as_user, bd_db, week):
    r = put(bd_as_user(AVERY), {"start_week": week})
    assert r.json()["calls_off"] == 0
    assert _task(bd_db, 301) == ("open", None)


def test_next_weeks_list_keeps_it_when_next_week_is_its_start_week(bd_seeded, bd_as_user, bd_db, bd_today):
    """Friday's build has made Avery's list for Nov 9 (Nora on it). Start week Nov 9: this week's 301
    comes off, next week's Nora stays; start week Nov 16: both come off."""
    from bd import weekly

    bd_today("2026-11-06")
    # This week finished, so nothing carries (#1012) and Nora is picked; then 301 is opened again below.
    bd_db.execute("update bd.tasks set status = 'done', done_at = bd_now() where id in (301, 302)")
    nxt = weekly.build_batch(bd_db, AVERY, "2026-11-06")
    nora = [r["id"] for r in bd_db.execute("select id from bd.tasks where batch_id = %s and contact_id = %s",
                                           (nxt["batch"]["id"], NORA)).fetchall()]
    assert len(nora) == 1
    # this week's 301 was finished before the build; open it as if it were still open
    bd_db.execute("update bd.tasks set status = 'open', snoozed_until = null where id = 301")
    assert put(bd_as_user(AVERY), {"start_week": "2026-11-09"}).json()["calls_off"] == 1
    assert _task(bd_db, 301)[0] == "snoozed" and _task(bd_db, nora[0]) == ("open", None)
    assert put(bd_as_user(AVERY), {"start_week": "2026-11-16"}).json()["calls_off"] == 1
    assert _task(bd_db, nora[0]) == ("snoozed", "2026-11-16")


# ── the weekend after the Friday build ───────────────────────────────────────────────────────────
# From Friday to Sunday next week's list is already made. Whether Nora is due ON it is read for that
# list's week: with Kaw's start week next Monday she is due on next week's list, though not this week.
def _next_weeks_task(db):
    b = db.execute("insert into bd.task_batches (owner_id, week_start, kind) values (%s, '2026-11-09', 'friday')"
                   " returning id", (AVERY,)).fetchone()["id"]
    return db.execute("insert into bd.tasks (batch_id, contact_id, kind) values (%s, %s, 'maintenance') returning id",
                      (b, NORA)).fetchone()["id"]


def _log(client, when):
    return client.post("/api/bd/contacts/%d/interactions" % NORA,
                       json={"kind": "call", "outcome": "answered", "occurred_at": when})


def test_a_call_on_the_weekend_leaves_next_weeks_follow_up_open_however_it_is_dated(bd_seeded, bd_as_user, bd_db,
                                                                                    bd_today):
    """A call dated last January, and a call made that Saturday, both logged on Saturday: next week's
    follow-up for Nora stays open either way (#1011: only Done closes a row)."""
    avery = bd_as_user(AVERY)
    assert put(avery, {"start_week": "2026-11-09"}).status_code == 200
    bd_today("2026-11-07")
    tid = _next_weeks_task(bd_db)
    for when in ("2026-01-05T10:00:00-06:00", "2026-11-07T09:00:00-06:00"):
        r = _log(avery, when)
        assert r.status_code == 200, r.text
        assert r.json()["task"] is None and _task(bd_db, tid) == ("open", None), when


def test_next_weeks_follow_up_can_be_taken_off_by_hand_on_the_weekend(bd_seeded, bd_as_user, bd_db, bd_today):
    """Its start week's follow-up is no longer pinned (#1011: Not this week works on a maintenance
    row): Saturday's "Not this week" takes it off."""
    avery = bd_as_user(AVERY)
    assert put(avery, {"start_week": "2026-11-09"}).status_code == 200
    bd_today("2026-11-07")
    tid = _next_weeks_task(bd_db)
    r = avery.post("/api/bd/tasks/%d/snooze" % tid, json={"return_week": "1_week"})
    assert r.status_code == 200, r.text
    assert _task(bd_db, tid)[0] == "snoozed"
