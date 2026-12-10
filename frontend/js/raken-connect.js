/* Connect Raken (#781): the admin-only control on the Project Analytics page.
 *
 * Its own script, so the page's own script (js/project-calendar.js) stays free of writes: this is
 * the only place on the page that sends one (the POSTs that finish a sign-in and Disconnect
 * Raken). It finds the page's
 * header (".top") or makes its own row, and puts a status line and a "Connect Raken" button in it.
 * A member who is not an admin gets nothing at all; the routes refuse them anyway (403).
 *
 * The sign-in, as the browser sees it:
 *   1. "Connect Raken" asks GET /api/raken/connect for Raken's Allow-page address (a GET with the
 *      bearer token: this app has no cookies, so a bare navigation to the route would carry no
 *      identity) and goes there. Only an https address on app.rakenapp.com is followed.
 *   2. Raken sends the browser to /api/raken/callback, which bounces back to this page with
 *      raken_code and raken_state (or raken_error) in the address.
 *   3. This script takes them out of the address at once and hands them to POST
 *      /api/raken/callback, then shows the status.
 *
 * The Public API's status (#927) comes from one GET /userInfo on the server: "Connected as <name>",
 * with a warning when that Raken account can change data (any role but ROLE_USER, Raken's
 * view-only member, a role the server could not read included). While the server holds a Public
 * API sign-in, a "Disconnect Raken" button asks the admin to confirm, then POSTs
 * /api/raken/disconnect, which ends the sign-in at Raken and forgets it. The Public API's line comes
 * before the MCP's when it is connected, since Project Analytics reads the Public API first.
 *
 * Raken's MCP (#876) is the fallback (Hanz, 2026-12-10): Project Analytics reads it only when the
 * Public API gives no answer. "Connect Raken" signs in to the Public API and follows only its fixed
 * Allow page. A second button, "Connect the MCP fallback" (GET /api/raken/connect?via=mcp; the same
 * callback finishes it), is there whenever the server has the MCP set up, so an admin can keep the
 * fallback signed in; it follows any https page on rakenapp.com (or a subdomain), since the MCP's
 * Allow page comes from Raken's published metadata. The connected line ends by saying whether the
 * fallback is signed in. While the Public API is not connected and the MCP is, the line says which
 * Raken account the MCP is signed in as (the name, or email, the server got from Raken's
 * get_user_info at sign-in), who connected it, when, and when Raken was last read and through
 * which; an expired MCP sign-in is a warning that names the fallback's button. A server with no
 * Public API client set up has only "Connect Raken", and there it signs in to the MCP.
 *
 * THE BUTTONS CARRY THE STATE (Hanz, 2026-12-10). Each connect button is green when its sign-in is
 * connected, red when the connection dropped (the sign-in expired, or Raken has the Public API off)
 * and white when it was never connected; Disconnect Raken stays white. There is no status line
 * while all is well: what it said (who is signed in, the view-only warning, the fallback, the day's
 * Raken calls) is each button's tooltip, and its spoken name says the state, so the colour is never
 * the only sign. The line shows only a message that needs the admin: a sign-in cancelled or refused,
 * the status not read, the server not reached, a Disconnect refused.
 *
 * Styling is classes only: .btn, .raken-on / .raken-off on the buttons, and .raken-connect /
 * .raken-status / .raken-warn|muted, from the page's own stylesheet on its colour tokens. Never an
 * inline style attribute (the nginx CSP).
 * Every value from the server is shown with textContent.
 */
(function (root) {
  "use strict";

  const ADMIN_ROLES = ["admin", "super_admin"];
  const PUBLIC_API_AUTHORIZE = "https://app.rakenapp.com/oauth/authorize";   // raken.AUTHORIZE_URL
  const PUBLIC_API_CONNECT = { route: "/api/raken/connect", exact: PUBLIC_API_AUTHORIZE };
  const MCP_CONNECT = { route: "/api/raken/connect?via=mcp", exact: null };
  const MCP_BUTTON = "Connect the MCP fallback";
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const VIEW_ONLY_ROLE = "ROLE_USER";
  const CAN_CHANGE_DATA = "This Raken account can change data in Raken. " +
    "For safety, connect with a view-only Raken user.";
  const CONFIRM_DISCONNECT = "Disconnect Raken? This ends the tool's Raken sign-in at Raken too. " +
    "The tool cannot read Raken's Public API again until an admin connects it.";

  function isAdmin(user) {
    return !!user && ADMIN_ROLES.indexOf(String(user.role || "")) !== -1;
  }

  /** {code, state, error} when the address carries a sign-in coming back from Raken, else null. */
  function callbackFrom(search) {
    let q;
    try { q = new URLSearchParams(String(search || "")); } catch (e) { return null; }
    const code = q.get("raken_code") || "";
    const state = q.get("raken_state") || "";
    const error = q.get("raken_error") || "";
    if (!code && !state && !error) return null;
    return { code: code, state: state, error: error };
  }

  /** The address without the raken_* parameters, so a reload never sends the code again. */
  function addressWithoutCallback(pathname, search, hash) {
    let q;
    try { q = new URLSearchParams(String(search || "")); } catch (e) { q = new URLSearchParams(); }
    ["raken_code", "raken_state", "raken_error"].forEach((k) => q.delete(k));
    const rest = q.toString();
    return String(pathname || "/") + (rest ? "?" + rest : "") + String(hash || "");
  }

  /** Follow only Raken's own pages: https on rakenapp.com or a subdomain of it, no credentials.
   *  With `exact`, only that one page (the Public API's Allow page is fixed; the MCP's comes from
   *  Raken's published metadata, so its button takes any page on rakenapp.com). */
  function isRakenAllowPage(url, exact) {
    let u;
    try { u = new URL(String(url || "")); } catch (e) { return false; }
    const host = u.hostname.toLowerCase();
    if (exact) return u.protocol === "https:" && !u.username && !u.password &&
      u.origin + u.pathname === exact;
    return u.protocol === "https:" && !u.username && !u.password &&
      (host === "rakenapp.com" || host.slice(-".rakenapp.com".length) === ".rakenapp.com");
  }

  /** The wall-clock parts of a server stamp already in Central ("2026-12-03T05:02:00-06:00"),
   *  or null. Read off the text, so the viewer's own time zone never shifts it. */
  function stampParts(s) {
    const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(typeof s === "string" ? s : "");
    if (!m || +m[2] < 1 || +m[2] > 12) return null;
    return { y: +m[1], mon: MONTHS[+m[2] - 1], d: +m[3], h: +m[4], min: m[5] };
  }

  /** "Dec 3, 2026", or "". */
  function dayText(s) {
    const p = stampParts(s);
    return p ? p.mon + " " + p.d + ", " + p.y : "";
  }

  /** "Dec 3, 5:02 AM", or "". */
  function timeText(s) {
    const p = stampParts(s);
    if (!p) return "";
    const h12 = p.h % 12 === 0 ? 12 : p.h % 12;
    return p.mon + " " + p.d + ", " + h12 + ":" + p.min + " " + (p.h < 12 ? "AM" : "PM");
  }

  /** The MCP sign-in's line (#876), or null when the MCP is neither signed in nor expired. */
  function mcpLine(body) {
    const mcp = body && body.mcp && typeof body.mcp === "object" ? body.mcp : null;
    if (!mcp) return null;
    if (mcp.state === "expired") {
      return { text: "The sign-in to Raken's MCP has expired. Press " + mcpButtonName(body) +
        " to sign in again.", tone: "warn" };
    }
    if (mcp.state !== "connected") return null;
    // Which Raken account (get_user_info, asked once at sign-in), then which admin connected it.
    const who = typeof mcp.signed_in_as === "string" && mcp.signed_in_as ? mcp.signed_in_as : "";
    let text = "Signed in to Raken" + (who ? " as " + who : "") + ". Connected through Raken's MCP";
    if (typeof mcp.connected_by === "string" && mcp.connected_by) text += " by " + mcp.connected_by;
    const on = dayText(mcp.connected_at);
    text += (on ? " on " + on : "") + ".";
    const last = body.last_read && typeof body.last_read === "object" ? body.last_read : null;
    const at = last ? timeText(last.as_of) : "";
    if (at) {
      text += " Last read Raken " + at + " (Central), through its " +
        (last.source === "mcp" ? "MCP" : "Public API") + ".";
    } else {
      text += " Raken has not been read yet.";
    }
    return { text: text, tone: "ok" };
  }

  /** True when the server has the MCP set up. */
  function mcpConfigured(body) {
    return !!body && !!body.mcp && typeof body.mcp === "object" && body.mcp.configured === true;
  }

  /** What "Connect Raken" signs in to: the Public API, unless the server has no Public API client
   *  and does have the MCP (then the MCP is the only way to read Raken). Before the status answers,
   *  the Public API. */
  function mainConnect(body) {
    return body && body.configured === false && mcpConfigured(body) ? MCP_CONNECT : PUBLIC_API_CONNECT;
  }

  /** True when the page shows "Connect the MCP fallback": the server has both, so "Connect Raken"
   *  is the Public API's and the MCP needs its own button. */
  function offersMcpFallback(body) {
    return !!body && body.configured === true && mcpConfigured(body);
  }

  /** The button that signs in to the MCP: the fallback's own, or Connect Raken on a server with
   *  no Public API client. */
  function mcpButtonName(body) {
    return offersMcpFallback(body) ? MCP_BUTTON : "Connect Raken";
  }

  /** " The MCP fallback is signed in." (or has expired, or is not), or "" with no MCP set up. */
  function fallbackNote(body) {
    if (!mcpConfigured(body)) return "";
    if (body.mcp.state === "connected") return " The MCP fallback is signed in.";
    if (body.mcp.state === "expired") return " The MCP fallback's sign-in has expired.";
    return " The MCP fallback is not signed in.";
  }

  /** True while the server holds a Public API sign-in, so there is one to disconnect. */
  function holdsPublicSignIn(body) {
    return !!body && body.configured === true &&
      ["connected", "not_provisioned", "expired"].indexOf(body.state) !== -1;
  }

  /** The Public API's line when its status check answered: which Raken account, and a warning
   *  unless that account is view-only. */
  function publicLine(body) {
    const who = typeof body.signed_in_as === "string" && body.signed_in_as ? body.signed_in_as : "";
    const text = who ? "Connected as " + who + "." : "Connected to Raken.";
    const note = fallbackNote(body);
    if (body.role !== VIEW_ONLY_ROLE) return { text: text + " " + CAN_CHANGE_DATA + note, tone: "warn" };
    return { text: text + note, tone: "ok" };
  }

  /** {text, tone} for a status response: tone is "ok", "warn" or "muted". */
  function statusLine(body) {
    if (!body || typeof body !== "object") return { text: "Raken status is unavailable.", tone: "warn" };
    // The Public API is read first, so its own state leads; the MCP fallback's follows it.
    const msg = typeof body.message === "string" ? body.message : "";
    if (body.state === "connected" && !body.error) return publicLine(body);
    if (body.state === "connected") {
      return { text: "Raken is connected. " + String(body.error) + fallbackNote(body), tone: "warn" };
    }
    if (body.state === "expired") return { text: msg + fallbackNote(body), tone: "warn" };
    // Not signed in to the Public API (or Raken has it off): the MCP is what is read, if anything.
    const viaMcp = mcpLine(body);
    if (viaMcp) return viaMcp;
    // Signed in, but Raken has not turned its Public API on for the account. Only Raken can fix
    // that, so the line says so and never suggests connecting again. The fallback is the whole of
    // raken.NOT_PROVISIONED_MESSAGE, so the page reads the same if the server sends no message.
    if (body.state === "not_provisioned") return notProvisionedLine(body, msg);
    return { text: msg || "Raken is not connected.", tone: "muted" };
  }

  function notProvisionedLine(body, msg) {
    const line = msg || "Raken has not turned on its Public API for Treadwell's account yet. " +
      "Raken has to enable it; nothing needs to change here.";
    // With the MCP set up on the server, its fallback reads Raken another way.
    return { text: mcpConfigured(body) ? line + " Press " + mcpButtonName(body) +
               " to read Raken through its MCP instead." : line,
             tone: "warn" };
  }

  /** Connect Raken's tooltip: the Public API's own state, never the MCP's line (that is the
   *  fallback button's), with the day's calls; the MCP's line on a server with only the MCP. */
  function mainTip(body) {
    if (!body || typeof body !== "object") return "";
    if (mainConnect(body) === MCP_CONNECT) return withCalls({ text: mcpTip(body) }, body).text;
    const msg = typeof body.message === "string" ? body.message : "";
    let s;
    if (body.state === "connected" || body.state === "expired") s = statusLine(body);
    else if (body.state === "not_provisioned") s = notProvisionedLine(body, msg);
    else s = { text: msg || "Raken is not connected." };
    return withCalls(s, body).text;
  }

  /** "on" (connected), "off" (the connection dropped) or "" (never connected) for a sign-in state. */
  function lookOf(state) {
    if (state === "connected") return "on";
    return state === "expired" || state === "not_provisioned" ? "off" : "";
  }

  /** Connect Raken's colour: the MCP's state where it signs in to the MCP, else the Public API's. */
  function mainLook(body) {
    if (!body || typeof body !== "object") return "";
    if (mainConnect(body) === MCP_CONNECT) return lookOf(body.mcp.state);
    return body.configured === true ? lookOf(body.state) : "";
  }

  /** The MCP fallback button's colour. */
  function mcpLook(body) {
    return mcpConfigured(body) ? lookOf(body.mcp.state) : "";
  }

  /** The MCP fallback button's tooltip. */
  function mcpTip(body) {
    const s = mcpLine(body);
    return s ? s.text : "The MCP fallback is not signed in.";
  }

  const SPOKEN = { on: "connected", off: "connection lost", "": "not connected" };   // null: not known yet
  /** What a connected (green) button reads instead of its action (Hanz, 2026-12-11). The check
   *  before it is drawn by the page's stylesheet on .btn.raken-on (icons.js's "check" path), never
   *  typed: this file sets labels with textContent only. */
  const CONNECTED_NAME = { "Connect Raken": "Raken Connected", "Connect the MCP fallback": "MCP fallback connected" };

  /** The status line with "Raken calls today: N of B" after it (#928), when the server sent both
   *  numbers; the line as it was otherwise. */
  function withCalls(s, body) {
    const n = body && body.calls_today;
    const b = body && body.call_budget;
    if (!Number.isInteger(n) || !Number.isInteger(b)) return s;
    return { text: String(s.text || "").replace(/[.\s]+$/, "") + ". Raken calls today: " + n + " of " + b,
             tone: s.tone };
  }

  // ── the page ────────────────────────────────────────────────────────
  /** Run once the page's sign-in is known. `env` carries the browser pieces, so tests can run it. */
  async function boot(env) {
    const auth = env.auth;
    try { if (auth && auth.ready) await auth.ready; } catch (e) { return null; }
    if (!isAdmin(auth && auth.user ? auth.user() : null)) return null;

    const doc = env.document;
    const box = doc.createElement("span");
    box.className = "raken-connect";
    const line = doc.createElement("span");
    line.className = "raken-status raken-muted";
    line.hidden = true;   // shown only for a message that needs the admin
    const btn = doc.createElement("button");
    btn.type = "button";
    btn.className = "btn";
    btn.textContent = "Connect Raken";
    box.appendChild(line);
    box.appendChild(btn);
    let host = doc.querySelector(".top");
    if (!host) {
      host = doc.createElement("div");
      host.className = "raken-connect-row";
      doc.body.insertBefore(host, doc.body.firstChild);
    }
    host.appendChild(box);

    const headers = (extra) => Object.assign({}, extra || {}, env.authHeaders());
    const say = (s) => {
      line.hidden = !s;
      line.textContent = s ? s.text : "";
      line.className = "raken-status raken-" + (s && s.tone === "warn" ? "warn" : "muted");
    };
    /** A connect button's colour, label, tooltip and spoken name. `action` is what it reads when
     *  it is not connected; connected, it reads "Raken Connected" and the like, after a check. */
    const paint = (button, look, tip, action) => {
      button.className = "btn" + (look ? " raken-" + look : "");
      button.title = tip || "";
      const on = look === "on" && CONNECTED_NAME[action];
      button.textContent = on || action;
      button.setAttribute("aria-label", on || (action + (look === null ? "" : ", " + SPOKEN[look])));
    };
    paint(btn, null, "", "Connect Raken");   // white, claiming no state until the status answers

    let mcpBtn = null;
    let disconnectBtn = null;
    let last = null;   // the last status that answered: it decides what "Connect Raken" signs in to

    async function refresh() {
      try {
        const r = await env.fetch(env.base() + "/api/raken/status", { headers: headers() });
        const body = await r.json().catch(() => null);
        say(r.ok ? null
          : { text: (body && typeof body.detail === "string" && body.detail) || "Raken status is unavailable.",
              tone: "warn" });
        // A status that cannot be read leaves every button as it was: the state is only unknown.
        if (!r.ok) return;
        last = body;
        paint(btn, mainLook(body), mainTip(body), "Connect Raken");
        if (offersMcpFallback(body) && !mcpBtn) {
          mcpBtn = doc.createElement("button");
          mcpBtn.type = "button";
          mcpBtn.className = "btn";
          mcpBtn.textContent = MCP_BUTTON;
          wire(mcpBtn, () => MCP_CONNECT);
          box.insertBefore(mcpBtn, disconnectBtn);   // before Disconnect Raken, when it is there
        } else if (!offersMcpFallback(body) && mcpBtn) {
          box.removeChild(mcpBtn);
          mcpBtn = null;
        }
        if (mcpBtn) paint(mcpBtn, mcpLook(body), mcpTip(body), MCP_BUTTON);
        if (holdsPublicSignIn(body) && !disconnectBtn) {
          disconnectBtn = doc.createElement("button");
          disconnectBtn.type = "button";
          disconnectBtn.className = "btn";
          disconnectBtn.textContent = "Disconnect Raken";
          disconnectBtn.addEventListener("click", disconnect);
          box.appendChild(disconnectBtn);
        } else if (!holdsPublicSignIn(body) && disconnectBtn) {
          box.removeChild(disconnectBtn);
          disconnectBtn = null;
        }
      } catch (e) {
        say({ text: "Couldn't reach the server.", tone: "warn" });
      }
    }

    /** Disconnect Raken, once the admin confirms: the server ends the sign-in at Raken, then
     *  forgets it. A refusal (Raken could not be reached) keeps the button for another try. */
    async function disconnect() {
      const button = disconnectBtn;
      if (!button || !env.confirm || !env.confirm(CONFIRM_DISCONNECT)) return;
      button.disabled = true;
      try {
        const r = await env.fetch(env.base() + "/api/raken/disconnect", { method: "POST", headers: headers() });
        if (r.ok) {
          await refresh();
        } else {
          const body = await r.json().catch(() => null);
          say({ text: (body && typeof body.detail === "string" && body.detail) || "Couldn't disconnect Raken.",
                tone: "warn" });
        }
      } catch (e) {
        say({ text: "Couldn't reach the server.", tone: "warn" });
      }
      button.disabled = false;
    }

    /** A button that asks the route `pick()` gives for Raken's Allow page and goes there (only its
     *  `exact` page, when it names one). Picked at the click, from the status then known. */
    function wire(button, pick) {
      button.addEventListener("click", async () => {
        button.disabled = true;
        const to = pick();
        try {
          const r = await env.fetch(env.base() + to.route, { headers: headers() });
          const body = await r.json().catch(() => null);
          if (r.ok && body && isRakenAllowPage(body.url, to.exact)) { env.go(body.url); return; }
          say({ text: (body && typeof body.detail === "string" && body.detail) || "Couldn't start the Raken sign-in.",
                tone: "warn" });
        } catch (e) {
          say({ text: "Couldn't reach the server.", tone: "warn" });
        }
        button.disabled = false;
      });
    }
    wire(btn, () => mainConnect(last));

    const back = callbackFrom(env.location.search);
    if (back) {
      // Out of the address first, so neither a reload nor the history replays the code.
      try {
        env.history.replaceState(null, "", addressWithoutCallback(env.location.pathname,
          env.location.search, env.location.hash));
      } catch (e) { /* an old browser keeps the address; the code is single-use anyway */ }
      // A cancelled or refused sign-in still asks the status, so the buttons know what they sign
      // in to; the reason is shown after it.
      if (back.error || !back.code) {
        await refresh();
        say({ text: "The Raken sign-in was cancelled. Nothing was changed.", tone: "warn" });
        return box;
      }
      say({ text: "Finishing the Raken sign-in…", tone: "muted" });
      try {
        const r = await env.fetch(env.base() + "/api/raken/callback", {
          method: "POST",
          headers: headers({ "Content-Type": "application/json" }),
          body: JSON.stringify({ code: back.code, state: back.state }),
        });
        if (!r.ok) {
          const body = await r.json().catch(() => null);
          await refresh();
          say({ text: (body && typeof body.detail === "string" && body.detail) || "The Raken sign-in failed.",
                tone: "warn" });
          return box;
        }
      } catch (e) {
        await refresh();
        say({ text: "Couldn't reach the server.", tone: "warn" });
        return box;
      }
    }
    await refresh();
    return box;
  }

  const api = { isAdmin, callbackFrom, addressWithoutCallback, isRakenAllowPage, statusLine,
                offersMcpFallback, boot };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; return; }   // node, for tests
  root.TWRakenConnect = api;
  boot({
    auth: root.TWAuth,
    document: root.document,
    location: root.location,
    history: root.history,
    fetch: (url, opts) => root.fetch(url, opts),
    base: () => (root.TW && root.TW.resolveApiBase ? root.TW.resolveApiBase() : ""),
    authHeaders: () => (root.TW && root.TW.authHeaders ? root.TW.authHeaders() : {}),
    go: (url) => root.location.assign(url),
    confirm: (message) => root.confirm(message),
  });
})(typeof window !== "undefined" ? window : globalThis);
