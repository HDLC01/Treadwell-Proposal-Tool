"""Budgeted hours from estimates (#877) on the Project Analytics page, in a real Chromium.

The page (project-calendar.html, js/plan-vs-actual.js, js/project-calendar-core.js) is served by the
live app (tests/_bd_browser.py: sign-in faked only inside the test process). That harness is the
repo's one live-server-plus-Chromium harness, and it starts the app on a fresh BD test database
because the app it serves is the whole app (the BD routes included); this test only borrows it to
serve the page, so it needs BD_TEST_DATABASE_URL like every other browser test in CI's group. The Project Analytics
routes are answered INSIDE THE TEST'S BROWSER CONTEXT with made-up rows, so what is checked is the
page: what it shows and what it sends. The server's side of the same routes is test_pva_budget.py.

What it proves:
  * the Budget cell shows a job's Budgeted hours from its estimate, Raken or not, and says "Matched
    by name", "Estimate to confirm" or "No estimate found" (with a dash) under it;
  * in a job's detail an admin sees where the budget came from and can say Yes to a suggestion,
    which POSTs that estimate for that job, or pick another from a searchable list;
  * a Change on a budget found by name opens the same picker, from the detail or, for an admin,
    straight from the list's "Matched by name · Change";
  * a Change on a budget adding up several estimates warns first, and a confirmed choice can be
    taken back ("Use the automatic match", a DELETE for that job);
  * someone who is not an admin reads the same lines and gets no buttons;
  * at phone width the open picker never scrolls the page sideways;
  * a linked job's Projected total hours (#878, worked out on the server) show against its
    Budgeted hours with Over/under, and an Over budget job is counted and filtered as one;
  * an admin sets the Hours a day under the list, a low and a high (#896: a PUT of what they
    typed in each box), and the footer then words Planned and Projected total hours with the new
    range; a refusal shows the server's sentence; nobody else sees the box. The ranges themselves
    on the page are test_e2e_pva_hours_range.py.
  * a budget read from a Dropbox estimate workbook (#879) shows the workbook's file name next to the
    Budgeted hours, in the list and in the detail, and a skipped workbook's plain sentence; a Dropbox
    workbook in the picker shows its file name, and the picker asks for the job's Work type (the
    sheet the workbook is read on); long file names never scroll a phone sideways;
  * a search for a Dropbox folder not read yet shows it once it is read, without retyping: while
    the server says reads are pending the page asks again a few times, and stops when the picker
    closes or after its last try.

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
                        "file": "$ estimate sheet - Example Lofts Building Two REV 3.xlsx"}],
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
        "read_from": "2025-11-18", "read_to": "2026-12-02",
        "hours_a_day": {"low": 8, "high": 10},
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
        self.puts = []              # the body of every settings PUT (the Hours a day, #896)
        self.pending = 0            # this many picker answers say Dropbox is still being read,
                                    # and leave its workbooks out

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
            ends = [str(body.get(k, "")) for k in ("hours_a_day_low", "hours_a_day_high")]
            if not all(n.isdigit() and 1 <= int(n) <= 24 for n in ends):
                return route.fulfill(status=400, content_type="application/json",
                                     body=json.dumps({"detail": BAD_HOURS}))
            if int(ends[0]) > int(ends[1]):
                return route.fulfill(status=400, content_type="application/json",
                                     body=json.dumps({"detail": BACKWARDS}))
            self.data["hours_a_day"] = {"low": int(ends[0]), "high": int(ends[1])}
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
    return pg.inner_text('#pva-body tr[data-key="%s"] td:nth-child(9)' % key).split("\n")


def open_detail(pg, key):
    pg.click('#pva-body .jlink[data-key="%s"]' % key)
    pg.wait_for_selector("#pva-detail:not([hidden])")


def lines(pg, sel):
    return [t.strip() for t in pg.locator(sel).all_inner_texts()]


def test_the_budget_cell_shows_budgeted_hours_from_the_estimate_and_says_how(open_as):
    p, _fake = open_as(MEMBER)
    pg = p.page
    assert budget_cell(pg, "job:26.501") == ["—", "of 1,200 budgeted"], \
        "Raken not connected: Budgeted hours still show; no projection yet"
    assert budget_cell(pg, "job:26.502") == ["—", "Estimate to confirm"]
    assert budget_cell(pg, "job:26.503") == ["—", "No estimate found"]
    assert budget_cell(pg, "job:26.504") == ["—", "of 64 budgeted", "Matched by name"]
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
    assert budget_cell(pg, "job:26.502") == ["—", "of 90 budgeted"]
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


def test_an_admin_changes_a_name_match_straight_from_the_list(open_as):
    p, fake = open_as(ADMIN)
    pg = p.page
    assert budget_cell(pg, "job:26.504") == ["—", "of 64 budgeted", "Matched by name · Change"]
    pg.click('#pva-body [data-est-change="job:26.504"]')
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
    assert budget_cell(pg, "job:26.501") == ["—", "of 1,200 budgeted"]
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


def test_a_budget_from_a_dropbox_workbook_shows_its_file_name_next_to_budgeted_hours(open_as):
    p, _fake = open_as(MEMBER)
    pg = p.page
    assert budget_cell(pg, "job:26.505") == [
        "\u2014", "of 412 budgeted", "$ estimate sheet - Example Lofts Building Two REV 3.xlsx",
        "Matched by name"]
    assert budget_cell(pg, "job:26.506") == ["\u2014", "Estimate has no man-hours"]
    width = pg.evaluate("(() => { const f = document.querySelector('#pva-body"
                        " tr[data-key=\"job:26.505\"] small.file');"
                        " return Math.max(f.scrollWidth, f.getBoundingClientRect().width); })()")
    assert width <= 170, "a long file name wraps under the figure instead of widening the column"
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
BAD_HOURS = "Hours a day must be whole numbers from 1 to 24."
BACKWARDS = "The low hours a day can't be more than the high."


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
    assert budget_cell(pg, "job:26.501") == ["1,330", "of 1,200 budgeted", "−130 h"]
    assert budget_cell(pg, "job:26.504") == ["60", "of 64 budgeted", "+4 h", "Matched by name"]
    assert "Over budget" in pg.inner_text('#pva-body tr[data-key="job:26.501"] td.status')
    pg.click('#pva-sum [data-st="over_budget"]')
    pg.wait_for_function("document.querySelectorAll('#pva-body tr[data-key]').length === 1")
    assert listed(pg) == ["job:26.501"]
    assert ("Projected total hours = Actual hours + Workdays from today × Crew size × 8 to 10"
            " hours a day") in pg.inner_text("#pva-foot")
    assert p.errors == []


def test_a_linked_job_with_no_budgeted_hours_still_shows_its_projection(open_as):
    """The Hall is linked but has no estimate: its Projected total hours show, Over/under does not
    (#878)."""
    d = linked_data()
    side = dict(linked_side(1, 32, 16), budget="none", budgeted_hours=None, over_under=None)
    next(r for r in d["projects"] if r["key"] == "job:26.503").update(
        raken=side, statuses=["on_plan"])
    p, _fake = open_as(MEMBER, data=d)
    assert budget_cell(p.page, "job:26.503") == ["32", "No estimate found"]
    assert p.errors == []


def test_an_admin_sets_the_hours_a_day_and_the_footer_words_the_new_range(open_as):
    p, fake = open_as(ADMIN)
    pg = p.page
    assert pg.is_visible("#pva-hours")
    assert (pg.input_value("#pva-hours-low"), pg.input_value("#pva-hours-high")) == ("8", "10")
    pg.fill("#pva-hours-low", "9")
    pg.fill("#pva-hours-high", "12")
    pg.click("#pva-hours-save")
    pg.wait_for_function("document.getElementById('pva-hours-msg').textContent.indexOf('Saved')"
                         " === 0")
    assert fake.puts == [{"hours_a_day_low": "9", "hours_a_day_high": "12"}]
    assert pg.inner_text("#pva-hours-msg") == \
        "Saved. Planned and Projected total hours now count 9 to 12 hours a day."
    foot = pg.inner_text("#pva-foot")
    assert "Crew size × 9 to 12 hours a day. Projected total hours" in foot
    assert "8 to 10" not in foot
    assert (pg.input_value("#pva-hours-low"), pg.input_value("#pva-hours-high")) == ("9", "12")
    assert p.errors == []


def test_both_ends_the_same_word_one_number(open_as):
    p, fake = open_as(ADMIN)
    pg = p.page
    pg.fill("#pva-hours-low", "8")
    pg.fill("#pva-hours-high", "8")
    pg.press("#pva-hours-high", "Enter")
    pg.wait_for_function("document.getElementById('pva-hours-msg').textContent.indexOf('Saved')"
                         " === 0")
    assert fake.puts == [{"hours_a_day_low": "8", "hours_a_day_high": "8"}]
    assert pg.inner_text("#pva-hours-msg") == \
        "Saved. Planned and Projected total hours now count 8 hours a day."
    assert "Might go over" not in pg.inner_text("#pva-foot")


@pytest.mark.parametrize("low, high, sentence", [("7.5", "10", BAD_HOURS),
                                                  ("10", "8", BACKWARDS)])
def test_a_refused_hours_a_day_says_the_servers_sentence_and_changes_nothing(
        open_as, low, high, sentence):
    p, fake = open_as(ADMIN)
    pg = p.page
    pg.fill("#pva-hours-low", low)
    pg.fill("#pva-hours-high", high)
    pg.press("#pva-hours-low", "Enter")
    pg.wait_for_function("document.getElementById('pva-hours-msg').textContent"
                         " === %s" % json.dumps(sentence))
    assert fake.puts == [{"hours_a_day_low": low, "hours_a_day_high": high}]
    assert "Crew size × 8 to 10 hours a day." in pg.inner_text("#pva-foot")
    assert (pg.input_value("#pva-hours-low"), pg.input_value("#pva-hours-high")) == ("8", "10"), \
        "the boxes show the range in force again"
    assert pg.is_enabled("#pva-hours-save")


def test_someone_who_is_not_an_admin_never_sees_the_hours_a_day_box(open_as):
    p, fake = open_as(MEMBER)
    assert p.page.is_hidden("#pva-hours")
    assert fake.puts == []


def test_at_phone_width_the_hours_a_day_box_never_scrolls_the_page_sideways(open_as):
    p, _fake = open_as(ADMIN, PHONE)
    assert p.page.is_visible("#pva-hours")
    assert sideways(p.page) == 0
