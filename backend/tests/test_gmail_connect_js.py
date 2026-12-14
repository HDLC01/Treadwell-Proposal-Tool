"""The Gmail button (frontend/js/gmail-connect.js, #956), in the drawer's head beside the close X
(2026-12-14), and the Gmail block on a Project's Follow-up tab.

Run under node with a small fake document, fetch and history standing in for the browser, the way
test_raken_connect_js.py runs the Raken button. What a person must see:

  * the head button's state in words AND in its spoken name, never colour alone: "Gmail Connected"
    after a check (green), "Connect Gmail", "Reconnect Gmail" (Google dropped it), and no button
    where the server cannot hold a connection ("Gmail drafts are not set up on this server yet." on
    the Follow-up tab);
  * the Follow-up tab's block says the state in a line and never draws a Connect button of its own;
  * "Disconnect Gmail" only while connected, on the Follow-up tab only, and only after a confirm;
  * Connect sends the browser to Google's consent page only, and asks to come back to the same board
    with the same Project open on its Follow-up tab;
  * every result Google's return can give, in plain words, taken out of the address at once.

Made-up addresses only; this repo is public. Skipped when node isn't installed.
"""
import json
import pathlib
import re
import shutil
import subprocess

import pytest

FRONTEND = pathlib.Path(__file__).resolve().parents[2] / "frontend"
SCRIPT = FRONTEND / "js" / "gmail-connect.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

HARNESS = r"""
const G = require(%s);
function world(opts) {
  const calls = [];
  const went = [];
  const replaced = [];
  const confirms = [];
  const slot = { innerHTML: "" };
  // The head's button, and focus the way a browser keeps it: on the element that was pressed, lost
  // when a repaint replaces it.
  const doc = { activeElement: null };
  const headButton = () => ({ focus() { doc.activeElement = this; head.focused = true; } });
  const head = { _html: "", dataset: { gmailPid: "prop-7c1e" }, focused: false,
                 get innerHTML() { return this._html; },
                 set innerHTML(v) { this._html = v; if (doc.activeElement && doc.activeElement.inHead) doc.activeElement = null; },
                 contains: (el) => !!(el && el.inHead),
                 querySelector: (sel) => (sel === "button" && /<button/.test(head._html) ? headButton() : null) };
  const headNote = { className: "", textContent: "", dataset: { gmailPid: "prop-7c1e" } };
  const listeners = {};
  const responses = opts.responses || {};
  const env = {
    document: Object.assign(doc, {
      getElementById: (id) => (id === "fu-gmail" && opts.slot !== false ? slot
        : id === "gm-head" && opts.head !== false ? head
        : id === "gm-head-note" && opts.head !== false ? headNote : null),
      addEventListener: (n, f) => { listeners[n] = f; },
    }),
    location: { search: opts.search || "", pathname: opts.pathname || "/portal.html", hash: "" },
    history: { replaceState: (a, b, url) => replaced.push(url) },
    fetch: async (url, o) => {
      calls.push({ url, method: (o && o.method) || "GET", headers: (o && o.headers) || {},
                   body: o && o.body ? JSON.parse(o.body) : null });
      const key = ((o && o.method) || "GET") + " " + url;
      const r = responses[key];
      if (r === "throw") throw new Error("offline");
      const got = r || { status: 200, body: { ok: true } };
      return { ok: got.status >= 200 && got.status < 300, status: got.status, json: async () => got.body };
    },
    base: () => "",
    authHeaders: () => ({ Authorization: "Bearer made-up" }),
    go: (u) => went.push(u),
    confirm: (m) => { confirms.push(m); return !!opts.confirm; },
  };
  return { env, slot, head, headNote, doc, calls, went, replaced, confirms, listeners };
}
/** What a person reads and hears in a piece of markup: each button's words, class, spoken name and
 *  tooltip, and each note's words. A small reader, not a browser: the markup is the module's own. */
function read(html) {
  const out = { buttons: [], notes: [] };
  const attr = (tag, name) => { const m = new RegExp(name + '="([^"]*)"').exec(tag); return m ? m[1] : null; };
  const text = (s) => s.replace(/<[^>]*>/g, "").replace(/&amp;/g, "&").replace(/&quot;/g, '"')
    .replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&#39;/g, "'").trim();
  for (const m of html.matchAll(/(<button[^>]*>)([\s\S]*?)<\/button>/g)) {
    out.buttons.push({ text: text(m[2]), cls: attr(m[1], "class"), aria: attr(m[1], "aria-label"),
                       tip: attr(m[1], "title"), act: attr(m[1], "data-gmail-act"),
                       disabled: /\sdisabled[\s>]/.test(m[1]) });
  }
  for (const m of html.matchAll(/(<p[^>]*>)([\s\S]*?)<\/p>/g)) {
    out.notes.push({ text: text(m[2]), cls: attr(m[1], "class"), role: attr(m[1], "role") });
  }
  return out;
}
const out = (v) => console.log(JSON.stringify(v));
"""

CONNECTED = {"available": True, "connected": True, "email": "avery.quill@example.com",
             "connected_at": "2026-12-03T08:15:00-06:00", "message": None, "dropped": False}
NOT_YET = {"available": True, "connected": False, "email": None, "connected_at": None,
           "message": "Connect your Gmail first, so the CRM can save drafts there.", "dropped": False}
DROPPED = {"available": True, "connected": False, "email": "avery.quill@example.com", "connected_at": None,
           "message": "Your Gmail connection ended. Connect Gmail again.", "dropped": True}
OFF = {"available": False, "connected": False, "email": None, "connected_at": None,
       "message": "Gmail drafts are not set up on this server yet.", "dropped": False}
CONSENT = "https://accounts.google.com/o/oauth2/v2/auth?client_id=x.apps.example.com&state=s"


def said(block):
    """The words of the role="status" lines in a piece of markup (a press, Google's return), not the
    block's state line; an empty live region says nothing."""
    return [n["text"] for n in block["notes"] if n["role"] == "status" and n["text"]]


def run(script: str):
    proc = subprocess.run(["node", "-e", (HARNESS % json.dumps(str(SCRIPT))) + script],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def booted(status, **opts):
    """Boot with GET /api/gmail answering `status`; read the slot once it has painted."""
    responses = dict({"GET /api/gmail": {"status": 200, "body": {"ok": True, "gmail": status}}},
                     **opts.pop("responses", {}))
    return run("""
(async () => {
  const w = world(%s);
  const g = await G.boot(w.env);
  out({ slot: read(w.slot.innerHTML), page: read(g.slotHtml("prop-7c1e")), calls: w.calls,
        replaced: w.replaced, html: g.slotHtml("prop-7c1e"),
        head: read(w.head.innerHTML), headPage: read(g.headHtml("prop-7c1e")),
        headHtml: g.headHtml("prop-7c1e"), headNote: read(g.headNoteHtml("prop-7c1e")) });
})();
""" % json.dumps(dict(opts, responses=responses)))


def test_connected_the_head_reads_gmail_connected_in_green_naming_the_address():
    got = booted(CONNECTED)
    [b] = got["head"]["buttons"]
    assert b["text"] == "Gmail Connected" and b["act"] == "connect"
    assert "gm-on" in b["cls"].split() and b["aria"] == "Gmail connected as avery.quill@example.com"
    assert "avery.quill@example.com" in b["tip"] and "Dec 3, 2026" in b["tip"]


def test_connected_the_follow_up_block_says_so_and_offers_disconnect_only():
    """Disconnect stays on the Follow-up tab, out of the head, so it is never hit by accident; and
    the tab has no Connect button of its own any more."""
    got = booted(CONNECTED)
    b = got["slot"]["buttons"]
    assert [x["text"] for x in b] == ["Disconnect Gmail"] and b[0]["act"] == "disconnect"
    assert "btn-o" in b[0]["cls"].split(), "an outlined button, clearly a button"
    assert "Connected as avery.quill@example.com since Dec 3, 2026. Drafts are saved in your own Gmail." \
        in [n["text"] for n in got["slot"]["notes"]]
    assert [(c["method"], c["url"]) for c in got["calls"]] == [("GET", "/api/gmail")]
    assert got["calls"][0]["headers"]["Authorization"] == "Bearer made-up"



def test_the_check_before_gmail_connected_is_the_apps_own_icon_not_a_typed_glyph():
    got = run("""
(async () => {
  globalThis.TWIcon = (name, size) => '<svg data-icon="' + name + '" aria-hidden="true"></svg>';
  const w = world({ responses: { "GET /api/gmail": { status: 200, body: { ok: true, gmail: %s } } } });
  const g = await G.boot(w.env);
  out(g.headHtml("prop-7c1e"));
})();
""" % json.dumps(CONNECTED))
    assert '<svg data-icon="check" aria-hidden="true"></svg></span>Gmail<span class="gm-wide"> Connected</span>' in got
    assert "\u2713" not in got

def test_never_connected_the_head_reads_connect_gmail_and_says_so_in_its_spoken_name():
    [b] = booted(NOT_YET)["head"]["buttons"]
    assert b["text"] == "Connect Gmail"
    assert b["act"] == "connect" and "gm-on" not in b["cls"] and "gm-off" not in b["cls"]
    assert "btn-o" in b["cls"].split(), "outlined, so it reads as a button and not as a white box"
    assert b["aria"] == "Connect Gmail, not connected"


def test_never_connected_the_follow_up_block_points_at_the_head_button():
    got = booted(NOT_YET)["slot"]
    assert got["buttons"] == []
    assert "Gmail is not connected. Connect it with the Gmail button at the top, beside the close button." \
        in [n["text"] for n in got["notes"]]


def test_a_connection_google_dropped_reads_reconnect_gmail():
    got = booted(DROPPED)
    [b] = got["head"]["buttons"]
    assert b["text"] == "Reconnect Gmail"
    assert "gm-off" in b["cls"].split() and b["aria"] == "Reconnect Gmail, the connection ended"
    assert b["tip"] == "Your Gmail connection ended. Connect Gmail again."
    assert got["slot"]["buttons"] == [], "no Disconnect: it already ended"
    assert "Your Gmail connection ended. Reconnect it with the Gmail button at the top, beside the close button." \
        in [n["text"] for n in got["slot"]["notes"]]


def test_a_server_that_cannot_hold_a_connection_says_not_set_up_and_offers_no_button():
    got = booted(OFF)
    assert got["slot"]["buttons"] == [] and got["head"]["buttons"] == []
    assert [n["text"] for n in got["slot"]["notes"]] == ["Gmail drafts are not set up on this server yet."]
    assert got["headHtml"] == '<span class="gm-head" id="gm-head" data-gmail-pid="prop-7c1e"></span>'


@pytest.mark.parametrize("status", [CONNECTED, NOT_YET, DROPPED, OFF], ids=["on", "never", "dropped", "off"])
def test_the_follow_up_block_never_draws_a_connect_button(status):
    """The one Connect button is the head's, beside the close X (Hanz, 2026-12-14)."""
    got = booted(status)
    assert 'data-gmail-act="connect"' not in got["html"]
    assert [b["act"] for b in got["slot"]["buttons"]] in ([], ["disconnect"])


def test_the_state_is_never_colour_alone_each_look_has_its_own_words():
    looks = {}
    for name, status in (("on", CONNECTED), ("never", NOT_YET), ("dropped", DROPPED)):
        b = booted(status)["head"]["buttons"][0]
        looks[name] = (b["text"], b["aria"])
    assert len({t for t, _a in looks.values()}) == 3 and len({a for _t, a in looks.values()}) == 3


def test_the_head_can_shrink_to_gmail_on_a_phone_and_keeps_its_full_words_spoken():
    """Under the phone breakpoint the head button reads "Gmail" (the .gm-wide words hide), so the
    head never wraps; the spoken name and the tooltip still say the whole state."""
    for status in (CONNECTED, NOT_YET, DROPPED):
        html = booted(status)["headHtml"]
        bare = re.sub(r'<span class="gm-wide">[^<]*</span>', "", html)
        assert re.sub(r"<[^>]*>", "", bare).strip() == "Gmail"
        assert re.search(r'aria-label="[^"]*Gmail[^"]*"', html)


def test_the_drawer_paints_the_same_state_on_every_repaint():
    """The Follow-up tab repaints every 12 seconds; the slot it draws must show what is known, not
    start again from "checking". The head is drawn the same way, with every paint of the drawer."""
    got = booted(CONNECTED)
    assert got["page"] == got["slot"] and got["headPage"] == got["head"]
    assert 'id="fu-gmail"' in got["html"] and 'data-gmail-pid="prop-7c1e"' in got["html"]
    assert 'id="gm-head"' in got["headHtml"] and 'data-gmail-pid="prop-7c1e"' in got["headHtml"]


def test_styling_is_classes_only_never_a_style_attribute():
    for status in (CONNECTED, NOT_YET, DROPPED, OFF):
        got = booted(status)
        assert "style=" not in got["html"] and "style=" not in got["headHtml"]


def test_while_the_status_is_unknown_the_button_claims_no_state():
    got = run("""
(async () => {
  const w = world({});
  const g = G.create(w.env);
  out({ head: read(g.headHtml("prop-7c1e")), slot: read(g.slotHtml("prop-7c1e")) });
})();
""")
    [b] = got["head"]["buttons"]
    assert b["text"] == "Connect Gmail" and b["disabled"] is True
    assert "gm-on" not in b["cls"] and "gm-off" not in b["cls"] and "checking" in b["aria"]
    assert [n["text"] for n in got["slot"]["notes"]] == ["Checking your Gmail\u2026"]


def test_a_status_the_server_cannot_give_is_said_plainly():
    got = booted(None, responses={"GET /api/gmail": {"status": 503, "body": {
        "ok": False, "error": "unavailable", "message": "The BD CRM's database is busy. Try again in a moment."}}})
    assert "The BD CRM's database is busy. Try again in a moment." in [n["text"] for n in got["slot"]["notes"]]


# ── Connect ──────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("page", ["/portal.html", "/gc-projects.html"])
def test_connect_asks_to_come_back_to_the_same_board_and_project_on_its_follow_up_tab(page):
    got = run("""
(async () => {
  const w = world({ pathname: %s, responses: {
    "GET /api/gmail": { status: 200, body: { ok: true, gmail: %s } },
    "POST /api/gmail/connect": { status: 200, body: { ok: true, url: %s } } } });
  const g = await G.boot(w.env);
  await g.connect("prop-9a40");
  out({ calls: w.calls.slice(1), went: w.went });
})();
""" % (json.dumps(page), json.dumps(NOT_YET), json.dumps(CONSENT)))
    [call] = got["calls"]
    assert (call["method"], call["url"]) == ("POST", "/api/gmail/connect")
    assert call["body"] == {"return_to": page + "?open=prop-9a40&sec=followup"}
    assert got["went"] == [CONSENT]


@pytest.mark.parametrize("url", ["https://evil.example.com/o/oauth2/v2/auth?x=1",
                                 "http://accounts.google.com/o/oauth2/v2/auth?x=1",
                                 "https://accounts.google.com.evil.example.com/o/oauth2/v2/auth",
                                 "javascript:alert(1)", None])
def test_connect_follows_only_googles_consent_page(url):
    got = run("""
(async () => {
  const w = world({ responses: {
    "GET /api/gmail": { status: 200, body: { ok: true, gmail: %s } },
    "POST /api/gmail/connect": { status: 200, body: { ok: true, url: %s } } } });
  const g = await G.boot(w.env);
  await g.connect("prop-9a40");
  out({ went: w.went, note: read(g.headNoteHtml("prop-9a40")) });
})();
""" % (json.dumps(NOT_YET), json.dumps(url)))
    assert got["went"] == []
    assert said(got["note"]) == ["Couldn't start the Gmail connect."]


REFUSED = "Gmail drafts are not set up on this server yet."


@pytest.mark.parametrize("block", [True, False], ids=["follow-up-tab-open", "no-follow-up-block"])
def test_a_refused_connect_is_said_in_the_heads_line_on_every_tab(block):
    """Review, 2026-12-14: pressed in the head on the Chat tab, or on an unsent Project's drawer (no
    Follow-up block), a refusal must still be seen and heard. It is said in the head's own line, a
    role="status" live region under the Project's name, and nowhere that is hidden on that tab."""
    got = run("""
(async () => {
  const w = world({ slot: %s, responses: {
    "GET /api/gmail": { status: 200, body: { ok: true, gmail: %s } },
    "POST /api/gmail/connect": { status: 409, body: { ok: false, message: %s } } } });
  const g = await G.boot(w.env);
  await g.connect("prop-7c1e");
  out({ slot: read(w.slot.innerHTML), head: read(w.head.innerHTML),
        note: { text: w.headNote.textContent, cls: w.headNote.className },
        drawn: read(g.headNoteHtml("prop-7c1e")) });
})();
""" % (json.dumps(block), json.dumps(NOT_YET), json.dumps(REFUSED)))
    [b] = got["head"]["buttons"]
    assert b["text"] == "Connect Gmail" and b["disabled"] is False, "the button stays, ready to press again"
    assert got["note"]["text"] == REFUSED and "gm-warn" in got["note"]["cls"].split()
    [line] = got["drawn"]["notes"]
    assert line["role"] == "status" and line["text"] == REFUSED, "the next repaint of the head says it too"
    assert said(got["slot"]) == [], "said once, in the head, not twice on the Follow-up tab"


def test_a_refused_press_gives_the_focus_back_to_the_heads_button():
    """The repaint replaces the pressed button; a keyboard user's focus must not fall to the page."""
    got = run("""
(async () => {
  const w = world({ responses: {
    "GET /api/gmail": { status: 200, body: { ok: true, gmail: %s } },
    "POST /api/gmail/connect": "throw" } });
  const g = await G.boot(w.env);
  w.doc.activeElement = { inHead: true };          // the head's button has the focus
  await g.connect("prop-7c1e");
  out({ focused: w.head.focused, note: w.headNote.textContent });
})();
""" % json.dumps(NOT_YET))
    assert got["focused"] is True
    assert got["note"] == "Couldn't reach the server."


def test_a_press_from_elsewhere_does_not_pull_the_focus_to_the_head():
    got = run("""
(async () => {
  const w = world({ responses: {
    "GET /api/gmail": { status: 200, body: { ok: true, gmail: %s } },
    "POST /api/gmail/connect": "throw" } });
  const g = await G.boot(w.env);
  await g.connect("prop-7c1e");
  out({ focused: w.head.focused });
})();
""" % json.dumps(NOT_YET))
    assert got["focused"] is False


def test_the_heads_line_is_an_empty_live_region_until_there_is_something_to_say():
    """A live region must exist before its words arrive, or a screen reader never speaks them."""
    got = booted(NOT_YET)
    [line] = got["headNote"]["notes"]
    assert line["role"] == "status" and line["text"] == ""
    assert 'id="gm-head-note"' in run("""
(async () => { const w = world({}); out(G.create(w.env).headNoteHtml("prop-7c1e")); })();
""")


def test_a_press_on_the_head_button_reaches_connect_through_the_page():
    """The head's button sits in the drawer head's [data-gmail-pid] span: the same route, the same
    return to this board and Project as the Follow-up tab's button had."""
    got = run("""
(async () => {
  const w = world({ responses: {
    "GET /api/gmail": { status: 200, body: { ok: true, gmail: %s } },
    "POST /api/gmail/connect": { status: 200, body: { ok: true, url: %s } } } });
  await G.boot(w.env);
  const button = { dataset: { gmailAct: "connect" },
                   closest: (sel) => (sel === "[data-gmail-pid]" ? { dataset: { gmailPid: "prop-55" } } : button) };
  await w.listeners.click({ target: { closest: (sel) => (sel === "[data-gmail-act]" ? button : null) } });
  out({ calls: w.calls.slice(1), went: w.went });
})();
""" % (json.dumps(NOT_YET), json.dumps(CONSENT)))
    assert got["calls"][0]["body"] == {"return_to": "/portal.html?open=prop-55&sec=followup"}
    assert got["went"] == [CONSENT]


# ── Disconnect ───────────────────────────────────────────────────────────────────────────────────
def test_disconnect_asks_first_and_a_no_changes_nothing():
    got = run("""
(async () => {
  const w = world({ confirm: false, responses: { "GET /api/gmail": { status: 200, body: { ok: true, gmail: %s } } } });
  const g = await G.boot(w.env);
  await g.disconnect();
  out({ confirms: w.confirms, calls: w.calls.length, slot: read(w.slot.innerHTML), head: read(w.head.innerHTML) });
})();
""" % json.dumps(CONNECTED))
    [asked] = got["confirms"]
    assert asked.startswith("Disconnect Gmail?") and "BD CRM" in asked
    assert got["calls"] == 1 and got["head"]["buttons"][0]["text"] == "Gmail Connected"
    assert [b["text"] for b in got["slot"]["buttons"]] == ["Disconnect Gmail"]


def test_disconnect_once_confirmed_ends_it_and_repaints_the_head_and_the_tab_together():
    """One module, one state: the Follow-up tab's Disconnect repaints the head's button too."""
    got = run("""
(async () => {
  const w = world({ confirm: true, responses: {
    "GET /api/gmail": { status: 200, body: { ok: true, gmail: %s } },
    "POST /api/gmail/disconnect": { status: 200, body: { ok: true, gmail: %s } } } });
  const g = await G.boot(w.env);
  await g.disconnect("prop-7c1e");
  out({ calls: w.calls.map((c) => c.method + " " + c.url), slot: read(w.slot.innerHTML), head: read(w.head.innerHTML) });
})();
""" % (json.dumps(CONNECTED), json.dumps(NOT_YET)))
    assert got["calls"] == ["GET /api/gmail", "POST /api/gmail/disconnect"]
    assert [b["text"] for b in got["head"]["buttons"]] == ["Connect Gmail"]
    assert got["slot"]["buttons"] == []
    assert said(got["slot"]) == ["Gmail is disconnected."]


# ── back from Google ─────────────────────────────────────────────────────────────────────────────
RESULTS = {
    "connected": "Gmail is connected. Drafts are saved in your own Gmail.",
    "denied": "Gmail was not connected: you said no at Google.",
    "expired": "The Gmail connect took too long, or was already used. Press Connect Gmail to try again.",
    "missing_permission": "Gmail was not connected: Google needs every box ticked. Press Connect Gmail and tick them all.",
    "failed": "Gmail could not be connected just now. Try again in a minute.",
    "off": "Gmail drafts are not set up on this server yet.",
    "not_allowed": "Your account can't connect Gmail here.",
    "wrong_account": "Gmail was not connected: pick the Google account you sign in to the tool with.",
}


@pytest.mark.parametrize("result", sorted(RESULTS))
def test_each_result_from_google_shows_in_plain_words_and_leaves_the_address(result):
    status = CONNECTED if result == "connected" else NOT_YET
    got = booted(status, search="?open=prop-7c1e&sec=followup&gmail=" + result)
    assert got["replaced"] == ["/portal.html?open=prop-7c1e&sec=followup"], "the Project and its tab stay"
    # In the head's line, so it is seen whichever drawer comes back: an unsent Project's has no block.
    notes = [n for n in got["headNote"]["notes"] if n["role"] == "status"]
    assert [n["text"] for n in notes] == [RESULTS[result]]
    want = "gm-ok" if result == "connected" else "gm-warn"
    assert want in notes[0]["cls"].split()
    assert said(got["slot"]) == [], "said once, in the head"


def test_an_address_with_no_result_is_left_alone():
    assert booted(NOT_YET, search="?open=prop-7c1e&sec=followup")["replaced"] == []


def test_an_unknown_result_still_leaves_the_address_and_says_nothing_made_up():
    got = booted(NOT_YET, search="?open=prop-7c1e&gmail=%3Cb%3Ehi")
    assert got["replaced"] == ["/portal.html?open=prop-7c1e"]
    assert said(got["slot"]) == [] and said(got["headNote"]) == []


def test_googles_result_shows_on_the_project_it_came_back_to_and_not_on_the_next_one():
    """Back from Google on Project A: A's head says the result. Opening Project B shows none, and
    once another Project was opened the result is old news, on A as well. The drawer draws the head
    first (drawerHead), so that is the order here."""
    got = run("""
(async () => {
  const w = world({ search: "?open=prop-7c1e&sec=followup&gmail=connected",
                    responses: { "GET /api/gmail": { status: 200, body: { ok: true, gmail: %s } } } });
  const g = await G.boot(w.env);
  const drawer = (pid) => { g.headHtml(pid); return read(g.headNoteHtml(pid)); };
  const onA = drawer("prop-7c1e");
  const onB = drawer("prop-9a40");
  const backOnA = drawer("prop-7c1e");
  out({ onA, onB, backOnA, blockOnB: read(g.slotHtml("prop-9a40")) });
})();
""" % json.dumps(CONNECTED))
    assert said(got["onA"]) == [RESULTS["connected"]]
    assert said(got["onB"]) == [] and said(got["backOnA"]) == []
    assert [b["text"] for b in got["blockOnB"]["buttons"]] == ["Disconnect Gmail"]


def test_what_a_press_says_stays_on_the_project_it_was_pressed_on():
    got = run("""
(async () => {
  const w = world({ confirm: true, responses: {
    "GET /api/gmail": { status: 200, body: { ok: true, gmail: %s } },
    "POST /api/gmail/disconnect": { status: 200, body: { ok: true, gmail: %s } } } });
  const g = await G.boot(w.env);
  g.slotHtml("prop-55");
  const button = { dataset: { gmailAct: "disconnect" },
                   closest: (sel) => (sel === "[data-gmail-pid]" ? { dataset: { gmailPid: "prop-55" } } : button) };
  await w.listeners.click({ target: { closest: (sel) => (sel === "[data-gmail-act]" ? button : null) } });
  out({ here: read(g.slotHtml("prop-55")), there: read(g.slotHtml("prop-9a40")) });
})();
""" % (json.dumps(CONNECTED), json.dumps(NOT_YET)))
    assert said(got["here"]) == ["Gmail is disconnected."]
    assert said(got["there"]) == []


def test_on_a_phone_a_dropped_connection_keeps_a_cue_that_is_not_colour():
    """Review nit, 2026-12-14: under 560px "Reconnect Gmail" and "Connect Gmail" both read "Gmail".
    The dropped one keeps icons.js's warning before the word, the way connected keeps its check, and
    every state has a tooltip that says it in words."""
    got = run("""
(async () => {
  globalThis.TWIcon = (name, size) => '<svg data-icon="' + name + '" aria-hidden="true"></svg>';
  const html = {};
  for (const [k, st] of Object.entries(%s)) {
    const w = world({ responses: { "GET /api/gmail": { status: 200, body: { ok: true, gmail: st } } } });
    html[k] = (await G.boot(w.env)).headHtml("prop-7c1e");
  }
  out(html);
})();
""" % json.dumps({"on": CONNECTED, "never": NOT_YET, "dropped": DROPPED,
                  "never_bare": dict(NOT_YET, message=None), "dropped_bare": dict(DROPPED, message=None)}))
    assert 'data-icon="warning"' in got["dropped"] and 'data-icon="check"' in got["on"]
    assert "data-icon" not in got["never"]
    for k, html in got.items():
        assert re.search(r'title="[^"]+"', html), k + " has no tooltip"
