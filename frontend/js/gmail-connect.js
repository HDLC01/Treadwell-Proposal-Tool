/* The Gmail button (#956, spec #955), on both boards: Direct Projects (/portal.html) and GC Projects
 * (/gc-projects.html, the same page). Since 2026-12-14 (Hanz: "can we have the connect button like on
 * the left of this x button") the button sits in the drawer's HEAD, immediately left of the close X,
 * on every tab of every Project the drawer opens (headHtml). Since 2026-12-15 (Hanz: "Disconnect gmail
 * should be near the x") "Disconnect Gmail" sits there too, between that button and the X, outlined
 * (.btn-o) and only while connected; a confirm still guards it. The Follow-up tab keeps the Gmail
 * BLOCK (slotHtml): a line saying the state and the draft buttons. One module, one state: paint()
 * repaints both.
 *
 * ONE CONNECTION PER PERSON. The Gmail connection is the person's own, found by their sign-in email
 * and shared with the BD CRM: a BD salesperson who connected there shows as connected here, and
 * Disconnect here ends it there too. The routes are the tool's (backend/project_gmail.py):
 *   GET  /api/gmail              {available, connected, email, connected_at, message, dropped}
 *   POST /api/gmail/connect      {return_to} -> {url}, Google's consent page
 *   POST /api/gmail/disconnect   -> the new status
 *
 * THE BUTTON CARRIES THE STATE, the way the Raken button on Project Analytics does (raken-connect.js),
 * in words and in its spoken name, never colour alone:
 *   connected       "Gmail Connected" after a check (green, .gm-on), the address in its spoken name,
 *                   then "Disconnect Gmail" (outlined, .btn-o, icons.js's log-out before the words)
 *   never / ended   "Connect Gmail" (outlined, .btn-o)
 *   Google dropped  "Reconnect Gmail" (red, .gm-off, icons.js's warning before the words)
 *   not set up      no button; "Gmail drafts are not set up on this server yet." on the Follow-up tab
 * On a phone the head button reads "Gmail" (the .gm-wide words hide), its spoken name and tooltip the
 * whole state, and its icon (check, warning) the cue that is not colour; Disconnect reads "Disconnect"
 * after its icon. Disconnect asks to confirm.
 *
 * THE HEAD'S LINE (headNoteHtml, #gm-head-note, a role="status" live region under the Project's name)
 * says what a press on the head's buttons (Connect, Disconnect), or Google's return, came to: on every
 * tab of every drawer, sent or not, because the Follow-up block is only on a sent drawer's Follow-up
 * tab. After a press from the head the focus goes back to the pressed button, which the repaint
 * replaced, or to the head's first button when the pressed one is gone. THE LINE NEVER CONTRADICTS THE BUTTON: a line that says Gmail is or is not connected
 * (Google's result, "Gmail is disconnected.") goes the moment the status says otherwise, so a refused
 * reconnect ("you said no at Google") by someone still connected never sits beside "Gmail Connected"
 * (Hanz's screenshot, 2026-12-15).
 *
 * CONNECT goes to Google's consent page (only that page is ever followed) and asks to come back to
 * the same board with the same Project open on its Follow-up tab: /portal.html?open=<id>&sec=followup.
 * BD's callback adds ?gmail=<result>; this script takes it out of the address at once (a reload never
 * shows it again) and says the result in plain words in the head's line of the Project it came back to.
 * That line, and what a press says, belong to one Project: another Project's drawer never shows them,
 * and drawing another Project's drawer lets them go.
 *
 * THE SLOT AND THE HEAD. portal.js draws the drawer as markup and repaints it every 12 seconds, so it
 * asks headHtml(pid) for the head's button, headNoteHtml(pid) for the head's line and slotHtml(pid)
 * for the Follow-up block on every paint, and all three always show what is known now. This script
 * also repaints them in place (#gm-head, #gm-head-note, #fu-gmail) when what it knows changes. Presses reach it
 * through one click listener on the document, so a repaint never loses them.
 *
 * The check is icons.js's "check" (window.TWIcon), never a typed glyph (tests/test_ui_icons.py).
 *
 * WRITE EMAIL (#957). portal.js hands slotHtml(pid, ctx) what the drawer already has: the Project's
 * name and the contacts the Proposal went to (primary first), or `down`, the reason the portal can't
 * be asked. NEVER THE PORTAL LINK: it holds the Customer's portal key, and only the server puts it in
 * the draft (POST /api/gmail/draft, backend/project_gmail.py). The slot draws "Write email", off with
 * its reason while Gmail isn't connected ("Connect Gmail first.") or the portal isn't responding. It
 * opens a pop-up appended to the page's body, OUTSIDE the drawer, so neither the drawer's 12-second
 * repaint nor this slot's own repaint ever touches what is typed in it: To (every contact, read-only),
 * a subject filled with the Project's name, and a body holding only LINK_SPOT, where the server puts
 * the link. "Save to Gmail drafts" saves a draft in the person's own Gmail (nothing is ever sent) and
 * shows "Open in Gmail"; a failure says why in plain words and leaves the typed words as they were.
 * A saved draft tells the page (env.onSaved), which repaints the drawer so "What has been done" gains
 * its line.
 *
 * AI DRAFT EMAIL (#958) sits before Write email, off for the same reasons. Pressed, it reads "Claude is
 * writing…" (both draft buttons wait: one Claude run at a time on this page) while the server asks
 * Claude (POST /api/gmail/ai-draft {proposal_id} -> {draft: {subject, body}}; the server gathers this
 * Scope's facts itself, so the page sends nothing else). The answer opens the SAME pop-up, titled "AI
 * draft email", filled with Claude's subject and body, which ends at LINK_SPOT. Its Save sends source
 * "ai", so the history line reads "AI draft saved to Gmail". Claude failing, or the person's budget
 * (10 in 10 minutes) spent, says the server's plain words under the buttons and opens nothing.
 *
 * Styling is classes only (.gm-connect, .gm-head, .gm-head-note, .gm-wide, .gm-on, .gm-off, .gm-msg, .gm-state, .gm-ok,
 * .gm-warn, .gm-c-*, the page's buttons .btn-p (the block's main actions) and .btn-o (outlined), and
 * its dialog classes .inv-*, .co-f), never a style attribute (the nginx CSP). Every value from
 * the server or the drawer is escaped.
 */
(function (root) {
  "use strict";

  const STATUS = "/api/gmail";
  const CONNECT = "/api/gmail/connect";
  const DISCONNECT = "/api/gmail/disconnect";
  const DRAFT = "/api/gmail/draft";
  const AI_DRAFT = "/api/gmail/ai-draft";
  const CLAUDE_FAILED = "Claude couldn't write the email just now. Try again in a minute, or write it yourself.";
  const GMAIL_PAGE = "https://mail.google.com/";                         // bd/gmail.py drafts_link
  const LINK_SPOT = "[Link to your proposal]";                           // project_gmail.LINK_SPOT
  const COMPOSE_ID = "gm-compose";
  const CONNECT_FIRST = "Connect Gmail first.";
  const NO_CONTACT = "This Proposal has no contact with an email address.";   // project_gmail.NO_CONTACT
  // The addresses a draft's To line can carry: bd/gmail_drafts.py is_plain_address (its _EMAIL, in
  // printable ASCII only). The server leaves every other one out of the draft, so the To line does too.
  const PLAIN_ADDRESS = /^[^@\s,;<>"()\[\]\\]+@[^@\s,;<>"()\[\]\\]+\.[^@\s,;<>"()\[\]\\]+$/;
  const PRINTABLE_ASCII = /^[!-~]+$/;

  /** Who the draft goes to, as project_gmail._addresses decides it: in the given order (primary
   *  first), each address once whatever its case, any a draft's To line can't carry left out. */
  function draftAddresses(list) {
    const out = [], seen = new Set();
    for (const value of Array.isArray(list) ? list : []) {
      if (typeof value !== "string") continue;
      const address = value.trim();
      const key = address.toLowerCase();
      if (!PRINTABLE_ASCII.test(address) || !PLAIN_ADDRESS.test(address) || seen.has(key)) continue;
      seen.add(key);
      out.push(address);
    }
    return out;
  }
  const CONSENT_PAGE = "https://accounts.google.com/o/oauth2/v2/auth";   // bd/gmail.py AUTH_URL
  const BOARDS = ["/portal.html", "/gc-projects.html"];
  const TAB = "followup";
  const SLOT_ID = "fu-gmail";
  const HEAD_ID = "gm-head";
  const HEAD_NOTE_ID = "gm-head-note";
  const AT_THE_TOP = " with the Gmail button at the top, beside the close button.";
  const OFF = "Gmail drafts are not set up on this server yet.";
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const CONFIRM_DISCONNECT = "Disconnect Gmail? The tool stops saving drafts in your Gmail, on the " +
    "project boards and in the BD CRM, until you connect again.";

  /** What Google's return says, in plain words. Anything else is not shown. */
  const RESULTS = {
    connected: "Gmail is connected. Drafts are saved in your own Gmail.",
    denied: "Gmail was not connected: you said no at Google.",
    expired: "The Gmail connect took too long, or was already used. Press Connect Gmail to try again.",
    missing_permission: "Gmail was not connected: Google needs every box ticked. " +
      "Press Connect Gmail and tick them all.",
    failed: "Gmail could not be connected just now. Try again in a minute.",
    off: OFF,
    not_allowed: "Your account can't connect Gmail here.",
    wrong_account: "Gmail was not connected: pick the Google account you sign in to the tool with.",
  };

  /** icons.js's icon before the head button's words, or "": the check before "Gmail Connected", the
   *  warning before "Reconnect Gmail" (on a phone both read "Gmail", so the icon is the cue that is
   *  not colour). aria-hidden by icons.js: the spoken name says the state. */
  function stateIcon(name) {
    return typeof root.TWIcon === "function" ? '<span class="gm-check">' + root.TWIcon(name, 14) + "</span>" : "";
  }

  function esc(s) {
    return String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  /** The result Google's return put in the address ("connected", ...), "" for one this page does not
   *  know, or null when there is none. */
  function resultFrom(search) {
    let q;
    try { q = new URLSearchParams(String(search || "")); } catch (e) { return null; }
    if (!q.has("gmail")) return null;
    const r = q.get("gmail") || "";
    return Object.prototype.hasOwnProperty.call(RESULTS, r) ? r : "";
  }

  /** The address without ?gmail=, the open Project and its tab kept. */
  function addressWithoutResult(pathname, search, hash) {
    let q;
    try { q = new URLSearchParams(String(search || "")); } catch (e) { q = new URLSearchParams(); }
    q.delete("gmail");
    const rest = q.toString();
    return String(pathname || "/") + (rest ? "?" + rest : "") + String(hash || "");
  }

  /** Where Connect comes back to: this board, this Project, its Follow-up tab. */
  function returnTo(pathname, pid) {
    const page = BOARDS.indexOf(String(pathname || "")) !== -1 ? String(pathname) : BOARDS[0];
    return page + "?" + new URLSearchParams([["open", String(pid || "")], ["sec", TAB]]).toString();
  }

  /** Google's consent page and nothing else: https on accounts.google.com at that one path. */
  function isConsentPage(url) {
    let u;
    try { u = new URL(String(url || "")); } catch (e) { return false; }
    return u.protocol === "https:" && !u.username && !u.password && u.origin + u.pathname === CONSENT_PAGE;
  }

  /** "Dec 3, 2026" from a server stamp already in Central, read off the text, or "". */
  function dayText(s) {
    const m = /^(\d{4})-(\d{2})-(\d{2})T/.exec(typeof s === "string" ? s : "");
    if (!m || +m[2] < 1 || +m[2] > 12) return "";
    return MONTHS[+m[2] - 1] + " " + (+m[3]) + ", " + m[1];
  }

  /** The button for a status: {look, text, aria, tip, disconnect} ("on", "off", "", or null while
   *  the status is not known), or null when the server cannot hold a connection (no button).
   *  `unchecked`: the status could not be read, so the button may be pressed but claims no state. */
  function view(status, unchecked) {
    if (!status && unchecked) {
      return { look: null, text: "Connect Gmail", aria: "Connect Gmail, the connection could not be checked",
               tip: "", disconnect: false };
    }
    if (!status) {
      return { look: null, text: "Connect Gmail", aria: "Connect Gmail, checking the connection", tip: "",
               disabled: true, disconnect: false };
    }
    if (status.available === false) return null;
    if (status.connected) {
      const who = typeof status.email === "string" ? status.email : "";
      const since = dayText(status.connected_at);
      return { look: "on", text: "Gmail Connected", icon: "check",
               aria: "Gmail connected" + (who ? " as " + who : ""),
               tip: "Connected" + (who ? " as " + who : "") + (since ? " since " + since : "") +
                 ". Drafts are saved in your own Gmail. Press to connect again.",
               disconnect: true };
    }
    const msg = typeof status.message === "string" ? status.message : "";
    // Every state has a tooltip, so a phone's bare "Gmail" can always be explained on hover too.
    if (status.dropped) {
      return { look: "off", text: "Reconnect Gmail", icon: "warning", aria: "Reconnect Gmail, the connection ended",
               tip: msg || "Your Gmail connection ended. Press to connect it again.", disconnect: false };
    }
    return { look: "", text: "Connect Gmail", aria: "Connect Gmail, not connected",
             tip: msg || "Gmail is not connected. Press to connect it.", disconnect: false };
  }

  /** The Follow-up block's line saying the state, now that its button is in the head, or "" when
   *  another line already says it (the status could not be read: the notice says so). */
  function stateLine(status, unchecked) {
    if (!status) return unchecked ? "" : "Checking your Gmail…";
    if (status.connected) {
      const who = typeof status.email === "string" ? status.email : "";
      const since = dayText(status.connected_at);
      return "Connected" + (who ? " as " + who : "") + (since ? " since " + since : "") +
        ". Drafts are saved in your own Gmail.";
    }
    if (status.dropped) return "Your Gmail connection ended. Reconnect it" + AT_THE_TOP;
    return "Gmail is not connected. Connect it" + AT_THE_TOP;
  }

  /** The head button's words, the part a phone hides in .gm-wide: "Connect Gmail" reads "Gmail". */
  function headWords(text) {
    const i = text.indexOf("Gmail");
    if (i < 0) return esc(text);
    const before = text.slice(0, i), after = text.slice(i + 5);
    return (before ? '<span class="gm-wide">' + esc(before) + "</span>" : "") + "Gmail" +
      (after ? '<span class="gm-wide">' + esc(after) + "</span>" : "");
  }

  /** One instance per page: what it knows, the slot's and the head's markup, and the presses. */
  function create(env) {
    let status = null;          // the last status that answered, or null
    let unchecked = false;      // the status was asked for and could not be read
    let notice = null;          // {text, tone, pid, head, claims}: the line under the buttons, or under the head's title
    let busy = false;
    const contexts = new Map();  // pid -> {project, to, down} (a Map: a pid can never name a property): what the drawer last said about it
    let compose = null;         // the open pop-up: {pid, box, saving, saved, ai}
    let writing = null;         // the Project Claude is writing an AI draft for, or null
    const held = {};            // pid -> {subject, body}: Claude's draft that came back after the drawer moved on

    const headers = (extra) => Object.assign({}, extra || {}, env.authHeaders());
    // `pid`: the Project the line is about (Google's result, a press), so it shows on that Project's
    // tab only; null for what is true on every Project (the status could not be read).
    // `head`: the line is about the head's Connect button (a refused press, Google's result), so it
    // shows in the head, under the Project's name, on every tab of every drawer. The Follow-up block
    // is only on a sent drawer's Follow-up tab, so a line there would be unseen on the Chat tab or on
    // an unsent Project. Disconnect is the head's too (2026-12-15); the draft buttons say theirs in the
    // block. `claims`: true or false when the words say Gmail is or is not connected, so settle() can
    // let them go once the status says otherwise.
    const say = (text, tone, pid, head, claims) => {
      notice = text ? { text: text, tone: tone || "warn", pid: pid ? String(pid) : null, head: !!head,
                        claims: typeof claims === "boolean" ? claims : null } : null;
    };
    /** Let go of a line that says the opposite of what the status now says: it would contradict the
     *  head's button ("Gmail was not connected" beside "Gmail Connected"). */
    const settle = () => {
      if (notice && notice.claims !== null && status && status.available !== false &&
          !!status.connected !== notice.claims) notice = null;
    };
    const shows = (pid) => {
      settle();
      return !!notice && (!notice.pid || pid == null || notice.pid === String(pid));
    };
    const messageOf = (body, fallback) =>
      (body && typeof body.message === "string" && body.message) || fallback;

    /** Why Write email can't be pressed on this Project now, or "" when it can. */
    function writeBlocked(c) {
      if (c.down) return c.down;
      if (!c.to.length) return NO_CONTACT;      // nobody to write to: the save could only be refused
      if (!status) return unchecked ? "Gmail's connection can't be checked right now." : "Checking your Gmail…";
      if (status.available === false) return (typeof status.message === "string" && status.message) || OFF;
      if (!status.connected) return CONNECT_FIRST;
      return "";
    }

    /** The draft buttons, when the drawer said what this Project is (a sent Proposal), filled
     *  (.btn-p): they are the block's main actions. Off, the reason is in their spoken name and
     *  tooltip, and in words beside them when it is the portal or no contact to write to ("not
     *  connected", "not set up" and "can't be checked" are already the block's own lines). */
    function draftHtml(pid) {
      const c = contexts.get(String(pid));
      if (!c) return "";
      const why = writeBlocked(c);
      const off = (name) => (why ? ' disabled aria-label="' + esc(name + ", " + why) + '" title="' + esc(why) + '"'
        : writing !== null ? " disabled" : "");
      const mine = !why && writing === String(pid);
      let html = '<div class="fu-line gm-drafts"><button type="button" class="btn btn-p" data-gmail-act="ai"' +
        (mine ? ' disabled aria-label="AI draft email, Claude is writing"' : off("AI draft email")) + ">" +
        (mine ? "Claude is writing…" : "AI draft email") + "</button>" +
        '<button type="button" class="btn btn-p" data-gmail-act="write"' + off("Write email") +
        ">Write email</button></div>";
      // Not connected is said by the block's own state line, which says where the button is.
      const says = !!c.down || !c.to.length;
      if (why && says) html += '<p class="note gm-msg gm-why">' + esc(why) + "</p>";
      return html;
    }

    function inner(pid) {
      const v = view(status, unchecked);
      let html = draftHtml(pid);
      if (v === null) {
        html += '<p class="note gm-msg">' + esc((status && status.message) || OFF) + "</p>";
      } else {
        // No Connect button here: it is the head's, beside the close X (2026-12-14).
        const line = stateLine(status, unchecked);
        if (line) html += '<p class="note gm-msg gm-state">' + esc(line) + "</p>";
        // No Disconnect button here either: it is the head's, beside the close X (2026-12-15).
      }
      if (shows(pid) && !notice.head) {
        html += '<p class="note gm-msg gm-' + (notice.tone === "ok" ? "ok" : "warn") + '" role="status">' +
          esc(notice.text) + "</p>";
      }
      return html;
    }

    /** The head's buttons for the Project `pid`, or "" when there is none (not set up): the Gmail
     *  button, then, while connected, "Disconnect Gmail", so Disconnect is the one beside the X.
     *  Outlined (.btn-o), a secondary action, never the red fill; on a phone it reads "Disconnect"
     *  after icons.js's log-out icon, its spoken name and tooltip the whole action. */
    function headInner(pid) {
      const v = view(status, unchecked);
      if (v === null) return "";
      const cls = "btn " + (v.look ? "gm-" + v.look : "btn-s btn-o");
      let html = '<button type="button" class="' + cls + '" data-gmail-act="connect" aria-label="' + esc(v.aria) + '"' +
        (v.tip ? ' title="' + esc(v.tip) + '"' : "") + (v.disabled || busy ? " disabled" : "") + ">" +
        (v.icon ? stateIcon(v.icon) : "") + headWords(v.text) + "</button>";
      if (v.disconnect) {
        const who = typeof status.email === "string" ? status.email : "";
        html += '<button type="button" class="btn btn-s btn-o" data-gmail-act="disconnect" aria-label="' +
          esc("Disconnect Gmail" + (who ? ", " + who : "")) + '" title="' +
          esc("Disconnect Gmail" + (who ? " (" + who + ")" : "")) + '"' + (busy ? " disabled" : "") + ">" +
          stateIcon("log-out") + 'Disconnect<span class="gm-wide"> Gmail</span></button>';
      }
      return html;
    }

    /** The Gmail button for the drawer's head, immediately left of the close X, on every tab of the
     *  Project `pid`. The span is always there, empty when there is no button, so a repaint can fill
     *  it in place. Drawing another Project's head lets go of a head line about a different one. */
    function headHtml(pid) {
      if (notice && notice.head && notice.pid && notice.pid !== String(pid == null ? "" : pid)) notice = null;
      return '<span class="gm-head" id="' + HEAD_ID + '" data-gmail-pid="' + esc(pid) + '">' + headInner(pid) +
        "</span>";
    }

    /** The words of a head line for the Project `pid` (a refused Connect, Google's result), or "". */
    function headNoteText(pid) {
      return shows(pid) && notice.head ? notice.text : "";
    }
    function headNoteClass(pid) {
      const t = headNoteText(pid);
      return "note gm-msg gm-head-note" + (t ? (notice.tone === "ok" ? " gm-ok" : " gm-warn") : "");
    }

    /** The head's line, under the Project's name: what a press on the head's button, or Google's
     *  return, says, seen and heard on every tab of every drawer. A live region (role="status") that
     *  is always drawn, empty until there is something to say, so a screen reader speaks the words
     *  when they arrive. */
    function headNoteHtml(pid) {
      return '<p class="' + headNoteClass(pid) + '" id="' + HEAD_NOTE_ID + '" role="status" data-gmail-pid="' +
        esc(pid) + '">' + esc(headNoteText(pid)) + "</p>";
    }

    /** The Follow-up tab's Gmail block, as markup, for the Project `pid`. Drawing another Project's
     *  tab lets go of a line that was about a different one: it is old news after that.
     *  `ctx` ({project, to, down}) is what the drawer knows about this sent Proposal; without it
     *  there are no draft buttons. */
    function slotHtml(pid, ctx) {
      if (notice && notice.pid && notice.pid !== String(pid == null ? "" : pid)) notice = null;
      if (ctx && typeof ctx === "object") {
        contexts.set(String(pid == null ? "" : pid), {
          project: typeof ctx.project === "string" ? ctx.project : "",
          to: draftAddresses(ctx.to),
          down: typeof ctx.down === "string" ? ctx.down : "",
        });
      }
      return '<div class="gm-connect" id="' + SLOT_ID + '" data-gmail-pid="' + esc(pid) + '">' + inner(pid) + "</div>";
    }

    /** Repaint the head's button, the head's line and the Follow-up block in place, whichever the
     *  drawer has open. The head's line keeps its element (only its words and class change), so the
     *  live region a screen reader is watching is the one that changes. */
    function paint() {
      const get = (id) => (env.document && env.document.getElementById ? env.document.getElementById(id) : null);
      const head = get(HEAD_ID);
      if (head) head.innerHTML = headInner(head.dataset ? head.dataset.gmailPid : undefined);
      const note = get(HEAD_NOTE_ID);
      if (note) {
        const npid = note.dataset ? note.dataset.gmailPid : undefined;
        note.className = headNoteClass(npid);
        note.textContent = headNoteText(npid);
      }
      const el = get(SLOT_ID);
      if (el) el.innerHTML = inner(el.dataset ? el.dataset.gmailPid : undefined);
    }

    /** True when the head's button has the keyboard's focus (a press from it, by key or click). */
    function headFocused() {
      const doc = env.document, head = doc && doc.getElementById ? doc.getElementById(HEAD_ID) : null;
      const at = doc ? doc.activeElement : null;
      return !!(head && at && (at === head || (head.contains && head.contains(at))));
    }

    /** Give the focus back to the head's button: a repaint replaced the one that had it. `act` names
     *  the button that was pressed (data-gmail-act): it takes the focus while it is still drawn, so a
     *  failed Disconnect leaves the focus on Disconnect, never on "Gmail Connected", where a second
     *  Enter would run Connect and leave for Google. Otherwise the head's first button takes it. */
    function refocusHead(act) {
      const doc = env.document, head = doc && doc.getElementById ? doc.getElementById(HEAD_ID) : null;
      const find = (sel) => (head && head.querySelector ? head.querySelector(sel) : null);
      const b = (act && find('[data-gmail-act="' + act + '"]')) || find("button");
      if (b && b.focus) b.focus();
    }

    async function refresh() {
      try {
        const r = await env.fetch(env.base() + STATUS, { headers: headers() });
        const body = await r.json().catch(() => null);
        if (r.ok && body && body.gmail && typeof body.gmail === "object") {
          status = body.gmail;
          unchecked = false;
        } else {
          // A status that cannot be read leaves the button as it was: the state is only unknown.
          say(messageOf(body, "Gmail's connection can't be checked right now."));
          unchecked = !status;
        }
      } catch (e) {
        say("Couldn't reach the server.");
        unchecked = !status;
      }
      paint();
    }

    /** Connect Gmail: to Google's consent page, coming back to this board and Project. A refusal is
     *  said in the head's line (every tab, every drawer), and the focus goes back to the button. */
    async function connect(pid) {
      if (busy) return;
      const hadFocus = headFocused();
      busy = true;
      if (notice && notice.head) notice = null;      // an old head line: this press says its own
      paint();
      try {
        const r = await env.fetch(env.base() + CONNECT, {
          method: "POST",
          headers: headers({ "Content-Type": "application/json" }),
          body: JSON.stringify({ return_to: returnTo(env.location.pathname, pid) }),
        });
        const body = await r.json().catch(() => null);
        if (r.ok && body && isConsentPage(body.url)) { env.go(body.url); return; }
        say(r.ok ? "Couldn't start the Gmail connect." : messageOf(body, "Couldn't start the Gmail connect."),
          "warn", pid, true);
      } catch (e) {
        say("Couldn't reach the server.", "warn", pid, true);
      }
      busy = false;
      paint();
      if (hadFocus) refocusHead();
    }

    /** Disconnect Gmail, once the person confirms, pressed in the Project `pid`'s head. What it came
     *  to is said in the head's line. The focus goes back to Disconnect when it failed (still
     *  connected, so Disconnect is still drawn), else to the head's one button, "Connect Gmail". */
    async function disconnect(pid) {
      if (busy || !env.confirm || !env.confirm(CONFIRM_DISCONNECT)) return;
      const hadFocus = headFocused();
      busy = true;
      if (notice && notice.head) notice = null;      // an old head line: this press says its own
      paint();
      try {
        const r = await env.fetch(env.base() + DISCONNECT, { method: "POST", headers: headers() });
        const body = await r.json().catch(() => null);
        if (r.ok && body && body.gmail) {
          status = body.gmail;
          say("Gmail is disconnected.", "ok", pid, true, false);
        } else {
          say(messageOf(body, "Couldn't disconnect Gmail."), "warn", pid, true);
        }
      } catch (e) {
        say("Couldn't reach the server.", "warn", pid, true);
      }
      busy = false;
      paint();
      if (hadFocus) refocusHead("disconnect");
    }

    // ── Write email: the pop-up ──────────────────────────────────────────────────────────────────
    const byId = (id) => (env.document && env.document.getElementById ? env.document.getElementById(id) : null);

    function composeHtml(c, ai) {
      return '<div class="inv-dlg gm-c" role="dialog" aria-modal="true" aria-labelledby="gm-c-title">' +
        '<div class="inv-h" id="gm-c-title">' + (ai ? "AI draft email" : "Write email") + "</div>" +
        '<p class="inv-sub">' + (ai ? "Claude wrote this from this Proposal's own history. Check it and " +
          "change anything you like. " : "") + "Saved in your own Gmail drafts, with your signature. " +
        "Nothing is sent: you send it from Gmail.</p>" +
        '<div class="inv-f co-f"><span>To</span><p class="gm-c-to" id="gm-c-to">' +
        c.to.map(esc).join(", ") + "</p></div>" +
        '<label class="inv-f co-f"><span>Subject</span>' +
        '<input id="gm-c-subject" type="text" maxlength="200" autocomplete="off"></label>' +
        '<label class="inv-f co-f"><span>Email</span>' +
        '<textarea id="gm-c-body" rows="10" maxlength="10000"></textarea></label>' +
        '<p class="note gm-c-help">' + esc(LINK_SPOT) + " is where the Customer's link to their Proposal " +
        "goes. It is put in when the draft is saved, and never shown here. Delete it and the link goes " +
        "at the end.</p>" +
        '<p class="note gm-msg" id="gm-c-msg" role="status"></p>' +
        '<div class="inv-act"><span id="gm-c-done"></span>' +
        '<button type="button" class="btn btn-s" data-gmail-act="close">Close</button>' +
        '<button type="button" class="btn btn-p" id="gm-c-save" data-gmail-act="save">Save to Gmail drafts</button>' +
        "</div></div>";
    }

    /** Write email on the Project `pid`: the pop-up, outside the drawer, with the To line, the
     *  Project's name as the subject and the link's spot as the body. `filled` ({subject, body}) is
     *  Claude's AI draft instead, and makes it the AI draft email pop-up. */
    function openCompose(pid, filled) {
      const c = contexts.get(String(pid));
      const doc = env.document;
      if (!c || writeBlocked(c) || !doc || !doc.createElement || !doc.body) return;
      closeCompose();
      const ai = !!filled;
      const box = doc.createElement("div");
      box.className = "inv-ov gm-compose";
      box.id = COMPOSE_ID;
      box.innerHTML = composeHtml(c, ai);
      doc.body.appendChild(box);
      compose = { pid: String(pid), box: box, saving: false, saved: false, ai: ai };
      const subject = byId("gm-c-subject"), body = byId("gm-c-body");
      if (subject) subject.value = ai ? filled.subject : c.project;
      if (body) {
        body.value = ai ? filled.body : LINK_SPOT;
        if (body.focus) body.focus();
      }
    }

    function closeCompose() {
      if (!compose) return;
      const box = compose.box;
      compose = null;
      if (box && box.parentNode && box.parentNode.removeChild) box.parentNode.removeChild(box);
      else if (box && box.remove) box.remove();
    }

    /** The line in the pop-up, and the Save button's state. Never touches the subject or the body. */
    function composeSays(text, tone) {
      const m = byId("gm-c-msg");
      if (m) {
        m.className = "note gm-msg" + (text ? (tone === "ok" ? " gm-ok" : " gm-warn") : "");
        m.textContent = text || "";
      }
      const save = byId("gm-c-save");
      if (save && compose) {
        save.disabled = compose.saving || compose.saved;
        save.textContent = compose.saved ? "Saved" : compose.saving ? "Saving…" : "Save to Gmail drafts";
      }
    }

    /** What a refused save says: the fields that need fixing, else the server's own plain words. */
    function refusal(body) {
      if (body && body.fields && typeof body.fields === "object") {
        const words = Object.keys(body.fields).map((k) => body.fields[k]).filter((s) => typeof s === "string");
        if (words.length && !(body.fields.gmail)) return words.join(" ");
      }
      return messageOf(body, "Couldn't save the draft.");
    }

    async function saveCompose() {
      if (!compose || compose.saving || compose.saved) return;
      const mine = compose;
      const subject = byId("gm-c-subject"), body = byId("gm-c-body");
      mine.saving = true;
      composeSays("Saving to your Gmail drafts…", "ok");
      const payload = { proposal_id: mine.pid, subject: subject ? subject.value : "", body: body ? body.value : "" };
      if (mine.ai) payload.source = "ai";            // the history line says "AI draft saved to Gmail"
      let r = null, got = null;
      try {
        r = await env.fetch(env.base() + DRAFT, {
          method: "POST",
          headers: headers({ "Content-Type": "application/json" }),
          body: JSON.stringify(payload),
        });
        got = await r.json().catch(() => null);
      } catch (e) {
        r = null;
      }
      mine.saving = false;
      if (compose !== mine) return;                       // closed while it was saving
      if (r && r.ok && got && got.ok && got.draft) {
        mine.saved = true;
        const url = typeof got.draft.gmail_url === "string" ? got.draft.gmail_url : "";
        const done = byId("gm-c-done");
        if (done && url.indexOf(GMAIL_PAGE) === 0) {
          done.innerHTML = '<a class="btn btn-s gm-c-open" href="' + esc(url) +
            '" target="_blank" rel="noopener noreferrer">Open in Gmail</a>';
        }
        composeSays(got.logged === false ? messageOf(got, "The draft is in your Gmail.") :
          "Saved in your Gmail drafts. Nothing was sent.", got.logged === false ? "warn" : "ok");
        if (env.onSaved) env.onSaved(mine.pid);
        return;
      }
      composeSays(r ? refusal(got) : "Couldn't reach the server. Your words are still here.", "warn");
      // Not connected, or Google dropped it: the Gmail line catches up with what the server said.
      if (r && got && got.fields && got.fields.gmail) await refresh();
    }

    /** True when the drawer shows the Follow-up tab of the Project `pid` right now. */
    function onScreen(pid) {
      const el = byId(SLOT_ID);
      return !!(el && el.dataset && el.dataset.gmailPid === String(pid));
    }

    /** AI draft email on the Project `pid`: Claude writes, then the pop-up opens filled. A refusal
     *  (Claude failed, the budget is spent, Gmail is not connected) is said under the buttons.
     *  Claude can take most of a minute: when the drawer has moved to another Project or closed by
     *  then, the draft waits, the Project's own line says it is ready, and the next press opens it
     *  without asking Claude again. */
    async function aiDraft(pid) {
      const c = contexts.get(String(pid));
      if (!c || writing !== null || writeBlocked(c)) return;
      const waiting = held[String(pid)];
      if (waiting) {
        delete held[String(pid)];
        if (notice && notice.pid === String(pid)) notice = null;
        paint();
        openCompose(pid, waiting);
        return;
      }
      writing = String(pid);
      if (notice && notice.pid === writing) notice = null;     // an old line about this Project
      paint();
      let r = null, got = null;
      try {
        r = await env.fetch(env.base() + AI_DRAFT, {
          method: "POST",
          headers: headers({ "Content-Type": "application/json" }),
          body: JSON.stringify({ proposal_id: String(pid) }),
        });
        got = await r.json().catch(() => null);
      } catch (e) {
        r = null;
      }
      writing = null;
      const d = r && r.ok && got && got.ok && got.draft;
      if (d && typeof d.subject === "string" && typeof d.body === "string") {
        if (!onScreen(pid)) {
          held[String(pid)] = { subject: d.subject, body: d.body };
          say("Claude's draft" + (c.project ? " for " + c.project : "") +
            " is ready. Press AI draft email to open it.", "ok", pid);
          paint();
          return;
        }
        paint();
        openCompose(pid, { subject: d.subject, body: d.body });
        return;
      }
      say(r ? messageOf(got, CLAUDE_FAILED) : "Couldn't reach the server.", "warn", pid);
      paint();
      // Not connected, or Google dropped it: the Gmail line catches up with what the server said.
      if (r && got && got.fields && got.fields.gmail) await refresh();
    }

    /** Escape closes the pop-up, and only the pop-up (the drawer behind it stays open). */
    function onKey(e) {
      if (!compose || !e || e.key !== "Escape") return;
      if (e.stopPropagation) e.stopPropagation();
      closeCompose();
    }

    /** The one listener: a press on any of the buttons, wherever the drawer or the pop-up drew it. */
    function onClick(e) {
      const b = e && e.target && e.target.closest ? e.target.closest("[data-gmail-act]") : null;
      if (!b) return undefined;
      const act = b.dataset.gmailAct;
      if (act === "save") return saveCompose();
      if (act === "close") return closeCompose();
      const slot = b.closest("[data-gmail-pid]");
      const pid = slot ? slot.dataset.gmailPid : "";
      if (act === "write") return openCompose(pid);
      if (act === "ai") return aiDraft(pid);
      return act === "disconnect" ? disconnect(pid) : connect(pid);
    }

    /** Google's result, out of the address first, then into the slot of the Project it came back to. */
    function takeResult() {
      const result = resultFrom(env.location.search);
      if (result === null) return;
      try {
        env.history.replaceState(null, "", addressWithoutResult(env.location.pathname,
          env.location.search, env.location.hash));
      } catch (e) { /* an old browser keeps the address; the words still show */ }
      let back = null;
      try { back = new URLSearchParams(String(env.location.search || "")).get("open"); } catch (e) { back = null; }
      // What the result says about the connection: "connected" says it is on; every refusal says
      // this connect did not happen ("off" says nothing: the button is gone). settle() lets the line
      // go when the status says otherwise, e.g. a refused reconnect by someone still connected.
      const claims = result === "connected" ? true : result === "off" ? null : false;
      if (result) say(RESULTS[result], result === "connected" ? "ok" : "warn", back, true, claims);
    }

    return { slotHtml, headHtml, headNoteHtml, paint, refresh, connect, disconnect, onClick, onKey, takeResult,
             openCompose, saveCompose, closeCompose, aiDraft,
             state: () => ({ status: status, notice: notice, composing: compose ? compose.pid : null }) };
  }

  /** Start on the page: take Google's result, listen for presses, ask the status. */
  async function boot(env) {
    const g = create(env);
    g.takeResult();
    if (env.document && env.document.addEventListener) {
      env.document.addEventListener("click", g.onClick);
      env.document.addEventListener("keydown", g.onKey, true);
    }
    await g.refresh();
    return g;
  }

  const api = { RESULTS, LINK_SPOT, resultFrom, addressWithoutResult, returnTo, isConsentPage, view, create, boot };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; return; }   // node, for tests
  const env = {
    document: root.document,
    location: root.location,
    history: root.history,
    fetch: (url, opts) => root.fetch(url, opts),
    base: () => (root.TW && root.TW.resolveApiBase ? root.TW.resolveApiBase() : ""),
    authHeaders: () => (root.TW && root.TW.authHeaders ? root.TW.authHeaders() : {}),
    go: (url) => root.location.assign(url),
    confirm: (message) => root.confirm(message),
    // A saved draft: portal.js repaints the open drawer, so "What has been done" gains its line.
    onSaved: (pid) => {
      try {
        root.document.dispatchEvent(new root.CustomEvent("tw:gmail-draft-saved", { detail: { pid: pid } }));
      } catch (e) { /* the next 12-second repaint shows the line anyway */ }
    },
  };
  const page = create(env);
  root.TWGmailConnect = page;
  page.takeResult();
  root.document.addEventListener("click", page.onClick);
  // Capture: Escape closes the pop-up before portal.js's own Escape closes the drawer behind it.
  root.document.addEventListener("keydown", page.onKey, true);
  // After the sign-in: the status route needs the person's token.
  (async () => {
    try { if (root.TWAuth && root.TWAuth.ready) await root.TWAuth.ready; } catch (e) { return; }
    await page.refresh();
  })();
})(typeof window !== "undefined" ? window : globalThis);
