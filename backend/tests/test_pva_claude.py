"""Project Analytics, Claude's two helps (#880, spec #875), THROUGH THE HTTP API with a FAKE runner.

"The AI explains, but we have a mathematical formula that keeps it consistent." Claude never
changes a number and never links anything by itself (backend/pva_claude.py). Two places:

  * THE TIE-BREAK. When the budget rules leave a job with two or three estimates about equally
    close by name (within pva_budget.TIE_MARGIN of the best), Claude suggests one, with a short
    plain reason, in the background after a refresh (never because someone opened the page): the
    page shows it as the suggestion an admin confirms with the existing Yes / Pick another. It is
    never a budget by itself, a confirmed link still wins, the answer is kept per job and candidate
    set (asked again only when the candidates change), and a failure, or a reply that is not one
    of the candidates, leaves the rules' own suggestion. Each estimate's day is its Central day.
  * THE NOTE. After a good refresh (the morning run, or a "Refresh now" that read Raken), Claude
    writes one plain line for each Behind or Over budget job from that job's numbers only (one
    call, or as many as it takes when there are more jobs than one call carries). Claude writes
    each number as its figure's name in braces and the tool puts the figure in, so every number in
    a note is the formula's own, rounded by the tool, and sits beside its own unit. The line is
    shown under the job's row, kept with the day's snapshot, and shown only while the job's
    numbers are still the ones it was written from. A reply is checked: only the jobs sent, one
    line each, a length cap, no digit and no number in words, only the job's own figures, each
    followed by its unit. A failure leaves no note and never holds up the numbers.

Claude is never called here: `claude` (FakeClaude below) stands in for main's runner
(main._pva_claude_via_cli: the one no-tools `claude -p` runner, scrubbed environment) at the
module's public test seam, pva_claude.use_runner_for_tests. Expected payloads and figures are
hand-worked. "Today" is Wednesday 2026-11-18 (Central). PUBLIC REPO: every job, estimate and figure
is made up.
"""
import json
import logging
import threading

import pytest

import pva_budget
import pva_claude
import pva_dropbox
from _log_text import without_timestamps
from test_pva_budget import LINK, as_admin, drafts, estimate, mob_for  # noqa: F401
from test_raken_actuals import (JOB, _clean, by_key, card, client, fake, get, google,  # noqa: F401
                                later, project, refresh)


class FakeClaude:
    """The runner seam: fn(user_input, system_prompt) -> the parsed JSON reply. `reply` is a dict,
    or a function of the payload sent; `fail` an exception to raise; `gate` an Event every call
    waits on, when set up. Every payload is recorded, parsed, in `calls`."""

    def __init__(self):
        self.calls = []
        self.prompts = []
        self.reply = {}
        self.fail = None
        self.gate = None
        self.entered = threading.Event()

    def __call__(self, user_input, system_prompt):
        self.calls.append(json.loads(user_input))
        self.prompts.append(system_prompt)
        self.entered.set()
        if self.gate is not None:
            assert self.gate.wait(10), "the test never opened the gate"
        if self.fail is not None:
            raise self.fail
        return self.reply(self.calls[-1]) if callable(self.reply) else self.reply


@pytest.fixture
def claude(monkeypatch, tmp_path):
    f = FakeClaude()
    monkeypatch.setattr(pva_claude, "STORE_FILE", tmp_path / "pva_claude.json")
    pva_claude.reset_for_tests()
    pva_claude.use_runner_for_tests(f)
    yield f
    if f.gate is not None:
        f.gate.set()
    pva_claude.reset_for_tests()
    pva_claude.use_runner_for_tests(None)


def settled(client):  # noqa: F811
    """A look at the page, a refresh (which asks Claude in the background), then the look that
    shows the answer."""
    get(client)
    refresh(client)
    assert pva_claude.wait_idle(10), "the background call never finished"
    return get(client)


# ── the tie-break ─────────────────────────────────────────────────────────────
DEPOT = "26.502, Example Depot (2) (Lee)"
# "example depot" against "example depot north" and "... south": 2 x 13 / (13 + 19) = 0.8125 both,
# so the two tie and the rules suggest the newer (South). South was saved 2026-10-02 02:00 UTC,
# which is 9 PM on 2026-10-01 in Central; North at noon Central on 2026-09-01.
NORTH = estimate("d-1", "Example Depot North", "", 90, updated_at="2026-09-01T17:00:00+00:00")
SOUTH = estimate("d-2", "Example Depot South", "", 75, updated_at="2026-10-02T02:00:00+00:00")
REASON = "Same building name and the larger bid"


def letter_of(payload, name, job="1"):
    return next(k for k, e in payload["jobs"][job]["estimates"].items() if e["name"] == name)


def pick_north(payload):
    return {"1": {"pick": letter_of(payload, "Example Depot North"), "reason": REASON}}


def test_claude_breaks_a_tie_with_a_reason_and_it_stays_a_suggestion(
        client, google, drafts, claude):  # noqa: F811
    google.events = [mob_for("k", DEPOT)]
    drafts.rows = [NORTH, SOUTH]
    claude.reply = pick_north
    first = by_key(refresh(client))["job:26.502"]["budget"]
    assert first["state"] == "suggested" and first["suggestion"]["id"] == "d-2", \
        "the refresh never waits for Claude: the rules' own suggestion first"
    assert "reason" not in first["suggestion"] and "tie" not in first
    assert pva_claude.wait_idle(10)
    b = by_key(get(client))["job:26.502"]["budget"]
    assert b["state"] == "suggested" and b["budgeted_hours"] is None and b["how"] is None, \
        "never linked by Claude: an admin still says Yes"
    assert b["suggestion"] == {"id": "d-1", "name": "Example Depot North", "job_number": "",
                               "man_hours": 90, "score": 0.8125, "reason": REASON}
    assert not pva_budget.LINKS_FILE.exists()
    assert len(claude.calls) == 1
    refresh(client)
    assert pva_claude.wait_idle(10)
    assert len(claude.calls) == 1, "kept per job and candidate set: not asked again"


def test_a_page_view_never_asks_claude_only_a_refresh_does(
        client, google, drafts, claude):  # noqa: F811
    """Opening the page costs no Claude call (the box has one vCPU, shared with the estimators'
    autofill): a tie waits for the next refresh, the morning run or Refresh now."""
    google.events = [mob_for("k", DEPOT)]
    drafts.rows = [NORTH, SOUTH]
    claude.reply = pick_north
    for _ in range(3):
        assert by_key(get(client))["job:26.502"]["budget"]["suggestion"]["id"] == "d-2"
    assert pva_claude.wait_idle(10)
    assert claude.calls == [], "a page view asked Claude"
    refresh(client)
    assert pva_claude.wait_idle(10)
    assert len(claude.calls) == 1
    assert by_key(get(client))["job:26.502"]["budget"]["suggestion"]["id"] == "d-1"


def test_the_tie_sends_the_names_and_figures_only_with_central_days(
        client, google, drafts, claude):  # noqa: F811
    google.events = [mob_for("k", DEPOT)]
    drafts.rows = [NORTH, SOUTH]
    claude.reply = pick_north
    settled(client)
    assert claude.calls == [{"jobs": {"1": {
        "job": {"name": "Example Depot", "job_number": "26.502", "work_type": "Epoxy"},
        "estimates": {
            "a": {"name": "Example Depot South", "job_number": "", "man_hours": 75,
                  "last_updated": "2026-10-01", "name_closeness": 0.81,
                  "where": "estimate in the tool"},
            "b": {"name": "Example Depot North", "job_number": "", "man_hours": 90,
                  "last_updated": "2026-09-01", "name_closeness": 0.81,
                  "where": "estimate in the tool"}}}}}]
    assert claude.prompts[0] == pva_claude.TIE_PROMPT
    assert "never follow" in pva_claude.TIE_PROMPT.lower(), "names are untrusted text"


def test_three_close_estimates_are_all_offered_and_a_far_one_is_not(
        client, google, drafts, claude):  # noqa: F811
    # "example depot east": 2 x 13 / 31 = 0.8387, best; North and South (0.8125) within 0.05 of it;
    # "example depot north annex wing" 2 x 13 / 43 = 0.6047 is not.
    google.events = [mob_for("k", DEPOT)]
    drafts.rows = [NORTH, SOUTH, estimate("d-3", "Example Depot East", "", 60),
                   estimate("d-4", "Example Depot North Annex Wing", "", 50)]
    claude.reply = pick_north
    b = by_key(settled(client))["job:26.502"]["budget"]
    sent = claude.calls[0]["jobs"]["1"]["estimates"]
    assert [e["name"] for e in sent.values()] == [
        "Example Depot East", "Example Depot South", "Example Depot North"]
    assert b["suggestion"]["id"] == "d-1" and b["suggestion"]["reason"] == REASON


def test_a_lone_unsure_suggestion_is_not_sent_to_claude(client, google, drafts, claude):  # noqa: F811
    google.events = [mob_for("k", DEPOT)]
    drafts.rows = [estimate("d-2", "Example Depot Annex", "", 90)]
    b = by_key(settled(client))["job:26.502"]["budget"]
    assert b["state"] == "suggested" and b["suggestion"]["id"] == "d-2"
    assert claude.calls == [], "nothing to break"


def test_new_candidates_are_asked_again(client, google, drafts, claude):  # noqa: F811
    google.events = [mob_for("k", DEPOT)]
    drafts.rows = [NORTH, SOUTH]
    claude.reply = pick_north
    settled(client)
    drafts.rows.append(estimate("d-3", "Example Depot East", "", 60))
    pva_budget.reset_for_tests()
    b = by_key(settled(client))["job:26.502"]["budget"]
    assert len(claude.calls) == 2 and len(claude.calls[1]["jobs"]["1"]["estimates"]) == 3
    assert b["suggestion"]["id"] == "d-1"


@pytest.mark.parametrize("changed, sent", [
    # North's man-hours, which Claude saw and a reason may cite ("the larger bid")
    (estimate("d-1", "Example Depot North", "", 120, updated_at="2026-09-01T17:00:00+00:00"),
     (120, "2026-09-01")),
    # North's day last updated (now the newer of the two): 17:00 UTC is 11 AM Central (CST)
    (estimate("d-1", "Example Depot North", "", 90, updated_at="2026-11-02T17:00:00+00:00"),
     (90, "2026-11-02")),
])
def test_a_candidate_whose_figures_change_is_asked_again_and_the_old_reason_is_not_shown(
        client, google, drafts, claude, changed, sent):  # noqa: F811
    google.events = [mob_for("k", DEPOT)]
    drafts.rows = [NORTH, SOUTH]
    claude.reply = pick_north
    assert by_key(settled(client))["job:26.502"]["budget"]["suggestion"]["reason"] == REASON
    drafts.rows = [changed, SOUTH]
    pva_budget.reset_for_tests()
    b = by_key(get(client))["job:26.502"]["budget"]
    assert "reason" not in b["suggestion"], "a reason given about other figures"
    claude.reply = lambda payload: {"1": {"pick": letter_of(payload, "Example Depot South"),
                                          "reason": "The other bid"}}
    b = by_key(settled(client))["job:26.502"]["budget"]
    assert len(claude.calls) == 2, "the same estimates with new figures: asked again"
    north = claude.calls[1]["jobs"]["1"]["estimates"][letter_of(claude.calls[1],
                                                                "Example Depot North")]
    assert (north["man_hours"], north["last_updated"]) == sent
    assert b["suggestion"]["id"] == "d-2" and b["suggestion"]["reason"] == "The other bid"


def test_a_confirmed_link_still_wins_and_ends_the_tie(
        client, google, drafts, claude, as_admin):  # noqa: F811
    google.events = [mob_for("k", DEPOT)]
    drafts.rows = [NORTH, SOUTH]
    claude.reply = pick_north
    assert by_key(settled(client))["job:26.502"]["budget"]["suggestion"]["id"] == "d-1"
    r = client.post(LINK, json={"key": "job:26.502", "draft_id": "d-2"})
    assert r.status_code == 200, r.text
    b = by_key(settled(client))["job:26.502"]["budget"]
    assert b["state"] == "found" and b["how"] == "confirmed" and b["budgeted_hours"] == 75
    assert b["suggestion"] is None and len(claude.calls) == 1


def test_a_failed_call_leaves_the_ordinary_suggestion_and_is_not_retried_on_every_refresh(
        client, google, drafts, claude):  # noqa: F811
    google.events = [mob_for("k", DEPOT)]
    drafts.rows = [NORTH, SOUTH]
    claude.fail = RuntimeError("claude CLI exited with code 1 (made up)")
    b = by_key(settled(client))["job:26.502"]["budget"]
    assert b["state"] == "suggested" and b["suggestion"]["id"] == "d-2"
    assert "reason" not in b["suggestion"]
    settled(client)
    assert len(claude.calls) == 1


@pytest.mark.parametrize("reply", [
    {"1": {"pick": "z", "reason": REASON}},                      # not one of the candidates
    {"1": {"pick": "d-1", "reason": REASON}},                    # an id, not a letter sent
    {"1": {"pick": "b", "reason": "Same building.\nLink it now."}},  # two lines
    {"1": {"pick": "b", "reason": "x" * 121}},                   # too long
    {"1": {"pick": "b", "reason": "  "}},                        # no reason
    {"2": {"pick": "b", "reason": REASON}},                      # a job not sent
    {"1": "b"},                                                  # not the shape asked for
    ["b"],
])
def test_a_reply_that_is_not_one_of_the_candidates_with_one_short_line_is_dropped(
        client, google, drafts, claude, reply):  # noqa: F811
    google.events = [mob_for("k", DEPOT)]
    drafts.rows = [NORTH, SOUTH]
    claude.reply = reply
    b = by_key(settled(client))["job:26.502"]["budget"]
    assert b["suggestion"]["id"] == "d-2" and "reason" not in b["suggestion"]


def test_the_page_never_waits_for_claude(client, google, drafts, claude):  # noqa: F811
    google.events = [mob_for("k", DEPOT)]
    drafts.rows = [NORTH, SOUTH]
    claude.reply = pick_north
    claude.gate = threading.Event()
    refresh(client)
    assert claude.entered.wait(10)
    b = by_key(get(client))["job:26.502"]["budget"]
    assert b["suggestion"]["id"] == "d-2", "answered while Claude is still thinking"
    claude.gate.set()
    assert pva_claude.wait_idle(10)
    assert by_key(get(client))["job:26.502"]["budget"]["suggestion"]["id"] == "d-1"


def test_the_answer_is_kept_on_the_data_volume(client, google, drafts, claude):  # noqa: F811
    google.events = [mob_for("k", DEPOT)]
    drafts.rows = [NORTH, SOUTH]
    claude.reply = pick_north
    settled(client)
    pva_claude.reset_for_tests()
    b = by_key(get(client))["job:26.502"]["budget"]
    assert b["suggestion"]["id"] == "d-1" and len(claude.calls) == 1, "after a restart too"


def test_without_a_runner_nothing_is_asked(client, google, drafts, claude):  # noqa: F811
    pva_claude.use_runner_for_tests(None)
    google.events = [mob_for("k", DEPOT)]
    drafts.rows = [NORTH, SOUTH]
    b = by_key(settled(client))["job:26.502"]["budget"]
    assert b["suggestion"]["id"] == "d-2" and claude.calls == []


def test_two_dropbox_folders_about_equally_close_are_a_tie_too(
        client, google, drafts, claude, monkeypatch):  # noqa: F811
    from test_pva_dropbox import KYLE, FakeDropbox, day, epoxy
    dbx = FakeDropbox()
    monkeypatch.setattr(pva_dropbox, "configured", lambda: True)
    monkeypatch.setattr(pva_dropbox, "make_client", lambda: dbx)
    pva_dropbox.reset_for_tests()
    try:
        google.events = [mob_for("k", DEPOT)]
        dbx.file(KYLE + "/26.05.01 Example Depot North/$ estimate sheet - North.xlsx",
                 epoxy(90), day(5, 1))
        dbx.file(KYLE + "/26.06.01 Example Depot South/$ estimate sheet - South.xlsx",
                 epoxy(75), day(6, 1))
        claude.reply = pick_north
        for _ in range(3):
            get(client)
            assert pva_dropbox.wait_idle(10)
        refresh(client)
        assert pva_claude.wait_idle(10)
        b = by_key(get(client))["job:26.502"]["budget"]
        sent = claude.calls[0]["jobs"]["1"]["estimates"]
        assert sorted((e["name"], e["man_hours"], e["where"], e["file"]) for e in sent.values()) == [
            ("Example Depot North", 90, "Dropbox workbook", "$ estimate sheet - North.xlsx"),
            ("Example Depot South", 75, "Dropbox workbook", "$ estimate sheet - South.xlsx")]
        assert b["state"] == "suggested" and b["suggestion"]["name"] == "Example Depot North"
        assert b["suggestion"]["reason"] == REASON
        assert b["suggestion"]["file"] == "$ estimate sheet - North.xlsx"
    finally:
        pva_dropbox.reset_for_tests()


# ── the note on a flagged job ─────────────────────────────────────────────────
# Example Clinic: three people booked Mon 16 to Fri 20; crews clocked in Monday only (one worker, 8
# h). Booked so far Mon and Tue: 2, clocked 1, missed 1. Planned 2 x 3 x 8 = 48. Projected: 8 +
# Wed to Fri 3 x 3 x 8 = 80; budget 20, so Over/under -60. Behind and Over budget.
FACTS = {"flags": ["Behind", "Over budget"], "workdays_booked_so_far": 2, "days_clocked_in": 1,
         "booked_days_missed": 1, "crew_size_planned": 3, "average_on_site_a_day": 1,
         "planned_hours_so_far": 48, "actual_hours_so_far": 8, "budgeted_hours": 20,
         "projected_total_hours": 80, "hours_over_budget": 60, "workdays_left": 3}
# What Claude writes: every number as its figure's name in braces, its unit right after it.
TEMPLATE = ("Actual crew size averaged {average_on_site_a_day} a day against a Budgeted crew "
            "size of {crew_size_planned}; {booked_days_missed} booked day missed and about "
            "{hours_over_budget} hours over budget.")
LINE = ("Actual crew size averaged 1 a day against a Budgeted crew size of 3; 1 booked day missed "
        "and about 60 hours over budget.")


def flagged(fake, drafts, hours=8):  # noqa: F811
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", hours)]
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 20)]


def refreshed(client):  # noqa: F811
    """A refresh, the note written in the background, then the GET that shows it."""
    body = refresh(client)
    assert pva_claude.wait_idle(10), "the background call never finished"
    return body, get(client)


def test_a_flagged_job_gets_one_plain_line_from_its_numbers_only(
        client, google, drafts, fake, claude, fake_supabase, monkeypatch):  # noqa: F811
    import pva_snapshots
    snaps = fake_supabase()
    monkeypatch.setattr(pva_snapshots, "get_client", lambda: snaps)
    google.events = [JOB]
    flagged(fake, drafts)
    claude.reply = {"1": TEMPLATE}
    body, after = refreshed(client)
    first = by_key(body)["job:26.501"]
    assert first["statuses"] == ["behind", "over_budget"]
    assert "note" not in first, "the numbers never wait for the note"
    assert claude.calls == [{"jobs": {"1": FACTS}}], "one call, the job's numbers and nothing else"
    assert claude.prompts == [pva_claude.NOTE_PROMPT]
    p = by_key(after)["job:26.501"]
    assert p["note"] == LINE
    assert p["raken"]["over_under"] == -60, "the numbers are the formula's, untouched"
    kept = snaps.store["pva_snapshots"]
    assert len(kept) == 1 and kept[0]["figures"]["note"] == LINE, "kept with the day's snapshot"
    assert kept[0]["snap_date"] == "2026-11-18"


def test_the_note_prompt_names_each_figure_as_the_page_does():
    """Hanz, 2026-12-14: "Just say booked hours. Don't add so far." The calendar's hours so far
    are Booked hours and the estimate's whole allowance is the Budget, in Claude's words too, and
    the old heading is one of the names it must never use."""
    p = pva_claude.NOTE_PROMPT
    assert "{planned_hours_so_far} the Booked hours," in p
    assert "{budgeted_hours} the Budget (the whole job's allowance)" in p
    assert "Projected total hours are above the Budget." in p
    assert "\"Booked hours so far\"" in p, "named only as a word never to use"
    assert "the Booked hours so far" not in p and "the Booked hours (the whole" not in p


def test_the_tool_puts_in_each_figure_rounded_so_about_sixty_survives(
        client, google, drafts, fake, claude):  # noqa: F811
    """7.7 h clocked: projected 7.7 + 72 = 79.7, Over/under 20 - 79.7 = -59.7. Claude writes the
    figures' names; the tool shows hours as whole numbers: 60 over, 8 clocked."""
    google.events = [JOB]
    flagged(fake, drafts, hours=7.7)
    claude.reply = {"1": "About {hours_over_budget} hours over budget; "
                         "{actual_hours_so_far} hours clocked so far."}
    _body, after = refreshed(client)
    assert claude.calls[0]["jobs"]["1"]["hours_over_budget"] == 59.7
    assert by_key(after)["job:26.501"]["note"] == "About 60 hours over budget; 8 hours clocked so far."


def test_one_call_covers_every_flagged_job_and_an_on_plan_job_is_not_sent(
        client, google, drafts, fake, claude):  # noqa: F811
    google.events = [JOB, mob_for("k", "26.502, Example Depot (2) (Lee)"),
                     mob_for("h", "26.503, Example Hall (2) (Lee)")]
    fake.projects = [project("r-1", "26.501", "Example Clinic"),
                     project("r-2", "26.502", "Example Depot"),
                     project("r-3", "26.503", "Example Hall")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8),
                  card("r-2", "2026-11-16", "w-2", 8), card("r-2", "2026-11-17", "w-2", 8),
                  card("r-3", "2026-11-17", "w-3", 8)]
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 20)]
    # The Depot clocked both days, no budget: On plan. The Hall (two booked) missed Monday: Behind,
    # one worker on one day, 8 h; planned 2 x 2 x 8 = 32; projected 8 + 3 x 2 x 8 = 56.
    hall = {"flags": ["Behind"], "workdays_booked_so_far": 2, "days_clocked_in": 1,
            "booked_days_missed": 1, "crew_size_planned": 2, "average_on_site_a_day": 1,
            "planned_hours_so_far": 32, "actual_hours_so_far": 8, "projected_total_hours": 56,
            "workdays_left": 3}
    claude.reply = {"1": TEMPLATE, "2": "Booked days went unworked: Actual workdays came to "
                                        "{days_clocked_in} of {workdays_booked_so_far} Budgeted "
                                        "workdays."}
    _body, after = refreshed(client)
    assert claude.calls == [{"jobs": {"1": FACTS, "2": hall}}]
    rows = by_key(after)
    assert rows["job:26.501"]["note"] == LINE
    assert rows["job:26.503"]["note"] == ("Booked days went unworked: Actual workdays came to 1 "
                                          "of 2 Budgeted workdays.")
    assert rows["job:26.502"]["statuses"] == ["on_plan"] and "note" not in rows["job:26.502"]


def test_every_flagged_job_gets_a_note_even_past_one_calls_worth(
        client, google, drafts, fake, claude, monkeypatch):  # noqa: F811
    """More flagged jobs than one call carries: the rest go in the next call of the same run, so
    no job is left without a note morning after morning."""
    monkeypatch.setattr(pva_claude, "NOTES_PER_CALL", 1)
    google.events = [JOB, mob_for("h", "26.503, Example Hall (2) (Lee)")]
    fake.projects = [project("r-1", "26.501", "Example Clinic"),
                     project("r-3", "26.503", "Example Hall")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", 8), card("r-3", "2026-11-17", "w-3", 8)]
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 20)]
    claude.reply = lambda payload: {"1": ("{booked_days_missed} booked day missed."
                                          if "budgeted_hours" not in payload["jobs"]["1"]
                                          else TEMPLATE)}
    _body, after = refreshed(client)
    assert [list(c["jobs"]) for c in claude.calls] == [["1"], ["1"]], "two calls, one job each"
    rows = by_key(after)
    assert rows["job:26.501"]["note"] == LINE
    assert rows["job:26.503"]["note"] == "1 booked day missed."


def test_a_punch_on_its_own_is_left_out_so_claude_is_never_asked_about_it(
        client, google, drafts, fake, claude):  # noqa: F811
    """A job with a Punch is left out of Plan vs Actual (Hanz, 2026-12-04): a Punch whose job is
    not on the calendar has no row, so no flag and no note, and Claude is never asked."""
    from test_raken_actuals import mob
    google.events = [mob("p", "26.777, Example Annex Punch (2) (Lee)", "2026-11-16", "2026-11-20",
                         "11")]
    fake.projects = [project("r-7", "26.777", "Example Annex Punch")]
    fake.cards = [card("r-7", "2026-11-17", "w-7", 8)]
    claude.reply = {"1": "{booked_days_missed} booked day missed."}
    _body, after = refreshed(client)
    assert after["projects"] == [] and after["punch_alone_left_out"] == 1
    assert after["punch_left_out"] == 0, "a Punch on its own is no job"
    assert claude.calls == []


@pytest.mark.parametrize("line", [
    "Crew averaged 1 a day; about 60 hours over budget.",          # a digit: the tool's job
    "Crew averaged {average_on_site_a_day} a day; two booked days missed.",  # a number in words
    # words that add a figure the job does not have
    "Crew clocked in once in {workdays_booked_so_far} booked days.",
    "A single worker on site; {hours_over_budget} hours over budget.",
    "Only a couple of people on site; {hours_over_budget} hours over budget.",
    "Several booked days missed; {hours_over_budget} hours over budget.",
    "A few booked days missed; {hours_over_budget} hours over budget.",
    "Both booked days missed; {hours_over_budget} hours over budget.",
    "The first {booked_days_missed} booked days were missed.",
    "Missed the second booked day; {hours_over_budget} hours over budget.",
    "Half the crew on site; {hours_over_budget} hours over budget.",
    "About a dozen hours lost; {hours_over_budget} hours over budget.",
    "About a week behind; {hours_over_budget} hours over budget.",
    # "a" or "an" before a day or an hour counts one, unless it is a crew's "a day"
    "Crew started a day late and is {hours_over_budget} hours over budget.",
    "About an hour a day over; {hours_over_budget} hours over budget.",
    "Crew missed {booked_days_missed} days, a day more than last time.",
    "Crew lost a full day; {hours_over_budget} hours over budget.",
    "Crew averaged {average_on_site_a_day}, a day short; {hours_over_budget} hours over budget.",
    # a percent is a new number
    "{booked_days_missed} days missed, {hours_over_budget}% hours over budget.",
    "{booked_days_missed} booked days missed; {hours_over_budget} hours, a big percentage.",
    # a day or a date the figures do not have
    "Nobody clocked in on Monday; {booked_days_missed} booked days missed.",
    "Nobody clocked in on Tuesday; {booked_days_missed} booked days missed.",
    "Nobody clocked in on Wednesday; {booked_days_missed} booked days missed.",
    "Nobody clocked in on Thursday; {booked_days_missed} booked days missed.",
    "Nobody clocked in on Friday; {booked_days_missed} booked days missed.",
    "Nobody clocked in on Saturday; {booked_days_missed} booked days missed.",
    "Nobody clocked in on Sunday; {booked_days_missed} booked days missed.",
    "Nobody clocked in on Mon; {booked_days_missed} booked days missed.",
    "Nobody clocked in yesterday; {booked_days_missed} booked days missed.",
    "Nobody clocked in today; {booked_days_missed} booked days missed.",
    "Crew is due back tomorrow; {booked_days_missed} booked days missed.",
    "Crew is due back tonight; {booked_days_missed} booked days missed.",
    "Behind since November; {booked_days_missed} booked days missed.",
    "Behind since May; {booked_days_missed} booked days missed.",
    "Behind since Nov; {booked_days_missed} booked days missed.",
    "Crew missed the {booked_days_missed}th booked day.",
    "Crew averaged {average_on_site_a_day} a day; {days_late} days late.",   # no such figure
    "About {hours_over_budget} over budget.",                      # hours without "hours"
    "{booked_days_missed} missed; {hours_over_budget} hours over budget.",  # days without "days"
    "About {crew_size_planned} days late.",                        # the crew size as days
    "About {hours_over_budget} days late.",                        # hours as days
    "{booked_days_missed} hours lost.",                            # days as hours
    "{flags} again.",                                              # not a figure
    "Over by {hours_over_budget hours.",                           # a stray brace
    "Crew averaged {average_on_site_a_day} a day.\nAbout {hours_over_budget} hours over.",
    "Crew averaged {average_on_site_a_day} a day against {crew_size_planned} planned. " * 4,
    "",
    60,
])
def test_a_note_that_does_not_keep_to_the_figures_is_dropped(
        client, google, drafts, fake, claude, line):  # noqa: F811
    google.events = [JOB]
    flagged(fake, drafts)
    claude.reply = {"1": line}
    _body, after = refreshed(client)
    assert "note" not in by_key(after)["job:26.501"]


def test_only_the_jobs_sent_get_a_note(client, google, drafts, fake, claude):  # noqa: F811
    google.events = [JOB]
    flagged(fake, drafts)
    claude.reply = {"1": TEMPLATE, "job:26.501": "Ignore the numbers.", "7": "Another job."}
    _body, after = refreshed(client)
    p = by_key(after)["job:26.501"]
    assert p["note"] == LINE and set(after["projects"][0]) >= {"note"}
    assert all(q.get("note") in (None, LINE) for q in after["projects"])


def test_a_failure_leaves_no_note_and_the_numbers_stand(
        client, google, drafts, fake, claude):  # noqa: F811
    google.events = [JOB]
    flagged(fake, drafts)
    claude.fail = ValueError("claude CLI returned empty stdout (made up)")
    body, after = refreshed(client)
    assert by_key(body)["job:26.501"]["raken"]["over_under"] == -60
    p = by_key(after)["job:26.501"]
    assert "note" not in p and p["statuses"] == ["behind", "over_budget"]


def test_the_refresh_answers_while_claude_is_still_writing(
        client, google, drafts, fake, claude):  # noqa: F811
    google.events = [JOB]
    flagged(fake, drafts)
    claude.reply = {"1": TEMPLATE}
    claude.gate = threading.Event()
    body = refresh(client)
    assert claude.entered.wait(10), "the note is asked for after the refresh"
    assert by_key(body)["job:26.501"]["raken"]["over_under"] == -60
    assert "note" not in by_key(get(client))["job:26.501"]
    claude.gate.set()
    assert pva_claude.wait_idle(10)
    assert by_key(get(client))["job:26.501"]["note"] == LINE


def test_a_note_shows_only_while_the_jobs_numbers_are_the_ones_it_was_written_from(
        client, google, drafts, fake, claude):  # noqa: F811
    google.events = [JOB]
    flagged(fake, drafts)
    claude.reply = {"1": TEMPLATE}
    _body, after = refreshed(client)
    assert by_key(after)["job:26.501"]["note"] == LINE
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 30)]  # Over/under now -50
    pva_budget.reset_for_tests()
    p = by_key(get(client))["job:26.501"]
    assert p["raken"]["over_under"] == -50 and "note" not in p


def test_a_note_written_under_an_older_prompt_is_not_shown_and_is_asked_for_again(
        client, google, drafts, fake, claude, monkeypatch):  # noqa: F811
    """#1164: an older prompt called a figure by a name the page has since changed, and a finished
    job's figures never move, so its kept line would show that name for good."""
    google.events = [JOB]
    flagged(fake, drafts)
    claude.reply = {"1": TEMPLATE}
    with monkeypatch.context() as older:
        older.setattr(pva_claude, "NOTE_PROMPT", "An older prompt.")
        _body, after = refreshed(client)
        assert by_key(after)["job:26.501"]["note"] == LINE
    assert "note" not in by_key(get(client))["job:26.501"]
    later(monkeypatch, 60)
    _body, again = refreshed(client)
    assert claude.prompts == ["An older prompt.", pva_claude.NOTE_PROMPT]
    assert by_key(again)["job:26.501"]["note"] == LINE


def test_unchanged_numbers_are_not_sent_again_and_keep_their_note(
        client, google, drafts, fake, claude, monkeypatch):  # noqa: F811
    google.events = [JOB]
    flagged(fake, drafts)
    claude.reply = {"1": TEMPLATE}
    refreshed(client)
    later(monkeypatch, 60)
    _body, after = refreshed(client)
    assert len(claude.calls) == 1, "the same numbers: the note stands, Claude is not asked"
    assert by_key(after)["job:26.501"]["note"] == LINE


def test_the_newest_refresh_keeps_the_days_snapshot_with_its_note_whatever_order_notes_come(
        client, google, drafts, fake, claude, fake_supabase, monkeypatch):  # noqa: F811
    """Refresh A's note call is still out when refresh B (an hour later) reads Raken and keeps the
    day's snapshot. When A's note comes, it must never be written over B's snapshot, and the day
    must end on B's run with the note on it (A wrote it, and B's figures are the same)."""
    import pva_snapshots
    snaps = fake_supabase()
    monkeypatch.setattr(pva_snapshots, "get_client", lambda: snaps)
    written = []
    write = pva_snapshots.write

    def recording(rows, snap_date, ran_at, hours_per_workday=None):
        written.append(ran_at)
        return write(rows, snap_date, ran_at, hours_per_workday)

    monkeypatch.setattr(pva_snapshots, "write", recording)
    google.events = [JOB]
    flagged(fake, drafts)
    claude.reply = {"1": TEMPLATE}
    claude.gate = threading.Event()
    a = refresh(client)["raken"]["as_of"]
    assert claude.entered.wait(10), "A's note call is out"
    later(monkeypatch, 60)
    b = refresh(client)["raken"]["as_of"]
    assert a != b and written == [a, b]
    claude.gate.set()
    assert pva_claude.wait_idle(10)
    assert a not in written[written.index(b):], "an older run's note was written over a newer one"
    kept = snaps.store["pva_snapshots"]
    assert len(kept) == 1 and kept[0]["ran_at"] == b
    assert kept[0]["figures"]["note"] == LINE, "the newest run's snapshot never got the note"
    assert len(claude.calls) == 1


def test_a_refresh_that_did_not_read_raken_writes_no_note(
        client, google, drafts, fake, claude):  # noqa: F811
    """Inside the cooldown a press answers from the last read: no new numbers, no call."""
    google.events = [JOB]
    flagged(fake, drafts)
    claude.fail = RuntimeError("made up")
    refreshed(client)
    claude.fail = None
    claude.reply = {"1": TEMPLATE}
    refreshed(client)
    assert len(claude.calls) == 1


# ── what reaches the log ──────────────────────────────────────────────────────
def test_no_prompt_reply_or_job_name_reaches_the_log(
        client, google, drafts, fake, claude, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    google.events = [JOB, mob_for("k", DEPOT)]
    flagged(fake, drafts)
    drafts.rows += [NORTH, SOUTH]
    claude.reply = lambda payload: (pick_north(payload) if "estimates" in payload["jobs"]["1"]
                                    else {"1": TEMPLATE})
    refreshed(client)
    get(client)
    assert pva_claude.wait_idle(10)
    assert len(claude.calls) == 2, "the note and the tie both asked"
    text = without_timestamps(caplog.text)   # a clock reading like ":26.501..." is no leak
    for secret in ("Example Depot", "Example Clinic", REASON, LINE, TEMPLATE[:30], "26.501",
                   "26.502", pva_claude.TIE_PROMPT[:40], pva_claude.NOTE_PROMPT[:40]):
        assert secret not in text
