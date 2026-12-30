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


CHICK = PROJECTS + "/26.550 Example Chick Olathe $/26.10.07 Example Chick Olathe/Numbers 8.24.26"
CHICK_JOB = "26.550, Example Chick Olathe $ - 1 Phase (3) (Lee)"
UNWORKED = book({"Epoxy": {"E20": 1200, "F73": "=A47*B47", "G73": LABEL}})


# ── the template's sample figures, and which sheet ────────────────────────────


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


# ── while Dropbox is read ─────────────────────────────────────────────────────
