"""The Project Analytics list's column headings stay on screen, in a real Chromium (#902).

Hanz, 2026-12-05: "These headers when I scroll down still not sticky". The list scrolls sideways
inside its card (it is ~1,340px wide), and a sideways scroller is where a sticky cell sticks, so the
headings scrolled away with the page. Served as test_e2e_pva_heading_help.py serves it (the live
app, the Project Analytics routes answered in the test's browser context with made-up rows).

What it proves, measured on screen, never by asking how it is built:
  * with the page scrolled down into a long list, the thing on screen just under the tool's 52px top
    bar, over each column, is that column's heading; its box starts at the top bar's bottom and its
    left and right edges match the column's cells to a pixel, at 1280, 1440, 1920 and 390 wide;
  * the same after the list is scrolled sideways (every column then on screen is checked again);
  * a heading's hover label still shows, whole, on screen and not covered by anything;
  * a keyboard focus moved onto a heading, or onto a job above the screen, lands in sight and not
    under the headings or the top bar;
  * nothing scrolls the page sideways.

PUBLIC REPO: every job, project and person below is made up.
"""
import copy

import pytest

from _bd_browser import DESKTOP, PHONE, Page, sideways
from test_e2e_pva_budget import MEMBER, PAGE, FakeApi, env  # noqa: F401
from test_e2e_pva_heading_help import DAYS_CLOCKED, help_data, inside, keyfocus, shown

TOP_BAR = 52            # auth.js #tw-topbar: fixed, 52px tall


def long_data(n=30):
    """help_data with `n` jobs: the first page (25) is far taller than any screen."""
    d = help_data()
    first = d["projects"][0]
    rows = []
    for i in range(n):
        p = copy.deepcopy(first)
        p["key"] = "job:26.%03d" % (500 + i + 1)
        p["job_number"] = "26.%03d" % (500 + i + 1)
        p["name"] = "Example Job %d" % (i + 1)
        p["budget"] = dict(p["budget"], key=p["key"])
        rows.append(p)
    d["projects"] = rows
    d["summary"] = dict(d["summary"], jobs=n)
    return d


@pytest.fixture
def open_list(env):  # noqa: F811
    base, b = env
    opened = []

    def _open(viewport=DESKTOP):
        p = Page(b, base, viewport, email=MEMBER)
        opened.append(p)
        fake = FakeApi()
        fake.data = long_data()
        p.page.route("**/api/project-analytics**", fake.handle)
        p.open_signed_in(PAGE)
        p.page.wait_for_selector('#pva-body tr[data-key="job:26.501"]', timeout=15000)
        assert p.page.locator("#pva-body tr[data-key]").count() == 25
        return p

    yield _open
    for p in opened:
        p.close()


def settle(pg):
    """Two frames: the scroll events of a jump have been handled and painted."""
    pg.evaluate("() => new Promise((ok) => requestAnimationFrame(() => requestAnimationFrame(ok)))")


def scroll_into_list(pg, down=700):
    """Scroll the page so the list's own headings are far above the screen and rows fill it."""
    pg.evaluate("""(down) => { const t = document.getElementById("pva-body").closest("table");
      window.scrollTo(0, t.getBoundingClientRect().top + window.scrollY + down); }""", down)
    settle(pg)
    top = pg.evaluate("""() => document.getElementById("pva-body").closest("table")
      .getBoundingClientRect().top""")
    assert top < -400, "the list's own heading row is well above the screen"


def scroll_sideways(pg, to):
    pg.evaluate("""(to) => { const s = document.getElementById("pva-body").closest("table")
      .parentElement; s.scrollLeft = to === "end" ? s.scrollWidth : to; }""", to)
    settle(pg)


# For each column of the list: what is on screen just under the top bar, over the column's own
# cells. Columns scrolled out of the card sideways are left out (a phone shows one or two).
ON_SCREEN = """(top) => {
  const table = document.getElementById("pva-body").closest("table");
  const box = table.parentElement.getBoundingClientRect();     // the card's sideways scroller
  const row = document.querySelector("#pva-body tr[data-key]");
  const out = [];
  [...table.tHead.rows[0].cells].forEach((th, i) => {
    const key = th.querySelector("[data-help]").dataset.help;
    const td = row.cells[i].getBoundingClientRect();
    const l = Math.max(td.left, box.left), r = Math.min(td.right, box.right);
    if (r - l < 24) return;
    const at = document.elementFromPoint((l + r) / 2, top + 6);
    const cell = at && at.closest("th");
    const t = cell && cell.querySelector("[data-help]");
    const c = cell ? cell.getBoundingClientRect() : {};
    out.push({key: key, got: t ? t.dataset.help : (at ? at.tagName + "." + at.className : null),
              top: c.top, bottom: c.bottom, left: c.left, right: c.right,
              td_left: td.left, td_right: td.right});
  });
  return {cols: out, vh: window.innerHeight};
}"""


def headings_on_screen(pg):
    got = pg.evaluate(ON_SCREEN, TOP_BAR)
    cols, vh = got["cols"], got["vh"]
    assert cols, "no column is on screen"
    bad = [c for c in cols if c["got"] != c["key"]
           or abs(c["top"] - TOP_BAR) > 1 or c["bottom"] > vh
           or abs(c["left"] - c["td_left"]) > 1 or abs(c["right"] - c["td_right"]) > 1]
    assert not bad, bad
    return [c["key"] for c in cols]


ALL = ["job", "deadline", "workdays_so_far", "days_clocked", "crew_size", "on_site",
       "planned_hours", "actual_hours", "projected_additional", "projected_total", "status",
       "how_far_off"]


@pytest.mark.parametrize("width", [1280, 1440, 1920])
def test_on_a_desktop_the_headings_stay_under_the_top_bar_lined_up_with_their_columns(open_list,
                                                                                     width):
    p = open_list(dict(DESKTOP, width=width))
    pg = p.page
    scroll_into_list(pg)
    first = headings_on_screen(pg)
    assert first[:3] == ALL[:3], first
    # Scrolled sideways to the far end: the last columns are on screen, still lined up.
    scroll_sideways(pg, "end")
    last = headings_on_screen(pg)
    assert last[-1] == "how_far_off", last
    assert set(first) | set(last) == set(ALL), (first, last)
    # Further down the list, the same.
    scroll_into_list(pg, 1300)
    assert headings_on_screen(pg)[-1] == "how_far_off"
    assert sideways(pg) <= 1
    assert p.errors == []


def test_at_390_the_headings_stay_under_the_top_bar_and_follow_a_sideways_scroll(open_list):
    p = open_list(PHONE)
    pg = p.page
    scroll_into_list(pg)
    assert headings_on_screen(pg)[0] == "job"
    seen = set()
    for to in (300, 700, 1000, "end"):
        scroll_sideways(pg, to)
        seen.update(headings_on_screen(pg))
    assert "how_far_off" in seen and "days_clocked" in seen, seen
    assert sideways(pg) <= 1, "the page itself never scrolls sideways"
    assert p.errors == []


def test_a_stuck_headings_hover_label_shows_whole_and_uncovered(open_list):
    p = open_list(DESKTOP)
    pg = p.page
    scroll_into_list(pg)
    # The Actual workdays column, under the top bar.
    x = pg.evaluate("""() => { const t = document.getElementById("pva-body").closest("table");
      const i = [...t.tHead.rows[0].cells].findIndex((th) =>
        th.querySelector('[data-help="days_clocked"]'));
      const r = document.querySelector("#pva-body tr[data-key]").cells[i].getBoundingClientRect();
      return (r.left + r.right) / 2; }""")
    pg.mouse.move(x, TOP_BAR + 12)
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert shown(pg) == DAYS_CLOCKED
    assert inside(pg)
    clear = pg.evaluate("""(top) => { const r = document.getElementById("pva-tip")
      .getBoundingClientRect(); if (r.top < top + 20) return "under the top bar or the heading";
      const pts = [[r.left + 4, r.top + 4], [r.right - 4, r.top + 4], [r.left + 4, r.bottom - 4],
                   [r.right - 4, r.bottom - 4], [(r.left + r.right) / 2, (r.top + r.bottom) / 2]];
      const miss = pts.filter(([x, y]) => { const e = document.elementFromPoint(x, y);
        return !e || !e.closest("#pva-tip"); });
      return miss.length ? JSON.stringify(miss) : ""; }""", TOP_BAR)
    assert clear == "", clear
    pg.mouse.move(2, 400)
    pg.wait_for_selector("#pva-tip", state="hidden", timeout=3000)
    assert p.errors == []


def visible_below_headings(pg, sel):
    """The element `sel` is on screen, below the stuck headings, and nothing covers its middle."""
    return pg.evaluate("""([sel, top]) => { const el = document.querySelector(sel);
      const r = el.getBoundingClientRect();
      const x = (r.left + r.right) / 2, y = (r.top + r.bottom) / 2;
      const at = document.elementFromPoint(x, y);
      return {top: r.top, bottom: r.bottom, vh: window.innerHeight,
              hit: !!at && (at === el || el.contains(at))}; }""", [sel, TOP_BAR])


def test_keyboard_focus_lands_in_sight_not_under_the_headings(open_list):
    p = open_list(DESKTOP)
    pg = p.page
    # Shift+Tab up the list onto a job whose name sits under the stuck headings: the page scrolls
    # it out from under them.
    scroll_into_list(pg)
    sel = '#pva-body .jlink[data-key="job:26.510"]'
    # Put the job's middle at the middle of the stuck heading row, whatever height that row has
    # (CI's wider Linux font wraps the headings taller than Windows does).
    # A slow machine (CI) can still be settling the copy's show and the page's scroll after one
    # jump, so place the job and look again, a few times, before deciding.
    covered = False
    for _ in range(5):
        pg.wait_for_function("() => !document.getElementById('pva-pin').hidden", timeout=5000)
        pg.evaluate("""(sel) => { const r = document.querySelector(sel).getBoundingClientRect();
          const h = document.querySelector('#pva-pin .pva-pin-x').getBoundingClientRect();
          window.scrollBy(0, (r.top + r.bottom) / 2 - (h.top + h.bottom) / 2); }""", sel)
        settle(pg)
        pg.wait_for_timeout(100)
        settle(pg)
        covered = not visible_below_headings(pg, sel)["hit"]
        if covered:
            break
    assert covered, "the job starts under the headings"
    pg.evaluate("""() => document.querySelector('#pva-body .jlink[data-key="job:26.511"]')
      .focus({preventScroll: true})""")
    pg.keyboard.press("Shift+Tab")
    settle(pg)
    # Shift+Tab lands on the previous job's last control (its Projected cell, which shows the
    # budget's source): whatever it is, it belongs to job 26.510 and comes into sight, uncovered.
    assert pg.evaluate("""() => { const tr = document.activeElement.closest('#pva-body tr');
      const a = tr && tr.querySelector('.jlink'); return a ? a.dataset.key : null; }""") == "job:26.510"
    pg.evaluate("() => document.activeElement.setAttribute('data-test-focused', '1')")
    got = visible_below_headings(pg, '[data-test-focused]')
    assert got["hit"] and got["top"] >= TOP_BAR and got["bottom"] <= got["vh"], got
    # A job far above the screen, focused: it scrolls into sight, uncovered.
    scroll_into_list(pg, 1300)
    sel = '#pva-body .jlink[data-key="job:26.503"]'
    pg.focus(sel)
    settle(pg)
    got = visible_below_headings(pg, sel)
    assert got["hit"] and got["top"] >= TOP_BAR and got["bottom"] <= got["vh"], got
    # A heading focused by keyboard from far down the list: its own label shows, and the heading
    # is on screen and uncovered.
    scroll_into_list(pg, 1300)
    head = '.pva thead [data-help="workdays_so_far"]'
    keyfocus(pg, head)
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    settle(pg)
    got = visible_below_headings(pg, head)
    assert got["hit"] and got["top"] >= TOP_BAR, got
    assert shown(pg)[1].startswith("How many days a crew was planned on site so far.")
    assert p.errors == []


def test_clicking_a_stuck_heading_shows_its_label_without_moving_focus_into_the_copy(open_list):
    """The copy is aria-hidden: a click or tap on it shows the label but never puts the focus in it
    (when the copy then hides on a scroll up, the focus would fall to the page)."""
    p = open_list(DESKTOP)
    pg = p.page
    scroll_into_list(pg)
    headings_on_screen(pg)
    x = pg.evaluate("""() => { const t = document.getElementById("pva-body").closest("table");
      const i = [...t.tHead.rows[0].cells].findIndex((th) =>
        th.querySelector('[data-help="days_clocked"]'));
      const r = document.querySelector("#pva-body tr[data-key]").cells[i].getBoundingClientRect();
      return (r.left + r.right) / 2; }""")
    pg.mouse.click(x, TOP_BAR + 12)
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert shown(pg) == DAYS_CLOCKED
    where = pg.evaluate("""() => { const a = document.activeElement;
      return a ? (a.closest("[aria-hidden=true]") ? "inside the aria-hidden copy" : a.tagName)
               : null; }""")
    assert where != "inside the aria-hidden copy", where
    assert p.errors == []


def test_printing_while_scrolled_into_the_list_prints_one_heading_row(open_list):
    """The copy is measured for the screen; on paper it would print over the real headings."""
    p = open_list(DESKTOP)
    pg = p.page
    scroll_into_list(pg)
    headings_on_screen(pg)
    count = """() => [...document.querySelectorAll('[data-help="job"]')]
      .filter((e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; })
      .length"""
    assert pg.evaluate(count) == 2, "on screen: the real heading and its stuck copy"
    pg.emulate_media(media="print")
    settle(pg)
    assert pg.evaluate(count) == 1, "printed: the real heading row only"
    pg.emulate_media(media="screen")
    settle(pg)
    headings_on_screen(pg)
    assert p.errors == []
