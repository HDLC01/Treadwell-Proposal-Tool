"""How far off, how the numbers are worked out, and the punch jobs left out, in a real Chromium.

Hanz, 2026-12-04. Served by the live app as test_e2e_pva_budget.py serves it (its FakeApi answers
the Project Analytics routes inside the test's browser context with made-up rows), so what is
checked is the page. The server's numbers are test_pva_how_far_off.py and
test_pva_punch_left_out.py; the core's wording test_pva_working_js.py.

What it proves, at desktop and at phone width:
  * the list has a "How far off" column right after Status: a job Behind and Over budget shows
    both lines in the chips' order, a tiny overrun reads "<1%" and "<1 h", any other job a dash;
  * a job's detail ends with "How these numbers are worked out", that job's own numbers plugged in;
  * the footer says how many jobs with a Punch are left out, a Punch that matches no job apart;
  * every figure is single: no "to" range anywhere in the list;
  * nothing scrolls the page sideways at phone width.

The made-up jobs (Today Wed Nov 18, Raken read through Tue Nov 17, 8 hours a day):
  Example Library 26.501  33 days so far x 2 x 8 = 528 planned; 470.4 Actual + 7 days left x 2 x 8
                          = 582.4 projected of 560; 3 of 33 booked days missed (3 x 2 x 8 = 48 h)
  Example Depot   26.502  64 Actual + 3 x 4 x 8 = 160 projected of 159.9: 0.1 h over
  Example Hall    26.503  16 Actual + 3 x 1 x 8 = 40 projected of 100: On plan
PUBLIC REPO: every job, estimate and person below is made up.
"""
import copy

from _bd_browser import PHONE, sideways
from test_e2e_pva_budget import DATA, MEMBER, env, job, listed, open_as, open_detail  # noqa: F401

MINUS = "−"


def bar(eid, title, so_far, crew, planned, ahead, hours_ahead):
    return {"id": eid, "title": title, "name": title.split(", ", 1)[1].split(" (")[0],
            "job_number": title.split(",")[0], "start": "2026-11-02", "last_day": "2026-11-27",
            "workdays": 20, "workdays_so_far": so_far, "crew_size": crew,
            "planned_hours_so_far": planned, "workdays_ahead": ahead, "hours_ahead": hours_ahead,
            "mobilization": None, "foreman": "Lee", "work_type": "Epoxy", "color": None,
            "html_link": None}


def side(days_clocked, days_booked, actual, projected, budgeted, behind=None, over=None):
    return {"state": "linked", "projects": [{"uuid": "r-x", "name": "Made-up", "number": "x"}],
            "days_booked": days_booked, "days_clocked": days_clocked, "avg_on_site": 2,
            "actual_hours": actual, "last_week_hours": 0, "through": "2026-11-17",
            "not_read_hours": 0, "budget": "shown", "budgeted_hours": budgeted,
            "projected_total_hours": projected, "over_under": round(budgeted - projected, 2),
            "projected_additional_hours": round(projected - actual, 2),
            "how_far_off": {"behind": behind, "over_budget": over}}


def found(hours, name, number):
    return {"state": "found", "how": "job_number", "budgeted_hours": hours, "suggestion": None,
            "reason": None, "estimates": [{"id": "d-" + number, "name": name,
                                           "job_number": number, "man_hours": hours}]}


def single_data():
    """Three linked jobs, every figure single, at 8 hours a day; two jobs with a Punch left out."""
    d = copy.deepcopy(DATA)
    d["raken"] = {"state": "connected", "message": None, "as_of": "2026-11-18T08:00:00-06:00",
                  "through": "2026-11-17", "read_from": "2026-11-01", "stale": False,
                  "refreshing": False, "source": "mcp"}
    library = job("job:26.501", "26.501", "Example Library",
                  found(560, "Example Library", "26.501"))
    depot = job("job:26.502", "26.502", "Example Depot", found(159.9, "Example Depot", "26.502"))
    hall = job("job:26.503", "26.503", "Example Hall", found(100, "Example Hall", "26.503"))
    library.update(
        workdays_so_far=33, crew_size=2, planned_hours=528, planned_hours_ahead=112,
        mobilizations=[bar("ev-lib", "26.501, Example Library (2) (Lee)", 33, 2, 528, 7, 112)],
        statuses=["behind", "over_budget"],
        raken=side(30, 33, 470.4, 582.4, 560,
                   behind={"days_missed": 3, "days_booked": 33, "percent": 9.09, "hours": 48,
                           "by_crew": [{"days": 3, "crew": 2, "hours": 48}], "days_no_crew": 0},
                   over={"budgeted_hours": 560, "projected_total_hours": 582.4, "percent": 4.0,
                         "hours": 22.4}),
        prevailing_wage=True)
    depot.update(
        workdays_so_far=2, crew_size=4, planned_hours=64, planned_hours_ahead=96,
        mobilizations=[bar("ev-dep", "26.502, Example Depot (4) (Lee)", 2, 4, 64, 3, 96)],
        statuses=["over_budget"],
        raken=side(2, 2, 64, 160, 159.9,
                   over={"budgeted_hours": 159.9, "projected_total_hours": 160, "percent": 0.06,
                         "hours": 0.1}))
    hall.update(
        workdays_so_far=2, crew_size=1, planned_hours=16, planned_hours_ahead=24,
        mobilizations=[bar("ev-hall", "26.503, Example Hall (1) (Lee)", 2, 1, 16, 3, 24)],
        statuses=["on_plan"], raken=side(2, 2, 16, 40, 100))
    d["projects"] = [library, depot, hall]
    d["punch_left_out"] = 2
    d["punch_alone_left_out"] = 1
    d["punch_left_out_ids"] = ["ev-kn-1", "ev-kn-p", "ev-sh-p", "ev-wm-1", "ev-wm-p"]
    d["summary"] = {"jobs": 3, "raken_read": True,
                    "counts": {"on_plan": 1, "behind": 1, "over_budget": 2, "not_linked": 0},
                    "unflagged": 0,
                    "last_week": {"from": "2026-11-09", "to": "2026-11-13", "planned_hours": 80,
                                  "actual_hours": 70, "crew_size_missing": False, "jobs": 3,
                                  "raken": "read"},
                    "budget": {"budgeted_hours": 819.9, "projected_total_hours": 782.4,
                               "over_under": 37.5, "jobs": 3, "linked_jobs": 3}}
    return d


WORKING = [
    "Budgeted hours so far = 33 days x 2 crew x 8 h = 528",
    "Projected total hours = 470.4 actual + 7 days left x 2 crew x 8 h = 582.4",
    "Projected additional hours = 7 days left x 2 crew x 8 h = 112",
    "Over/under = 560 budgeted - 582.4 projected = " + MINUS + "22.4 h",
    "Behind = 3 missed of 33 booked = 9%; 3 days x 2 crew x 8 h = 48 h",
    "Over budget = 582.4 projected - 560 budgeted = 22.4 h; 22.4 of 560 = 4%",
    "Actual workdays = 30 of 33 booked weekdays so far (through Nov 17)",
    "Actual hours = 470.4, from Raken time cards through Nov 17",
    "Budgeted hours = 560, from the estimate Example Library",
]


def headings(pg):
    """The list's column headings (not the In Raken, not on the calendar table's), as shown."""
    texts = pg.eval_on_selector(
        "#pva-body", "b => [...b.closest('table').tHead.rows[0].cells].map((th) => th.innerText)")
    return [t.strip() for t in texts]


def off_cell(pg, key):
    return pg.inner_text('#pva-body tr[data-key="%s"] td.off' % key).split("\n")


def column_of_off(pg):
    """The 1-based column of the How far off cells, read from the row itself."""
    return pg.evaluate("""() => { const td = document.querySelector('#pva-body tr[data-key] td.off');
      return [...td.parentElement.children].indexOf(td) + 1; }""")


def working(pg):
    return [t.strip() for t in pg.locator("#pd-work li").all_inner_texts()]


def check_list(pg):
    heads = headings(pg)
    # Each heading is its name alone, on one line, with no small line under it (Hanz, 2026-12-11).
    assert heads == ["JOB", "DEADLINE", "BUDGETED WORKDAYS", "ACTUAL WORKDAYS",
                     "BUDGETED CREW SIZE", "ACTUAL CREW SIZE", "BUDGETED HOURS SO FAR",
                     "ACTUAL HOURS", "PROJECTED ADDITIONAL HOURS", "PROJECTED TOTAL HOURS",
                     "STATUS", "HOW FAR OFF"], heads
    assert column_of_off(pg) == len(heads), "the cells sit under their heading"
    # Actual hours + Projected additional hours = Projected total hours (Hanz, 2026-12-14).
    add = heads.index("PROJECTED ADDITIONAL HOURS") + 1
    assert [pg.inner_text('#pva-body tr[data-key="%s"] td:nth-child(%d)' % (k, add)).strip()
            for k in ("job:26.501", "job:26.502", "job:26.503")] == ["112", "96", "24"]
    assert off_cell(pg, "job:26.501") == ["9% behind · 48 h", "4% over · 22 h"]
    assert off_cell(pg, "job:26.502") == ["<1% over · <1 h"]
    assert off_cell(pg, "job:26.503") == ["—"]
    body = pg.inner_text("#pva-body")
    assert " to " not in body and "Might go over" not in body, "every figure single"
    assert pg.inner_text("#pva-foot").endswith(
        " 2 jobs with a Punch are left out. 1 Punch that matches no job is left out.")


def check_detail(pg):
    open_detail(pg, "job:26.501")
    pg.wait_for_selector("#pd-work li")
    assert working(pg) == WORKING
    last = pg.evaluate("() => document.getElementById('pd-body').lastElementChild.id")
    assert last == "pd-working", "the working is at the bottom of the job's detail"
    assert pg.inner_text("#pd-work-title") == "How these numbers are worked out"
    assert "—" not in pg.inner_text("#pd-work")


def test_the_list_says_how_far_off_each_job_is_and_the_detail_ends_with_its_working(open_as):
    p, _fake = open_as(MEMBER, data=single_data())
    pg = p.page
    check_list(pg)
    assert listed(pg) == ["job:26.501", "job:26.502", "job:26.503"]
    check_detail(pg)
    assert p.errors == []


def test_at_phone_width_the_column_and_the_working_show_and_nothing_scrolls_sideways(open_as):
    p, _fake = open_as(MEMBER, viewport=PHONE, data=single_data())
    pg = p.page
    check_list(pg)
    pg.locator('#pva-body tr[data-key="job:26.501"] td.off').scroll_into_view_if_needed()
    assert pg.is_visible('#pva-body tr[data-key="job:26.501"] td.off')
    assert sideways(pg) == 0
    check_detail(pg)
    pg.locator("#pd-working").scroll_into_view_if_needed()
    box = pg.evaluate("""() => { const r = document.getElementById('pd-working')
      .getBoundingClientRect(); return [r.left, r.right, document.documentElement.clientWidth]; }""")
    assert box[0] >= 0 and box[1] <= box[2], box
    assert sideways(pg) == 0
    assert p.errors == []


def test_a_job_not_flagged_keeps_a_short_working(open_as):
    """The Hall is On plan: no Behind or Over budget line, the rest from its own numbers."""
    p, _fake = open_as(MEMBER, data=single_data())
    pg = p.page
    open_detail(pg, "job:26.503")
    pg.wait_for_selector("#pd-work li")
    assert working(pg) == [
        "Budgeted hours so far = 2 days x 1 crew x 8 h = 16",
        "Projected total hours = 16 actual + 3 days left x 1 crew x 8 h = 40",
        "Projected additional hours = 3 days left x 1 crew x 8 h = 24",
        "Over/under = 100 budgeted - 40 projected = +60 h",
        "Actual workdays = 2 of 2 booked weekdays so far (through Nov 17)",
        "Actual hours = 16, from Raken time cards through Nov 17",
        "Budgeted hours = 100, from the estimate Example Hall",
    ]
    assert p.errors == []
