"""Project Analytics: the days ahead count at the calendar's Crew size, THROUGH THE HTTP API.

Hanz, 2026-12-14 (#945): Projected additional hours "should come from the calendar". Every
Workday ahead counts at its own bar's Crew size (the Budgeted crew size) x the Hours a day, plus
the plan of any earlier day Raken has not read. This reverses #936/#937, which counted the bar
running today at the Recent crew (the average people on site over its last 5 Actual workdays).
Hanz accepted the trade-off: a crew bigger than booked shows only once its hours are clocked. So:

  * the people on site never change the days ahead, more of them or fewer;
  * every bar ahead keeps its own Crew size: the one running today, a later phase, two running
    side by side;
  * a bar with no Crew size adds nothing ahead;
  * the row carries no "recent_crew" at all.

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


def figures(r):
    """(Actual hours, Projected additional hours, Projected total hours), as the server sent them."""
    return r["actual_hours"], r["projected_additional_hours"], r["projected_total_hours"]


# ── the rule ─────────────────────────────────────────────────────────────────
def test_more_people_on_site_than_booked_never_raise_the_days_ahead(client, google, drafts, fake):
    """Booked for 2 from Mon Nov 9. Mon and Tue had 2 people, the last 5 days clocked 3 each:
    2 x 2 x 8 + 5 x 3 x 8 = 152 Actual hours. Wed, Thu and Fri ahead count at the calendar's 2:
    3 x 2 x 8 = 48, so 200 projected against 200 Budgeted hours: On plan. (The Recent crew of 3
    would have said 3 x 3 x 8 = 72, 224 and Over budget.)"""
    google.events = [two_crew_bar()]
    linked(fake, {**{d: 2 for d in EARLY}, **{d: 3 for d in LATE}}, 200, drafts)
    p = by_key(refresh(client))["job:26.501"]
    r = p["raken"]
    assert r["avg_on_site"] == 2.7, "the Actual crew size is still the whole job's"
    assert p["planned_hours_ahead"] == 48
    assert figures(r) == (152, 48, 200)
    assert r["over_under"] == 0
    assert p["statuses"] == ["on_plan"]
    assert "recent_crew" not in r


def test_fewer_people_on_site_than_booked_never_lower_the_days_ahead(
        client, google, drafts, fake):
    """Booked for 3, 2 on site every day: 7 x 2 x 8 = 112 Actual + 3 x 3 x 8 = 72 ahead = 184."""
    google.events = [mob("j", "26.501, Example Clinic (3) (Pat)", "2026-11-09", "2026-11-20", "11")]
    linked(fake, {d: 2 for d in EARLY + LATE}, 300, drafts)
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert figures(r) == (112, 72, 184)
    assert "recent_crew" not in r


def test_two_days_clocked_in_count_the_same_as_seven(client, google, drafts, fake):
    """Booked for 2 from Mon Nov 16; Mon and Tue had 3 people: 48 Actual + 3 x 2 x 8 = 96."""
    google.events = [two_crew_bar(first="2026-11-16")]
    linked(fake, {"2026-11-16": 3, "2026-11-17": 3}, 300, drafts)
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert figures(r) == (48, 48, 96)


def test_an_overlapping_bar_that_ended_adds_nothing_ahead(client, google, drafts, fake):
    """An Epoxy bar (3) ran Mon Nov 9 to Tue Nov 17 beside a Polish bar (2) that runs Mon Nov 9 to
    Fri Nov 20, 5 people on site every day. Only the Polish bar is ahead, at its own 2:
    7 x 5 x 8 = 280 Actual + 3 x 2 x 8 = 48 = 328."""
    google.events = [mob("e", "26.501, Example Clinic Epoxy (3) (Pat)", "2026-11-09",
                         "2026-11-17", "11"),
                     mob("p", "26.501, Example Clinic Polish (2) (Lee)", "2026-11-09",
                         "2026-11-20", "11")]
    linked(fake, {d: 5 for d in EARLY + LATE}, 330, drafts)
    p = by_key(refresh(client))["job:26.501"]
    assert figures(p["raken"]) == (280, 48, 328)
    assert p["statuses"] == ["on_plan"]


def test_a_later_phase_keeps_its_own_crew_size_and_so_does_the_running_bar(
        client, google, drafts, fake):
    """Phase 2 (Mon Nov 30 to Wed Dec 2, 2 people) starts after today. 3 on site lately, but both
    bars count at their Crew size: 152 Actual + 3 x 2 x 8 (running) + 3 x 2 x 8 (Phase 2) = 248."""
    google.events = [two_crew_bar(),
                     mob("p2", "26.501, Example Clinic Phase 2 (2) (Pat)",
                         "2026-11-30", "2026-12-02", "11")]
    linked(fake, {**{d: 2 for d in EARLY}, **{d: 3 for d in LATE}}, 300, drafts)
    p = by_key(refresh(client))["job:26.501"]
    assert p["planned_hours_ahead"] == 48 + 48
    assert figures(p["raken"]) == (152, 96, 248)


def test_with_no_bar_running_today_the_next_phase_counts_at_its_crew_size(
        client, google, drafts, fake):
    """Phase 1 (2 booked, 3 on site) ended Fri Nov 13; Phase 2 starts Mon Dec 14 with 2:
    5 x 3 x 8 = 120 Actual + 5 x 2 x 8 = 80 = 200."""
    google.events = [two_crew_bar(last="2026-11-13"),
                     mob("p2", "26.501, Example Clinic Phase 2 (2) (Pat)",
                         "2026-12-14", "2026-12-18", "11")]
    linked(fake, {d: 3 for d in EARLY + LATE[:3]}, 300, drafts)
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert figures(r) == (120, 80, 200)


def test_two_bars_running_today_each_count_at_their_crew_size(client, google, drafts, fake):
    """Two bars run today (2 and 1 booked), 4 people on site: 7 x 4 x 8 = 224 Actual +
    3 x 2 x 8 + 3 x 1 x 8 = 72 = 296."""
    google.events = [two_crew_bar(),
                     mob("b", "26.501, Example Clinic Gyp (1) (Lee)", "2026-11-09", "2026-11-20",
                         "11")]
    linked(fake, {d: 4 for d in EARLY + LATE}, 400, drafts)
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert figures(r) == (224, 72, 296)


def test_a_running_bar_with_no_crew_size_adds_nothing_ahead(client, google, drafts, fake):
    """The bar running today has no Crew size: the people on site never stand in for it, so the
    job is projected at its Actual hours (7 x 3 x 8 = 168) and the row says Crew size missing."""
    google.events = [mob("j", "26.501, Example Clinic", "2026-11-09", "2026-11-20", "11")]
    linked(fake, {d: 3 for d in EARLY + LATE}, 300, drafts)
    p = by_key(refresh(client))["job:26.501"]
    assert p["crew_size_missing"] is True
    assert figures(p["raken"]) == (168, 0, 168)


def test_the_hours_a_day_setting_drives_the_days_ahead(client, google, drafts, fake, as_admin):
    """At 10 hours a day: 3 x 2 x 10 = 60 ahead; the cards say 152 Actual: 212 projected."""
    assert client.put("/api/project-analytics/settings",
                      json={"hours_per_workday": 10}).status_code == 200
    google.events = [two_crew_bar()]
    linked(fake, {**{d: 2 for d in EARLY}, **{d: 3 for d in LATE}}, 300, drafts)
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert figures(r) == (152, 60, 212)


def test_a_job_not_linked_to_raken_has_no_projection(client, google, drafts, fake):
    """No Raken project carries 26.501: Not linked, no projection, the plan side's 48 ahead."""
    google.events = [two_crew_bar()]
    fake.projects = [project("r-9", "26.999", "Another Job")]
    fake.cards = []
    p = by_key(refresh(client))["job:26.501"]
    assert p["raken"]["state"] == "not_linked"
    assert "projected_total_hours" not in p["raken"] and "recent_crew" not in p["raken"]
    assert p["planned_hours_ahead"] == 48


def test_time_cards_that_name_nobody_change_nothing_ahead(client, google, drafts, fake):
    """Hours on every day but no person on the cards: 7 x 8 = 56 Actual + 3 x 2 x 8 = 48 = 104."""
    google.events = [two_crew_bar()]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", d, None, 8) for d in EARLY + LATE]
    r = by_key(refresh(client))["job:26.501"]["raken"]
    assert figures(r) == (56, 48, 104)
