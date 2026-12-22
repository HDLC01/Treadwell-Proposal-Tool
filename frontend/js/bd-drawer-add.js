/* Add to BD on a sent project's drawer (#1031, spec #1022), on both boards: Direct Projects (/portal.html)
 * and GC Projects (/gc-projects.html, the same page).
 *
 * THE HEAD ACTION. portal.js asks headHtml(pid, project) for the drawer's head on a SENT project that is
 * not a Test one and whose customer has it (not waiting for the project's one scope email); the button
 * sits left of the Gmail buttons, so Gmail stays immediately left of the close X. It shows only to a
 * person whose BD login has `review_potential` (salesperson, assistant, admins: never a BD manager,
 * decided 13), read from the shared /api/bd/me answer auth.js fetches (TWAuth.bdMe), asked once per page
 * and only when a sent drawer first opens. Until it answers the span is empty; it is filled in place
 * (#bda-head) when it does. A tool user with no BD login (403), BD switched off (503) or no answer gets
 * no button.
 *
 * THE POP-UP lists everyone the proposal went to, in the portal's order, from
 * GET /api/bd/review/candidates?project_id=<id> (an id in the address, never an email), each with their BD
 * state in words, never colour alone:
 *   In BD                 a link to their BD contact's page
 *   Added by <name>       the date, and a link to the contact Add made
 *   Not a BD contact      who set them aside, and Move back
 *   Not a person          a relay, no-reply or Treadwell address: no button
 *   ready to add          the name and the company, editable, then Add to BD and Not a BD contact
 *   at an Archived account (#1029, `archived_account`): the note "<Company> is archived in BD" and, in
 *                         place of Add to BD, "Restore <Company> first", a link to BD's Archived tab opened
 *                         on the account, for its owner and BD admins only (BD's own rule, bd-shared.js
 *                         mayArchiveCompany); the boxes and Not a BD contact stay (spec decision 1 replaces
 *                         Add only). A person who is a BD contact there (`archived_contact`) reads "Archived
 *                         in BD" and never gets Add. For a new person there, typing a company that is not
 *                         the archived one redraws the row's buttons in place with Add (the drawer has no
 *                         Save; Add saves the typed company first, and the server still refuses an
 *                         archived one)
 * It works on a sent project of any age (decided 8). Every press calls the Potential BD Contacts page's
 * own routes (docs/bd/api-contract.md) with the email in the BODY and the drawer's project id beside it,
 * so a decision here is the page's: an add shows there as Added by the person who pressed it. Add saves a
 * changed name or company first (POST .../edit, only what changed), then adds (POST .../add). An admin's
 * and an assistant's pop-up picks the owner (from GET /api/bd/users; an admin's lists "Me (<name>)" first),
 * starting for both on the first active salesperson by lowest id, as the page's does (#1090, spec #1089
 * open question 1: an admin's used to start on themselves). With no salesperson an assistant is told Add
 * is off; an admin's picker says "No salesperson" and Add stays off until they pick "Me" on purpose. A
 * salesperson owns what they add. One press at a time;
 * after each the list is read again, so it shows what is true now, and a line (role="status") says what
 * the press came to, in the page's words (a possible duplicate, where Move back took someone), or the
 * server's when it refused. A changed name or company is saved first for Not a BD contact too, so the
 * Not added snapshot keeps what was typed. While a press is out focus sits on that line ("Saving…"); a
 * refused field's words are focused and read out (role="alert") on its row.
 *
 * The pop-up is appended to the page's body, outside the drawer, so the drawer's 12-second repaint never
 * touches what is typed in it. Tab stays inside it. The X, Close, Escape and a press on the backdrop
 * close it, and focus goes back to the head's Add to BD. Escape closes the pop-up only (a capture
 * listener, before portal.js's own Escape closes the drawer). Styling is classes only (.bda-*, the page's
 * .btn, .inv-*, .co-f), never a style attribute or an inline handler (the nginx CSP). Every value is
 * escaped. Nothing here logs.
 */
(function (root) {
  "use strict";

  const LIST = "/api/bd/review/candidates";
  const ROUTE = { add: LIST + "/add", edit: LIST + "/edit", "set-aside": LIST + "/set-aside",
                  "move-back": LIST + "/move-back" };
  const USERS = "/api/bd/users?limit=500";     // every active login on one page (the route's largest)
  const HEAD_ID = "bda-head";
  const POP_ID = "bda-pop";
  const MSG_ID = "bda-msg";
  const ADMIN_ROLES = ["admin", "super_admin"];
  const NOTES = {
    stale: "The proposal list can't be reached right now, so this may be out of date.",
    offline: "The proposal list can't be reached right now. Try again in a minute.",
  };
  const NO_SELLERS = "The list of salespeople can't be loaded, so Add to BD is off. Close this and try again.";
  const NOBODY_SELLS = "No salesperson to own them, so Add to BD is off. An admin can add a salesperson in BD.";
  const ROW_MSG_ID = "bda-row-msg";
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const LIMIT = 200;   // the longest name and company the server takes (bd/routers/potential_contacts.py)

  function esc(s) {
    return String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function trim(s) { return String(s == null ? "" : s).replace(/\s+/g, " ").trim(); }
  /** "Nov 3" from an ISO timestamp the server sends in Central time (its own date, no clock maths). */
  function day(iso) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ""));
    return m ? MONTHS[Number(m[2]) - 1] + " " + Number(m[3]) : "";
  }
  /** The words a refusal says: the fields that need fixing, else the server's own sentence. */
  function refusal(body, fallback) {
    if (body && body.fields && typeof body.fields === "object") {
      const words = Object.keys(body.fields).map((k) => body.fields[k]).filter((s) => typeof s === "string");
      if (words.length) return words.join(" ");
    }
    return (body && typeof body.message === "string" && body.message) || fallback;
  }

  function create(env) {
    let me = null;          // /api/bd/me's {user, can} once it answered ok, else null
    let asked = false;
    let pop = null;         // the open pop-up: {pid, project, box, items, freshness, loaded, busy, says, rows, typed}
    let sellers = null;     // the owner picker's people (null: not asked, or not needed)
    let sellersFailed = false;
    let owner = null;       // the picked owner's id

    const headers = (extra) => Object.assign({}, extra || {}, env.authHeaders());
    const byId = (id) => (env.document && env.document.getElementById ? env.document.getElementById(id) : null);
    const may = () => !!(me && me.can && me.can.review_potential === true);
    const isAdmin = () => !!(me && me.user && ADMIN_ROLES.indexOf(me.user.role) !== -1);
    const picksOwner = () => may() && (isAdmin() || (me.user && me.user.role === "assistant"));

    function ask() {
      if (asked) return;
      asked = true;
      Promise.resolve()
        .then(() => env.bdMe())
        .then((res) => {
          const b = res && res.body;
          if (res && res.status >= 200 && res.status < 300 && b && b.ok) me = { user: b.user || null, can: b.can || {} };
          paintHead();
        })
        .catch(() => { /* no answer: no button */ });
    }

    function headInner() {
      return may() ? '<button type="button" class="btn btn-s btn-o bda-open" data-bda-act="open"' +
        ' aria-haspopup="dialog" title="Add the people this proposal went to as BD contacts">Add to BD</button>' : "";
    }

    /** The head's action for the project `pid`: a span that is always drawn (empty without the right), so
     *  the answer from /api/bd/me can fill it in place. */
    function headHtml(pid, project) {
      ask();
      return '<span class="bda-head" id="' + HEAD_ID + '" data-bda-pid="' + esc(pid == null ? "" : pid) + '"' +
        (project ? ' data-bda-project="' + esc(project) + '"' : "") + ">" + headInner() + "</span>";
    }

    function paintHead() {
      const el = byId(HEAD_ID);
      if (el) el.innerHTML = headInner();
    }

    // ── the pop-up ─────────────────────────────────────────────────────────────────────────────────
    const STATE_WORDS = { in_bd: "In BD", added: "Added", not_a_bd_contact: "Not a BD contact",
                          not_a_person: "Not a person", to_review: "Not in BD yet" };

    function stateChip(p) {
      // a BD contact at an Archived account is in BD, asleep: not "Not in BD yet" (#1029)
      const words = asleepOf(p) && p.archived_contact ? "Archived in BD" : STATE_WORDS[p.state] || "";
      return '<span class="bda-chip bda-s-' + esc(p.state) + '">' + esc(words) + "</span>";
    }

    function contactLink(p, words) {
      const id = p.contact && p.contact.id;
      if (id == null || !/^\d+$/.test(String(id))) return "";
      return '<a class="bda-link" href="/bd/contact.html?id=' + encodeURIComponent(String(id)) +
        '" target="_blank" rel="noopener">' + esc(words) + "</a>";
    }

    /** The Archived account a ready-to-add person is at (#1029), or null. */
    function asleepOf(p) {
      const a = p && p.state === "to_review" ? p.archived_account : null;
      return a && a.id != null && /^\d+$/.test(String(a.id)) ? a : null;
    }

    /** "Restore <Company> first" (#1029): a link to BD's Archived tab, opened on the account, for its owner
     *  and BD admins (can.archive_company, then an admin or the owner); "" for everyone else, who read the
     *  note alone. A copy of bd-shared.js mayArchiveCompany, which this page does not load: keep the two
     *  alike (tests/test_bd_drawer_add_js.py's archived tests guard this one). */
    function restoreHtml(a) {
      const can = (me && me.can) || {};
      const mine = !!(a.owner && a.owner.id != null && me && me.user && a.owner.id === me.user.id);
      if (can.archive_company !== true || !(can.admin === true || mine)) return "";
      return '<a class="btn btn-s btn-o bda-restore" href="/bd/contacts.html?tab=archived&amp;company=' +
        encodeURIComponent(String(a.id)) + '" target="_blank" rel="noopener">' +
        esc("Restore " + (trim(a.name) || "the company") + " first") + "</a>";
    }

    function typedOf(p, field) {
      const t = pop.typed[p.email];
      return t && Object.prototype.hasOwnProperty.call(t, field) ? t[field] : (p[field] == null ? "" : p[field]);
    }

    /** No Add to BD on this row (#1029): a BD contact at an Archived account, whatever is typed, or a new
     *  person there while the Company box still names the archived account. */
    function addBlocked(p) {
      const a = asleepOf(p);
      if (!a) return false;
      if (p.archived_contact) return true;
      const typed = trim(typedOf(p, "company")).toLowerCase();
      return !typed || typed === trim(p.company).toLowerCase() || typed === trim(a.name).toLowerCase();
    }

    /** A ready-to-add row's buttons: Add to BD (or "Restore <Company> first" in its place) and Not a BD
     *  contact. Redrawn in place (#bda-acts-<i>) when the typed company changes whether Add is there. */
    function actsInner(p, i) {
      const busy = pop.busy ? " disabled" : "";
      const who = p.name || p.email;
      const noAdd = picksOwner() && owner == null;
      return (addBlocked(p) ? restoreHtml(asleepOf(p))
        : '<button type="button" class="btn btn-p" data-bda-act="add" data-bda-i="' + i +
          '" aria-label="' + esc("Add " + who + " to BD") + '"' + (busy || (noAdd ? " disabled" : "")) +
          ">Add to BD</button>") +
        '<button type="button" class="btn btn-s btn-o" data-bda-act="set-aside" data-bda-i="' + i +
        '" aria-label="' + esc("Mark " + who + " as not a BD contact") + '"' + busy +
        ">Not a BD contact</button>";
    }

    function rowHtml(p, i) {
      const busy = pop.busy ? " disabled" : "";
      const who = p.name || p.email;
      const says = pop.rows[p.email];
      let html = '<li class="bda-row bda-row-' + esc(p.state) + '">' +
        '<div class="bda-top"><div class="bda-who"><span class="bda-name">' + esc(who) + "</span>" +
        (p.name ? '<span class="bda-email">' + esc(p.email) + "</span>" : "") + "</div>" + stateChip(p) + "</div>";
      if (p.state === "in_bd") {
        const name = p.contact && p.contact.name;
        html += '<p class="note bda-line">Already a BD contact' + (name ? ": " + esc(name) : "") + ". " +
          contactLink(p, "Open in BD") + "</p>";
      } else if (p.state === "added") {
        const by = p.added_by && p.added_by.name;
        html += '<p class="note bda-line">' + (p.added_as === "maintenance" ? "Added as maintenance by " : "Added by ") +
          esc(by || "someone") + (day(p.decided_at) ? " · " +
          esc(day(p.decided_at)) : "") + ". " + contactLink(p, "Open in BD") + "</p>";
      } else if (p.state === "not_a_bd_contact") {
        const by = p.set_aside_by && p.set_aside_by.name;
        html += '<p class="note bda-line">Set aside by ' + esc(by || "someone") + (day(p.decided_at) ? " · " +
          esc(day(p.decided_at)) : "") + ".</p>" +
          '<div class="bda-acts"><button type="button" class="btn btn-s btn-o" data-bda-act="move-back"' +
          ' data-bda-i="' + i + '" aria-label="' + esc("Move back " + who + " to To review") + '"' + busy +
          ">Move back</button></div>";
      } else if (p.state === "not_a_person") {
        html += '<p class="note bda-line">A relay, no-reply or Treadwell address, so it is never a BD contact.</p>';
      } else if (p.state === "to_review") {
        html += '<div class="bda-fields">' +
          '<label class="inv-f co-f"><span>Name</span><input type="text" data-bda-i="' + i +
          '" data-bda-field="name" maxlength="' + LIMIT + '" autocomplete="off" value="' + esc(typedOf(p, "name")) +
          '"' + busy + "></label>" +
          '<label class="inv-f co-f"><span>Company</span><input type="text" data-bda-i="' + i +
          '" data-bda-field="company" maxlength="' + LIMIT + '" autocomplete="off" value="' +
          esc(typedOf(p, "company")) + '"' + busy + "></label></div>" +
          (p.company_note ? '<p class="note bda-line">' + esc(p.company_note) + "</p>" : "") +
          '<div class="bda-acts" id="bda-acts-' + i + '">' + actsInner(p, i) + "</div>";
      }
      if (says) {
        html += '<p class="note gm-warn bda-row-msg" id="' + ROW_MSG_ID + '" role="alert" tabindex="-1">' +
          esc(says) + "</p>";
      }
      return html + "</li>";
    }

    function ownerHtml() {
      if (!picksOwner()) return "";
      if (sellersFailed && !isAdmin()) return '<p class="note gm-warn bda-line">' + esc(NO_SELLERS) + "</p>";
      if (!isAdmin() && !(sellers || []).length) return '<p class="note gm-warn bda-line">' + esc(NOBODY_SELLS) + "</p>";
      const choices = [];
      if (isAdmin()) choices.push({ id: me.user.id, name: "Me (" + (me.user.name || "you") + ")" });
      (sellers || []).forEach((u) => { if (!isAdmin() || u.id !== me.user.id) choices.push(u); });
      // An admin with nobody picked (no salesperson, or they did not load): the picker says so first rather
      // than showing "Me" as if it were picked, and Add stays off until they pick.
      const none = owner == null ? '<option value="" selected>' +
        esc(sellersFailed ? "Couldn't load salespeople" : "No salesperson") + "</option>" : "";
      return '<label class="inv-f co-f bda-owner"><span>Owner of the people you add</span>' +
        '<select id="bda-owner" data-bda-owner="1"' + (pop.busy ? " disabled" : "") + ">" + none +
        choices.map((u) => '<option value="' + esc(u.id) + '"' + (u.id === owner ? " selected" : "") + ">" +
          esc(u.name) + "</option>").join("") + "</select></label>";
    }

    function bodyHtml() {
      const items = pop.items || [];
      let list;
      if (!pop.loaded) list = '<p class="note bda-line">Loading…</p>';
      else if (!items.length) {
        list = '<p class="note bda-line">' + esc(pop.freshness === "offline" ? NOTES.offline
          : "Nobody to list: this proposal has no recipients we can read.") + "</p>";
      } else list = '<ul class="bda-list">' + items.map(rowHtml).join("") + "</ul>";
      const note = pop.loaded && pop.freshness === "stale" ? '<p class="note bda-line">' + esc(NOTES.stale) + "</p>" : "";
      const says = pop.says;
      return '<div class="inv-dlg bda-dlg" role="dialog" aria-modal="true" aria-labelledby="bda-title">' +
        '<div class="bda-h"><div class="inv-h" id="bda-title">Add to BD</div>' +
        '<button type="button" class="dclose bda-x" data-bda-act="close" aria-label="Close">&times;</button></div>' +
        '<p class="inv-sub">Everyone <strong>' + esc(pop.project || "this proposal") + "</strong> went to, and " +
        "where they stand in BD. A choice here is the same as on Potential BD Contacts.</p>" +
        ownerHtml() + note +
        '<p class="note gm-msg bda-msg' + (says ? ({ ok: " gm-ok", warn: " gm-warn" }[says.tone] || "") : "") + '" id="' +
        MSG_ID + '" role="status" tabindex="-1">' + esc(says ? says.text : "") + "</p>" + list +
        '<div class="inv-act"><a class="btn btn-s btn-o bda-page" href="/bd/review.html">Potential BD Contacts</a>' +
        '<button type="button" class="btn btn-s btn-o" data-bda-act="close">Close</button></div></div>';
    }

    function render() {
      if (pop && pop.box) pop.box.innerHTML = bodyHtml();
    }

    async function getJson(url, opts) {
      let r = null, body = null;
      try {
        r = await env.fetch(env.base() + url, opts);
        body = await r.json().catch(() => null);
      } catch (e) {
        r = null;
      }
      return { r, body };
    }

    async function load(mine) {
      const { r, body } = await getJson(LIST + "?project_id=" + encodeURIComponent(mine.pid), { headers: headers() });
      if (pop !== mine) return;
      mine.loaded = true;
      if (r && r.ok && body && Array.isArray(body.items)) {
        mine.items = body.items;
        mine.freshness = typeof body.freshness === "string" ? body.freshness : "live";
      } else {
        mine.items = [];
        mine.freshness = "live";
        mine.says = { text: r ? refusal(body, "Couldn't load the people on this proposal.")
          : "Can't reach the server. Check your connection and try again.", tone: "warn" };
      }
      render();
    }

    async function loadSellers() {
      if (!picksOwner() || sellers !== null) return;
      const { r, body } = await getJson(USERS, { headers: headers() });
      if (r && r.ok && body && Array.isArray(body.items)) {
        sellers = body.items.filter((u) => u && u.role === "salesperson")
          .sort((a, b) => String(a.name || "").localeCompare(String(b.name || "")));
        sellersFailed = false;
      } else {
        sellers = [];
        sellersFailed = true;
      }
      if (owner == null) {
        // the first active salesperson by id, for an admin too (#1090): the server's rule for no owner named
        const ids = sellers.map((u) => u.id).sort((a, b) => a - b);
        owner = ids.length ? ids[0] : null;
      }
    }

    /** Open the pop-up for the project `pid` (its name, `project`, for the heading). */
    async function open(pid, project) {
      if (!may() || !env.document || !env.document.createElement || !env.document.body) return;
      close(true);
      const box = env.document.createElement("div");
      box.className = "inv-ov bda-pop";
      box.id = POP_ID;
      const mine = { pid: String(pid), project: project || "", box, items: [], freshness: "live", loaded: false,
                     busy: false, says: null, rows: {}, typed: {} };
      pop = mine;
      render();
      env.document.body.appendChild(box);
      await loadSellers();
      if (pop !== mine) return;
      await load(mine);
      const first = box.querySelector ? box.querySelector("input, button") : null;
      if (first && first.focus) first.focus();
    }

    /** Close the pop-up; focus goes back to the head's Add to BD (found again: the drawer's repaint
     *  replaces it), unless `quiet` (another pop-up is opening). */
    function close(quiet) {
      if (!pop) return;
      const box = pop.box;
      pop = null;
      if (box && box.parentNode && box.parentNode.removeChild) box.parentNode.removeChild(box);
      else if (box && box.remove) box.remove();
      if (quiet === true) return;
      const head = byId(HEAD_ID);
      const opener = head && head.querySelector ? head.querySelector(".bda-open") : null;
      if (opener && opener.focus) opener.focus();
    }

    function focusId(id) {
      const el = byId(id);
      if (el && el.focus) el.focus();
    }

    async function post(kind, body) {
      return getJson(ROUTE[kind], { method: "POST", headers: headers({ "Content-Type": "application/json" }),
                                    body: JSON.stringify(body) });
    }

    /** What a press came to, in the page's words (frontend/bd/js/bd-review.js): a possible duplicate, and
     *  where Move back took the person (the page's To review, BD, or nowhere until a new proposal). */
    const DONE = {
      // The route follows the account's kind (#1091): at a Maintenance account the person is added as one.
      add: (who, res) => "Added " + who + (res && res.item && res.item.added_as === "maintenance"
        ? " as maintenance." : " to BD.") + ((res && res.possible_duplicates || []).length
        ? " They may be a duplicate: check their contact page." : ""),
      "set-aside": (who) => who + " is set aside: not a BD contact.",
      "move-back": (who, res) => {
        if (!res || res.listed !== false) return "Moved " + who + " back to To review.";
        if (res.in_bd) return "Moved " + who + " back. They're in BD now, so they won't show on To review.";
        return "Moved " + who + " back. They'll show on To review " +
          (res.freshness === "offline" ? "when the proposal list is back." : "with their next proposal.");
      },
    };

    /** A press on a row: Add or Not a BD contact (a changed name or company saved first), or Move back. */
    async function act(kind, i) {
      const mine = pop;
      if (!mine || mine.busy || !ROUTE[kind]) return;
      const p = mine.items[i];
      if (!p) return;
      if (kind === "add" && (addBlocked(p) || (picksOwner() && owner == null))) return;
      mine.busy = true;
      mine.says = { text: "Saving…", tone: "busy" };
      delete mine.rows[p.email];
      render();
      focusId(MSG_ID);                 // the pressed button is redrawn: focus waits on the status line
      const base = { email: p.email, project_id: mine.pid };
      let who = p.name || p.email;
      let failed = null;
      if (kind === "add" || kind === "set-aside") {
        const changes = {};
        ["name", "company"].forEach((f) => {
          const now = trim(typedOf(p, f));
          if (now !== trim(p[f])) changes[f] = now || null;
        });
        if (changes.name) who = changes.name;
        if (Object.keys(changes).length) {
          const saved = await post("edit", Object.assign({}, base, changes));
          if (!(saved.r && saved.r.ok)) failed = saved;
        }
      }
      let done = failed;
      if (!failed) {
        const body = kind === "add" && picksOwner() ? Object.assign({}, base, { owner_id: owner }) : base;
        done = await post(kind, body);
      }
      if (pop !== mine) return;
      mine.busy = false;
      const ok = done.r && done.r.ok;
      if (ok) {
        delete mine.typed[p.email];
        mine.says = { text: DONE[kind](who, done.body), tone: "ok" };
      } else if (done.r && done.r.status === 400) {
        mine.says = null;
        mine.rows[p.email] = refusal(done.body, "Couldn't save that.");          // kept: what was typed stays
        render();
        focusId(ROW_MSG_ID);           // read out, and the next Tab is the row's own boxes
        return;
      } else {
        mine.says = { text: done.r ? refusal(done.body, "Something went wrong.") :
          "Can't reach the server. Check your connection and try again.", tone: "warn" };
      }
      await load(mine);
      focusId(MSG_ID);
    }

    /** What is typed in a row's boxes (kept across every redraw), and the owner picker's choice. */
    function onInput(e) {
      const t = e && e.target;
      if (!t || !t.dataset || !pop) return;
      if (t.dataset.bdaOwner) {
        const had = owner != null;
        const id = t.value === "" || t.value == null ? NaN : Number(t.value);
        owner = Number.isFinite(id) ? id : null;
        // Add follows whether anyone is picked (an admin with no salesperson picking "Me"): only the rows'
        // buttons are redrawn, so the picker keeps its focus
        if (had !== (owner != null)) {
          (pop.items || []).forEach((p, i) => {
            const acts = p.state === "to_review" ? byId("bda-acts-" + i) : null;
            if (acts) acts.innerHTML = actsInner(p, i);
          });
        }
        return;
      }
      const p = pop.items[Number(t.dataset.bdaI)];
      const field = t.dataset.bdaField;
      if (!p || (field !== "name" && field !== "company")) return;
      const before = addBlocked(p);
      (pop.typed[p.email] = pop.typed[p.email] || {})[field] = String(t.value == null ? "" : t.value);
      if (asleepOf(p) && addBlocked(p) !== before) {
        // a new person at an Archived account given another company, or the archived one back (#1029): only
        // the buttons are redrawn, so the box being typed in keeps its focus
        const acts = byId("bda-acts-" + t.dataset.bdaI);
        if (acts) acts.innerHTML = actsInner(p, Number(t.dataset.bdaI));
      }
    }

    /** The one listener: a press on the head's button or on anything the pop-up drew. */
    function onClick(e) {
      if (pop && e && e.target && e.target === pop.box) return close();     // the backdrop, not the card
      const b = e && e.target && e.target.closest ? e.target.closest("[data-bda-act]") : null;
      if (!b) return undefined;
      const kind = b.dataset.bdaAct;
      if (kind === "close") return close();
      if (kind === "open") {
        const head = b.closest("[data-bda-pid]");
        return open(head ? head.dataset.bdaPid : "", head ? head.dataset.bdaProject : "");
      }
      return act(kind, Number(b.dataset.bdaI));
    }

    /** Escape closes the pop-up, and only the pop-up (the drawer behind it stays open). Tab stays in
     *  the pop-up: from its last control to its first, Shift+Tab the other way, and back in when focus
     *  is outside it. */
    function onKey(e) {
      if (!pop || !e) return;
      if (e.key === "Escape") {
        if (e.stopPropagation) e.stopPropagation();
        close();
        return;
      }
      if (e.key !== "Tab" || !pop.box || !pop.box.querySelectorAll) return;
      const all = Array.prototype.filter.call(
        pop.box.querySelectorAll("button, input, select, a[href], [tabindex]:not([tabindex='-1'])"),
        (el) => !el.disabled);
      if (!all.length) return;
      const first = all[0], last = all[all.length - 1];
      const at = env.document.activeElement;
      const inside = !!(at && pop.box.contains && pop.box.contains(at));
      let to = null;
      if (!inside) to = e.shiftKey ? last : first;
      else if (e.shiftKey && at === first) to = last;
      else if (!e.shiftKey && at === last) to = first;
      if (!to) return;
      if (e.preventDefault) e.preventDefault();
      to.focus();
    }

    return { headHtml, paintHead, open, close, onClick, onInput, onKey,
             state: () => ({ open: pop ? pop.pid : null, may: may() }) };
  }

  const api = { create };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; return; }   // node, for tests
  const env = {
    document: root.document,
    fetch: (url, opts) => root.fetch(url, opts),
    base: () => (root.TW && root.TW.resolveApiBase ? root.TW.resolveApiBase() : ""),
    authHeaders: () => (root.TW && root.TW.authHeaders ? root.TW.authHeaders() : {}),
    // The shared answer (auth.js asks it once per page), and only after the sign-in: asked earlier it would
    // be a 401 that stays cached for the page.
    bdMe: async () => {
      if (!root.TWAuth || typeof root.TWAuth.bdMe !== "function") return { status: 0, body: null };
      if (root.TWAuth.ready) await root.TWAuth.ready;
      return root.TWAuth.bdMe();
    },
  };
  const page = create(env);
  root.TWBdAdd = page;
  root.document.addEventListener("click", page.onClick);
  root.document.addEventListener("input", page.onInput);
  root.document.addEventListener("change", page.onInput);
  // Capture: Escape closes the pop-up before portal.js's own Escape closes the drawer behind it.
  root.document.addEventListener("keydown", page.onKey, true);
})(typeof window !== "undefined" ? window : globalThis);
