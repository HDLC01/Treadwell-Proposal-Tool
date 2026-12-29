"""The Foremen tab's figures on the page (#952, spec #946), exercised under node.

The server sends every finished job that came in under its Budget this Central year, already
credited to one Foreman, and every job left out with its Deadline and reason (backend/pva_foremen.py,
tested in test_pva_foremen.py). The page only:
  * keeps the jobs whose Deadline falls in the period picked (This month, This quarter, This year;
    calendar quarters, on the server's Central today);
  * adds up each Foreman's jobs: Hours under, Budget and Actual hours, then % under as the total
    Hours under over the total Budget, never an average of the jobs' own percents;
  * sorts Foremen by % under, then Hours under, then name, and each Foreman's jobs by % under;
  * counts the jobs left out by reason, for the same period;
  * words every figure with its unit, whole numbers, "<1%" and "<1 h" for a small amount above zero.

What a person reads on screen is what is checked here: the words and the order the core hands the
page. The page itself, in a real browser, is test_e2e_pva_foremen.py.

PUBLIC REPO: every job and person below is made up.
"""
import json
import pathlib
import shutil
import subprocess

import pytest

FRONTEND = pathlib.Path(__file__).resolve().parents[2] / "frontend"
CORE = FRONTEND / "js" / "project-calendar-core.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def run(script):
    prelude = (
        "const P = require(%s);\n"
        "const out = (v) => console.log(JSON.stringify(v).replace(\n"
        "  /[\\u0080-\\uffff]/g,\n"
        "  (c) => '\\\\u' + c.charCodeAt(0).toString(16).padStart(4, '0')));\n"
        % json.dumps(str(CORE)))
    proc = subprocess.run(["node", "-e", prelude + script], capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def job(key, foreman, deadline, budget, actual):
    under = round(budget - actual, 2)
    return {"key": key, "job_number": key.split(":")[1], "name": "Example " + key[-3:],
            "deadline": deadline, "foreman": foreman, "budget_hours": budget,
            "actual_hours": actual, "hours_under": under,
            "percent_under": round(under / budget * 100, 2)}


def out(key, deadline, reason):
    return {"key": key, "job_number": key.split(":")[1], "name": "Left " + key[-3:],
            "deadline": deadline, "reason": reason}


# Today is Wed Nov 18, 2026 (Central): This month is November, This quarter October to December.
JOBS = [
    job("job:26.101", "Pat", "2026-11-10", 100, 90),      # Nov: 10 h under, 10%
    job("job:26.102", "Pat", "2026-08-14", 1000, 600),    # Q3: 400 h under, 40%
    job("job:26.103", "Lee", "2026-10-05", 200, 150),     # Oct: 50 h under, 25%
    job("job:26.104", "Lee", "2026-11-02", 50, 49.8),     # Nov: 0.2 h under, 0.4%
    job("job:26.105", "Sam", "2026-02-20", 300, 180),     # Q1: 120 h under, 40%
    job("job:26.106", "Kim", "2026-03-03", 100, 60),      # Q1: 40 h under, 40%
    job("job:26.107", "Ana", "2026-01-15", 100, 60),      # Q1: 40 h under, 40%
]
LEFT_OUT = [
    out("job:26.201", "2026-11-05", "punch"),
    out("job:26.202", "2026-06-01", "budget_being_read"),
    out("job:26.203", "2026-11-12", "no_budget"),
    out("job:26.204", "2026-04-01", "no_budget"),
    out("job:26.205", "2026-10-20", "not_linked"),
]
RAKEN = {"state": "connected", "message": None, "as_of": "2026-11-18T07:31:00-06:00",
         "read_from": "2026-01-05", "through": "2026-11-17", "stale": False}
DATA = {"ok": True, "connected": True, "today": "2026-11-18", "raken": dict(RAKEN),
        "foremen": {"raken": RAKEN, "jobs": JOBS, "left_out": LEFT_OUT}}


def view(period, data=None):
    return run("out(P.foremenView(%s, %s))" % (json.dumps(data or DATA), json.dumps(period)))


def names(v):
    return [f["name"] for f in v["foremen"]]


def test_the_dropdown_offers_this_month_this_quarter_and_this_year_and_opens_on_this_year():
    got = run("out([P.FOREMEN_PERIODS, P.FOREMEN_PERIOD])")
    assert got == [[{"id": "month", "label": "This month"},
                    {"id": "quarter", "label": "This quarter"},
                    {"id": "year", "label": "This year"}], "year"]


def test_quarters_are_calendar_quarters_and_months_end_on_their_last_day():
    got = run('out([["month","2026-02-10"],["month","2028-02-10"],["quarter","2026-02-28"],'
              '["quarter","2026-04-01"],["quarter","2026-09-30"],["quarter","2026-12-31"],'
              '["year","2026-07-04"],["nonsense","2026-07-04"]]'
              '.map(([p, t]) => P.foremenSpan(p, t)))')
    assert got == [{"from": "2026-02-01", "to": "2026-02-28"},
                   {"from": "2028-02-01", "to": "2028-02-29"},
                   {"from": "2026-01-01", "to": "2026-03-31"},
                   {"from": "2026-04-01", "to": "2026-06-30"},
                   {"from": "2026-07-01", "to": "2026-09-30"},
                   {"from": "2026-10-01", "to": "2026-12-31"},
                   {"from": "2026-01-01", "to": "2026-12-31"},
                   {"from": "2026-01-01", "to": "2026-12-31"}]


def test_this_year_adds_up_each_foremans_jobs_and_sorts_by_percent_under_then_hours_then_name():
    v = view("year")
    # Sam 120/300 = 40%, Ana and Kim 40/100 = 40% (fewer Hours under, then by name),
    # Pat 410/1100 = 37%, Lee 50.2/250 = 20%.
    assert names(v) == ["Sam", "Ana", "Kim", "Pat", "Lee"]
    pat = v["foremen"][3]
    assert {k: pat[k] for k in ("name", "jobs", "under", "percent", "budget", "actual")} == {
        "name": "Pat", "jobs": "2 jobs", "under": "410 h", "percent": "37%",
        "budget": "1,100 h", "actual": "690 h"}
    assert v["foremen"][0]["jobs"] == "1 job"


def test_a_foremans_percent_under_is_total_hours_under_over_total_budget_never_an_average():
    """Pat's jobs are 40% and 10% under: an average would read 25%. 410 h of 1,100 h is 37%."""
    pat = next(f for f in view("year")["foremen"] if f["name"] == "Pat")
    assert pat["percent"] == "37%" and pat["percent"] != "25%"


def test_each_foremans_jobs_are_listed_under_it_by_percent_under_with_every_figure():
    pat = next(f for f in view("year")["foremen"] if f["name"] == "Pat")
    words = ("key", "number", "name", "deadline", "budget", "actual", "under", "percent")
    assert [{k: r[k] for k in words} for r in pat["rows"]] == [
        {"key": "job:26.102", "number": "26.102", "name": "Example 102",
         "deadline": "Fri, Aug 14, 2026", "budget": "1,000 h", "actual": "600 h",
         "under": "400 h", "percent": "40%"},
        {"key": "job:26.101", "number": "26.101", "name": "Example 101",
         "deadline": "Tue, Nov 10, 2026", "budget": "100 h", "actual": "90 h",
         "under": "10 h", "percent": "10%"},
    ]


# -- the bars (option A, 2026-12-16): the whole bar is the Budget, the fill the Actual hours ------
def bar(x):
    return [x["budget_h"], x["actual_h"], x["under_h"], x["fill"]]


def test_each_foreman_and_job_carries_its_hours_as_numbers_and_the_bars_fill_percent():
    """The words stay as they were; the bar needs the numbers: fill is Actual hours over Budget,
    as a percent to one decimal."""
    pat = next(f for f in view("year")["foremen"] if f["name"] == "Pat")
    assert bar(pat) == [1100, 690, 410, 62.7]                 # 690 / 1,100 = 62.7%
    assert [bar(r) for r in pat["rows"]] == [[1000, 600, 400, 60], [100, 90, 10, 90]]
    lee = view("month")["foremen"][1]                          # 49.8 of 50: 99.6%
    assert bar(lee) == [50, 49.8, 0.2, 99.6] and bar(lee["rows"][0]) == [50, 49.8, 0.2, 99.6]


def test_the_foreman_label_says_where_a_one_job_foremans_job_sits_and_where_more_jobs_go():
    """Option A: a one-job Foreman's job sits under their name in the same row (or card); only a
    Foreman with more jobs has a total and a row per job under it. The label says so."""
    tells = run('out(P.headingHelp("fm_foreman", null).tells)')
    assert "listed under it" not in tells
    assert tells == ("A Foreman with one job shows it under their name. With more, their figures"
                     " add up their jobs in the period and each job is listed under them.")


def test_the_fill_stays_between_none_and_the_whole_bar_and_a_missing_budget_has_no_fill():
    odd = [
        dict(job("job:26.111", "Ana", "2026-11-03", 100, 60), actual_hours=150),   # past Budget
        dict(job("job:26.112", "Bo", "2026-11-04", 100, 60), actual_hours=-5),     # below zero
        dict(job("job:26.113", "Cy", "2026-11-05", 100, 60), budget_hours=0),
        dict(job("job:26.114", "Di", "2026-11-06", 100, 60), budget_hours=None),
        dict(job("job:26.115", "Ed", "2026-11-07", 100, 60), actual_hours=None),
    ]
    d = dict(DATA, foremen=dict(DATA["foremen"], jobs=odd, left_out=[]))
    got = {f["name"]: (f["fill"], f["rows"][0]["fill"]) for f in view("month", d)["foremen"]}
    assert got == {"Ana": (100, 100), "Bo": (0, 0), "Cy": (0, 0), "Di": (0, 0), "Ed": (0, 0)}


def test_this_quarter_and_this_month_keep_only_the_jobs_whose_deadline_falls_in_them():
    q = view("quarter")
    assert names(q) == ["Lee", "Pat"]
    lee = q["foremen"][0]
    assert (lee["jobs"], lee["under"], lee["percent"]) == ("2 jobs", "50 h", "20%")
    assert [r["key"] for r in lee["rows"]] == ["job:26.103", "job:26.104"]
    m = view("month")
    assert names(m) == ["Pat", "Lee"]
    assert [[r["key"] for r in f["rows"]] for f in m["foremen"]] == [["job:26.101"],
                                                                     ["job:26.104"]]


def test_a_small_amount_above_zero_reads_less_than_one_never_zero():
    lee = view("month")["foremen"][1]
    assert (lee["under"], lee["percent"]) == ("<1 h", "<1%")
    assert (lee["rows"][0]["under"], lee["rows"][0]["percent"]) == ("<1 h", "<1%")


def test_the_left_out_counts_show_by_reason_for_the_period_picked():
    def counts(period):
        return [[x["label"], x["count"]] for x in view(period)["left_out"]]
    assert counts("year") == [["Has a Punch", "1 job"], ["Not linked to Raken", "1 job"],
                              ["No found or confirmed Budget", "2 jobs"],
                              ["Budget still being read", "1 job"]]
    assert counts("quarter") == [["Has a Punch", "1 job"], ["Not linked to Raken", "1 job"],
                                 ["No found or confirmed Budget", "1 job"]]
    assert counts("month") == [["Has a Punch", "1 job"],
                               ["No found or confirmed Budget", "1 job"]]


def test_every_reason_the_server_names_has_its_own_line_in_the_servers_order():
    """The reasons are pva_foremen.py's; the page names each once, so a reason added on one side
    only fails here instead of being dropped from the counts."""
    import pva_foremen
    got = run("out(P.FOREMEN_REASONS)")
    assert [r["id"] for r in got] == list(pva_foremen.REASONS)
    assert [r["label"] for r in got] == [
        "Has a Punch", "Not linked to Raken", "No found or confirmed Budget",
        "Budget still being read", "Actual hours not read yet", "No Foreman named"]
    every = [out("job:26.3%02d" % i, "2026-11-0%d" % (i + 1), r["id"])
             for i, r in enumerate(got)]
    d = dict(DATA, foremen=dict(DATA["foremen"], jobs=[], left_out=every))
    assert [x["label"] for x in view("month", d)["left_out"]] == [r["label"] for r in got]


def test_an_empty_period_says_so_plainly():
    d = dict(DATA, today="2026-12-02")             # nothing has a Deadline in December
    v = view("month", d)
    assert v["foremen"] == [] and v["left_out"] == []
    assert v["empty"] == "No finished job came in under budget this month."
    assert v["left_out_empty"] == "No job was left out this month."
    assert view("year")["empty"] == ""


def test_the_period_follows_the_servers_central_today_not_the_computers_clock():
    """The dev box runs thirteen hours ahead of Central: the server's `today` decides the month."""
    d = dict(DATA, today="2026-10-31")
    assert names(view("month", d)) == ["Lee"]


def test_raken_not_read_yet_or_not_readable_is_a_plain_message():
    def state(raken, **extra):
        d = dict(DATA, foremen=dict(DATA["foremen"], raken=raken, jobs=[], left_out=[]), **extra)
        return run("out(P.foremenState(%s))" % json.dumps(d))
    got = state({"state": "not_refreshed", "message": None, "as_of": None})
    assert got["show"] is False
    assert got["title"] == "Raken has not been read yet"
    assert "7:30 AM Central" in got["text"] and "Refresh now" in got["text"]
    got = state({"state": "unreachable", "message": "Raken calls for today are used up.",
                 "as_of": None})
    assert (got["show"], got["title"], got["text"]) == (
        False, "Raken can't be read just now", "Raken calls for today are used up.")
    got = state({"state": "not_connected", "message": "Raken is not connected.", "as_of": None})
    assert (got["show"], got["title"], got["text"]) == (
        False, "Raken is not connected yet", "Raken is not connected.")
    shown = run("out(P.foremenState(%s))" % json.dumps(DATA))
    assert shown["show"] is True and shown["notice"] == ""
    stale = dict(RAKEN, stale=True, message="Raken has more time cards than one refresh reads.")
    d = dict(DATA, foremen=dict(DATA["foremen"], raken=stale))
    assert run("out(P.foremenState(%s))" % json.dumps(d))["notice"] == (
        "Raken has more time cards than one refresh reads.")


def test_figures_the_server_could_not_work_out_say_so_rather_than_no_job_under_budget():
    """pva_foremen.unavailable() sends no job and its one sentence: the tab must not read that as
    "No finished job came in under budget"."""
    import pva_foremen
    import raken_actuals
    got = run("out([P.FOREMEN_NOT_BUILT, P.FOREMEN_READ])")
    assert got == [pva_foremen.ERR_BUILD, raken_actuals.STATE_CONNECTED]
    side = {"raken": dict(RAKEN), "read": True, "jobs": {}}
    d = dict(DATA, foremen=pva_foremen.unavailable(side))
    state = run("out(P.foremenState(%s))" % json.dumps(d))
    assert (state["show"], state["title"]) == (False, "Couldn't work out the Foremen figures")


def test_the_as_of_time_reads_as_on_plan_vs_actual():
    got = run("out([P.foremenAsOf(%s), P.asOfText(%s)])" % (json.dumps(DATA), json.dumps(DATA)))
    assert got[0] == got[1] and got[0].startswith("Raken as of Nov 18") and "(Central)" in got[0]


def test_a_calendar_that_could_not_be_read_says_so_rather_than_no_job_under_budget():
    """The Google calendar read failed with no copy saved: the server sends its plain error and a
    Foremen block with no job and no job left out. The tab must say the calendar couldn't be read,
    never "No finished job came in under budget" (stories 44 and 45)."""
    err = "Google Calendar didn't answer just now. It will try again in a few minutes."
    d = dict(DATA, projects=[], error=err,
             foremen=dict(DATA["foremen"], jobs=[], left_out=[]))
    got = run("out(P.foremenState(%s))" % json.dumps(d))
    assert (got["show"], got["title"], got["text"]) == (
        False, "Couldn't read the Treadwell Projects calendar", err)
    d = dict(d, foremen=None)
    got = run("out(P.foremenState(%s))" % json.dumps(d))
    assert (got["show"], got["title"]) == (False, "Couldn't read the Treadwell Projects calendar")


def test_figures_from_the_last_copy_of_the_calendar_say_so():
    d = dict(DATA, stale=True, fetched_at="2026-11-18T06:05:00-06:00")
    got = run("out(P.foremenState(%s))" % json.dumps(d))
    assert got["show"] is True
    assert got["notice"].startswith("Showing the last copy from Nov 18")
    assert "(Central)" in got["notice"]
    d = dict(DATA, stale=True, fetched_at=None)
    assert run("out(P.foremenState(%s))" % json.dumps(d))["notice"] == (
        "Showing the last copy of the calendar.")


def test_the_calendars_error_and_notice_ride_along_when_the_figures_still_show():
    d = dict(DATA, error="One month of the calendar couldn't be read.",
             notice="Some events were left out.")
    got = run("out(P.foremenState(%s))" % json.dumps(d))
    assert got["show"] is True
    assert got["notice"] == "One month of the calendar couldn't be read. Some events were left out."


def test_before_rakens_first_read_the_as_of_line_never_asks_for_a_button_the_tab_lacks():
    """The Foremen tab has no Refresh now; its state box already says where to press it."""
    raken = {"state": "not_refreshed", "message": None, "as_of": None}
    d = dict(DATA, raken=dict(raken), foremen=dict(DATA["foremen"], raken=raken, jobs=[],
                                                   left_out=[]))
    assert run("out(P.foremenAsOf(%s))" % json.dumps(d)) == ""


# -- fixing a missing Budget from the Foremen tab (#953) ------------------------------------------
SUGGESTED = {"state": "suggested", "how": None, "budgeted_hours": None, "estimates": [],
             "suggestion": {"id": "d-9", "name": "Example Grange Hall", "job_number": "",
                            "man_hours": 90, "score": 0.82},
             "reason": None, "key": "job:26.203"}
NO_ESTIMATE = {"state": "none", "how": None, "budgeted_hours": None, "estimates": [],
               "suggestion": None, "reason": "no_estimate", "key": "job:26.204"}


def no_budget_data():
    left = [dict(x) for x in LEFT_OUT]
    for x in left:
        if x["key"] == "job:26.203":
            x.update(budget=SUGGESTED, work_type="Epoxy")
        if x["key"] == "job:26.204":
            x.update(budget=NO_ESTIMATE, work_type="Polish")
    return dict(DATA, foremen=dict(DATA["foremen"], left_out=left))


def no_budget(period, admin):
    return run("out(P.foremenNoBudget(%s, %s, %s))" % (
        json.dumps(no_budget_data()), json.dumps(period), json.dumps(admin)))


def test_the_no_budget_count_opens_a_list_of_its_jobs_with_number_name_deadline_and_why():
    got = no_budget("year", False)
    assert [{k: r[k] for k in ("key", "number", "name", "deadline", "why")} for r in got] == [
        {"key": "job:26.203", "number": "26.203", "name": "Left 203",
         "deadline": "Thu, Nov 12, 2026", "why": ""},   # no suggestion comes from Raken (#1165)
        {"key": "job:26.204", "number": "26.204", "name": "Left 204",
         "deadline": "Wed, Apr 1, 2026", "why": "No budget in Raken"},
    ]
    assert [r["key"] for r in no_budget("quarter", False)] == ["job:26.203"]
    assert no_budget("month", False)[0]["work_type"] == "Epoxy"


def test_an_admin_gets_yes_and_pick_another_on_a_suggestion_and_pick_one_on_none():
    sug, none = no_budget("year", True)
    assert (sug["box"]["line"], sug["box"]["actions"], sug["box"]["pick_label"]) == (
        "Is this the estimate?", ["confirm", "pick"], "Pick another")
    est = sug["box"]["suggestion"]
    assert (sug["box"]["key"], est["id"], est["hours"]) == ("job:26.203", "d-9", "90 man-hours")
    assert (none["box"]["actions"], none["box"]["pick_label"], none["box"]["key"]) == (
        ["pick"], "Pick one", "job:26.204")


def test_someone_not_an_admin_reads_the_same_list_with_no_buttons():
    sug, none = no_budget("year", False)
    assert sug["box"]["actions"] == [] and none["box"]["actions"] == []
    assert sug["box"]["line"] == "An estimate waits for an admin to confirm it."
    assert sug["box"]["suggestion"]["name"] == "Example Grange Hall"


def test_a_job_left_out_for_another_reason_is_never_on_the_no_budget_list():
    keys = [r["key"] for r in no_budget("year", True)]
    assert "job:26.202" not in keys and "job:26.201" not in keys
