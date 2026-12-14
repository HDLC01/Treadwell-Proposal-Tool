"""Plan vs Actual, the Excel download (#785): the list as it is filtered on screen, as a workbook.

The download exists so the projected hours can be pasted into the weekly budget report, which still
lives in Excel. Exercised THROUGH THE HTTP API (GET /api/project-analytics/export.xlsx) with
test_raken_actuals' fake Google calendar and fake Raken, and every claim is checked by opening the
downloaded workbook with openpyxl and reading it back. The claims that cost something when wrong:

  * THE SAME LIST AS THE SCREEN. The page's status filter (a pressed count) and its search box go
    to the server as `status` and `q`, and the server filters with the page's own rule
    (plan_vs_actual.visible_projects, the twin of js/project-calendar-core.js visibleProjects). A
    test runs both on the same inputs and checks they agree. Not linked rows are in; a job with a
    Punch never is (it is left out of the list).
  * THE SCREEN'S COLUMNS: Job number, name, Work type, Foreman, Deadline, Workdays left, the four
    pairs (Budgeted workdays / Actual workdays, Budgeted crew size / Actual crew size, Budgeted
    hours / Actual hours), then Actual hours | Projected additional hours | Projected total
    hours read left to right as a sum (#945), the Budget and Over/under beside them, the
    statuses as words, and notes.
    A figure nobody knows is a blank cell, never 0.
  * THE SUMMARY FIGURES on their own sheet: the four counts, Last week, the Budget totals.
  * DATES ARE CENTRAL and real Excel dates; the file name carries the day it was made, in Central.
  * NO FORMULA INJECTION. Job names are typed by hand in Google: a text cell starting with = + - @
    is written as text, so a job name can never run as a formula.
  * NEVER A 500. A Google failure with nothing saved, or any fault building the list, still
    downloads a workbook, carrying the plain message in place of the rows.

"Today" is Wednesday 2026-11-18 (Central). PUBLIC REPO: every job, person, project, number and id
below is made up.
"""
import datetime as dt
import io
import json
import shutil
import subprocess
import zipfile
from zoneinfo import ZoneInfo

import openpyxl
import pytest

import main
import plan_vs_actual
import plan_vs_actual_xlsx
import supabase_client
from test_plan_vs_actual import mob
from test_project_calendar_core_js import CORE, FRONTEND
from test_project_calendar_core_js import run as run_core
from test_pva_budget import drafts, estimate  # noqa: F401
from test_raken_actuals import (JOB, _clean, card, client, fake, get, google,  # noqa: F401
                                project, refresh)

XLSX = "/api/project-analytics/export.xlsx"
SHEET = "Plan vs Actual"
SUMMARY = "Summary"
HEADERS = ["Job number", "Name", "Work type", "Foreman", "Deadline", "Workdays left",
           "Budgeted workdays", "Actual workdays", "Budgeted crew size",
           "Actual crew size (average a day)", "Budgeted hours", "Actual hours",
           "Projected additional hours", "Projected total hours", "Budget",
           "Over/under", "Statuses", "Behind %", "Behind h", "Over budget %", "Over budget h",
           "Notes"]

# A list with every kind of row the screen can show. Sorted as the server sorts it: Deadline, name.
DEPOT = mob("b", "26.502, Example Depot (4) (Sam)", "2026-11-16", "2026-11-20", "2")
ANNEX = mob("c", "26.503, Example Annex (2) (Lee)", "2026-11-09", "2026-11-13")     # finished
SHOP = mob("d", "Example Shop (1) (Lee)", "2026-11-17", "2026-11-17")           # no Job number
GYM = mob("e", "26.505, Example Gym (Pat)", "2026-11-30", "2026-12-04")              # not started


@pytest.fixture
def world(google, fake, drafts):
    google.events = [JOB, DEPOT, ANNEX, SHOP, GYM]
    fake.projects = [project("r-1", "26.501", "Example Clinic"),
                     project("r-2", "26.502", "Example Depot"),
                     project("r-5", "26.505", "Example Gym")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8), card("r-1", "2026-11-17", "w-1", 8),
                  card("r-1", "2026-11-17", "w-2", 8),
                  card("r-2", "2026-11-16", "w-3", 8)]          # nobody on the Depot on Tuesday
    # Budgeted hours (#877): the Clinic's and the Depot's estimates; none for the Gym.
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 100),
                   estimate("d-2", "Example Depot", "26.502", 100)]
    return google, fake


def download(client, **params):
    r = client.get(XLSX, params=params)
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    return r, openpyxl.load_workbook(io.BytesIO(r.content))


def rows(wb):
    ws = wb[SHEET]
    header = [c.value for c in ws[1]]
    assert header == HEADERS
    return [dict(zip(header, (c.value for c in row))) for row in ws.iter_rows(min_row=2)
            if any(c.value is not None for c in row)]


def summary(wb):
    """The Summary sheet as {label in column A: value in column B}."""
    return {r[0].value: r[1].value for r in wb[SUMMARY].iter_rows(min_row=1)
            if r[0].value is not None}


def caveats(wb):
    """The Summary sheet's caveats beside a figure: {label in column A: text in column C}."""
    return {r[0].value: r[2].value for r in wb[SUMMARY].iter_rows(min_row=1, max_col=3)
            if r[0].value is not None and r[2].value is not None}


def names(wb):
    return [(r["Job number"], r["Name"]) for r in rows(wb)]


# ── the list ──────────────────────────────────────────────────────────────────
def test_the_workbook_holds_every_row_of_the_list_with_the_screens_columns(client, world):
    refresh(client)
    r, wb = download(client)
    assert wb.sheetnames == [SHEET, SUMMARY]
    got = rows(wb)
    assert [(x["Job number"], x["Name"]) for x in got] == [
        ("26.503", "Example Annex"), (None, "Example Shop"), ("26.501", "Example Clinic"),
        ("26.502", "Example Depot"), ("26.505", "Example Gym")], \
        "the server's order, Not linked rows included"
    annex, shop, clinic, depot, gym = got

    api = {p["key"]: p for p in get(client)["projects"]}
    assert clinic["Work type"] == api["job:26.501"]["work_type"]
    assert clinic["Foreman"] == "Pat"
    assert clinic["Deadline"] == dt.datetime(2026, 11, 20), "a real Excel date"
    assert clinic["Workdays left"] == 3, "Wednesday to Friday"
    assert (clinic["Budgeted workdays"], clinic["Actual workdays"]) == (2, 2)
    assert (clinic["Budgeted crew size"], clinic["Actual crew size (average a day)"]) == (3, 1.5)
    assert (clinic["Budgeted hours"], clinic["Actual hours"]) == (48, 24)
    assert (clinic["Budget"], clinic["Projected total hours"], clinic["Over/under"]) \
        == (100, 96, 4), "24 Actual hours + Wed (today), Thu and Fri x 3 x 8 (#878)"
    assert clinic["Projected additional hours"] == 72, \
        "Actual hours + Projected additional hours = Projected total hours: 24 + 72 = 96"
    assert clinic["Statuses"] == "On plan"

    assert depot["Statuses"] == "Behind, Over budget", "8 + 3 x 4 x 8 = 104 of 100"
    assert depot["Budget"] == 100 and depot["Actual workdays"] == 1
    assert (depot["Projected total hours"], depot["Over/under"]) == (104, -4)
    assert (depot["Behind %"], depot["Behind h"], depot["Over budget %"],
            depot["Over budget h"]) == (50, 32, 4, 4), \
        "1 of 2 booked days missed, at 4 x 8; 104 - 100 = 4, 4 of 100"
    assert (clinic["Behind %"], clinic["Over budget %"]) == (None, None), "On plan"

    assert annex["Workdays left"] == "Finished"
    assert annex["Statuses"] == "Not linked"
    assert "No Raken project carries Job number 26.503" in annex["Notes"]

    assert shop["Statuses"] == "Not linked"
    assert "No Job number on the calendar" in shop["Notes"]

    assert gym["Workdays left"] == "Starts Mon, Nov 30, 2026"
    assert "Crew size missing" in gym["Notes"] and "No estimate found" in gym["Notes"]


def test_a_figure_nobody_knows_is_a_blank_cell_never_zero(client, world):
    refresh(client)
    _r, wb = download(client)
    by = {x["Name"]: x for x in rows(wb)}
    for name in ("Example Annex", "Example Shop"):          # Not linked: no Raken side
        for col in ("Actual workdays", "Actual crew size (average a day)", "Actual hours",
                    "Projected additional hours", "Budget", "Projected total hours",
                    "Over/under"):
            assert by[name][col] is None, (name, col)
    gym = by["Example Gym"]
    assert gym["Budgeted crew size"] is None, "no Crew size in the title is not nobody on site"
    assert gym["Budget"] is None and gym["Over/under"] is None, "no estimate found"
    assert gym["Actual crew size (average a day)"] is None, "nobody was due on site yet"


def test_before_raken_is_read_every_raken_cell_and_every_count_is_blank(client, world):
    _r, wb = download(client)
    for x in rows(wb):
        assert x["Actual workdays"] is None and x["Actual hours"] is None
        assert x["Statuses"] in (None, "")
        assert x["Budgeted workdays"] is not None, "the calendar side still shows"
    s = summary(wb)
    for label in ("On plan", "Behind", "Over budget", "Not linked", "Actual hours for the week"):
        assert s[label] is None, label


# ── the filter and the search ─────────────────────────────────────────────────
def test_the_status_filter_and_the_search_box_pick_the_rows(client, world):
    refresh(client)
    assert names(download(client, status="behind")[1]) == [("26.502", "Example Depot")]
    assert names(download(client, q="pat")[1]) == [("26.501", "Example Clinic"),
                                                   ("26.505", "Example Gym")]
    assert names(download(client, q="example", status="not_linked")[1]) == [
        ("26.503", "Example Annex"), (None, "Example Shop")]
    assert names(download(client, q="nothing like it")[1]) == []
    s = summary(download(client, q="pat", status="on_plan")[1])
    assert (s["Status filter"], s["Search"]) == ("On plan", "pat")
    assert (s["Jobs in the list"], s["Jobs in this file"]) == (5, 2)


NODE = shutil.which("node")


def _page_rows(data, q, status):
    """What the page lists for (q, status): js/project-calendar-core.js visibleProjects, with the
    status the page would apply (statusFilter: none while the counts are not known)."""
    script = ("const P = require(%s);\nconst d = %s;\n"
              "const out = P.visibleProjects(d.projects, %s, P.statusFilter(d, %s))"
              ".map(p => [p.job_number, p.name]);\n"
              "console.log(JSON.stringify(out));"
              % (json.dumps(str(CORE)), json.dumps(data), json.dumps(q), json.dumps(status)))
    proc = subprocess.run([NODE, "-e", script], capture_output=True, text=True, encoding="utf-8",
                          timeout=60, cwd=str(FRONTEND))
    assert proc.returncode == 0, proc.stderr
    return [tuple(x) for x in json.loads(proc.stdout.strip().splitlines()[-1])]


INPUTS = [("", ""), ("", "behind"), ("", "over_budget"), ("", "on_plan"), ("", "not_linked"),
          ("PAT", ""), ("  example   clinic ", ""), ("work type unknown", ""), ("26.50", "behind"),
          ("lee", "not_linked"), ("punch", ""), ("zzz", "on_plan"), ("", "made_up_status"),
          ("pat" + " " * 300 + "zzz", "")]   # past 200 characters: neither side reads the zzz


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_page_and_the_server_list_the_same_rows_for_the_same_filter_and_search(client, world):
    """The server's filter is the page's rule, written once more in Python. Same inputs, same rows,
    before Raken is read (the counts are not known, so no status filters) and after."""
    for stage in ("before", "after"):
        if stage == "after":
            refresh(client)
        data = get(client)
        for q, status in INPUTS:
            _r, wb = download(client, q=q, status=status)
            assert names(wb) == _page_rows(data, q, status), (stage, q, status)


# ── the summary figures ───────────────────────────────────────────────────────
def test_the_summary_sheet_carries_the_strips_figures(client, world):
    refresh(client)
    data = get(client)
    s_api = data["summary"]
    _r, wb = download(client, status="behind")
    s = summary(wb)
    assert (s["On plan"], s["Behind"], s["Over budget"], s["Not linked"]) == (2, 1, 1, 2), \
        "the counts are over the whole list, as on screen, whatever the filter"
    assert s["Jobs in no count"] == s_api["unflagged"] == 0
    assert (s["Budget"], s["Projected total hours"], s["Over/under"]) == (200, 200, 0), \
        "the Clinic 24 + 72 and the Depot 8 + 96 (#878)"
    assert (s["Jobs with a Budget"], s["Linked jobs"]) == (2, 3)
    # Hanz, 2026-12-14: the calendar's figure is Budgeted hours, the estimates' total the Budget.
    assert "Budget (linked jobs with a Budget)" in s
    assert not [k for k in s if "Budgeted hours so far" in str(k)
                or str(k).endswith("Budgeted hours")], s
    lw = s_api["last_week"]
    assert s["Last week from"] == dt.datetime(2026, 11, 9)
    assert s["Last week to"] == dt.datetime(2026, 11, 13)
    assert s["Budgeted hours for the week"] == lw["planned_hours"]
    assert s["Actual hours for the week"] == lw["actual_hours"]
    assert (s["Status filter"], s["Search"]) == ("Behind", None)
    assert "Budgeted hours for the week" not in caveats(wb), \
        "every Workday last week had a Crew size"


BARN = mob("g", "26.507, Example Barn (Lee)", "2026-11-10", "2026-11-12")   # no Crew size


@pytest.mark.parametrize("annex_linked, planned, caveat", [
    (False, None,
     "No Workday last week has a Crew size, so Budgeted hours for the week are not known."),
    (True, 5 * 2 * 8, "Some Workdays have no Crew size, so Budgeted hours for the week are short."),
])
def test_the_summary_sheet_says_when_last_weeks_planned_hours_are_short(
        client, world, annex_linked, planned, caveat):
    """The screen's Last week tile puts a caveat beside Budgeted hours for the week when a Workday
    that week has no Crew size; the file pasted into the budget report carries the same words
    beside the figure. The Barn (no Crew size) is the only linked job last week, or the Annex (two
    a day) is too."""
    google, fake = world
    google.events = google.events + [BARN]
    fake.projects = fake.projects + [project("r-7", "26.507", "Example Barn")] + (
        [project("r-3", "26.503", "Example Annex")] if annex_linked else [])
    refresh(client)
    lw = get(client)["summary"]["last_week"]
    assert lw["crew_size_missing"] is True and lw["planned_hours"] == planned
    _r, wb = download(client)
    assert summary(wb)["Budgeted hours for the week"] == planned
    assert caveats(wb)["Budgeted hours for the week"] == caveat


# ── dates and the file name ───────────────────────────────────────────────────
def test_dates_are_central_and_the_file_name_carries_the_day_it_was_made(client, world):
    """The fake Raken read finished at 15:05 UTC: 9:05 in the morning in Central. The dev box runs
    about thirteen hours ahead of Central, so its own date is never used."""
    refresh(client)
    r, wb = download(client)
    assert r.headers["content-disposition"] == \
        'attachment; filename="project-analytics-2026-11-18.xlsx"'
    s = summary(wb)
    assert s["Made"] == dt.datetime(2026, 11, 18)
    assert s["Raken as of"] == dt.datetime(2026, 11, 18, 9, 5)
    ws = wb[SHEET]
    deadline = next(c for c in ws[2] if isinstance(c.value, dt.datetime))
    assert deadline.is_date and "y" in deadline.number_format


# ── formula injection ─────────────────────────────────────────────────────────
def test_a_job_name_that_looks_like_a_formula_is_written_as_text(client, google, fake):
    evil = ['=HYPERLINK("http://evil.example","Example")', "@SUM(1+1) Example Hall",
            "+Example Yard", "-Example Shed"]
    google.events = [
        mob("f1", "26.601, %s (2) (Pat)" % evil[0], "2026-11-16", "2026-11-20"),
        mob("f2", "26.602, %s (2) (Pat)" % evil[1], "2026-11-16", "2026-11-20"),
        mob("f3", "26.603, %s (2) (Pat)" % evil[2], "2026-11-16", "2026-11-20"),
        mob("f4", "%s Annex (2) (=1+2)" % evil[3], "2026-11-16", "2026-11-20"),
    ]
    r, wb = download(client)
    api_names = [p["name"] for p in get(client)["projects"]]
    assert any(n.startswith(("=", "@", "+", "-")) for n in api_names)
    ws = wb[SHEET]
    cells = [c for row in ws.iter_rows(min_row=2) for c in row if isinstance(c.value, str)]
    risky = [c for c in cells if c.value[:1] in ("=", "+", "-", "@")]
    assert {c.value for c in risky} >= {n for n in api_names if n[:1] in "=+-@"}
    for c in risky:
        assert c.data_type == "s", c.value
        assert c.quotePrefix, "Excel keeps it as text when the cell is edited"
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        for name in z.namelist():
            if name.startswith("xl/worksheets/"):
                assert b"<f>" not in z.read(name) and b"<f " not in z.read(name), name


# ── never a 500 ───────────────────────────────────────────────────────────────
def test_a_google_failure_with_nothing_saved_still_downloads_the_plain_message(client, google, fake):
    google.fail = True
    data = get(client)
    assert data["error"] and data["projects"] == []
    _r, wb = download(client)
    ws = wb[SHEET]
    assert [c.value for c in ws[1]] == HEADERS
    assert ws["A2"].value == data["error"]
    assert summary(wb)["Note"] == data["error"]


def test_any_fault_building_the_list_still_downloads_a_workbook(client, google, fake, monkeypatch):
    def boom():
        raise RuntimeError("made-up fault")
    monkeypatch.setattr(plan_vs_actual, "fetch", boom)
    r, wb = download(client)
    assert wb[SHEET]["A2"].value == "The download could not be built just now. Try again in a minute."
    assert r.headers["content-disposition"].endswith('-2026-11-18.xlsx"')


# ── access ────────────────────────────────────────────────────────────────────
def test_every_signed_in_role_downloads_the_workbook(client, world, monkeypatch):
    """Any signed-in staff member may download it, as every Plan vs Actual route (hide-only)."""
    refresh(client)
    for role in ("user", "estimator", "admin"):
        monkeypatch.setattr(main.profiles, "get_by_email",
                            lambda e, role=role: {"id": "u", "email": e, "role": role,
                                                  "status": "active"})
        main._profile_cache_clear()
        _r, wb = download(client)
        assert len(rows(wb)) == 5, role


def test_signed_out_the_download_is_refused(client, world, monkeypatch, real_verify_token):
    """It exports every job's labor numbers: nobody signed out gets a workbook."""
    monkeypatch.setattr(supabase_client, "verify_token", real_verify_token)
    r = client.get(XLSX, headers={"authorization": ""})
    assert r.status_code == 401
    assert not r.content.startswith(b"PK"), "no workbook"


def test_a_status_that_is_not_one_of_the_four_counts_filters_nothing(client, world):
    """Only the four counts filter, on the server as on the page (P.statusFilter): anything else
    is no filter, and the Summary never repeats it."""
    refresh(client)
    for status in ("made_up_status", "BEHIND", "<b>x</b>"):
        _r, wb = download(client, status=status)
        assert len(rows(wb)) == 5, status
        assert summary(wb)["Status filter"] == "All jobs", status


def test_with_no_calendar_connected_it_downloads_the_plain_message(client, google, fake,
                                                                    monkeypatch):
    monkeypatch.delenv("PROJECT_CALENDAR_ID", raising=False)
    assert get(client)["connected"] is False
    _r, wb = download(client)
    assert wb[SHEET]["A2"].value == "The Treadwell Projects calendar is not connected yet."
    assert summary(wb)["Note"] == "The Treadwell Projects calendar is not connected yet."


def test_a_google_failure_after_a_good_read_lists_the_last_copy_and_says_when_it_was_read(
        client, world):
    """The stale copy's rows are listed, and the Note says when it was read, in Central, worded as
    the rest of the file words a time ("Nov 18, 2026, 9:05 AM")."""
    google, _fake = world
    first = get(client)
    google.fail = True
    data = get(client)
    assert data["stale"] is True and data["fetched_at"] == first["fetched_at"]
    _r, wb = download(client)
    assert len(rows(wb)) == 5
    at = dt.datetime.fromisoformat(data["fetched_at"]).astimezone(ZoneInfo("America/Chicago"))
    when = "%s %d, %d, %d:%02d %s" % (at.strftime("%b"), at.day, at.year, at.hour % 12 or 12,
                                       at.minute, "AM" if at.hour < 12 else "PM")
    note = summary(wb)["Note"]
    assert note.startswith("The calendar is the last copy read at %s (Central)." % when), note
    assert data["error"] in note


# ── the screen's words ────────────────────────────────────────────────────────
def _variants(projects):
    """The world's rows, and each kind of row the world lacks, made from them: every Raken state,
    and every way a job's budget can stand (#877)."""
    # The day-by-day plays no part in the words, and left in it makes node's command line too
    # long for Windows.
    projects = [{k: v for k, v in p.items() if k != "day_by_day"} for p in projects]
    linked = next(p for p in projects if (p.get("raken") or {}).get("state") == "linked")
    out = [dict(p) for p in projects]
    for state in ("not_connected", "expired", "not_provisioned", "unreachable", "not_refreshed",
                  None):
        out.append(dict(linked, raken={"state": state} if state else {}))
    for budget in ({"state": "not_read"}, {"state": "none", "reason": "no_estimate"},
                   {"state": "none", "reason": "no_man_hours"}, {"state": "suggested"},
                   {"state": "found", "how": "name", "budgeted_hours": 40},
                   {"state": "found", "how": "confirmed", "budgeted_hours": 40}, None):
        out.append(dict(linked, budget=budget))
    return out


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_workbook_words_a_row_as_the_page_does(client, world):
    """The Statuses, the Workdays left and the Notes are the page's own words (statusChips,
    leftLabel, rakenLabel, budgetCells' note), so rewording one on the page alone fails here. Two
    notes are worded for a spreadsheet on purpose and are not compared: a Job number two Raken
    projects carry (the page names them; the file names no Raken project) and the booked days a
    Behind read covered (the page's "2 of 2" beside the figure)."""
    refresh(client)
    rows_in = _variants(get(client)["projects"])
    got = run_core("out(%s.map((p) => [P.statusChips(p).map((c) => c.label).join(', '),"
                   " P.leftLabel(p), p.raken && p.raken.state === 'linked'"
                   " ? '' : P.rakenLabel(p), P.budgetCells(p).note, P.budgetCells(p).budgeted]))"
                   % json.dumps(rows_in))
    for p, (statuses, left, note, budget_note, budgeted) in zip(rows_in, got):
        row = dict(zip(HEADERS, plan_vs_actual_xlsx.job_row(p)))
        notes = (row["Notes"] or "").split("; ")
        # The budget's note and figure (#877) are the job's own: every row, linked or not.
        assert (budget_note in notes) if budget_note else True, (p["name"], budget_note, notes)
        assert budgeted == ("—" if row["Budget"] is None
                            else "{:,}".format(round(row["Budget"]))), p["name"]
        assert (row["Statuses"] or "") == statuses, p["name"]
        n = row["Workdays left"]
        assert left == (n if isinstance(n, str) else
                        "%d workday%s left" % (n, "" if n == 1 else "s")), p["name"]
        notes = (row["Notes"] or "").split("; ")
        assert (note in notes) if note else True, (p["name"], note, notes)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_caveat_beside_last_weeks_planned_hours_is_the_tiles_own(client, world):
    weeks = [{"crew_size_missing": True, "planned_hours": 80},
             {"crew_size_missing": True, "planned_hours": None},
             {"crew_size_missing": False, "planned_hours": 80}]
    for w in weeks:
        w.update({"from": "2026-11-09", "to": "2026-11-13", "jobs": 2, "raken": "read",
                  "actual_hours": 60})
    got = run_core("out(%s.map((w) => P.lastWeekTile({summary: {last_week: w}}).note))"
                   % json.dumps(weeks))
    for w, note in zip(weeks, got):
        caveat = plan_vs_actual_xlsx._planned_caveat(w)
        assert note.endswith(" " + caveat) if caveat else "Crew size" not in note, (w, note)


# ── the Work type and Foreman filters (#819) ──────────────────────────────────
# Two more jobs, both Polish (Google colour 9): the Hall has no Foreman, the Yard's is "pat" in lower
# case. With them the list holds Epoxy (the Clinic), Polish (Hall, Yard) and Work type unknown (the
# rest), and Foremen Pat (Clinic, Gym, Yard), Sam (Depot), Lee (Annex, the Shop) and none.
HALL = mob("h", "26.506, Example Hall (2)", "2026-11-16", "2026-11-20", "9")
YARD = mob("y", "26.507, Example Yard (3) (pat)", "2026-11-16", "2026-11-19", "9")

CLINIC_ROW, DEPOT_ROW = ("26.501", "Example Clinic"), ("26.502", "Example Depot")
ANNEX_ROW, SHOP_ROW = ("26.503", "Example Annex"), (None, "Example Shop")
GYM_ROW, HALL_ROW, YARD_ROW = ("26.505", "Example Gym"), ("26.506", "Example Hall"), \
    ("26.507", "Example Yard")


@pytest.fixture
def crews(world):
    google, fake = world
    google.events = google.events + [HALL, YARD]
    return google, fake


def test_the_work_type_and_foreman_filters_pick_the_rows(client, crews):
    """Worked out by hand from the events above, in the server's order (Deadline, then name)."""
    refresh(client)
    every = [ANNEX_ROW, SHOP_ROW, YARD_ROW, CLINIC_ROW, DEPOT_ROW, HALL_ROW, GYM_ROW]
    assert names(download(client)[1]) == every
    assert names(download(client, work_type="Polish")[1]) == [YARD_ROW, HALL_ROW]
    assert names(download(client, work_type="polish")[1]) == [YARD_ROW, HALL_ROW]
    assert names(download(client, work_type="Epoxy")[1]) == [CLINIC_ROW]
    assert names(download(client, work_type="Work type unknown")[1]) == [
        ANNEX_ROW, SHOP_ROW, DEPOT_ROW, GYM_ROW]
    assert names(download(client, foreman="Pat")[1]) == [YARD_ROW, CLINIC_ROW, GYM_ROW]
    assert names(download(client, foreman=" LEE ")[1]) == [ANNEX_ROW, SHOP_ROW]
    assert names(download(client, foreman="(none)")[1]) == [HALL_ROW]
    assert names(download(client, work_type="Polish", foreman="PAT")[1]) == [YARD_ROW]
    assert names(download(client, work_type="Polish", status="not_linked")[1]) == [
        YARD_ROW, HALL_ROW]
    assert names(download(client, work_type="Work type unknown", status="behind")[1]) == [
        DEPOT_ROW]
    assert names(download(client, q="example", work_type="Work type unknown",
                          foreman="Lee")[1]) == [ANNEX_ROW, SHOP_ROW]
    # A value the page does not offer filters nothing there, so nothing here.
    assert names(download(client, work_type="Combo")[1]) == every
    assert names(download(client, work_type="Polish", foreman="Juan")[1]) == [YARD_ROW, HALL_ROW]


def test_the_summary_sheet_names_the_work_type_and_foreman_filters(client, crews):
    refresh(client)
    s = summary(download(client, work_type="polish", foreman="(none)")[1])
    assert (s["Work type filter"], s["Foreman filter"]) == ("Polish", "No foreman")
    assert (s["Jobs in the list"], s["Jobs in this file"]) == (7, 1)
    s = summary(download(client, foreman="lee")[1])
    assert (s["Work type filter"], s["Foreman filter"]) == ("All", "Lee")
    s = summary(download(client, work_type="Combo", foreman="Juan")[1])
    assert (s["Work type filter"], s["Foreman filter"]) == ("All", "All")


def _page_rows_filtered(data, q, status, work_type, foreman):
    """What the page lists: the filters in force for the view (P.viewFilters: the count only while
    the counts are known, a Work type or Foreman only when the selects offer it), then
    P.visibleProjects with all four."""
    view = {"q": q, "status": status, "work_type": work_type, "foreman": foreman}
    script = ("const P = require(%s);\nconst d = %s;\n"
              "const f = P.viewFilters(d, %s);\n"
              "const out = P.visibleProjects(d.projects, f.q, f.status, f)"
              ".map(p => [p.job_number, p.name]);\n"
              "console.log(JSON.stringify(out));"
              % (json.dumps(str(CORE)), json.dumps(data), json.dumps(view)))
    proc = subprocess.run([NODE, "-e", script], capture_output=True, text=True, encoding="utf-8",
                          timeout=60, cwd=str(FRONTEND))
    assert proc.returncode == 0, proc.stderr
    return [tuple(x) for x in json.loads(proc.stdout.strip().splitlines()[-1])]


FILTER_INPUTS = [
    ("", "", "Polish", ""), ("", "", "POLISH ", ""), ("", "", "Epoxy", ""), ("", "", "Gyp", ""),
    ("", "", "Work type unknown", ""), ("", "", "work type UNKNOWN", ""), ("", "", "Combo", ""),
    ("", "", "", "Pat"), ("", "", "", "  pat  "), ("", "", "", "LEE"), ("", "", "", "(none)"),
    ("", "", "", "( none )"), ("", "", "", "Juan"), ("", "", "Polish", "pat"),
    ("", "behind", "Work type unknown", "sam"), ("", "not_linked", "Polish", ""),
    ("example", "", "", "lee"), ("yard", "", "polish", "(none)"), ("", "on_plan", "Epoxy", "Pat"),
    ("", "", "x" * 5000, "y" * 5000), ("", "", "Polish" + " " * 300 + "zzz", ""),
    ("", "", "", "Pat" + " " * 300), ("", "", "", "\u00a0Pat\u3000"),
    ("", "made_up", "<b>Polish</b>", "\u0000")]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_page_and_the_server_list_the_same_rows_with_the_work_type_and_foreman(client, crews):
    """The server's work_type_filter, foreman_filter and visible_projects are the page's rule
    written once more. Same inputs, same rows, before Raken is read and after."""
    for stage in ("before", "after"):
        if stage == "after":
            refresh(client)
        data = get(client)
        for q, status, wt, fm in FILTER_INPUTS:
            _r, wb = download(client, q=q, status=status, work_type=wt, foreman=fm)
            assert names(wb) == _page_rows_filtered(data, q, status, wt, fm), (
                stage, q, status, wt[:20], fm[:20])


def test_the_new_parameters_are_capped_and_never_500(client, crews, monkeypatch):
    """Like `q`, each is cut to SEARCH_MAX before it is read; a long or odd value is no filter,
    never a 500, and a fault building the list still downloads a workbook."""
    refresh(client)
    for params in ({"work_type": "x" * 20000}, {"foreman": "y" * 20000},
                   {"work_type": "\u0000\ufeff", "foreman": "%00"},
                   {"work_type": ["Polish", "Epoxy"]}):
        r = client.get(XLSX, params=params)
        assert r.status_code == 200, params
    # "Polish", 300 spaces, "zzz": only "Polish" and spaces survive the 200-character cut, so the
    # file is the Polish jobs. Uncut it would name no Work type and filter nothing.
    _r, wb = download(client, work_type="Polish" + " " * 300 + "zzz",
                      foreman="Pat" + " " * 300 + "zzz")
    assert names(wb) == [YARD_ROW]
    s = summary(wb)
    # The Foreman is named as the list first spells it: the Yard (Deadline 19 Nov) comes before
    # the Clinic and writes it "pat".
    assert (s["Work type filter"], s["Foreman filter"]) == ("Polish", "pat")

    def boom(*a, **k):
        raise RuntimeError("made-up fault")
    monkeypatch.setattr(plan_vs_actual_xlsx, "build", boom)
    r, wb = download(client, work_type="Polish", foreman="Pat")
    assert wb[SHEET]["A2"].value == plan_vs_actual_xlsx.ERR_BUILD


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_page_and_the_server_name_the_same_no_foreman_value():
    got = run_core("out([P.FOREMAN_NONE, P.WORK_TYPE_UNKNOWN_LABEL, P.SEARCH_MAX])")
    assert got == [plan_vs_actual.FOREMAN_NONE, plan_vs_actual.WORK_TYPE_UNKNOWN_LABEL,
                   plan_vs_actual.SEARCH_MAX]


def test_a_budget_still_looked_for_in_dropbox_says_so_in_the_download():
    """As the page does (#903): while Dropbox is read, never "No estimate found"."""
    looking = {"budget": {"state": "none", "reason": "no_estimate", "looking": True}}
    assert plan_vs_actual_xlsx.budget_note(looking) == "Reading budget from Dropbox…", \
        "the words the page writes in the row and the detail (#954)"
    assert plan_vs_actual_xlsx.budget_note(
        {"budget": {"state": "none", "reason": "no_estimate"}}) == "No estimate found"
