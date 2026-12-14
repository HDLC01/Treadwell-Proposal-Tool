"""Budgeted hours from estimates (#877) on the Project Analytics page, in a real Chromium.

The page (project-calendar.html, js/plan-vs-actual.js, js/project-calendar-core.js) is served by the
live app (tests/_bd_browser.py: sign-in faked only inside the test process). That harness is the
repo's one live-server-plus-Chromium harness, and it starts the app on a fresh BD test database
because the app it serves is the whole app (the BD routes included); this test only borrows it to
serve the page, so it needs BD_TEST_DATABASE_URL like every other browser test in CI's group. The Project Analytics
routes are answered INSIDE THE TEST'S BROWSER CONTEXT with made-up rows, so what is checked is the
page: what it shows and what it sends. The server's side of the same routes is test_pva_budget.py.

What it proves:
  * nothing is written under Projected total hours but Over/under and the budget bar (Hanz,
    2026-12-05: "One budget bar, labeled"); the cell itself shows where the budget came from on
    hover (the estimate and how it was found, a suggestion waiting, Dropbox still being read, no
    estimate, no man-hours, not read), so no file name, note or Change sits in the list;
  * in a job's detail an admin sees where the budget came from and can say Yes to a suggestion,
    which POSTs that estimate for that job, or pick another from a searchable list;
  * a Change on a budget found by name opens the same picker, from the job's detail (the list
    offers none);
  * a Change on a budget adding up several estimates warns first, and a confirmed choice can be
    taken back ("Use the automatic match", a DELETE for that job);
  * someone who is not an admin reads the same lines and gets no buttons;
  * at phone width the open picker never scrolls the page sideways;
  * a linked job's Projected total hours (#878, worked out on the server) show against its
    Budgeted hours with Over/under, and an Over budget job is counted and filtered as one;
  * an admin sets the hours a day under the list (a PUT of what they typed), and the footer then
    words Budgeted hours and Projected total hours with the new number; a refusal shows the server's
    sentence; nobody else sees the box.
  * a budget read from a Dropbox estimate workbook (#879) names the workbook's file in the cell's
    hover and in the detail, and a skipped workbook's plain sentence; a Dropbox
    workbook in the picker shows its file name, and the picker asks for the job's Work type (the
    sheet the workbook is read on); long file names never scroll a phone sideways;
  * one budget bar per job with Budgeted hours, under Projected total hours, none under Actual
    hours: the budget is the track, Actual hours the fill (red past the budget line), a mark where
    the projection ends, and "465 of 808 h budget used · 58%" under it, at 1280 and at 390;
  * a search for a Dropbox folder not read yet shows it once it is read, without retyping: while
    the server says reads are pending the page asks again a few times, and stops when the picker
    closes or after its last try;
  * after a restart (#954), a job whose budget is still being read from Dropbox says "Reading
    budget from Dropbox…" where its budget bar would be, is never On plan, and the Budget tile and
    the counts say the budgets are still being read; the page asks the list GET again every few
    seconds (never "Refresh now") and stops once no budget is being read, the bar and the tile
    then showing with no reload.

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


def job(key, number, name, budget):
    return {"key": key, "job_number": number, "name": name, "is_punch": False, "label": None,
            "work_type": "Epoxy", "color": None, "foreman": "Lee", "start": "2026-11-16",
            "deadline": "2026-11-20", "timing": "running", "workdays_left": 3,
            "workdays_so_far": 2, "crew_size": 4, "planned_hours": 64, "crew_size_missing": False,
            "prevailing_wage": False, "night_work": False, "project": None, "mobilizations": [],
            "punches": [], "day_by_day": [], "raken": {"state": "not_connected"},
            "statuses": [], "budget": dict(budget, key=key)}


CLINIC_ESTS = [{"id": "d-1", "name": "Example Clinic Base", "job_number": "26.501", "man_hours": 1000},
               {"id": "d-2", "name": "Example Clinic Alternate", "job_number": "26.501",
                "man_hours": 200}]
ANNEX = {"id": "d-9", "name": "Example Depot Annex", "job_number": "", "man_hours": 90}
OPTIONS = [dict(ANNEX, score=0.82),
           {"id": "d-7", "name": "Example Depot Old", "job_number": "25.410", "man_hours": 75,
            "score": 0.7},
           {"id": "d-8", "name": "Sample Shop", "job_number": "", "man_hours": 30, "score": 0.2}]
DROPBOX_OPTION = {"id": "dropbox:id:yard", "name": "Sample Yard", "job_number": "", "man_hours": 96,
                  "source": "dropbox", "file": "$ estimate sheet - Sample Yard.xlsx", "score": 0.4}
PROJECTS = [
    job("job:26.501", "26.501", "Example Clinic",
        {"state": "found", "how": "job_number", "budgeted_hours": 1200, "estimates": CLINIC_ESTS,
         "suggestion": None, "reason": None}),
    job("job:26.502", "26.502", "Example Depot",
        {"state": "suggested", "how": None, "budgeted_hours": None, "estimates": [],
         "suggestion": dict(ANNEX, score=0.82), "reason": None}),
    job("job:26.503", "26.503", "Example Hall",
        {"state": "none", "how": None, "budgeted_hours": None, "estimates": [],
         "suggestion": None, "reason": "no_estimate"}),
    job("job:26.504", "26.504", "Example Gym",
        {"state": "found", "how": "name", "budgeted_hours": 64,
         "estimates": [{"id": "d-4", "name": "Example Gym, LLC", "job_number": "",
                        "man_hours": 64}], "suggestion": None, "reason": None}),
    job("job:26.505", "26.505", "Example Lofts",
        {"state": "found", "how": "name", "budgeted_hours": 412,
         "estimates": [{"id": "dropbox:id:lofts", "name": "Example Lofts", "job_number": "",
                        "man_hours": 412, "source": "dropbox",
                        "file": "$ estimate sheet - Example Lofts Building Two REV 3.xlsx",
                        "sheet": "Epoxy (Final)"}],
         "suggestion": None, "reason": None}),
    job("job:26.506", "26.506", "Example Annex",
        {"state": "none", "how": None, "budgeted_hours": None,
         "estimates": [{"id": "dropbox:id:annex", "name": "Example Annex", "job_number": "",
                        "man_hours": None, "source": "dropbox",
                        "file": "$ estimate sheet - Example Annex.xlsx"}],
         "suggestion": None, "reason": "no_man_hours",
         "skipped": "\u201c$ estimate sheet - Example Annex.xlsx\u201d was skipped: the Man Hour"
                    " Budget on its Epoxy sheet is not a number."}),
]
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
        self.searches = []          # the (name, q) of every picker search
        self.work_types = []        # the work_type of every picker search
        self.options = OPTIONS      # what the picker offers
        self.posts = []             # the body of every budget-link POST
        self.deletes = []           # the key of every budget-link DELETE
        self.refuse = None          # a sentence: answer every budget-link POST 503 with it
        self.puts = []              # the body of every settings PUT (the hours a day, #878)
        self.pending = 0            # this many picker answers say Dropbox is still being read,
                                    # and leave its workbooks out
        self.gets = 0               # how many times the list GET was asked (#954)
        self.refreshes = 0          # every "Refresh now" POST: the one route that reads Raken

    def handle(self, route):
        req = route.request
        url = urllib.parse.urlsplit(req.url)
        qs = dict(urllib.parse.parse_qsl(url.query, keep_blank_values=True))
        if url.path == "/api/project-analytics/estimates":
            self.searches.append((qs.get("name"), qs.get("q")))
            self.work_types.append(qs.get("work_type"))
            words = (qs.get("q") or "").strip().lower()
            got = [e for e in self.options if not words or words in e["name"].lower()
                   or words in e["job_number"].lower()]
            waiting = self.pending > 0
            if waiting:
                self.pending -= 1
                got = [e for e in got if e.get("source") != "dropbox"]
            return route.fulfill(status=200, content_type="application/json",
                                 body=json.dumps({"ok": True, "estimates": got,
                                                  "pending": waiting}))
        if url.path == "/api/project-analytics/budget-link" and req.method == "POST":
            body = json.loads(req.post_data or "{}")
            self.posts.append(body)
            if self.refuse:
                return route.fulfill(status=503, content_type="application/json",
                                     body=json.dumps({"detail": self.refuse}))
            chosen = next((e for e in self.options if e["id"] == body.get("draft_id")), None)
            if chosen is None:
                return route.fulfill(status=404, content_type="application/json",
                                     body=json.dumps({"detail": "That estimate was not found."}))
            for p in self.data["projects"]:
                if p["budget"]["key"] == body["key"]:
                    p["budget"] = {"state": "found", "how": "confirmed",
                                   "budgeted_hours": chosen["man_hours"],
                                   "estimates": [{k: chosen[k] for k in
                                                  ("id", "name", "job_number", "man_hours")}],
                                   "suggestion": None, "reason": None, "key": body["key"]}
            return route.fulfill(status=200, content_type="application/json",
                                 body=json.dumps(self.data))
        if url.path == "/api/project-analytics/budget-link" and req.method == "DELETE":
            self.deletes.append(qs.get("key"))
            for p, first in zip(self.data["projects"], DATA["projects"]):
                if p["budget"]["key"] == qs.get("key"):
                    p["budget"] = copy.deepcopy(first["budget"])
            return route.fulfill(status=200, content_type="application/json",
                                 body=json.dumps(self.data))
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
        if url.path == "/api/project-analytics/refresh":
            self.refreshes += 1
            return route.fulfill(status=200, content_type="application/json",
                                 body=json.dumps(self.data))
        if url.path == "/api/project-analytics":
            self.gets += 1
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


CHANGE = " An admin can change it in the job's detail."
NOTHING_UNDER = "#pva-body small.why, #pva-body small.file, #pva-body .est-change, #pva-body .pbar"


def open_detail(pg, key):
    pg.click('#pva-body .jlink[data-key="%s"]' % key)
    pg.wait_for_selector("#pva-detail:not([hidden])")


def lines(pg, sel):
    return [t.strip() for t in pg.locator(sel).all_inner_texts()]


def test_nothing_is_written_under_projected_and_its_hover_names_where_the_budget_came_from(
        open_as):
    """Raken not connected: no projection and no Actual hours, so no bar; every cell is the dash
    alone, and its hover says where the budget came from, or why there is none."""
    p, _fake = open_as(MEMBER)
    pg = p.page
    for key in ("job:26.501", "job:26.502", "job:26.503", "job:26.504", "job:26.505",
                "job:26.506"):
        assert budget_cell(pg, key) == ["—"], key
    assert pg.locator(NOTHING_UNDER).count() == 0
    assert pg.locator("#pva-body .bbar").count() == 0, "no Actual hours, no bar"
    assert source_of(pg, "job:26.501") == (
        "Budget: 1,200 h from 2 estimates added up: Example Clinic Base and Example Clinic"
        " Alternate.", "Found by Job number." + CHANGE)
    assert source_of(pg, "job:26.502") == (
        "Suggested estimate, waiting for an admin to confirm: Example Depot Annex.",
        "No Budget until then. An admin confirms it, or picks another, in the job's"
        " detail.")
    assert source_of(pg, "job:26.503") == (
        "No estimate found.",
        "No Budget, so no budget bar. An admin can pick one in the job's detail.")
    assert source_of(pg, "job:26.504") == (
        "Budget: 64 h from the estimate in the tool: Example Gym, LLC.",
        "Matched by name." + CHANGE)
    assert source_of(pg, "job:26.505") == (
        "Budget: 412 h from the estimate workbook in the job's Dropbox folder: $ estimate sheet -"
        " Example Lofts Building Two REV 3.xlsx, sheet Epoxy (Final).",
        "Matched by name." + CHANGE)
    assert source_of(pg, "job:26.506") == (
        "Estimate has no man-hours.",
        "\u201c$ estimate sheet - Example Annex.xlsx\u201d was skipped: the Man Hour Budget on its"
        " Epoxy sheet is not a number. No Budget, so no budget bar. An admin can pick one"
        " in the job's detail.")
    assert p.errors == []


def test_the_hover_says_dropbox_is_still_read_or_the_estimates_could_not_be_read(open_as):
    d = copy.deepcopy(DATA)
    rows = {r["key"]: r for r in d["projects"]}
    rows["job:26.503"]["budget"]["looking"] = True
    rows["job:26.502"]["budget"] = {"state": "not_read", "how": None, "budgeted_hours": None,
                                    "estimates": [], "suggestion": None, "reason": None,
                                    "key": "job:26.502"}
    p, _fake = open_as(MEMBER, data=d)
    pg = p.page
    assert budget_cell(pg, "job:26.503") == ["—", "Reading budget from Dropbox\u2026"], \
        "where its budget bar would be (#954), never \"No estimate found\""
    assert pg.locator(NOTHING_UNDER).count() == 0
    assert source_of(pg, "job:26.503") == ("Still reading Dropbox for this job's estimate.",
                                           "No Budget until it is read.")
    assert source_of(pg, "job:26.502") == ("The estimates could not be read just now.",
                                           "No Budget, so no budget bar.")
    assert p.errors == []


def test_an_admin_says_yes_to_a_suggested_estimate(open_as):
    p, fake = open_as(ADMIN)
    pg = p.page
    open_detail(pg, "job:26.502")
    assert pg.inner_text("#pd-est-line") == "Is this the estimate?"
    assert lines(pg, "#pd-est-list li .pd-est-name") == ["Example Depot Annex"]
    assert lines(pg, "#pd-est-list li .pd-est-hours") == ["90 man-hours"]
    assert lines(pg, "#pd-est-actions button") == ["Yes", "Pick another"]
    pg.click('#pd-est-actions [data-est-act="confirm"]')
    pg.wait_for_function("document.getElementById('pd-est-line').textContent"
                         " === 'Confirmed by an admin'")
    assert fake.posts == [{"key": "job:26.502", "draft_id": "d-9"}]
    assert "Saved." in pg.inner_text("#pd-est-msg")
    assert lines(pg, "#pd-est-actions button") == ["Change", "Use the automatic match"]
    pg.click("#pd-back")
    assert budget_cell(pg, "job:26.502") == ["—"]
    assert source_of(pg, "job:26.502") == (
        "Budget: 90 h from the estimate in the tool: Example Depot Annex.",
        "Confirmed by an admin." + CHANGE)
    assert p.errors == []


def test_a_refused_save_says_the_servers_sentence_and_changes_nothing(open_as):
    p, fake = open_as(ADMIN)
    pg = p.page
    fake.refuse = "The estimate could not be saved just now. Try again in a minute."
    open_detail(pg, "job:26.502")
    pg.click('#pd-est-actions [data-est-act="confirm"]')
    pg.wait_for_function("document.getElementById('pd-est-msg').textContent.indexOf('could not')"
                         " >= 0")
    assert pg.inner_text("#pd-est-msg") == fake.refuse
    assert pg.inner_text("#pd-est-line") == "Is this the estimate?"
    assert lines(pg, "#pd-est-actions button") == ["Yes", "Pick another"], "and they work again"
    assert pg.evaluate("document.activeElement.dataset.estAct") == "confirm"


def test_an_admin_picks_an_estimate_from_the_searchable_list(open_as):
    p, fake = open_as(ADMIN)
    pg = p.page
    open_detail(pg, "job:26.503")
    assert pg.inner_text("#pd-est-line") == "No estimate found"
    assert lines(pg, "#pd-est-actions button") == ["Pick one"]
    pg.click('#pd-est-actions [data-est-act="pick"]')
    pg.wait_for_selector("#pd-est-options [data-est-use]")
    assert pg.evaluate("document.activeElement.id") == "pd-est-q"
    assert fake.searches[0] == ("Example Hall", "")
    assert lines(pg, "#pd-est-options .pd-est-name") == [
        "Example Depot Annex", "Example Depot Old", "Sample Shop"], "the server's order"
    pg.fill("#pd-est-q", "25.410")
    pg.wait_for_function("document.querySelectorAll('#pd-est-options [data-est-use]').length === 1")
    assert fake.searches[-1] == ("Example Hall", "25.410")
    pg.click('#pd-est-options [data-est-use="d-7"]')
    pg.wait_for_function("document.getElementById('pd-est-line').textContent"
                         " === 'Confirmed by an admin'")
    assert fake.posts == [{"key": "job:26.503", "draft_id": "d-7"}]
    assert pg.is_hidden("#pd-est-pick")
    assert p.errors == []


def test_change_on_a_name_match_opens_the_picker_and_cancel_closes_it(open_as):
    p, fake = open_as(ADMIN)
    pg = p.page
    open_detail(pg, "job:26.504")
    assert pg.inner_text("#pd-est-line") == "Matched by name"
    assert lines(pg, "#pd-est-list li .pd-est-name") == ["Example Gym, LLC"]
    pg.click('#pd-est-actions [data-est-act="change"]')
    pg.wait_for_selector("#pd-est-options [data-est-use]")
    pg.click("#pd-est-cancel")
    assert pg.is_hidden("#pd-est-pick") and fake.posts == []
    pg.click('#pd-est-actions [data-est-act="change"]')
    pg.wait_for_selector("#pd-est-options [data-est-use]")
    pg.keyboard.press("Escape")
    assert pg.is_hidden("#pd-est-pick"), "Esc closes the picker first"
    assert pg.is_visible("#pva-detail"), "and leaves the detail open"
    assert p.errors == []


def test_the_list_offers_an_admin_no_change_the_jobs_detail_does(open_as):
    """The list's "Matched by name · Change" is gone (Hanz, 2026-12-05): nothing is written under
    Projected. An admin changes the estimate in the job's detail."""
    p, fake = open_as(ADMIN)
    pg = p.page
    assert budget_cell(pg, "job:26.504") == ["—"]
    assert pg.locator(NOTHING_UNDER).count() == 0
    assert pg.locator("#pva-body button").filter(has_text="Change").count() == 0
    open_detail(pg, "job:26.504")
    assert lines(pg, "#pd-est-actions button") == ["Change"]
    pg.click('#pd-est-actions [data-est-act="change"]')
    pg.wait_for_selector("#pd-est-options [data-est-use]")
    assert "Example Gym" in pg.inner_text("#pd-title")
    assert pg.evaluate("document.activeElement.id") == "pd-est-q"
    assert fake.searches[0] == ("Example Gym", "")
    assert p.errors == []


def test_a_change_on_estimates_added_up_warns_and_use_the_automatic_match_brings_them_back(open_as):
    p, fake = open_as(ADMIN)
    pg = p.page
    open_detail(pg, "job:26.501")
    pg.click('#pd-est-actions [data-est-act="change"]')
    pg.wait_for_selector("#pd-est-options [data-est-use]")
    assert pg.inner_text("#pd-est-warn") == ("Picking an estimate replaces the 2 added up now with"
                                             " that one. Use the automatic match brings them back.")
    pg.click('#pd-est-options [data-est-use="d-8"]')
    pg.wait_for_function("document.getElementById('pd-est-line').textContent"
                         " === 'Confirmed by an admin'")
    assert lines(pg, "#pd-est-actions button") == ["Change", "Use the automatic match"]
    pg.click('#pd-est-actions [data-est-act="unlink"]')
    pg.wait_for_function("document.getElementById('pd-est-line').textContent"
                         " === 'From 2 estimates with this Job number, added up'")
    assert fake.deletes == ["job:26.501"]
    assert "Done." in pg.inner_text("#pd-est-msg")
    assert lines(pg, "#pd-est-actions button") == ["Change"]
    pg.click("#pd-back")
    assert budget_cell(pg, "job:26.501") == ["—"]
    assert p.errors == []


def test_someone_who_is_not_an_admin_reads_the_lines_and_gets_no_buttons(open_as):
    p, fake = open_as(MEMBER)
    pg = p.page
    open_detail(pg, "job:26.502")
    assert pg.inner_text("#pd-est-line") == "An estimate waits for an admin to confirm it."
    assert pg.is_hidden("#pd-est-actions")
    open_detail_from_list(pg, "job:26.501")
    assert pg.inner_text("#pd-est-line") == "From 2 estimates with this Job number, added up"
    assert lines(pg, "#pd-est-list li .pd-est-hours") == ["1,000 man-hours", "200 man-hours"]
    assert pg.is_hidden("#pd-est-actions")
    assert pg.locator("#pva-body [data-est-change]").count() == 0, "no Change in the list"
    assert fake.searches == [] and fake.posts == []


def test_at_phone_width_the_open_picker_never_scrolls_the_page_sideways(open_as):
    p, _fake = open_as(ADMIN, PHONE)
    pg = p.page
    open_detail(pg, "job:26.502")
    pg.click('#pd-est-actions [data-est-act="pick"]')
    pg.wait_for_selector("#pd-est-options [data-est-use]")
    assert sideways(pg) == 0


def test_a_budget_from_a_dropbox_workbook_names_its_file_in_the_hover_and_the_detail(open_as):
    p, _fake = open_as(MEMBER)
    pg = p.page
    assert budget_cell(pg, "job:26.505") == ["\u2014"], "the file name is in the hover, not the list"
    assert budget_cell(pg, "job:26.506") == ["\u2014"]
    assert "Example Lofts Building Two REV 3.xlsx" in source_of(pg, "job:26.505")[0]
    open_detail(pg, "job:26.505")
    assert lines(pg, "#pd-est-list li .pd-est-name") == ["Example Lofts"]
    assert lines(pg, "#pd-est-list li .pd-est-file") == [
        "In Dropbox: $ estimate sheet - Example Lofts Building Two REV 3.xlsx"]
    assert lines(pg, "#pd-est-list li .pd-est-hours") == ["412 man-hours"]
    assert pg.is_hidden("#pd-est-skip"), "nothing was skipped"
    open_detail_from_list(pg, "job:26.506")
    assert pg.inner_text("#pd-est-line") == "Estimate has no man-hours"
    assert lines(pg, "#pd-est-list li .pd-est-file") == [
        "In Dropbox: $ estimate sheet - Example Annex.xlsx"]
    assert pg.is_visible("#pd-est-skip")
    assert pg.inner_text("#pd-est-skip") == ("\u201c$ estimate sheet - Example Annex.xlsx\u201d was"
                                             " skipped: the Man Hour Budget on its Epoxy sheet is"
                                             " not a number.")
    open_detail_from_list(pg, "job:26.501")
    assert pg.is_hidden("#pd-est-skip"), "a job in the tool says nothing of Dropbox"
    assert pg.locator("#pd-est-list li .pd-est-file").count() == 0
    assert p.errors == []


def test_the_picker_shows_a_dropbox_workbooks_file_name_and_asks_for_the_work_type(open_as):
    p, fake = open_as(ADMIN)
    pg = p.page
    fake.options = OPTIONS + [DROPBOX_OPTION]
    open_detail(pg, "job:26.503")
    pg.click('#pd-est-actions [data-est-act="pick"]')
    pg.wait_for_selector('#pd-est-options [data-est-use="dropbox:id:yard"]')
    assert fake.work_types[0] == "Epoxy"
    assert lines(pg, "#pd-est-options .pd-est-file") == [
        "In Dropbox: $ estimate sheet - Sample Yard.xlsx"]
    pg.click('#pd-est-options [data-est-use="dropbox:id:yard"]')
    pg.wait_for_function("document.getElementById('pd-est-line').textContent"
                         " === 'Confirmed by an admin'")
    assert fake.posts == [{"key": "job:26.503", "draft_id": "dropbox:id:yard"}]
    assert p.errors == []


def test_a_dropbox_folder_searched_for_shows_once_it_is_read_without_retyping(open_as):
    """The first answers to a search say Dropbox is still being read and leave its folder out; the
    page asks again by itself and lists the folder when the server has it."""
    p, fake = open_as(ADMIN)
    pg = p.page
    fake.options = OPTIONS + [DROPBOX_OPTION]
    open_detail(pg, "job:26.503")
    pg.click('#pd-est-actions [data-est-act="pick"]')
    pg.wait_for_selector("#pd-est-options [data-est-use]")
    fake.pending = 2
    pg.fill("#pd-est-q", "yard")
    pg.wait_for_function("document.getElementById('pd-est-pmsg').textContent"
                         " === 'Looking in Dropbox\u2026'")
    pg.wait_for_selector('#pd-est-options [data-est-use="dropbox:id:yard"]', timeout=15000)
    assert fake.searches[1:] == [("Example Hall", "yard")] * 3, "asked again, never retyped"
    assert pg.inner_text("#pd-est-pmsg") == ""
    assert p.errors == []


def test_the_picker_stops_asking_again_when_closed_and_after_its_last_try(open_as):
    p, fake = open_as(ADMIN)
    pg = p.page
    fake.options = OPTIONS + [DROPBOX_OPTION]
    fake.pending = 1000
    open_detail(pg, "job:26.503")
    pg.click('#pd-est-actions [data-est-act="pick"]')
    pg.wait_for_function("document.getElementById('pd-est-pmsg').textContent"
                         " === 'Looking in Dropbox\u2026'")
    pg.click("#pd-est-cancel")
    asked = len(fake.searches)
    pg.wait_for_timeout(2500)
    assert len(fake.searches) == asked, "a closed picker asks nothing more"
    pg.click('#pd-est-actions [data-est-act="pick"]')
    pg.fill("#pd-est-q", "yard")
    pg.wait_for_function("document.getElementById('pd-est-pmsg').textContent.indexOf("
                         "'still being read') >= 0", timeout=20000)
    yard = fake.searches.count(("Example Hall", "yard"))
    assert 2 <= yard <= 6, "asked again a few times, then stopped"
    pg.wait_for_timeout(2500)
    assert fake.searches.count(("Example Hall", "yard")) == yard
    assert pg.inner_text("#pd-est-pmsg") == ("Dropbox is still being read. Search again in a"
                                             " minute.")
    assert p.errors == []


def test_at_phone_width_a_long_file_name_never_scrolls_the_page_sideways(open_as):
    p, _fake = open_as(MEMBER, PHONE)
    pg = p.page
    assert sideways(pg) == 0
    open_detail(pg, "job:26.505")
    assert sideways(pg) == 0


def open_detail_from_list(pg, key):
    pg.click("#pd-back")
    open_detail(pg, key)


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
    """The Hall is linked but has no estimate: its Projected total hours show, Over/under does not
    (#878)."""
    d = linked_data()
    side = dict(linked_side(1, 32, 16), budget="none", budgeted_hours=None, over_under=None)
    next(r for r in d["projects"] if r["key"] == "job:26.503").update(
        raken=side, statuses=["on_plan"])
    p, _fake = open_as(MEMBER, data=d)
    assert budget_cell(p.page, "job:26.503") == ["32"], "no estimate found: just the projection"
    assert p.page.locator('#pva-body tr[data-key="job:26.503"] .bbar').count() == 0, "no bar"
    assert p.errors == []


# ── after a restart the budgets are still being read from Dropbox (#954) ──────
def reading_data():
    """linked_data() just after a restart: the Gym's budget is still being read from Dropbox, so
    the server sends no estimate found with looking, no Budget pair, and no flag (never On plan)."""
    d = linked_data()
    gym = next(r for r in d["projects"] if r["key"] == "job:26.504")
    gym["budget"] = {"state": "none", "how": None, "budgeted_hours": None, "estimates": [],
                     "suggestion": None, "reason": "no_estimate", "looking": True,
                     "key": "job:26.504"}
    gym.update(raken=dict(linked_side(64, 60, 28), budget="none", budgeted_hours=None,
                          over_under=None), statuses=[])
    d["summary"].update(counts={"on_plan": 0, "behind": 0, "over_budget": 1, "not_linked": 2},
                        unflagged=1)
    d["summary"]["budget"] = {"budgeted_hours": 1200, "projected_total_hours": 1330,
                              "over_under": -130, "jobs": 1, "linked_jobs": 2}
    return d


def budget_tile_note(pg):
    return pg.inner_text("#pva-sum .pd-pair:last-of-type > small:last-of-type")


def test_while_a_budget_is_still_read_the_page_says_so_and_asks_again_until_it_is_read(open_as):
    p, fake = open_as(MEMBER, data=reading_data())
    pg = p.page
    gym = '#pva-body tr[data-key="job:26.504"]'
    assert budget_cell(pg, "job:26.504") == ["60", "Reading budget from Dropbox…"]
    assert pg.locator(gym + " .bbar").count() == 0, "no budget bar while it is read"
    assert "On plan" not in pg.inner_text(gym + " td.status")
    assert "Over budget" not in pg.inner_text(gym + " td.status")
    assert budget_tile_note(pg) == ("1 of 2 linked jobs has a Budget. 1 still being read from"
                                    " Dropbox…")
    assert pg.inner_text("#pva-sum-note") == ("1 job is in no count: its budget is still being"
                                              " read from Dropbox.")

    # The page asks the server again by itself, every few seconds, with the list's own GET.
    asked = fake.gets
    for _ in range(40):                  # up to 10 s
        if fake.gets > asked:
            break
        pg.wait_for_timeout(250)
    assert fake.gets > asked, "the page never asked again while a budget was being read"

    # Dropbox has answered: the next answer shows the bar and the tile, with no reload.
    fake.data = linked_data()
    pg.wait_for_selector(gym + " .bbar", timeout=10000)
    assert budget_cell(pg, "job:26.504") == ["60", "+4 h", "28 of 64 h budget used · 44%"]
    assert "On plan" in pg.inner_text(gym + " td.status")
    assert budget_tile_note(pg) == "2 of 2 linked jobs have a Budget"
    assert pg.locator("#pva-sum-note").count() == 0

    # And it stops asking once no budget is being read.
    settled = fake.gets
    pg.wait_for_timeout(8000)
    assert fake.gets == settled, "the page kept asking after every budget was read"
    assert fake.refreshes == 0, "never a Refresh now: Raken is not read for this"
    assert p.errors == []


# ── One budget bar, labeled (Hanz, 2026-12-05) ────────────────────────────────
def bar_data():
    """Three linked jobs. Under budget: 465 actual of 808, projected to 465. Over budget (Platte
    County's shape, made up): 2,884.6 actual of 2,048, projected to 2,885, while only 64 hours were
    planned so far. No budget: 120 actual, projected to 160, no estimate found."""
    d = linked_data()
    rows = {p["key"]: p for p in d["projects"]}
    under, over, none = rows["job:26.501"], rows["job:26.504"], rows["job:26.503"]
    under["budget"] = dict(under["budget"], budgeted_hours=808,
                           estimates=[dict(CLINIC_ESTS[0], man_hours=808)])
    under.update(raken=linked_side(808, 465, 465), statuses=["on_plan"])
    over["budget"] = {"state": "found", "how": "job_number", "budgeted_hours": 2048,
                      "estimates": [{"id": "dropbox:id:gym", "name": "Example Gym",
                                     "job_number": "", "man_hours": 2048, "source": "dropbox",
                                     "file": "$ estimate sheet - 6.12.xlsx",
                                     "sheet": "Epoxy (Final)"}],
                      "suggestion": None, "reason": None, "key": "job:26.504"}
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
    assert budget_cell(pg, "job:26.503") == ["160"]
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
        "Budget: 2,048 h from the estimate workbook in the job's Dropbox folder: $ estimate sheet"
        " - 6.12.xlsx, sheet Epoxy (Final).")

    assert pg.inner_text("#pva-tip .tip-tells") == "Found by Job number." + CHANGE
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
        "Saved. Budgeted hours and Projected total hours now count 10 hours a day."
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
