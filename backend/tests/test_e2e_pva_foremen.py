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
  * at phone width nothing scrolls the page sideways;
  * the table shows only where it fits beside the sidebar, % under and the Hours under number in
    view without scrolling sideways; where it would not fit, the cards show instead;
  * with the cards, every column's label still opens from a help line above them;
  * the "No found or confirmed Budget" count opens a list of those jobs (Job number, name, Deadline,
    why); an admin says Yes to a suggestion or picks an estimate there, through Plan vs Actual's own
    confirm (the budget-link POST), and the job leaves the list and shows under its Foreman;
    everyone else reads the list with no buttons (#953).

PUBLIC REPO: every job and person below is made up.
"""
import copy
import json
import urllib.parse

import pytest

from _bd_browser import DESKTOP, PHONE, Page, sideways
from test_e2e_pva_budget import ADMIN, DATA, MEMBER, PAGE, FakeApi, env  # noqa: F401
from test_e2e_pva_heading_help import calendar_handler


def job(number, foreman, deadline, budget, actual):
    under = round(budget - actual, 2)
    return {"key": "job:" + number, "job_number": number, "name": "Example Job " + number[-3:],
            "deadline": deadline, "foreman": foreman, "budget_hours": budget,
            "actual_hours": actual, "hours_under": under,
            "percent_under": round(under / budget * 100, 2)}


def left(number, deadline, reason, **extra):
    return dict({"key": "job:" + number, "job_number": number, "name": "Left Job " + number[-3:],
                 "deadline": deadline, "reason": reason}, **extra)


# The Foremen tab still has the estimate picker (its rework is ticket #1166), so its routes are
# faked here: Plan vs Actual no longer calls them.
ANNEX = {"id": "d-9", "name": "Example Depot Annex", "job_number": "", "man_hours": 90}
OPTIONS = [dict(ANNEX, score=0.82),
           {"id": "d-7", "name": "Example Depot Old", "job_number": "25.410", "man_hours": 75,
            "score": 0.7},
           {"id": "d-8", "name": "Sample Shop", "job_number": "", "man_hours": 30, "score": 0.2}]


# A job left out for no Budget carries its budget as Plan vs Actual's row does (#953).
SUGGESTED = {"state": "suggested", "how": None, "budgeted_hours": None, "estimates": [],
             "suggestion": dict(ANNEX, score=0.82), "reason": None, "key": "job:26.903"}
NO_ESTIMATE = {"state": "none", "how": None, "budgeted_hours": None, "estimates": [],
               "suggestion": None, "reason": "no_estimate", "key": "job:26.904"}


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
        left("26.903", "2026-11-12", "no_budget", budget=SUGGESTED, work_type="Epoxy"),
        left("26.904", "2026-04-01", "no_budget", budget=NO_ESTIMATE, work_type="Polish"),
        left("26.905", "2026-10-20", "not_linked"),
    ],
}


def foremen_data(**block):
    d = copy.deepcopy(DATA)
    d["foremen"] = dict(copy.deepcopy(FOREMEN), **block)
    return d


class CountingApi(FakeApi):
    """The FakeApi plus the Foremen tab's picker routes, counting every request the page makes to
    the Project Analytics routes."""

    def __init__(self, data):
        super().__init__()
        self.data = data
        self.asked = 0
        self.searches = []          # the (name, q) of every picker search
        self.work_types = []        # the work_type of every picker search
        self.options = OPTIONS
        self.posts = []             # the body of every budget-link POST
        self.refuse = None          # a sentence: answer every budget-link POST 503 with it

    def handle(self, route):
        self.asked += 1
        req = route.request
        url = urllib.parse.urlsplit(req.url)
        if url.path == "/api/project-analytics/estimates":
            qs = dict(urllib.parse.parse_qsl(url.query, keep_blank_values=True))
            self.searches.append((qs.get("name"), qs.get("q")))
            self.work_types.append(qs.get("work_type"))
            words = (qs.get("q") or "").strip().lower()
            got = [e for e in self.options if not words or words in e["name"].lower()
                   or words in e["job_number"].lower()]
            return route.fulfill(status=200, content_type="application/json",
                                 body=json.dumps({"ok": True, "estimates": got,
                                                  "pending": False}))
        if url.path == "/api/project-analytics/budget-link" and req.method == "POST":
            body = json.loads(req.post_data or "{}")
            self.posts.append(body)
            if self.refuse:
                return route.fulfill(status=503, content_type="application/json",
                                     body=json.dumps({"detail": self.refuse}))
            # The server's answer to a confirm: the job, once it has a Budget, leaves the jobs left
            # out and, under budget, shows under its Foreman (pva_foremen.figures).
            chosen = next((e for e in self.options if e["id"] == body.get("draft_id")), None)
            f = self.data["foremen"]
            gone = next((x for x in f["left_out"] if x["key"] == body.get("key")), None)
            if chosen and gone:
                f["left_out"].remove(gone)
                f["jobs"].append(dict(job(gone["job_number"], "Kim", gone["deadline"],
                                          chosen["man_hours"], ACTUAL[gone["key"]]),
                                      name=gone["name"]))
            return route.fulfill(status=200, content_type="application/json",
                                 body=json.dumps(self.data))
        return super().handle(route)


# The Actual hours of each job left out for no Budget, once confirmed.
ACTUAL = {"job:26.903": 60, "job:26.904": 50}


@pytest.fixture
def open_tab(env):  # noqa: F811
    base, b = env
    opened = []

    def _open(hash_="#foremen", viewport=DESKTOP, data=None,
              ready='#pva-body tr[data-key="job:26.501"]', email=MEMBER):
        p = Page(b, base, viewport, email=email)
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
    """Each Foreman row as its cells' text: [name and jobs (or, with one job, name and that
    job), Budget, Actual hours, Hours under, % under]."""
    return pg.eval_on_selector_all(
        "#fm-table tbody .fm-row",
        "rows => rows.map(r => [r.cells[0].innerText.replace(/\\s+/g, ' ').trim()]"
        ".concat(Array.from(r.cells).slice(2).map(c => c.innerText.trim())))")


def job_rows(pg, foreman):
    """A Foreman's jobs, each as its cells' text: the rows under their total row, or, with one
    job, their one row (its first cell the job alone, without the Foreman's name)."""
    return pg.evaluate(
        """(name) => {
          const body = Array.from(document.querySelectorAll('#fm-table tbody'))
            .find(b => b.querySelector('.fm-name').textContent === name);
          return Array.from(body.querySelectorAll('tr.fm-job-row, tr.fm-solo')).map(r =>
            Array.from(r.cells).map((c, i) => {
              const t = (i === 0 && c.querySelector('.fm-jobline')) || c;
              return t.innerText.replace(/\\s+/g, ' ').trim();
            }));
        }""", foreman)


def group(pg, foreman):
    """A Foreman's <tbody>: each row's class and the width of its bar's fill as a share of its
    track (0 with no fill), and its track's height."""
    return pg.evaluate(
        """(name) => {
          const body = Array.from(document.querySelectorAll('#fm-table tbody'))
            .find(b => b.querySelector('.fm-name').textContent === name);
          return Array.from(body.rows).map(r => {
            const track = r.querySelector('.fm-track');
            const fill = track.querySelector('.fm-fill');
            const tw = track.getBoundingClientRect().width;
            return {cls: r.className,
                    fill: fill ? Math.round(fill.getBoundingClientRect().width / tw * 100) : 0,
                    height: track.getBoundingClientRect().height,
                    hidden: track.getAttribute('aria-hidden')};
          });
        }""", foreman)


def cards(pg):
    """The phone's cards, each as its lines of text."""
    return pg.eval_on_selector_all(
        "#fm-cards > li",
        "els => els.map(e => e.innerText.split('\\n').map(t => t.trim()).filter(Boolean))")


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
        ["Sam 26.805 Example Job 805", "300 h", "180 h", "120 h", "40%"],
        ["Pat 2 jobs", "1,100 h", "690 h", "410 h", "37%"],
        ["Lee 2 jobs", "250 h", "200 h", "50 h", "20%"],
    ]
    assert job_rows(pg, "Sam") == [
        ["26.805 Example Job 805", "Fri, Feb 20, 2026", "300 h", "180 h", "120 h", "40%"]]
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
        ["Pat 26.801 Example Job 801", "100 h", "90 h", "10 h", "10%"],
    ]
    assert left_out(pg) == ["Has a Punch: 1 job", "Not linked to Raken: 1 job",
                            "No found or confirmed Budget: 1 job"]
    pick(pg, "month")
    # A small amount above zero reads "<1", never "0".
    assert foremen_rows(pg) == [
        ["Pat 26.801 Example Job 801", "100 h", "90 h", "10 h", "10%"],
        ["Lee 26.804 Example Job 804", "50 h", "50 h", "<1 h", "<1%"],
    ]
    assert job_rows(pg, "Lee") == [
        ["26.804 Example Job 804", "Mon, Nov 2, 2026", "50 h", "50 h", "<1 h", "<1%"]]
    assert left_out(pg) == ["Has a Punch: 1 job", "No found or confirmed Budget: 1 job"]
    pick(pg, "year")
    assert [r[0] for r in foremen_rows(pg)] == ["Sam 26.805 Example Job 805", "Pat 2 jobs",
                                                "Lee 2 jobs"]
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
    # A job under its Foreman's total row, and a one-job Foreman's one row.
    for sel in ("#fm-table tbody tr.fm-job-row", "#fm-table tbody tr.fm-solo"):
        row = pg.locator(sel).first
        cell = row.locator("td").first
        before = cell.evaluate("c => getComputedStyle(c).backgroundColor")
        row.hover()
        assert cell.evaluate("c => getComputedStyle(c).cursor") != "pointer"
        assert row.evaluate("r => getComputedStyle(r).cursor") != "pointer"
        assert cell.evaluate("c => getComputedStyle(c).backgroundColor") == before, sel
    assert p.errors == []


# ── option A (Hanz, 2026-12-16): Hours under as a bar, one row for a one-job Foreman ──────────
def test_a_one_job_foreman_is_one_row_and_a_two_job_foreman_a_total_row_and_a_row_per_job(open_tab):
    p, _fake = open_tab()
    pg = p.page
    pg.wait_for_selector("#fm-table tbody .fm-row")
    assert [r["cls"] for r in group(pg, "Sam")] == ["fm-row fm-solo"]
    assert [r["cls"] for r in group(pg, "Pat")] == ["fm-row fm-sum", "fm-job-row", "fm-job-row"]
    sam = pg.locator("#fm-table tbody tr.fm-solo").first
    assert sam.locator("th .fm-name").inner_text() == "Sam"
    assert "1 job" not in sam.inner_text(), "one job needs no count"
    pat = pg.locator("#fm-table tbody tr.fm-sum").first
    assert pat.locator("th").inner_text().split("\n") == ["Pat", "2 jobs"]
    assert pat.locator("td").first.inner_text().strip() == "", "the total row has no Deadline"
    # Bold Budget and Actual hours mark a total row. A one-job row has them in regular weight,
    # with only its % under (and the green Hours under number) bold.
    weights = """r => Array.from(r.cells).slice(2).map(c =>
        parseInt(getComputedStyle(c.querySelector('b') || c).fontWeight, 10))"""
    sam_w = sam.evaluate(weights)          # Budget, Actual hours, Hours under, % under
    pat_w = pat.evaluate(weights)
    assert sam_w[0] < 600 and sam_w[1] < 600, sam_w
    assert sam_w[2] >= 700 and sam_w[3] >= 600, sam_w
    assert pat_w[0] >= 600 and pat_w[1] >= 600 and pat_w[3] >= 600, pat_w
    assert p.errors == []


def test_hours_under_is_a_bar_of_the_budget_filled_with_the_actual_hours_and_a_key_says_so(
        open_tab):
    p, _fake = open_tab()
    pg = p.page
    pg.wait_for_selector("#fm-table tbody .fm-row")
    # The fill is Actual hours over Budget: Sam 180 of 300, Pat 690 of 1,100, his jobs 600 of
    # 1,000 and 90 of 100.
    sam, = group(pg, "Sam")
    pat = group(pg, "Pat")
    assert sam["fill"] == 60 and [r["fill"] for r in pat] == [63, 60, 90]
    # The bar says nothing a screen reader would read twice: the figures are the cells' text.
    assert {r["hidden"] for r in pat + [sam]} == {"true"}
    assert pg.locator("#fm-table .fm-track").evaluate_all(
        "els => els.every(e => e.innerText.trim() === '')")
    # The jobs under a total row have a thinner bar than it.
    assert pat[1]["height"] < pat[0]["height"] and pat[1]["height"] == pat[2]["height"]
    # The number at the end of the bar is the Hours under, in green and bold.
    n = pg.locator("#fm-table tr.fm-solo .fm-hu-n").first
    assert n.inner_text() == "120 h"
    assert n.evaluate("e => getComputedStyle(e).color") == "rgb(11, 95, 39)"     # --ok-dark
    assert int(n.evaluate("e => getComputedStyle(e).fontWeight")) >= 700
    # The key above the table, in words.
    assert pg.is_visible("#fm-key")
    assert [t.strip() for t in pg.locator("#fm-key li").all_inner_texts()] == [
        "Actual hours", "Hours under", "The whole bar is the Budget"]
    assert pg.locator("#fm-key [aria-hidden='true']").count() == 2
    assert p.errors == []


def test_no_foreman_in_the_period_hides_the_key_with_the_table(open_tab):
    data = foremen_data(jobs=[job("26.805", "Sam", "2026-02-20", 300, 180)], left_out=[])
    p, _fake = open_tab(data=data)
    pg = p.page
    pg.wait_for_selector("#fm-key:not([hidden])")
    pick(pg, "month")
    pg.wait_for_selector("#fm-empty:not([hidden])")
    assert pg.is_hidden("#fm-key") and pg.is_hidden("#fm-cards")
    assert p.errors == []


def test_at_phone_width_each_foreman_is_a_card_with_its_bar_and_figures(open_tab):
    p, _fake = open_tab(viewport=PHONE)
    pg = p.page
    pg.wait_for_selector("#fm-cards > li")
    assert pg.is_hidden("#fm-table"), "the table gives way to the cards"
    assert pg.is_visible("#fm-key")
    got = cards(pg)
    assert [c[0] for c in got] == ["Sam", "Pat", "Lee"], "the same order as the table"
    assert got[0] == ["Sam", "40% under", "26.805 Example Job 805", "Deadline Fri, Feb 20, 2026",
                      "120 h under", "Budget", "300 h", "Actual hours", "180 h"]
    assert got[1][:7] == ["Pat", "37% under", "2 jobs", "410 h under", "Budget", "1,100 h",
                          "Actual hours"]
    assert "26.802 Example Job 802" in got[1] and "26.801 Example Job 801" in got[1]
    assert "Deadline Fri, Aug 14, 2026" in got[1]
    tracks = pg.locator("#fm-cards .fm-track")
    assert tracks.count() == 1 + 3 + 3                  # Sam; Pat and his two; Lee and his two
    assert tracks.evaluate_all("els => els.every(e => e.getAttribute('aria-hidden') === 'true')")
    fill = pg.evaluate("""() => { const t = document.querySelector('#fm-cards .fm-track');
        return Math.round(t.querySelector('.fm-fill').getBoundingClientRect().width
                          / t.getBoundingClientRect().width * 100); }""")
    assert fill == 60
    assert sideways(pg) <= 1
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
    pg.wait_for_selector("#fm-cards > li")
    assert sideways(pg) <= 1
    assert p.errors == []


# What the Foremen tab shows at a width: the table or the cards, the sidebar's state, and, with
# the table, how far past its scroll box's right edge its % under cell and Hours under number end.
FIT = """() => {
  const vis = (e) => !!e && e.getClientRects().length > 0;
  const box = document.querySelector('#fm-main .pva-scroll');
  const t = document.querySelector('#fm-table');
  const out = {table: vis(t) && vis(box), cards: vis(document.querySelector('#fm-cards > li')),
               sidebar: document.documentElement.classList.contains('tw-nav-open')};
  if (out.table) {
    const right = box.getBoundingClientRect().right;
    const past = (sel) => Math.max(...Array.from(t.querySelectorAll(sel))
      .map((e) => Math.round(e.getBoundingClientRect().right - right)));
    out.pct = past('tbody tr > :last-child');
    out.hu = past('tbody .fm-hu-n');
    out.scrolls = box.scrollWidth - box.clientWidth;
  }
  return out;
}"""


@pytest.mark.parametrize("width", [721, 800, 900, 1024, 1146, 1280])
def test_the_table_shows_only_where_it_fits_and_the_cards_show_where_it_would_not(open_tab, width):
    """At laptop and tablet widths the sidebar (open from 768px) takes room from the table. The
    table shows only where % under, the column the list is sorted by, and the Hours under number
    are in view without scrolling sideways; anywhere narrower the cards show instead."""
    p, _fake = open_tab(viewport={"width": width, "height": 900})
    pg = p.page
    pg.wait_for_selector("#fm-main:not([hidden])")
    got = pg.evaluate(FIT)
    assert got["sidebar"] == (width >= 768), got
    assert got["table"] != got["cards"], got
    if got["table"]:
        assert got["pct"] <= 0 and got["hu"] <= 0 and got["scrolls"] <= 1, got
    if width >= 1024:
        assert got["table"], "a laptop with the sidebar open still gets the table: %r" % got
    assert sideways(pg) <= 1
    assert p.errors == []


def test_with_the_cards_every_columns_label_still_opens(open_tab):
    """The table's headings are its labels. With the cards in its place they show as a help line
    above the cards, the same words and keys in the same order, and open the same box by
    keyboard focus, as the headings do."""
    p, _fake = open_tab(viewport=PHONE)
    pg = p.page
    pg.wait_for_selector("#fm-cards > li")
    assert pg.is_visible("#fm-card-help")
    heads = pg.eval_on_selector_all("#fm-table thead [data-help]",
                                    "els => els.map(e => [e.dataset.help, e.innerText.trim()])")
    helps = pg.eval_on_selector_all("#fm-card-help .tip[data-help]",
                                    "els => els.map(e => [e.dataset.help, e.innerText.trim()])")
    assert helps == heads and len(helps) == 6
    for key, _label in helps:
        sel = '#fm-card-help [data-help="%s"]' % key
        pg.keyboard.press("Shift")         # a key first: the keyboard is in use
        pg.focus(sel)
        pg.wait_for_selector("#pva-tip", state="visible", timeout=3000)
        want = pg.evaluate("(k) => window.TWProjCal.headingHelp(k, null)", key)
        assert pg.inner_text("#pva-tip .tip-from") == want["from"]
        assert pg.inner_text("#pva-tip .tip-tells") == want["tells"]
        assert pg.get_attribute(sel, "aria-describedby") == "pva-tip"
        pg.keyboard.press("Escape")
        pg.wait_for_selector("#pva-tip", state="hidden", timeout=3000)
    assert sideways(pg) <= 1
    assert p.errors == []


def test_with_the_table_the_cards_help_line_is_hidden(open_tab):
    p, _fake = open_tab()
    pg = p.page
    pg.wait_for_selector("#fm-table tbody .fm-row")
    assert pg.is_hidden("#fm-card-help"), "the table's own headings carry the labels"
    assert p.errors == []


# ── fixing a missing Budget from the Foremen tab (#953) ──────────────────────
NO_BUDGET = '#fm-out-list [data-fm-open="no_budget"]'


def open_no_budget(pg):
    pg.wait_for_selector(NO_BUDGET)
    pg.click(NO_BUDGET)
    pg.wait_for_selector("#fm-nb:not([hidden]) .fm-nb-job")


def no_budget_jobs(pg):
    """Each job on the no-Budget list as [Job number and name, Deadline, why]."""
    return pg.eval_on_selector_all(
        "#fm-nb-list .fm-nb-job",
        "els => els.map(e => ["
        " e.querySelector('.fm-nb-head').innerText.replace(/\\s+/g, ' ').trim(),"
        " e.querySelector('.dd').innerText.trim(),"
        " e.querySelector('.fm-nb-why').innerText.trim()])")


def buttons(pg, key):
    return [t.strip() for t in pg.locator(
        '#fm-nb-list .fm-nb-job[data-key="%s"] [data-fm-act]' % key).all_inner_texts()]


def test_the_no_budget_count_opens_a_list_of_its_jobs_with_why(open_tab):
    p, _fake = open_tab()
    pg = p.page
    pg.wait_for_selector(NO_BUDGET)
    assert pg.is_hidden("#fm-nb")
    assert pg.get_attribute(NO_BUDGET, "aria-expanded") == "false"
    open_no_budget(pg)
    assert pg.get_attribute(NO_BUDGET, "aria-expanded") == "true"
    assert no_budget_jobs(pg) == [
        ["26.903 Left Job 903", "Thu, Nov 12, 2026", ""],     # no suggestion from Raken (#1165)
        ["26.904 Left Job 904", "Wed, Apr 1, 2026", "No budget in Raken"],
    ]
    # Someone who is not an admin reads the suggestion and gets no button.
    assert pg.locator("#fm-nb [data-fm-act], #fm-nb [data-fm-use]").count() == 0
    job = '#fm-nb-list .fm-nb-job[data-key="job:26.903"]'
    assert "An estimate waits for an admin to confirm it." in pg.inner_text(job)
    assert "Example Depot Annex" in pg.inner_text(job)
    pick(pg, "month")
    assert [r[0] for r in no_budget_jobs(pg)] == ["26.903 Left Job 903"], "the period picked"
    pg.click(NO_BUDGET)
    assert pg.is_hidden("#fm-nb")
    assert p.errors == []


def test_an_admin_says_yes_to_a_suggestion_and_the_job_shows_under_its_foreman(open_tab):
    p, fake = open_tab(email=ADMIN)
    pg = p.page
    open_no_budget(pg)
    assert buttons(pg, "job:26.903") == ["Yes", "Pick another"]
    assert buttons(pg, "job:26.904") == ["Pick one"]
    pg.click('#fm-nb-list [data-fm-act="confirm"][data-fm-key="job:26.903"]')
    pg.wait_for_function("() => !document.querySelector("
                         "'#fm-nb-list .fm-nb-job[data-key=\"job:26.903\"]')")
    assert fake.posts == [{"key": "job:26.903", "draft_id": "d-9"}]
    assert "Saved." in pg.inner_text("#fm-nb-msg")
    assert "No found or confirmed Budget: 1 job" in left_out(pg)
    assert job_rows(pg, "Kim") == [
        ["26.903 Left Job 903", "Thu, Nov 12, 2026", "90 h", "60 h", "30 h", "33%"]]
    assert p.errors == []


def test_an_admin_picks_an_estimate_for_a_job_with_none(open_tab):
    p, fake = open_tab(email=ADMIN)
    pg = p.page
    open_no_budget(pg)
    pg.click('#fm-nb-list [data-fm-act="pick"][data-fm-key="job:26.904"]')
    pg.wait_for_selector("#fm-pick:not([hidden]) #fm-pick-options [data-fm-use]")
    assert pg.evaluate("document.activeElement.id") == "fm-pick-q"
    assert "Left Job 904" in pg.inner_text("#fm-pick-title")
    assert fake.searches[0] == ("Left Job 904", "")
    assert fake.work_types[0] == "Polish", "a Dropbox workbook is read on the job's Work type"
    pg.fill("#fm-pick-q", "old")
    pg.wait_for_function("() => document.querySelectorAll('#fm-pick-options [data-fm-use]')"
                         ".length === 1")
    pg.click('#fm-pick-options [data-fm-use="d-7"]')
    pg.wait_for_selector("#fm-pick", state="hidden")
    assert fake.posts == [{"key": "job:26.904", "draft_id": "d-7"}]
    assert [r[0] for r in no_budget_jobs(pg)] == ["26.903 Left Job 903"]
    assert job_rows(pg, "Kim") == [
        ["26.904 Left Job 904", "Wed, Apr 1, 2026", "75 h", "50 h", "25 h", "33%"]]
    assert p.errors == []


def test_a_refused_save_shows_the_servers_sentence_and_the_job_stays(open_tab):
    p, fake = open_tab(email=ADMIN)
    pg = p.page
    fake.refuse = "The estimate could not be saved just now. Try again in a minute."
    open_no_budget(pg)
    pg.click('#fm-nb-list [data-fm-act="confirm"][data-fm-key="job:26.903"]')
    pg.wait_for_function("() => document.getElementById('fm-nb-msg').textContent"
                         ".indexOf('could not') >= 0")
    assert pg.inner_text("#fm-nb-msg") == fake.refuse
    assert buttons(pg, "job:26.903") == ["Yes", "Pick another"], "and they work again"
    assert "No found or confirmed Budget: 2 jobs" in left_out(pg)
    assert p.errors == []


def test_the_last_word_under_the_list_goes_when_the_list_closes_or_the_period_changes(open_tab):
    """#953 review: a refused save's sentence (or "Saved.") never lingers under the left-out counts
    once the admin has moved on."""
    p, fake = open_tab(email=ADMIN)
    pg = p.page
    fake.refuse = "The estimate could not be saved just now. Try again in a minute."
    confirm = '#fm-nb-list [data-fm-act="confirm"][data-fm-key="job:26.903"]'
    open_no_budget(pg)
    pg.click(confirm)
    pg.wait_for_function("() => document.getElementById('fm-nb-msg').textContent"
                         ".indexOf('could not') >= 0")   # "Saving…" shows first
    assert pg.inner_text("#fm-nb-msg") == fake.refuse
    pick(pg, "quarter")
    assert pg.is_hidden("#fm-nb-msg"), "a new period"
    pg.click(confirm)                                    # still on the list for This quarter
    pg.wait_for_function("() => document.getElementById('fm-nb-msg').textContent"
                         ".indexOf('could not') >= 0")   # "Saving…" shows first
    pg.click(NO_BUDGET)
    assert pg.is_hidden("#fm-nb") and pg.is_hidden("#fm-nb-msg"), "the list closed"
    assert p.errors == []


def test_saved_goes_at_the_next_read_of_the_figures_and_the_job_stays_off_the_list(open_tab):
    p, fake = open_tab(email=ADMIN)
    pg = p.page
    open_no_budget(pg)
    pg.click('#fm-nb-list [data-fm-act="confirm"][data-fm-key="job:26.903"]')
    pg.wait_for_function("() => document.getElementById('fm-nb-msg').textContent"
                         ".indexOf('Saved.') === 0")
    asked = fake.asked
    # The page reads the figures again (its five-minute poll, or coming back to the tab).
    pg.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    pg.wait_for_selector("#fm-nb-msg", state="hidden")
    assert fake.asked > asked
    assert [r[0] for r in no_budget_jobs(pg)] == ["26.904 Left Job 904"]
    assert p.errors == []


def test_a_list_the_period_left_empty_is_closed_when_its_jobs_come_back(open_tab):
    """#953 review: the list is opened only by pressing its count, never by a period change."""
    data = foremen_data(left_out=[left("26.904", "2026-04-01", "no_budget", budget=NO_ESTIMATE,
                                       work_type="Polish")])
    p, _fake = open_tab(data=data)
    pg = p.page
    open_no_budget(pg)                                   # This year: 26.904, Deadline in April
    pick(pg, "month")                                    # November has no job with no Budget
    assert pg.locator(NO_BUDGET).count() == 0 and pg.is_hidden("#fm-nb")
    pick(pg, "year")
    pg.wait_for_selector(NO_BUDGET)
    assert pg.get_attribute(NO_BUDGET, "aria-expanded") == "false"
    assert pg.is_hidden("#fm-nb")
    assert p.errors == []


def test_at_phone_width_the_open_list_and_picker_never_scroll_the_page_sideways(open_tab):
    p, _fake = open_tab(viewport=PHONE, email=ADMIN)
    pg = p.page
    open_no_budget(pg)
    pg.click('#fm-nb-list [data-fm-act="pick"][data-fm-key="job:26.903"]')
    pg.wait_for_selector("#fm-pick:not([hidden]) #fm-pick-options [data-fm-use]")
    assert sideways(pg) <= 1
    assert p.errors == []
