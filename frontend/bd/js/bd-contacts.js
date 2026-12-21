/* Contacts, /bd/contacts.html (#810: BD's contacts page, rebuilt as the approved mock-up's list of BD
 * accounts, restyled like the tool). Optional ?company=<id> (open that account, on the page that holds
 * it), ?q= (a search), ?tab=maintenance, ?tab=archived or ?tab=done and ?page=N.
 *
 * 25 ACCOUNT ROWS A PAGE. A row is one company row; the people in an opened one do not count. The page
 * still reads every account and splits the list itself, as Plan vs Actual's pager does (#819): under
 * the list "1–25 of 256", Previous, the page numbers (with an ellipsis for a gap) and Next; on a phone
 * Previous, "Page N of M", Next. Hidden when everything fits on one page. The page rides in the address
 * (?page=, left out for page 1), so Refresh and Back keep the place; a page past the end shows the
 * last. A new tab, search, filter or sort goes back to page 1; opening a row, a move or an Undo stays
 * on the page (the last one, when that page is now empty). After a page change the top of
 * the list comes into view, focus goes to its first row and "Page N of M" is said. The tab counts stay
 * the totals.
 *
 * THE ARCHIVED TAB (#1017, GLOSSARY.md "Archived account"). A third tab, Archived, beside BD accounts and
 * Maintenance: every archived company (GET /api/bd/contacts/accounts?category=archived), each row saying
 * who archived it, when and why (BD.archivedWords) and, opened, the tab it came from, its people and
 * Restore (for the account's owner or a BD admin, BD.mayArchiveCompany; POST .../archive {archived:
 * false}). Restore puts it back on the tab it came from: both tabs again, a toast, focus on the tab. A
 * search finds people at an archived company and opens the Archived tab. Its people carry no Call, no
 * Draft email and no primary star button; Delete for good stays. The tabs' keyboard arrows go round all
 * four (Home: BD accounts, End: Done).
 *
 * THE DONE TAB (#1020, GLOSSARY.md "Done tab"). A fourth tab, Done: every company whose latest This Week row
 * is Done (GET /api/bd/contacts/accounts?category=done), newest Done first (the server's order; no sort box
 * there). Each line says "Done <date> by <name>" ("Done <date>" when nobody was recorded) and when it comes
 * back: "Back the week of <Monday>" (a maintenance account), "Due again from <date>" (a BD account), or "Due,
 * waiting for a spot on the 10" once that week has come or that date has passed (the line's back_week,
 * due_again_from and waiting). The dates come from the cadence: there is nothing to edit (D4). Undo, at the
 * line's end, only where the server says so (the line's `undo`: this week's row, for the list's owner or a BD
 * admin): POST /api/bd/tasks/{task_id}/reopen, as This Week's Undo, then every tab again; the company leaves
 * the tab (back on This Week, or on next week's list when the Friday batch is built). A search never opens
 * the Done tab: the server's search has no Done hits, and a search typed on it goes to the tab of the first
 * hit (BD accounts when there is none).
 * A line whose No-answer email is still unsaved also says "Email to write" ("Email to write (Avery's)" to
 * anyone but its owner), from the line's no_answer_email (#991).
 *
 * Two tabs, BD and Maintenance, each a list of companies ("BD accounts", Q19; the Maintenance tab is
 * grouped by company too since 2026-11-20, Q6). A company row says how many of that tab's people work
 * there, who owns them (the salesperson who owns the most, plus "+N" other salespeople; a tie goes to
 * whoever had the latest live talk there, Q33 and Q41), and the Last connection with anyone there (#858: an exact
 * date, the account's last_connection_at; each person's own under it; "Never" when there is none). The server
 * works all of that out (GET /api/bd/contacts/accounts); the page only draws it. A row opens to its
 * people: name, title, phone, email, the status pill, and a link to each one's contact page.
 *
 * SEARCH (Q22, Q35). The box asks GET /api/bd/contacts/search?q= (the term rides ?q=, never a path, so
 * the audit log never holds it). The page then shows the matched accounts on the tab the first hit is
 * on, open, with the people who matched highlighted, says what it found (BD.announce), and offers the
 * other tab's hits. The term stays in the address (?q=), so Back from a contact comes back to it.
 *
 * THE START WEEK (#866). A Maintenance account whose Start week is later than this week says "First
 * follow-up: week of Dec 14" among its row's flags. Its owner (the salesperson the row names) and the BD
 * admins get "Set first follow-up week" (or "Change ...") in the row's "..." menu: a box with a date
 * (any day; the server keeps that week's Monday), Save, Cancel, and "Clear start week" when one is set.
 * PUT /api/bd/contacts/accounts/{id}/start-week; then both tabs again, a toast, focus on the row.
 *
 * THE RETURN WEEK (#1108, GLOSSARY.md "Return week"). A company row with a return week (Custom cadence, the
 * Account's return_weeks) says "Back on This Week the week of Jan 11" among its flags, naming the salesperson
 * when it is not the row's owner ("... (Blair Fenn)"). That salesperson and the BD admins get "Change return
 * week" and "Clear return week" in the row's "..." menu (with the name too when it is not the row's owner):
 * Change opens This Week's picker (BD.customCadence), Clear clears it and reopens nothing. PUT
 * /api/bd/contacts/accounts/{id}/return-week; then both tabs again, a toast, focus on the row. The Done tab's
 * comes-back line reads the same words when its list has one (the line's return_week).
 *
 * NO STAR ON A COMPANY (#1010, 2026-12-15). A company row starts with its icon and name; only people
 * carry a star (below).
 *
 * MAKE MAINTENANCE ACCOUNT / MOVE BACK TO BD (2026-11-20, Q1-Q11). Each company row has a "..." button,
 * and a right-click on the row opens the same menu. One item: "Make maintenance account" on the BD tab,
 * "Move back to BD" on the Maintenance tab. A one-line confirm names the company and how many people
 * move; the server does the rest at once. The server keeps the move undoable for two minutes, and only
 * for whoever made it: the toast offers Undo for a few seconds, and a line under the tabs (#ct-moved)
 * keeps one, focused after the move and announced, until the two minutes are up (WCAG 2.2.1).
 *
 * NO DUPLICATES ON THIS PAGE (Hanz, 2026-12-02). No "Possible duplicate" pill on a person, no "N
 * possible duplicates" chip on a company row, no Possible duplicates filter, no Duplicates card in To
 * tidy, and so none of #811's likely duplicate accounts ("Same account?", Merge, Keep separate,
 * Recently merged) here: those moved to BD's Admin page ("Same account?", bd-admin.js), and a merge
 * made there shows here on the next load. The server keeps the flags and its routes; the contact
 * page still shows a person's flag as a notice with "Not a duplicate". No
 * chip is read from the address: an old ?filter=dupes link shows the whole list.
 *
 * PRIMARY CONTACTS (#1015). Each person in an opened account carries a primary star LEFT of their avatar
 * and name (BD.primaryHTML, the person's `primary`; a same-width gap where there is none, so the names
 * line up): a button for whom BD.mayMarkPrimary allows (a BD admin, or the person's `owner`: not the
 * account's owner), a plain filled star for anyone else when it is on. A Primary contact's line is gold
 * (bd.css .ct-person.is-primary). Pressing the star marks them (PUT /api/bd/contacts/{id}/primary) or
 * unmarks them (DELETE), on both tabs at once; marking one never unmarks another. Focus stays on the star.
 *
 * DELETE FOR GOOD (#853). A trash icon at the end of a person's row (its own last column, after Call, so
 * the icons line up down the list) in an opened account, for the person who
 * owns them and for the admins (BD.mayDeleteContact). It asks first (BD.confirmDeleteContact: "Delete
 * <name> for good? Their calls, notes and call transcripts are erased too. This can't be undone.",
 * Delete for good / Cancel); Cancel changes nothing. Delete takes the person off the row at once, then
 * reads both tabs again. Archive, on the contact page, stays the choice that can be undone. A delete
 * made on the contact page lands here and says so (BD.CONTACT_DELETED_KEY).
 *
 * WHAT A PERSON MAY DO COMES FROM can (bd/auth.py can()), never from a role name:
 *   import          Import (a workbook, BD's test run first: BD.importWorkbook)
 *   admin_area      To tidy this Friday (the unknown calls, each with "Attach to a contact", a link to
 *                   Admin, which opens for exactly these people), and "Past imports" in the Import menu
 *   add_contact     Add contact, and "Add someone here" in an opened account
 *   move_company    the "..." menu (Q5: never the assistant)
 *   week without pick_owner (a salesperson, working their own list): BD's chips and sorts for them,
 *                   All and Mine and no "Last connection" sort (BD's "no overdue pile" rule)
 *   delete_contact  the trash icon at the end of a person's row: an admin's on everyone, anyone else's only on
 *                   the people they own (BD.mayDeleteContact, the route's own rule)
 *
 * Routes (docs/bd/api-contract.md): GET /api/bd/contacts/accounts (every tab, paged at 500),
 * POST /api/bd/tasks/{id}/reopen (the Done tab's Undo),
 * GET /api/bd/contacts/search, POST /api/bd/contacts/accounts/{id}/move,
 * POST /api/bd/contacts/accounts/moves/{id}/undo, PUT /api/bd/contacts/accounts/{id}/start-week,
 * GET /api/bd/admin/unmatched-calls,
 * POST /api/bd/admin/unmatched-calls/{id}/dismiss, GET /api/bd/admin/imports, POST /api/bd/admin/import,
  * DELETE /api/bd/contacts/{id}.
 * Dates are Central, from /api/bd/me's today (never the PC clock).
 */
(function () {
  "use strict";

  var BD = window.BD, Api = window.BDApi;
  var esc = BD.esc, errText = BD.errText;

  var TABS = ["bd", "maintenance", "archived", "done"];
  var TAB_NAME = { bd: "BD", maintenance: "Maintenance", archived: "Archived", done: "Done" };
  var TAB_LABEL = { bd: "BD accounts", maintenance: "Maintenance", archived: "Archived", done: "Done" };
  var SORTS = [["name", "Account A-Z"], ["people", "Most people"], ["last", "Last connection"]];
  var CALLS_SHOWN = 3;            // the unknown calls To tidy shows; the rest are on Admin
  var UNDO_MS = 10000;            // the toast's Undo; the server allows two minutes
  var UNDO_WINDOW_MS = 120000;    // the server's two minutes: the page's own Undo (#ct-moved) lasts this long
  var PAGE = 500;
  var PAGE_ROWS = 25;             // the account rows a page of the list shows
  var TOP_BAR = 52;               // the tool's fixed top bar (auth.js #tw-topbar): the list's top hides under it

  var S = {
    can: {}, me: null, today: "", ownList: false,
    tab: "bd", lists: { bd: [], maintenance: [], archived: [], done: [] }, loaded: false, page: 1, pageFirst: null,
    open: {}, sort: "name", chip: "all",
    q: "", hits: null, seq: 0, undo: null,
    unknown: null, unknownOpen: false, lastImport: null,
  };

  function $(id) { return document.getElementById(id); }
  function ico(name, size) { return BD.icon(name, size || 18); }
  function key(tab, id) { return tab + ":" + id; }
  /** The tab after `tab` (step 1) or before it (step -1), going round. */
  function nextTab(tab, step) { return TABS[(TABS.indexOf(tab) + step + TABS.length) % TABS.length]; }
  /** The other tabs a search found something on, in tab order. */
  function otherHits() {
    return TABS.filter(function (t) { return t !== S.tab && S.hits && Object.keys(S.hits[t]).length; });
  }
  function noHits() { var h = {}; TABS.forEach(function (t) { h[t] = {}; }); return h; }
  function setHtml(id, v) { var el = $(id); if (el) el.innerHTML = v; }
  function show(id, on) { var el = $(id); if (el) el.hidden = !on; }
  function plural(n, one, many) { return BD.plural(n, one, many); }
  function peopleWord(n) { return plural(n, "person", "people"); }
  function people(list) { return list.reduce(function (n, a) { return n + (Number(a.people_count) || 0); }, 0); }
  function account(tab, id) {
    return S.lists[tab].filter(function (a) { return String(a.id) === String(id); })[0] || null;
  }
  function focusId(id) { var el = $(id); if (el && el.focus) el.focus(); }

  // ── loading ────────────────────────────────────────────────────────────────────────────────
  function fetchTab(tab) {
    var out = [];
    function next() {
      // By name on every tab but Done: the BD and Maintenance tabs' default; the Archived tab's own default is
      // the latest archive first, so it asks for by name (#1017). The Done tab keeps its own: newest Done first.
      return Api.get("/api/bd/contacts/accounts?category=" + tab + (tab === "archived" ? "&sort=name" : "") +
        "&limit=" + PAGE + "&offset=" + out.length).then(function (r) {
        var items = r.items || [];
        out = out.concat(items);
        return items.length && out.length < (Number(r.total) || 0) ? next() : out;
      });
    }
    return next();
  }

  function loadLists() {
    return Promise.all(TABS.map(fetchTab)).then(function (r) {
      S.lists = { bd: r[0], maintenance: r[1], archived: r[2], done: r[3] };
      S.loaded = true;
    });
  }

  /** To tidy's calls and the Import menu's last run: optional, so a failure is nothing. */
  function loadExtras() {
    if (S.can.admin_area !== true) return Promise.resolve();
    var jobs = [Api.get("/api/bd/admin/unmatched-calls").then(function (r) {
      S.unknown = (r.items || []).filter(function (u) { return !u.status || u.status === "open"; })
        .sort(function (a, b) { return String(b.occurred_at).localeCompare(String(a.occurred_at)); });
    }, function () { S.unknown = null; })];
    if (S.can["import"] === true) {
      jobs.push(Api.get("/api/bd/admin/imports?limit=1").then(function (r) {
        S.lastImport = (r.items || [])[0] || null;
      }, function () { S.lastImport = null; }));
    }
    return Promise.all(jobs);
  }

  // ── the address ────────────────────────────────────────────────────────────────────────────
  // The keys this page writes. ?company= is read once on load and dropped, so a Refresh keeps the
  // page shown rather than jumping back to the company's. ?filter= is no longer written (it was the
  // Possible duplicates view's, gone 2026-12-02) and is dropped too. Any other key (the tool's d=) is kept.
  var OWN_KEYS = ["tab", "q", "filter", "page", "company"];

  function syncUrl() {
    var p = [];
    try {
      p = String(window.location.search || "").replace(/^\?/, "").split("&").filter(function (piece) {
        if (!piece) return false;
        var k = piece.split("=")[0];
        try { k = decodeURIComponent(k.replace(/\+/g, " ")); } catch (e) { /* as written */ }
        return OWN_KEYS.indexOf(k) < 0;
      });
    } catch (e) { p = []; }
    if (S.tab !== "bd") p.push("tab=" + S.tab);
    if (S.q) p.push("q=" + encodeURIComponent(S.q));
    if (S.page > 1) p.push("page=" + S.page);
    try {
      window.history.replaceState(null, "", window.location.pathname + (p.length ? "?" + p.join("&") : "") +
        (window.location.hash || ""));
    } catch (e) { /* the address just stays */ }
  }

  // ── what a tab shows ───────────────────────────────────────────────────────────────────────
  function chipDefs() {
    var mine = { key: "mine", label: "Mine", test: function (p) { return !!(p.owner && S.me && p.owner.id === S.me.id); } };
    var all = { key: "all", label: "All" };
    if (S.ownList) return [all, mine];
    var out = [all, mine,
      { key: "confirm", label: "Needs confirming", test: function (p) { return p.confirmed === false; } },
      { key: "never", label: "Never reached", test: function (p) { return p.cadence_status === "never"; } }];
    // No Possible duplicates chip (Hanz, 2026-12-02); the Needs confirming chip stays.
    return out;
  }
  function chipOf(k) { return chipDefs().filter(function (d) { return d.key === k; })[0] || null; }

  function sortAllowed(v) { return !(v === "last" && S.ownList) && SORTS.some(function (s) { return s[0] === v; }); }

  var COMPARE = {
    // the server's order is by name already; the index keeps it for ties
    name: function (a, b) { return a._i - b._i; },
    people: function (a, b) { return (b.a.people_count - a.a.people_count) || (a._i - b._i); },
    last: function (a, b) {
      var x = a.a.last_connection_at ? Date.parse(a.a.last_connection_at) : null;
      var y = b.a.last_connection_at ? Date.parse(b.a.last_connection_at) : null;
      if (x === y) return a._i - b._i;
      if (x === null) return 1;
      if (y === null) return -1;
      return y - x;
    },
  };

  /** The accounts the open tab shows: a search's hits, or the chip's, sorted. */
  function shown() {
    var list = S.lists[S.tab];
    if (S.hits) {
      var hits = S.hits[S.tab];
      list = list.filter(function (a) { return !!hits[a.id]; });
    } else if (S.tab === "bd" && S.chip !== "all") {
      var c = chipOf(S.chip);
      if (c) list = list.filter(function (a) { return (a.people || []).some(c.test); });
    }
    // The Done tab keeps the server's order, newest Done first (#1020): it has no sort box.
    var cmp = S.tab === "done" ? COMPARE.name : COMPARE[S.sort] || COMPARE.name;
    return list.map(function (a, i) { return { a: a, _i: i }; }).sort(cmp).map(function (x) { return x.a; });
  }

  // ── the header and the tabs ────────────────────────────────────────────────────────────────
  function renderHead() {
    var bd = S.lists.bd, mt = S.lists.maintenance;
    var sub = $("ct-sub");
    if (sub) {
      sub.textContent = bd.length || mt.length
        ? peopleWord(people(bd)) + " at " + plural(bd.length, "BD account") + " · " + plural(people(mt), "maintenance contact")
        : "No one here yet.";
    }
    TABS.forEach(function (t) {
      var b = $("ct-tab-" + t);
      if (!b) return;
      b.innerHTML = (t === "bd" ? 'BD<span class="ct-tab-more"> accounts</span>' : esc(TAB_LABEL[t])) + ' <span class="count">' + esc(BD.fmtCount(S.lists[t].length)) + "</span>";
      b.setAttribute("aria-selected", t === S.tab ? "true" : "false");
      b.setAttribute("tabindex", t === S.tab ? "0" : "-1");
    });
    var list = $("ct-list");
    if (list) list.setAttribute("aria-labelledby", "ct-tab-" + S.tab);
  }

  function renderTools() {
    var sel = $("ct-sort");
    if (sel) {
      sel.innerHTML = SORTS.filter(function (s) { return sortAllowed(s[0]); }).map(function (s) {
        return '<option value="' + esc(s[0]) + '"' + (s[0] === S.sort ? " selected" : "") + ">" + esc(s[1]) + "</option>";
      }).join("");
      sel.value = S.sort;
      var box = sel.closest ? sel.closest(".ct-sort") : null;
      if (box) box.hidden = S.tab === "done";
    }
    var chips = $("ct-chips");
    if (!chips) return;
    chips.hidden = S.tab !== "bd" || !!S.hits;
    chips.innerHTML = chipDefs().map(function (d) {
      return '<button type="button" class="chip-filter" data-chip="' + esc(d.key) + '" aria-pressed="' +
        (S.chip === d.key ? "true" : "false") + '">' + esc(d.label) + "</button>";
    }).join("");
  }

  // ── To tidy this Friday (admin_area) ───────────────────────────────────────────────────────
  function tidyCards() {
    var cards = [];
    // No "To confirm" card and no "Duplicates" card (Hanz, 2026-12-02); the Needs confirming filter
    // chip still lists the people to confirm. The unknown calls are the one card left.
    if (S.unknown) {
      cards.push({ key: "unknown", n: S.unknown.length, label: S.unknown.length === 1 ? "Unknown call" : "Unknown calls",
        icon: "phone-incoming" });
    }
    return cards;
  }

  /** A card with a count above 0: renderTidy says "Nothing to tidy. Nice." instead of a card at 0. */
  function tidyCardHtml(t) {
    var inner = '<span class="ct-tidy-ico">' + ico(t.icon, 20) + "</span>" +
      '<span class="ct-tidy-text"><span class="ct-tidy-n">' + esc(BD.fmtCount(t.n)) + "</span> " +
      '<span class="ct-tidy-label">' + esc(t.label) + "</span></span>";
    return '<button type="button" class="ct-tidy-card" data-tidy="' + esc(t.key) + '" aria-controls="ct-unknown" aria-expanded="' +
      (S.unknownOpen ? "true" : "false") + '">' + inner + "</button>";
  }

  function renderTidy() {
    var box = $("ct-tidy");
    if (!box) return;
    var cards = S.can.admin_area === true ? tidyCards() : [];
    // No card at all (the unknown calls did not load): no box, rather than an empty one or a
    // "Nothing to tidy" the page cannot know.
    box.hidden = !cards.length;
    if (box.hidden) { S.unknownOpen = false; renderUnknown(); return; }
    var any = cards.some(function (t) { return t.n > 0; });
    setHtml("ct-tidy-cards", any
      ? '<div class="ct-tidy-grid">' + cards.map(tidyCardHtml).join("") + "</div>"
      : '<p class="ct-tidy-none">' + ico("check-circle", 20) + "<span>Nothing to tidy. Nice.</span></p>");
    if (!any) S.unknownOpen = false;
    renderUnknown();
  }

  function renderUnknown() {
    var box = $("ct-unknown");
    if (!box) return;
    if (!S.unknownOpen || !S.unknown) { box.hidden = true; box.innerHTML = ""; return; }
    box.hidden = false;
    if (!S.unknown.length) {
      box.innerHTML = '<div class="ct-unknown-card"><p class="ct-unknown-none">No unknown calls.</p></div>';
      return;
    }
    var calls = S.unknown.slice(0, CALLS_SHOWN);
    box.innerHTML = '<ul class="ct-unknown-card" aria-label="Unknown calls, newest first">' + calls.map(function (u) {
      var w = BD.callWords(u);
      var tel = BD.telHref(u.from_e164);
      var sum = (u.summary ? "“" + u.summary + "”" : "No summary") + " · " + w.length;
      return '<li class="ct-call" data-call="' + esc(u.id) + '">' +
        '<div class="ct-call-main"><p class="ct-call-line">' +
        (tel ? '<a class="ct-call-tel" href="' + esc(tel) + '">' + esc(w.phone) + "</a>" : esc(w.phone)) + " " +
        esc(w.way.toLowerCase()) + " " + esc(w.when) + "</p>" +
        '<p class="ct-call-sum">' + esc(sum) + "</p></div>" +
        '<div class="wrap-row ct-call-acts">' +
        '<a class="btn" href="/bd/admin.html#ad-s-phone">' + ico("link", 18) + "<span>Attach to a contact</span>" +
        '<span class="sr-only"> (' + esc(w.phone) + ")</span></a>" +
        '<button type="button" class="btn btn-tertiary" data-act="unknown-dismiss" data-id="' + esc(u.id) + '">Not a contact' +
        '<span class="sr-only"> (' + esc(w.phone) + ")</span></button>" +
        "</div></li>";
    }).join("") +
      (S.unknown.length > calls.length
        ? '<li class="ct-call-more"><a class="btn-link" href="/bd/admin.html#ad-s-phone">See all ' + esc(S.unknown.length) +
          " in Admin" + ico("arrow-right", 16) + "</a></li>" : "") +
      "</ul>";
  }

  function dismissUnknown(btn) {
    var id = btn.getAttribute("data-id");
    var call = (S.unknown || []).filter(function (u) { return String(u.id) === String(id); })[0];
    if (!call) return;
    BD.dismissCall(call, btn).then(function (done) {
      if (!done) return;
      S.unknown = S.unknown.filter(function (u) { return String(u.id) !== String(id); });
      renderTidy();
      var card = document.querySelector('[data-tidy="unknown"]');
      if (card) card.focus(); else focusId("ct-tidy-h");
      BD.toast("Call dismissed.", { kind: "ok" });
    }, function (e) {
      BD.toast(errText(e), { kind: "error" });
    });
  }

  // ── the list ───────────────────────────────────────────────────────────────────────────────
  /** The one cadence pill a person may carry (BD's): a due maintenance follow-up ("Due now"), or an
   *  active override ("Monthly until Dec 31"). */
  function cadPill(p) {
    if (p.category === "maintenance") return p.maintenance_due ? BD.pill("warn", "Due now") : "";
    if (p.cadence_source === "override" && p.cadence && p.cadence_override_until) {
      return BD.pill("info", p.cadence.charAt(0).toUpperCase() + p.cadence.slice(1) + " until " + BD.fmtMonthDay(p.cadence_override_until, S.today));
    }
    return "";
  }

  /** The LAST CONNECTION cell: the exact date ("Mar 11, 2026"), or "Never". */
  function lastWords(iso) { return iso ? BD.fmtBizDate(iso) : "Never"; }

  /** The row's flags: what needs a look at that account, at a glance. */
  function flags(a) {
    var ps = a.people || [];
    var out = [];
    // No "N to confirm" and no "N possible duplicates" here (Hanz, 2026-12-02): the Needs confirming
    // filter still finds the people to confirm.
    if (ps.some(function (p) { return p.importance === 3; })) out.push(BD.pill("info", "Key account"));
    if (ps.some(function (p) { return p.category === "maintenance" && p.maintenance_due; })) out.push(BD.pill("warn", "Due now"));
    if (startAhead(a)) out.push('<span class="pill pill-neutral ct-start">' + esc(startWords(a.start_week)) + "</span>");
    (a.return_weeks || []).forEach(function (rw) {
      out.push('<span class="pill pill-neutral ct-rw">' + BD.icon("clock", 14) + esc(rwWords(a, rw)) + "</span>");
    });
    return out.length ? '<span class="ct-flags">' + out.join("") + "</span>" : "";
  }

  // ── the return week (#1108) ────────────────────────────────────────────────────────────────
  /** Is return week `rw` on someone else's list than the row's owner's? Then the words name them. */
  function rwOther(a, rw) { return !(a.owner && rw.owner && a.owner.id === rw.owner.id); }

  /** "Back on This Week the week of Jan 11", plus "(Blair Fenn)" when it is not the row owner's list. */
  function rwWords(a, rw) {
    return BD.backOnWords(rw.week_start, S.today) + (rwOther(a, rw) ? " (" + BD.nameOf(rw.owner) + ")" : "");
  }

  /** May the signed-in person change or clear return week `rw`? The route's own rule: a BD admin, or the
   *  salesperson whose list it is on. */
  function mayRw(rw) {
    if (!rw || !rw.owner) return false;
    if (S.can.admin === true) return true;
    return !!(S.me && S.me.role === "salesperson" && rw.owner.id === S.me.id);
  }

  /** The row menu's Change and Clear, one pair per return week the person may change. */
  function rwItems(a, tab) {
    if (tab !== "bd" && tab !== "maintenance") return [];
    var out = [];
    (a.return_weeks || []).forEach(function (rw) {
      if (!mayRw(rw)) return;
      var who = rwOther(a, rw) ? " (" + BD.nameOf(rw.owner) + ")" : "";
      out.push({ act: "rw-change:" + rw.owner.id, label: "Change return week" + who, icon: "clock" });
      out.push({ act: "rw-clear:" + rw.owner.id, label: "Clear return week" + who, icon: "x" });
    });
    return out;
  }

  /** Change (the picker) or Clear the return week on list `ownerId` of the row `btn` is on. */
  function returnWeek(btn, ownerId, clear) {
    var row = btn.closest(".ct-acct");
    var tab = row && row.getAttribute("data-tab");
    var a = row && account(tab, row.getAttribute("data-acct"));
    var rw = a && (a.return_weeks || []).filter(function (x) { return String(x.owner.id) === String(ownerId); })[0];
    if (!rw) return;
    var ask = clear ? Promise.resolve({ return_week: null }) : BD.customCadence({
      company: a.name, rowWeek: BD.bizWeekStart(S.today), today: S.today,
      text: "When should " + a.name + " come back on This Week? It does not count as done." });
    ask.then(function (pick) {
      if (!pick) return;
      BD.setBusy(btn, true);
      Api.put(Api.path("contacts", "accounts", a.id, "return-week"), { return_week: pick.return_week, owner: rw.owner.id }).then(function (r) {
        var words = r.return_week
          ? a.name + " comes back on This Week the week of " + BD.fmtMonthDay(r.return_week.week_start, S.today) + "."
          : clear ? a.name + " has no return week now. It comes up on This Week as usual."
            : a.name + " is on that week's list now.";
        var here = "ct-a-" + tab + "-" + a.id;
        var said = function () {
          focusId($(here) ? here : "ct-tab-" + S.tab);
          BD.toast(words, { kind: "ok" });
          BD.announce(words);
        };
        return reload().then(said, said);
      }, function (e) {
        BD.setBusy(btn, false);
        BD.toast(errText(e), { kind: "error" });
      });
    });
  }

  // ── the start week (#866) ──────────────────────────────────────────────────────────────────
  /** "First follow-up: week of Dec 14". */
  function startWords(week) { return "First follow-up: week of " + BD.fmtMonthDay(week, S.today); }

  /** A Maintenance account whose start week is later than this week (Central, /api/bd/me's today). */
  function startAhead(a) {
    return !!(a && a.category === "maintenance" && a.start_week && a.start_week > BD.bizWeekStart(S.today));
  }

  /** May the signed-in person set or clear account `a`'s start week? The route's own rule: a BD admin,
   *  or the salesperson who owns the account (its row's owner). */
  function mayStartWeek(a) {
    if (!a || a.category !== "maintenance") return false;
    if (S.can.admin === true) return true;
    return !!(a.owner && S.me && S.me.role === "salesperson" && a.owner.id === S.me.id);
  }

  // ── the primary star (#1015) ─────────────────────────────────────────────────────────────────
  /** May the signed-in person mark or unmark person `p` as a Primary contact? The route's own rule
   *  (BD.mayMarkPrimary): a BD admin, or the person's owner. */
  function mayMarkPrimary(p) {
    return !!p && BD.mayMarkPrimary(S.can, S.me, p.owner);
  }

  function togglePrimary(btn) {
    var row = btn.closest(".ct-acct");
    var tab = row && row.getAttribute("data-tab");
    var a = row && account(tab, row.getAttribute("data-acct"));
    var pid = String(btn.getAttribute("data-contact-primary"));
    var p = a && (a.people || []).filter(function (x) { return String(x.id) === pid; })[0];
    if (!p) return;
    var on = !p.primary;
    BD.setBusy(btn, true);
    BD.setPrimary(p.id, on).then(function (r) {
      // The account's people on both tabs (a company can be on both) follow at once; nobody else changes.
      ["bd", "maintenance"].forEach(function (t) {
        var x = account(t, a.id);
        (x && x.people || []).forEach(function (y) { if (String(y.id) === pid) y.primary = !!r.primary; });
      });
      render();
      var sid = "ct-ps-" + tab + "-" + p.id;
      focusId($(sid) ? sid : "ct-a-" + tab + "-" + a.id);
      var words = BD.primaryWords(p.name, a.name, !!r.primary);
      BD.toast(words, { kind: "ok" });
      BD.announce(words);
    }, function (e) {
      BD.setBusy(btn, false);
      BD.toast(errText(e), { kind: "error" });
    });
  }

  /** The Monday after this week's (the first week a new start week can hold anything back). */
  function nextMonday() {
    var d = new Date(BD.bizWeekStart(S.today) + "T12:00:00Z");
    d.setUTCDate(d.getUTCDate() + 7);
    return d.toISOString().slice(0, 10);
  }

  /** The start week box: a date (any day of the week; the server keeps its Monday), Save, Cancel, and
   *  Clear when one is set. Resolves {week: "YYYY-MM-DD"}, {week: null} (Clear) or null (Cancel,
   *  Escape, a scrim click). */
  function startWeekDialog(a) {
    return new Promise(function (resolve) {
      var el = document.createElement("div");
      el.className = "dialog";
      var tid = "ct-sw-title", fid = "ct-sw-date", hid = "ct-sw-hint";
      el.setAttribute("aria-labelledby", tid);
      el.innerHTML = '<h2 class="dialog-title" id="' + tid + '">First follow-up for ' + esc(a.name) + "</h2>" +
        '<p class="dialog-text">Pick the week its first maintenance follow-up comes up on This Week. Until then nobody there is due.</p>' +
        '<div class="field dialog-field"><label for="' + fid + '">Week of</label>' +
        '<input class="input" type="date" id="' + fid + '" aria-describedby="' + hid + '" value="' +
        esc(a.start_week || nextMonday()) + '" /><p class="ct-sw-hint" id="' + hid + '">Any day works: it counts as that Monday-to-Sunday week.</p></div>' +
        '<div class="dialog-actions">' +
        (a.start_week ? '<button type="button" class="btn" data-act="clear">Clear start week</button>' : "") +
        '<button type="button" class="btn" data-act="no">Cancel</button>' +
        '<button type="button" class="btn btn-primary" data-act="save">Save</button></div>';
      var input = el.querySelector("#" + fid);
      var answer = null;
      var save = function () {
        if (!/^\d{4}-\d{2}-\d{2}$/.test(input.value)) { input.focus(); return; }
        answer = { week: input.value };
        BD.sheet.close(el, "save");
      };
      input.addEventListener("keydown", function (e) {
        if (e.key !== "Enter") return;
        e.preventDefault();
        save();
      });
      el.addEventListener("click", function (e) {
        var b = e.target.closest && e.target.closest("[data-act]");
        if (!b) return;
        var act = b.getAttribute("data-act");
        if (act === "save") return save();
        answer = act === "clear" ? { week: null } : null;
        BD.sheet.close(el, act);
      });
      BD.sheet.open(el, {
        initialFocus: input,
        onClose: function () {
          setTimeout(function () { if (el.parentNode) el.parentNode.removeChild(el); }, 220);
          resolve(answer);
        },
      });
    });
  }

  function startWeek(btn) {
    var row = btn.closest(".ct-acct");
    var tab = row && row.getAttribute("data-tab");
    var a = row && account(tab, row.getAttribute("data-acct"));
    if (!a) return;
    startWeekDialog(a).then(function (got) {
      if (!got) return;
      BD.setBusy(btn, true);
      Api.put(Api.path("contacts", "accounts", a.id, "start-week"), { start_week: got.week }).then(function (r) {
        var words = r.start_week
          ? a.name + "'s first follow-up comes up the week of " + BD.fmtMonthDay(r.start_week, S.today) + "." +
            (r.calls_off ? " " + plural(r.calls_off, "follow-up") + " came off the list." : "")
          : a.name + " has no start week now. Its follow-ups come due as usual.";
        var here = "ct-a-" + tab + "-" + a.id;
        var said = function () {
          focusId($(here) ? here : "ct-tab-" + S.tab);
          BD.toast(words, { kind: "ok" });
          BD.announce(words);
        };
        return reload().then(said, said);
      }, function (e) {
        BD.setBusy(btn, false);
        BD.toast(errText(e), { kind: "error" });
      });
    });
  }

  /** Draft email beside a person's email (Hanz, 2026-12-08: "there should be an option to just draft an
   *  email here"). It opens the person's page with the header's Draft email sheet already open (the
   *  page's ?draft=contact), so the list and the page share one sheet, one Connect Gmail and one set of
   *  reasons it may be off. Sparkles, not the envelope: the email address itself opens the mail app.
   *  An Unconfirmed email (#1068): the same link, which opens the page's confirm box instead of the sheet,
   *  and says so. */
  function draftLinkHtml(p, tab) {
    if (S.can.send !== true || !p.email || p.archived_at || tab === "archived") return "";
    var href = BD.pageHref("/bd/contact.html?id=", p.id) + "&draft=contact";
    var first = p.unconfirmed_email ? "Confirm the email first" : "";
    return '<a class="btn btn-icon btn-sm ct-p-draft" href="' + esc(href) + '" aria-label="' +
      esc((first ? first + ": " : "") + "Draft email to " + p.name) + '" title="' + esc(first || "Draft email") + '">' +
      ico("sparkles", 16) + "</a>";
  }

  // ── Unconfirmed email and phone (#1067, spec #1064; BD.unconfirmed in bd-shared.js) ───────────
  /** Confirmed and Wrong, remove: anyone who can edit a contact (never a BD manager). */
  function mayConfirmValue(p) { return S.can.edit_contact === true && !(p && p.archived_at); }

  /** BD.unconfirmed's options for person `p`'s email or phone, on list tab `tab`: on the Archived tab the box
   *  has the words and no buttons (#1017: nobody acts on an Archived account's people). */
  function uncOpts(p, kind, tab) {
    return { kind: kind, mark: p["unconfirmed_" + kind], name: p.name, canAct: tab !== "archived" && mayConfirmValue(p), contactId: p.id,
             value: kind === "phone" ? BD.fmtPhone(p.phone || p.phone_e164) : p.email,
             done: function (r, act) { settledValue(p.id, kind, act, r); },
             stale: function (e) { BD.unconfirmed.close(false); BD.toast(errText(e), { kind: "error" }); reload(); } };
  }

  /** The phone as a row shows it: the Call link (or the number), in the caution style with the warning sign
   *  in front while it is an Unconfirmed phone; it still calls. */
  function phoneHtml(p, tel, phone, tab) {
    var inner = tel ? '<a href="' + esc(tel) + '">' + esc(phone) + "</a>" : esc(phone);
    return p.unconfirmed_phone ? BD.unconfirmed.valueHTML(uncOpts(p, "phone", tab), inner) : inner;
  }

  /** Every copy of the person on both tabs (one person shows once per tab), so the list drawn again agrees. */
  function eachCopy(id, fn) {
    TABS.forEach(function (t) {
      S.lists[t].forEach(function (a) {
        (a.people || []).forEach(function (x) { if (String(x.id) === String(id)) fn(x); });
      });
    });
  }

  /** After Confirmed or Wrong, remove: the row changes in place from the server's answer `r` (its full Contact),
   *  the focus goes back to that row (its value, or its name once the value is gone). A Possible duplicate
   *  Confirmed found is named in the toast (#1070). */
  function settledValue(id, kind, act, r) {
    var contact = r && r.contact;
    if (contact) eachCopy(id, function (x) { BD.unconfirmed.patch(x, contact); });
    renderList();
    var row = document.querySelector('#ct-list .ct-person[data-contact="' + String(id).replace(/[^\d]/g, "") + '"]');
    // Confirmed: the value, now a plain link, where it shows (wide); else, and after Wrong, remove, the name.
    var value = row && act === "confirm" ? row.querySelector(kind === "email" ? ".ct-p-email a.ct-p-mail" : ".ct-p-phone a") : null;
    var to = value && value.getClientRects().length ? value : row && row.querySelector(".ct-p-name");
    if (to && to.focus) to.focus();
    BD.unconfirmed.settled(kind, act, r);
  }

  /** A row's warning sign: its confirm box. */
  function openUnconfirmed(sign) {
    var row = sign.closest(".ct-person"), acct = sign.closest(".ct-acct");
    var a = acct && account(acct.getAttribute("data-tab"), acct.getAttribute("data-acct"));
    var p = a && row && (a.people || []).filter(function (x) { return String(x.id) === row.getAttribute("data-contact"); })[0];
    var kind = sign.getAttribute("data-unc");
    if (!p || !p["unconfirmed_" + kind]) return;
    BD.unconfirmed.open(sign, uncOpts(p, kind, acct.getAttribute("data-tab")));
  }

  /** Results waiting (#1104, spec #1102 S1; BD.waiting): an empty email or phone with a found one still to pick
   *  reads "Found, pick one", a link to the person's page (its results box), instead of "No email" / "No phone".
   *  Not on the Archived tab: nobody picks for an Archived account's people until it is restored. */
  function waitingHtml(p, kind, tab, href) {
    return tab !== "archived" && BD.waiting.on(p, kind) ? BD.waiting.linkHTML({ kind: kind, name: p.name, href: href }) : "";
  }

  function personHtml(p, tab, hit, a) {
    var href = BD.pageHref("/bd/contact.html?id=", p.id);
    var tel = BD.telHref(p);
    var phone = BD.fmtPhone(p.phone);
    // A Gmail new-email window in a new tab (BD.gmailComposeHref), not the computer's own mail app.
    // With the person's Gmail connected, a click opens a blank draft in their own Gmail instead (the
    // list's click handler, BD.gmail.composeClick; Hanz, 2026-12-09). An Unconfirmed email is text in the
    // caution style, never a Gmail link, until somebody confirms it (#1064 settled question 8). So is anyone's
    // on the Archived tab, until the company is restored (#1019): the link opened Gmail with no server check.
    var asleep = tab === "archived";        // an Archived account's people: nobody to call, write or star (#1017)
    var unconfirmedEmail = !!(p.email && p.unconfirmed_email);
    var mail = p.email && !unconfirmedEmail && !asleep ? BD.gmailComposeHref(p.email, S.me && S.me.email) : "";
    var emailHtml = unconfirmedEmail
      ? BD.unconfirmed.valueHTML(uncOpts(p, "email", tab), '<span class="ct-p-unc-mail" title="' + esc(p.email) + '">' + esc(p.email) + "</span>") + draftLinkHtml(p, tab)
      : mail ? '<a class="ct-p-mail" href="' + esc(mail) + '" target="_blank" rel="noopener noreferrer" title="' + esc(p.email) + '">' + esc(p.email) + "</a>" +
        draftLinkHtml(p, tab)
      : p.email ? '<span class="ct-p-text-mail" title="' + esc(p.email) + '">' + esc(p.email) + "</span>"
      : waitingHtml(p, "email", tab, href) || '<span class="ct-none">No email</span>';
    var waitPhone = phone ? "" : waitingHtml(p, "phone", tab, href);
    var match = !!(hit && hit.people.indexOf(p.id) !== -1);
    // At phone width an Unconfirmed phone, its sign and the whole number, is a line of its own under the
    // name (#1067, settled question 21; bd.css .ct-person.has-uphone): beside Call it would not fit.
    var uphone = !!(phone && p.unconfirmed_phone);
    if (asleep) tel = "";
    return '<div class="ct-person' + BD.primaryClass(p) + (match ? " is-match" : "") + (uphone ? " has-uphone" : "") + '" data-contact="' + esc(p.id) + '" role="listitem">' +
      '<div class="ct-p-who">' + (BD.primaryHTML(p, !asleep && mayMarkPrimary(p), a && a.name, "ct-ps-" + tab + "-" + p.id) ||
        '<span class="ct-pstar-gap" aria-hidden="true"></span>') + BD.avatarHTML(p, "sm") +
      '<span class="who"><a class="who-name ct-p-name" href="' + esc(href) + '">' + esc(p.name) + "</a>" +
      (match ? '<span class="sr-only"> (matches your search)</span>' : "") +
      (p.title ? '<span class="who-sub">' + esc(p.title) + "</span>" : "") +
      '<span class="who-sub ct-p-sub-phone">' + (phone ? esc(phone) : waitPhone || "No phone") + "</span></span></div>" +
      (uphone ? '<div class="ct-p-uphone">' + phoneHtml(p, "", phone, tab) + "</div>" : "") +
      '<div class="ct-p-phone">' + (tel ? phoneHtml(p, tel, phone, tab) : (phone && !uphone ? esc(phone) : waitPhone || '<span class="ct-none">No phone</span>')) + "</div>" +
      '<div class="ct-p-email">' + emailHtml + "</div>" +
      '<div class="ct-p-status">' + BD.statusPill(p) + cadPill(p) + "</div>" +
      '<div class="ct-p-last">' + (p.last_connection_at ? esc(BD.fmtBizDate(p.last_connection_at)) : '<span class="ct-none">Never</span>') + "</div>" +
      '<div class="ct-p-call">' + (tel ? '<a class="btn-call" href="' + esc(tel) + '" aria-label="Call ' + esc(p.name) + ", " +
        esc(phone) + esc(BD.unconfirmed.callWords(!!p.unconfirmed_phone)) + '">' + ico("phone", 18) + "</a>" : "") + "</div>" +
      // The trash (#853) in the row's last column, after Call, so it lines up down the list (Hanz,
      // 2026-12-04: "far right, by the Call button"); an empty cell of the same width where the viewer
      // may not delete this person.
      '<div class="ct-p-trash">' + (BD.mayDeleteContact(S.can, S.me, p) ? '<button type="button" class="btn btn-icon btn-sm ct-p-del" id="ct-del-' +
        tab + "-" + esc(p.id) + '" data-act="delete-person" aria-label="Delete ' + esc(p.name) + ' for good" title="Delete for good">' +
        ico("trash", 16) + "</button>" : "") + "</div></div>";
  }

  function accountHtml(a, tab) {
    var k = key(tab, a.id);
    var hit = S.hits ? S.hits[tab][a.id] : null;
    var open = !!S.open[k];
    var n = Number(a.people_count) || 0;
    var meta = [a.city, a.industry].filter(Boolean).join(" · ");
    var owner = a.owner
      ? BD.avatarHTML(a.owner, "sm") + '<span class="ct-owner">' + esc(BD.nameOf(a.owner)) +
        (a.other_owners ? ' <span class="ct-plus">+' + esc(a.other_owners) + "</span>" : "") + "</span>"
      : '<span class="ct-owner ct-none">No owner</span>';
    var pid = "ct-p-" + tab + "-" + a.id;
    var out = '<div class="ct-acct' + (open ? " is-open" : "") + '" data-acct="' + esc(a.id) + '" data-tab="' + tab + '">' +
      '<div class="ct-acct-head">' +
      '<button type="button" class="ct-acct-toggle" id="ct-a-' + tab + "-" + esc(a.id) + '" aria-expanded="' + (open ? "true" : "false") +
      '" aria-controls="' + pid + '">' +
      BD.coIconHTML() +
      '<span class="ct-acct-main"><span class="ct-acct-name bd-co-name">' + esc(a.name) + "</span>" +
      '<span class="ct-acct-meta">' + esc(meta) + '<span class="ct-phone-only">' + (meta ? " · " : "") + esc(peopleWord(n)) + "</span></span>" +
      (tab === "archived" ? archivedFlag(a) : tab === "done" ? doneFlag(a) : flags(a)) + "</span>" +
      '<span class="ct-c-people">' + esc(peopleWord(n)) + "</span>" +
      '<span class="ct-c-owner">' + owner + "</span>" +
      '<span class="ct-c-last">' + esc(lastWords(a.last_connection_at)) + "</span>" +
      BD.coChevHTML() + "</button>" +
      (tab === "done" ? doneUndoHtml(a) : tab !== "archived" && (S.can.move_company === true || mayStartWeek(a) || rwItems(a, tab).length)
        ? '<button type="button" class="btn btn-icon btn-sm ct-more" id="ct-m-' + tab + "-" + esc(a.id) + '" data-more aria-label="More for ' +
          esc(a.name) + '" aria-haspopup="menu" aria-expanded="false">' + ico("more", 20) + "</button>"
        : '<span class="ct-more-gap" aria-hidden="true"></span>') +
      "</div>";
    if (open) {
      if (tab === "archived") out += archivedPanelHtml(a);
      out += '<div class="ct-people" id="' + pid + '" role="list" aria-label="People at ' + esc(a.name) + '">' +
        (a.people || []).map(function (p) { return personHtml(p, tab, hit, a); }).join("") + "</div>" +
        '<div class="ct-people-foot"><span>' + esc(peopleWord(n)) + " at " + esc(a.name) + "</span>" +
        (S.can.add_contact === true && tab !== "archived" && tab !== "done"
          ? '<a class="btn-link" href="' + esc(BD.pageHref("/bd/add.html?company=", a.id)) + '">' + ico("plus", 16) + "Add someone here</a>"
          : "") + "</div>";
    }
    return out + "</div>";
  }

  function emptyHtml(icon, title, act, label) {
    return '<div class="empty"><div class="empty-ico">' + ico(icon, 22) + '</div><p class="empty-title">' + esc(title) + "</p>" +
      (act ? '<button type="button" class="btn" data-act="' + act + '">' + esc(label) + "</button>" : "") + "</div>";
  }

  /** Previous, the page numbers (the one shown is aria-current="page"; a gap is an ellipsis), the
   *  phone's "Page N of M" and Next; Previous and Next are disabled at the ends. */
  function pagerHtml(pg) {
    var btn = function (page, label, on, extra) {
      return '<button type="button" class="btn btn-sm ct-pg' + (extra ? " ct-pg-num" : "") + '" data-page="' + esc(page) + '"' +
        (on ? "" : ' disabled aria-disabled="true"') + (extra || "") + ">" + esc(label) + "</button>";
    };
    return '<span class="ct-range">' + esc(pg.text) + "</span>" +
      '<span class="ct-pages">' + btn("prev", "Previous", pg.prev) +
      pg.items.map(function (n) {
        return typeof n !== "number"
          ? '<span class="ct-pg-gap" aria-hidden="true">' + esc(n) + "</span>"
          : btn(n, String(n), true, ' aria-label="Page ' + n + '"' + (n === pg.page ? ' aria-current="page"' : ""));
      }).join("") +
      '<span class="ct-pg-of">Page ' + esc(pg.page) + " of " + esc(pg.pages) + "</span>" +
      btn("next", "Next", pg.next) + "</span>";
  }

  function renderPager(pg) {
    var nav = $("ct-pager");
    if (!nav) return;
    nav.hidden = pg.pages < 2;
    nav.innerHTML = nav.hidden ? "" : pagerHtml(pg);
  }

  function renderList() {
    var box = $("ct-list");
    if (!box) return;
    box.setAttribute("aria-busy", "false");
    var every = shown();
    // The page shown: a page past the end (a row moved away, a shorter search) is the last one.
    var pg = BD.pageModel(every.length, S.page, PAGE_ROWS);
    if (pg.page !== S.page) { S.page = pg.page; syncUrl(); }
    var list = every.slice(pg.start, pg.end);
    S.pageFirst = list[0] || null;
    var html;
    if (!S.lists[S.tab].length && !S.hits) {
      html = emptyHtml(S.tab === "archived" ? "archive" : S.tab === "done" ? "check-circle" : "users",
        { bd: "No BD accounts yet.", maintenance: "No maintenance accounts yet.", archived: "No archived accounts.",
          done: "No companies are marked Done." }[S.tab]);
    } else if (!list.length) {
      html = S.hits
        ? emptyHtml("search", "No account or person matches “" + S.q + "”.", "clear-search", "Clear search")
        : emptyHtml("check-circle", "All tidy here. No account matches this filter.", "show-all", "Show every account");
    } else {
      html = '<div class="ct-colhead' + (S.tab === "done" ? " is-done" : "") + '" aria-hidden="true"><span></span><span>Account</span><span>People</span><span>Owner</span>' +
        "<span>Last connection</span><span></span></div>" +
        '<div class="ct-accts">' + list.map(function (a) { return accountHtml(a, S.tab); }).join("") + "</div>";
    }
    box.innerHTML = html;
    renderPager(pg);
    renderCount();
    return pg;
  }

  /** Page `n` of the list: written in the address, the top of the list brought into view (it sits
   *  under the tool's top bar once scrolled past), focus on its first row, and "Page N of M" said. */
  function goPage(n) {
    if (!(n >= 1) || n === S.page) return;
    S.page = n;
    var pg = renderList();
    syncUrl();
    var box = $("ct-list");
    if (box && box.getBoundingClientRect && box.getBoundingClientRect().top < TOP_BAR && box.scrollIntoView) {
      box.scrollIntoView({ block: "start" });
    }
    var row = S.pageFirst && $("ct-a-" + S.tab + "-" + S.pageFirst.id);
    if (row && row.focus) row.focus({ preventScroll: true });
    else focusId("ct-tab-" + S.tab);
    if (pg) BD.announce("Page " + pg.page + " of " + pg.pages);
  }

  // ── search ─────────────────────────────────────────────────────────────────────────────────
  /** The count line under a search: what it found here, how many more on the other tab, Clear. */
  function searchWords() {
    var here = S.hits[S.tab], others = otherHits();
    var ids = Object.keys(here);
    var there = others[0];
    var nOther = there ? Object.keys(S.hits[there]).length : 0;
    var found = {};
    ids.forEach(function (id) { here[id].people.forEach(function (pid) { found[pid] = id; }); });
    var pids = Object.keys(found);
    var first;
    if (!ids.length) first = "";
    else if (ids.length === 1 && pids.length === 1) {
      var acc = account(S.tab, ids[0]);
      var who = (acc ? acc.people || [] : []).filter(function (p) { return String(p.id) === pids[0]; })[0];
      first = (who ? who.name : "1 person") + " at " + (acc ? acc.name : "this account") + ".";
    } else if (!pids.length) first = plural(ids.length, "account") + (ids.length === 1 ? " matches." : " match.");
    else first = plural(ids.length, "account") + " and " + peopleWord(pids.length) + " match.";
    var more = nOther ? nOther + " more on the " + TAB_NAME[there] + " tab." : "";
    return { first: first, more: more, there: there || null };
  }

  function renderCount() {
    var p = $("ct-count");
    if (!p) return;
    if (!S.hits || !Object.keys(S.hits[S.tab]).length) {
      if (S.hits && otherHits().length) {
        var w0 = searchWords();
        p.hidden = false;
        p.innerHTML = '<button type="button" class="btn-link" data-act="other-tab">' + esc(w0.more) + "</button>";
        return;
      }
      p.hidden = true;
      p.innerHTML = "";
      return;
    }
    var w = searchWords();
    p.hidden = false;
    p.innerHTML = "<span>" + esc(w.first) + "</span>" +
      (w.more ? ' <button type="button" class="btn-link" data-act="other-tab">' + esc(w.more) + "</button>" : "") +
      ' <button type="button" class="btn-link" data-act="clear-search">Clear search</button>';
  }

  function announceSearch() {
    if (!S.hits) return;
    var here = Object.keys(S.hits[S.tab]).length, there = otherHits().length;
    if (!here && !there) { BD.announce("No account or person matches."); return; }
    var w = searchWords();
    BD.announce((w.first ? w.first + " " : "") + w.more);
  }

  /** quiet: asked again after a move or an import, whose toast says what happened (no second announcement). */
  function search(q, quiet) {
    S.q = q;
    S.seq += 1;
    var seq = S.seq;
    syncUrl();
    if (!q) {
      S.hits = null;
      render();
      return Promise.resolve();
    }
    return Api.get("/api/bd/contacts/search?q=" + encodeURIComponent(q)).then(function (r) {
      if (seq !== S.seq) return;
      var hits = noHits();
      (r.items || []).forEach(function (it) {
        if (!hits[it.tab] || !it.account) return;
        hits[it.tab][it.account.id] = { people: (it.people || []).map(function (p) { return p.id; }), account: !!it.account_match };
      });
      S.hits = hits;
      S.chip = "all";
      // Stay on this tab when it has a hit; else go where the first one is. Never the Done tab (#1020): a
      // search typed there goes to the first hit's tab, or BD accounts when there is none.
      if (!Object.keys(hits[S.tab]).length) {
        var found = TABS.filter(function (t) { return Object.keys(hits[t]).length; })[0];
        if (found) S.tab = found;
        else if (S.tab === "done") S.tab = "bd";
      }
      TABS.forEach(function (t) { Object.keys(hits[t]).forEach(function (id) { S.open[key(t, id)] = true; }); });
      syncUrl();
      render();
      if (!quiet) announceSearch();
    }, function (e) {
      if (seq !== S.seq) return;
      S.hits = null;
      render();
      var p = $("ct-count");
      if (p) { p.hidden = false; p.innerHTML = '<span class="ct-error">' + esc(errText(e)) + "</span>"; }
      BD.announce(errText(e), true);
    });
  }

  function clearSearch() {
    var box = $("ct-q");
    if (box) box.value = "";
    S.page = 1;
    search("");
    focusId("ct-q");
  }

  // ── make maintenance account / move back to BD ─────────────────────────────────────────────
  function moveWords(a, tab) {
    var n = Number(a.people_count) || 0;
    var moves = peopleWord(n) + (n === 1 ? " moves" : " move");
    return tab === "bd"
      ? { to: "maintenance", title: "Make " + a.name + " a maintenance account?", text: moves + " to the Maintenance tab.",
          yes: "Make maintenance account" }
      : { to: "bd", title: "Move " + a.name + " back to BD?", text: moves + " to the BD tab.", yes: "Move back to BD" };
  }

  function openMore(btn) {
    var row = btn.closest(".ct-acct");
    if (!row) return;
    var tab = row.getAttribute("data-tab");
    var a = account(tab, row.getAttribute("data-acct"));
    var items = [];
    if (tab === "maintenance" && mayStartWeek(a)) {
      items.push({ act: "start-week", label: a.start_week ? "Change first follow-up week" : "Set first follow-up week",
        icon: "calendar" });
    }
    items = items.concat(rwItems(a, tab));
    if (S.can.move_company === true) {
      items.push(tab === "bd"
        ? { act: "to-maintenance", label: "Make maintenance account", icon: "arrow-right" }
        : { act: "to-bd", label: "Move back to BD", icon: "arrow-left" });
    }
    BD.menu(btn, items);
  }

  /** The page's own Undo for move `m` of account `a`, under the tabs, until the server's window shuts
   *  (undo_until; the full two minutes when the PC clock disagrees with it). One at a time. */
  function showUndo(m, a, words) {
    hideUndo();
    var line = $("ct-moved");
    if (!line) return;
    var ms = Date.parse(m.undo_until) - Date.now();
    if (!(ms > 0 && ms <= UNDO_WINDOW_MS)) ms = UNDO_WINDOW_MS;
    var what = m.to === "maintenance" ? "making " + a.name + " a maintenance account" : "moving " + a.name + " back to BD";
    line.innerHTML = "<span>" + esc(words) + '</span><button type="button" class="btn-link" id="ct-moved-undo">Undo' +
      '<span class="sr-only"> ' + esc(what) + "</span></button>";
    line.hidden = false;
    S.undo = { m: m, a: a, timer: setTimeout(hideUndo, ms) };
  }

  /** Takes the page's Undo away; focus on it goes to the open tab, never to the page. */
  function hideUndo() {
    if (S.undo) clearTimeout(S.undo.timer);
    S.undo = null;
    var line = $("ct-moved");
    if (!line || line.hidden) return;
    var had = !!(line.contains && document.activeElement && line.contains(document.activeElement));
    line.hidden = true;
    line.innerHTML = "";
    if (had) focusId("ct-tab-" + S.tab);
  }

  /** Both tabs again, after a move, an Undo or an import; a search on show is asked again too, so its
   *  hits follow a company to the tab it is on now. */
  function reload() {
    return loadLists().then(function () { return S.q ? search(S.q, true) : render(); });
  }

  // ── delete a person for good (#853) ────────────────────────────────────────────────────────
  /** Takes person `pid` off account `aid` of `tab` in the page's own copy: the row shows them gone at
   *  once, and an account with nobody left on this tab leaves it. */
  function dropPerson(tab, aid, pid) {
    var a = account(tab, aid);
    if (!a) return;
    var before = (a.people || []).length;
    a.people = (a.people || []).filter(function (p) { return String(p.id) !== String(pid); });
    if (a.people.length < before) a.people_count = Math.max(0, (Number(a.people_count) || 0) - 1);
    if (!a.people_count) S.lists[tab] = S.lists[tab].filter(function (x) { return x !== a; });
  }

  function deletePerson(btn) {
    var row = btn.closest(".ct-acct"), el = btn.closest(".ct-person");
    var tab = row && row.getAttribute("data-tab");
    var a = row && account(tab, row.getAttribute("data-acct"));
    var id = el && el.getAttribute("data-contact");
    var p = a && (a.people || []).filter(function (x) { return String(x.id) === String(id); })[0];
    if (!p) return;
    BD.confirmDeleteContact(p.name).then(function (yes) {
      if (!yes) return;
      BD.setBusy(btn, true);
      var gone = function () {
        dropPerson(tab, a.id, p.id);
        render();
        var here = "ct-a-" + tab + "-" + a.id;
        focusId($(here) ? here : "ct-tab-" + tab);
        BD.toast(p.name + " was deleted for good.", { kind: "ok" });
        // Then both tabs again, for the account's owner and last live talk without them.
        return reload().then(function () { focusId($(here) ? here : "ct-tab-" + S.tab); }, function () { return null; });
      };
      BD.deleteContact(p.id).then(gone, function (e) {      // a 404 (deleted already) resolves too
        BD.setBusy(btn, false);
        BD.toast(errText(e), { kind: "error" });
        return null;
      });
    });
  }

  function move(btn) {
    var row = btn.closest(".ct-acct");
    var tab = row && row.getAttribute("data-tab");
    var a = row && account(tab, row.getAttribute("data-acct"));
    if (!a) return;
    var w = moveWords(a, tab);
    BD.dialog({ title: w.title, text: w.text, yes: w.yes, no: "Cancel" }).then(function (yes) {
      if (!yes) return;
      BD.setBusy(btn, true);
      Api.post(Api.path("contacts", "accounts", a.id, "move"), { to: w.to }).then(function (r) {
        var m = r.move || {};
        // What came off: open BD calls going to maintenance; the pinned maintenance follow-up coming back.
        // Nothing is added mid-week (#859): a due follow-up comes up on a Friday list.
        var off = w.to === "maintenance" ? plural(m.calls_off, "call") : plural(m.calls_off, "maintenance follow-up");
        var words = (w.to === "maintenance" ? a.name + " is a maintenance account." : a.name + " is back on the BD tab.") +
          (m.calls_off ? " " + off + " came off this week's list." : "") +
          (m.due ? " " + plural(m.due, "follow-up") + (m.due === 1 ? " is" : " are") +
            " due and will come up on a Friday list." : "");
        var offer = function () {
          // Its handle rides with the move, so an Undo from either place closes the toast's Undo too.
          m.closeToast = BD.toast(words, { kind: "ok", ms: UNDO_MS,
            action: { label: "Undo", onClick: function () { undo(m, a); } } });
          showUndo(m, a, words);
          focusId("ct-moved-undo");
          BD.announce(words + " Undo is available.");
        };
        // The move is made: its Undo is offered even when the list then fails to reload.
        return reload().then(offer, offer);
      }, function (e) {
        BD.setBusy(btn, false);
        BD.toast(errText(e), { kind: "error" });
      });
    });
  }

  function undo(m, a) {
    // The page's Undo stays focusable while it is asked (disabling it would drop focus to the page).
    var held = S.undo && S.undo.m === m ? S.undo : null;
    if (held) held.busy = true;
    // One Undo asked: the toast's goes at once (it cannot be pressed again while this is asked); the
    // page's stays until it is done, so a failed Undo can be asked again from there.
    if (typeof m.closeToast === "function") m.closeToast();
    Api.post(Api.path("contacts", "accounts", "moves", m.id, "undo"), {}).then(function () {
      if (held && S.undo === held) hideUndo();
      var said = function () {
        BD.toast("Put back: " + a.name + " is on the " + TAB_NAME[m.to === "maintenance" ? "bd" : "maintenance"] + " tab again.", { kind: "ok" });
      };
      return reload().then(function () {
        focusId("ct-tab-" + S.tab);
        said();
      }, said);
    }, function (e) {
      if (held) held.busy = false;
      BD.toast(errText(e), { kind: "error" });
    });
  }

  // ── the Archived tab (#1017) ───────────────────────────────────────────────────────────────
  /** A collapsed Archived row's line: "Archived Dec 15, 2026 by Avery Quill". */
  function archivedFlag(a) {
    var by = a.archived_by && a.archived_by.name;
    return '<span class="ct-flags"><span class="pill pill-neutral ct-archived-pill">' + BD.icon("archive", 14) +
      esc("Archived " + (a.archived_at ? BD.fmtBizDate(a.archived_at) : "") + (by ? " by " + by : "")) + "</span></span>";
  }

  /** "the BD tab", "the Maintenance tab", "the BD and Maintenance tabs". */
  function cameFrom(a) {
    var t = (a.tabs || []).map(function (x) { return TAB_NAME[x]; }).filter(Boolean);
    if (!t.length) return "";
    return "It goes back to the " + t.join(" and ") + (t.length > 1 ? " tabs" : " tab") + " when restored.";
  }

  /** An opened Archived row's top: who, when and why, where Restore puts it, and Restore. */
  function archivedPanelHtml(a) {
    var may = BD.mayArchiveCompany(S.can, S.me, a.account_owner || a.owner);
    return '<div class="ct-archived" role="group" aria-label="' + esc(a.name) + ' is archived">' +
      '<p class="ct-archived-text">' + BD.icon("archive", 18) + "<span>" + esc(BD.archivedWords(a.name, a)) +
      (cameFrom(a) ? " " + esc(cameFrom(a)) : "") + "</span></p>" +
      (may ? '<button type="button" class="btn ct-restore" id="ct-restore-' + esc(a.id) + '" data-act="restore">' +
        BD.icon("undo", 18) + "Restore<span class=\"sr-only\"> " + esc(a.name) + "</span></button>" : "") + "</div>";
  }

  function restoreAccount(btn) {
    var row = btn.closest(".ct-acct");
    var a = row && account("archived", row.getAttribute("data-acct"));
    if (!a) return;
    BD.setBusy(btn, true);
    BD.archiveCompany(a.id, { archived: false }).then(function () {
      var back = (a.tabs || [])[0] || "bd";
      var words = "Restored. " + a.name + " is back on the " + TAB_NAME[back] + " tab.";
      var said = function () {
        focusId("ct-tab-" + S.tab);
        BD.toast(words, { kind: "ok" });
        BD.announce(words);
      };
      return reload().then(said, said);
    }, function (e) {
      BD.setBusy(btn, false);
      BD.toast(errText(e), { kind: "error" });
    });
  }

  // ── the Done tab (#1020) ───────────────────────────────────────────────────────────────────
  /** "Done Nov 4, 2026 by Avery Quill", or "Done Nov 4, 2026" when nobody was recorded. */
  function doneWords(a) {
    return "Done" + (a.done_at ? " " + BD.fmtBizDate(a.done_at) : "") + (a.done_by_name ? " by " + a.done_by_name : "");
  }

  /** When it comes back: "Back on This Week the week of Jan 11" when its list has a return week (#1108),
   *  else "Back the week of Nov 9" (maintenance), "Due again from Jan 19, 2027" (BD), or "Due, waiting for
   *  a spot on the 10" once that week has come or that date has passed. */
  function backWords(a) {
    if (a.return_week) return BD.backOnWords(a.return_week, S.today);
    if (a.waiting) return "Due, waiting for a spot on the 10";
    if (a.tab === "maintenance" && a.back_week) return "Back the week of " + BD.fmtMonthDay(a.back_week, S.today);
    if (a.due_again_from) return "Due again from " + BD.fmtMonthDay(a.due_again_from, S.today);
    return "";
  }

  /** A Done line's words, under the company's name: who and when, then when it comes back. */
  function doneFlag(a) {
    var back = backWords(a);
    return '<span class="ct-flags"><span class="pill pill-ok ct-done-pill">' + BD.icon("check", 14) + esc(doneWords(a)) + "</span>" +
      (back ? '<span class="pill ' + (a.waiting ? "pill-warn" : "pill-neutral") + ' ct-back">' + esc(back) + "</span>" : "") +
      naPill(a) + "</span>";
  }

  /** "Email to write" while the company's No-answer email is still due (#991): Done never takes it away, so
   *  the line keeps saying so until the email is saved. Whose it is for anyone but its owner. */
  function naPill(a) {
    var na = a.no_answer_email;
    if (!na || na.state !== "due") return "";
    var who = na.for_me === true ? "" : " (" + (BD.firstName(na.owner) || "the owner") + "'s)";
    return '<span class="pill pill-warn ct-na">' + BD.icon("mail", 14) + esc("Email to write" + who) + "</span>";
  }

  /** The line's Undo (only where the server says `undo`), else a gap of the same width, so the columns line up. */
  function doneUndoHtml(a) {
    return a.undo
      ? '<button type="button" class="btn btn-sm ct-done-undo" id="ct-undo-' + esc(a.id) + '" data-act="done-undo" aria-label="Undo Done for ' +
        esc(a.name) + '">Undo</button>'
      : '<span class="ct-done-gap" aria-hidden="true"></span>';
  }

  /** Undo on a Done line: This Week's reopen of its row, then every tab again; the company leaves the tab. */
  function undoDone(btn) {
    var row = btn.closest(".ct-acct");
    var a = row && account("done", row.getAttribute("data-acct"));
    if (!a || btn.disabled) return;
    BD.setBusy(btn, true);
    Api.post(Api.path("tasks", a.task_id, "reopen"), {}).then(function (r) {
      // Only "open" puts it back on This Week. On the weekend after the Friday batch the row goes to next week's
      // list: the line's task answers "carried", or "snoozed" when its person no longer qualifies.
      var here = r && r.task && r.task.status === "open";
      var words = "Undone. " + a.name + (here ? " is back on This Week." : " is on next week's list.");
      var said = function () {
        focusId("ct-tab-" + S.tab);
        BD.toast(words, { kind: "ok" });
        BD.announce(words);
      };
      return reload().then(said, said);
    }, function (e) {
      // Refused (already undone in another tab, or the row can no longer carry): say why, then catch up, so a
      // stale line does not stay with a working Undo.
      BD.setBusy(btn, false);
      BD.toast(errText(e), { kind: "error" });
      reload().then(null, function () {});      // the toast has said why; a failed load keeps the page as it is
    });
  }

  // ── drawing it all ─────────────────────────────────────────────────────────────────────────
  function render() {
    renderHead();
    renderTools();
    renderTidy();
    renderList();
  }

  function pickTab(t, focus) {
    if (TABS.indexOf(t) === -1 || t === S.tab) return;
    S.tab = t;
    S.page = 1;
    syncUrl();
    render();
    if (focus) focusId("ct-tab-" + t);
  }

  function pickChip(k) {
    S.chip = S.chip === k || k === "all" || !chipOf(k) ? "all" : k;
    if (S.tab !== "bd") S.tab = "bd";
    S.page = 1;
    syncUrl();
    render();
  }

  function toggle(btn) {
    var row = btn.closest(".ct-acct");
    if (!row) return;
    var k = key(row.getAttribute("data-tab"), row.getAttribute("data-acct"));
    S.open[k] = !S.open[k];
    renderList();
    focusId(btn.id);
  }

  function wire() {
    var q = $("ct-q");
    if (q) {
      q.value = S.q;
      // A new term goes back to page 1; a key that leaves the term as it was keeps the page.
      var typed = BD.debounce(function () {
        var v = q.value.trim();
        if (v !== S.q) S.page = 1;
        search(v);
      }, 250);
      q.addEventListener("input", typed);
      q.addEventListener("keydown", function (e) { if (e.key === "Escape" && q.value) { e.preventDefault(); clearSearch(); } });
    }
    setHtml("ct-q-ico", ico("search", 18));
    var sel = $("ct-sort");
    if (sel) {
      sel.addEventListener("change", function () {
        S.sort = sortAllowed(sel.value) ? sel.value : "name";
        S.page = 1;                 // a new order is a new list: its first page
        syncUrl();
        renderList();
      });
    }
    var pager = $("ct-pager");
    if (pager) {
      pager.addEventListener("click", function (e) {
        var b = e.target.closest && e.target.closest("[data-page]");
        if (!b || b.disabled) return;
        var w = b.getAttribute("data-page");
        goPage(w === "prev" ? S.page - 1 : (w === "next" ? S.page + 1 : Number(w)));
      });
    }

    var tabs = $("ct-tabs");
    if (tabs) {
      // A Call from a person row (the phone icon or the number) arms the Call recorder like This
      // Week's and the contact page's Call (#846; Hanz, 2026-12-02). The tel: link dials as before.
      document.addEventListener("click", function (e) {
        var a = e.target.closest && e.target.closest('.ct-person a[href^="tel:"]');
        var row = a && a.closest(".ct-person");
        if (!row || S.can.send !== true) return;
        BD.recorder.called(row.getAttribute("data-contact"), a.getAttribute("href").replace(/^tel:/, ""));
        if (BD.recorder.state() === "on") BD.toast("Recording this call. It shows up on the contact when you hang up.", { kind: "info" });
      });
      tabs.addEventListener("click", function (e) {
        var b = e.target.closest && e.target.closest("[data-tab]");
        if (b) pickTab(b.getAttribute("data-tab"), false);
      });
      tabs.addEventListener("keydown", function (e) {
        if (e.key !== "ArrowRight" && e.key !== "ArrowLeft" && e.key !== "Home" && e.key !== "End") return;
        e.preventDefault();
        var to = e.key === "Home" ? TABS[0] : (e.key === "End" ? TABS[TABS.length - 1]
          : nextTab(S.tab, e.key === "ArrowRight" ? 1 : -1));
        pickTab(to, true);
      });
    }
    var chips = $("ct-chips");
    if (chips) {
      chips.addEventListener("click", function (e) {
        var c = e.target.closest && e.target.closest("[data-chip]");
        if (c) pickChip(c.getAttribute("data-chip"));
      });
    }
    var tidy = $("ct-tidy");
    if (tidy) {
      tidy.addEventListener("click", function (e) {
        var card = e.target.closest && e.target.closest('[data-tidy="unknown"]');
        if (card) {
          S.unknownOpen = !S.unknownOpen;
          card.setAttribute("aria-expanded", S.unknownOpen ? "true" : "false");
          renderUnknown();
          return;
        }
        var dismiss = e.target.closest && e.target.closest('[data-act="unknown-dismiss"]');
        if (dismiss) dismissUnknown(dismiss);
      });
    }
    var moved = $("ct-moved");
    if (moved) {
      moved.addEventListener("click", function (e) {
        var b = e.target.closest && e.target.closest("#ct-moved-undo");
        if (b && S.undo && !S.undo.busy) undo(S.undo.m, S.undo.a);
      });
    }
    var count = $("ct-count");
    if (count) {
      count.addEventListener("click", function (e) {
        var b = e.target.closest && e.target.closest("[data-act]");
        if (!b) return;
        if (b.getAttribute("data-act") === "clear-search") clearSearch();
        else if (b.getAttribute("data-act") === "other-tab") { var w = searchWords(); if (w.there) pickTab(w.there, true); }
      });
    }
    var list = $("ct-list");
    if (list) {
      list.addEventListener("click", function (e) {
        var t = e.target;
        if (!t.closest) return;
        var more = t.closest("[data-more]");
        if (more) { openMore(more); return; }
        // An Unconfirmed value's warning sign (#1067): its confirm box.
        var sign = t.closest("button.unc-sign");
        if (sign) { openUnconfirmed(sign); return; }
        var mail = t.closest("a.ct-p-mail");
        if (mail) {
          var who = mail.closest(".ct-person");
          // Refused for the address (#1068: the email became an Unconfirmed email after the list was
          // drawn): the tab is closed and the list is read again, so the email shows as text.
          BD.gmail.composeClick(e, mail, who && who.getAttribute("data-contact"), function () { reload(); });
          return;
        }
        var tg = t.closest(".ct-acct-toggle");
        if (tg) { toggle(tg); return; }
        var act = t.closest("[data-act]");
        if (act && act.getAttribute("data-act") === "clear-search") clearSearch();
        else if (act && act.getAttribute("data-act") === "show-all") pickChip("all");
        else if (act && act.getAttribute("data-act") === "delete-person") deletePerson(act);
        else if (act && act.getAttribute("data-act") === "primary-person") togglePrimary(act);
        else if (act && act.getAttribute("data-act") === "restore") restoreAccount(act);
        else if (act && act.getAttribute("data-act") === "done-undo") undoDone(act);
      });
      // A right-click on a company row opens its "..." menu (for whoever has one; else the browser's).
      list.addEventListener("contextmenu", function (e) {
        var head = e.target.closest && e.target.closest(".ct-acct-head");
        var more = head && head.querySelector("[data-more]");
        if (!more || (e.target.closest && e.target.closest("a"))) return;
        e.preventDefault();
        openMore(more);
      });
      list.addEventListener("bd-menu", function (e) {
        var d = e.detail || {};
        if (d.act === "to-maintenance" || d.act === "to-bd") move(d.anchor);
        if (d.act === "start-week") startWeek(d.anchor);
        var rw = /^rw-(change|clear):(\d+)$/.exec(d.act || "");
        if (rw) returnWeek(d.anchor, rw[2], rw[1] === "clear");
      });
    }

    var imp = $("ct-import"), file = $("ct-import-file");
    if (imp && file) {
      imp.innerHTML = ico("upload", 18) + "<span>Import</span>" + (S.can.admin_area === true ? ico("chev-down", 16) : "");
      // A menu (and so "collapsed" / "expanded") only for someone the Admin page opens for.
      if (S.can.admin_area === true) {
        imp.setAttribute("aria-haspopup", "menu");
        imp.setAttribute("aria-expanded", "false");
      }
      imp.addEventListener("click", function () {
        // Past imports are on Admin, which opens for admin_area: anyone else goes straight to the file.
        if (S.can.admin_area !== true) { file.click(); return; }
        var last = S.lastImport && S.lastImport.started_at ? "Last one " + BD.fmtDay(S.lastImport.started_at, S.today) : "";
        BD.menu(imp, [{ act: "import-file", label: "Upload a workbook", icon: "upload" },
          { act: "imports", label: "Past imports", icon: "history", href: "/bd/admin.html#ad-s-imports", sub: last }]);
      });
      imp.addEventListener("bd-menu", function (e) {
        if (e.detail && e.detail.act === "import-file") file.click();
      });
      file.addEventListener("change", function () {
        var f = file.files && file.files[0];
        file.value = "";
        if (!f) return;
        BD.importWorkbook(f, {
          returnFocus: function () { return $("ct-import"); },
          onImported: function () { reload(); },
        });
      });
    }
    var add = $("ct-add");
    if (add) add.innerHTML = ico("plus", 18) + "<span>Add contact</span>";
    // Words that belong to one value (an Unconfirmed phone's "Found on <page>", #1067) show on hover,
    // keyboard focus and tap.
    BD.tips.wire();
  }

  // ── start ──────────────────────────────────────────────────────────────────────────────────
  function renderNote(words) {
    show("ct-tools", false);
    show("ct-tidy", false);
    var sub = $("ct-sub");
    if (sub) sub.textContent = "";
    var note = $("ct-note");
    if (!note) return;
    note.hidden = false;
    BD.note(note, words, "ct-note-panel");
  }

  /** Opens the account ?company= names, on its tab and the page of the list that holds it, and brings
   *  it into view. A company on both tabs opens on the tab the link names (?tab=), else on the first
   *  that holds it. */
  function openCompany(id) {
    var t = account(S.tab, id) ? S.tab : TABS.filter(function (x) { return !!account(x, id); })[0];
    if (!t) return null;
    S.tab = t;
    S.open[key(t, id)] = true;
    // With a search in the link, the page comes from its hits once they arrive (pageOf after search).
    if (!S.q) { var pg = pageOf(id); if (pg) S.page = pg; }
    return "ct-a-" + t + "-" + id;
  }

  /** The contact page deleted someone for good and came here: say so once. */
  function sayDeleted() {
    var name = BD.store.get(BD.CONTACT_DELETED_KEY, { session: true });
    if (typeof name !== "string" || !name) return;
    BD.store.del(BD.CONTACT_DELETED_KEY, { session: true });
    BD.toast(name + " was deleted for good.", { kind: "ok" });
  }

  /** The page of the list shown now that holds account `id`, or 0 when it is not in it. */
  function pageOf(id) {
    var at = shown().map(function (a) { return String(a.id); }).indexOf(String(id));
    return at === -1 ? 0 : Math.floor(at / PAGE_ROWS) + 1;
  }

  var auth = window.TWAuth;
  if (!auth || !auth.ready || typeof auth.bdMe !== "function" || typeof auth.bdFailure !== "function") return;
  auth.ready.then(function () { return auth.bdMe(); }).then(function (res) {
    var ok = res && res.status >= 200 && res.status < 300 && res.body && res.body.ok;
    if (!ok) { renderNote(auth.bdFailure(res && res.status, res && res.body).message); return null; }
    var me = res.body;
    S.can = me.can || {};
    S.me = me.user || null;
    if (S.can.send === true) BD.recorder.watch();   // the Call recorder's state, for a row's Call (#846)
    // Whether Gmail is connected, so an email's click can open a blank draft in it (BD.gmail.composeClick).
    if (S.can.send === true) BD.gmail.status();
    S.today = me.today || BD.bizToday();
    S.ownList = S.can.week === true && S.can.pick_owner !== true;
    show("ct-note", false);
    show("ct-tools", true);
    show("ct-import", S.can["import"] === true);
    show("ct-add", S.can.add_contact === true);
    S.q = (BD.qs("q") || "").trim();
    S.page = BD.pageParam(BD.qs("page"));
    if (TABS.indexOf(BD.qs("tab")) > 0) S.tab = BD.qs("tab");
    var company = BD.qs("company");
    wire();
    return Promise.all([loadLists(), loadExtras()]).then(function () {
      sayDeleted();
      var target = company ? openCompany(company) : null;
      if (S.q) {
        return search(S.q).then(function () {
          var pg = target && S.hits ? pageOf(company) : 0;
          if (!pg || pg === S.page) return;
          S.page = pg;
          render();
          syncUrl();
        });
      }
      render();
      // The address says the page shown: a company link drops company= (and names its page), and
      // page=1 or a page= that is no page number goes. A page= that is the page shown is left alone.
      if (company || BD.qs("page") !== (S.page > 1 ? String(S.page) : null)) syncUrl();
      var el = target && $(target);
      if (el && el.scrollIntoView) el.scrollIntoView({ block: "center" });
      return null;
    });
  }).catch(function (e) {
    BD.errorBox($("ct-list"), e);
  });

  // Try again, after the page could not load: one handler on the box, so a redraw never leaves a dead button.
  var retryBox = $("ct-list");
  if (retryBox) {
    retryBox.addEventListener("click", function (e) {
      var b = e.target.closest && e.target.closest("[data-retry]");
      if (b) window.location.reload();
    });
  }
})();
