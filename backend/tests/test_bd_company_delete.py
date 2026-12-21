"""Delete a BD account (a company) and its people for good, from This Week's row menu (#904).

    GET    /api/bd/contacts/accounts/{id}/people        who the dialog names: everyone at the account
    DELETE /api/bd/contacts/accounts/{id}?people=N&check=C   the delete; N is how many people the dialog
                                                        named, C the GET's check (who they were)

Hanz's decisions (2026-12-04), each tested here:
  * WHO. The account's owner (contacts_service.account_owner, the owner the Contacts page names) or a BD
    admin; any other salesperson is 403, and the assistant and the manager are 403 at the door. An
    account nobody owns is the admins'. An unknown account, or one already deleted, is 404. One account
    at a time: the route takes one id and no list.
  * WHAT GOES, in one transaction: the account, every person at it (archived and maintenance people too,
    whoever owns them) with everything that was only theirs (the #853 erase, person by person), an
    account merged into it (it held nobody since the merge; the dialog names it), its kept "not a
    duplicate" pairs, and the account-level audit rows that name only it and those accounts by id (its
    merges, moves, stars, start weeks). A merge record that names another account still there (a merge
    undone) stays. Their Record a Call audio files go after the commit (#884).
  * THE DIALOG'S GUARD. The page asks first, naming every person; Cancel sends nothing. The delete
    carries how many people the dialog named and the GET's check, made from who they were; it is
    refused (409, nothing changes) when anyone was added, taken off or swapped for someone else since,
    so nobody the person was not shown is deleted.
  * LOCKS, in the order every other writer takes them: the accounts in id order, then the people's
    lists (weekly.lock_lists, as DELETE /api/bd/contacts/{id} does first), then the people.
  * ONE RECORD STAYS: one audit line, kind company_deleted, no contact: "<who> deleted <account> and
    <N people> on <date>", its data ids only. No log line names a person.
  * Only the named account changes: every other account, person, call and list stays as it was.

On the fixture seed (bd/ops/fixture_seed.py, Wed 2026-11-04). Prairie Ridge Builders, Inc. (11) is
Blair's: Rory Sandell (22, Blair's, task 304 open on Blair's list) and D. Whitlow (33, Blair's, flagged as
Dana's possible duplicate). Bluestem Logistics (16) is Avery's (a tie of one person each with Blair,
nobody has talked live, so by name): Lena (27, Avery's), Sam (28, Blair's, task 305), Ines (29, Devon's).
Osage Plains Brewing (18) has only Wes Calder (32), whom nobody owns. Everything is made up: example.com
emails, 555-01xx phones.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import pathlib
import re
import tempfile

import pytest

from _bd_pages import CRM_CORE_JS, SHARED_JS
from _node import last_json_line, require_node, run_node
from bd import auth as bd_auth
from bd import bizdate
from bd import config as bd_config
from test_bd_shared_helpers_js import one as run_bd_helper

AVERY, BLAIR, CASEY, DEVON, EMERY, FRANKIE = 1, 2, 3, 4, 5, 6
DANA, RORY, LENA, SAM, INES, WES, DUPE = 21, 22, 27, 28, 29, 32, 33
PRAIRIE, INC, BLUESTEM, OSAGE = 10, 11, 16, 18
UID = {"salesperson": AVERY, "assistant": CASEY, "manager": DEVON, "admin": EMERY, "super_admin": FRANKIE}
YOUR_ROLE = "Your role can't do that."
ONLY_YOUR_OWN = "You can delete only your own accounts."
NOT_FOUND = "That company does not exist."
ALREADY_MERGED = "This account is already merged into another."
CHANGED = "Someone was added to or taken off this account since you looked. Look again before you delete it."
SAY_HOW_MANY = "Say how many people the dialog named."
LOOK_FIRST = "Ask who is at the account before you delete it."
ZERO = "0" * 32                   # a well-formed check that matches no account (the refusals before it)
RECORDER = "treadwell-recorder"
WEBM = b"\x1aE\xdf\xa3" + b"MADE-UP-AUDIO" * 20


def url(cid, people=None, check=ZERO):
    return "/api/bd/contacts/accounts/%s" % cid + ("" if people is None else "?people=%s&check=%s" % (people, check))


def people_url(cid):
    return "/api/bd/contacts/accounts/%s/people" % cid


def shown(client, cid):
    """What the dialog names (GET .../people): {company, merged, people, check}."""
    r = client.get(people_url(cid))
    assert r.status_code == 200, r.text
    return r.json()


def go(client, cid):
    """The page's delete: ask who is there, then delete with that count and that check."""
    s = shown(client, cid)
    return client.delete(url(cid, len(s["people"]), s["check"]))


def count(db, sql, params=()):
    return db.execute("select count(*)::integer as n from " + sql, params).fetchone()["n"]


def give_rory_a_history(db):
    """A recorded call on Rory with its words, a suggestion from it, a missed-call draft, a Call click not
    used yet, an unknown call attached to the call, a timeline event and an id-only audit row. Returns
    (the call's id, the unused Call click's id)."""
    iid = db.execute(
        "insert into bd.interactions (contact_id, kind, direction, outcome, occurred_at, duration_s, summary,"
        " transcript, provider, external_id, user_id) values (%s, 'call', 'out', 'answered',"
        " '2026-11-03 15:00:00+00', 240, 'Made-up summary.', 'Blair: hello. Rory: hi.', %s, '2:rc-904', %s)"
        " returning id", (RORY, RECORDER, BLAIR)).fetchone()["id"]
    unused = db.execute("insert into bd.call_intents (user_id, contact_id, phone) values (%s, %s, '913-555-0102')"
                        " returning id", (BLAIR, RORY)).fetchone()["id"]
    db.execute("insert into bd.call_summary_runs (interaction_id, attempts, done_at) values (%s, 1, bd_now())", (iid,))
    db.execute("insert into bd.unmatched_calls (provider, external_id, kind, direction, from_e164, occurred_at,"
               " transcript, status, attached_interaction_id, handled_by, handled_at) values ('quo', 'QX-904',"
               " 'call', 'in', '+19135550102', '2026-11-03 15:00:00+00', 'Made-up words.', 'attached', %s, %s,"
               " bd_now())", (iid, CASEY))
    db.execute("insert into bd.ai_recommendations (contact_id, interaction_id, action, due_date, reason, source)"
               " values (%s, %s, 'Send the made-up price', '2026-11-09', 'Asked on the call.', 'ai')", (RORY, iid))
    db.execute("insert into bd.followup_drafts (contact_id, interaction_id, channel, to_address, body, source)"
               " values (%s, %s, 'sms', '+19135550102', 'Sorry we missed you.', 'fallback')", (RORY, iid))
    db.execute("insert into bd.events (kind, actor_id, contact_id) values ('confirmed', %s, %s)", (BLAIR, RORY))
    db.execute("insert into bd.events (kind, actor_id, contact_id, data) values ('next_step_set_by_ai', null, null,"
               " jsonb_build_object('contact_id', %s, 'interaction_id', %s))", (RORY, iid))
    return iid, unused


def snapshot_others(db, gone_people, gone_companies):
    """Everything that is not the deleted account's or its people's."""
    p = {"p": list(gone_people), "c": list(gone_companies), "ct": [str(c) for c in gone_companies]}
    q = {
        "contacts": "select * from bd.contacts where id <> all(%(p)s) order by id",
        "companies": "select * from bd.companies where id <> all(%(c)s) order by id",
        "interactions": "select * from bd.interactions where contact_id <> all(%(p)s) order by id",
        "tasks": "select * from bd.tasks where contact_id <> all(%(p)s) order by id",
        "batches": "select * from bd.task_batches order by id",
        "recs": "select * from bd.ai_recommendations where contact_id <> all(%(p)s) order by id",
        "drafts": "select * from bd.followup_drafts where contact_id <> all(%(p)s) order by id",
        "intents": "select * from bd.call_intents where contact_id <> all(%(p)s) order by id",
        "pairs": "select * from bd.account_pairs_kept where account_a <> all(%(c)s) and account_b <> all(%(c)s)"
                 " order by account_a, account_b",
        "events": "select * from bd.events where (contact_id is null or contact_id <> all(%(p)s))"
                  " and kind not in ('contact_deleted', 'company_deleted')"
                  " and coalesce(data->>'contact_id', '') <> all(array(select x::text from unnest(%(p)s::bigint[]) x))"
                  " and coalesce(data->>'company_id', '') <> all(%(ct)s) and coalesce(data->>'into', '') <> all(%(ct)s)"
                  " order by id",
        "unmatched": "select * from bd.unmatched_calls where status <> 'attached' order by id",
    }
    return {k: [dict(r) for r in db.execute(sql, p).fetchall()] for k, sql in q.items()}


# ── who the dialog names ──────────────────────────────────────────────────────────────────────────
def test_the_people_route_names_everyone_at_the_account_archived_and_maintenance_too(bd_seeded, bd_as_user, bd_db):
    bd_db.execute("update bd.companies set archived_at = bd_now() where id = %s", (INC,))      # an Archived account (#1017)
    nell = bd_db.execute("insert into bd.contacts (company_id, name, owner_id, category) values (%s, 'Nell Brandt',"
                         " %s, 'maintenance') returning id", (INC, AVERY)).fetchone()["id"]
    r = bd_as_user(BLAIR).get(people_url(INC))
    assert r.status_code == 200, r.text
    body = r.json()
    check = body.pop("check")
    assert body == {"ok": True, "company": {"id": INC, "name": "Prairie Ridge Builders, Inc."}, "merged": [],
                    "people": [{"id": DUPE, "name": "D. Whitlow"}, {"id": nell, "name": "Nell Brandt"},
                               {"id": RORY, "name": "Rory Sandell"}]}
    assert len(check) == 32 and set(check) <= set("0123456789abcdef"), check


def test_the_check_says_who_is_there_not_how_many(bd_seeded, bd_as_user, bd_db):
    """The same people give the same check, whatever else changed about them; one swapped for another
    (the count the same) gives another."""
    blair = bd_as_user(BLAIR)
    first = shown(blair, INC)["check"]
    bd_db.execute("update bd.contacts set title = 'Made-up title' where id = %s", (RORY,))
    assert shown(blair, INC)["check"] == first
    bd_db.execute("update bd.contacts set company_id = %s where id = %s", (BLUESTEM, DUPE))
    bd_db.execute("insert into bd.contacts (company_id, name, owner_id, category) values (%s, 'Nell Brandt', %s,"
                  " 'bd')", (INC, BLAIR))
    again = shown(blair, INC)
    assert len(again["people"]) == 2 and again["check"] != first


def test_the_people_route_is_404_for_an_unknown_account_and_closed_to_the_assistant(bd_seeded, bd_as_user):
    r = bd_as_user(EMERY).get(people_url(999999))
    assert (r.status_code, r.json()["message"]) == (404, NOT_FOUND), r.text
    for who in (CASEY, DEVON):
        r = bd_as_user(who).get(people_url(INC))
        assert (r.status_code, r.json()["message"]) == (403, YOUR_ROLE), r.text


# ── the owner deletes, and everything of the account's goes ──────────────────────────────────────
def test_the_owner_deletes_the_account_its_people_and_their_history(bd_seeded, bd_as_user, bd_db, caplog):
    iid, unused = give_rory_a_history(bd_db)
    before = snapshot_others(bd_db, [RORY, DUPE], [INC])
    events_kept = count(bd_db, "bd.events where contact_id is null and data->>'contact_id' is null")
    caplog.set_level(logging.DEBUG)

    r = go(bd_as_user(BLAIR), INC)

    assert (r.status_code, r.json()) == (200, {"ok": True, "deleted": INC, "people": 2}), r.text
    assert count(bd_db, "bd.companies where id = %s", (INC,)) == 0
    assert count(bd_db, "bd.contacts where company_id = %s or id in (%s, %s)", (INC, RORY, DUPE)) == 0
    for table in ("interactions", "tasks", "ai_recommendations", "followup_drafts", "call_intents", "events"):
        assert count(bd_db, "bd.%s where contact_id in (%%s, %%s)" % table, (RORY, DUPE)) == 0, table
    assert count(bd_db, "bd.call_summary_runs where interaction_id = %s", (iid,)) == 0
    assert count(bd_db, "bd.unmatched_calls where external_id = 'QX-904'") == 0
    assert count(bd_db, "bd.events where contact_id is null and data->>'contact_id' = %s", (str(RORY),)) == 0
    # Only the named account changed: every other account, person, call, list and event is as it was
    # (Dana, whom D. Whitlow was flagged against, included).
    assert snapshot_others(bd_db, [RORY, DUPE], [INC]) == before
    # Exactly one audit line, no contact, naming who, the account, how many people and the day; ids only.
    assert count(bd_db, "bd.events where contact_id is null and data->>'contact_id' is null") == events_kept + 1
    line = bd_db.execute("select kind, actor_id, contact_id, detail, data from bd.events"
                         " where kind = 'company_deleted'").fetchall()
    assert [dict(x) for x in line] == [{
        "kind": "company_deleted", "actor_id": BLAIR, "contact_id": None,
        "detail": "Blair Fenn deleted Prairie Ridge Builders, Inc. and 2 people on Nov 4, 2026",
        "data": {"company_id": INC, "contacts": [RORY, DUPE], "merged": [], "call_intents": [unused]}}]
    assert count(bd_db, "bd.events where detail ~* 'Rory|Sandell|Whitlow' or data::text ~* 'Rory|Sandell|Whitlow'") == 0
    for word in ("Rory", "Sandell", "Whitlow", "555-0102", "Prairie Ridge Builders, Inc."):
        assert word not in caplog.text, word


def test_after_the_delete_the_account_and_its_people_are_nowhere(bd_seeded, bd_as_user):
    blair = bd_as_user(BLAIR)
    assert go(blair, INC).status_code == 200
    assert blair.get("/api/bd/companies/%d" % INC).status_code == 404
    assert blair.get("/api/bd/contacts/%d" % RORY).status_code == 404
    assert blair.get(people_url(INC)).status_code == 404
    for path in ("/api/bd/contacts?limit=500", "/api/bd/contacts?archived=true", "/api/bd/contacts/accounts?limit=500",
                 "/api/bd/contacts/accounts?category=maintenance&limit=500", "/api/bd/contacts/search?q=rory",
                 "/api/bd/week", "/api/bd/companies?q=prairie"):
        r = blair.get(path)
        assert r.status_code == 200, (path, r.text)
        for word in ("Rory Sandell", "D. Whitlow", "Prairie Ridge Builders, Inc."):
            assert word not in r.text, (path, word)
    week = blair.get("/api/bd/week").json()["week"]
    assert [t["id"] for t in week["tasks"] if t["id"] == 304] == []
    assert [x for x in week["rows"] if x["company"]["id"] == INC] == []


def test_an_account_owner_deletes_people_other_salespeople_own(bd_seeded, bd_as_user, bd_db):
    """Bluestem is Avery's account: deleting it takes Sam (Blair's) and Ines (Devon's) with Lena."""
    items = bd_as_user(AVERY).get("/api/bd/contacts/accounts?limit=500").json()["items"]
    assert [a["account_owner"]["id"] for a in items if a["id"] == BLUESTEM] == [AVERY]
    r = go(bd_as_user(AVERY), BLUESTEM)
    assert (r.status_code, r.json()) == (200, {"ok": True, "deleted": BLUESTEM, "people": 3}), r.text
    assert count(bd_db, "bd.contacts where id in (%s, %s, %s)", (LENA, SAM, INES)) == 0
    assert count(bd_db, "bd.tasks where id = 305") == 0
    assert bd_db.execute("select detail from bd.events where kind = 'company_deleted'").fetchone() == \
        {"detail": "Avery Quill deleted Bluestem Logistics and 3 people on Nov 4, 2026"}


def test_an_account_with_nobody_left_is_deleted_with_no_people(bd_seeded, bd_as_user, bd_db):
    assert bd_as_user(AVERY).delete("/api/bd/contacts/%d" % DANA).status_code == 200
    r = go(bd_as_user(EMERY), PRAIRIE)
    assert (r.status_code, r.json()) == (200, {"ok": True, "deleted": PRAIRIE, "people": 0}), r.text
    assert bd_db.execute("select detail, data from bd.events where kind = 'company_deleted'").fetchone() == {
        "detail": "Emery Stoll deleted Prairie Ridge Builders LLC on Nov 4, 2026",
        "data": {"company_id": PRAIRIE, "contacts": [], "merged": [], "call_intents": []}}
    # The earlier person's own delete line stays: it is the record of that delete.
    assert count(bd_db, "bd.events where kind = 'contact_deleted'") == 1


# ── the dialog's guard ────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("people", [1, 3, 0], ids=["one too few", "one too many", "nobody"])
def test_a_delete_naming_another_number_of_people_is_refused_and_changes_nothing(bd_seeded, bd_as_user, bd_db,
                                                                                 people):
    check = shown(bd_as_user(BLAIR), INC)["check"]
    before = snapshot_others(bd_db, [], [])
    r = bd_as_user(BLAIR).delete(url(INC, people, check))
    assert (r.status_code, r.json()["message"]) == (409, CHANGED), r.text
    assert snapshot_others(bd_db, [], []) == before
    assert count(bd_db, "bd.events where kind = 'company_deleted'") == 0


def test_someone_added_after_the_dialog_opened_stops_the_delete(bd_seeded, bd_as_user, bd_db):
    s = shown(bd_as_user(BLAIR), INC)
    bd_db.execute("insert into bd.contacts (company_id, name, owner_id, category) values (%s, 'Nell Brandt', %s,"
                  " 'bd')", (INC, BLAIR))
    r = bd_as_user(BLAIR).delete(url(INC, len(s["people"]), s["check"]))
    assert (r.status_code, r.json()["message"]) == (409, CHANGED), r.text
    assert count(bd_db, "bd.contacts where company_id = %s", (INC,)) == 3


def test_someone_swapped_for_another_after_the_dialog_opened_stops_the_delete(bd_seeded, bd_as_user, bd_db):
    """The dialog named Rory and D. Whitlow. D. Whitlow then moves to Bluestem and Nell Brandt (made up) joins:
    still 2 people, but Nell was never named, so nothing is deleted."""
    s = shown(bd_as_user(BLAIR), INC)
    bd_db.execute("update bd.contacts set company_id = %s where id = %s", (BLUESTEM, DUPE))
    nell = bd_db.execute("insert into bd.contacts (company_id, name, owner_id, category) values (%s, 'Nell Brandt',"
                         " %s, 'bd') returning id", (INC, BLAIR)).fetchone()["id"]
    before = snapshot_others(bd_db, [], [])
    r = bd_as_user(BLAIR).delete(url(INC, len(s["people"]), s["check"]))
    assert (r.status_code, r.json()["message"]) == (409, CHANGED), r.text
    assert snapshot_others(bd_db, [], []) == before
    assert count(bd_db, "bd.contacts where id in (%s, %s)", (RORY, nell)) == 2
    assert count(bd_db, "bd.events where kind = 'company_deleted'") == 0


@pytest.mark.parametrize("q", ["", "?people=", "?people=abc", "?people=-1", "?people=1.5", "?people=2&people=2"],
                         ids=["none", "empty", "text", "negative", "fraction", "twice"])
def test_a_delete_without_a_plain_count_is_400_and_changes_nothing(bd_seeded, bd_as_user, bd_db, q):
    r = bd_as_user(BLAIR).delete(url(INC) + q + ("&" if q else "?") + "check=" + ZERO)
    assert r.status_code == 400, r.text
    assert r.json()["fields"] == {"people": SAY_HOW_MANY}, r.text
    assert count(bd_db, "bd.contacts where company_id = %s", (INC,)) == 2


@pytest.mark.parametrize("q", ["", "&check=", "&check=abc", "&check=" + "G" * 32, "&check=%s&check=%s" % (ZERO, ZERO),
                               "&check=" + "0" * 33],
                         ids=["none", "empty", "short", "not hex", "twice", "long"])
def test_a_delete_without_the_gets_check_is_400_and_changes_nothing(bd_seeded, bd_as_user, bd_db, q):
    r = bd_as_user(BLAIR).delete(url(INC) + "?people=2" + q)
    assert r.status_code == 400, r.text
    assert r.json()["fields"] == {"check": LOOK_FIRST}, r.text
    assert count(bd_db, "bd.contacts where company_id = %s", (INC,)) == 2


# ── who ───────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("who,words", [(AVERY, ONLY_YOUR_OWN), (CASEY, YOUR_ROLE), (DEVON, YOUR_ROLE)],
                         ids=["another salesperson", "the assistant", "the manager"])
def test_anyone_but_the_accounts_owner_and_the_admins_is_refused_and_nothing_changes(bd_seeded, bd_as_user, bd_db,
                                                                                    who, words):
    give_rory_a_history(bd_db)
    before = snapshot_others(bd_db, [], [])
    r = bd_as_user(who).delete(url(INC, 2))
    assert (r.status_code, r.json()) == (403, {"ok": False, "error": "forbidden", "message": words}), r.text
    assert snapshot_others(bd_db, [], []) == before


@pytest.mark.parametrize("who", [EMERY, FRANKIE], ids=["admin", "super admin"])
def test_an_admin_deletes_anyones_account(bd_seeded, bd_as_user, bd_db, who):
    assert go(bd_as_user(who), INC).status_code == 200
    name = bd_db.execute("select name from bd.users where id = %s", (who,)).fetchone()["name"]
    assert bd_db.execute("select actor_id, detail from bd.events where kind = 'company_deleted'").fetchone() == {
        "actor_id": who, "detail": name + " deleted Prairie Ridge Builders, Inc. and 2 people on Nov 4, 2026"}


def test_an_account_nobody_owns_is_the_admins_to_delete(bd_seeded, bd_as_user):
    """Osage Plains Brewing: only Wes Calder, whom nobody owns, so the account has no owner."""
    assert go(bd_as_user(AVERY), OSAGE).status_code == 403
    assert go(bd_as_user(EMERY), OSAGE).status_code == 200


def test_the_owner_is_the_accounts_not_the_persons(bd_seeded, bd_as_user):
    """Blair owns Sam at Bluestem, but Bluestem is Avery's account: Blair may not delete it."""
    r = bd_as_user(BLAIR).delete(url(BLUESTEM, 3))
    assert (r.status_code, r.json()["message"]) == (403, ONLY_YOUR_OWN), r.text


@pytest.mark.parametrize("cid", ["999999", "abc", "0", "-1"])
def test_an_unknown_account_is_404(bd_seeded, bd_as_user, cid):
    r = bd_as_user(EMERY).delete(url(cid, 0))
    assert (r.status_code, r.json()["message"]) == (404, NOT_FOUND), r.text


def test_a_second_delete_is_404_and_logs_nothing_more(bd_seeded, bd_as_user, bd_db):
    s = shown(bd_as_user(BLAIR), INC)
    assert bd_as_user(BLAIR).delete(url(INC, 2, s["check"])).status_code == 200
    r = bd_as_user(BLAIR).delete(url(INC, 2, s["check"]))
    assert (r.status_code, r.json()["message"]) == (404, NOT_FOUND)
    assert count(bd_db, "bd.events where kind = 'company_deleted'") == 1


# ── one transaction ───────────────────────────────────────────────────────────────────────────────
def test_the_delete_is_one_transaction(bd_seeded, bd_as_user, bd_db, monkeypatch):
    """A failure at the last step (writing the audit line) leaves the account and its people as they were."""
    from bd.routers import accounts

    def broken(*_a, **_k):
        raise RuntimeError("made-up failure")

    give_rory_a_history(bd_db)
    before = snapshot_others(bd_db, [], [])
    monkeypatch.setattr(accounts, "log_event", broken)
    r = go(bd_as_user(BLAIR), INC)
    assert r.status_code == 500
    assert snapshot_others(bd_db, [], []) == before


def test_the_locks_go_accounts_then_lists_then_people(bd_seeded, bd_as_user, monkeypatch):
    """The order DELETE /api/bd/contacts/{id} (lists, then the person) and merge and Undo (accounts in id
    order) take them, so two requests on the same person or account wait for each other instead of
    deadlocking. The Inc. (11) has the LLC (10, a lower id) merged into it: both are locked in one call,
    in id order, before anything else."""
    from bd import weekly
    from bd.routers import accounts
    assert bd_as_user(CASEY).post("/api/bd/contacts/accounts/%d/merge" % PRAIRIE,
                                  json={"into": INC, "name_from": INC}).status_code == 200
    seen = []
    real_companies, real_lists, real_people = accounts.lock_companies, weekly.lock_lists, accounts.people_at

    def companies(conn, ids):
        seen.append(("accounts", sorted(ids)))
        return real_companies(conn, ids)

    def lists(conn, ids, today, *a, **k):
        seen.append(("lists", sorted(ids)))
        return real_lists(conn, ids, today, *a, **k)

    def people(conn, ids, lock=False):
        seen.append(("people locked" if lock else "people read", sorted(ids)))
        return real_people(conn, ids, lock=lock)

    monkeypatch.setattr(accounts, "lock_companies", companies)
    monkeypatch.setattr(weekly, "lock_lists", lists)
    monkeypatch.setattr(accounts, "people_at", people)
    s = shown(bd_as_user(EMERY), INC)
    seen.clear()
    r = bd_as_user(EMERY).delete(url(INC, len(s["people"]), s["check"]))
    assert r.status_code == 200, r.text
    locks = [x for x in seen if x[0] != "people read"]
    assert locks == [("accounts", [PRAIRIE, INC]), ("lists", sorted([DANA, RORY, DUPE])),
                     ("people locked", [PRAIRIE, INC])], seen


# ── merges, kept pairs and the account's own audit rows ───────────────────────────────────────────
def test_an_account_merged_into_it_goes_with_it_and_its_name_leads_nowhere(bd_seeded, bd_as_user, bd_db):
    """Prairie Ridge Builders LLC (10) is merged into the Inc. (11), which takes the LLC's name; Dana moves
    to 11. Deleting 11 deletes Dana, the merged-away 10 and the merge's rows. Add contact with either old
    name then makes a new account, as for any name the CRM has never had."""
    r = bd_as_user(CASEY).post("/api/bd/contacts/accounts/%d/merge" % PRAIRIE, json={"into": INC, "name_from": PRAIRIE})
    assert r.status_code == 200, r.text
    assert bd_as_user(AVERY).delete(url(PRAIRIE, 0)).json()["message"] == ALREADY_MERGED
    s = shown(bd_as_user(EMERY), INC)
    assert [p["id"] for p in s["people"]] == [DUPE, DANA, RORY]
    # The dialog names the account merged into it too: it goes with it.
    assert s["company"] == {"id": INC, "name": "Prairie Ridge Builders LLC"}
    assert s["merged"] == [{"id": PRAIRIE, "name": "Prairie Ridge Builders LLC"}]

    r = go(bd_as_user(EMERY), INC)
    assert (r.status_code, r.json()) == (200, {"ok": True, "deleted": INC, "people": 3}), r.text
    assert count(bd_db, "bd.companies where id in (%s, %s)", (PRAIRIE, INC)) == 0
    assert count(bd_db, "bd.contacts where id in (%s, %s, %s)", (DANA, RORY, DUPE)) == 0
    assert count(bd_db, "bd.events where kind in ('company_merged', 'company_merge_undone')") == 0
    assert bd_db.execute("select data from bd.events where kind = 'company_deleted'").fetchone()["data"]["merged"] == \
        [PRAIRIE]
    dupes = bd_as_user(CASEY).get("/api/bd/contacts/accounts/duplicates")
    assert dupes.status_code == 200, dupes.text
    assert "Prairie Ridge" not in dupes.text
    for name in ("Prairie Ridge Builders LLC", "Prairie Ridge Builders, Inc."):
        made = bd_as_user(AVERY).post("/api/bd/contacts", json={"name": "Made-up Person", "company": {"name": name}})
        assert made.status_code == 201, made.text
        assert made.json()["contact"]["company"]["id"] not in (PRAIRIE, INC)


@pytest.mark.parametrize("loser,into", [(PRAIRIE, INC), (INC, PRAIRIE)], ids=["merged into it", "it merged into"])
def test_an_undone_merge_with_an_account_still_there_keeps_its_record(bd_seeded, bd_as_user, bd_db, loser, into):
    """A merge between the Inc. and the LLC, undone: the LLC is still there, so the merge and its Undo are
    its history too, and deleting the Inc. leaves both rows."""
    casey = bd_as_user(CASEY)
    r = casey.post("/api/bd/contacts/accounts/%d/merge" % loser, json={"into": into, "name_from": into})
    assert r.status_code == 200, r.text
    assert casey.post("/api/bd/contacts/accounts/merges/%d/undo" % r.json()["merge"]["id"]).status_code == 200
    kept = [dict(x) for x in bd_db.execute("select * from bd.events where kind in ('company_merged',"
                                           " 'company_merge_undone') order by id").fetchall()]
    assert len(kept) == 2
    assert go(bd_as_user(EMERY), INC).status_code == 200
    assert count(bd_db, "bd.companies where id = %s", (PRAIRIE,)) == 1
    assert [dict(x) for x in bd_db.execute("select * from bd.events where kind in ('company_merged',"
                                           " 'company_merge_undone') order by id").fetchall()] == kept


def test_a_merged_away_account_is_409_and_unchanged(bd_seeded, bd_as_user, bd_db):
    assert bd_as_user(CASEY).post("/api/bd/contacts/accounts/%d/merge" % PRAIRIE,
                                  json={"into": INC, "name_from": INC}).status_code == 200
    before = snapshot_others(bd_db, [], [])
    r = bd_as_user(EMERY).delete(url(PRAIRIE, 0))
    assert (r.status_code, r.json()["message"]) == (409, ALREADY_MERGED), r.text
    assert snapshot_others(bd_db, [], []) == before


def test_its_kept_pairs_and_account_rows_go_and_other_accounts_keep_theirs(bd_seeded, bd_as_user, bd_db):
    """Prairie Ridge LLC and Inc. are kept separate; the Cottonwood pair too. Bluestem has an old
    account_starred audit row (from before #1010) and Blair moves the Inc. to maintenance and back.
    Deleting the Inc. takes its pair and its own move rows; the Cottonwood pair and Bluestem's star row
    stay."""
    casey = bd_as_user(CASEY)
    assert casey.post("/api/bd/contacts/accounts/duplicates/keep", json={"accounts": [PRAIRIE, INC]}).status_code == 200
    assert casey.post("/api/bd/contacts/accounts/duplicates/keep", json={"accounts": [12, 13]}).status_code == 200
    bd_db.execute("insert into bd.events (kind, actor_id, data) values ('account_starred', %s,"
                  " jsonb_build_object('company_id', %s::bigint, 'owner_id', %s::bigint))", (AVERY, BLUESTEM, AVERY))
    for to in ("maintenance", "bd"):
        r = bd_as_user(BLAIR).post("/api/bd/contacts/accounts/%d/move" % INC, json={"to": to})
        assert r.status_code == 200, r.text
    assert go(bd_as_user(BLAIR), INC).status_code == 200
    pairs = bd_db.execute("select account_a, account_b from bd.account_pairs_kept order by 1").fetchall()
    assert [tuple(p.values()) for p in pairs] == [(12, 13)]
    assert count(bd_db, "bd.events where kind = 'company_moved'") == 0
    assert count(bd_db, "bd.events where kind = 'account_starred' and data->>'company_id' = %s",
                 (str(BLUESTEM),)) == 1


# ── Record a Call audio, and a recording that arrives later ───────────────────────────────────────
@pytest.fixture
def rec_dir(bd_app):
    return pathlib.Path(bd_config.BD_RECORDINGS_DIR)


def files(folder):
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def test_the_recordings_of_its_peoples_calls_go_with_them(bd_seeded, bd_as_user, bd_db, rec_dir):
    started = (bizdate.now_central() - dt.timedelta(seconds=200)).replace(microsecond=0).isoformat()
    emery, blair = bd_as_user(EMERY), bd_as_user(BLAIR)
    for cid, rid in ((RORY, "rec-904a"), (DUPE, "rec-904b"), (DANA, "rec-904c")):
        r = emery.post("/api/bd/contacts/%d/recordings?recording_id=%s&duration_s=60&started_at=%s"
                       % (cid, rid, started.replace("+", "%2B")), content=WEBM, headers={"Content-Type": "audio/webm"})
        assert r.status_code == 200, r.text
    dana_call = bd_db.execute("select interaction_id from bd.call_recordings r join bd.interactions i"
                              " on i.id = r.interaction_id where i.contact_id = %s", (DANA,)).fetchone()["interaction_id"]
    assert len(files(rec_dir)) == 3
    assert go(blair, INC).status_code == 200
    assert files(rec_dir) == ["%d.webm" % dana_call], "only the other account's recording is left"
    assert count(bd_db, "bd.call_recordings") == 1


def test_a_recording_of_an_unused_call_click_that_arrives_after_the_delete_is_not_kept(bd_seeded, bd_as_user,
                                                                                       bd_client, bd_db):
    made = bd_as_user(FRANKIE).post("/api/bd/admin/recorder-keys", json={"user_id": BLAIR, "label": "Test PC"})
    assert made.status_code == 200, made.text
    auth = {"Authorization": "Bearer " + made.json()["key"]}
    r = bd_as_user(BLAIR).post("/api/bd/contacts/%d/call-intents" % RORY, json={"phone": "913-555-0102"})
    assert r.status_code == 200, r.text
    intent = r.json()["call_intent"]["id"]
    assert go(bd_as_user(BLAIR), INC).status_code == 200
    unmatched = count(bd_db, "bd.unmatched_calls")
    now = bizdate.now_central().replace(microsecond=0)
    body = {"recorder_call_id": "PC2-904", "intent_id": intent,
            "started_at": (now - dt.timedelta(seconds=100)).isoformat(),
            "ended_at": (now - dt.timedelta(seconds=5)).isoformat(),
            "segments": [{"speaker": "me", "start": 0.5, "end": 3.0, "text": "Hi Rory, it's Blair at Treadwell."},
                         {"speaker": "them", "start": 3.2, "end": 9.0, "text": "Call me later."}],
            "speech_seconds": {"me": 12.0, "them": 31.6}}
    r = bd_client.post("/api/bd/recorder/calls", headers=auth, json=body)
    assert r.status_code == 200, r.text
    assert (r.json()["result"], r.json()["unmatched_call_id"]) == ("ignored", None), r.text
    assert count(bd_db, "bd.unmatched_calls") == unmatched


# ── the pages' flag ───────────────────────────────────────────────────────────────────────────────
DELETE_COMPANY = {"salesperson": True, "assistant": False, "manager": False, "admin": True, "super_admin": True}


@pytest.mark.parametrize("role", sorted(UID))
def test_can_delete_company_per_role(bd_seeded, bd_as_user, role):
    me = bd_as_user(UID[role]).get("/api/bd/me").json()
    assert me["can"]["delete_company"] is DELETE_COMPANY[role]


def test_one_server_rule_answers_both_the_route_and_the_flag():
    salesperson = {"id": AVERY, "role": "salesperson"}
    assert [bd_auth.may_delete_company(salesperson, o) for o in (AVERY, BLAIR, None)] == [True, False, False]
    for role in sorted(UID):
        me = {"id": UID[role], "role": role}
        assert bd_auth.can(me)["delete_company"] is bd_auth.may_delete_company(me) is DELETE_COMPANY[role]
        if role in ("admin", "super_admin"):
            assert [bd_auth.may_delete_company(me, o) for o in (AVERY, None)] == [True, True]
        if role in ("assistant", "manager"):
            assert [bd_auth.may_delete_company(me, o) for o in (UID[role], None)] == [False, False]


@pytest.mark.parametrize("role", sorted(UID))
@pytest.mark.parametrize("company,people", [(INC, 2), (BLUESTEM, 3), (OSAGE, 1)],
                         ids=["Blair's", "Avery's", "nobody's"])
def test_the_menu_item_shows_exactly_when_the_route_lets_the_person_delete(bd_seeded, bd_as_user, role, company,
                                                                           people):
    """This Week's "Delete <account>..." item, by bd-shared.js BD.mayDeleteCompany(can, user, the row's
    account_owner), run as the page runs it, against the route itself."""
    c = bd_as_user(UID[role])
    me = c.get("/api/bd/me").json()
    items = c.get("/api/bd/contacts/accounts?limit=500").json()["items"]
    owner = [a["account_owner"] for a in items if a["id"] == company][0]
    offered = run_bd_helper("mayDeleteCompany", me["can"], me["user"], owner)
    asked = c.get(people_url(company))
    check = asked.json()["check"] if asked.status_code == 200 else ZERO
    r = c.delete(url(company, people, check))
    assert r.status_code == (200 if offered else 403), (role, company, r.text)


# ── the dialog's words ────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("names,title", [
    ([], "Delete Accent Controls?"),
    (["Scott Miller"], "Delete Accent Controls and 1 person: Scott Miller?"),
    (["Scott Miller", "Ana Ruiz"], "Delete Accent Controls and 2 people: Scott Miller and Ana Ruiz?"),
    (["Scott Miller", "Ana Ruiz", "Bo Chen"], "Delete Accent Controls and 3 people: Scott Miller, Ana Ruiz and Bo Chen?"),
])
def test_the_dialog_names_the_account_and_every_person(names, title):
    words = run_bd_helper("companyDeleteWords", "Accent Controls", names)
    assert words["title"] == title
    assert words["text"] == ("Their history goes too. This can't be undone." if names else "This can't be undone.")
    assert words["yes"] == "Delete for good"


@pytest.mark.parametrize("merged,text", [
    (["Accent Ctrls"], "Accent Ctrls was merged into it and goes too. Their history goes too. This can't be undone."),
    (["Accent Ctrls", "Accent Inc"],
     "Accent Ctrls and Accent Inc were merged into it and go too. Their history goes too. This can't be undone."),
])
def test_the_dialog_names_the_accounts_merged_into_it(merged, text):
    words = run_bd_helper("companyDeleteWords", "Accent Controls", ["Scott Miller"], merged)
    assert words["title"] == "Delete Accent Controls and 1 person: Scott Miller?"
    assert words["text"] == text


def test_bd_shared_has_one_and_list_and_it_skips_blanks():
    """One "A, B and C" helper in bd-shared.js (a second declaration in the same scope would silently win)."""
    src = SHARED_JS.read_text(encoding="utf-8")
    assert len(re.findall(r"function andList\(", src)) == 1
    assert run_bd_helper("andList", ["Scott Miller", "", None, "Ana Ruiz"]) == "Scott Miller and Ana Ruiz"
    assert run_bd_helper("andList", ["A", "B", "C"]) == "A, B and C"
    assert run_bd_helper("andList", ["A"]) == "A"
    assert run_bd_helper("andList", []) == ""


# ── one delete of a contact, shared by This Week, Contacts and the contact page ───────────────────
DELETE_RUNNER = """
const fs = require("fs"), vm = require("vm");
const ctx = {}; ctx.window = ctx; vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
vm.runInContext(fs.readFileSync(process.argv[3], "utf8"), ctx);
const sent = [];
const answer = (status) => ({
  path: (...a) => "/api/bd/" + a.map(String).join("/"),
  del: (p) => { sent.push("DELETE " + p); return status === 200 ? Promise.resolve({ ok: true }) : Promise.reject({ status }); },
});
(async () => {
  const out = [];
  for (const status of [200, 404, 500]) {
    ctx.BDApi = answer(status);
    try { out.push({ status, ok: await ctx.BD.deleteContact(7) }); } catch (e) { out.push({ status, error: e.status }); }
  }
  console.log(JSON.stringify({ out, sent }));
})();
"""


def test_bd_delete_contact_deletes_once_and_takes_404_as_gone_already():
    require_node()
    with tempfile.TemporaryDirectory() as tmp:
        js = pathlib.Path(tmp) / "run.js"
        js.write_text(DELETE_RUNNER, encoding="utf-8")
        proc = run_node(js, CRM_CORE_JS, SHARED_JS)
    assert proc.returncode == 0, proc.stderr[-3000:]
    res = last_json_line(proc.stdout)
    assert res["sent"] == ["DELETE /api/bd/contacts/7"] * 3
    assert res["out"] == [{"status": 200, "ok": {"ok": True}}, {"status": 404, "ok": {"ok": True, "gone_already": True}},
                          {"status": 500, "error": 500}]


@pytest.mark.parametrize("page", ["bd-week.js", "bd-contacts.js", "bd-contact.js"])
def test_every_page_deletes_a_contact_through_bd_delete_contact(page):
    src = (SHARED_JS.parent / page).read_text(encoding="utf-8")
    assert "BD.deleteContact(" in src, page
    assert not re.search(r"""\.del\(\s*B?D?Api\.path\(\s*"contacts"\s*,\s*[^,"()]+\)\s*\)""", src), page
