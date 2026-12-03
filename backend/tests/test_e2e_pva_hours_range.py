"""The Hours a day as a range (#896) on the Project Analytics page, in a real Chromium.

Served by the live app as test_e2e_pva_budget.py serves it (its FakeApi answers the Project
Analytics routes inside the test's browser context with made-up rows), so what is checked is the
page: what it shows. The server's side is test_pva_hours_range.py, the core's wording
test_pva_hours_range_js.py.

What it proves, at desktop and at phone width:
  * Planned hours, Projected total hours and Over/under read "low to high" in the list, the job
    detail and the summary strip, and the range used is named beside them;
  * a job over budget only at the high end shows the softer Might go over chip, is counted in the
    strip's fifth count, and pressing that count lists only those jobs (a job Behind and Might go
    over among them);
  * nothing scrolls the page sideways at phone width.

The made-up jobs: Example Library 144 to 168 of 150 (Might go over), Example Depot 160 to 184 of
150 (Over budget) and Example Hall 32 to 38 of 35 (Behind and Might go over). PUBLIC REPO: every
job, estimate and person below is made up.
"""
import copy

from _bd_browser import PHONE, sideways
from test_e2e_pva_budget import (ADMIN, DATA, MEMBER, budget_cell, env, job,  # noqa: F401
                                 listed, open_as, open_detail)

MINUS = "−"


def side(budgeted, actual, low, high):
    return {"state": "linked", "projects": [{"uuid": "r-x", "name": "Made-up", "number": "x"}],
            "days_booked": 2, "days_clocked": 2, "avg_on_site": 3, "actual_hours": actual,
            "last_week_hours": 0, "through": "2026-11-17", "budget": "shown",
            "budgeted_hours": budgeted, "projected_total_hours": low,
            "projected_total_hours_high": high, "over_under": budgeted - low,
            "over_under_high": budgeted - high}


def found(hours):
    return {"state": "found", "how": "job_number", "budgeted_hours": hours, "estimates": [],
            "suggestion": None, "reason": None}


def range_data():
    d = copy.deepcopy(DATA)
    d["raken"] = {"state": "connected", "message": None, "as_of": "2026-11-18T08:00:00-06:00",
                  "through": "2026-11-17", "read_from": "2026-11-01", "stale": False,
                  "refreshing": False, "source": "mcp"}
    rows = [job("job:26.501", "26.501", "Example Library", found(150)),
            job("job:26.502", "26.502", "Example Depot", found(150)),
            job("job:26.503", "26.503", "Example Hall", found(35))]
    library, depot, hall = rows
    library.update(planned_hours=48, planned_hours_high=60, raken=side(150, 48, 144, 168),
                   statuses=["might_go_over"])
    depot.update(planned_hours=64, planned_hours_high=80, raken=side(150, 64, 160, 184),
                 statuses=["over_budget"])
    hall.update(planned_hours=16, planned_hours_high=20, raken=side(35, 8, 32, 38),
                statuses=["behind", "might_go_over"])
    d["projects"] = rows
    d["summary"] = {"jobs": 3, "raken_read": True,
                    "counts": {"on_plan": 0, "behind": 1, "over_budget": 1, "might_go_over": 2,
                               "not_linked": 0},
                    "unflagged": 0,
                    "last_week": {"from": "2026-11-09", "to": "2026-11-13", "planned_hours": 80,
                                  "planned_hours_high": 100, "actual_hours": 70,
                                  "crew_size_missing": False, "jobs": 3, "raken": "read"},
                    "budget": {"budgeted_hours": 335, "projected_total_hours": 336,
                               "projected_total_hours_high": 390, "over_under": -1,
                               "over_under_high": -55, "jobs": 3, "linked_jobs": 3}}
    return d


def cell(pg, key, n):
    return pg.inner_text('#pva-body tr[data-key="%s"] td:nth-child(%d)' % (key, n)).split("\n")


def test_the_list_shows_the_ranges_and_names_the_hours_a_day(open_as):
    p, _fake = open_as(MEMBER, data=range_data())
    pg = p.page
    assert cell(pg, "job:26.501", 7) == ["48 to 60"], "Planned hours so far"
    assert budget_cell(pg, "job:26.501") == ["144 to 168", "of 150 budgeted",
                                             "+6 to " + MINUS + "18 h"]
    assert budget_cell(pg, "job:26.502") == ["160 to 184", "of 150 budgeted",
                                             MINUS + "10 to " + MINUS + "34 h"]
    heads = pg.locator(".pva th small.pva-at").all_inner_texts()
    assert heads == ["at 8 to 10 hours a day"] * 2
    assert "× 8 to 10 hours a day" in pg.inner_text("#pva-foot")
    assert p.errors == []


def test_might_go_over_is_a_softer_chip_than_over_budget(open_as):
    p, _fake = open_as(MEMBER, data=range_data())
    pg = p.page
    def chips(key):
        return pg.locator('#pva-body tr[data-key="%s"] td.status .chip' % key).all_inner_texts()

    assert chips("job:26.501") == ["Might go over"]
    assert chips("job:26.502") == ["Over budget"]
    assert chips("job:26.503") == ["Behind", "Might go over"]
    might = pg.locator('#pva-body tr[data-key="job:26.501"] .chip.st-might_go_over')
    over = pg.locator('#pva-body tr[data-key="job:26.502"] .chip.st-over_budget')
    fill = lambda loc: loc.evaluate("e => getComputedStyle(e).backgroundColor")  # noqa: E731
    assert fill(might) != fill(over), "the Might go over chip is not the Over budget chip"
    ou = pg.locator('#pva-body tr[data-key="job:26.501"] small.ou')
    assert ou.get_attribute("class") == "ou might"
    assert p.errors == []


def test_the_strip_counts_might_go_over_and_pressing_it_lists_only_those_jobs(open_as):
    p, _fake = open_as(MEMBER, data=range_data())
    pg = p.page
    tiles = pg.locator("#pva-sum .sum-tile").all_inner_texts()
    assert [t.replace("\n", " ") for t in tiles] == ["0 On plan", "1 Behind", "1 Over budget",
                                                    "2 Might go over", "0 Not linked"]
    pg.click('#pva-sum [data-st="might_go_over"]')
    pg.wait_for_function("document.querySelectorAll('#pva-body tr[data-key]').length === 2")
    assert listed(pg) == ["job:26.501", "job:26.503"]
    assert pg.get_attribute('#pva-sum [data-st="might_go_over"]', "aria-pressed") == "true"
    strip = pg.inner_text("#pva-sum")
    assert "80 to 100" in strip, "Last week's Planned hours"
    assert "336 to 390" in strip and "Over/under " + MINUS + "1 to " + MINUS + "55 h" in strip
    assert "at 8 to 10 hours a day" in strip
    assert p.errors == []


def test_the_job_detail_shows_the_same_ranges_as_the_list(open_as):
    p, _fake = open_as(MEMBER, data=range_data())
    pg = p.page
    open_detail(pg, "job:26.503")
    pairs = pg.inner_text("#pd-pairs")
    assert "16 to 20" in pairs, "Planned hours so far"
    assert "32 to 38" in pairs and "Over/under +3 to " + MINUS + "3 h" in pairs
    assert pg.inner_text("#pd-at") == \
        "Planned hours and Projected total hours at 8 to 10 hours a day."
    chips = pg.inner_text("#pd-chips")
    assert "Behind" in chips and "Might go over" in chips
    assert p.errors == []


def test_at_phone_width_the_ranges_the_strip_and_the_detail_never_scroll_sideways(open_as):
    p, _fake = open_as(ADMIN, PHONE, data=range_data())
    pg = p.page
    assert pg.is_visible('#pva-sum [data-st="might_go_over"]')
    assert sideways(pg) == 0
    assert pg.is_visible("#pva-hours-low") and pg.is_visible("#pva-hours-high")
    open_detail(pg, "job:26.501")
    assert "144 to 168" in pg.inner_text("#pd-pairs")
    assert sideways(pg) == 0
    assert p.errors == []


def test_the_last_week_tile_names_the_range_its_planned_hours_were_worked_out_at(open_as):
    """Spec story 19: the range is named next to the figures. Last week's Planned hours are a
    range, so its tile names it beside its dates, as the Budget tile does."""
    p, _fake = open_as(MEMBER, data=range_data())
    pg = p.page
    heads = pg.locator("#pva-sum .pd-pair h3").all_inner_texts()
    assert len(heads) == 2
    last_week = " ".join(heads[0].split())
    assert "Mon, Nov 9" in last_week and "Fri, Nov 13" in last_week
    assert last_week.endswith("at 8 to 10 hours a day"), last_week
    assert p.errors == []
