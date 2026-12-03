"""A job with a Punch is left out of Plan vs Actual (Hanz, 2026-12-04), THROUGH THE API.

"If a project comes or is labeled as punch, do not include it in the project analytics. Basically,
it's omitted from the list. So it doesn't get mixed up." Any job (one Job number's bars, or a job
grouped by name) with a Punch bar anywhere in the calendar read is left out ENTIRELY: not in the
list, the summary counts, the totals, Last week, the Download, the snapshots or Claude's notes,
whether the job finished long ago and came back for its punch or is still running with a punch
booked later. Its Raken project is not "In Raken, not on the calendar": the job IS on the calendar,
it is only left out. A job with no Punch keeps counting every Raken hour, as before. The response
says how many punch jobs it left out of the list ("punch_left_out"), how many Punches that match
no job it left out apart from them ("punch_alone_left_out": such a Punch is no job, so "2 jobs with
a Punch" never counts one), and which calendar bars are theirs ("punch_left_out_ids"), so the page
can say so plainly.

With test_raken_actuals' fakes. "Today" is Wednesday 2026-11-18 (Central). PUBLIC REPO: every
job, number and person is made up.
"""
import pytest

import plan_vs_actual
import pva_claude
import pva_settings
from test_plan_vs_actual import mob
from test_plan_vs_actual_xlsx import download, rows as sheet_rows, summary as summary_sheet
from test_pva_budget import ON_TIME, drafts, estimate  # noqa: F401
from test_raken_actuals import (JOB, _clean, by_key, card, client, fake, get, google,  # noqa: F401
                                project, refresh)

# Finished in June, back for its punch next week.
WAREHOUSE = [mob("w1", "25.178, Example Warehouse (3) (Pat)", "2026-06-01", "2026-06-05", "11"),
             mob("w2", "25.178, Example Warehouse Punch (2) (Pat)", "2026-11-25", "2026-11-25", "11")]
# Still running, its punch booked a month out (past the 14-day window, inside the read).
SCHOOL = [mob("s1", "26.502, Example School (2) (Lee)", "2026-11-09", "2026-11-27", "11"),
          mob("s2", "26.502, Example School Punch (1) (Lee)", "2026-12-14", "2026-12-14", "11")]
# Grouped by name: no Job number on either bar.
BARN = [mob("b1", "Example Barn (2) (Kim)", "2026-11-16", "2026-11-20", "11"),
        mob("b2", "Example Barn Punch (1) (Kim)", "2026-12-01", "2026-12-01", "11")]
# A Punch that matches no job: it was a row of its own.
SHED = [mob("x1", "26.777, Example Shed Punch (1) (Kim)", "2026-11-17", "2026-11-17", "11")]
# Punched in March: outside the window anyway, so not one the list left out.
GARAGE = [mob("g1", "25.100, Example Garage (2) (Pat)", "2026-02-02", "2026-02-06", "11"),
          mob("g2", "25.100, Example Garage Punch (1) (Pat)", "2026-03-02", "2026-03-02", "11")]

LEFT_OUT_IDS = ["b1", "b2", "s1", "s2", "w1", "w2", "x1"]


@pytest.fixture(autouse=True)
def _settings(monkeypatch, tmp_path):
    monkeypatch.setattr(pva_settings, "SETTINGS_FILE", tmp_path / "pva_settings.json")
    pva_settings.reset_for_tests()
    yield
    pva_settings.reset_for_tests()


@pytest.fixture
def world(google, fake, drafts):
    """The Clinic (JOB, 26.501, no punch) clocked in Mon and Tue, 8 hours each. The Warehouse and
    the School have Raken projects with hours in the last two weeks; 26.888 is on no calendar."""
    google.events = [JOB] + WAREHOUSE + SCHOOL + BARN + SHED + GARAGE
    fake.projects = [project("r-1", "26.501", "Example Clinic"),
                     project("r-9", "25.178", "Example Warehouse"),
                     project("r-8", "26.502", "Example School"),
                     project("r-6", "26.777", "Example Shed"),
                     project("r-7", "26.888", "Sample Plant")]
    fake.cards = list(ON_TIME) + [
        card("r-9", "2026-11-16", "w-9", 6),
        card("r-8", "2026-11-16", "w-8", 8), card("r-8", "2026-11-17", "w-8", 8),
        card("r-6", "2026-11-17", "w-6", 4),
        card("r-7", "2026-11-16", "w-7", 5)]
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 100),
                   estimate("d-2", "Example School", "26.502", 50),
                   estimate("d-9", "Example Warehouse", "25.178", 10)]
    return google, fake


def test_every_job_with_a_punch_is_left_out_of_the_list(client, world):
    body = refresh(client)
    assert [p["key"] for p in body["projects"]] == ["job:26.501"]


def test_the_response_says_how_many_punch_jobs_the_list_left_out_and_their_bars(client, world):
    """The Warehouse (finished, punch next week), the School (running) and the Barn (by name) are
    three jobs with a Punch; the Shed is a Punch on its own, counted apart. Each would have been
    listed; the Garage was out of the window."""
    body = get(client)
    assert body["punch_left_out"] == 3
    assert body["punch_alone_left_out"] == 1
    assert body["punch_left_out_ids"] == LEFT_OUT_IDS


def test_a_job_with_no_punch_keeps_counting_every_raken_hour(client, world):
    p = by_key(refresh(client))["job:26.501"]
    assert p["raken"]["state"] == "linked"
    assert p["raken"]["actual_hours"] == 16
    assert p["statuses"] == ["on_plan"]


def test_a_punch_jobs_raken_project_is_not_in_raken_not_on_the_calendar(client, world):
    """r-9 (25.178), r-8 (26.502) and r-6 (26.777) carry left-out jobs' numbers: they are on the
    calendar. Only r-7 (26.888) is listed."""
    body = refresh(client)
    assert [x["number"] for x in body["raken_only"]] == ["26.888"]


def test_the_summary_counts_totals_and_last_week_leave_the_punch_jobs_out(client, world):
    """Only the Clinic: On plan, 16 Actual hours against 100 Budgeted. The School (over its 50
    budgeted, Behind on Nov 9-13) and the Warehouse are in no count and no total."""
    s = refresh(client)["summary"]
    assert s["jobs"] == 1
    assert s["counts"] == {"on_plan": 1, "behind": 0, "over_budget": 0, "not_linked": 0}
    assert s["budget"]["linked_jobs"] == 1 and s["budget"]["jobs"] == 1
    assert s["budget"]["budgeted_hours"] == 100
    assert s["budget"]["projected_total_hours"] == 88, "16 + 3 days x 3 x 8"
    assert s["last_week"]["jobs"] == 1
    assert s["last_week"]["planned_hours"] == 0, "the Clinic had nothing booked Nov 9-13"
    assert s["last_week"]["actual_hours"] == 0


def test_the_download_leaves_the_punch_jobs_out_and_says_how_many(client, world):
    refresh(client)
    _r, wb = download(client)
    assert [x["Name"] for x in sheet_rows(wb)] == ["Example Clinic"]
    assert summary_sheet(wb)["Jobs with a Punch, left out"] == 3
    assert summary_sheet(wb)["Punches that match no job, left out"] == 1


def test_no_snapshot_or_claude_note_is_kept_for_a_punch_job(client, world, monkeypatch):
    kept, noted = [], []
    monkeypatch.setattr(plan_vs_actual.pva_snapshots, "write",
                        lambda rows, today, as_of, hours: kept.append([r["key"] for r in rows]))
    monkeypatch.setattr(pva_claude, "schedule_notes",
                        lambda rows, again: noted.append([r["key"] for r in rows]))
    refresh(client)
    assert kept == [["job:26.501"]]
    assert noted == [["job:26.501"]]


def test_with_no_punch_on_the_calendar_nothing_is_left_out(client, google, fake, drafts):
    google.events = [JOB]
    body = get(client)
    assert [p["key"] for p in body["projects"]] == ["job:26.501"]
    assert body["punch_left_out"] == 0 and body["punch_left_out_ids"] == []
    assert body["punch_alone_left_out"] == 0


def test_a_job_whose_punch_is_its_only_bar_in_the_window_is_still_left_out(client, google, fake,
                                                                          drafts):
    """The Warehouse alone: its main work in June is outside the window, its punch inside."""
    google.events = list(WAREHOUSE)
    body = get(client)
    assert body["projects"] == []
    assert body["punch_left_out"] == 1 and body["punch_left_out_ids"] == ["w1", "w2"]
    assert body["punch_alone_left_out"] == 0
