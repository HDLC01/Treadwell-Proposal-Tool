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
     estimates that carry NO Job number (one carrying another number is another job's budget, such
     as Phase 1's for Phase 2) and have man-hours, compared after cleaning (clean_name: "$", "!",
     "Phase 2", "Punch", "LLC", punctuation, case and spacing). score() is difflib's ratio on the
     cleaned names, the better of as written and with the words sorted. The best estimate:
       * STRONG (score >= STRONG_SCORE, and no other within TIE_MARGIN of it): linked, how "name";
         the page says "matched by name" with Change;
       * UNSURE (score >= SUGGEST_SCORE, or a strong one with another as close): a SUGGESTION only,
         with no Budgeted hours, until an admin says Yes or picks another. Of estimates scoring
         the same, the most recently updated is suggested;
       * below SUGGEST_SCORE: no estimate found.
  4. Nothing found: STATE_NONE, REASON_NO_ESTIMATE, Budgeted hours no figure (never 0).
  The Dropbox estimate workbook (#879) and Claude's tie-break (#880) come later.

THE CONFIRMED LINKS are kept on the data volume (LINKS_FILE, through atomic_json.write_json, as
raken_actuals keeps its read), so a restart and every refresh keep them: {"version": 1, "links":
{link key: {"draft_ids": [...], "by": the admin's email, "at": when, in Central}}}. Admin data the
size of a few hundred lines, written by one admin action at a time; the drafts table is the store
for estimates, not for Project Analytics' own settings.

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
PAGE_ROWS = 1000
MAX_PAGES = 20
KEY_MAX = 300

NOT_FOUND_MESSAGE = "That estimate was not found. Reload the page and pick again."
NOT_SAVED_MESSAGE = "The estimate could not be saved just now. Try again in a minute."
NOT_READ_MESSAGE = "The estimates could not be read just now. Try again in a minute."


# ─── the rules ────────────────────────────────────────────────────────────────
_PHASE = re.compile(r"\bphase\b\s*(?:\d+|[ivx]+\b|one|two|three|four|five)?", re.IGNORECASE)
_DROP_WORDS = re.compile(r"\b(?:punch|llc)\b", re.IGNORECASE)
_APOSTROPHE = re.compile(r"['’]")
_NOT_WORD = re.compile(r"[^0-9a-z]+")


def clean_name(text: Any) -> str:
    """A project name as compared: lower case, "Phase N", "Punch" and "LLC" removed, apostrophes
    dropped, every other mark ("$", "!", commas, dashes, brackets) a space, spaces collapsed."""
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
    return {"id": e["id"], "name": e.get("name") or "", "job_number": e.get("job_number") or "",
            "man_hours": man_hours(e.get("man_hours"))}


def _result(key: str, state: str, how: Optional[str] = None,
            found: Iterable[Dict[str, Any]] = (), suggestion: Optional[Dict[str, Any]] = None,
            reason: Optional[str] = None) -> Dict[str, Any]:
    picked = [_public(e) for e in found]
    hours = [e["man_hours"] for e in picked if e["man_hours"] is not None]
    return {"state": state, "how": how,
            "budgeted_hours": round(sum(hours), 2) if state == STATE_FOUND else None,
            "estimates": picked, "suggestion": suggestion, "reason": reason, "key": key}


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
         links: Dict[str, Any]) -> Dict[str, Any]:
    """The row's budget: {"state", "how", "budgeted_hours", "estimates" (the ones added up),
    "suggestion" (an unsure match, with its score), "reason" (why none), "key" (its link key)}."""
    key = link_key(row)
    by_id = {e["id"]: e for e in estimates}

    link = links.get(key) if isinstance(links, dict) else None
    ids = link.get("draft_ids") if isinstance(link, dict) else None
    picked = [by_id[i] for i in ids if i in by_id] if isinstance(ids, list) else []
    if picked:
        if any(man_hours(e.get("man_hours")) for e in picked):
            return _result(key, STATE_FOUND, HOW_CONFIRMED, picked)
        return _result(key, STATE_NONE, HOW_CONFIRMED, picked, reason=REASON_NO_MAN_HOURS)

    number = job_key(row.get("job_number"))
    if number:
        same = [e for e in estimates if job_key(e.get("job_number")) == number]
        if same:
            with_hours = [e for e in same if man_hours(e.get("man_hours"))]
            if with_hours:
                return _result(key, STATE_FOUND, HOW_JOB_NUMBER, with_hours)
            return _result(key, STATE_NONE, reason=REASON_NO_MAN_HOURS)

    pool = [e for e in estimates
            if not job_key(e.get("job_number")) and man_hours(e.get("man_hours"))]
    ranked = _ranked(row.get("name"), pool)
    best = ranked[0] if ranked else None
    if best is None or best["_score"] < SUGGEST_SCORE:
        return _result(key, STATE_NONE, reason=REASON_NO_ESTIMATE)
    close = len(ranked) > 1 and ranked[1]["_score"] > best["_score"] - TIE_MARGIN
    if best["_score"] >= STRONG_SCORE and not close:
        return _result(key, STATE_FOUND, HOW_NAME, [best])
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


# ─── the confirmed links ──────────────────────────────────────────────────────
_LOCK = threading.Lock()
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
    """Forget what is held in memory, as a restart does. The file stays."""
    with _LOCK:
        _MEMO["loaded"], _MEMO["links"] = False, {}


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
    try:
        estimates = read_estimates()
    except Exception as exc:  # noqa: BLE001 - said plainly, never a 500
        log.warning("pva budget: estimates not read for a confirm (%s)", type(exc).__name__)
        raise BudgetError(503, NOT_READ_MESSAGE)
    if not any(e["id"] == draft_id and e["man_hours"] for e in estimates):
        raise BudgetError(404, NOT_FOUND_MESSAGE)
    links = load_links()
    links[key] = {"draft_ids": [draft_id], "by": email, "at": _central_stamp()}
    try:
        write_json(LINKS_FILE, {"version": 1, "links": links})
    except OSError as exc:
        log.warning("pva budget: the confirmed link was not saved (%s)", type(exc).__name__)
        raise BudgetError(503, NOT_SAVED_MESSAGE)
    with _LOCK:
        _MEMO["loaded"], _MEMO["links"] = True, links
    log.info("pva budget: a confirmed link was saved (%d kept)", len(links))


def picker(name: Any, q: Any = "") -> List[Dict[str, Any]]:
    """The picker's list (candidates) from the estimates in the tool. Raises BudgetError 503 when
    they cannot be read."""
    try:
        estimates = read_estimates()
    except Exception as exc:  # noqa: BLE001
        log.warning("pva budget: estimates not read for the picker (%s)", type(exc).__name__)
        raise BudgetError(503, NOT_READ_MESSAGE)
    return candidates(str(name or "")[:200], estimates, str(q or "")[:200])


# ─── setting the budget on every row ──────────────────────────────────────────
def apply(rows: List[Dict[str, Any]]) -> None:
    """Set row["budget"] on every row. One read of the estimates for the whole list; when it fails,
    every row's budget is "not read". Never raises."""
    if not rows:
        return
    try:
        estimates: Optional[List[Dict[str, Any]]] = read_estimates()
    except Exception as exc:  # noqa: BLE001 - the list must still show
        log.warning("pva budget: estimates not read (%s)", type(exc).__name__)
        estimates = None
    links = load_links() if estimates is not None else {}
    for r in rows:
        try:
            r["budget"] = not_read(r) if estimates is None else find(r, estimates, links)
        except Exception as exc:  # noqa: BLE001 - one odd row never costs the others theirs
            log.warning("pva budget: a row's budget not worked out (%s)", type(exc).__name__)
            r["budget"] = not_read(r)
