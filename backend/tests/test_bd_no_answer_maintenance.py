"""Maintenance accounts and the No-answer email (#994, spec #988: BD auto email 6/7), at the HTTP seam: the real
app, a real Postgres, Google faked (test_bd_gmail_api.py's FakeGoogle) and Claude a stand-in runner, the business
day pinned (Wed 2026-11-04) and release day pinned (Tue 2026-11-03, settings.no_answer_tries_from).

    POST /api/bd/contacts/{id}/interactions   no_answer_email: null after a maintenance account's first try
    GET  /api/bd/week                         WeekRow.tries {count, needed}: "1 of 2 tries" between tries
    GET  /api/bd/contacts/{id}                maintenance_due / maintenance_due_date run from the new clock
    PUT  /api/bd/admin/settings               tries_before_email {bd, maintenance}, each a whole number 1 to 5

The fixture seed (bd/ops/fixture_seed.py): Kaw Valley Cold Storage (company 17) is a Maintenance account of
Avery's. Hal Brecken (30) had a hosted event on Jun 10 and an answered call on Aug 20, so he is next due Dec 18
(not due today). Nora Lindqvist (31) has nothing logged: never followed up, so due. Avery's Friday batch 201
(week of Nov 2) holds 301 (Hal, maintenance, open), 302 (Prairie Ridge, open) and 303 (Cedar Creek, done).
Each test that needs a second due person adds Ruth Example at Kaw Valley. Everything is made up.
"""
from __future__ import annotations

import datetime as dt

import pytest

from bd import weekly
from test_bd_gmail_api import claude, connect, google, ok, on, refused  # noqa: F401
from test_bd_no_answer_email import (AVERY, DANA, EMERY, KAW_VALLEY, PRAIRIE, SAVE, WORDS, log, release,  # noqa: F401
                                     row, week)

HAL, NORA = 30, 31
KAW_ROW = 301
NORA_TO = {"name": "Nora Lindqvist", "email": "nora@kawvalley.example.com"}
SETTINGS = "/api/bd/admin/settings"
WHOLE = "Use a whole number from 1 to 5."


@pytest.fixture
def released(bd_seeded, bd_db):
    return release(bd_db, "2026-11-03")


def at(day, hhmm="10:00"):
    return "%sT%s:00-06:00" % (day, hhmm)


def when(day, hhmm):
    """occurred_at for an entry dated `day` at `hhmm` Central, or nothing (now) for one made today."""
    return {"occurred_at": at(day, hhmm)} if day else {}


def missed(client, cid=NORA, day=None, hhmm="10:00", kind="call", **kw):
    """A try we made that nobody answered: now, or dated `day` (Central)."""
    outcome = "no_answer" if kind == "call" else None
    return log(client, cid=cid, kind=kind, outcome=outcome, **when(day, hhmm), **kw)


def sent(client, cid=NORA, day=None, hhmm="10:00"):
    """An email logged as "I sent it"."""
    return log(client, cid=cid, kind="email", outcome=None, direction="out", **when(day, hhmm))


def talked(client, cid=NORA):
    return log(client, cid=cid, kind="call", outcome="answered")


def person(client, cid):
    return ok(client.get("/api/bd/contacts/%d" % cid))


def due(client, cid):
    c = person(client, cid)["contact"]
    return c["maintenance_due"], c["maintenance_due_date"]


def ruth(bd_db):
    """A second due maintenance person at Kaw Valley, Avery's, never followed up."""
    return bd_db.execute("insert into bd.contacts (company_id, name, email, phone, category, owner_id, source)"
                         " values (%s, 'Ruth Example', 'ruth@kawvalley.example.com', '785-555-0112', 'maintenance',"
                         " %s, 'manual') returning id", (KAW_VALLEY, AVERY)).fetchone()["id"]


def nora_row(bd_db):
    """Batch 201's maintenance task is for Nora instead of Hal, so Kaw Valley's row is for a due person."""
    bd_db.execute("update bd.tasks set contact_id = %s where id = %s", (NORA, KAW_ROW))


def put(client, body):
    return client.put(SETTINGS, json=body)


# ── 1. the count: 2 tries, while the person is due, across weeks ─────────────────────────────────────
def test_the_first_try_leaves_the_row_open_with_1_of_2_tries_and_no_email(released, bd_as_user):
    avery = bd_as_user(AVERY)
    assert missed(avery)["no_answer_email"] is None
    r = row(week(avery), KAW_VALLEY)
    assert (r["status"], r["tries"], r["no_answer_email"]) == ("open", {"count": 1, "needed": 2}, None)
    assert person(avery, NORA)["tries"] == {"count": 1, "needed": 2}


def test_a_second_try_the_same_week_makes_the_email_due(released, bd_as_user):
    avery = bd_as_user(AVERY)
    missed(avery)
    second = missed(avery, kind="voicemail")
    email = second["no_answer_email"]
    assert (email["id"], email["contact_id"], email["to"], email["tries"], email["needed"], email["state"],
            email["for_me"]) == (second["interaction"]["id"], NORA, NORA_TO, 2, 2, "due", True)
    r = row(week(avery), KAW_VALLEY)
    assert r["status"] == "open" and r["tries"] == {"count": 2, "needed": 2}


def test_a_second_try_in_a_later_week_makes_the_email_due(released, bd_as_user, bd_today):
    avery = bd_as_user(AVERY)
    missed(avery)
    bd_today("2026-11-12")
    second = missed(avery, kind="voicemail")
    assert second["no_answer_email"]["state"] == "due"
    assert second["no_answer_email"]["tries"] == 2


def test_tries_to_anyone_at_the_account_add_up(released, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    rid = ruth(bd_db)
    missed(avery)
    second = missed(avery, cid=rid)
    email = second["no_answer_email"]
    assert (email["contact_id"], email["tries"], email["state"]) == (rid, 2, "due")


def test_a_try_made_before_the_persons_due_date_does_not_count(released, bd_as_user):
    """Hal is next due Dec 18: two misses at him now open nothing, and no star or anything else changes that."""
    avery = bd_as_user(AVERY)
    missed(avery, cid=HAL)
    got = missed(avery, cid=HAL, kind="voicemail")
    assert row(week(avery), KAW_VALLEY)["tries"] == {"count": 0, "needed": 2}
    assert person(avery, NORA)["tries"] == {"count": 0, "needed": 2}


def test_a_not_due_persons_try_does_not_count_but_a_due_persons_does(released, bd_as_user):
    avery = bd_as_user(AVERY)
    missed(avery, cid=HAL)
    assert missed(avery)["no_answer_email"] is None
    assert row(week(avery), KAW_VALLEY)["tries"] == {"count": 1, "needed": 2}


def test_a_try_on_the_persons_due_date_counts(released, bd_as_user, bd_today):
    """Hal is due on Dec 18 itself: a try that day counts, one the day before does not."""
    avery = bd_as_user(AVERY)
    bd_today("2026-12-18")
    missed(avery, cid=HAL, day="2026-12-17")
    missed(avery, cid=HAL)
    assert person(avery, HAL)["tries"] == {"count": 1, "needed": 2}


def test_a_real_conversation_sets_the_count_back_to_0_and_the_row_stays_open(released, bd_as_user):
    avery = bd_as_user(AVERY)
    missed(avery)
    talked(avery)
    r = row(week(avery), KAW_VALLEY)
    assert (r["status"], r["tries"]) == ("open", {"count": 0, "needed": 2})


# ── 2. the clock: a Real conversation or the round's email, per person ───────────────────────────────
def test_our_voicemail_no_longer_restarts_the_120_days(released, bd_as_user):
    """Nora was never followed up: after our voicemail she is still due (no date) and reads as followed up."""
    avery = bd_as_user(AVERY)
    missed(avery, kind="voicemail")
    c = person(avery, NORA)["contact"]
    assert (c["maintenance_due"], c["maintenance_due_date"]) == (True, None)
    assert c["last_followup_at"] is not None, "a maintenance contact with only voicemails stays followed up"


@pytest.mark.parametrize("kind", ["call", "voicemail", "email", "sms"])
def test_none_of_our_own_unanswered_entries_restart_it_from_release_day(released, bd_as_user, kind):
    avery = bd_as_user(AVERY)
    if kind in ("email", "sms"):
        log(avery, cid=NORA, kind=kind, outcome=None, direction="out", occurred_at=at("2026-11-03"))
    else:
        missed(avery, kind=kind, day="2026-11-03")
    assert due(avery, NORA) == (True, None)


@pytest.mark.parametrize("kind", ["call", "voicemail", "email"])
def test_entries_dated_before_release_day_still_restart_it_the_old_way(released, bd_as_user, kind):
    avery = bd_as_user(AVERY)
    if kind == "email":
        log(avery, cid=NORA, kind="email", outcome=None, direction="out", occurred_at=at("2026-10-01"))
    else:
        missed(avery, kind=kind, day="2026-10-01")
    assert due(avery, NORA) == (False, "2027-01-29")


def test_with_no_release_day_every_follow_up_restarts_it_as_before(bd_seeded, bd_as_user):
    avery = bd_as_user(AVERY)
    missed(avery, kind="voicemail")
    assert due(avery, NORA) == (False, "2027-03-04")


def test_a_real_conversation_restarts_it_for_that_person_only(released, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    rid = ruth(bd_db)
    talked(avery)
    assert due(avery, NORA) == (False, "2027-03-04")
    assert due(avery, rid) == (True, None)


def test_saving_the_email_to_nora_makes_only_nora_not_due(on, released, bd_as_user, bd_client, bd_db):
    """Joe's email makes only Joe not due; Sue stays due (answer 14)."""
    avery = bd_as_user(AVERY)
    rid = ruth(bd_db)
    connect(bd_client, avery)
    missed(avery)
    missed(avery)
    ok(avery.post(SAVE, json=dict(WORDS, contact_id=NORA)))
    assert due(avery, NORA) == (False, "2027-03-04")
    assert due(avery, rid) == (True, None)
    r = row(week(avery), KAW_VALLEY)
    assert r["status"] == "open" and r["tries"] == {"count": 0, "needed": 2}


def test_until_then_a_due_person_stays_due_however_many_tries(released, bd_as_user):
    avery = bd_as_user(AVERY)
    for hhmm in ("09:00", "10:00", "11:00"):
        missed(avery, hhmm=hhmm)
    assert due(avery, NORA) == (True, None)


def test_our_own_email_that_reaches_the_count_is_the_rounds_email_and_restarts_it(released, bd_as_user, bd_db):
    """Try 1 a call, try 2 an "I sent it" email: no pop-up, nothing due, and Nora's 120 days run from that email.
    A later Real conversation with Ruth leaves Nora's clock where it is."""
    avery = bd_as_user(AVERY)
    rid = ruth(bd_db)
    missed(avery)
    got = sent(avery)
    email = got["no_answer_email"]
    assert (email["state"], email["kind"], email["id"], email["tries"]) == \
        ("saved", "own_email", got["interaction"]["id"], 0)
    assert due(avery, NORA) == (False, "2027-03-04")
    talked(avery, cid=rid)
    assert due(avery, NORA) == (False, "2027-03-04")
    assert due(avery, rid) == (False, "2027-03-04")


def test_tries_at_nora_after_her_own_round_email_do_not_count_until_she_is_due_again(released, bd_as_user, bd_today):
    """The walk moves Nora's clock to her own round's email at once, so her next tries, a week later and well
    inside her 120 days, are made while she is not due: they count for nothing and open nothing."""
    avery = bd_as_user(AVERY)
    missed(avery)
    assert sent(avery)["no_answer_email"]["kind"] == "own_email"
    bd_today("2026-11-12")
    missed(avery)
    got = missed(avery, kind="voicemail")
    assert got["no_answer_email"] is None
    assert person(avery, NORA)["tries"] == {"count": 0, "needed": 2}
    assert due(avery, NORA) == (False, "2027-03-04")


def test_tries_at_nora_after_her_saved_email_do_not_count_until_she_is_due_again(on, released, bd_as_user,
                                                                                 bd_client, bd_today):
    """Avery saves the No-answer email To Nora on Wednesday. The walk moves Nora's clock to that save at once, so
    two misses at her the next week, well inside her 120 days, are made while she is not due: they count for
    nothing and open no second email."""
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    missed(avery, hhmm="09:00")
    missed(avery, hhmm="10:00")
    ok(avery.post(SAVE, json=dict(WORDS, contact_id=NORA)))
    assert due(avery, NORA) == (False, "2027-03-04")
    bd_today("2026-11-12")
    missed(avery)
    got = missed(avery, kind="voicemail")
    assert got["no_answer_email"] is None
    assert person(avery, NORA)["tries"] == {"count": 0, "needed": 2}
    assert due(avery, NORA) == (False, "2027-03-04")


def test_our_own_email_that_does_not_reach_the_count_restarts_nothing(released, bd_as_user):
    avery = bd_as_user(AVERY)
    assert sent(avery)["no_answer_email"] is None
    assert due(avery, NORA) == (True, None)
    assert row(week(avery), KAW_VALLEY)["tries"] == {"count": 1, "needed": 2}


def test_deleting_the_own_email_undoes_its_clock(released, bd_as_user):
    avery, admin = bd_as_user(AVERY), bd_as_user(EMERY)
    missed(avery)
    iid = sent(avery)["interaction"]["id"]
    assert due(avery, NORA)[0] is False
    r = admin.delete("/api/bd/interactions/%d" % iid)
    assert r.status_code == 200, r.text
    assert due(avery, NORA) == (True, None)
    assert row(week(avery), KAW_VALLEY)["tries"] == {"count": 1, "needed": 2}


# ── 3. Done, Custom cadence, carry-over and the normal due order ─────────────────────────────────────
def test_done_works_on_a_maintenance_row_whose_person_is_still_due(released, bd_as_user, bd_db):
    nora_row(bd_db)
    avery = bd_as_user(AVERY)
    missed(avery)
    r = avery.post("/api/bd/tasks/%d/done" % KAW_ROW, json={})
    assert r.status_code == 200, r.text
    assert r.json()["task"]["status"] == "done"
    assert due(avery, NORA) == (True, None), "she stays due"
    assert row(week(avery), KAW_VALLEY)["tries"] == {"count": 1, "needed": 2}


def test_custom_cadence_works_on_a_maintenance_row_whose_person_is_still_due(released, bd_as_user, bd_db):
    nora_row(bd_db)
    avery = bd_as_user(AVERY)
    missed(avery)
    r = avery.post("/api/bd/tasks/%d/snooze" % KAW_ROW, json={"return_week": "1_month"})
    assert r.status_code == 200, r.text
    assert due(avery, NORA) == (True, None)


def test_done_while_the_email_is_due_keeps_it_due(released, bd_as_user, bd_db):
    nora_row(bd_db)
    avery = bd_as_user(AVERY)
    missed(avery)
    missed(avery)
    assert avery.post("/api/bd/tasks/%d/done" % KAW_ROW, json={}).status_code == 200
    r = row(week(avery), KAW_VALLEY)
    assert r["status"] == "done" and r["no_answer_email"]["state"] == "due"
    assert person(avery, NORA)["no_answer_email"]["state"] == "due"


def test_a_maintenance_row_left_open_after_its_first_try_carries_over(released, bd_as_user, bd_db, bd_today):
    """Friday's batch carries every open row, whatever its 3-day rest or due date say; its tries come with it."""
    avery = bd_as_user(AVERY)
    missed(avery)
    bd_today("2026-11-06")
    batch = weekly.build_batch(bd_db, AVERY, "2026-11-06")["batch"]["id"]
    carried = bd_db.execute("select contact_id, carried_from_task_id from bd.tasks where batch_id = %s"
                            " and carried_from_task_id is not null order by id", (batch,)).fetchall()
    assert (HAL, KAW_ROW) in [(r["contact_id"], r["carried_from_task_id"]) for r in carried]
    bd_today("2026-11-09")
    nxt = week(avery)
    r = row(nxt, KAW_VALLEY)
    assert (r["carried_from_week"], r["status"], r["tries"]) == ("2026-11-02", "open", {"count": 1, "needed": 2})
    assert nxt["rows"][0]["company"]["id"] == KAW_VALLEY


def _maint_account(bd_db, name, n, last_talk):
    """A Maintenance account of Avery's whose one person last talked live on `last_talk`."""
    co = bd_db.execute("insert into bd.companies (name, normalized_name) values (%s, %s) returning id",
                       (name, name.lower())).fetchone()["id"]
    cid = bd_db.execute("insert into bd.contacts (company_id, name, email, phone, category, owner_id, source)"
                        " values (%s, %s, %s, %s, 'maintenance', %s, 'manual') returning id",
                        (co, "Pat Example %d" % n, "pat%d@example.com" % n, "785-555-01%02d" % n, AVERY)).fetchone()["id"]
    bd_db.execute("insert into bd.interactions (contact_id, kind, outcome, occurred_at, provider)"
                  " values (%s, 'call', 'answered', %s, 'manual')", (cid, at(last_talk)))
    return co, cid


def test_one_marked_done_after_its_first_try_comes_back_in_the_normal_due_order(released, bd_as_user, bd_db,
                                                                                bd_today):
    """No "first among maintenance rows": Kaw Valley (Nora, last talk Jul 1, due Oct 29) tried once and marked
    Done comes back after Older Co (due Sep 29), the most overdue first. (The try is on Monday, so the 3-day
    rest is over by Friday's build: the rest and the due order are separate rules.)"""
    nora_row(bd_db)
    talked_nora = "insert into bd.interactions (contact_id, kind, outcome, occurred_at, provider)" \
                  " values (%s, 'call', 'answered', %s, 'manual')"
    bd_db.execute(talked_nora, (NORA, at("2026-07-01")))
    bd_db.execute("update bd.contacts set category = 'bd' where id = %s", (HAL,))
    older, _ = _maint_account(bd_db, "Older Co", 1, "2026-06-01")
    release(bd_db, "2026-11-01")
    avery = bd_as_user(AVERY)
    missed(avery, day="2026-11-02")             # Monday: rested by Friday's build
    assert person(avery, NORA)["tries"] == {"count": 1, "needed": 2}
    assert avery.post("/api/bd/tasks/%d/done" % KAW_ROW, json={}).status_code == 200
    assert avery.post("/api/bd/tasks/302/done", json={}).status_code == 200
    bd_today("2026-11-06")
    weekly.build_batch(bd_db, AVERY, "2026-11-06")
    bd_today("2026-11-09")
    rows = week(avery)["rows"]
    assert [r["company"]["id"] for r in rows if r["kind"] == "maintenance"] == [older, KAW_VALLEY]
    assert not any(r["carried_from_week"] for r in rows), "a row marked Done never carries"


# ── 4. the settings ───────────────────────────────────────────────────────────────────────────────────
def test_settings_answer_tries_before_email_with_the_defaults(released, bd_as_user):
    s = ok(bd_as_user(AVERY).get("/api/bd/settings"))["settings"]
    assert s["tries_before_email"] == {"bd": 1, "maintenance": 2}


def test_a_save_merges_the_numbers_key_by_key(released, bd_as_user, bd_db):
    admin = bd_as_user(EMERY)
    got = ok(put(admin, {"tries_before_email": {"maintenance": 3}}))["settings"]
    assert got["tries_before_email"] == {"bd": 1, "maintenance": 3}
    got = ok(put(admin, {"tries_before_email": {"bd": 2, "other": 9}}))["settings"]
    assert got["tries_before_email"] == {"bd": 2, "maintenance": 3}
    stored = bd_db.execute("select value from bd.settings where key = 'tries_before_email'").fetchone()["value"]
    assert stored == {"bd": 2, "maintenance": 3}


@pytest.mark.parametrize("bad", [0, 6, 2.5, "2", True, None, -1, [2]])
@pytest.mark.parametrize("key", ["bd", "maintenance"])
def test_anything_but_a_whole_number_from_1_to_5_is_refused(released, bd_as_user, bd_db, key, bad):
    got = refused(put(bd_as_user(EMERY), {"tries_before_email": {key: bad}}), 400, WHOLE)
    assert got["fields"] == {"tries_before_email": WHOLE}
    assert bd_db.execute("select count(*) as n from bd.settings where key = 'tries_before_email'").fetchone()["n"] == 0


@pytest.mark.parametrize("bad", [3, "x", [1, 2]])
def test_a_value_that_is_not_an_object_is_refused(released, bd_as_user, bad):
    refused(put(bd_as_user(EMERY), {"tries_before_email": bad}), 400, WHOLE)


@pytest.mark.parametrize("n", [1, 5])
def test_1_and_5_are_allowed(released, bd_as_user, n):
    got = ok(put(bd_as_user(EMERY), {"tries_before_email": {"bd": n, "maintenance": n}}))["settings"]
    assert got["tries_before_email"] == {"bd": n, "maintenance": n}


def test_only_an_admin_changes_them(released, bd_as_user):
    assert put(bd_as_user(AVERY), {"tries_before_email": {"bd": 2}}).status_code == 403


def test_a_bd_number_above_1_means_a_bd_accounts_first_try_opens_no_email(released, bd_as_user):
    admin, avery = bd_as_user(EMERY), bd_as_user(AVERY)
    ok(put(admin, {"tries_before_email": {"bd": 2}}))
    assert log(avery)["no_answer_email"] is None
    assert row(week(avery), PRAIRIE)["tries"] == {"count": 1, "needed": 2}
    # A change takes effect at once for every account: back to 1, the same try makes the email due.
    ok(put(admin, {"tries_before_email": {"bd": 1}}))
    r = row(week(avery), PRAIRIE)
    assert r["tries"] == {"count": 1, "needed": 1} and r["no_answer_email"]["state"] == "due"


def test_the_maintenance_number_changes_every_maintenance_account_at_once(released, bd_as_user):
    admin, avery = bd_as_user(EMERY), bd_as_user(AVERY)
    missed(avery)
    ok(put(admin, {"tries_before_email": {"maintenance": 1}}))
    r = row(week(avery), KAW_VALLEY)
    assert r["tries"] == {"count": 1, "needed": 1} and r["no_answer_email"]["state"] == "due"
    ok(put(admin, {"tries_before_email": {"maintenance": 3}}))
    assert row(week(avery), KAW_VALLEY)["tries"] == {"count": 1, "needed": 3}
    assert row(week(avery), KAW_VALLEY)["no_answer_email"] is None


def test_an_archived_maintenance_account_has_nothing_due(released, bd_as_user):
    avery = bd_as_user(AVERY)
    missed(avery)
    missed(avery)
    ok(avery.post("/api/bd/contacts/accounts/%d/archive" % KAW_VALLEY, json={"archived": True}))
    assert person(avery, NORA)["no_answer_email"] is None


def test_release_day_math_is_central(released, bd_as_user):
    """A try at 11:30 PM Central on Nov 2 (the day before release day) never counts, even though it is Nov 3 in UTC."""
    avery = bd_as_user(AVERY)
    missed(avery, day="2026-11-02", hhmm="23:30")
    assert person(avery, NORA)["tries"] == {"count": 0, "needed": 2}
    assert due(avery, NORA) == (False, (dt.date(2026, 11, 2) + dt.timedelta(days=120)).isoformat())
