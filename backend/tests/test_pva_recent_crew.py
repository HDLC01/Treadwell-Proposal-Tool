"""Project Analytics: the days ahead use the crew actually on site (#936, spec #935), THROUGH THE
HTTP API.

Hanz, 2026-12-10: foremen often send more people than the calendar says, so a projection at the
calendar's Crew size reads low until those days are clocked. For the days ahead:

  * the Recent crew is the average people on site (distinct people with Raken hours) over the job's
    last 5 Actual workdays, rounded to one decimal, and that one-decimal figure is the one
    multiplied;
  * only once the job has at least 3 Actual workdays; before that, the calendar Crew size;
  * only the one bar running today (first day on or before today, last day today or later); a
    bar starting later keeps its own Crew size, and with two bars running today the calendar
    crews stand (the people on site cannot be split between them);
  * a running bar with no Crew size still adds nothing ahead;
  * a Recent crew equal to the calendar Crew size changes nothing, and the row carries none.

With test_raken_actuals' fake Google calendar and fake Raken and test_pva_budget's made-up
estimates. "Today" is Wednesday 2026-11-18 (Central): Raken is read through Tuesday 2026-11-17 and
the days ahead are Wed, Thu and Fri. PUBLIC REPO: every job, number and person is made up.
"""
import pytest

import pva_settings
from test_plan_vs_actual import mob
from test_pva_budget import as_admin, drafts, estimate  # noqa: F401
from test_raken_actuals import (_clean, by_key, card, client, fake, google,  # noqa: F401
                                project, refresh)

# The Workdays before today a job running since Mon Nov 9 can be clocked on.
EARLY = ["2026-11-09", "2026-11-10"]
LATE = ["2026-11-11", "2026-11-12", "2026-11-13", "2026-11-16", "2026-11-17"]


@pytest.fixture(autouse=True)
def _settings(monkeypatch, tmp_path):
    """An empty data folder for the hours-a-day setting: 8 until a test changes it."""
    monkeypatch.setattr(pva_settings, "SETTINGS_FILE", tmp_path / "pva_settings.json")
    pva_settings.reset_for_tests()
    yield
    pva_settings.reset_for_tests()


def crews(per_day):
    """Cards for Raken project r-1: {day: people}, 8 hours each."""
    return [card("r-1", day, "w-%d" % i, 8) for day, n in per_day.items() for i in range(1, n + 1)]


def linked(fake, per_day, budget=None, drafts=None):
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = crews(per_day)
    if drafts is not None and budget is not None:
        drafts.rows = [estimate("d-1", "Example Clinic", "26.501", budget)]


def two_crew_bar(first="2026-11-09", last="2026-11-20", eid="j"):
    return mob(eid, "26.501, Example Clinic (2) (Pat)", first, last, "11")


# ── the rule ─────────────────────────────────────────────────────────────────
def test_the_days_ahead_use_the_average_of_the_last_five_days_clocked_in(
        client, google, drafts, fake):
    """Booked for 2 from Mon Nov 9. Mon and Tue had 2 people, the last 5 days clocked 3 each:
    152 Actual hours. The Recent crew is 3 (the last 5 days only, not the whole job's 2.7), so
    Wed, Thu and Fri ahead count 3 x 3 x 8 = 72, not 3 x 2 x 8 = 48: 224 projected against 200
    Budgeted hours, so Over budget, where the calendar crew would have said On plan (200)."""
    google.events = [two_crew_bar()]
    linked(fake, {**{d: 2 for d in EARLY}, **{d: 3 for d in LATE}}, 200, drafts)
    p = by_key(refresh(client))["job:26.501"]
    r = p["raken"]
    assert r["actual_hours"] == 152
    assert r["avg_on_site"] == 2.7, "the Actual crew size is still the whole job's"
    assert p["planned_hours_ahead"] == 48, "the calendar side keeps the calendar crew"
    assert r["recent_crew"] == {"crew": 3.0, "days": 5, "calendar_crew": 2, "bar": "j",
                                "workdays_ahead": 3, "hours_ahead": 72.0,
                                "calendar_hours_ahead": 48}
    assert r["projected_total_hours"] == 224
    assert r["over_under"] == -24
    assert p["statuses"] == ["over_budget"]


def test_the_recent_crew_is_rounded_to_one_decimal_and_that_figure_is_multiplied(
        client, google, drafts, fake):
    """The last 5 days had 3, 3, 2, 3 and 2 people: 13 / 5 = 2.6. The days ahead count
    3 x 2.6 x 8 = 62.4; Actual hours are 2 x 2 x 8 + 13 x 8 = 136, so 198.4 projected."""
    google.events = [two_crew_bar()]
    linked(fake, {**{d: 2 for d in EARLY},
                  **dict(zip(LATE, [3, 3, 2, 3, 2]))}, 300, drafts)
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert r["recent_crew"]["crew"] == 2.6
    assert r["recent_crew"]["hours_ahead"] == 62.4
    assert r["projected_total_hours"] == 198.4


def test_a_one_decimal_average_is_rounded_before_it_is_multiplied(client, google, drafts, fake):
    """The last 3 days had 3, 3 and 2 people: 8 / 3 = 2.666..., shown and multiplied as 2.7:
    3 x 2.7 x 8 = 64.8, so 64 Actual hours + 64.8 = 128.8 projected."""
    google.events = [two_crew_bar(first="2026-11-13")]
    linked(fake, {"2026-11-13": 3, "2026-11-16": 3, "2026-11-17": 2}, 300, drafts)
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert r["recent_crew"]["crew"] == 2.7 and r["recent_crew"]["days"] == 3
    assert r["recent_crew"]["hours_ahead"] == 64.8
    assert r["projected_total_hours"] == 128.8


def test_a_half_rounds_up_not_to_even(client, google, drafts, fake):
    """The last 4 days had 2, 2, 2 and 3 people: 9 / 4 = 2.25, which reads 2.3 (Python's own
    round() would say 2.2). 3 x 2.3 x 8 = 55.2 ahead; 72 Actual hours, so 127.2 projected."""
    google.events = [two_crew_bar(first="2026-11-12")]
    linked(fake, {"2026-11-12": 2, "2026-11-13": 2, "2026-11-16": 2, "2026-11-17": 3}, 300,
           drafts)
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert r["recent_crew"]["crew"] == 2.3 and r["recent_crew"]["days"] == 4
    assert r["recent_crew"]["hours_ahead"] == 55.2
    assert r["projected_total_hours"] == 127.2


def test_an_overlapping_bar_that_ended_never_swells_the_recent_crew(client, google, drafts, fake):
    """Review of #937: an Epoxy bar (3) ran Mon Nov 9 to Tue Nov 17 beside a Polish bar (2) that
    runs Mon Nov 9 to Fri Nov 20, 5 people on site every day, exactly as planned. The 5 were on
    both bars, so they say nothing about the Polish bar alone: no day had it booked on its own, so
    it keeps its 2. 7 x 5 x 8 = 280 Actual + 3 x 2 x 8 = 328, not 280 + 3 x 5 x 8 = 400."""
    google.events = [mob("e", "26.501, Example Clinic Epoxy (3) (Pat)", "2026-11-09",
                         "2026-11-17", "11"),
                     mob("p", "26.501, Example Clinic Polish (2) (Lee)", "2026-11-09",
                         "2026-11-20", "11")]
    linked(fake, {d: 5 for d in EARLY + LATE}, 330, drafts)
    p = by_key(refresh(client))["job:26.501"]
    assert p["raken"]["recent_crew"] is None
    assert p["raken"]["projected_total_hours"] == 328
    assert p["statuses"] == ["on_plan"]


def test_only_days_the_running_bar_was_booked_alone_count(client, google, drafts, fake):
    """The Epoxy bar (3) overlapped the Polish bar (2) Mon Nov 9 to Wed Nov 11 with 5 on site; from
    Thu Nov 12 the Polish bar ran alone with 3 on site. Only those 4 days count: Recent crew 3,
    not the 3.6 the last 5 days would say. 3 x 5 x 8 + 4 x 3 x 8 = 216 Actual + 3 x 3 x 8 = 288."""
    google.events = [mob("e", "26.501, Example Clinic Epoxy (3) (Pat)", "2026-11-09",
                         "2026-11-11", "11"),
                     mob("p", "26.501, Example Clinic Polish (2) (Lee)", "2026-11-09",
                         "2026-11-20", "11")]
    linked(fake, {**{d: 5 for d in EARLY + LATE[:1]}, **{d: 3 for d in LATE[1:]}}, 400, drafts)
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert r["recent_crew"]["crew"] == 3.0 and r["recent_crew"]["days"] == 4
    assert r["recent_crew"]["bar"] == "p"
    assert r["projected_total_hours"] == 288


def test_fewer_than_three_days_with_the_running_bar_alone_keep_the_calendar_crew(
        client, google, drafts, fake):
    """Phase 1 (2) ran Mon Nov 9 to Fri Nov 13 with 3 on site; Phase 2 (2) started Mon Nov 16 and
    had 4 on site Mon and Tue. Phase 2's own days are only 2, so it keeps its 2:
    5 x 3 x 8 + 2 x 4 x 8 = 184 Actual + 3 x 2 x 8 = 232."""
    google.events = [two_crew_bar(last="2026-11-13"),
                     mob("p2", "26.501, Example Clinic Phase 2 (2) (Pat)", "2026-11-16",
                         "2026-11-20", "11")]
    linked(fake, {**{d: 3 for d in EARLY + LATE[:3]}, **{d: 4 for d in LATE[3:]}}, 400, drafts)
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert r["recent_crew"] is None
    assert r["projected_total_hours"] == 232


def test_fewer_than_three_days_clocked_in_keep_the_calendar_crew(client, google, drafts, fake):
    """Booked for 2 from Mon Nov 16; Mon and Tue had 3 people. Two days is not enough to go by:
    48 Actual hours + 3 x 2 x 8 = 96."""
    google.events = [two_crew_bar(first="2026-11-16")]
    linked(fake, {"2026-11-16": 3, "2026-11-17": 3}, 300, drafts)
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert r["recent_crew"] is None
    assert r["projected_total_hours"] == 48 + 48


def test_three_days_clocked_in_are_enough(client, google, drafts, fake):
    """Booked for 2 from Fri Nov 13; Fri, Mon and Tue had 3 people: 72 + 3 x 3 x 8 = 144."""
    google.events = [two_crew_bar(first="2026-11-13")]
    linked(fake, {"2026-11-13": 3, "2026-11-16": 3, "2026-11-17": 3}, 300, drafts)
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert r["recent_crew"] == {"crew": 3.0, "days": 3, "calendar_crew": 2, "bar": "j",
                                "workdays_ahead": 3, "hours_ahead": 72.0,
                                "calendar_hours_ahead": 48}
    assert r["projected_total_hours"] == 144


def test_a_booked_day_nobody_clocked_is_not_one_of_the_last_five(client, google, drafts, fake):
    """Tue Nov 17 was booked and missed. The last 5 Days clocked in are Tue Nov 10 to Mon Nov 16,
    3 people each, so the Recent crew is 3 though Mon Nov 9 had 1."""
    google.events = [two_crew_bar()]
    linked(fake, {"2026-11-09": 1, **{d: 3 for d in ["2026-11-10"] + LATE[:-1]}}, 300, drafts)
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert r["recent_crew"]["crew"] == 3.0 and r["recent_crew"]["days"] == 5


def test_a_later_phase_keeps_its_own_crew_size(client, google, drafts, fake):
    """Phase 2 (Mon Nov 30 to Wed Dec 2, 2 people) starts after today, so it keeps its 2:
    152 Actual + 3 x 3 x 8 (the running bar at the Recent crew) + 3 x 2 x 8 = 272."""
    google.events = [two_crew_bar(),
                     mob("p2", "26.501, Example Clinic Phase 2 (2) (Pat)",
                         "2026-11-30", "2026-12-02", "11")]
    linked(fake, {**{d: 2 for d in EARLY}, **{d: 3 for d in LATE}}, 300, drafts)
    p = by_key(refresh(client))["job:26.501"]
    assert p["planned_hours_ahead"] == 48 + 48
    assert p["raken"]["recent_crew"]["bar"] == "j"
    assert p["raken"]["projected_total_hours"] == 152 + 72 + 48


def test_with_no_bar_running_today_every_bar_keeps_its_crew_size(client, google, drafts, fake):
    """Phase 1 (2 booked, 3 on site) ended Fri Nov 13; Phase 2 starts Mon Dec 14 with 2. Nothing
    runs today, so Phase 2's 5 days count at its own 2: 120 + 5 x 2 x 8 = 200."""
    google.events = [two_crew_bar(last="2026-11-13"),
                     mob("p2", "26.501, Example Clinic Phase 2 (2) (Pat)",
                         "2026-12-14", "2026-12-18", "11")]
    linked(fake, {d: 3 for d in EARLY + LATE[:3]}, 300, drafts)
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert r["recent_crew"] is None
    assert r["projected_total_hours"] == 120 + 80


def test_with_two_bars_running_today_the_calendar_crews_stand(client, google, drafts, fake):
    """Two bars run today (2 and 1 booked), 4 people on site: the 4 cannot be split between them,
    so both keep their Crew size: 7 x 4 x 8 = 224 Actual + 3 x 3 x 8 = 296."""
    google.events = [two_crew_bar(),
                     mob("b", "26.501, Example Clinic Gyp (1) (Lee)", "2026-11-09", "2026-11-20",
                         "11")]
    linked(fake, {d: 4 for d in EARLY + LATE}, 400, drafts)
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert r["recent_crew"] is None
    assert r["projected_total_hours"] == 224 + 72


def test_a_running_bar_with_no_crew_size_still_adds_nothing_ahead(client, google, drafts, fake):
    """The bar running today has no Crew size: the Recent crew does not stand in for it, so the
    job is projected at its Actual hours (7 x 3 x 8 = 168) and the row says Crew size missing."""
    google.events = [mob("j", "26.501, Example Clinic", "2026-11-09", "2026-11-20", "11")]
    linked(fake, {d: 3 for d in EARLY + LATE}, 300, drafts)
    p = by_key(refresh(client))["job:26.501"]
    assert p["crew_size_missing"] is True
    assert p["raken"]["recent_crew"] is None
    assert p["raken"]["projected_total_hours"] == 168


def test_a_recent_crew_equal_to_the_calendar_crew_changes_nothing(client, google, drafts, fake):
    """Booked for 3, 3 on site: the row carries no Recent crew and the projection is the plan's:
    168 + 3 x 3 x 8 = 240."""
    google.events = [mob("j", "26.501, Example Clinic (3) (Pat)", "2026-11-09", "2026-11-20", "11")]
    linked(fake, {d: 3 for d in EARLY + LATE}, 300, drafts)
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert r["recent_crew"] is None
    assert r["projected_total_hours"] == 240


def test_a_smaller_crew_on_site_lowers_the_projection_too(client, google, drafts, fake):
    """Booked for 3, 2 on site lately: 7 x 2 x 8 = 112 Actual + 3 x 2 x 8 = 160."""
    google.events = [mob("j", "26.501, Example Clinic (3) (Pat)", "2026-11-09", "2026-11-20", "11")]
    linked(fake, {d: 2 for d in EARLY + LATE}, 300, drafts)
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert r["recent_crew"]["crew"] == 2.0 and r["recent_crew"]["calendar_crew"] == 3
    assert r["projected_total_hours"] == 160


def test_the_hours_a_day_setting_drives_the_recent_crews_hours(
        client, google, drafts, fake, as_admin):
    """At 10 hours a day: 3 x 3 x 10 = 90 ahead, 152 Actual, 242 projected."""
    assert client.put("/api/project-analytics/settings",
                      json={"hours_per_workday": 10}).status_code == 200
    google.events = [two_crew_bar()]
    linked(fake, {**{d: 2 for d in EARLY}, **{d: 3 for d in LATE}}, 300, drafts)
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert r["recent_crew"]["hours_ahead"] == 90
    assert r["projected_total_hours"] == 242


def test_a_job_not_linked_to_raken_is_unchanged(client, google, drafts, fake):
    """No Raken project carries 26.501: Not linked, no Recent crew, no projection."""
    google.events = [two_crew_bar()]
    fake.projects = [project("r-9", "26.999", "Another Job")]
    fake.cards = []
    p = by_key(refresh(client))["job:26.501"]
    assert p["raken"]["state"] == "not_linked"
    assert "recent_crew" not in p["raken"] and "projected_total_hours" not in p["raken"]
    assert p["planned_hours_ahead"] == 48


def test_time_cards_that_name_nobody_never_make_a_crew_of_nobody(client, google, drafts, fake):
    """Hours on every day but no person on the cards: the average on site is 0, which is no crew
    at all, so the calendar's 2 stand: 7 x 8 = 56 Actual + 3 x 2 x 8 = 104."""
    google.events = [two_crew_bar()]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", d, None, 8) for d in EARLY + LATE]
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert r["recent_crew"] is None
    assert r["projected_total_hours"] == 104
