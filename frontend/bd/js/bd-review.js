/* Potential BD Contacts, /bd/review.html (#809 moved the page in; #1024 builds its list, spec #1022).
 *
 * One card per person the tool sent a proposal to in the last 90 days, on the Direct or the GC
 * pipeline, who is not in BD yet: their name, company, email and phone. Three tabs, To review, Added
 * and Not added, each with its count of everyone on it (the search and the filter do not change it: a
 * count says how many are left to decide, as the Contacts page's tab counts do). A person under two
 * boxes counts once.
 *
 * GROUPED BY PROJECT (#1092, spec #1089): the page lists projects, the way the Contacts page lists people
 * under their accounts. Each sent proposal (one project id) is a box: its head is the project name (and
 * the scope name when it has several scopes), Direct or GC, the Bid, the sent date and Won / Lost /
 * Waiting, from the newest send any card carries for it; the boxes go newest sent first. Under it, the
 * cards of the people on the tab that it went to, by name A to Z, then the nameless by email. A person on
 * two proposals is under both boxes, and their card is still one item by email: Edit, Add, Not a BD
 * contact and Move back swap that one item, so every box they are under redraws from it at once, and an
 * owner pick is kept by email, so it is the same pick in every box. A decided person whose card carries
 * no proposal at all (only a decision copied from the old BD review) is in a last box, "No proposal on
 * record". The grouping runs here over the one answer: the API does not change. Search matches a person;
 * the All / Direct / GC filter matches a box (its proposal's pipeline); a box shows when someone in it is
 * on the tab and matches. Ids are per box and card, the Edit form opens in the box where Edit was pressed,
 * and focus after an action stays in the box the action was taken in.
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
 * tab has hidden comes as a toast.
 *
 * ADD TO BD (#1027): a To review card's Add to BD sends POST /api/bd/review/candidates/add, the email in
 * the body. A salesperson owns what they add, so their card has no owner picker; an admin's and an
 * assistant's card has one ("Owner"), the active salespeople from GET /api/bd/users (an admin's lists
 * "Me (<name>)" first), starting for both on the first active salesperson by lowest id, RJ today and the
 * next one when his login is off (#1090: the server's rule for an add that names no owner). With no
 * active salesperson the picker says "No salesperson" and Add stays off; an admin may still pick "Me" on
 * purpose, which turns that card's Add on. The answer is the person's card, now Added: it moves to the Added tab at
 * once, the counts follow, and the Added card says "Added by <name>" with the date and links to the new
 * contact's page. A blank name or company opens the card's form with the server's words under the box to
 * fill; "Already added to BD." and "not on the review list" reload the list, so the page shows what is
 * true now.
 *
 * ADD AS MAINTENANCE (#1091, spec #1089): beside Add to BD, a To review card whose company is not in BD yet
 * has Add as maintenance: the same POST with `as_maintenance: true`, which makes the new company a
 * Maintenance account with the person under it. A card whose company is already in BD (`account_kind`, the
 * kind of the account its "<Company> is already in BD" note names) has ONE button instead, "Add to
 * <Account>" (`account_name`, the account the person joins, however the card's company is spelled), with a
 * note naming the kind ("BD account" or "Maintenance account"): the person joins the
 * account as it is, so the page never offers a choice that changes nothing. The owner picker, the refusals
 * and the move to Added are Add to BD's. The Added card says which kind they were added as ("Added to BD
 * by <name>" or "Added as maintenance by <name>", from the answer's `added_as`, which the server keeps in
 * the decision's snapshot, so it reads the same with the proposal list down).
 *
 * ADD ALL (#1094, spec #1089): a To review box with someone the viewer may add (mayAdd) has Add all to BD and
 * Add all as maintenance, and on an admin's and an assistant's page one Owner picker for the box, starting
 * where a card's does (the first active salesperson) and kept per box across redraws. One press is ONE
 * POST /api/bd/review/candidates/add-all for the box: its project id and the emails of the people the box
 * shows (a search narrows it to the matching people; a box only ever shows To review people on To review).
 * The server adds each one as a single Add would, with the box's owner, and skips whoever it cannot add
 * with the reason. The answer's cards swap in at once (the added move to Added under every box they are
 * under, the people decided meanwhile to their tab, a person in BD now leaves the list), the counts follow,
 * the box says who was skipped and why (until the next load or the box's next Add all) and focus goes to
 * that note, or, with the box gone, to the next box's same button. While it is out every button is off.
 *
 * NOT A BD CONTACT and MOVE BACK (#1028): a To review card's Not a BD contact sends
 * POST /api/bd/review/candidates/set-aside, the email in the body; the card moves to Not added at once
 * and says who set them aside and when ("Set aside by <name> · <date>"). A Not added card's Move back sends
 * POST /api/bd/review/candidates/move-back; the card goes back to To review with what was typed on it, or,
 * when the answer's `listed` is false (no proposal in the window, or the proposal list is down), leaves the
 * page with a toast saying when it will show again. A 409 or 404 says why and reloads the list.
 *
 * AN ARCHIVED ACCOUNT (#1029, spec decision 1; GLOSSARY.md "Archived account"): a To review card whose
 * person is at an Archived account (`archived_account`) says "<Company> is archived in BD" and has no Add to
 * BD. In its place, "Restore <Company> first": a link to the Contacts page's Archived tab, opened on that
 * account, for the account's owner and BD admins (BD.mayArchiveCompany, the rule Restore itself checks),
 * and nothing for everyone else, who read the note alone. Edit and Not a BD contact stay (the decision
 * replaces Add only), so anyone with review_potential can still clear the card or fix a typo. A person who
 * is a BD contact there (`archived_contact`) never gets Add; for a new person there, a company typed that is
 * not archived brings Add back. The card follows the account on every load: once restored, the BD contact
 * is in BD (off the page) and the new person's Add works.
 *
 * One Add, set-aside, Move back or Save at a time. Routes are under /api/bd/ (docs/bd/api-contract.md).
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
  var ADD_ROUTE = "/api/bd/review/candidates/add";
  var SET_ASIDE_ROUTE = "/api/bd/review/candidates/set-aside";
  var MOVE_BACK_ROUTE = "/api/bd/review/candidates/move-back";
  var ADD_ALL_ROUTE = "/api/bd/review/candidates/add-all";
  var ADMIN_ROLES = ["admin", "super_admin"];
  // The form's boxes, in order, with the server's limits (bd/routers/potential_contacts.py LIMITS).
  var FIELDS = [
    { key: "name", label: "Name", max: 200, type: "text", auto: "off" },
    { key: "company", label: "Company", max: 200, type: "text", auto: "off" },
    { key: "phone", label: "Phone", max: 40, type: "tel", auto: "off" },
  ];
  // An account's kind (#1091, the answer's `account_kind` and `added_as`), in the page's words.
  var KIND_WORDS = { bd: "BD account", maintenance: "Maintenance account" };
  // The last box (#1092): the decided people whose card carries no proposal at all.
  var NO_PROPOSAL = "none";
  var COMPANY_HINTS = {
    email: "A guess from the email address.",
    bd: "Their email matches this BD account.",
    intake: "From the project's Company box.",
  };

  var view = "to_review";
  var pipe = "all";
  var query = "";
  var items = [];
  var freshness = "live";
  var loadSeq = 0;
  var loaded = false;
  var can = {};
  // The card open for a correction: its email, the project box it opened in (#1092: the same person may be
  // under two), and what is typed in its boxes (kept across a redraw, so a search or a tab change while
  // editing loses nothing).
  var editing = null;
  var editingIn = null;
  var draft = null;
  // The card whose Save is out (its email), or null: one save at a time.
  var saving = null;
  // The card whose Add to BD is out (its email), or null: one add at a time, and none while a save is out.
  // `addingAs` is the button pressed ("add" or "add-maintenance"), which a redraw keeps busy.
  var adding = null;
  var addingAs = null;
  // The card whose Not a BD contact or Move back is out (its email), or null: one decision at a time.
  var deciding = null;
  // The project box whose Add all is out (#1094): its key and the button pressed ("add-all" or
  // "add-all-maintenance"), or null. Each box's Owner pick by its key (a redraw keeps it), and what each
  // box's last Add all skipped by its key ({head, skipped: [{email, name, reason}]}, the head so the box can
  // still be drawn when nobody is left in it), until the next load or its next Add all.
  var addingAll = null;
  var addingAllAs = null;
  var boxOwners = {};
  var boxNotes = {};
  // Who is signed in (/api/bd/me's user), the active BD logins (GET /api/bd/users, for the owner picker)
  // and each card's picked owner by email (a redraw keeps the pick).
  var me = null;
  var users = [];
  var owners = {};
  // GET /api/bd/users did not answer: an assistant's picker says so and their Add stays off, rather than
  // the server quietly picking an owner the page never showed.
  var usersFailed = false;
  // Settles once the picker's people are in (at once for a page with no picker); load() draws after it.
  var people = Promise.resolve();

  function $(id) { return document.getElementById(id); }
  function trim(s) { return String(s == null ? "" : s).replace(/\s+/g, " ").trim(); }
  function find(email) { return items.filter(function (p) { return p.email === email; })[0] || null; }
  /** The Archived account a To review card's person is at (#1029), or null. */
  function asleepOf(p) {
    var a = p && p.state === "to_review" ? p.archived_account : null;
    return a && a.id != null ? a : null;
  }
  function mayEdit(p) { return can.review_potential === true && p.state === "to_review"; }
  /** Add to BD: never for a person at an Archived account (#1029). */
  function mayAdd(p) { return mayEdit(p) && !asleepOf(p); }
  /** The kind of the account a card's company already is in BD (#1091), or null for a company not in BD. */
  function kindOf(p) { return p && KIND_WORDS[p.account_kind] ? p.account_kind : null; }
  function busy() { return !!(saving || adding || deciding || addingAll); }
  /** Move back is for a Not added card, for a person with review_potential. */
  function mayMoveBack(p) { return can.review_potential === true && p.state === "not_a_bd_contact"; }
  function isAdmin() { return !!me && ADMIN_ROLES.indexOf(me.role) !== -1; }
  /** An admin and an assistant pick the owner of the person they add; a salesperson owns them. */
  function picksOwner() { return can.review_potential === true && !!me && (isAdmin() || me.role === "assistant"); }
  function byName(a, b) { return String(a.name || "").localeCompare(String(b.name || "")); }
  /** The owner picker's choices: an admin first ("Me"), then the active salespeople by name. */
  function ownerChoices() {
    var sellers = BD.withRole(users, ["salesperson"]).slice().sort(byName);
    if (isAdmin()) return [{ id: me.id, name: "Me (" + (me.name || "you") + ")" }].concat(sellers.filter(function (u) { return u.id !== me.id; }));
    return sellers;
  }
  /** Where the picker starts, for an admin and an assistant alike (#1090): the first active salesperson by
   *  id, the server's rule for an add that names no owner; null when there is none. */
  function defaultOwner() {
    var ids = BD.withRole(users, ["salesperson"]).map(function (u) { return u.id; }).sort(function (a, b) { return a - b; });
    return ids.length ? ids[0] : null;
  }
  function ownerOf(p) { return owners[p.email] != null ? owners[p.email] : defaultOwner(); }
  /** Add needs an owner the picker shows: none (no salesperson, or the list did not load) keeps it off. */
  function noOwner(p) { return picksOwner() && ownerOf(p) == null; }
  /** The project id a box acts on (#1094): its key's, or null for a box with none (a line with no project
   *  id, the No proposal on record box). */
  function boxProject(b) { return b.key.indexOf("p:") === 0 ? b.key.slice(2) : null; }
  /** Add all shows on a To review box with a project id when someone shown in it may be added. */
  function mayAddAll(b) { return view === "to_review" && !!boxProject(b) && b.people.some(mayAdd); }
  function boxOwnerOf(key) { return boxOwners[key] != null ? boxOwners[key] : defaultOwner(); }
  /** Add all needs an owner the box's picker shows, as a card's Add does. */
  function boxNoOwner(key) { return picksOwner() && boxOwnerOf(key) == null; }
  /** A box waits while the form is open for someone in it: Add all would add them without what is typed. */
  function boxHeld(b) { return b.people.some(function (p) { return editing === p.email; }); }
  /** What a box holds, as the server will keep it: a name or company's runs of spaces made one. */
  function clean(key, v) { return key === "phone" ? String(v == null ? "" : v).trim() : trim(v); }

  /** Search: every word typed is somewhere in the person's name, company or email (case ignored). */
  function matchesQuery(p) {
    var words = query.toLowerCase().split(" ").filter(Boolean);
    if (!words.length) return true;
    var hay = [p.name, p.company, p.email].map(function (s) { return trim(s).toLowerCase(); }).join(" ");
    return words.every(function (w) { return hay.indexOf(w) !== -1; });
  }

  /** A proposal's pipeline in the page's words: "gc", else "direct" (the head's pill says the same). */
  function pipeOf(x) { return x && x.pipeline === "gc" ? "gc" : "direct"; }

  /** The pipeline filter goes by the box (#1092): its proposal is on the picked pipeline. The box of people
   *  with no proposal on record is on neither. */
  function matchesPipe(b) { return pipe === "all" || (!!b.head && pipeOf(b.head) === pipe); }

  /** A proposal's project box: its project id, or for a line with none its name and send. */
  function keyOf(x) {
    return x.project_id != null && String(x.project_id) !== "" ? "p:" + x.project_id
      : "n:" + trim(x.project_name) + "|" + String(x.sent_at || "");
  }
  function sentMs(x) { var t = x ? Date.parse(x.sent_at) : NaN; return isNaN(t) ? 0 : t; }
  function waiting(x) { return !OUTCOME_PILL[x.outcome] || x.outcome === "Waiting"; }
  /** Whether line `x` heads a box over its current head `h` (#1092): a newer send; on the same send, Won
   *  or Lost over Waiting, since a decision's snapshot taken before the outcome came in still says Waiting. */
  function outranks(x, h) {
    var d = sentMs(x) - sentMs(h);
    return d > 0 || (d === 0 && waiting(h) && !waiting(x));
  }
  /** A proposal's name as its box's heading reads: the project, then its scope. */
  function projectWords(x) {
    var scope = trim(x.scope_name);
    return (trim(x.project_name) || "Untitled project") + (scope ? " · " + scope : "");
  }

  /** People inside a box (spec open question 3): by name A to Z, then the nameless by email. */
  function byPerson(a, b) {
    var na = trim(a.name), nb = trim(b.name);
    if (!na !== !nb) return na ? -1 : 1;
    return na.localeCompare(nb, undefined, { sensitivity: "base" }) || String(a.email).localeCompare(String(b.email));
  }

  /** Every project box over the whole list, every tab: its key, its head (the newest send of it any card
   *  carries, see outranks) and everyone it went to; newest sent first, the No proposal on record box last. */
  function projects() {
    var byKey = {}, list = [];
    function put(key, x, p) {
      var b = byKey[key];
      if (!b) { b = byKey[key] = { key: key, head: x, people: [] }; list.push(b); }
      else if (x && outranks(x, b.head)) b.head = x;
      if (b.people.indexOf(p) === -1) b.people.push(p);
    }
    items.forEach(function (p) {
      var props = p.proposals || [];
      if (!props.length) put(NO_PROPOSAL, null, p);
      props.forEach(function (x) { put(keyOf(x), x, p); });
    });
    return list.sort(byBox);
  }

  /** The boxes' order: newest sent first, the No proposal on record box last. */
  function byBox(a, b) {
    if (!a.head !== !b.head) return a.head ? -1 : 1;
    return sentMs(b.head) - sentMs(a.head) ||
      trim(a.head && a.head.project_name).localeCompare(trim(b.head && b.head.project_name)) ||
      (a.key < b.key ? -1 : a.key > b.key ? 1 : 0);
  }

  /** The boxes the tab shows: those on the picked pipeline with someone on the tab who matches the search,
   *  each with only those people. On To review a box whose last Add all skipped someone stays, with nobody
   *  left in it if need be, so its note of who was skipped and why is still there to read (#1094). */
  function shownBoxes() {
    var noted = view === "to_review" ? boxNotes : {};
    var seen = {};
    var list = projects().filter(matchesPipe).map(function (b) {
      seen[b.key] = true;
      var people = b.people.filter(function (p) { return p.state === view && matchesQuery(p); }).sort(byPerson);
      return people.length || noted[b.key] ? { key: b.key, head: b.head, people: people } : null;
    }).filter(Boolean);
    Object.keys(noted).forEach(function (key) {
      var b = { key: key, head: noted[key].head, people: [] };
      if (!seen[key] && matchesPipe(b)) list.push(b);
    });
    return list.sort(byBox);
  }

  function updateCounts() {
    var n = { to_review: 0, added: 0, not_a_bd_contact: 0 };
    items.forEach(function (p) { if (n[p.state] != null) n[p.state] += 1; });
    Object.keys(n).forEach(function (k) {
      var el = document.querySelector('#rv-views [data-count="' + k + '"]');
      if (el) el.textContent = BD.fmtCount(n[k]);
    });
  }

  /** A project box's head (#1092), in the words the card's proposal line used: the project (and its scope),
   *  Direct or GC, the Bid, the sent date and Won / Lost / Waiting. `hid` is its heading's id. */
  function boxHeadHtml(x, hid) {
    if (!x) return '<div class="rv-proj-head"><h2 class="rv-proj-name is-none" id="' + hid + '">No proposal on record</h2></div>';
    var name = trim(x.project_name) || "Untitled project";
    var scope = trim(x.scope_name);
    var outcome = OUTCOME_PILL[x.outcome] ? x.outcome : "Waiting";
    return '<div class="rv-proj-head">' +
      '<div class="rv-prop-what"><h2 class="rv-proj-name" id="' + hid + '">' + esc(name) +
      (scope ? '<span class="rv-scope"> · ' + esc(scope) + "</span>" : "") + "</h2>" +
      BD.pill("outline", pipeOf(x) === "gc" ? "GC" : "Direct") + "</div>" +
      '<div class="rv-prop-facts"><span class="rv-money">' + esc(BD.money(x.bid)) + "</span>" +
      '<span class="rv-date">Sent ' + esc(BD.fmtBizDate(x.sent_at)) + "</span>" +
      BD.pill(OUTCOME_PILL[outcome], outcome) + "</div></div>";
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

  /** "Restore <Company> first" (#1029): a link to the Contacts page's Archived tab, opened on the account, for
   *  its owner and BD admins; "" for everyone else, who read the card's note alone. */
  function restoreHtml(p) {
    var a = asleepOf(p);
    if (!a || !BD.mayArchiveCompany(can, me, a.owner)) return "";
    var href = BD.pageHref("/bd/contacts.html?tab=archived&company=", a.id);
    return '<a class="btn btn-secondary btn-sm rv-restore" href="' + esc(href) + '">' + BD.icon("undo", 16) +
      "<span>" + esc("Restore " + (trim(a.name) || "the company") + " first") + "</span></a>";
  }

  /** The foot of a card at an Archived account for someone who cannot edit it (#1029): the Restore link, or
   *  nothing at all. */
  function asleepFootHtml(p) {
    var link = restoreHtml(p);
    return link ? '<div class="rv-card-foot rv-asleep-foot"><div class="rv-actions">' + link + "</div></div>" : "";
  }

  /** One Add button (#1027, #1091): `act` is "add" or "add-maintenance"; busy while its own answer is out. */
  function addBtnHtml(p, act, cls, icon, words, label, off, describedBy) {
    var mine = adding === p.email && addingAs === act;
    return '<button type="button" class="btn ' + cls + ' btn-sm rv-add-btn' + (mine ? " is-busy" : "") + '" data-act="' + act + '"' +
      off + (mine ? ' aria-busy="true"' : "") + ' aria-label="' + esc(label) + '"' +
      (describedBy ? ' aria-describedby="' + describedBy + '"' : "") + ">" + BD.icon(icon, 16) +
      "<span>" + esc(words) + "</span></button>";
  }

  /** The Add buttons of a To review card that may be added (#1091): Add as maintenance and Add to BD for a
   *  company not in BD; one "Add to <Company>" with its kind's note for a company already in BD. */
  function addBtnsHtml(p, i, who, off, heldId) {
    var kind = kindOf(p);
    var also = heldId ? " " + heldId : "";
    if (kind) {
      var co = trim(p.account_name) || trim(p.company) || "their company";
      var note = "rv-k-" + i;
      return '<span class="rv-kind" id="' + note + '">' + esc(KIND_WORDS[kind]) + "</span>" +
        addBtnHtml(p, "add", "btn-primary", "building", "Add to " + co, "Add " + who + " to " + co, off, note + also);
    }
    return addBtnHtml(p, "add-maintenance", "btn-secondary", "calendar-check", "Add as maintenance",
      "Add " + who + " as maintenance", off, heldId || "") +
      addBtnHtml(p, "add", "btn-primary", "user-plus", "Add to BD", "Add " + who + " to BD", off, heldId || "");
  }

  /** The words for the box the form is open in (#1092), for the person's card in another box. */
  function editingWhere() {
    var b = projects().filter(function (x) { return x.key === editingIn; })[0];
    return b && b.head ? projectWords(b.head) : "another project";
  }

  /** An Owner picker (a card's, data-act "owner", or a box's, "box-owner", #1094) with `pick` selected. */
  function ownerPickerHtml(id, pick, act, off) {
    var opts = ownerChoices().map(function (u) {
      return '<option value="' + esc(u.id) + '"' + (u.id === pick ? " selected" : "") + ">" + esc(u.name) + "</option>";
    }).join("");
    // Nobody picked (no salesperson, or they did not load): the picker says so first rather than showing
    // an admin's "Me" as if it were picked, and Add stays off (noOwner, boxNoOwner).
    var none = pick == null ? '<option value="" selected>' + (usersFailed ? "Couldn't load salespeople" : "No salesperson") + "</option>" : "";
    return '<div class="rv-owner"><label for="' + id + '">Owner</label>' +
      '<select class="select rv-owner-select" id="' + id + '" data-act="' + act + '"' + off + ">" + none + opts +
      "</select></div>";
  }

  /** One of a box's Add all buttons (#1094): busy while its own answer is out. */
  function allBtnHtml(key, act, cls, icon, words, label, off) {
    var mine = addingAll === key && addingAllAs === act;
    return '<button type="button" class="btn ' + cls + ' btn-sm rv-add-btn' + (mine ? " is-busy" : "") + '" data-act="' + act + '"' +
      off + (mine ? ' aria-busy="true"' : "") + ' aria-label="' + esc(label) + '">' + BD.icon(icon, 16) +
      "<span>" + esc(words) + "</span></button>";
  }

  /** A To review box's bar (#1094): the box's Owner picker (admin, assistant) and Add all as maintenance and
   *  Add all to BD, for everyone the box shows; "" when nobody in it may be added. `n` is the box's place. */
  function boxBarHtml(b, n) {
    if (!mayAddAll(b)) return "";
    var where = projectWords(b.head);
    var count = b.people.filter(mayAdd).length;   // the label counts who may be added, not people at Archived accounts
    var off = busy() || boxHeld(b) ? " disabled" : "";
    var addOff = off || (boxNoOwner(b.key) ? " disabled" : "");
    var picker = picksOwner() ? ownerPickerHtml("rv-bo-" + n, boxOwnerOf(b.key), "box-owner", busy() ? " disabled" : "") : "";
    return '<div class="rv-proj-bar">' + picker + '<div class="rv-actions">' +
      allBtnHtml(b.key, "add-all-maintenance", "btn-secondary", "calendar-check", "Add all as maintenance",
        "Add all " + count + " on " + where + " as maintenance", addOff) +
      allBtnHtml(b.key, "add-all", "btn-primary", "users", "Add all to BD", "Add all " + count + " on " + where + " to BD", addOff) +
      "</div></div>";
  }

  /** Who a box's last Add all skipped, and why (#1094), on To review only. It takes focus after the press. */
  function boxNoteHtml(b, n) {
    var skipped = view === "to_review" && boxNotes[b.key] ? boxNotes[b.key].skipped : null;
    if (!skipped || !skipped.length) return "";
    var head = "Skipped " + skipped.length + (skipped.length === 1 ? " person:" : " people:");
    return '<div class="panel-warn rv-proj-note" id="rv-bn-' + n + '" tabindex="-1">' + BD.icon("warning", 18) +
      '<div class="rv-proj-note-body"><p>' + esc(head) + '</p><ul class="rv-skips">' + skipped.map(function (x) {
        return "<li>" + esc((trim(x.name) || x.email) + ": " + x.reason) + "</li>";
      }).join("") + "</ul></div></div>";
  }

  /** A To review card's foot for a person with review_potential: the owner picker (admin, assistant), Edit,
   *  Not a BD contact and the Add buttons (addBtnsHtml; for a person at an Archived account, "Restore
   *  <Company> first" or nothing in their place, and no picker). While an Add, a set-aside or a Save is out
   *  every button is off and the card being decided is busy. */
  function reviewFootHtml(p, i, name) {
    var who = esc(name || p.email);
    var off = busy() ? " disabled" : "";
    var aside = deciding === p.email;
    // Their form is open in another box (#1092): Add and Not a BD contact wait for its Save or Cancel, and
    // Edit here moves the form to this box with what was typed. A line says where, since that box may be
    // far off or hidden by the filter; the waiting buttons point at it.
    var elsewhere = editing === p.email;
    var heldId = elsewhere ? "rv-held-" + i : "";
    var heldNote = elsewhere ? '<p class="rv-held" id="' + heldId + '">' + esc("Being corrected under " + editingWhere() +
      ". Press Edit here to bring the form over.") + "</p>" : "";
    var held = off || (elsewhere ? " disabled" : "");
    var addOff = held || (noOwner(p) ? " disabled" : "");
    var picker = picksOwner() && mayAdd(p) ? ownerPickerHtml("rv-o-" + i, ownerOf(p), "owner", off) : "";
    return '<div class="rv-card-foot">' + heldNote + picker + '<div class="rv-actions">' +
      '<button type="button" class="btn btn-tertiary btn-sm rv-edit-btn" data-act="edit"' + off +
      ' aria-label="Edit ' + who + "'s name, company or phone\">" + BD.icon("pencil", 16) + "<span>Edit</span></button>" +
      '<button type="button" class="btn btn-secondary btn-sm rv-aside-btn' + (aside ? " is-busy" : "") + '" data-act="set-aside"' + held +
      (aside ? ' aria-busy="true"' : "") + ' aria-label="Mark ' + who + ' as not a BD contact"' +
      (heldId ? ' aria-describedby="' + heldId + '"' : "") + ">" + BD.icon("user-x", 16) +
      "<span>Not a BD contact</span></button>" +
      (mayAdd(p) ? addBtnsHtml(p, i, name || p.email, addOff, heldId) : restoreHtml(p)) + "</div></div>";
  }

  /** An Added card's foot: what they were added as (#1091), who added them and when, and a link to the BD
   *  contact Add made. */
  function addedFootHtml(p) {
    var by = p.added_by && trim(p.added_by.name);
    var when = p.decided_at ? BD.fmtBizDate(p.decided_at) : "";
    var words = (p.added_as === "maintenance" ? "Added as maintenance" : "Added to BD") + (by ? " by " + by : "") +
      (when ? " · " + when : "");
    var href = p.contact && p.contact.id != null ? BD.pageHref("/bd/contact.html?id=", p.contact.id) : "";
    return '<div class="rv-card-foot rv-added-foot"><p class="rv-added">' + BD.icon("check-circle", 16) +
      "<span>" + esc(words) + "</span></p>" +
      (href ? '<a class="btn btn-secondary btn-sm rv-open" href="' + esc(href) + '">' + "Open contact" +
        '<span class="sr-only"> ' + esc(trim(p.contact.name) || trim(p.name) || p.email) + "</span></a>" : "") + "</div>";
  }

  /** A Not added card's foot: who set them aside and when, and Move back for a person with
   *  review_potential (busy while its answer is out, off while anything else is). */
  function asideFootHtml(p) {
    var by = p.set_aside_by && trim(p.set_aside_by.name);
    var when = p.decided_at ? BD.fmtBizDate(p.decided_at) : "";
    var words = (by ? "Set aside by " + by : "Set aside") + (when ? " · " + when : "");
    var btn = "";
    if (mayMoveBack(p)) {
      var mine = deciding === p.email;
      btn = '<button type="button" class="btn btn-secondary btn-sm rv-back-btn' + (mine ? " is-busy" : "") + '" data-act="move-back"' +
        (busy() ? " disabled" : "") + (mine ? ' aria-busy="true"' : "") +
        ' aria-label="Move back ' + esc(trim(p.name) || p.email) + ' to To review">' + BD.icon("undo", 16) +
        "<span>Move back</span></button>";
    }
    return '<div class="rv-card-foot rv-aside-foot"><p class="rv-aside">' + BD.icon("user-x", 16) +
      "<span>" + esc(words) + "</span></p>" + btn + "</div>";
  }

  /** One person under a project box (#1092): who and how to reach them (the box's head carries the
   *  proposal). A person with review_potential gets Edit on a To review card, which turns the card's
   *  details into a form, in the box `key` where Edit was pressed. `i` is "<box>-<card>", for the ids. */
  function cardHtml(p, i, key) {
    var name = trim(p.name);
    var company = trim(p.company);
    var open = editing === p.email && editingIn === key && mayEdit(p);
    var phone = trim(p.phone) ? '<span class="rv-phone"><span class="rv-sep" aria-hidden="true"> · </span>' + esc(BD.fmtPhone(p.phone)) + "</span>" : "";
    var foot = mayEdit(p) && !open ? reviewFootHtml(p, i, name)
      : p.state === "added" ? addedFootHtml(p) : p.state === "not_a_bd_contact" ? asideFootHtml(p)
      : asleepOf(p) ? asleepFootHtml(p) : "";
    return '<article class="rv-card' + (open ? " is-editing" : "") + '" data-email="' + esc(p.email) + '" aria-labelledby="rv-n-' + i + '">' +
      '<div class="rv-card-head">' + BD.avatarHTML({ name: name || p.email }) +
      '<div class="rv-who"><h3 class="rv-name" id="rv-n-' + i + '">' + esc(name || "No name yet") + "</h3>" +
      (company && !open ? '<div class="rv-company">' + esc(company) + "</div>" : "") +
      (p.company_note && !open ? (p.archived_account
        ? '<div class="rv-company-note is-archived">' + BD.icon("archive", 14) + "<span>" + esc(p.company_note) + "</span></div>"
        : '<div class="rv-company-note">' + esc(p.company_note) + "</div>") : "") +
      '<div class="rv-reach">' + esc(p.email) + (open ? "" : phone) + "</div></div></div>" +
      (open ? editHtml(p, i) : "") +
      foot + "</article>";
  }

  /** One project box (#1092): its head, then the cards of its people on the tab. `n` is its place. A plain
   *  box under its h2, not a region: 90 days of proposals would be dozens of landmarks. */
  function boxHtml(b, n) {
    var hid = "rv-h-" + n;
    return '<div class="card rv-proj" data-key="' + esc(b.key) + '">' +
      boxHeadHtml(b.head, hid) + boxBarHtml(b, n) + boxNoteHtml(b, n) +
      (b.people.length ? '<div class="rv-people">' + b.people.map(function (p, k) { return cardHtml(p, n + "-" + k, b.key); }).join("") +
        "</div>" : "") + "</div>";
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
    var shown = shownBoxes();
    var empty = VIEWS[view].empty, quiet = true;
    if (items.some(function (p) { return p.state === view; })) empty = "No one matches.";
    else if (view === "to_review" && freshness === "offline") empty = "No one to show until the proposal list is back.";
    else quiet = false;
    body.innerHTML = shown.length ? shown.map(boxHtml).join("") : emptyHtml(empty, quiet);
    updateCounts();
  }

  // ── correcting a card (#1026) ────────────────────────────────────────────────────────────────
  /** The project box drawn for `key` (#1092), or null. */
  function boxEl(key) {
    var boxes = document.querySelectorAll("#rv-body .rv-proj");
    for (var k = 0; k < boxes.length; k++) if (boxes[k].getAttribute("data-key") === key) return boxes[k];
    return null;
  }

  /** A person's card in the box `key`; with no key (or that box not drawn), their first card. */
  function cardEl(email, key) {
    var box = key != null ? boxEl(key) : null;
    var cards = (box || document.getElementById("rv-body")).querySelectorAll(".rv-card");
    for (var k = 0; k < cards.length; k++) if (cards[k].getAttribute("data-email") === email) return cards[k];
    return box ? cardEl(email, null) : null;
  }

  function focusIn(email, key, selector) {
    var card = cardEl(email, key);
    var el = card && card.querySelector(selector);
    if (el) el.focus();
  }

  /** Opens the form in the box `key`. Already open for this person in another box, it moves here with what
   *  was typed. */
  function openEdit(email, key) {
    var p = find(email);
    if (!p || !mayEdit(p) || busy()) return;  // while a save or an add is out every Edit is off
    if (editing !== email || !draft) {
      draft = {};
      FIELDS.forEach(function (f) { draft[f.key] = clean(f.key, p[f.key]); });
    }
    editing = email;
    editingIn = key;
    render();
    focusIn(email, key, 'input[name="company"]');
  }

  function closeEdit(email) {
    if (saving === email) return;            // its answer is on the way: the form waits for it
    var key = editingIn;
    editing = null;
    editingIn = null;
    draft = null;
    render();
    focusIn(email, key, "button[data-act=edit]");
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
    Array.prototype.forEach.call(document.querySelectorAll("#rv-body [data-act=edit], #rv-body [data-act=add], #rv-body [data-act=owner]," +
      " #rv-body [data-act=add-maintenance], #rv-body [data-act=set-aside], #rv-body [data-act=move-back]," +
      " #rv-body [data-act=add-all], #rv-body [data-act=add-all-maintenance], #rv-body [data-act=box-owner]"), off);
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
      var live = cardEl(email, editingIn);
      var f = editing === email && live && live.querySelector("form.rv-edit");
      if (f) showErrors(f, e);
      else BD.toast(BD.errText(e), { kind: "error" });   // the card is out of sight: still say why
    });
  }

  /** Where an action on a card was taken (#1092), read before it redraws: the box, the keys of the boxes
   *  after it in order, and the place of the card's `selector` button among the box's own. */
  function spotOf(email, key, selector) {
    var boxes = Array.prototype.slice.call(document.querySelectorAll("#rv-body .rv-proj"));
    var box = boxEl(key), card = cardEl(email, key);
    var own = card && card.querySelector(selector);
    var btns = box ? Array.prototype.slice.call(box.querySelectorAll(selector)) : [];
    var after = boxes.slice(boxes.indexOf(box) + 1).map(function (b) { return b.getAttribute("data-key"); });
    return { key: key, after: after, at: Math.max(btns.indexOf(own), 0) };
  }

  /** After a card leaves its tab, focus goes to the same button on the next card in the box the action was
   *  taken in: the `at`th button matching `selector` there (the last when fewer are left). With the box gone
   *  (nobody left in it on the tab), or none of the button left in it, the first one in the boxes after it
   *  that are still drawn (the person may have been the only one in an earlier box too, so the place alone
   *  would skip one); else the page's heading. With `prefer` (a data-act), that button of the same card
   *  instead when the card has one. */
  function focusAfter(selector, spot, prefer) {
    var boxes = Array.prototype.slice.call(document.querySelectorAll("#rv-body .rv-proj"));
    var box = boxEl(spot.key);
    var start = box ? boxes.indexOf(box) : boxes.length;
    if (!box) {
      for (var a = 0; a < spot.after.length && start === boxes.length; a++) {
        var later = boxEl(spot.after[a]);
        if (later) start = boxes.indexOf(later);
      }
    }
    var next = null;
    for (var k = Math.max(start, 0); k < boxes.length && !next; k++) {
      var btns = boxes[k].querySelectorAll(selector);
      if (btns.length) next = btns[boxes[k] === box ? Math.min(spot.at, btns.length - 1) : 0];
    }
    var card = next && prefer ? next.closest(".rv-card") : null;
    var same = card ? card.querySelector("button[data-act=" + prefer + "]") : null;
    if (same) next = same;
    if (next) next.focus(); else $("rv-title").focus();
  }

  // ── Add to BD (#1027) and Add as maintenance (#1091) ────────────────────────────────────────
  /** `act` is the button pressed: "add" (Add to BD, or "Add to <Company>") or "add-maintenance". */
  function addToBd(email, act, key) {
    var p = find(email);
    if (!p || !mayAdd(p) || busy() || noOwner(p) || editing === email) return;
    var maintenance = act === "add-maintenance" && !kindOf(p);
    var body = { email: email };
    if (picksOwner()) body.owner_id = Number(ownerOf(p));
    if (maintenance) body.as_maintenance = true;
    var spot = spotOf(email, key, "button[data-act=add]");
    adding = email;
    addingAs = maintenance ? "add-maintenance" : "add";
    render();                                 // this card busy, every other button off
    var pressed = addingAs;
    Api.post(ADD_ROUTE, body).then(function (res) {
      adding = null;
      addingAs = null;
      var at = items.indexOf(find(email));
      if (at !== -1 && res.item) items[at] = res.item;
      delete owners[email];
      render();
      // every card that may be added has exactly one data-act=add (Add to BD, or "Add to <Account>"); on it,
      // the button pressed when the card has one, so a run of Add as maintenance needs no Shift+Tab
      focusAfter("button[data-act=add]", spot, pressed);
      var name = trim(res.item && res.item.name) || email;
      var dups = (res.possible_duplicates || []).length;
      var done = "Added " + name + (res.item && res.item.added_as === "maintenance" ? " as maintenance." : " to BD.");
      BD.toast(dups ? done + " They may be a duplicate: check their contact page." : done, { kind: "ok" });
    }, function (e) {
      adding = null;
      addingAs = null;
      var fields = (e && e.fields) || {};
      if (e && (e.status === 409 || e.status === 404)) {
        BD.toast(BD.errText(e), { kind: "error" });
        // show what is true now; the pressed button is gone with the redraw, so focus goes to the heading
        load().then(function () { $("rv-title").focus(); });
        return;
      }
      if (fields.name || fields.company) {
        render();
        openEdit(email, key);                 // the box to fill, with the server's words under it
        var card = cardEl(email, key);
        var form = card && card.querySelector("form.rv-edit");
        if (form) { showErrors(form, e); return; }
      }
      render();
      BD.toast(BD.errText(e), { kind: "error" });
    });
  }

  // ── Add all to BD and Add all as maintenance on a project box (#1094) ────────────────────────
  /** The toast after an Add all: who was added and as which kind, how many were skipped, and any possible
   *  duplicates. `added` is the people added, their cards as the answer gave them. */
  function addAllWords(added, res) {
    var n = added.length;
    var mt = added.filter(function (p) { return p.added_as === "maintenance"; }).length;
    var words = n === 1 ? "Added " + (trim(added[0].name) || added[0].email) + (mt ? " as maintenance." : " to BD.")
      : n ? "Added " + n + " people" + (mt && mt < n ? ": " + (n - mt) + " to BD, " + mt + " as maintenance." : mt ? " as maintenance." : " to BD.")
      : "Nobody was added.";
    var k = (res.skipped || []).length;
    if (k) words += " Skipped " + k + ".";
    var dups = Number(res.possible_duplicates) || 0;
    if (dups) words += dups === 1 ? " One may be a duplicate: check their contact page." : " Some may be duplicates: check their contact pages.";
    return words;
  }

  /** After an Add all, focus goes to the box's note of who was skipped; with the box gone, to the same button
   *  in the first box after it still drawn (`after`, the keys drawn after it before the press); else the
   *  page's heading. */
  function focusBox(key, after, act) {
    var box = boxEl(key);
    var el = box ? (box.querySelector(".rv-proj-note") || box.querySelector("button[data-act=" + act + "]")) : null;
    for (var a = 0; !el && a < after.length; a++) {
      var later = boxEl(after[a]);
      el = later && later.querySelector("button[data-act=" + act + "]");
    }
    if (el) el.focus(); else $("rv-title").focus();
  }

  /** `act` is the button pressed: "add-all" or "add-all-maintenance". One POST for the box: its project id
   *  and everyone it shows, with the box's owner; the server checks each person again. */
  function addAll(key, act) {
    if (busy()) return;
    var b = shownBoxes().filter(function (x) { return x.key === key; })[0];
    if (!b || !mayAddAll(b) || boxNoOwner(key) || boxHeld(b)) return;
    var body = { project_id: boxProject(b), emails: b.people.map(function (p) { return p.email; }) };
    if (picksOwner()) body.owner_id = Number(boxOwnerOf(key));
    if (act === "add-all-maintenance") body.as_maintenance = true;
    var drawn = Array.prototype.map.call(document.querySelectorAll("#rv-body .rv-proj"), function (x) { return x.getAttribute("data-key"); });
    var after = drawn.slice(drawn.indexOf(key) + 1);
    addingAll = key;
    addingAllAs = act;
    delete boxNotes[key];
    render();                                 // this box busy, every other button off
    Api.post(ADD_ALL_ROUTE, body).then(function (res) {
      addingAll = null;
      addingAllAs = null;
      var cards = {};
      (res.items || []).forEach(function (c) { if (c && c.email) cards[c.email] = c; });
      // each person named: their card as it is now; a skipped one with no card is off the list (in BD now,
      // or on no proposal in the window now)
      body.emails.forEach(function (email) {
        var at = items.indexOf(find(email));
        if (at === -1) return;
        if (cards[email]) items[at] = cards[email];
        else if ((res.added || []).indexOf(email) === -1) items.splice(at, 1);
      });
      (res.added || []).forEach(function (email) { delete owners[email]; });
      if ((res.skipped || []).length) boxNotes[key] = { head: b.head, skipped: res.skipped };
      render();
      focusBox(key, after, act);
      var added = (res.added || []).map(function (email) { return cards[email] || find(email); }).filter(Boolean);
      BD.toast(addAllWords(added, res), { kind: added.length ? "ok" : "error" });
    }, function (e) {
      // Any failure reloads the list: each person is added on their own, so some may be in BD already (a
      // database error, or a timeout after the server finished), and a 503 means the proposal list is down.
      addingAll = null;
      addingAllAs = null;
      BD.toast(BD.errText(e), { kind: "error" });
      load().then(function () { focusBox(key, after, act); });
    });
  }

  // ── Not a BD contact and Move back (#1028) ─────────────────────────────────────────────────
  /** One decision about a person: the POST, the card swapped for the answer (or dropped when `drop` says
   *  so), the toast. A 409 or 404 says why and reloads the list, so the page shows what is true now. */
  function decide(email, key, route, focusSel, done) {
    var p = find(email);
    if (!p || busy()) return;
    var spot = spotOf(email, key, focusSel);
    deciding = email;
    render();                                 // this card busy, every other button off
    Api.post(route, { email: email }).then(function (res) {
      deciding = null;
      var at = items.indexOf(find(email));
      var words = done(res);
      if (at !== -1) {
        if (res.listed === false) items.splice(at, 1);
        else if (res.item) items[at] = res.item;
      }
      render();
      focusAfter(focusSel, spot);
      BD.toast(words, { kind: "ok" });
    }, function (e) {
      deciding = null;
      BD.toast(BD.errText(e), { kind: "error" });
      if (e && (e.status === 409 || e.status === 404)) {
        load().then(function () { $("rv-title").focus(); });
        return;
      }
      render();
    });
  }

  function setAside(email, key) {
    var p = find(email);
    if (!p || !mayEdit(p) || editing === email) return;
    decide(email, key, SET_ASIDE_ROUTE, "button[data-act=set-aside]", function (res) {
      return "Set " + (trim(res.item && res.item.name) || trim(p.name) || email) + " aside. They're on Not added.";
    });
  }

  function moveBack(email, key) {
    var p = find(email);
    if (!p || !mayMoveBack(p)) return;
    decide(email, key, MOVE_BACK_ROUTE, "button[data-act=move-back]", function (res) {
      // a person not listed comes back with nothing but what was typed: the name is the card's as it was.
      // Why they are not listed is the server's answer, not this page's last load.
      var name = trim(res.item && res.item.name) || trim(p.name) || email;
      if (res.listed !== false) return "Moved " + name + " back to To review.";
      if (res.in_bd) return "Moved " + name + " back. They're in BD now, so they won't show on To review.";
      return "Moved " + name + " back. They'll show on To review " +
        (res.freshness === "offline" ? "when the proposal list is back." : "with their next proposal.");
    });
  }

  function load() {
    var seq = ++loadSeq;
    var body = $("rv-body");
    body.setAttribute("aria-busy", "true");
    body.innerHTML = '<div class="skeleton skeleton-card"></div><div class="skeleton skeleton-card"></div>';
    // the list and the owner picker's people come in together, and the page draws once both are in
    return Promise.all([Api.get("/api/bd/review/candidates"), people]).then(function (got) {
      var res = got[0];
      if (seq !== loadSeq) return;
      items = (res.items || []).filter(function (p) { return VIEWS[p.state]; });
      boxNotes = {};                           // a fresh list: what the last Add all skipped may be fixed now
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
    me = res.body.user || null;
    // The owner picker's people (an admin's and an assistant's page only), asked beside the list, and in
    // before the first draw. If they do not load, the picker says so and Add stays off (noOwner); an
    // admin's still holds "Me" to pick on purpose.
    if (picksOwner()) {
      people = Api.get("/api/bd/users").then(function (r) { users = r.items || []; },
        function () { users = []; usersFailed = true; });
    }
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
      var card = e.target.closest(".rv-card"), box = e.target.closest(".rv-proj");
      var email = card && card.getAttribute("data-email");
      var key = box && box.getAttribute("data-key");
      if (e.target.closest("button[data-act=edit]")) openEdit(email, key);
      else if (e.target.closest("button[data-act=cancel]")) closeEdit(email);
      else if (e.target.closest("button[data-act=add]")) addToBd(email, "add", key);
      else if (e.target.closest("button[data-act=add-maintenance]")) addToBd(email, "add-maintenance", key);
      else if (e.target.closest("button[data-act=add-all]")) addAll(key, "add-all");
      else if (e.target.closest("button[data-act=add-all-maintenance]")) addAll(key, "add-all-maintenance");
      else if (e.target.closest("button[data-act=set-aside]")) setAside(email, key);
      else if (e.target.closest("button[data-act=move-back]")) moveBack(email, key);
    });
    $("rv-body").addEventListener("change", function (e) {
      // A box's Owner pick (#1094): kept by the box's key; only its own Add all buttons follow (an admin with no
      // salesperson picking "Me" turns them on), and the picker keeps its focus.
      var boxPick = e.target.closest && e.target.closest("select[data-act=box-owner]");
      var boxOf = boxPick && boxPick.closest(".rv-proj");
      if (boxOf) {
        var bkey = boxOf.getAttribute("data-key");
        if (boxPick.value) boxOwners[bkey] = Number(boxPick.value);
        else delete boxOwners[bkey];
        var shown = shownBoxes().filter(function (x) { return x.key === bkey; })[0];
        Array.prototype.forEach.call(boxOf.querySelectorAll("button[data-act=add-all], button[data-act=add-all-maintenance]"), function (btn) {
          btn.disabled = busy() || boxNoOwner(bkey) || (!!shown && boxHeld(shown));
        });
        return;
      }
      var pick = e.target.closest && e.target.closest("select[data-act=owner]");
      var card = pick && pick.closest(".rv-card");
      if (!card) return;
      var email = card.getAttribute("data-email");
      if (pick.value) owners[email] = Number(pick.value);
      else delete owners[email];
      // Only this person's cards follow the pick: their picker in every other box shows it (#1092: one pick
      // per person), and their Add buttons turn on when an admin with no salesperson picks "Me". The picker
      // keeps its focus, so nothing is redrawn.
      var p = find(email);
      Array.prototype.forEach.call(document.querySelectorAll("#rv-body .rv-card"), function (c) {
        if (c.getAttribute("data-email") !== email) return;
        var other = c.querySelector("select[data-act=owner]");
        if (other && other !== pick) other.value = pick.value;
        Array.prototype.forEach.call(c.querySelectorAll("button[data-act=add], button[data-act=add-maintenance]"), function (b) {
          if (p) b.disabled = busy() || noOwner(p) || editing === email;
        });
      });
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
