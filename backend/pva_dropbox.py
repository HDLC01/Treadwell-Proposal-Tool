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
    recursively, and kept for TREE_TTL_S. Which folder is which is dropbox_client's rule
    (is_estimating_category, is_owner_folder, is_project_folder), the one To Dropbox's picker uses.
    Each new tree gets a new `version`, so pva_budget scores the folders against a job's name once
    per tree.
  * A FOLDER's files are listed (recursively, inside that one project folder) only when a job wants
    it, and kept for FOLDER_TTL_S.
  * A WORKBOOK is downloaded only when the newer ones in its folder did not give the job's figure,
    at most MAX_WORKBOOKS a folder and never above MAX_WORKBOOK_BYTES, and read once per revision:
    the figures of every Work type are kept (by path and rev, at most READS_KEPT), never the bytes.
  * After a failure, the same read waits FAIL_BACKOFF_S before it is tried again; when Dropbox
    cannot be reached at all (the client is not made: a token that will not refresh), nothing is
    tried for FAIL_BACKOFF_S.

THE WORKBOOK. An estimate workbook is a .xlsx or .xlsm whose name says "estimate", never a proposal,
a takeoff, Excel's "~$" lock file, a copy ("(1)", "- Copy", Dropbox's "conflicted copy") or the
blank template the folder was copied from ("$ estimate sheet - 5.7.xlsx": a version for a name, and
the template's own sample figures inside). The NEWEST is the one last saved by whoever edited it
(Dropbox's client_modified, then server_modified, then the name). Read with openpyxl read-only and
data_only: the figure Excel saved, never a formula. The man-hours are the "Man Hour Budget (Raken)"
cell of the job's Work type's sheet (WORK_TYPE_SHEETS: the man_hours cells of estimate-review.js's
TOTAL_CELLS, Epoxy F73, Polish F67, Seal F67, Gyp G72; tests/test_pva_dropbox.py holds the two
together), its label in the cell to its right. When the label is not beside that cell (an older
layout), the cell left of the first "Man Hour Budget" label on the sheet is read instead. Gyp has
five sheets of one layout, of which an estimate fills one: the first, in the workbook's order, whose
figure is above zero. A workbook without the sheet, without the cell, or with no number above zero
in it, is skipped with a plain sentence (SKIP_SENTENCES), and the next newest is read.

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
    """Where a Work type's man-hours are: the sheet titled `title` (or, with `variants`, every
    sheet whose title starts with it: Gyp's five), at `cell`."""
    title: str
    cell: str
    variants: bool = False

    def holds(self, sheet_title: str) -> bool:
        if self.variants:
            return sheet_title.lower().startswith(self.title.lower())
        return sheet_title == self.title


WORK_TYPE_SHEETS: Dict[str, WorkTypeSheet] = {
    "Epoxy": WorkTypeSheet("Epoxy", "F73"),
    "Polish": WorkTypeSheet("Polish", "F67"),
    "Seal": WorkTypeSheet("Seal", "F67"),
    "Gyp": WorkTypeSheet("Gyp", "G72", variants=True),
}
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
SKIP_SENTENCES = {
    SKIP_NO_SHEET: "“{file}” was skipped: it has no {sheet} sheet.",
    SKIP_NO_CELL: "“{file}” was skipped: its {sheet} sheet has no Man Hour Budget cell.",
    SKIP_NOT_NUMBER: ("“{file}” was skipped: the Man Hour Budget on its {sheet} sheet is"
                      " not a number."),
    SKIP_ZERO: "“{file}” was skipped: the Man Hour Budget on its {sheet} sheet is zero.",
    SKIP_UNREADABLE: "“{file}” was skipped: it could not be opened.",
    SKIP_TOO_BIG: "“{file}” was skipped: it is too large to read.",
}
NO_WORKBOOK_SENTENCE = "No estimate workbook in the Dropbox folder “{folder}”."
NO_WORK_TYPE_SENTENCE = "The job has no Work type, so the sheet to read is not known."

# What View.look says of a folder, for a job of one Work type.
LOOK_FOUND = "found"              # the newest workbook with a figure
LOOK_SKIPPED = "skipped"          # workbooks, none with a figure
LOOK_NO_WORKBOOK = "no_workbook"  # no estimate workbook in it
LOOK_NO_WORK_TYPE = "no_work_type"  # the job has no Work type, so nothing is read
LOOK_UNKNOWN = "unknown"          # not read yet (and now wanted)
GIVES_NO_FIGURE = (LOOK_SKIPPED, LOOK_NO_WORKBOOK, LOOK_NO_WORK_TYPE)

ID_PREFIX = "dropbox:"


class Want(NamedTuple):
    """A read the rules asked for: a project folder, for a job of a Work type (None: its files
    only)."""
    folder_id: str
    work_type: Optional[str]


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


def configured() -> bool:
    """Whether Dropbox is set up. Tests replace this (and make_client)."""
    return dropbox_client.is_configured()


def make_client() -> Any:
    """The Dropbox SDK client, or None when Dropbox is not set up. Tests replace this."""
    if not configured():
        return None
    return dropbox_client.build_client()


# ─── folder and file names ────────────────────────────────────────────────────
_WORK_TYPE_TAG = re.compile(r"\((?:epoxy|polish|combo|gyp|seal|sealer)\)", re.IGNORECASE)
_STATUS_MARK = re.compile(r"[\s!]+$")
# A copy of a workbook: Windows' "- Copy" / "- Copy (2)", a browser's "(1)", Dropbox's
# "(Pat's conflicted copy 2026-07-03)".
_COPY = re.compile(r"conflicted copy|[\s_-]copy(?:\s*\(\d+\))?\.xls[xm]$|\s\(\d+\)\.xls[xm]$",
                   re.IGNORECASE)
# The blank template a project folder is copied from: a version for a name ("estimate sheet -
# 5.7.xlsx"), and the template's own sample figures inside, never a job's.
_TEMPLATE = re.compile(r"estimate sheet\s*-\s*\d+(?:\.\d+)+\s*\.xls[xm]$", re.IGNORECASE)


def folder_label(name: str) -> str:
    """A project folder's name as a job's name is compared with it, and as the page shows it: the
    date prefix ("26.06.12 "), a work-type tag ("(Polish)") and the status mark ("!") taken off.
    pva_budget.clean_name does the rest."""
    s = _STATUS_MARK.sub("", _WORK_TYPE_TAG.sub(" ", dropbox_client.strip_date_prefix(name or "")))
    return " ".join(s.split()) or (name or "").strip()


def folder_date(name: str) -> str:
    """The folder's date prefix as YYYY-MM-DD, or "": of folders matching a job equally well, the
    latest is suggested."""
    got = dropbox_client.date_prefix(name or "")
    return got.isoformat() if got else ""


def is_estimate_workbook(name: str) -> bool:
    """Whether a file is an estimate workbook a job's man-hours are read from (the module's
    THE WORKBOOK)."""
    low = (name or "").lower()
    return (low.endswith((".xlsx", ".xlsm")) and "estimate" in low and not low.startswith("~$")
            and not _COPY.search(low) and not _TEMPLATE.search(low))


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


def read_figures(data: bytes) -> Dict[str, Dict[str, Any]]:
    """Every Work type's man-hours in one workbook: {work type: {"hours", "skip", "sheet"}}; a
    workbook that cannot be opened gives every Work type SKIP_UNREADABLE."""
    import openpyxl

    out: Dict[str, Dict[str, Any]] = {}
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:  # noqa: BLE001 - any file that is not a workbook
        return _all_skipped(SKIP_UNREADABLE)
    try:
        titles = list(wb.sheetnames)
        for wt, where in WORK_TYPE_SHEETS.items():
            mine = [t for t in titles if where.holds(t)]
            if not mine:
                out[wt] = {"hours": None, "skip": SKIP_NO_SHEET, "sheet": wt}
                continue
            first: Optional[Dict[str, Any]] = None
            for title in mine:
                try:
                    hours, skip = _sheet_figure(wb[title], where.cell)
                except Exception:  # noqa: BLE001 - one odd sheet is that sheet's skip
                    hours, skip = None, SKIP_UNREADABLE
                got = {"hours": hours, "skip": skip, "sheet": title}
                if hours is not None:
                    first = got
                    break
                first = first or got
            out[wt] = first or {"hours": None, "skip": SKIP_NO_SHEET, "sheet": wt}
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


def _newest_first(files: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    epoch = _dt.datetime(1970, 1, 1)

    def when(f: Dict[str, Any], k: str) -> _dt.datetime:
        v = f.get(k)
        return v.replace(tzinfo=None) if isinstance(v, _dt.datetime) else epoch

    out = sorted(files, key=lambda f: f.get("name") or "")
    out.sort(key=lambda f: (when(f, "modified"), when(f, "server_modified")), reverse=True)
    return out


class View:
    """What is known of Dropbox at one moment, for pva_budget's rules. It never calls Dropbox: it
    answers from what was read, and notes what it lacks in `wanted` (Want) and `want_tree` (the
    tree is missing or old, and a rule looked at it), for schedule()."""

    def __init__(self, tree: Optional[List[Dict[str, Any]]], tree_stale: bool, version: int,
                 listings: Dict[str, Any], reads: Dict[Any, Any], now: float):
        self.folders = tree
        self.version = version
        self.by_id = {f["id"]: f for f in tree or []}
        self._listings, self._reads, self._now = listings, reads, now
        self.wanted: Set[Want] = set()
        self._stale = tree_stale
        self._used = False

    @property
    def want_tree(self) -> bool:
        return self._used and self._stale

    @property
    def tree_read(self) -> bool:
        """Whether the project folders have been listed: a folder missing from them is gone."""
        return self.folders is not None

    def project_folders(self) -> List[Dict[str, Any]]:
        """The project folders, [] while the tree is not read: {"id", "name", "path", "label",
        "date"}."""
        self._used = True
        return list(self.folders or [])

    def folder(self, estimate_id: Any) -> Optional[Dict[str, Any]]:
        """The project folder an estimate id ("dropbox:" + the folder's Dropbox id) names, or None
        (not a Dropbox id, or not in the tree read)."""
        s = str(estimate_id or "")
        if not s.startswith(ID_PREFIX):
            return None
        self._used = True
        return self.by_id.get(s[len(ID_PREFIX):])

    def look(self, folder: Dict[str, Any], work_type: Any) -> Dict[str, Any]:
        """The folder's estimate for a job of `work_type`, {"state": a LOOK_*} with:
          LOOK_FOUND         "estimate" (the newest workbook with a figure);
          LOOK_SKIPPED       "estimate" (the newest workbook) and "skipped" (why);
          LOOK_NO_WORKBOOK   "skipped";
          LOOK_NO_WORK_TYPE  "skipped";
          LOOK_UNKNOWN       nothing: not read yet, and now wanted."""
        wt = work_type_key(work_type)
        if wt is None:
            return {"state": LOOK_NO_WORK_TYPE, "skipped": NO_WORK_TYPE_SENTENCE}
        want = Want(folder["id"], wt)
        listing = self._listings.get(folder["id"])
        if listing is None:
            self.wanted.add(want)
            return {"state": LOOK_UNKNOWN}
        if self._now - listing["at"] >= FOLDER_TTL_S:
            self.wanted.add(want)
        files = listing["files"]
        if not files:
            return {"state": LOOK_NO_WORKBOOK,
                    "skipped": NO_WORKBOOK_SENTENCE.format(folder=folder["label"])}
        newest: Optional[Tuple[Dict[str, Any], Dict[str, Any]]] = None
        for f in files[:MAX_WORKBOOKS]:
            figures = self._reads.get(_read_key(f))
            if figures is None:
                self.wanted.add(want)
                return {"state": LOOK_UNKNOWN}
            got = figures[wt]
            if got["hours"] is not None:
                return {"state": LOOK_FOUND, "estimate": self._estimate(folder, f, got["hours"])}
            newest = newest or (f, got)
        f, got = newest  # files is not empty, so the loop saw at least one
        return {"state": LOOK_SKIPPED, "estimate": self._estimate(folder, f, None),
                "skipped": SKIP_SENTENCES[got["skip"]].format(file=f["name"], sheet=got["sheet"])}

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
                  hours: Optional[float]) -> Dict[str, Any]:
        return {"id": ID_PREFIX + folder["id"], "name": folder["label"], "job_number": "",
                "man_hours": hours, "source": "dropbox", "file": f["name"],
                "updated_at": f.get("modified_central") or folder.get("date") or ""}


def view() -> Optional[View]:
    """What is known of Dropbox now, or None when Dropbox is not set up. Never calls Dropbox."""
    if not configured():
        return None
    now = _clock()
    with _LOCK:
        tree_at = _STATE["tree_at"]
        stale = tree_at is None or now - tree_at >= TREE_TTL_S
        if (_backing_off(_STATE["tree_failed_at"], now)
                or _backing_off(_STATE["client_failed_at"], now)):
            stale = False
        return View(_STATE["tree"], stale, _STATE["tree_version"], dict(_STATE["listings"]),
                    dict(_STATE["reads"]), now)


def _worth_reading(wants: Iterable[Want], now: float) -> Set[Want]:
    """The wants whose folder is not waiting out a failed read. Under _LOCK."""
    failed = _STATE["listing_failed"]
    return {w for w in wants if not _backing_off(failed.get(w.folder_id), now)}


def schedule(v: Optional[View], rematch: Optional[Callable[[View], Set[Want]]] = None) -> None:
    """Hand what `v` asked for to the background thread (started when none is running). `rematch`
    re-runs the rules on a newer View and says what that one wants; the thread runs it after each
    read. Nothing is handed over while Dropbox cannot be reached (FAIL_BACKOFF_S)."""
    if v is None:
        return
    with _LOCK:
        if rematch is not None:
            _STATE["rematch"] = rematch
        now = _clock()
        if _backing_off(_STATE["client_failed_at"], now):
            return
        wanted = _worth_reading(v.wanted, now)
        if not (wanted or v.want_tree):
            return
        _STATE["wanted"] |= wanted
        _STATE["want_tree"] = _STATE["want_tree"] or v.want_tree
        t = _STATE["thread"]
        if t is not None and t.is_alive():
            return
        t = threading.Thread(target=_run, name="pva-dropbox", daemon=True)
        _STATE["thread"] = t
    t.start()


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
            for w in sorted(wanted, key=lambda w: (w.folder_id, w.work_type or "")):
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
                        continue
                    folders += [_folder(g) for g in inner if g["kind"] == "folder"
                                and dropbox_client.is_project_folder(g["name"])]
                elif dropbox_client.is_project_folder(child["name"]):
                    folders.append(_folder(child))
    except Exception as exc:  # noqa: BLE001
        log.warning("pva dropbox: the Estimating folders not listed (%s)", type(exc).__name__)
        with _LOCK:
            _STATE["tree_failed_at"] = _clock()
        return False
    with _LOCK:
        _STATE["tree"], _STATE["tree_at"], _STATE["tree_failed_at"] = folders, _clock(), None
        _STATE["tree_version"] = next(_TREE_VERSIONS)
    log.info("pva dropbox: %d project folders listed", len(folders))
    return True


def _folder(e: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": e["id"], "name": e["name"], "path": e["path"], "label": folder_label(e["name"]),
            "date": folder_date(e["name"])}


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
                               if e["kind"] == "file" and is_estimate_workbook(e["name"])])
        listing = {"at": _clock(), "files": files}
        with _LOCK:
            _STATE["listings"][want.folder_id] = listing
            _STATE["listing_failed"].pop(want.folder_id, None)
    if want.work_type is None:
        return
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
    """Wait until the background thread has nothing left to do. True when it is idle."""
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
