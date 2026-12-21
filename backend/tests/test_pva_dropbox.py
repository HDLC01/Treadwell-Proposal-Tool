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


# ── found by name, the newest workbook, the file name ─────────────────────────
def test_a_job_with_no_estimate_in_the_tool_reads_the_newest_estimate_workbook_in_its_folder(
        client, google, dbx):  # noqa: F811
    google.events = [JOB]
    n = CLINIC + "/Numbers 8.10.26"
    dbx.file(n + "/$ estimate sheet - Example Clinic.xlsx", epoxy(412), day(6, 20))
    dbx.file(n + "/$ estimate sheet - Example Clinic REV.xlsx", epoxy(455.5), day(7, 2))
    dbx.file(n + "/07.10 TREADWELL EPOXY PROPOSAL - New Direct.docx", b"not a workbook", day(7, 10))
    dbx.file(n + "/Example Clinic takeoff.xlsx", epoxy(999), day(7, 11))
    dbx.file(n + "/~$estimate sheet - Example Clinic REV.xlsx", b"lock", day(7, 12))
    first = by_key(get(client))["job:26.501"]["budget"]
    assert first["state"] == "none" and first["reason"] == "no_estimate", \
        "the page never waits for Dropbox"
    assert pva_dropbox.wait_idle(10)
    b = by_key(get(client))["job:26.501"]["budget"]
    assert b["state"] == "found" and b["how"] == "name" and b["budgeted_hours"] == 455.5
    assert [(e["name"], e["file"], e["man_hours"], e["source"]) for e in b["estimates"]] == [
        ("Example Clinic, LLC", "$ estimate sheet - Example Clinic REV.xlsx", 455.5, "dropbox")]
    assert dbx.downloads() == 1, "only the newest estimate workbook is read"


def test_a_folder_with_no_date_prefix_in_a_persons_folder_is_found_and_twins_are_not_read(
        client, google, dbx):  # noqa: F811
    """*RJ's folders carry no date. "_RJ" is Dropbox's Windows-sync twin of "*RJ": never read, or
    the same job would be found twice and only suggested."""
    google.events = [mob_for("p", "Sample Yard (2) (Lee)")]
    google.events[0]["colorId"] = "9"
    dbx.file(RJ + "/Sample Yard (Polish) !/$ estimate sheet - Sample Yard.xlsx",
             book({"Polish": {"E18": 3000, "F67": 96, "G67": LABEL}}), day(5, 4))
    dbx.file(COMMERCIAL + "/_RJ/Sample Yard/$ estimate sheet - Sample Yard.xlsx",
             book({"Polish": {"E18": 3000, "F67": 999, "G67": LABEL}}), day(9, 4))
    dbx.file(ROOT + "/$$ Bid Template/Sample Yard/$ estimate sheet - 5.7.xlsx",
             book({"Polish": {"E18": 3000, "F67": 144, "G67": LABEL}}), day(9, 5))
    p = next(iter(look(client)["projects"]))
    assert p["budget"]["state"] == "found" and p["budget"]["budgeted_hours"] == 96
    assert p["budget"]["estimates"][0]["name"] == "Sample Yard"


@pytest.mark.parametrize("color, hours", [("11", 120), ("9", 144), ("10", 64)])
def test_the_man_hours_come_from_the_work_types_own_sheet(client, google, dbx, color, hours):  # noqa: F811
    """Epoxy F73, Polish F67, Gyp G72 on the first Gyp sheet with a figure (the five Gyp sheets are
    the same layout; a Gyp estimate fills one of them). The decoys sit at the other sheets' cells.
    Every sheet read has its square feet typed (E20, E18, G9)."""
    google.events = [mob_for("w", "26.520, Example Lofts (4) (Lee)")]
    google.events[0]["colorId"] = color
    dbx.file(GYP + "/26.08.14 Example Lofts/Numbers/$ estimate sheet - Example Lofts.xlsx",
             book({"Epoxy": {"E20": 900, "F73": 120, "G73": LABEL, "F67": 7},
                   "Polish": {"E18": 900, "F67": 144, "G67": LABEL, "F73": 9},
                   'Gyp (USG 1-8")': {"G72": 0, "H72": LABEL, "F72": 5},
                   "Gyp (FR)": {"G9": 900, "G72": 64, "H72": LABEL}}), day(8, 14))
    b = by_key(look(client))["job:26.520"]["budget"]
    assert b["state"] == "found" and b["budgeted_hours"] == hours


# ── skipped workbooks ─────────────────────────────────────────────────────────
HALL = PLANS + "/26.09.01 Example Hall"
HALL_JOB = "26.530, Example Hall (3) (Lee)"


def test_a_workbook_without_the_man_hours_cell_is_skipped_and_the_next_newest_is_read(
        client, google, dbx):  # noqa: F811
    google.events = [mob_for("h", HALL_JOB)]
    google.events[0]["colorId"] = "11"
    dbx.file(HALL + "/$ estimate sheet - Example Hall v2.xlsx",
             book({"Epoxy": {"E20": 900, "F73": 512}}), day(9, 20))  # no Man Hour Budget there
    dbx.file(HALL + "/$ estimate sheet - Example Hall.xlsx", epoxy(300), day(9, 2))
    b = by_key(look(client))["job:26.530"]["budget"]
    assert b["state"] == "found" and b["budgeted_hours"] == 300
    assert b["estimates"][0]["file"] == "$ estimate sheet - Example Hall.xlsx"
    assert b["skipped"] == (
        "“$ estimate sheet - Example Hall v2.xlsx” was skipped: its Epoxy sheet has no Man Hour"
        " Budget cell. The man-hours are from “$ estimate sheet - Example Hall.xlsx”."), \
        "the page says why an older workbook than the newest is named"


def test_an_older_layout_has_its_man_hours_found_by_their_label(client, google, dbx):  # noqa: F811
    google.events = [mob_for("h", HALL_JOB)]
    google.events[0]["colorId"] = "11"
    dbx.file(HALL + "/$ estimate sheet - Example Hall.xlsx",
             book({"Epoxy": {"E20": 900, "F73": 512, "F70": 233, "G70": "Man Hour Budget"}}),
             day(9, 2))
    assert by_key(look(client))["job:26.530"]["budget"]["budgeted_hours"] == 233


@pytest.mark.parametrize("newest, older, sentence", [
    (book({"Epoxy": {"E20": 900, "F73": "=A47*B47", "G73": LABEL}}), book({"Polish": {"F67": 9}}),
     "“$ estimate sheet - Example Hall v2.xlsx” was skipped: the Man Hour Budget on its"
     " Epoxy sheet is not a number."),
    (book({"Epoxy": {"E20": 900, "F73": 0, "G73": LABEL}}),
     book({"Epoxy": {"E20": 900, "F73": "none", "G73": LABEL}}),
     "“$ estimate sheet - Example Hall v2.xlsx” was skipped: the Man Hour Budget on its"
     " Epoxy sheet is zero."),
    (book({"Polish": {"F67": 50, "G67": LABEL}}), b"not a workbook at all",
     "“$ estimate sheet - Example Hall v2.xlsx” was skipped: it has no Epoxy sheet."),
], ids=["no-figure-saved", "zero", "no-sheet"])
def test_when_every_workbook_is_skipped_the_job_says_why_and_has_no_budgeted_hours(
        client, google, dbx, newest, older, sentence):  # noqa: F811
    google.events = [mob_for("h", HALL_JOB)]
    google.events[0]["colorId"] = "11"
    dbx.file(HALL + "/$ estimate sheet - Example Hall v2.xlsx", newest, day(9, 20))
    dbx.file(HALL + "/$ estimate sheet - Example Hall.xlsx", older, day(9, 2))
    b = by_key(look(client))["job:26.530"]["budget"]
    assert b["state"] == "none" and b["budgeted_hours"] is None
    assert b["reason"] == "no_man_hours" and b["skipped"] == sentence
    assert [e["file"] for e in b["estimates"]] == ["$ estimate sheet - Example Hall v2.xlsx"]


def test_a_folder_with_no_estimate_workbook_says_so(client, google, dbx):  # noqa: F811
    google.events = [mob_for("h", HALL_JOB)]
    google.events[0]["colorId"] = "11"
    dbx.file(HALL + "/09.01 TREADWELL EPOXY PROPOSAL - New Direct.pdf", b"%PDF", day(9, 2))
    b = by_key(look(client))["job:26.530"]["budget"]
    assert b["state"] == "none" and b["reason"] == "no_estimate"
    assert b["skipped"] == "No estimate workbook in the Dropbox folder “Example Hall”."


def test_a_job_with_no_work_type_reads_no_workbook_and_says_why(client, google, dbx):  # noqa: F811
    google.events = [mob_for("h", HALL_JOB)]
    google.events[0].pop("colorId", None)
    dbx.file(HALL + "/$ estimate sheet - Example Hall.xlsx", epoxy(300), day(9, 2))
    b = by_key(look(client))["job:26.530"]["budget"]
    assert b["state"] == "none" and b["budgeted_hours"] is None
    assert b["skipped"] == "The job has no Work type, so the sheet to read is not known."
    assert dbx.downloads() == 0


# ── unsure, confirmed, picked ─────────────────────────────────────────────────
DEPOT = KYLE + "/26.05.01 Example Depot Annex"


def test_an_unsure_folder_is_a_suggestion_an_admin_confirms_and_it_holds_after_a_restart(
        client, google, dbx, as_admin):  # noqa: F811
    google.events = [mob_for("k", "26.502, Example Depot (2) (Lee)")]
    google.events[0]["colorId"] = "11"
    dbx.file(DEPOT + "/$ estimate sheet - Example Depot Annex.xlsx", epoxy(90), day(5, 1))
    b = by_key(look(client))["job:26.502"]["budget"]
    assert b["state"] == "suggested" and b["budgeted_hours"] is None
    s = b["suggestion"]
    assert (s["name"], s["file"], s["man_hours"], s["score"]) == (
        "Example Depot Annex", "$ estimate sheet - Example Depot Annex.xlsx", 90, 0.8125)
    r = client.post(LINK, json={"key": "job:26.502", "draft_id": s["id"]})
    assert r.status_code == 200, r.text
    b = by_key(r.json())["job:26.502"]["budget"]
    assert b["state"] == "found" and b["how"] == "confirmed" and b["budgeted_hours"] == 90
    assert b["estimates"][0]["file"] == "$ estimate sheet - Example Depot Annex.xlsx"
    pva_budget.reset_for_tests()
    pva_dropbox.reset_for_tests()
    b = by_key(look(client))["job:26.502"]["budget"]
    assert b["how"] == "confirmed" and b["budgeted_hours"] == 90, "kept on the data volume"


def test_a_confirmed_dropbox_folder_reads_its_newest_workbook_again(
        client, google, dbx, as_admin, monkeypatch):  # noqa: F811
    google.events = [mob_for("k", "26.502, Example Depot (2) (Lee)")]
    google.events[0]["colorId"] = "11"
    dbx.file(DEPOT + "/$ estimate sheet - Example Depot Annex.xlsx", epoxy(90), day(5, 1))
    s = by_key(look(client))["job:26.502"]["budget"]["suggestion"]
    assert client.post(LINK, json={"key": "job:26.502", "draft_id": s["id"]}).status_code == 200
    dbx.file(DEPOT + "/$ estimate sheet - Example Depot Annex REV.xlsx", epoxy(110), day(6, 1))
    monkeypatch.setattr(pva_dropbox, "FOLDER_TTL_S", 0)
    b = by_key(look(client))["job:26.502"]["budget"]
    assert b["how"] == "confirmed" and b["budgeted_hours"] == 110
    assert b["estimates"][0]["file"] == "$ estimate sheet - Example Depot Annex REV.xlsx"


def test_a_folder_that_is_not_in_dropbox_is_refused_plainly(client, google, dbx, as_admin):  # noqa: F811
    google.events = [JOB]
    look(client)
    r = client.post(LINK, json={"key": "job:26.501", "draft_id": "dropbox:id:000000000000"})
    assert r.status_code == 404 and r.json()["detail"] == pva_budget.NOT_FOUND_MESSAGE
    assert not pva_budget.LINKS_FILE.exists()


def test_the_picker_offers_dropbox_workbooks_with_their_file_names(
        client, google, dbx, as_admin):  # noqa: F811
    google.events = [mob_for("k", "26.502, Example Depot (2) (Lee)")]
    google.events[0]["colorId"] = "11"
    dbx.file(DEPOT + "/$ estimate sheet - Example Depot Annex.xlsx", epoxy(90), day(5, 1))
    dbx.file(KYLE + "/26.04.01 Sample Shop/$ estimate sheet - Sample Shop.xlsx", epoxy(30), day(4, 1))
    look(client)
    picked = {"name": "Example Depot", "work_type": "Epoxy", "q": "shop"}
    client.get(PICK, params=picked)
    assert pva_dropbox.wait_idle(10)
    got = client.get(PICK, params=picked).json()["estimates"]
    assert [(e["name"], e["file"], e["man_hours"]) for e in got] == [
        ("Sample Shop", "$ estimate sheet - Sample Shop.xlsx", 30)]
    r = client.post(LINK, json={"key": "job:26.502", "draft_id": got[0]["id"]})
    b = by_key(r.json())["job:26.502"]["budget"]
    assert b["how"] == "confirmed" and b["budgeted_hours"] == 30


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


def test_a_gyp_estimate_is_read_on_the_gyp_sheet_its_square_feet_are_on(client, google, dbx):  # noqa: F811
    """Five Gyp sheets of one layout: the man-hours are those of the sheet the job's square feet
    were typed on, never an earlier sheet's figure."""
    google.events = [mob_for("w", "26.520, Example Lofts (4) (Lee)")]
    google.events[0]["colorId"] = "10"
    dbx.file(GYP + "/26.08.14 Example Lofts/$ estimate sheet - Example Lofts.xlsx",
             book({'Gyp (USG 1-8")': {"G72": 40, "H72": LABEL},
                   "Gyp (FR)": {"G9": 5200, "G72": 64, "H72": LABEL}}), day(8, 14))
    b = by_key(look(client))["job:26.520"]["budget"]
    assert (b["state"], b["budgeted_hours"]) == ("found", 64)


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
def test_an_estimate_in_the_tool_wins_and_dropbox_is_not_read(client, google, drafts, dbx):  # noqa: F811
    google.events = [JOB]
    dbx.file(CLINIC + "/$ estimate sheet - Example Clinic.xlsx", epoxy(412), day(6, 20))
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 120)]
    b = by_key(look(client))["job:26.501"]["budget"]
    assert b["how"] == "job_number" and b["budgeted_hours"] == 120
    assert dbx.calls == []


def test_dropbox_is_only_ever_read(client, google, dbx, as_admin):  # noqa: F811
    """Through every route that touches it: the list, the picker, a Yes and a Use the automatic
    match. The read-only surface offers nothing else to call."""
    google.events = [JOB, mob_for("k", "26.502, Example Depot (2) (Lee)")]
    dbx.file(CLINIC + "/$ estimate sheet - Example Clinic.xlsx", epoxy(412), day(6, 20))
    dbx.file(DEPOT + "/$ estimate sheet - Example Depot Annex.xlsx", epoxy(90), day(5, 1))
    s = by_key(look(client))["job:26.502"]["budget"]["suggestion"]
    client.get(PICK, params={"name": "Example Depot", "work_type": "Epoxy"})
    client.post(LINK, json={"key": "job:26.502", "draft_id": s["id"]})
    client.delete(LINK, params={"key": "job:26.502"})
    assert pva_dropbox.wait_idle(10)
    assert dbx.calls and set(dbx.calls) <= READS, sorted(set(dbx.calls) - READS)
    surface = [n for n in dir(pva_dropbox.ReadOnlyDropbox) if not n.startswith("_")]
    assert sorted(surface) == ["download", "list_folder"]


def test_a_second_look_reads_nothing_again(client, google, dbx):  # noqa: F811
    google.events = [JOB]
    dbx.file(CLINIC + "/$ estimate sheet - Example Clinic.xlsx", epoxy(412), day(6, 20))
    look(client)
    before = list(dbx.calls)
    assert by_key(look(client))["job:26.501"]["budget"]["budgeted_hours"] == 412
    assert dbx.calls == before, "the tree, the folder and the workbook are kept"


def test_the_page_never_waits_for_a_slow_dropbox(client, google, dbx):  # noqa: F811
    google.events = [JOB]
    dbx.file(CLINIC + "/$ estimate sheet - Example Clinic.xlsx", epoxy(412), day(6, 20))
    dbx.gate = threading.Event()
    b = by_key(get(client))["job:26.501"]["budget"]
    b = by_key(get(client))["job:26.501"]["budget"]
    assert b["state"] == "none"
    assert not dbx.gate.is_set() and not pva_dropbox.wait_idle(0.05), \
        "both GETs answered while the Dropbox read still waits at the gate"
    dbx.gate.set()
    assert pva_dropbox.wait_idle(10)
    assert by_key(get(client))["job:26.501"]["budget"]["budgeted_hours"] == 412


def test_a_dropbox_failure_is_no_estimate_found_and_the_tool_still_works(
        client, google, drafts, dbx):  # noqa: F811
    google.events = [JOB, mob_for("h", HALL_JOB)]
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 120)]
    dbx.file(HALL + "/$ estimate sheet - Example Hall.xlsx", epoxy(300), day(9, 2))
    dbx.fail = True
    rows = by_key(look(client))
    assert rows["job:26.501"]["budget"]["budgeted_hours"] == 120
    hall = rows["job:26.530"]["budget"]
    assert hall["state"] == "none" and hall["reason"] == "no_estimate"
    assert "skipped" not in hall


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


def test_two_jobs_whose_names_clean_the_same_never_both_take_one_folder(
        client, google, dbx, as_admin):  # noqa: F811
    """Phase 1 and Phase 2 are two jobs (two Job numbers) whose names clean to one: one folder is
    never the budget of both, so it is a suggestion for each until an admin says whose it is, and
    then the other is not offered it."""
    google.events = [mob_for("a", "26.601, Example Tower Phase 1 (3) (Lee)"),
                     mob_for("b", "26.602, Example Tower Phase 2 (3) (Lee)")]
    dbx.file(TOWER + "/$ estimate sheet - Example Tower.xlsx", epoxy(200), day(5, 1))
    rows = by_key(look(client))
    one, two = rows["job:26.601"]["budget"], rows["job:26.602"]["budget"]
    for b in (one, two):
        assert (b["state"], b["budgeted_hours"], (b["suggestion"] or {}).get("man_hours")) == (
            "suggested", None, 200)
    r = client.post(LINK, json={"key": "job:26.601", "draft_id": one["suggestion"]["id"]})
    assert r.status_code == 200, r.text
    rows = by_key(r.json())
    assert rows["job:26.601"]["budget"]["budgeted_hours"] == 200
    two = rows["job:26.602"]["budget"]
    assert (two["state"], two["reason"], two["suggestion"]) == ("none", "no_estimate", None)


@pytest.mark.parametrize("what", ["a proposal only", "no sheet for the job's Work type"])
def test_a_folder_that_gives_no_figure_never_hides_the_next_closest(client, google, dbx, what):  # noqa: F811
    """As only estimates with man-hours are matched in the tool: two folders named for the job, the
    newer of which gives no Epoxy figure, link the other by name."""
    google.events = [mob_for("h", HALL_JOB)]
    google.events[0]["colorId"] = "11"
    if what == "a proposal only":
        dbx.file(HALL + "/09.01 TREADWELL EPOXY PROPOSAL - New Direct.pdf", b"%PDF", day(9, 2))
    else:
        dbx.file(HALL + "/$ estimate sheet - Example Hall.xlsx",
                 book({"Polish": {"F67": 50, "G67": LABEL}}), day(9, 2))
    dbx.file(KYLE + "/26.03.02 Example Hall/$ estimate sheet - Example Hall.xlsx", epoxy(300),
             day(3, 2))
    b = by_key(look(client))["job:26.530"]["budget"]
    assert (b["state"], b["how"], b["budgeted_hours"]) == ("found", "name", 300)


def test_copies_are_never_read(client, google, dbx):  # noqa: F811
    """Newer than the job's own workbook: a browser's "(1)", Windows' "- Copy", Dropbox's conflicted
    copy, and a copy in a sub-folder."""
    google.events = [JOB]
    n = CLINIC + "/Numbers"
    dbx.file(n + "/$ estimate sheet - Example Clinic.xlsx", epoxy(412), day(6, 20))
    dbx.file(n + "/$ estimate sheet - Example Clinic (1).xlsx", epoxy(901), day(7, 1))
    dbx.file(n + "/$ estimate sheet - Example Clinic - Copy.xlsx", epoxy(902), day(7, 2))
    dbx.file(n + "/$ estimate sheet - Example Clinic (Pat's conflicted copy 2026-07-03).xlsx",
             epoxy(903), day(7, 3))
    dbx.file(n + "/Old/$ estimate sheet - Example Clinic - Copy (2).xlsx", epoxy(904), day(7, 4))
    b = by_key(look(client))["job:26.501"]["budget"]
    assert b["budgeted_hours"] == 412
    assert b["estimates"][0]["file"] == "$ estimate sheet - Example Clinic.xlsx"
    assert dbx.downloads() == 1


@pytest.mark.parametrize("name", ["$ estimate sheet - 5.7.xlsx",
                                  "$ estimate sheet - Example Clinic v2.xlsx"])
def test_the_untouched_blank_template_is_skipped_whatever_its_name(client, google, dbx, name):  # noqa: F811
    """The template a folder is copied from carries sample figures (120 man-hours on its Epoxy
    sheet) but no job: newer than the job's own workbook, it is skipped by what is in it, not by
    its name, and the page says why the older workbook is named."""
    google.events = [JOB]
    n = CLINIC + "/Numbers"
    dbx.file(n + "/$ estimate sheet - Example Clinic.xlsx", epoxy(412), day(6, 20))
    dbx.file(n + "/" + name, TEMPLATE.read_bytes(), day(7, 5))
    b = by_key(look(client))["job:26.501"]["budget"]
    assert b["budgeted_hours"] == 412
    assert b["estimates"][0]["file"] == "$ estimate sheet - Example Clinic.xlsx"
    assert b["skipped"] == (
        "“" + name + "” was skipped: it is the blank estimate template, with no job typed into it."
        " The man-hours are from “$ estimate sheet - Example Clinic.xlsx”.")


def test_a_folder_holding_only_the_blank_template_has_no_estimate(client, google, dbx):  # noqa: F811
    google.events = [JOB]
    dbx.file(CLINIC + "/Numbers 8.10.26/$ estimate sheet - 5.7.xlsx", TEMPLATE.read_bytes(),
             day(8, 10))
    b = by_key(look(client))["job:26.501"]["budget"]
    assert (b["state"], b["reason"], b["budgeted_hours"]) == ("none", "no_estimate", None)
    assert b["skipped"] == ("Only the blank estimate template is in the Dropbox folder"
                            " “Example Clinic, LLC”.")


@pytest.mark.parametrize("color, typed, hours", [
    ("11", (("Epoxy", "B1", "Example Clinic"), ("Epoxy", "E20", 1500), ("Epoxy", "F73", 120)), 120),
    ("10", (("Gyp (FR)", "G9", 5200), ("Gyp (FR)", "G72", 64)), 64),
], ids=["epoxy-as-many-hours-as-the-template", "gyp-square-feet-only"])
def test_the_template_file_a_job_was_typed_into_is_read(client, google, dbx, color, typed, hours):  # noqa: F811
    """Kyle (2026-08-19): in a folder copied from the bid template, the "$ estimate sheet - 5.7.xlsx"
    there is very likely the one he typed the job into. Once a job is priced in it (its feet typed),
    it is read, even when its man-hours are the template's own sample figure (a real estimate can
    hold 120 too)."""
    google.events = [mob_for("c", "26.501, Example Clinic (3) (Lee)")]
    google.events[0]["colorId"] = color
    dbx.file(CLINIC + "/Numbers 8.10.26/$ estimate sheet - 5.7.xlsx", typed_template(*typed),
             day(8, 10))
    b = by_key(look(client))["job:26.501"]["budget"]
    assert (b["state"], b["budgeted_hours"]) == ("found", hours)
    assert b["estimates"][0]["file"] == "$ estimate sheet - 5.7.xlsx"
    assert "skipped" not in b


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


def test_a_confirmed_dropbox_folder_wins_even_before_dropbox_is_read_after_a_restart(
        client, google, drafts, dbx, as_admin):  # noqa: F811
    """The job's name matches an estimate in the tool, but an admin picked a Dropbox workbook: after
    a restart, until Dropbox is read again, the job has no estimate found (confirmed), never the
    name match in the tool."""
    google.events = [mob_for("k", "26.502, Example Depot (2) (Lee)")]
    drafts.rows = [estimate("d-1", "Example Depot", "", 50)]
    dbx.file(KYLE + "/26.04.01 Sample Shop/$ estimate sheet - Sample Shop.xlsx", epoxy(30),
             day(4, 1))
    assert by_key(look(client))["job:26.502"]["budget"]["budgeted_hours"] == 50
    shop = pick(client, {"name": "Example Depot", "work_type": "Epoxy", "q": "shop"})[0]
    assert client.post(LINK, json={"key": "job:26.502", "draft_id": shop["id"]}).status_code == 200
    pva_budget.reset_for_tests()
    pva_dropbox.reset_for_tests()
    b = by_key(get(client))["job:26.502"]["budget"]
    assert (b["state"], b["how"], b["budgeted_hours"]) == ("none", "confirmed", None)
    assert pva_dropbox.wait_idle(10)
    b = by_key(get(client))["job:26.502"]["budget"]
    assert (b["how"], b["budgeted_hours"]) == ("confirmed", 30)


def _no_view():
    raise RuntimeError("Dropbox could not be consulted (made up)")


@pytest.mark.parametrize("gone", ["not set up", "not consulted"])
def test_a_confirmed_dropbox_folder_never_loses_to_a_name_match_when_dropbox_is_not_to_be_had(
        client, google, drafts, dbx, as_admin, monkeypatch, gone):  # noqa: F811
    """An admin picked a Dropbox workbook over the name match in the tool; then Dropbox's settings
    are taken away, or what is known of it cannot be had: the job has no estimate found
    (confirmed), never the name match."""
    google.events = [mob_for("k", "26.502, Example Depot (2) (Lee)")]
    drafts.rows = [estimate("d-1", "Example Depot", "", 50)]
    dbx.file(KYLE + "/26.04.01 Sample Shop/$ estimate sheet - Sample Shop.xlsx", epoxy(30),
             day(4, 1))
    look(client)
    shop = pick(client, {"name": "Example Depot", "work_type": "Epoxy", "q": "shop"})[0]
    assert client.post(LINK, json={"key": "job:26.502", "draft_id": shop["id"]}).status_code == 200
    if gone == "not set up":
        monkeypatch.setattr(pva_dropbox, "configured", lambda: False)
    else:
        monkeypatch.setattr(pva_dropbox, "view", _no_view)
    b = by_key(get(client))["job:26.502"]["budget"]
    assert (b["state"], b["how"], b["budgeted_hours"]) == ("none", "confirmed", None)
    assert b["estimates"] == [] and b["suggestion"] is None


RJ_SHOP = RJ + "/Sample Shop"


def _confirm_rjs_shop(client, drafts):  # noqa: F811
    """A job whose name matches an estimate in the tool, for which an admin picked a workbook in
    RJ's folder instead."""
    drafts.rows = [estimate("d-1", "Example Depot", "", 50)]
    assert by_key(look(client))["job:26.502"]["budget"]["budgeted_hours"] == 50
    shop = pick(client, {"name": "Example Depot", "work_type": "Epoxy", "q": "shop"})[0]
    assert client.post(LINK, json={"key": "job:26.502", "draft_id": shop["id"]}).status_code == 200


def test_a_confirmed_folder_never_loses_to_a_name_match_while_part_of_estimating_is_unlisted(
        client, google, drafts, dbx, as_admin, monkeypatch):  # noqa: F811
    """After a restart RJ's folder cannot be listed: the confirmed folder in it is not gone, only
    not seen, so the job has no estimate found (confirmed), never the name match in the tool; the
    tree is listed again after the wait a failure costs, and the folder's figure shows."""
    google.events = [mob_for("k", "26.502, Example Depot (2) (Lee)")]
    dbx.file(RJ_SHOP + "/$ estimate sheet - Sample Shop.xlsx", epoxy(30), day(4, 1))
    _confirm_rjs_shop(client, drafts)
    pva_budget.reset_for_tests()
    pva_dropbox.reset_for_tests()
    dbx.fail_paths.add(RJ)
    b = by_key(look(client))["job:26.502"]["budget"]
    assert (b["state"], b["how"], b["budgeted_hours"]) == ("none", "confirmed", None)
    assert b["suggestion"] is None
    dbx.fail_paths.clear()
    monkeypatch.setattr(pva_dropbox, "FAIL_BACKOFF_S", 0)
    b = by_key(look(client))["job:26.502"]["budget"]
    b = by_key(look(client))["job:26.502"]["budget"]
    assert (b["how"], b["budgeted_hours"]) == ("confirmed", 30)


def test_a_confirmed_folder_gone_from_estimating_is_said_to_be(
        client, google, drafts, dbx, as_admin):  # noqa: F811
    """The folder an admin picked is no longer in Estimating (every part of it listed): the rules
    find the job's budget again, and the page says why the confirmed one is not used."""
    google.events = [mob_for("k", "26.502, Example Depot (2) (Lee)")]
    dbx.file(RJ_SHOP + "/$ estimate sheet - Sample Shop.xlsx", epoxy(30), day(4, 1))
    _confirm_rjs_shop(client, drafts)
    dbx.remove(RJ_SHOP)
    pva_budget.reset_for_tests()
    pva_dropbox.reset_for_tests()
    b = by_key(look(client))["job:26.502"]["budget"]
    assert (b["state"], b["how"], b["budgeted_hours"]) == ("found", "name", 50)
    assert b["skipped"] == "The confirmed Dropbox folder is no longer in Estimating."


def test_a_dropbox_that_cannot_be_reached_is_not_tried_on_every_look(
        client, google, dbx, monkeypatch):  # noqa: F811
    """A token that will not refresh: Dropbox is tried once, then left alone for a while, and the
    job has no estimate found."""
    google.events = [JOB]
    tries = []

    def unreachable():
        tries.append(1)
        raise ConnectionError("the token could not be refreshed (made up)")

    monkeypatch.setattr(pva_dropbox, "make_client", unreachable)
    for _ in range(3):
        b = by_key(look(client))["job:26.501"]["budget"]
    assert (b["state"], b["reason"]) == ("none", "no_estimate")
    assert len(tries) == 1


def test_forty_jobs_against_eight_hundred_folders_are_scored_once_per_tree_read(
        client, google, dbx, monkeypatch):  # noqa: F811
    """The box is one slow CPU: a job's name is scored against the folders once per tree read, so
    once Dropbox is read, a GET of forty jobs with no estimate in the tool, against eight hundred
    project folders, scores no name again. Counted, never timed (a busy CI shard is slow): with no
    estimate in the tool, every name compared is a job's against a folder's."""
    google.events = [mob_for("m%d" % i, "26.%03d, Sample Works %d (3) (Lee)" % (700 + i, i))
                     for i in range(40)]
    for i in range(800):
        dbx.folder(PLANS + "/26.%02d.%02d Made-up Place %d" % (1 + i % 12, 1 + i % 28, i))
    dbx.PAGE = 1000
    scored = []
    real = pva_budget._score_words

    def counted(*a, **kw):
        scored.append(1)
        return real(*a, **kw)

    monkeypatch.setattr(pva_budget, "_score_words", counted)
    look(client)
    assert len(scored) == 40 * 800, "each job's name against each folder's, once"
    scored.clear()
    get(client)
    assert scored == [], "a GET once the tree is read scores nothing again"


HALL_TWIN = "/$ estimate sheet - Example Hall.xlsx"


def test_a_folder_that_can_never_be_the_jobs_is_never_read(client, google, dbx):  # noqa: F811
    """"Exam Hall North Wing" scores 0.56 against "Example Hall": too far to link or to suggest, so
    its workbook is never downloaded."""
    google.events = [mob_for("h", HALL_JOB)]
    dbx.file(KYLE + "/26.09.01 Exam Hall North Wing" + HALL_TWIN, epoxy(300), day(9, 2))
    b = by_key(look(client))["job:26.530"]["budget"]
    assert (b["state"], b["reason"], b["suggestion"]) == ("none", "no_estimate", None)
    assert dbx.downloads() == 0


def test_a_job_looks_into_no_more_than_a_few_folders(client, google, dbx):  # noqa: F811
    """Six folders named for the job, none with an Epoxy figure: after a restart, a job never
    queues every one of them for a download (the box is one slow CPU); the closest few are read."""
    google.events = [mob_for("h", HALL_JOB)]
    for m in range(1, 7):
        dbx.file(KYLE + "/26.0%d.01 Example Hall" % m + HALL_TWIN,
                 book({"Polish": {"F67": 50, "G67": LABEL}}), day(m, 1))
    b = by_key(look(client))["job:26.530"]["budget"]
    assert pva_dropbox.wait_idle(10)
    get(client)
    assert pva_dropbox.wait_idle(10)
    assert b["state"] == "none" and b["budgeted_hours"] is None
    assert dbx.downloads() == 3, "one workbook in each of the three closest folders"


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
