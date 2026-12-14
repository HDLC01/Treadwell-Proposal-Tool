"""Budgeted hours found for the jobs that had none (#903, spec #901).

On prod 27 of 29 calendar jobs showed no Budgeted hours. The causes, each reproduced here with a
FAKE Dropbox (test_pva_dropbox.FakeDropbox) and workbooks made up with openpyxl, through the Project
Analytics API (the list GET, and the daily run that keeps the day's snapshot):

  * a won job's estimate folder is moved into Projects ("<Job number> <name>", Gyp's under
    "$Gyp Underlayment Projects", old ones under "$Archive"), where nothing looked: the job's folder
    there is found BY ITS JOB NUMBER, ahead of any name match, the "G" kept; when it gives no
    figure, the tool's name match still counts, and Estimating's only when strong;
  * a sheet still at the template's sample figures (no square or linear feet typed on it) is never
    a budget, even when another sheet of the workbook is priced;
  * the sheet read is the Work type's "Final" one when there is one, then its own, then any other
    sheet of its type ("Epoxy (Base)", "Demo + Polish"), never an "old" or "blank" one first, and
    of Gyp sheets priced alike, the template's own before one Kyle added;
  * a workbook named with a year ("(2026)") is not a copy; one in an "OLD" sub-folder is read last;
  * a Dropbox folder is suggested by name only when the two names share a word of their own, never
    only "Senior" or "Suites";
  * while Dropbox is still being read the job says so ("looking"), never "No estimate found";
  * the daily run waits (bounded) for Dropbox before it keeps the day's snapshot.

"Today" is Wednesday 2026-11-18 (Central). PUBLIC REPO: every job, folder and figure is made up.
"""
import pytest

import plan_vs_actual
import pva_dropbox
import pva_refresh_worker as worker
from test_pva_budget import as_admin, drafts, estimate, mob_for  # noqa: F401
from test_pva_daily_refresh import (_isolate_state, at, linked, raken_clock, rows,  # noqa: F401
                                    snaps)
from test_pva_dropbox import (CLINIC, GYP, KYLE, LABEL, book, day, dbx, look)  # noqa: F401
from test_raken_actuals import (JOB, _clean, by_key, client, fake, get, google,  # noqa: F401
                                refresh)

PROJECTS = "/2023 Treadwell Team Folder/Projects"
GYP_PROJECTS = PROJECTS + "/$Gyp Underlayment Projects"
ARCHIVE = PROJECTS + "/$Archive"
EPOXY, POLISH, GYP_COLOUR = "11", "9", "10"

# Where each Work type's square feet, their unit label and man-hours sit (estimate_writer's cells,
# as in Kyle's template).
_AT = {"Epoxy": ("E20", "F20", "SF -- System 1", "F73", "G73"),
       "Polish": ("E18", "F18", "SF", "F67", "G67"),
       "Gyp": ("G9", "F9", "SF - Soft Surfaces: ", "G72", "H72"),
       "Seal": ("E18", "F18", "SF", "F67", "G67")}


def sheet(hours, kind="Epoxy", feet=1200):
    """A sheet's cells: its man-hours beside their label, and its square feet beside their unit
    (feet None: none typed, the template's sample figures)."""
    feet_at, unit_at, unit, hours_at, label_at = _AT[kind]
    cells = {hours_at: hours, label_at: LABEL, unit_at: unit}
    if feet is not None:
        cells[feet_at] = feet
    return cells


def job(title, colour, eid="j"):
    ev = mob_for(eid, title)
    ev["colorId"] = colour
    return ev


def budget_of(client, key):  # noqa: F811
    return by_key(look(client))[key]["budget"]


# ── found by Job number in Projects ───────────────────────────────────────────
BAKERY = PROJECTS + "/26.540 Example Bakery !"
BAKERY_BOOK = (BAKERY + "/26.04.02 Example Bakery Shop/Numbers 4.1.26"
               "/$ estimate sheet - Example Bakery.xlsx")
BAKERY_JOB = "26.540, Example Bakery Remodel - 1st Phase (3) (Lee)"


def test_a_won_jobs_estimate_is_found_in_projects_by_its_job_number(
        client, google, dbx):  # noqa: F811
    """The estimate folder of a won job sits inside its Projects folder; a workbook that is not an
    estimate there is never read, nor the folder of a longer number starting the same."""
    google.events = [job(BAKERY_JOB, EPOXY)]
    dbx.file(BAKERY_BOOK, book({"Epoxy": sheet(210)}), day(4, 2))
    dbx.file(BAKERY + "/Project Management/Pre-Construction/Epoxy Minimum Quantities.xlsx",
             book({"Epoxy": sheet(999)}), day(10, 1))
    # Listed before the job's own folder ("$Archive" sorts first), so only its number keeps it out.
    dbx.file(ARCHIVE + "/26.5401 Example Bakery Annex/$ estimate sheet - Example Bakery Annex.xlsx",
             book({"Epoxy": sheet(777)}), day(5, 1))
    b = budget_of(client, "job:26.540")
    assert (b["state"], b["how"], b["budgeted_hours"]) == ("found", "job_number", 210)
    assert [(e["name"], e["file"], e["source"]) for e in b["estimates"]] == [
        ("Example Bakery", "$ estimate sheet - Example Bakery.xlsx", "dropbox")]


@pytest.mark.parametrize("title, colour, folder, hours", [
    ("G26.541, Example Flats (4) (Lee)", GYP_COLOUR, GYP_PROJECTS + "/G26.541 Example Flats !",
     431.5),
    ("26.542, Example Garage (2) (Lee)", EPOXY, ARCHIVE + "/26.542 Example Garage", 88),
], ids=["gyp-underlayment-projects", "archive"])
def test_gyp_and_archived_jobs_are_found_by_job_number_the_g_kept(
        client, google, dbx, title, colour, folder, hours):  # noqa: F811
    google.events = [job(title, colour)]
    kind = "Gyp" if colour == GYP_COLOUR else "Epoxy"
    title_of = 'Gyp (FR)' if kind == "Gyp" else "Epoxy"
    dbx.file(folder + "/Numbers/$ estimate sheet - Example.xlsx",
             book({title_of: sheet(hours, kind)}), day(3, 1))
    # The same number without its "G" is another job.
    dbx.file(PROJECTS + "/26.541 Example Flats/$ estimate sheet - Example Flats.xlsx",
             book({"Gyp (FR)": sheet(999, "Gyp"), "Epoxy": sheet(999)}), day(9, 1))
    key = "job:" + title.split(",")[0]
    b = budget_of(client, key)
    assert (b["state"], b["how"], b["budgeted_hours"]) == ("found", "job_number", hours)


def test_the_job_number_folder_wins_over_another_jobs_folder_of_a_like_name(
        client, google, dbx):  # noqa: F811
    """Topeka Senior Villas was suggested Greendale Senior Village's hours: the job's own folder,
    found by its Job number, is its budget."""
    google.events = [job("G26.543, Example Senior Villas (4) (Lee)", GYP_COLOUR)]
    dbx.file(GYP + "/26.02.02 Example Senior Village/$ estimate sheet - Example Senior.xlsx",
             book({"Gyp (FR)": sheet(441.7, "Gyp")}), day(2, 2))
    dbx.file(GYP_PROJECTS + "/G26.543 Example Senior Villas !/26.01.20 Example Senior Villas"
             "/Numbers/$ estimate sheet - Example Senior Villas.xlsx",
             book({"Gyp (FR)": sheet(588.26, "Gyp")}), day(1, 20))
    b = budget_of(client, "job:G26.543")
    assert (b["state"], b["how"], b["budgeted_hours"]) == ("found", "job_number", 588.26)
    assert b["suggestion"] is None


def test_the_job_number_in_dropbox_comes_before_a_name_match_in_the_tool(
        client, google, drafts, dbx):  # noqa: F811
    google.events = [job(BAKERY_JOB, EPOXY)]
    drafts.rows = [estimate("d-1", "Example Bakery Remodel", "", 50)]
    dbx.file(BAKERY_BOOK, book({"Epoxy": sheet(210)}), day(4, 2))
    b = budget_of(client, "job:26.540")
    assert (b["state"], b["how"], b["budgeted_hours"]) == ("found", "job_number", 210)


def test_a_job_number_folder_with_no_figure_leaves_the_name_match_in_the_tool(
        client, google, drafts, dbx):  # noqa: F811
    """The tool filed the workbook (its formulas never worked out by Excel): no figure in Dropbox,
    and the tool's own estimate, matched by name, still counts."""
    google.events = [job(BAKERY_JOB, EPOXY)]
    drafts.rows = [estimate("d-1", "Example Bakery Remodel", "", 50)]
    dbx.file(BAKERY_BOOK, book({"Epoxy": {"E20": 1200, "F73": "=A47*B47", "G73": LABEL}}),
             day(4, 2))
    b = budget_of(client, "job:26.540")
    assert (b["state"], b["how"], b["budgeted_hours"]) == ("found", "name", 50)


CHICK = PROJECTS + "/26.550 Example Chick Olathe $/26.10.07 Example Chick Olathe/Numbers 8.24.26"
CHICK_JOB = "26.550, Example Chick Olathe $ - 1 Phase (3) (Lee)"
UNWORKED = book({"Epoxy": {"E20": 1200, "F73": "=A47*B47", "G73": LABEL}})


def test_a_job_whose_own_folder_gives_no_figure_is_never_suggested_another_by_name(
        client, google, dbx):  # noqa: F811
    """Its own folder in Projects is known, so a folder in Estimating close by letters ("Olathe")
    is another job's: no suggestion, and the page says why its own gave no figure."""
    google.events = [job(CHICK_JOB, EPOXY)]
    dbx.file(CHICK + "/$ Example_Chick_estimate.xlsx", UNWORKED, day(10, 7))
    dbx.file(KYLE + "/26.01.20 Olathe Example Rooms/$ estimate sheet - 1.20.xlsx",
             book({"Epoxy": sheet(384)}), day(1, 20))
    b = budget_of(client, "job:26.550")
    assert (b["state"], b["reason"], b["suggestion"]) == ("none", "no_man_hours", None)
    assert b["skipped"] == ("“$ Example_Chick_estimate.xlsx” was skipped: the Man Hour Budget on"
                            " its Epoxy sheet is not a number.")


def test_a_job_whose_own_folder_gives_no_figure_still_links_a_strong_name_match(
        client, google, dbx):  # noqa: F811
    google.events = [job(CHICK_JOB, EPOXY)]
    dbx.file(CHICK + "/$ Example_Chick_estimate.xlsx", UNWORKED, day(10, 7))
    dbx.file(KYLE + "/26.08.24 Example Chick Olathe/$ estimate sheet - Example Chick.xlsx",
             book({"Epoxy": sheet(96)}), day(8, 24))
    b = budget_of(client, "job:26.550")
    assert (b["state"], b["how"], b["budgeted_hours"]) == ("found", "name", 96)


def test_of_gyp_sheets_priced_alike_the_templates_own_comes_before_one_added(
        client, google, dbx):  # noqa: F811
    """The tool writes Gyp's square feet to every Gyp sheet, and Kyle's added sheets copy them: with
    no "Final" sheet, the template's own Gyp sheet first in the workbook is read, as before #903."""
    google.events = [job("G26.551, Example Suites (4) (Lee)", GYP_COLOUR)]
    dbx.file(GYP_PROJECTS + "/G26.551 Example Suites/Numbers/$ estimate sheet - Suites.xlsx",
             book({"Epoxy": {"A1": 1}, 'Gyp 1"': sheet(297.05, "Gyp"),
                   "Gyp (USG N12ULTRA)": sheet(259.72, "Gyp"),
                   "Gyp (FR)": sheet(0, "Gyp", feet=0)}),
             day(10, 7))
    b = budget_of(client, "job:G26.551")
    assert (b["state"], b["budgeted_hours"]) == ("found", 259.72)


def test_a_newer_workbook_in_an_old_sub_folder_is_read_last(client, google, dbx):  # noqa: F811
    google.events = [job("G26.546, Example Ridge P2 (4) (Lee)", GYP_COLOUR)]
    ridge = GYP_PROJECTS + "/G26.546 Example Ridge P2 !/25.08.11 Example Ridge Phase 2"
    dbx.file(ridge + "/OLD project G24.107 Example Ridge !/24.03.12 Example Ridge"
             "/$estimate sheet - Example Ridge.xlsx", book({"Gyp (FR)": sheet(430.07, "Gyp")}),
             day(10, 1))
    dbx.file(ridge + "/Numbers 8.11.25/$ estimate sheet - Example Ridge Phase 2.xlsx",
             book({"Gyp (FR)": sheet(512, "Gyp")}), day(8, 11, 2025))
    b = budget_of(client, "job:G26.546")
    assert (b["state"], b["budgeted_hours"]) == ("found", 512)


@pytest.mark.parametrize("folder, title, key", [
    (GYP_PROJECTS + "/G26.552 Example Ridge P2/25.08.11 Example Ridge Phase 2",
     "G26.552, Example Ridge P2 (4) (Lee)", "job:G26.552"),
    (CLINIC, "26.501, Example Clinic (3) (Pat)", "job:26.501"),
], ids=["projects", "estimating"])
def test_a_newer_workbook_in_an_old_folder_inside_numbers_is_read_last(
        client, google, dbx, folder, title, key):  # noqa: F811
    google.events = [job(title, GYP_COLOUR)]
    dbx.file(folder + "/Numbers 7.11.25/Old Proposals/$estimate sheet - Example.xlsx",
             book({"Gyp (FR)": sheet(418.63, "Gyp")}), day(10, 1))
    dbx.file(folder + "/Numbers 7.11.25/$ estimate sheet - Example (REV1).xlsx",
             book({"Gyp (FR)": sheet(331.2, "Gyp")}), day(2, 20))
    b = budget_of(client, key)
    assert (b["state"], b["budgeted_hours"]) == ("found", 331.2)


def test_in_a_won_jobs_folder_the_estimate_under_numbers_comes_before_a_newer_one_elsewhere(
        client, google, dbx):  # noqa: F811
    """A Projects folder also holds the job's running paperwork: a change order's estimate made
    after the job was won is not the estimate the job was bid on."""
    google.events = [job(BAKERY_JOB, EPOXY)]
    dbx.file(BAKERY_BOOK, book({"Epoxy": sheet(210)}), day(4, 2))
    dbx.file(BAKERY + "/Project Management/Change Orders/CO 2 estimate - Example Bakery.xlsx",
             book({"Epoxy": sheet(999)}), day(10, 1))
    b = budget_of(client, "job:26.540")
    assert (b["state"], b["how"], b["budgeted_hours"]) == ("found", "job_number", 210)


def test_in_a_won_jobs_folder_an_estimate_outside_numbers_is_still_read_when_none_is_in_it(
        client, google, dbx):  # noqa: F811
    google.events = [job(BAKERY_JOB, EPOXY)]
    dbx.file(BAKERY + "/26.04.02 Example Bakery Shop/$ estimate sheet - Example Bakery.xlsx",
             book({"Epoxy": sheet(210)}), day(4, 2))
    b = budget_of(client, "job:26.540")
    assert (b["state"], b["budgeted_hours"]) == ("found", 210)


def test_a_workbook_named_with_a_year_is_not_a_copy(client, google, dbx):  # noqa: F811
    google.events = [JOB]
    dbx.file(CLINIC + "/Numbers/$ estimate sheet - Example Clinic (2026).xlsx",
             book({"Epoxy": sheet(412)}), day(6, 20))
    b = budget_of(client, "job:26.501")
    assert (b["state"], b["budgeted_hours"]) == ("found", 412)


# ── the template's sample figures, and which sheet ────────────────────────────
@pytest.mark.parametrize("colour, sheets, kind", [
    (EPOXY, {"Epoxy": sheet(120, feet=None), "Polish": sheet(300, "Polish")}, "Epoxy"),
    (POLISH, {"Polish": sheet(144, "Polish", feet=None), "Epoxy": sheet(300)}, "Polish"),
], ids=["epoxy", "polish"])
def test_a_sheet_still_at_the_templates_sample_figures_is_never_a_budget(
        client, google, dbx, colour, sheets, kind):  # noqa: F811
    """Another sheet of the workbook is priced, so it is no untouched template; the job's own sheet
    still has no feet typed on it, and its man-hours are the template's sample."""
    google.events = [job("26.501, Example Clinic (3) (Pat)", colour)]
    sheets = dict(sheets)
    sheets[kind] = dict(sheets[kind], B1="Example Clinic")
    dbx.file(CLINIC + "/Numbers/$ estimate sheet - Example Clinic.xlsx", book(sheets), day(6, 20))
    b = budget_of(client, "job:26.501")
    assert (b["state"], b["reason"], b["budgeted_hours"]) == ("none", "no_man_hours", None)
    assert b["skipped"] == (
        "“$ estimate sheet - Example Clinic.xlsx” was skipped: no square or linear feet are typed"
        " on its " + kind + " sheet, so its man-hours are the template's sample.")


@pytest.mark.parametrize("sheets, kind", [
    ({"Seal": sheet(12, "Seal", feet=None), "Epoxy": sheet(300)}, "Seal"),
    ({"Seal": sheet(12, "Seal", feet=None), "Seal (+Jnts)": sheet(28, "Seal", feet=None),
      "Epoxy": sheet(300)}, "Seal"),
    ({"Gyp (FR)": sheet(64, "Gyp", feet=None), "Epoxy": sheet(300)}, "Gyp"),
], ids=["one-seal-sheet", "both-seal-sheets", "gyp"])
def test_no_sheet_of_a_work_type_gives_its_sample_figure(sheets, kind):
    got = pva_dropbox.read_figures(book(sheets))
    assert got[kind]["hours"] is None and got[kind]["skip"] == pva_dropbox.SKIP_UNPRICED
    assert got["Epoxy"]["hours"] == 300


@pytest.mark.parametrize("title, kind, cells", [
    ("Epoxy (Final)", "Epoxy", {"E20": 1.25, "F73": 120, "G73": LABEL}),
    ("Demo + Polish", "Polish", {"E18": "Grind", "F67": 144, "G67": LABEL}),
    ("Gyp 1\"", "Gyp", {"G9": 46, "F9": "Mobs", "G72": 64, "H72": LABEL}),
], ids=["epoxy-price-where-feet-are", "polish-text-where-feet-are", "gyp-other-label"])
def test_a_sheet_laid_out_unlike_the_template_gives_no_sample_figure(title, kind, cells):
    """A sheet estimate_writer does not know is read with its Work type's cells only where the
    template's layout is there: its feet beside their unit ("SF", "LF"). Something else in that
    cell (a price, a word) says nothing about whether the job was priced on it."""
    got = pva_dropbox.read_figures(book({title: cells, "Takeoff": {"A1": 1}}))
    assert got[kind]["hours"] is None and got[kind]["skip"] == pva_dropbox.SKIP_UNPRICED


@pytest.mark.parametrize("colour, sheets, hours, read_on", [
    (POLISH, {"Epoxy": sheet(1474), "Polish (Final)": sheet(2048, "Polish"),
              "Polish": sheet(1168, "Polish")}, 2048, "Polish (Final)"),
    (EPOXY, {"Epoxy (Final)": sheet(720), "Epoxy (Base)": sheet(560), "Takeoff": {"A1": 1}}, 720,
     "Epoxy (Final)"),
    (EPOXY, {"Epoxy old": sheet(90), "Epoxy (Base)": sheet(560)}, 560, "Epoxy (Base)"),
    (POLISH, {"Demo": {"A1": "Demo"}, "Demo + Polish": sheet(400, "Polish"),
              "Epoxy": sheet(120, feet=None)}, 400, "Demo + Polish"),
    (GYP_COLOUR, {"Gyp (USG N25)": sheet(588.26, "Gyp"), "Gyp (Final)": sheet(600, "Gyp")}, 600,
     "Gyp (Final)"),
], ids=["polish-final", "epoxy-variants-only", "old-sheet-last", "demo-plus-polish", "gyp-final"])
def test_the_final_sheet_then_the_work_types_own_then_any_of_its_kind(
        client, google, dbx, colour, sheets, hours, read_on):  # noqa: F811
    """The estimate found carries the sheet it was read on, so the page names that sheet (the
    Projected total hours cell's source label), never one guessed from the Work type."""
    google.events = [job("26.501, Example Clinic (3) (Pat)", colour)]
    dbx.file(CLINIC + "/Numbers/$ estimate sheet - Example Clinic.xlsx", book(sheets), day(6, 20))
    b = budget_of(client, "job:26.501")
    assert (b["state"], b["budgeted_hours"]) == ("found", hours)
    assert [(e["file"], e["sheet"]) for e in b["estimates"]] == [
        ("$ estimate sheet - Example Clinic.xlsx", read_on)]



# ── suggestions by name ───────────────────────────────────────────────────────
def test_a_folder_sharing_only_a_common_word_is_not_suggested(client, google, dbx):  # noqa: F811
    """Home 2 Suites was suggested Homewood Suites' hours, Topeka Senior Villas Greendale Senior
    Village's: close by letters, nothing in common but "Suites" or "Senior"."""
    google.events = [job("G26.547, Example Senior Villas (4) (Lee)", GYP_COLOUR, "a"),
                     job("G26.548, Example Home 2 Suites (4) (Lee)", GYP_COLOUR, "b")]
    dbx.file(GYP + "/26.02.02 Greenfield Senior Village/$ estimate sheet - Greenfield.xlsx",
             book({"Gyp (FR)": sheet(441.7, "Gyp")}), day(2, 2))
    dbx.file(GYP + "/26.03.11 Examplewood Suites Olathe/$ estimate sheet - Examplewood.xlsx",
             book({"Gyp (FR)": sheet(881.87, "Gyp")}), day(3, 11))
    rows_ = by_key(look(client))
    for key in ("job:G26.547", "job:G26.548"):
        b = rows_[key]["budget"]
        assert (b["state"], b["suggestion"]) == ("none", None), key


def test_a_folder_named_for_another_work_type_is_only_suggested(client, google, dbx):  # noqa: F811
    """The Epoxy job "Example Grill Epoxy" and the folder "Example Grill Polish" clean to one name:
    another job of that name, so a suggestion at most."""
    google.events = [job("Example Grill Epoxy (3) (Lee)", EPOXY)]
    dbx.file(KYLE + "/26.07.07 Example Grill Polish/$ estimate sheet - Example Grill.xlsx",
             book({"Epoxy": sheet(96), "Polish": sheet(300, "Polish")}), day(7, 7))
    rows_ = [r for r in look(client)["projects"] if r["name"].startswith("Example Grill")]
    b = rows_[0]["budget"]
    assert (b["state"], b["budgeted_hours"]) == ("suggested", None)
    assert b["suggestion"]["man_hours"] == 96


def test_a_folder_named_for_another_work_type_never_says_why_it_gave_no_figure(
        client, google, dbx):  # noqa: F811
    """Another job's folder giving no figure is not the job's reason for having none."""
    google.events = [job("Example Grill Epoxy (3) (Lee)", EPOXY)]
    dbx.file(KYLE + "/26.07.07 Example Grill Polish/$ estimate sheet - Example Grill.xlsx",
             book({"Epoxy": sheet(120, feet=None), "Polish": sheet(300, "Polish")}), day(7, 7))
    rows_ = [r for r in look(client)["projects"] if r["name"].startswith("Example Grill")]
    b = rows_[0]["budget"]
    assert (b["state"], b["reason"], b.get("skipped")) == ("none", "no_estimate", None)


def test_a_job_named_for_its_phase_links_its_folder_by_name(client, google, dbx):  # noqa: F811
    """"Example Chapel Restroom - 1st Phase" is the folder "Example Chapel Restroom"."""
    google.events = [job("26.549, Example Chapel Restroom - 1st Phase (3) (Lee)", EPOXY)]
    dbx.file(KYLE + "/26.07.07 Example Chapel Restroom/$ estimate sheet - Example Chapel.xlsx",
             book({"Epoxy": sheet(56)}), day(7, 7))
    b = budget_of(client, "job:26.549")
    assert (b["state"], b["how"], b["budgeted_hours"]) == ("found", "name", 56)


# ── while Dropbox is read ─────────────────────────────────────────────────────
def test_while_dropbox_is_read_the_job_says_it_is_looking(client, google, dbx):  # noqa: F811
    google.events = [job(BAKERY_JOB, EPOXY)]
    dbx.file(BAKERY_BOOK, book({"Epoxy": sheet(210)}), day(4, 2))
    first = by_key(get(client))["job:26.540"]["budget"]
    assert (first["state"], first.get("looking")) == ("none", True)
    assert pva_dropbox.wait_idle(10)
    b = by_key(get(client))["job:26.540"]["budget"]
    assert b["budgeted_hours"] == 210 and "looking" not in b


def test_a_linked_job_whose_budget_is_still_read_is_never_on_plan_until_it_is_read(
        client, google, fake, dbx):  # noqa: F811
    """After a restart (#954): its budget is not known yet, so it is not called On plan (it could
    be Over budget) and the summary counts it under none; once Dropbox has answered, the next GET
    shows its Budget and calls it On plan, with no refresh of Raken."""
    import threading
    google.events = [JOB]
    linked(fake)
    dbx.file(CLINIC + "/Numbers/$ estimate sheet - Example Clinic.xlsx",
             book({"Epoxy": sheet(412)}), day(6, 20))
    dbx.gate = threading.Event()
    body = refresh(client)
    p = by_key(body)["job:26.501"]
    assert p["raken"]["state"] == "linked" and p["budget"].get("looking") is True
    assert p["statuses"] == [], "never On plan while its budget is still being read"
    assert body["summary"]["counts"]["on_plan"] == 0 and body["summary"]["unflagged"] == 1
    raken_reads = (fake.project_calls, len(fake.card_calls))
    dbx.gate.set()
    assert pva_dropbox.wait_idle(10)
    body = get(client)
    p = by_key(body)["job:26.501"]
    assert p["budget"]["budgeted_hours"] == 412 and "looking" not in p["budget"]
    assert p["statuses"] == ["on_plan"] and body["summary"]["unflagged"] == 0
    assert (fake.project_calls, len(fake.card_calls)) == raken_reads, "the GET never reads Raken"


@pytest.mark.parametrize("down", [False, True], ids=["nothing-there", "dropbox-down"])
def test_once_dropbox_has_answered_or_failed_the_job_is_no_longer_looking(
        client, google, dbx, down):  # noqa: F811
    google.events = [job("26.545, Example Nowhere (2) (Lee)", EPOXY)]
    dbx.fail = down
    b = budget_of(client, "job:26.545")
    assert (b["state"], b["reason"]) == ("none", "no_estimate") and "looking" not in b


def test_the_daily_run_waits_for_dropbox_before_it_keeps_the_snapshot(
        client, google, fake, dbx, snaps, monkeypatch):  # noqa: F811
    """After a restart nothing of Dropbox is in memory: the 8 AM run keeps the budget Dropbox
    gives, not "No estimate found"."""
    google.events = [JOB]
    linked(fake)
    dbx.file(CLINIC + "/Numbers/$ estimate sheet - Example Clinic.xlsx",
             book({"Epoxy": sheet(412)}), day(6, 20))
    raken_clock(monkeypatch, at(2026, 11, 18, 14, 0))
    worker._tick(at(2026, 11, 18, 14, 0))
    got = rows(snaps)
    assert [r["figures"]["budget"] for r in got] == [
        {"state": "found", "how": "name", "budgeted_hours": 412, "reason": None}]


def test_the_daily_runs_wait_for_dropbox_is_bounded(
        client, google, fake, dbx, snaps, monkeypatch):  # noqa: F811
    """A Dropbox that never answers costs the run DROPBOX_WAIT_S, then the snapshot is kept."""
    import threading
    import time
    google.events = [JOB]
    linked(fake)
    dbx.gate = threading.Event()
    monkeypatch.setattr(plan_vs_actual, "DROPBOX_WAIT_S", 0.2)
    raken_clock(monkeypatch, at(2026, 11, 18, 14, 0))
    began = time.monotonic()
    worker._tick(at(2026, 11, 18, 14, 0))
    assert time.monotonic() - began < 5, "the run waited past DROPBOX_WAIT_S"
    # Kept as still looked for, never as a job with no estimate.
    assert [r["figures"]["budget"] for r in rows(snaps)] == [
        {"state": "none", "how": None, "budgeted_hours": None, "reason": "no_estimate",
         "looking": True}]


def test_the_daily_runs_wait_for_dropbox_is_for_plan_vs_actuals_rows_not_the_foremen_jobs(
        client, google, fake, dbx, snaps, monkeypatch):  # noqa: F811
    """#951: the Foremen figures add this year's finished jobs to what Dropbox is asked for. The
    Plaza (finished in March, on Foremen only) has a Dropbox folder that takes past the run's
    wait to read, and is read first. The day's snapshot still holds the Clinic's budget from
    Dropbox; the Plaza's is read after the run, and shows on Foremen on the next page load."""
    import threading
    from test_plan_vs_actual import mob
    from test_raken_actuals import card, project
    google.events = [JOB, mob("pl", "26.050, Northgate Plaza (3) (Sam)", "2026-03-02",
                              "2026-03-06", EPOXY)]
    linked(fake)
    fake.projects.append(project("r-50", "26.050", "Northgate Plaza"))
    fake.cards.append(card("r-50", "2026-03-03", "w-1", 40))
    dbx.file(CLINIC + "/Numbers/$ estimate sheet - Example Clinic.xlsx",
             book({"Epoxy": sheet(412)}), day(6, 20))
    plaza = KYLE + "/26.02.20 Northgate Plaza"
    dbx.file(plaza + "/$ estimate sheet - Northgate Plaza.xlsx", book({"Epoxy": sheet(100)}),
             day(2, 20))
    # The Plaza's folder is the first Dropbox is asked to read, and its listing hangs.
    made_id = dbx._id
    dbx._id = lambda path: ("id:0" if "northgate plaza" in path.lower() else "id:9") + made_id(path)
    released = threading.Event()
    listing = dbx.files_list_folder

    def slow(path, recursive=False, **kw):
        if "northgate plaza" in path.lower():
            released.wait(10)
        return listing(path, recursive=recursive, **kw)
    dbx.files_list_folder = slow
    monkeypatch.setattr(plan_vs_actual, "DROPBOX_WAIT_S", 1.0)
    raken_clock(monkeypatch, at(2026, 11, 18, 14, 0))
    try:
        worker._tick(at(2026, 11, 18, 14, 0))
        assert [r["figures"]["budget"] for r in rows(snaps)] == [
            {"state": "found", "how": "name", "budgeted_hours": 412, "reason": None}]
    finally:
        released.set()
    assert pva_dropbox.wait_idle(10)
    plaza_job = {j["key"]: j for j in get(client)["foremen"]["jobs"]}["job:26.050"]
    assert (plaza_job["budget_hours"], plaza_job["actual_hours"]) == (100, 40)
