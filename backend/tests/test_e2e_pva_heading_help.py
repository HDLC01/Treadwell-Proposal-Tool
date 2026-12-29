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
    scrolls the page sideways;
  * a job's Projected total hours figure shows where its Budgeted hours came from the same way: on hover,
    and at phone width on a tap, inside the screen, without opening the job's detail (Hanz,
    2026-12-05: "instead just create a hover of the source where it came from");
  * review fixes: a heading clicked with the mouse lets its label go when the mouse leaves; Escape
    over a hovered label leaves a text box's own Escape alone; a count's label is reachable by
    keyboard and by a tap that does not press the count, even while the counts are not known;
    every heading is a tap target at least 24px each way.

PUBLIC REPO: every job, project and person below is made up.
"""
import json
import urllib.parse

import pytest

from _bd_browser import DESKTOP, PHONE, Page, sideways
from test_e2e_pva_budget import ADMIN, MEMBER, PAGE, FakeApi, env, open_detail  # noqa: F401
from test_e2e_pva_off_working import single_data

# What a heading is, on each view, found by what it IS and never by data-help, so a heading added
# without a label fails the walk. Each one either is, or holds, the element carrying data-help.
HEADINGS = ("#panel-pva th, #panel-pva h2:not(#pd-title), #panel-pva h3, #panel-pva dt,"
            " #pva-sum .sum-tile, .pd-two small, .pd-pair small.ou,"
            " .pd-key > span:not(#pd-scale), #pva-hours > :first-child, #dlg dt")

DAYS_CLOCKED = ("From Raken time cards, read each morning at 7:30 AM Central and whenever someone"
                " presses Refresh now.",
                "How many of the Budgeted workdays had anyone clocked in; fewer"
                " than budgeted means the job is Behind. \"2 of 3\" means 2 Actual workdays of the"
                " 3 booked days Raken's last read covered, shown when that read stopped before"
                " yesterday.")
WORKDAYS = ("From the Treadwell Projects calendar: each Monday to Friday the job's bars cover,"
            " up to yesterday. A day booked on two bars counts once.",
            "How many days a crew was planned on site so far. Set against Actual workdays to"
            " tell whether the job is Behind.")
PLANNED = ("Worked out from the Treadwell Projects calendar: each bar's Workdays up to yesterday,"
           " times its Crew size, times 8 hours a day, added up.",
           "The labor hours the schedule called for so far, not the job's Budgeted hours. Set against"
           " Actual hours; a bar with no Crew size adds nothing.")


def help_data():
    """single_data's three linked jobs, each carrying a Mobilization, the Library a flag (so the
    detail shows its Mobilizations, its Marked line and its working), and one Raken project with
    no job on the calendar."""
    d = single_data()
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

    def _open(viewport=DESKTOP, touch=False, email=MEMBER, data=None):
        p = Page(TouchBrowser(b) if touch else b, base, viewport, email=email)
        opened.append(p)
        fake = FakeApi()
        fake.data = data or help_data()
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


def keyfocus(pg, sel):
    """Focus `sel` as a keyboard user's Tab would: a key first, so the page knows the keyboard is
    in use (a mouse click's focus shows no label of its own)."""
    pg.keyboard.press("Shift")
    pg.focus(sel)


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
    pg.hover('#pva-sum [data-st="over_budget"]')
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert shown(pg)[1].startswith("Jobs projected past their Budgeted hours.")
    # The How far off heading, right after Status, says what it is.
    pg.hover('.pva thead [data-help="how_far_off"]')
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert shown(pg)[1].startswith("How far a Behind job is behind")
    assert p.errors == []


def test_keyboard_focus_shows_the_label_and_escape_hides_it(open_page):
    p = open_page()
    pg = p.page
    keyfocus(pg, '.pva thead [data-help="workdays_so_far"]')
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert shown(pg) == WORKDAYS
    pg.keyboard.press("Escape")
    wait_hidden(pg)
    # Tab to the next heading: its own label, the Hours a day the server's one number.
    keyfocus(pg, '.pva thead [data-help="on_site"]')
    pg.keyboard.press("Tab")
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert shown(pg) == PLANNED
    pg.keyboard.press("Tab")
    assert shown(pg)[0].startswith("From Raken time cards on the Raken project")
    pg.keyboard.press("Escape")
    wait_hidden(pg)

    # In the job detail, Escape hides the label first; only a second Escape leaves the detail.
    open_detail(pg, "job:26.501")
    keyfocus(pg, '#pd-pairs [data-help="days_clocked"]')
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
    pg.keyboard.press("Shift")                 # the walk focuses each heading as a keyboard would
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
    assert len(keys) == 12 + 4 + 2 + 4 + 1 + 1 + 3, keys   # list, counts, pairs, figures, h2, only
    assert "count_might_go_over" not in keys
    for k in ("job", "deadline", "workdays_so_far", "days_clocked", "crew_size", "on_site",
              "planned_hours", "actual_hours", "projected_additional", "projected_total",
              "status", "how_far_off",
              "count_on_plan", "count_behind", "count_over_budget", "count_not_linked",
              "last_week", "last_week_planned", "last_week_actual", "budget_totals",
              "sum_budgeted", "sum_projected", "over_under", "sec_raken_only", "only_project",
              "only_actual", "only_last_day"):
        assert k in keys, k

    open_detail(pg, "job:26.501")
    detail = [r["key"] for r in walk(pg, data)]
    for k in ("pair_days", "workdays_so_far", "days_clocked", "pair_crew", "crew_size", "on_site",
              "pair_hours", "planned_hours", "actual_hours", "pair_budget", "budgeted_hours",
              "projected_total_hours", "over_under", "sec_day_by_day",
              "sec_events", "fact_job_number", "fact_work_type", "fact_foreman", "fact_start",
              "deadline", "fact_marked", "key_crew_planned", "key_clocked_in", "key_missed",
              "key_future", "key_crew_missing", "sec_working"):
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
    keyfocus(pg, '#dlg-facts [data-help="bar_workdays"]')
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
    assert shown(pg)[1] == "The hours these jobs are on track to take in all."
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


LIBRARY_SOURCE = ("Budgeted hours: 560 h, from Raken's budget (all cost codes added up).",
                  "A budget changed in Raken shows here after the next refresh.")
SOURCE_CELL = '#pva-body tr[data-key="job:26.501"] td:nth-child(10) [data-source]'


def test_a_jobs_projected_figure_shows_where_its_budget_came_from_on_hover_and_tap(open_page):
    p = open_page()
    pg = p.page
    pg.hover(SOURCE_CELL)
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert shown(pg) == LIBRARY_SOURCE
    assert pg.get_attribute(SOURCE_CELL, "aria-describedby") == "pva-tip"
    pg.mouse.move(2, 2)
    wait_hidden(pg)

    phone = open_page(PHONE, touch=True)
    ph = phone.page
    cell = ph.locator(SOURCE_CELL)
    cell.scroll_into_view_if_needed()
    cell.tap()
    ph.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert shown(ph) == LIBRARY_SOURCE
    assert inside(ph)
    assert ph.is_hidden("#pva-detail"), "a tap on the figure shows its source, not the detail"
    assert sideways(ph) == 0
    ph.tap("h1")
    wait_hidden(ph)
    assert p.errors == [] and phone.errors == []


def test_the_admins_hours_a_day_has_a_label(open_page):
    p = open_page(email=ADMIN)
    pg = p.page
    pg.wait_for_selector("#pva-hours", state="visible", timeout=5000)
    keys = [r["key"] for r in walk(pg, help_data())]
    assert "hours_a_day" in keys, keys
    pg.hover('#pva-hours [data-help="hours_a_day"]')
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert shown(pg)[1].startswith("Booked hours, Projected total hours and Over/under are")
    assert p.errors == []


def test_a_heading_clicked_with_the_mouse_lets_its_label_go_when_the_mouse_leaves(open_page):
    p = open_page()
    pg = p.page
    head = '.pva thead [data-help="deadline"]'
    pg.click(head)
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert pg.evaluate("() => document.activeElement.dataset.help") == "deadline"
    pg.mouse.move(2, 2)
    wait_hidden(pg)
    # A count pressed with the mouse keeps the focus (the strip is redrawn) but not the label.
    pg.click('#pva-sum [data-st="behind"]')
    assert pg.get_attribute('#pva-sum [data-st="behind"]', "aria-pressed") == "true"
    pg.mouse.move(2, 2)
    wait_hidden(pg)
    assert p.errors == []


def test_escape_over_a_hovered_label_leaves_the_search_boxs_own_escape_alone(open_page):
    p = open_page()
    pg = p.page
    pg.fill("#pva-q", "Library")
    pg.wait_for_function("() => document.querySelectorAll('#pva-body tr[data-key]').length === 1")
    pg.hover('.pva thead [data-help="status"]')
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert pg.evaluate("() => document.activeElement.id") == "pva-q"
    pg.keyboard.press("Escape")
    wait_hidden(pg)
    assert pg.input_value("#pva-q") == "", "the search box's own Escape still clears it"
    assert p.errors == []


def unread_data():
    """help_data with Raken not read: the counts are not known, so each count is a dash and
    cannot be pressed."""
    d = help_data()
    d["summary"]["raken_read"] = False
    return d


def test_counts_not_known_still_explain_themselves_by_keyboard_and_tap(open_page):
    p = open_page(data=unread_data())
    pg = p.page
    assert pg.is_disabled('#pva-sum [data-st="on_plan"]')
    q = '#pva-sum .sum-i[data-help="count_on_plan"]'
    assert pg.get_attribute(q, "tabindex") != "-1", "a disabled count's ? takes the focus"
    keyfocus(pg, q)
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert shown(pg)[1].startswith("Jobs linked to Raken, with a Raken budget that was read,")
    assert pg.get_attribute(q, "aria-describedby") == "pva-tip"
    pg.keyboard.press("Escape")
    wait_hidden(pg)

    phone = open_page(PHONE, touch=True, data=unread_data())
    ph = phone.page
    ph.locator('#pva-sum .sum-i[data-help="count_not_linked"]').tap()
    ph.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert shown(ph)[1].startswith("Jobs with nothing to compare")
    assert inside(ph)
    assert p.errors == [] and phone.errors == []


def test_at_phone_width_a_counts_question_mark_shows_its_label_without_pressing_it(open_page):
    p = open_page(PHONE, touch=True)
    pg = p.page
    rows = pg.locator("#pva-body tr[data-key]").count()
    q = '#pva-sum .sum-i[data-help="count_behind"]'
    assert pg.get_attribute(q, "tabindex") == "-1", "the count itself takes the keyboard's focus"
    pg.locator(q).tap()
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert shown(pg)[1].startswith("Jobs with fewer Actual workdays than Budgeted workdays")
    assert pg.get_attribute('#pva-sum [data-st="behind"]', "aria-pressed") == "false"
    assert pg.locator("#pva-body tr[data-key]").count() == rows
    assert inside(pg)
    assert sideways(pg) == 0
    assert p.errors == []


TARGETS = """() => {
  const vw = document.documentElement.clientWidth, vh = window.innerHeight, out = [];
  document.querySelectorAll("#panel-pva .tip").forEach((t) => {
    const r = t.getBoundingClientRect();
    if (!r.width || r.left < 14 || r.right > vw - 14 || r.top < 14 || r.bottom > vh - 14) return;
    const x = r.left + r.width / 2, y = r.top + r.height / 2;
    const at = document.elementFromPoint(x, y);
    if (!at || at.closest(".tip") !== t) return;       // under the page's sticky header
    const header = document.querySelector("header");
    const hb = header ? header.getBoundingClientRect().bottom : 0;
    if (r.top + r.height / 2 - 12 < hb) return;         // partly under it: scrolled, not measurable
    const miss = [[0, -11.5], [0, 11.5], [-11.5, 0], [11.5, 0]].filter(([dx, dy]) => {
      const el = document.elementFromPoint(x + dx, y + dy);
      return !el || el.closest(".tip") !== t;
    }).map(([dx, dy]) => {
      const el = document.elementFromPoint(x + dx, y + dy);
      return dx + "," + dy + ":" + (el ? el.tagName + "." + el.className : "none");
    });
    out.push({key: t.dataset.help, ok: !miss.length, miss: miss});
  });
  return out;
}"""


def test_every_heading_is_a_tap_target_at_least_24px_each_way(open_page):
    p = open_page(PHONE, touch=True)
    pg = p.page
    pg.locator('.pva thead [data-help="job"]').scroll_into_view_if_needed()
    found = pg.evaluate(TARGETS)
    pg.locator("#pva-sum").scroll_into_view_if_needed()
    found += pg.evaluate(TARGETS)
    assert len(found) >= 5, found
    assert all(r["ok"] for r in found), [r for r in found if not r["ok"]]
    assert "job" in [r["key"] for r in found], found
    assert p.errors == []
