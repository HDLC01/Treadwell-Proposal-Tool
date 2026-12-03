"""Project Analytics: the Hours a day as a range (#896) on the page's core, exercised under node.

frontend/js/project-calendar-core.js words what the server worked out (backend/plan_vs_actual.py,
backend/raken_actuals.py; the server side is test_pva_hours_range.py):

  * a range reads "low to high" ("144 to 168"), one figure when both ends read the same;
    Over/under reads "+6 to −18 h", one figure the same way;
  * the Might go over chip and count, in the order Not linked, Behind, Over budget, Might go over,
    On plan for chips, and On plan, Behind, Over budget, Might go over, Not linked for counts; it
    filters like the other counts;
  * the range the figures were worked out at is named beside them ("at 8 to 10 hours a day");
  * a row sent without its high end (an older response) reads as one figure.

Run the way test_project_calendar_core_js.py runs the module. Every figure is made up.
"""
import json

from test_project_calendar_core_js import BUDGETED, DAYS, PROJECTS, SUMMARY, _pva_js, run

DASH = "—"
MINUS = "−"


def test_a_range_reads_low_to_high_and_one_figure_when_both_ends_read_the_same():
    got = run('out([P.rangeLabel(144, 168), P.rangeLabel(1330, 1662.5), P.rangeLabel(48, 48),'
              ' P.rangeLabel(48.2, 47.9), P.rangeLabel(48, null), P.rangeLabel(null, 60),'
              ' P.rangeLabel(null, null), P.rangeLabel(16.5, 20.25, P.decLabel)])')
    assert got == ["144 to 168", "1,330 to 1,663", "48", "48", "48", DASH, DASH, "16.5 to 20.3"]


def test_over_under_reads_at_both_ends_with_one_unit():
    got = run('out([P.overUnderRange(6, -18), P.overUnderRange(-4, -28), P.overUnderRange(56, 32),'
              ' P.overUnderRange(5, 5), P.overUnderRange(0, -24), P.overUnderRange(12, null),'
              ' P.overUnderRange(null, null), P.overUnderRange(0.3, -0.4)])')
    assert got == ["+6 to " + MINUS + "18 h", MINUS + "4 to " + MINUS + "28 h", "+56 to +32 h",
                   "+5 h", "0 to " + MINUS + "24 h", "+12 h", DASH,
                   "+<1 to " + MINUS + "<1 h"]


def test_the_range_used_is_named_from_the_servers_hours_a_day():
    got = run('out([P.hoursAtText({hours_a_day: {low: 8, high: 10}}),'
              ' P.hoursAtText({hours_a_day: {low: 9, high: 9}}),'
              ' P.hoursAtText({hours_a_day: {low: 10, high: 8}}),'
              ' P.hoursAtText({hours_a_day: {low: "8", high: 10}}),'
              ' P.hoursAtText({}), P.hoursAtText(null)])')
    assert got == ["at 8 to 10 hours a day", "at 9 hours a day", "", "", "", ""]


def test_the_budget_pair_shows_both_ends_and_flags_might_go_over_softly():
    """Library: 144 to 168 against 150, +6 to -18: Might go over, not over. Depot: 160 to 184
    against 150: Over budget at the low end. The bar is the low end against the budget."""
    got = run(PROJECTS + BUDGETED +
              'const b = (o) => P.budgetCells(budgeted(o, null, {state:"found", how:"job_number",'
              ' budgeted_hours:150}));'
              'out([b({budgeted_hours:150, projected_total_hours:144,'
              ' projected_total_hours_high:168, over_under:6, over_under_high:-18}),'
              ' b({budgeted_hours:150, projected_total_hours:160, projected_total_hours_high:184,'
              ' over_under:-10, over_under_high:-34}),'
              ' b({budgeted_hours:150, projected_total_hours:144, projected_total_hours_high:144,'
              ' over_under:6, over_under_high:6})])')
    might, over, single = got
    assert (might["projected"], might["budgeted"], might["over_under"]) == (
        "144 to 168", "150", "+6 to " + MINUS + "18 h")
    assert (might["over"], might["might"]) == (False, True)
    assert might["bar"] == {"fill": 96, "tick": 100, "over": False}
    assert (over["projected"], over["over_under"]) == ("160 to 184",
                                                       MINUS + "10 to " + MINUS + "34 h")
    assert (over["over"], over["might"]) == (True, False), "never both"
    assert (single["projected"], single["over_under"], single["might"]) == ("144", "+6 h", False)


def test_a_row_sent_without_its_high_end_reads_as_one_figure():
    got = run(PROJECTS + BUDGETED + 'const c = P.budgetCells(budgeted());'
              'out([c.projected, c.over_under, c.over, c.might,'
              ' P.detailPairs(budgeted())[2].plan])')
    assert got == ["1,330", MINUS + "130 h", True, False, "160"]


def test_the_job_detail_shows_planned_hours_and_the_budget_pair_as_ranges():
    got = run(PROJECTS + BUDGETED +
              'const p = budgeted({budgeted_hours:150, projected_total_hours:144,'
              ' projected_total_hours_high:168, over_under:6, over_under_high:-18},'
              ' ["might_go_over"], {state:"found", how:"job_number", budgeted_hours:150});'
              'p.planned_hours = 48; p.planned_hours_high = 60;'
              'out(P.detailPairs(p).slice(2).map((x) => [x.plan, x.actual, x.extra, x.over,'
              ' x.might]))')
    assert got == [["48 to 60", "150", "", False, False],
                   ["150", "144 to 168", "+6 to " + MINUS + "18 h", False, True]]


def test_might_go_over_is_a_chip_after_over_budget_and_combines_with_behind():
    got = run(PROJECTS + 'out([P.statusChips(pr({statuses:["might_go_over", "behind"]})),'
              ' P.statusChips(pr({statuses:["might_go_over"]})).map((c) => c.label)])')
    assert got[0] == [{"id": "behind", "label": "Behind"},
                      {"id": "might_go_over", "label": "Might go over"}]
    assert got[1] == ["Might go over"]


def test_the_strip_has_a_fifth_count_that_filters_like_the_others():
    got = run(PROJECTS + SUMMARY +
              'const d = data({counts: {on_plan: 1, behind: 1, over_budget: 1,'
              ' might_go_over: 2, not_linked: 0}});'
              'out([P.countTiles(d, "might_go_over").map((t) => [t.id, t.label, t.count,'
              ' t.pressed]), P.statusFilter(d, "might_go_over"),'
              ' P.toggleStatus("", "might_go_over"), P.toggleStatus("might_go_over",'
              ' "might_go_over"), P.noMatchText("", "might_go_over", {}),'
              ' P.downloadHref("", "might_go_over", {})])')
    assert got[0] == [["on_plan", "On plan", 1, False], ["behind", "Behind", 1, False],
                      ["over_budget", "Over budget", 1, False],
                      ["might_go_over", "Might go over", 2, True],
                      ["not_linked", "Not linked", 0, False]]
    assert got[1:] == ["might_go_over", "might_go_over", "", "No job is Might go over.",
                       "/api/project-analytics/export.xlsx?status=might_go_over"]


def test_a_job_behind_and_might_go_over_is_listed_under_both_counts():
    got = run(PROJECTS + 'const rows = [pr({key:"a", statuses:["behind", "might_go_over"]}),'
              ' pr({key:"b", statuses:["over_budget"]}), pr({key:"c", statuses:["on_plan"]})];'
              'out([P.filterByStatus(rows, "might_go_over").map((p) => p.key),'
              ' P.filterByStatus(rows, "behind").map((p) => p.key),'
              ' P.filterByStatus(rows, "on_plan").map((p) => p.key)])')
    assert got == [["a"], ["a"], ["c"]]


def test_the_strip_totals_and_last_week_show_both_ends():
    """Last week 80 to 100 Planned hours; the Budget totals 336 to 390 of 335: -1 to -55, Over
    budget at the low end. Totals over budget only at the high end Might go over."""
    got = run(PROJECTS + SUMMARY +
              'const lw = P.lastWeekTile(data({last_week: Object.assign({}, SUM.last_week,'
              ' {planned_hours: 80, planned_hours_high: 100})}));'
              'const bt = (o) => P.budgetTile(data({budget: Object.assign({}, SUM.budget, o)}));'
              'out([lw.planned, bt({budgeted_hours: 335, projected_total_hours: 336,'
              ' projected_total_hours_high: 390, over_under: -1, over_under_high: -55}),'
              ' bt({budgeted_hours: 335, projected_total_hours: 300,'
              ' projected_total_hours_high: 350, over_under: 35, over_under_high: -15})])')
    assert got[0] == "80 to 100"
    assert {k: got[1][k] for k in ("projected", "over_under", "over", "might")} == {
        "projected": "336 to 390", "over_under": MINUS + "1 to " + MINUS + "55 h", "over": True,
        "might": False}
    assert {k: got[2][k] for k in ("projected", "over_under", "over", "might")} == {
        "projected": "300 to 350", "over_under": "+35 to " + MINUS + "15 h", "over": False,
        "might": True}


def test_the_footer_names_the_range_and_what_each_end_means():
    got = run('const base = {so_far_through:"2026-11-17", window_days:14};'
              'out([P.pvaFootText(Object.assign({hours_a_day:{low:8, high:10}}, base)),'
              ' P.pvaFootText(Object.assign({hours_a_day:{low:9, high:9}}, base)),'
              ' P.pvaFootText({})])')
    assert got[0] == (
        "Counts so far run through yesterday, Tue, Nov 17, 2026. Planned hours = Workdays so far"
        " × Crew size × 8 to 10 hours a day. Projected total hours = Actual hours +"
        " Workdays from today × Crew size × 8 to 10 hours a day. A job over its"
        " Budgeted hours even at 8 hours a day is Over budget; one over only at 10 hours a day is flagged Might go over."
        " Days clocked in, On site and Actual hours come from Raken time cards; Budgeted hours"
        " from each job's estimate, in the tool or in Dropbox.")
    assert "× 9 hours a day." in got[1] and "Might go over" not in got[1]
    assert got[2].startswith("Planned hours = Workdays so far × Crew size × the Hours"
                             " a day.")


def test_a_days_column_words_its_planned_hours_at_both_ends():
    got = run(DAYS + 'const days = DAYS.map((d) => Object.assign({}, d, d.planned_hours == null'
              ' ? {} : {planned_hours_high: d.planned_hours / 8 * 10}));'
              'out(P.dayChart(days).columns.map((c) => [c.planned, c.label]))')
    assert got[1] == ["24", "Mon, Nov 16: 3 planned, 2 clocked in, 16 of 24 to 30 hours"]
    assert got[0][0] == "40", "the column itself shows the low end; the chart says so"


def test_the_page_wires_the_ranges_the_chip_and_the_two_hours_boxes():
    js = _pva_js()
    assert "P.rangeLabel(p.planned_hours, p.planned_hours_high)" in js
    assert "hours_a_day_low" in js and "hours_a_day_high" in js
    assert "P.hoursAtText(DATA)" in js
    assert json.dumps("hours_per_workday") not in js and "hours_per_workday" not in js


def test_the_might_go_over_chip_and_tile_use_only_the_pages_colour_tokens():
    """PRODUCT.md: no new colour palette. The Might go over rules draw with the :root tokens."""
    import re
    from test_project_calendar_core_js import FRONTEND
    page = (FRONTEND / "project-calendar.html").read_text(encoding="utf-8")
    rules = re.findall(r"\.(?:chip|sum-tile)\.st-might_go_over\s*\{[^}]*\}", page)
    assert len(rules) == 2
    for rule in rules:
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", rule), rule
