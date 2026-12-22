"""Calls to check on This Week (#1099, spec #1095; GLOSSARY.md "Calls to check"), seam 1: GET /api/bd/week's
`calls_to_check`, against the real app and a real Postgres, with the call summary worker run by hand. Claude is
the stand-in runner the call summary tests use (test_bd_call_summary.FakeClaude); no test calls the real CLI.

    WeekView.calls_to_check    every Recorded call the week's person logged that still waits for its check, from
                               any week (no time limit), oldest first, each an Interaction with its `check`
                               (`can_check`: may the viewer Accept it)
    leaves the list            the moment it is accepted or deleted; an Archived account's calls leave while it is
                               archived and come back on Restore (spec #1095 open question 9, its recommended
                               answer); Redo summary on an accepted call puts it back (it waits again)
    never a row                "N of 10 done", the total, Due now, the pace, the meetings and touches and every
                               row are the same with or without it, before and after Accept
    who                        a BD admin looking at someone's week may check them; a BD manager sees them and may
                               not; a salesperson sees only her own week; an assistant has no This Week

The fixture seed (bd/ops/fixture_seed.py), its business day pinned to Wed 2026-11-04 (BD_NOW 10:30 Central):
    users     1 Avery Quill, 2 Blair Fenn (salespeople), 3 Casey Moret (assistant), 4 Devon Hale (manager),
              5 Emery Stoll (admin), 6 Frankie Oduya (super admin)
    contacts  21 Dana Whitlow (Avery's, Prairie Ridge Builders LLC, company 10), 23 Marisa Cole (Avery's, no
              next step)
Everything is made up: 555-01xx numbers, example.com addresses, the words.
"""
from __future__ import annotations

import logging

import pytest

from test_bd_call_check import DANA_REPLY, check_row
from test_bd_call_summary import (AVERY, DANA, FRANKIE, GOOD, MARISA, NOW, FakeClaude, calls, clock, ok,  # noqa: F401
                                  seen, tick)

BLAIR, CASEY, DEVON, EMERY = 2, 3, 4, 5
PRAIRIE = 10                                      # Dana's company
LENA = 27                                         # Avery's, Bluestem Logistics, 913-555-0107


def week(client, query=""):
    return ok(client.get("/api/bd/week" + query))["week"]


def waiting_ids(client, query=""):
    return [i["id"] for i in week(client, query)["calls_to_check"]]


def accept(client, iid):
    return ok(client.post("/api/bd/interactions/%d/accept" % iid, json=seen(iid)))


def without_list(w):
    return {k: v for k, v in w.items() if k != "calls_to_check"}


# ── what the week answer carries ─────────────────────────────────────────────────────────────────
def test_the_week_carries_the_week_persons_waiting_calls_oldest_first_from_every_week(calls, bd_db, bd_as_user):
    """Two calls Avery made three weeks ago and one today, all waiting: every one is listed, the oldest first,
    whatever week is being looked at, each with what its line needs. (The two old ones are filed now and dated
    back: the recorder joins a call to an entry logged since its click, and the seed's entries are new.)"""
    newest = calls(LENA, "913-555-0107")
    older = calls(MARISA)
    oldest = calls(DANA, "913-555-0101")
    tick(FakeClaude(DANA_REPLY))
    for iid, at in ((oldest, "2026-10-14T09:00:00-05:00"), (older, "2026-10-14T15:00:00-05:00")):
        bd_db.execute("update bd.interactions set occurred_at = %s where id = %s", (at, iid))
    avery = bd_as_user(AVERY)
    w = week(avery)
    assert [i["id"] for i in w["calls_to_check"]] == [oldest, older, newest]
    first = w["calls_to_check"][0]
    assert first["contact"] == {"id": DANA, "name": "Dana Whitlow",
                                "company": {"id": PRAIRIE, "name": "Prairie Ridge Builders LLC"}}
    assert first["occurred_at"].startswith("2026-10-14T")
    assert first["summary"] == DANA_REPLY["summary"]
    assert first["kind"] == "call" and first["user"] == {"id": AVERY, "name": "Avery Quill"}
    chk = first["check"]
    assert chk["state"] == "waiting" and chk["can_check"] is True
    assert chk["held_step"]["id"] == seen(oldest)["held_step_id"]
    assert chk["held_step"]["action"] == "Call Dana about the sample board"
    assert w["calls_to_check"][2]["transcript"], "the transcript rides along for the check box"
    # Any week Avery looks at lists the same calls: they are hers, not the week's.
    assert waiting_ids(avery, "?week_start=2026-10-12") == [oldest, older, newest]
    assert waiting_ids(avery, "?week_start=2026-11-09") == [oldest, older, newest]


def test_checked_calls_and_other_entries_are_not_listed(calls, bd_db, bd_as_user):
    typed = ok(bd_as_user(AVERY).post("/api/bd/contacts/%d/interactions" % LENA,
                                      json={"kind": "call", "outcome": "answered", "summary": "Typed."}))
    old = calls(MARISA)
    bd_db.execute("update bd.call_checks set accepted_at = now() where interaction_id = %s", (old,))  # the migration's
    waiting = calls(DANA, "913-555-0101")
    assert waiting_ids(bd_as_user(AVERY)) == [waiting]
    assert typed["interaction"]["id"] not in waiting_ids(bd_as_user(AVERY))


def test_a_call_leaves_the_list_the_moment_it_is_accepted_or_deleted(calls, bd_as_user):
    one = calls(MARISA)
    two = calls(DANA, "913-555-0101")
    tick(FakeClaude(GOOD))
    avery = bd_as_user(AVERY)
    assert waiting_ids(avery) == [one, two]
    accept(avery, one)
    assert waiting_ids(avery) == [two]
    ok(bd_as_user(EMERY).delete("/api/bd/interactions/%d" % two))
    w = week(avery)
    assert w["calls_to_check"] == [], "empty: the page hides the list"


def test_redo_summary_on_an_accepted_call_puts_it_back_on_the_list(calls, bd_as_user):
    iid = calls(MARISA)
    tick(FakeClaude(GOOD))
    avery = bd_as_user(AVERY)
    accept(avery, iid)
    assert waiting_ids(avery) == []
    ok(avery.patch("/api/bd/interactions/%d" % iid, json={"transcript": "Send me the Jayhawk sealer spec sheet."}))
    ok(avery.post("/api/bd/interactions/%d/redo-summary" % iid))
    [back] = week(avery)["calls_to_check"]
    assert back["id"] == iid and back["check"]["redoing"] is True, "Claude's new words wait for her check"


def test_the_list_is_the_week_persons_calls_only(calls, bd_as_user):
    iid = calls(MARISA)
    assert waiting_ids(bd_as_user(AVERY)) == [iid]
    assert waiting_ids(bd_as_user(BLAIR)) == [], "Blair's week lists Blair's calls"
    assert waiting_ids(bd_as_user(DEVON), "?owner=2") == []
    assert waiting_ids(bd_as_user(DEVON), "?owner=1") == [iid]


def test_an_archived_companys_calls_leave_the_list_and_come_back_on_restore(calls, bd_as_user):
    """Spec #1095 open question 9 (its recommended answer): an Archived account is on no list, so its calls leave
    Calls to check while it is archived, still waiting, and come back on Restore."""
    dana = calls(DANA, "913-555-0101")
    marisa = calls(MARISA)
    avery = bd_as_user(AVERY)
    ok(avery.post("/api/bd/contacts/accounts/%d/archive" % PRAIRIE, json={"archived": True, "reason": "Next year"}))
    assert waiting_ids(avery) == [marisa]
    ok(avery.post("/api/bd/contacts/accounts/%d/archive" % PRAIRIE, json={"archived": False}))
    assert waiting_ids(avery) == [dana, marisa], "still waiting: nothing was accepted for her"


# ── never a row ──────────────────────────────────────────────────────────────────────────────────
def test_the_list_never_changes_done_count_the_pace_or_any_row(calls, bd_db, bd_as_user):
    """The call itself moves its row's facts as any call does (a try, a live talk); the list moves nothing: not
    while the call waits, and not when it is accepted."""
    avery = bd_as_user(AVERY)
    before = week(avery)
    assert before["calls_to_check"] == []
    tasks_before = bd_db.execute("select * from bd.tasks order by id").fetchall()
    iid = calls(DANA, "913-555-0101")                # Dana's company has an open row (task 302)
    tick(FakeClaude(DANA_REPLY))
    listed = week(avery)
    assert [i["id"] for i in listed["calls_to_check"]] == [iid]
    for key in ("done_count", "total", "due_count", "pace", "batches"):
        assert listed[key] == before[key], key
    assert [(t["id"], t["status"]) for t in listed["tasks"]] == [(t["id"], t["status"]) for t in before["tasks"]]
    assert [(r["id"], r["status"], r["section"]) for r in listed["rows"]] == \
        [(r["id"], r["status"], r["section"]) for r in before["rows"]], "no row opened, closed or added"
    accept(avery, iid)
    after = week(avery)
    assert after["calls_to_check"] == []
    for key in ("done_count", "total", "due_count", "pace", "rows", "tasks", "batches", "weekly_meetings",
                "touches_this_week"):
        assert after[key] == listed[key], key
    assert bd_db.execute("select * from bd.tasks order by id").fetchall() == tasks_before


# ── who ──────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("who", [EMERY, FRANKIE])
def test_a_bd_admin_on_someone_elses_week_may_check_their_calls(calls, bd_db, bd_as_user, who):
    iid = calls(MARISA)
    tick(FakeClaude(GOOD))
    [line] = week(bd_as_user(who), "?owner=1")["calls_to_check"]
    assert line["id"] == iid and line["check"]["can_check"] is True
    accept(bd_as_user(who), iid)
    assert check_row(bd_db, iid)["accepted_by"] == who
    assert week(bd_as_user(who), "?owner=1")["calls_to_check"] == []


def test_a_bd_manager_sees_the_list_and_may_not_check_it(calls, bd_db, bd_as_user):
    iid = calls(MARISA)
    tick(FakeClaude(GOOD))
    [line] = week(bd_as_user(DEVON), "?owner=1")["calls_to_check"]
    assert line["id"] == iid and line["check"]["can_check"] is False and line["check"]["can_redo"] is False
    r = bd_as_user(DEVON).post("/api/bd/interactions/%d/accept" % iid, json=seen(iid))
    assert r.status_code == 403
    assert check_row(bd_db, iid)["accepted_at"] is None


def test_a_salesperson_sees_only_her_own_list_and_an_assistant_has_no_this_week(calls, bd_as_user):
    calls(MARISA)
    assert bd_as_user(BLAIR).get("/api/bd/week?owner=1").status_code == 403
    assert bd_as_user(CASEY).get("/api/bd/week").status_code == 403


def test_reading_the_list_logs_no_words_of_the_call(calls, bd_as_user, caplog):
    caplog.set_level(logging.DEBUG)
    calls(MARISA)
    tick(FakeClaude(GOOD))
    week(bd_as_user(AVERY))
    text = "\n".join(r.getMessage() for r in caplog.records)
    for word in ("sealer", "spec sheet", "15th", "Marisa"):
        assert word not in text, word
