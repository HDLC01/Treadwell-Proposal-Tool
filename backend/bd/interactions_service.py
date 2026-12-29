"""Logging interactions and what follows from them: the one place that knows the rules, so the
interactions router, the week router, the importer and (Phase 4) the telephony webhook all do the
same thing (docs/bd/api-contract.md "Interactions"). Ported from BD's interactions_service.py (#807)
with package-relative imports; the rules are unchanged.

    from bd import interactions_service
    with db.connect() as conn:
        out = interactions_service.log_interaction(conn, contact_id, user, kind="call",
                                                   outcome="answered", occurred_at=ts)
        out["interaction"]      # the interactions row id ... see LoggedInteraction
        recompute_contact(conn, contact_id)   # the contacts_summary row after the change

What "recompute" means here
    The contact's derived fields (last_live_at, last_attempt_at, attempts_since_live,
    touches_this_year, next_due_date, cadence_status) are NOT stored: the contacts_summary view
    derives them from the interactions on every read, and interactions.counts_as_touch is a
    generated column (THE COUNTING RULE). So after an insert, update or delete in the same
    transaction, recompute_contact() simply reads the view again: nothing can go stale, and no
    caller can forget a step. What IS stored and changes on a log is done here, in the caller's
    transaction:
      * a touch on or after promised_date clears it; one on or after next_step_date clears
        next_step and next_step_date (the mock does both);
      * a call (any outcome), voicemail, meeting or hosted event gets a pending fallback
        Recommendation (fallback_next_action).

ONLY DONE CLOSES A ROW (#1011, spec #1009 A1; GLOSSARY.md "Done"). Logging or editing an entry, of any
kind, never closes a task on any week's list, BD or maintenance: the row stays open on This Week until
someone presses Done (or Custom cadence) on it (bd/routers/week.py). A maintenance contact's follow-up
still clears their due state (the contacts_summary view reads it from the interactions), but their row
stays for Done. No caller asks for a close: the manual log, the Call recorder, Record a Call, the
admin's Unmatched call attach and the recorder's join all leave every task as it was.

Every date rule is Central (bizdate); "today" is bizdate.today_central(), which honours BD_TODAY.

"The mock" and "api.js X" below are BD's retired Phase 1 mock (frontend/js/api.js in the BD
repository), named only to trace a rule back; docs/bd/api-contract.md is the spec.
"""
from __future__ import annotations

import datetime as _dt
import re

from . import bizdate, company_facts, contacts_service, serialize
from .events import AUDIT_ONLY_KINDS, CARRIES_A_PAGE, actor_id

KINDS = ("call", "voicemail", "meeting", "email", "sms", "note", "hosted")
CALL_OUTCOMES = ("answered", "no_answer", "meeting_set")
DIRECTIONS = ("in", "out")
NO_DIRECTION_KINDS = ("meeting", "hosted", "note")
MESSAGE_KINDS = ("email", "sms")          # the kinds whose direction is "who sent it" (#867)
# The kinds that get a suggested next step (make_recommendation). None of them closes a row: only
# Done does (#1011).
TASK_KINDS = ("call", "voicemail", "meeting", "hosted")
MISSED_KINDS = ("voicemail",)

SUMMARY_MAX = 20000
TRANSCRIPT_MAX = 200000
# What the interactions routes and Record a Call's transcript route (#885) say when a call is missing or
# is someone else's.
NO_INTERACTION = "That interaction does not exist."
NOT_YOURS = "Only the person who logged this can change it."


class InteractionInputError(ValueError):
    """A bad kind/outcome. `message` and `fields` are the 400's words (the mock's)."""

    def __init__(self, message: str, fields: dict):
        super().__init__(message)
        self.message = message
        self.fields = fields


# ── the counting rule and kinds ──────────────────────────────────────────────────────────────
def is_touch(kind, outcome) -> bool:
    """THE ONE COUNTING RULE. The database computes counts_as_touch itself (a generated column);
    this mirror is for code that has not stored the row yet."""
    if kind in ("meeting", "hosted"):
        return True
    return kind == "call" and outcome in ("answered", "meeting_set")


def normalize_kind(kind, outcome):
    """(kind, outcome) as stored. A call with outcome voicemail IS a voicemail; a non-call kind
    has no outcome. InteractionInputError for an unknown kind or a call without a valid outcome."""
    if kind not in KINDS:
        raise InteractionInputError("Pick what happened.",
                                    {"kind": "Use call, voicemail, meeting, email, sms, note or hosted."})
    if kind == "call" and outcome == "voicemail":
        return "voicemail", "voicemail"
    if kind == "voicemail":
        return "voicemail", "voicemail"
    if kind == "call":
        if outcome not in CALL_OUTCOMES:
            raise InteractionInputError("Pick how the call went.",
                                        {"outcome": "Answered, no answer, voicemail or meeting set."})
        return "call", outcome
    return kind, None


# ── the fallback next step (BDCore.fallbackNextAction, frontend/bd/js/bd-core.js) ─────────────────
LIVE_FOLLOWUP_DAYS = 105
RETRY_DAYS = 7
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august",
           "september", "october", "november", "december")
_MONTHS_SHORT = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_WEEKDAYS_SHORT = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")      # date.weekday() order
_NUMBER_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
                 "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "couple": 2}
# re.ASCII: \b means what it means in JavaScript (ASCII word characters).
_IN_N = re.compile(r"\bin (?:about |around )?([0-9]{1,2}|a couple of|a couple|an|a|one|two|three|four|five"
                   r"|six|seven|eight|nine|ten|eleven|twelve) (day|week|month)s?\b", re.ASCII)
_AFTER_MONTH = re.compile(r"\bafter (" + "|".join(_MONTHS) + r")\b", re.ASCII)
_NEXT_MONTH = re.compile(r"\bnext month\b", re.ASCII)
_NEXT_WEEK = re.compile(r"\bnext week\b", re.ASCII)


def short_date(d) -> str:
    """2026-11-06 -> "Fri, Nov 6" (BDCore.shortDate)."""
    d = bizdate.parse_date(d)
    return "%s, %s %d" % (_WEEKDAYS_SHORT[d.weekday()], _MONTHS_SHORT[d.month - 1], d.day)


def parse_asked_date(text, today):
    """A date the customer asked for in free text, as {"due_date": date, "phrase": str}, or None.
    The same patterns, in the same order, as BDCore.parseAskedDate."""
    said = re.sub(r"\s+", " ", str(text or ""))
    t = said.lower()
    if not t:
        return None
    today = bizdate.parse_date(today)
    m = _IN_N.search(t)
    if m:
        word = re.sub(r" of$", "", m.group(1))
        word = "couple" if word == "a couple" else word
        n = int(word) if word.isdigit() else _NUMBER_WORDS.get(word, 0)
        if n > 0:
            unit = m.group(2)
            if unit == "day":
                due = bizdate.add_days(today, n)
            elif unit == "week":
                due = bizdate.add_days(today, 7 * n)
            else:
                due = bizdate.add_months(today, n)
            return {"due_date": due, "phrase": said[m.start():m.start() + len(m.group(0))]}
    m = _AFTER_MONTH.search(t)
    if m:
        mi = _MONTHS.index(m.group(1))
        y = today.year
        if mi < today.month - 1:             # "after March" said in November = next March
            y += 1
        nxt = mi + 1
        if nxt > 11:
            nxt, y = 0, y + 1
        return {"due_date": _dt.date(y, nxt + 1, 1), "phrase": said[m.start():m.start() + len(m.group(0))]}
    if _NEXT_MONTH.search(t):
        return {"due_date": bizdate.add_months(today, 1), "phrase": "next month"}
    if _NEXT_WEEK.search(t):
        return {"due_date": bizdate.add_days(today, 7), "phrase": "next week"}
    return None


def fallback_next_action(outcome, text, today) -> dict:
    """The rule-based next step after an interaction: {action, due_date (date), reason, source}.
    `outcome` is the call outcome (answered | meeting_set | voicemail | no_answer) or the kind for
    a meeting/hosted event. A date the customer asked for in `text` wins over the outcome rule."""
    today = bizdate.parse_date(today)
    asked = parse_asked_date(text, today)
    if asked:
        return {"action": "Call back on the date they asked for", "due_date": asked["due_date"],
                "reason": "They said “%s”. Call on %s." % (asked["phrase"], short_date(asked["due_date"])),
                "source": "fallback"}
    if outcome in ("answered", "meeting_set", "meeting", "hosted"):
        lead = {"meeting_set": "Meeting set.", "answered": "Good live call."}.get(outcome, "Met in person.")
        return {"action": "Check in again in about 3–4 months",
                "due_date": bizdate.add_days(today, LIVE_FOLLOWUP_DAYS),
                "reason": lead + " Check in again in about 3–4 months.", "source": "fallback"}
    return {"action": "Try again next week", "due_date": bizdate.add_days(today, RETRY_DAYS),
            "reason": ("Voicemail." if outcome == "voicemail" else "No answer.") + " Try again in a week.",
            "source": "fallback"}


# ── the steps, each usable on its own ────────────────────────────────────────────────────────
def recompute_contact(conn, contact_id):
    """The contact's contacts_summary row as it is now in this transaction (None if missing).
    The derived fields are computed by the view, so this is all a "recompute" needs."""
    return conn.execute(serialize.CONTACT_SELECT + " where cs.id = %s", (contact_id,)).fetchone()


def apply_touch(conn, contact_id, occurred_at) -> None:
    """A touch on or after the contact's promised_date clears it; one on or after next_step_date
    clears next_step and next_step_date (both are met by that talk). Central dates."""
    day = bizdate.biz_date(occurred_at)
    conn.execute(
        "update contacts set promised_date = null"
        " where id = %s and promised_date is not null and promised_date <= %s",
        (contact_id, day))
    conn.execute(
        "update contacts set next_step = null, next_step_date = null"
        " where id = %s and next_step_date is not null and next_step_date <= %s",
        (contact_id, day))


def current_task(conn, contact_id, today=None):
    """This week's (Monday-Sunday, Central) task for the contact: the latest one, from the latest
    batch of the week, whatever its status, or None (api.js currentTask). The contact page's
    open_task: its Done, Custom cadence and done line act on it."""
    ws = bizdate.week_start(today or bizdate.today_central())
    return conn.execute(
        "select t.* from tasks t join task_batches b on b.id = t.batch_id"
        " where t.contact_id = %s and b.week_start = %s"
        " order by b.id desc, t.id desc limit 1", (contact_id, ws)).fetchone()


def first_name(name) -> str:
    parts = str(name or "").split()
    return parts[0] if parts else ""


def make_recommendation(conn, contact_row, interaction_row, created_at=None, today=None):
    """A pending fallback Recommendation for this interaction (api.js makeRecommendation). Returns
    the RECOMMENDATION_SELECT row."""
    today = today or bizdate.today_central()
    f = fallback_next_action(interaction_row["outcome"] or interaction_row["kind"],
                             interaction_row.get("summary"), today)
    first = first_name(contact_row["name"])
    action = ("Try %s again" % first) if f["action"] == "Try again next week" and first else f["action"]
    created_at = created_at or bizdate.now_central()
    rid = conn.execute(
        "insert into ai_recommendations (contact_id, interaction_id, action, due_date, reason, source,"
        " status, created_at) values (%s, %s, %s, %s, %s, 'fallback', 'pending', %s) returning id",
        (contact_row["id"], interaction_row["id"], action, f["due_date"], f["reason"], created_at)).fetchone()["id"]
    return conn.execute(serialize.RECOMMENDATION_SELECT + " where r.id = %s", (rid,)).fetchone()


def suggested_day(due_date, today=None):
    """The day a suggestion that still waits is shown and confirmed on: its own day, or today (Central) once
    that day has passed. A suggestion's day is worked out when its call is logged (the usual rule: a week after
    a no-answer), so a suggestion left waiting would otherwise offer a day already gone. None stays None."""
    if due_date is None:
        return None
    today = bizdate.parse_date(today or bizdate.today_central())
    due = bizdate.parse_date(due_date)
    return today if due < today else due


def same_as_step(rec_row, contact_row, today=None) -> bool:
    """Does the suggestion say what the contact's next step already says (the same words, on the suggestion's
    own day or the day it is shown on)? Confirming it would change nothing, so no page offers it. The usual
    case: two no-answer calls the same day, the first one's suggestion confirmed, the second one's still
    waiting with the very same step."""
    if contact_row is None or not contact_row.get("next_step"):
        return False
    if str(rec_row["action"]).strip() != str(contact_row["next_step"]).strip():
        return False
    step_day = contact_row.get("next_step_date")
    step_day = bizdate.parse_date(step_day) if step_day is not None else None
    own = bizdate.parse_date(rec_row["due_date"]) if rec_row.get("due_date") is not None else None
    return step_day in (own, suggested_day(own, today))


def shown_suggestion(rec_row, contact_row=None, today=None):
    """A waiting suggestion as the routes hand it to a page (serialize.recommendation), its day never before
    today (suggested_day), or None when it repeats the contact's next step (same_as_step). The stored row is
    not changed: a person's Confirm takes the shown day (bd/routers/recommendations.py)."""
    if rec_row is None:
        return None
    out = serialize.recommendation(rec_row)
    if rec_row.get("status") != "pending":
        return out
    if same_as_step(rec_row, contact_row, today):
        return None
    out["due_date"] = serialize.iso_date(suggested_day(rec_row.get("due_date"), today))
    return out


def fetch_interaction_row(conn, interaction_id):
    return conn.execute(serialize.INTERACTION_SELECT + " where i.id = %s", (interaction_id,)).fetchone()


def log_interaction(conn, contact_id, actor, *, kind, outcome=None, occurred_at=None, direction=None,
                    duration_s=None, summary="", transcript=None, recording_url=None,
                    provider="manual", external_id=None, recommend=True, now=None):
    """Insert one interaction and do everything that follows from it, in the caller's transaction.

    `kind`/`outcome` go through normalize_kind (InteractionInputError on bad input). `occurred_at`
    defaults to now (Central). `direction` defaults to "out", and is forced to None for a meeting,
    hosted event or note. The caller has already checked who may log it and that the contact
    exists (lock it first with `select ... for update` if it matters). It never closes a task: only
    Done does (#1011).

    Returns {"interaction": INTERACTION_SELECT row, "contact": contacts_summary row,
             "recommendation": RECOMMENDATION_SELECT row | None, "missed_call": bool}.
    """
    kind, outcome = normalize_kind(kind, outcome)
    now = now or bizdate.now_central().replace(microsecond=0)
    at = bizdate.parse_ts(occurred_at) if occurred_at is not None else now
    direction = direction_for(kind, direction)
    iid = conn.execute(
        "insert into interactions (contact_id, kind, direction, outcome, occurred_at, duration_s, summary,"
        " transcript, recording_url, provider, external_id, user_id)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id",
        (contact_id, kind, direction, outcome, at, duration_s, summary, transcript, recording_url,
         provider, external_id, actor_id(actor))).fetchone()["id"]
    if is_touch(kind, outcome):
        apply_touch(conn, contact_id, at)
    irow = fetch_interaction_row(conn, iid)
    crow = recompute_contact(conn, contact_id)
    rec = make_recommendation(conn, crow, irow, created_at=now) if recommend and kind in TASK_KINDS else None
    return {"interaction": irow, "contact": crow, "recommendation": rec,
            "missed_call": company_facts.is_miss(kind, outcome)}


def direction_for(kind, direction):
    """The stored direction: None for a meeting, hosted event or note (the contract's rule), else
    the given one, "out" when there is none."""
    return None if kind in NO_DIRECTION_KINDS else (direction or "out")


def update_interaction(conn, row, changes: dict):
    """Apply already-validated `changes` (any of kind, outcome, direction, summary, occurred_at,
    duration_s, transcript) to the interactions row `row`. kind/outcome are normalised together.
    Returns the fresh INTERACTION_SELECT row; the contact's derived fields follow through the view.

    Two rules log_interaction applies hold here too:
      * a kind change sets the direction the contract allows for the new kind (null for a
        meeting, hosted event or note; the old one, else "out", otherwise). Review finding C2.
        A `direction` in the changes ("They sent it", #867) is the one kept when the row ends up
        an email or text; on a call or voicemail it is left off (calls are unchanged), and a kind
        with no direction drops it.
      * when the edit makes the row a touch, or moves a touch to another time, that touch meets
        the contact's promised_date / next step on or before its Central date (apply_touch), as
        a newly logged touch does. Review finding C1.
    An edit never closes a task (#1011): a note turned into an email clears a maintenance contact's
    due state, and their row stays for Done.
    """
    sets, params = [], []
    kind, outcome = row["kind"], row["outcome"]
    if "kind" in changes or "outcome" in changes:
        cur_kind = row["kind"]
        new_kind = changes.get("kind") or ("call" if cur_kind == "voicemail" and changes.get("outcome") else cur_kind)
        new_outcome = changes["outcome"] if "outcome" in changes else row["outcome"]
        kind, outcome = normalize_kind(new_kind, new_outcome)
        sets += ["kind = %s", "outcome = %s"]
        params += [kind, outcome]
    sent = changes.get("direction") if kind in MESSAGE_KINDS else None
    if "kind" in changes or "outcome" in changes or sent:
        sets.append("direction = %s")
        params.append(direction_for(kind, sent or row.get("direction")))
    for col in ("summary", "occurred_at", "duration_s", "transcript"):
        if col in changes:
            sets.append(col + " = %s")
            params.append(changes[col])
    if sets:
        conn.execute("update interactions set " + ", ".join(sets) + " where id = %s", params + [row["id"]])
    was_touch = is_touch(row["kind"], row["outcome"])
    moved = "occurred_at" in changes and changes["occurred_at"] != row["occurred_at"]
    if is_touch(kind, outcome) and (not was_touch or moved):
        apply_touch(conn, row["contact_id"], changes.get("occurred_at") or row["occurred_at"])
    return fetch_interaction_row(conn, row["id"])


def delete_interaction(conn, interaction_id) -> bool:
    """Delete one interaction (recommendations, drafts and phone events that pointed at it keep
    their rows with the link set to null, by the schema's foreign keys). A Recorded call's check goes
    with it, and Claude's step held on it (#1096) is set aside, so nothing can apply it later."""
    conn.execute("update ai_recommendations set status = 'dismissed', decided_at = bd_now()"
                 " where interaction_id = %s and status = 'held'", (interaction_id,))
    return conn.execute("delete from interactions where id = %s returning id",
                        (interaction_id,)).fetchone() is not None


# ── the contact timeline ─────────────────────────────────────────────────────────────────────
def timeline(conn, contact_row, viewer=None) -> list:
    """GET /api/bd/contacts/{id}/interactions items, newest first (api.js timeline): Company history
    (#1176), which is every interaction stamped with the person's company family
    (contacts_service.merged_family) and the person's own whatever company they are stamped with; every event row for the contact (but the audit-only kinds, events.AUDIT_ONLY_KINDS), and
    for a workbook contact with no logged
    "created" event, a synthetic "created ... Imported from the workbook" event at its created_at
    by whoever ran the latest import. Ties keep that order (interactions, events, created). `viewer` is the
    signed-in user: a Recorded call's `check` says whether they may check it (#1096). Every event carries
    its person as `contact` (serialize.contact_ref), so contact_row also has name, company_id and
    company_name (#1174). The recorded company (interactions.company_id) only chooses the entries: each
    one's `contact.company` is still its person's current company."""
    cid = contact_row["id"]
    person = serialize.contact_ref(contact_row)
    items = []
    family = contacts_service.merged_family(conn, contact_row["company_id"])
    # The two halves are read apart, each by its own index (interactions_company_idx, interactions_contact_idx).
    for r in conn.execute(serialize.INTERACTION_SELECT +
                          " where i.id = any(array(select id from interactions where company_id = any(%s)"
                          " union select id from interactions where contact_id = %s)) order by i.id", (family, cid)):
        items.append((r["occurred_at"], {"type": "interaction", "at": serialize.ts(r["occurred_at"]),
                                         "interaction": serialize.interaction(r, viewer)}))
    has_created = False
    for e in conn.execute(
            "select e.id, e.kind, e.at, e.detail, e.data, e.actor_id, u.name as actor_name"
            " from events e left join users u on u.id = e.actor_id"
            " where e.contact_id = %s and e.kind <> all(%s) order by e.id", (cid, list(AUDIT_ONLY_KINDS))):
        has_created = has_created or e["kind"] == "created"
        by = serialize.user_ref(e["actor_id"], e["actor_name"]) if e["actor_id"] is not None else None
        event = {"action": e["kind"], "contact": person, "by": by, "detail": e["detail"]}
        if e["kind"] in CARRIES_A_PAGE:
            # Where a found detail came from (#999, #1066): the page, and whether it was written there.
            data = e["data"] or {}
            event["source_url"] = data.get("source_url")
            event["found"] = data.get("found") is True
            if data.get("provider") == "apollo":
                event["provider"] = "apollo"
        items.append((e["at"], {"type": "event", "at": serialize.ts(e["at"]), "event": event}))
    if contact_row["source"] == "workbook" and contact_row.get("created_at") is not None and not has_created:
        imp = conn.execute(
            "select im.by_id, u.name as by_name from imports im left join users u on u.id = im.by_id"
            " order by im.id desc limit 1").fetchone()
        by = serialize.user_ref(imp["by_id"], imp["by_name"]) if imp and imp["by_id"] is not None else None
        items.append((contact_row["created_at"], {
            "type": "event", "at": serialize.ts(contact_row["created_at"]),
            "event": {"action": "created", "contact": person, "by": by, "detail": "Imported from the workbook"}}))
    # A stable sort on the moment, newest first (Python's sort is stable, as JavaScript's is).
    items.sort(key=lambda pair: pair[0].timestamp(), reverse=True)
    return [it for _, it in items]
