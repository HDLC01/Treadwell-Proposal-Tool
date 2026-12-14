"""How far off a flagged job is, and the per-bar figures its working is built from, THROUGH THE API.

Hanz, 2026-12-04: a column right after Status says how far off a job is, worked out ON THE SERVER
so the page and the Download agree:
  * Behind: missed booked days / booked days so far, as a percent ("Knob Noster 3/33 = 9%"), and
    the hours those days were planned for: for each booked Workday so far with no time cards, that
    day's planned crew x the hours a day, added up ("3 missed days x crew 2 x 8 = 48 h");
  * Over budget: (Projected - Budgeted) / Budgeted as a percent, and Projected - Budgeted in hours;
  * a job with both carries both; any other job carries neither.
The job detail's "How these numbers are worked out" is built only from numbers the server sends for
the row, so each bar carries its own Budgeted hours so far and hours still ahead, and the Raken side
the plan of any day Raken has not been read for yet.

Every expected value below is worked out by hand from the made-up calendar and time cards, never
recomputed the way the code does. With test_raken_actuals' fakes. "Today" is Wednesday 2026-11-18
(Central): so far runs through Tuesday 2026-11-17. PUBLIC REPO: every job and number is made up.
"""
import datetime as dt

import pytest

import project_calendar as pc
import pva_settings
from test_plan_vs_actual import mob
from test_plan_vs_actual_xlsx import download, rows as sheet_rows
from test_pva_budget import drafts, estimate  # noqa: F401
from test_raken_actuals import (_clean, by_key, card, client, fake, get, google,  # noqa: F401
                                project, refresh)

# Mon Nov 2 to Fri Nov 27, 2 people. Booked so far: Nov 2-6, 9-13, 16-17 = 12 Workdays.
DEPOT = mob("dp", "26.601, Example Depot (2) (Pat)", "2026-11-02", "2026-11-27", "11")
DEPOT_MISSED = ("2026-11-04", "2026-11-10", "2026-11-12")
# Mon Nov 16 to Fri Nov 20, 3 people, every booked day clocked in.
HALL = mob("h", "26.602, Example Hall (3) (Lee)", "2026-11-16", "2026-11-20", "11")
# Mon Nov 16 to Fri Nov 20, 1 person: 40 projected against 39.9 budgeted.
ANNEX = mob("a", "26.603, Example Annex (1) (Kim)", "2026-11-16", "2026-11-20", "11")
# Two bars, two crews: Nov 9-13 with 2 people, Nov 16-20 with 4.
BARN_1 = mob("b1", "26.604, Example Barn (2) (Pat)", "2026-11-09", "2026-11-13", "11")
BARN_2 = mob("b2", "26.604, Example Barn Phase 2 (4) (Pat)", "2026-11-16", "2026-11-20", "11")
# No Crew size: two booked days, nobody clocked in.
SHOP = mob("s", "26.605, Example Shop (Lee)", "2026-11-16", "2026-11-20", "11")
# Not linked: no Raken project carries 26.606.
YARD = mob("y", "26.606, Example Yard (2) (Lee)", "2026-11-16", "2026-11-20", "11")


@pytest.fixture(autouse=True)
def _settings(monkeypatch, tmp_path):
    monkeypatch.setattr(pva_settings, "SETTINGS_FILE", tmp_path / "pva_settings.json")
    pva_settings.reset_for_tests()
    yield
    pva_settings.reset_for_tests()


def workdays(first, last):
    d, out = dt.date.fromisoformat(first), []
    while d <= dt.date.fromisoformat(last):
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


@pytest.fixture
def world(google, fake, drafts):
    google.events = [DEPOT, HALL, ANNEX, BARN_1, BARN_2, SHOP, YARD]
    fake.projects = [project("r-1", "26.601", "Example Depot"),
                     project("r-2", "26.602", "Example Hall"),
                     project("r-3", "26.603", "Example Annex"),
                     project("r-4", "26.604", "Example Barn"),
                     project("r-5", "26.605", "Example Shop")]
    cards = []
    # The Depot: 2 people x 8 hours on 9 of its 12 booked days = 144 Actual hours.
    for day in workdays("2026-11-02", "2026-11-17"):
        if day not in DEPOT_MISSED:
            cards += [card("r-1", day, "w-1", 8), card("r-1", day, "w-2", 8)]
    # The Hall: 3 people x 8 hours, Mon and Tue = 48.
    cards += [card("r-2", day, w, 8) for day in ("2026-11-16", "2026-11-17")
              for w in ("w-3", "w-4", "w-5")]
    # The Annex: 1 person x 8 hours, Mon and Tue = 16.
    cards += [card("r-3", "2026-11-16", "w-6", 8), card("r-3", "2026-11-17", "w-6", 8)]
    # The Barn: every booked day but Tue Nov 10 (2 planned) and Mon Nov 16 (4 planned).
    cards += [card("r-4", day, "w-7", 8) for day in
              ("2026-11-09", "2026-11-11", "2026-11-12", "2026-11-13", "2026-11-17")]
    fake.cards = cards
    drafts.rows = [estimate("d-1", "Example Depot", "26.601", 260),
                   estimate("d-2", "Example Hall", "26.602", 200),
                   estimate("d-3", "Example Annex", "26.603", 39.9)]
    return google, fake


def off(p):
    return p["raken"]["how_far_off"]


# ── Behind and Over budget, in numbers ───────────────────────────────────────
def test_a_job_behind_and_over_budget_carries_both(client, world):
    """The Depot missed 3 of its 12 booked days: 25%, 3 days x 2 people x 8 = 48 hours. Projected:
    144 Actual + 8 Workdays from today (Nov 18-20, 23-27) x 2 x 8 = 272 against 260 budgeted:
    12 hours over, 12 / 260 = 4.62%."""
    p = by_key(refresh(client))["job:26.601"]
    assert p["statuses"] == ["behind", "over_budget"]
    assert p["raken"]["days_booked"] == 12 and p["raken"]["days_clocked"] == 9
    assert p["raken"]["actual_hours"] == 144 and p["raken"]["projected_total_hours"] == 272
    assert off(p) == {
        "behind": {"days_missed": 3, "days_booked": 12, "percent": 25.0, "hours": 48,
                   "by_crew": [{"days": 3, "crew": 2, "hours": 48}], "days_no_crew": 0},
        "over_budget": {"budgeted_hours": 260, "projected_total_hours": 272, "percent": 4.62,
                        "hours": 12},
    }


def test_a_job_on_plan_carries_neither(client, world):
    """The Hall: every booked day clocked in, 120 projected against 200."""
    p = by_key(refresh(client))["job:26.602"]
    assert p["statuses"] == ["on_plan"]
    assert off(p) == {"behind": None, "over_budget": None}


def test_a_tiny_overrun_keeps_its_fraction_for_the_page_to_say_under_1(client, world):
    """The Annex: 16 + 3 x 1 x 8 = 40 against 39.9: 0.1 hours over, 0.1 / 39.9 = 0.25%."""
    p = by_key(refresh(client))["job:26.603"]
    assert p["statuses"] == ["over_budget"]
    assert off(p) == {"behind": None,
                      "over_budget": {"budgeted_hours": 39.9, "projected_total_hours": 40,
                                      "percent": 0.25, "hours": 0.1}}


def test_missed_days_on_bars_with_different_crews_are_each_counted_at_their_own_crew(
        client, world):
    """The Barn booked 7 Workdays so far (Nov 9-13 and Nov 16-17) and missed Tue Nov 10 (2 planned)
    and Mon Nov 16 (4 planned): 2 of 7 = 28.57%, 1 x 2 x 8 + 1 x 4 x 8 = 48 hours. Only the
    missed days count, never the booked days clocked in."""
    p = by_key(refresh(client))["job:26.604"]
    assert "behind" in p["statuses"]
    assert off(p)["behind"] == {
        "days_missed": 2, "days_booked": 7, "percent": 28.57, "hours": 48,
        "by_crew": [{"days": 1, "crew": 2, "hours": 16}, {"days": 1, "crew": 4, "hours": 32}],
        "days_no_crew": 0}


def test_a_missed_day_with_no_crew_size_adds_no_hours_and_says_so(client, world):
    """The Shop has no Crew size and nobody clocked in: 2 of 2 missed, 100%, 0 hours."""
    p = by_key(refresh(client))["job:26.605"]
    assert off(p)["behind"] == {"days_missed": 2, "days_booked": 2, "percent": 100.0,
                                "hours": 0, "by_crew": [], "days_no_crew": 2}


def test_a_job_not_linked_carries_no_how_far_off(client, world):
    p = by_key(refresh(client))["job:26.606"]
    assert p["statuses"] == ["not_linked"]
    assert "how_far_off" not in p["raken"]


def test_before_raken_is_read_no_row_carries_how_far_off(client, world):
    for p in get(client)["projects"]:
        assert "how_far_off" not in p["raken"], p["key"]


# ── the numbers the working is built from ────────────────────────────────────
def test_each_bar_carries_its_own_planned_hours_so_far_and_its_hours_ahead(client, world):
    """Barn bar 1: 5 days so far x 2 x 8 = 80, none ahead. Bar 2: 2 days so far x 4 x 8 = 64, and
    Wed to Fri ahead, 3 x 4 x 8 = 96. The row's figures are their sums: 144 and 96."""
    p = by_key(refresh(client))["job:26.604"]
    bars = [(m["id"], m["workdays_so_far"], m["crew_size"], m["planned_hours_so_far"],
             m["workdays_ahead"], m["hours_ahead"]) for m in p["mobilizations"]]
    assert bars == [("b1", 5, 2, 80, 0, 0), ("b2", 2, 4, 64, 3, 96)]
    assert p["planned_hours"] == 144 and p["planned_hours_ahead"] == 96


def test_a_bar_with_no_crew_size_carries_no_hours_but_its_days(client, world):
    p = by_key(refresh(client))["job:26.605"]
    (m,) = p["mobilizations"]
    assert (m["workdays_so_far"], m["planned_hours_so_far"], m["workdays_ahead"],
            m["hours_ahead"]) == (2, None, 3, None)


def test_the_hours_a_day_drive_the_bars_figures_too(client, world):
    pva_settings.save_hours_per_workday(10, "pat@example.com")
    p = by_key(refresh(client))["job:26.604"]
    assert [(m["planned_hours_so_far"], m["hours_ahead"]) for m in p["mobilizations"]] == [
        (100, 0), (80, 120)]


def test_the_plan_of_days_raken_has_not_been_read_for_is_carried_on_its_own(
        client, world, monkeypatch):
    """Raken was read on Wed Nov 18, through Tue Nov 17. Opened on Fri Nov 20 with no new read, the
    Hall's Wed and Thu are in neither Actual hours nor the days ahead: 2 x 3 x 8 = 48 at their
    plan. 48 Actual + 48 not read + Fri 1 x 3 x 8 = 120."""
    refresh(client)
    monkeypatch.setattr(pc, "today_central", lambda: dt.date(2026, 11, 20))
    p = by_key(get(client))["job:26.602"]
    assert p["raken"]["not_read_hours"] == 48
    assert p["raken"]["projected_total_hours"] == 120
    assert [m["hours_ahead"] for m in p["mobilizations"]] == [24]


def test_a_read_through_yesterday_has_no_hours_not_read(client, world):
    p = by_key(refresh(client))["job:26.602"]
    assert p["raken"]["not_read_hours"] == 0


# ── the Download carries the same numbers ─────────────────────────────────────
def test_the_download_has_how_far_off_as_four_numbers(client, world):
    refresh(client)
    _r, wb = download(client)
    got = {x["Job number"]: x for x in sheet_rows(wb)}
    cols = ("Behind %", "Behind h", "Over budget %", "Over budget h")
    assert tuple(got["26.601"][c] for c in cols) == (25, 48, 4.62, 12)
    assert tuple(got["26.602"][c] for c in cols) == (None, None, None, None)
    assert tuple(got["26.603"][c] for c in cols) == (None, None, 0.25, 0.1)
    assert tuple(got["26.604"][c] for c in cols) == (28.57, 48, None, None)
    assert tuple(got["26.605"][c] for c in cols) == (100, 0, None, None)
    assert tuple(got["26.606"][c] for c in cols) == (None, None, None, None)
