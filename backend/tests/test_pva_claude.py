"""Project Analytics, Claude's two helps (#880, spec #875), THROUGH THE HTTP API with a FAKE runner.

"The AI explains, but we have a mathematical formula that keeps it consistent." Claude never
changes a number (backend/pva_claude.py). Its tie-break between estimates has no tests here: budgets
come from Raken now (#1165), so no tie arises, and the code goes with pva_budget.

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

import pva_claude
from _log_text import without_timestamps
from test_pva_budget import drafts, mob_for  # noqa: F401
from test_raken_actuals import (budgeted, JOB, _clean, by_key, card, client, fake, get, google,  # noqa: F401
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
    fake.budgeted = budgeted(("26.501", 20))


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
    are Booked hours and Raken's budget for the whole job is the Budgeted hours, in Claude's words too, and
    the old heading is one of the names it must never use."""
    p = pva_claude.NOTE_PROMPT
    assert "{planned_hours_so_far} the Booked hours," in p
    assert "{budgeted_hours} the Budgeted hours (Raken's budget for the whole job)" in p
    assert "Projected total hours are above the Budgeted hours." in p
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
    fake.budgeted = budgeted(("26.501", 20))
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
    fake.budgeted = budgeted(("26.501", 20))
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
        client, google, drafts, fake, claude, monkeypatch):  # noqa: F811
    google.events = [JOB]
    flagged(fake, drafts)
    claude.reply = {"1": TEMPLATE}
    _body, after = refreshed(client)
    assert by_key(after)["job:26.501"]["note"] == LINE
    fake.budgeted = budgeted(("26.501", 30))  # Over/under now -50
    claude.fail = ValueError("made up")          # so no newer line replaces the old one
    later(monkeypatch, 60)
    _body, again = refreshed(client)
    p = by_key(again)["job:26.501"]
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
    google.events = [JOB]
    flagged(fake, drafts)
    claude.reply = {"1": TEMPLATE}
    refreshed(client)
    get(client)
    assert pva_claude.wait_idle(10)
    assert len(claude.calls) == 1, "the note was asked for"
    text = without_timestamps(caplog.text)   # a clock reading like ":26.501..." is no leak
    for secret in ("Example Clinic", LINE, TEMPLATE[:30], "26.501",
                   pva_claude.NOTE_PROMPT[:40]):
        assert secret not in text
