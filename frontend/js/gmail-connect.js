/* The Gmail button on a Project's Follow-up tab (#956, spec #955), on both boards: Direct Projects
 * (/portal.html) and GC Projects (/gc-projects.html, the same page).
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
 *   connected       "Gmail Connected" after a check (green, .gm-on), "Disconnect Gmail" beside it
 *   never / ended   "Connect Gmail"
 *   Google dropped  "Reconnect Gmail" (red, .gm-off)
 *   not set up      no button; "Gmail drafts are not set up on this server yet."
 * Disconnect asks to confirm first.
 *
 * CONNECT goes to Google's consent page (only that page is ever followed) and asks to come back to
 * the same board with the same Project open on its Follow-up tab: /portal.html?open=<id>&sec=followup.
 * BD's callback adds ?gmail=<result>; this script takes it out of the address at once (a reload never
 * shows it again) and says the result in plain words in the slot of the Project it came back to.
 * That line, and what a press says, belong to one Project: another Project's tab never shows them,
 * and drawing another Project's tab lets them go. On a sent drawer whose portal is not answering the
 * Follow-up tab still draws the slot (portal.js renderPortalUnknown), so the result is never lost.
 *
 * THE SLOT. portal.js draws the Follow-up tab as markup and repaints it every 12 seconds, so it asks
 * slotHtml(pid) for this block on every paint, and the block always shows what is known now. This
 * script also repaints the slot in place (#fu-gmail) when what it knows changes. Presses reach it
 * through one click listener on the document, so a repaint never loses them.
 *
 * The check is icons.js's "check" (window.TWIcon), never a typed glyph (tests/test_ui_icons.py).
 *
 * Styling is classes only (.gm-connect, .gm-on, .gm-off, .gm-msg, .gm-ok, .gm-warn, from portal.html's
 * own stylesheet), never a style attribute (the nginx CSP). Every value from the server is escaped.
 */
(function (root) {
  "use strict";

  const STATUS = "/api/gmail";
  const CONNECT = "/api/gmail/connect";
  const DISCONNECT = "/api/gmail/disconnect";
  const CONSENT_PAGE = "https://accounts.google.com/o/oauth2/v2/auth";   // bd/gmail.py AUTH_URL
  const BOARDS = ["/portal.html", "/gc-projects.html"];
  const TAB = "followup";
  const SLOT_ID = "fu-gmail";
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

  /** icons.js's check, drawn before "Gmail Connected" (aria-hidden: the words say it), or "". */
  function checkIcon() {
    return typeof root.TWIcon === "function" ? '<span class="gm-check">' + root.TWIcon("check", 14) + "</span>" : "";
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
      return { look: "on", text: "Gmail Connected", check: true,
               aria: "Gmail connected" + (who ? " as " + who : ""),
               tip: "Connected" + (who ? " as " + who : "") + (since ? " since " + since : "") +
                 ". Drafts are saved in your own Gmail. Press to connect again.",
               disconnect: true };
    }
    const msg = typeof status.message === "string" ? status.message : "";
    if (status.dropped) {
      return { look: "off", text: "Reconnect Gmail", aria: "Reconnect Gmail, the connection ended", tip: msg,
               disconnect: false };
    }
    return { look: "", text: "Connect Gmail", aria: "Connect Gmail, not connected", tip: msg, disconnect: false };
  }

  /** One instance per page: what it knows, the slot's markup, and the two presses. */
  function create(env) {
    let status = null;          // the last status that answered, or null
    let unchecked = false;      // the status was asked for and could not be read
    let notice = null;          // {text, tone, pid}: the line under the buttons
    let busy = false;

    const headers = (extra) => Object.assign({}, extra || {}, env.authHeaders());
    // `pid`: the Project the line is about (Google's result, a press), so it shows on that Project's
    // tab only; null for what is true on every Project (the status could not be read).
    const say = (text, tone, pid) => {
      notice = text ? { text: text, tone: tone || "warn", pid: pid ? String(pid) : null } : null;
    };
    const shows = (pid) => !!notice && (!notice.pid || pid == null || notice.pid === String(pid));
    const messageOf = (body, fallback) =>
      (body && typeof body.message === "string" && body.message) || fallback;

    function inner(pid) {
      const v = view(status, unchecked);
      let html = "";
      if (v === null) {
        html += '<p class="note gm-msg">' + esc((status && status.message) || OFF) + "</p>";
      } else {
        html += '<div class="fu-line">';
        const cls = "btn btn-s" + (v.look ? " gm-" + v.look : "");
        html += '<button type="button" class="' + cls + '" data-gmail-act="connect" aria-label="' + esc(v.aria) +
          '"' + (v.tip ? ' title="' + esc(v.tip) + '"' : "") + (v.disabled || busy ? " disabled" : "") + ">" +
          (v.check ? checkIcon() : "") + esc(v.text) + "</button>";
        if (v.disconnect) {
          html += '<button type="button" class="btn btn-s" data-gmail-act="disconnect"' +
            (busy ? " disabled" : "") + ">Disconnect Gmail</button>";
        }
        html += "</div>";
      }
      if (shows(pid)) {
        html += '<p class="note gm-msg gm-' + (notice.tone === "ok" ? "ok" : "warn") + '" role="status">' +
          esc(notice.text) + "</p>";
      }
      return html;
    }

    /** The Follow-up tab's Gmail block, as markup, for the Project `pid`. Drawing another Project's
     *  tab lets go of a line that was about a different one: it is old news after that. */
    function slotHtml(pid) {
      if (notice && notice.pid && notice.pid !== String(pid == null ? "" : pid)) notice = null;
      return '<div class="gm-connect" id="' + SLOT_ID + '" data-gmail-pid="' + esc(pid) + '">' + inner(pid) + "</div>";
    }

    /** Repaint the slot in place, when the drawer has one open. */
    function paint() {
      const el = env.document && env.document.getElementById ? env.document.getElementById(SLOT_ID) : null;
      if (el) el.innerHTML = inner(el.dataset ? el.dataset.gmailPid : undefined);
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

    /** Connect Gmail: to Google's consent page, coming back to this board and Project. */
    async function connect(pid) {
      if (busy) return;
      busy = true;
      paint();
      try {
        const r = await env.fetch(env.base() + CONNECT, {
          method: "POST",
          headers: headers({ "Content-Type": "application/json" }),
          body: JSON.stringify({ return_to: returnTo(env.location.pathname, pid) }),
        });
        const body = await r.json().catch(() => null);
        if (r.ok && body && isConsentPage(body.url)) { env.go(body.url); return; }
        say(r.ok ? "Couldn't start the Gmail connect." : messageOf(body, "Couldn't start the Gmail connect."), "warn", pid);
      } catch (e) {
        say("Couldn't reach the server.", "warn", pid);
      }
      busy = false;
      paint();
    }

    /** Disconnect Gmail, once the person confirms, pressed on the Project `pid`'s tab. */
    async function disconnect(pid) {
      if (busy || !env.confirm || !env.confirm(CONFIRM_DISCONNECT)) return;
      busy = true;
      paint();
      try {
        const r = await env.fetch(env.base() + DISCONNECT, { method: "POST", headers: headers() });
        const body = await r.json().catch(() => null);
        if (r.ok && body && body.gmail) {
          status = body.gmail;
          say("Gmail is disconnected.", "ok", pid);
        } else {
          say(messageOf(body, "Couldn't disconnect Gmail."), "warn", pid);
        }
      } catch (e) {
        say("Couldn't reach the server.", "warn", pid);
      }
      busy = false;
      paint();
    }

    /** The one listener: a press on either button, wherever the drawer has drawn it. */
    function onClick(e) {
      const b = e && e.target && e.target.closest ? e.target.closest("[data-gmail-act]") : null;
      if (!b) return undefined;
      const slot = b.closest("[data-gmail-pid]");
      const pid = slot ? slot.dataset.gmailPid : "";
      return b.dataset.gmailAct === "disconnect" ? disconnect(pid) : connect(pid);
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
      if (result) say(RESULTS[result], result === "connected" ? "ok" : "warn", back);
    }

    return { slotHtml, paint, refresh, connect, disconnect, onClick, takeResult,
             state: () => ({ status: status, notice: notice }) };
  }

  /** Start on the page: take Google's result, listen for presses, ask the status. */
  async function boot(env) {
    const g = create(env);
    g.takeResult();
    if (env.document && env.document.addEventListener) env.document.addEventListener("click", g.onClick);
    await g.refresh();
    return g;
  }

  const api = { RESULTS, resultFrom, addressWithoutResult, returnTo, isConsentPage, view, create, boot };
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
  };
  const page = create(env);
  root.TWGmailConnect = page;
  page.takeResult();
  root.document.addEventListener("click", page.onClick);
  // After the sign-in: the status route needs the person's token.
  (async () => {
    try { if (root.TWAuth && root.TWAuth.ready) await root.TWAuth.ready; } catch (e) { return; }
    await page.refresh();
  })();
})(typeof window !== "undefined" ? window : globalThis);
