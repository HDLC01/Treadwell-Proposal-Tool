/**
 * Treadwell auth — Supabase Google sign-in, restricted to @wetreadwell.com.
 *
 * Load order on every page:  supabase-js (CDN)  →  auth.js  →  shared.js
 *
 *  - Inits the Supabase client from /api/public-config (publishable anon key).
 *  - Caches the access token on `window.__TW_TOKEN` so shared.js's API calls
 *    (and the autofill fetch) send `Authorization: Bearer …`.
 *  - Gates app pages: no session → redirect to /login.html (remembering the page asked
 *    for, so sign-in returns there); wrong domain → sign out + bounce with a message.
 *  - Renders a bottom-left "logged in as" indicator (+ an Admin link by role),
 *    and the left sidebar nav.
 */
(function () {
  const LOGIN_PAGE = "/login.html";
  // Where signing in lands you. Hanz, 2026-08-12: "tHE DEFAULT page when I go in to
  // propsals.wetreadwel should be the Active projects CRM not he databgase."
  //
  // It was /projects.html, which made sense while the Database was the only place to mint a
  // draft. That stopped being true when this board grew a + New button, and the page the weekly
  // sales meeting runs on should be the one that opens. Same reasoning as moving it to the top of
  // the sidebar, and the bare-domain redirect in main.py:_root moved with it — a landing page
  // decided in two places is a landing page that disagrees with itself.
  const HOME_PAGE = "/portal.html";
  const path = location.pathname.toLowerCase();
  const onLogin = path === "/login.html" || path.endsWith("/login.html");

  let sb = null;
  let currentUser = null;          // { email, name, role, status }

  // ── Which tabs a role may NOT reach ──
  // Hanz, 2026-08-19, on the Admin page's role matrix: "I cant toggle these on and off?" He chose
  // real blocking, so the server refuses a denied tab's own API routes as well; this is the same
  // policy on the menu side, and it arrives on /api/me (which init() already awaits before drawing
  // the sidebar, so it costs no round trip and cannot disagree with the gate).
  //
  // NAV_DENY holds the FULL per-role map when the page knows it — the Admin page fetches it so the
  // matrix can show every role's switches — and only the signed-in user's row otherwise. One object,
  // so renderSidebar and navMatrix read the same thing rather than two.
  //
  // Empty means nothing is denied, which is exactly today's behaviour: absent policy file, a role
  // the file never mentions, or a failed /api/me all land here.
  let NAV_DENY = {};
  // { page path: the denied tab href that owns it }, for the page this browser is ON. The server
  // expands it because ONE tab owns TWO pages (the Polish beta's step 2 is opened from two places
  // that are not its sidebar row), and a second copy of that mapping here is the copy that rots.
  let DENIED_PAGES = {};
  // Rows a switched-off feature takes out of this person's menu (/api/me's nav_off): the BD CRM row
  // while BD_ENABLED is off (#806). Not a denial, so it never reaches the Admin page's matrix and
  // never paints a refusal card; renderSidebar adds it to the live menu's leave-out list only.
  let NAV_OFF = [];

  function denyFor(role) {
    const list = NAV_DENY && NAV_DENY[role];
    return Array.isArray(list) ? list : [];
  }

  window.TWAuth = {
    ready: null,
    // Settles EARLIER than `ready` -- the moment the bearer token exists. Built below.
    tokenReady: null,
    client: () => sb,
    user: () => currentUser,
    token: () => window.__TW_TOKEN || null,
    signInWithGoogle,
    signOut,
    // ── The sidebar, read back ──
    // The Admin page shows which tabs each role gets. These three read the REAL menu rather
    // than a second list of it: sidebarMarkup(role) is the markup renderSidebar would put on
    // the page for that role, navSpec parses it into rows, navMatrix diffs the roles.
    // Accessors, not values, because the const they read is declared further down the file.
    //
    // Each takes an optional deny argument so the Admin page can render the matrix for a policy it
    // has fetched — or for one the user is part-way through editing — without saving anything.
    roles: () => ROLES.slice(),
    sidebarMarkup: (role, deny) => renderSidebar(role || ROLES[0], deny),
    navSpec: (role, deny) => parseNav(renderSidebar(role || ROLES[0], deny)),
    navMatrix,
    // The signed-in user's own denied tabs, and the whole map when this page has it.
    deniedPaths: () => denyFor((currentUser || {}).role || "user").slice(),
    navDeny: () => NAV_DENY,
    setNavDeny: (map) => { NAV_DENY = map && typeof map === "object" ? map : {}; },
    // BD's /api/bd/me as { status, body }, asked once per page and shared: the sidebar's BD group
    // reads it for its sections, and a BD page can read the same answer rather than ask again.
    bdMe: () => bdMe(),
    // A failed BD answer in words, { message, code }: the one reader the sidebar's BD group, the BD
    // home page and BD's API helper (bd-api.js) all use, so the same answer reads the same everywhere.
    bdFailure: (status, body) => bdFailure(status, body),
  };

  function apiBase() { return window.TW_API_BASE || ""; }

  // ── The token, without waiting for the profile ──
  //
  // `ready` means two things at once: a token exists AND /api/me has come back AND this page
  // was not refused. That is the right gate for anything that paints, saves, or reads
  // TWAuth.user() -- and showRefusal leaving it permanently unsettled is the whole mechanism
  // that stops a denied member's page module (see showRefusal).
  //
  // But /api/me is a round trip made AFTER the token it authenticates with was already in
  // hand. A page that only wants to START FETCHING therefore sits through a whole extra
  // round trip -- ~250ms from Manila, on every estimate-review, info-sheet and library open --
  // waiting for a profile it is not going to read. `tokenReady` is that earlier moment and
  // nothing else: it says a token EXISTS.
  //
  // THIS DOES NOT REOPEN THE /api/default-notes 401 RACE (#124). That bug was a fetch firing
  // with NO TOKEN AT ALL, which silently dropped a new project's boilerplate notes; the fix
  // was to wait for one. `tokenReady` is precisely the promise that says one is there, so a
  // caller gated on it cannot 401 for want of a token. What a caller MUST still do is keep
  // its DOM and state work behind `ready`, or a refused page would paint over the refusal
  // card that showRefusal just put up.
  //
  // Deliberately NEVER SETTLES on the paths where there is no token to have: no session
  // (we are redirecting to /login.html), a non-@wetreadwell.com account, or a missing
  // Supabase config. A token-gated fetch should not fire when there is no token, and every
  // one of those paths is either navigating away or already showing a fatal.
  let _tokenIsReady = function () {};
  window.TWAuth.tokenReady = new Promise(function (resolve) { _tokenIsReady = resolve; });

  async function init() {
    let cfg = {};
    try { cfg = await (await fetch(apiBase() + "/api/public-config")).json(); } catch {}
    if (!cfg.supabase_url || !cfg.supabase_anon_key || !window.supabase) {
      if (!onLogin) showFatal("Sign-in isn't configured yet. (Supabase keys missing on the server.)");
      else showLoginError("Sign-in isn't configured yet — check back shortly.");
      return;
    }
    const domain = cfg.allowed_domain || "wetreadwell.com";
    sb = window.supabase.createClient(cfg.supabase_url, cfg.supabase_anon_key, {
      auth: { persistSession: true, autoRefreshToken: true, detectSessionInUrl: true },
    });
    sb.auth.onAuthStateChange((_evt, session) => {
      window.__TW_TOKEN = session && session.access_token ? session.access_token : null;
    });
    const { data: { session } } = await sb.auth.getSession();
    window.__TW_TOKEN = session && session.access_token ? session.access_token : null;

    if (onLogin) return wireLoginPage(session, domain);

    // ── Gate every app page ──
    if (!session) { rememberReturn(); location.replace(LOGIN_PAGE); return; }
    const email = (session.user && session.user.email || "").toLowerCase();
    if (!email.endsWith("@" + domain)) {
      try { await sb.auth.signOut(); } catch {}
      location.replace(LOGIN_PAGE + "?denied=1");
      return;
    }
    // Back to the page asked for before sign-in. Google lands everybody on the home page (the
    // address given to Supabase never changes), so the home page is where the return is taken.
    // Taken nowhere else, so a value left in a tab never pulls an open page somewhere else.
    if (path === HOME_PAGE) {
      const back = takeReturn();
      if (back && back !== location.pathname + (location.search || "")) {
        location.replace(back);
        return;
      }
    }
    // The token is in hand and this is a Treadwell account. Anything that needs only the
    // token may go NOW, in parallel with the /api/me below rather than behind it.
    _tokenIsReady(window.__TW_TOKEN);
    // Identify the user (role/name) + ensure the profile row exists.
    try {
      const me = await (await fetch(apiBase() + "/api/me",
        { headers: { Authorization: "Bearer " + window.__TW_TOKEN } })).json();
      currentUser = (me && me.ok) ? me
        : { email, role: "user", name: (session.user.user_metadata || {}).full_name };
      // Fail OPEN if the response says nothing about permissions: a /api/me from a container that
      // predates this feature, or one whose policy read failed, must leave every tab where it was.
      NAV_DENY = {};
      NAV_DENY[currentUser.role || "user"] = (me && me.nav_denied) || [];
      DENIED_PAGES = (me && me.nav_denied_pages) || {};
      NAV_OFF = (me && Array.isArray(me.nav_off)) ? me.nav_off : [];
    } catch {
      currentUser = { email, role: "user", name: (session.user.user_metadata || {}).full_name };
    }
    // Refuse the page BEFORE the sidebar goes up, so a denied member never sees the tab they are
    // standing on highlighted in a menu that is about to lose it.
    const owner = DENIED_PAGES[path] || DENIED_PAGES[location.pathname];
    if (owner) return showRefusal(owner);
    renderSidebar();
  }

  // ── Login page ──
  function wireLoginPage(session, domain) {
    const email = (session && session.user && session.user.email || "").toLowerCase();
    if (session && email.endsWith("@" + domain)) { location.replace(takeReturn() || HOME_PAGE); return; }
    const btn = document.getElementById("google-signin");
    if (btn) btn.addEventListener("click", function () {
      btn.disabled = true; signInWithGoogle();
    });
    if (new URLSearchParams(location.search).get("denied")) {
      showLoginError("That isn't a @" + domain + " account. Please use your Treadwell Google account.");
    }
  }

  async function signInWithGoogle() {
    if (!sb) return;
    await sb.auth.signInWithOAuth({
      provider: "google",
      options: {
        redirectTo: location.origin + HOME_PAGE,
        queryParams: { hd: "wetreadwell.com", prompt: "select_account" },
      },
    });
  }

  async function signOut() {
    try { await (sb && sb.auth.signOut()); } catch {}
    window.__TW_TOKEN = null;
    location.replace(LOGIN_PAGE);
  }

  // ── Sign-in returns you to the page you asked for (#806) ──
  // When this file sends a signed-out person to sign in, the page they asked for waits in THIS
  // browser tab (sessionStorage, so it never follows them to another tab or another day) and they
  // are sent back to it after sign-in. The address given to Supabase does not change, so no Supabase
  // setting moves: Google lands them on the home page, and init() sends them on from there. The
  // sign-in page does the same for somebody who reaches it already signed in.
  //
  // A return is followed ONLY when it is a same-origin relative path: one leading slash and not two,
  // no backslash anywhere after it (a browser reads "/\host" as "//host"), no scheme, no space or
  // control character (the URL parser strips a tab or a newline, which turns "/<tab>/host" back
  // into "//host"), resolving to this origin, and not the sign-in page (a loop). Anything else is
  // dropped and the home page stands.
  const RETURN_KEY = "tw_return_to";

  function safeReturnPath(raw) {
    const s = String(raw == null ? "" : raw);
    if (!/^\/(?![\/\\])/.test(s) || s.indexOf("\\") !== -1) return "";
    if (/[\u0000- \u007f]/.test(s)) return "";
    let u;
    try { u = new URL(s, location.origin); } catch { return ""; }
    if (u.origin !== location.origin) return "";
    if (u.pathname.toLowerCase() === LOGIN_PAGE) return "";
    return s;
  }

  // The page being refused, path and query (never the hash, which can carry a token), or nothing.
  function rememberReturn() {
    const asked = safeReturnPath(location.pathname + (location.search || ""));
    try {
      if (asked) sessionStorage.setItem(RETURN_KEY, asked);
      else sessionStorage.removeItem(RETURN_KEY);
    } catch { /* storage blocked: sign-in still works and lands on the home page */ }
  }

  // Used once: read and cleared together, so a stale value never redirects a later visit.
  function takeReturn() {
    let raw = null;
    try { raw = sessionStorage.getItem(RETURN_KEY); sessionStorage.removeItem(RETURN_KEY); } catch {}
    return safeReturnPath(raw);
  }

  // ── UI: bottom-left "logged in as" + nav ──
  // Names, initials and avatar colours all come from crm-core (window.TWCrm), the one
  // place that decides them, so the signed-in user looks the same here as they do on a
  // CRM card, a Projects row or an Analytics chip.
  //
  // The local fallbacks exist because the sidebar renders on login.html too, which loads
  // no page modules. They are never the path on a real app page. The OLD local initials()
  // had a paren bug — `(a[0] || "" + b[0])` short-circuits — so it returned ONE letter
  // for every two-word name; crm-core's version is correct.
  function initials(name, email) {
    const who = name || email || "";
    if (window.TWCrm) return window.TWCrm.initialsOf(who);
    const parts = String(who).trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return "?";
    return (parts[0][0] + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase();
  }
  function avatarColor(name, email) {
    const who = name || email || "";
    return window.TWCrm ? window.TWCrm.colorOf(who) : "#4B5563";
  }

  // Left sidebar matching the main Treadwell app (light, 240px, red accent),
  // collapsing to an off-canvas drawer under 768px.
  // The hrefs the render CURRENTLY IN PROGRESS must leave out. A module-level variable rather than a
  // fourth navItem() parameter because three test files and the nav-visibility harness read the
  // sidebar's navItem(...) calls as SOURCE TEXT — the harness's probe run splices new ones in by
  // string match — so the shape of those calls has to stay exactly as it is.
  //
  // Set by renderSidebar and cleared the moment the markup is built. The whole innerHTML assignment
  // is synchronous and navMatrix walks the roles one at a time, so there is no window in which two
  // renders overlap.
  let RENDER_DENY = [];

  /** js/icons.js's table, which every page loads immediately before this file.
   *
   *  Behind one function, and guarded, for two reasons. A missing icons.js should cost the rail
   *  its pictures, not the rail — the sidebar is how you get anywhere, and a TypeError here would
   *  take every page's navigation down at once. And the nav harness in
   *  backend/tests/js/nav-visibility-harness.js runs THIS FILE in a bare VM; it loads icons.js
   *  into that context so the rendered markup is the real one, and this guard is what makes the
   *  failure mode legible if some future harness forgets to. */
  function icon(name, size) {
    return typeof window.TWIcon === "function" ? window.TWIcon(name, size) : "";
  }

  /** One sidebar row.
   *
   *  `glyph` IS STILL THE SECOND ARGUMENT AND IS STILL A SHORT STRING — it is an js/icons.js name
   *  ("board", "trash") rather than the typed character it was until 2026-09-15. Keeping it a
   *  short name rather than inlining the SVG at the call site is what lets the three things that
   *  read it keep reading it: parseNav below, the Admin page's role matrix (which draws the same
   *  icon beside the label), and test_sidebar_labels.py's "no two rows share a glyph", which is
   *  as true of two rows sharing `trash` as of two rows sharing 🗑.
   *
   *  The DRAWN glyph lives in the span; the NAME lives in data-ico, because the span now holds an
   *  <svg> and a parser that read the span's text would read the markup instead. */
  function navItem(href, glyph, label, tag) {
    // A denied tab leaves the menu entirely. Returning "" rather than hiding it with CSS is the
    // point of Hanz choosing real blocking: the server refuses this tab's own routes too, so a
    // present-but-hidden link would be a link to a page that says no.
    if (RENDER_DENY.indexOf(href) !== -1) return "";
    // THE WHOLE PATH, NOT ITS END (#804). Every page used to sit at the root, so "ends with the href"
    // and "is the href" were the same test. The BD CRM lives under /bd/ with its own admin.html and
    // analytics.html, and an ends-with match lit the tool's Admin and Analytics rows there.
    const active = location.pathname.toLowerCase() === href.toLowerCase() || alsoActive(href);
    // `tag` marks a page as not-yet-finished. Optional so the other twelve callers are
    // untouched, and rendered as a chip rather than folded into the label so it reads as a
    // status on the page rather than part of its name.
    return '<a class="tw-nav-item' + (active ? " active" : "") + '" href="' + href + '">' +
      '<span class="tw-nav-ico" data-ico="' + glyph + '">' + icon(glyph, 17) + '</span>' +
      '<span class="tw-nav-label">' + label + '</span>' +
      (tag ? '<span class="tw-nav-tag">' + tag + '</span>' : "") + '</a>';
  }

  // A row's OTHER pages, which light it as well as its own href. Estimating Tool v2 opens on its
  // board since 2026-10-15, and its intake and estimate are still the same tab to the person working
  // in them. Keyed on href, like everything else about a row. The map lives INSIDE the function, a
  // hoisted declaration, so no call order can reach it before it exists.
  function alsoActive(href) {
    const ALSO_ACTIVE_ON = { "/v2-board.html": ["/polish-intake.html", "/polish-estimate.html"] };
    // A row that owns a whole folder: the BD CRM row is lit on every page under /bd/ (#806), and,
    // because every other row is matched by its full path (#804), no tool row is lit there.
    const ALSO_ACTIVE_UNDER = { "/bd/": "/bd/" };
    const here = location.pathname.toLowerCase();
    if (ALSO_ACTIVE_UNDER[href] && here.indexOf(ALSO_ACTIVE_UNDER[href]) === 0) return true;
    return (ALSO_ACTIVE_ON[href] || []).some((p) => here === p);
  }

  // ── The BD CRM group (#806; Q5 as changed by Hanz on 2026-11-19) ──
  // There is no BD sub nav under the top bar. The BD CRM row is a collapsible group and BD's sections
  // sit indented under it, INSIDE the sidebar: so they are in the phone drawer, and the sidebar's
  // Hide menu hides them with everything else.
  //
  //  - A chevron button beside the row opens and shuts them (aria-expanded, aria-controls).
  //  - Open on every /bd/ page. Elsewhere it starts shut, and on desktop it reopens the way it was
  //    last left (tw_bd_open, read and written at desktop width only, exactly like tw_nav_open).
  //  - A section shows only when BD's can() map, from /api/bd/me, allows it for the person's BD role,
  //    and only once its page has moved. BD_SECTIONS is that list: an entry is ADDED by the ticket
  //    that moves its page (Contacts, Add contact, Potential BD Contacts, Analytics, Admin), so the
  //    sidebar never links to a page that is not there yet. Its can field names the can() key that must be
  //    true, or lists keys of which any one will do; an empty one means every BD role.
  //  - /api/bd/me is asked only when the group is open, once per page: a shut group costs the tool's
  //    own pages nothing.
  //  - The current section is lit by the page's full path, like every row (#804).
  const BD_SECTIONS = [
    { href: "/bd/", also: ["/bd/index.html"], label: "This Week", can: "week" },
    // #810. Contacts is every BD role's, as BD's rail had it (the assistant's BD home).
    { href: "/bd/contacts.html", label: "Contacts" },
    // #808. One contact's page (/bd/contact.html) has moved too, but it is not a section: it opens
    // from a name, and on it no section is lit.
    { href: "/bd/add.html", label: "Add contact", can: "add_contact" },
    // #809. Potential BD Contacts is every BD role's, as BD's rail had it.
    { href: "/bd/review.html", label: "Potential BD Contacts" },
    { href: "/bd/analytics.html", label: "Analytics", can: "analytics" },
    // Admin is in the admins' sidebar alone, as BD's rail had it (#810). The page itself still opens
    // for the assistant (BD's page gate, admin_area), who reaches her unknown calls from the Attach
    // links on Contacts; the salesperson's workbook import is back on Contacts too.
    { href: "/bd/admin.html", label: "Admin", can: "admin" },
  ];
  let BD_OPEN = false;          // the group's state on this page (the live menu's only)
  let bdMePromise = null;

  function onBdPage() { return location.pathname.toLowerCase().indexOf("/bd/") === 0; }

  function bdStartsOpen() {
    if (onBdPage()) return true;
    let wideNow = false;
    try { wideNow = window.matchMedia("(min-width: 768px)").matches; } catch {}
    if (!wideNow) return false;
    let kept = null;
    try { kept = localStorage.getItem("tw_bd_open"); } catch {}
    return kept === "1";
  }

  function bdMe() {
    if (!bdMePromise) {
      bdMePromise = fetch(apiBase() + "/api/bd/me",
        { headers: { Authorization: "Bearer " + (window.__TW_TOKEN || "") } })
        .then(async function (r) {
          let body = null;
          try { body = await r.json(); } catch {}
          return { status: r.status, body: body };
        })
        .catch(function () { return { status: 0, body: null }; });
    }
    return bdMePromise;
  }

  // A failed BD answer ({ status, body }: status 0 when the server could not be reached) in words:
  // BD's own sentence (message), else the tool's sign-in gate's (its 401 and 403 put the sentence in
  // error and send no message), else a plain one by status. The code is BD's (error, when it is a
  // code, not a sentence), else the status's. Self-contained, so a test can lift it on its own.
  function bdFailure(status, body) {
    const CODE = /^[a-z][a-z_]*$/;
    const STATUS_CODE = { 400: "bad_request", 401: "unauthenticated", 403: "forbidden", 404: "not_found",
      409: "conflict", 413: "too_large", 429: "rate_limited", 500: "error", 503: "unavailable" };
    const d = body && typeof body === "object" ? body : {};
    const err = typeof d.error === "string" ? d.error : "";
    const isCode = !!err && CODE.test(err);
    let message = typeof d.message === "string" && d.message ? d.message : (err && !isCode ? err : "");
    if (!message) {
      if (!status) message = "Can't reach the server. Check your connection and try again.";
      else if (status === 401) message = "Sign in again to continue.";
      else if (status === 403) message = "You don't have a BD role.";
      else if (status >= 500) message = "The BD CRM isn't answering right now. Try again in a minute.";
      else message = "Something went wrong.";
    }
    const code = isCode ? err : (status ? (STATUS_CODE[status] || "error") : "network");
    return { message: message, code: code };
  }

  // The row with its chevron and the (empty) section list. row is navItem()'s output, "" when the row
  // is denied or switched off, and then the whole group goes with it. open is the state to draw: an
  // Admin-page spec render passes false, so the role matrix reads the same row it always reads.
  // Markup only: renderSidebar decides open, and the wiring finds the chevron in what was drawn.
  function bdGroup(row, open) {
    if (!row) return "";
    return '<div class="tw-nav-group" id="tw-bd-group"><div class="tw-nav-grouprow">' + row +
      '<button type="button" class="tw-nav-chev' + (open ? " tw-open" : "") + '" id="tw-bd-chev"' +
      ' aria-expanded="' + (open ? "true" : "false") + '" aria-controls="tw-bd-sections"' +
      ' aria-label="BD CRM sections" title="Show or hide the BD CRM sections">' +
      icon("chev-down", 16) + '</button></div>' +
      '<div class="tw-nav-sub' + (open ? "" : " tw-shut") + '" id="tw-bd-sections" aria-live="polite"' +
      (open ? "" : " hidden") + '></div></div>';
  }

  function bdNote(text) { return '<div class="tw-bd-note">' + esc(text) + '</div>'; }

  // The sections this person's BD role may open, from /api/bd/me's answer; a failed answer is said in
  // bdFailure's words, the same sentence the BD home page shows. Every value is escaped.
  function bdSectionsMarkup(res) {
    const body = (res && res.body) || {};
    if (!res || res.status < 200 || res.status >= 300 || !body.ok) {
      return bdNote(bdFailure(res && res.status, res && res.body).message);
    }
    const can = body.can || {};
    const here = location.pathname.toLowerCase();
    const shown = BD_SECTIONS.filter((s) => {
      const keys = [].concat(s.can || []);
      return !keys.length || keys.some((k) => can[k] === true);
    });
    if (!shown.length) return bdNote("Nothing here for your BD role yet.");
    return shown.map(function (s) {
      const on = here === s.href || (s.also || []).indexOf(here) !== -1;
      return '<a class="tw-bd-sec' + (on ? " active" : "") + '" href="' + esc(s.href) + '"' +
        (on ? ' aria-current="page"' : "") + '>' + esc(s.label) + '</a>';
    }).join("");
  }

  // Puts BD_OPEN on the page: the chevron's state, the list's hidden, and (open) its sections. Until
  // /api/bd/me answers, an open list says it is loading rather than sit empty (the list is a polite
  // live region, so the links, or the reason there are none, are announced when they arrive).
  let bdSettled = false;
  function paintBdGroup() {
    const chev = document.getElementById("tw-bd-chev");
    const list = document.getElementById("tw-bd-sections");
    if (!chev || !list) return;
    chev.setAttribute("aria-expanded", BD_OPEN ? "true" : "false");
    chev.classList.toggle("tw-open", BD_OPEN);
    list.hidden = !BD_OPEN;
    list.classList.toggle("tw-shut", !BD_OPEN);
    if (!BD_OPEN) return;
    if (!bdSettled) list.innerHTML = bdNote("Loading...");
    bdMe().then(function (res) {
      bdSettled = true;
      list.innerHTML = bdSectionsMarkup(res);
      bdRevealLit(list);
    });
  }

  // On a laptop-height window the menu is taller than the window, and BD's sections sit low in it,
  // so the lit one (Add contact, on its own page) can land below the menu's fold, behind the user
  // card. Scroll the menu, and only the menu, just far enough to show the whole row. The page itself
  // never moves, which is why this is not scrollIntoView: on a phone the menu is a drawer off screen.
  function bdRevealLit(list) {
    const lit = list.querySelector(".tw-bd-sec.active");
    if (!lit) return;
    const nav = list.closest(".tw-nav");
    if (!nav) return;
    const r = lit.getBoundingClientRect();
    const n = nav.getBoundingClientRect();
    if (r.bottom > n.bottom) nav.scrollTop += Math.ceil(r.bottom - n.bottom);
    else if (r.top < n.top) nav.scrollTop -= Math.ceil(n.top - r.top);
  }

  // Every role this app has, least privileged first. profiles.py stores exactly one of these
  // three on a profile row and nothing else; main.py's _require_admin accepts the last two.
  // super_admin is bootstrapped from SUPER_ADMIN_EMAIL and cannot be granted from the UI.
  const ROLES = ["user", "admin", "super_admin"];

  // Tabs this policy governs that have NO SIDEBAR ROW — the mirror of nav_access.py's
  // NO_SIDEBAR_TABS, which is asserted equal to this list in backend/tests/test_nav_access.py.
  //
  // WHY THIS LIST EXISTS AT ALL. Everything else about the menu is reflected out of the real
  // navItem() calls, deliberately, so a second copy cannot go stale. These tabs have no navItem()
  // call to reflect: Info Sheet moved into the project drawer on 2026-08-20 and is still a tab the
  // server can refuse per role. Without a row here the Admin page could not draw its switch, so a
  // role could be denied it with nothing on screen to see or undo — the one lockout with no way
  // back in the UI. The section/glyph/label are only what the switch is LABELLED with; what the
  // policy governs is the href, and nav_access.py is the authority on that.
  const NO_SIDEBAR_TABS = [
    { section: "Active", href: "/info-sheet.html", glyph: "clipboard", label: "Info Sheet", tag: "" },
  ];

  // Pull the nav entries back out of rendered sidebar markup: one row per item, in order, tagged
  // with the section heading above it. The Admin page's role matrix reads THIS, so the matrix and
  // the menu cannot disagree — there is one list, and this walks what it produced.
  //
  // Matches navItem()'s and the section headings' output above. If either changes shape this
  // returns fewer rows, which test_role_visibility_matrix.py fails on (it diffs the parse against
  // the markup with its own regex, and against what the Admin page renders).
  //
  // THE GLYPH IS READ OFF data-ico, NOT OFF THE SPAN'S TEXT. The icon span holds an <svg> since
  // 2026-09-15, so `([^<]*)` between the tags would match the empty string before `<svg` and the
  // rest of the pattern would never line up. data-ico carries the icons.js NAME, which is what
  // every consumer of this parse actually wants: a short, stable, comparable token.
  const NAV_ENTRY_RE = new RegExp(
    '<div class="tw-section">([^<]*)<\\/div>' +
    '|<a class="tw-nav-item[^"]*" href="([^"]*)">' +
    '<span class="tw-nav-ico" data-ico="([^"]*)">[\\s\\S]*?<\\/span>' +
    '<span class="tw-nav-label">([^<]*)<\\/span>' +
    '(?:<span class="tw-nav-tag">([^<]*)<\\/span>)?', "g");

  function unesc(s) {
    return String(s == null ? "" : s).replace(/&lt;/g, "<").replace(/&gt;/g, ">")
      .replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, "&");
  }

  function parseNav(markup) {
    const all = String(markup || "");
    const from = all.indexOf('<nav class="tw-nav">');
    const body = from === -1 ? all : all.slice(from, all.indexOf("</nav>", from));
    const out = [];
    let section = "", m;
    NAV_ENTRY_RE.lastIndex = 0;
    while ((m = NAV_ENTRY_RE.exec(body)) !== null) {
      if (m[1] !== undefined) { section = unesc(m[1]); continue; }
      out.push({ section: section, href: m[2], glyph: unesc(m[3]),
                 label: unesc(m[4]), tag: m[5] ? unesc(m[5]) : "" });
    }
    return out;
  }

  // One row per sidebar tab, in sidebar order, with which roles see it — built by rendering the
  // nav once per role and diffing. Nothing here declares who may see what: a new item, or a new
  // role gate on an existing item, shows up with no bookkeeping. That is the point.
  //
  // Rows are created walking the MOST privileged role first, because a gate can only ever add
  // items, so that render is the one that holds every row in true sidebar order.
  // `deny` is an optional { role: [href] } map — the Admin page passes the stored policy, or the one
  // the user is part-way through editing, so the switches and the ticks are the same render. Omitted,
  // it uses whatever this page knows (NAV_DENY), which on an ordinary page is the signed-in user's
  // row and nothing else.
  //
  // The most-privileged-first walk is also what guarantees every row EXISTS: the super admin can
  // never be denied a tab (nav_access.py strips his role on write and on read), so his render always
  // holds the full list. A tab denied to both members and admins still gets a row, with its ticks off
  // — which is what the Admin page needs in order to draw a switch for it.
  function navMatrix(deny) {
    const rows = [], byHref = {};
    ROLES.slice().reverse().forEach(function (role) {
      parseNav(renderSidebar(role, deny ? (deny[role] || []) : denyFor(role))).forEach(function (e) {
        let row = byHref[e.href];
        if (!row) {
          // noSidebar false because this row came OUT of a render of the menu. The rows appended
          // below carry it true, which is how the Admin page can name a governed tab that has no
          // menu entry instead of counting it as one.
          row = byHref[e.href] = { section: e.section, href: e.href, glyph: e.glyph,
                                   label: e.label, tag: e.tag, noSidebar: false, roles: {} };
          ROLES.forEach(function (r) { row.roles[r] = false; });
          rows.push(row);
        }
        row.roles[role] = true;
      });
    });
    if (deny) addNoSidebarRows(rows, deny);
    return { roles: ROLES.slice(), rows: rows };
  }

  // The gated-but-undrawn tabs, added to a matrix that is REPORTING ON A POLICY.
  //
  // The deny argument is the seam, and it is not incidental: handed a deny map, the caller is asking
  // "what can this policy reach" — the Admin page's switches, and labelOf() naming a tab somebody
  // was just refused — and the answer has to include a tab whose switch is real even though its row
  // is gone. Asked with NO argument, the caller is asking about the MENU (navSpec, and the harness
  // in backend/tests/js/nav-visibility-harness.js that proves the matrix IS the sidebar), and the
  // answer stays exactly the sidebar, tab for tab.
  //
  // Roles are read straight off the deny map rather than from a render, because there is no render
  // to read: no navItem() call means nothing to leave out. A tab absent from a role's deny list is
  // one that role still gets, which is the same default-allow rule the rest of this policy has.
  //
  // That default-allow is only as good as the map it reads, so each of these rows is stamped
  // noSidebar:true. Handed an EMPTY map (a caller that has no policy to show) the ticks below all
  // come out on, and the flag is what lets the Admin page say "not known" for those cells instead
  // of showing an on state it cannot back.
  function addNoSidebarRows(rows, deny) {
    NO_SIDEBAR_TABS.forEach(function (t) {
      // If it ever gets a sidebar row back, that row wins and this one is not drawn twice.
      if (rows.some(function (r) { return r.href === t.href; })) return;
      const row = { section: t.section, href: t.href, glyph: t.glyph, label: t.label,
                    tag: t.tag || "", noSidebar: true, roles: {} };
      ROLES.forEach(function (r) {
        const list = deny[r];
        row.roles[r] = !(Array.isArray(list) && list.indexOf(t.href) !== -1);
      });
      // Placed after the LAST row of its own section, so the Admin page's print-the-heading-once
      // pass does not print that heading a second time further down the table. Appended if no row
      // carries that section at all.
      let at = -1;
      for (let i = 0; i < rows.length; i++) if (rows[i].section === t.section) at = i;
      rows.splice(at === -1 ? rows.length : at + 1, 0, row);
    });
  }

  // renderSidebar() draws the sidebar for the signed-in user. renderSidebar("admin") builds the
  // SAME markup for that role and RETURNS it, touching neither the DOM nor the styles — which is
  // how navSpec/navMatrix above report the menu.
  //
  // WHY REFLECTION AND NOT A DECLARED SPEC. The list is a chain of navItem() calls inside one
  // aside.innerHTML expression, and three test files read it there as source text: the labels, the
  // order, which section each item sits under, that no two share a glyph. Lifting the list out
  // into a data structure moves it out from under those tests; copying it into one leaves two
  // lists, and the copy is what goes stale the first time somebody adds a page. So the matrix is
  // generated by running the real builder, and the role gate it reports is the real
  // isAdmin-ternary below rather than a second opinion about it. (No backticks in this file's
  // comments — the injected stylesheet is one long template literal and one stray backtick took
  // auth.js off the air on staging once. See test_frontend_js_parses.py.)
  function renderSidebar(roleForSpec, denyForSpec) {
    const spec = !!roleForSpec;
    if (!spec) {
      if (document.getElementById("tw-sidebar")) return;
      injectSidebarStyles();
    }
    const u = spec ? { role: roleForSpec } : (currentUser || {});
    // Which tabs this render leaves out. Spec mode may be told explicitly (the Admin page rendering
    // an unsaved policy); otherwise both modes read the same NAV_DENY, so the menu on the page and
    // the matrix on the Admin page cannot report different things about the same role.
    RENDER_DENY = (spec && denyForSpec) ? denyForSpec : denyFor(u.role || "user");
    // The live menu also leaves out what a switched-off feature took away (NAV_OFF); a spec render
    // never does, so the Admin page keeps every switch while, say, BD is off.
    if (!spec) RENDER_DENY = RENDER_DENY.concat(NAV_OFF);
    if (!spec) BD_OPEN = bdStartsOpen();
    const isAdmin = u.role === "admin" || u.role === "super_admin";
    const roleLabel = u.role === "super_admin" ? "SUPER ADMIN" : (u.role === "admin" ? "ADMIN" : "USER");
    const roleClass = u.role === "super_admin" ? "super" : (u.role === "admin" ? "admin" : "user");

    // In spec mode the "element" is a throwaway object: the same assignment builds the same
    // string, and reading it back gives that string verbatim rather than a browser's
    // re-serialisation of a DOM tree. On a real page this is the element it always was.
    const aside = spec ? {} : document.createElement("aside");
    aside.id = "tw-sidebar";
    aside.innerHTML =
      '<div class="tw-brand">' +
      '<img class="tw-bison" src="/img/treadwell-bison.svg" width="54" height="34" alt="Treadwell">' +
      '<div class="tw-brandtext"><div class="tw-brandname">Treadwell</div>' +
      '<div class="tw-brandsub">Proposal Tool</div></div>' +
      '<button class="tw-collapse" id="tw-collapse" title="Hide menu">' + icon("chev-left", 18) + '</button></div>' +
      '<nav class="tw-nav">' +
      // THREE HEADINGS, NOT EIGHT. Hanz, 2026-08-25, after a week of using the tool daily:
      //   "Instead of Separate Headers for the Side bar we have to change that to ACtive, Beta and
      //    Settings and remove the rest."
      //
      // PRESENTATION ONLY, and that is load-bearing. Every href, label, glyph and BETA tag below is the
      // one it already had; nothing was added, dropped or renamed. PERMISSIONS ARE KEYED ON HREF
      // (nav_access.py TABS, whose docstring says keying on the label would break on a rename), never on
      // the label or the heading - so regrouping cannot change who sees what, and no permission rule
      // moves with it.
      //
      // WHAT WAS WRONG WITH EIGHT. Each heading said something true on its own - Sales, Leads & bids,
      // Proposals, Analytics, Database, Library, Records, Settings - and together they said very little:
      // most carried one or two rows, so the labels were a good share of what you scrolled past. Three is
      // the only split an estimator acts on: a page I work in today, a beta I am trying out, a setting I
      // touch twice a year.
      //
      // The per-item notes below are kept where they still apply. Several record decisions that were
      // reversed at least once, and the quotes behind them are still live.
      '<div class="tw-section">Active</div>' +
      // ACTIVE PROJECTS IS FIRST. Hanz, 2026-08-12: "This active Projects tab will be the Main
      // tab for all. Majority of the Sales Meeting will be held in this tab." It used to sit second,
      // below the Proposals Database - right when the Database was where you started a bid, wrong once
      // this board could start one too. The page you run the meeting from should not be something you
      // scroll past.
      //
      // RENAMED "Direct Projects" ON 2026-09-29, same href. Hanz: "We relabel Active projects to Direct
      // Projects and we add a new pipeline named 'General Contractor' as a new sidebar." Everything
      // above about being first still holds; the board is still where sign-in lands (HOME_PAGE).
      navItem("/portal.html", "board", "Direct Projects") +
      // THE GENERAL CONTRACTOR BOARD, directly under Direct Projects because it is the same board for
      // the other half of the work: the same page and the same js/portal.js, drawing the projects
      // whose Audience is GC (main.py serves it; backend/pipelines.py holds the rule). Same tabs,
      // same columns, same drawer - "it will have the same steps but just on a different webpage".
      // RENAMED "GC Projects" 2026-10-02 (Hanz: "we would need to change on the sidebar ... from
      // general contractor to GC projects"). The href is what permissions key on, not this label.
      navItem("/gc-projects.html", "cards", "GC Projects") +
      // BACK IN THE MENU ON 2026-08-24, and this is the THIRD decision about it; the first two
      // took it out. All three are written down because the last reader of a half-told version deleted
      // this page from the menu twice.
      //
      //   2026-08-10  Hanz: "Remove the followups on the sidebar." Both its items went.
      //   2026-08-11  Hanz, having seen both gone: "Keep the Cadence and EMAILs... Just the follow up
      //               tab." So the BOARD was the clutter, not the cadence - which is why Auto Followups
      //               is down in Settings rather than up here.
      //   2026-08-24  Hanz, the day automated follow-ups went live on production: "make sure all follow
      //               up emails are shown in the Chat box and in the Follow Ups section." HE REVERSED
      //               2026-08-10. Do not "tidy" it back out on the strength of that quote; it has been
      //               answered.
      //
      // Directly under the two project boards because it is the same population read a different way: the board
      // answers "where does each live job stand", this answers "who has not been chased". Its own rows
      // even open that page (/portal.html?open=...&sec=followup), so filing it anywhere else would put
      // the link under one heading and land the click under another.
      navItem("/followups.html", "clock", "Follow-ups") +
      // The daily queue, in the order the work actually arrives: it comes in, you price it,
      // you watch what is due. Bid Calendar sits right after Bid Pipeline because the two answer halves
      // of one question - the board is "where does each bid stand", the calendar is "what is due, and
      // when". Both read the Basisboard bids; neither writes to them.
      // THE BD CRM (#806, spec #802): the business-development CRM under /bd/. It came in first under
      // Beta; Hanz moved it here on 2026-11-24, the day RJ went live on it: "put the BD CRM to the
      // sidebar not as beta". Directly above Lead Inbox because outreach comes before the leads it
      // brings in. Its glyph is users (people to call), which no other row uses. The row is a
      // collapsible group: bdGroup() adds the chevron and BD's sections under it, and drops the whole
      // group when the row is denied or switched off.
      bdGroup(navItem("/bd/", "users", "BD CRM"), !spec && BD_OPEN) +
      navItem("/leads.html", "inbox", "Lead Inbox") +
      navItem("/crm.html", "funnel", "Bid Pipeline") +
      navItem("/calendar.html", "calendar", "Bid Calendar") +
      // THE CREWS' SCHEDULE, read only from the "Treadwell Projects" Google calendar. Directly under
      // the Bid Calendar because it is the same question one stage later: that one is "what is due
      // to bid", this one is "where are the crews, and what must be finished when". The glyph is
      // `table` (a schedule grid), since `calendar` is the Bid Calendar's and no two rows share one.
      navItem("/project-calendar.html", "table", "Project Analytics") +
      // THE LOOK-BACK PAGES. These four had three headings between them until 2026-08-25 -
      // Analytics, Database, Records - and none of the three earned a line of its own. Their ORDER still
      // carries the decision that arranged them: Analytics above the Proposals Database at Hanz's ask on
      // 2026-08-15 ("move Analytics above the Proposal Database Please"), because Analytics is something
      // you open to answer a question while the Database is a filing cabinet you go to on purpose.
      //
      // INFO SHEET IS NOT HERE, and that is not an oversight. It moved into the project drawer's Proposal
      // tab on 2026-08-20 (Hanz), beside the job it is a hand-off for; the menu row could only ever land
      // on its own choose-a-project state. THE TAB STILL EXISTS AS A PERMISSION - nav_access.py keeps its
      // capability entry, so /api/info-sheet/* is still refused to a denied role - and the matching row in
      // NO_SIDEBAR_TABS (declared further UP, just above the nav parser) is what lets the Admin page draw
      // its switch. That row now reads section "Active", because "Proposals" is one of the headings this
      // change removed, and a rowless tab filed under a heading that no longer exists is a row the matrix
      // cannot group.
      navItem("/analytics.html", "chart", "Analytics") +
      navItem("/projects.html", "database", "Proposals Database") +
      navItem("/history.html", "history", "History") +
      navItem("/trash.html", "trash", "Trash") +
      // THE BETAS, TOGETHER. One sat under Proposals and the other under a Library heading of
      // its own, which put work that is still being proven in the middle of the daily list. Both keep
      // their BETA tag as well as the heading: the heading says which shelf, and the tag is what survives
      // being read alone in the Admin role matrix, which prints labels without headings.
      '<div class="tw-section">Beta</div>' +
      // Opens at the beta's INTAKE, step 1 of its own four. A door straight into step 2 starts
      // an estimator on a project with no name, no bid date and no job conditions - and the conditions are
      // exactly what moved onto the intake form in the 2026-08-17 rework, so pricing first would mean
      // pricing before the five switches that change the price have been seen. The mid-flow door is
      // different and stays different: the toolbar link on Estimate Review goes straight to
      // /polish-estimate.html, because there the project already exists.
      // RENAMED "Estimating Tool v2" ON 2026-10-07 (it was "Polish Estimate"), same href. The tool is
      // growing past polish, so the old name stops being true; the page it opens is headed the same way.
      // Permissions key on the href, never on this label, so nothing about who sees it moved.
      // backend/nav_access.py carries the same label for the Admin page, and
      // test_v2_names.py fails if the two ever disagree.
      // OPENS ON ITS BOARD SINCE 2026-10-15 (/v2-board.html), Hanz: "It should be here not V2
      // estimates". The board's "+ New" and its cards lead into the intake and the estimate, which
      // light this row too (ALSO_ACTIVE_ON). The href moved, so backend/nav_access.py maps a policy
      // saved under the old /polish-intake.html onto this one (LEGACY_HREFS).
      navItem("/v2-board.html", "calculator", "Estimating Tool v2", "BETA") +
      // The beta's own filing cabinet, immediately after the calculator that fills it. Hanz,
      // 2026-09-10: "the polish estimate database ... the beta polish estimates that does not add up
      // to the analytics, just something to test and save the polish projects."
      //
      // RENAMED "v2 Estimates" ON 2026-10-07 (it was "Polish Estimate Database"), same href.
      //
      // A SECOND DOOR ONTO A FILTER THAT ALREADY EXISTS, and that is the point rather than an
      // oversight. The Proposals Database has carried a tab for these since 2026-09-02, first called
      // "Beta Polish" and "v2 Estimates" since 2026-10-07
      // (js/projects.js:131, test_projects_beta_tab.py) and it STAYS - this row does not supersede
      // it. What the tab could not fix is where somebody goes LOOKING: it sits inside a page filed
      // under Active, behind a chip that opens on "active" out of sessionStorage. Beta work being
      // invisible where an estimator expects it is what produced Will's "it doesn't save" report,
      // so the row is here, under Beta, beside the calculator.
      //
      // The glyph is `archive` - a filing cabinet for a filing cabinet, and distinct from Estimating
      // Tool v2's `calculator` even though the two are one subject read two ways - and
      // test_sidebar_labels.py forbids two rows sharing a glyph anyway.
      navItem("/polish-estimates.html", "archive", "v2 Estimates", "BETA") +
      // Reference data, not a daily page - the materials Treadwell buys and the assemblies
      // built out of them. (Estimating Tool v2 does price its takeoff from these assemblies; no
      // live bid does.) The glyph is `layers` - stacked material, and distinct from every other
      // row's icon on this list, which is the one thing that actually matters here.
      navItem("/library.html", "layers", "Items and Assemblies", "BETA") +
      // The admin-editable rate table behind Estimating Tool v2's markup line, third because it
      // is reference data the same way the library is, not a page an estimator opens daily.
      navItem("/markup.html", "percent", "Markup", "BETA") +
      '<div class="tw-section">Settings</div>' +
      navItem("/notifications.html", "mail", "Notification Sending") +
      // Kept at Hanz's request on 2026-08-11 after the Follow-ups board came out; the full
      // sequence is on Follow-ups above. Beside Notification Sending because the two answer one question
      // from opposite ends: who hears from us, and what they hear. This page is the only editor for the
      // automatic follow-up emails to customers, and its save REPLACES the single settings row with no history, so
      // an unreachable version of it is one wording change away from being unrecoverable.
      navItem("/followup-settings.html", "timer", "Auto Followups") +
      (isAdmin ? navItem("/admin.html", "shield", "Admin") : "") +
      '</nav>' +
      '<div class="tw-user"><div class="tw-avatar" style="background:' +
      avatarColor(u.name, u.email) + '">' + esc(initials(u.name, u.email)) + '</div>' +
      '<div class="tw-userinfo"><div class="tw-userline">' +
      '<span class="tw-username">' + esc(u.name || u.email || "Signed in") + '</span>' +
      '<span class="tw-badge ' + roleClass + '">' + roleLabel + '</span></div>' +
      '<div class="tw-useremail">' + esc(u.email || "") + '</div></div>' +
      '<button class="tw-signout" id="tw-signout" title="Sign out">' + icon("power", 17) + '</button></div>';
    RENDER_DENY = [];        // the markup is built; nothing else may read this
    // Spec mode stops here: the caller wanted the markup, not a sidebar on the page.
    if (spec) return aside.innerHTML;
    document.body.appendChild(aside);

    // NO NAV ITEM NEEDS THE DRAFT ID any more. This is where the ?d= rewrite lived: the sidebar is
    // injected after sign-in resolves, long after shared.js's DOMContentLoaded pass that appends ?d=
    // to project-scoped links, so a project-scoped nav item had to carry it itself. Info Sheet was
    // the only one, and it left the menu on 2026-08-20 for the project drawer, where the project is
    // already in hand. Every item above is a whole-app page. If a project-scoped item ever comes
    // back, that rewrite comes back with it — it is not optional, or the link opens the wrong job.

    const backdrop = document.createElement("div"); backdrop.id = "tw-backdrop";
    backdrop.setAttribute("aria-hidden", "true");
    document.body.appendChild(backdrop);
    const burger = document.createElement("button"); burger.id = "tw-burger";
    burger.title = "Menu";
    // aria-label because the glyph is a decorative <svg>: aria-hidden, so it announces nothing at
    // all. (As a typed ☰ it announced "trigram for heaven", which was no better.)
    burger.setAttribute("aria-label", "Menu");
    burger.setAttribute("aria-controls", "tw-sidebar");
    burger.innerHTML = icon("menu", 20); document.body.appendChild(burger);
    const collapse = document.getElementById("tw-collapse");

    // ── THE VIEWPORT OWNS THE OPEN STATE, NOT THE ACCOUNT ────────────────────────────────
    // `tw_nav_open` is read and written ONLY at desktop width. Below it, every page starts with the
    // drawer shut and every toggle lasts as long as the visit.
    //
    // WHAT WAS WRONG. The flag used to be restored at any width, and the DESKTOP default is open, so
    // one visit on a laptop wrote "1" and every later phone visit inherited it. Measured on staging
    // at 375px: the 240px rail covered 64% of the screen and clicking the Items tab timed out with
    // the drawer's own <a class="tw-nav-item"> named as the element intercepting pointer events. The
    // drawer, the burger and the scrim all existed and all worked - what was broken was who decided
    // the starting state. That is why this is nine lines and not a new component.
    //
    // A live query object, not a one-shot boolean: the same page is a phone in portrait and a small
    // tablet in landscape, and the old `const wide = ...matches` answered for whichever it was at
    // sign-in.
    const mql = window.matchMedia("(min-width: 768px)");
    const wide = () => mql.matches;
    const isOpen = () => document.documentElement.classList.contains("tw-nav-open");
    const setOpen = (open) => {
      document.documentElement.classList.toggle("tw-nav-open", open);
      // The assistive tree agrees with the cascade. Without this a screen reader still walks a menu
      // the CSS has made inert, which is the same bug in the other modality.
      aside.setAttribute("aria-hidden", open ? "false" : "true");
      burger.setAttribute("aria-expanded", open ? "true" : "false");
      if (wide()) { try { localStorage.setItem("tw_nav_open", open ? "1" : "0"); } catch {} }
    };
    let persisted = null; try { persisted = localStorage.getItem("tw_nav_open"); } catch {}
    // Desktop keeps exactly the behaviour it had: remembered if remembered, open if never set.
    setOpen(wide() ? persisted !== "0" : false);

    const openNav = () => { setOpen(true); if (!wide()) collapse.focus(); };
    // Focus goes back where the finger was. A drawer that closes and leaves the caret inside its
    // now-invisible subtree is why visibility:hidden is doing half this job in CSS.
    const closeNav = () => { const wasNarrow = !wide(); setOpen(false); if (wasNarrow) burger.focus(); };

    burger.addEventListener("click", openNav);
    backdrop.addEventListener("click", closeNav);
    collapse.addEventListener("click", closeNav);
    document.getElementById("tw-signout").addEventListener("click", signOut);
    // Escape only where the drawer is MODAL. At desktop it is a rail beside the page and closing it
    // on Escape would fight every dialog and every Escape-to-cancel on the page behind it.
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !wide() && isOpen()) closeNav();
    });
    // Tapping a destination shuts the sheet. The next page starts shut anyway, but the drawer would
    // otherwise sit over the old page for the whole load, which reads as a tap that did nothing.
    aside.addEventListener("click", (e) => {
      if (!wide() && e.target.closest &&
          (e.target.closest(".tw-nav-item") || e.target.closest(".tw-bd-sec"))) setOpen(false);
    });
    // The BD CRM group's chevron, when the menu drew the group (a denied or switched-off row takes
    // it away). Its choice is kept at desktop width only, like the sidebar's own. Guarded: a fault in
    // one Beta row's group must not cost every page its bell and top bar, which are wired below. The
    // row itself is a plain link and still works.
    if (aside.innerHTML.indexOf('id="tw-bd-chev"') !== -1) {
      try {
        const chev = document.getElementById("tw-bd-chev");
        if (chev) chev.addEventListener("click", () => {
          BD_OPEN = !BD_OPEN;
          if (wide()) { try { localStorage.setItem("tw_bd_open", BD_OPEN ? "1" : "0"); } catch {} }
          paintBdGroup();
        });
        paintBdGroup();
      } catch (e) {
        try { console.warn("BD CRM sections could not be drawn", e); } catch {}
      }
    }
    // Crossing DOWN over 768px shuts it, so a rotate or a resize cannot leave a desktop rail lying
    // across a phone. It writes nothing: setOpen only persists while wide() is true, and by the time
    // this fires it is false - so a rotate can never poison the remembered desktop state.
    const onWidthChange = () => { if (!wide()) setOpen(false); };
    if (typeof mql.addEventListener === "function") mql.addEventListener("change", onWidthChange);
    else if (typeof mql.addListener === "function") mql.addListener(onWidthChange);

    // Notification bell. When the page has a brand/step header (the wizard pages),
    // fold the burger + bell INTO that one row — no separate bar — so the content
    // viewport (e.g. the estimate worksheet) gets a full bar of height back.
    // Otherwise fall back to a fixed 52px top bar (pages without a header).
    const bellHTML =
      '<button class="tw-bell" id="tw-bell" title="Notifications" aria-label="Notifications">' + icon("bell", 24) + '' +
      '<span class="tw-bell-badge" id="tw-bell-badge" hidden></span></button>';
    const pageHeader = document.querySelector("header.topbar");
    if (pageHeader) {
      const brand = pageHeader.querySelector(".brand");
      const progress = pageHeader.querySelector(".progress");
      const left = document.createElement("div"); left.className = "tw-hdr-left";
      const right = document.createElement("div"); right.className = "tw-hdr-right";
      burger.classList.add("tw-burger-inline");   // static, in-row (not the fixed corner burger)
      left.appendChild(burger);
      if (brand) left.appendChild(brand);
      if (progress) right.appendChild(progress);
      right.insertAdjacentHTML("beforeend", bellHTML);
      pageHeader.replaceChildren(left, right);
    } else {
      const topbar = document.createElement("header");
      topbar.id = "tw-topbar";
      topbar.innerHTML = bellHTML;
      document.body.appendChild(topbar);
      // Reserve the bar's height so it never covers page content.
      if (!document.body.dataset.twTopbarPad) {
        const pt = parseFloat(getComputedStyle(document.body).paddingTop) || 0;
        document.body.style.paddingTop = (pt + 52) + "px";
        document.body.dataset.twTopbarPad = "1";
      }
    }

    mountNotifications(currentUser && currentUser.email || "");
  }

  // ── A page this account may not open ──
  // The tab's own label, read back out of the menu, so the card names the page the way the sidebar
  // does and a rename cannot leave it saying something else. Rendered with NO denials, because the
  // row being looked up is by definition one this role does not get.
  //
  // The EMPTY MAP rather than no argument is load-bearing: passing a deny map is what makes
  // navMatrix include the tabs with no sidebar row, and one of those (Info Sheet) is refusable. With
  // no argument this would fall through to "This page" on exactly the pages nobody can name.
  function labelOf(href) {
    const rows = navMatrix({}).rows;
    for (let i = 0; i < rows.length; i++) if (rows[i].href === href) return rows[i].label;
    return "This page";
  }

  /* Paint a refusal and stop. Called from init() the moment /api/me says this path is denied.
   *
   * NOT a bare redirect and NOT "Access denied". Somebody bounced silently to another page thinks
   * their click did not register; somebody who lands on "Access denied" with no explanation files a
   * bug. This says which tab, who can turn it on, and that nothing was lost.
   *
   * The sidebar still goes up, so this is not a dead end — every tab they DO have is one click away.
   *
   * TWAuth.ready NEVER SETTLES from here, and that is the mechanism rather than an oversight. Every
   * page module boots with `await window.TWAuth.ready` and shared.js's API helper awaits it too, so
   * nothing runs against the document this just emptied. The alternative — resolving — means each
   * page's own boot continues, finds its elements gone, and either throws or paints an empty shell
   * back over this card.
   */
  async function showRefusal(href) {
    const label = labelOf(href);
    injectSidebarStyles();
    document.title = label + " isn't available — Treadwell";
    // Replace the page's content wholesale. By now the page's own <script> tags have run their
    // synchronous boot — auth.js resolves /api/me several ticks later — so what this covers is an
    // empty shell, not data: every data call on those pages goes through shared.js, which waits.
    try { document.body.replaceChildren(); } catch { document.body.innerHTML = ""; }
    document.body.style.paddingTop = "";
    try { delete document.body.dataset.twTopbarPad; } catch { /* stubbed dataset */ }
    const card = document.createElement("div");
    card.className = "tw-refuse";
    card.innerHTML =
      '<div class="tw-refuse-card">' +
      '<div class="tw-refuse-ico" aria-hidden="true">' + icon("lock", 30) + '</div>' +
      '<h1 class="tw-refuse-h">' + esc(label) + " isn't available on your account.</h1>" +
      '<p class="tw-refuse-p">An admin can turn it on for members from the Admin page. ' +
      'Nothing you were doing was lost.</p>' +
      '<a class="tw-refuse-go" href="' + HOME_PAGE + '">Go to Direct Projects</a>' +
      '</div>';
    document.body.appendChild(card);
    renderSidebar();
    await new Promise(function () {});
  }

  // ── Notification bell (#969) ──
  // Each person's own bell. Checks /api/bell, which answers the SIGNED-IN person's cards and badge
  // (the server never reads an email from the browser). One card per Project (or per Basisboard
  // opportunity, Lead, ...): its newest line, "and N more", and when it really happened, in Central,
  // grouped Today / Yesterday / Earlier (the server works both out). Opening the panel marks seen
  // only up to the newest row it showed, which clears this person's badge and nobody else's. Every
  // card has Mark read and Dismiss. The badge also goes in the tab title. A database without the
  // bell's tables answers "not set up", and the panel says so.
  //
  // Mine / All team (#970): the panel opens on Mine, the person's own cards. All team is the
  // newest news on every page they may open (the server decides which); it is for looking, so it
  // never marks anything seen and its cards that are not theirs carry no Mark read or Dismiss.
  // Closing the panel goes back to Mine.
  //
  // Urgent (#971): an unread Urgent card is PINNED, in its own "Urgent" group above Today, and red.
  // It also pops up: ONE pop-up at a time, saying "N more urgent items" when there are others, and
  // it stays until clicked. Open marks it read and goes to it; Close marks that one card seen up to
  // the Urgent row it showed (it stays unread and pinned), so the next check, in this tab or any
  // other, no longer offers it, while a newer Urgent row on the same card is a new pop-up. The
  // pop-up's words sit in ONE assertive alert live region, written as plain text (textContent, never
  // markup). Both actions are also in the panel: a card's link marks it read, and opening the panel
  // marks seen (only while the tab is in view: a hidden tab's open panel is not being looked at).
  //
  // ONE CHECK FOR EVERY OPEN TAB (#971). Staff keep several tabs open all day. The tabs share their
  // check through a BroadcastChannel: whichever tab is due takes a Web Lock, asks the server and
  // posts the answer to the others; the time of the last check sits in localStorage, so a tab
  // finding it fresh waits for the answer instead of asking again. A visible tab is due every
  // minute; when every tab is hidden one of them checks at most every 5 minutes, and says so
  // (`?hidden=1`), so the server reads no Basisboard for it. A check that gets no answer is given up
  // after 20 seconds, so one stuck request never holds the lock from every tab. A tab that opens
  // asks the others for their last answer (less what they have closed since), and checks on its
  // own if none comes.
  //
  // A SOURCE THAT IS DOWN SAYS SO (#972). The server reads the sources on its own clock; when the
  // portal has not answered for 15 minutes, or the server's notification worker has stopped, the
  // answer carries a plain line ("Can't reach the portal since 2:14 PM; items may be missing.")
  // and the panel shows it above the cards, so a quiet bell is never mistaken for a quiet day.
  //
  // The old routes (/api/notifications, /seen) still answer for one release, for tabs that were
  // open before the deploy and still run the old script. All wiring is here (CSP: no inline
  // handlers, no inline styles); every value goes in through esc() or textContent.
  function mountNotifications(me) {
    const bell = document.getElementById("tw-bell");
    if (!bell || document.getElementById("tw-notif-panel")) return;
    me = String(me || "").toLowerCase();

    const panel = document.createElement("div");
    panel.id = "tw-notif-panel"; panel.hidden = true;
    panel.innerHTML =
      '<div class="tw-notif-head"><span>Notifications</span>' +
      '<span class="tw-notif-views" role="group" aria-label="Whose notifications">' +
      '<button type="button" class="tw-notif-view is-on" data-view="mine" aria-pressed="true">Mine</button>' +
      '<button type="button" class="tw-notif-view" data-view="team" aria-pressed="false">All team</button>' +
      '</span>' +
      '<button class="tw-notif-close" id="tw-notif-close" title="Close" aria-label="Close">×</button></div>' +
      '<div class="tw-notif-list" id="tw-notif-list">' +
      '<div class="tw-notif-empty">Loading…</div></div>';
    document.body.appendChild(panel);
    const back = document.createElement("div");
    back.id = "tw-notif-backdrop"; back.hidden = true;
    document.body.appendChild(back);

    // The Urgent pop-up, bottom right. Its live region is in the page from the start and is never
    // hidden (a region that appears with its words already in it is not reliably announced); the
    // card around it only shows while there is something in it.
    const pop = document.createElement("div");
    pop.id = "tw-urgent";
    pop.innerHTML =
      '<div class="tw-urgent-live" id="tw-urgent-live" role="alert" aria-live="assertive" aria-atomic="true">' +
      '<span class="tw-urgent-kicker" id="tw-urgent-kicker"></span>' +
      '<span class="tw-urgent-title" id="tw-urgent-title"></span>' +
      '<span class="tw-urgent-body" id="tw-urgent-body"></span>' +
      '<span class="tw-urgent-time" id="tw-urgent-time"></span>' +
      '<span class="tw-urgent-more" id="tw-urgent-more"></span></div>' +
      '<div class="tw-urgent-acts" id="tw-urgent-acts" hidden>' +
      '<button type="button" class="tw-urgent-open" id="tw-urgent-open" aria-describedby="tw-urgent-title">Open</button>' +
      '<button type="button" class="tw-urgent-close" id="tw-urgent-close" aria-describedby="tw-urgent-title">Close</button></div>';
    document.body.appendChild(pop);
    const popPart = (id) => pop.querySelector("#tw-urgent-" + id);

    let cards = [], open = false, setUp = true, note = "", view = "mine";
    let sources = [];              // the plain "can't reach ..." lines from the last answer
    let mine = [];                 // the person's own cards, from the last check
    let popIds = [];               // the pop-up candidates the last check named, newest first
    let popRows = {};              // card id -> the newest unseen Urgent row the last check named
    // Closed or opened in this tab: card id -> the Urgent row it was showing. A check naming the
    // card with a NEWER row (the Customer wrote again) pops it up again.
    let closedAt = new Map();
    let showing = "";              // what the pop-up says now, so a check saying the same is silent
    let latest = null;             // the last answer this tab holds, for a tab that asks for it

    // `c.icon` is a js/icons.js glyph NAME the server sends with each card, read directly at each
    // call site (icon(c.icon || "info", size)), so a new kind of item needs no frontend change.
    const GROUPS = [["today", "Today"], ["yesterday", "Yesterday"], ["earlier", "Earlier"]];
    // The level's colour rides the classes the old bell already styled.
    const SEV = { urgent: "high", normal: "medium", info: "low" };
    const VISIBLE_MS = 60000, HIDDEN_MS = 300000, SLACK_MS = 2000, ASK_MS = 1500;
    const GIVE_UP_MS = 20000;      // a check with no answer by then is abandoned, freeing the lock
    const CHECKED_KEY = "tw_bell_checked_at";
    try { localStorage.removeItem("tw_toasted"); } catch { /* the old toast's key, no longer used */ }

    const rowOf = (id) => Number(popRows[id]) || 0;
    const isClosed = (id) => closedAt.has(id) && closedAt.get(id) >= rowOf(id);
    function closeHere(id) { closedAt.set(id, rowOf(id)); }

    function headers(json) {
      const h = { Authorization: "Bearer " + (window.__TW_TOKEN || "") };
      if (json) h["Content-Type"] = "application/json";
      return h;
    }
    /** One action for the signed-in person; the answer carries their badge. `keepalive` lets a
     *  "read" sent as a card's link is followed outlive the page. */
    function post(path, body, keepalive) {
      return fetch(apiBase() + path, { method: "POST", headers: headers(true),
                                       body: JSON.stringify(body || {}), keepalive: !!keepalive })
        .then((r) => r.json())
        .then((j) => { if (j && j.ok && typeof j.badge === "number") setBadge(j.badge); return j; })
        .catch(() => null);
    }

    /** The badge, and the same count at the front of the tab title ("(3) Direct Projects"). */
    function setBadge(n) {
      n = Number(n) || 0;
      const b = document.getElementById("tw-bell-badge");
      if (b) {
        if (n > 0) { b.textContent = n > 99 ? "99+" : String(n); b.hidden = false; }
        else b.hidden = true;
      }
      const bare = String(document.title || "").replace(/^\(\d+\+?\) /, "");
      document.title = n > 0 ? "(" + (n > 99 ? "99+" : n) + ") " + bare : bare;
    }
    function cardHtml(c) {
      const id = esc(c.id);
      // A card on All team that is not this person's: listed for looking, nothing to act on.
      const theirs = c.mine !== false;
      const more = Number(c.more) > 0
        ? '<span class="tw-notif-more">and ' + esc(c.more) + ' more</span>' : "";
      const test = c.is_test ? ' <span class="tw-notif-test">Test</span>' : "";
      return '<div class="tw-notif-card' + (c.unread ? " is-unread" : "") +
        (c.pinned ? " is-pinned" : "") + '">' +
        '<a class="tw-notif-item sev-' + esc(SEV[c.level] || "low") + '" href="' +
        esc(safeNotifLink(c.link) || "#") + '" data-card="' + id + '">' +
        '<span class="tw-notif-ico">' + icon(c.icon || "info", 16) + '</span>' +
        '<span class="tw-notif-main"><span class="tw-notif-title">' + esc(c.title || "") + test +
        '</span><span class="tw-notif-body">' + esc(c.body || "") + '</span>' + more + '</span>' +
        '<span class="tw-notif-time">' + esc(c.time_label || "") + '</span></a>' +
        (theirs ? '<div class="tw-notif-acts">' +
          // Handled (#975): a Customer question answered by phone, so it stops waiting for a reply.
          (c.handle ? '<button type="button" class="tw-notif-handled" data-card="' + id +
                      '">Handled</button>' : "") +
          (c.unread ? '<button type="button" class="tw-notif-read" data-card="' + id +
                      '">Mark read</button>' : "") +
          '<button type="button" class="tw-notif-dismiss" data-card="' + id + '">Dismiss</button>' +
          '</div>' : "") + '</div>';
    }
    /** The answer's source lines, kept as plain strings. Not a live region: the list is redrawn
     *  on every check while the panel is open, and a screen reader would read the line again each
     *  time. It is read where it sits, first in the panel. */
    function takeSources(j) {
      sources = (Array.isArray(j.sources) ? j.sources : [])
        .map((s) => String((s && s.line) || "")).filter(Boolean);
    }
    function sourcesHtml() {
      return sources.map((line) => '<div class="tw-notif-source">' +
        '<span class="tw-notif-source-ico">' + icon("warning", 14) + '</span>' +
        '<span>' + esc(line) + '</span></div>').join("");
    }
    function renderList() {
      const list = document.getElementById("tw-notif-list");
      if (!list) return;
      if (!setUp) {
        list.innerHTML = '<div class="tw-notif-empty">' + esc(note || "The bell isn’t set up yet.") + '</div>';
        return;
      }
      if (!cards.length) {
        list.innerHTML = sourcesHtml() + '<div class="tw-notif-empty">' + icon("check-circle", 22) +
          ' <span>' + (sources.length ? "Nothing new here" : "You’re all caught up") + '</span></div>';
        return;
      }
      // Pinned first, in their own group, whenever they happened; then the rest by day.
      const pinned = cards.filter((c) => c.pinned);
      const rest = cards.filter((c) => !c.pinned);
      list.innerHTML = sourcesHtml() + (pinned.length
        ? '<div class="tw-notif-group tw-notif-group-urgent">Urgent</div>' + pinned.map(cardHtml).join("")
        : "") + GROUPS.map(([key, label]) => {
        const these = rest.filter((c) => (c.group || "earlier") === key);
        return these.length
          ? '<div class="tw-notif-group">' + label + '</div>' + these.map(cardHtml).join("") : "";
      }).join("");
      list.querySelectorAll("a.tw-notif-item").forEach((a) =>
        a.addEventListener("click", () => readCard(a.dataset.card, true)));
      list.querySelectorAll(".tw-notif-read").forEach((b) =>
        b.addEventListener("click", (e) => { e.stopPropagation(); readCard(b.dataset.card, false); }));
      list.querySelectorAll(".tw-notif-dismiss").forEach((b) =>
        b.addEventListener("click", (e) => { e.stopPropagation(); dismissCard(b.dataset.card); }));
      list.querySelectorAll(".tw-notif-handled").forEach((b) =>
        b.addEventListener("click", (e) => { e.stopPropagation(); handledCard(b.dataset.card); }));
    }
    /** Handled: the question is dealt with, for everyone it went to (the server reads the
     *  question and its escalation and never raises it again). Any other line on the card stays
     *  as it was, so the card is not guessed read here: the bell asks the server how it stands. */
    function handledCard(id) {
      const c = cards.find((x) => x.id === id);
      if (c) c.handle = false;
      closeHere(id);
      renderList();
      post("/api/bell/handled", { card: id }).then(() => check(true));
    }
    function readCard(id, leaving) {
      const c = cards.find((x) => x.id === id);
      if (c && c.mine === false) return;      // not theirs: nothing of theirs to mark read
      if (c) { c.unread = false; c.unseen = false; c.more = 0; c.pinned = false; }
      closeHere(id);
      post("/api/bell/read", { card: id }, leaving);
      if (!leaving) renderList();
    }
    function dismissCard(id) {
      cards = cards.filter((x) => x.id !== id);
      mine = mine.filter((x) => x.id !== id);
      closeHere(id);
      post("/api/bell/dismiss", { card: id });
      renderList();
    }
    /** Seen, up to the newest row this panel showed: a row the panel never drew stays new. Every
     *  pop-up candidate is a card the panel showed, so none is left to pop up. Only while the tab
     *  is in view: a hidden tab's open panel, refreshed by another tab's check, is not being read. */
    function markSeen() {
      if (view !== "mine") return;           // All team is for looking; it never clears a badge
      if (document.hidden) return;
      const upTo = cards.reduce((m, c) => Math.max(m, Number(c.row_id) || 0), 0);
      popIds.forEach(closeHere);
      if (!upTo || !cards.some((c) => c.unseen)) return;
      cards.forEach((c) => { c.unseen = false; });
      post("/api/bell/seen", { up_to: upTo });
    }

    // ── the Urgent pop-up ──
    /** The candidate it shows now: the newest the last check named that this tab has not closed. */
    function waiting() {
      return popIds.filter((id) => !isClosed(id) && mine.some((c) => c.id === id));
    }
    function renderPop() {
      const left = open ? [] : waiting();
      const c = left.length ? mine.find((x) => x.id === left[0]) : null;
      const acts = popPart("acts");
      if (!c) {
        if (!showing) return;
        showing = "";
        ["kicker", "title", "body", "time", "more"].forEach((k) => { popPart(k).textContent = ""; });
        pop.classList.remove("is-on");
        acts.hidden = true;
        const focused = document.activeElement;
        if (focused && pop.contains && pop.contains(focused)) bell.focus();
        return;
      }
      const n = left.length - 1;
      const words = [c.id, rowOf(c.id), c.title || "", c.body || "", c.time_label || "", n].join("\u0000");
      if (words === showing) return;       // the same words again: not announced twice
      showing = words;
      pop.dataset.card = c.id;
      popPart("kicker").textContent = "Urgent";
      popPart("title").textContent = c.title || "";
      popPart("body").textContent = c.body || "";
      popPart("time").textContent = c.time_label || "";
      popPart("more").textContent = n > 0 ? n + (n === 1 ? " more urgent item" : " more urgent items") : "";
      pop.classList.add("is-on");
      acts.hidden = false;
    }
    function popCard() {
      const id = pop.dataset.card || "";
      return showing && id ? mine.find((x) => x.id === id) || null : null;
    }
    /** Open: read, and go to it. A card with no link of ours opens the panel instead. */
    function openPop() {
      const c = popCard();
      if (!c) return;
      const to = safeNotifLink(c.link);
      closeHere(c.id);
      c.unread = false; c.unseen = false; c.pinned = false;
      post("/api/bell/read", { card: c.id }, !!to);
      if (to) { location.href = to; return; }
      renderPop();
      openP();
    }
    /** Close: that one card seen, up to the Urgent row it showed (a newer one, recorded while it
     *  was up, still pops up). It stays unread and pinned in the panel. */
    function closePop() {
      const c = popCard();
      if (!c) return;
      const row = rowOf(c.id);
      closeHere(c.id);
      c.unseen = false;
      post("/api/bell/seen", row ? { card: c.id, up_to: row } : { card: c.id });
      renderPop();
    }
    popPart("open").addEventListener("click", (e) => { e.stopPropagation(); openPop(); });
    popPart("close").addEventListener("click", (e) => { e.stopPropagation(); closePop(); });

    // ── one check for every open tab ──
    let channel = null;
    try {
      if (typeof window.BroadcastChannel === "function") channel = new window.BroadcastChannel("tw-bell");
    } catch { channel = null; }
    function lastChecked() {
      try { return Number(localStorage.getItem(CHECKED_KEY)) || 0; } catch { return 0; }
    }
    function due() {
      return Date.now() - lastChecked() >= (document.hidden ? HIDDEN_MS : VISIBLE_MS) - SLACK_MS;
    }
    /** Run `job` in ONE tab at a time; a tab finding another already checking does nothing. */
    function alone(job) {
      const locks = window.navigator && window.navigator.locks;
      if (locks && typeof locks.request === "function") {
        return locks.request("tw-bell-check", { ifAvailable: true }, (lock) => (lock ? job() : null))
          .catch(() => null);
      }
      return job();
    }
    /** The person's own answer, from this tab's check or another tab's. */
    function takeMine(j) {
      latest = j;
      setUp = j.set_up !== false; note = j.note || "";
      takeSources(j);
      mine = Array.isArray(j.cards) ? j.cards : [];
      popIds = Array.isArray(j.popups) ? j.popups.map(String) : [];
      popRows = j.popup_rows && typeof j.popup_rows === "object" ? j.popup_rows : {};
      // A card closed here stays closed while a check still names it at the row it was showing (the
      // server has the close); a check naming it with a newer row, or not at all, forgets it.
      closedAt = new Map(Array.from(closedAt).filter(([id]) => popIds.indexOf(id) >= 0 && isClosed(id)));
      setBadge(j.badge || 0);
      const u = Number(j.urgent) || 0;
      bell.setAttribute("aria-label", u > 0 ? "Notifications, " + u + " urgent" : "Notifications");
      if (view === "mine") {
        cards = mine;
        if (open) { renderList(); markSeen(); }   // markSeen does nothing while the tab is hidden
      }
      renderPop();
    }
    function check(force) {
      if (!force && !due()) return Promise.resolve();
      return alone(async () => {
        if (!force && !due()) return;
        try { localStorage.setItem(CHECKED_KEY, String(Date.now())); } catch { /* private mode */ }
        const hidden = !!document.hidden;
        const ctl = typeof window.AbortController === "function" ? new window.AbortController() : null;
        const timer = ctl ? setTimeout(() => ctl.abort(), GIVE_UP_MS) : 0;
        try {
          const r = await fetch(apiBase() + "/api/bell" + (hidden ? "?hidden=1" : ""),
                                { headers: headers(false), signal: ctl ? ctl.signal : undefined });
          const j = await r.json();
          if (j && j.ok) {
            takeMine(j);
            if (channel) channel.postMessage({ type: "feed", who: me, feed: j });
          }
        } catch { /* offline, or given up: keep the last view */ }
        finally { clearTimeout(timer); }
      });
    }
    /** All team, asked by this tab alone while its panel shows it. */
    async function loadTeam() {
      try {
        const r = await fetch(apiBase() + "/api/bell?view=team", { headers: headers(false) });
        const j = await r.json();
        if (view !== "team") return;          // switched while it was on its way
        if (j && j.ok) {
          setUp = j.set_up !== false; note = j.note || "";
          takeSources(j);
          cards = Array.isArray(j.cards) ? j.cards : [];
          if (open) renderList();
        }
      } catch { /* offline — keep the last view */ }
    }
    /** The last answer, for a tab that has just opened, less what was closed or opened here since:
     *  the server already has those, but this answer is from before. */
    function sharable() {
      const popups = (Array.isArray(latest.popups) ? latest.popups.map(String) : [])
        .filter((id) => !isClosed(id));
      return Object.assign({}, latest, { popups: popups });
    }
    let heard = false;
    if (channel) {
      channel.addEventListener("message", (e) => {
        const m = (e && e.data) || {};
        if (m.who !== me) return;             // another sign-in on this browser: not ours
        if (m.type === "feed" && m.feed) { heard = true; takeMine(m.feed); }
        else if (m.type === "hello" && latest) channel.postMessage({ type: "feed", who: me, feed: sharable() });
      });
    }

    function openP() {
      open = true; panel.hidden = false; back.hidden = false;
      cards = view === "mine" ? mine : cards;
      renderList();
      markSeen();
      renderPop();
    }
    function closeP() {
      open = false; panel.hidden = true; back.hidden = true;
      if (view !== "mine") showView("mine");          // the bell opens on Mine
      renderPop();
    }
    /** Mine or All team: mark the pressed button, and load that view. */
    function showView(which) {
      view = which === "team" ? "team" : "mine";
      panel.querySelectorAll(".tw-notif-view").forEach((b) => {
        const on = b.dataset.view === view;
        if (on) b.classList.add("is-on"); else b.classList.remove("is-on");
        b.setAttribute("aria-pressed", on ? "true" : "false");
      });
      if (view === "mine") {
        cards = mine;
        if (open) { renderList(); markSeen(); }
        return;
      }
      cards = [];
      const list = document.getElementById("tw-notif-list");
      if (list) list.innerHTML = '<div class="tw-notif-empty">Loading…</div>';
      loadTeam();
    }
    panel.querySelectorAll(".tw-notif-view").forEach((b) =>
      b.addEventListener("click", (e) => { e.stopPropagation(); showView(b.dataset.view); }));

    bell.addEventListener("click", (e) => { e.stopPropagation(); open ? closeP() : openP(); });
    document.getElementById("tw-notif-close").addEventListener("click", closeP);
    back.addEventListener("click", closeP);
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && open) closeP(); });

    // A tab that opens just after another checked asks for that answer, and checks on its own if
    // nobody has one.
    if (due() || !channel) check(true);
    else {
      channel.postMessage({ type: "hello", who: me });
      setTimeout(() => { if (!heard) check(true); }, ASK_MS);
    }
    setInterval(() => {
      check();
      if (open && view === "team") loadTeam();
    }, VISIBLE_MS);
    // Coming back to a tab shows current state at once when the last check is a minute old; a
    // panel left open there is now being looked at, so what it shows is seen.
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) return;
      if (open) markSeen();
      check();
    });
  }

  function injectSidebarStyles() {
    if (document.getElementById("tw-sidebar-css")) return;
    const css = `
/* EVERY glyph js/icons.js draws carries this class. Two things all of them need, which no
   call site should have to remember: the glyph must not swallow a click meant for the control it
   sits in (an invisible element that steals the press is a bug this codebase has shipped before),
   and beside words it must sit on their optical centre rather than on the baseline.

   A CLASS, not svg[aria-hidden][focusable]: the CSS resolver in backend/tests/test_phone_shell.py
   cannot parse attribute selectors and refuses one outright rather than going quietly blind, and
   that resolver is what decides whether the phone drawer can be clicked through. */
.tw-ico{pointer-events:none;vertical-align:-.16em;}
:root{--tw-red:#c8102e;--tw-red-dark:#9e001f;--tw-ink:#1b1c1c;--tw-ink-v:#5c403f;
/* the same amber styles.css calls --warning; declared here too because this sheet is injected
   on every page, login included, and must not depend on which stylesheet came with it */
--tw-warn:#f59e0b;
--tw-surf-low:#f5f3f3;--tw-surf-high:#e9e8e7;--tw-w:240px;}
body{transition:margin-left .2s ease;}
/* THE CLOSED DRAWER IS INERT, not merely off-screen. visibility:hidden takes the whole subtree
   out of hit-testing AND out of the tab order, so a shut menu can neither steal a tap meant for
   the page nor hand the keyboard thirteen links nobody can see; pointer-events:none states the
   first half again in the property a test can resolve without a browser. transform alone was
   never the guarantee it looked like - it is animatable, and mid-transition the rail is still
   over the page - and this repo has shipped the wearing-a-disguise version of this bug twice
   already (a class display rule beating the hidden attribute, and opacity:0 still taking clicks).
   visibility is switched with a 0s transition DELAYED by the slide's duration on the way out and
   0s on the way in, so the drawer is visible for the whole animation in both directions and
   inert the instant it has finished leaving. */
#tw-sidebar{position:fixed;top:0;left:0;height:100vh;width:var(--tw-w);background:#fff;
border-right:1px solid rgba(27,28,28,.1);display:flex;flex-direction:column;
padding:18px 14px;z-index:9998;transform:translateX(-100%);visibility:hidden;pointer-events:none;
transition:transform .2s ease,visibility 0s linear .2s;
font:400 14px/1.4 'Inter',system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:var(--tw-ink);box-sizing:border-box;}
html.tw-nav-open #tw-sidebar{transform:translateX(0);visibility:visible;pointer-events:auto;
transition:transform .2s ease,visibility 0s linear 0s;}
.tw-brand{display:flex;align-items:center;gap:10px;margin-bottom:22px;}
/* block kills the inline baseline gap; flex:none stops the 240px rail squeezing the mark */
.tw-bison{width:54px;height:34px;display:block;flex:none;}
.tw-brandname{font-size:18px;font-weight:600;line-height:1.1;}
.tw-brandsub{font-size:10.5px;font-weight:700;letter-spacing:.05em;text-transform:uppercase;color:var(--tw-ink-v);}
.tw-collapse{margin-left:auto;border:none;background:none;color:var(--tw-ink-v);cursor:pointer;line-height:1;padding:4px 6px;border-radius:6px;
display:inline-flex;align-items:center;justify-content:center;}
.tw-collapse:hover{background:var(--tw-surf-low);}
.tw-nav{flex:1;overflow-y:auto;display:flex;flex-direction:column;gap:3px;}
.tw-section{font-size:10.5px;font-weight:700;letter-spacing:.05em;text-transform:uppercase;
color:var(--tw-ink-v);opacity:.7;padding:0 10px;margin:14px 0 4px;}
.tw-section:first-child{margin-top:0;}
.tw-nav-item{display:flex;align-items:center;gap:10px;min-height:42px;padding:0 10px;border-radius:7px;
text-decoration:none;color:var(--tw-ink);}
.tw-nav-item:hover{background:var(--tw-surf-low);}
.tw-nav-item.active{background:rgba(200,16,46,.1);color:var(--tw-red-dark);font-weight:600;}
/* The rail's glyphs are inline <svg> (js/icons.js), never a typed character, so the box is
   sized here and the drawing takes its colour from this rule rather than from an emoji font. */
.tw-nav-ico{width:20px;flex:none;color:var(--tw-ink-v);display:inline-flex;align-items:center;justify-content:center;}
.tw-nav-tag{margin-left:auto;font:700 8.5px/1 system-ui;letter-spacing:.06em;
  padding:3px 5px;border-radius:4px;background:rgba(200,16,46,.12);
  color:var(--tw-red-dark);white-space:nowrap;}
.tw-nav-item.active .tw-nav-ico{color:var(--tw-red-dark);}
/* The BD CRM group (#806): the row and its chevron on one line, BD's sections indented under it.
   The section list is hidden by its hidden attribute, and .tw-nav-sub.tw-shut, set with it, is the
   display:none that makes hidden hold whatever else styles the list (DESIGN.md: never hidden alone).
   A class, not an attribute selector (the phone-shell CSS resolver refuses those). So is the
   chevron's: it points right while shut and down while open. */
.tw-nav-grouprow{display:flex;align-items:center;gap:2px;}
.tw-nav-grouprow .tw-nav-item{flex:1;min-width:0;}
.tw-nav-chev{flex:none;width:32px;height:32px;border:none;background:none;color:var(--tw-ink-v);
cursor:pointer;border-radius:6px;display:inline-flex;align-items:center;justify-content:center;padding:0;}
.tw-nav-chev:hover{background:var(--tw-surf-low);}
.tw-nav-chev .tw-ico{transform:rotate(-90deg);transition:transform .15s ease;}
.tw-nav-chev.tw-open .tw-ico{transform:none;}
.tw-nav-sub{margin:2px 0 6px 20px;padding-left:10px;border-left:1px solid rgba(27,28,28,.1);}
.tw-nav-sub.tw-shut{display:none;}
.tw-bd-sec{display:flex;align-items:center;min-height:34px;padding:0 10px;border-radius:7px;
text-decoration:none;color:var(--tw-ink);font-size:13.5px;}
.tw-bd-sec:hover{background:var(--tw-surf-low);}
.tw-bd-sec.active{background:rgba(200,16,46,.1);color:var(--tw-red-dark);font-weight:600;}
.tw-bd-note{padding:6px 10px;font-size:12px;line-height:1.4;color:var(--tw-ink-v);}
.tw-user{display:flex;align-items:center;gap:10px;padding:8px;border-radius:9px;background:var(--tw-surf-low);
margin-top:10px;border-top:1px solid rgba(27,28,28,.05);}
.tw-avatar{width:34px;height:34px;border-radius:50%;color:#fff;
font-weight:800;font-size:12.5px;letter-spacing:.02em;display:flex;align-items:center;justify-content:center;flex:none;}
/* THE estimator/person chip, defined once here because this stylesheet is injected on
   every page. Colour rides inline (per person, from crm-core's colorOf) since the CSP
   forbids an inline <style> block. Any page that names a person uses this class, so one
   person looks identical on the CRM board, Projects, Analytics and the Bid Pipeline.

   NOTE: this whole stylesheet is a JS template literal, so it must never contain a
   backtick — one in a comment silently ends the string and the entire file stops parsing.
   That took auth.js out on staging once, and because auth.js is what mints the bearer
   token, every page then answered 401 with no clue as to why.

   vertical-align:middle, not a pixel offset: the chip is a fixed 20px riding in text that
   ranges from 11px (Bid Pipeline card foot) to 14px (drawer body), and an offset like
   -4px is an ABSOLUTE shift of the chip's own baseline — which, since align-items:center
   already parks the initials near the middle of the disc, sits low to begin with. Tuned
   once at one font-size it can only be right there; on the 12px "Estimator:" line it
   dropped the disc ~5px below the name's optical centre. middle is measured against the
   PARENT's x-height, so it re-centres itself at every size. */
.tw-av{display:inline-flex;align-items:center;justify-content:center;width:20px;height:20px;
border-radius:50%;margin-right:5px;flex:0 0 auto;font:800 9.5px/1 system-ui;letter-spacing:.02em;
color:#fff;vertical-align:middle;text-transform:uppercase;}
/* An inherited owner nobody actually chose. The "?" beside the name says so too — the
   dimming is reinforcement, never the only signal. */
.tw-av-dim{opacity:.5;}
.tw-userinfo{flex:1;min-width:0;}
.tw-userline{display:flex;align-items:center;gap:6px;}
.tw-username{font-size:13px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.tw-badge{font-size:9px;font-weight:700;letter-spacing:.04em;padding:2px 5px;border-radius:5px;white-space:nowrap;}
.tw-badge.super{background:var(--tw-red-dark);color:#fff;}
.tw-badge.admin{background:#264b8b;color:#fff;}
.tw-badge.user{background:var(--tw-surf-high);color:var(--tw-ink-v);}
.tw-useremail{font-size:11px;color:var(--tw-ink-v);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.tw-signout{border:none;background:none;color:var(--tw-ink-v);cursor:pointer;flex:none;padding:5px;border-radius:6px;
display:inline-flex;align-items:center;justify-content:center;}
.tw-signout:hover{background:var(--tw-surf-high);color:var(--tw-red-dark);}
#tw-burger{position:fixed;top:12px;left:12px;z-index:9996;width:44px;height:44px;border-radius:9px;
border:1px solid rgba(27,28,28,.12);background:#fff;color:var(--tw-ink);font-size:18px;cursor:pointer;
display:flex;align-items:center;justify-content:center;box-shadow:0 2px 8px rgba(0,0,0,.08);}
html.tw-nav-open #tw-burger{display:none;}
/* one-line header: [burger + brand] ......... [progress + bell] */
#tw-burger.tw-burger-inline{position:static;top:auto;left:auto;box-shadow:none;width:34px;height:34px;flex:none;}
.tw-hdr-left{display:flex;align-items:center;gap:12px;min-width:0;}
.tw-hdr-right{display:flex;align-items:center;gap:10px;flex-wrap:wrap;justify-content:flex-end;}
/* pointer-events as well as display: the scrim is the other half of the shut-drawer guarantee,
   and a stray display:block from anywhere would otherwise hand it every tap on the page. */
#tw-backdrop{display:none;pointer-events:none;position:fixed;inset:0;background:rgba(0,0,0,.4);z-index:9997;}
@media (min-width:768px){
  html.tw-nav-open body{margin-left:var(--tw-w);}
  #tw-backdrop{display:none !important;}
}
@media (max-width:767px){
  html.tw-nav-open #tw-backdrop{display:block;pointer-events:auto;}
  /* WIDER ON A PHONE, NOT NARROWER. 240px was chosen against a 1440px desktop where it is a rail
     beside the page; on a phone it is a modal sheet, and at 240 of 375 the long labels
     ("Notification Sending", "Items and Assemblies") truncate on the one screen where the label is
     all you have. min() keeps a strip of the page showing at every width this supports, so the
     sheet still reads as something laid OVER the page rather than as a new one. */
  #tw-sidebar{width:min(296px,86vw);}
  /* 44px is Apple's floor and 48 is Material's; a menu row is a whole-width target either way, so
     it takes the larger. Everything else in the chrome is a lone glyph and takes 44. The DESKTOP
     sizes are untouched - a mouse does not need this and the rail has no room for it. */
  .tw-nav-item{min-height:48px;}
  .tw-bd-sec{min-height:44px;}
  .tw-nav-chev{width:44px;height:44px;}
  #tw-burger,#tw-burger.tw-burger-inline{width:44px;height:44px;}
  .tw-collapse,.tw-signout,.tw-bell{min-width:44px;min-height:44px;display:inline-flex;
    align-items:center;justify-content:center;}
  /* WIDE CONTENT SCROLLS IN ITS OWN BOX AND STOPS THERE. Every one of these already had
     overflow-x:auto; what they lacked is the second half - a swipe that runs off the end of a
     table used to hand the gesture to the browser's back navigation, which on the Bid Pipeline
     means losing the board rather than reaching the last column. Named one by one, and deliberately
     WITHOUT the proposal editor's .word-canvas: that box scrolls in both axes and a rule aimed at
     the horizontal one is not the place to start changing how the editor handles gestures. */
  .tablewrap,.tw,.t12-wrap,.mx-scroll,.board,.boardwrap{
    overscroll-behavior-x:contain;-webkit-overflow-scrolling:touch;}
}
/* a page this account may not open. Centred in the content column, not the viewport, so the
   sidebar beside it still reads as the way out. */
.tw-refuse{display:flex;align-items:center;justify-content:center;min-height:82vh;padding:28px 20px;
box-sizing:border-box;font:400 14px/1.55 'Inter',system-ui,-apple-system,Segoe UI,Roboto,sans-serif;
color:var(--tw-ink);}
.tw-refuse-card{max-width:46ch;text-align:center;background:#fff;border:1px solid rgba(27,28,28,.12);
border-radius:14px;padding:30px 28px 26px;box-shadow:0 10px 30px rgba(0,0,0,.07);}
.tw-refuse-ico{line-height:1;margin-bottom:12px;color:var(--tw-ink-v);display:flex;justify-content:center;}
.tw-refuse-h{font-size:17px;font-weight:600;line-height:1.35;margin:0 0 8px;}
.tw-refuse-p{margin:0 0 18px;color:var(--tw-ink-v);}
.tw-refuse-go{display:inline-block;text-decoration:none;background:var(--tw-red);color:#fff;
font-weight:600;padding:9px 16px;border-radius:9px;}
.tw-refuse-go:hover{background:var(--tw-red-dark);}
/* fixed top bar (hosts the notification bell, right-aligned) */
#tw-topbar{position:fixed;top:0;left:0;right:0;height:52px;z-index:9995;background:#fff;
border-bottom:1px solid rgba(27,28,28,.1);display:flex;align-items:center;justify-content:flex-end;
padding:0 18px;box-sizing:border-box;}
@media (min-width:768px){ html.tw-nav-open #tw-topbar{left:var(--tw-w);} }
/* clear the burger: it is fixed at left:12px and 44px wide since the phone pass, so 64 is 12+44+8 */
@media (max-width:767px){ #tw-topbar{padding-left:64px;} }
/* notification bell + dropdown */
.tw-bell{position:relative;border:none;background:none;color:var(--tw-ink-v);
font-size:18px;cursor:pointer;padding:5px 6px;border-radius:8px;line-height:1;}
.tw-bell:hover{background:var(--tw-surf-low);color:var(--tw-red-dark);}
.tw-bell-badge{position:absolute;top:-1px;right:-1px;min-width:16px;height:16px;padding:0 3px;
border-radius:8px;background:var(--tw-red);color:#fff;font:700 9px/16px system-ui;text-align:center;box-sizing:border-box;}
#tw-notif-backdrop{position:fixed;inset:0;z-index:10000;background:transparent;}
#tw-notif-panel{position:fixed;top:58px;right:16px;left:auto;width:min(340px,calc(100vw - 28px));max-height:72vh;
overflow-y:auto;background:#fff;border:1px solid rgba(27,28,28,.12);border-radius:12px;
box-shadow:0 16px 44px rgba(0,0,0,.22);z-index:10001;color:var(--tw-ink);
font:400 13px/1.45 'Inter',system-ui,-apple-system,Segoe UI,Roboto,sans-serif;}
.tw-notif-head{display:flex;align-items:center;justify-content:space-between;padding:12px 14px;
font-weight:700;font-size:14px;border-bottom:1px solid rgba(27,28,28,.08);position:sticky;top:0;background:#fff;}
.tw-notif-views{display:inline-flex;gap:2px;margin-left:auto;margin-right:8px;padding:2px;
border-radius:8px;background:var(--tw-surf-low);}
.tw-notif-view{border:none;background:none;cursor:pointer;color:var(--tw-ink-v);border-radius:6px;
font:600 11px/1.2 'Inter',system-ui,-apple-system,Segoe UI,Roboto,sans-serif;padding:6px 9px;min-height:28px;}
.tw-notif-view.is-on{background:#fff;color:var(--tw-ink);box-shadow:0 1px 2px rgba(27,28,28,.12);}
.tw-notif-view:focus-visible{outline:2px solid var(--tw-red);outline-offset:1px;}
.tw-notif-close{border:none;background:none;font-size:18px;line-height:1;cursor:pointer;color:var(--tw-ink-v);padding:0 4px;border-radius:6px;}
.tw-notif-close:hover{background:var(--tw-surf-low);}
.tw-notif-list{padding:6px;}
.tw-notif-empty{padding:26px 14px;text-align:center;color:var(--tw-ink-v);}
.tw-notif-source{display:flex;gap:8px;align-items:flex-start;margin:2px 2px 6px;padding:9px 10px;
border-radius:9px;background:var(--tw-surf-low);border-left:3px solid var(--tw-warn);
color:var(--tw-ink);font-size:12px;line-height:1.4;}
.tw-notif-source-ico{flex:none;display:inline-flex;padding-top:1px;color:var(--tw-ink-v);}
.tw-notif-item{display:flex;gap:10px;align-items:flex-start;padding:10px;border-radius:9px;text-decoration:none;color:var(--tw-ink);}
.tw-notif-item:hover{background:var(--tw-surf-low);}
.tw-notif-ico{line-height:1;flex:none;width:18px;color:var(--tw-ink-v);display:inline-flex;align-items:center;justify-content:center;padding-top:2px;}
.tw-notif-main{flex:1;min-width:0;display:flex;flex-direction:column;gap:1px;}
.tw-notif-title{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}
.tw-notif-body{color:var(--tw-ink-v);font-size:12px;}
.tw-notif-time{color:var(--tw-ink-v);font-size:11px;flex:none;white-space:nowrap;padding-top:1px;}
.tw-notif-item.sev-high .tw-notif-title{color:var(--tw-red-dark);}
/* Deadline rows used to say their urgency with a coloured emoji circle - red, orange, yellow,
   white. The glyph is one drawn clock now and the SEVERITY is what colours it, which is the
   same information out of the stylesheet that already owns severity. */
.tw-notif-item.sev-high .tw-notif-ico{color:var(--tw-red-dark);}
.tw-notif-item.sev-medium .tw-notif-ico{color:var(--tw-warn);}
.tw-notif-item.sev-low .tw-notif-ico{opacity:.5;}
/* each person's own cards (#969): unread is bold with a dot, every card has Mark read and Dismiss,
   and the list is grouped Today / Yesterday / Earlier */
.tw-notif-group{padding:10px 10px 4px;font-size:11px;font-weight:700;letter-spacing:.04em;
text-transform:uppercase;color:var(--tw-ink-v);}
.tw-notif-card{border-radius:9px;}
.tw-notif-card .tw-notif-title{font-weight:500;}
.tw-notif-card.is-unread .tw-notif-title{font-weight:700;}
.tw-notif-card.is-unread .tw-notif-item{background:rgba(200,16,46,.04);}
.tw-notif-more{color:var(--tw-ink-v);font-size:11px;}
.tw-notif-test{display:inline-block;margin-left:4px;padding:0 5px;border-radius:4px;font-size:10px;
font-weight:700;background:var(--tw-surf-high);color:var(--tw-ink-v);vertical-align:1px;}
.tw-notif-acts{display:flex;gap:6px;justify-content:flex-end;padding:0 10px 8px 38px;}
.tw-notif-read,.tw-notif-dismiss,.tw-notif-handled{border:none;background:none;cursor:pointer;color:var(--tw-ink-v);
font:600 11px/1.2 'Inter',system-ui,-apple-system,Segoe UI,Roboto,sans-serif;padding:6px 8px;border-radius:6px;min-height:28px;}
.tw-notif-read:hover,.tw-notif-dismiss:hover,.tw-notif-handled:hover{background:var(--tw-surf-low);color:var(--tw-red-dark);}
.tw-notif-handled{color:var(--tw-red-dark);}
.tw-notif-read:focus-visible,.tw-notif-dismiss:focus-visible,.tw-notif-handled:focus-visible,.tw-notif-item:focus-visible{
outline:2px solid var(--tw-red);outline-offset:1px;}
/* the panel's buttons sit a few pixels apart: 44px on a phone, after the rules above so it wins */
@media (max-width:767px){
.tw-notif-view,.tw-notif-read,.tw-notif-dismiss,.tw-notif-handled,.tw-notif-close{min-height:44px;}
.tw-notif-close{min-width:44px;}
}
/* Urgent (#971): an unread Urgent card is pinned in its own group above Today, and red */
.tw-notif-group-urgent{color:var(--tw-red-dark);}
.tw-notif-card.is-pinned{border-left:3px solid var(--tw-red);border-radius:0 9px 9px 0;}
.tw-notif-card.is-pinned .tw-notif-item{background:rgba(200,16,46,.07);}
.tw-notif-card.is-pinned .tw-notif-title,.tw-notif-card.is-pinned .tw-notif-ico{color:var(--tw-red-dark);}
/* the Urgent pop-up, bottom right: one at a time, it stays until Open or Close is pressed. The live
   region inside is always laid out (never display:none), so a screen reader hears each new item. */
#tw-urgent{position:fixed;right:16px;bottom:16px;z-index:9990;width:min(360px,calc(100vw - 28px));
pointer-events:none;font:400 13px/1.4 'Inter',system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:var(--tw-ink);}
#tw-urgent.is-on{pointer-events:auto;background:#fff;border:1px solid rgba(27,28,28,.12);
border-left:4px solid var(--tw-red);border-radius:11px;padding:12px 12px 10px 13px;
box-shadow:0 12px 34px rgba(0,0,0,.20);}
.tw-urgent-live{display:flex;flex-direction:column;gap:2px;min-width:0;}
.tw-urgent-kicker{font-size:11px;font-weight:700;letter-spacing:.04em;text-transform:uppercase;color:var(--tw-red-dark);}
.tw-urgent-title{font-weight:600;color:var(--tw-red-dark);overflow-wrap:anywhere;}
.tw-urgent-body{color:var(--tw-ink-v);font-size:12px;overflow-wrap:anywhere;}
.tw-urgent-time,.tw-urgent-more{color:var(--tw-ink-v);font-size:11px;}
.tw-urgent-more{font-weight:600;}
/* display only while a pop-up shows: a class display rule on its own would beat the hidden attribute */
#tw-urgent.is-on .tw-urgent-acts{display:flex;gap:8px;justify-content:flex-end;margin-top:8px;}
.tw-urgent-open,.tw-urgent-close{border:1px solid rgba(27,28,28,.16);background:#fff;color:var(--tw-ink);
cursor:pointer;border-radius:8px;padding:6px 14px;font-family:inherit;font-size:13px;font-weight:600;line-height:1.2;min-height:32px;}
.tw-urgent-open{background:var(--tw-red);border-color:var(--tw-red);color:#fff;}
.tw-urgent-open:hover{background:var(--tw-red-dark);border-color:var(--tw-red-dark);}
.tw-urgent-close:hover{background:var(--tw-surf-low);}
.tw-urgent-open:focus-visible,.tw-urgent-close:focus-visible{outline:2px solid var(--tw-red-dark);outline-offset:2px;}
@media (max-width:767px){#tw-urgent{left:12px;right:12px;bottom:12px;width:auto;}
.tw-urgent-open,.tw-urgent-close{min-height:44px;min-width:44px;}}`;
    const style = document.createElement("style");
    style.id = "tw-sidebar-css"; style.textContent = css;
    document.head.appendChild(style);
  }

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, c =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  /** The one place a notification's link is let through, or "" when it is not.
   *
   *  Followed only when it stays on this site: a path from the root ("/crm.html", "/?d=..&edit=1")
   *  or an https URL on our own origin. The one off-site link the bell has ever carried is the
   *  "Filed to Dropbox" item's folder share link, so https on Dropbox's own host is kept too.
   *  Everything else -- javascript:, data:, a protocol-relative "//host", a "/\host" or a tab
   *  the URL parser strips back into "//" -- is dropped. The path is resolved, not just read, so
   *  the check is the browser's own idea of where the link goes. */
  function safeNotifLink(link) {
    const s = String(link == null ? "" : link);
    let u;
    if (/^\/(?![\/\\])/.test(s)) {
      try { u = new URL(s, location.origin); } catch (e) { return ""; }
      return u.origin === location.origin ? s : "";
    }
    try { u = new URL(s); } catch (e) { return ""; }
    if (u.protocol !== "https:") return "";
    if (u.origin === location.origin) return u.href;
    if (u.hostname === "www.dropbox.com" || u.hostname === "dropbox.com") return u.href;
    return "";
  }

  function showFatal(msg) {
    const d = document.createElement("div");
    d.style.cssText = "position:fixed;inset:0;z-index:99999;background:#111;color:#eee;display:flex;" +
      "align-items:center;justify-content:center;text-align:center;padding:24px;font:500 15px system-ui;";
    d.innerHTML = esc(msg);
    document.body.appendChild(d);
  }

  function showLoginError(msg) {
    const e = document.getElementById("login-error");
    if (e) { e.textContent = msg; e.style.display = "block"; }
  }

  window.TWAuth.ready = init();
})();
