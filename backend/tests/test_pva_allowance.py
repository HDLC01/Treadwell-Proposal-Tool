"""The one provider of a job's allowance (#1163): its value, its state and its source, and that
the page's rows, the Download, the snapshots, the Foremen figures and the alerts all receive it."""
import pytest

import pva_allowance
import pva_alerts
import pva_foremen
import pva_snapshots
import raken_actuals
from test_raken_actuals import (JOB, _clean, budgeted, by_key, client, fake, google,  # noqa: F401
                                project, refresh)


def row(**budget):
    return {"key": "job:26.501", "budget": budget}


@pytest.mark.parametrize("budget, state, hours, source", [
    ({"state": "shown", "budgeted_hours": 160, "source": "raken"}, "shown", 160, "raken"),
    ({"state": "none", "budgeted_hours": None}, "none", None, None),
    ({"state": "not_read", "budgeted_hours": None}, "not_read", None, None),
    ({"state": "shown", "budgeted_hours": None}, "not_read", None, None),
    ({}, "not_read", None, None),
])
def test_the_allowance_of_a_row(budget, state, hours, source):
    a = pva_allowance.of(row(**budget))
    assert (a.state, a.hours, a.source) == (state, hours, source)


def test_apply_states_the_budget_and_source_on_the_rows_and_the_extra_jobs(monkeypatch):
    def lookup():
        return lambda r: ({"state": "shown", "budgeted_hours": 160, "source": "raken"}
                          if r["key"] == "a" else None)

    monkeypatch.setattr(raken_actuals, "budget_lookup", lookup)
    rows, extra = [{"key": "a"}], [{"key": "b"}]
    pva_allowance.apply(rows, extra)
    assert rows[0]["budget_source"] == "raken"
    assert extra[0]["budget"] is None and extra[0]["budget_source"] is None


def test_the_snapshot_and_the_alerts_receive_the_source():
    r = row(state="shown", budgeted_hours=160, source="raken")
    assert pva_snapshots.figures(r)["budget_source"] == "raken"
    assert pva_alerts.jobs_of({"projects": [r]})[0]["budget_source"] == "raken"


def test_the_foremen_figures_receive_each_jobs_source():
    job = {"key": "job:26.050", "job_number": "26.050", "name": "Example Plaza",
           "deadline": "2026-03-06", "foreman": "Sam", "punch": False,
           "budget": {"state": "shown", "budgeted_hours": 100, "source": "raken"}}
    side = {"read": True, "raken": {}, "jobs": {job["key"]: {"state": "linked",
                                                             "actual_hours": 80}}}
    out = pva_foremen.figures([job], [], side)
    assert out["jobs"][0]["budget_hours"] == 100
    assert out["budget_sources"] == {"job:26.050": "raken"}


def test_the_pages_response_carries_each_rows_source(client, google, fake):
    """The Download is built from these rows."""
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.budgeted = budgeted(("26.501", 160))
    assert by_key(refresh(client))["job:26.501"]["budget_source"] == "raken"
