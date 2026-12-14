"""The Follow-up tab's "automatic emails are done" note (#959, spec #955).

Once the current step's two automatic emails have both gone, the Follow-up tab of a sent Proposal
says "The automatic emails are done for this step. Draft the next one with AI." It is the in-tool
version of the "Tell the estimator" email. The browser works it out from what the tab already has:
the follow-up log, the status, the automation switch and the opens. No portal change.

Executed, not grepped: every case is a real paint of the drawer by the lifted renderDetail (see
js/drawer-render-harness.js, the "#959" block), on a board row shaped like the pipeline's, and
what is checked is the text a person reads on the Follow-up tab.

Both boards: Direct Projects and GC Projects are the same portal.html, painted by the same
renderDetail, so one paint covers both. The note reads neither the board (PIPELINE) nor the row's
audience. The harness does not lift PIPELINE, so if the note ever started reading it, every case
here would fail with a ReferenceError rather than pass on the Direct board alone.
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


# ── how it looks ─────────────────────────────────────────────────────────────────────────────
PORTAL_HTML = FRONTEND / "portal.html"


def _colour_that_wins(classes: set) -> str:
    """The `color` a paragraph carrying exactly these classes is painted in, by portal.html's sheet.

    Weight first, source order only as the tie-break, which is how the cascade resolves (see
    test_chat_tab_cascade.py for the time a later-in-the-file check passed while the browser
    painted the other colour). Only plain class selectors are weighed: the note sits directly in
    the Follow-up panel, under none of the descendant rules (.fu-log .note, .why .note ...)."""
    css = re.sub(r"/\*.*?\*/", "", PORTAL_HTML.read_text(encoding="utf-8"), flags=re.S)
    css = css[css.index("<style>"):css.index("</style>")]
    best = None
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        colour = re.search(r"(?:^|;)\s*color\s*:\s*([^;]+)", m.group(2))
        if not colour:
            continue
        for sel in (s.strip() for s in m.group(1).split(",")):
            if not re.fullmatch(r"(\.[\w-]+)+", sel):
                continue
            needs = set(re.findall(r"\.([\w-]+)", sel))
            if needs <= classes:
                weight = (len(needs), m.start())
                if best is None or weight > best[0]:
                    best = (weight, colour.group(1).strip())
    assert best, "nothing in portal.html colours %s" % sorted(classes)
    return best[1]


def test_the_note_reads_in_full_ink_not_the_grey_of_every_other_note(cases):
    """The tool has stopped chasing and it is the estimator's turn, so the line must not look like
    the panel's muted small print. It is a `.note`, and `.note` is the grey (--ink-v)."""
    m = re.search(r'<p class="([^"]*)"[^>]*>' + re.escape(NOTE), cases["notOpenedBoth"])
    assert m, "the note is not a paragraph of its own"
    assert _colour_that_wins(set(m.group(1).split())) == "var(--ink)"


def test_the_follow_up_tab_notice_reads_in_full_ink_too():
    """The sentence an action leaves behind (`<p class="note fu-notice">`) had the same tie with
    `.note` and lost it the same way. Its warning tint must still win over the ink."""
    assert _colour_that_wins({"note", "fu-notice"}) == "var(--ink)"
    assert _colour_that_wins({"note", "fu-notice", "is-warn"}) == "#8a5a00"


def test_the_note_is_styled_rather_than_bare_text(cases):
    """Every class on the note has a rule in the page's stylesheet (both boards are portal.html)."""
    from test_drawer_renders import _defined_classes  # noqa: PLC0415
    html = cases["notOpenedBoth"]
    m = re.search(r'<p class="([^"]*)"[^>]*>' + re.escape(NOTE), html)
    assert m, "the note is not a paragraph of its own"
    missing = sorted(set(m.group(1).split()) - _defined_classes())
    assert not missing, "the note uses classes nothing styles: %s" % missing
