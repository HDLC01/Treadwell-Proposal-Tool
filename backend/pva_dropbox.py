"""Project Analytics, Budgeted hours from the job's Dropbox estimate workbook (#879, spec #875).

GLOSSARY.md, Budgeted hours: a job with no estimate in the tool finds its estimate in Dropbox. This
module keeps what was read from Dropbox in memory and hands backend/pva_budget.py a View of it;
pva_budget's rules decide which folder is the job's (the same cleaned-name rules as for the
estimates in the tool), and this module reads it.

ONLY READ. Dropbox is reached through ReadOnlyDropbox and nothing else: it lists a folder and
downloads a file (files_list_folder, files_list_folder_continue, files_download), and has no other
method. Staging's To Dropbox writes into Kyle's real folders; this never writes anywhere.

NEVER IN THE WAY. A GET of the page never waits for Dropbox: View answers only from memory, and what
it does not know yet it asks for (View.wanted, View.want_tree), which one background thread reads
(_run) while the page answers "No estimate found". After each read the thread re-runs the rules on
what is now known (the `rematch` the last list left) and reads what they ask for next, never the
same thing twice in one run, so one GET and the read after it are enough. Any Dropbox failure is
logged by exception class only and leaves the job's budget at "No estimate found"; the estimates in
the tool are untouched by it.

KEPT CHEAP (the box is 1 vCPU / 1.9 GB):
  * THE TREE, the Estimating folder's project folders, is listed level by level (about ten listings:
    the categories, their project folders and the people's "*" folders inside them), never
    recursively, and kept for TREE_TTL_S. With it, the won jobs' folders (#903): a job's estimate
    folder is moved, once won, into PROJECTS_ROOT's "<Job number> <name>" folder (Gyp's inside
    "$Gyp Underlayment Projects", old ones inside "$Archive"; three more listings), and is found
    there by its Job number (View.job_folders), never by name. Which Estimating folder is which is
    dropbox_client's rule (is_estimating_category, is_owner_folder, is_project_folder), the one To
    Dropbox's picker uses.
    Each new tree gets a new `version`, so pva_budget scores the folders against a job's name once
    per tree. When part of it cannot be listed (one person's folder, say) the tree is kept but
    INCOMPLETE (View.whole false): a folder missing from it is not gone, only not seen, and it is
    listed again after FAIL_BACKOFF_S rather than TREE_TTL_S.
  * A FOLDER's files are listed (recursively, inside that one project folder) only when a job wants
    it, and kept for FOLDER_TTL_S.
  * A WORKBOOK is downloaded only when the newer ones in its folder did not give the job's figure,
    at most MAX_WORKBOOKS a folder and never above MAX_WORKBOOK_BYTES, and read once per revision:
    the figures of every Work type are kept (by path and rev, at most READS_KEPT), never the bytes.
  * After a failure, the same read waits FAIL_BACKOFF_S before it is tried again; when Dropbox
    cannot be reached at all (the client is not made: a token that will not refresh), nothing is
    tried for FAIL_BACKOFF_S.

THE WORKBOOK. An estimate workbook is a .xlsx or .xlsm whose name says "estimate", never a proposal,
a takeoff, Excel's "~$" lock file or a copy ("(1)", "- Copy", Dropbox's "conflicted copy"). The
NEWEST is the one last saved by whoever edited it (Dropbox's client_modified, then server_modified,
then the name), except that one in a sub-folder kept for history ("OLD project ...", "Archive")
comes after every other, and that in a won job's Projects folder, which also holds the job's running
paperwork (a change order's estimate), one under a "Numbers" sub-folder, where the bid's estimate is
kept, comes before every other (_newest_first). Read with openpyxl read-only and data_only: the
figure Excel saved, never a formula. The man-hours are the "Man Hour Budget (Raken)" cell of a sheet
of the job's Work type (WORK_TYPE_SHEETS: the man_hours cells of estimate-review.js's TOTAL_CELLS,
Epoxy F73, Polish F67, Seal F67, Gyp G72; tests/test_pva_dropbox.py holds the two together), its
label in the cell to its right. When the label is not beside that cell (an older layout), the cell
left of the first "Man Hour Budget" label on the sheet is read instead. A Work type's sheets are
every one whose title starts with its name ("Epoxy (Final)", "Epoxy (Base)", Gyp's five, "Seal
(+Jnts)"), and for Epoxy and Polish one holding it as a word ("Demo + Polish"), tried in
sheet_order: a "Final" one first, then the type's own, then the others, one set aside ("Epoxy old",
"Epoxy blank") last.
THE SAMPLE FIGURES: the template gives every sheet man-hours before any job is typed in (crew times
days of its sample crew: 120 on "Epoxy", 144 on "Polish", 12 on "Seal", 28 on "Seal (+Jnts)"). So
only a sheet whose square or linear feet (_QUANTITY_FIELDS, at estimate_writer's cells) hold
something gives a figure. A sheet it does not know ("Epoxy (Final)", "Demo + Polish") is read at the
cells of the first of its Work type it does, and only those of them with their unit beside them
("SF", "LF -- System 1", as on the template) count, so a sheet laid out otherwise, holding a price
or a word there, gives none. Of those, the first in sheet_order with one; a sheet with none is
skipped (SKIP_UNPRICED), even when another sheet of the workbook is priced (#903). It is told by the
feet, never by the value: a real estimate can hold 120. GYP: each sheet has its own takeoff, so this
finds the sheet the job was priced on. SEAL: "Seal (+Jnts)" copies its feet from "Seal" by formula
(='Seal'!E18), so a job typed on "Seal" fills both and "Seal" is read; "Seal (+Jnts)" is read only
when it alone holds the feet (typed over the formula), or when "Seal" gives no figure. A workbook
without the sheet, without the cell, with no feet typed, or with no number above zero in it, is
skipped with a plain sentence (SKIP_SENTENCES), and the next newest is read; the newest's sentence
still shows beside the figure an older one gives, so the page says why it is named.
THE BLANK TEMPLATE a project folder is copied from ("$ estimate sheet - 5.7.xlsx") holds sample
figures (120 man-hours on its Epoxy sheet) but no job, and in a folder made by hand it is very
likely the file Kyle typed the job into (dropbox_client's To Dropbox never deletes it for that
reason). So it is told by what is in it, never by its name nor by its figures: a workbook with every
sheet the job's own cells sit on (job_cells: _JOB_FIELDS, by estimate_writer's names: project name,
dates, address, square and linear feet; the Seal sheets' feet counted when they are there) and all
of them still blank is the untouched template, skipped (SKIP_TEMPLATE); one with anything typed
there is read as any estimate is.

LOGS carry counts and exception class names only: never a folder, a file name, a name or a figure.
"""
from __future__ import annotations

import collections
import datetime as _dt
import io
import itertools
import logging
import re
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

import dropbox_client

log = logging.getLogger("treadwell.pva_dropbox")

# Where a won job's estimate folder is moved (#903): "<Job number> <name>" folders in Projects, and
# in the groups inside it whose names say so (Gyp's "$Gyp Underlayment Projects", "$Archive").
PROJECTS_ROOT = dropbox_client.TEAM_ROOT + "/Projects"
PROJECTS_GROUPS = re.compile(r"^\$(?:gyp underlayment|archive)", re.IGNORECASE)

TREE_TTL_S = 1800.0
FOLDER_TTL_S = 1800.0
FAIL_BACKOFF_S = 300.0
MAX_WORKBOOKS = 3
MAX_WORKBOOK_BYTES = 25 * 1024 * 1024
READS_KEPT = 300
MAX_PAGES = 50
SCAN_ROWS = 200
SCAN_COLS = 12


class WorkTypeSheet(NamedTuple):
    """Where a Work type's man-hours are: every sheet whose title starts with `title` (Gyp's five,
    Seal's two, "Epoxy (Final)", "Epoxy (Base)"), or, `anywhere`, holds it as a word ("Demo +
    Polish"), at `cell`. Which of them is read: sheet_order."""
    title: str
    cell: str
    anywhere: bool = False

    def holds(self, sheet_title: str) -> bool:
        low, mine = sheet_title.lower(), self.title.lower()
        return low.startswith(mine) or (
            self.anywhere and re.search(r"\b" + re.escape(mine) + r"\b", low) is not None)


WORK_TYPE_SHEETS: Dict[str, WorkTypeSheet] = {
    "Epoxy": WorkTypeSheet("Epoxy", "F73", anywhere=True),
    "Polish": WorkTypeSheet("Polish", "F67", anywhere=True),
    "Seal": WorkTypeSheet("Seal", "F67"),
    "Gyp": WorkTypeSheet("Gyp", "G72"),
}
# A sheet Kyle keeps for comparison ("Epoxy old", "Epoxy blank"): tried only after every other.
_SET_ASIDE = re.compile(r"\b(?:old|blank|copy)\b", re.IGNORECASE)
_FINAL = re.compile(r"final", re.IGNORECASE)


def sheet_order(where: WorkTypeSheet, titles: Iterable[str]) -> List[str]:
    """A workbook's sheets of one Work type, in the order they are tried: a "Final" one first (the
    estimate Kyle settled on: "Polish (Final)" over "Polish"), then the type's own ("Epoxy"), then
    those starting with it ("Epoxy (Base)"), then those holding it ("Demo + Polish"); one set
    aside ("old", "blank") last; otherwise a sheet of the template's own (job_cells) before one
    Kyle added ('Gyp 1"' after 'Gyp (USG N12ULTRA)': the tool writes Gyp's feet to every Gyp sheet,
    and an added one copies them), then the workbook's order ("Seal" before "Seal (+Jnts)")."""
    mine = where.title.lower()
    known = job_cells()

    def rank(at: Tuple[int, str]) -> Tuple[bool, bool, int, bool, int]:
        i, t = at
        low = t.lower()
        how = 0 if low == mine else 1 if low.startswith(mine) else 2
        return (bool(_SET_ASIDE.search(t)), not _FINAL.search(t), how, t not in known, i)

    return [t for _, t in sorted(((i, t) for i, t in enumerate(titles) if where.holds(t)),
                                 key=rank)]
_WORK_TYPE_ALIASES = {"epoxy": "Epoxy", "polish": "Polish", "seal": "Seal", "sealer": "Seal",
                      "gyp": "Gyp"}
_LABEL = re.compile(r"man\s*hours?\s*budget", re.IGNORECASE)

# Why a workbook gave no figure. The sentences are the page's (pva_budget's `skipped`).
SKIP_NO_SHEET = "no_sheet"
SKIP_NO_CELL = "no_cell"
SKIP_NOT_NUMBER = "not_number"
SKIP_ZERO = "zero"
SKIP_UNREADABLE = "unreadable"
SKIP_TOO_BIG = "too_big"
SKIP_TEMPLATE = "template"
SKIP_UNPRICED = "unpriced"
SKIP_SENTENCES = {
    SKIP_NO_SHEET: "“{file}” was skipped: it has no {sheet} sheet.",
    SKIP_NO_CELL: "“{file}” was skipped: its {sheet} sheet has no Man Hour Budget cell.",
    SKIP_NOT_NUMBER: ("“{file}” was skipped: the Man Hour Budget on its {sheet} sheet is"
                      " not a number."),
    SKIP_ZERO: "“{file}” was skipped: the Man Hour Budget on its {sheet} sheet is zero.",
    SKIP_UNREADABLE: "“{file}” was skipped: it could not be opened.",
    SKIP_TOO_BIG: "“{file}” was skipped: it is too large to read.",
    SKIP_TEMPLATE: ("“{file}” was skipped: it is the blank estimate template, with no job typed"
                    " into it."),
    SKIP_UNPRICED: ("“{file}” was skipped: no square or linear feet are typed on its {sheet} sheet,"
                    " so its man-hours are the template's sample."),
}
# After the newest workbook's skip sentence, when an older one gave the figure.
USING_OLDER_SENTENCE = " The man-hours are from “{file}”."
NO_WORKBOOK_SENTENCE = "No estimate workbook in the Dropbox folder “{folder}”."
TEMPLATE_ONLY_SENTENCE = "Only the blank estimate template is in the Dropbox folder “{folder}”."
NO_WORK_TYPE_SENTENCE = "The job has no Work type, so the sheet to read is not known."
# A confirmed folder no longer in a tree listed whole: the rules find the job's budget again.
FOLDER_GONE_SENTENCE = "The confirmed Dropbox folder is no longer in Estimating."

# What View.look says of a folder, for a job of one Work type. Only Look reads these; its callers
# ask its properties.
_LOOK_FOUND = "found"              # the newest workbook with a figure (and why newer gave none)
_LOOK_SKIPPED = "skipped"          # workbooks, none with a figure
_LOOK_NO_WORKBOOK = "no_workbook"  # no estimate workbook in it, or only the blank template
_LOOK_NO_WORK_TYPE = "no_work_type"  # the job has no Work type, so nothing is read
_LOOK_UNKNOWN = "unknown"          # not read yet (and now wanted)


class Look:
    """What View.look says of a folder, for a job of one Work type. Asked through its properties
    (found, unknown, gives_no_figure, workbooks_skipped), with
      found              `estimate` (the newest workbook with a figure), and `skipped` (why the
                         newest workbook gave none) when it is an older one;
      workbooks_skipped  `estimate` (the newest workbook) and `skipped` (why);
      otherwise read     `skipped` (none in it, only the blank template, or no Work type);
      unknown            nothing: not read yet, and now wanted."""

    __slots__ = ("_state", "estimate", "skipped")

    def __init__(self, state: str, estimate: Optional[Dict[str, Any]] = None,
                 skipped: Optional[str] = None):
        self._state, self.estimate, self.skipped = state, estimate, skipped

    @property
    def found(self) -> bool:
        """A workbook in the folder gave the figure."""
        return self._state == _LOOK_FOUND

    @property
    def unknown(self) -> bool:
        """Not read yet: Dropbox has not answered."""
        return self._state == _LOOK_UNKNOWN

    @property
    def gives_no_figure(self) -> bool:
        """Read, and no figure: its workbooks skipped, none in it, or no Work type to read."""
        return not (self.found or self.unknown)

    @property
    def workbooks_skipped(self) -> bool:
        """Estimate workbooks in it, every one skipped (`estimate` is the newest)."""
        return self._state == _LOOK_SKIPPED


# ─── a Dropbox folder as an estimate id ───────────────────────────────────────
# A folder stands where an estimate's draft id does (a budget's estimates, a confirmed link) as
# "dropbox:" + its Dropbox id. These three are the only code that knows that spelling.
_ID_PREFIX = "dropbox:"


def estimate_id(folder_id: str) -> str:
    """The estimate id a project folder is known by."""
    return _ID_PREFIX + folder_id


def is_folder_id(estimate_id_: Any) -> bool:
    """Whether an estimate id names a Dropbox folder (not a draft in the tool)."""
    return isinstance(estimate_id_, str) and estimate_id_.startswith(_ID_PREFIX)


def folder_id_of(estimate_id_: Any) -> Optional[str]:
    """The Dropbox id of the folder an estimate id names, or None (a draft in the tool)."""
    return estimate_id_[len(_ID_PREFIX):] if is_folder_id(estimate_id_) else None


class Want(NamedTuple):
    """A read the rules asked for: a project folder, for a job of a Work type."""
    folder_id: str
    work_type: str


def _read_key(f: Dict[str, Any]) -> Tuple[str, str]:
    """A workbook's figures are kept by its path and revision: a new save is a new read."""
    return (f["path_lower"], f["rev"])


# ─── the one way to Dropbox: read only ────────────────────────────────────────
class ReadOnlyDropbox:
    """List a folder, download a file: all Project Analytics may do in Dropbox. Holds the SDK
    client privately and calls only files_list_folder, files_list_folder_continue and
    files_download on it."""

    __slots__ = ("_client",)

    def __init__(self, client: Any):
        self._client = client

    def list_folder(self, path: str, recursive: bool = False) -> List[Dict[str, Any]]:
        """Every entry of `path` (its sub-folders' too when `recursive`), as plain dicts: kind
        ("folder" or "file"), id, name, path, path_lower, and for a file modified (UTC), rev and
        size. Follows the cursor for at most MAX_PAGES pages."""
        from dropbox.files import FileMetadata, FolderMetadata

        out: List[Dict[str, Any]] = []
        res = self._client.files_list_folder(path, recursive=recursive)
        for _ in range(MAX_PAGES):
            for e in res.entries:
                if isinstance(e, FolderMetadata):
                    out.append({"kind": "folder", "id": e.id, "name": e.name,
                                "path": e.path_display or "", "path_lower": e.path_lower or ""})
                elif isinstance(e, FileMetadata):
                    out.append({"kind": "file", "id": e.id, "name": e.name,
                                "path": e.path_display or "", "path_lower": e.path_lower or "",
                                "modified": e.client_modified or e.server_modified,
                                "server_modified": e.server_modified, "rev": e.rev,
                                "size": e.size})
            if not res.has_more:
                return out
            res = self._client.files_list_folder_continue(res.cursor)
        log.warning("pva dropbox: a listing stopped after %d pages", MAX_PAGES)
        return out

    def download(self, path: str) -> bytes:
        _meta, resp = self._client.files_download(path)
        try:
            return resp.content
        finally:
            close = getattr(resp, "close", None)
            if callable(close):
                close()


# THE ONE SEAM to Dropbox, which tests replace (tests/conftest.py, tests/test_pva_dropbox.py):
# whether it is set up, and the SDK client, the one To Dropbox uses, which this module wraps in
# ReadOnlyDropbox before any call.
configured: Callable[[], bool] = dropbox_client.is_configured
make_client: Callable[[], Any] = dropbox_client.build_client


# ─── folder and file names ────────────────────────────────────────────────────
_WORK_TYPE_TAG = re.compile(r"\((?:epoxy|polish|combo|gyp|seal|sealer)\)", re.IGNORECASE)
_STATUS_MARK = re.compile(r"[\s!]+$")
# A copy of a workbook: Windows' "- Copy" / "- Copy (2)", a browser's "(1)", Dropbox's
# "(Pat's conflicted copy 2026-07-03)". A year ("(2026)") is part of a name, not a copy.
_COPY = re.compile(r"conflicted copy|[\s_-]copy(?:\s*\(\d+\))?\.xls[xm]$|\s\(\d{1,2}\)\.xls[xm]$",
                   re.IGNORECASE)
# A sub-folder of a project folder kept for history ("OLD project G24.107 ...", "Archive", "Old
# Proposals"): its workbooks are read after every other, however new.
_OLD_FOLDER = re.compile(r"^(?:\$?archive|old)\b", re.IGNORECASE)
# Where a project folder keeps the bid's estimate ("Numbers", "Numbers 8.24.26").
_NUMBERS_FOLDER = re.compile(r"^numbers\b", re.IGNORECASE)


def folder_label(name: str) -> str:
    """A project folder's name as a job's name is compared with it, and as the page shows it: the
    date prefix ("26.06.12 "), a work-type tag ("(Polish)") and the status mark ("!") taken off.
    pva_budget.clean_name does the rest."""
    s = _STATUS_MARK.sub("", _WORK_TYPE_TAG.sub(" ", dropbox_client.strip_date_prefix(name or "")))
    return " ".join(s.split()) or (name or "").strip()


# A won job's folder in Projects: "<Job number> <name>" ("26.116 Example Plaza $", "G25.110 Example
# Lofts"), the Job number as the calendar writes it, never a date prefix ("26.06.12").
_JOB_FOLDER = re.compile(r"^\s*([A-Za-z]?\d+\.\d+)(?![\d.])")
_JOB_FOLDER_MARKS = re.compile(r"[\s!$#]+$")


def job_folder_number(name: str) -> str:
    """The Job number a Projects folder is named with ("G25.110"), upper-case, or ""."""
    m = _JOB_FOLDER.match(name or "")
    return m.group(1).upper() if m else ""


def job_folder_label(name: str) -> str:
    """A Projects folder's name as the page shows it: its Job number and marks ("$", "#", "!")
    taken off."""
    s = _JOB_FOLDER.sub("", name or "", count=1)
    return folder_label(_JOB_FOLDER_MARKS.sub("", s).strip(" -")) or (name or "").strip()


def folder_date(name: str) -> str:
    """The folder's date prefix as YYYY-MM-DD, or "": of folders matching a job equally well, the
    latest is suggested."""
    got = dropbox_client.date_prefix(name or "")
    return got.isoformat() if got else ""


def is_estimate_workbook(name: str) -> bool:
    """Whether a file is an estimate workbook a job's man-hours are read from (the module's
    THE WORKBOOK). The blank template's name passes too: whether it is still blank is told by
    what is in it (read_figures)."""
    low = (name or "").lower()
    return (low.endswith((".xlsx", ".xlsm")) and "estimate" in low and not low.startswith("~$")
            and not _COPY.search(low))


def work_type_key(value: Any) -> Optional[str]:
    """The row's Work type as WORK_TYPE_SHEETS names it, or None (unknown, or none)."""
    return _WORK_TYPE_ALIASES.get(str(value or "").strip().lower())


# ─── reading one workbook ─────────────────────────────────────────────────────
def _cell(addr: str) -> Tuple[int, int]:
    from openpyxl.utils.cell import coordinate_from_string, column_index_from_string
    col, row = coordinate_from_string(addr)
    return row, column_index_from_string(col)


def _number(v: Any) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if f == f and f not in (float("inf"), float("-inf")) else None


def _sheet_figure(ws: Any, addr: str) -> Tuple[Optional[float], Optional[str]]:
    """(man-hours, None) or (None, why) for one sheet."""
    row, col = _cell(addr)
    grid = [list(r) for r in ws.iter_rows(min_row=1, max_row=SCAN_ROWS, max_col=SCAN_COLS,
                                          values_only=True)]

    def at(r: int, c: int) -> Any:
        if 1 <= r <= len(grid) and 1 <= c <= len(grid[r - 1]):
            return grid[r - 1][c - 1]
        return None

    target: Optional[Tuple[int, int]] = None
    if isinstance(at(row, col + 1), str) and _LABEL.search(at(row, col + 1)):
        target = (row, col)
    else:
        for r, values in enumerate(grid, start=1):
            c = next((i for i, v in enumerate(values, start=1)
                      if isinstance(v, str) and _LABEL.search(v)), None)
            if c is not None and c > 1:
                target = (r, c - 1)
                break
    if target is None:
        return None, SKIP_NO_CELL
    n = _number(at(*target))
    if n is None:
        return None, SKIP_NOT_NUMBER
    if n <= 0:
        return None, SKIP_ZERO
    return round(n, 2), None


def _all_skipped(skip: str) -> Dict[str, Dict[str, Any]]:
    return {wt: {"hours": None, "skip": skip, "sheet": wt} for wt in WORK_TYPE_SHEETS}


# The cells every estimate fills and the blank template leaves blank (module docstring, THE BLANK
# TEMPLATE), by estimate_writer's field names; tests/test_pva_dropbox.py checks they are blank in
# backend/templates' copy of the template.
_JOB_FIELDS = frozenset({
    "project_name", "bid_date", "address", "city_state", "approx_start_date", "architect",
    "drawings_dated", "system_1_sf", "system_2_sf", "cove_1_lf", "cove_2_lf",
    "patch_material_sf", "floor_material_lf", "gyp_soft_sf", "gyp_hard_sf", "gyp_corridor_sf"})
# Of those, the square and linear feet: a sheet with one filled is a sheet the job was priced on.
_QUANTITY_FIELDS = frozenset({
    "system_1_sf", "system_2_sf", "cove_1_lf", "cove_2_lf", "patch_material_sf",
    "floor_material_lf", "gyp_soft_sf", "gyp_hard_sf", "gyp_corridor_sf"})
# Kyle's two Sealer sheets, laid out as Polish (estimate_writer never writes them): their feet are
# at Polish's cells. A workbook without them (an older template) can still be the blank template.
SEAL_SHEETS = ("Seal", "Seal (+Jnts)")
_JOB_CELLS: Dict[str, Dict[str, str]] = {}


def job_cells() -> Dict[str, Dict[str, str]]:
    """{sheet title: {field: cell}}: where an estimate's own _JOB_FIELDS sit, from estimate_writer's
    cell maps (the Seal sheets at Polish's)."""
    if not _JOB_CELLS:
        import estimate_writer as ew
        maps = ([("Epoxy", ew.EPOXY_CELL_MAP), ("Polish", ew.POLISH_CELL_MAP),
                 (ew.GYP_SHEET, ew.GYP_CELL_MAP)] + [(s, ew.GYP_SF_MAP) for s in ew.GYP_SHEETS]
                + [(s, ew.POLISH_CELL_MAP) for s in SEAL_SHEETS])
        cells: Dict[str, Dict[str, str]] = {}
        for sheet, cell_map in maps:
            cells.setdefault(sheet, {}).update(
                {field: addr for field, addr in cell_map.items() if field in _JOB_FIELDS})
        _JOB_CELLS.update(cells)
    return {sheet: dict(at) for sheet, at in _JOB_CELLS.items()}


def _blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip()) or _number(v) == 0


def _any_filled(ws: Any, addrs: Iterable[str]) -> bool:
    """Whether any of these cells of an open sheet holds something (a figure other than 0)."""
    at = [_cell(a) for a in addrs]
    if not at:
        return False
    grid = list(ws.iter_rows(min_row=1, max_row=max(r for r, _ in at),
                             max_col=max(c for _, c in at), values_only=True))
    return any(r <= len(grid) and c <= len(grid[r - 1]) and not _blank(grid[r - 1][c - 1])
               for r, c in at)


def is_untouched_template(wb: Any) -> bool:
    """Whether an open workbook (openpyxl, read-only) is the blank template with no job typed into
    it: every sheet the job's own cells sit on is there (the Seal sheets when they are), and every
    one of those cells is blank."""
    titles = set(wb.sheetnames)
    cells = job_cells()
    if not {s for s in cells if s not in SEAL_SHEETS} <= titles:
        return False
    return not any(_any_filled(wb[sheet], at.values()) for sheet, at in cells.items()
                   if sheet in titles)


def _feet_cells(title: str, where: WorkTypeSheet) -> List[str]:
    """Where a sheet's square and linear feet are: its own cells when estimate_writer knows the
    sheet, else those of the first sheet of its Work type it knows ("Epoxy (Final)" is laid out as
    "Epoxy", "Demo + Polish" as "Polish")."""
    cells = job_cells()
    at = cells.get(title)
    if at is None:
        at = next((v for k, v in cells.items() if where.holds(k)), {})
    return [a for f, a in at.items() if f in _QUANTITY_FIELDS]


# The unit beside a square or linear feet cell on the template: "SF", "LF -- System 1",
# "SF - Soft Surfaces:" (Gyp's, to the cell's left).
_UNIT = re.compile(r"\b[SL]F\b", re.IGNORECASE)


def _with_unit(ws: Any, addrs: Iterable[str]) -> List[str]:
    """Of these cells of an open sheet, those with a unit (_UNIT) in the cell to their left or
    right: where a sheet estimate_writer does not know is laid out as the template."""
    at = {a: _cell(a) for a in addrs}
    if not at:
        return []
    grid = list(ws.iter_rows(min_row=1, max_row=max(r for r, _ in at.values()),
                             max_col=max(c for _, c in at.values()) + 1, values_only=True))

    def unit(r: int, c: int) -> bool:
        v = grid[r - 1][c - 1] if 1 <= r <= len(grid) and 1 <= c <= len(grid[r - 1]) else None
        return isinstance(v, str) and _UNIT.search(v) is not None

    return [a for a, (r, c) in at.items() if unit(r, c - 1) or unit(r, c + 1)]


def _priced_on(wb: Any, title: str, where: WorkTypeSheet) -> bool:
    """Whether this sheet's square or linear feet hold something: typed there, or (on "Seal
    (+Jnts)") copied from "Seal" by formula. A sheet with none is still at the template's sample
    figures, and gives none; on a sheet estimate_writer does not know, only a cell with its unit
    beside it counts (the module docstring)."""
    try:
        ws = wb[title]
        feet = _feet_cells(title, where)
        if title not in job_cells():
            feet = _with_unit(ws, feet)
        return _any_filled(ws, feet)
    except Exception:  # noqa: BLE001 - an odd sheet is read as if nothing were typed on it
        return False


def read_figures(data: bytes) -> Dict[str, Dict[str, Any]]:
    """Every Work type's man-hours in one workbook: {work type: {"hours", "skip", "sheet"}}; a
    workbook that cannot be opened gives every Work type SKIP_UNREADABLE, the untouched blank
    template SKIP_TEMPLATE."""
    import openpyxl

    out: Dict[str, Dict[str, Any]] = {}
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:  # noqa: BLE001 - any file that is not a workbook
        return _all_skipped(SKIP_UNREADABLE)
    try:
        try:
            if is_untouched_template(wb):
                return _all_skipped(SKIP_TEMPLATE)
        except Exception:  # noqa: BLE001 - an odd workbook is read as any estimate is
            pass
        titles = list(wb.sheetnames)
        for wt, where in WORK_TYPE_SHEETS.items():
            mine = sheet_order(where, titles)
            if not mine:
                out[wt] = {"hours": None, "skip": SKIP_NO_SHEET, "sheet": wt}
                continue
            # Only a sheet whose feet hold something gives a figure: the first of them, in
            # sheet_order, with one. A sheet with no feet is the template's sample figures, never
            # a budget, even when another sheet of the workbook is priced.
            priced = [t for t in mine if _priced_on(wb, t, where)]
            first: Optional[Dict[str, Any]] = None
            for title in priced:
                try:
                    hours, skip = _sheet_figure(wb[title], where.cell)
                except Exception:  # noqa: BLE001 - one odd sheet is that sheet's skip
                    hours, skip = None, SKIP_UNREADABLE
                got = {"hours": hours, "skip": skip, "sheet": title}
                if hours is not None:
                    first = got
                    break
                first = first or got
            out[wt] = first or {"hours": None, "skip": SKIP_UNPRICED, "sheet": mine[0]}
    finally:
        try:
            wb.close()
        except Exception:  # noqa: BLE001
            pass
    return out


# ─── what is kept in memory ───────────────────────────────────────────────────
_LOCK = threading.Lock()
_STATE: Dict[str, Any] = {}
# Every tree read gets a version never given before (a restart included), for pva_budget's scores.
_TREE_VERSIONS = itertools.count(1)


def _fresh_state() -> Dict[str, Any]:
    return {"tree": None, "tree_at": None, "tree_failed_at": None, "tree_version": 0,
            "tree_whole": True,                  # every part of the tree was listed
            "client_failed_at": None,            # Dropbox could not be reached at all
            "listings": {},                      # folder id -> {"at", "files"}
            "listing_failed": {},                # folder id -> when
            "reads": collections.OrderedDict(),  # _read_key -> figures
            "read_failed": {},                   # _read_key -> when
            "wanted": set(), "want_tree": False, "rematch": None, "thread": None}


_STATE.update(_fresh_state())


def _clock() -> float:
    return time.monotonic()


def _backing_off(failed_at: Optional[float], now: float) -> bool:
    return failed_at is not None and now - failed_at < FAIL_BACKOFF_S


def _central(value: Any) -> str:
    if not isinstance(value, _dt.datetime):
        return ""
    import project_calendar as pc
    aware = value if value.tzinfo else value.replace(tzinfo=_dt.timezone.utc)
    return aware.astimezone(pc.CENTRAL).replace(microsecond=0).isoformat()


def _in_folder(f: Dict[str, Any], base: str, pattern: "re.Pattern[str]") -> bool:
    """Whether a file sits in a sub-folder (of the project folder at `base`) whose name matches."""
    rel = (f.get("path_lower") or "")[len(base):] if base else ""
    return any(pattern.match(part.strip()) for part in rel.split("/")[:-1] if part)


def _newest_first(files: List[Dict[str, Any]], base: str = "",
                  numbers_first: bool = False) -> List[Dict[str, Any]]:
    """Newest first; with `numbers_first` (a won job's Projects folder), those under a "Numbers"
    sub-folder (_NUMBERS_FOLDER) before every other; those in a sub-folder kept for history
    (_OLD_FOLDER) after every other."""
    epoch = _dt.datetime(1970, 1, 1)

    def when(f: Dict[str, Any], k: str) -> _dt.datetime:
        v = f.get(k)
        return v.replace(tzinfo=None) if isinstance(v, _dt.datetime) else epoch

    out = sorted(files, key=lambda f: f.get("name") or "")
    out.sort(key=lambda f: (when(f, "modified"), when(f, "server_modified")), reverse=True)
    low = base.lower()
    out.sort(key=lambda f: (_in_folder(f, low, _OLD_FOLDER),
                            numbers_first and not _in_folder(f, low, _NUMBERS_FOLDER)))
    return out


class View:
    """What is known of Dropbox at one moment, for pva_budget's rules. It never calls Dropbox: it
    answers from what was read, and notes what it lacks in `wanted` (Want) and `want_tree` (the
    tree is missing or old, and a rule looked at it), for schedule()."""

    def __init__(self, tree: Optional[List[Dict[str, Any]]], tree_stale: bool, version: int,
                 listings: Dict[str, Any], reads: Dict[Any, Any], now: float,
                 tree_whole: bool = True):
        self.folders = tree
        self.version = version
        self._whole = tree_whole
        self.by_id = {f["id"]: f for f in tree or []}
        self._estimating = [f for f in tree or [] if not f.get("job_number")]
        self._by_number: Dict[str, List[Dict[str, Any]]] = {}
        for f in tree or []:
            if f.get("job_number"):
                self._by_number.setdefault(f["job_number"], []).append(f)
        self._listings, self._reads, self._now = listings, reads, now
        self.wanted: Set[Want] = set()
        self._stale = tree_stale
        self._tree_used = False

    def note_tree_used(self) -> None:
        """Say a rule looked at the tree (the project folders, or a folder by its id), so an old
        or missing one is read again (want_tree). The rules call it; reading never does."""
        self._tree_used = True

    @property
    def want_tree(self) -> bool:
        return self._tree_used and self._stale

    def folder_gone(self, estimate_id_: Any) -> bool:
        """Whether the folder an estimate id names is known to be gone: the tree was listed WHOLE
        (no part of it failed) and the folder is not in it."""
        return (self.folders is not None and self._whole
                and folder_id_of(estimate_id_) not in self.by_id)

    def project_folders(self) -> List[Dict[str, Any]]:
        """The project folders in Estimating, [] while the tree is not read: {"id", "name",
        "path", "label", "date"}."""
        return list(self._estimating)

    def job_folders(self, number: str) -> List[Dict[str, Any]]:
        """The won jobs' folders in Projects named with this Job number (job_folder_number), []
        while the tree is not read. A rule looked at the tree."""
        self.note_tree_used()
        return list(self._by_number.get(number or "", []))

    @property
    def reading_tree(self) -> bool:
        """The tree is not read yet, and will be (not while Dropbox is waited out after a
        failure)."""
        return self.folders is None and self._stale

    def folder(self, estimate_id_: Any) -> Optional[Dict[str, Any]]:
        """The project folder an estimate id names (folder_id_of), or None (a draft in the tool,
        or not in the tree read)."""
        folder_id = folder_id_of(estimate_id_)
        return self.by_id.get(folder_id) if folder_id is not None else None

    def look(self, folder: Dict[str, Any], work_type: Any) -> Look:
        """The folder's estimate for a job of `work_type` (Look); when not read yet, now wanted."""
        wt = work_type_key(work_type)
        if wt is None:
            return Look(_LOOK_NO_WORK_TYPE, skipped=NO_WORK_TYPE_SENTENCE)
        want = Want(folder["id"], wt)
        listing = self._listings.get(folder["id"])
        if listing is None:
            self.wanted.add(want)
            return Look(_LOOK_UNKNOWN)
        if self._now - listing["at"] >= FOLDER_TTL_S:
            self.wanted.add(want)
        files = listing["files"]
        if not files:
            return Look(_LOOK_NO_WORKBOOK,
                        skipped=NO_WORKBOOK_SENTENCE.format(folder=folder["label"]))
        skips: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []  # newest first
        for f in files[:MAX_WORKBOOKS]:
            figures = self._reads.get(_read_key(f))
            if figures is None:
                self.wanted.add(want)
                return Look(_LOOK_UNKNOWN)
            got = figures[wt]
            if got["hours"] is not None:
                why = (_skip_sentence(*skips[0]) + USING_OLDER_SENTENCE.format(file=f["name"])
                       if skips else None)
                return Look(_LOOK_FOUND, self._estimate(folder, f, got["hours"], got["sheet"]),
                            why)
            skips.append((f, got))
        real = [(f, got) for f, got in skips if got["skip"] != SKIP_TEMPLATE]
        if not real:
            return Look(_LOOK_NO_WORKBOOK,
                        skipped=TEMPLATE_ONLY_SENTENCE.format(folder=folder["label"]))
        f, got = real[0]
        return Look(_LOOK_SKIPPED, self._estimate(folder, f, None, got["sheet"]),
                    _skip_sentence(f, got))

    def usable(self, folder: Dict[str, Any]) -> bool:
        """Whether any workbook read from the folder gave a figure, for any Work type: what a Yes
        or a pick of it needs."""
        listing = self._listings.get(folder["id"])
        for f in (listing or {}).get("files", [])[:MAX_WORKBOOKS]:
            figures = self._reads.get(_read_key(f)) or {}
            if any(g.get("hours") is not None for g in figures.values()):
                return True
        return False

    @staticmethod
    def _estimate(folder: Dict[str, Any], f: Dict[str, Any],
                  hours: Optional[float], sheet: Optional[str]) -> Dict[str, Any]:
        """The folder's estimate, from workbook `f`: `sheet` is the sheet its man-hours were read
        on (or tried), so the page names that sheet rather than guessing one."""
        return {"id": estimate_id(folder["id"]), "name": folder["label"], "job_number": "",
                "man_hours": hours, "source": "dropbox", "file": f["name"],
                "sheet": str(sheet or ""),
                "updated_at": f.get("modified_central") or folder.get("date") or ""}



def _skip_sentence(f: Dict[str, Any], got: Dict[str, Any]) -> str:
    return SKIP_SENTENCES[got["skip"]].format(file=f["name"], sheet=got["sheet"])


def view() -> Optional[View]:
    """What is known of Dropbox now, or None when Dropbox is not set up. Never calls Dropbox."""
    if not configured():
        return None
    now = _clock()
    with _LOCK:
        tree_at, whole = _STATE["tree_at"], _STATE["tree_whole"]
        # A tree with a part not listed is listed again after the wait a failure costs.
        stale = tree_at is None or now - tree_at >= (TREE_TTL_S if whole else FAIL_BACKOFF_S)
        if (_backing_off(_STATE["tree_failed_at"], now)
                or _backing_off(_STATE["client_failed_at"], now)):
            stale = False
        return View(_STATE["tree"], stale, _STATE["tree_version"], dict(_STATE["listings"]),
                    dict(_STATE["reads"]), now, whole)


def _worth_reading(wants: Iterable[Want], now: float) -> Set[Want]:
    """The wants whose folder is not waiting out a failed read. Under _LOCK."""
    failed = _STATE["listing_failed"]
    return {w for w in wants if not _backing_off(failed.get(w.folder_id), now)}


def schedule(v: Optional[View], rematch: Optional[Callable[[View], Set[Want]]] = None) -> bool:
    """Hand what `v` asked for to the background thread (started when none is running). `rematch`
    re-runs the rules on a newer View and says what that one wants; the thread runs it after each
    read. Nothing is handed over while Dropbox cannot be reached (FAIL_BACKOFF_S), nor a read
    waiting out its own failure. True when a read `v` asked for is now under way."""
    if v is None:
        return False
    with _LOCK:
        if rematch is not None:
            _STATE["rematch"] = rematch
        now = _clock()
        if _backing_off(_STATE["client_failed_at"], now):
            return False
        wanted = _worth_reading(v.wanted, now)
        if not (wanted or v.want_tree):
            return False
        _STATE["wanted"] |= wanted
        _STATE["want_tree"] = _STATE["want_tree"] or v.want_tree
        t = _STATE["thread"]
        if t is not None and t.is_alive():
            return True
        t = threading.Thread(target=_run, name="pva-dropbox", daemon=True)
        _STATE["thread"] = t
    t.start()
    return True


def _client() -> Optional[ReadOnlyDropbox]:
    """The read-only client, or None (not set up, or not to be made: then nothing is tried again
    for FAIL_BACKOFF_S)."""
    try:
        raw = make_client()
    except Exception as exc:  # noqa: BLE001 - a token that will not refresh, a network down
        log.warning("pva dropbox: Dropbox not reached (%s)", type(exc).__name__)
        with _LOCK:
            _STATE["client_failed_at"] = _clock()
            _STATE["wanted"].clear()
            _STATE["want_tree"] = False
        return None
    with _LOCK:
        _STATE["client_failed_at"] = None
    return ReadOnlyDropbox(raw) if raw is not None else None


def _run() -> None:
    try:
        client: Optional[ReadOnlyDropbox] = None
        served: Set[Want] = set()
        while True:
            with _LOCK:
                want_tree, wanted = _STATE["want_tree"], set(_STATE["wanted"]) - served
                _STATE["want_tree"] = False
                _STATE["wanted"].clear()
                rematch = _STATE["rematch"]
            if not want_tree and not wanted:
                return
            if client is None:
                client = _client()
                if client is None:
                    return
            read = bool(want_tree and _read_tree(client))
            for w in sorted(wanted):
                _serve(client, w)
                served.add(w)
                read = True
            if read and rematch is not None:
                _ask_again(rematch, served)
    except Exception as exc:  # noqa: BLE001 - a thread never dies loudly
        log.warning("pva dropbox: the background read stopped (%s)", type(exc).__name__)
    finally:
        with _LOCK:
            if _STATE["thread"] is threading.current_thread():
                _STATE["thread"] = None


def _ask_again(rematch: Callable[[View], Set[Want]], served: Set[Want]) -> None:
    """Run the rules again on what is known now, and queue what they ask for that this run has
    not read yet."""
    v = view()
    if v is None:
        return
    try:
        more = set(rematch(v) or ())
    except Exception as exc:  # noqa: BLE001
        log.warning("pva dropbox: the rules did not run again (%s)", type(exc).__name__)
        return
    with _LOCK:
        _STATE["wanted"] |= _worth_reading(more - served, _clock())


def _read_tree(client: ReadOnlyDropbox) -> bool:
    try:
        folders: List[Dict[str, Any]] = []
        unlisted = 0  # the people's folders that could not be listed: the tree is not whole
        for cat in client.list_folder(dropbox_client.ESTIMATING_ROOT):
            if cat["kind"] != "folder" or not dropbox_client.is_estimating_category(cat["name"]):
                continue
            for child in client.list_folder(cat["path"]):
                if child["kind"] != "folder":
                    continue
                if dropbox_client.is_owner_folder(child["name"]):
                    try:
                        inner = client.list_folder(child["path"])
                    except Exception as exc:  # noqa: BLE001 - one person's folder unreadable
                        log.warning("pva dropbox: a person's folder not listed (%s)",
                                    type(exc).__name__)
                        unlisted += 1
                        continue
                    folders += [_folder(g) for g in inner if g["kind"] == "folder"
                                and dropbox_client.is_project_folder(g["name"])]
                elif dropbox_client.is_project_folder(child["name"]):
                    folders.append(_folder(child))
        won, unlisted_won = _read_projects(client)
        folders += won
        unlisted += unlisted_won
    except Exception as exc:  # noqa: BLE001
        log.warning("pva dropbox: the Estimating folders not listed (%s)", type(exc).__name__)
        with _LOCK:
            _STATE["tree_failed_at"] = _clock()
        return False
    with _LOCK:
        _STATE["tree"], _STATE["tree_at"], _STATE["tree_failed_at"] = folders, _clock(), None
        _STATE["tree_whole"] = not unlisted
        _STATE["tree_version"] = next(_TREE_VERSIONS)
    log.info("pva dropbox: %d project folders listed; %d people's folders could not be listed",
             len(folders), unlisted)
    return True


def _folder(e: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": e["id"], "name": e["name"], "path": e["path"], "label": folder_label(e["name"]),
            "date": folder_date(e["name"])}


def _read_projects(client: ReadOnlyDropbox) -> Tuple[List[Dict[str, Any]], int]:
    """The won jobs' folders in Projects (PROJECTS_ROOT, and its PROJECTS_GROUPS: Gyp's and the
    archive), each with its Job number: three listings. Also how many of those listings failed
    (the tree is then not whole, and listed again after FAIL_BACKOFF_S)."""
    out: List[Dict[str, Any]] = []
    unlisted = 0
    try:
        top = client.list_folder(PROJECTS_ROOT)
    except Exception as exc:  # noqa: BLE001 - Estimating still counts
        log.warning("pva dropbox: the Projects folders not listed (%s)", type(exc).__name__)
        return out, 1
    for e in top:
        if e["kind"] != "folder":
            continue
        if PROJECTS_GROUPS.match(e["name"]):
            try:
                inner = client.list_folder(e["path"])
            except Exception as exc:  # noqa: BLE001
                log.warning("pva dropbox: a Projects group not listed (%s)", type(exc).__name__)
                unlisted += 1
                continue
            out += [_job_folder(g) for g in inner
                    if g["kind"] == "folder" and job_folder_number(g["name"])]
        elif job_folder_number(e["name"]):
            out.append(_job_folder(e))
    return out, unlisted


def _job_folder(e: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": e["id"], "name": e["name"], "path": e["path"],
            "label": job_folder_label(e["name"]), "date": "",
            "job_number": job_folder_number(e["name"])}


def _serve(client: ReadOnlyDropbox, want: Want) -> None:
    """Make sure what View.look needs for `want` is in memory: the folder's files, then its
    workbooks newest first until one gives the Work type's figure."""
    now = _clock()
    with _LOCK:
        folder = next((f for f in _STATE["tree"] or [] if f["id"] == want.folder_id), None)
        listing = _STATE["listings"].get(want.folder_id)
        failed = _STATE["listing_failed"].get(want.folder_id)
    if folder is None:
        return
    if listing is None or now - listing["at"] >= FOLDER_TTL_S:
        if _backing_off(failed, now):
            return
        try:
            entries = client.list_folder(folder["path"], recursive=True)
        except Exception as exc:  # noqa: BLE001
            log.warning("pva dropbox: a project folder not listed (%s)", type(exc).__name__)
            with _LOCK:
                _STATE["listing_failed"][want.folder_id] = _clock()
            return
        files = _newest_first([dict(e, modified_central=_central(e.get("modified")))
                               for e in entries
                               if e["kind"] == "file" and is_estimate_workbook(e["name"])],
                              folder["path"], numbers_first=bool(folder.get("job_number")))
        listing = {"at": _clock(), "files": files}
        with _LOCK:
            _STATE["listings"][want.folder_id] = listing
            _STATE["listing_failed"].pop(want.folder_id, None)
    for f in listing["files"][:MAX_WORKBOOKS]:
        key = _read_key(f)
        with _LOCK:
            figures = _STATE["reads"].get(key)
            failed = _STATE["read_failed"].get(key)
        if figures is None:
            if _backing_off(failed, _clock()):
                return
            figures = _read_workbook(client, f)
            if figures is None:
                with _LOCK:
                    _STATE["read_failed"][key] = _clock()
                    _STATE["listing_failed"][want.folder_id] = _clock()
                return
            with _LOCK:
                reads = _STATE["reads"]
                reads[key] = figures
                while len(reads) > READS_KEPT:
                    reads.popitem(last=False)
        if figures[want.work_type]["hours"] is not None:
            return


def _read_workbook(client: ReadOnlyDropbox, f: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The figures of one workbook, or None when it could not be downloaded."""
    if isinstance(f.get("size"), int) and f["size"] > MAX_WORKBOOK_BYTES:
        return _all_skipped(SKIP_TOO_BIG)
    try:
        data = client.download(f["path_lower"] or f["path"])
    except Exception as exc:  # noqa: BLE001
        log.warning("pva dropbox: a workbook not downloaded (%s)", type(exc).__name__)
        return None
    figures = read_figures(data)
    log.info("pva dropbox: a workbook was read")
    return figures


# ─── for tests (as pva_budget.reset_for_tests and raken.reset_for_tests) ──────
def wait_idle(timeout: float = 10.0) -> bool:
    """Wait until the background thread has nothing left to do. True when it is idle. For tests,
    and for the daily run (pva_budget.settle), never for a page."""
    end = _clock() + timeout
    while _clock() < end:
        with _LOCK:
            t = _STATE["thread"]
            busy = (t is not None and t.is_alive()) or bool(_STATE["wanted"])
        if not busy:
            return True
        if t is not None:
            t.join(0.05)
        else:
            time.sleep(0.01)
    return False


def reset_for_tests() -> None:
    """Forget everything kept, as a restart does (after the background thread finishes)."""
    wait_idle(10)
    with _LOCK:
        _STATE.update(_fresh_state())
