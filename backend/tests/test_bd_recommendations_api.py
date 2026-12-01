"""A suggested next step, decided by a person (#848): POST /api/bd/recommendations/{id}/confirm and
/dismiss, the Use it and Dismiss under a person's step (the call summary's Option B) and the after-a-
call sheet's Confirm. Against the real app and a real Postgres.

    confirm   {} takes the suggestion as it is (status confirmed), an edited action or date makes it
              changed; either way it becomes the contact's next step, "promised" also sets the promise,
              and every other suggestion still waiting on the contact is set aside
    dismiss   the suggestion is set aside; the contact's step stays as it was
    both      a decided suggestion is 409, an unknown one 404, a bad field 400

The fixture seed (bd/ops/fixture_seed.py), its business day Wed 2026-11-04:
    1 Avery Quill (salesperson)
    21 Dana Whitlow: her own step "Send the epoxy sample board" on Fri 2026-11-06, a promise for
       Thu 2026-11-05, and a pending AI suggestion 401 "Send the spring schedule" for 2026-11-06
    402: Marisa's suggestion, already confirmed
Everything is made up.
"""
from __future__ import annotations

import datetime as dt

AVERY = 1
DANA = 21
PENDING, DECIDED = 401, 402
CONFIRM = "/api/bd/recommendations/%s/confirm"
DISMISS = "/api/bd/recommendations/%s/dismiss"


def ok(r):
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True, body
    return body


def step(bd_db, cid=DANA):
    return dict(bd_db.execute("select next_step, next_step_date, promised_date from bd.contacts where id = %s",
                              (cid,)).fetchone())


def rec(bd_db, rid):
    return bd_db.execute("select * from bd.ai_recommendations where id = %s", (rid,)).fetchone()


def add_pending(bd_db, action="Try Dana again", source="fallback"):
    return bd_db.execute(
        "insert into bd.ai_recommendations (contact_id, interaction_id, action, due_date, reason, source, status)"
        " values (%s, 101, %s, '2026-11-09', 'Voicemail.', %s, 'pending') returning id",
        (DANA, action, source)).fetchone()["id"]


def test_confirm_as_it_is_makes_it_the_contacts_next_step(bd_seeded, bd_db, bd_as_user):
    other = add_pending(bd_db)
    got = ok(bd_as_user(AVERY).post(CONFIRM % PENDING, json={}))
    r = got["recommendation"]
    assert (r["id"], r["status"], r["action"], r["due_date"]) == (PENDING, "confirmed", "Send the spring schedule",
                                                                  "2026-11-06")
    assert r["decided_by"] == {"id": AVERY, "name": "Avery Quill"} and r["decided_at"]
    assert got["contact"] == {"id": DANA, "next_step": "Send the spring schedule", "next_step_date": "2026-11-06",
                              "promised_date": "2026-11-05"}, "her promise for another day stays"
    assert step(bd_db)["next_step"] == "Send the spring schedule"
    # Nothing else waits: the card leaves its suggestion state.
    assert (rec(bd_db, other)["status"], rec(bd_db, other)["decided_by"]) == ("dismissed", None)
    assert ok(bd_as_user(AVERY).get("/api/bd/contacts/%d" % DANA))["pending_recommendation"] is None


def test_confirm_with_changes_is_changed_and_promised_sets_the_promise(bd_seeded, bd_db, bd_as_user):
    got = ok(bd_as_user(AVERY).post(CONFIRM % PENDING, json={"action": "  Call Dana about the schedule ",
                                                             "due_date": "2026-11-12", "promised": True}))
    r = got["recommendation"]
    assert (r["status"], r["action"], r["due_date"]) == ("changed", "Call Dana about the schedule", "2026-11-12")
    assert step(bd_db) == {"next_step": "Call Dana about the schedule", "next_step_date": dt.date(2026, 11, 12),
                           "promised_date": dt.date(2026, 11, 12)}


def test_confirm_drops_a_promise_that_went_with_the_step_it_replaces(bd_seeded, bd_db, bd_as_user):
    bd_db.execute("update bd.contacts set promised_date = next_step_date where id = %s", (DANA,))
    ok(bd_as_user(AVERY).post(CONFIRM % PENDING, json={"due_date": "2026-11-20"}))
    assert step(bd_db)["promised_date"] is None


def test_dismiss_sets_it_aside_and_the_step_stays(bd_seeded, bd_db, bd_as_user):
    before = step(bd_db)
    got = ok(bd_as_user(AVERY).post(DISMISS % PENDING, json={}))
    r = got["recommendation"]
    assert (r["id"], r["status"]) == (PENDING, "dismissed")
    assert r["decided_by"] == {"id": AVERY, "name": "Avery Quill"} and r["decided_at"]
    assert step(bd_db) == before
    assert ok(bd_as_user(AVERY).get("/api/bd/contacts/%d" % DANA))["pending_recommendation"] is None


def test_a_decided_suggestion_is_409_and_changes_nothing(bd_seeded, bd_db, bd_as_user):
    before = step(bd_db)
    for path in (CONFIRM, DISMISS):
        r = bd_as_user(AVERY).post(path % DECIDED, json={})
        assert r.status_code == 409 and r.json()["message"] == "That suggestion was already decided.", r.text
    ok(bd_as_user(AVERY).post(DISMISS % PENDING, json={}))
    r = bd_as_user(AVERY).post(CONFIRM % PENDING, json={})
    assert r.status_code == 409, r.text
    assert step(bd_db) == before and rec(bd_db, PENDING)["status"] == "dismissed"


def test_an_unknown_suggestion_is_404(bd_seeded, bd_as_user):
    for path in (CONFIRM, DISMISS):
        for rid in ("99999", "abc"):
            r = bd_as_user(AVERY).post(path % rid, json={})
            assert r.status_code == 404 and r.json()["message"] == "That suggestion does not exist.", r.text


def test_bad_fields_are_400_and_change_nothing(bd_seeded, bd_db, bd_as_user):
    before = step(bd_db)
    for body, field in (({"due_date": "12/11/2026"}, "due_date"), ({"due_date": 5}, "due_date"),
                        ({"action": "   "}, "action"), ({"action": 7}, "action"), ({"action": "x" * 501}, "action"),
                        ({"promised": "yes"}, "promised"), ([1], "body")):
        r = bd_as_user(AVERY).post(CONFIRM % PENDING, json=body)
        assert r.status_code == 400 and field in r.json().get("fields", {}), (body, r.text)
    assert step(bd_db) == before and rec(bd_db, PENDING)["status"] == "pending"


def test_a_suggestion_with_no_day_sets_a_step_with_no_day(bd_seeded, bd_db, bd_as_user):
    bd_db.execute("update bd.ai_recommendations set due_date = null where id = %s", (PENDING,))
    got = ok(bd_as_user(AVERY).post(CONFIRM % PENDING, json={}))
    assert got["recommendation"]["status"] == "confirmed"
    assert (got["contact"]["next_step"], got["contact"]["next_step_date"]) == ("Send the spring schedule", None)
