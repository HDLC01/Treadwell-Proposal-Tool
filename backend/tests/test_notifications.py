"""Basisboard and the Lead inbox, diffed against their last read (#974, spec #967).

Since #974 this module reads only Basisboard's board and the Lead inbox. Its old JSON state file,
the CRM diff, the portal messages, the follow-up tasks and the deadlines are gone: a Customer's
steps come from the portal's outbox (bell_outbox), bid dates from the Project scan, and, since
#975, "Decide the other scopes" from the outbox too (scope_decision rows). The two snapshots live in the bell's store
(notification_sources), with no cap on their size, and are saved only after the items they found
were recorded.
"""
import json

import pytest

import notification_store as store
import notifications as n
from conftest import FakeClient


@pytest.fixture
def bb(monkeypatch):
    db = FakeClient({})
    monkeypatch.setattr(store, "get_client", lambda: db)
    state = {"projects": [], "messages": [], "pipeline_ok": True, "inbox_ok": True}
    monkeypatch.setattr(n.basisboard_client, "is_configured", lambda: True)
    monkeypatch.setattr(n.basisboard_client, "get_pipeline", lambda: {
        "ok": state["pipeline_ok"], "projects": list(state["projects"])})
    monkeypatch.setattr(n.basisboard_client, "get_inbox", lambda status="unlinked": {
        "ok": state["inbox_ok"], "messages": list(state["messages"])})
    state["db"] = db
    return state


def _bid(i, stage="s1", name=None, awarded=False):
    return {"id": i, "stage_id": stage, "stage_name": stage.upper(), "awarded": awarded,
            "name": name or "Bid " + i}


def _lead(i, kind="bid_invite", spam=False):
    return {"id": i, "communicationType": kind, "isSpam": spam,
            "project": {"name": "Lead " + i}, "company": {"name": "Acme"}}


def _read(**kw):
    items, saves = n.collect_items(basisboard=True, **kw)
    for save in saves:
        save()
    return items


def test_the_first_read_is_a_baseline_and_the_second_reports_what_moved(bb):
    bb["projects"] = [_bid("o1"), _bid("o2")]
    bb["messages"] = [_lead("m1")]
    assert _read() == []

    bb["projects"] = [_bid("o1", "s2"), _bid("o2", awarded=True), _bid("o3")]
    bb["messages"] = [_lead("m1"), _lead("m2"), _lead("m3", spam=True), _lead("m4", "reply")]
    kinds = sorted((i["kind"], str(i["ref"])) for i in _read())
    assert kinds == [("lead_new", "m2"), ("pipeline_awarded", "o2"), ("pipeline_new", "o3"),
                     ("pipeline_stage", "o1")]
    assert _read() == [], "nothing moved: nothing to say"


def test_a_named_baseline_announces_nothing_even_with_a_snapshot(bb):
    bb["projects"] = [_bid("o1")]
    _read()
    bb["projects"] = [_bid("o1", "s2")]
    assert _read(baseline=("pipeline",)) == []
    bb["projects"] = [_bid("o1", "s3")]
    assert [i["kind"] for i in _read()] == ["pipeline_stage"]


def test_the_snapshots_live_in_the_store_with_no_cap(bb):
    bb["projects"] = [_bid("o%d" % i) for i in range(1200)]
    bb["messages"] = [_lead("m%d" % i) for i in range(900)]
    _read()
    board = json.loads(store.source(n.PIPELINE_SNAPSHOT)["read_cursor"])
    inbox = json.loads(store.source(n.INBOX_SNAPSHOT)["read_cursor"])
    assert len(board) == 1200 and len(inbox) == 900
    bb["projects"].append(_bid("o-new"))
    assert [i["ref"] for i in _read()] == ["o-new"], "the 1,201st bid is news, the rest are not"


def test_a_snapshot_is_saved_only_when_its_save_runs(bb):
    """The worker runs the saves after recording, so a read whose items failed to record is read
    again next time instead of being lost."""
    bb["projects"] = [_bid("o1")]
    _read()
    bb["projects"] = [_bid("o1", "s2")]
    items, saves = n.collect_items(basisboard=True)
    assert len(items) == 1 and saves
    items_again, _ = n.collect_items(basisboard=True)
    assert [i["ref"] for i in items_again] == ["o1"], "not saved yet: the same move is still news"


def test_a_failed_or_stale_read_keeps_the_snapshot(bb):
    bb["projects"] = [_bid("o1")]
    _read()
    bb["pipeline_ok"] = False
    bb["projects"] = []
    assert _read() == []
    bb["pipeline_ok"] = True
    bb["projects"] = [_bid("o1")]
    assert _read() == [], "an outage is not every bid disappearing and coming back"


def test_off_or_unconfigured_reads_nothing(bb, monkeypatch):
    calls = []
    monkeypatch.setattr(n.basisboard_client, "get_pipeline", lambda: calls.append(1) or {})
    assert n.collect_items(basisboard=False) == ([], [])
    monkeypatch.setattr(n.basisboard_client, "is_configured", lambda: False)
    assert n.collect_items(basisboard=True) == ([], [])
    assert calls == []


def test_the_old_state_and_diffs_are_gone():
    """#974 deleted them. A second copy of a Customer's steps would announce them twice."""
    for gone in ("get_notifications", "mark_seen", "add_lead_estimate", "STATE_PATH",
                 "_crm_step_items", "_refresh_portal_messages", "_refresh_followup_tasks",
                 "_deadline_items", "_load_state", "_save_state"):
        assert not hasattr(n, gone), gone
