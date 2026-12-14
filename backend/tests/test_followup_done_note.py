"""The Follow-up tab's "automatic emails are done" note (#959, spec #955).

Once the current step's two automatic emails have both gone, the Follow-up tab of a sent Proposal
says "The automatic emails are done for this step. Draft the next one with AI." It is the in-tool
version of the "Tell the estimator" email. The browser works it out from what the tab already has:
the follow-up log, the status, the automation switch and the opens. No portal change.

Executed, not grepped: every case is a real paint of the drawer by the lifted renderDetail (see
js/drawer-render-harness.js, the "#959" block), on a board row shaped like the pipeline's, and
what is checked is the text a person reads on the Follow-up tab.
"""
import json
import pathlib
import re
import shutil
import subprocess

import pytest

FRONTEND = pathlib.Path(__file__).resolve().parents[2] / "frontend"
HARNESS = pathlib.Path(__file__).resolve().parent / "js" / "drawer-render-harness.js"

NOTE = "The automatic emails are done for this step. Draft the next one with AI."


@pytest.fixture(scope="module")
def cases():
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    proc = subprocess.run(["node", str(HARNESS), str(FRONTEND)],
                          capture_output=True, text=True, encoding="utf-8", timeout=180)
    assert proc.returncode == 0, "the harness itself failed:\n" + proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert "doneNote" not in out["errors"], out["errors"].get("doneNote")
    return out["doneNote"]


def followup_tab(html: str) -> str:
    """What a person reads on the Follow-up tab: its panel, tags stripped, spaces collapsed."""
    i = html.index('id="dpanel-followup"')
    j = html.find('class="dpanel"', i)
    return " ".join(re.sub(r"<[^>]*>", " ", html[i:j if j != -1 else len(html)]).split())


def shows_note(cases, name: str) -> bool:
    return NOTE in followup_tab(cases[name])


# ── after the step's 2nd automatic email, and not before ─────────────────────────────────────
def test_not_opened_step_after_one_email_has_no_note(cases):
    assert not shows_note(cases, "notOpenedFirstOnly")


def test_not_opened_step_after_both_emails_shows_the_note(cases):
    assert shows_note(cases, "notOpenedBoth")


def test_opened_step_after_one_email_has_no_note(cases):
    assert not shows_note(cases, "openedFirstOnly")


def test_opened_step_after_both_emails_shows_the_note(cases):
    assert shows_note(cases, "openedBoth")


def test_the_note_shows_once(cases):
    assert followup_tab(cases["openedBoth"]).count(NOTE) == 1


def test_a_saved_gmail_draft_does_not_take_the_note_away(cases):
    """A saved draft is logged as a note. It is not one of the automatic emails and starts no step."""
    assert shows_note(cases, "openedBothThenDraftNote")


# ── it goes away when a new step starts, or the Scope is closed ─────────────────────────────
@pytest.mark.parametrize("name", ["openedAfterBoth", "openedAfterBothRowStamp"])
def test_customer_opening_it_after_the_not_opened_emails_starts_a_new_step(cases, name):
    assert not shows_note(cases, name)


def test_a_revision_sent_after_the_emails_starts_a_new_step(cases):
    assert not shows_note(cases, "revisedAfterBoth")


@pytest.mark.parametrize("name", ["approved", "lost", "onHold"])
def test_an_approved_lost_or_held_scope_has_no_note(cases, name):
    assert not shows_note(cases, name)


# ── not when the 2nd email never went ────────────────────────────────────────────────────────
@pytest.mark.parametrize("name", ["secondSkipped", "secondSwitchedOff"])
def test_no_note_when_the_second_email_was_skipped_or_switched_off(cases, name):
    assert not shows_note(cases, name)


def test_no_note_when_automation_is_off(cases):
    assert not shows_note(cases, "automationOff")


# ── both boards ──────────────────────────────────────────────────────────────────────────────
def test_the_gc_board_says_the_same_words(cases):
    assert shows_note(cases, "gcBoard")
    assert shows_note(cases, "notOpenedBoth")


def test_the_note_is_styled_rather_than_bare_text(cases):
    """Every class on the note has a rule in the page's stylesheet (both boards are portal.html)."""
    from test_drawer_renders import _defined_classes  # noqa: PLC0415
    html = cases["notOpenedBoth"]
    m = re.search(r'<p class="([^"]*)"[^>]*>' + re.escape(NOTE), html)
    assert m, "the note is not a paragraph of its own"
    missing = sorted(set(m.group(1).split()) - _defined_classes())
    assert not missing, "the note uses classes nothing styles: %s" % missing
