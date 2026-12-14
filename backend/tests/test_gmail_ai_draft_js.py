"""AI draft email on a Project's Follow-up tab (frontend/js/gmail-connect.js, #958).

Run under node with the fake page of test_gmail_write_email_js.py (a body, the Follow-up tab's Gmail
slot, fetch). What a person must see:

  * "AI draft email" beside "Write email" on a sent Proposal, off with the same reasons (Gmail not
    connected, the portal not responding, nobody to write to), absent on the unsent drawer;
  * pressing it says Claude is writing, then opens the same pop-up as Write email, titled "AI draft
    email", filled with Claude's subject and body, To every contact;
  * saving that pop-up asks for the "AI draft saved to Gmail" history line (source "ai"); Write email
    still saves as before;
  * Claude failing, or the budget spent, says so in plain words and opens nothing.

Made-up addresses only; this repo is public. Skipped when node isn't installed.
"""
import json

import pytest

from test_gmail_write_email_js import (CONNECTED, CTX, DOWN, NOT_YET, PID, PRIMARY, SITE, run,  # noqa: F401
                                       status_answer)

CLAUDE_FAILED = "Claude couldn't write the email just now. Try again in a minute, or write it yourself."
TOO_MANY = "That's a lot of AI drafts in a few minutes. Wait a minute and try again."
WROTE = {"status": 200, "body": {"ok": True, "draft": {
    "subject": "Maple Street Warehouse floor",
    "body": "Hi Dana,\n\nThanks for taking a look.\n\n[Link to your proposal]"}}}


def slot(status, ctx=CTX):
    return run("""
(async () => {
  const w = world({ responses: %s });
  const g = await G.boot(w.env);
  out(read(g.slotHtml(%s, %s)));
})();
""" % (json.dumps(status_answer(status)), json.dumps(PID), json.dumps(ctx)))


def by_act(got, act):
    return [b for b in got["buttons"] if b["act"] == act]


def test_ai_draft_email_sits_beside_write_email_and_can_be_pressed():
    got = slot(CONNECTED)
    assert [b["text"] for b in got["buttons"]] == ["AI draft email", "Write email", "Disconnect Gmail"]
    [ai] = by_act(got, "ai")
    assert ai["disabled"] is False


@pytest.mark.parametrize("status,ctx,why", [
    (NOT_YET, CTX, "Connect Gmail first."),  # said once, by the block's state line
    (CONNECTED, dict(CTX, down=DOWN), DOWN),
    (CONNECTED, dict(CTX, to=[]), "This Proposal has no contact with an email address."),
], ids=["not_connected", "portal_down", "no_contact"])
def test_ai_draft_email_is_off_for_the_same_reasons_as_write_email(status, ctx, why):
    got = slot(status, ctx)
    [ai] = by_act(got, "ai")
    assert ai["disabled"] is True and ai["tip"] == why and ai["aria"] == "AI draft email, " + why
    said = 'Gmail is not connected. Connect it with the Gmail button at the top, beside the close button.' if why == "Connect Gmail first." else why
    assert got["notes"].count(said) == 1, "the reason is said once, for both buttons"


def test_the_unsent_drawer_has_no_ai_draft_email():
    got = run("""
(async () => {
  const w = world({ responses: %s });
  const g = await G.boot(w.env);
  out(read(g.slotHtml("notsent")));
})();
""" % json.dumps(status_answer(CONNECTED)))
    assert by_act(got, "ai") == []


def pressed(answer, extra=""):
    """Press AI draft email on PID with the server answering `answer`."""
    responses = dict(status_answer(CONNECTED), **{"POST /api/gmail/ai-draft": answer})
    return run("""
(async () => {
  const w = world({ responses: %s });
  const g = await G.boot(w.env);
  w.slot.innerHTML = g.slotHtml(%s, %s);
  // The slot as the browser holds it: the block slotHtml drew, with its data-gmail-pid.
  const shown = () => w.els["fu-gmail"];
  shown().dataset = { gmailPid: %s };
  const waiting = press(w, g, "ai", %s);
  const during = read(shown().innerHTML);
  await waiting;
  const box = w.els["gm-compose"];
  %s
  out({ during, after: read(shown().innerHTML), calls: w.calls,
        box: box ? box.innerHTML : null,
        subject: box ? w.els["gm-c-subject"].value : null, body: box ? w.els["gm-c-body"].value : null,
        composing: g.state().composing, extra: typeof EXTRA === "undefined" ? null : EXTRA });
})();
""" % (json.dumps(responses), json.dumps(PID), json.dumps(CTX), json.dumps(PID), json.dumps(PID), extra))


def test_pressing_it_says_claude_is_writing_then_opens_the_pop_up_filled():
    got = pressed(WROTE)
    [busy] = by_act(got["during"], "ai")
    assert busy["text"] == "Claude is writing…" and busy["disabled"] is True
    [post] = [c for c in got["calls"] if c["method"] == "POST"]
    assert post["url"] == "/api/gmail/ai-draft" and post["body"] == {"proposal_id": PID}
    assert "AI draft email" in got["box"], "the pop-up is titled AI draft email"
    assert "%s, %s" % (PRIMARY, SITE) in got["box"], "To every contact, primary first"
    assert got["subject"] == "Maple Street Warehouse floor"
    assert got["body"] == "Hi Dana,\n\nThanks for taking a look.\n\n[Link to your proposal]"
    assert got["composing"] == PID
    [ai] = by_act(got["after"], "ai")
    assert ai["text"] == "AI draft email" and ai["disabled"] is False


def test_saving_an_ai_draft_asks_for_the_ai_history_line():
    got = pressed(WROTE, """
  w.els["gm-c-body"].value = "Hi Dana,\\n\\nEdited by me.\\n\\n[Link to your proposal]";
  await press(w, g, "save");
  const EXTRA = w.calls.filter((c) => c.url === "/api/gmail/draft").map((c) => c.body);
""")
    assert got["extra"] == [{"proposal_id": PID, "subject": "Maple Street Warehouse floor",
                             "body": "Hi Dana,\n\nEdited by me.\n\n[Link to your proposal]", "source": "ai"}]


def test_write_email_after_an_ai_draft_saves_as_a_written_email():
    got = pressed(WROTE, """
  press(w, g, "close");
  press(w, g, "write", %s);
  await press(w, g, "save");
  const EXTRA = w.calls.filter((c) => c.url === "/api/gmail/draft").map((c) => c.body);
""" % json.dumps(PID))
    [saved] = got["extra"]
    assert "source" not in saved and saved["subject"] == "Maple Street Warehouse"


@pytest.mark.parametrize("answer,words", [
    ({"status": 503, "body": {"ok": False, "message": CLAUDE_FAILED}}, CLAUDE_FAILED),
    ({"status": 429, "body": {"ok": False, "message": TOO_MANY}}, TOO_MANY),
    ("throw", "Couldn't reach the server."),
], ids=["claude_failed", "over_the_limit", "offline"])
def test_a_draft_claude_could_not_write_says_why_and_opens_nothing(answer, words):
    got = pressed(answer)
    assert got["box"] is None and got["composing"] is None
    assert words in got["after"]["notes"]
    [ai] = by_act(got["after"], "ai")
    assert ai["disabled"] is False, "it can be pressed again"
    assert not [c for c in got["calls"] if c["url"] == "/api/gmail/draft"], "nothing is saved"


OTHER = "prop-9a40"
OTHER_CTX = {"project": "Lab Annex", "to": ["omar@lab.example.com"]}
READY = "Claude's draft for Maple Street Warehouse is ready. Press AI draft email to open it."


@pytest.mark.parametrize("away", ["another_project", "drawer_closed"])
def test_a_draft_that_comes_back_after_the_person_moved_on_waits_for_its_own_project(away):
    """Claude can take most of a minute. A draft for Maple Street must never pop up over another
    Project's drawer (its To line and its save are Maple Street's), nor over no drawer at all."""
    responses = dict(status_answer(CONNECTED), **{"POST /api/gmail/ai-draft": WROTE})
    leave = ("""w.slot.innerHTML = g.slotHtml(%s, %s);
  w.els["fu-gmail"].dataset = { gmailPid: %s };""" % (json.dumps(OTHER), json.dumps(OTHER_CTX), json.dumps(OTHER))
             if away == "another_project" else 'delete w.els["fu-gmail"];')
    got = run("""
(async () => {
  const w = world({ responses: %s });
  const g = await G.boot(w.env);
  const show = (pid, ctx) => {
    w.slot.innerHTML = g.slotHtml(pid, ctx);
    w.els["fu-gmail"].dataset = { gmailPid: pid };
    return read(w.slot.innerHTML);              // the tab as the drawer just drew it
  };
  show(%s, %s);
  const waiting = press(w, g, "ai", %s);
  %s
  await waiting;
  const away = { box: !!w.els["gm-compose"],
                 slot: w.els["fu-gmail"] ? read(w.els["fu-gmail"].innerHTML) : null };
  const back = show(%s, %s);
  await press(w, g, "ai", %s);
  const box = w.els["gm-compose"];
  out({ away, back, box: box ? box.innerHTML : null,
        subject: box ? w.els["gm-c-subject"].value : null, body: box ? w.els["gm-c-body"].value : null,
        asked: w.calls.filter((c) => c.url === "/api/gmail/ai-draft").length });
})();
""" % (json.dumps(responses), json.dumps(PID), json.dumps(CTX), json.dumps(PID), leave,
       json.dumps(PID), json.dumps(CTX), json.dumps(PID)))
    assert got["away"]["box"] is False, "no pop-up while the drawer is elsewhere"
    if got["away"]["slot"] is not None:
        assert READY not in got["away"]["slot"]["notes"], "Lab Annex's tab says nothing about Maple Street"
    assert READY in got["back"]["notes"], "back on Maple Street, the line says the draft is ready"
    assert got["subject"] == "Maple Street Warehouse floor"
    assert got["body"] == "Hi Dana,\n\nThanks for taking a look.\n\n[Link to your proposal]"
    assert "%s, %s" % (PRIMARY, SITE) in got["box"]
    assert got["asked"] == 1, "the waiting draft opens without asking Claude again"


def test_an_ai_draft_while_not_connected_asks_nothing():
    got = run("""
(async () => {
  const w = world({ responses: %s });
  const g = await G.boot(w.env);
  w.slot.innerHTML = g.slotHtml(%s, %s);
  await press(w, g, "ai", %s);
  out({ box: !!w.els["gm-compose"], posts: w.calls.filter((c) => c.method === "POST").length });
})();
""" % (json.dumps(status_answer(NOT_YET)), json.dumps(PID), json.dumps(CTX), json.dumps(PID)))
    assert got == {"box": False, "posts": 0}
