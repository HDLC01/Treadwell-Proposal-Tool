"""The heading labels on the Project Analytics page (hover, focus or tap a heading), under node.

Hanz, 2026-12-04: "add a hover label for all the headers on where it comes from and what it
does, like the workdays and days clocked in". Every figure heading on the page (the list's column
headings, the summary strip, the job detail, the In Raken, not on the calendar list and the
Schedule's details panel) names a key; the words for every key live in ONE table,
project-calendar-core.js's HEADING_HELP, read through P.headingHelp(key, data). This file pins the
table against the page's sources, so a heading and its label cannot drift apart, and pins a few
labels word for word. What the page does with them (hover, focus, tap, Escape) is
test_e2e_pva_heading_help.py.

The words are GLOSSARY.md's (Workday, Actual workdays, Actual crew size, Hours a day...), plain, with no
dash used as punctuation.
"""
import json
import pathlib
import re
import shutil
import subprocess

import pytest

FRONTEND = pathlib.Path(__file__).resolve().parents[2] / "frontend"
CORE = FRONTEND / "js" / "project-calendar-core.js"
PAGE = FRONTEND / "project-calendar.html"
PVA_JS = FRONTEND / "js" / "plan-vs-actual.js"
SCHEDULE_JS = FRONTEND / "js" / "project-calendar.js"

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


HOURS = {"hours_per_workday": 8}
TABLE = run("out(P.HEADING_HELP || {})")


def source_keys():
    """Every heading key the page's sources name: data-help="..." in the page, tip("...") and
    fact("...") in the two scripts, and the keys inside each help: {...} the scripts pass."""
    html = PAGE.read_text(encoding="utf-8")
    keys = set(re.findall(r'data-help="([a-z_]+)"', html))
    for path in (PVA_JS, SCHEDULE_JS):
        js = path.read_text(encoding="utf-8")
        keys |= set(re.findall(r'\btip\(\s*"([a-z_]+)"', js))
        keys |= set(re.findall(r'\bfact\(\s*"([a-z_]+)"', js))
        for block in re.findall(r"help: \{([^}]*)\}", js):
            keys |= set(re.findall(r'"([a-z_]+)"', block))
    return keys


def core_keys():
    """The keys the core hands the page: each detail pair's, and each count tile's."""
    return set(run("""
const row = {workdays_so_far: 2, crew_size: 4, planned_hours: 64, raken: {state: "linked"}};
const keys = [];
P.detailPairs(row).forEach((p) => Object.values(p.help).forEach((k) => k && keys.push(k)));
const data = {summary: {raken_read: true, counts: {on_plan: 1}}};
P.countTiles(data, "").forEach((t) => keys.push(t.help));
out(keys);
"""))


def test_every_heading_key_the_page_uses_has_a_label_and_every_label_is_used():
    used = source_keys() | core_keys()
    assert len(used) >= 40, sorted(used)
    missing = sorted(used - set(TABLE))
    assert not missing, "headings with no label: %s" % missing
    unused = sorted(set(TABLE) - used)
    assert not unused, "labels no heading uses: %s" % unused


def _panel(html):
    """The Project Analytics panel of the page, where its figure headings are."""
    return html[html.index('id="panel-pva"'):html.index('id="panel-schedule"')]


def test_every_heading_in_the_sources_names_a_key():
    """Found by what a heading IS, not by data-help, so a heading added without a label fails here
    (the browser walk in test_e2e_pva_heading_help.py checks the same on screen): every column
    heading, h2 and h3 of the panel (but the job's own name), every entry of the Day by day key
    (but its scale line), the admin's Hours a day, and every <dt> and pair heading the two scripts
    write."""
    panel = _panel(PAGE.read_text(encoding="utf-8"))
    heads = re.findall(r"<(th|h2|h3)\b([^>]*)>(.*?)</\1>", panel, re.S)
    assert len(heads) >= 17, heads
    for tag, attrs, inner in heads:
        if 'id="pd-title"' in attrs:
            continue                           # the job's name, not a figure
        assert 'data-help="' in inner, (tag, inner)
    key = panel[panel.index('class="pd-key"'):]
    key = key[:key.index("</p>")]
    entries = re.findall(r"<span\b([^>]*)>(.*?)</span>", key, re.S)
    assert len(entries) >= 6, entries
    for attrs, inner in entries:
        if 'id="pd-scale"' in attrs:
            continue                           # "Scale: 0 to N people", worked out per job
        assert 'data-help="' in inner, inner
    hours = panel[panel.index('id="pva-hours"'):]
    hours = hours[:hours.index("</p>")]
    assert 'data-help="hours_a_day"' in hours
    assert ">Hours a day<" in hours
    for path in (PVA_JS, SCHEDULE_JS):
        js = path.read_text(encoding="utf-8")
        opened = re.findall(r"<(?:dt|h3)>(.{0,60})", js)
        assert opened, path
        for after in opened:
            assert re.match(r"""['"] \+ (tip|word)\(|<button type="button" class="tip" """
                            r"""data-help=""", after), (path.name, after)


def test_the_list_headings_each_name_their_key():
    html = PAGE.read_text(encoding="utf-8")
    head = html[html.index('<table class="pva">'):html.index("</thead>")]
    ths = re.findall(r"<th\b[^>]*>(.*?)</th>", head, re.S)
    assert len(ths) == 12, "How far off, right after Status, is the twelfth"
    assert 'data-help="actual_hours"' in ths[7] and 'data-help="projected_additional"' in ths[8]
    assert 'data-help="projected_total"' in ths[9]
    assert 'data-help="status"' in ths[10] and 'data-help="how_far_off"' in ths[11]
    for th in ths:
        assert re.search(r'<button type="button" class="tip" data-help="[a-z_]+">', th), th
    only = html[html.index('id="pva-only"'):]
    only = only[:only.index("</thead>")]
    ths = re.findall(r"<th\b[^>]*>(.*?)</th>", only, re.S)
    assert len(ths) == 3 and all('data-help="' in th for th in ths), ths


# Hanz, 2026-12-11: the list's headings show only the name. The small line each used to carry
# ("so far", "in Raken", "a day", "average a day", "of the Budget, Over/under") is said by the
# heading's label instead: key -> (part, words it must carry).
SUB_LINE_IN_LABEL = {
    "workdays_so_far": ("from", "up to yesterday"),
    "days_clocked": ("from", "From Raken time cards"),
    "crew_size": ("tells", "on site a day"),
    "on_site": ("tells", "a day, on average"),
    "planned_hours": ("from", "up to yesterday"),
    "actual_hours": ("tells", "so far"),
    "projected_total": ("tells", "Over/under against its Budget"),
}


@pytest.mark.parametrize("key", sorted(SUB_LINE_IN_LABEL))
def test_each_list_headings_label_says_what_its_old_small_line_said(key):
    part, words = SUB_LINE_IN_LABEL[key]
    entry = run("out(P.headingHelp(%s, %s))" % (json.dumps(key), json.dumps(HOURS)))
    assert words in entry[part], (key, entry[part])
    if key == "crew_size":
        assert entry["from"].startswith("From the Treadwell Projects calendar"), entry["from"]


@pytest.mark.parametrize("key", sorted(TABLE))
def test_each_label_has_both_parts_in_one_or_two_short_plain_sentences(key):
    entry = run("out(P.headingHelp(%s, %s))" % (json.dumps(key), json.dumps(HOURS)))
    assert set(entry) == {"from", "tells"}
    for part in ("from", "tells"):
        text = entry[part]
        assert text.strip() and text == text.strip(), (key, part)
        assert text.endswith("."), (key, part, text)
        if part == "from":
            assert text.startswith(("From ", "Worked out ", "Counted ", "Added up ")), text
        assert len(text) <= 260, (key, part, len(text))
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z\"])", text)
        assert len(sentences) <= 2, (key, part, sentences)
        assert "—" not in text and "–" not in text and " - " not in text, (key, part)
        assert "{" not in text, (key, part, text)
        for word in ("men", "guys", "headcount", "variance", "business day", "shift"):
            assert not re.search(r"(?<![a-z])%s(?![a-z])" % word, text.lower()), (key, word)


def test_the_hours_a_day_in_a_label_are_the_servers_one_number():
    planned = """out([P.headingHelp("planned_hours", %s).from,
        P.headingHelp("planned_hours", {hours_per_workday: 9}).from,
        P.headingHelp("planned_hours", {hours_per_workday: 1}).from,
        P.headingHelp("planned_hours", null).from])"""
    at_8, at_9, at_1, unknown = run(planned % json.dumps(HOURS))
    assert "times 8 hours a day," in at_8
    assert "times 9 hours a day," in at_9
    assert "times 1 hour a day," in at_1
    assert "times the Hours a day," in unknown


def test_no_label_speaks_of_a_range_or_might_go_over():
    """The Hours a day are one number again (Hanz, 2026-12-04): every figure is single."""
    for key in TABLE:
        entry = run("out(P.headingHelp(%s, %s))" % (json.dumps(key), json.dumps(HOURS)))
        for text in entry.values():
            low = text.lower()
            assert "might go over" not in low and "low to high" not in low, (key, text)
            assert "high end" not in low and "low end" not in low and " to 10" not in low, (key, text)


def test_an_unknown_key_has_no_label():
    assert run('out([P.headingHelp("nope", null), P.headingHelp("hasOwnProperty", null)])') \
        == [None, None]


# Hand-written, so a label rewritten by mistake fails here as well as on screen.
EXPECTED = {
    "workdays_so_far": {
        "from": "From the Treadwell Projects calendar: each Monday to Friday the job's bars cover,"
                " up to yesterday. A day booked on two bars counts once.",
        "tells": "How many days a crew was planned on site so far. Set against Actual workdays to"
                 " tell whether the job is Behind.",
    },
    "days_clocked": {
        "from": "From Raken time cards, read each morning at 7:30 AM Central and whenever someone"
                " presses Refresh now.",
        "tells": "How many of the Budgeted workdays had anyone clocked in; fewer than"
                 " budgeted means the job is Behind. \"2 of 3\" means 2 Actual workdays of the 3"
                 " booked days Raken's last read covered, shown when that read stopped before"
                 " yesterday.",
    },
    "planned_hours": {
        "from": "Worked out from the Treadwell Projects calendar: each bar's Workdays up to"
                " yesterday, times its Crew size, times 8 hours a day, added up.",
        "tells": "The labor hours the schedule called for so far, not the job's whole Budget. Set"
                 " against Actual hours; a bar with no Crew size adds nothing.",
    },
    "count_over_budget": {
        "from": "Counted by Project Analytics from each job's Status, once Raken has been read.",
        "tells": "Jobs projected past their Budget. Press it to show only those jobs.",
    },
    "how_far_off": {
        "from": "Worked out by Project Analytics from the row's own figures: the booked days"
                " missed and the hours they were planned for, and Projected total hours past"
                " the Budget.",
        "tells": "How far a Behind job is behind (missed days as a share of the Budgeted"
                 " workdays, and the hours booked for them) and how far an Over budget job is"
                 " over (as a share of its Budget, and in hours).",
    },
    "sec_working": {
        "from": "Worked out by Project Analytics from this job's own figures on this page, with"
                " its numbers plugged in.",
        "tells": "How each figure for this job is reached, one line each, so it can be checked"
                 " by hand.",
    },
    "job": {
        "from": "From the Treadwell Projects calendar: the job's name and Job number from its"
                " bars, its Work type from their colour, and its Foreman.",
        "tells": "Which job the row is; a job with a Punch on the calendar is left out of the"
                 " list. Press the name to open the job's detail.",
    },
    "over_under": {
        "from": "Worked out by Project Analytics: the Budget minus Projected total hours.",
        "tells": "Above zero leaves hours to spare; below zero is Over budget.",
    },
    "budgeted_hours": {
        "from": "From the job's estimate: its man-hours in the tool, found by Job number, else by"
                " name, else the newest estimate workbook in the job's Dropbox folder. Several"
                " estimates with one Job number are added up.",
        "tells": "The labor hours the job is allowed; none when no estimate is found. A name"
                 " match that is not sure is only a suggestion, with none until an admin"
                 " confirms it, and an admin's pick always wins.",
    },
    # Hanz, 2026-12-14: the hours still to come, between Actual hours and Projected total hours,
    # from the calendar alone (#945): each bar's own Crew size, never the people on site.
    "projected_additional": {
        "from": "Worked out by Project Analytics from the Treadwell Projects calendar: each"
                " Workday from today to each bar's last day, times that bar's Crew size, times"
                " 8 hours a day, plus the plan of any earlier Workday Raken has not read yet.",
        "tells": "The hours still to come; Actual hours plus these make the Projected total"
                 " hours. A finished job has 0 once Raken has read every day; a bar with no"
                 " Crew size adds nothing.",
    },
    "projected_total": {
        "from": "Worked out by Project Analytics: Actual hours so far, plus each Workday from"
                " the day after Raken's last read to each bar's last day, times its Crew size,"
                " times 8 hours a day. The Budget comes from the job's estimate.",
        # One budget bar, labeled (Hanz, 2026-12-05): the label says what the bar is, and that
        # the figure shows where its budget came from.
        "tells": "How many hours the job is on track to take in all, and Over/under against its"
                 " Budget. The bar fills the budget with Actual hours, red past it, and"
                 " marks where the projection ends; hover or tap the figure to see where the"
                 " budget came from.",
    },
    "crew_size": {
        "from": "From the Treadwell Projects calendar: the crew number on the job's bar running"
                " today, else on the bar that started most recently, else on the next bar to"
                " start.",
        "tells": "How many people the plan puts on site a day. Set against Actual crew size.",
    },
    "on_site": {
        "from": "From Raken time cards: the people with hours on each day clocked in, added up,"
                " then divided by the Actual workdays.",
        "tells": "How many people were on the job a day, on average. Below the Budgeted crew size"
                 " means smaller crews than planned.",
    },
    "deadline": {
        "from": "From the Treadwell Projects calendar: the last day of the job's last"
                " Mobilization.",
        "tells": "When the work must be finished. With it, the Workdays left from today (Monday"
                 " to Friday only), the day the job starts, or Finished.",
    },
    "status": {
        "from": "Worked out by Project Analytics from the row's own figures, once Raken has been"
                " read.",
        "tells": "On plan, or each flag that fits: Behind (a booked day was missed), Over budget"
                 " or Not linked (no Job number, no Raken project carrying it, or two). A job"
                 " whose estimates could not be read is never On plan, but can still be Behind.",
    },
    "count_on_plan": {
        "from": "Counted by Project Analytics from each job's Status, once Raken has been read.",
        "tells": "Jobs linked to Raken, with estimates that could be read, that are neither"
                 " Behind nor Over budget. Press it to show only those jobs.",
    },
    "last_week": {
        "from": "From the Treadwell Projects calendar and Raken time cards, for the latest Monday"
                " to Friday that is over, in Central time: on a Saturday or Sunday, the week just"
                " ended.",
        "tells": "Booked hours for the week against the hours really recorded, added up over the"
                 " jobs linked to Raken.",
    },
    "actual_hours": {
        "from": "From Raken time cards on the Raken project with the job's Job number, up to"
                " Raken's last read: yesterday, unless a morning read failed.",
        # No bar under Actual hours (Hanz, 2026-12-05): they count every day, Booked hours only
        # the booked ones, so a bar between the two misled.
        "tells": "The labor hours really recorded on the job so far, on any day, booked or not,"
                 " so they can run past Booked hours. They fill the budget bar under Projected"
                 " total hours.",
    },
    "sec_day_by_day": {
        "from": "From the calendar's booked Workdays, up to two weeks past today, with Raken"
                " time cards for each day up to Raken's last read.",
        "tells": "How many people were planned and clocked in each day, and the hours; a booked"
                 " day nobody clocked in is marked. From today on, and on every day of a job not"
                 " linked to Raken, only the plan shows.",
    },
    "fact_foreman": {
        "from": "From the Treadwell Projects calendar: the name in the last brackets of the bar's"
                " title, as in \"(Pat)\".",
        "tells": "Who runs the job on site.",
    },
    "hours_a_day": {
        "from": "From an admin's setting here, the same for everyone: 8 unless an admin"
                " changes it, as over 8 hours a day is overtime.",
        "tells": "Booked hours, Projected total hours and Over/under are all worked out with"
                 " this one number.",
    },
    "sum_projected": {
        "from": "Worked out by Project Analytics for each of these jobs (Actual hours so far, plus"
                " each Workday from the day after Raken's last read times Crew size times 8 hours"
                " a day), then added up.",
        "tells": "The hours these jobs are on track to take in all.",
    },
    "projected_total_hours": {
        "from": "Worked out by Project Analytics: Actual hours so far, plus each Workday from"
                " the day after Raken's last read to each bar's last day, times its Crew size,"
                " times 8 hours a day.",
        "tells": "How many hours the job is on track to take in all. A finished job is"
                 " projected at its Actual hours once Raken has read every day.",
    },
    "only_actual": {
        "from": "From Raken time cards: every hour on that project since the date under the"
                " heading, up to Raken's last read.",
        "tells": "How much work went into it with no job on the calendar to set it against.",
    },
    "key_missed": {
        "from": "From the calendar and Raken time cards: a booked Workday, up to Raken's last"
                " read, with no hours on it.",
        "tells": "A day the plan booked that nobody clocked in to. Any such day makes the job"
                 " Behind.",
    },
    # Hanz, 2026-12-14: "Just say booked hours. Don't add so far." The calendar's figure is
    # Booked hours; the estimate's whole allowance is the Budget.
    "pair_hours": {
        "from": "From the calendar's Booked hours, up to yesterday, beside Raken's Actual hours"
                " up to its last read.",
        "tells": "Whether the job used more or fewer hours than the schedule called for so far.",
    },
    "budget_totals": {
        "from": "Added up over the jobs linked to Raken that have a Budget.",
        "tells": "Whether those jobs, taken together, are on track to finish within the hours"
                 " they are allowed.",
    },
    "sec_estimate": {
        "from": "From the job's estimate in the tool, found by Job number, else by name, else the"
                " newest estimate workbook in its Dropbox folder.",
        "tells": "Which estimate the Budget comes from. An admin can confirm a suggested one or"
                 " pick another.",
    },
}


def test_no_label_adds_so_far_to_booked_hours_or_uses_the_old_name():
    """Hanz, 2026-12-14: "Just say booked hours. Don't add so far." And the calendar's figure is
    never called Budgeted hours (#1164)."""
    for key, entry in TABLE.items():
        for text in entry.values():
            assert "booked hours so far" not in text.lower(), (key, text)
            assert "Budgeted hours so far" not in text, (key, text)
            assert "their Budgeted hours" not in text and "its Budgeted hours" not in text, (key, text)
            assert "Budgeted hours come from" not in text, (key, text)


def test_no_label_says_treadwell_works_a_figure_out():
    """"Worked out by Treadwell" read as a person working it out by hand (review, 2026-12-04)."""
    for key, entry in TABLE.items():
        for text in entry.values():
            assert "by Treadwell" not in text and "Treadwell's" not in text, (key, text)


@pytest.mark.parametrize("key", sorted(EXPECTED))
def test_a_few_labels_word_for_word(key):
    assert run("out(P.headingHelp(%s, %s))" % (json.dumps(key), json.dumps(HOURS))) \
        == EXPECTED[key]
