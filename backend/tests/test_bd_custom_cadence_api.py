"""Custom cadence through This Week's routes and the Friday batch (#1107, spec #1106; GLOSSARY.md "Custom
cadence", "Return week"): what RJ sees and may do when he says when a company comes back on This Week.

THE RULES (bd/routers/week.py task_snooze / task_reopen, bd/return_weeks.py, bd/weekly.py RETURN WEEKS):
  * POST /api/bd/tasks/{id}/snooze takes {"return_week": "1_week" | "2_weeks" | "1_month" | "3_months" |
    "YYYY-MM-DD"} with the old checks in the old order; the whole row comes off, snoozed until the return
    week's Monday and marked custom_cadence; the company's return week on that list is set.
  * It is not Done: the counts and the pace read exactly as after a Not this week.
  * Undo (reopen) opens the row and clears the return week; after the Friday batch it carries as before.
  * The Friday batch of the return week adds the company's row right after the carried rows, whatever its
    score, rest or due date; the picks fill only what is left of the ten; a maintenance one uses one of the
    three places; every guaranteed row comes even past ten. A forced re-run keeps it. Then it is cleared.
  * Until then the company is held off the picks and Give me another for that owner, unless a person saves a
    next step or promised call dated in an earlier week (provisional default of the spec's open question).

THE FIXTURE SEED (bd/ops/fixture_seed.py), today Wed Nov 4 2026: Avery's (1) Friday batch 201 for the week of
Nov 2: 301 Hal (Kaw Valley 17, maintenance, open), 302 Dana (Prairie Ridge 10, follow-up, open), 303 Priya
(Cedar Creek 14, done). Blair's (2) batch 202: 304 Rory open, 305 Sam (Bluestem 16) taken off the old way.
Avery also owns Marisa (Cottonwood 12) and Lena (Bluestem 16). All data is made up (example.com addresses).
"""
from __future__ import annotations

import pytest

from bd import calls_due, weekly
from test_bd_call_summary import FakeClaude, GOOD, MARISA, calls, clock, seen, tick  # noqa: F401

AVERY, BLAIR, CASEY, DEVON, EMERY = 1, 2, 3, 4, 5
PRAIRIE, COTTONWOOD, CEDAR, BLUESTEM, KAW = 10, 12, 14, 16, 17
MOVED_THIS = "This row moved to this week."
MOVED_NEXT = "This row moved to next week."
CANNOT_CARRY = "This row can't move to next week. Nobody there is on your list now."
PICK = "Pick when it comes back: 1 week, 2 weeks, 1 month, 3 months or a date."
LATER = "Pick a day after this row's week."
WITHIN_A_YEAR = "Pick a day within a year from today."


# ── helpers ──────────────────────────────────────────────────────────────────────────────────
def _cadence(client, task_id, value):
    return client.post("/api/bd/tasks/%d/snooze" % task_id, json={"return_week": value})


def _week(client, week_start):
    r = client.get("/api/bd/week?week_start=" + week_start)
    assert r.status_code == 200, r.text
    return r.json()["week"]


def _row(week, company_id):
    return next((r for r in week["rows"] if r["company"]["id"] == company_id), None)


def _return_weeks(db):
    return [(r["company_id"], r["owner_id"], r["week_start"].isoformat(),
             r["early_from"].isoformat() if r["early_from"] else None)
            for r in db.execute("select * from bd.return_weeks order by owner_id, company_id").fetchall()]


def _tasks(db, *ids):
    return [(r["id"], r["status"], r["snoozed_until"].isoformat() if r["snoozed_until"] else None, r["custom_cadence"])
            for r in db.execute("select * from bd.tasks where id = any(%s) order by id", (list(ids),)).fetchall()]


def _events(db, prefix="return_week_"):
    return [(r["kind"], r["actor_id"], r["contact_id"], r["detail"]) for r in db.execute(
        "select * from bd.events where kind like %s order by id", (prefix + "%",)).fetchall()]


def _batch_rows(db, owner, week_start):
    """[(company id, kind, return_row, carried?, first reason)] of the owner's live Friday batch that week, in
    task order, one per company."""
    out, seen = [], set()
    for r in db.execute(
            "select t.*, c.company_id from bd.tasks t join bd.task_batches b on b.id = t.batch_id"
            " join bd.contacts c on c.id = t.contact_id where b.owner_id = %s and b.week_start = %s"
            " and b.kind = 'friday' and b.replaced_at is null order by t.id", (owner, week_start)).fetchall():
        if r["company_id"] in seen:
            continue
        seen.add(r["company_id"])
        out.append((r["company_id"], r["kind"], r["return_row"], r["carried_from_task_id"] is not None,
                    (r["reasons"] or [None])[0]))
    return out


def _company_tasks(db, owner, week_start, company_id):
    """[(return_row, carried?)] of EVERY task of the company on the owner's live lists that week."""
    return [(r["return_row"], r["carried_from_task_id"] is not None) for r in db.execute(
        "select t.* from bd.tasks t join bd.task_batches b on b.id = t.batch_id join bd.contacts c"
        " on c.id = t.contact_id where b.owner_id = %s and b.week_start = %s and b.replaced_at is null"
        " and c.company_id = %s order by t.id", (owner, week_start, company_id)).fetchall()]


def _call(db, contact_id, day, outcome="answered"):
    db.execute("insert into bd.interactions (contact_id, kind, direction, outcome, occurred_at, user_id)"
               " values (%s, 'call', 'out', %s, %s, 1)", (contact_id, outcome, day + "T10:00:00-06:00"))


def _company(db, name, owner, category="bd", n=1):
    """A made-up company with `n` people owned by `owner`; returns (company id, [contact ids])."""
    co = db.execute("insert into bd.companies (name, normalized_name) values (%s, %s) returning id",
                    (name, name.lower())).fetchone()["id"]
    ids = [db.execute("insert into bd.contacts (company_id, name, email, phone, owner_id, category, source)"
                      " values (%s, %s, %s, '913-555-0150', %s, %s, 'manual') returning id",
                      (co, "%s Person %d" % (name, i), "p%d@%s.example.com" % (i, name.lower().replace(" ", "")),
                       owner, category)).fetchone()["id"] for i in range(n)]
    return co, ids


# ── the route ────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("value, monday", [
    ("1_week", "2026-11-09"),           # the Monday after the row's week
    ("2_weeks", "2026-11-16"),
    ("1_month", "2026-11-30"),          # Wed Nov 4 + 1 month = Fri Dec 4, kept as its Monday
    ("3_months", "2027-02-01"),         # Thu Feb 4, kept as its Monday
    ("2027-01-13", "2027-01-11"),       # a picked Wednesday, kept as its Monday
    ("2026-11-09", "2026-11-09"),       # the first day of the next week
    ("2027-11-04", "2027-11-01"),       # exactly a year from today
])
def test_each_choice_takes_the_whole_row_off_until_its_return_week(bd_seeded, bd_as_user, bd_db, value, monday):
    avery = bd_as_user(AVERY)
    r = _cadence(avery, 302, value)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["return_week"] == monday
    assert body["task"] == {"id": 302, "status": "snoozed", "snoozed_until": monday, "custom_cadence": True}
    assert _tasks(bd_db, 302) == [(302, "snoozed", monday, True)]
    assert _return_weeks(bd_db) == [(PRAIRIE, AVERY, monday, None)]
    row = _row(_week(avery, "2026-11-02"), PRAIRIE)
    assert (row["status"], row["taken_off"], row["return_week"]) == ("snoozed", "custom_cadence", monday)
    assert _events(bd_db)[-1][:3] == ("return_week_set", AVERY, 21)


@pytest.mark.parametrize("body, words", [
    ({"return_week": "2026-11-08"}, LATER),          # the Sunday of the row's week
    ({"return_week": "2026-11-02"}, LATER),
    ({"return_week": "2026-10-01"}, LATER),
    ({"return_week": "2027-11-05"}, WITHIN_A_YEAR),   # a day more than a year from today
    ({"return_week": "next week"}, PICK),
    ({"return_week": "4_weeks"}, PICK),
    ({"return_week": ""}, PICK),
    ({"return_week": 7}, PICK),
    ({"reason": "On vacation"}, PICK),               # the old body: a reason, no return week
    ({}, PICK),
    (None, PICK),
])
def test_a_bad_return_week_is_400_with_plain_words_and_changes_nothing(bd_seeded, bd_as_user, bd_db, body, words):
    before = (_tasks(bd_db, 301, 302, 303), _return_weeks(bd_db))
    r = bd_as_user(AVERY).post("/api/bd/tasks/302/snooze", json=body)
    assert r.status_code == 400, r.text
    assert r.json()["fields"] == {"return_week": words}
    assert (_tasks(bd_db, 301, 302, 303), _return_weeks(bd_db)) == before


def test_the_checks_run_in_the_old_order(bd_seeded, bd_as_user, bd_db):
    bad = {"return_week": "nope"}
    assert bd_as_user(AVERY).post("/api/bd/tasks/999/snooze", json=bad).status_code == 404
    assert bd_as_user(CASEY).post("/api/bd/tasks/302/snooze", json=bad).status_code == 403
    assert bd_as_user(DEVON).post("/api/bd/tasks/302/snooze", json=bad).status_code == 403
    r = bd_as_user(BLAIR).post("/api/bd/tasks/302/snooze", json=bad)
    assert (r.status_code, r.json()["message"]) == (403, "That task is on someone else's list.")
    # The body before the state: a done row with a bad body is 400, with a good one 409.
    assert bd_as_user(AVERY).post("/api/bd/tasks/303/snooze", json=bad).status_code == 400
    r = _cadence(bd_as_user(AVERY), 303, "2_weeks")
    assert (r.status_code, r.json()["message"]) == (409, "Only an open task can be skipped.")
    assert _return_weeks(bd_db) == [] and _tasks(bd_db, 303)[0][1] == "done"


def test_an_admin_may_choose_on_a_salespersons_row(bd_seeded, bd_as_user, bd_db):
    r = _cadence(bd_as_user(EMERY), 302, "2_weeks")
    assert r.status_code == 200, r.text
    assert _return_weeks(bd_db) == [(PRAIRIE, AVERY, "2026-11-16", None)], "the date is on the row owner's list"
    assert _events(bd_db)[-1][:2] == ("return_week_set", EMERY)


def test_an_archived_companys_row_is_409_restore_first(bd_seeded, bd_as_user, bd_db):
    bd_db.execute("update bd.companies set archived_at = now() where id = %s", (PRAIRIE,))
    before = _tasks(bd_db, 302)
    r = _cadence(bd_as_user(AVERY), 302, "2_weeks")
    assert (r.status_code, r.json()["message"]) == (409, "Restore Prairie Ridge Builders LLC first.")
    assert _tasks(bd_db, 302) == before and _return_weeks(bd_db) == []


def test_a_carried_row_answers_the_moved_row_words(bd_seeded, bd_as_user, bd_db, bd_today):
    bd_today("2026-11-06")
    weekly.build_batch(bd_db, AVERY, "2026-11-06")
    bd_today("2026-11-07")
    r = _cadence(bd_as_user(AVERY), 302, "2_weeks")
    assert (r.status_code, r.json()["message"]) == (409, MOVED_NEXT)
    bd_today("2026-11-09")
    r = _cadence(bd_as_user(AVERY), 302, "2_weeks")
    assert (r.status_code, r.json()["message"]) == (409, MOVED_THIS)
    assert _return_weeks(bd_db) == [] and _tasks(bd_db, 302)[0][1] == "carried"


def test_it_is_not_done_the_counts_and_pace_read_as_after_a_not_this_week(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    before = _week(avery, "2026-11-02")
    r = _cadence(avery, 302, "3_months")
    assert (r.json()["done_count"], r.json()["total"]) == (1, 3)
    after = _week(avery, "2026-11-02")
    assert (after["done_count"], after["total"], after["pace"]) == (before["done_count"], before["total"], before["pace"])
    # The same row taken off the old way (an old Not this week) reads the same counts.
    bd_db.execute("update bd.tasks set custom_cadence = false, snoozed_until = '2026-11-09' where id = 302")
    old = _week(avery, "2026-11-02")
    assert (old["done_count"], old["total"], old["pace"]) == (after["done_count"], after["total"], after["pace"])


def test_old_not_this_week_rows_still_read_not_this_week(bd_seeded, bd_as_user):
    row = _row(_week(bd_as_user(BLAIR), "2026-11-02"), BLUESTEM)
    assert (row["status"], row["taken_off"], row["return_week"], row["snoozed_until"]) == (
        "snoozed", None, None, "2026-11-10")


def test_calls_due_treats_the_taken_off_row_as_not_due(bd_seeded, bd_as_user, bd_db):
    def avery_due():
        return next(p["companies"] for p in calls_due.calls_due(bd_db, "2026-11-04") if p["owner_id"] == AVERY)
    assert "Prairie Ridge Builders LLC" in avery_due()
    _cadence(bd_as_user(AVERY), 302, "2_weeks")
    assert "Prairie Ridge Builders LLC" not in avery_due()


# ── Undo ─────────────────────────────────────────────────────────────────────────────────────
def test_undo_opens_the_row_and_clears_the_return_week(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    _cadence(avery, 302, "1_month")
    r = avery.post("/api/bd/tasks/302/reopen", json={})
    assert r.status_code == 200, r.text
    assert r.json()["task"]["status"] == "open"
    assert _tasks(bd_db, 302) == [(302, "open", None, False)]
    assert _return_weeks(bd_db) == []
    assert [e[0] for e in _events(bd_db)] == ["return_week_set", "return_week_cleared"]
    assert _row(_week(avery, "2026-11-02"), PRAIRIE)["taken_off"] is None


def test_undo_answers_custom_cadence_false_so_the_page_drops_back_the_week_of(bd_seeded, bd_as_user):
    avery = bd_as_user(AVERY)
    _cadence(avery, 302, "1_month")
    task = avery.post("/api/bd/tasks/302/reopen", json={}).json()["task"]
    assert task["custom_cadence"] is False


def test_undo_puts_back_the_return_week_the_choice_replaced(bd_seeded, bd_as_user, bd_db):
    """Prairie Ridge was already due back the week of Feb 1, let back early from the week of Nov 2 by a step
    Avery set. Custom cadence, 1 week, replaced that date; Undo puts that date back as it was, with its early
    week and the steps it knew, rather than leaving no return week at all."""
    bd_db.execute("insert into bd.return_weeks (company_id, owner_id, week_start, early_from, contact_id, old_steps)"
                  " values (%s, %s, '2027-02-01', '2026-11-02', 21, '{\"21\": [\"2026-10-01\", null]}')",
                  (PRAIRIE, AVERY))
    avery = bd_as_user(AVERY)
    assert _cadence(avery, 302, "1_week").status_code == 200
    assert _return_weeks(bd_db) == [(PRAIRIE, AVERY, "2026-11-09", None)]
    r = avery.post("/api/bd/tasks/302/reopen", json={})
    assert r.status_code == 200, r.text
    assert _return_weeks(bd_db) == [(PRAIRIE, AVERY, "2027-02-01", "2026-11-02")]
    kept = bd_db.execute("select old_steps, prev from bd.return_weeks").fetchone()
    assert (kept["old_steps"], kept["prev"]) == ({"21": ["2026-10-01", None]}, None)
    assert [e[0] for e in _events(bd_db)] == ["return_week_changed", "return_week_changed"]
    assert "Feb 1" in _events(bd_db)[-1][3]
    # A plain choice with nothing before it: Undo clears it, as before.
    bd_db.execute("delete from bd.return_weeks")
    _cadence(avery, 302, "2_weeks")
    avery.post("/api/bd/tasks/302/reopen", json={})
    assert _return_weeks(bd_db) == []


def test_undo_after_the_friday_batch_carries_the_row_and_clears_the_return_week(bd_seeded, bd_as_user, bd_db,
                                                                                bd_today):
    """Dana was called on Thursday, so a fresh pick would rest her; Custom cadence took her row off before the
    build. On Saturday Undo carries the row to the top of next week's list, as Undo does today."""
    _call(bd_db, 21, "2026-11-05", "no_answer")
    bd_today("2026-11-05")
    _cadence(bd_as_user(AVERY), 302, "1_month")
    bd_today("2026-11-06")
    built = weekly.build_batch(bd_db, AVERY, "2026-11-06")["batch"]["id"]
    assert PRAIRIE not in [c[0] for c in _batch_rows(bd_db, AVERY, "2026-11-09")], "held until its return week"
    bd_today("2026-11-07")
    r = bd_as_user(AVERY).post("/api/bd/tasks/302/reopen", json={})
    assert r.status_code == 200, r.text
    assert r.json()["task"]["status"] == "carried"
    assert _return_weeks(bd_db) == []
    prairie = [r for r in _batch_rows(bd_db, AVERY, "2026-11-09") if r[0] == PRAIRIE]
    assert [r[:4] for r in prairie] == [(PRAIRIE, "followup", False, True)], "carried, not a return row"
    assert _row(_week(bd_as_user(AVERY), "2026-11-09"), PRAIRIE)["carried_from_week"] == "2026-11-02"
    assert built


def test_undo_after_the_build_with_nobody_left_is_the_cannot_carry_409(bd_seeded, bd_as_user, bd_db, bd_today):
    _cadence(bd_as_user(AVERY), 302, "1_month")
    bd_today("2026-11-06")
    weekly.build_batch(bd_db, AVERY, "2026-11-06")
    bd_db.execute("update bd.contacts set owner_id = %s where id = 21", (BLAIR,))
    bd_today("2026-11-07")
    r = bd_as_user(AVERY).post("/api/bd/tasks/302/reopen", json={})
    assert (r.status_code, r.json()["message"]) == (409, CANNOT_CARRY)
    assert _return_weeks(bd_db) == [(PRAIRIE, AVERY, "2026-11-30", None)], "nothing changes"


# ── the Friday batch of the return week ──────────────────────────────────────────────────────
def test_the_return_week_puts_the_company_on_the_list_for_sure_and_then_clears(bd_seeded, bd_as_user, bd_db,
                                                                                bd_today):
    _cadence(bd_as_user(AVERY), 302, "2_weeks")                 # back the week of Nov 16
    bd_today("2026-11-06")
    weekly.build_batch(bd_db, AVERY, "2026-11-06")
    # Held the week before, even though Dana's next step (Nov 6, set before the date) is due.
    assert PRAIRIE not in [c[0] for c in _batch_rows(bd_db, AVERY, "2026-11-09")]
    # She is tried on Thursday Nov 12: the 3-day rest would leave a fresh pick out.
    _call(bd_db, 21, "2026-11-12", "no_answer")
    bd_today("2026-11-13")
    weekly.build_batch(bd_db, AVERY, "2026-11-13")
    rows = _batch_rows(bd_db, AVERY, "2026-11-16")
    carried = [r for r in rows if r[3]]
    assert rows[len(carried)][:3] == (PRAIRIE, "followup", True), "right after the carried rows"
    assert rows[len(carried)][4] == "You chose this week"
    assert [r[0] for r in rows].count(PRAIRIE) == 1
    assert _return_weeks(bd_db) == []
    week = _week(bd_as_user(AVERY), "2026-11-16")
    assert _row(week, PRAIRIE)["section"] == "ten" and _row(week, PRAIRIE)["reason"].startswith("You chose this week.")
    # One date: the week after, the usual schedule (Dana is scored like anyone, no guarantee).
    bd_today("2026-11-20")
    bd_db.execute("update bd.tasks t set status = 'done', done_at = now() from bd.task_batches b"
                  " where b.id = t.batch_id and b.week_start = '2026-11-16'")
    weekly.build_batch(bd_db, AVERY, "2026-11-20")
    assert not any(r[2] for r in _batch_rows(bd_db, AVERY, "2026-11-23"))


def test_a_maintenance_company_not_due_comes_as_one_of_the_three_maintenance_places(bd_seeded, bd_as_user, bd_db,
                                                                                    bd_today):
    """Kaw Valley's follow-up is done on Nov 5 for Hal and Nora, so neither is due before March. Its return week
    still brings it, as a maintenance row led by one of them, and it takes one of the three places."""
    _cadence(bd_as_user(AVERY), 301, "2_weeks")
    _call(bd_db, 30, "2026-11-05")
    _call(bd_db, 31, "2026-11-05")
    # Three due maintenance companies of Avery's: only two of them fit beside the return row.
    due = [_company(bd_db, "Due Plant %d" % i, AVERY, "maintenance")[0] for i in range(3)]
    bd_today("2026-11-13")
    weekly.build_batch(bd_db, AVERY, "2026-11-13", week_start="2026-11-16")
    rows = _batch_rows(bd_db, AVERY, "2026-11-16")
    carried = [r for r in rows if r[3]]
    assert [r[0] for r in carried] == [PRAIRIE], "Dana's open row carries"
    assert rows[1][:3] == (KAW, "maintenance", True), "right after the carried row"
    assert rows[1][4] == "You chose this week"
    assert sum(1 for r in rows if r[1] == "maintenance") == 3
    assert len([c for c in due if c in [r[0] for r in rows]]) == 2
    n = bd_db.execute("select count(*) as n from bd.tasks t join bd.task_batches b on b.id = t.batch_id"
                      " join bd.contacts c on c.id = t.contact_id where b.week_start = '2026-11-16'"
                      " and c.company_id = %s", (KAW,)).fetchone()["n"]
    assert n == 1, "nobody is due: the row holds its lead person"
    assert _row(_week(bd_as_user(AVERY), "2026-11-16"), KAW)["section"] == "ten"


def test_the_picks_fill_only_what_is_left_of_the_ten(bd_seeded, bd_as_user, bd_db, bd_today):
    for i in range(12):
        _company(bd_db, "Spare Co %02d" % i, AVERY)
    _cadence(bd_as_user(AVERY), 302, "1_week")
    bd_today("2026-11-06")
    weekly.build_batch(bd_db, AVERY, "2026-11-06")
    rows = _batch_rows(bd_db, AVERY, "2026-11-09")
    assert len(rows) == 10
    assert [r[0] for r in rows][:2] == [KAW, PRAIRIE], "the carried row, then the return row"
    assert rows[0][3] and rows[1][2]
    assert _week(bd_as_user(AVERY), "2026-11-09")["total"] == 10


def test_more_than_ten_guaranteed_and_carried_rows_all_come(bd_seeded, bd_as_user, bd_db, bd_today):
    spare = [_company(bd_db, "Promised Co %02d" % i, AVERY)[0] for i in range(10)]
    for co in spare:
        bd_db.execute("insert into bd.return_weeks (company_id, owner_id, week_start) values (%s, %s, '2026-11-09')",
                      (co, AVERY))
    bd_today("2026-11-06")
    weekly.build_batch(bd_db, AVERY, "2026-11-06")
    rows = _batch_rows(bd_db, AVERY, "2026-11-09")
    assert [r[0] for r in rows][:2] == [KAW, PRAIRIE] and all(r[3] for r in rows[:2])
    assert [r[0] for r in rows[2:]] == spare, "every guaranteed row, in company order; no pick"
    assert _return_weeks(bd_db) == []


def test_a_forced_re_run_keeps_the_guaranteed_row(bd_seeded, bd_as_user, bd_db, bd_today):
    _cadence(bd_as_user(AVERY), 302, "1_week")
    bd_today("2026-11-06")
    weekly.build_batch(bd_db, AVERY, "2026-11-06")
    first = _batch_rows(bd_db, AVERY, "2026-11-09")
    r = bd_as_user(EMERY).post("/api/bd/admin/weekly/run", json={"owner": AVERY, "force": True})
    assert r.status_code == 200, r.text
    again = _batch_rows(bd_db, AVERY, "2026-11-09")
    assert [c[0] for c in again if c[2]] == [PRAIRIE] == [c[0] for c in first if c[2]]
    assert [c[0] for c in again].count(PRAIRIE) == 1


def test_a_company_already_on_the_return_weeks_list_gets_no_second_row(bd_seeded, bd_as_user, bd_db, bd_today):
    """Kaw Valley's open row carries to the week of Nov 9, which is also its return week."""
    bd_db.execute("insert into bd.return_weeks (company_id, owner_id, week_start) values (%s, %s, '2026-11-09')",
                  (KAW, AVERY))
    bd_today("2026-11-06")
    weekly.build_batch(bd_db, AVERY, "2026-11-06")
    rows = _batch_rows(bd_db, AVERY, "2026-11-09")
    assert [r[0] for r in rows].count(KAW) == 1 and rows[0][3] and not any(r[2] for r in rows)
    # Every Kaw Valley task of the batch, not only the first per company: all carried, none a return row.
    kaw = _company_tasks(bd_db, AVERY, "2026-11-09", KAW)
    assert kaw and all(carried and not ret for ret, carried in kaw), kaw
    assert _return_weeks(bd_db) == []


def test_nobody_left_or_archived_drops_the_return_week_with_a_history_line(bd_seeded, bd_as_user, bd_db, bd_today):
    avery = bd_as_user(AVERY)
    _cadence(avery, 302, "1_week")
    assert avery.patch("/api/bd/contacts/21", json={"owner_id": BLAIR}).status_code == 200   # Dana goes to Blair
    lone, (lone_person,) = _company(bd_db, "Sleepy Co", AVERY)
    bd_db.execute("insert into bd.return_weeks (company_id, owner_id, week_start, contact_id) values"
                  " (%s, %s, '2026-11-09', %s)", (lone, AVERY, lone_person))
    bd_db.execute("update bd.companies set archived_at = now() where id = %s", (lone,))
    bd_today("2026-11-06")
    weekly.build_batch(bd_db, AVERY, "2026-11-06")
    rows = [r[0] for r in _batch_rows(bd_db, AVERY, "2026-11-09")]
    assert PRAIRIE not in rows and lone not in rows
    assert _return_weeks(bd_db) == []
    dropped = [e for e in _events(bd_db) if e[0] == "return_week_dropped"]
    assert sorted((e[2], e[1]) for e in dropped) == sorted([(21, None), (lone_person, None)])
    assert any("nobody there is on the list now" in e[3] for e in dropped)
    assert any("the company is archived" in e[3] for e in dropped)


def test_archiving_a_company_clears_its_return_week(bd_seeded, bd_as_user, bd_db):
    _cadence(bd_as_user(AVERY), 302, "1_month")
    r = bd_as_user(AVERY).post("/api/bd/contacts/accounts/%d/archive" % PRAIRIE, json={})
    assert r.status_code == 200, r.text
    assert _return_weeks(bd_db) == []


def test_archive_then_restore_never_promises_a_return_week_that_is_gone(bd_seeded, bd_as_user, bd_db):
    """The archive deleted the return week, so the row may not keep saying "Back the week of": the archive
    takes it as its own (it reads "Archived"), and Restore opens it again like every row the archive took off."""
    avery = bd_as_user(AVERY)
    _cadence(avery, 302, "1_month")
    assert avery.post("/api/bd/contacts/accounts/%d/archive" % PRAIRIE, json={}).status_code == 200
    assert _tasks(bd_db, 302)[0][3] is False
    row = _row(_week(avery, "2026-11-02"), PRAIRIE)
    assert (row["taken_off"], row["return_week"]) == ("archived", None)
    task = avery.get("/api/bd/contacts/21").json()["open_task"] or {}
    assert not task.get("custom_cadence"), "the contact page does not say Back the week of either"
    r = avery.post("/api/bd/contacts/accounts/%d/archive" % PRAIRIE, json={"archived": False})
    assert r.status_code == 200, r.text
    row = _row(_week(avery, "2026-11-02"), PRAIRIE)
    assert (row["status"], row["taken_off"], row["return_week"]) == ("open", None, None)
    assert _return_weeks(bd_db) == []


def _open_row_this_week(db, contact_id):
    """An open row on Avery's Give me another batch of the week of Nov 2, made after next week's build (the
    builds carry every open row, so the route meets a built return week only through such a row)."""
    batch = weekly.another_batch(db, AVERY, "2026-11-02")
    return db.execute("insert into bd.tasks (batch_id, contact_id, kind, reason, reasons, score) values"
                      " (%s, %s, 'new', 'Never contacted.', '{Never contacted}', 40) returning id",
                      (batch, contact_id)).fetchone()["id"]


def test_a_return_week_already_built_puts_the_row_on_that_list_at_once(bd_seeded, bd_as_user, bd_db):
    """The week of Nov 16 already has its Friday batch (built ahead by the builder). Choosing it puts the
    company on that list now, after what is there, unless it is there already; either way its return week is
    cleared."""
    weekly.build_batch(bd_db, AVERY, "2026-11-04", week_start="2026-11-16")
    before = _batch_rows(bd_db, AVERY, "2026-11-16")
    assert PRAIRIE in [r[0] for r in before], "Dana's row carried there"
    dana = _open_row_this_week(bd_db, 21)
    assert _cadence(bd_as_user(AVERY), dana, "2_weeks").status_code == 200
    assert _batch_rows(bd_db, AVERY, "2026-11-16") == before and _return_weeks(bd_db) == []
    fresh, (person,) = _company(bd_db, "Fresh Co", AVERY)
    task = _open_row_this_week(bd_db, person)
    r = _cadence(bd_as_user(AVERY), task, "2_weeks")
    assert r.status_code == 200, r.text
    assert r.json()["return_week"] == "2026-11-16"
    after = _batch_rows(bd_db, AVERY, "2026-11-16")
    assert after[:-1] == before and after[-1][0] == fresh and after[-1][2] and after[-1][4] == "You chose this week"
    assert _return_weeks(bd_db) == []
    assert _tasks(bd_db, task) == [(task, "snoozed", "2026-11-16", True)]


def test_a_built_return_week_with_nobody_left_drops_it_with_a_history_line(bd_seeded, bd_as_user, bd_db):
    """The week of Nov 16 is built. Fresh Co's row is on Avery's list but its one person went to Blair since:
    the return week cannot have its row, so it goes with a history line, as the Friday batch does it."""
    weekly.build_batch(bd_db, AVERY, "2026-11-04", week_start="2026-11-16")
    fresh, (person,) = _company(bd_db, "Fresh Co", AVERY)
    task = _open_row_this_week(bd_db, person)
    bd_db.execute("update bd.contacts set owner_id = %s where id = %s", (BLAIR, person))
    r = _cadence(bd_as_user(AVERY), task, "2_weeks")
    assert r.status_code == 200, r.text
    assert fresh not in [row[0] for row in _batch_rows(bd_db, AVERY, "2026-11-16")]
    assert _return_weeks(bd_db) == []
    dropped = [e for e in _events(bd_db) if e[0] == "return_week_dropped"]
    assert [(e[1], e[2]) for e in dropped] == [(None, person)]
    assert "nobody there is on the list now" in dropped[0][3]


# ── the hold before the return week (provisional default) ─────────────────────────────────────
def test_held_until_the_return_week_and_a_persons_next_step_lets_it_back_early(bd_seeded, bd_as_user, bd_db,
                                                                                bd_today):
    avery = bd_as_user(AVERY)
    _cadence(avery, 302, "3_months")                             # back the week of Feb 1
    # A step set after the date, dated Wed Nov 18: from the week of Nov 16 Prairie Ridge is scored again.
    r = avery.patch("/api/bd/contacts/21", json={"next_step": "Call about the bid", "next_step_date": "2026-11-18"})
    assert r.status_code == 200, r.text
    assert _return_weeks(bd_db) == [(PRAIRIE, AVERY, "2027-02-01", "2026-11-16")]
    bd_today("2026-11-06")
    weekly.build_batch(bd_db, AVERY, "2026-11-06")
    assert PRAIRIE not in [r[0] for r in _batch_rows(bd_db, AVERY, "2026-11-09")], "still held the week before"
    bd_today("2026-11-13")
    weekly.build_batch(bd_db, AVERY, "2026-11-13")
    rows = _batch_rows(bd_db, AVERY, "2026-11-16")
    assert PRAIRIE in [r[0] for r in rows] and not next(r for r in rows if r[0] == PRAIRIE)[2], \
        "an ordinary pick, scored on its due next step"
    assert _return_weeks(bd_db) == [(PRAIRIE, AVERY, "2027-02-01", "2026-11-16")], "the return week still holds"


def test_a_confirmed_suggestion_lets_it_back_early_and_a_waiting_one_does_not(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    _cadence(avery, 302, "3_months")
    # Suggestion 401 (Nov 6) still waits: nothing changes.
    assert _return_weeks(bd_db) == [(PRAIRIE, AVERY, "2027-02-01", None)]
    # A later step a person saves, the call sheet's and the tray's confirm (one route).
    r = avery.post("/api/bd/recommendations/401/confirm", json={"due_date": "2026-12-09"})
    assert r.status_code == 200, r.text
    assert _return_weeks(bd_db) == [(PRAIRIE, AVERY, "2027-02-01", "2026-12-07")]
    # An earlier one moves it earlier; a later one never moves it later.
    assert avery.patch("/api/bd/contacts/21", json={"promised_date": "2026-11-25"}).status_code == 200
    assert avery.patch("/api/bd/contacts/21", json={"next_step_date": "2027-01-06"}).status_code == 200
    assert _return_weeks(bd_db) == [(PRAIRIE, AVERY, "2027-02-01", "2026-11-23")]


def test_a_step_dated_in_or_after_the_return_week_changes_nothing(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    _cadence(avery, 302, "2_weeks")
    # Each save must succeed: a save that failed would leave the return week alone too.
    for day in ("2026-11-18", "2026-11-16", "2026-12-02"):
        r = avery.patch("/api/bd/contacts/21", json={"next_step_date": day})
        assert r.status_code == 200, r.text
        assert r.json()["contact"]["next_step_date"] == day
    assert _return_weeks(bd_db) == [(PRAIRIE, AVERY, "2026-11-16", None)]


def test_an_old_step_sent_again_never_lets_it_back_early(bd_seeded, bd_as_user, bd_db):
    """Dana's next step (Fri Nov 6) and promise (Thu Nov 5) were there before the date was chosen. The pages
    send them again on saves that do not change them: the step's wording edited, the Undo of "Clear next
    step", the call sheet putting back the kept step. None of those is a step a person set after the date."""
    avery = bd_as_user(AVERY)
    _cadence(avery, 302, "3_months")
    saves = [
        {"next_step": "Send the epoxy sample board today", "next_step_date": "2026-11-06",
         "promised_date": "2026-11-05"},                                        # the wording only
        {"next_step": None, "next_step_date": None, "promised_date": None},     # Clear next step
        {"next_step": "Send the epoxy sample board", "next_step_date": "2026-11-06",
         "promised_date": "2026-11-05"},                                        # and its Undo
    ]
    for body in saves:
        r = avery.patch("/api/bd/contacts/21", json=body)
        assert r.status_code == 200, r.text
    assert _return_weeks(bd_db) == [(PRAIRIE, AVERY, "2027-02-01", None)]
    # A new date is a step set after the date: it lets the company back from its week.
    assert avery.patch("/api/bd/contacts/21", json={"next_step_date": "2026-11-11"}).status_code == 200
    assert _return_weeks(bd_db) == [(PRAIRIE, AVERY, "2027-02-01", "2026-11-09")]


def test_accepting_a_recorded_calls_step_lets_it_back_early(calls, bd_db, bd_as_user):
    """Accept (#1096) is a person taking Claude's held step after the date was chosen: like the tray's confirm,
    a step dated before the return week lets the company back from its week. The held step alone does not."""
    bd_db.execute("insert into bd.return_weeks (company_id, owner_id, week_start, contact_id) values"
                  " (%s, %s, '2027-02-01', %s)", (COTTONWOOD, AVERY, MARISA))
    iid = calls(MARISA)
    tick(FakeClaude(GOOD))
    assert _return_weeks(bd_db) == [(COTTONWOOD, AVERY, "2027-02-01", None)], "a held step is nobody's yet"
    r = bd_as_user(AVERY).post("/api/bd/interactions/%d/accept" % iid, json=seen(iid))
    assert r.status_code == 200, r.text
    assert r.json()["step"] == "confirmed"
    assert _return_weeks(bd_db) == [(COTTONWOOD, AVERY, "2027-02-01", "2026-11-16")]


def test_give_me_another_skips_a_held_company(bd_seeded, bd_as_user, bd_db):
    bd_db.execute("insert into bd.return_weeks (company_id, owner_id, week_start) values (%s, %s, '2026-11-30')",
                  (BLUESTEM, AVERY))
    avery = bd_as_user(AVERY)
    added = []
    while True:
        r = avery.post("/api/bd/week/ten-more", json={})
        if r.status_code == 409:
            break
        assert r.status_code == 200, r.text
        tid = r.json()["task_id"]
        added.append(next(row["company"]["id"] for row in r.json()["week"]["rows"] if tid in row["task_ids"]))
    assert BLUESTEM not in added and added, added


def test_another_salespersons_list_is_untouched(bd_seeded, bd_as_user, bd_db, bd_today):
    """Bluestem has Lena (Avery's) and Sam (Blair's). Avery's return week there holds Avery's list only."""
    bd_db.execute("insert into bd.return_weeks (company_id, owner_id, week_start) values (%s, %s, '2026-11-30')",
                  (BLUESTEM, AVERY))
    bd_today("2026-11-06")
    weekly.build_batch(bd_db, AVERY, "2026-11-06")
    weekly.build_batch(bd_db, BLAIR, "2026-11-06")
    assert BLUESTEM not in [r[0] for r in _batch_rows(bd_db, AVERY, "2026-11-09")]
    assert BLUESTEM in [r[0] for r in _batch_rows(bd_db, BLAIR, "2026-11-09")]
    assert _return_weeks(bd_db) == [(BLUESTEM, AVERY, "2026-11-30", None)]
    # The return week itself: Blair's build of that week neither uses it up nor gets a guaranteed row there;
    # Avery's build does.
    bd_today("2026-11-27")
    # Nothing of Blair's carries there, so Bluestem is not on Blair's list already when the build reaches the
    # return weeks (that alone would hide a build that read Avery's).
    bd_db.execute("update bd.tasks t set status = 'done', done_at = now(), snoozed_until = null"
                  " from bd.task_batches b where b.id = t.batch_id and b.owner_id = %s", (BLAIR,))
    weekly.build_batch(bd_db, BLAIR, "2026-11-27", week_start="2026-11-30")
    assert not any(ret for ret, _c in _company_tasks(bd_db, BLAIR, "2026-11-30", BLUESTEM))
    assert _return_weeks(bd_db) == [(BLUESTEM, AVERY, "2026-11-30", None)]
    weekly.build_batch(bd_db, AVERY, "2026-11-27", week_start="2026-11-30")
    assert any(ret for ret, _c in _company_tasks(bd_db, AVERY, "2026-11-30", BLUESTEM))
    assert _return_weeks(bd_db) == []
