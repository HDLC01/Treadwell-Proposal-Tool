"""The Done tab on the Contacts page (#1020, spec #1009 D1 to D5; GLOSSARY.md "Done tab"), through the BD HTTP API
against the test Postgres.

THE RULES (bd/done_tab.py, GET /api/bd/contacts/accounts?category=done in bd/routers/accounts.py):
  * One line per company whose LATEST row on any This Week list (the row of its latest task: the latest week, then
    the task made last) is done, newest done_at first, with its owner, done_at, done_by_name, whose list it was on
    and the task Undo reopens. Every BD role reads it.
  * A later row in any state (open, done, snoozed, carried; a Friday batch, a carried copy or Give me another)
    takes the company off; a later Done puts it back once, from the later week.
  * Maintenance (the row is the "Due now" group): "Back the week of" is the Monday of its people's earliest
    maintenance_due_date (a person with none is due now), never before the week after the row's week, never
    before the Start week. BD: "Due again from" is the earliest next_due_date of its people (a person never
    reached has none and is skipped; when nobody there has one, it is waiting). Once the week has come, or the
    date has passed: waiting for a spot on the 10. The line reads from the row's tab, or from the other tab when
    the company was moved after its Done and nobody is left on the row's tab.
  * `undo` only while the row's week is this week, for the list's owner or a BD admin; it goes through
    POST /api/bd/tasks/{id}/reopen, which answers as it does for any row.
  * Archived (read through contacts_summary), merged-away and deleted companies are not listed.

THE FIXTURE SEED (bd/ops/fixture_seed.py), today Wed 2026-11-04, week of Nov 2. Avery's Friday batch 201: 301 Hal
(Kaw Valley 17, maintenance, open; Nora 31 there has nothing logged), 302 Dana (Prairie Ridge LLC 10, open), 303
Priya (Cedar Creek 14, done Tue Nov 3 by nobody recorded; never reached live). Blair's batch 202: 304 Rory (11,
open), 305 Sam (Bluestem 16, snoozed). All data is made up (example.com addresses).
"""
from __future__ import annotations

import datetime as dt

import pytest

from bd import done_tab, weekly

AVERY, BLAIR, CASEY, DEVON, EMERY, FRANKIE = 1, 2, 3, 4, 5, 6
PRAIRIE, CEDAR, BLUESTEM, KAW = 10, 14, 16, 17
DONE = "/api/bd/contacts/accounts?category=done"
D = dt.date.fromisoformat


def lines(client, query=""):
    r = client.get(DONE + query)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["category"] == "done" and body["total"] == len(body["items"])
    return body["items"]


def line(client, cid):
    found = [x for x in lines(client) if x["id"] == cid]
    assert len(found) == 1, found
    return found[0]


def ids(client):
    return [x["id"] for x in lines(client)]


def batch(db, owner, week, kind="friday"):
    return db.execute("insert into bd.task_batches (owner_id, week_start, kind) values (%s, %s, %s) returning id",
                      (owner, week, kind)).fetchone()["id"]


def add_task(db, batch_id, contact, status="open", kind="new", done_by=None):
    return db.execute(
        "insert into bd.tasks (batch_id, contact_id, kind, reason, reasons, score, status, done_at, done_by)"
        " values (%s, %s, %s, 'Test', '{}', 10, %s, case when %s = 'done' then now() end, %s) returning id",
        (batch_id, contact, kind, status, status, done_by)).fetchone()["id"]


def talk(db, contact, kind, at, outcome=None):
    db.execute("insert into bd.interactions (contact_id, kind, direction, outcome, occurred_at, user_id)"
               " values (%s, %s, %s, %s, %s, 1)", (contact, kind, "out" if kind == "call" else None, outcome, at))


def view(db, company, column, category):
    return [r[column] for r in db.execute(
        "select " + column + " from bd.contacts_summary where company_id = %s and category = %s order by id",
        (company, category)).fetchall()]


# ── the list ─────────────────────────────────────────────────────────────────────────────────────
def test_the_seed_lists_cedar_creek_done_by_nobody_recorded(bd_seeded, bd_as_user, bd_db):
    x = line(bd_as_user(AVERY), CEDAR)
    assert ids(bd_as_user(AVERY)) == [CEDAR]
    assert (x["name"], x["category"], x["tab"], x["task_id"], x["week_start"]) == (
        "Cedar Creek Concrete", "done", "bd", 303, "2026-11-02")
    assert x["done_at"].startswith("2026-11-03") and x["done_by"] is None and x["done_by_name"] is None
    assert x["owner"] == {"id": AVERY, "name": "Avery Quill"} and x["week_owner"] == {"id": AVERY, "name": "Avery Quill"}
    assert x["people_count"] == 1 and [p["id"] for p in x["people"]] == [25]
    # Priya was never reached live: nobody there has a next due date, so she is due now.
    assert view(bd_db, CEDAR, "next_due_date", "bd") == [None]
    assert (x["due_again_from"], x["back_week"], x["waiting"]) == (None, None, True)


@pytest.mark.parametrize("who,undo", [(AVERY, True), (BLAIR, False), (CASEY, False), (DEVON, False), (EMERY, True),
                                      (FRANKIE, True)])
def test_every_bd_role_reads_it_and_undo_is_the_lists_owner_or_a_bd_admin(bd_seeded, bd_as_user, who, undo):
    x = line(bd_as_user(who), CEDAR)
    assert x["undo"] is undo


def test_done_by_the_button_lists_who_pressed_it_newest_done_first(bd_seeded, bd_as_user):
    avery = bd_as_user(AVERY)
    assert avery.post("/api/bd/tasks/302/done", json={}).status_code == 200
    got = lines(avery)
    assert [x["id"] for x in got] == [PRAIRIE, CEDAR]
    assert got[0]["done_by"] == {"id": AVERY, "name": "Avery Quill"} and got[0]["done_by_name"] == "Avery Quill"
    assert got[0]["done_at"] > got[1]["done_at"]
    assert [x["id"] for x in lines(avery, "&sort=name")] == [CEDAR, PRAIRIE]


def test_the_checks(bd_seeded, bd_as_user):
    avery = bd_as_user(AVERY)
    r = avery.get("/api/bd/contacts/accounts?category=finished")
    assert r.status_code == 400 and r.json()["fields"] == {"category": "Use bd, maintenance, archived or done."}
    r = avery.get(DONE + "&sort=archived_at")
    assert r.status_code == 400 and r.json()["fields"] == {"sort": "Use done_at or name."}
    assert avery.get(DONE + "&sort=done_at").status_code == 200
    page = avery.get(DONE + "&limit=1&offset=1").json()
    assert (page["total"], page["items"]) == (1, [])


def test_open_and_not_this_week_rows_are_not_listed(bd_seeded, bd_as_user):
    avery = bd_as_user(AVERY)
    assert PRAIRIE not in ids(avery) and KAW not in ids(avery)            # open rows
    assert BLUESTEM not in ids(avery)                                     # Blair's row 305, "Not this week"


# ── a later row takes it off ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("status", ["open", "snoozed", "carried"])
@pytest.mark.parametrize("owner,week,kind", [(AVERY, "2026-11-09", "friday"), (BLAIR, "2026-11-09", "friday"),
                                             (AVERY, "2026-11-02", "ten_more")])
def test_a_later_row_in_any_state_takes_the_company_off(bd_seeded, bd_as_user, bd_db, status, owner, week, kind):
    add_task(bd_db, batch(bd_db, owner, week, kind), 25, status)
    assert CEDAR not in ids(bd_as_user(AVERY))


def test_a_carried_copy_takes_it_off(bd_seeded, bd_as_user, bd_db):
    nxt = batch(bd_db, AVERY, "2026-11-09")
    bd_db.execute("insert into bd.tasks (batch_id, contact_id, kind, reason, reasons, score, carried_from_task_id)"
                  " values (%s, 25, 'new', 'Test', '{}', 10, 303)", (nxt,))
    assert CEDAR not in ids(bd_as_user(AVERY))


def test_done_in_two_weeks_is_listed_once_from_the_later_week(bd_seeded, bd_as_user, bd_db):
    later = add_task(bd_db, batch(bd_db, AVERY, "2026-11-09"), 25, "done", done_by=BLAIR)
    got = [x for x in lines(bd_as_user(AVERY)) if x["id"] == CEDAR]
    assert len(got) == 1
    assert (got[0]["task_id"], got[0]["week_start"], got[0]["done_by_name"]) == (later, "2026-11-09", "Blair Fenn")


def test_the_friday_batch_picking_it_again_takes_it_off(bd_seeded, bd_as_user, bd_db, bd_today):
    """Next week's build on Friday picks Priya again (test_bd_week_carry_api.py's seed walk-through)."""
    assert CEDAR in ids(bd_as_user(AVERY))
    bd_today("2026-11-06")
    weekly.build_batch(bd_db, AVERY, "2026-11-06")
    assert CEDAR not in ids(bd_as_user(AVERY))


def test_give_me_another_picking_it_takes_it_off(bd_seeded, bd_as_user, bd_db):
    bd_db.execute("update bd.tasks set status = 'done', done_at = now() where batch_id = 201")
    before = set(ids(bd_as_user(AVERY)))
    r = bd_as_user(AVERY).post("/api/bd/week/ten-more", json={})
    assert r.status_code == 200, r.text
    added = bd_db.execute("select c.company_id from bd.tasks t join bd.contacts c on c.id = t.contact_id"
                          " where t.id = %s", (r.json()["task_id"],)).fetchone()["company_id"]
    after = set(ids(bd_as_user(AVERY)))
    assert added not in after and after == before - {added}


# ── when it comes back: maintenance ─────────────────────────────────────────────────────────────
def maintenance_expected(db, row_week, today, company=KAW):
    """The rule, read from the cadence view: the Monday of the earliest maintenance_due_date (none: due now),
    not before the week after the row's week, not before the Start week."""
    floor = D(row_week) + dt.timedelta(days=7)
    dates = [d or floor for d in view(db, company, "maintenance_due_date", "maintenance")]
    start = db.execute("select start_week from bd.companies where id = %s", (company,)).fetchone()["start_week"]
    first = min(dates)
    week = max([first - dt.timedelta(days=first.weekday()), floor] + ([start] if start else []))
    return week.isoformat(), week <= today - dt.timedelta(days=today.weekday())


def test_maintenance_done_with_nothing_logged_reads_next_week(bd_seeded, bd_as_user, bd_db):
    assert bd_as_user(AVERY).post("/api/bd/tasks/301/done", json={}).status_code == 200
    x = line(bd_as_user(AVERY), KAW)
    # Nora has nothing logged (due now); Hal's last follow-up Aug 20 makes him due Dec 18.
    assert view(bd_db, KAW, "maintenance_due_date", "maintenance") == [D("2026-12-18"), None]
    assert (x["tab"], x["back_week"], x["due_again_from"], x["waiting"]) == ("maintenance", "2026-11-09", None, False)
    assert (x["back_week"], x["waiting"]) == maintenance_expected(bd_db, "2026-11-02", D("2026-11-04"))


def test_maintenance_reads_the_week_of_its_earliest_due_date(bd_seeded, bd_as_user, bd_db):
    talk(bd_db, 31, "email", "2026-11-04T10:00:00-06:00")                  # Nora: due Mar 4, 2027 now
    assert bd_as_user(AVERY).post("/api/bd/tasks/301/done", json={}).status_code == 200
    x = line(bd_as_user(AVERY), KAW)
    assert view(bd_db, KAW, "maintenance_due_date", "maintenance") == [D("2026-12-18"), D("2027-03-04")]
    assert (x["back_week"], x["waiting"]) == ("2026-12-14", False)          # Fri Dec 18 is in the week of Dec 14
    assert (x["back_week"], x["waiting"]) == maintenance_expected(bd_db, "2026-11-02", D("2026-11-04"))


def test_maintenance_never_comes_back_before_its_start_week(bd_seeded, bd_as_user, bd_db):
    assert bd_as_user(AVERY).post("/api/bd/tasks/301/done", json={}).status_code == 200
    bd_db.execute("update bd.companies set start_week = '2026-11-23' where id = %s", (KAW,))
    x = line(bd_as_user(AVERY), KAW)
    assert (x["back_week"], x["waiting"]) == ("2026-11-23", False)
    assert (x["back_week"], x["waiting"]) == maintenance_expected(bd_db, "2026-11-02", D("2026-11-04"))


@pytest.mark.parametrize("today,waiting", [("2026-11-08", False), ("2026-11-09", True), ("2026-11-18", True)])
def test_maintenance_waits_for_a_spot_once_its_week_has_come(bd_seeded, bd_as_user, bd_db, bd_today, today, waiting):
    assert bd_as_user(AVERY).post("/api/bd/tasks/301/done", json={}).status_code == 200
    bd_today(today)
    x = line(bd_as_user(AVERY), KAW)
    assert (x["back_week"], x["waiting"]) == ("2026-11-09", waiting)
    assert (x["back_week"], x["waiting"]) == maintenance_expected(bd_db, "2026-11-02", D(today))


# ── when it comes back: BD ──────────────────────────────────────────────────────────────────────
def bluestem_row(db, bd_as_user):
    """Lena (Avery's) on Avery's list, Done; Lena reached Mon Nov 2 (monthly override: due Dec 2), Sam met Oct 15
    (quarterly: due Jan 14), Ines never reached (no date)."""
    talk(db, 27, "call", "2026-11-02T10:00:00-06:00", "answered")
    talk(db, 28, "meeting", "2026-10-15T10:00:00-05:00")
    tid = add_task(db, 201, 27, kind="followup")
    assert bd_as_user(AVERY).post("/api/bd/tasks/%d/done" % tid, json={}).status_code == 200
    return tid


def test_bd_reads_due_again_from_the_earliest_next_due_date_of_its_people(bd_seeded, bd_as_user, bd_db):
    bluestem_row(bd_db, bd_as_user)
    x = line(bd_as_user(AVERY), BLUESTEM)
    dates = view(bd_db, BLUESTEM, "next_due_date", "bd")
    assert dates[0] is not None and dates[1] is not None and dates[2] is None     # Lena, Sam, Ines
    assert x["due_again_from"] == min(d for d in dates if d).isoformat() == dates[0].isoformat()
    assert (x["tab"], x["back_week"], x["waiting"]) == ("bd", None, False)


def test_bd_waits_for_a_spot_once_the_date_has_passed(bd_seeded, bd_as_user, bd_db, bd_today):
    bluestem_row(bd_db, bd_as_user)
    due = D(line(bd_as_user(AVERY), BLUESTEM)["due_again_from"])
    bd_today(due)
    assert line(bd_as_user(AVERY), BLUESTEM)["waiting"] is False             # due today: not passed yet
    bd_today(due + dt.timedelta(days=1))
    x = line(bd_as_user(AVERY), BLUESTEM)
    assert view(bd_db, BLUESTEM, "cadence_status", "bd")[0] == "behind"
    assert (x["due_again_from"], x["waiting"]) == (due.isoformat(), True)


# ── a company moved after its Done: the line follows where its people are now ───────────────────
def test_a_bd_company_moved_to_maintenance_after_done_reads_as_maintenance(bd_seeded, bd_as_user, bd_db):
    """Avery marks Prairie's BD row 302 Done, then Prairie is moved to Maintenance. Its people are on the
    Maintenance tab now: the line shows them and their owner, and when they come back as maintenance does."""
    avery = bd_as_user(AVERY)
    assert avery.post("/api/bd/tasks/302/done", json={}).status_code == 200
    assert avery.post("/api/bd/contacts/accounts/%d/move" % PRAIRIE, json={"to": "maintenance"}).status_code == 200
    people = view(bd_db, PRAIRIE, "id", "maintenance")
    assert people and view(bd_db, PRAIRIE, "id", "bd") == []
    x = line(avery, PRAIRIE)
    assert (x["tab"], x["task_id"], x["people_count"]) == ("maintenance", 302, len(people))
    assert [p["id"] for p in x["people"]] == people and x["owner"] is not None
    assert (x["back_week"], x["waiting"]) == maintenance_expected(bd_db, "2026-11-02", D("2026-11-04"), PRAIRIE)
    assert x["due_again_from"] is None


def test_a_maintenance_company_moved_to_bd_after_done_reads_as_bd(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    assert avery.post("/api/bd/tasks/301/done", json={}).status_code == 200
    assert avery.post("/api/bd/contacts/accounts/%d/move" % KAW, json={"to": "bd"}).status_code == 200
    people = view(bd_db, KAW, "id", "bd")
    assert people and view(bd_db, KAW, "id", "maintenance") == []
    x = line(avery, KAW)
    assert (x["tab"], x["task_id"], x["people_count"], x["back_week"]) == ("bd", 301, len(people), None)
    assert [p["id"] for p in x["people"]] == people and x["owner"] is not None
    dates = [d for d in view(bd_db, KAW, "next_due_date", "bd") if d]
    assert x["due_again_from"] == (min(dates).isoformat() if dates else None)


# ── the row's status and who pressed Done ───────────────────────────────────────────────────────
def test_a_due_now_row_part_done_and_part_open_is_not_listed(bd_seeded, bd_as_user, bd_db):
    """Kaw's "Due now" group is Hal's 301 (open) and, here, Nora's task (done): some of it is still open."""
    nora = add_task(bd_db, 201, 31, "done", kind="maintenance", done_by=AVERY)
    assert KAW not in ids(bd_as_user(AVERY))
    bd_db.execute("update bd.tasks set status = 'done', done_at = now() where id = 301")
    assert KAW in ids(bd_as_user(AVERY)) and nora


def test_the_latest_done_on_the_row_names_who_pressed_it(bd_seeded, bd_as_user, bd_db):
    """Two tasks on Kaw's "Due now" row, done by different people: the later Done is the one named."""
    nora = add_task(bd_db, 201, 31, "done", kind="maintenance", done_by=BLAIR)
    bd_db.execute("update bd.tasks set done_at = now() - interval '1 hour' where id = %s", (nora,))
    bd_db.execute("update bd.tasks set status = 'done', done_at = now(), done_by = %s where id = 301", (AVERY,))
    assert line(bd_as_user(AVERY), KAW)["done_by_name"] == "Avery Quill"
    bd_db.execute("update bd.tasks set done_at = now() + interval '1 hour' where id = %s", (nora,))
    assert line(bd_as_user(AVERY), KAW)["done_by_name"] == "Blair Fenn"


# ── Undo ────────────────────────────────────────────────────────────────────────────────────────
def test_undo_on_this_weeks_line_reopens_the_row_and_the_company_leaves(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    x = line(avery, CEDAR)
    assert x["undo"] is True
    r = avery.post("/api/bd/tasks/%d/reopen" % x["task_id"], json={})
    assert r.status_code == 200
    assert r.json() == {"ok": True, "task": {"id": 303, "status": "open", "done_at": None, "snoozed_until": None,
                                             "done_by_name": None, "custom_cadence": False}}
    assert CEDAR not in ids(avery)
    wk = avery.get("/api/bd/week?week_start=2026-11-02").json()["week"]
    assert next(row for row in wk["rows"] if row["company"]["id"] == CEDAR)["status"] == "open"


def test_a_line_from_an_earlier_week_has_no_undo_and_reopen_answers_as_this_weeks(bd_seeded, bd_as_user, bd_db,
                                                                                bd_today):
    bd_today("2026-11-11")                     # next week; no list was built for it
    avery = bd_as_user(AVERY)
    x = line(avery, CEDAR)
    assert (x["week_start"], x["undo"]) == ("2026-11-02", False)
    assert line(bd_as_user(EMERY), CEDAR)["undo"] is False
    r = avery.post("/api/bd/tasks/303/reopen", json={})
    # This Week's reopen on an old week's row: it opens there (bd/routers/week.py task_reopen).
    assert (r.status_code, r.json()["task"]["status"]) == (200, "open")


def test_undo_on_the_weekend_after_the_build_carries_the_row_and_the_company_leaves(bd_seeded, bd_as_user, bd_db,
                                                                                  bd_today):
    """Dana was called Thursday (the 3-day rest keeps her off a fresh pick) and her row marked Done. The Friday
    batch does not pick her company. On Saturday the line is still this week's, with Undo: the row goes to the
    top of next week's list, and the company leaves the Done tab."""
    bd_today("2026-11-05")
    talk(bd_db, 21, "call", "2026-11-05T10:00:00-06:00", "no_answer")
    assert bd_as_user(AVERY).post("/api/bd/tasks/302/done", json={}).status_code == 200
    bd_today("2026-11-06")
    weekly.build_batch(bd_db, AVERY, "2026-11-06")
    bd_today("2026-11-07")
    avery = bd_as_user(AVERY)
    x = line(avery, PRAIRIE)
    assert (x["week_start"], x["undo"]) == ("2026-11-02", True)
    r = avery.post("/api/bd/tasks/302/reopen", json={})
    assert (r.status_code, r.json()["task"]["status"]) == (200, "carried")
    assert PRAIRIE not in ids(avery)


# ── archived, merged away, deleted ──────────────────────────────────────────────────────────────
def test_an_archived_company_is_not_listed_until_it_is_restored(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    assert avery.post("/api/bd/contacts/accounts/%d/archive" % CEDAR, json={}).status_code == 200
    assert CEDAR not in ids(avery)
    assert avery.post("/api/bd/contacts/accounts/%d/archive" % CEDAR, json={"archived": False}).status_code == 200
    assert CEDAR in ids(avery)


def test_a_merged_away_company_is_not_listed(bd_seeded, bd_as_user, bd_db):
    r = bd_as_user(CASEY).post("/api/bd/contacts/accounts/%d/merge" % CEDAR, json={"into": 15, "name_from": 15})
    assert r.status_code == 200, r.text
    assert CEDAR not in ids(bd_as_user(AVERY))


def test_a_deleted_company_is_not_listed(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    s = avery.get("/api/bd/contacts/accounts/%d/people" % CEDAR).json()
    r = avery.delete("/api/bd/contacts/accounts/%d?people=%d&check=%s" % (CEDAR, len(s["people"]), s["check"]))
    assert r.status_code == 200, r.text
    assert CEDAR not in ids(avery)


# ── the rule, without the database ──────────────────────────────────────────────────────────────
def test_comes_back_maintenance_rule():
    mon = D("2026-11-02")
    f = done_tab.comes_back
    assert f("maintenance", [None], mon, None, D("2026-11-04")) == {
        "back_week": D("2026-11-09"), "due_again_from": None, "waiting": False}
    assert f("maintenance", [], mon, None, D("2026-11-04"))["back_week"] == D("2026-11-09")
    assert f("maintenance", [D("2027-01-07"), D("2026-12-18")], mon, None, D("2026-11-04"))["back_week"] == D("2026-12-14")
    assert f("maintenance", [D("2026-10-01")], mon, None, D("2026-11-04"))["back_week"] == D("2026-11-09")
    assert f("maintenance", [None], mon, D("2026-11-30"), D("2026-11-04"))["back_week"] == D("2026-11-30")
    assert f("maintenance", [None], mon, None, D("2026-11-09"))["waiting"] is True


def test_comes_back_bd_rule():
    mon = D("2026-11-02")
    f = done_tab.comes_back
    assert f("bd", [None, D("2026-12-02"), D("2026-11-20")], mon, None, D("2026-11-04")) == {
        "back_week": None, "due_again_from": D("2026-11-20"), "waiting": False}
    assert f("bd", [D("2026-11-20")], mon, None, D("2026-11-20"))["waiting"] is False
    assert f("bd", [D("2026-11-20")], mon, None, D("2026-11-21"))["waiting"] is True
    assert f("bd", [None], mon, None, D("2026-11-04")) == {"back_week": None, "due_again_from": None, "waiting": True}
