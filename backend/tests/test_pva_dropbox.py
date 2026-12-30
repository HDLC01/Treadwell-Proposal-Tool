"""Budgeted hours from the job's Dropbox estimate workbook (#879, spec #875).

A calendar job with no estimate in the tool finds its estimate in Dropbox: its project folder in the
Estimating tree, matched by the same cleaned-name rules as the estimates in the tool
(test_pva_budget_rules.py), then the newest estimate workbook in it, and the man-hours on the job's
Work type's sheet. Every behaviour is tested THROUGH THE HTTP API (the list GET, the picker, a Yes),
with a FAKE Dropbox (FakeDropbox below: never the real one, because staging's To Dropbox writes into
Kyle's real folders) holding workbooks made up here with openpyxl, and test_pva_budget's fake Google
calendar and drafts table; the last two tests hold the cells read to the estimate page's and to
Kyle's template file directly. The claims that cost something when they are wrong:

  * the folder is found by its cleaned name, a date prefix and a "(Polish)" tag aside, in a
    person's "*" folder or one without a date prefix, never in a "_" twin; the NEWEST estimate
    workbook in it is read, never a proposal, a takeoff or an Excel lock file;
  * the man-hours come from the job's own Work type's sheet (Epoxy F73, Polish F67, Seal F67 on
    "Seal" or "Seal (+Jnts)", Gyp G72 on one of five): of Gyp's, the one the job's square feet were
    typed on; of Seal's, "Seal" unless only "Seal (+Jnts)" holds the feet (it copies Seal's by
    formula); never another sheet's sample figure; a workbook without that cell, or with no
    number in it, is skipped with a plain sentence, and the next newest is read, the newest's
    sentence still shown beside the figure;
  * the file name travels with the Budgeted hours; strong, unsure and confirmed behave as for an
    estimate in the tool (a suggestion until an admin says Yes or picks, a Yes kept after a
    restart, and never lost to a name match, even with Dropbox not to be had);
  * an estimate in the tool wins, and then Dropbox is not even read;
  * Dropbox is only ever READ, the page never waits for it, a second look costs no second read,
    and a Dropbox failure is nothing worse than "No estimate found", and is not tried again on
    every look;
  * one folder is never two jobs' budget; a folder that gives no figure never hides the next
    closest; a copy is never read, nor the blank template while nothing is typed into it (whatever
    its name), but the template file a job was typed into is; a confirmed folder wins after a
    restart too, before Dropbox is read again, and while part of the Estimating tree cannot be
    listed; one gone from Estimating is said to be;
  * a folder that can never be the job's is never read (by the picker either, until searched
    for), nor more than a few folders a job; the picker says while the Dropbox reads it asked for
    are under way (`pending`), so the page can ask again and show a folder once it is read;
    forty jobs against eight hundred folders are scored once per tree read; the cells read are
    the estimate page's;
  * no name, figure or file name reaches the log.

"Today" is Wednesday 2026-11-18 (Central). PUBLIC REPO: every job, folder and figure is made up.
"""
import datetime as dt
import functools
import io
import logging
import re
import threading
from pathlib import Path

import openpyxl
import pytest
from dropbox.files import FileMetadata, FolderMetadata

import pva_budget
import pva_dropbox
from _log_text import without_timestamps
from test_pva_budget import LINK, PICK, as_admin, drafts, estimate, mob_for  # noqa: F401
from test_raken_actuals import JOB, _clean, by_key, client, get, google  # noqa: F401

ROOT = "/2023 Treadwell Team Folder/Estimating"
COMMERCIAL = ROOT + "/$Commercial Sales Estimates"
KYLE = COMMERCIAL + "/*Kyle"
RJ = COMMERCIAL + "/*RJ"
GYP = ROOT + "/$Gyp Estimates"
PLANS = ROOT + "/$Plans Specs Estimates"
LABEL = "Man Hour Budget (Raken)"
READS = {"files_list_folder", "files_list_folder_continue", "files_download"}


# ── a made-up Dropbox ─────────────────────────────────────────────────────────
class _Listing:
    def __init__(self, entries, has_more, cursor):
        self.entries, self.has_more, self.cursor = entries, has_more, cursor


class _Download:
    def __init__(self, content):
        self.content = content

    def close(self):
        pass


class FakeDropbox:
    """Folders and files by path. Every call is recorded in `.calls` by name, reads and anything
    else alike (any other method answers, and is recorded, through __getattr__), so a test can say
    which calls were made. Listings come PAGE entries at a time, so the cursor is followed."""

    PAGE = 3

    def __init__(self):
        self.folders = {ROOT, COMMERCIAL, KYLE, RJ, GYP, PLANS, ROOT + "/$$ Bid Template",
                        COMMERCIAL + "/_Kyle", COMMERCIAL + "/_RJ"}
        self.files = {}         # path -> (bytes, client_modified)
        self.calls = []
        self.fail = False
        self.fail_paths = set()  # folders whose listing fails (one person's folder, say)
        self.gate = None        # a threading.Event every call waits on, when set up
        self._n = 0

    def folder(self, path):
        while path and path not in self.folders:
            self.folders.add(path)
            path = path.rsplit("/", 1)[0]
        return path

    def file(self, path, data, modified):
        self.folder(path.rsplit("/", 1)[0])
        self.files[path] = (data, modified)

    def remove(self, path):
        """A folder and everything in it, gone (moved out of Estimating, say)."""
        inside = path.lower() + "/"
        self.folders = {p for p in self.folders if p != path and not p.lower().startswith(inside)}
        self.files = {p: v for p, v in self.files.items() if not p.lower().startswith(inside)}

    def _id(self, path):
        return "id:" + format(abs(hash(path.lower())) % 10 ** 12, "012d")

    def _meta(self, path):
        name = path.rsplit("/", 1)[-1]
        if path in self.folders:
            return FolderMetadata(name=name, id=self._id(path), path_lower=path.lower(),
                                  path_display=path)
        data, modified = self.files[path]
        return FileMetadata(name=name, id=self._id(path), client_modified=modified,
                            server_modified=modified, rev="0123456789" + format(len(data), "x"),
                            size=len(data), path_lower=path.lower(), path_display=path)

    def _enter(self, name):
        self.calls.append(name)
        if self.gate is not None:
            assert self.gate.wait(10), "the test never opened the gate"
        if self.fail:
            raise ConnectionError("Dropbox is down (made up)")

    def _page(self, entries, at):
        nxt = at + self.PAGE
        return _Listing(entries[at:nxt], nxt < len(entries), "%d|%d" % (id(entries), nxt))

    def files_list_folder(self, path, recursive=False, **_kw):
        self._enter("files_list_folder")
        if path in self.fail_paths:
            raise ConnectionError("this folder could not be listed (made up)")
        base = path.rstrip("/")
        found = sorted(p for p in (self.folders | set(self.files))
                       if p.lower().startswith(base.lower() + "/")
                       and (recursive or "/" not in p[len(base) + 1:]))
        entries = [self._meta(p) for p in found]
        self._pages = getattr(self, "_pages", {})
        self._pages[id(entries)] = entries
        return self._page(entries, 0)

    def files_list_folder_continue(self, cursor):
        self._enter("files_list_folder_continue")
        key, at = cursor.split("|")
        return self._page(self._pages[int(key)], int(at))

    def files_download(self, path):
        self._enter("files_download")
        hit = next(p for p in self.files if p.lower() == path.lower())
        return self._meta(hit), _Download(self.files[hit][0])

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)

        def anything(*_a, **_kw):
            self.calls.append(name)
        return anything

    def downloads(self):
        return self.calls.count("files_download")


def book(sheets):
    """A made-up workbook: {sheet name: {cell: value}} as an .xlsx's bytes. Values are stored as
    values (a cached figure, as Excel leaves one); a "=..." string is a formula with no cached
    figure, as a workbook openpyxl saved has."""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, cells in sheets.items():
        ws = wb.create_sheet(name)
        for addr, v in cells.items():
            ws[addr] = v
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def epoxy(hours):
    """A workbook priced on its Epoxy sheet (square feet at E20); its Polish sheet, with no feet
    typed on it, is still at the template's sample figures."""
    return book({"Epoxy": {"E20": 1200, "F73": hours, "G73": LABEL, "F67": 7},
                 "Polish": {"F67": 9, "G67": LABEL}})


TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "estimate_sheet_5.7.xlsx"


@functools.lru_cache(maxsize=None)
def typed_template(*typed):
    """Kyle's blank estimate template with a job typed into it: (sheet, cell, value), ... as an
    .xlsx's bytes. openpyxl keeps the formulas and drops the figures Excel saved, so a test types
    the man-hours it reads as well."""
    wb = openpyxl.load_workbook(TEMPLATE)
    for sheet, addr, value in typed:
        wb[sheet][addr] = value
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def day(m, d, y=2026):
    return dt.datetime(y, m, d, 15, 0)


@pytest.fixture
def dbx(drafts, monkeypatch):  # noqa: F811
    fake = FakeDropbox()
    monkeypatch.setattr(pva_dropbox, "configured", lambda: True)
    monkeypatch.setattr(pva_dropbox, "make_client", lambda: fake)
    pva_dropbox.reset_for_tests()
    yield fake
    if fake.gate is not None:
        fake.gate.set()
    pva_dropbox.reset_for_tests()


def look(client):  # noqa: F811
    """A GET, Dropbox read in the background, then the GET that shows what was read."""
    get(client)
    assert pva_dropbox.wait_idle(10), "the Dropbox read never finished"
    return get(client)


CLINIC = KYLE + "/26.06.12 Example Clinic, LLC"


# ── skipped workbooks ─────────────────────────────────────────────────────────
HALL = PLANS + "/26.09.01 Example Hall"
HALL_JOB = "26.530, Example Hall (3) (Lee)"


# ── unsure, confirmed, picked ─────────────────────────────────────────────────
DEPOT = KYLE + "/26.05.01 Example Depot Annex"


def test_a_folder_that_is_not_in_dropbox_is_refused_plainly(client, google, dbx, as_admin):  # noqa: F811
    google.events = [JOB]
    look(client)
    r = client.post(LINK, json={"key": "job:26.501", "draft_id": "dropbox:id:000000000000"})
    assert r.status_code == 404 and r.json()["detail"] == pva_budget.NOT_FOUND_MESSAGE
    assert not pva_budget.LINKS_FILE.exists()


# Kyle's template's two Sealer sheets hold a figure with no job typed in: crew x days of its sample
# crew, 12 man-hours on "Seal" and 28 on "Seal (+Jnts)" (as Excel saves them).
SEAL_DEFAULTS = (("Seal", "F67", 12), ("Seal (+Jnts)", "F67", 28))
SHOP_NAME = (("Epoxy", "B1", "Sample Shop"),)


@pytest.mark.parametrize("typed, hours", [
    (SEAL_DEFAULTS + SHOP_NAME + (("Seal (+Jnts)", "E18", 4200), ("Seal (+Jnts)", "F67", 52)), 52),
    # Typed on "Seal": "Seal (+Jnts)" copies its square feet by formula (='Seal'!E18), so both
    # hold feet, and "Seal", first in the workbook's order, is read.
    (SHOP_NAME + (("Seal", "E18", 4200), ("Seal", "F67", 36),
                  ("Seal (+Jnts)", "E18", 4200), ("Seal (+Jnts)", "F67", 52)), 36),
], ids=["job-on-the-joints-sheet", "job-on-the-seal-sheet"])
def test_a_sealer_estimate_is_read_on_seal_unless_only_the_joints_sheet_holds_the_feet(
        client, google, dbx, as_admin, typed, hours):  # noqa: F811
    """Kyle's template has two Sealer sheets of one layout, "Seal" and "Seal (+Jnts)", each with a
    figure before any job is typed in. "Seal (+Jnts)" copies Seal's square feet by formula, so a
    job typed on "Seal" fills both and "Seal" is read; only when "Seal (+Jnts)" alone holds the
    feet (typed over the formula) is it read, and never the other's sample figure. Through the
    picker, which is asked with the job's Work type (no calendar colour says Sealer)."""
    dbx.file(KYLE + "/26.04.01 Sample Shop/$ estimate sheet - 5.7.xlsx", typed_template(*typed),
             day(4, 1))
    got = pick(client, {"name": "Example Depot", "work_type": "Sealer", "q": "shop"})
    assert [(e["file"], e["man_hours"]) for e in got] == [("$ estimate sheet - 5.7.xlsx", hours)]


def test_the_seal_sheets_sample_figures_alone_are_not_an_estimate(client, google, dbx, as_admin):  # noqa: F811
    """The template with only its sample Seal figures (12 and 28) is the blank template: the picker
    offers nothing from it."""
    dbx.file(KYLE + "/26.04.01 Sample Shop/$ estimate sheet - 5.7.xlsx",
             typed_template(*SEAL_DEFAULTS), day(4, 1))
    assert settled(client, {"name": "Example Depot", "work_type": "Sealer", "q": "shop"}) == []
    assert dbx.downloads() == 1


def test_the_picker_reads_no_folder_too_far_from_the_job_unless_searched_for(
        client, google, dbx, as_admin):  # noqa: F811
    """Opened with no search, the picker looks only into folders close enough to be suggested;
    a far folder is read once the admin searches for it."""
    dbx.file(KYLE + "/26.04.01 Sample Shop/$ estimate sheet - Sample Shop.xlsx", epoxy(30), day(4, 1))
    params = {"name": "Example Depot", "work_type": "Epoxy"}
    assert pva_budget.score("Example Depot", "Sample Shop") < pva_budget.SUGGEST_SCORE
    assert settled(client, params) == []
    assert dbx.downloads() == 0
    got = pick(client, dict(params, q="shop"))
    assert [(e["name"], e["man_hours"]) for e in got] == [("Sample Shop", 30)]


def test_the_picker_says_dropbox_reads_are_pending_until_the_searched_folder_is_read(
        client, google, dbx, as_admin, monkeypatch):  # noqa: F811
    """A search for a folder not read yet answers at once without it, and says Dropbox reads are
    pending, so the page asks again (js/plan-vs-actual.js loadPick) rather than leave the admin
    with nothing until they retype. Once the folder is read the same search lists it and says
    nothing is pending; a search that matches no folder says nothing is pending."""
    dbx.file(KYLE + "/26.04.01 Sample Shop/$ estimate sheet - Sample Shop.xlsx", epoxy(30), day(4, 1))
    params = {"name": "Example Depot", "work_type": "Epoxy", "q": "shop"}
    first = client.get(PICK, params=params).json()
    assert first["estimates"] == [] and first["pending"] is True
    answers = []
    for _ in range(5):
        assert pva_dropbox.wait_idle(10)
        answers.append(client.get(PICK, params=params).json())
        if not answers[-1]["pending"]:
            break
    assert [a["pending"] for a in answers[:-1]] == [True] * (len(answers) - 1)
    assert answers[-1]["pending"] is False
    assert [(e["name"], e["man_hours"]) for e in answers[-1]["estimates"]] == [("Sample Shop", 30)]
    nowhere = client.get(PICK, params=dict(params, q="no such folder")).json()
    assert (nowhere["estimates"], nowhere["pending"]) == ([], False)
    monkeypatch.setattr(pva_dropbox, "configured", lambda: False)
    assert client.get(PICK, params=params).json()["pending"] is False, "no Dropbox, nothing to wait"


# ── the tool first, Dropbox only read, cheap, and never in the way ────────────


def test_no_name_figure_or_file_name_reaches_the_log(client, google, dbx, as_admin, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    google.events = [mob_for("h", "26.530, Secret Made-up Hall (3) (Lee)")]
    google.events[0]["colorId"] = "11"
    folder = PLANS + "/26.09.01 Secret Made-up Hall"
    dbx.file(folder + "/$ estimate sheet - Secret Made-up Hall v2.xlsx",
             book({"Epoxy": {"F73": "=A1", "G73": LABEL}}), day(9, 20))
    dbx.file(folder + "/$ estimate sheet - Secret Made-up Hall.xlsx", epoxy(98765), day(9, 2))
    look(client)
    dbx.fail = True
    pva_dropbox.reset_for_tests()
    look(client)
    text = without_timestamps(caplog.text)   # a clock reading is no leak
    for secret in ("Secret Made-up Hall", "98765", "estimate sheet", "Plans Specs"):
        assert secret not in text


# ── one folder, one job; the closest folder with a figure; copies; a restart; an outage ──────
TOWER = KYLE + "/26.05.01 Example Tower"


def pick(client, params):  # noqa: F811
    """The picker, asked again while Dropbox is read for it, until it lists a Dropbox workbook."""
    for _ in range(4):
        got = client.get(PICK, params=params).json()["estimates"]
        if any(e.get("file") for e in got):
            return [e for e in got if e.get("file")]
        assert pva_dropbox.wait_idle(10)
    raise AssertionError("the picker never listed the Dropbox workbook")


def settled(client, params):  # noqa: F811
    """The picker's list once it says no Dropbox read is pending: a search can take a few rounds
    (the tree, then the folder, then its workbook), each asked for by the answer before. Bounded,
    so a picker that never settles fails the test."""
    for _ in range(6):
        body = client.get(PICK, params=params).json()
        if not body["pending"]:
            return body["estimates"]
        assert pva_dropbox.wait_idle(10)
    raise AssertionError("the picker still says Dropbox reads are pending")


def _no_view():
    raise RuntimeError("Dropbox could not be consulted (made up)")


RJ_SHOP = RJ + "/Sample Shop"


def _confirm_rjs_shop(client, drafts):  # noqa: F811
    """A job whose name matches an estimate in the tool, for which an admin picked a workbook in
    RJ's folder instead."""
    drafts.rows = [estimate("d-1", "Example Depot", "", 50)]
    assert by_key(look(client))["job:26.502"]["budget"]["budgeted_hours"] == 50
    shop = pick(client, {"name": "Example Depot", "work_type": "Epoxy", "q": "shop"})[0]
    assert client.post(LINK, json={"key": "job:26.502", "draft_id": shop["id"]}).status_code == 200


HALL_TWIN = "/$ estimate sheet - Example Hall.xlsx"


def test_the_man_hours_cells_are_the_estimate_pages_own():
    """estimate-review.js's TOTAL_CELLS names each Work type's Man Hour Budget cell for the tool;
    a Dropbox workbook is read at the same cells, so a template change cannot move one without
    the other."""
    js = (Path(__file__).resolve().parents[2] / "frontend" / "js" / "estimate-review.js").read_text(
        encoding="utf-8")
    block = js[js.index("const TOTAL_CELLS"):]
    block = block[:block.index("\n};")]
    cells = dict(re.findall(r"(\w+):\s*\{[^}]*man_hours:\s*\"([A-Z]+\d+)\"", block))
    assert {wt: s.cell for wt, s in pva_dropbox.WORK_TYPE_SHEETS.items()} == {
        "Epoxy": cells["Epoxy"], "Polish": cells["Polish"], "Seal": cells["Seal"],
        "Gyp": cells["Gyp"]}
    assert cells["Epoxy"] == "F73" and cells["Gyp"] == "G72"


def test_the_template_has_every_work_types_man_hours_where_they_are_read(monkeypatch):
    """Kyle's estimate sheet (backend/templates) has a Man Hour Budget cell on every Work type's
    sheet, at the cell read: a figure, or a zero, never "no cell" (read as if a job were typed
    into it, as Excel would keep its figures)."""
    monkeypatch.setattr(pva_dropbox, "is_untouched_template", lambda _wb: False)
    monkeypatch.setattr(pva_dropbox, "_priced_on", lambda *_a: True)
    got = pva_dropbox.read_figures(TEMPLATE.read_bytes())
    assert {wt: (g["hours"] is not None or g["skip"] == pva_dropbox.SKIP_ZERO)
            for wt, g in got.items()} == {"Epoxy": True, "Polish": True, "Seal": True, "Gyp": True}


def test_the_job_cells_are_estimate_writers_and_blank_in_the_template():
    """The cells that tell the untouched template from an estimate are those the estimate page
    writes a job's project name, dates, address and square and linear feet to, every one of them
    blank in the template: so a renamed field, or a template that fills one, fails here."""
    import estimate_writer as ew
    named = set(ew.EPOXY_CELL_MAP) | set(ew.POLISH_CELL_MAP) | set(ew.GYP_CELL_MAP) | set(
        ew.GYP_SF_MAP)
    cells = pva_dropbox.job_cells()
    fields = set().union(*cells.values())
    assert fields <= named, sorted(fields - named)
    assert cells["Seal"] == cells["Seal (+Jnts)"] == {"patch_material_sf": "E18",
                                                      "floor_material_lf": "E19"}, \
        "the Seal sheets are laid out as Polish: square and linear feet at E18 and E19"
    wb = openpyxl.load_workbook(TEMPLATE, read_only=True, data_only=True)
    try:
        assert pva_dropbox.is_untouched_template(wb)
        assert sum(len(at) for at in cells.values()) == 11 + 2 + 2 * 2 + 7 + 3 * len(
            ew.GYP_SHEETS), ("Epoxy's eleven, Polish's two, each Seal sheet's two, the base Gyp"
                             " sheet's seven, every Gyp sheet's three")
    finally:
        wb.close()
    got = pva_dropbox.read_figures(TEMPLATE.read_bytes())
    assert {g["skip"] for g in got.values()} == {pva_dropbox.SKIP_TEMPLATE}
