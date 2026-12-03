"""The heading labels on the Project Analytics page, in a real Chromium.

Hanz, 2026-12-04: "add a hover label for all the headers on where it comes from and what it
does". Served by the live app as test_e2e_pva_budget.py serves it (its FakeApi answers the Project
Analytics routes inside the test's browser context with made-up rows; the Schedule's calendar read
is answered here the same way), so what is checked is the page. The words themselves, and that the
one table covers every key the sources name, are test_pva_heading_help.py.

What it proves:
  * hovering a heading shows its label (role="tooltip", tied to the heading by aria-describedby),
    and moving the mouse away hides it;
  * focusing a heading by keyboard shows it, and Escape hides it, without also closing the job
    detail or the Schedule's details panel it sits in (a second Escape still does);
  * EVERY heading (the list, the summary strip, the job detail, the In Raken, not on the calendar
    list and the Schedule's details panel) has a label, and each shows the table's words;
  * at phone width a tap shows a label, inside the screen, and a tap elsewhere hides it; nothing
    scrolls the page sideways.

PUBLIC REPO: every job, project and person below is made up.
"""
import json
import urllib.parse

import pytest

from _bd_browser import DESKTOP, PHONE, Page, sideways
from test_e2e_pva_budget import MEMBER, PAGE, FakeApi, env, open_detail  # noqa: F401
from test_e2e_pva_hours_range import range_data

# What a heading is, on each view. Each one either is, or holds, the element carrying data-help.
HEADINGS = (".pva thead th, #pva-sum .sum-tile, .pd-pair h3, .pd-two small, .pd-pair small.ou,"
            " #pd-facts dt, .pd-h3, .pva-h2, #dlg-facts dt")

DAYS_CLOCKED = ("From Raken time cards, read each morning at 8 AM Central and whenever someone"
                " presses Refresh now.",
                "How many of the Workdays booked so far had anyone clocked in to the job; fewer"
                " than booked means the job is Behind. \"2 of 3\" means Raken's last read covered"
                " only 3 of the booked days.")
WORKDAYS = ("From the Treadwell Projects calendar: each Monday to Friday the job's bars cover,"
            " Punches included, up to yesterday. A day booked on two bars counts once.",
            "How many days a crew was planned on site so far. Set against Days clocked in to"
            " tell whether the job is Behind.")
PLANNED = ("Worked out from the Treadwell Projects calendar: each bar's Workdays up to yesterday,"
           " times its Crew size, times 8 to 10 hours a day, added up.",
           "The labor hours the schedule called for so far, low to high. Set against Actual"
           " hours; a bar with no Crew size adds nothing.")


def help_data():
    """range_data's three linked jobs, one carrying a Mobilization and a flag (so the detail shows
    its Mobilizations and its Marked line), and one Raken project with no job on the calendar."""
    d = range_data()
    lib = d["projects"][0]
    lib.update(prevailing_wage=True, mobilizations=[
        {"id": "ev-lib", "title": "26.501, Example Library (4) (Lee)", "name": "Example Library",
         "job_number": "26.501", "start": "2026-11-16", "last_day": "2026-11-20", "workdays": 5,
         "workdays_so_far": 2, "crew_size": 4, "mobilization": None, "foreman": "Lee",
         "work_type": "Epoxy", "color": None, "html_link": None}])
    d["raken_only"] = [{"uuid": "r-9", "name": "Sample Warehouse", "number": "26.999",
                        "actual_hours": 40, "last_day": "2026-11-16"}]
    return d


def calendar_handler(route):
    """The Schedule's read: one made-up bar across whatever range the page asks for, whose event
    is in no Plan vs Actual row, so pressing it opens the Schedule's details panel."""
    qs = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(route.request.url).query))
    start, end = qs.get("start", "2026-11-01"), qs.get("end", "2026-11-30")
    ev = {"id": "ev-plant", "title": "26.990, Sample Plant (PW) (5) (Lee)", "name": "Sample Plant",
          "job_number": "26.990", "crew_size": 5, "mobilization": 2, "foreman": "Lee",
          "is_punch": False, "prevailing_wage": True, "night_work": False, "color_id": "11",
          "color": "#d50000", "work_type": "Epoxy", "start": start, "last_day": end,
          "workdays": 10, "deadline": end, "project": None, "html_link": None}
    body = {"ok": True, "connected": True, "stale": False, "fetched_at": None, "error": None,
            "notice": None, "events": [ev],
            "work_types": [{"name": "Epoxy", "color_id": "11", "color": "#d50000"}]}
    return route.fulfill(status=200, content_type="application/json", body=json.dumps(body))


class TouchBrowser:
    """The test's browser, opening every context with touch, so a tap is a phone's tap."""

    def __init__(self, b):
        self.b = b

    def new_context(self, **kw):
        return self.b.new_context(has_touch=True, **kw)


@pytest.fixture
def open_page(env):  # noqa: F811
    base, b = env
    opened = []

    def _open(viewport=DESKTOP, touch=False):
        p = Page(TouchBrowser(b) if touch else b, base, viewport, email=MEMBER)
        opened.append(p)
        fake = FakeApi()
        fake.data = help_data()
        p.page.route("**/api/project-analytics**", fake.handle)
        p.page.route("**/api/project-calendar?**", calendar_handler)
        p.open_signed_in(PAGE)
        p.page.wait_for_selector('#pva-body tr[data-key="job:26.501"]', timeout=15000)
        return p

    yield _open
    for p in opened:
        p.close()


def shown(pg):
    """The label on screen as (from, tells), or None when none is shown."""
    if not pg.is_visible("#pva-tip"):
        return None
    return (pg.inner_text("#pva-tip .tip-from"), pg.inner_text("#pva-tip .tip-tells"))


def wait_hidden(pg):
    pg.wait_for_selector("#pva-tip", state="hidden", timeout=3000)


def test_hovering_a_heading_shows_its_label_and_moving_away_hides_it(open_page):
    p = open_page()
    pg = p.page
    assert shown(pg) is None
    head = '.pva thead [data-help="days_clocked"]'
    pg.hover(head)
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert shown(pg) == DAYS_CLOCKED
    assert pg.get_attribute("#pva-tip", "role") == "tooltip"
    assert pg.get_attribute(head, "aria-describedby") == "pva-tip"
    pg.mouse.move(2, 2)
    wait_hidden(pg)
    assert pg.get_attribute(head, "aria-describedby") is None
    # A count tile is a heading too: hovering it says what the count is.
    pg.hover('#pva-sum [data-st="might_go_over"]')
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert shown(pg)[1].startswith("Jobs within budget at the low end of the Hours a day")
    assert p.errors == []


def test_keyboard_focus_shows_the_label_and_escape_hides_it(open_page):
    p = open_page()
    pg = p.page
    pg.focus('.pva thead [data-help="workdays_so_far"]')
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert shown(pg) == WORKDAYS
    pg.keyboard.press("Escape")
    wait_hidden(pg)
    # Tab to the next heading: its own label, the Hours a day the server's range.
    pg.focus('.pva thead [data-help="on_site"]')
    pg.keyboard.press("Tab")
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert shown(pg) == PLANNED
    pg.keyboard.press("Tab")
    assert shown(pg)[0].startswith("From Raken time cards on the Raken project")
    pg.keyboard.press("Escape")
    wait_hidden(pg)

    # In the job detail, Escape hides the label first; only a second Escape leaves the detail.
    open_detail(pg, "job:26.501")
    pg.focus('#pd-pairs [data-help="days_clocked"]')
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert shown(pg) == DAYS_CLOCKED
    pg.keyboard.press("Escape")
    wait_hidden(pg)
    assert pg.is_visible("#pva-detail")
    pg.keyboard.press("Escape")
    pg.wait_for_selector("#pva-detail", state="hidden", timeout=3000)
    assert p.errors == []


WALK = """([sel, data]) => {
  const P = window.TWProjCal;
  const tip = () => document.getElementById("pva-tip");
  const out = [];
  [...document.querySelectorAll(sel)].filter((h) => h.offsetParent !== null).forEach((h) => {
    const t = h.matches("[data-help]") ? h : h.querySelector("[data-help]");
    const row = {heading: h.innerText.replace(/\\s+/g, " ").trim(), key: t ? t.dataset.help : null};
    if (t) {
      t.focus();
      const want = P.headingHelp(row.key, data);
      row.ok = !!want && !tip().hidden && tip().closest("body") !== null
        && tip().querySelector(".tip-from").textContent === want.from
        && tip().querySelector(".tip-tells").textContent === want.tells
        && t.getAttribute("aria-describedby") === "pva-tip";
      t.blur();
    }
    out.push(row);
  });
  return out;
}"""


def walk(pg, data):
    rows = pg.evaluate(WALK, [HEADINGS, data])
    bad = [r for r in rows if not r.get("key") or not r.get("ok")]
    assert not bad, bad
    return rows


def test_every_heading_has_a_label_that_shows_the_tables_words(open_page):
    p = open_page()
    pg = p.page
    data = help_data()
    listed = walk(pg, data)
    keys = [r["key"] for r in listed]
    assert len(keys) == 10 + 5 + 2 + 4 + 1 + 1 + 3, keys   # list, counts, pairs, figures, h2, only
    for k in ("job", "deadline", "workdays_so_far", "days_clocked", "crew_size", "on_site",
              "planned_hours", "actual_hours", "projected_total", "status", "count_on_plan",
              "count_behind", "count_over_budget", "count_might_go_over", "count_not_linked",
              "last_week", "last_week_planned", "last_week_actual", "budget_totals",
              "sum_budgeted", "sum_projected", "over_under", "sec_raken_only", "only_project",
              "only_actual", "only_last_day"):
        assert k in keys, k

    open_detail(pg, "job:26.501")
    detail = [r["key"] for r in walk(pg, data)]
    for k in ("pair_days", "workdays_so_far", "days_clocked", "pair_crew", "crew_size", "on_site",
              "pair_hours", "planned_hours", "actual_hours", "pair_budget", "budgeted_hours",
              "projected_total_hours", "over_under", "sec_estimate", "sec_day_by_day",
              "sec_events", "fact_job_number", "fact_work_type", "fact_foreman", "fact_start",
              "deadline", "fact_marked"):
        assert k in detail, k

    pg.click("#pd-back")
    pg.click("#tab-schedule")
    pg.wait_for_selector("#grid .bar", timeout=15000)
    pg.locator("#grid .bar").first.click()
    pg.wait_for_selector("#dlg[open]")
    panel = [r["key"] for r in walk(pg, data)]
    assert panel == ["bar_dates", "bar_workdays", "bar_workdays_left", "bar_deadline",
                     "fact_job_number", "bar_crew_size", "fact_work_type", "fact_foreman",
                     "fact_marked"], panel
    assert p.errors == []


def test_escape_in_the_schedules_details_panel_hides_the_label_and_keeps_the_panel(open_page):
    p = open_page()
    pg = p.page
    pg.click("#tab-schedule")
    pg.wait_for_selector("#grid .bar", timeout=15000)
    pg.locator("#grid .bar").first.click()
    pg.wait_for_selector("#dlg[open]")
    pg.focus('#dlg-facts [data-help="bar_workdays"]')
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert shown(pg)[1] == "How many Monday to Friday days the bar books. Weekends never count."
    pg.keyboard.press("Escape")
    wait_hidden(pg)
    assert pg.is_visible("#dlg"), "the first Escape hides only the label"
    pg.keyboard.press("Escape")
    pg.wait_for_selector("#dlg", state="hidden", timeout=3000)
    assert p.errors == []


def inside(pg):
    """The label's box against the screen: True when all of it is on screen."""
    return pg.evaluate("""() => { const r = document.getElementById("pva-tip")
      .getBoundingClientRect(); return r.left >= 0 && r.top >= 0
      && r.right <= window.innerWidth && r.bottom <= window.innerHeight; }""")


def test_at_phone_width_a_tap_shows_the_label_on_screen_and_a_tap_elsewhere_hides_it(open_page):
    p = open_page(PHONE, touch=True)
    pg = p.page
    # The rightmost count tile, near the screen's edge.
    tiles = pg.locator("#pva-sum .sum-tile")
    tiles.nth(tiles.count() - 1).scroll_into_view_if_needed()
    pg.locator('#pva-sum .pd-pair [data-help="sum_projected"]').tap()
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert shown(pg)[1] == "The hours these jobs are on track to take in all, low to high."
    assert inside(pg)
    assert sideways(pg) == 0
    pg.tap("h1")
    wait_hidden(pg)

    open_detail(pg, "job:26.501")
    label = pg.locator('#pd-pairs [data-help="on_site"]')
    label.scroll_into_view_if_needed()
    label.tap()
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert shown(pg)[0].startswith("From Raken time cards: the people with hours")
    assert inside(pg)
    assert sideways(pg) == 0
    pg.keyboard.press("Escape")
    wait_hidden(pg)
    assert pg.is_visible("#pva-detail")
    assert p.errors == []
