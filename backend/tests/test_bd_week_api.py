"""This Week through the proposal tool's app (#807): GET /api/bd/week, the four task buttons
(POST /api/bd/tasks/{id}/done | snooze | reopen | not-right-person), Give me another
(POST /api/bd/week/ten-more, one company a press since #1016) and the admin's Run Friday batch now (POST /api/bd/admin/weekly/run).

Moved from BD's tests/test_week_api.py. BD compared one script of calls with its in-browser mock;
the mock is gone (#806), so the first block now checks the fixture seed's week (bd/ops/fixture_seed.py,
today Wed 2026-11-04) against values worked out by hand in the comments. The rest is BD's own: each
rule on data built in the test (who may, the 404s, 409s and 400s, the Friday-only headline, pace,
the weekly meeting box and Central-time edges), on the same paths under /api/bd/.

Everything is made up: example.com emails, 555-01xx phones.
"""
from __future__ import annotations

import datetime as dt

import pytest

from bd import pace

AVERY, BLAIR, CASEY, DEVON, EMERY, FRANKIE, GALE = 1, 2, 3, 4, 5, 6, 7


# ── the fixture seed's week, worked by hand ─────────────────────────────────────────────────────
def test_averys_week_on_the_fixture_seed(bd_seeded, bd_as_user):
    """Avery's Friday batch 201 holds 301 (maintenance, Hal 30, open), 302 (follow-up, Dana 21,
    open) and 303 (new, Priya 25, done 18:00 UTC = 12:00 CST on Nov 3)."""
    r = bd_as_user(AVERY).get("/api/bd/week")
    assert r.status_code == 200, r.text
    w = r.json()["week"]
    assert (w["week_start"], w["week_end"]) == ("2026-11-02", "2026-11-08")
    assert w["owner"] == {"id": AVERY, "name": "Avery Quill"}
    # generated 21:00 UTC on Fri Oct 30, which is 16:00 CDT
    assert w["batch"] == {"id": 201, "kind": "friday", "owner": {"id": AVERY, "name": "Avery Quill"},
                          "week_start": "2026-11-02", "generated_at": "2026-10-30T16:00:00-05:00"}
    assert w["batches"] == [w["batch"]]
    assert [(t["id"], t["kind"], t["status"], t["contact"]["id"]) for t in w["tasks"]] == [
        (301, "maintenance", "open", 30), (302, "followup", "open", 21), (303, "new", "done", 25)]
    assert w["tasks"][2]["done_at"] == "2026-11-03T12:00:00-06:00"
    # "N of 10" is every row of the live Friday batch, maintenance included (#859): 303 done of 301,
    # 302, 303. Due now: 301, which is one of the 10.
    assert (w["done_count"], w["total"], w["due_count"]) == (1, 3, 1)
    assert [(r["id"], r["section"]) for r in w["rows"]] == [(301, "ten"), (302, "ten"), (303, "ten")]
    # Pace (#1013): the companies Avery marked Done this year: 303 (Cedar Creek, Nov 3) = 1; her 4 touches
    # never count. No date on Avery: from January 1 the goal is 520, and Nov 4 is day 308 of 365:
    # required = round(10 x 520 x 308 / 365) / 10 = 438.8; 1 / 520 = 0%; 1 - 438.8 -> -438; behind.
    assert w["pace"] == {"year": 2026, "as_of": "2026-11-04", "start": "2026-01-01", "annual_target": 520,
                         "required_to_date": 438.8, "completed": 1, "done_before_crm": 0, "target_total": 520,
                         "pct": 0, "delta": -438,
                         "state": "behind", "label": "2026 BD Pace: 0% — 438 companies behind pace"}
    # This week (Nov 2-4) Avery's contacts had a voicemail (102) and a no-answer call (104): no
    # meeting and no touch.
    assert w["weekly_meetings"] == {"count": 0, "goal": 5}
    assert w["touches_this_week"] == 0


def test_blairs_week_on_the_fixture_seed(bd_seeded, bd_as_user):
    """Blair's batch 202: 304 (new, Rory 22, open) and 305 (follow-up, Sam 28, snoozed to Nov 10)."""
    w = bd_as_user(BLAIR).get("/api/bd/week").json()["week"]
    assert w["owner"] == {"id": BLAIR, "name": "Blair Fenn"}
    assert [(t["id"], t["status"], t["snoozed_until"]) for t in w["tasks"]] == [
        (304, "open", None), (305, "snoozed", "2026-11-10")]
    assert (w["done_count"], w["total"], w["due_count"]) == (0, 2, 0)


@pytest.mark.parametrize("who, query, owner", [
    (AVERY, "", AVERY), (AVERY, "?owner=1", AVERY),
    (DEVON, "", AVERY),                 # a manager: the first active salesperson
    (DEVON, "?owner=2", BLAIR), (EMERY, "", AVERY), (FRANKIE, "?owner=2", BLAIR),
    (DEVON, "?owner=7", GALE),          # a turned-off salesperson's week can still be read by id
])
def test_who_sees_which_week_on_the_fixture_seed(bd_seeded, bd_as_user, who, query, owner):
    r = bd_as_user(who).get("/api/bd/week" + query)
    assert r.status_code == 200, r.text
    assert r.json()["week"]["owner"]["id"] == owner


@pytest.mark.parametrize("who, query, status, message", [
    (AVERY, "?owner=2", 403, "You can see only your own week."),
    (CASEY, "", 403, "The weekly list is the salesperson's."),
    (DEVON, "?owner=3", 404, "Casey Moret has no weekly list. Only salespeople do."),
    (EMERY, "?owner=999", 404, "That user does not exist."),
    (AVERY, "?week_start=2026-11-03", 400, "week_start must be a Monday."),
])
def test_week_refusals_on_the_fixture_seed(bd_seeded, bd_as_user, who, query, status, message):
    r = bd_as_user(who).get("/api/bd/week" + query)
    assert (r.status_code, r.json()["message"]) == (status, message)


def test_the_task_buttons_on_the_fixture_seed(bd_seeded, bd_as_user, monkeypatch):
    monkeypatch.setenv("BD_NOW", "2026-11-04T10:15:00-06:00")
    avery = bd_as_user(AVERY)
    r = avery.post("/api/bd/tasks/302/done", json={})
    assert r.json() == {"ok": True, "task": {"id": 302, "batch_id": 201, "status": "done",
                                             "done_at": "2026-11-04T10:15:00-06:00", "done_by_name": "Avery Quill"},
                        "done_count": 2, "total": 3}
    # 301 is Hal's maintenance task; Hal was followed up on Aug 20 (due again Dec 18), so the task
    # is stale and comes off like any other.
    r = avery.post("/api/bd/tasks/301/snooze", json={"return_week": "1_week"})
    assert r.json() == {"ok": True, "task": {"id": 301, "status": "snoozed", "snoozed_until": "2026-11-09",
                                             "custom_cadence": True},
                        "return_week": "2026-11-09", "done_count": 2, "total": 3}
    r = avery.post("/api/bd/tasks/303/reopen", json={})
    assert r.json() == {"ok": True, "task": {"id": 303, "status": "open", "done_at": None, "snoozed_until": None,
                                             "done_by_name": None, "custom_cadence": False}}
    # Blair's task is not Avery's.
    r = avery.post("/api/bd/tasks/304/done", json={})
    assert (r.status_code, r.json()["message"]) == (403, "That task is on someone else's list.")
    w = avery.get("/api/bd/week").json()["week"]
    assert [(t["id"], t["status"]) for t in w["tasks"]] == [(301, "snoozed"), (302, "done"), (303, "open")]
    assert (w["done_count"], w["total"], w["due_count"]) == (1, 3, 0)


def test_not_right_person_on_the_fixture_seed(bd_seeded, bd_as_user, bd_db, monkeypatch):
    monkeypatch.setenv("BD_NOW", "2026-11-04T10:20:00-06:00")
    r = bd_as_user(CASEY).post("/api/bd/tasks/304/not-right-person", json={"note": " Rory left the company. "})
    assert r.status_code == 200, r.text
    # Rory was the only one at his company on Blair's list: nobody is left to call, and the row stays
    # open all the same (#1011): only Done takes it off.
    assert r.json() == {"ok": True, "task": {"id": 304, "status": "open", "done_at": None},
                        "contact": {"id": 22, "confirmed": False, "notes": "Rory left the company."},
                        "nobody_left": True}
    ev = bd_db.execute("select kind, actor_id, contact_id, detail from bd.events").fetchall()
    assert ev == [{"kind": "unconfirmed", "actor_id": CASEY, "contact_id": 22, "detail": "Rory left the company."}]


def test_a_manual_run_builds_averys_next_week_from_the_fixture_seed(bd_seeded, bd_as_user, bd_db):
    """Next week's list for Avery, built on Wed Nov 4 (scores worked by hand, priority.py's table):
      * Nora (31), maintenance, never followed up: due, so pinned first. Never contacted +40, not
        confirmed +8 = 48.
      * Lena (27): never contacted +40, key account +20, not confirmed +8 = 68 (new).
      * Marisa (23): last live talk Jun 15, 142 days ago; 30 x 142 / 91.25 rounds to 47, capped at
        40; importance 2 +10; not confirmed +8 = 58 (follow-up).
      * Left out: Dana (21, voicemail Nov 2) and Priya (25, no answer Nov 3) were tried in the last 3
        days; Hal (30, maintenance) was followed up on Aug 20, so not due until Dec 18.
    But this week's open rows carry first (#1012): 301 (Hal) and 302 (Dana) go to the top as they are,
    whatever the 3-day rest and the due check say, and hold their companies, so Nora (at Hal's Kaw
    Valley) is not picked. 303 stays done. The list: Hal, Dana (carried), Lena, Marisa."""
    r = bd_as_user(EMERY).post("/api/bd/admin/weekly/run", json={"owner": AVERY})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["tasks_created"] == 4
    batch = body["batches"][0]
    assert (batch["kind"], batch["week_start"], batch["owner"]) == ("friday", "2026-11-09",
                                                                    {"id": AVERY, "name": "Avery Quill"})
    w = bd_as_user(AVERY).get("/api/bd/week?week_start=2026-11-09").json()["week"]
    assert [(t["contact"]["id"], t["kind"], t["score"]) for t in w["tasks"]] == [
        (30, "maintenance", 0), (21, "followup", 82), (27, "new", 68), (23, "followup", 58)]
    assert w["tasks"][0]["reasons"] == ["Maintenance follow-up is due"]       # kept, not re-scored
    assert [r["carried_from_week"] for r in w["rows"]] == ["2026-11-02", "2026-11-02", None, None]
    assert (w["done_count"], w["total"], w["due_count"]) == (0, 4, 1)
    rows = {t["id"]: (t["status"], str(t["snoozed_until"]))
            for t in bd_db.execute("select id, status, snoozed_until from bd.tasks where batch_id = 201")}
    assert rows == {301: ("carried", "None"), 302: ("carried", "None"), 303: ("done", "None")}
    # Once a week: a second run is refused.
    r = bd_as_user(EMERY).post("/api/bd/admin/weekly/run", json={"owner": AVERY})
    assert (r.status_code, r.json()["message"]) == (409, "A Friday batch already exists for Avery Quill that week.")


def test_a_forced_run_keeps_the_maintenance_row_inside_the_10(bd_seeded, bd_as_user, bd_db):
    """An admin's forced re-run is a hand-made rebuild of the week: it must count like the Friday
    batch (#859). Nora (31) is due maintenance on both builds, so her row holds the replaced batch's
    task (snoozed by the re-run) and the live batch's task. The row is in the 10 because one of its
    tasks is on the live batch, so the headline, the buttons' answer and friday_counts all say 3."""
    from bd.routers.week import friday_counts

    # This week finished, so nothing carries (#1012) and Nora is picked on both builds.
    bd_db.execute("update bd.tasks set status = 'done', done_at = bd_now() where id in (301, 302)")
    first = bd_as_user(EMERY).post("/api/bd/admin/weekly/run", json={"owner": AVERY}).json()["batches"][0]
    r = bd_as_user(EMERY).post("/api/bd/admin/weekly/run", json={"owner": AVERY, "force": True})
    assert r.status_code == 200, r.text
    live = r.json()["batches"][0]
    w = bd_as_user(AVERY).get("/api/bd/week?week_start=2026-11-09").json()["week"]
    live_tasks = [t["id"] for t in w["tasks"] if t["batch_id"] == live["id"]]
    first_nora = [t["id"] for t in w["tasks"] if t["batch_id"] == first["id"] and t["contact"]["id"] == 31]
    assert len(live_tasks) == 3 and len(first_nora) == 1
    nora_ids = {t["id"] for t in w["tasks"] if t["contact"]["id"] == 31}
    nora = [x for x in w["rows"] if x["kind"] == "maintenance"]
    assert [(x["section"], x["status"], sorted(x["task_ids"])) for x in nora] == [
        ("ten", "open", sorted(first_nora + [t for t in live_tasks if t in nora_ids]))]
    assert [x["kind"] for x in w["rows"] if x["section"] == "ten"] == ["maintenance", "new", "followup"]
    assert (w["done_count"], w["total"], w["due_count"]) == (0, 3, 1)
    assert friday_counts(bd_db, AVERY, dt.date(2026, 11, 9)) == {"done_count": 0, "total": 3}
    bd_task = next(t for t in live_tasks if t not in nora_ids)
    r = bd_as_user(AVERY).post("/api/bd/tasks/%d/done" % bd_task, json={})
    assert r.status_code == 200 and (r.json()["done_count"], r.json()["total"]) == (1, 3)
    w = bd_as_user(AVERY).get("/api/bd/week?week_start=2026-11-09").json()["week"]
    assert (w["done_count"], w["total"]) == (1, 3)


# ── helpers for hand-built data ──────────────────────────────────────────────────────────────
def mk_user(db, name, role, active=True):
    email = "%s@example.com" % name.lower().replace(" ", ".")
    return db.execute("insert into bd.users (email, name, role, active) values (%s, %s, %s, %s) returning *",
                      (email, name, role, active)).fetchone()


_n = [0]


def mk_contact(db, owner_id, name=None, category="bd", frequency=None, lead_source="Current Account",
               notes=None, archived=False, confirmed=True):
    _n[0] += 1
    k = _n[0]
    # Each person has a company of their own; `archived` archives it (#1017: an archive is the company's).
    co = db.execute("insert into bd.companies (name, normalized_name, archived_at)"
                    " values (%s, %s, case when %s then bd.bd_now() end) returning id",
                    ("Test Company %d" % k, "test company %d" % k, archived)).fetchone()
    return db.execute(
        "insert into bd.contacts (company_id, name, phone, email, category, frequency_per_year, owner_id,"
        " lead_source, notes, confirmed)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id",
        (co["id"], name or "Person %d" % k, "816-555-01%02d" % (k % 100), "person%d@example.com" % k,
         category, frequency, owner_id, lead_source, notes or "", confirmed)).fetchone()["id"]


def mk_batch(db, owner_id, week_start="2026-11-02", kind="friday"):
    return db.execute("insert into bd.task_batches (owner_id, week_start, kind, generated_at)"
                      " values (%s, %s, %s, '2026-10-30T16:00:00-05:00') returning id",
                      (owner_id, week_start, kind)).fetchone()["id"]


def mk_task(db, batch_id, contact_id, status="open", kind="followup", done_at=None, snoozed_until=None):
    return db.execute(
        "insert into bd.tasks (batch_id, contact_id, kind, reason, reasons, score, status, done_at, snoozed_until)"
        " values (%s, %s, %s, 'Key account.', array['Key account'], 50, %s, %s, %s) returning id",
        (batch_id, contact_id, kind, status, done_at, snoozed_until)).fetchone()["id"]


def mk_interaction(db, contact_id, kind, at, outcome=None):
    return db.execute(
        "insert into bd.interactions (contact_id, kind, outcome, occurred_at, summary)"
        " values (%s, %s, %s, %s, 'Test.') returning id", (contact_id, kind, outcome, at)).fetchone()["id"]


@pytest.fixture
def team(bd_db, bd_today):
    """Two salespeople (Sam, Sue), an assistant, a manager, an admin; today Wed 2026-11-04."""
    bd_today("2026-11-04")
    return {
        "sam": mk_user(bd_db, "Sam Seller", "salesperson"),
        "sue": mk_user(bd_db, "Sue Seller", "salesperson"),
        "amy": mk_user(bd_db, "Amy Assist", "assistant"),
        "max": mk_user(bd_db, "Max Manager", "manager"),
        "ada": mk_user(bd_db, "Ada Admin", "admin"),
    }


def as_(bd_as_user, row):
    return bd_as_user(row["email"])


# ── GET /api/bd/week ─────────────────────────────────────────────────────────────────────────
def test_no_token_is_401(bd_client):
    for method, path in (("GET", "/api/bd/week"), ("POST", "/api/bd/tasks/1/done"),
                         ("POST", "/api/bd/tasks/1/snooze"), ("POST", "/api/bd/tasks/1/reopen"),
                         ("POST", "/api/bd/tasks/1/not-right-person"), ("POST", "/api/bd/week/ten-more"),
                         ("POST", "/api/bd/admin/weekly/run")):
        r = bd_client.request(method, path)
        assert r.status_code == 401, (method, path, r.text)


def test_before_the_first_batch_the_week_is_empty(team, bd_as_user, bd_db):
    mk_contact(bd_db, team["sam"]["id"])
    r = as_(bd_as_user, team["sam"]).get("/api/bd/week")
    assert r.status_code == 200, r.text
    week = r.json()["week"]
    assert week["batch"] is None and week["batches"] == [] and week["tasks"] == []
    assert week["done_count"] == 0 and week["total"] == 0
    assert week["week_start"] == "2026-11-02" and week["week_end"] == "2026-11-08"
    assert week["owner"] == {"id": team["sam"]["id"], "name": "Sam Seller"}
    assert week["weekly_meetings"] == {"count": 0, "goal": 5}
    assert week["touches_this_week"] == 0
    assert week["due_count"] == 0
    assert week["rows"] == []
    assert week["calls_to_check"] == []
    assert set(week) == {"week_start", "week_end", "owner", "batch", "batches", "tasks", "rows", "done_count",
                         "total", "due_count", "pace", "weekly_meetings", "touches_this_week", "calls_to_check"}


def test_the_week_follows_central_time(team, bd_as_user, bd_today):
    # Sunday 2026-11-08 is still last week until Monday in Central.
    bd_today("2026-11-08")
    w = as_(bd_as_user, team["sam"]).get("/api/bd/week").json()["week"]
    assert (w["week_start"], w["week_end"]) == ("2026-11-02", "2026-11-08")
    bd_today("2026-11-09")
    w = as_(bd_as_user, team["sam"]).get("/api/bd/week").json()["week"]
    assert (w["week_start"], w["week_end"]) == ("2026-11-09", "2026-11-15")
    assert w["pace"]["as_of"] == "2026-11-09"


def test_friday_counts_only_and_ten_more_batches_follow(team, bd_as_user, bd_db):
    db = bd_db
    sam = team["sam"]["id"]
    fri = mk_batch(db, sam)
    c = [mk_contact(db, sam) for _ in range(5)]
    t1 = mk_task(db, fri, c[0], "done", done_at="2026-11-02T09:30:00-06:00")
    t2 = mk_task(db, fri, c[1], "snoozed", snoozed_until="2026-11-09")
    t3 = mk_task(db, fri, c[2])
    more = db.execute("insert into bd.task_batches (owner_id, week_start, kind, generated_at)"
                      " values (%s, '2026-11-02', 'ten_more', '2026-11-04T10:00:00-06:00') returning id",
                      (sam,)).fetchone()["id"]
    t4 = mk_task(db, more, c[3], "done", done_at="2026-11-04T10:30:00-06:00")
    t5 = mk_task(db, more, c[4])
    # Another week and another owner never show up.
    mk_task(db, mk_batch(db, sam, "2026-10-26"), c[0], "done")
    mk_task(db, mk_batch(db, team["sue"]["id"]), mk_contact(db, team["sue"]["id"]))

    w = as_(bd_as_user, team["sam"]).get("/api/bd/week").json()["week"]
    assert [b["id"] for b in w["batches"]] == [fri, more]
    assert w["batch"]["id"] == more and w["batch"]["kind"] == "ten_more"
    assert w["batch"]["generated_at"] == "2026-11-04T10:00:00-06:00"
    assert w["batches"][0]["generated_at"] == "2026-10-30T16:00:00-05:00"
    assert [t["id"] for t in w["tasks"]] == [t1, t2, t3, t4, t5]
    # "N of 10" is the Friday batch only: 1 done of 3 (a snoozed task stays in the total).
    assert (w["done_count"], w["total"]) == (1, 3)
    task = w["tasks"][0]
    assert set(task) == {"id", "batch_id", "contact", "kind", "reason", "reasons", "score", "status",
                         "done_at", "done_by_name", "snoozed_until", "carried_from_week", "closed_by_archive",
                         "custom_cadence"}
    assert task["reasons"] == ["Key account"] and task["score"] == 50 and task["kind"] == "followup"
    assert set(task["contact"]) == {"id", "name", "title", "company", "phone", "phone_e164", "email",
                                    "category", "confirmed", "lead_source", "last_live_at", "cadence_status",
                                    "primary", "unconfirmed_email", "unconfirmed_phone",
                                    "results_waiting_email", "results_waiting_phone"}
    assert w["tasks"][1]["snoozed_until"] == "2026-11-09"

    # Done on a ten_more task: the headline does not move.
    r = as_(bd_as_user, team["sam"]).post("/api/bd/tasks/%d/done" % t5, json={})
    assert r.status_code == 200 and (r.json()["done_count"], r.json()["total"]) == (1, 3)
    r = as_(bd_as_user, team["sam"]).post("/api/bd/tasks/%d/done" % t3, json={})
    assert (r.json()["done_count"], r.json()["total"]) == (2, 3)


# ── maintenance tasks: the counts and due_count ─────────────────────────────────────────────
def _maintenance_week(db, team, week_start="2026-11-02"):
    """Sam's week: a live Friday batch of two maintenance tasks (one open, one done) and three BD
    tasks (done, snoozed, open), plus a ten_more batch with one open maintenance task and one open BD
    task. Returns the ids."""
    sam = team["sam"]["id"]
    fri = mk_batch(db, sam, week_start)
    more = db.execute("insert into bd.task_batches (owner_id, week_start, kind, generated_at)"
                      " values (%s, %s, 'ten_more', '2026-11-04T10:00:00-06:00') returning id",
                      (sam, week_start)).fetchone()["id"]

    def m():
        return mk_contact(db, sam, category="maintenance", frequency=3)

    ids = {
        "m_open": mk_task(db, fri, m(), "open", kind="maintenance"),
        "m_done": mk_task(db, fri, m(), "done", kind="maintenance", done_at="2026-11-03T09:00:00-06:00"),
        "bd_done": mk_task(db, fri, mk_contact(db, sam), "done", done_at="2026-11-03T09:30:00-06:00"),
        "bd_snoozed": mk_task(db, fri, mk_contact(db, sam), "snoozed", snoozed_until="2026-11-09"),
        "bd_open": mk_task(db, fri, mk_contact(db, sam), "open"),
        "more_m_open": mk_task(db, more, m(), "open", kind="maintenance"),
        "more_bd_open": mk_task(db, more, mk_contact(db, sam), "open"),
    }
    ids["fri"], ids["more"] = fri, more
    return ids


def _contact_of(db, task_id):
    return db.execute("select contact_id from bd.tasks where id = %s", (task_id,)).fetchone()["contact_id"]


def test_counts_take_in_the_maintenance_rows_of_the_10(team, bd_as_user, bd_db):
    """done_count and total are every row of the live Friday batch, maintenance included (#859: the
    week is at most 10 rows, maintenance inside them); the buttons answer with the same numbers. A
    maintenance follow-up on a list of its own (built directly: a company move made one before
    2026-12-02, #859) is under "Due now", outside the 10, and so is a Give me another row."""
    from bd.routers.week import friday_counts

    ids = _maintenance_week(bd_db, team)
    sam = as_(bd_as_user, team["sam"])
    w = sam.get("/api/bd/week").json()["week"]
    assert (w["done_count"], w["total"]) == (2, 5)                      # m_done and bd_done of 5
    assert [(r["id"], r["section"], r["kind"]) for r in w["rows"]] == [
        (ids["m_open"], "ten", "maintenance"), (ids["m_done"], "ten", "maintenance"),
        (ids["bd_done"], "ten", "followup"), (ids["bd_snoozed"], "ten", "followup"),
        (ids["bd_open"], "ten", "followup"), (ids["more_m_open"], "due", "maintenance"),
        (ids["more_bd_open"], "more", "followup")]
    r = sam.post("/api/bd/tasks/%d/done" % ids["bd_open"], json={})
    assert r.status_code == 200 and (r.json()["done_count"], r.json()["total"]) == (3, 5)
    r = sam.post("/api/bd/tasks/%d/snooze" % ids["more_bd_open"], json={"return_week": "1_week"})
    assert (r.json()["done_count"], r.json()["total"]) == (3, 5)        # a ten_more task: same
    r = sam.post("/api/bd/tasks/%d/reopen" % ids["bd_open"], json={})
    assert r.status_code == 200
    assert friday_counts(bd_db, team["sam"]["id"], dt.date(2026, 11, 2)) == {"done_count": 2, "total": 5}
    # Only a maintenance task on the live Friday batch, done: 1 of 1.
    sue = team["sue"]["id"]
    fri = mk_batch(bd_db, sue)
    mk_task(bd_db, fri, mk_contact(bd_db, sue, category="maintenance", frequency=3), "done", kind="maintenance")
    w = as_(bd_as_user, team["sue"]).get("/api/bd/week").json()["week"]
    assert (w["done_count"], w["total"], w["due_count"]) == (1, 1, 0)
    assert len(w["tasks"]) == 1


def test_due_count(team, bd_as_user, bd_db):
    """due_count = open maintenance rows on the week's lists, in the 10 or not; done, snoozed, another
    week and another owner do not count."""
    db = bd_db
    ids = _maintenance_week(db, team)
    sam = as_(bd_as_user, team["sam"])
    assert sam.get("/api/bd/week").json()["week"]["due_count"] == 2        # m_open + more_m_open
    mk_task(db, mk_batch(db, team["sam"]["id"], "2026-10-26"),
            mk_contact(db, team["sam"]["id"], category="maintenance", frequency=3), "open", kind="maintenance")
    mk_task(db, mk_batch(db, team["sue"]["id"]), mk_contact(db, team["sue"]["id"], category="maintenance",
                                                            frequency=3), "open", kind="maintenance")
    assert sam.get("/api/bd/week").json()["week"]["due_count"] == 2
    assert sam.get("/api/bd/week?week_start=2026-10-26").json()["week"]["due_count"] == 1
    assert as_(bd_as_user, team["sue"]).get("/api/bd/week").json()["week"]["due_count"] == 1
    # A manager sees the same number; a week with no list says 0.
    assert as_(bd_as_user, team["max"]).get(
        "/api/bd/week?owner=%d" % team["sam"]["id"]).json()["week"]["due_count"] == 2
    assert sam.get("/api/bd/week?week_start=2026-11-09").json()["week"]["due_count"] == 0
    # Neither "Not the right person" nor a logged email takes one off (#1011): only Done and "Not this
    # week" do.
    r = sam.post("/api/bd/tasks/%d/not-right-person" % ids["m_open"], json={})
    assert r.status_code == 200 and r.json()["nobody_left"] is True and r.json()["task"]["status"] == "open"
    cid = _contact_of(db, ids["more_m_open"])
    for body in ({"kind": "note", "summary": "Thinking."}, {"kind": "email", "summary": "Sent the update."}):
        r = sam.post("/api/bd/contacts/%d/interactions" % cid, json=body)
        assert r.status_code == 200 and r.json()["task"] is None
    w = sam.get("/api/bd/week").json()["week"]
    assert w["due_count"] == 2 and (w["done_count"], w["total"]) == (2, 5)
    assert sam.post("/api/bd/tasks/%d/done" % ids["m_open"], json={}).status_code == 200
    assert sam.post("/api/bd/tasks/%d/snooze" % ids["more_m_open"], json={"return_week": "1_week"}).status_code == 200
    w = sam.get("/api/bd/week").json()["week"]
    assert w["due_count"] == 0 and (w["done_count"], w["total"]) == (3, 5)
    # Reopen: a done maintenance task can be reopened and is due again.
    assert sam.post("/api/bd/tasks/%d/reopen" % ids["m_done"], json={}).status_code == 200
    assert sam.get("/api/bd/week").json()["week"]["due_count"] == 1


def _due(db, task_id):
    return db.execute("select cs.maintenance_due from bd.contacts_summary cs where cs.id = %s",
                      (_contact_of(db, task_id),)).fetchone()["maintenance_due"]


@pytest.mark.parametrize("who", ["sam", "ada"])
def test_done_snooze_and_undo_work_on_a_maintenance_row_whose_person_is_still_due(team, bd_as_user, bd_db,
                                                                                   monkeypatch, who):
    """#1011 (A1): the 409 is gone. Done, "Not this week" and Undo (reopen) work on a maintenance row whose
    person is still due, for the salesperson on the list and for a BD admin. Done logs nothing, so the
    person stays due (contacts_summary.maintenance_due) and comes up again in a later Weekly 10."""
    monkeypatch.setenv("BD_NOW", "2026-11-04T10:15:00-06:00")
    db = bd_db
    ids = _maintenance_week(db, team)
    me = as_(bd_as_user, team[who])
    assert _due(db, ids["m_open"]) is True
    r = me.post("/api/bd/tasks/%d/done" % ids["m_open"], json={})
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "task": {"id": ids["m_open"], "batch_id": ids["fri"], "status": "done",
                                             "done_at": "2026-11-04T10:15:00-06:00",
                                             "done_by_name": team[who]["name"]},
                        "done_count": 3, "total": 5}
    assert _due(db, ids["m_open"]) is True                       # Done logged nothing
    w = me.get("/api/bd/week?owner=%d" % team["sam"]["id"]).json()["week"]
    assert w["due_count"] == 1                                   # more_m_open is still open
    row = next(x for x in w["rows"] if x["id"] == ids["m_open"])
    assert (row["status"], row["kind"], row["done_by_name"]) == ("done", "maintenance", team[who]["name"])
    assert db.execute("select count(*) as n from bd.interactions").fetchone()["n"] == 0
    # Undo through reopen: open again, who pressed Done forgotten, still due.
    r = me.post("/api/bd/tasks/%d/reopen" % ids["m_open"], json={})
    assert r.status_code == 200 and r.json()["task"]["status"] == "open"
    t = db.execute("select status, done_at, done_by from bd.tasks where id = %s", (ids["m_open"],)).fetchone()
    assert t == {"status": "open", "done_at": None, "done_by": None}
    assert _due(db, ids["m_open"]) is True
    # "Not this week" on the other list's due row, and its Undo.
    r = me.post("/api/bd/tasks/%d/snooze" % ids["more_m_open"], json={"return_week": "1_week"})
    assert r.status_code == 200 and r.json()["task"]["status"] == "snoozed"
    assert (r.json()["done_count"], r.json()["total"]) == (2, 5)
    assert _due(db, ids["more_m_open"]) is True
    assert me.post("/api/bd/tasks/%d/reopen" % ids["more_m_open"], json={}).status_code == 200
    assert me.get("/api/bd/week?owner=%d" % team["sam"]["id"]).json()["week"]["due_count"] == 2


def test_the_maintenance_rows_buttons_keep_their_other_refusals(team, bd_as_user, bd_db):
    """Only the 409 for a due row went: the role, the list and the state still refuse, in that order,
    and change nothing."""
    db = bd_db
    ids = _maintenance_week(db, team)
    before = db.execute("select id, status, done_at, done_by, snoozed_until, snooze_reason from bd.tasks"
                        " order by id").fetchall()
    for action in ("snooze", "done"):
        for who in ("amy", "max"):
            r = as_(bd_as_user, team[who]).post("/api/bd/tasks/%d/%s" % (ids["m_open"], action), json={})
            assert r.status_code == 403 and r.json()["message"] == "Your role can't do that."
        r = as_(bd_as_user, team["sue"]).post("/api/bd/tasks/%d/%s" % (ids["m_open"], action), json={})
        assert r.status_code == 403 and r.json()["message"] == "That task is on someone else's list."
    sam = as_(bd_as_user, team["sam"])
    r = sam.post("/api/bd/tasks/%d/done" % ids["m_done"], json={})
    assert (r.status_code, r.json()["message"]) == (409, "That task is already done.")
    r = sam.post("/api/bd/tasks/%d/snooze" % ids["m_done"], json={"return_week": "1_week"})
    assert (r.status_code, r.json()["message"]) == (409, "Only an open task can be skipped.")
    r = sam.post("/api/bd/tasks/%d/reopen" % ids["m_open"], json={})
    assert (r.status_code, r.json()["message"]) == (409, "That task is already open.")
    after = db.execute("select id, status, done_at, done_by, snoozed_until, snooze_reason from bd.tasks"
                       " order by id").fetchall()
    assert after == before


def test_the_stays_sentence_is_gone():
    from bd.routers import week
    assert not hasattr(week, "MAINTENANCE_STAYS") and not hasattr(week, "_refuse_if_pinned")


def test_changing_the_owner_keeps_the_pin_on_one_list(team, bd_as_user, bd_db):
    """A contact with an open maintenance task changes hands. The old owner's task is snoozed; the
    new owner's Give me another never adds it (#859), and her next week's build does, so one list
    shows it and one task is open."""
    db = bd_db
    ids = _maintenance_week(db, team)
    sam, sue, ada = (as_(bd_as_user, team[k]) for k in ("sam", "sue", "ada"))
    cid = _contact_of(db, ids["m_open"])
    r = ada.patch("/api/bd/contacts/%d" % cid, json={"owner_id": team["sue"]["id"]})
    assert r.status_code == 200, r.text
    t = db.execute("select status, snoozed_until from bd.tasks where id = %s", (ids["m_open"],)).fetchone()
    assert (t["status"], str(t["snoozed_until"])) == ("snoozed", "2026-11-09")
    assert db.execute("select status from bd.tasks where id = %s", (ids["more_m_open"],)).fetchone()["status"] == "open"
    assert sam.get("/api/bd/week").json()["week"]["due_count"] == 1
    r = sue.post("/api/bd/week/ten-more", json={})
    assert r.status_code == 409, r.text
    assert sue.get("/api/bd/week").json()["week"]["due_count"] == 0
    r = ada.post("/api/bd/admin/weekly/run", json={"owner": team["sue"]["id"]})
    assert r.status_code == 200, r.text
    w = sue.get("/api/bd/week?week_start=2026-11-09").json()["week"]
    assert w["due_count"] == 1 and w["tasks"][0]["kind"] == "maintenance" and w["tasks"][0]["contact"]["id"] == cid
    assert w["rows"][0]["section"] == "ten"
    assert db.execute("select count(*) as n from bd.tasks where contact_id = %s and kind = 'maintenance'"
                      " and status = 'open'", (cid,)).fetchone()["n"] == 1
    assert ada.patch("/api/bd/contacts/%d" % cid, json={"owner_id": team["sue"]["id"]}).status_code == 200
    assert sue.get("/api/bd/week?week_start=2026-11-09").json()["week"]["due_count"] == 1


def test_who_may_see_which_week(team, bd_as_user, bd_db):
    sam, sue = team["sam"], team["sue"]
    mk_batch(bd_db, sue["id"])
    assert as_(bd_as_user, sam).get("/api/bd/week").json()["week"]["owner"]["id"] == sam["id"]
    assert as_(bd_as_user, sam).get("/api/bd/week?owner=%d" % sam["id"]).status_code == 200
    r = as_(bd_as_user, sam).get("/api/bd/week?owner=%d" % sue["id"])
    assert r.status_code == 403 and r.json() == {"ok": False, "error": "forbidden",
                                                 "message": "You can see only your own week."}
    for who in ("max", "ada"):
        c = as_(bd_as_user, team[who])
        assert c.get("/api/bd/week").json()["week"]["owner"]["id"] == sam["id"]
        w = c.get("/api/bd/week?owner=%d" % sue["id"]).json()["week"]
        assert w["owner"] == {"id": sue["id"], "name": "Sue Seller"} and w["batch"]["kind"] == "friday"
    r = as_(bd_as_user, team["amy"]).get("/api/bd/week")
    assert r.status_code == 403 and r.json() == {"ok": False, "error": "forbidden",
                                                 "message": "The weekly list is the salesperson's."}


def test_the_default_owner_skips_an_inactive_salesperson(team, bd_as_user, bd_db):
    bd_db.execute("update bd.users set active = false where id = %s", (team["sam"]["id"],))
    w = as_(bd_as_user, team["max"]).get("/api/bd/week").json()["week"]
    assert w["owner"]["id"] == team["sue"]["id"]
    w = as_(bd_as_user, team["max"]).get("/api/bd/week?owner=%d" % team["sam"]["id"]).json()["week"]
    assert w["owner"]["id"] == team["sam"]["id"]


@pytest.mark.parametrize("owner", ["999999", "abc", "-1", "99999999999999999999999"])
def test_an_unknown_owner_is_404(team, bd_as_user, owner):
    r = as_(bd_as_user, team["max"]).get("/api/bd/week", params={"owner": owner})
    assert r.status_code == 404 and r.json() == {"ok": False, "error": "not_found",
                                                 "message": "That user does not exist."}


@pytest.mark.parametrize("who", ["amy", "max", "ada"])
def test_an_owner_who_is_not_a_salesperson_is_404(team, bd_as_user, who):
    r = as_(bd_as_user, team["ada"]).get("/api/bd/week?owner=%d" % team[who]["id"])
    assert r.status_code == 404
    assert r.json()["message"] == "%s has no weekly list. Only salespeople do." % team[who]["name"]


@pytest.mark.parametrize("value", ["2026-11-03", "2026-11-08", "nope", "2026-13-02", "2026-11-2",
                                   "2026-11-02T00:00:00"])
def test_week_start_must_be_a_monday(team, bd_as_user, value):
    r = as_(bd_as_user, team["sam"]).get("/api/bd/week", params={"week_start": value})
    assert r.status_code == 400
    assert r.json() == {"ok": False, "error": "bad_request", "message": "week_start must be a Monday.",
                        "fields": {"week_start": "Pick a Monday."}}


def test_an_earlier_week_shows_that_weeks_batch(team, bd_as_user, bd_db):
    sam = team["sam"]["id"]
    old = mk_batch(bd_db, sam, "2026-10-26")
    mk_task(bd_db, old, mk_contact(bd_db, sam), "done")
    w = as_(bd_as_user, team["sam"]).get("/api/bd/week?week_start=2026-10-26").json()["week"]
    assert w["batch"]["id"] == old and (w["done_count"], w["total"]) == (1, 1)
    assert (w["week_start"], w["week_end"]) == ("2026-10-26", "2026-11-01")
    assert w["pace"]["as_of"] == "2026-11-04"


# ── pace (#1013): companies marked Done from the person's Pace counts from date ──────────────────
def pace_week(db, bd_as_user, who):
    return as_(bd_as_user, who).get("/api/bd/week").json()["week"]["pace"]


def set_start(db, who, value):
    db.execute("update bd.users set pace_start = %s where id = %s", (value, who["id"]))


def done_task(db, batch, contact, at, kind="followup"):
    """A task closed before #1011 shipped (a logged call) or by Done: status done, done_by null."""
    return mk_task(db, batch, contact, "done", kind=kind, done_at=at)


def company_of(db, contact):
    return db.execute("select company_id from bd.contacts where id = %s", (contact,)).fetchone()["company_id"]


def mk_colleague(db, contact, owner_id, category="bd"):
    """Another person at `contact`'s company, owned by `owner_id`."""
    cid = mk_contact(db, owner_id, category=category)
    db.execute("update bd.contacts set company_id = %s where id = %s", (company_of(db, contact), cid))
    return cid


def test_pace_counts_the_owners_done_rows_from_the_start_one_per_company_per_week(team, bd_as_user, bd_db, bd_today):
    """Spec #1009 P1/P2: RJ's case, read Tue Dec 15 with a Dec 7 start: the week of Dec 7 has A, B and C
    Done on the Friday list, and F plus A again on a Give me another list (A is one company that week);
    the week of Dec 14 has A Done again (another week: it counts). G, Done Dec 3, is before the start.
    Open and Not this week rows, and Sue's Done rows, never count: 5, against a goal of 35."""
    db = bd_db
    bd_today("2026-12-15")
    sam, sue = team["sam"]["id"], team["sue"]["id"]
    a, b, c, d, e, f, g = (mk_contact(db, sam) for _ in range(7))
    fri7, more7 = mk_batch(db, sam, "2026-12-07"), mk_batch(db, sam, "2026-12-07", kind="ten_more")
    done_task(db, fri7, a, "2026-12-08T10:00:00-06:00")
    done_task(db, fri7, b, "2026-12-08T11:00:00-06:00")
    done_task(db, fri7, c, "2026-12-09T09:00:00-06:00")
    mk_task(db, fri7, d)                                                   # open
    mk_task(db, fri7, e, "snoozed", snoozed_until="2026-12-14")            # Not this week
    done_task(db, more7, f, "2026-12-10T10:00:00-06:00")                   # Give me another counts
    done_task(db, more7, mk_colleague(db, a, sam), "2026-12-11T10:00:00-06:00")   # A again, same week
    done_task(db, mk_batch(db, sam, "2026-12-14"), a, "2026-12-14T10:00:00-06:00")
    done_task(db, mk_batch(db, sam, "2026-11-30"), g, "2026-12-03T10:00:00-06:00")  # before the start
    theirs = mk_batch(db, sue, "2026-12-07")
    for _ in range(3):
        done_task(db, theirs, mk_contact(db, sue), "2026-12-08T10:00:00-06:00")
    set_start(db, team["sam"], "2026-12-07")
    got = pace_week(db, bd_as_user, team["sam"])
    assert (got["start"], got["completed"], got["target_total"], got["required_to_date"]) == ("2026-12-07", 5, 35, 12.8)
    assert got["state"] == "behind" and got["annual_target"] == 520
    assert got == pace.pace_from_totals(5, "2026-12-15", "2026-12-07")
    assert set(got) == {"year", "as_of", "start", "annual_target", "required_to_date", "completed",
                        "done_before_crm", "target_total", "pct", "delta", "state", "label"}


def test_rows_closed_by_a_logged_call_before_this_shipped_count(team, bd_as_user, bd_db, bd_today):
    """Decided 11: on prod on Dec 15 RJ shows 11 done from Dec 7 (10 the week of Dec 7, 1 on Dec 14),
    not his 78 touches. Those rows were closed by logged calls: status done, nobody in done_by."""
    db = bd_db
    bd_today("2026-12-15")
    sam = team["sam"]["id"]
    fri7, fri14 = mk_batch(db, sam, "2026-12-07"), mk_batch(db, sam, "2026-12-14")
    for k in range(10):
        cid = mk_contact(db, sam)
        done_task(db, fri7, cid, "2026-12-%02dT10:00:00-06:00" % (7 + k // 2))
        mk_interaction(db, cid, "call", "2026-12-%02dT09:00:00-06:00" % (7 + k // 2), "answered")
    done_task(db, fri14, mk_contact(db, sam), "2026-12-14T10:00:00-06:00")
    for k in range(9):
        mk_task(db, fri14, mk_contact(db, sam))
    for k in range(71):                                                    # the imported meetings
        mk_interaction(db, mk_contact(db, sam), "meeting", "2026-%02d-15T10:00:00-06:00" % (k % 11 + 1))
    assert db.execute("select count(*) as n from bd.tasks where done_by is not null").fetchone()["n"] == 0
    set_start(db, team["sam"], "2026-12-07")
    got = pace_week(db, bd_as_user, team["sam"])
    assert (got["completed"], got["target_total"], got["pct"], got["delta"], got["state"]) == (11, 35, 31, -2, "behind")


def test_done_and_undo_move_the_pace_and_not_this_week_never_does(team, bd_as_user, bd_db):
    db = bd_db
    sam = team["sam"]["id"]
    fri = mk_batch(db, sam)                                                # the week of Nov 2; today Nov 4
    t1, t2 = mk_task(db, fri, mk_contact(db, sam)), mk_task(db, fri, mk_contact(db, sam))
    set_start(db, team["sam"], "2026-11-02")
    me = as_(bd_as_user, team["sam"])
    assert pace_week(db, bd_as_user, team["sam"])["completed"] == 0
    assert me.post("/api/bd/tasks/%d/done" % t1).status_code == 200
    got = pace_week(db, bd_as_user, team["sam"])
    assert got == pace.pace_from_totals(1, "2026-11-04", "2026-11-02")       # 4.3 due: 1 is behind
    assert me.post("/api/bd/tasks/%d/snooze" % t2, json={"return_week": "1_week"}).status_code == 200
    assert pace_week(db, bd_as_user, team["sam"])["completed"] == 1
    assert me.post("/api/bd/tasks/%d/reopen" % t1).status_code == 200      # Undo: it leaves the count
    assert pace_week(db, bd_as_user, team["sam"])["completed"] == 0


def test_a_row_an_archive_closed_never_counts_and_a_done_one_keeps_counting(team, bd_as_user, bd_db):
    db = bd_db
    sam = team["sam"]["id"]
    fri = mk_batch(db, sam)
    kept, closed = mk_contact(db, sam), mk_contact(db, sam)
    done_task(db, fri, kept, "2026-11-03T10:00:00-06:00")
    mk_task(db, fri, closed)
    set_start(db, team["sam"], "2026-11-02")
    me = as_(bd_as_user, team["sam"])
    for cid in (kept, closed):                       # #1017: each person's company is archived
        co = db.execute("select company_id from bd.contacts where id = %s", (cid,)).fetchone()["company_id"]
        assert me.post("/api/bd/contacts/accounts/%d/archive" % co, json={"archived": True}).status_code == 200
    assert db.execute("select status from bd.tasks where contact_id = %s", (closed,)).fetchone()["status"] == "snoozed"
    assert pace_week(db, bd_as_user, team["sam"])["completed"] == 1


def test_a_due_now_row_counts_only_once_nobody_on_it_is_open(team, bd_as_user, bd_db):
    """A maintenance company's row is open while any of its people is still open on it
    (company_facts.row_status), whichever batch of the week they are on."""
    db = bd_db
    sam = team["sam"]["id"]
    fri, more = mk_batch(db, sam), mk_batch(db, sam, kind="ten_more")
    hal = mk_contact(db, sam, category="maintenance")
    done_task(db, fri, hal, "2026-11-03T10:00:00-06:00", kind="maintenance")
    still = mk_task(db, more, mk_colleague(db, hal, sam, category="maintenance"), kind="maintenance")
    set_start(db, team["sam"], "2026-11-02")
    assert pace_week(db, bd_as_user, team["sam"])["completed"] == 0
    db.execute("update bd.tasks set status = 'done', done_at = '2026-11-04T09:00:00-06:00' where id = %s", (still,))
    assert pace_week(db, bd_as_user, team["sam"])["completed"] == 1
    # Someone else's open task at the same company that week is on THEIR list, not Sam's row.
    sue = team["sue"]["id"]
    mk_task(db, mk_batch(db, sue), mk_colleague(db, hal, sue, category="maintenance"), kind="maintenance")
    assert pace_week(db, bd_as_user, team["sam"])["completed"] == 1


def test_touches_never_move_the_pace_and_the_weeks_counts_stay(team, bd_as_user, bd_db):
    """P1: touches before or after the start do not change the pace; the week's touches and meetings
    counts are what they were."""
    db = bd_db
    sam = team["sam"]["id"]
    c = mk_contact(db, sam)
    set_start(db, team["sam"], "2026-11-02")
    before = as_(bd_as_user, team["sam"]).get("/api/bd/week").json()["week"]
    for when in ("2026-03-02T10:00:00-06:00", "2026-11-01T10:00:00-06:00"):          # before the start
        mk_interaction(db, c, "call", when, "answered")
    mk_interaction(db, c, "meeting", "2026-11-03T10:00:00-06:00")                   # after it, this week
    mk_interaction(db, c, "call", "2026-11-04T09:00:00-06:00", "answered")
    w = as_(bd_as_user, team["sam"]).get("/api/bd/week").json()["week"]
    assert w["pace"] == before["pace"] and w["pace"]["completed"] == 0
    assert w["touches_this_week"] == 2 and w["weekly_meetings"]["count"] == 1


def test_the_central_day_decides_which_done_rows_count(team, bd_as_user, bd_db, bd_today):
    db = bd_db
    bd_today("2026-12-10")
    sam = team["sam"]["id"]
    fri = mk_batch(db, sam, "2026-12-07")
    for at in ("2026-12-07T05:30:00Z",          # 11:30 PM Sun Dec 6: before the start
               "2026-12-07T06:30:00Z",          # 12:30 AM Mon Dec 7: counts
               "2026-12-11T05:30:00Z",          # 11:30 PM Thu Dec 10: today, counts
               "2026-12-11T06:30:00Z"):         # Fri Dec 11: after today
        done_task(db, fri, mk_contact(db, sam), at)
    set_start(db, team["sam"], "2026-12-07")
    got = pace_week(db, bd_as_user, team["sam"])
    assert got["completed"] == 2 and got == pace.pace_from_totals(2, "2026-12-10", "2026-12-07")


def test_no_date_counts_from_january_first_against_520(team, bd_as_user, bd_db):
    db = bd_db
    sam = team["sam"]["id"]
    done_task(db, mk_batch(db, sam, "2026-03-02"), mk_contact(db, sam), "2026-03-03T10:00:00-06:00")
    got = pace_week(db, bd_as_user, team["sam"])
    assert got["start"] == "2026-01-01" and got["annual_target"] == got["target_total"] == 520
    assert got["completed"] == 1 and got == pace.pace_from_totals(1, "2026-11-04")


def test_a_date_in_an_earlier_year_counts_from_january_first(team, bd_as_user, bd_db):
    db = bd_db
    sam = team["sam"]["id"]
    done_task(db, mk_batch(db, sam, "2025-12-08"), mk_contact(db, sam), "2025-12-09T10:00:00-06:00")
    done_task(db, mk_batch(db, sam, "2026-03-02"), mk_contact(db, sam), "2026-03-03T10:00:00-06:00")
    set_start(db, team["sam"], "2025-12-07")
    got = pace_week(db, bd_as_user, team["sam"])
    assert got["start"] == "2026-01-01" and got["completed"] == 1 and got["target_total"] == 520


def test_a_date_later_than_today_owes_nothing_and_counts_nothing_yet(team, bd_as_user, bd_db):
    db = bd_db
    sam = team["sam"]["id"]
    done_task(db, mk_batch(db, sam), mk_contact(db, sam), "2026-11-03T10:00:00-06:00")
    set_start(db, team["sam"], "2026-11-09")
    got = pace_week(db, bd_as_user, team["sam"])
    # Nov 9 to Dec 31 is 53 days: 520 x 53 / 365 = 75.5, so 75.
    assert (got["start"], got["required_to_date"], got["completed"], got["target_total"], got["state"]) == \
        ("2026-11-09", 0.0, 0, 75, "ahead")


def test_the_year_turning_puts_everyone_back_on_the_full_year(team, bd_as_user, bd_db, bd_today):
    db = bd_db
    sam = team["sam"]["id"]
    done_task(db, mk_batch(db, sam, "2026-12-28"), mk_contact(db, sam), "2026-12-30T10:00:00-06:00")
    set_start(db, team["sam"], "2026-12-07")
    bd_today("2027-01-01")
    got = pace_week(db, bd_as_user, team["sam"])
    assert got["start"] == "2027-01-01" and got["target_total"] == 520 and got["completed"] == 0


def test_each_person_counts_from_their_own_date_and_a_manager_sees_the_owners(team, bd_as_user, bd_db, bd_today):
    db = bd_db
    bd_today("2026-12-10")
    for who in ("sam", "sue"):
        uid = team[who]["id"]
        done_task(db, mk_batch(db, uid, "2026-11-30"), mk_contact(db, uid), "2026-12-02T10:00:00-06:00")
        done_task(db, mk_batch(db, uid, "2026-12-07"), mk_contact(db, uid), "2026-12-08T10:00:00-06:00")
    set_start(db, team["sam"], "2026-12-07")                  # Sue has no date: January 1
    assert pace_week(db, bd_as_user, team["sam"])["completed"] == 1
    assert pace_week(db, bd_as_user, team["sue"])["completed"] == 2
    seen = as_(bd_as_user, team["max"]).get("/api/bd/week?owner=%d" % team["sam"]["id"]).json()["week"]["pace"]
    assert seen == pace.pace_from_totals(1, "2026-12-10", "2026-12-07")
    seen = as_(bd_as_user, team["max"]).get("/api/bd/week?owner=%d" % team["sue"]["id"]).json()["week"]["pace"]
    assert seen["start"] == "2026-01-01" and seen["completed"] == 2


# ── Done before the CRM (#1014, spec #1009 P7) ────────────────────────────────────────────────
def set_before(db, who, n):
    db.execute("update bd.users set done_before_crm = %s where id = %s", (n, who["id"]))


def test_the_release_step_rj_from_nov_23_with_20_before_the_crm_shows_31_on_dec_15(team, bd_as_user, bd_db, bd_today):
    """#1014's release step: no Done rows before Dec 7, Pace counts from Nov 23, Done before the CRM 20.
    Read Dec 15: 10 rows the week of Dec 7 and 1 on Dec 14, plus 20, is 31 against 55."""
    db = bd_db
    bd_today("2026-12-15")
    sam = team["sam"]["id"]
    fri7, fri14 = mk_batch(db, sam, "2026-12-07"), mk_batch(db, sam, "2026-12-14")
    for k in range(10):
        done_task(db, fri7, mk_contact(db, sam), "2026-12-%02dT10:00:00-06:00" % (7 + k // 2))
    done_task(db, fri14, mk_contact(db, sam), "2026-12-14T10:00:00-06:00")
    set_start(db, team["sam"], "2026-11-23")
    set_before(db, team["sam"], 20)
    got = pace_week(db, bd_as_user, team["sam"])
    assert (got["completed"], got["done_before_crm"], got["target_total"], got["start"]) == (31, 20, 55, "2026-11-23")
    assert got == pace.pace_from_totals(11, "2026-12-15", "2026-11-23", 20)
    # A manager reading Sam's week sees the same.
    seen = as_(bd_as_user, team["max"]).get("/api/bd/week?owner=%d" % sam).json()["week"]["pace"]
    assert seen == got


def test_done_before_crm_0_adds_nothing(team, bd_as_user, bd_db, bd_today):
    db = bd_db
    bd_today("2026-12-15")
    sam = team["sam"]["id"]
    done_task(db, mk_batch(db, sam, "2026-12-07"), mk_contact(db, sam), "2026-12-08T10:00:00-06:00")
    set_start(db, team["sam"], "2026-12-07")
    got = pace_week(db, bd_as_user, team["sam"])
    assert (got["completed"], got["done_before_crm"]) == (1, 0)


def test_done_before_crm_stops_counting_when_the_year_moves_on(team, bd_as_user, bd_db, bd_today):
    """RJ's 20 count for 2026 and stop on Jan 1, 2027, when his pace starts the full year again (goal 520)."""
    db = bd_db
    sam = team["sam"]["id"]
    set_start(db, team["sam"], "2026-11-23")
    set_before(db, team["sam"], 20)
    bd_today("2026-12-31")
    assert pace_week(db, bd_as_user, team["sam"])["completed"] == 20
    bd_today("2027-01-01")
    got = pace_week(db, bd_as_user, team["sam"])
    assert (got["start"], got["target_total"], got["completed"], got["done_before_crm"]) == ("2027-01-01", 520, 0, 0)


def test_done_before_crm_without_a_pace_date_adds_nothing(team, bd_as_user, bd_db):
    db = bd_db
    set_before(db, team["sam"], 20)
    got = pace_week(db, bd_as_user, team["sam"])
    assert (got["start"], got["completed"], got["done_before_crm"]) == ("2026-01-01", 0, 0)


def test_each_persons_number_is_their_own(team, bd_as_user, bd_db, bd_today):
    db = bd_db
    bd_today("2026-12-10")
    for who, n in (("sam", 20), ("sue", 3)):
        set_start(db, team[who], "2026-12-07")
        set_before(db, team[who], n)
    assert pace_week(db, bd_as_user, team["sam"])["completed"] == 20
    assert pace_week(db, bd_as_user, team["sue"])["completed"] == 3


# ── the meeting box ───────────────────────────────────────────────────────────────────────
def test_the_meeting_box_and_touches_this_week(team, bd_as_user, bd_db, bd_today):
    db = bd_db
    sam = team["sam"]["id"]
    own = mk_contact(db, sam, lead_source="Current Account")
    dsbc = mk_contact(db, sam, lead_source="DSBC Sales")
    web = mk_contact(db, sam, lead_source="Website Lead")
    misc = mk_contact(db, sam, lead_source="Other/Misc")
    gone = mk_contact(db, sam, archived=True)
    other = mk_contact(db, team["sue"]["id"])
    mk_interaction(db, own, "meeting", "2026-11-02T00:10:00-06:00")          # Monday just after midnight
    mk_interaction(db, dsbc, "hosted", "2026-11-03T12:00:00-06:00")
    mk_interaction(db, web, "call", "2026-11-03T13:00:00-06:00", "meeting_set")
    mk_interaction(db, misc, "meeting", "2026-11-04T08:00:00-06:00")
    mk_interaction(db, own, "call", "2026-11-04T09:00:00-06:00", "answered")  # a touch, not a meeting
    mk_interaction(db, own, "voicemail", "2026-11-04T09:30:00-06:00", "voicemail")
    mk_interaction(db, own, "email", "2026-11-04T09:40:00-06:00")
    mk_interaction(db, own, "meeting", "2026-11-01T23:59:00-06:00")          # Sunday: last week
    mk_interaction(db, own, "meeting", "2026-11-02T05:30:00Z")               # 23:30 Sun Central: last week
    mk_interaction(db, own, "meeting", "2026-11-06T10:00:00-06:00")          # Friday: not yet
    mk_interaction(db, gone, "meeting", "2026-11-03T10:00:00-06:00")
    mk_interaction(db, other, "meeting", "2026-11-03T10:00:00-06:00")
    w = as_(bd_as_user, team["sam"]).get("/api/bd/week").json()["week"]
    # Every meeting counts, whatever the lead source (Hanz, 2026-12-08: the "not from DSBC or
    # website" share is gone, and the API no longer sends non_dsbc_website or min).
    assert w["weekly_meetings"] == {"count": 4, "goal": 5}
    assert w["touches_this_week"] == 5
    mk_interaction(db, own, "meeting", "2026-11-09T05:30:00Z")
    bd_today("2026-11-08")
    w = as_(bd_as_user, team["sam"]).get("/api/bd/week").json()["week"]
    assert w["weekly_meetings"]["count"] == 6 and w["touches_this_week"] == 7
    w = as_(bd_as_user, team["sam"]).get("/api/bd/week?week_start=2026-11-16").json()["week"]
    assert w["weekly_meetings"]["count"] == 0 and w["touches_this_week"] == 0


def test_the_meeting_box_follows_settings(team, bd_as_user, bd_db):
    import json
    # A non_dsbc_website_min row an older build stored is ignored.
    bd_db.execute("insert into bd.settings (key, value) values ('weekly_meeting_goal', %s::jsonb),"
                  " ('non_dsbc_website_min', %s::jsonb)", (json.dumps(7), json.dumps(2)))
    w = as_(bd_as_user, team["sam"]).get("/api/bd/week").json()["week"]
    assert w["weekly_meetings"] == {"count": 0, "goal": 7}


# ── the task buttons ─────────────────────────────────────────────────────────────────────────
@pytest.fixture
def sams_list(team, bd_db):
    db = bd_db
    sam = team["sam"]["id"]
    fri = mk_batch(db, sam)
    ids = {s: mk_task(db, fri, mk_contact(db, sam, notes="Met at the expo." if s == "open2" else None),
                      s[:-1] if s[-1].isdigit() else s)
           for s in ("open1", "open2", "done1", "snoozed1")}
    db.execute("update bd.tasks set done_at = '2026-11-03T09:00:00-06:00' where id = %s", (ids["done1"],))
    db.execute("update bd.tasks set snoozed_until = '2026-11-09' where id = %s", (ids["snoozed1"],))
    ids["sue"] = mk_task(db, mk_batch(db, team["sue"]["id"]), mk_contact(db, team["sue"]["id"]))
    return ids


def test_done(team, sams_list, bd_as_user, bd_db, monkeypatch):
    monkeypatch.setenv("BD_NOW", "2026-11-04T10:15:00-06:00")
    r = as_(bd_as_user, team["sam"]).post("/api/bd/tasks/%d/done" % sams_list["open1"], json={})
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "task": {"id": sams_list["open1"], "batch_id": r.json()["task"]["batch_id"],
                                             "status": "done", "done_at": "2026-11-04T10:15:00-06:00",
                                             "done_by_name": "Sam Seller"},
                        "done_count": 2, "total": 4}
    assert bd_db.execute("select done_by from bd.tasks where id = %s",
                         (sams_list["open1"],)).fetchone()["done_by"] == team["sam"]["id"]
    r = as_(bd_as_user, team["sam"]).post("/api/bd/tasks/%d/done" % sams_list["open1"])
    assert r.status_code == 409 and r.json() == {"ok": False, "error": "conflict",
                                                 "message": "That task is already done."}
    # A snoozed task can be marked done; that clears the snooze.
    r = as_(bd_as_user, team["sam"]).post("/api/bd/tasks/%d/done" % sams_list["snoozed1"])
    assert r.status_code == 200 and r.json()["done_count"] == 3
    row = bd_db.execute("select status, snoozed_until from bd.tasks where id = %s", (sams_list["snoozed1"],)).fetchone()
    assert row == {"status": "done", "snoozed_until": None}


def test_done_stamps_the_central_offset_of_the_moment(team, sams_list, bd_as_user, monkeypatch, bd_today):
    bd_today(None)
    monkeypatch.setenv("BD_NOW", "2026-10-30T21:00:00Z")      # CDT: 16:00 -05:00
    r = as_(bd_as_user, team["sam"]).post("/api/bd/tasks/%d/done" % sams_list["open1"])
    assert r.json()["task"]["done_at"] == "2026-10-30T16:00:00-05:00"


@pytest.mark.parametrize("action", ["done", "snooze", "reopen"])
def test_only_the_salesperson_on_the_list_or_an_admin(team, sams_list, bd_as_user, action):
    tid = sams_list["open1"] if action != "reopen" else sams_list["done1"]
    body = {"return_week": "2_weeks"} if action == "snooze" else {}
    for who in ("amy", "max"):
        r = as_(bd_as_user, team[who]).post("/api/bd/tasks/%d/%s" % (tid, action), json=body)
        assert r.status_code == 403 and r.json() == {"ok": False, "error": "forbidden",
                                                     "message": "Your role can't do that."}
    r = as_(bd_as_user, team["sue"]).post("/api/bd/tasks/%d/%s" % (tid, action), json=body)
    assert r.status_code == 403 and r.json()["message"] == "That task is on someone else's list."
    r = as_(bd_as_user, team["ada"]).post("/api/bd/tasks/%d/%s" % (tid, action), json=body)
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("action", ["done", "snooze", "reopen", "not-right-person"])
@pytest.mark.parametrize("tid", ["999999", "abc", "0", "99999999999999999999999"])
def test_an_unknown_task_is_404(team, bd_as_user, action, tid):
    r = as_(bd_as_user, team["ada"]).post("/api/bd/tasks/%s/%s" % (tid, action), json={})
    assert r.status_code == 404 and r.json() == {"ok": False, "error": "not_found",
                                                 "message": "That task does not exist."}


def test_an_unknown_task_is_404_before_the_role_check(team, bd_as_user):
    r = as_(bd_as_user, team["max"]).post("/api/bd/tasks/999999/done", json={})
    assert r.status_code == 404


def test_snooze(team, sams_list, bd_as_user, bd_db):
    """Custom cadence (#1107) took over the route: a return week instead of a reason, which is ignored."""
    r = as_(bd_as_user, team["sam"]).post("/api/bd/tasks/%d/snooze" % sams_list["open1"],
                                         json={"return_week": "2_weeks", "reason": "Out of office until the 16th"})
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "task": {"id": sams_list["open1"], "status": "snoozed",
                                             "snoozed_until": "2026-11-16", "custom_cadence": True},
                        "return_week": "2026-11-16", "done_count": 1, "total": 4}
    row = bd_db.execute("select snooze_reason, custom_cadence from bd.tasks where id = %s",
                        (sams_list["open1"],)).fetchone()
    assert row == {"snooze_reason": None, "custom_cadence": True}
    for tid in (sams_list["open1"], sams_list["done1"]):
        r = as_(bd_as_user, team["sam"]).post("/api/bd/tasks/%d/snooze" % tid, json={"return_week": "1_week"})
        assert r.status_code == 409 and r.json()["message"] == "Only an open task can be skipped."
    r = as_(bd_as_user, team["sam"]).post("/api/bd/tasks/%d/snooze" % sams_list["open2"])
    assert r.status_code == 400, "a return week is needed"


def test_snooze_runs_to_the_monday_after_the_tasks_week(team, bd_as_user, bd_db):
    sam = team["sam"]["id"]
    tid = mk_task(bd_db, mk_batch(bd_db, sam, "2026-10-26"), mk_contact(bd_db, sam))
    r = as_(bd_as_user, team["sam"]).post("/api/bd/tasks/%d/snooze" % tid, json={"return_week": "1_week"})
    assert r.json()["task"]["snoozed_until"] == "2026-11-02"
    assert (r.json()["done_count"], r.json()["total"]) == (0, 1)


@pytest.mark.parametrize("body, field, message", [
    ({"return_week": 5}, "return_week", "Pick when it comes back: 1 week, 2 weeks, 1 month, 3 months or a date."),
    ({"return_week": ["1_week"]}, "return_week",
     "Pick when it comes back: 1 week, 2 weeks, 1 month, 3 months or a date."),
    ({"reason": "x" * 501}, "return_week", "Pick when it comes back: 1 week, 2 weeks, 1 month, 3 months or a date."),
    (["reason"], "body", "Send a JSON object."),
    ("text", "body", "Send a JSON object."),
])
def test_snooze_bad_input_is_400(team, sams_list, bd_as_user, bd_db, body, field, message):
    r = as_(bd_as_user, team["sam"]).post("/api/bd/tasks/%d/snooze" % sams_list["open1"], json=body)
    assert r.status_code == 400
    assert r.json() == {"ok": False, "error": "bad_request", "message": "Some fields need fixing.",
                        "fields": {field: message}}
    assert bd_db.execute("select status from bd.tasks where id = %s", (sams_list["open1"],)).fetchone()["status"] == "open"


def test_malformed_json_is_400(team, sams_list, bd_as_user):
    r = as_(bd_as_user, team["sam"]).post("/api/bd/tasks/%d/snooze" % sams_list["open1"], content=b"{nope",
                                          headers={"Content-Type": "application/json"})
    assert r.status_code == 400 and r.json()["error"] == "bad_request"


def test_reopen(team, sams_list, bd_as_user, bd_db):
    bd_db.execute("update bd.tasks set done_by = %s where id = %s", (team["ada"]["id"], sams_list["done1"]))
    for key in ("done1", "snoozed1"):
        r = as_(bd_as_user, team["sam"]).post("/api/bd/tasks/%d/reopen" % sams_list[key], json={})
        assert r.status_code == 200, r.text
        assert r.json() == {"ok": True, "task": {"id": sams_list[key], "status": "open", "done_at": None,
                                                 "snoozed_until": None, "done_by_name": None,
                                                 "custom_cadence": False}}
        row = bd_db.execute("select status, done_at, done_by, snoozed_until, snooze_reason from bd.tasks"
                            " where id = %s", (sams_list[key],)).fetchone()
        assert row == {"status": "open", "done_at": None, "done_by": None, "snoozed_until": None,
                       "snooze_reason": None}
    r = as_(bd_as_user, team["sam"]).post("/api/bd/tasks/%d/reopen" % sams_list["open1"], json={})
    assert r.status_code == 409 and r.json() == {"ok": False, "error": "conflict",
                                                 "message": "That task is already open."}


def test_reopen_after_an_archive_closed_it_forgets_the_archive(team, sams_list, bd_as_user, bd_db):
    bd_db.execute("update bd.tasks set status = 'snoozed', closed_by_archive = true where id = %s",
                  (sams_list["open1"],))
    as_(bd_as_user, team["sam"]).post("/api/bd/tasks/%d/reopen" % sams_list["open1"], json={})
    assert bd_db.execute("select closed_by_archive from bd.tasks where id = %s",
                         (sams_list["open1"],)).fetchone()["closed_by_archive"] is False


def test_not_right_person(team, sams_list, bd_as_user, bd_db, monkeypatch):
    monkeypatch.setenv("BD_NOW", "2026-11-04T10:20:00-06:00")
    tid = sams_list["open2"]
    cid = _contact_of(bd_db, tid)
    r = as_(bd_as_user, team["sam"]).post("/api/bd/tasks/%d/not-right-person" % tid,
                                         json={"note": " Laura moved to the Wichita plant. "})
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "task": {"id": tid, "status": "open", "done_at": None},
                        "contact": {"id": cid, "confirmed": False,
                                    "notes": "Met at the expo.\nLaura moved to the Wichita plant."},
                        "nobody_left": True}
    ev = bd_db.execute("select kind, actor_id, contact_id, detail from bd.events").fetchall()
    assert ev == [{"kind": "unconfirmed", "actor_id": team["sam"]["id"], "contact_id": cid,
                   "detail": "Laura moved to the Wichita plant."}]
    w = as_(bd_as_user, team["sam"]).get("/api/bd/week").json()["week"]
    t = [x for x in w["tasks"] if x["id"] == tid][0]
    # Nobody is left to call there, and the row stays open: "N of 10 done" does not move (#1011).
    assert t["status"] == "open" and t["contact"]["confirmed"] is False
    assert (w["done_count"], w["total"]) == (1, 4)


def test_not_right_person_without_a_note(team, sams_list, bd_as_user, bd_db):
    tid = sams_list["open1"]
    r = as_(bd_as_user, team["amy"]).post("/api/bd/tasks/%d/not-right-person" % tid)
    assert r.status_code == 200, r.text
    assert r.json()["contact"]["notes"] == "" and r.json()["contact"]["confirmed"] is False
    ev = bd_db.execute("select kind, actor_id, detail from bd.events").fetchone()
    assert ev == {"kind": "unconfirmed", "actor_id": team["amy"]["id"], "detail": None}
    # Nobody left already: it stays open, and says so again (no 409 here).
    r = as_(bd_as_user, team["amy"]).post("/api/bd/tasks/%d/not-right-person" % tid, json={"note": "Retired."})
    assert r.status_code == 200 and r.json()["contact"]["notes"] == "Retired."
    assert r.json()["task"]["status"] == "open" and r.json()["nobody_left"] is True


def test_not_right_person_access(team, sams_list, bd_as_user):
    r = as_(bd_as_user, team["max"]).post("/api/bd/tasks/%d/not-right-person" % sams_list["open1"], json={})
    assert r.status_code == 403 and r.json()["message"] == "Your role can't do that."
    # The contract names no task owner here: another salesperson may flag the person on Sam's list.
    r = as_(bd_as_user, team["sue"]).post("/api/bd/tasks/%d/not-right-person" % sams_list["open1"], json={})
    assert r.status_code == 200, r.text
    for who in ("amy", "ada"):
        r = as_(bd_as_user, team[who]).post("/api/bd/tasks/%d/not-right-person" % sams_list["sue"], json={})
        assert r.status_code == 200, r.text


def test_not_right_person_refuses_before_looking_the_task_up(team, bd_as_user):
    r = as_(bd_as_user, team["max"]).post("/api/bd/tasks/999999/not-right-person", json={})
    assert r.status_code == 403


@pytest.mark.parametrize("body, field, message", [
    ({"note": 12}, "note", "Type the note as text."),
    ({"note": "x" * 2001}, "note", "Keep the note under 2000 characters."),
    ([1], "body", "Send a JSON object."),
])
def test_not_right_person_bad_input_is_400(team, sams_list, bd_as_user, bd_db, body, field, message):
    r = as_(bd_as_user, team["sam"]).post("/api/bd/tasks/%d/not-right-person" % sams_list["open1"], json=body)
    assert r.status_code == 400 and r.json()["fields"] == {field: message}
    assert bd_db.execute("select count(*) as n from bd.events").fetchone()["n"] == 0
    assert bd_db.execute("select status from bd.tasks where id = %s", (sams_list["open1"],)).fetchone()["status"] == "open"


def test_done_and_reopen_refuse_a_non_object_body(team, sams_list, bd_as_user):
    r = as_(bd_as_user, team["sam"]).post("/api/bd/tasks/%d/done" % sams_list["open1"], json=[1])
    assert r.status_code == 400 and r.json()["fields"] == {"body": "Send a JSON object."}
    r = as_(bd_as_user, team["sam"]).post("/api/bd/tasks/%d/reopen" % sams_list["done1"], json="x")
    assert r.status_code == 400 and r.json()["fields"] == {"body": "Send a JSON object."}


# ── POST /api/bd/week/ten-more ───────────────────────────────────────────────────────────────
def _ids(db, sql, *params):
    return [r["id"] for r in db.execute(sql, params).fetchall()]


def _ids_of(team, body):
    """{"owner": "SAM"} -> {"owner": <Sam's id>} (upper-case names are team members)."""
    return {k: (team[v.lower()]["id"] if isinstance(v, str) and v.isupper() else v) for k, v in body.items()}


def test_give_me_another_adds_one_company_a_press_and_answers_the_week(team, bd_as_user, bd_db):
    sam = team["sam"]["id"]
    for _ in range(3):
        mk_contact(bd_db, sam)
    mk_contact(bd_db, team["sue"]["id"])                    # Sue's: never on Sam's list
    r = as_(bd_as_user, team["sam"]).post("/api/bd/week/ten-more", json={})
    assert r.status_code == 200, r.text
    w = r.json()["week"]
    assert [b["kind"] for b in w["batches"]] == ["ten_more"] and w["batch"]["kind"] == "ten_more"
    assert w["batch"]["week_start"] == "2026-11-02" and w["batch"]["owner"]["id"] == sam
    assert len(w["tasks"]) == 1 and {t["batch_id"] for t in w["tasks"]} == {w["batch"]["id"]}
    assert (w["done_count"], w["total"]) == (0, 0)       # never the Friday headline
    for n in (2, 3):
        w2 = as_(bd_as_user, team["sam"]).post("/api/bd/week/ten-more", json={"owner": sam}).json()["week"]
        assert len(w2["batches"]) == 1 and len(w2["tasks"]) == n
    assert len({t["contact"]["id"] for t in w2["tasks"]}) == 3
    r = as_(bd_as_user, team["sam"]).post("/api/bd/week/ten-more")
    assert r.status_code == 409 and r.json() == {
        "ok": False, "error": "conflict", "message": "Everyone on your list is already covered this week."}
    assert len(_ids(bd_db, "select id from bd.task_batches where owner_id = %s", sam)) == 1


@pytest.mark.parametrize("who, body, status, message", [
    ("amy", {}, 403, "Your role can't do that."),
    ("max", {"owner": "SAM"}, 403, "Your role can't do that."),
    ("sam", {"owner": "SUE"}, 403, "You can ask for more only on your own list."),
    ("sam", {"owner": 99999}, 404, "That user does not exist."),
    ("sam", {"owner": "AMY"}, 404, "Amy Assist has no weekly list. Only salespeople do."),
    ("ada", {"owner": "MAX"}, 404, "Max Manager has no weekly list. Only salespeople do."),
])
def test_ten_more_refusals_in_order(team, bd_as_user, bd_db, who, body, status, message):
    mk_contact(bd_db, team["sam"]["id"])
    mk_contact(bd_db, team["sue"]["id"])
    r = as_(bd_as_user, team[who]).post("/api/bd/week/ten-more", json=_ids_of(team, body))
    assert (r.status_code, r.json()["message"]) == (status, message)
    assert _ids(bd_db, "select id from bd.task_batches") == []


def test_an_admin_asks_for_more_on_any_list(team, bd_as_user, bd_db):
    mk_contact(bd_db, team["sue"]["id"])
    r = as_(bd_as_user, team["ada"]).post("/api/bd/week/ten-more", json={"owner": team["sue"]["id"]})
    assert r.status_code == 200 and r.json()["week"]["owner"]["id"] == team["sue"]["id"]
    assert len(r.json()["week"]["tasks"]) == 1
    # No owner (a body that is not an object has none): the first active salesperson, Sam, who has
    # nobody to suggest.
    r = as_(bd_as_user, team["ada"]).post("/api/bd/week/ten-more", json=[1])
    assert r.status_code == 409


def test_ten_more_is_this_central_weeks(team, bd_as_user, bd_db, bd_today):
    mk_contact(bd_db, team["sam"]["id"])
    bd_today("2026-11-08")                                  # Sunday: still the week of Nov 2
    w = as_(bd_as_user, team["sam"]).post("/api/bd/week/ten-more", json={}).json()["week"]
    assert w["week_start"] == "2026-11-02" and w["batch"]["week_start"] == "2026-11-02"
    assert w["batch"]["generated_at"].startswith("2026-11-08T")


def test_ten_more_reads_the_clock_once(team, bd_as_user, bd_db, bd_today, monkeypatch):
    """A press straddling Sunday midnight is answered with the week the batch was built in."""
    from bd import weekly as weeklymod

    sam = team["sam"]["id"]
    for _ in range(3):
        mk_contact(bd_db, sam)
    bd_today("2026-11-08")                                  # Sunday
    real = weeklymod.another

    def across_midnight(conn, owner, day, *a, **kw):
        res = real(conn, owner, day, *a, **kw)
        monkeypatch.setenv("BD_TODAY", "2026-11-09")        # Monday begins while it builds
        return res

    monkeypatch.setattr(weeklymod, "another", across_midnight)
    r = as_(bd_as_user, team["sam"]).post("/api/bd/week/ten-more", json={})
    assert r.status_code == 200, r.text
    w = r.json()["week"]
    assert w["week_start"] == "2026-11-02"
    assert [b["kind"] for b in w["batches"]] == ["ten_more"] and len(w["tasks"]) == 1


# ── POST /api/bd/admin/weekly/run ────────────────────────────────────────────────────────────
def test_weekly_run_builds_next_weeks_batch_once(team, bd_as_user, bd_db, bd_today):
    bd_today("2026-11-06")
    sam = team["sam"]["id"]
    contacts = [mk_contact(bd_db, sam) for _ in range(12)]
    old = mk_batch(bd_db, sam)                              # this week's Friday batch
    t_open = mk_task(bd_db, old, contacts[0])
    t_done = mk_task(bd_db, old, contacts[1], status="done", done_at="2026-11-03T10:00:00-06:00")
    r = as_(bd_as_user, team["ada"]).post("/api/bd/admin/weekly/run", json={"owner": sam})
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) == {"ok", "batches", "tasks_created"} and body["tasks_created"] == 10
    b = body["batches"][0]
    assert b["kind"] == "friday" and b["week_start"] == "2026-11-09" and b["owner"]["id"] == sam
    assert b["generated_at"].startswith("2026-11-06T")
    rows = {x["id"]: x for x in bd_db.execute("select * from bd.tasks where batch_id = %s", (old,)).fetchall()}
    # The open one carried to the top of the new list (#1012); 9 more were picked to make 10.
    assert rows[t_open]["status"] == "carried" and rows[t_open]["snoozed_until"] is None
    assert rows[t_done]["status"] == "done"
    top = bd_db.execute("select carried_from_task_id from bd.tasks where batch_id = %s order by id limit 1",
                        (b["id"],)).fetchone()
    assert top["carried_from_task_id"] == t_open
    r = as_(bd_as_user, team["ada"]).post("/api/bd/admin/weekly/run", json={"owner": sam, "force": False})
    assert r.status_code == 409
    assert r.json()["message"] == "A Friday batch already exists for Sam Seller that week."
    assert len(_ids(bd_db, "select id from bd.task_batches where week_start = '2026-11-09'")) == 1
    w = as_(bd_as_user, team["sam"]).get("/api/bd/week?week_start=2026-11-09").json()["week"]
    assert w["batch"]["id"] == b["id"] and (w["done_count"], w["total"]) == (0, 10)


def test_weekly_run_force_keeps_the_old_batch_and_snoozes_its_open_tasks(team, bd_as_user, bd_db, bd_today):
    bd_today("2026-11-06")
    sam = team["sam"]["id"]
    for _ in range(4):
        mk_contact(bd_db, sam)
    first = as_(bd_as_user, team["ada"]).post("/api/bd/admin/weekly/run", json={"owner": sam}).json()["batches"][0]
    r = as_(bd_as_user, team["ada"]).post("/api/bd/admin/weekly/run", json={"owner": sam, "force": "yes"})
    assert r.status_code == 200 and r.json()["tasks_created"] == 4
    second = r.json()["batches"][0]
    assert second["id"] > first["id"]
    w = as_(bd_as_user, team["sam"]).get("/api/bd/week?week_start=2026-11-09").json()["week"]
    assert [x["id"] for x in w["batches"]] == [first["id"], second["id"]] and w["batch"]["id"] == second["id"]
    assert {t["status"] for t in w["tasks"] if t["batch_id"] == first["id"]} == {"snoozed"}
    assert (w["done_count"], w["total"]) == (0, 4)       # the live (latest) Friday batch only


def test_weekly_run_for_this_week_and_the_default_owner(team, bd_as_user, bd_db):
    mk_contact(bd_db, team["sam"]["id"])
    r = as_(bd_as_user, team["ada"]).post("/api/bd/admin/weekly/run", json={"week_start": "2026-11-02"})
    assert r.status_code == 200, r.text
    b = r.json()["batches"][0]
    assert (b["owner"]["id"], b["week_start"]) == (team["sam"]["id"], "2026-11-02")
    w = as_(bd_as_user, team["sam"]).get("/api/bd/week").json()["week"]
    assert w["batch"]["id"] == b["id"] and (w["done_count"], w["total"]) == (0, 1)


def test_weekly_run_on_nobody_still_makes_the_batch(team, bd_as_user, bd_db):
    r = as_(bd_as_user, team["ada"]).post("/api/bd/admin/weekly/run", json={"owner": team["sue"]["id"]})
    assert r.status_code == 200 and r.json()["tasks_created"] == 0


MONDAY = {"week_start": "Pick a Monday."}


@pytest.mark.parametrize("who, body, status, message, fields", [
    ("sam", {"owner": "SAM"}, 403, "Your role can't do that.", None),
    ("max", {"owner": "SAM"}, 403, "Your role can't do that.", None),
    ("amy", {"owner": "SAM"}, 403, "Your role can't do that.", None),
    ("ada", {"owner": 99999}, 404, "That user does not exist.", None),
    ("ada", {"owner": "MAX", "week_start": "nope"}, 404, "Max Manager has no weekly list. Only salespeople do.", None),
    ("ada", {"owner": "SAM", "week_start": "2026-11-10"}, 400, "week_start must be a Monday.", MONDAY),
    ("ada", {"owner": "SAM", "week_start": "11/09/2026"}, 400, "week_start must be a Monday.", MONDAY),
    ("ada", {"owner": "SAM", "week_start": 20261109}, 400, "week_start must be a Monday.", MONDAY),
    ("ada", {"owner": "SAM", "week_start": "2026-11-16"}, 400, "week_start must be this Monday or next Monday.",
     {"week_start": "Pick this Monday or next Monday."}),
])
def test_weekly_run_refusals_in_order(team, bd_as_user, bd_db, who, body, status, message, fields):
    r = as_(bd_as_user, team[who]).post("/api/bd/admin/weekly/run", json=_ids_of(team, body))
    assert (r.status_code, r.json()["message"], r.json().get("fields")) == (status, message, fields)
    assert _ids(bd_db, "select id from bd.task_batches") == []


@pytest.mark.parametrize("value, truthy", [
    (None, False), (False, False), (0, False), (0.0, False), ("", False), (float("nan"), False),
    (True, True), (1, True), (-1, True), ("0", True), ("false", True), ([], True), ({}, True),
])
def test_force_and_week_start_use_javascripts_truthiness(value, truthy):
    from bd.routers.admin import _js_truthy
    assert _js_truthy(value) is truthy
