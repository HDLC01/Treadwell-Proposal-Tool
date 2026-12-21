"""Delete a contact for good: DELETE /api/bd/contacts/{id} (#853).

The owner's decisions (2026-12-02), each tested here:
  * WHO. The salesperson who owns the contact, and any admin or the super admin. Everyone else is 403
    and nothing changes. An unknown contact, or one already deleted, is 404.
  * WHAT GOES, in one transaction: the contact and everything that belongs only to them: their logged
    calls and notes, a recorded call's transcript and summary bookkeeping, AI and usual-rule
    suggestions, their This Week task, call intents, missed-call drafts, their timeline's events, an
    unknown call that was attached to one of their calls, and any duplicate flag on someone else that
    points at them. The company stays, even with nobody left, and its other people are untouched.
    Company counts and dates (people, last live talk) are worked out from the people who are left.
  * ONE RECORD STAYS: one audit line, "<who> deleted <name> (<company>) on <date>", with no contact
    (the contact is gone), and nothing else about them. No log line names them.
  * THE PAGES' FLAG. /api/bd/me's can.delete_contact (a salesperson and the admins) with the owner rule
    (an admin any contact, a salesperson their own) is exactly what the route lets through.

On the fixture seed (bd/ops/fixture_seed.py, Wed 2026-11-04). Dana Whitlow (21, Avery's, the only person
at Prairie Ridge Builders LLC, company 10) has two logged calls (101, 102), the open follow-up 302 on
Avery's list, the pending suggestion 401, and D. Whitlow (33, Blair's) is flagged as her possible
duplicate. The tests add a recorded call and the rest by SQL. Everything is made up: example.com
emails, 555-01xx phones.

What else the delete reaches (the #853 review):
  * The id-only audit rows about her (a call of hers an admin deleted earlier, a next step the call
    summary set) go too: the delete's own line names her with her id, so they would lead back to her.
  * A "Not a duplicate" line on someone else's timeline that named her keeps the event, not her name.
  * A company merge that moved her can still be undone; the people still at the survivor go back.
  * A recording that arrives for one of her unused Call clicks after the delete is dropped, not kept
    as an unknown call with her words.
"""
from __future__ import annotations

import datetime as dt
import logging

import pytest

from bd import auth as bd_auth
from bd import bizdate
from test_bd_shared_helpers_js import one as run_bd_helper

AVERY, BLAIR, CASEY, DEVON, EMERY, FRANKIE = 1, 2, 3, 4, 5, 6
DANA, RORY, LENA, SAM, WES, DUPE = 21, 22, 27, 28, 32, 33
PRAIRIE, BLUESTEM = 10, 16
UID = {"salesperson": AVERY, "assistant": CASEY, "manager": DEVON, "admin": EMERY, "super_admin": FRANKIE}
YOUR_ROLE = "Your role can't do that."
ONLY_YOUR_OWN = "You can delete only your own contacts."
NOT_FOUND = "That contact does not exist."
RECORDER = "treadwell-recorder"


def url(cid):
    return "/api/bd/contacts/%s" % cid


def count(db, sql, params=()):
    return db.execute("select count(*)::integer as n from " + sql, params).fetchone()["n"]


def give_dana_a_recorded_call(db):
    """A call the Call recorder filed on Dana (its intent used, its summary done, its upload's integration
    event), an unknown call attached to it by hand, a suggestion from it, a missed-call draft, another
    Call click not used yet, and a "confirmed" event on her timeline. Returns the call's id."""
    iid = db.execute(
        "insert into bd.interactions (contact_id, kind, direction, outcome, occurred_at, duration_s, summary,"
        " transcript, provider, external_id, user_id) values (%s, 'call', 'out', 'answered',"
        " '2026-11-03 15:00:00+00', 240, 'Made-up summary.', 'Avery: hello. Dana: hi.', %s, '1:rc-853', %s)"
        " returning id", (DANA, RECORDER, AVERY)).fetchone()["id"]
    db.execute("insert into bd.call_intents (user_id, contact_id, phone, created_at, used_at, recorder_call_id,"
               " interaction_id) values (%s, %s, '913-555-0101', '2026-11-03 14:59:00+00',"
               " '2026-11-03 15:05:00+00', 'rc-853', %s)", (AVERY, DANA, iid))
    db.execute("insert into bd.call_intents (user_id, contact_id, phone) values (%s, %s, '913-555-0101')",
               (AVERY, DANA))
    db.execute("insert into bd.call_summary_runs (interaction_id, attempts, done_at) values (%s, 1, bd_now())", (iid,))
    db.execute("insert into bd.integration_events (provider, event_id, event_type, result, interaction_id, payload)"
               " values (%s, '1:rc-853', 'recorded_call', 'interaction_created', %s, '{\"outcome\": \"answered\"}')",
               (RECORDER, iid))
    db.execute("insert into bd.unmatched_calls (provider, external_id, kind, direction, from_e164, occurred_at,"
               " transcript, status, attached_interaction_id, handled_by, handled_at) values ('quo', 'QX-853',"
               " 'call', 'in', '+19135550101', '2026-11-03 15:00:00+00', 'Made-up words.', 'attached', %s, %s,"
               " bd_now())", (iid, CASEY))
    db.execute("insert into bd.ai_recommendations (contact_id, interaction_id, action, due_date, reason, source)"
               " values (%s, %s, 'Send the made-up price', '2026-11-09', 'Asked on the call.', 'ai')", (DANA, iid))
    db.execute("insert into bd.followup_drafts (contact_id, interaction_id, channel, to_address, body, source)"
               " values (%s, 102, 'sms', '+19135550101', 'Sorry we missed you.', 'fallback')", (DANA,))
    db.execute("insert into bd.events (kind, actor_id, contact_id) values ('confirmed', %s, %s)", (AVERY, DANA))
    # The two audit rows that carry her only by id, as interactions.py and call_summary.py write them,
    # and one about somebody else that stays.
    db.execute("insert into bd.events (kind, actor_id, contact_id, data) values ('interaction_deleted', %s, null,"
               " jsonb_build_object('interaction_id', 990, 'contact_id', %s, 'kind', 'call',"
               " 'occurred_at', '2026-10-01T10:00:00-05:00'))", (EMERY, DANA))
    db.execute("insert into bd.events (kind, actor_id, contact_id, data) values ('next_step_set_by_ai', null, null,"
               " jsonb_build_object('contact_id', %s, 'interaction_id', %s, 'recommendation_id', 401,"
               " 'due_date', '2026-11-09'))", (DANA, iid))
    db.execute("insert into bd.events (kind, actor_id, contact_id, data) values ('interaction_deleted', %s, null,"
               " jsonb_build_object('interaction_id', 991, 'contact_id', %s, 'kind', 'note',"
               " 'occurred_at', '2026-10-02T10:00:00-05:00'))", (EMERY, RORY))
    return iid


def id_only_rows(db, cid):
    return count(db, "bd.events where contact_id is null and kind <> 'contact_deleted'"
                     " and data->>'contact_id' = %s", (str(cid),))


def ids_of(body):
    """Every contact id an answer names: a person's or contact's `id`, and every `contact_id`."""
    out = []

    def walk(x):
        if isinstance(x, dict):
            if "name" in x and ("email" in x or "phone" in x or "company" in x) and isinstance(x.get("id"), int):
                out.append(x["id"])
            for k, v in x.items():
                if k in ("contact_id", "duplicate_of") and isinstance(v, int):
                    out.append(v)
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(body)
    return out


def snapshot_others(db, cid):
    """Everything that is not the contact's: the other people (their duplicate flag aside), companies,
    calls, tasks, suggestions, drafts, call intents and events."""
    q = {
        "contacts": "select * from bd.contacts where id <> %(c)s order by id",
        "companies": "select * from bd.companies order by id",
        "interactions": "select * from bd.interactions where contact_id <> %(c)s order by id",
        "tasks": "select * from bd.tasks where contact_id <> %(c)s order by id",
        "batches": "select * from bd.task_batches order by id",
        "recs": "select * from bd.ai_recommendations where contact_id <> %(c)s order by id",
        "drafts": "select * from bd.followup_drafts where contact_id <> %(c)s order by id",
        "intents": "select * from bd.call_intents where contact_id <> %(c)s order by id",
        "events": "select * from bd.events where contact_id is distinct from %(c)s and kind <> 'contact_deleted'"
                  " and (contact_id is not null or data->>'contact_id' is distinct from %(c)s::text) order by id",
        "unmatched": "select * from bd.unmatched_calls where status <> 'attached' order by id",
    }
    out = {}
    for k, sql in q.items():
        rows = [dict(r) for r in db.execute(sql, {"c": cid}).fetchall()]
        if k == "contacts":
            for r in rows:
                if r["duplicate_of"] == cid:          # the flag goes with them, checked on its own
                    r["duplicate_of"], r["duplicate_reason"] = None, None
        out[k] = rows
    return out


# ── the owner deletes, and everything of theirs goes ──────────────────────────────────────────────
def test_the_owner_deletes_a_contact_and_everything_that_was_only_theirs(bd_seeded, bd_as_user, bd_db, caplog):
    iid = give_dana_a_recorded_call(bd_db)
    before = snapshot_others(bd_db, DANA)
    assert id_only_rows(bd_db, DANA) == 2
    events_before = count(bd_db, "bd.events where contact_id is distinct from %s", (DANA,)) - 2
    unused = bd_db.execute("select id from bd.call_intents where contact_id = %s and used_at is null",
                           (DANA,)).fetchone()["id"]
    caplog.set_level(logging.DEBUG)

    r = bd_as_user(AVERY).delete(url(DANA))

    assert (r.status_code, r.json()) == (200, {"ok": True, "deleted": DANA}), r.text
    assert count(bd_db, "bd.contacts where id = %s", (DANA,)) == 0
    assert count(bd_db, "bd.interactions where contact_id = %s", (DANA,)) == 0      # 101, 102 and the recording
    assert count(bd_db, "bd.call_summary_runs where interaction_id = %s", (iid,)) == 0
    assert count(bd_db, "bd.call_intents where contact_id = %s", (DANA,)) == 0
    assert count(bd_db, "bd.tasks where contact_id = %s", (DANA,)) == 0              # 302, this week's
    assert count(bd_db, "bd.ai_recommendations where contact_id = %s", (DANA,)) == 0  # 401 and the AI one
    assert count(bd_db, "bd.followup_drafts where contact_id = %s", (DANA,)) == 0
    assert count(bd_db, "bd.events where contact_id = %s", (DANA,)) == 0
    assert id_only_rows(bd_db, DANA) == 0                                            # the audit rows by id
    assert count(bd_db, "bd.unmatched_calls where external_id = 'QX-853'") == 0       # its words were hers
    # The upload's receipt stays (it holds no word of the call and keeps a resend from being filed
    # again), no longer pointing at a call.
    ev = bd_db.execute("select interaction_id from bd.integration_events where event_id = '1:rc-853'").fetchone()
    assert ev == {"interaction_id": None}
    # D. Whitlow is no longer flagged as her duplicate, and is otherwise the same person.
    dupe = bd_db.execute("select duplicate_of, duplicate_reason from bd.contacts where id = %s", (DUPE,)).fetchone()
    assert dupe == {"duplicate_of": None, "duplicate_reason": None}
    # The company stays with nobody left; nothing else changed.
    assert snapshot_others(bd_db, DANA) == before
    assert bd_db.execute("select name from bd.companies where id = %s", (PRAIRIE,)).fetchone() == \
        {"name": "Prairie Ridge Builders LLC"}
    # Exactly one audit line, with no contact, naming who, the name, the company and the day.
    assert count(bd_db, "bd.events") == events_before + 1
    line = bd_db.execute("select kind, actor_id, contact_id, detail, data from bd.events"
                         " where kind = 'contact_deleted'").fetchall()
    assert [dict(x) for x in line] == [{
        "kind": "contact_deleted", "actor_id": AVERY, "contact_id": None,
        "detail": "Avery Quill deleted Dana Whitlow (Prairie Ridge Builders LLC) on Nov 4, 2026",
        "data": {"contact_id": DANA, "company_id": PRAIRIE, "call_intents": [unused]}}]
    assert count(bd_db, "bd.events where kind <> 'contact_deleted' and (detail ~* 'Dana|Whitlow'"
                        " or data::text ~* 'Dana|Whitlow')") == 0
    # Nothing logged names her or how to reach her.
    for word in ("Dana", "Whitlow", "555-0101", "5550101", "prairieridge"):
        assert word not in caplog.text, word


def test_after_the_delete_the_person_is_nowhere(bd_seeded, bd_as_user):
    """Contacts, the BD accounts list, search, This Week, the company page and the duplicates."""
    c = bd_as_user(AVERY)
    assert c.delete(url(DANA)).status_code == 200
    assert c.get(url(DANA)).status_code == 404
    assert c.get(url(DANA) + "/interactions").status_code == 404
    reads = ["/api/bd/contacts?limit=500", "/api/bd/contacts?archived=true", "/api/bd/contacts?duplicates=true",
             "/api/bd/contacts/accounts?limit=500", "/api/bd/contacts/search?q=dana",
             "/api/bd/contacts/search?q=913-555-0101", "/api/bd/week", "/api/bd/companies/%d" % PRAIRIE,
             "/api/bd/contacts/duplicates?company=Prairie+Ridge+Builders+LLC&phone=913-555-0101"]
    for path in reads:
        r = c.get(path)
        assert r.status_code == 200, (path, r.text)
        assert "Dana Whitlow" not in r.text, path
        assert DANA not in ids_of(r.json()), path
    assert c.get("/api/bd/companies/%d" % PRAIRIE).json()["contacts"] == []
    assert [t for t in c.get("/api/bd/week").json()["week"]["tasks"] if t["id"] == 302] == []
    # D. Whitlow's flag went with her: the Possible duplicates list is empty.
    assert c.get("/api/bd/contacts?duplicates=true").json()["total"] == 0


def test_the_company_counts_are_worked_out_without_them(bd_seeded, bd_as_user, bd_db):
    """Bluestem Logistics (16): Lena (27, Avery's) talked live Nov 3, Sam (28, Blair's) Oct 1. Without Lena
    the account has two people and its last live talk is Sam's."""
    bd_db.execute("insert into bd.interactions (contact_id, kind, direction, outcome, occurred_at, user_id) values"
                  " (%s, 'call', 'out', 'answered', '2026-11-03 15:00:00+00', %s),"
                  " (%s, 'call', 'out', 'answered', '2026-10-01 15:00:00+00', %s)", (LENA, AVERY, SAM, BLAIR))

    def bluestem():
        items = bd_as_user(AVERY).get("/api/bd/contacts/accounts?limit=500").json()["items"]
        a = [x for x in items if x["id"] == BLUESTEM][0]
        return a["people_count"], a["last_live_at"], [p["id"] for p in a["people"]]

    assert bluestem() == (3, "2026-11-03T09:00:00-06:00", [29, LENA, SAM])
    assert bd_as_user(AVERY).delete(url(LENA)).status_code == 200
    assert bluestem() == (2, "2026-10-01T10:00:00-05:00", [29, SAM])


def test_an_archived_contact_can_be_deleted_for_good(bd_seeded, bd_as_user, bd_db):
    """#1017: Dana's company is archived; Delete for good still works on her."""
    assert bd_as_user(AVERY).post("/api/bd/contacts/accounts/10/archive", json={}).status_code == 200
    assert bd_as_user(AVERY).delete(url(DANA)).status_code == 200
    assert count(bd_db, "bd.contacts where id = %s", (DANA,)) == 0
    assert count(bd_db, "bd.events where kind = 'contact_deleted'") == 1


def test_a_not_a_duplicate_line_on_someone_else_keeps_the_event_but_not_her_name(bd_seeded, bd_as_user, bd_db):
    """D. Whitlow (33) was marked "not a duplicate" of Dana before she was deleted: D. Whitlow's timeline
    keeps the event, and neither its words nor its data lead back to her."""
    r = bd_as_user(CASEY).patch(url(DUPE), json={"duplicate_of": None})
    assert r.status_code == 200, r.text
    q = "select id, detail, data from bd.events where kind = 'duplicate_cleared' and contact_id = %s"
    was = bd_db.execute(q, (DUPE,)).fetchone()
    assert (was["detail"], was["data"]) == ("Was flagged with Dana Whitlow", {"duplicate_of": DANA})
    assert bd_as_user(AVERY).delete(url(DANA)).status_code == 200
    now = bd_db.execute(q, (DUPE,)).fetchone()
    assert (now["id"], now["detail"], now["data"]) == (was["id"], "Was flagged with a contact who was later deleted",
                                                       {})
    assert count(bd_db, "bd.events where kind <> 'contact_deleted' and (detail ~* 'Dana|Whitlow'"
                        " or data::text ~* 'Dana|Whitlow')") == 0
    timeline = bd_as_user(EMERY).get(url(DUPE) + "/interactions")
    assert timeline.status_code == 200, timeline.text
    assert "Dana" not in timeline.text and "deleted" in timeline.text, timeline.text


def test_a_company_merge_that_moved_them_can_still_be_undone(bd_seeded, bd_as_user, bd_db):
    """Prairie Ridge Builders LLC (10) is merged into Prairie Ridge Builders, Inc. (11) with Dana and a
    made-up Nell Brandt; Dana is then deleted. Undo still works and Nell goes back to 10."""
    nell = bd_db.execute("insert into bd.contacts (company_id, name, owner_id, category) values (%s,"
                         " 'Nell Brandt', %s, 'bd') returning id", (PRAIRIE, AVERY)).fetchone()["id"]
    casey = bd_as_user(CASEY)
    r = casey.post("/api/bd/contacts/accounts/%d/merge" % PRAIRIE, json={"into": 11, "name_from": 11})
    assert r.status_code == 200, r.text
    mid = r.json()["merge"]["id"]
    assert bd_as_user(AVERY).delete(url(DANA)).status_code == 200
    r = casey.post("/api/bd/contacts/accounts/merges/%d/undo" % mid, json={})
    assert r.status_code == 200, r.text
    assert bd_db.execute("select company_id from bd.contacts where id = %s", (nell,)).fetchone() == \
        {"company_id": PRAIRIE}
    assert bd_db.execute("select merged_into from bd.companies where id = %s", (PRAIRIE,)).fetchone() == \
        {"merged_into": None}


# ── a recording that arrives after the delete ─────────────────────────────────────────────────────
def _recording(call_id, intent_id):
    """A finished recording, as the Windows recorder sends it (made-up words)."""
    now = bizdate.now_central().replace(microsecond=0)
    return {"recorder_call_id": call_id, "intent_id": intent_id,
            "started_at": (now - dt.timedelta(seconds=100)).isoformat(),
            "ended_at": (now - dt.timedelta(seconds=5)).isoformat(),
            "segments": [{"speaker": "me", "start": 0.5, "end": 3.0, "text": "Hi Dana, it's Avery at Treadwell."},
                         {"speaker": "them", "start": 3.2, "end": 9.0, "text": "Oh hi Avery. Call me later."}],
            "speech_seconds": {"me": 12.0, "them": 31.6}}


def test_a_recording_of_their_call_that_arrives_after_the_delete_is_not_kept(bd_seeded, bd_as_user, bd_client,
                                                                             bd_db):
    """Avery clicks Call on Dana, deletes Dana, then the recorder (which sends after the call ends, or
    later when it was offline) uploads that call. It is dropped: no unknown call, no transcript."""
    made = bd_as_user(FRANKIE).post("/api/bd/admin/recorder-keys", json={"user_id": AVERY, "label": "Test PC"})
    assert made.status_code == 200, made.text
    auth = {"Authorization": "Bearer " + made.json()["key"]}
    r = bd_as_user(AVERY).post(url(DANA) + "/call-intents", json={"phone": "913-555-0101"})
    assert r.status_code == 200, r.text
    intent = r.json()["call_intent"]["id"]
    assert bd_as_user(AVERY).delete(url(DANA)).status_code == 200
    unmatched = count(bd_db, "bd.unmatched_calls")

    for again in (False, True):                               # a resend answers the same
        r = bd_client.post("/api/bd/recorder/calls", headers=auth, json=_recording("PC1-853", intent))
        assert r.status_code == 200, r.text
        body = r.json()
        assert (body["result"], body["duplicate"], body["interaction_id"], body["unmatched_call_id"]) == \
            ("ignored", again, None, None), body
    assert count(bd_db, "bd.unmatched_calls") == unmatched
    assert count(bd_db, "bd.interactions where provider = 'treadwell-recorder'") == 0
    ev = bd_db.execute("select result, interaction_id, payload::text as p from bd.integration_events"
                       " where provider = 'treadwell-recorder'").fetchone()
    assert (ev["result"], ev["interaction_id"]) == ("ignored", None)
    assert "Dana" not in ev["p"] and "Call me" not in ev["p"]
    # An intent the CRM never had still lands in the unknown calls, as before.
    r = bd_client.post("/api/bd/recorder/calls", headers=auth, json=_recording("PC1-854", intent + 1000))
    assert r.json()["result"] == "unmatched", r.text


# ── who ───────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("who,words", [(BLAIR, ONLY_YOUR_OWN), (CASEY, YOUR_ROLE), (DEVON, YOUR_ROLE)],
                         ids=["another salesperson", "the assistant", "the manager"])
def test_anyone_but_the_owner_and_the_admins_is_refused_and_nothing_changes(bd_seeded, bd_as_user, bd_db, who,
                                                                           words):
    give_dana_a_recorded_call(bd_db)
    before = snapshot_others(bd_db, -1)
    r = bd_as_user(who).delete(url(DANA))
    assert (r.status_code, r.json()) == (403, {"ok": False, "error": "forbidden", "message": words}), r.text
    assert snapshot_others(bd_db, -1) == before
    assert count(bd_db, "bd.interactions where contact_id = %s", (DANA,)) == 3


@pytest.mark.parametrize("who", [EMERY, FRANKIE], ids=["admin", "super admin"])
def test_an_admin_deletes_anyones_contact(bd_seeded, bd_as_user, bd_db, who):
    r = bd_as_user(who).delete(url(DANA))
    assert r.status_code == 200, r.text
    row = bd_db.execute("select actor_id, detail from bd.events where kind = 'contact_deleted'").fetchone()
    name = bd_db.execute("select name from bd.users where id = %s", (who,)).fetchone()["name"]
    assert row == {"actor_id": who,
                   "detail": name + " deleted Dana Whitlow (Prairie Ridge Builders LLC) on Nov 4, 2026"}


def test_nobodys_contact_is_the_admins_to_delete(bd_seeded, bd_as_user):
    """Wes Calder (32) has no owner: no salesperson owns him, so only an admin deletes him."""
    assert bd_as_user(AVERY).delete(url(WES)).status_code == 403
    assert bd_as_user(EMERY).delete(url(WES)).status_code == 200


@pytest.mark.parametrize("cid", ["999999", "abc", "0", "-1"])
def test_an_unknown_contact_is_404(bd_seeded, bd_as_user, cid):
    r = bd_as_user(EMERY).delete(url(cid))
    assert r.status_code == 404 and r.json()["message"] == NOT_FOUND, r.text


def test_a_second_delete_is_404_and_logs_nothing_more(bd_seeded, bd_as_user, bd_db):
    assert bd_as_user(AVERY).delete(url(DANA)).status_code == 200
    r = bd_as_user(AVERY).delete(url(DANA))
    assert (r.status_code, r.json()["message"]) == (404, NOT_FOUND)
    assert count(bd_db, "bd.events where kind = 'contact_deleted'") == 1


# ── the pages' flag ───────────────────────────────────────────────────────────────────────────────
DELETE_CONTACT = {"salesperson": True, "assistant": False, "manager": False, "admin": True, "super_admin": True}


@pytest.mark.parametrize("role", sorted(UID))
def test_can_delete_contact_per_role(bd_seeded, bd_as_user, role):
    me = bd_as_user(UID[role]).get("/api/bd/me").json()
    assert me["can"]["delete_contact"] is DELETE_CONTACT[role]
    assert bd_auth.can({"role": role})["delete_contact"] is DELETE_CONTACT[role]


def test_one_server_rule_answers_both_the_route_and_the_flag():
    """auth.may_delete_contact is the one rule: the route asks it with the contact's owner, and can()'s
    delete_contact asks it about a contact of their own (no owner_id)."""
    salesperson = {"id": AVERY, "role": "salesperson"}
    assert [bd_auth.may_delete_contact(salesperson, owner) for owner in (AVERY, BLAIR, None)] == [True, False, False]
    assert bd_auth.may_delete_contact(salesperson) is True
    for role in ("admin", "super_admin"):
        me = {"id": UID[role], "role": role}
        assert [bd_auth.may_delete_contact(me, owner) for owner in (AVERY, None)] == [True, True]
    for role in ("assistant", "manager"):
        me = {"id": UID[role], "role": role}
        assert [bd_auth.may_delete_contact(me, owner) for owner in (UID[role], None)] == [False, False]
        assert bd_auth.may_delete_contact(me) is False
    assert bd_auth.may_delete_contact(None) is False
    for role in sorted(UID):
        me = {"id": UID[role], "role": role}
        assert bd_auth.can(me)["delete_contact"] is bd_auth.may_delete_contact(me) is DELETE_CONTACT[role]


def page_shows_the_trash(me, contact):
    """The Contacts list's and the contact page's one rule, run as the pages run it:
    bd-shared.js BD.mayDeleteContact(can, user, contact)."""
    return run_bd_helper("mayDeleteContact", me["can"], me["user"], contact)


@pytest.mark.parametrize("role", sorted(UID))
@pytest.mark.parametrize("cid", [DANA, RORY, WES], ids=["Avery's", "Blair's", "nobody's"])
def test_the_trash_shows_exactly_when_the_route_lets_the_person_delete(bd_seeded, bd_as_user, role, cid):
    c = bd_as_user(UID[role])
    me = c.get("/api/bd/me").json()
    shown = page_shows_the_trash(me, c.get(url(cid)).json()["contact"])
    r = c.delete(url(cid))
    assert r.status_code == (200 if shown else 403), (role, cid, r.text)
