"""Project Analytics, Budgeted hours (#877, spec #875): each job's budget from Treadwell's own estimates.

GLOSSARY.md, Budgeted hours: the labor hours a job is allowed, the man-hours of its estimate, added up
when several proposals share its Job number. Raken's production insights are no longer read for it
(Raken will not give them to us). This module finds the estimate and sets the result on every Plan
vs Actual row as row["budget"], on every GET, whatever the state of Raken: the budget is the job's
own, not Raken's. backend/raken_actuals.py reads it back for the Budget pair and the statuses.

THE ESTIMATES (read_estimates). ONE projected query of the drafts table, page by page (PAGE_ROWS
rows a page, at most MAX_PAGES), never the blob: each draft's id, last update, Job number
(data.job_number), project name (data.project_name) and saved man-hours
(data.cost_snapshot.man_hours, which the estimate page writes on every save). A trashed draft
(deleted_at set) and a failed split's leftover (data.split_failed) are not estimates. A draft
whose man-hours are missing, not a number, or not above zero has no man-hours: it is never added up
and never offered as a match. Any failure to read answers None, and every row's budget is
STATE_NOT_READ ("Budget not read"), never "No estimate found".

THE RULES (find, pure; tests/test_pva_budget_rules.py):
  1. A CONFIRMED LINK wins over everything, now and after every later refresh: an admin picked the
     estimate (POST /api/project-analytics/budget-link). Kept by link_key(row): "job:" + the Job
     number normalised, else the row's own key. A link whose estimates have all since been deleted
     is passed over, and the rules below apply.
  2. BY JOB NUMBER: every estimate whose Job number, normalised (job_key: spaces removed,
     upper-case, so "g26.108" is "G26.108" and never "26.108"), equals the row's. Their man-hours are
     added up (several proposals, one job). Estimates with the number but no man-hours: no budget,
     REASON_NO_MAN_HOURS, and no name match is tried (the number did find the job's estimates).
  3. BY NAME, when no estimate carries the number: the row's name against the names of the
     estimates with man-hours, compared after cleaning (clean_name: "$", "!", "Phase 2", "Ph 2",
     "Punch", "LLC", punctuation, case and spacing). A row WITH a Job number is compared only with
     estimates carrying none (one carrying another number is another job's budget, such as Phase
     1's for Phase 2). A row with NONE (a won job's copied draft drops its number) is compared with
     those and with numbered estimates too, except those whose number is another job's on the
     calendar (`taken`). score() is difflib's ratio on the cleaned names, the better of as written
     and with the words sorted. The best estimate:
       * STRONG (score >= STRONG_SCORE, no other within TIE_MARGIN of it, and same_words: the same
         number words, and every word with a close twin, so "North Elementary" never links "South
         Elementary" nor "Bldg 1" "Bldg 2"): linked, how "name"; the page says "Matched by name"
         with Change. When that estimate carries a Job number, every estimate with the number is
         added up, as in rule 2;
       * UNSURE (score >= SUGGEST_SCORE, or a strong one with another as close or other words):
         a SUGGESTION only, with no Budgeted hours, until an admin says Yes or picks another. Of
         estimates scoring the same, the most recently updated is suggested;
       * below SUGGEST_SCORE: no estimate found.
  4. IN DROPBOX (#879), when no estimate in the tool was found (rule 2 found none by the Job
     number, rule 3 none by name): the job's project folder in Kyle's Estimating tree, by the same
     name rules against the folders' names (a date prefix and a "(Polish)" tag aside;
     backend/pva_dropbox.py lists them and reads the workbook). A STRONG folder is linked, how
     "name", with the man-hours of the newest estimate workbook in it that has them on the job's
     Work type's sheet, its file name carried with them ("file"); an UNSURE one is a suggestion,
     once its workbook has been read with a figure. A strong folder whose workbooks give no figure
     is STATE_NONE with REASON_NO_MAN_HOURS (REASON_NO_ESTIMATE when it holds no estimate
     workbook, or the job has no Work type) and `skipped`, the plain sentence why. An admin's Yes,
     or pick, keeps the FOLDER ("dropbox:" + its Dropbox id), so a newer workbook in it is read
     when it comes. What Dropbox has not answered yet (it is read in the background, never while
     the page waits) is no estimate found for now, a confirmed folder included (passed over, as a
     deleted estimate is), and a Dropbox failure is never worse than that.
  5. Nothing found: STATE_NONE, REASON_NO_ESTIMATE, Budgeted hours no figure (never 0).
  Claude's tie-break (#880) comes later.

THE CONFIRMED LINKS are kept on the data volume (LINKS_FILE, through atomic_json.write_json, as
raken_actuals keeps its read), so a restart and every refresh keep them: {"version": 1, "links":
{link key: {"draft_ids": [...], "by": the admin's email, "at": when, in Central}}}. Admin data the
size of a few hundred lines, written under one lock (_WRITE_LOCK) from read to write; the drafts
table is the store for estimates, not for Project Analytics' own settings. An admin removes a link
with "Use the automatic match" (unlink, DELETE /api/project-analytics/budget-link), and the rules
above apply again: how a Change on a budget adding up several proposals is undone.

LOGS carry counts and exception class names only, never a name, a Job number or a figure.
"""
from __future__ import annotations

import datetime as _dt
import difflib
import json
import logging
import math
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import pva_dropbox
from atomic_json import write_json

log = logging.getLogger("treadwell.pva_budget")

_DATA_DIR = Path(os.environ.get("DRAFTS_DB_PATH", "/app/data/drafts.db")).parent
LINKS_FILE = _DATA_DIR / "pva_budget_links.json"

# A row's budget. js/project-calendar-core.js names the same values (P.EST_BUDGET);
# tests/test_project_calendar_core_js.py holds the two sides together.
STATE_FOUND = "found"
STATE_SUGGESTED = "suggested"
STATE_NONE = "none"
STATE_NOT_READ = "not_read"
STATES = (STATE_FOUND, STATE_SUGGESTED, STATE_NONE, STATE_NOT_READ)
HOW_CONFIRMED = "confirmed"
HOW_JOB_NUMBER = "job_number"
HOW_NAME = "name"
REASON_NO_ESTIMATE = "no_estimate"
REASON_NO_MAN_HOURS = "no_man_hours"

STRONG_SCORE = 0.9
SUGGEST_SCORE = 0.6
TIE_MARGIN = 0.05
PICKER_LIMIT = 25
# Of the Dropbox folders closest to a job's name (or matching the search), the picker offers this
# many, once their workbook has been read (the rest are read meanwhile, for the next look).
PICKER_DROPBOX = 5
PAGE_ROWS = 1000
MAX_PAGES = 20
KEY_MAX = 300

NOT_FOUND_MESSAGE = "That estimate was not found. Reload the page and pick again."
NOT_SAVED_MESSAGE = "The estimate could not be saved just now. Try again in a minute."
NOT_READ_MESSAGE = "The estimates could not be read just now. Try again in a minute."


# ─── the rules ────────────────────────────────────────────────────────────────
# A phase number: "2", "2B", "II", "Two", and lists of them ("1 & 2", "1-2", "1, 2 and 3").
_PHASE_NO = r"(?:\d+[a-z]?\b|[ivx]+\b|one\b|two\b|three\b|four\b|five\b)"
_PHASE_LIST = _PHASE_NO + r"(?:\s*(?:&|and\b|,|-|/)\s*" + _PHASE_NO + r")*"
# "Phase", with or without its number ("Phase-2", "Phase 1 & 2"); "Ph" only with one ("Ph. 3").
_PHASE = re.compile(r"\bphase\b[\s\-.:#]*(?:" + _PHASE_LIST + r")?|\bph\b[\s\-.:#]*" + _PHASE_LIST,
                    re.IGNORECASE)
_DROP_WORDS = re.compile(r"\b(?:punch|llc)\b", re.IGNORECASE)
_APOSTROPHE = re.compile(r"['’]")
_NOT_WORD = re.compile(r"[^0-9a-z]+")
_DIGIT = re.compile(r"\d")
# Two words are twins (one a spelling slip of the other) at this difflib ratio or above: "Clinik"
# for "Clinic" (0.83), never "West" for "East" (0.75).
WORD_TWIN = 0.8


def clean_name(text: Any) -> str:
    """A project name as compared: lower case, "Phase N" (and "Ph N"), "Punch" and "LLC" removed,
    apostrophes dropped, every other mark ("$", "!", commas, dashes, brackets) a space, spaces
    collapsed."""
    s = str(text or "").lower()
    s = _PHASE.sub(" ", s)
    s = _DROP_WORDS.sub(" ", s)
    s = _APOSTROPHE.sub("", s)
    return " ".join(_NOT_WORD.sub(" ", s).split())


def job_key(text: Any) -> str:
    """A Job number as compared: spaces removed, upper-case. The "G" (Gyp) stays part of it."""
    return re.sub(r"\s+", "", str(text or "")).upper()


def score(a: Any, b: Any) -> float:
    """How alike two project names are, 0 to 1, after cleaning: difflib's ratio, the better of the
    names as written and with their words sorted (so word order does not count). 0 when either is
    empty."""
    x, y = clean_name(a), clean_name(b)
    if not x or not y:
        return 0.0
    if x == y:
        return 1.0
    sx, sy = " ".join(sorted(x.split())), " ".join(sorted(y.split()))
    if sx == sy:
        return 1.0
    return round(max(difflib.SequenceMatcher(None, x, y).ratio(),
                     difflib.SequenceMatcher(None, sx, sy).ratio()), 4)


def same_words(a: Any, b: Any) -> bool:
    """Whether two names that score high can name the same job, so a strong score may link by
    itself: after cleaning, the same number words (a building, store or phase: "Bldg 1" is not
    "Bldg 2", "1234" not "1235", "14" not "41"), and every word on each side with a twin on the
    other (a spelling slip, WORD_TWIN or closer: "Clinik" for "Clinic", never "North" for
    "South"). Names equal once their spaces are dropped ("HyVee", "Hy Vee") always are."""
    x, y = clean_name(a).split(), clean_name(b).split()
    if "".join(x) == "".join(y):
        return True
    if sorted(w for w in x if _DIGIT.search(w)) != sorted(w for w in y if _DIGIT.search(w)):
        return False

    def twinned(words: List[str], others: List[str]) -> bool:
        return all(any(w == o or difflib.SequenceMatcher(None, w, o).ratio() >= WORD_TWIN
                       for o in others) for w in words)

    return twinned(x, y) and twinned(y, x)


def link_key(row: Dict[str, Any]) -> str:
    """Where a row's confirmed link is kept: its Job number normalised, else its own key."""
    number = job_key(row.get("job_number"))
    return "job:" + number if number else str(row.get("key") or "")


def man_hours(value: Any) -> Optional[float]:
    """Saved man-hours above zero, or None (missing, not a number, zero or below)."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        n = float(value.strip() if isinstance(value, str) else value)
    except (ValueError, OverflowError):
        return None
    return n if math.isfinite(n) and n > 0 else None


def _public(e: Dict[str, Any]) -> Dict[str, Any]:
    out = {"id": e["id"], "name": e.get("name") or "", "job_number": e.get("job_number") or "",
           "man_hours": man_hours(e.get("man_hours"))}
    if e.get("source") == "dropbox":
        # An estimate workbook in Dropbox (#879): where it came from, and its file name.
        out.update(source="dropbox", file=str(e.get("file") or ""))
    return out


def _result(key: str, state: str, how: Optional[str] = None,
            found: Iterable[Dict[str, Any]] = (), suggestion: Optional[Dict[str, Any]] = None,
            reason: Optional[str] = None, skipped: Optional[str] = None) -> Dict[str, Any]:
    picked = [_public(e) for e in found]
    hours = [e["man_hours"] for e in picked if e["man_hours"] is not None]
    out = {"state": state, "how": how,
           "budgeted_hours": round(sum(hours), 2) if state == STATE_FOUND else None,
           "estimates": picked, "suggestion": suggestion, "reason": reason, "key": key}
    if skipped:
        out["skipped"] = skipped
    return out


def not_read(row: Dict[str, Any]) -> Dict[str, Any]:
    """A row's budget when the estimates could not be read."""
    return _result(link_key(row), STATE_NOT_READ)


def _ranked(name: Any, pool: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """`pool` scored against `name`, best first; of equal scores the most recently updated."""
    scored = [dict(e, _score=score(name, e.get("name"))) for e in pool]
    scored.sort(key=lambda e: str(e.get("updated_at") or ""), reverse=True)
    scored.sort(key=lambda e: e["_score"], reverse=True)
    return scored


def find(row: Dict[str, Any], estimates: List[Dict[str, Any]],
         links: Dict[str, Any], taken: Iterable[Any] = (),
         dropbox: Optional["pva_dropbox.View"] = None) -> Dict[str, Any]:
    """The row's budget: {"state", "how", "budgeted_hours", "estimates" (the ones added up),
    "suggestion" (an unsure match, with its score), "reason" (why none), "key" (its link key),
    and "skipped" (why a Dropbox workbook gave no figure) when there is one}. `taken` are the Job
    numbers on the calendar: a row with no Job number is never matched by name to an estimate
    carrying one of them (that is the other job's budget). `dropbox` is what is known of Dropbox
    (pva_dropbox.view()), None when it is not set up."""
    key = link_key(row)
    by_id = {e["id"]: e for e in estimates}

    link = links.get(key) if isinstance(links, dict) else None
    ids = link.get("draft_ids") if isinstance(link, dict) else None
    picked = [by_id[i] for i in ids if i in by_id] if isinstance(ids, list) else []
    looked = [dropbox.look(f, row.get("work_type")) for f in
              (dropbox.folder(i) for i in ids if isinstance(i, str)) if f is not None] \
        if dropbox is not None and isinstance(ids, list) else []
    picked += [g["estimate"] for g in looked if g["state"] == "found"]
    if picked:
        if any(man_hours(e.get("man_hours")) for e in picked):
            return _result(key, STATE_FOUND, HOW_CONFIRMED, picked)
        return _result(key, STATE_NONE, HOW_CONFIRMED, picked, reason=REASON_NO_MAN_HOURS)
    said = next((g for g in looked if g["state"] != "unknown"), None)
    if said is not None:
        return _dropbox_none(key, said, HOW_CONFIRMED)

    got = _find_in_tool(row, key, estimates, taken)
    if (dropbox is not None and got["state"] == STATE_NONE
            and got["reason"] == REASON_NO_ESTIMATE):
        return _find_in_dropbox(row, key, dropbox) or got
    return got


def _dropbox_none(key: str, said: Dict[str, Any], how: Optional[str] = None) -> Dict[str, Any]:
    """A Dropbox folder that gave no figure: its workbooks were skipped (no man-hours), it holds
    no estimate workbook, or the job's Work type is not known (no estimate found)."""
    if said["state"] == "skipped":
        return _result(key, STATE_NONE, how, [said["estimate"]], reason=REASON_NO_MAN_HOURS,
                       skipped=said["skipped"])
    return _result(key, STATE_NONE, how, reason=REASON_NO_ESTIMATE, skipped=said.get("skipped"))


def _folders_ranked(name: Any, dropbox: "pva_dropbox.View") -> List[Dict[str, Any]]:
    """The project folders scored against `name` as estimates are (their label is their name, their
    date prefix their last update), best first."""
    return _ranked(name, [dict(f, name=f["label"], updated_at=f["date"])
                          for f in dropbox.project_folders()])


def _find_in_dropbox(row: Dict[str, Any], key: str,
                     dropbox: "pva_dropbox.View") -> Optional[Dict[str, Any]]:
    """Rule 4: the job's folder in Dropbox by name, then its workbook. None when there is none, or
    Dropbox has not answered yet."""
    ranked = _folders_ranked(row.get("name"), dropbox)
    best = ranked[0] if ranked else None
    if best is None or best["_score"] < SUGGEST_SCORE:
        return None
    close = len(ranked) > 1 and ranked[1]["_score"] > best["_score"] - TIE_MARGIN
    folder = dropbox.by_id[best["id"]]
    got = dropbox.look(folder, row.get("work_type"))
    if (best["_score"] >= STRONG_SCORE and not close
            and same_words(row.get("name"), best["label"])):
        if got["state"] == "found":
            return _result(key, STATE_FOUND, HOW_NAME, [got["estimate"]])
        return None if got["state"] == "unknown" else _dropbox_none(key, got)
    if got["state"] == "found":
        return _result(key, STATE_SUGGESTED,
                       suggestion=dict(_public(got["estimate"]), score=best["_score"]))
    return None


def _find_in_tool(row: Dict[str, Any], key: str, estimates: List[Dict[str, Any]],
                  taken: Iterable[Any]) -> Dict[str, Any]:
    """Rules 2 and 3: the estimates in the tool, by Job number, then by name."""
    number = job_key(row.get("job_number"))
    if number:
        same = [e for e in estimates if job_key(e.get("job_number")) == number]
        if same:
            with_hours = [e for e in same if man_hours(e.get("man_hours"))]
            if with_hours:
                return _result(key, STATE_FOUND, HOW_JOB_NUMBER, with_hours)
            return _result(key, STATE_NONE, reason=REASON_NO_MAN_HOURS)

    if number:
        pool = [e for e in estimates if not job_key(e.get("job_number"))]
    else:
        busy = {job_key(n) for n in taken} - {""}
        pool = [e for e in estimates if job_key(e.get("job_number")) not in busy]
    ranked = _ranked(row.get("name"), [e for e in pool if man_hours(e.get("man_hours"))])
    best = ranked[0] if ranked else None
    if best is None or best["_score"] < SUGGEST_SCORE:
        return _result(key, STATE_NONE, reason=REASON_NO_ESTIMATE)
    close = len(ranked) > 1 and ranked[1]["_score"] > best["_score"] - TIE_MARGIN
    if (best["_score"] >= STRONG_SCORE and not close
            and same_words(row.get("name"), best.get("name"))):
        # A numbered estimate found by name brings every proposal with its number (rule 2's sum).
        theirs = job_key(best.get("job_number"))
        found = ([e for e in estimates if job_key(e.get("job_number")) == theirs
                  and man_hours(e.get("man_hours"))] if theirs else [best])
        return _result(key, STATE_FOUND, HOW_NAME, found)
    return _result(key, STATE_SUGGESTED, suggestion=dict(_public(best), score=best["_score"]))


def candidates(name: Any, estimates: List[Dict[str, Any]], q: Any = "",
               limit: int = PICKER_LIMIT) -> List[Dict[str, Any]]:
    """The picker ("Pick another"): estimates with man-hours, Job number or not, closest to `name`
    first; with a search `q`, only those whose name or Job number contains it (case ignored)."""
    words = str(q or "").strip().lower()
    pool = [e for e in estimates if man_hours(e.get("man_hours"))]
    if words:
        pool = [e for e in pool if words in str(e.get("name") or "").lower()
                or words in str(e.get("job_number") or "").lower()]
    return [dict(_public(e), score=e["_score"]) for e in _ranked(name, pool)[:limit]]


# ─── the estimates, from the drafts table ─────────────────────────────────────
_COLUMNS = ("id,updated_at,job_number:data->>job_number,name:data->>project_name,"
            "man_hours:data->cost_snapshot->>man_hours,split_failed:data->>split_failed")


def _truthy(v: Any) -> bool:
    return v is True or str(v).strip().lower() in ("true", "1", "yes")


def read_estimates() -> List[Dict[str, Any]]:
    """Every estimate in the tool, as find() takes them. Raises when the drafts table cannot be
    read, so apply() can tell "no estimates" from "not read"."""
    from supabase_client import get_client

    out: List[Dict[str, Any]] = []
    for page in range(MAX_PAGES):
        lo = page * PAGE_ROWS
        res = (get_client().table("drafts").select(_COLUMNS).is_("deleted_at", "null")
               .order("id").range(lo, lo + PAGE_ROWS - 1).execute())
        rows = res.data or []
        for r in rows:
            if not isinstance(r, dict) or not r.get("id") or _truthy(r.get("split_failed")):
                continue
            out.append({"id": str(r["id"]), "name": str(r.get("name") or "").strip(),
                        "job_number": str(r.get("job_number") or "").strip(),
                        "man_hours": man_hours(r.get("man_hours")),
                        "updated_at": str(r.get("updated_at") or "")})
        if len(rows) < PAGE_ROWS:
            return out
    log.warning("pva budget: more than %d estimates; the rest were not read", PAGE_ROWS * MAX_PAGES)
    return out


# Every GET of the page sets every row's budget, and the page polls every few seconds while Raken is
# being read, so the list keeps a good read of the estimates for ESTIMATES_TTL_S: one read of the
# drafts table for a minute of GETs, however many people have the page open. A failed read is never
# kept. A confirm or an unlink forgets it, so the answer to either is worked out afresh.
ESTIMATES_TTL_S = 45.0
_EST_LOCK = threading.Lock()
_EST_MEMO: Dict[str, Any] = {"at": None, "estimates": None}


def _clock() -> float:
    import time
    return time.monotonic()


def _estimates_for_list() -> List[Dict[str, Any]]:
    """read_estimates, kept for ESTIMATES_TTL_S after a good read. Raises as it does."""
    with _EST_LOCK:
        at, kept = _EST_MEMO["at"], _EST_MEMO["estimates"]
        if kept is not None and at is not None and _clock() - at < ESTIMATES_TTL_S:
            return kept
    estimates = read_estimates()
    with _EST_LOCK:
        _EST_MEMO["at"], _EST_MEMO["estimates"] = _clock(), estimates
    return estimates


def _forget_estimates() -> None:
    with _EST_LOCK:
        _EST_MEMO["at"], _EST_MEMO["estimates"] = None, None


# ─── the confirmed links ──────────────────────────────────────────────────────
_LOCK = threading.Lock()
# Held by a confirm or an unlink from reading the links through writing them back and setting the
# memo, so two admins saving at once never write back a list missing the other's link.
_WRITE_LOCK = threading.Lock()
_MEMO: Dict[str, Any] = {"loaded": False, "links": {}}


def load_links() -> Dict[str, Any]:
    """{link key: {"draft_ids", "by", "at"}}: memory first, else the file."""
    with _LOCK:
        if _MEMO["loaded"]:
            return dict(_MEMO["links"])
    try:
        data = json.loads(LINKS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {}
    except (OSError, ValueError) as exc:
        log.warning("pva budget: the confirmed links are unreadable (%s)", type(exc).__name__)
        data = {}
    links = data.get("links") if isinstance(data, dict) else None
    links = {k: v for k, v in links.items() if isinstance(v, dict)} if isinstance(links, dict) else {}
    with _LOCK:
        if not _MEMO["loaded"]:
            _MEMO["loaded"], _MEMO["links"] = True, links
        return dict(_MEMO["links"])


def reset_for_tests() -> None:
    """Forget what is held in memory (the links and the kept estimates), as a restart does. The
    file stays."""
    with _LOCK:
        _MEMO["loaded"], _MEMO["links"] = False, {}
    _forget_estimates()


class BudgetError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _central_stamp() -> str:
    import project_calendar as pc
    return _dt.datetime.now(_dt.timezone.utc).astimezone(pc.CENTRAL).replace(
        microsecond=0).isoformat()


def confirm(key: Any, draft_id: Any, email: str) -> None:
    """An admin's Yes, or their pick: the estimate `draft_id` is the budget of the job whose link
    key is `key`, from now on. Raises BudgetError: 400 for a bad key, 404 for an estimate that is
    not in the tool (or has no man-hours), 503 when the estimates or the file cannot be read or
    written."""
    key, draft_id = str(key or "").strip(), str(draft_id or "").strip()
    if not key or len(key) > KEY_MAX or not draft_id:
        raise BudgetError(400, NOT_FOUND_MESSAGE)
    if draft_id.startswith(pva_dropbox.ID_PREFIX):
        # A Dropbox folder (#879): one in the tree read, whose workbook was read with a figure
        # (what a suggestion or a picker line always is).
        v = _dropbox_view()
        folder = v.folder(draft_id) if v is not None else None
        if folder is None or not v.usable(folder):
            raise BudgetError(404, NOT_FOUND_MESSAGE)
        _save_link(key, {"draft_ids": [draft_id], "by": email, "at": _central_stamp()})
        log.info("pva budget: a confirmed link was saved")
        return
    try:
        estimates = read_estimates()
    except Exception as exc:  # noqa: BLE001 - said plainly, never a 500
        log.warning("pva budget: estimates not read for a confirm (%s)", type(exc).__name__)
        raise BudgetError(503, NOT_READ_MESSAGE)
    if not any(e["id"] == draft_id and e["man_hours"] for e in estimates):
        raise BudgetError(404, NOT_FOUND_MESSAGE)
    _save_link(key, {"draft_ids": [draft_id], "by": email, "at": _central_stamp()})
    log.info("pva budget: a confirmed link was saved")


def unlink(key: Any) -> None:
    """An admin's "Use the automatic match": the job whose link key is `key` loses its confirmed
    link, so the Job number, then the name, find its budget again. No link there is no error.
    Raises BudgetError: 400 for a bad key, 503 when the file cannot be written."""
    key = str(key or "").strip()
    if not key or len(key) > KEY_MAX:
        raise BudgetError(400, NOT_FOUND_MESSAGE)
    _save_link(key, None)
    log.info("pva budget: a confirmed link was removed")


def _save_link(key: str, link: Optional[Dict[str, Any]]) -> None:
    """Set (or, with None, remove) one confirmed link and write them all back, under _WRITE_LOCK
    from the read to the memo. Raises BudgetError 503 when the file cannot be written."""
    with _WRITE_LOCK:
        links = load_links()
        if link is None:
            if key not in links:
                return
            links.pop(key)
        else:
            links[key] = link
        try:
            write_json(LINKS_FILE, {"version": 1, "links": links})
        except OSError as exc:
            log.warning("pva budget: the confirmed links were not saved (%s)", type(exc).__name__)
            raise BudgetError(503, NOT_SAVED_MESSAGE)
        with _LOCK:
            _MEMO["loaded"], _MEMO["links"] = True, links
        _forget_estimates()


def picker(name: Any, q: Any = "", work_type: Any = "") -> List[Dict[str, Any]]:
    """The picker's list (candidates) from the estimates in the tool and, for a job of a known
    `work_type`, the Dropbox workbooks already read (dropbox_candidates), closest first. Raises
    BudgetError 503 when the estimates in the tool cannot be read."""
    try:
        estimates = read_estimates()
    except Exception as exc:  # noqa: BLE001
        log.warning("pva budget: estimates not read for the picker (%s)", type(exc).__name__)
        raise BudgetError(503, NOT_READ_MESSAGE)
    name, q = str(name or "")[:200], str(q or "")[:200]
    out = candidates(name, estimates, q)
    v = _dropbox_view()
    if v is not None and pva_dropbox.work_type_key(work_type):
        try:
            out += dropbox_candidates(name, v, q, work_type)
        except Exception as exc:  # noqa: BLE001 - the tool's estimates still show
            log.warning("pva budget: Dropbox not offered in the picker (%s)", type(exc).__name__)
        _schedule(v)
        out.sort(key=lambda e: e["score"], reverse=True)
    return out[:PICKER_LIMIT]


def dropbox_candidates(name: Any, dropbox: "pva_dropbox.View", q: Any = "",
                       work_type: Any = "") -> List[Dict[str, Any]]:
    """The PICKER_DROPBOX Dropbox folders closest to `name` (with a search `q`, only those whose
    name contains it), as the picker lists estimates, each with its newest workbook's file name and
    man-hours for `work_type`; a folder not read yet is asked for and left out until it is."""
    words = str(q or "").strip().lower()
    ranked = _folders_ranked(name, dropbox)
    if words:
        ranked = [f for f in ranked if words in f["label"].lower()]
    out = []
    for f in ranked[:PICKER_DROPBOX]:
        got = dropbox.look(dropbox.by_id[f["id"]], work_type)
        if got["state"] == "found":
            out.append(dict(_public(got["estimate"]), score=f["_score"]))
    return out


def _schedule(v: "pva_dropbox.View", rematch: Any = None) -> None:
    """Hand what `v` still wants to Dropbox's background read. Never raises."""
    try:
        pva_dropbox.schedule(v, rematch)
    except Exception as exc:  # noqa: BLE001 - the answer already stands without it
        log.warning("pva budget: the Dropbox read not started (%s)", type(exc).__name__)


def _dropbox_view() -> Optional["pva_dropbox.View"]:
    """What is known of Dropbox, or None (not set up, or not to be had). Never calls Dropbox."""
    try:
        return pva_dropbox.view()
    except Exception as exc:  # noqa: BLE001 - the estimates in the tool still count
        log.warning("pva budget: Dropbox not consulted (%s)", type(exc).__name__)
        return None


# ─── setting the budget on every row ──────────────────────────────────────────
def apply(rows: List[Dict[str, Any]], numbers: Iterable[Any] = ()) -> None:
    """Set row["budget"] on every row. One read of the estimates for the whole list (kept for
    ESTIMATES_TTL_S); when it fails, every row's budget is "not read". `numbers` are the Job numbers
    of every job on the calendar read; with the rows' own (and their Punches') they are `taken`,
    for find(). Never raises."""
    if not rows:
        return
    try:
        estimates: Optional[List[Dict[str, Any]]] = _estimates_for_list()
    except Exception as exc:  # noqa: BLE001 - the list must still show
        log.warning("pva budget: estimates not read (%s)", type(exc).__name__)
        estimates = None
    links = load_links() if estimates is not None else {}
    taken = {job_key(n) for n in numbers}
    for r in rows:
        taken.add(job_key(r.get("job_number")))
        for p in r.get("punches") or []:
            if isinstance(p, dict):
                taken.add(job_key(p.get("job_number")))
    taken.discard("")
    dropbox = _dropbox_view() if estimates is not None else None
    for r in rows:
        try:
            r["budget"] = (not_read(r) if estimates is None
                           else find(r, estimates, links, taken, dropbox))
        except Exception as exc:  # noqa: BLE001 - one odd row never costs the others theirs
            log.warning("pva budget: a row's budget not worked out (%s)", type(exc).__name__)
            r["budget"] = not_read(r)
    if dropbox is not None:
        # What Dropbox has not answered is read in the background; after a new tree, the rules run
        # again on these rows there (`rematch`), so the next GET has the folders they need.
        seen = [{k: r.get(k) for k in ("key", "name", "job_number", "work_type")} for r in rows]

        def rematch(v: "pva_dropbox.View") -> set:
            for r in seen:
                find(r, estimates or [], links, taken, v)
            return v.wanted

        _schedule(dropbox, rematch)
