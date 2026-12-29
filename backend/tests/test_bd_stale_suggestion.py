"""A waiting suggestion never offers a day already gone, and never repeats the contact's next step
(the "Usual rule" box on the contact page, prod, Mon Dec 28 2026).

What was seen: two no-answer calls on Wed Dec 9; the next step "Try Scott again, Wed, Dec 16" set from the
first; and under it, on Dec 28, a "Usual rule" box offering "Try Scott again, Wed, Dec 16" once more. The usual
rule's day is worked out when the call is logged (a week after a no-answer) and was handed to the page as it
was stored, so it never moved forward; and the second call's suggestion said exactly what the step already said.

The rules (bd/interactions_service.py suggested_day, same_as_step, shown_suggestion):
    * a suggestion still waiting is shown on its own day, or on today (Central) once that day has passed;
      its reason line stays as it was ("No answer. Try again in a week.")
    * a suggestion with the same words as the contact's next step, on the same day, is not shown at all
    * Confirm as it is ({}) saves the day the page showed, and counts as confirmed, not changed
    * the person's own step is stored and shown as it was

On the fixture seed (bd/ops/fixture_seed.py), its business day Wed 2026-11-04 (BD_TODAY): Rory Sandell (22),
Blair's (2), no step and nothing logged. Everything is made up.
"""
from __future__ import annotations

import datetime as dt
import re

BLAIR, RORY = 2, 22
CONTACT = "/api/bd/contacts/%d" % RORY
NO_ANSWER = {"kind": "call", "outcome": "no_answer", "summary": ""}
CONFIRM = "/api/bd/recommendations/%s/confirm"


def ok(r):
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True, body
    return body


def log_no_answer(client, at):
    return ok(client.post(CONTACT + "/interactions", json=dict(NO_ANSWER, occurred_at=at)))


def step(bd_db):
    return dict(bd_db.execute("select next_step, next_step_date from bd.contacts where id = %s",
                              (RORY,)).fetchone())


def test_a_waiting_usual_rule_suggestion_whose_day_has_passed_is_shown_on_today(bd_seeded, bd_db, bd_as_user,
                                                                               bd_today):
    blair = bd_as_user(BLAIR)
    logged = log_no_answer(blair, "2026-11-04T09:00:00-06:00")
    rec = logged["recommendation"]
    assert (rec["action"], rec["due_date"]) == ("Try Rory again", "2026-11-11"), "the usual rule: a week on"
    bd_today("2026-11-23")                       # twelve days after that week was up
    shown = ok(blair.get(CONTACT))["pending_recommendation"]
    assert shown["id"] == rec["id"]
    assert shown["due_date"] == "2026-11-23", "a day already gone is offered as today, not Nov 11"
    assert shown["reason"] == "No answer. Try again in a week.", "the reason line is unchanged"
    # Nothing is written by showing it: the stored suggestion keeps its own day.
    stored = bd_db.execute("select due_date, status from bd.ai_recommendations where id = %s", (rec["id"],)).fetchone()
    assert (stored["due_date"], stored["status"]) == (dt.date(2026, 11, 11), "pending")
    # Confirm as it is saves the day the page showed, and it is the suggestion as shown (confirmed).
    got = ok(blair.post(CONFIRM % rec["id"], json={}))
    assert (got["recommendation"]["status"], got["recommendation"]["due_date"]) == ("confirmed", "2026-11-23")
    assert got["contact"]["next_step_date"] == "2026-11-23"
    assert step(bd_db) == {"next_step": "Try Rory again", "next_step_date": dt.date(2026, 11, 23)}


def test_a_suggestion_whose_day_is_still_ahead_keeps_its_day(bd_seeded, bd_as_user, bd_today):
    blair = bd_as_user(BLAIR)
    rec = log_no_answer(blair, "2026-11-04T09:00:00-06:00")["recommendation"]
    bd_today("2026-11-09")
    assert ok(blair.get(CONTACT))["pending_recommendation"]["due_date"] == "2026-11-11"
    bd_today("2026-11-11")                       # its own day is today: still its own day
    assert ok(blair.get(CONTACT))["pending_recommendation"]["due_date"] == "2026-11-11"
    got = ok(blair.post(CONFIRM % rec["id"], json={"due_date": "2026-11-20"}))
    assert (got["recommendation"]["status"], got["recommendation"]["due_date"]) == ("changed", "2026-11-20")


def test_a_suggestion_that_repeats_the_next_step_is_not_shown(bd_seeded, bd_db, bd_as_user, bd_today):
    """The screenshot: two no-answers the same day, the first one's suggestion confirmed as the step, the second
    one's left waiting with the very same words and day."""
    blair = bd_as_user(BLAIR)
    first = log_no_answer(blair, "2026-11-04T09:00:00-06:00")["recommendation"]
    ok(blair.post(CONFIRM % first["id"], json={}))
    second = log_no_answer(blair, "2026-11-04T09:20:00-06:00")
    assert second["recommendation"] is None, "the after-a-call sheet offers no step it already has"
    assert ok(blair.get(CONTACT))["pending_recommendation"] is None
    bd_today("2026-11-23")                       # Dec 28 on prod: the step's day is long gone
    body = ok(blair.get(CONTACT))
    assert body["pending_recommendation"] is None, "no box under the step repeating it"
    # The person's step is stored and shown as it was: overdue, on its own day.
    assert (body["contact"]["next_step"], body["contact"]["next_step_date"]) == ("Try Rory again", "2026-11-11")
    assert step(bd_db) == {"next_step": "Try Rory again", "next_step_date": dt.date(2026, 11, 11)}


def test_a_waiting_suggestion_with_other_words_than_the_step_is_still_shown(bd_seeded, bd_db, bd_as_user,
                                                                           bd_today):
    blair = bd_as_user(BLAIR)
    rec = log_no_answer(blair, "2026-11-04T09:00:00-06:00")["recommendation"]
    bd_db.execute("update bd.contacts set next_step = 'Send Rory the spec sheet', next_step_date = '2026-11-11'"
                  " where id = %s", (RORY,))
    bd_today("2026-11-23")
    shown = ok(blair.get(CONTACT))["pending_recommendation"]
    assert (shown["id"], shown["action"], shown["due_date"]) == (rec["id"], "Try Rory again", "2026-11-23")


def test_the_step_set_from_a_suggestion_shown_on_today_hides_the_same_suggestion(bd_seeded, bd_db, bd_as_user,
                                                                                bd_today):
    """A person typed the suggested step on today's date themselves: the waiting suggestion, shown on today,
    says the same thing, so it is not shown either."""
    blair = bd_as_user(BLAIR)
    log_no_answer(blair, "2026-11-04T09:00:00-06:00")
    bd_db.execute("update bd.contacts set next_step = 'Try Rory again', next_step_date = '2026-11-23'"
                  " where id = %s", (RORY,))
    bd_today("2026-11-23")
    assert ok(blair.get(CONTACT))["pending_recommendation"] is None


# ── the call check's held step (#1096), on the contact page, in node ─────────────────────────────────────────
def test_a_held_step_whose_day_has_passed_reads_as_the_day_accept_gives_it(tmp_path):
    """Claude's step on a Recorded call left waiting past its day: Accept saves it on today (call_summary.accept),
    so the check box reads today, not the day gone (the page's today is Wed 2026-11-04). Its editor keeps the
    step's own day for fixing the words (#1097, keepDay); only the line read in the box moves."""
    from test_bd_contact_page import HISTORY, contact_page, contact_responses, entry, ok as page_ok

    def checked(day):
        call = entry(110, "call", "answered", {"id": 1, "name": "Avery Quill"}, "Dana wants the spring schedule.",
                     "2026-10-30T10:00:00-05:00")
        call["interaction"]["transcript"] = "Send me the spring schedule."
        call["interaction"]["check"] = {
            "state": "waiting", "accepted_at": None, "accepted_by": None, "edited_at": None, "edited_by": None,
            "first_transcript": None, "can_check": True, "summary_coming": False, "redoing": False, "can_redo": False,
            "held_step": {"id": 901, "action": "Send Dana the spring schedule", "due_date": day, "reason": "",
                          "promised": False}}
        responses = contact_responses()
        responses["GET /api/bd/contacts/21/interactions"] = page_ok({"items": [call] + HISTORY})
        _out, html = contact_page(tmp_path, "salesperson", responses=responses, name="held-" + day)
        m = re.search(r'<p class="cd-check-step" data-check-step>(.*?)</p>', html)
        assert m, html[:2000]
        return re.sub(r"<[^>]+>", "", m.group(1))

    assert checked("2026-11-02") == "Send Dana the spring schedule, Wed, Nov 4", "a day gone reads as today"
    assert checked("2026-11-16") == "Send Dana the spring schedule, Mon, Nov 16", "a day ahead keeps its day"


# ── the same held step in This Week's Calls to check box (BDCheck.box, bd-check.js), in node ─────────────────
CHECK_BOX_JS = r"""
const fs = require("fs"), vm = require("vm"), path = require("path");
const [src, today, day] = process.argv.slice(2);
const host = { innerHTML: "", addEventListener() {}, querySelector() { return null; } };
const window = {
  BD: { esc: (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;"),
        icon: () => "", bizDateOf: (at) => String(at || "").slice(0, 10), fmtBizTime: () => "",
        fmtDay: (iso, t) => "day:" + iso + "|today:" + t },
  BDApi: {},
};
vm.runInNewContext(fs.readFileSync(src, "utf8"), { window });
const call = { id: 110, occurred_at: "2026-10-30T10:00:00-05:00", summary: "Dana wants the spring schedule.",
  transcript: "", user: null, contact: { name: "Dana Ruiz" },
  check: { state: "waiting", can_check: true, summary_coming: false, redoing: false, can_redo: false,
           held_step: { id: 901, action: "Send Dana the spring schedule", due_date: day, reason: "", promised: false } } };
window.BDCheck.box(host, call, { today: today, me: { id: 1 } });
const m = host.innerHTML.match(/<p class="cd-check-step" data-chk-step>(.*?)<\/p>/);
console.log(JSON.stringify({ line: m ? m[1].replace(/<[^>]+>/g, "") : null }));
"""


def test_this_weeks_check_box_reads_a_held_step_whose_day_has_passed_as_today(tmp_path):
    """This Week's Calls to check draws the same held step with BDCheck.box: a day gone reads as the day Accept
    gives it (today, Central, from /api/bd/me), a day ahead keeps its own day."""
    import pathlib

    from _node import last_json_line, run_node

    src = pathlib.Path(__file__).resolve().parents[2] / "frontend" / "bd" / "js" / "bd-check.js"
    script = tmp_path / "check_box.js"
    script.write_text(CHECK_BOX_JS, encoding="utf-8")

    def line(day):
        proc = run_node(script, src, "2026-11-04", day)
        assert proc.returncode == 0, proc.stderr[-2000:]
        return last_json_line(proc.stdout)["line"]

    assert line("2026-11-02") == "Send Dana the spring schedule, day:2026-11-04|today:2026-11-04", "a day gone reads as today"
    assert line("2026-11-16") == "Send Dana the spring schedule, day:2026-11-16|today:2026-11-04", "a day ahead keeps its day"
