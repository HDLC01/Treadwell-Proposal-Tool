"""Write email on a Project's Follow-up tab (frontend/js/gmail-connect.js, #957).

Run under node with a small fake page (a body, the Follow-up tab's Gmail slot, fetch) standing in for
the browser, the way test_gmail_connect_js.py runs the Gmail button. The fake page re-creates every
element named in markup the module writes, so a repaint that rewrote the pop-up would lose what was
typed, exactly as a browser would. What a person must see:

  * "Write email" beside the Gmail button on a sent Proposal; off, with the reason in words and in
    its spoken name, while Gmail isn't connected ("Connect Gmail first.") or the portal isn't
    responding; absent when the drawer gave no Proposal (the unsent drawer);
  * a pop-up outside the drawer: To every contact (primary first, read-only), the Project's name as
    the subject, and a body holding only "[Link to your proposal]";
  * typed words that survive the Follow-up tab's repaint and every failed save;
  * "Save to Gmail drafts" -> "Open in Gmail", and the drawer told to read its history again;
  * each refusal in plain words.

Made-up addresses only; this repo is public. Skipped when node isn't installed.
"""
import json
import pathlib
import shutil
import subprocess

import pytest

FRONTEND = pathlib.Path(__file__).resolve().parents[2] / "frontend"
SCRIPT = FRONTEND / "js" / "gmail-connect.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

PID = "prop-7c1e"
PRIMARY = "dana.whitlow@prairieridge.example.com"
SITE = "site.lead@prairieridge.example.com"
CTX = {"project": "Maple Street Warehouse", "to": [PRIMARY, SITE]}
DOWN = "The customer portal isn't responding, so an email can't get its link or its history line."
GMAIL_URL = "https://mail.google.com/mail/?authuser=avery.quill@example.com#drafts?compose=18c2f3a9b7d4e1f0"

CONNECTED = {"available": True, "connected": True, "email": "avery.quill@example.com",
             "connected_at": "2026-12-03T08:15:00-06:00", "message": None, "dropped": False}
NOT_YET = {"available": True, "connected": False, "email": None, "connected_at": None,
           "message": "Connect your Gmail first, so the CRM can save drafts there.", "dropped": False}
OFF = {"available": False, "connected": False, "email": None, "connected_at": None,
       "message": "Gmail drafts are not set up on this server yet.", "dropped": False}

HARNESS = r"""
const G = require(%s);
function world(opts) {
  const calls = [], saved = [];
  const els = {};
  function el(tag, id) {
    const e = {
      tagName: tag, id: id || "", className: "", value: "", textContent: "", disabled: false,
      _html: "", children: [], parentNode: null, focused: false,
      get innerHTML() { return this._html; },
      set innerHTML(v) {
        this._html = String(v);
        // Every element the markup names is NEW, as in a browser: whatever was typed in the old one is gone.
        for (const m of this._html.matchAll(/id="([^"]+)"/g)) els[m[1]] = el("child", m[1]);
      },
      appendChild(c) { this.children.push(c); c.parentNode = this; if (c.id) els[c.id] = c;
                       for (const m of c._html.matchAll(/id="([^"]+)"/g)) if (!els[m[1]]) els[m[1]] = el("child", m[1]);
                       return c; },
      removeChild(c) { this.children = this.children.filter((x) => x !== c); c.parentNode = null;
                       for (const m of c._html.matchAll(/id="([^"]+)"/g)) delete els[m[1]];
                       delete els[c.id]; return c; },
      focus() { this.focused = true; },
    };
    return e;
  }
  const body = el("body", "");
  const slot = el("div", "fu-gmail");
  els["fu-gmail"] = slot;
  const listeners = {};
  const responses = opts.responses || {};
  const env = {
    document: {
      body,
      createElement: (tag) => el(tag, ""),
      getElementById: (id) => els[id] || null,
      addEventListener: (n, f) => { listeners[n] = f; },
    },
    location: { search: "", pathname: "/portal.html", hash: "" },
    history: { replaceState: () => {} },
    fetch: async (url, o) => {
      calls.push({ url, method: (o && o.method) || "GET", body: o && o.body ? JSON.parse(o.body) : null });
      const key = ((o && o.method) || "GET") + " " + url;
      let r = responses[key];
      if (Array.isArray(r)) r = r.length > 1 ? r.shift() : r[0];
      if (r === "throw") throw new Error("offline");
      const got = r || { status: 200, body: { ok: true } };
      return { ok: got.status >= 200 && got.status < 300, status: got.status, json: async () => got.body };
    },
    base: () => "",
    authHeaders: () => ({ Authorization: "Bearer made-up" }),
    go: () => {}, confirm: () => false,
    onSaved: (pid) => saved.push(pid),
  };
  return { env, els, body, slot, calls, saved };
}
/** Each button's words, spoken name, tooltip, act and whether it is off; each note's words. */
function read(html) {
  const out = { buttons: [], notes: [], links: [] };
  const unescape = (s) => s.replace(/&quot;/g, '"').replace(/&lt;/g, "<").replace(/&gt;/g, ">")
    .replace(/&#39;/g, "'").replace(/&amp;/g, "&");
  const attr = (tag, name) => { const m = new RegExp(name + '="([^"]*)"').exec(tag); return m ? unescape(m[1]) : null; };
  const text = (s) => unescape(s.replace(/<[^>]*>/g, "")).trim();
  for (const m of html.matchAll(/(<button[^>]*>)([\s\S]*?)<\/button>/g)) {
    out.buttons.push({ text: text(m[2]), aria: attr(m[1], "aria-label"), tip: attr(m[1], "title"),
                       act: attr(m[1], "data-gmail-act"), disabled: /\sdisabled[\s>]/.test(m[1]),
                       cls: (attr(m[1], "class") || "").split(/\s+/) });
  }
  for (const m of html.matchAll(/(<p[^>]*>)([\s\S]*?)<\/p>/g)) out.notes.push(text(m[2]));
  for (const m of html.matchAll(/(<a[^>]*>)([\s\S]*?)<\/a>/g)) {
    out.links.push({ text: text(m[2]), href: attr(m[1], "href"), target: attr(m[1], "target"), rel: attr(m[1], "rel") });
  }
  return out;
}
/** A press, the way the page's one click listener sees it. */
function press(w, g, act, pid) {
  const b = { dataset: { gmailAct: act },
              closest: (sel) => (sel === "[data-gmail-act]" ? b : (pid != null ? { dataset: { gmailPid: pid } } : null)) };
  return g.onClick({ target: { closest: b.closest } });
}
const out = (v) => console.log(JSON.stringify(v));
"""


def run(script: str):
    proc = subprocess.run(["node", "-e", (HARNESS % json.dumps(str(SCRIPT))) + script],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def status_answer(status):
    return {"GET /api/gmail": {"status": 200, "body": {"ok": True, "gmail": status}}}


def slot(status, ctx=CTX):
    """The Follow-up tab's Gmail block for PID, as the drawer draws it."""
    return run("""
(async () => {
  const w = world({ responses: %s });
  const g = await G.boot(w.env);
  out(read(g.slotHtml(%s, %s)));
})();
""" % (json.dumps(status_answer(status)), json.dumps(PID), json.dumps(ctx)))


# ── the button ───────────────────────────────────────────────────────────────────────────────────
def write_button(got):
    """The Write email button of a slot (AI draft email sits before it, #958)."""
    [write] = [b for b in got["buttons"] if b["act"] == "write"]
    return write


def test_connected_write_email_sits_beside_disconnect_and_can_be_pressed():
    b = slot(CONNECTED)["buttons"]
    assert [x["text"] for x in b] == ["AI draft email", "Write email", "Disconnect Gmail"]
    assert b[1]["act"] == "write" and b[1]["disabled"] is False


def test_the_draft_buttons_are_the_main_action_and_disconnect_is_outlined():
    """Hanz, 2026-12-14: "can we make the buttons more visible". The block's main actions are the
    drawer's filled primary button (.btn-p); Disconnect is the outlined secondary (.btn-o)."""
    b = {x["act"]: x["cls"] for x in slot(CONNECTED)["buttons"]}
    assert "btn-p" in b["ai"] and "btn-p" in b["write"]
    assert "btn-o" in b["disconnect"] and "btn-p" not in b["disconnect"]


def test_not_connected_write_email_is_off_and_says_connect_gmail_first():
    got = slot(NOT_YET)
    write = write_button(got)
    assert write["text"] == "Write email" and write["disabled"] is True
    assert write["aria"] == "Write email, Connect Gmail first." and write["tip"] == "Connect Gmail first."
    assert 'Gmail is not connected. Connect it with the Gmail button at the top, beside the close button.' in got["notes"], "the block's state line says why, once"
    assert [b["act"] for b in got["buttons"]] == ["ai", "write"], "no Connect here: it is in the head"


def test_a_portal_that_is_not_responding_turns_write_email_off_with_the_reason():
    got = slot(CONNECTED, dict(CTX, down=DOWN))
    write = write_button(got)
    assert write["disabled"] is True and write["tip"] == DOWN and DOWN in got["notes"]


def test_a_server_without_gmail_drafts_turns_write_email_off_and_says_it_once():
    got = slot(OFF)
    assert write_button(got)["disabled"] is True and write_button(got)["tip"] == OFF["message"]
    assert got["notes"].count(OFF["message"]) == 1


NO_CONTACT = "This Proposal has no contact with an email address."


def test_a_proposal_with_no_contact_email_turns_write_email_off_with_the_reason():
    """The portal answered with nobody to write to (its own read of the contacts failed, say): the
    button is off from the start, rather than opening a pop-up whose Save can only be refused."""
    got = slot(CONNECTED, dict(CTX, to=[]))
    write = write_button(got)
    assert write["disabled"] is True and write["tip"] == NO_CONTACT
    assert write["aria"] == "Write email, " + NO_CONTACT and NO_CONTACT in got["notes"]


def test_contacts_whose_addresses_a_draft_cannot_go_to_turn_write_email_off():
    """An address with an accent or a comma in it can't go on a Gmail draft's To line: with no other
    contact, there is nobody to write to."""
    got = slot(CONNECTED, dict(CTX, to=["josé@prairieridge.example.com", "a,b@prairieridge.example.com"]))
    assert write_button(got)["disabled"] is True and write_button(got)["tip"] == NO_CONTACT


def test_no_proposal_from_the_drawer_means_no_write_email():
    """The unsent drawer gives no Proposal: there is no portal link and no Customer to write to."""
    got = run("""
(async () => {
  const w = world({ responses: %s });
  const g = await G.boot(w.env);
  out(read(g.slotHtml("notsent")));
})();
""" % json.dumps(status_answer(CONNECTED)))
    assert "Write email" not in [b["text"] for b in got["buttons"]]


# ── the pop-up ───────────────────────────────────────────────────────────────────────────────────
OPEN = """
  const w = world({ responses: Object.assign(%s, RESPONSES) });
  const g = await G.boot(w.env);
  w.slot.innerHTML = g.slotHtml(%s, %s);
  press(w, g, "write", %s);
  const box = w.els["gm-compose"];
""" % (json.dumps(status_answer(CONNECTED)), json.dumps(PID), json.dumps(CTX), json.dumps(PID))


def opened(script: str, responses=None):
    return run("(async () => {\nconst RESPONSES = %s;\n" % json.dumps(responses or {}) + OPEN + script + "\n})();")


def test_write_email_opens_a_pop_up_outside_the_drawer_with_to_subject_and_the_link_spot():
    got = opened("""
  out({ inBody: box && box.parentNode === w.body, inSlot: w.slot.innerHTML.includes("gm-compose"),
        html: box.innerHTML, to: read(box.innerHTML), subject: w.els["gm-c-subject"].value,
        body: w.els["gm-c-body"].value, focused: w.els["gm-c-body"].focused,
        composing: g.state().composing });
""")
    assert got["inBody"] is True and got["inSlot"] is False, "the pop-up hangs off the body, not the drawer"
    assert 'role="dialog"' in got["html"] and 'aria-modal="true"' in got["html"]
    assert "%s, %s" % (PRIMARY, SITE) in got["html"], "every contact, primary first"
    assert (got["subject"], got["body"]) == ("Maple Street Warehouse", "[Link to your proposal]")
    assert got["focused"] is True and got["composing"] == PID
    assert [b["text"] for b in got["to"]["buttons"]] == ["Close", "Save to Gmail drafts"]
    assert "http" not in got["html"], "no link of any kind is drawn in the pop-up"


# What the portal may hand the drawer as the Proposal's contacts, odd ones included.
MIXED = [PRIMARY, "josé@prairieridge.example.com", "a,b@prairieridge.example.com", " " + SITE + " ",
         PRIMARY.upper(), "not-an-address", "", "tab\tin@prairieridge.example.com"]


def to_line(ctx):
    """The pop-up's To line, as a person reads it."""
    got = run("""
(async () => {
  const w = world({ responses: %s });
  const g = await G.boot(w.env);
  w.slot.innerHTML = g.slotHtml(%s, %s);
  press(w, g, "write", %s);
  const box = w.els["gm-compose"];
  const m = box ? /id="gm-c-to">([\s\S]*?)<\/p>/.exec(box.innerHTML) : null;
  out(m ? read("<p>" + m[1] + "</p>").notes[0] : null);
})();
""" % (json.dumps(status_answer(CONNECTED)), json.dumps(PID), json.dumps(ctx), json.dumps(PID)))
    return got


def test_the_to_line_lists_only_the_contacts_the_draft_goes_to():
    """An address Gmail's To line can't carry is left out of the draft, so it is left out of the To
    line too: the pop-up never names someone the email won't reach. Each address once."""
    assert to_line(dict(CTX, to=MIXED)) == "%s, %s" % (PRIMARY, SITE)


def test_the_to_line_and_the_saved_draft_name_the_same_people():
    """The page and the server each decide who the email goes to; they must agree, address for
    address, or the To line would promise a contact the draft leaves out."""
    import project_gmail
    server = project_gmail._addresses({"recipients": MIXED})
    assert to_line(dict(CTX, to=MIXED)) == ", ".join(server)


def test_typed_words_survive_the_follow_up_tabs_repaint():
    """The drawer repaints the Follow-up tab every 12 seconds and the slot repaints itself when the
    Gmail status changes: neither may touch the pop-up."""
    got = opened("""
  w.els["gm-c-subject"].value = "Spring pour dates";
  w.els["gm-c-body"].value = "Hi Dana,\\n\\nHalf typed";
  for (let i = 0; i < 3; i++) { w.slot.innerHTML = g.slotHtml(%s, %s); g.paint(); }
  await g.refresh();
  out({ subject: w.els["gm-c-subject"].value, body: w.els["gm-c-body"].value, open: g.state().composing });
""" % (json.dumps(PID), json.dumps(CTX)))
    assert got == {"subject": "Spring pour dates", "body": "Hi Dana,\n\nHalf typed", "open": PID}


SAVED = {"status": 200, "body": {"ok": True, "logged": True, "draft": {
    "from": "avery.quill@example.com", "to": [PRIMARY, SITE], "subject": "Spring pour dates",
    "gmail_url": GMAIL_URL}}}


def save_with(answer, extra=""):
    return opened("""
  w.els["gm-c-subject"].value = "Spring pour dates";
  w.els["gm-c-body"].value = "Hi Dana,\\n\\n[Link to your proposal]";
  await press(w, g, "save");
  %s
  out({ calls: w.calls, saved: w.saved, done: read(w.els["gm-c-done"].innerHTML),
        msg: w.els["gm-c-msg"].textContent, msgClass: w.els["gm-c-msg"].className,
        save: { text: w.els["gm-c-save"].textContent, disabled: w.els["gm-c-save"].disabled },
        subject: w.els["gm-c-subject"].value, body: w.els["gm-c-body"].value, open: g.state().composing });
""" % extra, {"POST /api/gmail/draft": answer})


def test_save_puts_the_typed_email_in_gmail_drafts_and_offers_open_in_gmail():
    got = save_with(SAVED)
    [post] = [c for c in got["calls"] if c["method"] == "POST"]
    assert post["url"] == "/api/gmail/draft"
    assert post["body"] == {"proposal_id": PID, "subject": "Spring pour dates",
                            "body": "Hi Dana,\n\n[Link to your proposal]"}
    assert got["done"]["links"] == [{"text": "Open in Gmail", "href": GMAIL_URL, "target": "_blank",
                                     "rel": "noopener noreferrer"}]
    assert got["msg"] == "Saved in your Gmail drafts. Nothing was sent." and "gm-ok" in got["msgClass"]
    assert got["save"] == {"text": "Saved", "disabled": True}, "one press, one draft"
    assert got["saved"] == [PID], "the drawer is told to read its history again"


def test_a_history_line_that_could_not_be_added_is_said_with_the_draft_still_offered():
    words = "The draft is in your Gmail, but its line under \"What has been done\" couldn't be added."
    answer = {"status": 200, "body": dict(SAVED["body"], logged=False, message=words)}
    got = save_with(answer)
    assert got["msg"] == words and "gm-warn" in got["msgClass"]
    assert got["done"]["links"][0]["text"] == "Open in Gmail"


def test_an_open_in_gmail_address_that_is_not_gmail_is_never_drawn():
    answer = {"status": 200, "body": dict(SAVED["body"], draft=dict(SAVED["body"]["draft"],
                                                                    gmail_url="https://evil.example.com/"))}
    assert save_with(answer)["done"]["links"] == []


@pytest.mark.parametrize("answer,words", [
    ({"status": 409, "body": {"ok": False, "message": NOT_YET["message"], "fields": {"gmail": NOT_YET["message"]}}},
     NOT_YET["message"]),
    ({"status": 409, "body": {"ok": False, "message": "Your Gmail connection ended. Connect Gmail again.",
                              "fields": {"gmail": "Your Gmail connection ended. Connect Gmail again."}}},
     "Your Gmail connection ended. Connect Gmail again."),
    ({"status": 409, "body": {"ok": False, "message": OFF["message"], "fields": {"gmail": OFF["message"]}}},
     OFF["message"]),
    ({"status": 503, "body": {"ok": False, "message": "Gmail drafts are busy right now. Try again in a moment."}},
     "Gmail drafts are busy right now. Try again in a moment."),
    ({"status": 503, "body": {"ok": False, "message": "Gmail isn't answering. Try again in a minute."}},
     "Gmail isn't answering. Try again in a minute."),
    ({"status": 400, "body": {"ok": False, "message": "Some fields need fixing.",
                              "fields": {"subject": "Type a subject."}}}, "Type a subject."),
    ("throw", "Couldn't reach the server. Your words are still here."),
], ids=["not_connected", "dropped", "not_set_up", "busy", "gmail_down", "no_subject", "offline"])
def test_a_save_that_fails_says_why_and_keeps_the_typed_words(answer, words):
    got = save_with(answer)
    assert got["msg"] == words and "gm-warn" in got["msgClass"]
    assert (got["subject"], got["body"]) == ("Spring pour dates", "Hi Dana,\n\n[Link to your proposal]")
    assert got["open"] == PID and got["done"]["links"] == [] and got["saved"] == []
    assert got["save"] == {"text": "Save to Gmail drafts", "disabled": False}, "it can be pressed again"


def test_a_save_refused_for_the_gmail_connection_reads_the_connection_again():
    """"Connect Gmail first" or "ended": the Gmail button beside the tab catches up at once."""
    answer = {"status": 409, "body": {"ok": False, "message": "Your Gmail connection ended. Connect Gmail again.",
                                      "fields": {"gmail": "Your Gmail connection ended. Connect Gmail again."}}}
    got = save_with(answer)
    assert [c["url"] for c in got["calls"] if c["method"] == "GET"] == ["/api/gmail", "/api/gmail"]


def test_close_and_escape_close_the_pop_up_only():
    got = opened("""
  const before = !!w.els["gm-compose"];
  press(w, g, "close");
  const closed = { box: !!w.els["gm-compose"], body: w.body.children.length, composing: g.state().composing };
  press(w, g, "write", %s);
  let stopped = false;
  g.onKey({ key: "Escape", stopPropagation: () => { stopped = true; } });
  out({ before, closed, escaped: { box: !!w.els["gm-compose"], composing: g.state().composing, stopped } });
""" % json.dumps(PID))
    assert got["before"] is True
    assert got["closed"] == {"box": False, "body": 0, "composing": None}
    assert got["escaped"] == {"box": False, "composing": None, "stopped": True}, \
        "Escape closes the pop-up and does not reach the drawer behind it"


def test_write_email_while_not_connected_opens_nothing():
    got = run("""
(async () => {
  const w = world({ responses: %s });
  const g = await G.boot(w.env);
  w.slot.innerHTML = g.slotHtml(%s, %s);
  press(w, g, "write", %s);
  out({ box: !!w.els["gm-compose"], composing: g.state().composing });
})();
""" % (json.dumps(status_answer(NOT_YET)), json.dumps(PID), json.dumps(CTX), json.dumps(PID)))
    assert got == {"box": False, "composing": None}
