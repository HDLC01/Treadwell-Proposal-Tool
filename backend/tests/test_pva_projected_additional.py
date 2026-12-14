"""Project Analytics, Projected additional hours (Hanz, 2026-12-14), THROUGH THE HTTP API.

"We already have the actual hours. So then we could also add in a projected additional hours
column." The column sits between Actual hours and Projected total hours, so the row reads

    Actual hours + Projected additional hours = Projected total hours

Projected additional hours are the hours still to come on the job, and they come from the
calendar (Hanz, 2026-12-14, #945): every Workday ahead from today x its bar's Crew size (the
Budgeted crew size) x the Hours a day, plus the plan of any earlier day Raken's read stopped short
of. The people on site never change them (the Recent crew of #936 is gone). The server sends them
beside Projected total hours (raken_actuals._budget), so the page and the Excel never work them
out again:

  * exactly Projected total hours minus Actual hours, rounded to 2 like its neighbours;
  * None exactly when Projected total hours are None;
  * 0 on a finished job once Raken has read every day; a day it has not read counts at its plan;
  * a row that is Not linked carries neither.

With test_raken_actuals' fake Google calendar and fake Raken, and test_pva_budget's made-up
estimates. "Today" is Wednesday 2026-11-18 (Central). PUBLIC REPO: every job, number and person
is made up.
"""
import datetime as dt

import pytest

import project_calendar as pc
import pva_settings
import raken_actuals
from test_plan_vs_actual import mob
from test_plan_vs_actual_xlsx import download, rows as sheet_rows
from test_pva_budget import ON_TIME, drafts, estimate  # noqa: F401
from test_pva_calendar_crew import EARLY, LATE, linked, two_crew_bar
from test_raken_actuals import (JOB, _clean, by_key, card, client, fake, get, google,  # noqa: F401
                                project, refresh)

KEY = "projected_additional_hours"


@pytest.fixture(autouse=True)
def _settings(monkeypatch, tmp_path):
    """An empty data folder for the hours-a-day setting: 8 until a test changes it."""
    monkeypatch.setattr(pva_settings, "SETTINGS_FILE", tmp_path / "pva_settings.json")
    pva_settings.reset_for_tests()
    yield
    pva_settings.reset_for_tests()


def clinic(fake, cards=None):
    """Raken project r-1 carries 26.501; Mon and Tue clocked, 8 hours each: 16 Actual hours."""
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = list(ON_TIME if cards is None else cards)


def adds_up(r):
    """Actual hours + Projected additional hours = Projected total hours, as the server sent them."""
    return round(r["actual_hours"] + r[KEY], 2) == r["projected_total_hours"]


def test_a_running_job_has_the_workdays_from_today_still_to_come(client, google, drafts, fake):
    """JOB runs Mon Nov 16 to Fri Nov 20 with 3 people: 16 Actual hours, then Wed (today), Thu
    and Fri ahead, 3 x 3 x 8 = 72 still to come, 88 in all."""
    google.events = [JOB]
    clinic(fake)
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 100)]
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert (r["actual_hours"], r[KEY], r["projected_total_hours"]) == (16, 72, 88)
    assert adds_up(r)


def test_a_job_whose_bars_have_all_ended_has_none_still_to_come(client, google, drafts, fake):
    """Example Depot ran Mon Nov 9 to Fri Nov 13: projected at its Actual hours, 0 still to come.
    Example Hall's last day is today: 1 x 1 x 8 = 8 still to come."""
    google.events = [mob("d", "26.502, Example Depot (2) (Lee)", "2026-11-09", "2026-11-13", "11"),
                     mob("h", "26.503, Example Hall (1) (Lee)", "2026-11-16", "2026-11-18", "11")]
    fake.projects = [project("r-2", "26.502", "Example Depot"),
                     project("r-3", "26.503", "Example Hall")]
    fake.cards = ([card("r-2", "2026-11-%02d" % d, "w-2", 8) for d in range(9, 14)]
                  + [card("r-3", "2026-11-16", "w-3", 8), card("r-3", "2026-11-17", "w-3", 6)])
    rows = by_key(refresh(client))
    depot, hall = rows["job:26.502"]["raken"], rows["job:26.503"]["raken"]
    assert depot[KEY] == 0 and depot["projected_total_hours"] == depot["actual_hours"] == 40
    assert hall[KEY] == 8 and hall["projected_total_hours"] == 22
    assert adds_up(depot) and adds_up(hall)


def test_the_days_ahead_count_at_the_calendar_crew_whoever_is_on_site(
        client, google, drafts, fake):
    """Booked for 2 from Mon Nov 9; the last 5 days clocked 3 people each. Wed, Thu and Fri still
    count at the calendar's 2: 3 x 2 x 8 = 48 still to come, 152 + 48 = 200 (not the 72 and 224
    the Recent crew of 3 gave before #945)."""
    google.events = [two_crew_bar()]
    linked(fake, {**{d: 2 for d in EARLY}, **{d: 3 for d in LATE}}, 200, drafts)
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert "recent_crew" not in r
    assert (r["actual_hours"], r[KEY], r["projected_total_hours"]) == (152, 48, 200)
    assert adds_up(r)


def test_a_finished_job_still_counts_a_day_raken_has_not_read(
        client, google, drafts, fake, monkeypatch):
    """Example Hall (1) ran Mon Nov 16 to Wed Nov 18. Raken was read on Wednesday, through Tuesday:
    8 + 6 = 14 Actual hours. Opened on Friday Nov 20 the bar has ended, but Wednesday was never
    read, so it counts at its plan, 1 x 8 = 8 still to come, 22 in all. Example Depot, all of
    whose days were read, has 0."""
    google.events = [mob("d", "26.502, Example Depot (2) (Lee)", "2026-11-09", "2026-11-13", "11"),
                     mob("h", "26.503, Example Hall (1) (Lee)", "2026-11-16", "2026-11-18", "11")]
    fake.projects = [project("r-2", "26.502", "Example Depot"),
                     project("r-3", "26.503", "Example Hall")]
    fake.cards = ([card("r-2", "2026-11-%02d" % d, "w-2", 8) for d in range(9, 14)]
                  + [card("r-3", "2026-11-16", "w-3", 8), card("r-3", "2026-11-17", "w-3", 6)])
    refresh(client)
    monkeypatch.setattr(pc, "today_central", lambda: dt.date(2026, 11, 20))
    pc.cache_clear()
    rows = by_key(get(client))
    depot, hall = rows["job:26.502"]["raken"], rows["job:26.503"]["raken"]
    assert (hall["actual_hours"], hall[KEY], hall["projected_total_hours"]) == (14, 8, 22)
    assert hall["not_read_hours"] == 8
    assert (depot["actual_hours"], depot[KEY], depot["projected_total_hours"]) == (40, 0, 40)


def test_a_day_the_raken_read_stopped_short_of_counts_at_its_plan(
        client, google, drafts, fake, monkeypatch):
    """Raken was read on Wednesday (through Tuesday: 16 Actual hours); the list is opened on
    Friday Nov 20. Wed and Thu were not read, so they count at their plan (2 x 3 x 8 = 48), and
    Friday is today, the one day ahead (24): 72 still to come, 88 in all."""
    google.events = [JOB]
    clinic(fake)
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 60)]
    refresh(client)
    monkeypatch.setattr(pc, "today_central", lambda: dt.date(2026, 11, 20))
    pc.cache_clear()
    r = by_key(get(client))["job:26.501"]["raken"]
    assert r["not_read_hours"] == 48
    assert (r["actual_hours"], r[KEY], r["projected_total_hours"]) == (16, 72, 88)


def test_quarter_hours_still_add_up_to_the_projection(client, google, drafts, fake):
    """Time cards in odd minutes: the figure is Projected total minus Actual at two decimals, so the
    three columns add up as sent. 7.33 + 7.67 = 15 Actual hours, + 72 = 87."""
    google.events = [JOB]
    clinic(fake, [card("r-1", "2026-11-16", "w-1", 7.33), card("r-1", "2026-11-17", "w-1", 7.67)])
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert r[KEY] == 72 and adds_up(r)


def test_no_projection_means_no_projected_additional_hours():
    """A row that carries no hours ahead has no Projected total hours, so none still to come."""
    side = raken_actuals._budget({"budget": {}}, 16.0, "2026-11-17")
    assert side["projected_total_hours"] is None and side[KEY] is None
    side = raken_actuals._budget({"budget": {}, "planned_hours_ahead": 24}, 16.0, "2026-11-17")
    assert (side["projected_total_hours"], side[KEY]) == (40, 24)


def test_a_row_not_linked_carries_none(client, google, drafts, fake):
    """No Raken project carries the Job number: Not linked, with no Raken figures at all."""
    google.events = [JOB]
    fake.projects = []
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert r["state"] == raken_actuals.STATE_NOT_LINKED
    assert KEY not in r and "projected_total_hours" not in r


def test_the_excel_download_reads_actual_plus_additional_equals_total_left_to_right(
        client, google, drafts, fake):
    """Actual hours | Projected additional hours | Projected total hours, then Budgeted hours and
    Over/under (Budgeted - Projected total), so the sum reads left to right and Budgeted hours sit
    beside the Over/under worked out from them."""
    google.events = [JOB]
    clinic(fake)
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 100)]
    refresh(client)
    _r, wb = download(client)
    (row,) = sheet_rows(wb)
    assert (row["Actual hours"], row["Projected additional hours"],
            row["Projected total hours"]) == (16, 72, 88)
    ws = wb["Plan vs Actual"]
    header = [c.value for c in ws[1]]
    a = header.index("Actual hours")
    assert header[a:a + 5] == ["Actual hours", "Projected additional hours",
                               "Projected total hours", "Budgeted hours", "Over/under"]
    i, t = a + 1, a + 2
    assert ws[2][i].number_format == ws[2][a].number_format == ws[2][t].number_format
