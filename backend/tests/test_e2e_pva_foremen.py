"""The Foremen tab on Project Analytics (#952, spec #946), in a real Chromium.

Served by the live app as test_e2e_pva_budget.py serves it: its FakeApi answers the Project
Analytics routes inside the test's browser context, here with a made-up "foremen" block as
backend/pva_foremen.py sends it (the server's rules are test_pva_foremen.py; the page's sums and
words under node are test_pva_foremen_js.py). What is checked is what a person sees.

What it proves:
  * the address "#foremen" opens the tab; Left/Right/Home/End move through all three tabs, the
    address following; an address naming no tab still opens Plan vs Actual;
  * the period dropdown opens on This year and offers This month and This quarter;
  * picking a period changes the Foremen, their totals, their order and the left-out counts to the
    jobs with a Deadline in it, and asks the server nothing;
  * Foremen are sorted by % under, highest first; each Foreman row shows its name, its jobs, its
    Hours under and % under, its jobs listed under it with every figure and its unit;
  * the left-out counts show by reason, "Budget still being read" on its own line;
  * a period with no job under budget says so plainly; Raken not read yet says so; the "as of" time
    reads as on Plan vs Actual;
  * at phone width nothing scrolls the page sideways.

PUBLIC REPO: every job and person below is made up.
"""
import copy

import pytest

from _bd_browser import DESKTOP, PHONE, Page, sideways
from test_e2e_pva_budget import DATA, MEMBER, PAGE, FakeApi, env  # noqa: F401
from test_e2e_pva_heading_help import calendar_handler


def job(number, foreman, deadline, budget, actual):
    under = round(budget - actual, 2)
    return {"key": "job:" + number, "job_number": number, "name": "Example Job " + number[-3:],
            "deadline": deadline, "foreman": foreman, "budget_hours": budget,
            "actual_hours": actual, "hours_under": under,
            "percent_under": round(under / budget * 100, 2)}


def left(number, deadline, reason):
    return {"key": "job:" + number, "job_number": number, "name": "Left Job " + number[-3:],
            "deadline": deadline, "reason": reason}


# Today is Wed Nov 18, 2026 (DATA["today"]): This month is November, This quarter Oct to Dec.
RAKEN = {"state": "connected", "message": None, "as_of": "2026-11-18T07:31:00-06:00",
         "read_from": "2026-01-05", "through": "2026-11-17", "stale": False}
FOREMEN = {
    "raken": RAKEN,
    "jobs": [
        job("26.801", "Pat", "2026-11-10", 100, 90),     # Nov: 10 h, 10%
        job("26.802", "Pat", "2026-08-14", 1000, 600),   # Aug: 400 h, 40%
        job("26.803", "Lee", "2026-10-05", 200, 150),    # Oct: 50 h, 25%
        job("26.804", "Lee", "2026-11-02", 50, 49.8),    # Nov: 0.2 h, 0.4%
        job("26.805", "Sam", "2026-02-20", 300, 180),    # Feb: 120 h, 40%
    ],
    "left_out": [
        left("26.901", "2026-11-05", "punch"),
        left("26.902", "2026-06-01", "budget_being_read"),
        left("26.903", "2026-11-12", "no_budget"),
        left("26.904", "2026-04-01", "no_budget"),
        left("26.905", "2026-10-20", "not_linked"),
    ],
}


def foremen_data(**block):
    d = copy.deepcopy(DATA)
    d["foremen"] = dict(copy.deepcopy(FOREMEN), **block)
    return d


class CountingApi(FakeApi):
    """The FakeApi, counting every request the page makes to the Project Analytics routes."""

    def __init__(self, data):
        super().__init__()
        self.data = data
        self.asked = 0

    def handle(self, route):
        self.asked += 1
        return super().handle(route)


@pytest.fixture
def open_tab(env):  # noqa: F811
    base, b = env
    opened = []

    def _open(hash_="#foremen", viewport=DESKTOP, data=None,
              ready='#pva-body tr[data-key="job:26.501"]'):
        p = Page(b, base, viewport, email=MEMBER)
        opened.append(p)
        fake = CountingApi(data or foremen_data())
        p.page.route("**/api/project-analytics**", fake.handle)
        p.page.route("**/api/project-calendar?**", calendar_handler)
        p.open_signed_in(PAGE + hash_)
        p.page.wait_for_selector(ready, state="attached", timeout=15000)
        return p, fake

    yield _open
    for p in opened:
        p.close()


def selected_tab(pg):
    return pg.get_attribute('[role="tab"][aria-selected="true"]', "id")


def visible_panels(pg):
    return pg.eval_on_selector_all('[role="tabpanel"]',
                                   "els => els.filter(e => !e.hidden).map(e => e.id)")


def foremen_rows(pg):
    """Each Foreman row as its cells' text: [name and jobs, Budget, Actual hours, Hours under,
    % under]."""
    return pg.eval_on_selector_all(
        "#fm-table tbody .fm-row",
        "rows => rows.map(r => [r.cells[0].innerText.replace(/\\s+/g, ' ').trim()]"
        ".concat(Array.from(r.cells).slice(2).map(c => c.innerText.trim())))")


def job_rows(pg, foreman):
    """The jobs under a Foreman's row, each as its cells' text."""
    return pg.evaluate(
        """(name) => {
          const body = Array.from(document.querySelectorAll('#fm-table tbody'))
            .find(b => b.querySelector('.fm-name').textContent === name);
          return Array.from(body.querySelectorAll('tr:not(.fm-row)')).map(r =>
            Array.from(r.cells).map(c => c.innerText.replace(/\\s+/g, ' ').trim()));
        }""", foreman)


def left_out(pg):
    return [t.strip() for t in pg.locator("#fm-out-list li").all_inner_texts()]


def pick(pg, period):
    pg.select_option("#fm-period", period)


def test_the_address_foremen_opens_the_tab_and_the_arrow_keys_move_through_all_three(open_tab):
    p, _fake = open_tab("#foremen")
    pg = p.page
    pg.wait_for_selector("#panel-foremen:not([hidden])")
    assert selected_tab(pg) == "tab-foremen" and visible_panels(pg) == ["panel-foremen"]
    pg.focus("#tab-foremen")
    pg.keyboard.press("ArrowRight")                      # wraps round to the first
    assert selected_tab(pg) == "tab-pva" and pg.evaluate("location.hash") == ""
    pg.keyboard.press("ArrowRight")
    assert selected_tab(pg) == "tab-schedule" and pg.evaluate("location.hash") == "#schedule"
    pg.keyboard.press("ArrowRight")
    assert selected_tab(pg) == "tab-foremen" and pg.evaluate("location.hash") == "#foremen"
    assert pg.evaluate("document.activeElement.id") == "tab-foremen"
    pg.keyboard.press("Home")
    assert selected_tab(pg) == "tab-pva"
    pg.keyboard.press("End")
    assert selected_tab(pg) == "tab-foremen"
    pg.keyboard.press("ArrowLeft")
    assert selected_tab(pg) == "tab-schedule"
    assert visible_panels(pg) == ["panel-schedule"]
    assert p.errors == []


def test_an_address_naming_no_tab_still_opens_plan_vs_actual(open_tab):
    p, _fake = open_tab("#nonsense")
    assert selected_tab(p.page) == "tab-pva" and visible_panels(p.page) == ["panel-pva"]
    assert p.errors == []


def test_the_dropdown_opens_on_this_year_and_offers_this_month_and_this_quarter(open_tab):
    p, _fake = open_tab()
    pg = p.page
    pg.wait_for_selector("#fm-main:not([hidden])")
    assert pg.input_value("#fm-period") == "year"
    assert [t.strip() for t in pg.locator("#fm-period option").all_inner_texts()] == [
        "This month", "This quarter", "This year"]
    assert p.errors == []


def test_this_year_shows_each_foreman_by_percent_under_with_their_jobs_and_units(open_tab):
    p, _fake = open_tab()
    pg = p.page
    pg.wait_for_selector("#fm-table tbody .fm-row")
    # Sam 120/300 = 40%; Pat 410/1,100 = 37% (never the 25% an average of 40% and 10% gives);
    # Lee 50.2/250 = 20%.
    assert foremen_rows(pg) == [
        ["Sam 1 job", "300 h", "180 h", "120 h", "40%"],
        ["Pat 2 jobs", "1,100 h", "690 h", "410 h", "37%"],
        ["Lee 2 jobs", "250 h", "200 h", "50 h", "20%"],
    ]
    assert job_rows(pg, "Pat") == [
        ["26.802 Example Job 802", "Fri, Aug 14, 2026", "1,000 h", "600 h", "400 h", "40%"],
        ["26.801 Example Job 801", "Tue, Nov 10, 2026", "100 h", "90 h", "10 h", "10%"],
    ]
    heads = [t.strip().lower() for t in pg.locator("#fm-table thead th").all_inner_texts()]
    assert heads == ["foreman and job", "deadline", "budget", "actual hours", "hours under",
                     "% under"]
    assert pg.inner_text("#fm-asof").startswith("Raken as of Nov 18")
    assert p.errors == []


def test_the_left_out_counts_show_by_reason_with_budget_still_being_read_on_its_own_line(open_tab):
    p, _fake = open_tab()
    pg = p.page
    pg.wait_for_selector("#fm-out-list li")
    assert left_out(pg) == ["Has a Punch: 1 job", "Not linked to Raken: 1 job",
                            "No found or confirmed Budget: 2 jobs",
                            "Budget still being read: 1 job"]
    assert p.errors == []


def test_picking_a_period_changes_foremen_totals_order_and_counts_with_no_server_call(open_tab):
    p, fake = open_tab()
    pg = p.page
    pg.wait_for_selector("#fm-table tbody .fm-row")
    asked = fake.asked
    pick(pg, "quarter")
    assert foremen_rows(pg) == [
        ["Lee 2 jobs", "250 h", "200 h", "50 h", "20%"],
        ["Pat 1 job", "100 h", "90 h", "10 h", "10%"],
    ]
    assert left_out(pg) == ["Has a Punch: 1 job", "Not linked to Raken: 1 job",
                            "No found or confirmed Budget: 1 job"]
    pick(pg, "month")
    # A small amount above zero reads "<1", never "0".
    assert foremen_rows(pg) == [
        ["Pat 1 job", "100 h", "90 h", "10 h", "10%"],
        ["Lee 1 job", "50 h", "50 h", "<1 h", "<1%"],
    ]
    assert job_rows(pg, "Lee") == [
        ["26.804 Example Job 804", "Mon, Nov 2, 2026", "50 h", "50 h", "<1 h", "<1%"]]
    assert left_out(pg) == ["Has a Punch: 1 job", "No found or confirmed Budget: 1 job"]
    pick(pg, "year")
    assert [r[0] for r in foremen_rows(pg)] == ["Sam 1 job", "Pat 2 jobs", "Lee 2 jobs"]
    assert fake.asked == asked, "picking a period asked the server again"
    assert p.errors == []


def test_a_period_with_no_job_under_budget_says_so_plainly(open_tab):
    data = foremen_data(jobs=[job("26.805", "Sam", "2026-02-20", 300, 180)], left_out=[])
    p, _fake = open_tab(data=data)
    pg = p.page
    pg.wait_for_selector("#fm-table tbody .fm-row")
    pick(pg, "month")
    pg.wait_for_selector("#fm-empty:not([hidden])")
    assert pg.inner_text("#fm-empty") == "No finished job came in under budget this month."
    assert pg.locator("#fm-table tbody").count() == 0
    assert pg.inner_text("#fm-out-empty") == "No job was left out this month."
    assert p.errors == []


def test_raken_not_read_yet_is_a_plain_message_not_an_empty_tab(open_tab):
    data = foremen_data(raken={"state": "not_refreshed", "message": None, "as_of": None,
                               "read_from": None, "through": None, "stale": False},
                        jobs=[], left_out=[])
    p, _fake = open_tab(data=data)
    pg = p.page
    pg.wait_for_selector("#fm-state:not([hidden]) b")
    assert pg.inner_text("#fm-state b") == "Raken has not been read yet"
    assert "7:30 AM Central" in pg.inner_text("#fm-state")
    assert pg.is_hidden("#fm-main")
    # The tab has no Refresh now: the "as of" line never tells anyone to press it.
    assert "Refresh now." not in pg.inner_text("#fm-asof")
    assert "on Plan vs Actual" in pg.inner_text("#fm-state")
    assert p.errors == []


def test_a_calendar_that_could_not_be_read_says_so_not_no_job_under_budget(open_tab):
    err = "Google Calendar didn't answer just now. It will try again in a few minutes."
    data = foremen_data(jobs=[], left_out=[])
    data.update(projects=[], error=err)
    p, _fake = open_tab(data=data, ready="#fm-state:not([hidden]) b")
    pg = p.page
    pg.wait_for_function(
        "() => document.querySelector('#fm-state b').textContent"
        " === \"Couldn't read the Treadwell Projects calendar\"", timeout=15000)
    assert err in pg.inner_text("#fm-state")
    assert pg.is_hidden("#fm-main")
    shown = pg.inner_text("#panel-foremen")
    assert "No finished job came in under budget" not in shown
    assert "No job was left out" not in shown
    assert p.errors == []


def test_figures_from_the_last_copy_of_the_calendar_say_so(open_tab):
    data = foremen_data()
    data.update(stale=True, fetched_at="2026-11-18T06:05:00-06:00")
    p, _fake = open_tab(data=data)
    pg = p.page
    pg.wait_for_selector("#fm-table tbody .fm-row")
    pg.wait_for_selector("#fm-alert:not([hidden])")
    assert pg.inner_text("#fm-alert").startswith("Showing the last copy from Nov 18")
    assert p.errors == []


def test_a_job_under_a_foreman_never_looks_clickable(open_tab):
    """The tab is figures only (spec #946 decision 13): no pointer and no hover wash on a job."""
    p, _fake = open_tab()
    pg = p.page
    pg.wait_for_selector("#fm-table tbody .fm-row")
    row = pg.locator("#fm-table tbody tr:not(.fm-row)").first
    cell = row.locator("td").first
    before = cell.evaluate("c => getComputedStyle(c).backgroundColor")
    row.hover()
    assert cell.evaluate("c => getComputedStyle(c).cursor") != "pointer"
    assert row.evaluate("r => getComputedStyle(r).cursor") != "pointer"
    assert cell.evaluate("c => getComputedStyle(c).backgroundColor") == before
    assert p.errors == []


def test_raken_that_cannot_be_read_shows_the_servers_sentence(open_tab):
    data = foremen_data(raken={"state": "unreachable",
                               "message": "Raken calls for today are used up.", "as_of": None,
                               "read_from": None, "through": None, "stale": False},
                        jobs=[], left_out=[])
    p, _fake = open_tab(data=data)
    pg = p.page
    pg.wait_for_selector("#fm-state:not([hidden]) b")
    assert pg.inner_text("#fm-state b") == "Raken can't be read just now"
    assert "Raken calls for today are used up." in pg.inner_text("#fm-state")
    assert p.errors == []


def test_at_phone_width_the_tab_never_scrolls_the_page_sideways(open_tab):
    p, _fake = open_tab(viewport=PHONE)
    pg = p.page
    pg.wait_for_selector("#fm-table tbody .fm-row")
    assert sideways(pg) <= 1
    assert p.errors == []
