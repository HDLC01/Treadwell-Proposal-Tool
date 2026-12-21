"""BD items on the bell (#979, spec #967), from the real BD routes and workers on a real Postgres.

Each BD change reaches the bell the way it does in the app: the BD code commits its change, closes
its connection, and only then hands the item to the bell (bd/notify.py -> backend/bell_bd.py -> the
notification store, on the tool's service-role connection: the in-memory store fake here). What is
checked for every item:

  * who gets it, at what level, and its words (tests/test_bell_bd_items.py has the feed's view);
  * NEVER INSIDE A BD TRANSACTION: when the store is called, no BD connection is open and the BD
    change is already committed (read back on another connection);
  * a store that fails never fails, or undoes, the BD change (a crash between the two can lose the
    notification, never the change).

    contact given        PATCH /api/bd/contacts/{id} with a new owner_id
    Friday batch built   the Friday worker's tick, and an admin's "Run Friday batch now"
    next step pending    the call summary worker, when a person's own step is still ahead
    Gmail ended          Google refusing the grant on a save (a BD salesperson, or an estimator)
    calls due            the BD read behind the morning list: exactly This Week's open rows

The fixture seed (bd/ops/fixture_seed.py): 1 Avery Quill and 2 Blair Fenn (salespeople), 3 Casey
Moret (assistant), 5 Emery Stoll (admin); 21 Dana Whitlow is Avery's. Everything is made up.
"""
from __future__ import annotations

import contextlib
import threading
import time
import types
from datetime import datetime, timezone

import pytest

import bell
import bell_bd
import notification_store
from bd import calls_due as bd_calls_due
from bd import company_facts
from bd import config as bd_config
from bd import db as bd_dbmod
from bd import gmail_drafts as gd
from bd import weekly_worker
from conftest import FakeClient
from test_bd_call_summary import DANA, MARISA, FakeClaude, accepted, calls, clock, tick  # noqa: F401
from test_bd_gmail_api import (CODE, DANA_CALL, HEADERS, REFRESH, REPLY, claude, come_back,  # noqa: F401
                               connect, google, ok, on, refused, save_url)
from test_bd_gmail_per_person import RILEY, as_person, board_connect  # noqa: F401
from test_bd_weekly_worker import FRIDAY_16, friday, pin_clock, switched_on  # noqa: F401

AVERY, BLAIR, CASEY, EMERY = 1, 2, 3, 5
AVERY_EMAIL, BLAIR_EMAIL = "avery.quill@example.com", "blair.fenn@example.com"
CASEY_EMAIL, EMERY_EMAIL = "casey.moret@example.com", "emery.stoll@example.com"


@pytest.fixture
def bell_store(monkeypatch):
    """The notification store on an in-memory fake, and a watch on BD's connections: each call to
    the store notes how many BD connections were open and runs `probe` (a read on another
    connection) at that moment."""
    store: dict = {}
    fake = FakeClient(store, identity=("notification_events", "notifications"))
    monkeypatch.setattr(notification_store, "get_client", lambda: fake)
    monkeypatch.setattr(bell, "_staff_or_none", lambda: [])
    monkeypatch.delenv("BELL_WORKER_ONLY", raising=False)
    w = types.SimpleNamespace(store=store, calls=[], probe=None, open=0)
    real_connect = bd_dbmod.connect

    @contextlib.contextmanager
    def connect(*a, **k):
        w.open += 1
        try:
            with real_connect(*a, **k) as conn:
                yield conn
        finally:
            w.open -= 1
    monkeypatch.setattr(bd_dbmod, "connect", connect)
    real_record = notification_store.record

    def record(events, *a, **k):
        events = list(events)
        w.calls.append({"open": w.open, "probe": w.probe() if w.probe else None,
                        "types": [e["type"] for e in events]})
        return real_record(events, *a, **k)
    monkeypatch.setattr(notification_store, "record", record)

    def rows(person=None, rule=None):
        evs = {e["id"]: e for e in store.get("notification_events", [])}
        return [dict(r, event=evs[r["event_id"]]) for r in store.get("notifications", [])
                if (person is None or r["person_email"] == person)
                and (rule is None or evs[r["event_id"]]["type"] == rule)]
    w.rows = rows
    return w


def outside_any_bd_transaction(bell_store):
    assert bell_store.calls, "the bell was never told"
    assert all(c["open"] == 0 for c in bell_store.calls), bell_store.calls


def store_down(monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("the data store is down")
    monkeypatch.setattr(notification_store, "record", broken)


# ── a BD contact given to a new salesperson ──────────────────────────────────
def test_giving_a_contact_to_blair_puts_a_normal_item_on_her_bell_after_the_commit(
        bd_seeded, bd_as_user, bd_db, bell_store):
    bell_store.probe = lambda: bd_db.execute("select owner_id from bd.contacts where id = %s",
                                             (DANA,)).fetchone()["owner_id"]

    ok(bd_as_user(CASEY).patch("/api/bd/contacts/%d" % DANA, json={"owner_id": BLAIR}))

    [row] = bell_store.rows()
    assert (row["person_email"], row["level"], row["event"]["type"]) == (
        BLAIR_EMAIL, "normal", "bd_contact_given")
    ev = row["event"]
    assert (ev["subject_kind"], ev["subject_key"]) == ("bd_contact", str(DANA))
    assert ev["data"]["title"] == "Dana Whitlow"
    assert ev["data"]["body"].startswith("Given to you by Casey Moret")
    assert ev["data"]["link"] == "/bd/contact.html?id=%d" % DANA
    assert ev["actor_email"] == CASEY_EMAIL
    outside_any_bd_transaction(bell_store)
    assert bell_store.calls[0]["probe"] == BLAIR, "the hand-over was committed before the bell heard"


def test_a_save_that_does_not_change_the_owner_tells_nobody(bd_seeded, bd_as_user, bell_store):
    ok(bd_as_user(CASEY).patch("/api/bd/contacts/%d" % DANA, json={"owner_id": AVERY}))
    ok(bd_as_user(CASEY).patch("/api/bd/contacts/%d" % DANA, json={"notes": "Gate code at the desk"}))

    assert bell_store.rows() == [] and bell_store.calls == []


def test_taking_a_contact_for_yourself_tells_nobody(bd_seeded, bd_as_user, bell_store):
    ok(bd_as_user(BLAIR).patch("/api/bd/contacts/%d" % DANA, json={"owner_id": BLAIR}))

    assert bell_store.rows() == []


def test_a_hand_over_racing_another_reads_the_owner_the_other_left(bd_seeded, bd_as_user, bell_store):
    """Two people give Dana to Blair at the same moment. The second save waits for the first and
    then sees Blair already owns her, so Blair hears "Given to you" once, not twice. (The first is
    held open here on its own connection, mid-transaction, while the second save runs.)"""
    out = []
    with bd_dbmod.connect() as first:
        first.execute("update contacts set owner_id = %s where id = %s", (BLAIR, DANA))
        second = threading.Thread(target=lambda: out.append(
            bd_as_user(CASEY).patch("/api/bd/contacts/%d" % DANA, json={"owner_id": BLAIR})))
        second.start()
        time.sleep(1.0)
        assert second.is_alive(), "the second save waits on Dana's row"
    second.join(20)

    assert not second.is_alive() and out and out[0].status_code == 200, out
    assert bell_store.rows() == []


def test_a_store_that_fails_never_fails_or_undoes_the_hand_over(bd_seeded, bd_as_user, bd_db,
                                                                 bell_store, monkeypatch):
    store_down(monkeypatch)

    ok(bd_as_user(CASEY).patch("/api/bd/contacts/%d" % DANA, json={"owner_id": BLAIR}))

    assert bd_db.execute("select owner_id from bd.contacts where id = %s",
                         (DANA,)).fetchone()["owner_id"] == BLAIR


# ── the Friday batch built ───────────────────────────────────────────────────
def test_the_friday_worker_tells_each_salesperson_their_list_is_ready(friday, bd_db, bell_store):
    bell_store.probe = lambda: bd_db.execute(
        "select count(*) as n from bd.task_batches where kind = 'friday'"
        " and week_start = '2026-11-09'").fetchone()["n"]

    w = weekly_worker.Worker()
    w.tick()

    built = {b["owner_id"] for b in w.built}
    assert built == {AVERY, BLAIR}
    got = {r["person_email"]: r for r in bell_store.rows(rule="bd_friday_built")}
    assert set(got) == {AVERY_EMAIL, BLAIR_EMAIL}
    assert {r["level"] for r in got.values()} == {"info"}
    avery = got[AVERY_EMAIL]["event"]
    assert (avery["subject_kind"], avery["subject_key"]) == ("bd_week", str(AVERY))
    assert avery["data"]["body"] == "Next week's list, the week of Nov 9, is ready: 5 rows"
    assert avery["actor_kind"] == "system"
    outside_any_bd_transaction(bell_store)
    assert all(c["probe"] == 2 for c in bell_store.calls), "both lists were committed first"
    weekly_worker.Worker().tick()
    assert len(bell_store.rows(rule="bd_friday_built")) == 2, "no batch, no second item"


def test_a_friday_batch_that_fails_for_the_store_is_still_built(friday, bd_db, bell_store,
                                                                monkeypatch):
    store_down(monkeypatch)

    w = weekly_worker.Worker()
    w.tick()

    assert {b["owner_id"] for b in w.built} == {AVERY, BLAIR} and w.failures == 0


def test_an_admin_running_averys_batch_tells_avery_not_the_admin(bd_seeded, bd_as_user,
                                                                  bell_store):
    ok(bd_as_user(EMERY).post("/api/bd/admin/weekly/run", json={"owner": AVERY}))

    [row] = bell_store.rows()
    assert (row["person_email"], row["level"]) == (AVERY_EMAIL, "info")
    assert row["event"]["actor_email"] == EMERY_EMAIL
    assert row["event"]["data"]["body"].startswith("Next week's list, the week of Nov 9, is ready")
    outside_any_bd_transaction(bell_store)


def test_an_admin_building_this_weeks_list_on_a_wednesday_says_this_week(bd_seeded, bd_as_user,
                                                                         bell_store):
    """BD's today is Wednesday 4 Nov 2026 (its own clock, not the tool's): this week is Nov 2."""
    ok(bd_as_user(EMERY).post("/api/bd/admin/weekly/run",
                              json={"owner": AVERY, "week_start": "2026-11-02", "force": True}))

    [row] = bell_store.rows()
    assert row["event"]["data"]["body"].startswith("This week's list, the week of Nov 2, is ready")


# ── a call summary that left a suggested next step pending ───────────────────
def test_a_pending_suggestion_is_an_info_item_for_the_salesperson(calls, bd_db, bd_as_user, bell_store):  # noqa: F811
    iid = calls(DANA, "913-555-0101", them="Sure. Send the sample board and call me next Thursday.")
    reply = {"summary": "Dana wants the sample board.", "outcome": "answered",
             "next_step": {"action": "Call Dana about the sample board", "date": "2026-11-12"}}
    bell_store.probe = lambda: bd_db.execute(
        "select count(*) as n from bd.ai_recommendations where contact_id = %s and status = 'pending'"
        " and action = 'Call Dana about the sample board'", (DANA,)).fetchone()["n"]

    assert tick(FakeClaude(reply))[0]["step"] == "held"
    assert bell_store.rows() == [], "held while the call waits for its check (#1096): no bell yet"
    done = accepted(bd_as_user, [{"interaction_id": iid, "result": "summarized", "step": "held"}])

    assert done[0]["step"] == "pending"
    [row] = bell_store.rows()
    assert (row["person_email"], row["level"], row["event"]["type"]) == (
        AVERY_EMAIL, "info", "bd_next_step_pending")
    assert row["event"]["data"]["body"] == ("The call summary suggests a next step: Call Dana "
                                            "about the sample board. Confirm, change or dismiss it.")
    assert (row["event"]["subject_kind"], row["event"]["subject_key"]) == ("bd_contact", str(DANA))
    outside_any_bd_transaction(bell_store)
    assert bell_store.calls[0]["probe"] == 1, "the suggestion was committed before the bell heard"


PENDING_REPLY = {"summary": "Dana wants the sample board.", "outcome": "answered",
                 "next_step": {"action": "Call Dana about the sample board", "date": "2026-11-12"}}


def test_a_pending_suggestion_goes_to_the_contacts_salesperson_not_whoever_logged_the_call(  # noqa: F811
        calls, bd_db, bd_as_user, bell_store):
    """Casey (an assistant) logs a recorded call on Avery's Dana: the suggestion sits under Avery's
    contact, so it is Avery's to confirm, not Casey's (spec #967: "That salesperson")."""
    iid = calls(DANA, "913-555-0101", them="Sure. Send the sample board and call me next Thursday.")
    bd_db.execute("update bd.interactions set user_id = %s where id = %s", (CASEY, iid))

    assert accepted(bd_as_user, tick(FakeClaude(PENDING_REPLY)), who=EMERY)[0]["step"] == "pending"

    assert [r["person_email"] for r in bell_store.rows()] == [AVERY_EMAIL]


def test_a_pending_suggestion_on_a_contact_with_no_salesperson_goes_to_the_salesperson_who_called(  # noqa: F811
        calls, bd_db, bd_as_user, bell_store):
    iid = calls(DANA, "913-555-0101", them="Sure. Send the sample board and call me next Thursday.")
    bd_db.execute("update bd.contacts set owner_id = null where id = %s", (DANA,))

    assert accepted(bd_as_user, tick(FakeClaude(PENDING_REPLY)), who=EMERY)[0]["step"] == "pending"

    assert [r["person_email"] for r in bell_store.rows()] == [AVERY_EMAIL]
    assert iid


def test_a_pending_suggestion_with_no_salesperson_at_all_tells_nobody(calls, bd_db, bd_as_user,  # noqa: F811
                                                                     bell_store):
    iid = calls(DANA, "913-555-0101", them="Sure. Send the sample board and call me next Thursday.")
    bd_db.execute("update bd.contacts set owner_id = null where id = %s", (DANA,))
    bd_db.execute("update bd.interactions set user_id = %s where id = %s", (CASEY, iid))

    assert accepted(bd_as_user, tick(FakeClaude(PENDING_REPLY)), who=EMERY)[0]["step"] == "pending"

    assert bell_store.rows() == []


def test_a_next_step_the_ai_set_itself_is_not_an_item(calls, bd_as_user, bell_store):  # noqa: F811
    calls(MARISA)
    reply = {"summary": "Marisa wants the spec sheet.", "outcome": "answered",
             "next_step": {"action": "Call Marisa", "date": "2026-11-16"}}

    done = accepted(bd_as_user, tick(FakeClaude(reply)))

    assert done[0]["step"] == "confirmed" and bell_store.rows() == []


def test_a_summary_that_fails_for_the_store_is_still_written(calls, bd_db, bell_store,  # noqa: F811
                                                             monkeypatch):
    iid = calls(DANA, "913-555-0101")
    store_down(monkeypatch)
    reply = {"summary": "Dana talked about the floor.", "outcome": "answered",
             "next_step": {"action": "Call Dana", "date": "2026-11-12"}}

    done = tick(FakeClaude(reply))

    assert done[0]["result"] == "summarized"
    assert bd_db.execute("select summary from bd.interactions where id = %s",
                         (iid,)).fetchone()["summary"] == "Dana talked about the floor."


# ── a Gmail connection that ended ────────────────────────────────────────────
def test_google_ending_a_salespersons_grant_is_a_normal_item_for_them(on, bd_as_user, bd_client,  # noqa: F811
                                                                       bd_db, bell_store):
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)
    on["google"].revoked.add(REFRESH)
    bell_store.probe = lambda: bd_db.execute(
        "select disconnected_reason from bd.gmail_connections where email = %s",
        (AVERY_EMAIL,)).fetchone()["disconnected_reason"]

    refused(avery.post(save_url(DANA_CALL), json=REPLY), 409, gd.ENDED)
    refused(avery.post(save_url(DANA_CALL), json=REPLY), 409, gd.ENDED)

    [row] = bell_store.rows()
    assert (row["person_email"], row["level"], row["event"]["type"]) == (
        AVERY_EMAIL, "normal", "gmail_ended")
    assert row["event"]["data"]["link"] == "/bd/"
    outside_any_bd_transaction(bell_store)
    assert bell_store.calls[0]["probe"] == "expired"


def test_disconnecting_your_own_gmail_is_not_an_item(on, bd_as_user, bd_client, bell_store):  # noqa: F811
    avery = bd_as_user(AVERY)
    connect(bd_client, avery)

    ok(avery.post("/api/bd/gmail/disconnect"))

    assert bell_store.rows() == []


def test_an_estimators_ended_grant_goes_to_the_estimator(on, bd_client, as_person, bell_store):  # noqa: F811
    on["google"].email = RILEY                    # the Google account that said yes is Riley's own
    board_connect(as_person(RILEY), bd_client)
    on["google"].revoked.add(REFRESH)

    with pytest.raises(Exception) as ended:
        gd.make_draft({"id": None, "email": RILEY, "name": "Riley Park"},
                      {"contact_name": "Dana", "contact_email": "dana@example.com"}, "Hello", "Body")

    assert getattr(ended.value, "status", None) == 409, repr(ended.value)
    assert ended.value.message == gd.ENDED, ended.value.message
    [row] = bell_store.rows()
    assert (row["person_email"], row["level"]) == (RILEY, "normal")
    assert row["event"]["data"]["link"] == "/portal.html"


def test_an_ended_grant_on_a_turned_off_bd_login_sends_them_to_the_board(on, bd_client, bd_db,  # noqa: F811
                                                                         as_person, bell_store):
    """An estimator who once had a BD login, now turned off, cannot open the BD CRM: their ended
    Gmail sends them to the board's Follow-up tab, where they can connect again."""
    login = bd_db.execute("insert into bd.users (email, name, role, active) values (%s, 'Riley Park',"
                          " 'salesperson', false) returning id", (RILEY,)).fetchone()["id"]
    on["google"].email = RILEY
    board_connect(as_person(RILEY), bd_client)
    on["google"].revoked.add(REFRESH)

    with pytest.raises(Exception):
        gd.make_draft({"id": login, "email": RILEY, "name": "Riley Park"},
                      {"contact_name": "Dana", "contact_email": "dana@example.com"}, "Hello", "Body")

    [row] = bell_store.rows()
    assert row["event"]["data"]["link"] == "/portal.html"


# ── the calls due behind the morning list ────────────────────────────────────
def _open_rows_on_this_week(bd_as_user, who):
    week = ok(bd_as_user(who).get("/api/bd/week"))["week"]
    return [r["company"]["name"] for r in week["rows"] if r["status"] == "open"]


def test_the_calls_due_are_this_weeks_open_rows_for_every_active_salesperson(bd_seeded, bd_db,
                                                                              bd_as_user):
    day = bd_seeded["today"]

    got = {r["owner_id"]: r for r in bd_calls_due.calls_due(bd_db, day)}

    assert set(got) <= {AVERY, BLAIR, 7}
    assert 7 not in got, "a turned-off salesperson gets no list"
    for who, email in ((AVERY, AVERY_EMAIL), (BLAIR, BLAIR_EMAIL)):
        want = _open_rows_on_this_week(bd_as_user, who)
        if want:
            assert got[who]["email"] == email
            assert got[who]["companies"] == want, "the same rows, in This Week's order"
        else:
            assert who not in got or got[who]["companies"] == []
    assert any(r["companies"] for r in got.values()), "the seed has calls due, so this proves something"


def test_a_turned_off_salesperson_gets_no_list(bd_seeded, bd_db):
    """Gale Ward (7) is a salesperson whose login is turned off. Given Avery's open week, Gale gets no
    list; turned back on, the same week is Gale's list (so the first check can fail)."""
    day = bd_seeded["today"]
    bd_db.execute("update bd.task_batches set owner_id = 7 where owner_id = %s", (AVERY,))

    assert 7 not in {r["owner_id"] for r in bd_calls_due.calls_due(bd_db, day)}
    bd_db.execute("update bd.users set active = true where id = 7")
    assert 7 in {r["owner_id"] for r in bd_calls_due.calls_due(bd_db, day)}


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, sql, params):
        return self

    def fetchall(self):
        return self.rows


def _task(batch_id, company_id, name, kind="maintenance", status="open"):
    return {"owner_id": AVERY, "email": AVERY_EMAIL, "name": "Avery Quill", "kind": kind,
            "batch_id": batch_id, "status": status, "company_id": company_id, "company_name": name}


def test_a_maintenance_company_on_two_lists_of_the_week_is_one_call():
    """This Week groups a company's maintenance tasks of every list of the week into one "Due now"
    row, so the morning list counts it once (the page and the list share one rule)."""
    conn = _Rows([_task(1, 9, "Prairie Ridge LLC"), _task(2, 9, "Prairie Ridge LLC"),
                  _task(1, 10, "Cottonwood Paving", kind="followup"),
                  _task(2, 10, "Cottonwood Paving", kind="followup")])

    [got] = bd_calls_due.calls_due(conn, "2026-11-04")

    assert got["companies"] == ["Prairie Ridge LLC", "Cottonwood Paving", "Cottonwood Paving"]


def test_the_morning_list_and_this_week_group_rows_by_the_same_rule():
    from bd.routers import week
    assert week._row_key is company_facts.row_key
    assert bd_calls_due.row_key is company_facts.row_key


def test_a_row_marked_done_is_not_due(bd_seeded, bd_db, bd_as_user):
    day = bd_seeded["today"]
    week = ok(bd_as_user(AVERY).get("/api/bd/week"))["week"]
    first = next(r for r in week["rows"] if r["status"] == "open")
    before = next(r for r in bd_calls_due.calls_due(bd_db, day) if r["owner_id"] == AVERY)

    ok(bd_as_user(AVERY).post("/api/bd/tasks/%d/done" % first["id"], json={}))

    after = next((r for r in bd_calls_due.calls_due(bd_db, day) if r["owner_id"] == AVERY),
                 {"companies": []})
    assert first["company"]["name"] in before["companies"]
    assert first["company"]["name"] not in after["companies"]


def test_the_morning_list_from_the_real_bd_database_reaches_the_salesperson(bd_seeded, bd_db,
                                                                             bell_store,
                                                                             monkeypatch):
    monkeypatch.setattr(bd_config, "BD_ENABLED", True)
    day = bd_seeded["today"]                                     # Wednesday 4 Nov 2026
    now = datetime(day.year, day.month, day.day, 14, 0, tzinfo=timezone.utc)   # 8 AM Central

    bell_bd.calls_due(now)

    want = {r["email"] for r in bd_calls_due.calls_due(bd_db, day) if r["companies"]}
    got = {r["person_email"] for r in bell_store.rows(rule="bd_calls_due")}
    assert got == want and want
    assert {r["level"] for r in bell_store.rows(rule="bd_calls_due")} == {"normal"}
    outside_any_bd_transaction(bell_store)
