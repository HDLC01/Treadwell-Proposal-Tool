"""Carry-over in the Friday batch (#1012, spec #1009 A2; GLOSSARY.md "Carried-over row"), on the test
Postgres: the builder (bd/weekly.py build_batch) the way the Friday worker and the admin's run call it.

THE RULE. When the Friday batch is built for week W, every row its salesperson left open on an earlier
week's lists (Friday and Give me another batches alike) is marked `carried`, and a copy of it goes on top
of W's batch, before any picked row: same people, kind, reasons and score, `carried_from_task_id`
pointing at the old task. The batch then picks only max(0, 10 - carried) rows, its maintenance at most
3 - carried maintenance rows, and a carried company is never picked again. Carried rows skip the 3-day
rest and the maintenance due check (they are not picked). Done and "Not this week" rows do not carry;
nor do rows whose company was merged away or whose person the owner no longer owns (those are snoozed,
as the old rollover did). Not-the-right-person marks are read through `carried_from_task_id`; the
build writes no event. A forced re-run keeps the replaced batch's carried rows and snoozes its fresh
picks.

THE FIXTURE SEED (bd/ops/fixture_seed.py), worked by hand. Avery (1)'s Friday batch 201, week of Nov 2:
    301 Hal Brecken (30), Kaw Valley (17), maintenance, open (Hal is NOT due: followed up Aug 20)
    302 Dana Whitlow (21), Prairie Ridge LLC (10), follow-up, open
    303 Priya Nandan (25), Cedar Creek (14), new, done
  Built on Fri Nov 6 for the week of Nov 9: 301 and 302 carry (copies first, in that order). Room 8,
  maintenance places 2. Nora (31) is due but at Kaw Valley, which Hal's carried row holds: not picked.
  BD by score, Prairie Ridge LLC left out: Lena 27 (68, new), Marisa 23 (58, follow-up), Priya 25 (53,
  new). The batch: 30 (maintenance, copy), 21 (follow-up, copy), 27, 23, 25.
All data is made up (example.com addresses).
"""
import datetime as dt

import pytest

from bd import company_facts, weekly

AVERY, BLAIR = 1, 2
D = dt.date.fromisoformat
NOV_9 = D("2026-11-09")


def _tasks(db, batch_id):
    return db.execute("select * from bd.tasks where batch_id = %s order by id", (batch_id,)).fetchall()


def _task(db, task_id):
    return db.execute("select * from bd.tasks where id = %s", (task_id,)).fetchone()


def _events(db):
    return db.execute("select count(*) as n from bd.events").fetchone()["n"]


def _salesperson(db, email, people):
    """A salesperson and their people: `people` is [(name, category)], each at a company of their own,
    never reached, confirmed, importance 1 (BD: score 40, new; maintenance: due, never followed up)."""
    uid = db.execute("insert into bd.users (email, name, role) values (%s, 'Pat Test', 'salesperson')"
                     " returning id", (email,)).fetchone()["id"]
    ids = []
    for k, (name, category) in enumerate(people):
        co = db.execute("insert into bd.companies (name, normalized_name) values (%s, %s) returning id",
                        ("%s Co %d" % (name, k), "%s co %d" % (name.lower(), k))).fetchone()["id"]
        ids.append(db.execute(
            "insert into bd.contacts (company_id, name, phone, category, owner_id, confirmed) values"
            " (%s, %s, %s, %s, %s, true) returning id",
            (co, "%s %d" % (name, k), "816-555-02%02d" % k, category, uid)).fetchone()["id"])
    return uid, ids


# ── the seed's Friday build ────────────────────────────────────────────────────────────────────
def test_open_rows_carry_to_the_top_of_next_weeks_batch(bd_seeded, bd_db, bd_today):
    before = _events(bd_db)
    res = weekly.build_batch(bd_db, AVERY, bd_today("2026-11-06"))
    batch = res["batch"]["id"]
    rows = _tasks(bd_db, batch)
    assert res["batch"]["week_start"] == NOV_9
    # The copies are the first task ids of the new batch, in last week's order, then the picks.
    assert [(r["contact_id"], r["kind"], r["carried_from_task_id"]) for r in rows] == [
        (30, "maintenance", 301), (21, "followup", 302), (27, "new", None), (23, "followup", None), (25, "new", None)]
    assert all(r["status"] == "open" for r in rows)
    # A carried row keeps its kind, reasons and score: it is not re-scored.
    old = {t: _task(bd_db, t) for t in (301, 302)}
    for copy in rows[:2]:
        src = old[copy["carried_from_task_id"]]
        assert (copy["kind"], copy["reason"], copy["reasons"], copy["score"]) == (
            src["kind"], src["reason"], src["reasons"], src["score"])
    # Last week's rows: carried, not done; the done one stays done.
    assert [(r["id"], r["status"], r["done_at"] is None) for r in _tasks(bd_db, 201)] == [
        (301, "carried", True), (302, "carried", True), (303, "done", False)]
    assert res["tasks_created"] == 5 and res["carried"] == 2 and res["snoozed"] == 0
    # Blair's list is not Avery's: her open 304 stays open.
    assert _task(bd_db, 304)["status"] == "open"
    assert _events(bd_db) == before, "the build writes no event"


def test_a_carried_company_is_never_picked_again(bd_seeded, bd_db, bd_today):
    """Nora (31) is due, and Kaw Valley's carried row (Hal, not due) holds her company; a better-scoring
    person at Dana's company is left out too."""
    bd_db.execute("insert into bd.contacts (company_id, name, phone, category, owner_id, importance, confirmed)"
                  " values (10, 'Quinn Test', '913-555-0199', 'bd', 1, 3, false)")
    rows = _tasks(bd_db, weekly.build_batch(bd_db, AVERY, bd_today("2026-11-06"))["batch"]["id"])
    companies = [bd_db.execute("select company_id from bd.contacts where id = %s", (r["contact_id"],)).fetchone()
                 ["company_id"] for r in rows]
    assert len(companies) == len(set(companies)), "a company is on the list once"
    assert 31 not in {r["contact_id"] for r in rows}


def test_a_carried_row_skips_the_three_day_rest_and_the_due_check(bd_seeded, bd_db, bd_today):
    """Dana was tried yesterday (a fresh pick would leave her out for 3 days) and Hal is not due (a fresh
    pick never takes him): both still carry."""
    bd_db.execute("insert into bd.interactions (contact_id, kind, direction, outcome, occurred_at, user_id)"
                  " values (21, 'call', 'out', 'no_answer', '2026-11-05T10:00:00-06:00', 1)")
    day = bd_today("2026-11-06")
    assert not bd_db.execute("select maintenance_due from bd.contacts_summary where id = 30").fetchone()["maintenance_due"]
    assert {21, 30}.isdisjoint(p["contact_id"] for p in weekly.rank(bd_db, AVERY, day))
    rows = _tasks(bd_db, weekly.build_batch(bd_db, AVERY, day)["batch"]["id"])
    assert [r["contact_id"] for r in rows[:2]] == [30, 21]


def test_done_and_not_this_week_rows_do_not_carry(bd_seeded, bd_db, bd_today):
    bd_db.execute("update bd.tasks set status = 'snoozed', snoozed_until = '2026-11-09' where id = 302")
    res = weekly.build_batch(bd_db, AVERY, bd_today("2026-11-06"))
    rows = _tasks(bd_db, res["batch"]["id"])
    assert [r["carried_from_task_id"] for r in rows if r["carried_from_task_id"]] == [301]
    assert (_task(bd_db, 302)["status"], _task(bd_db, 303)["status"]) == ("snoozed", "done")
    assert res["carried"] == 1


def test_give_me_another_rows_carry_too(bd_seeded, bd_db, bd_today):
    """Wed Nov 4: two Give me another presses add Lena (27), then Marisa (23). On Friday the four open
    rows carry, in task order (the Friday batch, then the Give me another list); room 6 leaves Priya."""
    more = weekly.another(bd_db, AVERY, bd_today("2026-11-04"))
    assert weekly.another(bd_db, AVERY, bd_today("2026-11-04"))["batch"]["id"] == more["batch"]["id"]
    extra = [r["id"] for r in _tasks(bd_db, more["batch"]["id"])]
    res = weekly.build_batch(bd_db, AVERY, bd_today("2026-11-06"))
    rows = _tasks(bd_db, res["batch"]["id"])
    assert [(r["contact_id"], r["carried_from_task_id"]) for r in rows] == [
        (30, 301), (21, 302), (27, extra[0]), (23, extra[1]), (25, None)]
    assert {_task(bd_db, t)["status"] for t in extra} == {"carried"}


def test_ten_or_more_carried_rows_are_all_kept_and_nothing_is_picked(bd_db, bd_today):
    """20 open rows (a Friday 10 and ten Give me another presses): all 20 carry, in order, and the new
    list adds nothing."""
    pat, people = _salesperson(bd_db, "pat.test@example.com", [("Supply", "bd")] * 30)
    fri = weekly.build_batch(bd_db, pat, bd_today("2026-11-06"))
    for _ in range(10):
        more = weekly.another(bd_db, pat, bd_today("2026-11-10"))
    old = [r["id"] for r in _tasks(bd_db, fri["batch"]["id"])] + [r["id"] for r in _tasks(bd_db, more["batch"]["id"])]
    assert len(old) == 20
    res = weekly.build_batch(bd_db, pat, bd_today("2026-11-13"))
    rows = _tasks(bd_db, res["batch"]["id"])
    assert [r["carried_from_task_id"] for r in rows] == old
    assert res["tasks_created"] == 20 and res["carried"] == 20


def test_carried_maintenance_rows_use_the_three_maintenance_places(bd_db, bd_today):
    """Four due maintenance accounts and plenty of BD. Week 1: three maintenance + seven BD. Everything is
    marked Done except one maintenance row. Week 2: that row carries (one of the three places), so two due
    accounts are picked fresh (Done logs nothing: they are still due), and BD takes the other seven."""
    pat, people = _salesperson(bd_db, "pat.test@example.com", [("Store", "maintenance")] * 4 + [("Mill", "bd")] * 20)
    first = _tasks(bd_db, weekly.build_batch(bd_db, pat, bd_today("2026-11-06"))["batch"]["id"])
    assert [r["kind"] for r in first].count("maintenance") == 3 and len(first) == 10
    keep = first[2]["id"]
    bd_db.execute("update bd.tasks set status = 'done', done_at = bd_now() where batch_id = %s and id <> %s",
                  (first[0]["batch_id"], keep))
    rows = _tasks(bd_db, weekly.build_batch(bd_db, pat, bd_today("2026-11-13"))["batch"]["id"])
    kinds = [r["kind"] for r in rows]
    assert rows[0]["carried_from_task_id"] == keep
    assert kinds == ["maintenance"] * 3 + ["new"] * 7
    assert len({r["contact_id"] for r in rows}) == 10


def test_a_row_whose_company_was_merged_away_does_not_carry(bd_seeded, bd_db, bd_today):
    """Prairie Ridge LLC (10) is merged into Prairie Ridge, Inc. (11) mid-week, as the merge route writes
    it: Dana moves, the account is marked, one company_merged event. Her row is snoozed, not carried."""
    bd_db.execute("update bd.contacts set company_id = 11 where company_id = 10")
    bd_db.execute("update bd.companies set merged_into = 11, merged_at = bd_now(), merged_by = 5 where id = 10")
    bd_db.execute("insert into bd.events (kind, actor_id, data) values ('company_merged', 5, %s)",
                  ('{"company_id": 10, "into": 11, "name_from": 11, "contacts": [21], "people": 1}',))
    res = weekly.build_batch(bd_db, AVERY, bd_today("2026-11-06"))
    rows = _tasks(bd_db, res["batch"]["id"])
    assert [r["carried_from_task_id"] for r in rows if r["carried_from_task_id"]] == [301]
    assert (_task(bd_db, 302)["status"], _task(bd_db, 302)["snoozed_until"]) == ("snoozed", NOV_9)
    assert res["snoozed"] == 1 and res["carried"] == 1


def test_an_undone_merge_does_not_stop_a_row_carrying(bd_seeded, bd_db, bd_today):
    """The same merge, undone before Friday (the account is no longer marked): the row carries."""
    bd_db.execute("insert into bd.events (kind, actor_id, data) values ('company_merged', 5, %s)",
                  ('{"company_id": 10, "into": 11, "name_from": 11, "contacts": [21], "people": 1}',))
    rows = _tasks(bd_db, weekly.build_batch(bd_db, AVERY, bd_today("2026-11-06"))["batch"]["id"])
    assert [r["carried_from_task_id"] for r in rows if r["carried_from_task_id"]] == [301, 302]


def test_a_row_whose_person_the_owner_no_longer_owns_does_not_carry(bd_seeded, bd_db, bd_today):
    """Dana went to Blair mid-week: Avery no longer owns anyone at Prairie Ridge LLC. Her row is snoozed."""
    bd_db.execute("update bd.contacts set owner_id = 2 where id = 21")
    res = weekly.build_batch(bd_db, AVERY, bd_today("2026-11-06"))
    assert [r["carried_from_task_id"] for r in _tasks(bd_db, res["batch"]["id"]) if r["carried_from_task_id"]] == [301]
    assert _task(bd_db, 302)["status"] == "snoozed"


def test_a_row_whose_person_changed_owner_does_not_carry_even_with_someone_else_there(bd_seeded, bd_db, bd_today):
    """Decided 5: the person changed owner, so the row does not carry, though Avery owns someone else
    there (who may be picked fresh)."""
    bd_db.execute("insert into bd.contacts (company_id, name, phone, category, owner_id, confirmed)"
                  " values (10, 'Quinn Test', '913-555-0199', 'bd', 1, true)")
    bd_db.execute("update bd.contacts set owner_id = 2 where id = 21")
    res = weekly.build_batch(bd_db, AVERY, bd_today("2026-11-06"))
    assert 302 not in {r["carried_from_task_id"] for r in _tasks(bd_db, res["batch"]["id"])}
    assert _task(bd_db, 302)["status"] == "snoozed"



def test_a_row_whose_company_was_archived_does_not_carry(bd_seeded, bd_db, bd_today):
    """Dana's company is archived (#1017; her task left open, as an old archive could leave it): her row
    does not qualify and is snoozed, not carried. A person's own archived_at no longer counts."""
    bd_db.execute("update bd.companies set archived_at = bd_now() where id = 10")
    res = weekly.build_batch(bd_db, AVERY, bd_today("2026-11-06"))
    assert 302 not in {r["carried_from_task_id"] for r in _tasks(bd_db, res["batch"]["id"])}
    assert _task(bd_db, 302)["status"] == "snoozed"


def test_a_companys_maintenance_tasks_of_one_week_carry_as_one_row(bd_seeded, bd_db, bd_today):
    """Two maintenance tasks for Kaw Valley (17) on two of last week's lists are one "Due now" row: both
    are carried and both copied, side by side on top of the batch."""
    sol = bd_db.execute("insert into bd.contacts (company_id, name, phone, category, owner_id, confirmed)"
                        " values (17, 'Sol Test', '913-555-0198', 'maintenance', 1, true) returning id").fetchone()["id"]
    extra = bd_db.execute("insert into bd.task_batches (owner_id, week_start, kind) values (1, '2026-11-02', 'ten_more')"
                          " returning id").fetchone()["id"]
    second = bd_db.execute("insert into bd.tasks (batch_id, contact_id, kind, reason, reasons, score)"
                           " values (%s, %s, 'maintenance', 'Due', '{}', 10) returning id", (extra, sol)).fetchone()["id"]
    res = weekly.build_batch(bd_db, AVERY, bd_today("2026-11-06"))
    rows = _tasks(bd_db, res["batch"]["id"])
    assert [(r["contact_id"], r["carried_from_task_id"]) for r in rows[:3]] == [(30, 301), (sol, second), (21, 302)]
    assert _task(bd_db, second)["status"] == "carried" and res["carried"] == 3

def test_not_the_right_person_marks_come_with_the_copy(bd_seeded, bd_db, bd_today):
    """A mark on last week's task is read on its copy (and on the copy's copy) through
    carried_from_task_id; the build copies no event."""
    bd_db.execute("insert into bd.events (kind, actor_id, contact_id, data) values ('unconfirmed', 1, 21, %s)",
                  ('{"task_id": 302, "via": "not_right_person"}',))
    before = _events(bd_db)
    rows = _tasks(bd_db, weekly.build_batch(bd_db, AVERY, bd_today("2026-11-06"))["batch"]["id"])
    copy = next(r["id"] for r in rows if r["carried_from_task_id"] == 302)
    assert _events(bd_db) == before
    assert company_facts.flagged(bd_db, [copy]) == {(21, copy)}
    # The callable rule reads it too: Dana is not callable on the copy's row.
    left = bd_db.execute("select p.id from bd.contacts p where p.id = 21 and " + company_facts.CALLABLE_SQL,
                         {"tasks": [str(copy)]}).fetchall()
    assert left == []
    # A week later, still open: it carries again, and the mark still reads.
    rows2 = _tasks(bd_db, weekly.build_batch(bd_db, AVERY, bd_today("2026-11-13"))["batch"]["id"])
    copy2 = next(r["id"] for r in rows2 if r["carried_from_task_id"] == copy)
    assert company_facts.flagged(bd_db, [copy2]) == {(21, copy2)}
    assert _events(bd_db) == before


def test_a_forced_re_run_keeps_the_replaced_batchs_carried_rows(bd_seeded, bd_db, bd_today):
    """The admin re-runs next week's list on Saturday: the carried rows (30, 21) are kept on top of the new
    batch, still carried from 301 and 302; the rows the replaced batch picked fresh are snoozed."""
    first = weekly.build_batch(bd_db, AVERY, bd_today("2026-11-06"))
    old = _tasks(bd_db, first["batch"]["id"])
    second = weekly.build_batch(bd_db, AVERY, bd_today("2026-11-07"), force=True)
    assert second["replaced"] == [first["batch"]["id"]]
    rows = _tasks(bd_db, second["batch"]["id"])
    assert [(r["contact_id"], r["carried_from_task_id"], r["status"]) for r in rows[:2]] == [
        (30, 301, "open"), (21, 302, "open")]
    assert [r["contact_id"] for r in rows[2:]] == [27, 23, 25]
    left = _tasks(bd_db, first["batch"]["id"])
    assert {r["status"] for r in left} == {"snoozed"} and {r["contact_id"] for r in left} == {27, 23, 25}
    assert {r["id"] for r in old} == {r["id"] for r in left} | {r["id"] for r in rows[:2]}
    assert second["carried"] == 2 and second["snoozed"] == 3
    assert [(r["id"], r["status"]) for r in _tasks(bd_db, 201)][:2] == [(301, "carried"), (302, "carried")]


def test_a_forced_re_run_of_this_weeks_list_carries_last_weeks_open_rows(bd_seeded, bd_db, bd_today):
    """The admin builds this week's list (week of Nov 2) by force on Wednesday: the seed's batch 201 is
    replaced, its open rows are fresh picks of this week and are snoozed, as before; nothing is earlier."""
    res = weekly.build_batch(bd_db, AVERY, bd_today("2026-11-04"), week_start="2026-11-02", force=True)
    assert res["carried"] == 0
    assert {_task(bd_db, 301)["status"], _task(bd_db, 302)["status"]} == {"snoozed"}
