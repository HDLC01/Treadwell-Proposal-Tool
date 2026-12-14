"""How far off a job is, and how its numbers are worked out, as the page words them (under node).

Hanz, 2026-12-04:
  * a column right after Status, "How far off": Behind reads "9% behind · 48 h", Over budget
    "4% over · 23 h", a job with both shows both (one per line, in the status chips' order),
    anything else a dash. Whole percents and whole hours; a tiny value above zero reads "<1%" or
    "<1 h", never "0%". The numbers are the server's (row.raken.how_far_off): the page only words
    them, so it and the Download agree;
  * "How these numbers are worked out", at the bottom of a job's detail: one plain line per figure
    with that job's own numbers plugged in, built ONLY from numbers the server sent for the row
    (each bar's own figures and the row's totals), so the working can never disagree with the
    figures. Dates in Central, no em dashes. Hours in the working show at the server's own
    precision (up to two decimals), so every sum shown adds up (review, 2026-12-04: "400 budgeted
    - 395 projected = +4" did not);
  * a job with a Punch is left out: the footer says how many, a Punch that matches no job counted
    apart (it is not a job), and the Schedule's details panel says why one of their bars has no row.

Hand-worked expected values from made-up rows. PUBLIC REPO: every job and number is made up.
"""
import json

from test_project_calendar_core_js import run

DATA = {"hours_per_workday": 8, "so_far_through": "2026-12-02", "window_days": 14}


def bar(eid, so_far, crew, planned, ahead, hours_ahead):
    return {"id": eid, "workdays_so_far": so_far, "crew_size": crew,
            "planned_hours_so_far": planned, "workdays_ahead": ahead, "hours_ahead": hours_ahead}


def behind(missed, booked, percent, hours, by_crew, no_crew=0):
    return {"days_missed": missed, "days_booked": booked, "percent": percent, "hours": hours,
            "by_crew": [{"days": d, "crew": c, "hours": h} for d, c, h in by_crew],
            "days_no_crew": no_crew}


def over(budgeted, projected, percent, hours):
    return {"budgeted_hours": budgeted, "projected_total_hours": projected, "percent": percent,
            "hours": hours}


# A library job, Behind and Over budget: 33 days so far x 2 x 8 = 528 planned; 470.4 Actual + 7
# days left x 2 x 8 = 582.4 projected against 560 budgeted; 3 of 33 booked days missed.
LIBRARY = {
    "key": "job:24.217", "job_number": "24.217", "name": "Example Library",
    "workdays_so_far": 33, "planned_hours": 528, "planned_hours_ahead": 112,
    "mobilizations": [bar("m1", 33, 2, 528, 7, 112)], "punches": [],
    "statuses": ["behind", "over_budget"],
    "budget": {"state": "found", "how": "job_number", "budgeted_hours": 560,
               "estimates": [{"id": "d-1", "name": "Example Library", "job_number": "24.217",
                              "man_hours": 560}]},
    "raken": {"state": "linked", "days_booked": 33, "days_clocked": 30, "actual_hours": 470.4,
              "through": "2026-12-02", "not_read_hours": 0, "projected_total_hours": 582.4,
              "budget": "shown", "budgeted_hours": 560, "over_under": -22.4,
              "how_far_off": {"behind": behind(3, 33, 9.09, 48, [(3, 2, 48)]),
                              "over_budget": over(560, 582.4, 4.0, 22.4)}},
}


def call(fn, row, data=DATA):
    return run("out(P.%s(%s, %s))" % (fn, json.dumps(row), json.dumps(data)))


def with_raken(**raken):
    row = json.loads(json.dumps(LIBRARY))
    row["raken"].update(raken)
    return row


# ── How far off ──────────────────────────────────────────────────────────────
def test_a_job_behind_and_over_budget_shows_both_in_the_chips_order():
    assert call("howFarOff", LIBRARY) == [
        {"id": "behind", "text": "9% behind · 48 h"},
        {"id": "over_budget", "text": "4% over · 22 h"}]


def test_both_flags_keep_the_chips_order_whatever_order_the_server_sent():
    row = json.loads(json.dumps(LIBRARY))
    row["statuses"] = ["over_budget", "behind"]
    row["raken"]["how_far_off"] = {"over_budget": over(560, 582.4, 4.0, 22.4),
                                   "behind": behind(3, 33, 9.09, 48, [(3, 2, 48)])}
    assert [x["id"] for x in call("howFarOff", row)] == ["behind", "over_budget"]


def test_a_tiny_value_above_zero_reads_under_1_never_0():
    row = with_raken(how_far_off={"behind": None, "over_budget": over(39.9, 40, 0.25, 0.1)})
    row["statuses"] = ["over_budget"]
    assert call("howFarOff", row) == [{"id": "over_budget", "text": "<1% over · <1 h"}]
    row = with_raken(how_far_off={"behind": behind(1, 250, 0.4, 16, [(1, 2, 16)]),
                                  "over_budget": None})
    row["statuses"] = ["behind"]
    assert call("howFarOff", row) == [{"id": "behind", "text": "<1% behind · 16 h"}]


def test_whole_percents_and_whole_hours_with_thousands():
    row = with_raken(how_far_off={"behind": None,
                                  "over_budget": over(1000, 2234.6, 123.46, 1234.6)})
    row["statuses"] = ["over_budget"]
    assert call("howFarOff", row) == [{"id": "over_budget", "text": "123% over · 1,235 h"}]


def test_an_overrun_with_no_percent_reads_its_hours_only():
    """Budgeted hours of 0 give no percent (the server sends None): "12 h over", never
    "over · 12 h"."""
    row = with_raken(how_far_off={"behind": None, "over_budget": over(0, 12, None, 12)})
    row["statuses"] = ["over_budget"]
    assert call("howFarOff", row) == [{"id": "over_budget", "text": "12 h over"}]


def test_a_behind_job_whose_missed_days_had_no_crew_size_reads_0_h():
    row = with_raken(how_far_off={"behind": behind(2, 2, 100, 0, [], 2), "over_budget": None})
    row["statuses"] = ["behind"]
    assert call("howFarOff", row) == [{"id": "behind", "text": "100% behind · 0 h"}]


def test_any_other_job_has_nothing_so_the_page_draws_a_dash():
    on_plan = with_raken(how_far_off={"behind": None, "over_budget": None})
    on_plan["statuses"] = ["on_plan"]
    not_linked = {"key": "job:26.606", "statuses": ["not_linked"],
                  "raken": {"state": "not_linked", "reason": "no_raken_project"}}
    not_read = {"key": "job:26.607", "statuses": [], "raken": {"state": "not_connected"}}
    stale_flag = with_raken()          # numbers sent, but the row is no longer flagged
    stale_flag["statuses"] = ["on_plan"]
    assert [call("howFarOff", r) for r in (on_plan, not_linked, not_read, stale_flag)] == [
        [], [], [], []]


# ── How these numbers are worked out ─────────────────────────────────────────
def test_the_working_for_a_job_behind_and_over_budget():
    assert call("workingLines", LIBRARY) == [
        "Budgeted hours so far = 33 days x 2 crew x 8 h = 528",
        "Projected total hours = 470.4 actual + 7 days left x 2 crew x 8 h = 582.4",
        "Over/under = 560 budgeted - 582.4 projected = −22.4 h",
        "Behind = 3 missed of 33 booked = 9%; 3 days x 2 crew x 8 h = 48 h",
        "Over budget = 582.4 projected - 560 budgeted = 22.4 h; 22.4 of 560 = 4%",
        "Actual workdays = 30 of 33 booked weekdays so far (through Dec 2)",
        "Actual hours = 470.4, from Raken time cards through Dec 2",
        "Budgeted hours = 560, from the estimate Example Library",
    ]


# A made-up job with quarter hours and a budget in tenths. By hand: 227.25 Actual + 7 days left x
# 3 crew x 8 h (168) = 395.25 projected; 399.65 budgeted - 395.25 = +4.4. Rounded to whole hours
# that would read "400 budgeted - 395 projected = +4", which does not add up.
ANNEX = {
    "key": "job:26.611", "job_number": "26.611", "name": "Example Annex",
    "workdays_so_far": 10, "planned_hours": 240, "planned_hours_ahead": 168,
    "mobilizations": [bar("a1", 10, 3, 240, 7, 168)], "punches": [], "statuses": ["on_plan"],
    "budget": {"state": "found", "how": "job_number", "budgeted_hours": 399.65,
               "estimates": [{"id": "d-2", "name": "Example Annex", "job_number": "26.611",
                              "man_hours": 399.65}]},
    "raken": {"state": "linked", "days_booked": 10, "days_clocked": 10, "actual_hours": 227.25,
              "through": "2026-12-02", "not_read_hours": 0, "projected_total_hours": 395.25,
              "budget": "shown", "budgeted_hours": 399.65, "over_under": 4.4,
              "how_far_off": {"behind": None, "over_budget": None}},
}


def adds_up(line):
    """The arithmetic a working line shows, checked: "a actual + ... = c" and "a budgeted -
    b projected = c" with every number as printed."""
    def num(s):
        return float(s.replace(",", "").replace("−", "-").replace("+", "").replace(" h", ""))
    left, right = line.split(" = ", 1)[1].rsplit(" = ", 1)
    if " budgeted - " in left:
        a, b = left.split(" budgeted - ")
        return abs(num(a) - num(b.replace(" projected", "")) - num(right)) < 1e-9
    a, rest = left.split(" actual + ")
    return abs(num(a) + 168 - num(right)) < 1e-9


def test_the_working_shows_hours_at_the_servers_precision_so_every_sum_adds_up():
    lines = call("workingLines", ANNEX)
    assert lines[1] == "Projected total hours = 227.25 actual + 7 days left x 3 crew x 8 h = 395.25"
    assert lines[2] == "Over/under = 399.65 budgeted - 395.25 projected = +4.4 h"
    assert lines[4] == "Actual hours = 227.25, from Raken time cards through Dec 2"
    assert lines[5] == "Budgeted hours = 399.65, from the estimate Example Annex"
    assert adds_up(lines[1]) and adds_up(lines[2])


def test_over_under_and_over_budget_write_the_same_figure_the_same_way():
    """Both lines name Projected and Budgeted hours: one way of writing each (review, 2026-12-04).
    By hand: 395.25 - 380.5 = 14.75 over, 14.75 / 380.5 = 3.88% -> 4%; 1,234.5 keeps its comma."""
    row = json.loads(json.dumps(ANNEX))
    row["statuses"] = ["over_budget"]
    row["budget"]["budgeted_hours"] = row["budget"]["estimates"][0]["man_hours"] = 380.5
    row["raken"].update(budgeted_hours=380.5, over_under=-14.75,
                        how_far_off={"behind": None,
                                     "over_budget": over(380.5, 395.25, 3.88, 14.75)})
    lines = call("workingLines", row)
    assert lines[2] == "Over/under = 380.5 budgeted - 395.25 projected = −14.75 h"
    assert lines[3] == ("Over budget = 395.25 projected - 380.5 budgeted = 14.75 h;"
                        " 14.75 of 380.5 = 4%")
    row["raken"].update(actual_hours=1066.5, projected_total_hours=1234.5)
    assert call("workingLines", row)[1] == (
        "Projected total hours = 1,066.5 actual + 7 days left x 3 crew x 8 h = 1,234.5")


def test_several_bars_give_one_term_each_then_the_servers_sum():
    row = {"key": "job:26.604", "job_number": "26.604", "planned_hours": 144,
           "planned_hours_ahead": 96, "statuses": ["behind"],
           "mobilizations": [bar("b1", 5, 2, 80, 0, 0), bar("b2", 2, 4, 64, 3, 96)],
           "punches": [], "budget": {"state": "none", "reason": "no_estimate"},
           "raken": {"state": "linked", "days_booked": 7, "days_clocked": 5, "actual_hours": 40,
                     "through": "2026-11-17", "not_read_hours": 0,
                     "projected_total_hours": 136, "budget": "none", "budgeted_hours": None,
                     "over_under": None,
                     "how_far_off": {"behind": behind(2, 7, 28.57, 48, [(1, 2, 16), (1, 4, 32)]),
                                     "over_budget": None}}}
    assert call("workingLines", row) == [
        "Budgeted hours so far = 5 days x 2 crew x 8 h + 2 days x 4 crew x 8 h = 144",
        "Projected total hours = 40 actual + 3 days left x 4 crew x 8 h = 136",
        "Behind = 2 missed of 7 booked = 29%; 1 day x 2 crew x 8 h + 1 day x 4 crew x 8 h = 48 h",
        "Actual workdays = 5 of 7 booked weekdays so far (through Nov 17)",
        "Actual hours = 40, from Raken time cards through Nov 17",
    ]


def test_the_working_takes_every_total_from_the_server_never_adds_it_up_itself():
    """Made-up totals that are NOT the sum of the terms: the working must still end on the
    server's figures, the ones the list and the pairs show."""
    row = with_raken(projected_total_hours=600, over_under=-40,
                     how_far_off={"behind": behind(3, 33, 9.09, 50, [(3, 2, 48)]),
                                  "over_budget": over(560, 600, 7.14, 40)})
    row["planned_hours"] = 530
    lines = call("workingLines", row)
    assert lines[0] == "Budgeted hours so far = 33 days x 2 crew x 8 h = 530"
    assert lines[1] == "Projected total hours = 470.4 actual + 7 days left x 2 crew x 8 h = 600"
    assert lines[2] == "Over/under = 560 budgeted - 600 projected = −40 h"
    assert lines[3] == "Behind = 3 missed of 33 booked = 9%; 3 days x 2 crew x 8 h = 50 h"
    assert lines[4] == "Over budget = 600 projected - 560 budgeted = 40 h; 40 of 560 = 7%"


def test_the_hours_a_day_in_the_working_are_the_servers():
    assert call("workingLines", LIBRARY, dict(DATA, hours_per_workday=9))[0] \
        == "Budgeted hours so far = 33 days x 2 crew x 9 h = 528"


def test_days_raken_has_not_read_yet_and_a_job_with_nothing_ahead():
    row = with_raken(not_read_hours=48, projected_total_hours=630.4)
    assert call("workingLines", row)[1] == (
        "Projected total hours = 470.4 actual + 7 days left x 2 crew x 8 h"
        " + 48 h booked before today that Raken has not read yet = 630.4")
    row = with_raken(projected_total_hours=470.4)
    row["mobilizations"] = [bar("m1", 33, 2, 528, 0, 0)]
    assert call("workingLines", row)[1] == (
        "Projected total hours = 470.4 actual + nothing left on the calendar = 470.4")


# ── the Recent crew (#936) ────────────────────────────────────────────────────
def recent(crew, days, calendar_crew, bar_id, ahead, hours):
    return {"crew": crew, "days": days, "calendar_crew": calendar_crew, "bar": bar_id,
            "workdays_ahead": ahead, "hours_ahead": hours}


def test_the_running_bars_days_left_use_the_recent_crew_and_the_working_says_why():
    """2.6 people on site over the last 5 Actual workdays, 2 on the calendar: the running bar's
    7 days left count at 2.6, 470.4 + 7 x 2.6 x 8 = 616, and one plain line says why."""
    row = with_raken(projected_total_hours=616, over_under=-56,
                     recent_crew=recent(2.6, 5, 2, "m1", 7, 145.6))
    row["mobilizations"][0]["last_day"] = "2026-12-11"
    lines = call("workingLines", row)
    assert lines[1] == "Projected total hours = 470.4 actual + 7 days left x 2.6 crew x 8 h = 616"
    assert lines[2] == ("The 7 days left through Dec 11 use 2.6 people, the Recent crew over the"
                        " last 5 Actual workdays this bar ran alone, not the 2 on the calendar.")
    assert lines[3] == "Over/under = 560 budgeted - 616 projected = −56 h"


def test_only_the_running_bar_uses_the_recent_crew_a_later_bar_keeps_its_own():
    row = with_raken(actual_hours=152, projected_total_hours=272,
                     recent_crew=recent(3, 3, 2, "m1", 3, 72))
    row["mobilizations"] = [bar("m1", 7, 2, 112, 3, 48), bar("p2", 0, 2, 0, 3, 48)]
    lines = call("workingLines", row)
    assert lines[1] == ("Projected total hours = 152 actual + 3 days left x 3 crew x 8 h"
                        " + 3 days left x 2 crew x 8 h = 272")
    assert lines[2] == ("The 3 days left use 3 people, the Recent crew over the last 3 Actual"
                        " workdays this bar ran alone, not the 2 on the calendar.")


def test_the_working_prints_the_servers_rounded_crew():
    row = with_raken(projected_total_hours=599.2, recent_crew=recent(2.3, 4, 2, "m1", 7, 128.8))
    lines = call("workingLines", row)
    assert lines[1] == "Projected total hours = 470.4 actual + 7 days left x 2.3 crew x 8 h = 599.2"
    assert lines[2].startswith("The 7 days left use 2.3 people, the Recent crew over the last 4"
                               " Actual workdays this bar ran alone")


def test_one_person_on_site_reads_as_one_person():
    row = with_raken(projected_total_hours=526.4, recent_crew=recent(1, 5, 2, "m1", 7, 56))
    assert call("workingLines", row)[2] == (
        "The 7 days left use 1 person, the Recent crew over the last 5 Actual workdays this bar"
        " ran alone, not the 2 on the calendar.")


def test_with_no_recent_crew_the_working_says_nothing_more():
    lines = call("workingLines", with_raken(recent_crew=None))
    assert lines[1] == "Projected total hours = 470.4 actual + 7 days left x 2 crew x 8 h = 582.4"
    assert not [x for x in lines if "Actual crew size" in x]


def test_a_bar_with_no_crew_size_adds_nothing_and_says_so():
    row = {"key": "job:26.605", "planned_hours": 0, "statuses": ["behind"],
           "mobilizations": [bar("s", 2, None, None, 3, None)], "punches": [],
           "budget": {"state": "none", "reason": "no_estimate"},
           "raken": {"state": "linked", "days_booked": 2, "days_clocked": 0, "actual_hours": 0,
                     "through": "2026-11-17", "not_read_hours": 0, "projected_total_hours": 0,
                     "budget": "none", "budgeted_hours": None, "over_under": None,
                     "how_far_off": {"behind": behind(2, 2, 100, 0, [], 2),
                                     "over_budget": None}}}
    assert call("workingLines", row)[:3] == [
        "Budgeted hours so far = 0 (2 days on a bar with no Crew size add nothing)",
        "Projected total hours = 0 actual + nothing left on the calendar = 0"
        " (3 days on a bar with no Crew size add nothing)",
        "Behind = 2 missed of 2 booked = 100%; 0 h (2 missed days have no Crew size and add"
        " nothing)",
    ]


def test_a_job_not_linked_shows_only_what_the_calendar_and_its_estimate_give():
    row = {"key": "job:26.606", "planned_hours": 32, "statuses": ["not_linked"],
           "mobilizations": [bar("y", 2, 2, 32, 3, 48)], "punches": [],
           "budget": {"state": "found", "how": "name", "budgeted_hours": 400, "estimates": [
               {"id": "d-1", "name": "Example Yard Base", "job_number": "", "man_hours": 300},
               {"id": "dropbox:id:y", "name": "Example Yard", "job_number": "", "man_hours": 100,
                "source": "dropbox", "file": "$ estimate sheet - Example Yard.xlsx"}]},
           "raken": {"state": "not_linked", "reason": "no_raken_project"}}
    assert call("workingLines", row) == [
        "Budgeted hours so far = 2 days x 2 crew x 8 h = 32",
        "Budgeted hours = 300 + 100 = 400, from the estimate Example Yard Base and the Dropbox"
        " workbook $ estimate sheet - Example Yard.xlsx",
    ]


def test_no_line_has_an_em_dash_and_every_date_is_a_central_day():
    lines = call("workingLines", LIBRARY)
    assert not [x for x in lines if "—" in x or "–" in x]
    assert [x for x in lines if "Dec 2" in x] and not [x for x in lines if "2026-12-02" in x]


# ── punch jobs left out ──────────────────────────────────────────────────────
def test_the_footer_says_how_many_punch_jobs_are_left_out():
    got = run("out([%s].map((n) => P.pvaFootText({hours_per_workday: 8, punch_left_out: n})))"
              % "2, 1, 0, null")
    assert got[0].endswith(" 2 jobs with a Punch are left out.")
    assert got[1].endswith(" 1 job with a Punch is left out.")
    assert "Punch" not in got[2] and "Punch" not in got[3]


def test_a_punch_that_matches_no_job_is_counted_apart_from_the_jobs():
    """A Punch the calendar matches to no job is not a job with a Punch (review, 2026-12-04): the
    footer counts it on its own, so "2 jobs" never means one job and one stray Punch."""
    got = run("out([[1, 1], [0, 1], [0, 2], [2, 0]].map(([j, a]) => P.pvaFootText("
              "{hours_per_workday: 8, punch_left_out: j, punch_alone_left_out: a})))")
    assert got[0].endswith(" 1 job with a Punch is left out. 1 Punch that matches no job is"
                           " left out.")
    assert got[1].endswith("Dropbox. 1 Punch that matches no job is left out.")
    assert got[2].endswith("Dropbox. 2 Punches that match no job are left out.")
    assert got[3].endswith(" 2 jobs with a Punch are left out.")


def test_the_footer_says_projected_hours_take_the_plan_from_the_day_after_rakens_last_read():
    got = run("out(P.pvaFootText({hours_per_workday: 8}))")
    assert ("Projected total hours = Actual hours + Workdays after Raken's last read × Crew size"
            " × 8.") in got


def test_a_bar_of_a_punch_job_says_why_it_has_no_row():
    data = {"window_days": 14, "projects": [], "punch_left_out_ids": ["w1", "w2"]}
    assert run("out([P.notInPvaLine(%s, \"w2\"), P.notInPvaLine(%s, \"zz\")])"
               % (json.dumps(data), json.dumps(data))) == [
        "Not in Plan vs Actual: a job with a Punch is left out",
        "Not in Plan vs Actual: outside the 14-day window"]


# ── Projected additional hours (Hanz, 2026-12-14) ────────────────────────────
# Actual hours + Projected additional hours = Projected total hours. The server sends the figure
# (raken.projected_additional_hours); the working writes the hours still to come, the same terms
# the Projected total hours line adds to the Actual hours, ending on the server's figure.
def test_the_working_says_how_the_projected_additional_hours_are_made():
    row = with_raken(projected_additional_hours=112)
    lines = call("workingLines", row)
    assert lines[1] == "Projected total hours = 470.4 actual + 7 days left x 2 crew x 8 h = 582.4"
    assert lines[2] == "Projected additional hours = 7 days left x 2 crew x 8 h = 112"
    assert lines[3] == "Over/under = 560 budgeted - 582.4 projected = −22.4 h"


def test_projected_additional_hours_count_the_days_raken_has_not_read_and_the_recent_crew():
    row = with_raken(not_read_hours=48, projected_total_hours=630.4,
                     projected_additional_hours=160)
    assert call("workingLines", row)[2] == (
        "Projected additional hours = 7 days left x 2 crew x 8 h"
        " + 48 h booked before today that Raken has not read yet = 160")
    row = with_raken(projected_total_hours=616, projected_additional_hours=145.6, over_under=-56,
                     recent_crew=recent(2.6, 5, 2, "m1", 7, 145.6))
    lines = call("workingLines", row)
    assert lines[2] == "Projected additional hours = 7 days left x 2.6 crew x 8 h = 145.6"
    assert lines[3].startswith("The 7 days left use 2.6 people, the Recent crew")


def test_a_finished_job_has_no_projected_additional_hours_left():
    row = with_raken(projected_total_hours=470.4, projected_additional_hours=0)
    row["mobilizations"] = [bar("m1", 33, 2, 528, 0, 0)]
    assert call("workingLines", row)[2] == (
        "Projected additional hours = nothing left on the calendar = 0")


def test_the_no_crew_size_note_shows_once_on_the_projected_total_hours_line():
    """Days on a bar with no Crew size are noted on the Projected total hours line only: the
    Projected additional hours line beside it repeats the same terms, not the note."""
    row = {"key": "job:26.605", "planned_hours": 0, "statuses": ["behind"],
           "mobilizations": [bar("s", 2, None, None, 3, None)], "punches": [],
           "budget": {"state": "none", "reason": "no_estimate"},
           "raken": {"state": "linked", "days_booked": 2, "days_clocked": 0, "actual_hours": 0,
                     "through": "2026-11-17", "not_read_hours": 0, "projected_total_hours": 0,
                     "projected_additional_hours": 0, "budget": "none", "budgeted_hours": None,
                     "over_under": None,
                     "how_far_off": {"behind": behind(2, 2, 100, 0, [], 2),
                                     "over_budget": None}}}
    lines = call("workingLines", row)
    assert lines[1:3] == [
        "Projected total hours = 0 actual + nothing left on the calendar = 0"
        " (3 days on a bar with no Crew size add nothing)",
        "Projected additional hours = nothing left on the calendar = 0",
    ]
    assert len([x for x in lines if "3 days on a bar with no Crew size" in x]) == 1


def test_no_projected_additional_hours_line_without_the_figure():
    """A row the server sent no figure for (an older response, or no projection) says nothing."""
    assert not [x for x in call("workingLines", LIBRARY) if "additional" in x]
    row = with_raken(projected_total_hours=None, projected_additional_hours=None)
    assert not [x for x in call("workingLines", row) if "Projected" in x]
