"""The one provider of a job's allowance (#1163): its value, its state and its source, and that
the page's rows, the Download, the snapshots, the Foremen figures and the alerts all receive it."""
import pytest

import pva_allowance
import pva_alerts
import pva_foremen
import pva_snapshots
from test_pva_budget import drafts, estimate  # noqa: F401
from test_raken_actuals import JOB, _clean, by_key, client, get, google  # noqa: F401


def row(**budget):
    return {"key": "job:26.501", "budget": budget}


@pytest.mark.parametrize("budget, state, hours, source", [
    ({"state": "found", "budgeted_hours": 160}, "shown", 160, "estimate"),
    ({"state": "none", "budgeted_hours": None}, "none", None, None),
    ({"state": "suggested", "budgeted_hours": None}, "none", None, None),
    ({"state": "not_read", "budgeted_hours": None}, "not_read", None, None),
    ({}, "not_read", None, None),
])
def test_the_allowance_of_a_row(budget, state, hours, source):
    a = pva_allowance.of(row(**budget))
    assert (a.state, a.hours, a.source, a.looking) == (state, hours, source, False)


def test_a_budget_still_being_read_says_so():
    assert pva_allowance.of(row(state="none", looking=True)).looking is True


def test_apply_states_the_source_on_the_rows_and_the_extra_jobs(monkeypatch):
    def matched(rows, numbers=(), extra=()):
        rows[0]["budget"] = {"state": "found", "budgeted_hours": 160}
        extra[0]["budget"] = {"state": "none"}

    monkeypatch.setattr(pva_allowance.pva_budget, "apply", matched)
    rows, extra = [{"key": "a"}], [{"key": "b"}]
    pva_allowance.apply(rows, (), extra)
    assert rows[0]["budget_source"] == "estimate" and extra[0]["budget_source"] is None


def test_the_snapshot_and_the_alerts_receive_the_source():
    r = row(state="found", budgeted_hours=160)
    assert pva_snapshots.figures(r)["budget_source"] == "estimate"
    assert pva_alerts.jobs_of({"projects": [r]})[0]["budget_source"] == "estimate"


def test_the_foremen_figures_receive_each_jobs_source():
    job = {"key": "job:26.050", "job_number": "26.050", "name": "Example Plaza",
           "deadline": "2026-03-06", "foreman": "Sam", "punch": False,
           "budget": {"state": "found", "budgeted_hours": 100}}
    side = {"read": True, "raken": {}, "jobs": {job["key"]: {"state": "linked",
                                                             "actual_hours": 80}}}
    out = pva_foremen.figures([job], [], side)
    assert out["jobs"][0]["budget_hours"] == 100
    assert out["budget_sources"] == {"job:26.050": "estimate"}


def test_the_pages_response_carries_each_rows_source(client, google, drafts):
    """The Download is built from these rows."""
    google.events = [JOB]
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 160)]
    assert by_key(get(client))["job:26.501"]["budget_source"] == "estimate"
