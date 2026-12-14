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
  3. BY JOB NUMBER IN DROPBOX (#903): a won job's estimate folder is moved into Projects, "<Job
     number> <name>" (backend/pva_dropbox.py, View.job_folders). The job's own folder there, its
     number matched whole with its "G" kept, is found, how "job_number", with the figure of its
     newest workbook as rule 5 reads one. A folder giving no figure leaves the job to rules 4 and
     5, and says why when they find nothing; rule 5 then takes only a STRONG folder (one close by
     letters only is another job's).
  4. BY NAME IN THE TOOL, when no estimate carries the number: the row's name against the names of
     the estimates with man-hours, compared after cleaning (clean_name: "$", "!", "Phase 2", "Ph 2",
     "1st Phase", "1 Mob", "Punch", "LLC", the Work types' words, punctuation, case and spacing). A
     row WITH a Job number is compared only with estimates carrying none (one carrying another
     number is another job's budget, such as Phase 1's for Phase 2). A row with NONE (a won job's
     copied draft drops its number) is compared with those and with numbered estimates too, except
     those whose number is another job's on the calendar (`taken`). score() is difflib's ratio on
     the cleaned names, the better of as written and with the words sorted. The best estimate:
       * STRONG (score >= STRONG_SCORE, no other within TIE_MARGIN of it, and same_words: the same
         number words, and every word with a close twin, so "North Elementary" never links "South
         Elementary" nor "Bldg 1" "Bldg 2", and other_work_type: the estimate's name names no
         Work type that is not the job's, so "Example Grill Polish" never links the Epoxy job
         "Example Grill Epoxy"): linked, how "name"; the page says "Matched by name" with Change.
         When that estimate carries a Job number, every estimate with the number is added up, as
         in rule 2;
       * UNSURE (score >= SUGGEST_SCORE, or a strong one with another as close or other words):
         a SUGGESTION only, with no Budgeted hours, until an admin says Yes or picks another. Of
         estimates scoring the same, the most recently updated is suggested;
       * below SUGGEST_SCORE: no estimate found.
  5. BY NAME IN DROPBOX (#879), when nothing above was found (rule 2 none by the Job number, rule 3
     no folder giving a figure, rule 4 none by name): the job's project folder in Kyle's Estimating
     tree, by rule 4's name rules against the folders' names (a date prefix and a "(Polish)" tag
     aside; backend/pva_dropbox.py lists them and reads the workbook). As rule 4 ranks only
     estimates with man-hours, a folder known to give no figure for the job's Work type (its
     workbooks skipped, or none in it) is passed over for the next closest, and one below
     STRONG_SCORE whose name shares no word of its own with the job's (shares_own_word: never only
     "Senior" or "Suites") is never suggested; of the folders scoring SUGGEST_SCORE or more, only
     the MAX_FOLDERS_LOOKED closest are looked into, and none below it. A STRONG folder is linked,
     how "name", with the man-hours of the newest estimate workbook in it that has them on the job's
     Work type's sheet, its file name carried with them ("file") and, when a newer workbook was
     skipped, why (`skipped`); an UNSURE one is a suggestion, once its workbook has been read with a
     figure. As rule 4 keeps a numbered job off another job's estimate, one folder is never two
     jobs' budget (FolderClaims): a folder another job's confirmed link holds is passed over, and
     one the name rule finds strong for two jobs (Phase 1 and Phase 2 clean to one name) is only a
     suggestion for each. When no folder gives a figure, a strong one says why: STATE_NONE with
     REASON_NO_MAN_HOURS (REASON_NO_ESTIMATE when it holds no estimate workbook, or the job has no
     Work type) and `skipped`, the plain sentence. An admin's Yes, or pick, keeps the FOLDER
     (pva_dropbox.estimate_id), so a newer workbook in it is read when it comes, and it wins as rule
     1 says: until Dropbox has answered for it (after a restart, while Dropbox is down, while part
     of the Estimating tree cannot be listed, or with Dropbox not set up or not to be had at all)
     the job has no estimate found, confirmed, and never another match. A folder gone from a tree
     listed whole is passed over, as a deleted estimate is, and the page says so
     (FOLDER_GONE_SENTENCE). Anything else Dropbox has not answered yet (it is read in the
     background, never while the page waits) is no estimate found for now, and a Dropbox failure is
     never worse than that. A job's name is scored against the folders once per tree read
     (_folders_ranked).
  6. Nothing found: STATE_NONE, REASON_NO_ESTIMATE, Budgeted hours no figure (never 0).
  WHILE DROPBOX IS READ (#903): a rule that needs a Dropbox folder not read yet answers "none" with
  "looking" (the page says "Reading budget from Dropbox"), and rule 4's name match waits for rule
  3's folder, so a budget never changes from one estimate to another as Dropbox is read.
  A TIE (#880): when rule 4 or 5 leaves a suggestion with another candidate within TIE_MARGIN of
  it, the budget also carries "tie": the best and every one within TIE_MARGIN of it, at most
  TIE_MAX, best first (each as the suggestion is, with the Central day it was last updated). Rule 5
  offers only folders whose workbook was read with a figure. backend/pva_claude.py takes it off on
  every response and, after a refresh, asks Claude which one, in the background; Claude's pick,
  with its reason, becomes the suggestion, still a suggestion an admin confirms. Nothing here
  changes for it.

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

import collections
import datetime as _dt
import difflib
import json
import logging
import math
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

import project_calendar as pc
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
# A tie offers Claude (#880) at most this many candidates.
TIE_MAX = 3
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
# The calendar's habits (#903): "1 Phase", "2nd Phase", "1 Mob" (the number BEFORE the word, which
# _PHASE would leave behind), and the Work type's own word ("Polish"), which names no job.
_ORDINAL_PHASE = re.compile(r"\b\d+(?:st|nd|rd|th)?\s*(?:phase|mob)\b", re.IGNORECASE)
_WORK_TYPE_WORDS = re.compile(r"\b(?:epoxy|polish|polished|gyp|sealer)\b", re.IGNORECASE)
_APOSTROPHE = re.compile(r"['’]")
_NOT_WORD = re.compile(r"[^0-9a-z]+")
_DIGIT = re.compile(r"\d")
# Two words are twins (one a spelling slip of the other) at this difflib ratio or above: "Clinik"
# for "Clinic" (0.83), never "West" for "East" (0.75).
WORD_TWIN = 0.8


def clean_name(text: Any) -> str:
    """A project name as compared: lower case, "Phase N" (and "Ph N", "1st Phase", "1 Mob"),
    "Punch", "LLC" and the Work types' words ("Polish") removed, apostrophes dropped, every other
    mark ("$", "!", commas, dashes, brackets) a space, spaces collapsed."""
    s = str(text or "").lower()
    s = _ORDINAL_PHASE.sub(" ", s)
    s = _WORK_TYPE_WORDS.sub(" ", s)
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
    return _score_words(x, _sorted_words(x), y, _sorted_words(y))


def _sorted_words(cleaned: str) -> str:
    return " ".join(sorted(cleaned.split()))


def _score_words(x: str, sx: str, y: str, sy: str, floor: float = 0.0) -> float:
    """score() of two names already cleaned (x, y), with their words sorted (sx, sy). With a
    `floor`, a pair that cannot reach it (difflib's quick upper bounds say so) is 0, without the
    full comparison."""
    if not x or not y:
        return 0.0
    if x == y or sx == sy:
        return 1.0
    as_written = difflib.SequenceMatcher(None, x, y)
    words_sorted = difflib.SequenceMatcher(None, sx, sy)
    if floor > 0 and (max(as_written.real_quick_ratio(), words_sorted.real_quick_ratio()) < floor
                      or max(as_written.quick_ratio(), words_sorted.quick_ratio()) < floor):
        return 0.0
    return round(max(as_written.ratio(), words_sorted.ratio()), 4)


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


# Words too common in project names to say two names are one job by themselves: "Example Senior
# Villas" is not "Greendale Senior Village", nor "Home 2 Suites" "Homewood Suites" (#903).
_COMMON_WORDS = frozenset("""
    the of and at on in for an new old bldg building center centre church school schools elementary
    middle high hs ms es senior suites suite hotel inn apartments apartment apts villas village
    plaza tower office offices restroom restrooms kitchen remodel reno renovation addition tenant
    buildout finish ti city county community north south east west upper lower floor floors shop
    store repairs repair facility room rooms
""".split())


def shares_own_word(a: Any, b: Any) -> bool:
    """Whether two names, cleaned, share a word of their own: not a common one (_COMMON_WORDS), and
    at least three letters long or holding a digit ("Q39", "B2"; never a lone "2")."""
    x, y = set(clean_name(a).split()), set(clean_name(b).split())
    return any(w not in _COMMON_WORDS and (len(w) >= 3 or (len(w) == 2 and _DIGIT.search(w)))
               for w in x & y)


_WORK_TYPE_OF_WORD = {"epoxy": "Epoxy", "polish": "Polish", "polished": "Polish", "gyp": "Gyp",
                      "sealer": "Seal"}


def _work_types_named(text: Any) -> Set[str]:
    return {_WORK_TYPE_OF_WORD[w.lower()] for w in _WORK_TYPE_WORDS.findall(str(text or ""))}


def other_work_type(row: Dict[str, Any], name: Any) -> bool:
    """Whether an estimate's or folder's `name` names a Work type (#903) and the job, by its own
    name and its Work type, is of others only: clean_name drops those words, so "Example Grill
    Polish" cleans to the Epoxy job "Example Grill Epoxy", another job of that name. Such a match is
    never strong, a suggestion at most."""
    theirs = _work_types_named(name)
    if not theirs:
        return False
    mine = _work_types_named(row.get("name"))
    own = pva_dropbox.work_type_key(row.get("work_type"))
    if own:
        mine.add(own)
    return bool(mine) and not mine & theirs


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
        # An estimate workbook in Dropbox (#879): where it came from, its file name, and the sheet
        # its man-hours were read on (the Projected total hours cell's source label names it).
        out.update(source="dropbox", file=str(e.get("file") or ""),
                   sheet=str(e.get("sheet") or ""))

    return out


def _result(key: str, state: str, how: Optional[str] = None,
            found: Iterable[Dict[str, Any]] = (), suggestion: Optional[Dict[str, Any]] = None,
            reason: Optional[str] = None, skipped: Optional[str] = None,
            tie: Optional[List[Dict[str, Any]]] = None, looking: bool = False) -> Dict[str, Any]:
    picked = [_public(e) for e in found]
    hours = [e["man_hours"] for e in picked if e["man_hours"] is not None]
    out = {"state": state, "how": how,
           "budgeted_hours": round(sum(hours), 2) if state == STATE_FOUND else None,
           "estimates": picked, "suggestion": suggestion, "reason": reason, "key": key}
    if skipped:
        out["skipped"] = skipped
    if tie:
        out["tie"] = tie
    if looking:
        # Dropbox is still being read for this job (#903): the page says "Reading budget from
        # Dropbox", never "No estimate found".
        out["looking"] = True
    return out


class _Looking:
    """What a Dropbox rule answers while the folders it needs are still being read."""


LOOKING = _Looking()


def _looking(key: str, how: Optional[str] = None) -> Dict[str, Any]:
    return _result(key, STATE_NONE, how, reason=REASON_NO_ESTIMATE, looking=True)


def _tie(close: List[Tuple[Dict[str, Any], float]]) -> Optional[List[Dict[str, Any]]]:
    """A tie (#880) from (estimate, score) pairs, best first: the best and every one within
    TIE_MARGIN of it, at most TIE_MAX, as the suggestion is with the Central day each was last
    updated; None unless that is two or more."""
    if not close:
        return None
    best = close[0][1]
    near = [(e, s) for e, s in close[:TIE_MAX] if s > best - TIE_MARGIN and s >= SUGGEST_SCORE]
    if len(near) < 2:
        return None
    return [dict(_public(e), score=s, updated=_updated_day(e.get("updated_at"))) for e, s in near]


def _updated_day(value: Any) -> str:
    """When an estimate was last updated, as its day in Central ("" when it is none): the tool's
    are saved in UTC, so a bid saved at 9 PM Central is still that day; a Dropbox time is already
    Central, as project_calendar reads a time with no zone."""
    return pc.central_day(value)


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
         dropbox: Optional["pva_dropbox.View"] = None,
         claims: Optional["FolderClaims"] = None) -> Dict[str, Any]:
    """The row's budget: {"state", "how", "budgeted_hours", "estimates" (the ones added up),
    "suggestion" (an unsure match, with its score), "reason" (why none), "key" (its link key),
    and "skipped" (why a Dropbox workbook gave no figure) when there is one}. `taken` are the Job
    numbers on the calendar: a row with no Job number is never matched by name to an estimate
    carrying one of them (that is the other job's budget). `dropbox` is what is known of Dropbox
    (pva_dropbox.view()), None when it is not set up; `claims` the Dropbox folders other jobs hold
    (by default those of the confirmed links)."""
    return _find(row, estimates, links, taken, dropbox, claims).budget


class _Found(NamedTuple):
    """find()'s budget, whether it turned to Dropbox (so it may change as Dropbox is read), and
    whether Dropbox's folders are to be matched by name for it (nothing in the tool by name)."""
    budget: Dict[str, Any]
    from_dropbox: bool
    by_name_in_dropbox: bool = False


def _find(row: Dict[str, Any], estimates: List[Dict[str, Any]], links: Dict[str, Any],
          taken: Iterable[Any], dropbox: Optional["pva_dropbox.View"],
          claims: Optional["FolderClaims"]) -> _Found:
    key = link_key(row)
    folder_ids = _dropbox_ids(links.get(key) if isinstance(links, dict) else None)
    confirmed = _find_confirmed(row, key, estimates, links, dropbox)
    if confirmed is not None:
        return _Found(confirmed, bool(folder_ids))
    found = _find_unconfirmed(row, key, estimates, links, taken, dropbox, claims)
    if folder_ids:
        # _find_confirmed passed the link over: its folders are gone from Estimating. Said, on a
        # copy of the budget the rules below gave (they build it in a dozen places).
        b = found.budget
        gone = " ".join(s for s in (pva_dropbox.FOLDER_GONE_SENTENCE, b.get("skipped")) if s)
        return found._replace(budget=dict(b, skipped=gone))
    return found


def _find_unconfirmed(row: Dict[str, Any], key: str, estimates: List[Dict[str, Any]],
                      links: Dict[str, Any], taken: Iterable[Any],
                      dropbox: Optional["pva_dropbox.View"],
                      claims: Optional["FolderClaims"]) -> _Found:
    """Rules 2 to 6: the tool's estimates by Job number, the job's folder in Projects by Job number,
    the tool's estimates by name, Estimating's folders by name, else nothing found."""
    by_number = _find_by_number_in_tool(row, key, estimates)
    if by_number is not None:
        return _Found(by_number, False)
    by_name = _find_by_name_in_tool(row, key, estimates, taken)
    if dropbox is None:
        return _Found(by_name, False)
    claims = claims if claims is not None else FolderClaims(links)
    won = _find_by_number_in_dropbox(row, key, dropbox, claims)
    asked = won is not None or bool(job_key(row.get("job_number")))
    name_left = by_name["state"] == STATE_NONE
    if won is LOOKING:
        return _Found(_looking(key), True, name_left)
    if won is not None and won["state"] == STATE_FOUND:
        return _Found(won, True, False)
    if not name_left:
        return _Found(by_name, asked, False)
    # The job's own folder found by its number (no figure in it): a folder in Estimating close by
    # letters only is another job's, so only a strong name match counts.
    in_dropbox = _find_in_dropbox(row, key, dropbox, claims, strong_only=won is not None)
    if in_dropbox is LOOKING:
        return _Found(_looking(key), True, True)
    if in_dropbox is not None and in_dropbox["state"] != STATE_NONE:
        return _Found(in_dropbox, True, True)
    # Nothing found: why the job's own folder (by its number) gave no figure, else why a folder
    # strong by name gave none, else no estimate found.
    return _Found(won or in_dropbox or by_name, True, True)


def _dropbox_ids(link: Any) -> List[str]:
    """The Dropbox folders (as estimate ids, pva_dropbox.estimate_id) a confirmed link names."""
    ids = link.get("draft_ids") if isinstance(link, dict) else None
    return [i for i in ids if pva_dropbox.is_folder_id(i)] if isinstance(ids, list) else []


def _find_confirmed(row: Dict[str, Any], key: str, estimates: List[Dict[str, Any]],
                    links: Dict[str, Any],
                    dropbox: Optional["pva_dropbox.View"]) -> Optional[Dict[str, Any]]:
    """Rule 1: the budget an admin's confirmed link gives, or None (no link, or everything it names
    is gone). A Dropbox folder Dropbox has not answered for yet (not read, or not in a tree with a
    part not listed), or with Dropbox not to be had at all (`dropbox` None), keeps the link: no
    estimate found, confirmed, never another match."""
    link = links.get(key) if isinstance(links, dict) else None
    ids = link.get("draft_ids") if isinstance(link, dict) else None
    if not isinstance(ids, list):
        return None
    by_id = {e["id"]: e for e in estimates}
    picked = [by_id[i] for i in ids if i in by_id]
    no_figure: List["pva_dropbox.Look"] = []
    skipped: Optional[str] = None
    folder_ids = _dropbox_ids(link)
    waiting = bool(folder_ids) and dropbox is None
    looking = False  # waiting for a read under way (not for Dropbox to come back)
    if folder_ids and dropbox is not None:
        dropbox.note_tree_used()
    for folder_id in folder_ids if dropbox is not None else ():
        folder = dropbox.folder(folder_id)
        if folder is None:
            waiting = waiting or not dropbox.folder_gone(folder_id)
            looking = looking or dropbox.reading_tree
            continue
        answer = dropbox.look(folder, row.get("work_type"))
        if answer.found:
            picked.append(answer.estimate)
            skipped = skipped or answer.skipped
        elif answer.unknown:
            waiting = looking = True
        else:
            no_figure.append(answer)
    if picked:
        if any(man_hours(e.get("man_hours")) for e in picked):
            return _result(key, STATE_FOUND, HOW_CONFIRMED, picked, skipped=skipped)
        return _result(key, STATE_NONE, HOW_CONFIRMED, picked, reason=REASON_NO_MAN_HOURS)
    if no_figure:
        return _dropbox_none(key, no_figure[0], HOW_CONFIRMED)
    if waiting:
        return _result(key, STATE_NONE, HOW_CONFIRMED, reason=REASON_NO_ESTIMATE, looking=looking)
    return None


def _dropbox_none(key: str, answer: "pva_dropbox.Look",
                  how: Optional[str] = None) -> Dict[str, Any]:
    """A Dropbox folder that gave no figure: its workbooks were skipped (no man-hours), it holds
    no estimate workbook, or the job's Work type is not known (no estimate found)."""
    if answer.workbooks_skipped:
        return _result(key, STATE_NONE, how, [answer.estimate], reason=REASON_NO_MAN_HOURS,
                       skipped=answer.skipped)
    return _result(key, STATE_NONE, how, reason=REASON_NO_ESTIMATE, skipped=answer.skipped)


class FolderClaims:
    """Which jobs hold which Dropbox folder, so one folder is never two jobs' budget (rule 5):
    `confirmed` by an admin's Yes or pick (the confirmed links), `matched` by the name rule.
    Each maps a folder's Dropbox id to the link keys of the jobs holding it."""

    def __init__(self, links: Any = None):
        self.confirmed: Dict[str, Set[str]] = {}
        self.matched: Dict[str, Set[str]] = {}
        for key, link in (links.items() if isinstance(links, dict) else ()):
            for estimate_id in _dropbox_ids(link):
                self.confirmed.setdefault(pva_dropbox.folder_id_of(estimate_id), set()).add(key)

    def match(self, result: Dict[str, Any]) -> None:
        """Note the folder a budget found by name is from."""
        if result.get("state") == STATE_FOUND and result.get("how") == HOW_NAME:
            for folder_id in _folders_in(result):
                self.matched.setdefault(folder_id, set()).add(result["key"])

    def confirmed_elsewhere(self, folder_id: str, key: str) -> bool:
        return bool(self.confirmed.get(folder_id, set()) - {key})

    def matched_elsewhere(self, folder_id: str, key: str) -> bool:
        return bool(self.matched.get(folder_id, set()) - {key})


def _folders_in(result: Dict[str, Any]) -> List[str]:
    """The Dropbox folders (their Dropbox ids) a budget's estimates come from."""
    ids = (pva_dropbox.folder_id_of(e.get("id")) for e in result.get("estimates") or [])
    return [i for i in ids if i is not None]


# A job's name is scored against the Dropbox folders once per tree read (pva_dropbox.View.version):
# the tree changes every TREE_TTL_S at most and the names on the calendar hardly ever, so a GET, and
# the background read's re-run of the rules, cost a lookup. Kept: the folders' cleaned labels, and
# per name only the folders at RANK_FLOOR or above, at most RANKS_KEPT names.
RANKS_KEPT = 500
# Below this a folder can never be linked nor suggested (a folder close enough to tie a strong one
# scores above STRONG_SCORE less TIE_MARGIN), so the rules never look into it, and it is not scored
# in full.
RANK_FLOOR = SUGGEST_SCORE
# Of the folders at RANK_FLOOR or above, the rules look into this many for a job, closest first
# (each look may download a workbook or two): after a restart the 1 vCPU box never queues every
# folder a common name scores against.
MAX_FOLDERS_LOOKED = 3
_RANK_LOCK = threading.Lock()
_RANKS: Dict[str, Any] = {"version": None, "folders": None, "by_name": collections.OrderedDict()}


def _cleaned_folders(dropbox: "pva_dropbox.View") -> List[Tuple[Dict[str, Any], str, str]]:
    """The project folders as estimates are scored (their label is their name, their date prefix
    their last update), each with its cleaned label and that label's words sorted. Kept per tree."""
    with _RANK_LOCK:
        if _RANKS["version"] == dropbox.version and _RANKS["folders"] is not None:
            return _RANKS["folders"]
    out = []
    for f in dropbox.project_folders():
        y = clean_name(f["label"])
        out.append((dict(f, name=f["label"], updated_at=f["date"]), y, _sorted_words(y)))
    with _RANK_LOCK:
        if _RANKS["version"] != dropbox.version:
            _RANKS.update(version=dropbox.version, by_name=collections.OrderedDict())
        _RANKS["folders"] = out
    return out


def _scored(name: Any, folders: List[Tuple[Dict[str, Any], str, str]],
            floor: float = 0.0) -> List[Dict[str, Any]]:
    """`folders` scored against `name`, best first, of equal scores the latest; with a `floor`,
    only those at it or above."""
    x = clean_name(name)
    sx = _sorted_words(x)
    out = []
    for f, y, sy in folders:
        s = _score_words(x, sx, y, sy, floor)
        if s >= floor:
            out.append(dict(f, _score=s))
    out.sort(key=lambda e: str(e.get("updated_at") or ""), reverse=True)
    out.sort(key=lambda e: e["_score"], reverse=True)
    return out


def _folders_ranked(name: Any, dropbox: "pva_dropbox.View") -> List[Dict[str, Any]]:
    """The project folders that may be the job's (at RANK_FLOOR or above), best first."""
    dropbox.note_tree_used()
    if not dropbox.project_folders():
        return []
    x = clean_name(name)
    with _RANK_LOCK:
        if _RANKS["version"] == dropbox.version and x in _RANKS["by_name"]:
            _RANKS["by_name"].move_to_end(x)
            return _RANKS["by_name"][x]
    ranked = _scored(name, _cleaned_folders(dropbox), RANK_FLOOR)
    with _RANK_LOCK:
        if _RANKS["version"] == dropbox.version:
            _RANKS["by_name"][x] = ranked
            while len(_RANKS["by_name"]) > RANKS_KEPT:
                _RANKS["by_name"].popitem(last=False)
    return ranked


def _find_by_number_in_dropbox(row: Dict[str, Any], key: str, dropbox: "pva_dropbox.View",
                               claims: FolderClaims) -> Any:
    """Rule 3 (#903): the won job's folder in Projects, named with its Job number (the "G" kept),
    then its workbook. A budget (found, how "job_number"; or none, saying why it gave no figure),
    LOOKING while Dropbox is being read for it, or None (no Job number, or no such folder)."""
    number = job_key(row.get("job_number"))
    if not number:
        return None
    folders = [f for f in dropbox.job_folders(number)
               if not claims.confirmed_elsewhere(f["id"], key)]
    if not folders:
        return LOOKING if dropbox.reading_tree else None
    no_figure: Optional["pva_dropbox.Look"] = None
    waiting = False
    for f in folders:
        answer = dropbox.look(f, row.get("work_type"))
        if answer.found:
            return _result(key, STATE_FOUND, HOW_JOB_NUMBER, [answer.estimate],
                           skipped=answer.skipped)
        waiting = waiting or answer.unknown
        if answer.gives_no_figure:
            no_figure = no_figure or answer
    if waiting or no_figure is None:
        return LOOKING
    return _dropbox_none(key, no_figure)


def _find_in_dropbox(row: Dict[str, Any], key: str, dropbox: "pva_dropbox.View",
                     claims: FolderClaims, strong_only: bool = False) -> Any:
    """Rule 5: the job's folder in Estimating by name, then its workbook. None when there is none,
    LOOKING while Dropbox has not answered yet. Of the folders at RANK_FLOOR or above, only the
    MAX_FOLDERS_LOOKED closest are looked into, and one below STRONG_SCORE only when the names
    share a word of their own (shares_own_word), and never when `strong_only` (the job's own
    folder was found by its Job number)."""
    name = row.get("name")
    may_give: List[Tuple[Dict[str, Any], "pva_dropbox.Look"]] = []  # a figure, or not read yet
    closest_without: Optional[Tuple[Dict[str, Any], "pva_dropbox.Look"]] = None
    looked = 0
    ranked = _folders_ranked(name, dropbox)
    if dropbox.reading_tree:
        return LOOKING
    for f in ranked:
        if claims.confirmed_elsewhere(f["id"], key):
            continue
        if f["_score"] < STRONG_SCORE and (strong_only or not shares_own_word(name, f["label"])):
            continue  # close by letters only: another job's folder (#903)
        if looked == MAX_FOLDERS_LOOKED:
            break
        looked += 1
        answer = dropbox.look(dropbox.by_id[f["id"]], row.get("work_type"))
        if answer.gives_no_figure:
            closest_without = closest_without or (f, answer)
            continue
        may_give.append((f, answer))
        if len(may_give) == 2:
            break
    if not may_give:
        # No folder gives a figure: one strong by name says why.
        if (closest_without is not None and closest_without[0]["_score"] >= STRONG_SCORE
                and same_words(name, closest_without[0]["label"])
                and not other_work_type(row, closest_without[0]["label"])):
            return _dropbox_none(key, closest_without[1])
        return None
    best, answer = may_give[0]
    if not answer.found:
        return LOOKING  # not read yet
    close = len(may_give) > 1 and may_give[1][0]["_score"] > best["_score"] - TIE_MARGIN
    if (best["_score"] >= STRONG_SCORE and not close and same_words(name, best["label"])
            and not other_work_type(row, best["label"])
            and not claims.matched_elsewhere(best["id"], key)):
        return _result(key, STATE_FOUND, HOW_NAME, [answer.estimate], skipped=answer.skipped)
    # A tie (#880) offers only folders read with a figure.
    tie = _tie([(a.estimate, f["_score"]) for f, a in may_give if a.found]) if close else None
    return _result(key, STATE_SUGGESTED, skipped=answer.skipped,
                   suggestion=dict(_public(answer.estimate), score=best["_score"]), tie=tie)


def _find_by_number_in_tool(row: Dict[str, Any], key: str,
                            estimates: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Rule 2: the estimates in the tool carrying the job's Job number, or None (none does)."""
    number = job_key(row.get("job_number"))
    if number:
        same = [e for e in estimates if job_key(e.get("job_number")) == number]
        if same:
            with_hours = [e for e in same if man_hours(e.get("man_hours"))]
            if with_hours:
                return _result(key, STATE_FOUND, HOW_JOB_NUMBER, with_hours)
            return _result(key, STATE_NONE, reason=REASON_NO_MAN_HOURS)
    return None


def _find_by_name_in_tool(row: Dict[str, Any], key: str, estimates: List[Dict[str, Any]],
                          taken: Iterable[Any]) -> Dict[str, Any]:
    """Rule 4: the estimates in the tool by name (none carries the job's Job number)."""
    number = job_key(row.get("job_number"))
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
            and same_words(row.get("name"), best.get("name"))
            and not other_work_type(row, best.get("name"))):
        # A numbered estimate found by name brings every proposal with its number (rule 2's sum).
        theirs = job_key(best.get("job_number"))
        found = ([e for e in estimates if job_key(e.get("job_number")) == theirs
                  and man_hours(e.get("man_hours"))] if theirs else [best])
        return _result(key, STATE_FOUND, HOW_NAME, found)
    tie = _tie([(e, e["_score"]) for e in ranked]) if close else None
    return _result(key, STATE_SUGGESTED, suggestion=dict(_public(best), score=best["_score"]),
                   tie=tie)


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
    """Forget what is held in memory (the links, the kept estimates and the kept Dropbox folder
    scores), as a restart does. The file stays."""
    with _LOCK:
        _MEMO["loaded"], _MEMO["links"] = False, {}
    _forget_estimates()
    with _RANK_LOCK:
        _RANKS.update(version=None, folders=None, by_name=collections.OrderedDict())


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
    if pva_dropbox.is_folder_id(draft_id):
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


class Picked(NamedTuple):
    """The picker's answer: `estimates`, closest first, and `pending`, whether Dropbox reads this
    search asked for are under way (the tree, or a folder it lists, not read yet), so the page asks
    again shortly and shows the folder once it is read (js/plan-vs-actual.js loadPick)."""
    estimates: List[Dict[str, Any]]
    pending: bool


def picker(name: Any, q: Any = "", work_type: Any = "") -> Picked:
    """The picker's list (candidates) from the estimates in the tool and, for a job of a known
    `work_type`, the Dropbox workbooks already read (dropbox_candidates), closest first. Raises
    BudgetError 503 when the estimates in the tool cannot be read."""
    try:
        estimates = read_estimates()
    except Exception as exc:  # noqa: BLE001
        log.warning("pva budget: estimates not read for the picker (%s)", type(exc).__name__)
        raise BudgetError(503, NOT_READ_MESSAGE)
    name, q, work_type = str(name or "")[:200], str(q or "")[:200], str(work_type or "")[:40]
    out = candidates(name, estimates, q)
    pending = False
    v = _dropbox_view()
    if v is not None and pva_dropbox.work_type_key(work_type):
        waiting = False
        try:
            offered, waiting = dropbox_candidates(name, v, q, work_type)
            out += offered
        except Exception as exc:  # noqa: BLE001 - the tool's estimates still show
            log.warning("pva budget: Dropbox not offered in the picker (%s)", type(exc).__name__)
        # Pending only when what is missing is being read: never while Dropbox is down.
        pending = _schedule(v) and waiting
        out.sort(key=lambda e: e["score"], reverse=True)
    return Picked(out[:PICKER_LIMIT], pending)


def dropbox_candidates(name: Any, dropbox: "pva_dropbox.View", q: Any = "",
                       work_type: Any = "") -> Tuple[List[Dict[str, Any]], bool]:
    """The PICKER_DROPBOX Dropbox folders closest to `name`, as the picker lists estimates, each
    with its newest workbook's file name and man-hours for `work_type`; a folder not read yet is
    asked for and left out until it is. With no search, only folders close enough to be suggested
    (SUGGEST_SCORE) are looked into, as the rules do, so opening the picker never downloads a
    workbook of a folder that cannot be the job's; with a search `q`, those whose name contains
    it, however far: the admin named them. Also says whether anything was left out for not being
    read yet (the tree itself, or one of those folders)."""
    words = str(q or "").strip().lower()
    if words:
        dropbox.note_tree_used()
        folders = [f for f in _cleaned_folders(dropbox) if words in f[0]["label"].lower()]
        closest = _scored(name, folders)
    else:
        closest = _folders_ranked(name, dropbox)
    out = []
    waiting = dropbox.folders is None
    for f in closest[:PICKER_DROPBOX]:
        answer = dropbox.look(dropbox.by_id[f["id"]], work_type)
        if answer.found:
            out.append(dict(_public(answer.estimate), score=f["_score"]))
        waiting = waiting or answer.unknown
    return out, waiting


def _schedule(v: "pva_dropbox.View", rematch: Any = None) -> bool:
    """Hand what `v` still wants to Dropbox's background read; True when a read it asked for is
    under way. Never raises."""
    try:
        return pva_dropbox.schedule(v, rematch)
    except Exception as exc:  # noqa: BLE001 - the answer already stands without it
        log.warning("pva budget: the Dropbox read not started (%s)", type(exc).__name__)
        return False


def _dropbox_view() -> Optional["pva_dropbox.View"]:
    """What is known of Dropbox, or None (not set up, or not to be had). Never calls Dropbox."""
    try:
        return pva_dropbox.view()
    except Exception as exc:  # noqa: BLE001 - the estimates in the tool still count
        log.warning("pva budget: Dropbox not consulted (%s)", type(exc).__name__)
        return None


# ─── setting the budget on every row ──────────────────────────────────────────
def apply(rows: List[Dict[str, Any]], numbers: Iterable[Any] = (),
          extra: Iterable[Dict[str, Any]] = ()) -> None:
    """Set row["budget"] on every row. One read of the estimates for the whole list (kept for
    ESTIMATES_TTL_S); when it fails, every row's budget is "not read". `numbers` are the Job numbers
    of every job on the calendar read; with the rows' own (and their Punches') they are `taken`,
    for find(). Never raises.

    `extra` (#951): the Foremen figures' finished jobs that Plan vs Actual does not list. Their
    budgets are set AFTER the rows', by the same rules, so the rows' own budgets never change for
    them: a Dropbox folder a row's name match holds is only a suggestion for an extra job. What
    Dropbox still has to read for either is asked for in one go. Nothing here asks Claude
    (pva_claude.apply_ties is given the rows alone)."""
    rows, extra = list(rows), list(extra)
    if not rows and not extra:
        return
    try:
        estimates = _estimates_for_list()
    except Exception as exc:  # noqa: BLE001 - the list must still show
        log.warning("pva budget: estimates not read (%s)", type(exc).__name__)
        for r in rows + extra:
            r["budget"] = not_read(r)
        return
    links = load_links()
    taken = {job_key(n) for n in numbers}
    for r in rows:
        taken.add(job_key(r.get("job_number")))
        for p in r.get("punches") or []:
            if isinstance(p, dict):
                taken.add(job_key(p.get("job_number")))
    taken.discard("")
    dropbox = _dropbox_view()
    claims = FolderClaims(links)
    jobs: List[Dict[str, Any]] = []
    # The rows first, then the extra jobs against the folders the rows already hold.
    for group in (rows, extra):
        to_dropbox: List[Dict[str, Any]] = []  # the rows whose budget turned to Dropbox
        for r in group:
            found = _find_or_not_read(r, estimates, links, taken, dropbox, claims)
            r["budget"] = found.budget
            if found.from_dropbox:
                to_dropbox.append(r)
                jobs.append(dict({k: r.get(k) for k in ("key", "name", "job_number", "work_type")},
                                 by_name_in_dropbox=found.by_name_in_dropbox))
        if dropbox is not None:
            _one_folder_one_job(to_dropbox, estimates, links, taken, dropbox, claims)
    if dropbox is None:
        return
    # What Dropbox has not answered is read in the background; after each read, the rules run again
    # on these jobs there (dropbox_wants), so the next GET has what they need.
    _schedule(dropbox, lambda v: dropbox_wants(jobs, links, v))


def _one_folder_one_job(rows: List[Dict[str, Any]], estimates: List[Dict[str, Any]],
                        links: Dict[str, Any], taken: Iterable[Any],
                        dropbox: "pva_dropbox.View", claims: FolderClaims) -> None:
    """Rule 5's one folder, one job: a folder the name rule linked for more than one job is, for
    each of them, only a suggestion (the rules run again with the claims known)."""
    for r in rows:
        claims.match(r["budget"])
    for r in rows:
        b = r["budget"]
        if b.get("how") == HOW_NAME and any(claims.matched_elsewhere(f, b["key"])
                                            for f in _folders_in(b)):
            r["budget"] = _find_or_not_read(r, estimates, links, taken, dropbox, claims).budget


def _find_or_not_read(row: Dict[str, Any], estimates: List[Dict[str, Any]],
                      links: Dict[str, Any], taken: Iterable[Any],
                      dropbox: Optional["pva_dropbox.View"], claims: FolderClaims) -> _Found:
    """_find, or "not read" when it fails: one odd row never costs the others theirs."""
    try:
        return _find(row, estimates, links, taken, dropbox, claims)
    except Exception as exc:  # noqa: BLE001
        log.warning("pva budget: a row's budget not worked out (%s)", type(exc).__name__)
        return _Found(not_read(row), False)


def dropbox_wants(jobs: List[Dict[str, Any]], links: Dict[str, Any],
                  dropbox: "pva_dropbox.View") -> Set["pva_dropbox.Want"]:
    """What rules 3 and 5 (and a confirmed Dropbox folder) ask Dropbox for, for these jobs (those
    whose budget turned to Dropbox), on what is known now: the background read's next reads."""
    claims = FolderClaims(links)
    for row in jobs:
        key = link_key(row)
        if _find_confirmed(row, key, [], links, dropbox) is not None:
            continue
        won = _find_by_number_in_dropbox(row, key, dropbox, claims)
        if won is LOOKING or (won is not None and won["state"] == STATE_FOUND):
            continue  # the job's own folder first: the name rule waits for it
        if row.get("by_name_in_dropbox", True):
            _find_in_dropbox(row, key, dropbox, claims, strong_only=won is not None)
    return dropbox.wanted


def settle(rows: List[Dict[str, Any]], numbers: Iterable[Any] = (),
           timeout: float = 120.0) -> bool:
    """For the daily run (#903): set every row's budget (apply), then wait, at most `timeout`
    seconds, for the Dropbox reads that asked for, so the snapshot kept after it holds what Dropbox
    gives rather than "No estimate found". Never for a page: a GET never waits for Dropbox. True
    when Dropbox has nothing left to read.

    The rows alone: the Foremen figures' extra jobs (#951, apply's `extra`) are asked of Dropbox
    after the wait, by the response built after it, so a year of finished jobs never stands in
    the way of Plan vs Actual's own reads within the wait (DROPBOX_WAIT_S was sized for the rows)."""
    apply(rows, numbers)
    return pva_dropbox.wait_idle(timeout)
