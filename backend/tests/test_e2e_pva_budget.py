"""Budgeted hours from Raken's budgets (#1165) on the Project Analytics page, in a real Chromium.

The page (project-calendar.html, js/plan-vs-actual.js, js/project-calendar-core.js) is served by the
live app (tests/_bd_browser.py: sign-in faked only inside the test process). That harness is the
repo's one live-server-plus-Chromium harness, and it starts the app on a fresh BD test database
because the app it serves is the whole app (the BD routes included); this test only borrows it to
serve the page, so it needs BD_TEST_DATABASE_URL like every other browser test in CI's group. The Project Analytics
routes are answered INSIDE THE TEST'S BROWSER CONTEXT with made-up rows, so what is checked is the
page: what it shows and what it sends. The server's side is test_pva_raken_budgets.py.

What it proves:
  * nothing is written under Projected total hours but Over/under and the budget bar (Hanz,
    2026-12-05: "One budget bar, labeled"); the cell's hover says the figure is Raken's budget, or
    why there is none; a job Not linked, or with Raken not read, shows a dash;
  * no estimate box, picker or "Change" is offered in the list or a job's detail;
  * a linked job's Projected total hours (#878, worked out on the server) show against its
    Budgeted hours with Over/under, and an Over budget job is counted and filtered as one; a job
    with no budget, or one not read, says so under its projection;
  * an admin sets the hours a day under the list (a PUT of what they typed), and the footer then
    words Booked hours and Projected total hours with the new number; a refusal shows the server's
    sentence; nobody else sees the box.
  * one budget bar per job with Budgeted hours, under Projected total hours, none under Actual
    hours: the budget is the track, Actual hours the fill (red past the budget line), a mark where
    the projection ends, and "465 of 808 h budget used · 58%" under it, at 1280 and at 390.

PUBLIC REPO: every job, estimate and person below is made up.
"""
import copy
import json
import urllib.parse

import pytest

from _bd_browser import DESKTOP, PHONE, Page, browser, live_app, sideways

ADMIN = "pat.admin@example.com"
MEMBER = "sam.member@example.com"
PAGE = "/project-calendar.html"


def job(key, number, name):
    return {"key": key, "job_number": number, "name": name, "is_punch": False, "label": None,
            "work_type": "Epoxy", "color": None, "foreman": "Lee", "start": "2026-11-16",
            "deadline": "2026-11-20", "timing": "running", "workdays_left": 3,
            "workdays_so_far": 2, "crew_size": 4, "planned_hours": 64, "crew_size_missing": False,
            "prevailing_wage": False, "night_work": False, "project": None, "mobilizations": [],
            "punches": [], "day_by_day": [], "raken": {"state": "not_connected"},
            "statuses": []}


PROJECTS = [job("job:26.501", "26.501", "Example Clinic"),
            job("job:26.502", "26.502", "Example Depot"),
            job("job:26.503", "26.503", "Example Hall"),
            job("job:26.504", "26.504", "Example Gym")]
DATA = {"ok": True, "connected": True, "stale": False, "fetched_at": None, "error": None,
        "notice": None, "today": "2026-11-18", "so_far_through": "2026-11-17",
        "read_from": "2025-11-18", "read_to": "2026-12-02", "hours_per_workday": 8,
        "window_days": 14,
        "work_types": [{"name": "Epoxy", "color_id": "11", "color": "#d50000"}],
        "raken": {"state": "not_connected", "message": "Raken is not connected.", "as_of": None,
                  "through": None, "read_from": None, "stale": False, "refreshing": False},
        "raken_only": [],
        "summary": {"jobs": 4, "raken_read": False, "counts": None, "unflagged": None,
                    "last_week": None, "budget": None},
        "projects": PROJECTS}


class FakeApi:
    """The Project Analytics routes, answered in the test's browser context."""

    def __init__(self):
        self.data = copy.deepcopy(DATA)
        self.puts = []              # the body of every settings PUT (the hours a day, #878)

    def handle(self, route):
        req = route.request
        url = urllib.parse.urlsplit(req.url)
        if url.path == "/api/project-analytics/settings" and req.method == "PUT":
            body = json.loads(req.post_data or "{}")
            self.puts.append(body)
            n = str(body.get("hours_per_workday", ""))
            if not n.isdigit() or not 1 <= int(n) <= 24:
                return route.fulfill(status=400, content_type="application/json",
                                     body=json.dumps({"detail": BAD_HOURS}))
            self.data["hours_per_workday"] = int(n)
            return route.fulfill(status=200, content_type="application/json",
                                 body=json.dumps(self.data))
        if url.path == "/api/project-analytics":
            return route.fulfill(status=200, content_type="application/json",
                                 body=json.dumps(self.data))
        return route.fulfill(status=404, content_type="application/json", body="{}")


@pytest.fixture(scope="module")
def env():
    with live_app({ADMIN: "admin"}) as base, browser() as b:
        yield base, b


@pytest.fixture
def open_as(env):
    base, b = env
    opened = []

    def _open(email, viewport=DESKTOP, data=None):
        p = Page(b, base, viewport, email=email)
        opened.append(p)
        fake = FakeApi()
        if data is not None:
            fake.data = data
        p.page.route("**/api/project-analytics**", fake.handle)
        p.open_signed_in(PAGE)
        p.page.wait_for_selector('#pva-body tr[data-key="job:26.501"]', timeout=15000)
        return p, fake

    yield _open
    for p in opened:
        p.close()


def budget_cell(pg, key):
    return pg.inner_text('#pva-body tr[data-key="%s"] td:nth-child(10)' % key).split("\n")


def source_cell(key):
    return '#pva-body tr[data-key="%s"] td:nth-child(10) [data-source]' % key


def source_of(pg, key):
    """Hover a job's Projected total hours cell: its label, where the budget came from, as
    (from, tells)."""
    sel = source_cell(key)
    pg.hover(sel)
    pg.wait_for_function("(s) => document.querySelector(s).getAttribute('aria-describedby')"
                         " === 'pva-tip' && !document.getElementById('pva-tip').hidden", arg=sel,
                         timeout=3000)
    return (pg.inner_text("#pva-tip .tip-from"), pg.inner_text("#pva-tip .tip-tells"))


NOTHING_UNDER = "#pva-body small.why, #pva-body small.file, #pva-body .est-change, #pva-body .pbar"


def open_detail(pg, key):
    pg.click('#pva-body .jlink[data-key="%s"]' % key)
    pg.wait_for_selector("#pva-detail:not([hidden])")


def lines(pg, sel):
    return [t.strip() for t in pg.locator(sel).all_inner_texts()]


def test_with_raken_not_read_every_cell_is_a_dash_and_the_hover_says_why(open_as):
    p, _fake = open_as(MEMBER)
    pg = p.page
    for key in ("job:26.501", "job:26.504"):
        assert budget_cell(pg, key) == ["—"], key
    assert pg.locator(NOTHING_UNDER).count() == 0
    assert pg.locator("#pva-body .bbar").count() == 0, "no Actual hours, no bar"
    assert source_of(pg, "job:26.501") == ("Raken has not been read.",
                                           "No Budgeted hours, so no budget bar.")
    assert p.errors == []


def test_the_jobs_detail_offers_no_estimate_box_or_picker(open_as):
    p, _fake = open_as(ADMIN, data=linked_data())
    pg = p.page
    open_detail(pg, "job:26.501")
    assert pg.locator("#pd-est, [data-est-act], [data-est-change]").count() == 0
    assert "Budgeted hours" in pg.inner_text("#pd-pairs")
    assert p.errors == []


# ── Treadwell's own projection and the hours a day (#878) ─────────────────────
BAD_HOURS = "Hours a day must be a whole number from 1 to 24."


def linked_side(budgeted, projected, actual):
    return {"state": "linked", "projects": [{"uuid": "r-x", "name": "Made-up", "number": "x"}],
            "days_booked": 2, "days_clocked": 2, "avg_on_site": 3, "actual_hours": actual,
            "last_week_hours": 0, "through": "2026-11-17", "budget": "shown",
            "budgeted_hours": budgeted, "projected_total_hours": projected,
            "over_under": round(budgeted - projected, 2)}


def linked_data():
    """Raken read: the Clinic projected at 1,330 of 1,200 (Over budget), the Gym at 60 of 64 (On
    plan); the Depot and the Hall Not linked."""
    d = copy.deepcopy(DATA)
    d["raken"] = {"state": "connected", "message": None, "as_of": "2026-11-18T05:00:00-06:00",
                  "through": "2026-11-17", "read_from": "2026-11-01", "stale": False,
                  "refreshing": False, "source": "mcp"}
    rows = {p["key"]: p for p in d["projects"]}
    rows["job:26.501"].update(raken=linked_side(1200, 1330, 48), statuses=["over_budget"])
    rows["job:26.504"].update(raken=linked_side(64, 60, 28), statuses=["on_plan"])
    for k in ("job:26.502", "job:26.503"):
        rows[k].update(raken={"state": "not_linked", "reason": "no_raken_project"},
                       statuses=["not_linked"])
    d["summary"] = {"jobs": 4, "raken_read": True,
                    "counts": {"on_plan": 1, "behind": 0, "over_budget": 1, "not_linked": 2},
                    "unflagged": 0,
                    "last_week": {"from": "2026-11-09", "to": "2026-11-13", "planned_hours": 0,
                                  "actual_hours": 0, "crew_size_missing": False, "jobs": 2,
                                  "raken": "read"},
                    "budget": {"budgeted_hours": 1264, "projected_total_hours": 1390,
                               "over_under": -126, "jobs": 2, "linked_jobs": 2}}
    return d


def listed(pg):
    return pg.eval_on_selector_all("#pva-body tr[data-key]", "rs => rs.map(r => r.dataset.key)")


def test_a_linked_job_shows_its_projection_against_its_budget_and_over_budget_filters(open_as):
    p, _fake = open_as(MEMBER, data=linked_data())
    pg = p.page
    # 48 of 1,200 = 4%; 28 of 64 = 43.75%, 44%.
    assert budget_cell(pg, "job:26.501") == ["1,330", "−130 h", "48 of 1,200 h budget used · 4%"]
    assert budget_cell(pg, "job:26.504") == ["60", "+4 h", "28 of 64 h budget used · 44%"]
    assert "Over budget" in pg.inner_text('#pva-body tr[data-key="job:26.501"] td.status')
    pg.click('#pva-sum [data-st="over_budget"]')
    pg.wait_for_function("document.querySelectorAll('#pva-body tr[data-key]').length === 1")
    assert listed(pg) == ["job:26.501"]
    assert ("Projected total hours = Actual hours + Workdays after Raken's last read × Crew size"
            " × 8") in pg.inner_text("#pva-foot")
    assert p.errors == []


def test_a_linked_job_with_no_budgeted_hours_still_shows_its_projection(open_as):
    """The Hall is linked but has no budget in Raken: its Projected total hours show, Over/under
    does not (#878)."""
    d = linked_data()
    side = dict(linked_side(1, 32, 16), budget="none", budgeted_hours=None, over_under=None)
    next(r for r in d["projects"] if r["key"] == "job:26.503").update(
        raken=side, statuses=["on_plan"])
    p, _fake = open_as(MEMBER, data=d)
    assert budget_cell(p.page, "job:26.503") == ["32", "No budget in Raken"]
    assert p.page.locator('#pva-body tr[data-key="job:26.503"] .bbar').count() == 0, "no bar"
    assert p.errors == []


# ── One budget bar, labeled (Hanz, 2026-12-05) ────────────────────────────────
def bar_data():
    """Three linked jobs. Under budget: 465 actual of 808, projected to 465. Over budget (Platte
    County's shape, made up): 2,884.6 actual of 2,048, projected to 2,885, while only 64 hours were
    planned so far. No budget: 120 actual, projected to 160, none in Raken."""
    d = linked_data()
    rows = {p["key"]: p for p in d["projects"]}
    under, over, none = rows["job:26.501"], rows["job:26.504"], rows["job:26.503"]
    under.update(raken=linked_side(808, 465, 465), statuses=["on_plan"])
    over.update(planned_hours=64, raken=linked_side(2048, 2885, 2884.6),
                statuses=["over_budget"])
    none.update(raken=dict(linked_side(1, 160, 120), budget="none", budgeted_hours=None,
                           over_under=None), statuses=["on_plan"])
    return d


BAR_GEOMETRY = """(key) => {
  const td = document.querySelector('#pva-body tr[data-key="' + key + '"] td:nth-child(10)');
  const bar = td.querySelector('.bbar');
  if (!bar) return null;
  const t = bar.getBoundingClientRect();
  const at = (sel) => { const el = bar.querySelector(sel); if (!el) return null;
    const r = el.getBoundingClientRect();
    return {left: (r.left - t.left) / t.width * 100, width: r.width / t.width * 100,
            bg: getComputedStyle(el).backgroundColor, shown: r.width > 0 && r.height > 0,
            end: getComputedStyle(el).borderTopRightRadius}; };
  const label = td.querySelector('.bbar-label');
  return {fill: at('.bbar-fill'), past: at('.bbar-past'), line: at('.bbar-line'),
          mark: at('.bbar-mark'), role: bar.getAttribute('role'),
          words: bar.getAttribute('aria-label'), label: label.innerText,
          labelColour: getComputedStyle(label).color, track: t.width,
          bars: td.querySelectorAll('.bbar').length};
}"""

TOKEN = """(name) => { const s = document.createElement('i'); s.style.color = 'var(' + name + ')';
  document.body.appendChild(s); const c = getComputedStyle(s).color; s.remove(); return c; }"""


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["1280", "390"])
def test_one_budget_bar_under_projected_and_none_under_actual(open_as, viewport):
    p, _fake = open_as(MEMBER, viewport, data=bar_data())
    pg = p.page
    late, mut = pg.evaluate(TOKEN, "--late"), pg.evaluate(TOKEN, "--ink-mut")
    # Actual hours: the number alone, no bar (Hanz, 2026-12-05).
    for key, actual in (("job:26.501", "465"), ("job:26.504", "2,884.6"), ("job:26.503", "120")):
        cell = '#pva-body tr[data-key="%s"] td:nth-child(8)' % key
        assert pg.inner_text(cell).split("\n") == [actual], key
        assert pg.locator(cell + " .pbar, " + cell + " .bbar").count() == 0, key
    assert pg.locator(NOTHING_UNDER).count() == 0

    # Under budget, worked by hand: scale 808; fill 465 / 808 = 57.5%; mark at the same place;
    # budget line at the end; nothing red.
    u = pg.evaluate(BAR_GEOMETRY, "job:26.501")
    assert u["bars"] == 1 and u["role"] == "img"
    assert u["label"] == "465 of 808 h budget used · 58%"
    assert u["words"] == "465 of 808 h budget used · 58%, projected to end at 465 h"
    assert abs(u["fill"]["width"] - 57.5) < 1.5, u
    assert abs(u["mark"]["left"] - 57.5) < 1.5 and abs(u["line"]["left"] - 100) < 1.5, u
    assert u["past"]["shown"] is False, "nothing past the budget"
    assert u["fill"]["bg"] == mut and u["labelColour"] != late
    assert u["fill"]["end"] != "0px", "a fill that stops short of the red part ends round"
    assert budget_cell(pg, "job:26.501") == ["465", "+343 h", "465 of 808 h budget used · 58%"]

    # Over budget, worked by hand: scale 2,885 (the largest), budget line at 71%, grey to it, red
    # from it to 100%, the mark at 100%; the label in the over colour.
    o = pg.evaluate(BAR_GEOMETRY, "job:26.504")
    assert o["label"] == "2,885 of 2,048 h budget used · 141%"
    assert o["words"] == "2,885 of 2,048 h budget used · 141%, projected to end at 2,885 h"
    assert abs(o["line"]["left"] - 71) < 1.5 and abs(o["fill"]["width"] - 71) < 1.5, o
    assert abs(o["past"]["left"] - 71) < 1.5 and abs(o["past"]["width"] - 29) < 1.5, o
    assert abs(o["mark"]["left"] - 100) < 1.5, o
    assert o["past"]["bg"] == late and o["fill"]["bg"] == mut, o
    assert o["fill"]["end"] == "0px" and o["past"]["end"] != "0px", "grey meets red square"
    assert o["labelColour"] == late
    assert budget_cell(pg, "job:26.504") == ["2,885", "−837 h", "2,885 of 2,048 h budget used · 141%"]

    # No budget: the projection alone.
    assert pg.evaluate(BAR_GEOMETRY, "job:26.503") is None
    assert budget_cell(pg, "job:26.503") == ["160", "No budget in Raken"]
    assert sideways(pg) == 0

    # The job's detail draws the same bar under its Budget pair.
    open_detail(pg, "job:26.504")
    assert pg.get_attribute("#pd-pairs .bbar", "aria-label") == o["words"]
    assert pg.inner_text("#pd-pairs .bbar-label") == o["label"]
    assert pg.evaluate("() => document.querySelector('#pd-pairs .bbar-past').style.width") == "29%"
    assert sideways(pg) == 0
    assert p.errors == []


def test_the_source_label_shows_on_keyboard_focus_and_escape_hides_it(open_as):
    p, _fake = open_as(MEMBER, data=bar_data())
    pg = p.page
    sel = source_cell("job:26.504")
    pg.keyboard.press("Shift")
    pg.focus(sel)
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert pg.inner_text("#pva-tip .tip-from") == (
        "Budgeted hours: 2,048 h, from Raken's budget (all cost codes added up).")
    assert pg.inner_text("#pva-tip .tip-tells") == (
        "A budget changed in Raken shows here after the next refresh.")
    assert pg.get_attribute(sel, "aria-describedby") == "pva-tip"
    pg.keyboard.press("Escape")
    pg.wait_for_selector("#pva-tip", state="hidden", timeout=3000)
    # Pressing the cell shows its source; it does not open the job's detail (the name does).
    pg.click(sel)
    pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
    assert pg.is_hidden("#pva-detail")
    assert p.errors == []


def test_an_admin_sets_the_hours_a_day_and_the_footer_words_the_new_number(open_as):
    p, fake = open_as(ADMIN)
    pg = p.page
    assert pg.is_visible("#pva-hours")
    assert pg.input_value("#pva-hours-n") == "8"
    pg.fill("#pva-hours-n", "10")
    pg.click("#pva-hours-save")
    pg.wait_for_function("document.getElementById('pva-hours-msg').textContent.indexOf('Saved')"
                         " === 0")
    assert fake.puts == [{"hours_per_workday": "10"}]
    assert pg.inner_text("#pva-hours-msg") == \
        "Saved. Booked hours and Projected total hours now count 10 hours a day."
    foot = pg.inner_text("#pva-foot")
    assert "Crew size × 10. Projected total hours" in foot and "× 8" not in foot
    assert pg.input_value("#pva-hours-n") == "10"
    assert p.errors == []


def test_a_refused_hours_a_day_says_the_servers_sentence_and_changes_nothing(open_as):
    p, fake = open_as(ADMIN)
    pg = p.page
    pg.fill("#pva-hours-n", "7.5")
    pg.press("#pva-hours-n", "Enter")
    pg.wait_for_function("document.getElementById('pva-hours-msg').textContent"
                         " === %s" % json.dumps(BAD_HOURS))
    assert fake.puts == [{"hours_per_workday": "7.5"}]
    assert "Crew size × 8." in pg.inner_text("#pva-foot")
    assert pg.input_value("#pva-hours-n") == "8", "the box shows the number in force again"
    assert pg.is_enabled("#pva-hours-save")


def test_someone_who_is_not_an_admin_never_sees_the_hours_a_day_box(open_as):
    p, fake = open_as(MEMBER)
    assert p.page.is_hidden("#pva-hours")
    assert fake.puts == []


def test_at_phone_width_the_hours_a_day_box_never_scrolls_the_page_sideways(open_as):
    p, _fake = open_as(ADMIN, PHONE)
    assert p.page.is_visible("#pva-hours")
    assert sideways(p.page) == 0


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["1280", "390"])
def test_the_count_tiles_are_short_and_never_stretch_to_the_figure_tiles(open_as, viewport):
    """Hanz, 2026-12-04: the summary strip's count tiles are small: they keep their own height
    (a number over a word, at most 56px) instead of stretching to the Last week / Budget tiles."""
    p, _fake = open_as(MEMBER, viewport, data=linked_data())
    pg = p.page
    pg.wait_for_selector("#pva-sum .sum-tile", timeout=15000)
    # CI's Linux falls back to DejaVu Sans, wider than Windows' font: a label that fits there fits.
    pg.add_style_tag(content='#main, #main * { font-family: "DejaVu Sans", Verdana, sans-serif !important; }')
    got = pg.evaluate("""() => ({
      tiles: [...document.querySelectorAll('#pva-sum .sum-tile')].map(t => t.getBoundingClientRect().height),
      pairs: [...document.querySelectorAll('#pva-sum .pd-pair')].map(t => t.getBoundingClientRect().height)})""")
    assert got["tiles"] and max(got["tiles"]) <= 56, got
    if got["pairs"]:
        assert max(got["tiles"]) < min(got["pairs"]), got
    assert sideways(pg) <= 1
    assert p.errors == []
