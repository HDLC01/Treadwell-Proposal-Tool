/* Potential BD Contacts, /bd/review.html (#809 moved the page in; #1024 builds its list, spec #1022).
 *
 * One card per person the tool sent a proposal to in the last 90 days, on the Direct or the GC
 * pipeline, who is not in BD yet: their name, company, email and phone, and their proposals newest
 * first (project, scope, pipeline, Bid, sent date, Won / Lost / Waiting). Three tabs, To review, Added
 * and Not added, each with its count of everyone on it (the search and the filter do not change it: a
 * count says how many are left to decide, as the Contacts page's tab counts do).
 *
 * ONE LOAD: GET /api/bd/review/candidates, with no query string, gives every tab. The search (name,
 * company or email) and the All / Direct / GC filter run here over that answer: nothing typed on this
 * page ever goes in a request, a query string or the page's address (a search is often an email).
 *
 * The answer's `freshness` is the proposal side's: "stale" (the portal could not be reached and the
 * board's last list answered) shows a note that the list may be out of date; "offline" (nothing could be
 * read) shows that the proposal list can't be reached right now.
 *
 * Every BD role opens this page and reads the same list. /api/bd/me's `review_potential` (salesperson,
 * assistant, admin; never the manager) shows the cards' buttons. Today that is a To review card's Edit
 * (#1026): the card opens a small form in place for the name, company and phone, and Save sends only
 * what changed to POST /api/bd/review/candidates/edit, the email in the body. The answer is the card as
 * everyone now sees it (a typed company first), and `in_bd` when a typed phone is a BD contact's (the
 * card leaves, and a toast says why). While one save is out no other card opens and its own form stays
 * as it is, so the answer always lands on the card it belongs to; a refusal for a card the search or the
 * tab has hidden comes as a toast. Add to BD and Not a BD contact come with their own tickets (#1027,
 * #1028). Routes are under /api/bd/ (docs/bd/api-contract.md).
 */
(function () {
  "use strict";

  var BD = window.BD, Api = window.BDApi;
  var esc = BD.esc;
  var VIEWS = {
    to_review: { empty: "No one to review. Everyone we sent a proposal to lately is in BD.", label: "People to review" },
    added: { empty: "No one added yet.", label: "People added to BD" },
    not_a_bd_contact: { empty: "No one set aside.", label: "People not added" },
  };
  var PIPES = { all: "All", direct: "Direct", gc: "GC" };
  var OUTCOME_PILL = { Won: "ok", Lost: "neutral", Waiting: "info" };
  var NOTES = {
    stale: "The proposal list can't be reached right now, so this list may be out of date.",
    offline: "The proposal list can't be reached right now.",
  };

  var EDIT_ROUTE = "/api/bd/review/candidates/edit";
  // The form's boxes, in order, with the server's limits (bd/routers/potential_contacts.py LIMITS).
  var FIELDS = [
    { key: "name", label: "Name", max: 200, type: "text", auto: "off" },
    { key: "company", label: "Company", max: 200, type: "text", auto: "off" },
    { key: "phone", label: "Phone", max: 40, type: "tel", auto: "off" },
  ];
  var COMPANY_HINTS = {
    email: "A guess from the email address.",
    bd: "Their email matches this BD account.",
  };

  var view = "to_review";
  var pipe = "all";
  var query = "";
  var items = [];
  var freshness = "live";
  var loadSeq = 0;
  var loaded = false;
  var can = {};
  // The card open for a correction: its email, and what is typed in its boxes (kept across a redraw,
  // so a search or a tab change while editing loses nothing).
  var editing = null;
  var draft = null;
  // The card whose Save is out (its email), or null: one save at a time.
  var saving = null;

  function $(id) { return document.getElementById(id); }
  function trim(s) { return String(s == null ? "" : s).replace(/\s+/g, " ").trim(); }
  function find(email) { return items.filter(function (p) { return p.email === email; })[0] || null; }
  function mayEdit(p) { return can.review_potential === true && p.state === "to_review"; }
  /** What a box holds, as the server will keep it: a name or company's runs of spaces made one. */
  function clean(key, v) { return key === "phone" ? String(v == null ? "" : v).trim() : trim(v); }

  /** Search: every word typed is somewhere in the person's name, company or email (case ignored). */
  function matchesQuery(p) {
    var words = query.toLowerCase().split(" ").filter(Boolean);
    if (!words.length) return true;
    var hay = [p.name, p.company, p.email].map(function (s) { return trim(s).toLowerCase(); }).join(" ");
    return words.every(function (w) { return hay.indexOf(w) !== -1; });
  }

  /** The pipeline filter: a person shows on Direct or GC when one of their proposals is on it. */
  function matchesPipe(p) {
    if (pipe === "all") return true;
    return (p.proposals || []).some(function (x) { return x.pipeline === pipe; });
  }

  function filtered() { return items.filter(function (p) { return matchesPipe(p) && matchesQuery(p); }); }

  function updateCounts() {
    var n = { to_review: 0, added: 0, not_a_bd_contact: 0 };
    items.forEach(function (p) { if (n[p.state] != null) n[p.state] += 1; });
    Object.keys(n).forEach(function (k) {
      var el = document.querySelector('#rv-views [data-count="' + k + '"]');
      if (el) el.textContent = BD.fmtCount(n[k]);
    });
  }

  function proposalHtml(x) {
    var name = trim(x.project_name) || "Untitled project";
    var scope = trim(x.scope_name);
    var outcome = OUTCOME_PILL[x.outcome] ? x.outcome : "Waiting";
    return '<li class="rv-prop">' +
      '<div class="rv-prop-what"><span class="rv-project">' + esc(name) + (scope ? '<span class="rv-scope"> · ' + esc(scope) + "</span>" : "") +
      "</span>" + BD.pill("outline", x.pipeline === "gc" ? "GC" : "Direct") + "</div>" +
      '<div class="rv-prop-facts"><span class="rv-money">' + esc(BD.money(x.bid)) + "</span>" +
      '<span class="rv-date">Sent ' + esc(BD.fmtBizDate(x.sent_at)) + "</span>" +
      BD.pill(OUTCOME_PILL[outcome], outcome) + "</div></li>";
  }

  /** The correction form, in place on the card (#1026): name, company and phone, Save and Cancel. A form
   *  whose save is out is drawn with its buttons off and Save busy, whatever redraws it. */
  function editHtml(p, i) {
    var busy = saving === p.email;
    var off = busy ? " disabled" : "";
    var boxes = FIELDS.map(function (f) {
      var id = "rv-f-" + i + "-" + f.key;
      var hint = f.key === "company" && COMPANY_HINTS[p.company_source] && draft.company === clean("company", p.company)
        ? COMPANY_HINTS[p.company_source] : "";
      var described = (hint ? id + "-hint " : "") + id + "-err";
      return '<div class="field" data-field="' + f.key + '"><label for="' + id + '">' + esc(f.label) + "</label>" +
        '<input class="input" id="' + id + '" name="' + f.key + '" type="' + f.type + '" maxlength="' + f.max + '"' +
        (f.type === "tel" ? ' inputmode="tel"' : "") + ' autocomplete="' + f.auto + '" value="' + esc(draft[f.key]) +
        '" aria-describedby="' + described + '" />' +
        (hint ? '<p class="field-hint" id="' + id + '-hint">' + esc(hint) + "</p>" : "") +
        '<p class="field-error" id="' + id + '-err" hidden></p></div>';
    }).join("");
    return '<form class="rv-edit" data-email="' + esc(p.email) + '" novalidate aria-label="Correct ' + esc(trim(p.name) || p.email) + '">' +
      '<div class="rv-edit-fields">' + boxes + "</div>" +
      '<p class="field-error rv-edit-err" role="alert" hidden></p>' +
      '<div class="rv-edit-bar">' +
      '<button type="button" class="btn btn-tertiary btn-sm" data-act="cancel"' + off + ">Cancel</button>" +
      '<button type="submit" class="btn btn-primary btn-sm' + (busy ? " is-busy" : "") + '" data-act="save"' + off +
      (busy ? ' aria-busy="true"' : "") + ">Save</button></div></form>";
  }

  /** One person: who, how to reach them, and their proposals newest first. A person with
   *  review_potential gets Edit on a To review card, which turns the card's details into a form. */
  function cardHtml(p, i) {
    var name = trim(p.name);
    var company = trim(p.company);
    var props = p.proposals || [];
    var open = editing === p.email && mayEdit(p);
    var phone = trim(p.phone) ? '<span class="rv-phone"><span class="rv-sep" aria-hidden="true"> · </span>' + esc(BD.fmtPhone(p.phone)) + "</span>" : "";
    var foot = mayEdit(p) && !open
      ? '<div class="rv-card-foot"><button type="button" class="btn btn-tertiary btn-sm rv-edit-btn" data-act="edit"' +
        (saving ? " disabled" : "") + ' aria-label="Edit ' +
        esc(name || p.email) + "'s name, company or phone\">" + BD.icon("pencil", 16) + "<span>Edit</span></button></div>"
      : "";
    return '<article class="card rv-card' + (open ? " is-editing" : "") + '" data-email="' + esc(p.email) + '" aria-labelledby="rv-n-' + i + '">' +
      '<div class="rv-card-head">' + BD.avatarHTML({ name: name || p.email }) +
      '<div class="rv-who"><h2 class="rv-name" id="rv-n-' + i + '">' + esc(name || "No name yet") + "</h2>" +
      (company && !open ? '<div class="rv-company">' + esc(company) + "</div>" : "") +
      (p.company_note && !open ? '<div class="rv-company-note">' + esc(p.company_note) + "</div>" : "") +
      '<div class="rv-reach">' + esc(p.email) + (open ? "" : phone) + "</div></div>" +
      '<span class="rv-count">' + esc(BD.plural(props.length, "proposal")) + "</span></div>" +
      (open ? editHtml(p, i) : "") +
      '<ul class="rv-props" aria-label="Proposals sent to ' + esc(name || p.email) + '">' + props.map(proposalHtml).join("") + "</ul>" +
      foot + "</article>";
  }

  /** The empty tab: a check when there is nothing left to do, a quiet "i" when nothing matches or the
   *  proposal list is offline. */
  function emptyHtml(words, quiet) {
    return '<div class="card rv-empty"><span class="rv-empty-ico' + (quiet ? " is-quiet" : "") + '" aria-hidden="true">' +
      BD.icon(quiet ? "info" : "check", 20) + "</span>" +
      '<p class="rv-empty-title">' + esc(words) + "</p></div>";
  }

  /** #rv-note is a live region from the page's first paint (role="status" in review.html): only its
   *  contents change, so a screen reader announces the note when it appears. */
  function renderNote() {
    var words = NOTES[freshness];
    $("rv-note").innerHTML = words ? '<div class="banner rv-fresh">' + BD.icon("info", 18) + "<span>" + esc(words) + "</span></div>" : "";
  }

  function render() {
    var body = $("rv-body");
    body.setAttribute("aria-busy", "false");
    body.setAttribute("aria-label", VIEWS[view].label);
    var list = filtered();
    var shown = list.filter(function (p) { return p.state === view; });
    var empty = VIEWS[view].empty, quiet = true;
    if (items.some(function (p) { return p.state === view; })) empty = "No one matches.";
    else if (view === "to_review" && freshness === "offline") empty = "No one to show until the proposal list is back.";
    else quiet = false;
    body.innerHTML = shown.length ? shown.map(cardHtml).join("") : emptyHtml(empty, quiet);
    updateCounts();
  }

  // ── correcting a card (#1026) ────────────────────────────────────────────────────────────────
  function cardEl(email) {
    var cards = document.querySelectorAll("#rv-body .rv-card");
    for (var k = 0; k < cards.length; k++) if (cards[k].getAttribute("data-email") === email) return cards[k];
    return null;
  }

  function focusIn(email, selector) {
    var card = cardEl(email);
    var el = card && card.querySelector(selector);
    if (el) el.focus();
  }

  function openEdit(email) {
    var p = find(email);
    if (!p || !mayEdit(p)) return;           // while a save is out every Edit is off
    editing = email;
    draft = {};
    FIELDS.forEach(function (f) { draft[f.key] = clean(f.key, p[f.key]); });
    render();
    focusIn(email, 'input[name="company"]');
  }

  function closeEdit(email) {
    if (saving === email) return;            // its answer is on the way: the form waits for it
    editing = null;
    draft = null;
    render();
    focusIn(email, "button[data-act=edit]");
  }

  function showErrors(form, e) {
    var fields = (e && e.fields) || {};
    var first = null;
    Array.prototype.forEach.call(form.querySelectorAll(".field"), function (wrap) {
      var key = wrap.getAttribute("data-field");
      var err = wrap.querySelector(".field-error"), input = wrap.querySelector("input");
      var words = fields[key];
      wrap.classList.toggle("has-error", !!words);
      err.textContent = words || "";
      err.hidden = !words;
      if (words) { input.setAttribute("aria-invalid", "true"); if (!first) first = input; } else input.removeAttribute("aria-invalid");
    });
    var all = form.querySelector(".rv-edit-err");
    var known = Object.keys(fields).some(function (k) { return FIELDS.some(function (f) { return f.key === k; }); });
    all.textContent = known ? "" : BD.errText(e);
    all.hidden = known;
    if (first) first.focus();
  }

  /** Sends only the boxes that differ from the card (a box left as the proposal had it is not typed). */
  function save(form) {
    var email = form.getAttribute("data-email");
    var p = find(email);
    if (!p) return;
    var body = { email: email }, changed = false;
    FIELDS.forEach(function (f) {
      var v = clean(f.key, form.querySelector('input[name="' + f.key + '"]').value);
      if (v !== clean(f.key, p[f.key])) { body[f.key] = v; changed = true; }
    });
    if (!changed) { closeEdit(email); return; }
    saving = email;                           // a redraw keeps this form busy and every Edit off
    var off = function (b) { b.disabled = true; };
    Array.prototype.forEach.call(document.querySelectorAll("#rv-body button[data-act=edit]"), off);
    Array.prototype.forEach.call(form.querySelectorAll("button"), off);
    BD.setBusy(form.querySelector("button[data-act=save]"), true);
    Api.post(EDIT_ROUTE, body).then(function (res) {
      saving = null;
      var at = items.indexOf(find(email));
      if (at !== -1 && res.item) items[at] = res.item;
      if (res.in_bd && at !== -1) items.splice(at, 1);   // a BD contact has the typed phone: off the list
      if (editing === email) closeEdit(email); else render();
      BD.toast(res.in_bd ? "Saved. A BD contact already has that phone, so this person is in BD now."
        : "Saved. Everyone sees the change.", { kind: "ok" });
    }, function (e) {
      saving = null;
      render();
      var live = cardEl(email);
      var f = editing === email && live && live.querySelector("form.rv-edit");
      if (f) showErrors(f, e);
      else BD.toast(BD.errText(e), { kind: "error" });   // the card is out of sight: still say why
    });
  }

  function load() {
    var seq = ++loadSeq;
    var body = $("rv-body");
    body.setAttribute("aria-busy", "true");
    body.innerHTML = '<div class="skeleton skeleton-card"></div><div class="skeleton skeleton-card"></div>';
    return Api.get("/api/bd/review/candidates").then(function (res) {
      if (seq !== loadSeq) return;
      items = (res.items || []).filter(function (p) { return VIEWS[p.state]; });
      freshness = res.freshness || "live";
      loaded = true;
      $("rv-tools").hidden = false;
      renderNote();
      render();
    }, function (e) { if (seq === loadSeq) BD.errorBox($("rv-body"), e); });
  }

  function setView(next) {
    view = VIEWS[next] ? next : "to_review";
    Array.prototype.forEach.call(document.querySelectorAll("#rv-views button[data-view]"), function (b) {
      b.setAttribute("aria-pressed", b.getAttribute("data-view") === view ? "true" : "false");
    });
    try {
      var u = new URL(location.href);
      if (view === "to_review") u.searchParams.delete("show"); else u.searchParams.set("show", view);
      history.replaceState(null, "", u.pathname + u.search + u.hash);
    } catch (err) { /* the address just stays */ }
  }

  function setPipe(next) {
    pipe = PIPES[next] ? next : "all";
    Array.prototype.forEach.call(document.querySelectorAll("#rv-pipes button[data-pipe]"), function (b) {
      b.setAttribute("aria-pressed", b.getAttribute("data-pipe") === pipe ? "true" : "false");
    });
  }

  var auth = window.TWAuth;
  if (!auth || !auth.ready || typeof auth.bdMe !== "function" || typeof auth.bdFailure !== "function") return;
  auth.ready.then(function () { return auth.bdMe(); }).then(function (res) {
    var ok = res && res.status >= 200 && res.status < 300 && res.body && res.body.ok;
    if (!ok) { BD.note($("rv-body"), auth.bdFailure(res && res.status, res && res.body).message, "rv-note"); return null; }
    can = res.body.can || {};
    $("rv-q-ico").innerHTML = BD.icon("search", 18);
    $("rv-views").addEventListener("click", function (e) {
      var b = e.target.closest && e.target.closest("button[data-view]");
      if (!b || b.getAttribute("data-view") === view) return;
      setView(b.getAttribute("data-view"));
      if (loaded && !$("rv-body").querySelector(".error-box")) render();
      else load();
    });
    $("rv-pipes").addEventListener("click", function (e) {
      var b = e.target.closest && e.target.closest("button[data-pipe]");
      if (!b || b.getAttribute("data-pipe") === pipe) return;
      setPipe(b.getAttribute("data-pipe"));
      if (loaded) render();
    });
    $("rv-q").addEventListener("input", function () {
      query = trim($("rv-q").value);
      if (loaded) render();
    });
    $("rv-body").addEventListener("click", function (e) {
      if (!e.target.closest) return;
      if (e.target.closest("[data-retry]")) { load(); return; }
      var card = e.target.closest(".rv-card");
      var email = card && card.getAttribute("data-email");
      if (e.target.closest("button[data-act=edit]")) openEdit(email);
      else if (e.target.closest("button[data-act=cancel]")) closeEdit(email);
    });
    $("rv-body").addEventListener("submit", function (e) {
      var form = e.target.closest && e.target.closest("form.rv-edit");
      if (!form) return;
      e.preventDefault();
      save(form);
    });
    $("rv-body").addEventListener("input", function (e) {
      var input = e.target;
      var form = draft && input.closest && input.closest("form.rv-edit");
      if (!form || !Object.prototype.hasOwnProperty.call(draft, input.name)) return;
      draft[input.name] = input.value;
      // The company's "a guess" line is about the guess: it goes once something else is typed.
      var hint = input.name === "company" && input.closest(".field").querySelector(".field-hint");
      var p = find(form.getAttribute("data-email"));
      if (hint && p) hint.hidden = clean("company", input.value) !== clean("company", p.company);
    });
    $("rv-body").addEventListener("keydown", function (e) {
      var form = e.key === "Escape" && e.target.closest && e.target.closest("form.rv-edit");
      if (form) { e.preventDefault(); closeEdit(form.getAttribute("data-email")); }
    });
    setView(VIEWS[BD.qs("show")] ? BD.qs("show") : "to_review");
    return load();
  });
})();
