"""Carry-over through This Week's routes (#1012, spec #1009 decided 9; GLOSSARY.md "Carried-over row"):
what RJ sees and may do on last week's list once the Friday batch has carried its open rows to next week.

THE RULES (bd/routers/week.py, bd/weekly.py carry_forward):
  * GET /api/bd/week: a carried copy's row has `carried_from_week` (the Monday it came from); last
    week's carried row is status `carried`, in last week's total as not done.
  * Done on last week's carried row after the build and before Monday counts for last week (with
    done_by) and takes its copy off next week; next week's other rows are unchanged and the list is not
    refilled. Undo puts the row back to carried and its copy back on top of next week.
  * From Monday, Done (and Undo) on last week's carried row answer 409 "This row moved to this week."
    and change nothing; before Monday Undo on it answers "This row moved to next week."
  * After the build, Undo on a last-week row that was Done or "Not this week" before it, and Give Me 10
    More, put a carried row at the top of next week's list.

THE FIXTURE SEED (bd/ops/fixture_seed.py): Avery's Friday batch 201, week of Nov 2: 301 Hal (30,
maintenance, open), 302 Dana (21, follow-up, open), 303 Priya (25, new, done). Next week's list is built
on Fri Nov 6 (weekly.build_batch, as the Friday worker does): 301 and 302 carry (copies on top), then
Lena 27, Marisa 23, Priya 25 are picked. All data is made up (example.com addresses).
"""
from __future__ import annotations

import pytest

from bd import weekly

AVERY, BLAIR, EMERY = 1, 2, 5
MOVED_THIS = "This row moved to this week."
MOVED_NEXT = "This row moved to next week."
NOT_YOURS = "This row can't move to next week. Nobody there is on your list now."


@pytest.fixture
def built(bd_seeded, bd_db, bd_today):
    """Next week's list, built on Friday Nov 6 at the Friday run; returns its batch id."""
    bd_today("2026-11-06")
    return weekly.build_batch(bd_db, AVERY, "2026-11-06")["batch"]["id"]


def _next(db, batch):
    return [(r["id"], r["contact_id"], r["status"], r["carried_from_task_id"]) for r in db.execute(
        "select * from bd.tasks where batch_id = %s order by id", (batch,)).fetchall()]


def _status(db, task_id):
    return db.execute("select status from bd.tasks where id = %s", (task_id,)).fetchone()["status"]


def _week(client, week_start):
    r = client.get("/api/bd/week?week_start=" + week_start)
    assert r.status_code == 200, r.text
    return r.json()["week"]


def test_the_weeks_show_where_each_row_went(built, bd_as_user, bd_db, bd_today):
    bd_today("2026-11-07")
    avery = bd_as_user(AVERY)
    old = _week(avery, "2026-11-02")
    assert [(r["id"], r["section"], r["status"], r["carried_from_week"]) for r in old["rows"]] == [
        (301, "ten", "carried", None), (302, "ten", "carried", None), (303, "ten", "done", None)]
    # Carried rows stay in last week's total as not done.
    assert (old["done_count"], old["total"], old["due_count"]) == (1, 3, 0)
    new = _week(avery, "2026-11-09")
    assert [(r["company"]["id"], r["carried_from_week"]) for r in new["rows"]] == [
        (17, "2026-11-02"), (10, "2026-11-02"), (16, None), (12, None), (14, None)]
    assert [t["carried_from_week"] for t in new["tasks"]][:2] == ["2026-11-02", "2026-11-02"]
    assert (new["done_count"], new["total"], new["due_count"]) == (0, 5, 1)


def test_done_on_the_weekend_counts_for_last_week_and_takes_the_copy_off(built, bd_as_user, bd_db, bd_today):
    bd_today("2026-11-07")                                 # Saturday
    before = _next(bd_db, built)
    copy = next(t for t in before if t[3] == 302)
    r = bd_as_user(AVERY).post("/api/bd/tasks/302/done", json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["task"]["id"], body["task"]["status"], body["task"]["done_by_name"]) == (302, "done", "Avery Quill")
    assert (body["done_count"], body["total"]) == (2, 3)    # last week's 10: 302 and 303 done of three
    assert bd_db.execute("select done_by from bd.tasks where id = 302").fetchone()["done_by"] == AVERY
    # Its copy is gone from next week; the other rows are as they were, and nothing was added.
    assert _next(bd_db, built) == [t for t in before if t != copy]
    # Undo puts it back to carried and its copy back on top of next week's list.
    r = bd_as_user(AVERY).post("/api/bd/tasks/302/reopen", json={})
    assert r.status_code == 200, r.text
    assert r.json()["task"] == {"id": 302, "status": "carried", "done_at": None, "snoozed_until": None,
                                "done_by_name": None, "custom_cadence": False}
    assert bd_db.execute("select done_by, done_at from bd.tasks where id = 302").fetchone() == {
        "done_by": None, "done_at": None}
    after = _next(bd_db, built)
    back = [t for t in after if t[3] == 302]
    assert [(t[1], t[2]) for t in back] == [(21, "open")]
    new = _week(bd_as_user(AVERY), "2026-11-09")
    assert [r["company"]["id"] for r in new["rows"]][:2] == [17, 10], "the copy is back on top"


def test_from_monday_the_old_carried_row_answers_moved_to_this_week(built, bd_as_user, bd_db, bd_today):
    bd_today("2026-11-09")                                 # Monday
    before = (_next(bd_db, built), _status(bd_db, 301), _status(bd_db, 302))
    for path in ("/api/bd/tasks/302/done", "/api/bd/tasks/302/reopen", "/api/bd/tasks/301/done"):
        r = bd_as_user(AVERY).post(path, json={})
        assert (r.status_code, r.json()["message"]) == (409, MOVED_THIS), path
    assert (_next(bd_db, built), _status(bd_db, 301), _status(bd_db, 302)) == before


def test_before_monday_undo_on_a_carried_row_says_it_moved(built, bd_as_user, bd_db, bd_today):
    bd_today("2026-11-08")                                 # Sunday
    r = bd_as_user(AVERY).post("/api/bd/tasks/302/reopen", json={})
    assert (r.status_code, r.json()["message"]) == (409, MOVED_NEXT)
    r = bd_as_user(AVERY).post("/api/bd/tasks/302/snooze", json={"return_week": "1_month"})
    assert (r.status_code, r.json()["message"]) == (409, MOVED_NEXT)
    assert _status(bd_db, 302) == "carried"


def test_weekend_done_is_refused_once_the_copy_was_acted_on(built, bd_as_user, bd_db, bd_today):
    """Decision (not in the spec): the copy was already marked Done on next week's list; Done on the old
    row would count the company twice, so it answers "moved to next week" and changes nothing."""
    bd_today("2026-11-07")
    copy = next(t for t in _next(bd_db, built) if t[3] == 302)
    assert bd_as_user(AVERY).post("/api/bd/tasks/%d/done" % copy[0], json={}).status_code == 200
    r = bd_as_user(AVERY).post("/api/bd/tasks/302/done", json={})
    assert (r.status_code, r.json()["message"]) == (409, MOVED_NEXT)
    assert _status(bd_db, 302) == "carried" and _status(bd_db, copy[0]) == "done"


def test_an_admin_may_mark_the_old_row_done_on_the_weekend(built, bd_as_user, bd_db, bd_today):
    bd_today("2026-11-07")
    r = bd_as_user(EMERY).post("/api/bd/tasks/301/done", json={})
    assert r.status_code == 200 and r.json()["task"]["done_by_name"] == "Emery Stoll"
    assert 301 not in {t[3] for t in _next(bd_db, built)}
    # Blair may not.
    assert bd_as_user(BLAIR).post("/api/bd/tasks/302/done", json={}).status_code == 403


def test_undo_after_the_build_on_a_row_taken_off_before_it_goes_to_the_top_of_next_week(bd_seeded, bd_as_user,
                                                                                         bd_db, bd_today):
    """Dana was called Thursday (so the 3-day rest keeps her off a fresh pick) and her row taken off with
    Custom cadence (1 month, so not back next week). The build does not carry it. On Saturday Avery presses Undo: the row goes straight to
    the top of next week's list, carried, and the week view shows it there."""
    bd_today("2026-11-05")
    bd_db.execute("insert into bd.interactions (contact_id, kind, direction, outcome, occurred_at, user_id)"
                  " values (21, 'call', 'out', 'no_answer', '2026-11-05T10:00:00-06:00', 1)")
    assert bd_as_user(AVERY).post("/api/bd/tasks/302/snooze", json={"return_week": "1_month"}).status_code == 200
    bd_today("2026-11-06")
    batch = weekly.build_batch(bd_db, AVERY, "2026-11-06")["batch"]["id"]
    assert 21 not in {t[1] for t in _next(bd_db, batch)}
    bd_today("2026-11-07")
    r = bd_as_user(AVERY).post("/api/bd/tasks/302/reopen", json={})
    assert r.status_code == 200 and r.json()["task"]["status"] == "carried"
    copy = [t for t in _next(bd_db, batch) if t[3] == 302]
    assert [(t[1], t[2]) for t in copy] == [(21, "open")]
    new = _week(bd_as_user(AVERY), "2026-11-09")
    top = [(r["company"]["id"], r["carried_from_week"]) for r in new["rows"]][:2]
    assert top == [(17, "2026-11-02"), (10, "2026-11-02")]
    assert bd_db.execute("select snoozed_until from bd.tasks where id = 302").fetchone()["snoozed_until"] is None


def test_undo_after_the_build_on_a_company_already_on_next_weeks_list_adds_no_copy(built, bd_as_user, bd_db,
                                                                                  bd_today):
    """Decision (not in the spec): Priya's row was Done on Tuesday, and the build picked her company again
    for next week. Undo on Saturday marks the old row carried (it is on next week's list already) and adds
    no second row for her company."""
    bd_today("2026-11-07")
    before = _next(bd_db, built)
    r = bd_as_user(AVERY).post("/api/bd/tasks/303/reopen", json={})
    assert r.status_code == 200 and r.json()["task"]["status"] == "carried"
    assert _next(bd_db, built) == before


def test_undo_before_the_build_reopens_as_before(bd_seeded, bd_as_user, bd_db):
    r = bd_as_user(AVERY).post("/api/bd/tasks/303/reopen", json={})
    assert r.status_code == 200 and r.json()["task"]["status"] == "open"


def test_give_me_10_more_on_the_weekend_goes_to_the_top_of_next_week(built, bd_as_user, bd_db, bd_today):
    """Kit is added on Saturday, the only one left; Give Me 10 More's new row goes straight to next week's
    list, carried, and this week's answer shows it carried."""
    co = bd_db.execute("insert into bd.companies (name, normalized_name) values ('Test Mill', 'test mill')"
                       " returning id").fetchone()["id"]
    kit = bd_db.execute("insert into bd.contacts (company_id, name, phone, category, owner_id)"
                        " values (%s, 'Kit Test', '913-555-0150', 'bd', 1) returning id", (co,)).fetchone()["id"]
    bd_today("2026-11-07")
    r = bd_as_user(AVERY).post("/api/bd/week/ten-more", json={})
    assert r.status_code == 200, r.text
    w = r.json()["week"]
    extra = [x for x in w["rows"] if x["section"] == "more"]
    assert [(x["company"]["id"], x["status"]) for x in extra] == [(co, "carried")]
    copy = [t for t in _next(bd_db, built) if t[1] == kit]
    assert len(copy) == 1 and copy[0][2] == "open" and copy[0][3] == extra[0]["id"]
    new = _week(bd_as_user(AVERY), "2026-11-09")
    assert co in [x["company"]["id"] for x in new["rows"] if x["carried_from_week"] == "2026-11-02"]


def _rest(db, *contacts):
    """A no-answer call on Thursday Nov 5: the 3-day rest keeps these people off a fresh pick on Friday."""
    for cid in contacts:
        db.execute("insert into bd.interactions (contact_id, kind, direction, outcome, occurred_at, user_id)"
                   " values (%s, 'call', 'out', 'no_answer', '2026-11-05T10:00:00-06:00', 1)", (cid,))


def test_undo_after_the_build_on_a_row_nobody_there_is_yours_changes_nothing(bd_seeded, bd_as_user, bd_db,
                                                                             bd_today):
    """Dana's row was taken off on Thursday and she went to Blair on Saturday, after the build. Undo cannot
    put the row on next week's list (it does not qualify), and nothing stays open on last week: 409, and
    the row stays taken off."""
    bd_today("2026-11-05")
    _rest(bd_db, 21)
    assert bd_as_user(AVERY).post("/api/bd/tasks/302/snooze", json={"return_week": "1_month"}).status_code == 200
    bd_today("2026-11-06")
    batch = weekly.build_batch(bd_db, AVERY, "2026-11-06")["batch"]["id"]
    before = _next(bd_db, batch)
    bd_today("2026-11-07")
    bd_db.execute("update bd.contacts set owner_id = 2 where id = 21")
    r = bd_as_user(AVERY).post("/api/bd/tasks/302/reopen", json={})
    assert (r.status_code, r.json()["message"]) == (409, NOT_YOURS)
    assert _status(bd_db, 302) == "snoozed" and _next(bd_db, batch) == before


def test_undo_after_the_build_clears_what_closed_the_tasks_a_row_leaves_behind(bd_seeded, bd_as_user, bd_db,
                                                                              bd_today):
    """Dana and Sol are on Prairie Ridge LLC's row, taken off on Thursday with a reason. Sol goes to Blair
    after the build; Undo on Saturday carries Dana's task, and Sol's stays off with no old reason left."""
    sol = bd_db.execute("insert into bd.contacts (company_id, name, phone, category, owner_id, confirmed)"
                        " values (10, 'Sol Test', '913-555-0197', 'bd', 1, true) returning id").fetchone()["id"]
    sols = bd_db.execute("insert into bd.tasks (batch_id, contact_id, kind, reason, reasons, score)"
                         " values (201, %s, 'followup', 'Follow up', '{}', 20) returning id", (sol,)).fetchone()["id"]
    bd_today("2026-11-05")
    _rest(bd_db, 21, sol)
    assert bd_as_user(AVERY).post("/api/bd/tasks/302/snooze", json={"return_week": "1_month"}).status_code == 200
    bd_db.execute("update bd.tasks set closed_by_archive = true where id = %s", (sols,))
    bd_today("2026-11-06")
    weekly.build_batch(bd_db, AVERY, "2026-11-06")
    bd_db.execute("update bd.contacts set owner_id = 2 where id = %s", (sol,))
    bd_today("2026-11-07")
    r = bd_as_user(AVERY).post("/api/bd/tasks/302/reopen", json={})
    assert r.status_code == 200 and r.json()["task"]["status"] == "carried"
    left = bd_db.execute("select status, snooze_reason, closed_by_archive from bd.tasks where id = %s",
                         (sols,)).fetchone()
    assert left == {"status": "snoozed", "snooze_reason": None, "closed_by_archive": False}


def test_weekend_done_ignores_a_copy_a_forced_re_run_left_behind(built, bd_as_user, bd_db, bd_today):
    """Dana went to Blair, and the admin re-ran next week's list on Saturday: her copy did not qualify and
    was taken off in the replaced batch. Done on last week's row is not refused for it: the row is not on
    next week's list."""
    bd_today("2026-11-07")
    bd_db.execute("update bd.contacts set owner_id = 2 where id = 21")
    weekly.build_batch(bd_db, AVERY, "2026-11-07", force=True)
    r = bd_as_user(AVERY).post("/api/bd/tasks/302/done", json={})
    assert r.status_code == 200, r.text
    assert _status(bd_db, 302) == "done"


def test_done_reads_the_task_again_after_waiting_for_a_build(built, bd_as_user, bd_db, bd_today, monkeypatch):
    """Done on next week's copy while an admin's forced re-run moves it to another batch: the route waits
    on the builds' lock, then reads where the task is now, instead of finding no row (a 500)."""
    from bd.routers import week as week_router

    copy = next(t for t in _next(bd_db, built) if t[3] == 302)[0]
    real = week_router.weekly.lock_lists

    def lock_then_moved(conn, *a, **kw):
        out = real(conn, *a, **kw)
        moved = conn.execute("insert into bd.task_batches (owner_id, week_start, kind) values (1, '2026-11-09',"
                             " 'ten_more') returning id").fetchone()["id"]
        conn.execute("update bd.tasks set batch_id = %s where id = %s", (moved, copy))
        return out

    monkeypatch.setattr(week_router.weekly, "lock_lists", lock_then_moved)
    bd_today("2026-11-07")
    r = bd_as_user(AVERY).post("/api/bd/tasks/%d/done" % copy, json={})
    assert r.status_code == 200, r.text
    assert r.json()["task"]["status"] == "done"


def test_give_me_10_more_on_the_weekend_leaves_out_companies_on_next_weeks_list(built, bd_as_user, bd_db,
                                                                               bd_today):
    """Next week's fresh rows were marked Done over the weekend. Give Me 10 More on Saturday never picks
    their companies (they would be marked carried with no copy and vanish from both weeks): only Kit's new
    company is left."""
    co = bd_db.execute("insert into bd.companies (name, normalized_name) values ('Test Mill', 'test mill')"
                       " returning id").fetchone()["id"]
    bd_db.execute("insert into bd.contacts (company_id, name, phone, category, owner_id)"
                  " values (%s, 'Kit Test', '913-555-0150', 'bd', 1)", (co,))
    bd_today("2026-11-07")
    avery = bd_as_user(AVERY)
    for t in _next(bd_db, built):
        if t[3] is None:
            assert avery.post("/api/bd/tasks/%d/done" % t[0], json={}).status_code == 200
    r = avery.post("/api/bd/week/ten-more", json={})
    assert r.status_code == 200, r.text
    extra = [x for x in r.json()["week"]["rows"] if x["section"] == "more"]
    assert [x["company"]["id"] for x in extra] == [co]


def test_restoring_a_company_after_the_build_puts_its_row_on_next_weeks_list(bd_seeded, bd_as_user, bd_db,
                                                                            bd_today):
    """Dana's company (Prairie Ridge Builders LLC, 10) is archived on Thursday (her row closes) and restored
    on Saturday, after the build (#1017: the archive is the company's). Her row does not open on last week,
    which nobody looks at: it goes to the top of next week's list, carried."""
    bd_today("2026-11-05")
    assert bd_as_user(AVERY).post("/api/bd/contacts/accounts/10/archive", json={"archived": True}).status_code == 200
    assert _status(bd_db, 302) == "snoozed"
    bd_today("2026-11-06")
    batch = weekly.build_batch(bd_db, AVERY, "2026-11-06")["batch"]["id"]
    assert 302 not in {t[3] for t in _next(bd_db, batch)}
    bd_today("2026-11-07")
    assert bd_as_user(AVERY).post("/api/bd/contacts/accounts/10/archive", json={"archived": False}).status_code == 200
    assert _status(bd_db, 302) == "carried"
    copy = [t for t in _next(bd_db, batch) if t[3] == 302]
    assert [(t[1], t[2]) for t in copy] == [(21, "open")]
