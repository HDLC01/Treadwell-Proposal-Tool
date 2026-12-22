"""The return week where RJ looks for a company (#1108, spec #1106; GLOSSARY.md "Return week", "Contacts page",
"Done tab"): set, change or clear it for a company on one salesperson's list, and read it on the contact page,
the Contacts list and the Done tab.

THE RULES (bd/routers/account_return_week.py, bd/return_weeks.py):
  * PUT /api/bd/contacts/accounts/{id}/return-week {"return_week": "1_week" | "2_weeks" | "1_month" |
    "3_months" | "YYYY-MM-DD" | null, "owner"?: id, "contact_id"?: id}: the return week of the company on the
    owner's list (default: the caller's own). Only that salesperson or a BD admin (403 otherwise); a picked
    day follows the task route's rules, counted from this week; an archived company is 409 "Restore <Company>
    first.".
  * Set while the company has an open row this week: that row comes off as Custom cadence on This Week takes
    it off. A done row or no row: only the date. A return week whose Friday batch is built: the row goes on
    that list at once and the return week is used up.
  * Change: the new week, and a row it took off says the new week. Clear: gone, nothing reopens, the company
    is scored normally again.
  * GET /api/bd/contacts/{id} carries the return week of the contact's owner's list and whether the asker may
    change it; the accounts list carries each company row's return weeks (with whose list); the Done tab's
    line carries its list's return week.
  * Each set, change, clear and drop is a history line on the contact, with who and when.

THE FIXTURE SEED (bd/ops/fixture_seed.py), today Wed Nov 4 2026: Avery's (1) Friday batch 201 for the week of
Nov 2: 301 Hal (Kaw Valley 17, maintenance, open), 302 Dana (Prairie Ridge 10, follow-up, open), 303 Priya
(Cedar Creek 14, done). Blair's (2) batch 202: 304 Rory (Prairie Ridge, Inc. 11) open, 305 Sam (Bluestem 16)
taken off the old way. Avery also owns Marisa (Cottonwood 12, no row) and Lena (Bluestem 16). Casey (3) is the
assistant, Devon (4) the manager, Emery (5) a BD admin. All data is made up.
"""
from __future__ import annotations

import pytest

from bd import weekly

AVERY, BLAIR, CASEY, DEVON, EMERY = 1, 2, 3, 4, 5
PRAIRIE, PRAIRIE_INC, COTTONWOOD, CEDAR, BLUESTEM, KAW = 10, 11, 12, 14, 16, 17
DANA, MARISA, PRIYA, LENA, SAM, HAL = 21, 23, 25, 27, 28, 30
PICK = "Pick when it comes back: 1 week, 2 weeks, 1 month, 3 months or a date."
LATER = "Pick a day after this row's week."
WITHIN_A_YEAR = "Pick a day within a year from today."
NOT_YOUR_LIST = "Only the list's salesperson or a BD admin can change its return week."
SAY_WHOSE = "Say whose list: a salesperson's id."
NOT_ON_LIST = "Pick someone at this company on that list."


# ── helpers ──────────────────────────────────────────────────────────────────────────────────
def _put(client, company_id, value, **more):
    body = {"return_week": value}
    body.update(more)
    return client.put("/api/bd/contacts/accounts/%d/return-week" % company_id, json=body)


def _return_weeks(db):
    return [(r["company_id"], r["owner_id"], r["week_start"].isoformat())
            for r in db.execute("select * from bd.return_weeks order by owner_id, company_id").fetchall()]


def _tasks(db, *ids):
    return [(r["id"], r["status"], r["snoozed_until"].isoformat() if r["snoozed_until"] else None, r["custom_cadence"])
            for r in db.execute("select * from bd.tasks where id = any(%s) order by id", (list(ids),)).fetchall()]


def _events(db):
    return [(r["kind"], r["actor_id"], r["contact_id"], r["detail"]) for r in db.execute(
        "select * from bd.events where kind like 'return_week_%' order by id").fetchall()]


def _week(client, week_start="2026-11-02"):
    r = client.get("/api/bd/week?week_start=" + week_start)
    assert r.status_code == 200, r.text
    return r.json()["week"]


def _row(week, company_id):
    return next((r for r in week["rows"] if r["company"]["id"] == company_id), None)


def _companies_on(db, owner, week_start):
    """{company id: return_row of its first task} on the owner's live Friday batch of that week."""
    out: dict = {}
    for r in db.execute(
            "select t.return_row, c.company_id from bd.tasks t join bd.task_batches b on b.id = t.batch_id"
            " join bd.contacts c on c.id = t.contact_id where b.owner_id = %s and b.week_start = %s"
            " and b.kind = 'friday' and b.replaced_at is null order by t.id", (owner, week_start)).fetchall():
        out.setdefault(r["company_id"], r["return_row"])
    return out


def _account(client, category, company_id):
    r = client.get("/api/bd/contacts/accounts?category=" + category)
    assert r.status_code == 200, r.text
    return next((a for a in r.json()["items"] if a["id"] == company_id), None)


def _timeline(client, contact_id):
    r = client.get("/api/bd/contacts/%d/interactions" % contact_id)
    assert r.status_code == 200, r.text
    return [i["event"] for i in r.json()["items"] if i["type"] == "event"
            and i["event"]["action"].startswith("return_week_")]


# ── set ──────────────────────────────────────────────────────────────────────────────────────
def test_setting_it_with_an_open_row_takes_the_row_off_as_the_task_route_does(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    before = _week(avery)
    r = _put(avery, PRAIRIE, "2_weeks", contact_id=DANA)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["company"] == {"id": PRAIRIE, "name": "Prairie Ridge Builders LLC"}
    assert body["owner"] == {"id": AVERY, "name": "Avery Quill"}
    assert body["return_week"]["week_start"] == "2026-11-16"
    assert body["return_week"]["owner"] == {"id": AVERY, "name": "Avery Quill"}
    assert body["return_week"]["set_by"] == {"id": AVERY, "name": "Avery Quill"}
    assert (body["taken_off"], body["placed"]) == ([302], False)
    assert _tasks(bd_db, 302) == [(302, "snoozed", "2026-11-16", True)]
    assert _return_weeks(bd_db) == [(PRAIRIE, AVERY, "2026-11-16")]
    week = _week(avery)
    row = _row(week, PRAIRIE)
    assert (row["status"], row["taken_off"], row["return_week"]) == ("snoozed", "custom_cadence", "2026-11-16")
    # Not Done: the counts read as before, as after Custom cadence on This Week.
    assert (week["done_count"], week["total"]) == (before["done_count"], before["total"])
    assert _events(bd_db) == [("return_week_set", AVERY, DANA,
                               "Custom cadence: back on This Week the week of Mon, Nov 16")]


def test_with_a_done_row_it_only_sets_the_date(bd_seeded, bd_as_user, bd_db):
    r = _put(bd_as_user(AVERY), CEDAR, "2027-01-13")
    assert r.status_code == 200, r.text
    assert (r.json()["taken_off"], r.json()["return_week"]["week_start"]) == ([], "2027-01-11")
    assert _tasks(bd_db, 303) == [(303, "done", None, False)]
    assert _return_weeks(bd_db) == [(CEDAR, AVERY, "2027-01-11")]


def test_with_no_row_it_only_sets_the_date_and_that_week_has_the_row_for_sure(bd_seeded, bd_as_user, bd_db,
                                                                               bd_today):
    r = _put(bd_as_user(AVERY), COTTONWOOD, "2_weeks")
    assert r.status_code == 200, r.text
    assert r.json()["taken_off"] == []
    assert _return_weeks(bd_db) == [(COTTONWOOD, AVERY, "2026-11-16")]
    # The history line goes on the person at the company on that list (nobody was named).
    assert _events(bd_db)[0][:3] == ("return_week_set", AVERY, MARISA)
    bd_today("2026-11-06")
    weekly.build_batch(bd_db, AVERY, "2026-11-06")
    assert COTTONWOOD not in _companies_on(bd_db, AVERY, "2026-11-09"), "held until its return week"
    bd_today("2026-11-13")
    weekly.build_batch(bd_db, AVERY, "2026-11-13")
    assert _companies_on(bd_db, AVERY, "2026-11-16").get(COTTONWOOD) is True, "its guaranteed row"
    assert _return_weeks(bd_db) == []


def test_a_return_week_already_built_puts_the_row_on_that_list_at_once(bd_seeded, bd_as_user, bd_db):
    """Next week's Friday batch is built (the builder ran ahead). Cottonwood is not on it (Avery talked to
    Marisa yesterday: her 3-day rest): 1 week puts it there now, and the return week is used up."""
    bd_db.execute("insert into bd.interactions (contact_id, kind, direction, outcome, occurred_at, user_id)"
                  " values (%s, 'call', 'out', 'answered', '2026-11-03T10:00:00-06:00', %s)", (MARISA, AVERY))
    weekly.build_batch(bd_db, AVERY, "2026-11-04", week_start="2026-11-09")
    assert COTTONWOOD not in _companies_on(bd_db, AVERY, "2026-11-09")
    r = _put(bd_as_user(AVERY), COTTONWOOD, "1_week")
    assert r.status_code == 200, r.text
    assert (r.json()["return_week"], r.json()["placed"]) == (None, True)
    assert _companies_on(bd_db, AVERY, "2026-11-09").get(COTTONWOOD) is True
    assert _return_weeks(bd_db) == []



def _copy_of(db, task_id):
    """The id of the copy of a carried task on next week's live list."""
    return db.execute("select t.id from bd.tasks t join bd.task_batches b on b.id = t.batch_id"
                      " where t.carried_from_task_id = %s and b.replaced_at is null", (task_id,)).fetchone()["id"]


def test_on_the_weekend_it_takes_off_the_open_copy_on_next_weeks_list(bd_seeded, bd_as_user, bd_db, bd_today):
    """Friday's batch carried Dana's open row 302 to the top of next week's list. On Saturday the copy is the
    row that would be on This Week on Monday: Custom cadence takes the copy off, so Prairie Ridge stays off
    until its return week (C1), and Undo on Monday puts it back."""
    bd_today("2026-11-06")
    weekly.build_batch(bd_db, AVERY, "2026-11-06")
    copy = _copy_of(bd_db, 302)
    bd_today("2026-11-07")
    avery = bd_as_user(AVERY)
    r = _put(avery, PRAIRIE, "2_weeks", contact_id=DANA)
    assert r.status_code == 200, r.text
    assert (r.json()["taken_off"], r.json()["return_week"]["week_start"]) == ([copy], "2026-11-16")
    assert _tasks(bd_db, copy) == [(copy, "snoozed", "2026-11-16", True)]
    assert _tasks(bd_db, 302)[0][1] == "carried", "last week's row is left as it was"
    row = _row(_week(avery, "2026-11-09"), PRAIRIE)
    assert (row["status"], row["taken_off"], row["return_week"]) == ("snoozed", "custom_cadence", "2026-11-16")
    bd_today("2026-11-09")
    assert avery.post("/api/bd/tasks/%d/reopen" % copy).status_code == 200
    assert _tasks(bd_db, copy) == [(copy, "open", None, False)] and _return_weeks(bd_db) == []


def test_on_the_weekend_a_return_week_of_next_week_leaves_its_copy_on(bd_seeded, bd_as_user, bd_db, bd_today):
    """1 week on Saturday names next week, whose list already has Prairie Ridge's carried copy: the company is
    on that week's list, so nothing comes off and the return week is used up."""
    bd_today("2026-11-06")
    weekly.build_batch(bd_db, AVERY, "2026-11-06")
    copy = _copy_of(bd_db, 302)
    bd_today("2026-11-07")
    r = _put(bd_as_user(AVERY), PRAIRIE, "1_week", contact_id=DANA)
    assert r.status_code == 200, r.text
    assert (r.json()["taken_off"], r.json()["return_week"], r.json()["placed"]) == ([], None, False)
    assert _tasks(bd_db, copy) == [(copy, "open", None, False)] and _return_weeks(bd_db) == []

@pytest.mark.parametrize("value, monday", [
    ("1_week", "2026-11-09"), ("2_weeks", "2026-11-16"),
    ("1_month", "2026-11-30"),          # Wed Nov 4 + 1 month = Fri Dec 4, kept as its Monday
    ("3_months", "2027-02-01"),
    ("2026-11-09", "2026-11-09"),       # the first day of next week
    ("2027-11-04", "2027-11-01"),       # exactly a year from today
])
def test_each_choice_counts_from_this_week_as_the_task_route_does(bd_seeded, bd_as_user, bd_db, value, monday):
    r = _put(bd_as_user(AVERY), COTTONWOOD, value)
    assert r.status_code == 200, r.text
    assert r.json()["return_week"]["week_start"] == monday


@pytest.mark.parametrize("body, words", [
    ({"return_week": "2026-11-08"}, LATER),          # the Sunday of this week
    ({"return_week": "2026-10-01"}, LATER),
    ({"return_week": "2027-11-05"}, WITHIN_A_YEAR),
    ({"return_week": "soon"}, PICK),
    ({"return_week": ""}, PICK),
    ({}, PICK),                                     # null clears; a missing one is a mistake
])
def test_a_bad_return_week_is_400_with_the_task_routes_words_and_changes_nothing(bd_seeded, bd_as_user, bd_db,
                                                                                  body, words):
    r = bd_as_user(AVERY).put("/api/bd/contacts/accounts/%d/return-week" % PRAIRIE, json=body)
    assert r.status_code == 400, r.text
    assert r.json()["fields"] == {"return_week": words}
    assert _return_weeks(bd_db) == [] and _tasks(bd_db, 302) == [(302, "open", None, False)]


# ── who ──────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("who, owner, status", [
    (AVERY, None, 200),          # a salesperson on their own list (the default)
    (AVERY, AVERY, 200),
    (EMERY, AVERY, 200),         # a BD admin on anyone's list
    (BLAIR, AVERY, 403),         # another salesperson
    (DEVON, AVERY, 403),         # the manager: at the door
    (CASEY, AVERY, 403),         # the assistant: at the door
])
def test_only_that_salesperson_or_a_bd_admin(bd_seeded, bd_as_user, bd_db, who, owner, status):
    more = {"owner": owner} if owner is not None else {}
    r = _put(bd_as_user(who), PRAIRIE, "2_weeks", **more)
    assert r.status_code == status, r.text
    if status == 403:
        assert _return_weeks(bd_db) == [] and _tasks(bd_db, 302) == [(302, "open", None, False)]
        if who == BLAIR:
            assert r.json()["message"] == NOT_YOUR_LIST
    else:
        assert _return_weeks(bd_db) == [(PRAIRIE, AVERY, "2026-11-16")]


def test_an_admin_names_whose_list(bd_seeded, bd_as_user, bd_db):
    r = _put(bd_as_user(EMERY), PRAIRIE, "2_weeks")
    assert r.status_code == 400, r.text
    assert r.json()["fields"] == {"owner": SAY_WHOSE}
    assert _put(bd_as_user(EMERY), PRAIRIE, "2_weeks", owner=DEVON).status_code == 404      # no weekly list
    assert _return_weeks(bd_db) == []


def test_an_archived_company_is_409_restore_first(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    assert _put(avery, PRAIRIE, "2_weeks").status_code == 200
    bd_db.execute("update bd.companies set archived_at = now() where id = %s", (PRAIRIE,))
    for value in ("1_month", None):
        r = _put(avery, PRAIRIE, value)
        assert r.status_code == 409, r.text
        assert r.json()["message"] == "Restore Prairie Ridge Builders LLC first."
    assert _return_weeks(bd_db) == [(PRAIRIE, AVERY, "2026-11-16")]


def test_a_company_with_nobody_on_that_list_or_unknown(bd_seeded, bd_as_user, bd_db):
    r = _put(bd_as_user(AVERY), PRAIRIE_INC, "2_weeks")          # Rory and D. Whitlow are Blair's
    assert r.status_code == 409, r.text
    assert r.json()["message"] == "Nobody at Prairie Ridge Builders, Inc. is on Avery Quill's list."
    assert _put(bd_as_user(AVERY), 9999, "2_weeks").status_code == 404
    r = _put(bd_as_user(AVERY), PRAIRIE, "2_weeks", contact_id=MARISA)       # Marisa is at Cottonwood
    assert r.status_code == 400 and r.json()["fields"] == {"contact_id": NOT_ON_LIST}
    r = _put(bd_as_user(AVERY), BLUESTEM, "2_weeks", contact_id=SAM)         # Sam is at Bluestem, on Blair's list
    assert r.status_code == 400 and r.json()["fields"] == {"contact_id": NOT_ON_LIST}
    assert _return_weeks(bd_db) == []


# ── change and clear ─────────────────────────────────────────────────────────────────────────
def test_change_moves_it_and_the_taken_off_row_says_the_new_week(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    assert avery.post("/api/bd/tasks/302/snooze", json={"return_week": "2_weeks"}).status_code == 200
    r = _put(avery, PRAIRIE, "2027-01-13", contact_id=DANA)
    assert r.status_code == 200, r.text
    assert (r.json()["return_week"]["week_start"], r.json()["taken_off"]) == ("2027-01-11", [])
    assert _return_weeks(bd_db) == [(PRAIRIE, AVERY, "2027-01-11")]
    assert _tasks(bd_db, 302) == [(302, "snoozed", "2027-01-11", True)]
    assert _row(_week(avery), PRAIRIE)["return_week"] == "2027-01-11"
    assert _events(bd_db)[-1] == ("return_week_changed", AVERY, DANA,
                                  "Custom cadence: back on This Week the week of Mon, Jan 11")
    # Undo on the row still puts it back open and clears the return week: a Change is not a second take-off.
    assert avery.post("/api/bd/tasks/302/reopen").status_code == 200
    assert _tasks(bd_db, 302) == [(302, "open", None, False)] and _return_weeks(bd_db) == []


def test_the_same_week_again_changes_nothing_and_logs_nothing(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    assert _put(avery, COTTONWOOD, "2_weeks").status_code == 200
    r = _put(avery, COTTONWOOD, "2026-11-18")
    assert r.status_code == 200 and r.json()["return_week"]["week_start"] == "2026-11-16"
    assert [e[0] for e in _events(bd_db)] == ["return_week_set"]


@pytest.mark.parametrize("cleared", [True, False])
def test_clear_removes_it_reopens_nothing_and_the_company_is_scored_normally(bd_seeded, bd_as_user, bd_db,
                                                                             bd_today, cleared):
    avery = bd_as_user(AVERY)
    assert avery.post("/api/bd/tasks/302/snooze", json={"return_week": "3_months"}).status_code == 200
    if cleared:
        r = _put(avery, PRAIRIE, None, contact_id=DANA)
        assert r.status_code == 200, r.text
        assert (r.json()["return_week"], r.json()["taken_off"]) == (None, [])
        assert _return_weeks(bd_db) == []
        # Nothing reopens: the row stays taken off, and no longer names a week it comes back.
        assert _tasks(bd_db, 302) == [(302, "snoozed", None, True)]
        row = _row(_week(avery), PRAIRIE)
        assert (row["status"], row["taken_off"], row["return_week"]) == ("snoozed", "custom_cadence", None)
        assert _events(bd_db)[-1] == ("return_week_cleared", AVERY, DANA, "Return week of Mon, Feb 1 cleared")
    bd_today("2026-11-06")
    weekly.build_batch(bd_db, AVERY, "2026-11-06")
    # Cleared, Prairie Ridge is scored as usual (Dana's next step is due), so the batch picks it; still set, it
    # is held off until Feb 1.
    assert (PRAIRIE in _companies_on(bd_db, AVERY, "2026-11-09")) is cleared


def test_clear_with_nothing_set_changes_nothing_and_logs_nothing(bd_seeded, bd_as_user, bd_db):
    r = _put(bd_as_user(AVERY), PRAIRIE, None)
    assert r.status_code == 200, r.text
    assert r.json()["return_week"] is None
    assert _events(bd_db) == [] and _tasks(bd_db, 302) == [(302, "open", None, False)]


def test_undo_on_the_contact_pages_row_still_works_that_week(bd_seeded, bd_as_user, bd_db):
    """Set from the contact page while the row is open: Undo (reopen) puts the row back and clears it."""
    avery = bd_as_user(AVERY)
    assert _put(avery, PRAIRIE, "1_month", contact_id=DANA).status_code == 200
    task = avery.get("/api/bd/contacts/%d" % DANA).json()["open_task"]
    assert (task["id"], task["status"], task["custom_cadence"], task["snoozed_until"]) == \
        (302, "snoozed", True, "2026-11-30")
    assert avery.post("/api/bd/tasks/302/reopen").status_code == 200
    assert _tasks(bd_db, 302) == [(302, "open", None, False)] and _return_weeks(bd_db) == []
    assert [e[0] for e in _events(bd_db)] == ["return_week_set", "return_week_cleared"]


# ── reading it ───────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("who, may", [(AVERY, True), (EMERY, True), (BLAIR, False), (DEVON, False),
                                      (CASEY, False)])
def test_the_contact_carries_the_return_week_of_its_owners_list(bd_seeded, bd_as_user, who, may):
    assert _put(bd_as_user(AVERY), BLUESTEM, "2027-01-13", contact_id=LENA).status_code == 200
    got = bd_as_user(who).get("/api/bd/contacts/%d" % LENA).json()
    rw = got["return_week"]
    assert rw["week_start"] == "2027-01-11"
    assert rw["owner"] == {"id": AVERY, "name": "Avery Quill"}
    assert rw["set_by"] == {"id": AVERY, "name": "Avery Quill"} and rw["set_at"]
    assert got["may_set_return_week"] is may
    # Sam is Blair's, at the same company: Blair's list has no return week there.
    sam = bd_as_user(who).get("/api/bd/contacts/%d" % SAM).json()
    assert sam["return_week"] is None
    assert sam["may_set_return_week"] is (who in (BLAIR, EMERY))


def test_the_contact_may_set_one_with_no_row_and_not_at_an_archived_company(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    got = avery.get("/api/bd/contacts/%d" % MARISA).json()
    assert (got["return_week"], got["may_set_return_week"], got["open_task"]) == (None, True, None)
    bd_db.execute("update bd.companies set archived_at = now() where id = %s", (COTTONWOOD,))
    assert avery.get("/api/bd/contacts/%d" % MARISA).json()["may_set_return_week"] is False
    # Wes has no owner: no list, so nobody sets one there.
    assert bd_as_user(EMERY).get("/api/bd/contacts/32").json()["may_set_return_week"] is False


def test_the_accounts_list_carries_each_rows_return_weeks_with_whose_list(bd_seeded, bd_as_user):
    assert _put(bd_as_user(AVERY), BLUESTEM, "2027-01-13").status_code == 200
    assert _put(bd_as_user(BLAIR), BLUESTEM, "2_weeks").status_code == 200
    assert _put(bd_as_user(AVERY), KAW, "1_month").status_code == 200
    reader = bd_as_user(DEVON)
    blue = _account(reader, "bd", BLUESTEM)
    assert blue["owner"]["id"] == AVERY
    assert blue["return_weeks"] == [
        {"week_start": "2026-11-16", "owner": {"id": BLAIR, "name": "Blair Fenn"},
         "set_by": {"id": BLAIR, "name": "Blair Fenn"}, "set_at": blue["return_weeks"][0]["set_at"]},
        {"week_start": "2027-01-11", "owner": {"id": AVERY, "name": "Avery Quill"},
         "set_by": {"id": AVERY, "name": "Avery Quill"}, "set_at": blue["return_weeks"][1]["set_at"]},
    ]
    assert [w["week_start"] for w in _account(reader, "maintenance", KAW)["return_weeks"]] == ["2026-11-30"]
    assert _account(reader, "bd", COTTONWOOD)["return_weeks"] == []


def test_the_done_tab_line_uses_the_return_week_when_one_is_set(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    line = _account(avery, "done", CEDAR)
    assert line["return_week"] is None
    assert _put(avery, CEDAR, "2027-01-13").status_code == 200
    line = _account(avery, "done", CEDAR)
    assert (line["return_week"], line["waiting"]) == ("2027-01-11", False)
    assert _put(avery, CEDAR, None).status_code == 200
    line = _account(avery, "done", CEDAR)
    assert line["return_week"] is None
    # Another salesperson's return week at the company is not this line's list: Blair's is left out.
    bd_db.execute("insert into bd.return_weeks (company_id, owner_id, week_start, set_by)"
                  " values (%s, %s, '2027-01-11', %s)", (CEDAR, BLAIR, BLAIR))
    blairs = _account(avery, "done", CEDAR)
    assert (blairs["return_week"], blairs["waiting"]) == (None, line["waiting"])


def test_history_says_who_set_changed_cleared_or_dropped_it_and_when(bd_seeded, bd_as_user, bd_db, bd_today):
    avery = bd_as_user(AVERY)
    assert _put(avery, PRAIRIE, "1_month", contact_id=DANA).status_code == 200
    assert _put(bd_as_user(EMERY), PRAIRIE, "3_months", owner=AVERY, contact_id=DANA).status_code == 200
    assert _put(avery, PRAIRIE, None, contact_id=DANA).status_code == 200
    lines = _timeline(avery, DANA)                       # newest first
    assert [(e["action"], (e["by"] or {}).get("name")) for e in lines] == [
        ("return_week_cleared", "Avery Quill"), ("return_week_changed", "Emery Stoll"),
        ("return_week_set", "Avery Quill")]
    items = avery.get("/api/bd/contacts/%d/interactions" % DANA).json()["items"]
    assert all(i["at"] for i in items if i["type"] == "event")
    # Dropped: Marisa moves to Blair before her return week's Friday batch, so Avery's list has nobody there.
    assert _put(avery, COTTONWOOD, "1_week").status_code == 200
    bd_db.execute("update bd.contacts set owner_id = %s where id = %s", (BLAIR, MARISA))
    bd_today("2026-11-06")
    weekly.build_batch(bd_db, AVERY, "2026-11-06")
    dropped = _timeline(avery, MARISA)[0]
    assert (dropped["action"], dropped["by"]) == ("return_week_dropped", None)


def test_another_salespersons_list_is_untouched(bd_seeded, bd_as_user, bd_db):
    assert _put(bd_as_user(AVERY), BLUESTEM, "2_weeks").status_code == 200
    assert _return_weeks(bd_db) == [(BLUESTEM, AVERY, "2026-11-16")]
    assert _tasks(bd_db, 305) == [(305, "snoozed", "2026-11-10", False)], "Blair's old take-off as it was"
    assert _put(bd_as_user(AVERY), BLUESTEM, None).status_code == 200
    assert _put(bd_as_user(BLAIR), BLUESTEM, "1_week").status_code == 200
    assert _return_weeks(bd_db) == [(BLUESTEM, BLAIR, "2026-11-09")]


# ── no Not this week button left ─────────────────────────────────────────────────────────────
def test_no_not_this_week_button_is_left_anywhere_in_the_bd_crm():
    """#1108: Custom cadence replaced Not this week everywhere. The words survive in code comments and in
    one label, This Week's reading of a row an old Not this week took off (bd-week.js offWords); never on a
    button, a menu item or an aria-label."""
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parents[2] / "frontend" / "bd"
    left = []
    for f in sorted(list(root.rglob("*.js")) + list(root.rglob("*.html"))):
        if "vendor" in f.parts:
            continue
        for no, ln in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if not re.search(r"not this week", ln, re.I):
                continue
            code = ln.strip()
            if code.startswith(("*", "//", "/*", "<!--")):
                continue
            if f.name == "bd-week.js" and code == 'return "Not this week";':
                continue
            left.append("%s:%d: %s" % (f.name, no, code))
    assert left == []
