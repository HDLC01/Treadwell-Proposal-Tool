"""A follow-up task waiting on somebody here rings the bell: since 2026-10-28, only the decision.

Remind mode (2026-10-23) parked every follow-up as a TASK for the estimator. Since 2026-10-28 the
portal's worker emails the customer itself again, so the one follow-up task left for a person is a
scope group's "Decide the other scopes", and it is the only one that rings. Since #974 the bell
reads the tasks itself each run (bell._followup_task_items, through the portal hook), with no cache
of its own: the task's id is its source key, so a task pending across runs is recorded once.
"""
from datetime import datetime, timedelta, timezone

import bell
import project_facts

NOW = datetime(2026, 10, 23, 15, 0, tzinfo=timezone.utc)


def _portal(monkeypatch, payload=None, boom=False):
    calls = []

    def portal(path, method="GET", body=None):
        calls.append(path)
        if boom:
            raise RuntimeError("down")
        return payload
    monkeypatch.setitem(bell._HOOKS, "portal", portal)
    monkeypatch.setattr(bell, "_portal_configured", lambda: True)
    monkeypatch.setattr(project_facts, "now_utc", lambda: NOW)
    return calls


def test_unconfigured_fetches_nothing(monkeypatch):
    calls = _portal(monkeypatch, {"ok": True, "tasks": [{"id": "t1", "stage": "decision"}]})
    monkeypatch.setattr(bell, "_portal_configured", lambda: False)
    health = {}
    assert bell._followup_task_items(health) == [] and calls == [] and health == {}


def test_a_failure_is_the_portal_down_and_rings_nothing(monkeypatch):
    _portal(monkeypatch, boom=True)
    health = {}
    assert bell._followup_task_items(health) == []
    assert health["portal"] is False


def test_it_reads_the_follow_up_tasks_endpoint(monkeypatch):
    calls = _portal(monkeypatch, {"ok": True, "tasks": []})
    health = {}
    bell._followup_task_items(health)
    assert calls == ["/api/admin/followup-tasks"] and health["portal"] is True


def test_a_due_task_becomes_one_bell_row_that_opens_the_follow_up_tab(monkeypatch):
    _portal(monkeypatch, {"ok": True, "tasks": [
        {"id": "t1", "proposal_id": "p1", "project_name": "Nearman Creek", "stage": "decision",
         "label": "Decide the other scopes", "due_at": "2026-10-23T12:00:00Z"},
        # Not due yet: parked for next week.
        {"id": "t2", "proposal_id": "p2", "project_name": "Later Co", "stage": "decision",
         "due_at": (NOW + timedelta(days=5)).isoformat()},
        {"proposal_id": "p3", "stage": "decision"},             # no id: dropped
        # A cadence reminder left over from remind mode: the worker sends that email itself now.
        {"id": "t4", "proposal_id": "p4", "project_name": "Old Co", "stage": "pre",
         "label": "Second nudge", "due_at": "2026-10-22T12:00:00Z"},
    ]})
    items = bell._followup_task_items()
    assert [i["id"] for i in items] == ["fut:t1"], "a cadence reminder still rings the bell"
    row = items[0]
    assert row["link"] == "/portal.html?open=p1&sec=followup"
    assert row["title"] == "Nearman Creek"
    assert row["body"] == "Decide the other scopes: Nearman Creek"
    assert row["ts"] == "2026-10-23T12:00:00Z"
    assert row["kind"] == "followup_task" and bell.rule_of(row) == "decide_scopes"


def test_a_group_task_opens_an_open_member_not_the_approved_home(monkeypatch):
    _portal(monkeypatch, {"ok": True, "tasks": [
        {"id": "t1", "proposal_id": "home", "project_name": "Halstead", "stage": "decision",
         "approved_scope": {"proposal_id": "home"},
         "scopes": [{"proposal_id": "home"}, {"proposal_id": "s2"}]}]})
    assert bell._followup_task_items()[0]["link"] == "/portal.html?open=s2&sec=followup"
