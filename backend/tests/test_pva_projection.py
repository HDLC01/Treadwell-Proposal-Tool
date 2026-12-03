"""Project Analytics, Treadwell's own projection (#878, spec #875), THROUGH THE HTTP API.

Raken will not give us its projected hours, so Treadwell works them out itself on every GET from
the last Raken read and the calendar (GLOSSARY.md, Projected total hours):

    Projected total hours = Actual hours so far
                            + for each of the job's calendar bars, the Workdays from today up to
                              that bar's last day x its Crew size x the hours a day

  * today counts exactly once: Raken is read through yesterday, so today is one of the days ahead;
    a read that did cover today (never the morning run) counts today as Actual hours, not ahead;
  * every bar with the job's Job number counts, phases and Punches included: one job;
  * a job whose bars have all ended is projected at its Actual hours;
  * a bar with no Crew size adds nothing (the row already says "Crew size missing");
  * the hours a day are an admin setting, 8 until an admin changes it, and the same number drives
    Planned hours;
  * Over budget when Projected total hours are above Budgeted hours; Over/under = Budgeted -
    Projected, in hours; On plan = linked, not Behind and not Over budget, with or without
    Budgeted hours;
  * the summary strip, the status filter, the Excel download and the snapshots carry the same
    numbers.

With test_raken_actuals' fake Google calendar and fake Raken, and test_pva_budget's made-up
estimates. "Today" is Wednesday 2026-11-18 (Central): so far runs through Tuesday 2026-11-17 and
the days ahead start today. PUBLIC REPO: every job, number and person is made up.
"""
import datetime as dt

import pytest

import plan_vs_actual
import project_calendar as pc
import pva_settings
import pva_snapshots
import raken_actuals
from test_plan_vs_actual import mob
from test_plan_vs_actual_xlsx import download, rows as sheet_rows, summary
from test_pva_budget import ON_TIME, as_admin, drafts, estimate  # noqa: F401
from test_raken_actuals import (JOB, _clean, by_key, card, client, fake, get, google,  # noqa: F401
                                project, refresh)

SETTINGS = "/api/project-analytics/settings"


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


# ── the rule on one job ───────────────────────────────────────────────────────
def test_a_running_job_is_projected_at_its_actual_hours_plus_the_workdays_from_today(
        client, google, drafts, fake):
    """JOB runs Mon Nov 16 to Fri Nov 20 with 3 people. 16 Actual hours (Mon and Tue), then Wed,
    Thu and Fri ahead: 16 + 3 x 3 x 8 = 88. Today counts once: Raken reads through yesterday, so
    today is not in Actual hours, and the days ahead start today."""
    google.events = [JOB]
    clinic(fake)
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 100)]
    p = by_key(refresh(client))["job:26.501"]
    r = p["raken"]
    assert r["actual_hours"] == 16
    assert p["planned_hours_ahead"] == 72, "Wed (today), Thu and Fri"
    assert r["projected_total_hours"] == 88
    assert r["over_under"] == 12
    assert p["statuses"] == ["on_plan"]
    assert "projection_below_actual" not in r, "the projection never falls below Actual hours"


def test_a_read_that_covers_today_counts_today_as_actual_hours_not_ahead(
        client, google, drafts, fake, monkeypatch):
    """The morning run never reads today, but should a read ever cover it (a "Refresh now" late in
    the day reading today's time cards), today is counted once, as Actual hours: 16 + 5 today =
    21 Actual hours, then Thu and Fri ahead: 21 + 2 x 3 x 8 = 69. Today's plan is not added on top.
    Days booked and clocked still stop at yesterday, so a half-finished today never makes a job
    Behind."""
    google.events = [JOB]
    clinic(fake, ON_TIME + [card("r-1", "2026-11-18", "w-1", 5)])
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 100)]
    span = raken_actuals.span
    monkeypatch.setattr(raken_actuals, "span",
                        lambda listed, today, keep_last=False: (span(listed, today, keep_last)[0],
                                                                today))
    p = by_key(refresh(client))["job:26.501"]
    r = p["raken"]
    assert max(b for _a, b, _o in fake.card_calls) == "2026-11-18", "the read covered today"
    assert r["actual_hours"] == 21
    assert r["projected_total_hours"] == 69, "today counted once, as Actual hours"
    assert r["over_under"] == 31
    assert (r["days_booked"], r["days_clocked"]) == (2, 2)
    assert p["statuses"] == ["on_plan"]


def test_a_read_that_covers_today_with_no_hours_yet_still_counts_today_once(
        client, google, drafts, fake, monkeypatch):
    """Read late in the day, but nobody's time card for today is in yet: today counts as its 0
    Actual hours, not at its plan as well. 16 + 2 x 3 x 8 = 64."""
    google.events = [JOB]
    clinic(fake)
    span = raken_actuals.span
    monkeypatch.setattr(raken_actuals, "span",
                        lambda listed, today, keep_last=False: (span(listed, today, keep_last)[0],
                                                                today))
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert r["actual_hours"] == 16 and r["projected_total_hours"] == 64


def test_every_bar_with_the_job_number_counts_phases_and_punches_included(
        client, google, drafts, fake):
    """Phase 2 (Mon Nov 30 and Tue Dec 1, 2 people) and a Punch (Wed Dec 2, 1 person) carry the
    Job number, so they are the same job: 16 + 3 x 3 x 8 + 2 x 2 x 8 + 1 x 1 x 8 = 128."""
    google.events = [JOB,
                     mob("p2", "26.501, Example Clinic Phase 2 (2) (Pat)", "2026-11-30", "2026-12-01", "11"),
                     mob("pu", "26.501, Example Clinic Punch (1) (Pat)", "2026-12-02", "2026-12-02", "11")]
    clinic(fake)
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 100)]
    rows = by_key(refresh(client))
    assert list(rows) == ["job:26.501"], "one job"
    p = rows["job:26.501"]
    assert p["planned_hours_ahead"] == 72 + 32 + 8
    assert p["raken"]["projected_total_hours"] == 128
    assert p["raken"]["over_under"] == -28
    assert p["statuses"] == ["over_budget"]


def test_a_phase_more_than_two_weeks_ahead_still_counts_in_the_projection(
        client, google, drafts, fake):
    """Phase 2 starts Mon Dec 7, past the two weeks the list looks ahead, with 2 people Mon to Fri:
    16 + 3 x 3 x 8 + 5 x 2 x 8 = 168 against 100 Budgeted hours, so Over budget. It is the same
    job, so its Deadline is Phase 2's last day."""
    google.events = [JOB, mob("p2", "26.501, Example Clinic Phase 2 (2) (Pat)",
                              "2026-12-07", "2026-12-11", "11")]
    clinic(fake)
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 100)]
    p = by_key(refresh(client))["job:26.501"]
    assert p["planned_hours_ahead"] == 72 + 80
    assert p["raken"]["projected_total_hours"] == 168 and p["raken"]["over_under"] == -68
    assert p["statuses"] == ["over_budget"]
    assert (p["deadline"], p["timing"], p["workdays_left"]) == ("2026-12-11", "running", 18)
    assert p["day_by_day"][-1]["date"] == "2026-11-20", "the day-by-day still looks two weeks ahead"


def test_a_job_between_phases_is_running_and_projected_with_its_next_phase(
        client, google, drafts, fake):
    """Phase 1 ran Mon Nov 9 to Fri Nov 13 with 3 people, all clocked in: 120 Actual hours. Phase 2
    runs Mon Dec 14 to Fri Dec 18 with 3 people: 120 more, so 240 against 150 Budgeted hours."""
    google.events = [
        mob("p1", "26.501, Example Clinic (3) (Pat)", "2026-11-09", "2026-11-13", "11"),
        mob("p2", "26.501, Example Clinic Phase 2 (3) (Pat)", "2026-12-14", "2026-12-18", "11")]
    clinic(fake, [card("r-1", "2026-11-%02d" % d, w, 8)
                  for d in range(9, 14) for w in ("w-1", "w-2", "w-3")])
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 150)]
    p = by_key(refresh(client))["job:26.501"]
    assert (p["timing"], p["deadline"]) == ("running", "2026-12-18")
    assert p["raken"]["actual_hours"] == 120
    assert p["raken"]["projected_total_hours"] == 240 and p["raken"]["over_under"] == -90
    assert p["statuses"] == ["over_budget"]


def test_a_raken_read_from_an_earlier_day_still_counts_the_days_it_did_not_read(
        client, google, drafts, fake, monkeypatch):
    """Raken was read on Wednesday (through Tuesday: 16 Actual hours) and the list is opened on
    Friday Nov 20. Wednesday and Thursday are in neither the read nor the days ahead, so they count
    at their plan, and Friday is today, the first day ahead: 16 + 2 x 3 x 8 + 1 x 3 x 8 = 88
    against 60 Budgeted hours. Every Workday counts once."""
    google.events = [JOB]
    clinic(fake)
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 60)]
    refresh(client)
    monkeypatch.setattr(pc, "today_central", lambda: dt.date(2026, 11, 20))
    pc.cache_clear()
    body = get(client)
    assert body["raken"]["stale"] is True
    p = by_key(body)["job:26.501"]
    assert p["raken"]["actual_hours"] == 16 and p["planned_hours_ahead"] == 24
    assert p["raken"]["projected_total_hours"] == 88 and p["raken"]["over_under"] == -28
    assert p["statuses"] == ["over_budget"]


def test_a_job_whose_bars_have_all_ended_is_projected_at_its_actual_hours(
        client, google, drafts, fake):
    """Example Depot ran Mon Nov 9 to Fri Nov 13, so it is projected at its Actual hours. Example
    Hall's last day is today, which is still ahead: 14 + 1 x 1 x 8 = 22."""
    google.events = [mob("d", "26.502, Example Depot (2) (Lee)", "2026-11-09", "2026-11-13", "11"),
                     mob("h", "26.503, Example Hall (1) (Lee)", "2026-11-16", "2026-11-18", "11")]
    fake.projects = [project("r-2", "26.502", "Example Depot"),
                     project("r-3", "26.503", "Example Hall")]
    fake.cards = ([card("r-2", "2026-11-%02d" % d, "w-2", 8) for d in range(9, 14)]
                  + [card("r-3", "2026-11-16", "w-3", 8), card("r-3", "2026-11-17", "w-3", 6)])
    drafts.rows = [estimate("d-2", "Example Depot", "26.502", 30),
                   estimate("d-3", "Example Hall", "26.503", 24)]
    rows = by_key(refresh(client))
    depot, hall = rows["job:26.502"], rows["job:26.503"]
    assert depot["planned_hours_ahead"] == 0 and hall["planned_hours_ahead"] == 8
    assert depot["raken"]["projected_total_hours"] == 40 == depot["raken"]["actual_hours"]
    assert depot["raken"]["over_under"] == -10 and depot["statuses"] == ["over_budget"]
    assert hall["raken"]["projected_total_hours"] == 22 and hall["raken"]["over_under"] == 2
    assert hall["statuses"] == ["on_plan"]


def test_a_bar_with_no_crew_size_adds_nothing_and_the_row_says_crew_size_missing(
        client, google, drafts, fake):
    """Two bars: one with no Crew size, one with 2 people on Thu and Fri. Only the second adds."""
    google.events = [mob("a", "26.501, Example Clinic", "2026-11-16", "2026-11-20", "11"),
                     mob("b", "26.501, Example Clinic (2) (Pat)", "2026-11-19", "2026-11-20", "11")]
    clinic(fake)
    p = by_key(refresh(client))["job:26.501"]
    assert p["crew_size_missing"] is True
    assert p["planned_hours_ahead"] == 2 * 2 * 8
    assert p["raken"]["projected_total_hours"] == 16 + 32


def test_weekends_are_never_ahead(client, google, drafts, fake):
    """Wed Nov 18 (today) to Tue Nov 24: Wed, Thu, Fri, Mon and Tue are ahead, the weekend is not."""
    google.events = [mob("j", "26.501, Example Clinic (1) (Pat)", "2026-11-16", "2026-11-24", "11")]
    clinic(fake)
    p = by_key(refresh(client))["job:26.501"]
    assert p["planned_hours_ahead"] == (3 + 2) * 8, "Wed Nov 18 to Fri, then Mon and Tue"


def test_a_job_can_be_behind_and_over_budget_at_once(client, google, drafts, fake):
    """Tue was missed: 8 Actual hours, + 72 ahead = 80 against 75 Budgeted hours."""
    google.events = [JOB]
    clinic(fake, [card("r-1", "2026-11-16", "w-1", 8)])
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 75)]
    p = by_key(refresh(client))["job:26.501"]
    assert p["raken"]["projected_total_hours"] == 80 and p["raken"]["over_under"] == -5
    assert p["statuses"] == ["behind", "over_budget"]


def test_a_projection_exactly_on_budget_is_not_over_budget(client, google, drafts, fake):
    google.events = [JOB]
    clinic(fake)
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 88)]
    p = by_key(refresh(client))["job:26.501"]
    assert p["raken"]["over_under"] == 0 and p["statuses"] == ["on_plan"]


def test_a_job_with_no_budgeted_hours_is_projected_and_can_be_on_plan(client, google, drafts, fake):
    google.events = [JOB]
    clinic(fake)
    p = by_key(refresh(client))["job:26.501"]
    assert p["raken"]["budget"] == "none"
    assert p["raken"]["projected_total_hours"] == 88, "the projection is the job's, budget or not"
    assert p["raken"]["over_under"] is None
    assert p["statuses"] == ["on_plan"]


def test_a_job_whose_estimates_were_not_read_gets_no_status(client, google, drafts, fake):
    google.events = [JOB]
    clinic(fake)
    drafts.fail_estimates = True
    p = by_key(refresh(client))["job:26.501"]
    assert p["raken"]["budget"] == "not_read" and p["raken"]["over_under"] is None
    assert p["statuses"] == []


# ── the hours a day: an admin setting, 8 until changed ────────────────────────
def test_the_hours_a_day_are_8_until_an_admin_changes_them_and_drive_every_planned_figure(
        client, google, drafts, fake, as_admin):
    google.events = [JOB]
    clinic(fake)
    body = refresh(client)
    assert body["hours_per_workday"] == 8
    r = client.put(SETTINGS, json={"hours_per_workday": 10})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["hours_per_workday"] == 10, "the answer is the whole list, with the new number"
    p = by_key(body)["job:26.501"]
    assert p["planned_hours"] == 2 * 3 * 10
    assert p["planned_hours_ahead"] == 3 * 3 * 10
    assert p["raken"]["projected_total_hours"] == 16 + 90
    assert {d["date"]: d["planned_hours"] for d in p["day_by_day"]}["2026-11-19"] == 30
    assert body["summary"]["last_week"]["planned_hours"] is not None


def test_the_hours_a_day_survive_a_restart(client, google, drafts, fake, as_admin):
    google.events = [JOB]
    assert client.put(SETTINGS, json={"hours_per_workday": "9"}).status_code == 200
    pva_settings.reset_for_tests()
    assert get(client)["hours_per_workday"] == 9


@pytest.mark.parametrize("bad", [0, 25, 7.5, "eight", "", None, True, [8],
                                 "１０", "٣"])
def test_hours_a_day_that_are_not_a_whole_number_from_1_to_24_are_refused_plainly(
        client, google, drafts, fake, as_admin, bad):
    google.events = [JOB]
    r = client.put(SETTINGS, json={"hours_per_workday": bad})
    assert r.status_code == 400
    assert r.json()["detail"] == "Hours a day must be a whole number from 1 to 24."
    assert get(client)["hours_per_workday"] == 8


def test_only_an_admin_changes_the_hours_a_day(client, google, drafts, fake):
    google.events = [JOB]
    r = client.put(SETTINGS, json={"hours_per_workday": 10})
    assert r.status_code == 403
    assert get(client)["hours_per_workday"] == 8


def test_a_setting_that_cannot_be_saved_says_so_and_keeps_the_old_one(
        client, google, drafts, fake, as_admin, monkeypatch):
    def refuse(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(pva_settings, "write_json", refuse)
    google.events = [JOB]
    r = client.put(SETTINGS, json={"hours_per_workday": 10})
    assert r.status_code == 503
    assert r.json()["detail"] == pva_settings.NOT_SAVED_MESSAGE
    assert get(client)["hours_per_workday"] == 8


def test_an_unreadable_settings_file_reads_as_8(client, google, drafts, fake):
    pva_settings.SETTINGS_FILE.write_text("{not json", encoding="utf-8")
    google.events = [JOB]
    assert get(client)["hours_per_workday"] == 8


# ── the strip, the filters, the download and the snapshots agree with the rows ─
THREE = [JOB,
         mob("k", "26.502, Example Depot (4) (Sam)", "2026-11-16", "2026-11-20", "2"),
         mob("h", "26.503, Example Hall (1) (Lee)", "2026-11-16", "2026-11-20", "9")]


def three(fake, drafts):
    """Clinic: 16 + 72 = 88 of 100 (+12). Depot: 16 + 3 x 4 x 8 = 112 of 60 (-52), Over budget.
    Hall: 16 + 3 x 1 x 8 = 40, no estimate, On plan."""
    fake.projects = [project("r-1", "26.501", "Example Clinic"),
                     project("r-2", "26.502", "Example Depot"),
                     project("r-3", "26.503", "Example Hall")]
    fake.cards = [card(r, day, "w-" + r, 8) for r in ("r-1", "r-2", "r-3")
                  for day in ("2026-11-16", "2026-11-17")]
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 100),
                   estimate("d-2", "Example Depot", "26.502", 60)]


def test_the_summary_strip_counts_and_totals_use_the_projection(client, google, drafts, fake):
    google.events = list(THREE)
    three(fake, drafts)
    body = refresh(client)
    rows = by_key(body)
    assert rows["job:26.502"]["raken"]["projected_total_hours"] == 112
    assert rows["job:26.502"]["statuses"] == ["over_budget"]
    s = body["summary"]
    assert s["counts"] == {"on_plan": 2, "behind": 0, "over_budget": 1, "not_linked": 0}
    assert s["budget"] == {"budgeted_hours": 160, "projected_total_hours": 200, "over_under": -40,
                           "jobs": 2, "linked_jobs": 3}, "the jobs with Budgeted hours only"


def test_the_over_budget_filter_and_the_download_list_the_same_jobs_with_the_same_numbers(
        client, google, drafts, fake):
    google.events = list(THREE)
    three(fake, drafts)
    body = refresh(client)
    shown = plan_vs_actual.visible_projects(body, "", "over_budget")
    assert [p["key"] for p in shown] == ["job:26.502"]
    _, wb = download(client, status="over_budget")
    got = sheet_rows(wb)
    assert [(x["Job number"], x["Projected total hours"], x["Over/under"], x["Statuses"])
            for x in got] == [("26.502", 112, -52, "Over budget")]
    s = summary(wb)
    assert (s["Over budget"], s["Projected total hours"], s["Over/under"]) == (1, 200, -40)


def test_the_download_shows_the_projection_of_a_job_with_no_budgeted_hours(
        client, google, drafts, fake):
    """Hall has no estimate: its Projected total hours (40) are in the sheet, Over/under is not."""
    google.events = list(THREE)
    three(fake, drafts)
    refresh(client)
    _, wb = download(client)
    hall = {x["Job number"]: x for x in sheet_rows(wb)}["26.503"]
    assert (hall["Budgeted hours"], hall["Projected total hours"], hall["Over/under"]) == (
        None, 40, None)


def test_a_snapshot_keeps_the_projection_and_the_hours_ahead(client, google, drafts, fake,
                                                             monkeypatch, fake_supabase):
    db = fake_supabase()
    monkeypatch.setattr(pva_snapshots, "get_client", lambda: db)
    google.events = list(THREE)
    three(fake, drafts)
    refresh(client)
    snaps = {r["project_key"]: r["figures"] for r in db.store.get("pva_snapshots", [])}
    depot = snaps["job:26.502"]
    assert depot["planned_hours_ahead"] == 96
    assert (depot["raken"]["projected_total_hours"], depot["raken"]["over_under"]) == (112, -52)
    assert depot["statuses"] == ["over_budget"]
    assert depot["hours_per_workday"] == 8, "the hours a day the figures were built with"
