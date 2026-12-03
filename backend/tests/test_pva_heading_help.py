"""The heading labels on the Project Analytics page (hover, focus or tap a heading), under node.

Hanz, 2026-12-04: "add a hover label for all the headers on where it comes from and what it
does, like the workdays and days clocked in". Every figure heading on the page (the list's column
headings, the summary strip, the job detail, the In Raken, not on the calendar list and the
Schedule's details panel) names a key; the words for every key live in ONE table,
project-calendar-core.js's HEADING_HELP, read through P.headingHelp(key, data). This file pins the
table against the page's sources, so a heading and its label cannot drift apart, and pins a few
labels word for word. What the page does with them (hover, focus, tap, Escape) is
test_e2e_pva_heading_help.py.

The words are GLOSSARY.md's (Workday, Days clocked in, On site, Hours a day...), plain, with no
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


HOURS = {"hours_a_day": {"low": 8, "high": 10}}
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


def test_the_list_headings_each_name_their_key():
    html = PAGE.read_text(encoding="utf-8")
    head = html[html.index('<table class="pva">'):html.index("</thead>")]
    ths = re.findall(r"<th\b[^>]*>(.*?)</th>", head, re.S)
    assert len(ths) == 10
    for th in ths:
        assert re.search(r'<button type="button" class="tip" data-help="[a-z_]+">', th), th
    only = html[html.index('id="pva-only"'):]
    only = only[:only.index("</thead>")]
    ths = re.findall(r"<th\b[^>]*>(.*?)</th>", only, re.S)
    assert len(ths) == 3 and all('data-help="' in th for th in ths), ths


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


def test_the_hours_a_day_in_a_label_are_the_servers_range():
    planned = """out([P.headingHelp("planned_hours", %s).from,
        P.headingHelp("planned_hours", {hours_a_day: {low: 9, high: 9}}).from,
        P.headingHelp("planned_hours", null).from])"""
    at_range, at_one, unknown = run(planned % json.dumps(HOURS))
    assert "times 8 to 10 hours a day" in at_range
    assert "times 9 hours a day" in at_one
    assert "times the Hours a day" in unknown


def test_an_unknown_key_has_no_label():
    assert run('out([P.headingHelp("nope", null), P.headingHelp("hasOwnProperty", null)])') \
        == [None, None]


# Hand-written, so a label rewritten by mistake fails here as well as on screen.
EXPECTED = {
    "workdays_so_far": {
        "from": "From the Treadwell Projects calendar: each Monday to Friday the job's bars cover,"
                " Punches included, up to yesterday. A day booked on two bars counts once.",
        "tells": "How many days a crew was planned on site so far. Set against Days clocked in to"
                 " tell whether the job is Behind.",
    },
    "days_clocked": {
        "from": "From Raken time cards, read each morning at 8 AM Central and whenever someone"
                " presses Refresh now.",
        "tells": "How many of the Workdays booked so far had anyone clocked in to the job; fewer"
                 " than booked means the job is Behind. \"2 of 3\" means Raken's last read"
                 " covered only 3 of the booked days.",
    },
    "planned_hours": {
        "from": "Worked out from the Treadwell Projects calendar: each bar's Workdays up to"
                " yesterday, times its Crew size, times 8 to 10 hours a day, added up.",
        "tells": "The labor hours the schedule called for so far, low to high. Set against Actual"
                 " hours; a bar with no Crew size adds nothing.",
    },
    "count_might_go_over": {
        "from": "Counted by Treadwell from each job's Status, once Raken has been read.",
        "tells": "Jobs within budget at the low end of the Hours a day but over at the high end."
                 " Press it to show only those jobs.",
    },
    "budgeted_hours": {
        "from": "From the job's estimate: its man-hours in the tool, found by Job number, else by"
                " name, else the newest estimate workbook in the job's Dropbox folder. Several"
                " estimates with one Job number are added up.",
        "tells": "The labor hours the job is allowed. A job with no estimate found has none.",
    },
}


@pytest.mark.parametrize("key", sorted(EXPECTED))
def test_a_few_labels_word_for_word(key):
    assert run("out(P.headingHelp(%s, %s))" % (json.dumps(key), json.dumps(HOURS))) \
        == EXPECTED[key]
