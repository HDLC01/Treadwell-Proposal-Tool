"""The follow-up tab for a project of several scopes: the decision after one scope is approved.

The portal (2026-10-24, Hanz's decisions 2, 6-9) chases a project of several separately-priced
scopes as ONE project. Its follow-up task lists every scope it covers and shows on every scope's
drawer; when one scope is approved, the chase on the others stops and a "Decide the other scopes"
task asks a person to close them as lost, leave them, or keep chasing them. Nothing is ever closed
without a tick, a reason and a note.

EXECUTED, not read: backend/tests/js/group-followup-harness.js runs the real followupTaskHtml,
followupDecisionHtml, wireFuDecision, fuDecide and fuSettle out of portal.js with only the network,
the dialog and the repaint stubbed. Since 2026-10-28 the worker emails the customer itself, so the
decision is the only follow-up task the drawer draws. The bell half is the portal's outbox since #975
(each "Decide the other scopes" reminder is its own row): test_bell_questions_chasing.py.
"""
import json
import pathlib
import re
import shutil
import subprocess
import pytest

import main

ROOT = pathlib.Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
JS = pathlib.Path(__file__).resolve().parent / "js"
HARNESS = JS / "group-followup-harness.js"


@pytest.fixture(scope="module")
def out():
    if shutil.which("node") is None:
        pytest.skip("node is not installed")
    proc = subprocess.run(["node", str(HARNESS), str(FRONTEND)], capture_output=True, text=True,
                          encoding="utf-8", timeout=120)
    assert proc.returncode == 0, "the harness itself failed:\n" + proc.stderr
    data = json.loads(proc.stdout.strip().splitlines()[-1])
    assert not data["errors"], data["errors"]
    return data


@pytest.fixture(scope="module")
def dec(out):
    return out["decision"]


def _text(html: str) -> str:
    s = re.sub(r"<[^<>]*>", " ", html)
    for ent, ch in (("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&#39;", "'"), ("&amp;", "&")):
        s = s.replace(ent, ch)
    return re.sub(r"\s+", " ", s).strip()


# ── a cadence reminder is not a task any more ───────────────────────────────────
@pytest.mark.parametrize("shape", ["summary", "sending", "deposit", "view", "group", "none"])
def test_a_cadence_reminder_task_draws_no_card(out, shape):
    """Hanz, 2026-10-28: "the follow ups should be a follow up email to the customer okay?" The
    portal's worker emails the customer itself again, so a reminder task row left over from the
    remind-only weeks (any shape the pipeline serves: the compact summary, a send in flight, the
    deposit stage, the full view with null group keys, a scope group's project reminder) draws
    NOTHING: a Send button beside an email the worker sends on its own would be a double email.

    Mutation: let followupTaskHtml fall through to a card for a non-decision task and every shape
    here fails."""
    assert out["reminders"][shape] == "", out["reminders"][shape][:300]


# ── the decision card ─────────────────────────────────────────────────────────
def test_the_decision_card_names_the_approved_scope_and_lists_the_others(dec):
    text = _text(dec["html"])
    assert text.startswith("Decide the other scopes Breakroom was approved - it is now the project.")
    assert ("Follow-up emails about the other scopes of Acme Labs have stopped, and nothing has been "
            "closed." in text)
    assert dec["boxes"] == [{"id": "s2", "disabled": False}, {"id": "s3", "disabled": False},
                            {"id": "s4", "disabled": True}], "a scope approved since is tickable"
    assert " checked" not in dec["html"], "a scope is ticked before anybody ticked it"
    assert re.search(r'id="fu-dec-close" disabled', dec["html"]), "close starts enabled"


def test_a_decision_task_offers_no_email_and_fetches_no_draft(dec):
    """The portal answers 409 decision_task to send, skip, called and snooze."""
    for el_id in ("fu-task", "fu-compose", "fu-send", "fu-skip", "fu-called", "fu-snooze"):
        assert 'id="%s"' % el_id not in dec["html"], el_id
    assert dec["draftRequests"] == []


def test_the_reasons_are_the_apps_own_close_out_answers_that_close(dec):
    """Kyle's list, from crm-core's CLOSE_CHOICES: the six that close plus `other`, in his order.
    The two hold answers do not close anything and the portal refuses them here."""
    offered = [r for r in dec["reasons"] if r]
    assert dec["reasons"][0] == "", "a reason is pre-selected"
    assert offered == ["not_low_bid", "no_response", "to_rebid", "different_gc", "gc_schedule",
                       "canceled", "other"]
    assert set(offered) <= set(main.LOST_REASONS)
    assert not set(offered) & set(main.HOLD_REASONS)


def test_close_is_enabled_only_with_a_tick_a_reason_and_a_note(dec):
    assert dec["steps"] == {"start": True, "ticked": True, "reason": True, "blankNote": True,
                            "all": False, "unticked": True, "onlyApprovedTicked": True,
                            "noReason": True}


def test_a_stale_enable_still_refuses_on_the_page(dec):
    got = dec["pressedNotReady"]
    assert got["requests"] == [] and got["asked"] == 0
    assert got["alert"] == {"text": "Pick why they were lost first.", "err": True}


def test_close_asks_through_the_apps_dialog_and_a_no_sends_nothing(dec):
    got = dec["closeDeclined"]
    assert got["requests"] == []
    assert len(got["asked"]) == 1
    asked = got["asked"][0]
    assert asked["name"] == "Lab 1" and asked["title"] == "Close these scopes as lost?"


def test_close_sends_exactly_the_ticked_scopes_the_reason_and_the_note(dec):
    got = dec["close"]
    assert got["requests"] == [{
        "path": "/api/portal/followup-task/d-1/scope-decision", "method": "POST",
        "body": {"action": "close", "scope_ids": ["s2", "s3"], "reason": "not_low_bid",
                 "note": "They went with the lab floors only"}}]
    assert got["asked"][0]["name"] == "Lab 1, Lab 2"
    # The portal skipped one (approved since): said, as a warning, and the card goes.
    assert got["notice"]["text"] == ("Closed as lost: Lab 1. Left open, because they were approved "
                                     "or closed since: Lab 2.")
    assert got["notice"]["warn"] is True
    assert got["rowTask"] is None and got["reloaded"] == 1


@pytest.mark.parametrize("action,said", [
    ("leave", "Left as they are. Their follow-up emails stay off."),
    ("keep", "Follow-up emails start again for every scope that is still open."),
])
def test_leave_and_keep_close_nothing_and_ask_nothing(dec, action, said):
    got = dec[action]
    assert got["requests"] == [{"path": "/api/portal/followup-task/d-1/scope-decision",
                                "method": "POST", "body": {"action": action, "scope_ids": []}}]
    assert got["asked"] == 0
    assert got["notice"]["text"].startswith(said)
    assert got["rowTask"] is None


def test_keep_says_when_the_portal_could_not_record_it(dec):
    assert dec["keep"]["notice"]["warn"] is True
    assert "could not record it" in dec["keep"]["notice"]["text"]


def test_keep_explains_itself_in_one_plain_sentence(dec):
    """"One interval from now" went with the interval (2026-10-28): nothing repeats any more."""
    assert "Follow-up emails start again for every scope that is still open." in _text(dec["html"])
    assert "interval" not in _text(dec["html"])


@pytest.mark.parametrize("name,said", [
    ("scopeNotOpen", "Nothing was closed: Lab 2 is no longer open (approved or closed since). "
                     "Untick it and try again."),
    ("scopesNotOpen", "Nothing was closed: Lab 1, Lab 2 are no longer open (approved or closed "
                      "since). Untick them and try again."),
    ("invalidReason", "Nothing was closed: pick why they were lost."),
    ("noteRequired", "Nothing was closed: write a note saying why."),
    ("noScopes", "Nothing was closed: tick at least one scope."),
    ("unknownScope", "Nothing was closed: a ticked scope is no longer part of this decision. "
                     "Reload the page and try again."),
    ("portalDown", "The portal could not be reached, so nothing changed. Try again."),
])
def test_a_refusal_is_a_plain_sentence_and_the_card_stays(dec, name, said):
    got = dec["refusals"][name]
    assert got["alert"] == {"text": said, "err": True}
    assert got["stillThere"] and got["buttonBack"] and got["reloaded"] == 0


def test_an_answer_somebody_else_gave_takes_the_card_away(dec):
    got = dec["alreadyDecided"]
    assert got["rowTask"] is None
    assert got["notice"]["text"] == "Somebody already answered this, so nothing changed."


def test_no_network_keeps_the_card(dec):
    assert dec["offline"] == {"alert": {"text": "Could not reach the server, so nothing changed. "
                                                 "Try again.", "err": True}, "stillThere": True}


def test_every_id_the_decision_wiring_reaches_for_was_rendered(dec):
    missing = [l["id"] for l in dec["lookups"] if not l["present"]]
    assert dec["lookups"] and not missing, missing


def test_every_class_the_decision_card_emits_is_styled(out, dec):
    css = (FRONTEND / "portal.html").read_text(encoding="utf-8")
    css = css[css.index("<style>"):css.index("</style>")]
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    auth = re.sub(r"/\*.*?\*/", "", (FRONTEND / "auth.js").read_text(encoding="utf-8"), flags=re.S)
    defined = set(re.findall(r"\.(-?[_a-zA-Z][\w-]*)", css + auth))
    emitted = {c for g in re.findall(r'class="([^"]*)"', dec["html"])
               for c in g.split() if c}
    assert not sorted(emitted - defined), sorted(emitted - defined)


# ── the Follow-ups page's words ────────────────────────────────────────────────
def test_the_follow_ups_page_names_what_the_group_surface_writes(out):
    assert out["sentLog"] == {"staff_followup_due": "Told the team: a follow-up is due",
                              "staff_scope_decision": "Told the team: decide the other scopes",
                              "scope_decision": "Decide the other scopes",
                              "resume": "Kept chasing the other scopes"}

