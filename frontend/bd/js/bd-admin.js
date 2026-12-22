/* BD's Admin page, /bd/admin.html (#809: BD's js/admin.js, moved in as it works today, restyled like
 * the proposal tool by the approved BD mock-up).
 *
 * An admin sees everything: the People table (each person's BD role and whether their BD login is on),
 * the Weekly call list settings and "Make a weekly list now", the goals (editable) and the counting rule
 * (fixed), the lead-source and industry Dropdown choices, the phone system status and the unmatched calls,
 * the Spreadsheet imports with their history, and the Duplicate companies (the likely duplicate BD
 * accounts: Merge, Not the same, Undo merge and Recently merged, moved here from Contacts on 2026-12-02).
 * The assistant sees
 * only the unmatched calls, the imports and the likely duplicate accounts; nothing admin-only is even
 * asked for her.
 *
 * This page is BD's own. It is apart from the proposal tool's Admin page (/admin.html) and changes BD
 * logins only (GET/POST/PATCH /api/bd/admin/users): never a tool profile, role, sidebar policy or
 * Special permission. Who may open the BD CRM at all is the tool's Admin page's business.
 *
 * WHAT CHANGED IN THE MOVE:
 *   - BD's own shell (BDAuth) is gone: the page reads who this is from TWAuth.bdMe() (the one
 *     /api/bd/me answer the sidebar's BD group reads), and a failed answer is said in
 *     TWAuth.bdFailure's words. Each section is shown by `can`, never by a role name:
 *       admin          People, Weekly call list, Goals, Dropdown choices, the phone status, the Call recorders' keys
 *       admin_area     the page itself (BD's page gate) and the unmatched calls (the assistant's part)
 *       import         Spreadsheet imports: the import and past imports, for whoever the page opens for
 *       merge_companies  Duplicate companies: the likely duplicate BD accounts (#811, Q21, Q36), with Merge,
 *                      Not the same, Undo merge and Recently merged (GET /api/bd/contacts/accounts/duplicates,
 *                      POST .../{id}/merge, .../merges/{id}/undo, .../duplicates/keep). Contacts shows
 *                      none of it since 2026-12-02 and never asks for it.
 *       manage_admins  the admin roles in the People table, and an admin's row (Q29: the super admin's
 *                      alone). A plain admin's locked row, and the add form, say why. Also making and
 *                      turning off a Call recorder's key (#846), the super admin's alone too.
 *     A person with neither admin nor admin_area is told Admin is not part of their BD role. That is
 *     the salesperson too (#810): BD's sidebar never showed them Admin, and their import is back on
 *     Contacts, where BD had it.
 *   - THE IMPORT. #809 put it here, at the top of Past imports, while Contacts had not moved; #810 put
 *     it back on Contacts. Both pages open the one dialog, BD.importWorkbook (bd-shared.js): a
 *     test run first, then "Import now".
 *   - The unknown calls' words and their dismiss dialog are bd-shared.js's (BD.callWords,
 *     BD.dismissCall): Contacts shows the newest three, with links here to attach them.
 *   - A new login's email is checked by the server (the tool's sign-in domain), not by the page.
 *   - Confirmations are BD.dialog's, the attach form opens with BD.sheet (bd-shared.js's focus trap),
 *     toasts are BD.toast's, and every route is under /api/bd/ (docs/bd/api-contract.md, "Admin").
 *   - "Open contact" after an attach goes to the contact page, a /bd/ page, through BD.pageHref.
 *
 * THE WORDS (Hanz, 2026-12-08). The page's names are plain ones: BD Admin, Weekly call list, Goals,
 * Dropdown choices, Phone, Call recorders, Spreadsheet imports and Duplicate companies. Every heading,
 * field label, switch, button and column heading says what it does, on hover, on keyboard focus and on
 * a tap (BD.tips, bd-shared.js). Its data-help key finds its words in HELP below, the one place they
 * live; admin.html's own headings and buttons use the same table.
 *
 * The "Of those, not from DSBC or website" goal is gone (Hanz, 2026-12-08), and with it the lock on
 * the DSBC Sales and Website Lead lead sources: they are ordinary choices now.
 *
 * DONE BEFORE THE CRM (#1014, spec #1009 P7). Beside Pace counts from, each salesperson's number of
 * companies finished before the CRM (users PATCH done_before_crm: a whole number, 0 or more, empty is 0).
 * The pace on This Week adds it in the year of their Pace counts from date only. Only an admin sees the
 * People table, so nobody else has the control.
 *
 * GMAIL (Gmail follow-up drafts, api-contract.md). The People table's Gmail column says, read only, whose
 * Gmail is connected for follow-up drafts (GET /api/bd/admin/users' items[].gmail: {email, connected_at}
 * or null). Only the list carries it, so a role or sign-in change keeps the row's Gmail as it was.
 */
(function () {
  "use strict";

  var BD = window.BD, Api = window.BDApi;
  var esc = BD.esc, errText = BD.errText, setBusy = BD.setBusy, pill = BD.pill;

  var DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"];
  // The run builds next week's list and closes this week's open tasks: the end of the week only
  // (the server's weekly.ALLOWED_RUN_DAYS).
  var RUN_DAYS = ["friday", "saturday", "sunday"];
  var BASE_ROLES = ["salesperson", "assistant", "manager"];
  var ADMIN_ROLES = ["admin", "super_admin"];
  var LIST_SIZE = 10;            // the weekly call list is always 10: new contacts + follow-ups

  // What each control does, keyed by its data-help (Hanz, 2026-12-08). The one table of these words:
  // the markup only names a key.
  var HELP = {
    // the page and its section menu
    "page-app": "This page changes the BD CRM only.",
    "page": "Settings for the BD CRM. The proposal tool has its own Admin page.",
    "nav-users": "Who uses the BD CRM, what role each person has, and whether they can sign in.",
    "nav-friday": "When each salesperson's weekly list of 10 companies to call gets made, and what goes on it.",
    "nav-rules": "How often contacts are followed up, the weekly meetings goal, and what counts as a live talk.",
    "nav-lists": "The choices offered in the Lead source and Industry boxes on every contact.",
    "nav-phone": "Whether the phone system is connected, and calls from numbers we do not know yet.",
    "nav-recorders": "The keys that let each person's call recorder send their calls to the CRM.",
    "nav-imports": "Bring contacts in from a spreadsheet, and see every past import.",
    "nav-dupes": "Companies that may be entered twice under slightly different names. Merge them or keep them apart.",
    // People
    "users": "Everyone who has a BD CRM login.",
    "add-jump": "Jumps to the form at the bottom of this list.",
    "col-person": "Their name and work email.",
    "col-role": "What this person can do in the BD CRM. Salespeople get a weekly list; an assistant handles " +
      "unknown calls, imports and duplicates; a manager can view any salesperson's week.",
    "role": "Changes save right away. Taking someone off Salesperson stops their weekly list.",
    "col-pace": "The day this person's pace starts from. It counts the companies they mark Done from that day, against " +
      "ten a week to December 31. Empty means January 1. A date from an earlier year counts as January 1 again, so " +
      "every New Year starts the full year.",
    "pace-start": "Changes save right away. Clear it to count from January 1.",
    "col-before": "Companies this person finished before they used the BD CRM. Their pace adds this number, but only " +
      "in the year of their Pace counts from date. 0 adds nothing.",
    "before-crm": "Changes save right away. Empty means 0.",
    "col-signin": "Turn off to block someone from the BD CRM without deleting anything they added.",
    "signin": "Off means they cannot open the BD CRM. Their contacts and notes stay.",
    "you": "This is you. You cannot change your own role or sign-in.",
    "signin-off": "This person's BD login is turned off.",
    "col-seen": "The last time this person used the BD CRM.",
    "col-gmail": "Whose Gmail is connected for follow-up email drafts, and since when. Each person connects their own from a call.",
    "add-user": "Gives someone a BD CRM login with a role.",
    "new-email": "Their Treadwell email. They sign in with this Google account.",
    "new-name": "How their name shows across the BD CRM.",
    "new-role": "What they can do. You can change it later in the table above.",
    "add-person": "Creates their BD login with the role you picked.",
    // Weekly call list
    "friday": "Each salesperson gets a list of 10 companies to call every week. Set when it is made and how it is split. " +
      "On This Week, Give me another adds one more company each time it is pressed, the next by score, and never changes the 10.",
    "weekly-on": "On: the list is made for every salesperson at the day and time below. Off: no list unless you make one below.",
    "run-day": "The day next week's list gets made. Friday, Saturday or Sunday.",
    "run-hour": "The hour the list gets made, in Central time.",
    "new-count": "How the list is split between new companies (no live talk yet) and follow-ups. Up to 3 due " +
      "maintenance follow-ups go on first; the rest is split this way.",
    "fu-count": "Filled in for you: 10 minus the new number. Companies we have had a live talk with before.",
    "weekly-save": "Saves the four settings above. Nothing changes until you save.",
    "run-card": "Use this if the automatic list did not get made or is turned off.",
    "run-owner": "Whose list to make.",
    "run-week": "Make the list for this week or next week.",
    "run-btn": "Builds the list right away. If one already exists you will be asked before it is replaced.",
    // Goals and what counts
    "rules": "Set follow-up goals here. The rule for what counts as a live talk is fixed.",
    "goals": "These can be changed and saved with Save goals.",
    "bd-cadence": "How often every BD contact should get a live talk. Changing it updates every BD contact at once, " +
      "except one that has its own schedule for a while.",
    "maint-cadence": "How many live talks a year a new maintenance contact starts with. Contacts already in " +
      "maintenance keep their own number.",
    "meet-goal": "Shown on This Week as 'Meetings this week: 2 of 5' when the goal is 5. Meetings, hosted events " +
      "and calls that set a meeting count. Set 0 to hide it.",
    "tries-bd": "How many calls, voicemails, emails or texts with no answer before the CRM writes an email for you to " +
      "check and save. The count starts again when they answer or when you save the email. 1 to 5.",
    "tries-maint": "The same, for maintenance accounts. The tries can be in different weeks, and only tries made " +
      "while the person is due count. The email stays due until you save it or they answer. 1 to 5.",
    "goals-save": "Saves the goals above. A new BD cadence applies to every BD contact without its own schedule right away.",
    "live-talk": "Only live talks count toward follow-up goals.",
    "fixed": "This rule is built in and is the same for everyone.",
    "counts": "A phone call where you talked or set a meeting, a meeting, or a hosted event.",
    "not-counts": "These are still logged on the contact, but they do not count toward goals.",
    "maint-due": "120 days after their last real conversation with us, or after the no-answer email to them was saved.",
    // Dropdown choices
    "lists": "The choices people pick from on a contact. Removing one does not change contacts that already use it.",
    "list-lead_sources": "Where a contact came from.",
    "list-industries": "What kind of business the contact is in.",
    "list-count": "How many choices are in this list.",
    "chip-x": "Takes this choice off the list. Contacts that already use it keep it.",
    "list-word": "Type a new choice, then press Add to list.",
    "list-add": "Adds it here. Press Save to keep it.",
    "list-save": "Saves your changes to this list for everyone.",
    "list-revert": "Puts the list back the way it was last saved.",
    // Phone
    "phone": "Whether calls are reaching the CRM, and calls we could not match to a contact.",
    "phone-status": "Connected means calls from the phone system are coming into the CRM.",
    "unknown": "Calls we could not match to a contact. Attach each one so it counts, or dismiss it.",
    "attach": "Log this call on the right contact so it shows in their history and can count.",
    "dismiss": "Removes the call from this list for good. It is not logged on any contact.",
    "attach-q": "Type a name, company or phone number, then pick the person.",
    "attach-outcome": "Only 'We talked' counts toward the goal.",
    "attach-save": "Next time this number calls, it will match this contact.",
    "attach-yes": "Logs the call on the picked contact.",
    "attach-cancel": "Closes this without attaching the call.",
    // Call recorders
    "recorders": "Each person's call recorder needs a key to send their calls here.",
    "rec-status": "Whether the recorder on that computer is sending calls right now.",
    "key-off": "Stops this computer's recorder sending calls. You cannot undo this; make a new key instead.",
    "key-copy": "Copy it now and paste it into the recorder. It will not be shown again.",
    "add-key": "Makes a key for one person's computer.",
    "key-user": "Calls sent with this key are filed under this person.",
    "key-label": "A name to tell this key apart, like 'office PC'.",
    "key-make": "Creates the key. It is shown only once, so copy it straight away.",
    // Spreadsheet imports
    "imports": "Bring contacts in from a spreadsheet and see each past import.",
    "import": "Choose an Excel or CSV file. You see a test run first; nothing changes until you press Import now.",
    "test-run": "A preview. Nothing was added or changed.",
    "col-file": "The file imported, when, and by whom.",
    "col-rows": "How many rows were in the file.",
    "col-created": "New contacts added.",
    "col-updated": "Contacts already here that got new details.",
    "col-skipped": "Rows that match a contact already here and had nothing new to add, and rows for people at an " +
      "archived company. Nothing changed for them.",
    "col-dupes": "Rows that may be the same person as a contact already here. They were added anyway, and a note " +
      "on the new contact's page names the match.",
    "col-problems": "Click to see which rows had a problem and why.",
    // Duplicate companies
    "dupes": "Companies that may be the same one entered twice. Merge them or mark them as different.",
    "same": "Click a name to see its people on Contacts.",
    "merge": "Combines the two into one company. You choose which name stays, and you can undo it.",
    "keep": "These are different companies. They won't be suggested again, and this can't be undone here.",
    "merged": "Merges you can still undo.",
    "unmerge": "Puts the two companies back as they were.",
    "merge-name": "The company whose name you keep is the one everyone moves into.",
    "merge-yes": "Moves everyone into the company whose name stays. You can undo it.",
    "merge-no": "Closes this and merges nothing.",
  };
  BD.tips.use(HELP);
  var tip = BD.tips.html;
  /** A data-help attribute, for a control that keeps its own look. */
  function help(key) { return ' data-help="' + esc(key) + '"'; }

  var S = {
    me: null, can: {}, today: "",
    users: [], settings: null, telephony: null, unmatched: [], imports: [], keys: [], madeKey: null,
    dupes: null, merging: {}, mergeToasts: {},
    draft: { lead_sources: [], industries: [] },
  };

  function $(id) { return document.getElementById(id); }
  function ico(name, size) { return BD.icon(name, size || 16); }
  function cap(s) { return String(s || "").charAt(0).toUpperCase() + String(s || "").slice(1); }
  function hourLabel(h) { return ((Number(h) % 12) || 12) + ":00 " + (Number(h) < 12 ? "AM" : "PM"); }
  function sameList(a, b) { return JSON.stringify(a || []) === JSON.stringify(b || []); }
  function roleWord(r) { return BD.LABELS.role[r] || r; }
  function isAdminRole(r) { return ADMIN_ROLES.indexOf(r) !== -1; }
  function full() { return S.can.admin === true; }
  function mayManageAdmins() { return S.can.manage_admins === true; }
  /** An email that may break after its "@" on a narrow screen, never cut off. */
  function emailHtml(s) { return esc(s).replace("@", "<wbr>@"); }
  function focusId(id) {
    var n = id && $(id);
    if (n && !n.disabled && n.focus) { n.focus(); return true; }
    return false;
  }

  /** A section that did not load: the reason and Try again (one click handler on the box, so a
   *  redraw never leaves a dead button). */
  function sectionError(box, e, retry) {
    if (!box) return;
    BD.errorBox(box, e);
    box._adRetry = retry;
  }
  function wireRetry(box) {
    if (!box) return;
    box.addEventListener("click", function (e) {
      var b = e.target.closest && e.target.closest("[data-retry]");
      if (b && typeof box._adRetry === "function") box._adRetry();
    });
  }

  function showFieldErrors(form, fields) {
    if (!form || !form.querySelectorAll) return;
    Array.prototype.forEach.call(form.querySelectorAll(".field"), function (f) {
      f.classList.remove("has-error");
      var old = f.querySelector(".field-error");
      if (old) old.parentNode.removeChild(old);
    });
    Object.keys(fields || {}).forEach(function (k) {
      var input = form.querySelector('[name="' + k + '"]');
      var field = input && input.closest(".field");
      if (!field) return;
      field.classList.add("has-error");
      var msg = document.createElement("div");
      msg.className = "field-error";
      msg.setAttribute("role", "alert");
      msg.textContent = fields[k];
      field.appendChild(msg);
    });
  }

  // ── people (BD logins) ───────────────────────────────────────────────────────────────────
  /** The roles this person may give: an admin role only with can.manage_admins (a plain admin can't
   *  make or change an admin). A locked admin row still shows its own role. */
  function roleOptions(current) {
    var list = BASE_ROLES.slice();
    if (mayManageAdmins()) list = list.concat(ADMIN_ROLES);
    else if (isAdminRole(current)) list.push(current);
    return list.map(function (r) {
      return '<option value="' + esc(r) + '"' + (r === current ? " selected" : "") + ">" + esc(roleWord(r)) + "</option>";
    }).join("");
  }

  function userById(id) { return S.users.filter(function (x) { return x.id === id; })[0] || null; }

  function userRow(u) {
    var self = S.me && u.id === S.me.id;
    var locked = self || (isAdminRole(u.role) && !mayManageAdmins());
    var why = self ? "You can't change your own role or sign-in." : (locked ? "Only a super admin can change an admin." : "");
    var seen = u.last_seen_at ? BD.fmtBizDate(u.last_seen_at, "short") + ", " + BD.fmtBizTime(u.last_seen_at) : "Not signed in yet";
    var id = esc(u.id);
    return '<tr class="ad-user" data-id="' + id + '">' +
      '<td class="ad-c-who"><div class="ad-who">' + BD.avatarHTML(u) +
      '<div class="who"><span class="who-name">' + esc(u.name) + (self ? " " + tip("you", pill("outline", "You"), "tip-bare") : "") +
      (u.active ? "" : " " + tip("signin-off", pill("warn", "Sign-in off"), "tip-bare")) + "</span>" +
      '<span class="who-sub">' + emailHtml(u.email) + "</span></div></div></td>" +
      '<td class="ad-c-role"><label for="ad-role-' + id + '" class="sr-only">Role for ' + esc(u.name) + "</label>" +
      '<select class="select ad-role" id="ad-role-' + id + '" data-role' + help("role") + (locked ? " disabled" : "") +
      (why ? ' aria-describedby="ad-why-' + id + '"' : "") + ">" + roleOptions(u.role) + "</select>" +
      (why ? '<span class="ad-why" id="ad-why-' + id + '">' + esc(why) + "</span>" : "") + "</td>" +
      paceCell(u) + beforeCell(u) +
      '<td class="ad-c-active"><label class="ad-switch"' + help("signin") + '><button type="button" class="switch" role="switch" id="ad-active-' + id +
      '" data-active aria-checked="' + (u.active ? "true" : "false") + '" aria-label="' + (u.active ? "On" : "Off") +
      ", sign-in for " + esc(u.name) + '"' +
      (locked ? " disabled" : "") + "></button>" + "<span>" + (u.active ? "On" : "Off") + "</span></label></td>" +
      '<td class="ad-c-seen">' + (u.last_seen_at ? '<span class="ad-seen-label">Last used </span>' : "") + esc(seen) + "</td>" +
      gmailCell(u) + "</tr>";
  }

  /** "Pace counts from" (#941): a date control for a salesperson (only they have a weekly list and a pace),
   *  saved on change; empty means January 1. Anyone else has no pace. */
  function paceCell(u) {
    var label = '<span class="ad-pace-label">Pace counts from </span>';
    if (u.role !== "salesperson") {
      return '<td class="ad-c-pace">' + label + '<span class="ad-pace-none">Not used</span></td>';
    }
    var id = esc(u.id);
    return '<td class="ad-c-pace">' + label + '<label for="ad-pace-' + id + '" class="sr-only">Pace counts from, for ' + esc(u.name) + "</label>" +
      '<input class="input ad-pace" type="date" id="ad-pace-' + id + '" data-pace-start value="' + esc(u.pace_start || "") + '"' +
      help("pace-start") + " /></td>";
  }

  /** "Done before the CRM" (#1014, spec #1009 P7): a whole number for a salesperson, saved on change;
   *  empty means 0. Anyone else has no pace, so "Not used", as Pace counts from says. */
  function beforeCell(u) {
    var label = '<span class="ad-before-label">Done before the CRM </span>';
    if (u.role !== "salesperson") {
      return '<td class="ad-c-before">' + label + '<span class="ad-pace-none">Not used</span></td>';
    }
    var id = esc(u.id);
    return '<td class="ad-c-before">' + label + '<label for="ad-before-' + id + '" class="sr-only">Done before the CRM, for ' + esc(u.name) + "</label>" +
      '<input class="input ad-before" type="number" min="0" max="10000" step="1" inputmode="numeric" id="ad-before-' + id +
      '" data-before-crm value="' + esc(u.done_before_crm || 0) + '"' + help("before-crm") + " /></td>";
  }

  /** Whose Gmail is connected for follow-up drafts (read only): the address and since when, or "Not
   *  connected". */
  function gmailCell(u) {
    var g = u.gmail;
    if (!g || !g.email) {
      return '<td class="ad-c-gmail"><span class="ad-gmail-label">Gmail: </span><span class="ad-gmail-off">Not connected</span></td>';
    }
    var since = g.connected_at ? "Since " + BD.fmtBizDate(g.connected_at, "short") : "";
    return '<td class="ad-c-gmail"><span class="ad-gmail-label">Gmail: </span><span class="ad-gmail-on">' + ico("mail", 14) +
      "<span>" + emailHtml(g.email) + "</span></span>" + (since ? '<span class="ad-gmail-since">' + esc(since) + "</span>" : "") + "</td>";
  }

  /** Redraws the table and the add form. `keep` is the id of the control to focus again. */
  function renderUsers(keep) {
    var box = $("ad-users");
    box.innerHTML =
      (S.users.length
        ? '<div class="table-wrap ad-table-wrap"><table class="table ad-users"><caption class="sr-only">People who can sign in to the BD CRM</caption><thead><tr>' +
          '<th scope="col">' + tip("col-person", "Person") + '</th><th scope="col">' + tip("col-role", "Role") +
          '</th><th scope="col">' + tip("col-pace", "Pace counts from") +
          '</th><th scope="col" class="ad-th-before">' + tip("col-before", "Done before the CRM") +
          '</th><th scope="col">' + tip("col-signin", "Can sign in") + '</th><th scope="col">' + tip("col-seen", "Last used") +
          '</th><th scope="col">' + tip("col-gmail", "Gmail") + "</th></tr></thead><tbody>" +
          S.users.map(userRow).join("") + "</tbody></table></div>"
        : '<div class="empty"><p class="empty-text">Nobody added yet.</p></div>') +
      '<form class="ad-form ad-add-user" id="ad-add-user" novalidate>' +
      '<h3 class="ad-sub-title">' + tip("add-user", "Add a person") + "</h3>" +
      '<div class="ad-grid ad-grid-3">' +
      '<div class="field"><label for="ad-new-email"' + help("new-email") + '>Work email</label><input class="input" id="ad-new-email" name="email" type="email" autocomplete="off"' + help("new-email") + " /></div>" +
      '<div class="field"><label for="ad-new-name"' + help("new-name") + '>Name</label><input class="input" id="ad-new-name" name="name" type="text" autocomplete="off" maxlength="120" placeholder="First name"' + help("new-name") + " /></div>" +
      '<div class="field"><label for="ad-new-role"' + help("new-role") + '>Role</label><select class="select" id="ad-new-role" name="role"' + help("new-role") +
      (mayManageAdmins() ? "" : ' aria-describedby="ad-new-role-hint"') + ">" + roleOptions("salesperson") + "</select>" +
      (mayManageAdmins() ? "" : '<span class="field-hint" id="ad-new-role-hint">Only a super admin can add an admin.</span>') +
      "</div></div>" +
      '<div class="wrap-row"><button type="submit" class="btn btn-primary"' + help("add-person") + ">" + ico("user-plus", 18) + "Add person</button>" +
      '<span class="field-hint">They sign in with their Treadwell Google account.</span></div></form>';
    if (keep) focusId(keep);
  }

  function replaceUser(u, keep) {
    // A PATCH answer has no `gmail` (only the list carries it): the row keeps what the list said.
    S.users = S.users.map(function (x) {
      if (x.id !== u.id) return x;
      return "gmail" in u ? u : Object.assign({}, u, { gmail: x.gmail || null });
    });
    renderUsers(keep);
    renderRunOwner();
  }

  /** PATCH one login. opts: {ok(user) -> message, keep (control id), undo (body to put it back)}. */
  function patchUser(id, body, opts) {
    return Api.patch(Api.path("admin", "users", id), body).then(function (res) {
      replaceUser(res.user, opts.keep);
      var t = { kind: "ok" };
      if (opts.undo) {
        t.ms = 8000;
        t.action = { label: "Undo", onClick: function () {
          patchUser(id, opts.undo, { keep: opts.keep, ok: opts.undoOk || function (nu) { return "Put back: " + nu.name + " is " + roleWord(nu.role).toLowerCase() + " again."; } });
        } };
      }
      BD.toast(opts.ok(res.user), t);
    }, function (e) {
      renderUsers(opts.keep);                         // put the control back where it was
      BD.toast(errText(e), { kind: "error" });
    });
  }

  function changeRole(sel) {
    var id = Number(sel.closest(".ad-user").getAttribute("data-id"));
    var u = userById(id);
    if (!u) return;
    var from = u.role, to = sel.value, keep = sel.id;
    if (to === from) return;
    var go = function () {
      patchUser(id, { role: to }, { keep: keep, undo: { role: from },
        ok: function (nu) { return nu.name + " is now " + roleWord(nu.role).toLowerCase() + "."; } });
    };
    if (from !== "salesperson") { go(); return; }
    // Moving off salesperson takes away a weekly list: ask first.
    var others = S.users.filter(function (x) { return x.role === "salesperson" && x.active && x.id !== id; }).length;
    BD.dialog({
      title: "Make " + u.name + " " + roleWord(to).toLowerCase() + "?",
      text: u.name + " stops getting a weekly list of 10." +
        (others ? "" : " Nobody else is a salesperson, so no weekly list is made until someone is."),
      yes: "Yes, make " + roleWord(to).toLowerCase(),
    }).then(function (yes) {
      if (yes) { go(); return; }
      sel.value = from;
      sel.focus();
    });
  }

  /** Saves a salesperson's "Pace counts from" date as it is picked; clearing it means January 1. */
  function changePaceStart(inp) {
    var id = Number(inp.closest(".ad-user").getAttribute("data-id"));
    var u = userById(id);
    if (!u) return;
    if (!inp.value && inp.validity && inp.validity.badInput) return;   // half typed: not "cleared", leave the saved date alone
    var to = inp.value || null, from = u.pace_start || null, keep = inp.id;
    if (to === from) return;
    var thisYear = String(S.today || BD.bizToday()).slice(0, 4);
    var words = function (nu) {
      if (!nu.pace_start) return nu.name + "'s pace counts from January 1.";
      if (String(nu.pace_start).slice(0, 4) !== thisYear)       // only a date in this year moves the start
        return nu.name + "'s pace counts from January 1 (a date from another year counts as January 1).";
      return nu.name + "'s pace counts from " + BD.fmtBizDate(nu.pace_start) + ".";
    };
    patchUser(id, { pace_start: to }, { keep: keep, undo: { pace_start: from }, undoOk: function (nu) { return "Put back: " + words(nu); },
      ok: words });
  }

  /** Saves a salesperson's "Done before the CRM" as it is changed; empty means 0. The server says when a
   *  number is not a whole one of 0 or more, and the box goes back to what was saved. */
  function changeBeforeCrm(inp) {
    var id = Number(inp.closest(".ad-user").getAttribute("data-id"));
    var u = userById(id);
    if (!u) return;
    var from = u.done_before_crm || 0, keep = inp.id;
    if (inp.validity && inp.validity.badInput) { inp.value = String(from); return; }   // half typed: show the saved number
    var to = inp.value === "" ? 0 : Number(inp.value);
    if (to === from) { inp.value = String(from); return; }      // emptied at 0: nothing to save, show 0
    var thisYear = String(S.today || BD.bizToday()).slice(0, 4);
    var words = function (nu) {
      var n = nu.done_before_crm || 0;
      if (!n) return "Nothing done before the CRM is added to " + nu.name + "'s pace.";
      if (!nu.pace_start || String(nu.pace_start).slice(0, 4) !== thisYear)
        return nu.name + ": " + n + " done before the CRM. It counts once their Pace counts from date is in this year.";
      return nu.name + "'s pace includes " + n + " done before the CRM.";
    };
    patchUser(id, { done_before_crm: inp.value === "" ? "" : to }, { keep: keep, undo: { done_before_crm: from },
      undoOk: function (nu) { return "Put back: " + words(nu); }, ok: words });
  }

  function toggleActive(sw) {
    var id = Number(sw.closest(".ad-user").getAttribute("data-id"));
    var u = userById(id);
    if (!u) return;
    var keep = sw.id;
    var go = function () {
      patchUser(id, { active: !u.active }, { keep: keep,
        ok: function (nu) { return nu.name + (nu.active ? " can sign in again." : " can no longer sign in."); } });
    };
    if (!u.active) { go(); return; }
    BD.dialog({
      title: "Turn off sign-in for " + u.name + "?",
      text: u.name + " can't open the BD CRM until you turn it back on. Nothing they added is lost.",
      yes: "Turn off sign-in",
      danger: true,
    }).then(function (yes) { if (yes) go(); });
  }

  function wireUsers() {
    var box = $("ad-users");
    box.addEventListener("change", function (e) {
      var sel = e.target.closest && e.target.closest("select[data-role]");
      if (sel) changeRole(sel);
      var pace = e.target.closest && e.target.closest("input[data-pace-start]");
      if (pace) changePaceStart(pace);
      var before = e.target.closest && e.target.closest("input[data-before-crm]");
      if (before) changeBeforeCrm(before);
    });
    box.addEventListener("click", function (e) {
      var sw = e.target.closest && e.target.closest("button[data-active]");
      if (sw) toggleActive(sw);
    });
    box.addEventListener("submit", function (e) {
      var form = e.target.closest && e.target.closest("#ad-add-user");
      if (!form) return;
      e.preventDefault();
      var btn = form.querySelector('button[type="submit"]');
      var body = { email: form.elements.email.value.trim(), name: form.elements.name.value.trim(), role: form.elements.role.value };
      var fields = {};
      if (!/^[^@\s]+@[^@\s]+$/.test(body.email)) fields.email = "Type their work email.";
      showFieldErrors(form, fields);
      if (Object.keys(fields).length) { form.elements.email.focus(); return; }
      setBusy(btn, true);
      Api.post("/api/bd/admin/users", body).then(function (res) {
        S.users.push(res.user);
        renderUsers("ad-new-email");
        renderRunOwner();
        BD.toast(res.user.name + " was added as " + roleWord(res.user.role).toLowerCase() + ".", { kind: "ok" });
      }, function (err) {
        setBusy(btn, false);
        showFieldErrors(form, err && err.fields);
        BD.toast(err && err.message ? err.message : "That person was not added.", { kind: "error" });
      });
    });
    $("ad-add-jump").insertAdjacentHTML("afterbegin", ico("user-plus", 18));
    $("ad-add-jump").addEventListener("click", function () {
      var f = $("ad-new-email");
      if (!f) return;
      f.scrollIntoView({ block: "center" });
      f.focus();
    });
  }

  function loadUsers() {
    return Api.get("/api/bd/admin/users").then(function (res) { S.users = res.items || []; renderUsers(); })
      .catch(function (e) { sectionError($("ad-users"), e, loadUsers); });
  }

  // ── the weekly call list (the Friday list) ──────────────────────────────────────────────
  function fridayHint(w) {
    return w.enabled ? "Made every " + cap(String(w.run_day || "")).slice(0, 3) + " at " + hourLabel(w.run_hour) + " Central, for the week after."
      : "Off. No list is made unless you make one below.";
  }

  function followups(n) { return Number.isInteger(n) && n >= 0 && n <= LIST_SIZE ? LIST_SIZE - n : null; }

  /** The Monday of this week and of next week (Central). */
  function weekChoices() {
    var ws = BD.bizWeekStart(S.today);
    return { "this": ws, next: window.BDCore.addDays(ws, 7) };
  }

  /** "Next week" once the automatic run time has passed this week (a Friday 4 PM run that failed,
   *  fixed on Friday evening or the weekend), else "this week". The hour is Central's. */
  function defaultRunWeek() {
    var w = (S.settings && S.settings.weekly) || {};
    var dayIdx = BD.daysBetween(BD.bizWeekStart(S.today), S.today);          // Mon 0 .. Sun 6
    var runIdx = DAYS.indexOf(w.run_day);
    var hour = Number(String(BD.bizNowISO(S.today)).slice(11, 13));
    if (runIdx === -1) return "this";
    return dayIdx > runIdx || (dayIdx === runIdx && hour >= Number(w.run_hour)) ? "next" : "this";
  }

  function renderFriday() {
    var w = S.settings.weekly || {};
    var dayOpts = RUN_DAYS.map(function (d) { return '<option value="' + d + '"' + (d === w.run_day ? " selected" : "") + ">" + cap(d) + "</option>"; }).join("");
    var hourOpts = "";
    for (var h = 0; h < 24; h++) hourOpts += '<option value="' + h + '"' + (h === Number(w.run_hour) ? " selected" : "") + ">" + hourLabel(h) + "</option>";
    var prev = $("ad-run-week");      // a save redraws this card: keep the pick
    var wk = weekChoices(), pick = prev && (prev.value === "this" || prev.value === "next") ? prev.value : defaultRunWeek();
    var weekOpts = [["this", "This week"], ["next", "Next week"]].map(function (x) {
      return '<option value="' + x[0] + '"' + (x[0] === pick ? " selected" : "") + ">" + x[1] + " (" + esc(BD.fmtBizDate(wk[x[0]], "short")) + ")</option>";
    }).join("");
    $("ad-friday").innerHTML =
      '<form class="ad-form" id="ad-weekly-form" novalidate>' +
      '<label class="ad-switch ad-switch-lead"' + help("weekly-on") + '><button type="button" class="switch" role="switch" id="ad-weekly-on" aria-checked="' + (w.enabled ? "true" : "false") + '" aria-labelledby="ad-weekly-on-l"></button>' +
      '<span id="ad-weekly-on-l">Make the list automatically each week</span></label>' +
      '<div class="ad-grid">' +
      '<div class="field"><label for="ad-run-day"' + help("run-day") + ">Day it's made</label>" +
      '<select class="select" id="ad-run-day" name="run_day"' + help("run-day") + ">" + dayOpts + "</select></div>" +
      '<div class="field"><label for="ad-run-hour"' + help("run-hour") + ">Time it's made (Central)</label>" +
      '<select class="select" id="ad-run-hour" name="run_hour"' + help("run-hour") + ">" + hourOpts + "</select></div>" +
      '<div class="field"><label for="ad-new-count"' + help("new-count") + ">New contacts on the list</label>" +
      '<input class="input" id="ad-new-count" name="new_count" type="number" min="0" max="10" step="1" inputmode="numeric" value="' +
      esc(w.new_count) + '" aria-describedby="ad-fu-count"' + help("new-count") + " /></div>" +
      '<div class="field"><span class="label">' + tip("fu-count", "Follow-ups on the list") +
      '</span><output class="ad-output" id="ad-fu-count" for="ad-new-count" aria-live="polite"></output></div>' +
      "</div>" +
      '<p class="field-hint" id="ad-weekly-hint">' + esc(fridayHint(w)) + "</p>" +
      '<div class="wrap-row"><button type="submit" class="btn btn-primary"' + help("weekly-save") + ">Save list settings</button></div></form>" +
      '<hr class="divider ad-divider" />' +
      '<div class="ad-form" id="ad-run-card">' +
      '<div><h3 class="ad-sub-title">' + tip("run-card", "Make a weekly list now") + "</h3>" +
      '<p class="ad-sub-text" id="ad-run-text"></p></div>' +
      '<div class="ad-grid">' +
      '<div class="field ad-run-owner"><label for="ad-run-owner"' + help("run-owner") + '>Salesperson</label><select class="select" id="ad-run-owner"' + help("run-owner") + "></select></div>" +
      '<div class="field"><label for="ad-run-week"' + help("run-week") + '>Week of</label><select class="select" id="ad-run-week"' + help("run-week") + ">" + weekOpts + "</select></div></div>" +
      '<div class="wrap-row"><button type="button" class="btn ad-run-btn" id="ad-run-btn"' + help("run-btn") + ">" + ico("play", 18) + "Make the list now</button></div></div>";
    updateFollowups();
    renderRunOwner();
  }

  function runWeekStart() {
    var sel = $("ad-run-week");
    return weekChoices()[sel && sel.value === "next" ? "next" : "this"];
  }

  function weekOwnerName(id) {
    var u = userById(id);
    return u ? u.name : "that person";
  }

  function updateRunText() {
    var t = $("ad-run-text");
    if (!t) return;
    var sel = $("ad-run-owner");
    var owner = sel && Number(sel.value) ? weekOwnerName(Number(sel.value)) : "the salesperson";
    t.textContent = owner + ", week of " + BD.fmtBizDate(runWeekStart(), "short") + ".";
  }

  function renderRunOwner() {
    var sel = $("ad-run-owner");
    if (!sel) return;
    var keep = sel.value;
    var sales = S.users.filter(function (u) { return u.role === "salesperson" && u.active; });
    sel.innerHTML = sales.length
      ? sales.map(function (u) { return '<option value="' + esc(u.id) + '"' + (String(u.id) === keep ? " selected" : "") + ">" + esc(u.name) + "</option>"; }).join("")
      : '<option value="">No salesperson yet</option>';
    var btn = $("ad-run-btn");
    if (btn) btn.disabled = !sales.length;
    updateRunText();
  }

  function runWeekly(force) {
    var sel = $("ad-run-owner"), btn = $("ad-run-btn");
    var owner = Number(sel.value);
    if (!owner) return;
    var weekStart = runWeekStart(), when = BD.fmtBizDate(weekStart, "short"), name = weekOwnerName(owner);
    setBusy(btn, true);
    /** setBusy disabled the focused button, so focus fell to the page; put it back. */
    function done() {
      setBusy(btn, false);
      var a = document.activeElement;
      if (!a || a === document.body || a === btn) focusId("ad-run-btn");
    }
    return Api.post("/api/bd/admin/weekly/run", { owner: owner, week_start: weekStart, force: !!force }).then(function (res) {
      done();
      BD.toast("Made " + BD.plural(res.tasks_created, "task") + " for " + name + ", week of " + when + ".", { kind: "ok" });
    }, function (e) {
      done();
      if (e && e.status === 409 && !force) {
        BD.dialog({
          title: "Make the list again?",
          text: name + " already has a list for the week of " + when + ". Make it again? Anything not done on the old list is set aside, and those people are scored again.",
          yes: "Yes, make it again",
        }).then(function (yes) { if (yes) runWeekly(true); });
        return;
      }
      BD.toast(errText(e), { kind: "error" });
    });
  }

  function readFriday(form) {
    var raw = form.elements.new_count.value;
    return {
      enabled: $("ad-weekly-on").getAttribute("aria-checked") === "true",
      run_day: form.elements.run_day.value,
      run_hour: Number(form.elements.run_hour.value),
      new_count: raw === "" ? NaN : Number(raw),
    };
  }

  function updateFollowups() {
    var form = $("ad-weekly-form"), out = $("ad-fu-count");
    if (!form || !out) return;
    var fu = followups(readFriday(form).new_count);
    out.textContent = fu === null ? "New contacts must be 0 to 10." : fu + " (always 10 in all)";
  }

  function updateFridayHint() {
    var form = $("ad-weekly-form"), hint = $("ad-weekly-hint");
    if (form && hint) hint.textContent = fridayHint(readFriday(form));
  }

  function wireFriday() {
    var box = $("ad-friday");
    box.addEventListener("click", function (e) {
      if (e.target.closest && e.target.closest("#ad-run-btn")) { runWeekly(false); return; }
      var sw = e.target.closest && e.target.closest("#ad-weekly-on");
      if (sw) { sw.setAttribute("aria-checked", sw.getAttribute("aria-checked") === "true" ? "false" : "true"); updateFridayHint(); }
    });
    box.addEventListener("change", function (e) {
      if (e.target.id === "ad-run-owner" || e.target.id === "ad-run-week") { updateRunText(); return; }
      updateFridayHint();
    });
    box.addEventListener("input", function (e) { if (e.target.id === "ad-new-count") updateFollowups(); });
    box.addEventListener("submit", function (e) {
      var form = e.target.closest && e.target.closest("#ad-weekly-form");
      if (!form) return;
      e.preventDefault();
      var w = readFriday(form);
      var fields = {};
      if (followups(w.new_count) === null) fields.new_count = "Use a whole number from 0 to 10.";
      showFieldErrors(form, fields);
      if (Object.keys(fields).length) { form.elements.new_count.focus(); return; }
      w.followup_count = followups(w.new_count);
      var btn = form.querySelector('button[type="submit"]');
      setBusy(btn, true);
      Api.put("/api/bd/admin/settings", { weekly: w }).then(function (res) {
        S.settings = res.settings;
        renderFriday();
        BD.toast("List settings saved.", { kind: "ok" });
        var again = document.querySelector('#ad-weekly-form button[type="submit"]');
        if (again) again.focus();
      }, function (err) {
        setBusy(btn, false);
        var f = (err && err.fields) || {};
        showFieldErrors(form, f.weekly ? { new_count: f.weekly } : f);
        BD.toast(err && err.message ? err.message : "That did not save.", { kind: "error" });
      });
    });
  }

  // ── the yearly goals (editable) and the counting rule (fixed) ────────────────────────────
  function touchWords(s) {
    var kinds = s.touch_kinds && s.touch_kinds.length ? s.touch_kinds : ["call (answered or meeting set)", "meeting", "hosted"];
    return kinds.map(function (k) {
      if (k.indexOf("call") === 0) return "A live phone call";
      if (k === "meeting") return "A meeting";
      if (k === "hosted") return "A hosted event";
      return cap(k);
    });
  }

  function chips(words, kind) {
    return '<span class="wrap-row ad-pills">' + words.map(function (x) { return pill(kind, x); }).join("") + "</span>";
  }

  function renderRules() {
    var s = S.settings, f = s.default_frequency || {}, tr = s.tries_before_email || {};
    var num = function (id, name, label, val, lo, hi, key, hint) {
      return '<div class="field"><label for="' + id + '"' + help(key) + ">" + label + '</label><input class="input" id="' + id + '" name="' + name +
        '" type="number" min="' + lo + '" max="' + hi + '" step="1" inputmode="numeric" value="' + esc(val) + '"' +
        (hint ? ' aria-describedby="' + id + '-hint"' : "") + help(key) + " />" +
        (hint ? '<p class="field-hint" id="' + id + '-hint">' + hint + "</p>" : "") + "</div>";
    };
    $("ad-rules").innerHTML =
      '<form class="ad-form" id="ad-goals-form" novalidate>' +
      '<h3 class="ad-sub-title">' + tip("goals", "Goals") + "</h3>" +
      '<div class="ad-grid">' +
      '<div class="field"><span class="label" id="ad-freq-bd-l">' + tip("bd-cadence", "BD follow-up cadence") + "</span>" +
      '<div class="ad-seg" id="ad-freq-bd" role="radiogroup" aria-label="BD follow-up cadence" aria-describedby="ad-freq-bd-hint"' +
      help("bd-cadence") + ">" +
      [["weekly", "Weekly"], ["monthly", "Monthly"], ["quarterly", "Quarterly"]].map(function (o) {
        return '<label class="ad-seg-opt"><input type="radio" name="bd_cadence" value="' + o[0] + '"' +
          (s.bd_cadence === o[0] ? " checked" : "") + " /><span>" + o[1] + "</span></label>";
      }).join("") + "</div>" +
      '<p class="field-hint" id="ad-freq-bd-hint">Every BD contact follows this unless their contact page sets a different one.</p></div>' +
      num("ad-freq-mt", "maintenance", "Maintenance follow-up cadence", f.maintenance, 1, 52, "maint-cadence",
        "Live talks a year a new maintenance contact starts with. Separately, a maintenance contact comes due " +
        esc(s.maintenance_touch_days || 120) + " days after its last real conversation with us, or after the no-answer email to them was saved.") +
      num("ad-meet-goal", "weekly_meeting_goal", "Meetings goal each week", s.weekly_meeting_goal, 0, 50, "meet-goal") +
      num("ad-tries-bd", "tries_bd", "Unanswered tries before the email (BD accounts)", tr.bd, 1, 5, "tries-bd",
        "1 to 5. The CRM writes the email for you to check and save. It never sends it.") +
      num("ad-tries-mt", "tries_maintenance", "Unanswered tries before the email (maintenance accounts)", tr.maintenance, 1, 5,
        "tries-maint", "1 to 5. Only tries made while the person is due count.") +
      "</div>" +
      '<div class="wrap-row"><button type="submit" class="btn btn-primary"' + help("goals-save") + ">Save goals</button></div></form>" +
      '<hr class="divider ad-divider" />' +
      '<div class="ad-form">' +
      '<div><h3 class="ad-sub-title">' + tip("live-talk", "What counts as a live talk") + "</h3>" +
      '<p class="ad-sub-text ad-lock">' + ico("lock", 16) + "<span>" + tip("fixed", "Can't be changed") + "</span></p></div>" +
      '<dl class="ad-kv">' +
      "<div><dt>" + tip("counts", "Counts") + "</dt><dd>" + chips(touchWords(s), "ok") + "</dd></div>" +
      "<div><dt>" + tip("not-counts", "Does not count") + "</dt><dd>" +
      chips(["Emails", "Texts", "Notes", "Voicemails", "Calls nobody answered"], "neutral") + "</dd></div>" +
      "<div><dt>" + tip("maint-due", "When maintenance contacts come due") + "</dt><dd>Come due " + esc(s.maintenance_touch_days) +
      " days after their last real conversation with us (a live talk, or an email or text they sent), or after the no-answer " +
      "email to them was saved. Our own calls, voicemails, emails and texts with no answer do not restart it.</dd></div></dl></div>";
  }

  var TRIES_WORDS = "Use a whole number from 1 to 5.";      // PUT /api/bd/admin/settings's own words (#994)

  function wireRules() {
    $("ad-rules").addEventListener("submit", function (e) {
      var form = e.target.closest && e.target.closest("#ad-goals-form");
      if (!form) return;
      e.preventDefault();
      var v = function (k) { var x = form.elements[k].value; return x === "" ? NaN : Number(x); };
      var ok = function (n, lo, hi) { return Number.isInteger(n) && n >= lo && n <= hi; };
      var body = { bd_cadence: form.elements.bd_cadence.value, default_frequency: { maintenance: v("maintenance") },
        weekly_meeting_goal: v("weekly_meeting_goal"),
        tries_before_email: { bd: v("tries_bd"), maintenance: v("tries_maintenance") } };
      var fields = {};
      if (!ok(body.default_frequency.maintenance, 1, 52)) fields.maintenance = "Use a whole number from 1 to 52.";
      if (!ok(body.weekly_meeting_goal, 0, 50)) fields.weekly_meeting_goal = "Use a whole number from 0 to 50.";
      if (!ok(body.tries_before_email.bd, 1, 5)) fields.tries_bd = TRIES_WORDS;
      if (!ok(body.tries_before_email.maintenance, 1, 5)) fields.tries_maintenance = TRIES_WORDS;
      showFieldErrors(form, fields);
      var bad = form.querySelector(".has-error input");
      if (bad) { bad.focus(); return; }
      var btn = form.querySelector('button[type="submit"]');
      setBusy(btn, true);
      Api.put("/api/bd/admin/settings", body).then(function (res) {
        S.settings = res.settings;
        renderRules();
        BD.toast("Goals saved.", { kind: "ok" });
        var on = document.querySelector("#ad-freq-bd input:checked");
        if (on) on.focus();
      }, function (err) {
        setBusy(btn, false);
        var f = (err && err.fields) || {};
        if (f.default_frequency) f.maintenance = f.default_frequency;
        if (f.tries_before_email) f.tries_bd = f.tries_maintenance = f.tries_before_email;
        showFieldErrors(form, f);
        BD.toast(err && err.message ? err.message : "That did not save.", { kind: "error" });
      });
    });
  }

  // ── dropdown choices (the pick lists) ────────────────────────────────────────────────────
  // `filter` is the GET /api/bd/contacts query key that counts who uses a value. Every value can be
  // removed: DSBC Sales and Website Lead were locked for the retired DSBC goal (Hanz, 2026-12-08).
  var LISTS = [
    { key: "lead_sources", title: "Lead sources", add: "Add a lead source", filter: "lead_source" },
    { key: "industries", title: "Industries", add: "Add an industry", filter: "industry" },
  ];

  function listCard(L) {
    var words = S.draft[L.key], dirty = !sameList(words, S.settings[L.key]);
    var off = dirty ? "" : ' aria-disabled="true"';
    return '<form class="ad-form ad-list" data-key="' + L.key + '" novalidate>' +
      '<div class="ad-list-head"><h3 class="ad-sub-title" id="ad-t-' + L.key + '">' + tip("list-" + L.key, esc(L.title)) + "</h3>" +
      tip("list-count", '<span class="count" aria-label="' + words.length + ' items">' + words.length + "</span>", "tip-bare") + "</div>" +
      '<ul class="ad-chips" aria-labelledby="ad-t-' + L.key + '">' + words.map(function (x, i) {
        return '<li class="ad-chip">' + esc(x) +
          '<button type="button" class="ad-chip-x" id="ad-x-' + L.key + "-" + i + '" data-remove="' + i + '" aria-label="Remove ' + esc(x) + '"' +
          help("chip-x") + ">" + ico("x", 14) + "</button></li>";
      }).join("") + "</ul>" +
      '<div class="field"><label for="ad-add-' + L.key + '"' + help("list-word") + ">" + esc(L.add) + "</label>" +
      '<div class="ad-add-row"><input class="input ad-add-input" id="ad-add-' + L.key + '" name="word" type="text" autocomplete="off" maxlength="120"' +
      help("list-word") + " />" +
      '<button type="submit" class="btn" data-add' + help("list-add") + ">" + ico("plus", 18) + "Add to list</button></div></div>" +
      // Off until the list changes, as aria-disabled rather than disabled: it stays in the tab order
      // and takes hover and a tap, so its words can still be read. The click handler ignores it.
      '<div class="wrap-row ad-list-foot"><button type="button" class="btn btn-primary" data-save' + help("list-save") + off + ">Save " +
      esc(L.title.toLowerCase()) + "</button>" +
      '<button type="button" class="btn btn-tertiary" data-revert' + help("list-revert") + off + ">Discard changes</button></div></form>";
  }

  /** Redraws both lists. `keep`: an element id to focus, else the add box of `focusKey`. */
  function renderLists(focusKey, keep) {
    $("ad-lists").innerHTML = '<div class="ad-lists">' + LISTS.map(listCard).join("") + "</div>";
    if (keep && focusId(keep)) return;
    if (focusKey) focusId("ad-add-" + focusKey);
  }

  /** Removes one value from the draft; the next chip's x (or the add box) gets focus. */
  function dropWord(key, i) {
    S.draft[key].splice(i, 1);
    var next = i < S.draft[key].length ? "ad-x-" + key + "-" + i : null;
    renderLists(key, next);
  }

  /** How many contacts use a value; null when the count could not be had. */
  function usedBy(L, word) {
    return Api.get("/api/bd/contacts?" + L.filter + "=" + encodeURIComponent(word) + "&limit=1")
      .then(function (res) { return Number(res.total) || 0; }, function () { return null; });
  }

  function wireLists() {
    var box = $("ad-lists");
    box.addEventListener("submit", function (e) {
      var form = e.target.closest && e.target.closest(".ad-list");
      if (!form) return;
      e.preventDefault();
      var key = form.getAttribute("data-key");
      var word = String(form.elements.word.value || "").replace(/\s+/g, " ").trim();
      if (!word) return;
      var dupe = S.draft[key].some(function (x) { return x.toLowerCase() === word.toLowerCase(); });
      if (dupe) { showFieldErrors(form, { word: "That one is already in the list." }); return; }
      S.draft[key].push(word);
      renderLists(key);
    });
    box.addEventListener("click", function (e) {
      var form = e.target.closest && e.target.closest(".ad-list");
      if (!form) return;
      var key = form.getAttribute("data-key");
      var L = LISTS.filter(function (x) { return x.key === key; })[0];
      var rm = e.target.closest("[data-remove]");
      if (rm) {
        var i = Number(rm.getAttribute("data-remove")), word = S.draft[key][i];
        setBusy(rm, true);
        usedBy(L, word).then(function (n) {
          setBusy(rm, false);
          if (!n) { dropWord(key, i); return; }
          BD.dialog({
            title: "Remove " + word + "?",
            text: BD.plural(n, "contact uses", "contacts use") + " " + word + ". They keep it, but it is no longer offered as a choice. Nothing changes until you save.",
            yes: "Remove",
          }).then(function (yes) { if (yes) dropWord(key, i); });
        });
        return;
      }
      var foot = e.target.closest("[data-revert], [data-save]");
      if (foot && foot.getAttribute("aria-disabled") === "true") return;    // nothing changed yet
      if (e.target.closest("[data-revert]")) { S.draft[key] = S.settings[key].slice(); renderLists(key); return; }
      var save = e.target.closest("[data-save]");
      if (!save) return;
      if (!S.draft[key].length) { showFieldErrors(form, { word: "Keep at least one." }); return; }
      setBusy(save, true);
      var body = {};
      body[key] = S.draft[key].slice();
      Api.put("/api/bd/admin/settings", body).then(function (res) {
        S.settings = res.settings;
        S.draft[key] = (S.settings[key] || []).slice();
        renderLists(key);
        BD.toast(L.title + " saved.", { kind: "ok" });
      }, function (err) {
        setBusy(save, false);
        var f = (err && err.fields) || {};
        if (f[key]) showFieldErrors(form, { word: f[key] });
        BD.toast(err && err.message ? err.message : "That did not save.", { kind: "error" });
      });
    });
  }

  // ── the phone system and the unmatched calls ─────────────────────────────────────────────
  // How a recorded call went, by the recorder's rule (#846): the attach form's own words.
  var HOW_IT_WENT = { answered: "We talked", voicemail: "Voicemail", no_answer: "Nobody answered" };

  /** What tells a recorded call apart (#846): who recorded it and how it went. "" for another call. */
  function recordedLine(u) {
    if (!u.user) return "";
    return "Recorded by " + u.user.name + (HOW_IT_WENT[u.outcome] ? " · " + HOW_IT_WENT[u.outcome] : "");
  }

  function unmatchedRow(u) {
    var w = BD.callWords(u);
    var num = esc(w.phone);
    var rec = recordedLine(u);
    return '<li class="list-row ad-call" data-id="' + esc(u.id) + '">' +
      '<span class="ad-call-ico" aria-hidden="true">' + ico(u.direction === "in" ? "phone-incoming" : "phone", 18) + "</span>" +
      '<div class="ad-call-main"><div class="who"><span class="who-name">' + num + "</span>" +
      '<span class="who-sub">' + esc(w.way) + " · " + esc(w.length) + " · " +
      esc(w.when) + "</span>" +
      (rec ? '<span class="who-sub ad-call-rec">' + esc(rec) + "</span>" : "") +
      (u.summary ? '<span class="who-sub ad-call-sum">' + esc(u.summary) + "</span>" : "") +
      (u.transcript_preview ? '<span class="who-sub ad-call-sum ad-call-words">' + esc(u.transcript_preview) + "</span>" : "") +
      "</div>" +
      '<div class="wrap-row ad-call-acts">' +
      '<button type="button" class="btn" id="ad-attach-' + esc(u.id) + '" data-attach' + help("attach") + ">" + ico("link", 18) +
      'Attach to a contact<span class="sr-only"> (' + num + ")</span></button>" +
      '<button type="button" class="btn btn-tertiary" data-dismiss aria-label="Dismiss the call from ' + num + '"' + help("dismiss") +
      ">Dismiss</button></div></div></li>";
  }

  function statusHtml() {
    var t = S.telephony || {};
    var named = t.provider && t.provider !== "null" ? cap(t.provider) : "";
    var status = t.connected ? pill("ok", "Connected", "check-circle") : pill("neutral", "Not connected");
    var line;
    if (t.connected) {
      line = "Connected to " + (named || "the phone system") + "." +
        (t.last_event_at ? " Last call came in " + BD.fmtBizDateTime(t.last_event_at) + "." : " Nothing has come in yet.");
    } else {
      line = (t.message || "No phone system connected yet.") + (named ? " Provider: " + named + "." : "");
    }
    $("ad-phone-status").innerHTML = tip("phone-status", status, "tip-bare");
    return '<p class="ad-sub-text" id="ad-phone-line">' + esc(line) + "</p>";
  }

  /** Redraws the section; `keep` is an element id to focus afterwards. */
  function renderPhone(keep) {
    var n = S.unmatched.length;
    var count = '<span class="count' + (n ? " count-warn" : "") + '" aria-label="' + n + ' open calls">' + n + "</span>";
    if (!full()) $("ad-phone-status").innerHTML = count;
    $("ad-phone").innerHTML = (full() ? statusHtml() + '<hr class="divider ad-divider" />' +
      '<div class="ad-list-head"><h3 class="ad-sub-title">' + tip("unknown", "Calls from unknown numbers") + "</h3>" + count + "</div>" : "") +
      '<p class="ad-sub-text">A call or text from a number we do not know lands here. Attach it to the right contact so it counts, or dismiss it.</p>' +
      (n
        ? '<ul class="list ad-calls" id="ad-unmatched">' + S.unmatched.map(unmatchedRow).join("") + "</ul>"
        : '<div class="empty"><div class="empty-ico">' + ico("check", 22) + '</div><p class="empty-title">No unknown calls.</p></div>');
    if (keep) focusId(keep);
  }

  /** After a call leaves the list: focus the next call's Attach button, or the section heading. */
  function dropCall(id) {
    var idx = -1;
    S.unmatched.forEach(function (u, i) { if (u.id === id) idx = i; });
    S.unmatched = S.unmatched.filter(function (u) { return u.id !== id; });
    var next = S.unmatched[Math.min(Math.max(idx, 0), S.unmatched.length - 1)];
    renderPhone(next ? "ad-attach-" + next.id : "ad-h-phone");
  }

  function callOf(btn) {
    var id = Number(btn.closest(".list-row").getAttribute("data-id"));
    return S.unmatched.filter(function (x) { return x.id === id; })[0] || null;
  }

  function dismissCall(b) {
    var u = callOf(b);
    if (!u) return;
    BD.dismissCall(u, b).then(function (done) {
      if (!done) return;
      dropCall(u.id);
      BD.toast("Call dismissed.", { kind: "ok" });
    }, function (err) {
      BD.toast(errText(err), { kind: "error" });
    });
  }

  // ── attach a call to a contact ───────────────────────────────────────────────────────────
  var att = { call: null, picked: null, results: [], seq: 0 };

  function attEl(name) {
    return $({ q: "ad-attach-q", results: "ad-attach-results", status: "ad-attach-status", outcome: "ad-attach-outcome",
      save: "ad-attach-save", saveLabel: "ad-attach-save-label", saveHint: "ad-attach-save-hint", yes: "ad-attach-yes" }[name]);
  }

  function openAttach(b) {
    var u = callOf(b);
    if (!u) return;
    att.call = u; att.picked = null; att.results = []; att.seq += 1;
    var box = $("ad-attach");
    showFieldErrors(box, {});
    var w = BD.callWords(u);
    var rec = recordedLine(u);
    $("ad-attach-call").textContent = w.phone + " · " + w.way + " on " + w.when + " · " + w.length +
      (rec ? ". " + rec : "") + (u.summary ? ". " + u.summary : "") +
      (u.transcript_preview ? ". " + u.transcript_preview : "");
    attEl("q").value = "";
    // The same rule the server uses when nobody says: a recorded call's own outcome (#846), else a
    // minute or more is a talk.
    attEl("outcome").value = HOW_IT_WENT[u.outcome] ? u.outcome : (Number(u.duration_s) || 0) >= 60 ? "answered" : "no_answer";
    attEl("save").checked = false;
    attEl("saveLabel").textContent = "Save " + w.phone + " on the contact";
    attEl("saveHint").textContent = "";
    setBusy(attEl("yes"), false);
    renderResults("Type a name, company or phone number to find the contact.");
    BD.sheet.open(box, { initialFocus: "#ad-attach-q" });
  }

  function resultRow(c) {
    var bits = [c.company && c.company.name, c.title, BD.fmtPhone(c.phone)].filter(Boolean).join(" · ");
    return '<label class="check ad-result"><input type="radio" name="contact_id" value="' + esc(c.id) + '"' +
      (att.picked && att.picked.id === c.id ? " checked" : "") + ' /> <span class="who"><span class="who-name">' + esc(c.name) + "</span>" +
      (bits ? '<span class="who-sub">' + esc(bits) + "</span>" : "") + "</span></label>";
  }

  function renderResults(note) {
    attEl("results").innerHTML = note
      ? '<p class="field-hint">' + esc(note) + "</p>"
      : att.results.map(resultRow).join("");
    attEl("status").textContent = note || (BD.plural(att.results.length, "contact") + " found.");
  }

  /** The pick only holds while the results still show it; otherwise nobody is picked. */
  function keepPick() {
    var c = att.picked;
    if (c && !att.results.some(function (r) { return r.id === c.id; })) pickContact(null);
  }

  var searchContacts = BD.debounce(function () {
    var q = attEl("q").value.trim();
    var seq = ++att.seq;
    if (q.length < 2) { att.results = []; keepPick(); renderResults("Type a name, company or phone number to find the contact."); return; }
    Api.get("/api/bd/contacts?q=" + encodeURIComponent(q) + "&limit=8").then(function (res) {
      if (seq !== att.seq) return;                   // a newer search is on its way
      att.results = res.items || [];
      keepPick();
      renderResults(att.results.length ? "" : "No contact matches “" + q + "”.");
    }, function (e) {
      if (seq !== att.seq) return;
      att.results = [];
      keepPick();
      renderResults(errText(e));
    });
  }, 250);

  /** Picks a contact (or nobody). The number is saved by default only for a contact without one;
   *  replacing an existing number is always the person's own tick. */
  function pickContact(c) {
    att.picked = c || null;
    attEl("save").checked = !!(c && !c.phone);
    updateSaveHint();
  }

  function updateSaveHint() {
    var c = att.picked;
    attEl("saveHint").textContent = !c || !c.phone ? ""
      : attEl("save").checked ? "This replaces " + c.name + "'s number, " + BD.fmtPhone(c.phone) + "."
      : c.name + " already has " + BD.fmtPhone(c.phone) + ". Tick this to replace it.";
  }

  function wireAttach() {
    var box = $("ad-attach");
    Array.prototype.forEach.call(box.querySelectorAll(".btn-icon[data-close]"), function (b) { b.innerHTML = ico("x", 20); });
    box.addEventListener("click", function (e) {
      if (e.target.closest && e.target.closest("[data-close]")) BD.sheet.close(box, "close");
    });
    attEl("q").addEventListener("input", function () { showFieldErrors(box, {}); searchContacts(); });
    attEl("q").addEventListener("keydown", function (e) { if (e.key === "Enter") e.preventDefault(); });
    attEl("save").addEventListener("change", updateSaveHint);
    attEl("results").addEventListener("change", function (e) {
      var r = e.target.closest && e.target.closest('input[name="contact_id"]');
      if (!r) return;
      pickContact(att.results.filter(function (c) { return String(c.id) === r.value; })[0] || null);
      showFieldErrors(box, {});
    });
    box.addEventListener("submit", function (e) {
      e.preventDefault();
      var u = att.call;
      if (!u) return;
      if (!att.picked) {
        showFieldErrors(box, { q: "Pick the contact this call was with." });
        var first = attEl("results").querySelector('input[name="contact_id"]');
        (first || attEl("q")).focus();
        return;
      }
      var c = att.picked, yes = attEl("yes");
      setBusy(yes, true);
      Api.post(Api.path("admin", "unmatched-calls", u.id, "attach"),
        { contact_id: c.id, save_number: attEl("save").checked, outcome: attEl("outcome").value }).then(function (res) {
        setBusy(yes, false);
        BD.sheet.close(box, "done");
        dropCall(u.id);
        var i = res.interaction || {};
        var href = BD.pageHref("/bd/contact.html?id=", c.id);
        BD.toast("Call attached to " + c.name + (i.counts_as_touch ? ". It counts as a live talk." : ". It does not count as a live talk."), {
          kind: "ok", ms: 8000,
          action: href ? { label: "Open contact", onClick: function () { window.location.href = href; } } : null,
        });
      }, function (err) {
        setBusy(yes, false);
        BD.toast(errText(err), { kind: "error" });
      });
    });
  }

  function wirePhone() {
    $("ad-phone").addEventListener("click", function (e) {
      var a = e.target.closest && e.target.closest("[data-attach]");
      if (a) { openAttach(a); return; }
      var d = e.target.closest && e.target.closest("[data-dismiss]");
      if (d) dismissCall(d);
    });
    wireAttach();
  }

  function loadPhone() {
    var calls = Api.get("/api/bd/admin/unmatched-calls");
    var status = full() ? Api.get("/api/bd/admin/telephony") : Promise.resolve({ telephony: null });
    return Promise.all([status, calls]).then(function (r) {
      S.telephony = r[0].telephony;
      S.unmatched = r[1].items || [];
      renderPhone();
    }).catch(function (e) { sectionError($("ad-phone"), e, loadPhone); });
  }

  // ── Call recorders (#846) ────────────────────────────────────────────────────────────────
  // A recorder key lets the Call recorder on one person's computer send that person's calls here.
  // Every BD admin sees the keys; only the super admin (can.manage_admins, the super admin's alone)
  // makes one or turns one off. A new key is shown ONCE, in S.madeKey, until the page is left: the
  // server keeps only its hash.
  // How each key's recorder is doing (#852): the server decides RecorderKey.status; this only words
  // it. `text` gets the key, for the last-seen time.
  var REC_STATUS = {
    connected: { kind: "ok", text: function () { return "Working"; } },
    not_running: { kind: "warn", text: function (k) {
      return "Installed but not running (last seen " + BD.fmtBizDateTime(k.last_seen_at) + ")"; } },
    never_connected: { kind: "neutral", text: function () { return "Not set up yet"; } },
    turned_off: { kind: "neutral", text: function () { return "Turned off"; } },
  };

  function keyStatus(k) {
    var s = REC_STATUS[k.status];
    return s ? tip("rec-status", pill(s.kind, s.text(k)), "tip-bare") : "";
  }

  function keyRow(k) {
    var off = mayManageAdmins() && k.active
      ? '<button type="button" class="btn btn-tertiary" data-key-off aria-label="' + esc("Turn off the key for " + k.label) + '"' +
        help("key-off") + ">Turn off key</button>" : "";
    return '<li class="list-row ad-rec" data-id="' + esc(k.id) + '">' +
      '<div class="who"><span class="who-name">' + esc(k.label) + " " + keyStatus(k) + "</span>" +
      '<span class="who-sub">' + esc(k.user.name) + " · " + esc(k.hint) + "…" +
      (k.computer_name ? " · Computer: " + esc(k.computer_name) : "") + "</span></div>" + off + "</li>";
  }

  function madeKeyHtml() {
    var m = S.madeKey;
    if (!m) return "";
    return '<div class="panel-ok ad-rec-made" role="status">' + ico("check-circle", 18) +
      '<div class="ad-rec-made-text"><p>The key for ' + esc(m.recorder_key.label) + ". Copy it into the recorder now: it is shown only once.</p>" +
      '<code class="ad-rec-key" id="ad-rec-key">' + esc(m.key) + "</code></div>" +
      '<button type="button" class="btn" data-key-copy' + help("key-copy") + ">" + ico("copy", 18) + "Copy key</button></div>";
  }

  function renderRecorders(keep) {
    var people = S.users.filter(function (u) { return u.active; });
    var form = mayManageAdmins()
      ? '<form class="ad-form ad-add-key" id="ad-add-key" novalidate><h3 class="ad-sub-title">' + tip("add-key", "Make a recorder key") + "</h3>" +
        '<div class="ad-grid ad-grid-3">' +
        '<div class="field"><label for="ad-key-user"' + help("key-user") + '>Person</label><select class="select" id="ad-key-user" name="user_id"' +
        help("key-user") + ">" +
        people.map(function (u) { return '<option value="' + esc(u.id) + '">' + esc(u.name) + "</option>"; }).join("") + "</select></div>" +
        '<div class="field"><label for="ad-key-label"' + help("key-label") + '>Computer name</label><input class="input" id="ad-key-label" name="label" type="text" autocomplete="off" maxlength="120" placeholder="Avery\'s office PC"' +
        help("key-label") + " /></div>" +
        "</div>" +
        '<div class="wrap-row"><button type="submit" class="btn btn-primary"' + help("key-make") + ">" + ico("lock", 18) + "Make key</button></div></form>"
      : '<p class="ad-sub-text">Only the super admin makes or turns off a recorder key.</p>';
    $("ad-recorders").innerHTML =
      '<p class="ad-sub-text">The call recorder on a person\'s computer records calls started from a Call button, keeps only the words, ' +
      "and adds them to the contact. Each computer needs its own key.</p>" +
      madeKeyHtml() +
      (S.keys.length ? '<ul class="list ad-calls ad-recs">' + S.keys.map(keyRow).join("") + "</ul>"
        : '<div class="empty"><p class="empty-title">No recorder keys yet.</p></div>') + form;
    if (keep) focusId(keep);
  }

  function loadRecorders() {
    return Api.get("/api/bd/admin/recorder-keys").then(function (res) { S.keys = res.items || []; renderRecorders(); })
      .catch(function (e) { sectionError($("ad-recorders"), e, loadRecorders); });
  }

  function turnOffKey(btn) {
    var id = Number(btn.closest(".ad-rec").getAttribute("data-id"));
    var k = S.keys.filter(function (x) { return x.id === id; })[0];
    if (!k) return;
    BD.dialog({
      title: "Turn off the key for " + k.label + "?",
      text: "The recorder on that computer stops sending calls at once. A turned-off key can't be turned back on: make a new one.",
      yes: "Turn off the key",
      danger: true,
    }).then(function (yes) {
      if (!yes) return;
      setBusy(btn, true);
      Api.post(Api.path("admin", "recorder-keys", id, "turn-off"), {}).then(function (res) {
        S.keys = S.keys.map(function (x) { return x.id === id ? res.recorder_key : x; });
        renderRecorders("ad-h-recorders");
        BD.toast("The key for " + k.label + " is turned off.", { kind: "ok" });
      }, function (err) {
        setBusy(btn, false);
        BD.toast(errText(err), { kind: "error" });
      });
    });
  }

  function wireRecorders() {
    var box = $("ad-recorders");
    box.addEventListener("click", function (e) {
      var off = e.target.closest && e.target.closest("[data-key-off]");
      if (off) { turnOffKey(off); return; }
      var copy = e.target.closest && e.target.closest("[data-key-copy]");
      if (copy && S.madeKey) {
        var done = function () { BD.toast("Key copied.", { kind: "ok" }); };
        if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(S.madeKey.key).then(done, function () {});
      }
    });
    box.addEventListener("submit", function (e) {
      var form = e.target.closest && e.target.closest("#ad-add-key");
      if (!form) return;
      e.preventDefault();
      var btn = form.querySelector('button[type="submit"]');
      var body = { user_id: Number(form.elements.user_id.value), label: form.elements.label.value.trim() };
      var fields = {};
      if (!body.label) fields.label = "Name the computer, e.g. Avery's office PC.";
      showFieldErrors(form, fields);
      if (Object.keys(fields).length) { form.elements.label.focus(); return; }
      setBusy(btn, true);
      Api.post("/api/bd/admin/recorder-keys", body).then(function (res) {
        S.madeKey = res;
        S.keys.push(res.recorder_key);
        renderRecorders("ad-rec-key");
      }, function (err) {
        setBusy(btn, false);
        showFieldErrors(form, err && err.fields);
        BD.toast(errText(err), { kind: "error" });
      });
    });
  }

  // ── imports: the workbook import and past imports ────────────────────────────────────────
  function problemsList(errs) {
    return errs.map(function (x) {
      return "<li>" + esc(x.sheet) + ", row " + esc(x.row) + ": " + esc(x.message) + "</li>";
    }).join("");
  }
  function importProblems(i, none) {
    var errs = i.errors || [];
    return errs.length
      ? '<details class="ad-problems"><summary>' + esc(BD.plural(errs.length, "problem")) + "</summary>" +
        '<ul class="ad-errors">' + problemsList(errs) + "</ul></details>"
      : '<span class="muted">' + esc(none || "None") + "</span>";
  }
  function importChip(i) { return i.dry_run ? " " + tip("test-run", pill("info", "Test run only"), "tip-bare") : ""; }
  function importWhen(i) { return BD.fmtBizDateTime(i.started_at) + (i.by ? " · " + BD.nameOf(i.by) : ""); }

  function importRow(i) {
    return '<tr><td><div class="who"><span class="who-name">' + esc(i.file_name) + importChip(i) + "</span>" +
      '<span class="who-sub">' + esc(importWhen(i)) + "</span></div></td>" +
      '<td class="num">' + esc(i.rows_read) + '</td><td class="num">' + esc(i.created) + '</td><td class="num">' + esc(i.updated) +
      '</td><td class="num">' + esc(i.skipped) + '</td><td class="num">' + esc(i.possible_duplicates) + "</td><td>" + importProblems(i) + "</td></tr>";
  }

  /** The phone layout: one stacked row per run, every number in words (no hidden columns). */
  function importCard(i) {
    var counts = [BD.plural(i.rows_read, "row") + " read", i.created + " added", i.updated + " updated", i.skipped + " skipped",
      BD.plural(i.possible_duplicates, "possible duplicate", "possible duplicates")].join(" · ");
    return '<li class="list-row ad-import"><span class="ad-call-ico" aria-hidden="true">' + ico("upload", 18) + "</span>" +
      '<div class="who"><span class="who-name">' + esc(i.file_name) + importChip(i) + "</span>" +
      '<span class="who-sub">' + esc(importWhen(i)) + "</span>" +
      '<span class="who-sub">' + esc(counts) + "</span>" +
      '<span class="who-sub">' + importProblems(i, "No problems") + "</span></div></li>";
  }

  function renderImports() {
    var box = $("ad-imports");
    if (!S.imports.length) {
      box.innerHTML = '<div class="empty"><div class="empty-ico">' + ico("upload", 22) +
        '</div><div class="empty-title">No imports yet</div><p class="empty-text">Each spreadsheet import shows up here.</p></div>';
      return;
    }
    box.innerHTML = '<div class="table-wrap ad-table-wrap ad-imports-table"><table class="table"><caption class="sr-only">Import history, newest first</caption><thead><tr>' +
      '<th scope="col">' + tip("col-file", "File") + '</th><th scope="col" class="num">' + tip("col-rows", "Rows read") +
      '</th><th scope="col" class="num">' + tip("col-created", "Added") + '</th><th scope="col" class="num">' + tip("col-updated", "Updated") +
      '</th><th scope="col" class="num">' + tip("col-skipped", "Skipped") + '</th><th scope="col" class="num">' +
      tip("col-dupes", "Possible duplicates") + '</th><th scope="col">' + tip("col-problems", "Problems") + "</th></tr></thead><tbody>" +
      S.imports.map(importRow).join("") + "</tbody></table></div>" +
      '<ul class="list ad-imports ad-imports-cards" aria-label="Import history, newest first">' + S.imports.map(importCard).join("") + "</ul>";
  }

  function loadImports() {
    return Api.get("/api/bd/admin/imports").then(function (res) { S.imports = res.items || []; renderImports(); })
      .catch(function (e) { sectionError($("ad-imports"), e, loadImports); });
  }

  function wireImports() {
    var btn = $("ad-import"), input = $("ad-import-file");
    btn.insertAdjacentHTML("afterbegin", ico("upload", 18));
    btn.addEventListener("click", function () { input.click(); });
    input.addEventListener("change", function () {
      var file = input.files && input.files[0];
      input.value = "";
      // The test run is a past import too, so the list is read again after each run.
      if (file) BD.importWorkbook(file, { returnFocus: function () { return $("ad-import"); }, onRun: loadImports });
    });
  }

  // ── Duplicate companies: likely duplicate BD accounts (#811) ───────────────────────────────
  // Moved here from Contacts' Possible duplicates filter (Hanz, 2026-12-02: "Move it to BD Admin"),
  // for can.merge_companies (the assistant, the BD admin, the super admin: Q21, Q36). The code is
  // Contacts' #811 view as it was; only the list of accounts under it stayed behind, so each name in a
  // note opens that account on Contacts instead. Contacts never asks for the pairs; a merge shows there
  // on its next load, because the server hides a merged-away account from the account list.
  //
  // Each note: both names, their people, the shared phone or email domain the server found (a hint
  // only), Merge and Not the same. Merge asks which name stays, in a dialog (a bottom sheet on a
  // phone); the account whose name stays is the one that stays, so the line reads "Move 1 person
  // from X into Y?". Every merge can be undone with no time limit: the toast offers Undo, and
  // "Recently merged" (the server's latest 10 that Undo may still take) keeps one per merge; a refused
  // Undo leaves focus on that one. Not the same is for good, so it asks first and its toast has no
  // Undo. The section's count is the pairs.
  var DUPES_PAGE = 500;          // the duplicates route's page size
  var UNDO_MS = 10000;           // the merge toast's Undo; Recently merged keeps one with no time limit

  function mayMerge() { return S.can.merge_companies === true; }
  function peopleWord(n) { return BD.plural(n, "person", "people"); }
  function quoted(s) { return "\u201c" + s + "\u201d"; }
  function joinAnd(xs) { return xs.length > 1 ? xs.slice(0, -1).join(", ") + " and " + xs[xs.length - 1] : xs.join(""); }
  function pairsOf() { return S.dupes ? S.dupes.items : []; }

  /** What the two accounts share, as words: a hint only (a shared phone or a work email domain). */
  function hintWords(h) {
    var phones = ((h && h.phones) || []).map(function (p) { return BD.fmtPhone(p) || p; });
    var domains = (h && h.email_domains) || [];
    var ph = phones.length ? "have the " + (phones.length === 1 ? "phone " : "phones ") + joinAnd(phones) : "";
    var dm = domains.length ? "use the email " + (domains.length === 1 ? "domain " : "domains ") + joinAnd(domains) : "";
    if (!ph && !dm) return "No shared phone or email domain.";
    return "Both " + (ph && dm ? ph + " and " + dm : ph || dm) + ".";
  }

  /** The side Merge offers to keep: the one with more people (fewer move), the first on a tie. */
  function keepSide(d) { return (Number(d.b.people_count) || 0) > (Number(d.a.people_count) || 0) ? d.b : d.a; }

  /** A pair's key: its two account ids, lower first, as the server orders a pair's a and b. */
  function pairKeyOf(x, y) {
    var a = Number(x), b = Number(y);
    return Math.min(a, b) + "-" + Math.max(a, b);
  }
  function pairKey(d) { return pairKeyOf(d.a.id, d.b.id); }
  function pairByKey(k) { return pairsOf().filter(function (d) { return pairKey(d) === k; })[0] || null; }

  /** One account's name in a note: a link that opens it on Contacts, where its people are. */
  function acctLink(s) {
    var href = BD.pageHref("/bd/contacts.html?company=", s.id);
    var words = esc(quoted(s.name));
    return href ? '<a href="' + esc(href) + '">' + words + "</a>" : words;
  }

  function pairHtml(d) {
    var keep = keepSide(d);
    var k = pairKey(d);
    return '<li class="panel-warn ad-pair" data-pair="' + esc(k) + '"><span class="ad-pair-ico">' + ico("copy", 18) + "</span>" +
      '<div class="ad-pair-main"><p class="ad-pair-text"><strong>' + tip("same", "Same company?") + "</strong> " +
      acctLink(d.a) + " (" + esc(peopleWord(Number(d.a.people_count) || 0)) + ") and " +
      acctLink(d.b) + " (" + esc(peopleWord(Number(d.b.people_count) || 0)) + "). " + esc(hintWords(d.hints)) + "</p>" +
      '<div class="wrap-row ad-pair-acts">' +
      '<button type="button" class="btn btn-sm btn-primary" id="ad-merge-' + esc(k) + '" data-act="merge"' + help("merge") + ">Merge into " +
      esc(keep.name) + "</button>" +
      '<button type="button" class="btn btn-sm" id="ad-keep-' + esc(k) + '" data-act="keep"' + help("keep") + ">Not the same" +
      '<span class="sr-only">: ' + esc(d.a.name) + " and " + esc(d.b.name) + "</span></button>" +
      "</div></div></li>";
  }

  /** One merge in Recently merged: what went where, who did it and when, and its Undo. */
  function mergedHtml(m) {
    var was = m.name_before && m.name_before !== m.into.name ? m.name_before : m.into.name;
    var what = m.account.name + " into " + was;
    return '<li class="ad-merged-row"><span class="ad-merged-main"><span class="ad-merged-what">' + esc(what) +
      (was !== m.into.name ? ", now named " + esc(m.into.name) : "") + "</span>" +
      '<span class="ad-merged-sub">' + esc(peopleWord(Number(m.people) || 0)) + " moved \u00b7 " + esc(BD.fmtDay(m.at, S.today)) +
      (m.by && m.by.name ? " by " + esc(BD.nameOf(m.by)) : "") + "</span></span>" +
      '<button type="button" class="btn-link ad-unmerge" id="ad-unmerge-' + esc(m.id) + '" data-act="unmerge" data-id="' +
      esc(m.id) + '"' + help("unmerge") + '>Undo merge<span class="sr-only">: ' + esc(what) + "</span></button></li>";
  }

  function renderDupes() {
    var pairs = pairsOf(), merges = S.dupes ? S.dupes.merges : [];
    var n = pairs.length;
    $("ad-dupes-count").innerHTML = '<span class="count' + (n ? " count-warn" : "") + '" aria-label="' +
      esc(BD.plural(n, "pair")) + '">' + esc(BD.fmtCount(n)) + "</span>";
    $("ad-dupes").innerHTML =
      '<p class="ad-sub-text">Companies whose names match when endings like LLC and punctuation are ignored. ' +
      "Merging moves everyone into one company; each person keeps their owner, history and tasks.</p>" +
      (n
        ? '<ul class="ad-pairs">' + pairs.map(pairHtml).join("") + "</ul>"
        : '<p class="ad-pairs-none">' + ico("check-circle", 18) + "<span>No duplicate companies found.</span></p>") +
      (merges.length
        ? '<h3 class="eyebrow ad-merged-h" id="ad-merged-h">' + tip("merged", "Recently merged") + '</h3><ul class="ad-merged" aria-labelledby="ad-merged-h">' +
          merges.map(mergedHtml).join("") + "</ul>"
        : "");
  }

  /** The likely pairs (every page) and the recent merges (the first answer's). A failure shows in the
   *  section with Try again. */
  function loadDupes() {
    var items = [], merges = null;
    function next() {
      return Api.get("/api/bd/contacts/accounts/duplicates?limit=" + DUPES_PAGE + "&offset=" + items.length).then(function (r) {
        var got = r.items || [];
        items = items.concat(got);
        if (merges === null) merges = r.merges || [];
        return got.length && items.length < (Number(r.total) || 0) ? next() : null;
      });
    }
    return next().then(function () {
      S.dupes = { items: items, merges: merges || [] };
      renderDupes();
    }, function (e) {
      S.dupes = null;
      $("ad-dupes-count").innerHTML = "";
      sectionError($("ad-dupes"), e, loadDupes);
    });
  }

  /** Focus after the section redrew: the first of `ids` still there, else the section's heading. */
  function focusAfterDupes(ids) {
    for (var i = 0; i < ids.length; i += 1) {
      if (ids[i] && focusId(ids[i])) return;
    }
    focusId("ad-h-dupes");
  }

  /** The words above Merge, for keeping `into` and moving `from`'s people. */
  function mergeLine(from, into) {
    var n = Number(from.people_count) || 0;
    return n
      ? "Move " + peopleWord(n) + " from " + from.name + " into " + into.name + "?"
      : "Merge " + from.name + " into " + into.name + "? Nobody there needs to move.";
  }

  /** Asks which name stays (a dialog; a bottom sheet on a phone). Resolves {into, from} or null. */
  function askMerge(d) {
    return new Promise(function (resolve) {
      var sides = [d.a, d.b];
      var first = keepSide(d);
      var el = document.createElement("div");
      el.className = "dialog ad-merge-dlg";
      el.setAttribute("role", "alertdialog");       // as BD.dialog's every confirm
      el.setAttribute("aria-labelledby", "ad-merge-title");
      el.setAttribute("aria-describedby", "ad-merge-line");
      el.innerHTML = '<h2 class="dialog-title" id="ad-merge-title">Merge into one company?</h2>' +
        '<fieldset class="ad-merge-pick"' + help("merge-name") + '><legend class="ad-merge-legend">' + tip("merge-name", "Which name stays?") + "</legend>" +
        sides.map(function (s) {
          var sub = peopleWord(Number(s.people_count) || 0) + (s.city ? " \u00b7 " + s.city : "");
          return '<label class="ad-merge-opt"><input type="radio" name="ad-merge-name" value="' + esc(s.id) + '"' +
            (s === first ? " checked" : "") + ' /><span class="ad-merge-opt-text"><span class="ad-merge-opt-name">' +
            esc(s.name) + '</span><span class="ad-merge-opt-sub">' + esc(sub) + "</span></span></label>";
        }).join("") + "</fieldset>" +
        '<p class="dialog-text ad-merge-line" id="ad-merge-line" aria-live="polite"></p>' +
        '<p class="ad-merge-small">Each person keeps their owner, history and tasks. You can undo this.</p>' +
        '<div class="dialog-actions"><button type="button" class="btn" data-act="no"' + help("merge-no") + ">Cancel</button>" +
        '<button type="button" class="btn btn-primary" data-act="yes"' + help("merge-yes") + ">Merge</button></div>";
      var answer = null;
      var picked = function () {
        var on = el.querySelector('input[name="ad-merge-name"]:checked');
        var into = on && String(on.value) === String(d.b.id) ? d.b : d.a;
        return { into: into, from: into === d.a ? d.b : d.a };
      };
      var line = function () {
        var p = picked();
        el.querySelector("#ad-merge-line").textContent = mergeLine(p.from, p.into);
      };
      line();
      el.addEventListener("change", line);
      el.addEventListener("click", function (e) {
        var b = e.target.closest && e.target.closest("[data-act]");
        if (!b) return;
        answer = b.getAttribute("data-act") === "yes" ? picked() : null;
        BD.sheet.close(el, answer ? "yes" : "no");
      });
      BD.sheet.open(el, {
        initialFocus: 'input[name="ad-merge-name"]:checked',
        onClose: function () {
          setTimeout(function () { if (el.parentNode) el.parentNode.removeChild(el); }, 220);
          resolve(answer);
        },
      });
    });
  }

  function merge(btn) {
    var li = btn.closest(".ad-pair");
    var d = li && pairByKey(li.getAttribute("data-pair"));
    if (!d) return;
    askMerge(d).then(function (p) {
      if (!p) return;
      setBusy(btn, true);
      // The account whose name stays is the one that stays: both choices are sent, as the route asks.
      Api.post(Api.path("contacts", "accounts", p.from.id, "merge"), { into: p.into.id, name_from: p.into.id }).then(function (r) {
        var m = r.merge || {};
        var into = m.into || p.into;
        var words = "Merged. " + into.name + " now has " + peopleWord(Number(m.people_count) || 0) + ".";
        var offer = function () {
          // Its handle is kept by the merge's id, so an Undo from Recently merged closes the toast's Undo too.
          S.mergeToasts[m.id] = BD.toast(words, { kind: "ok", ms: UNDO_MS,
            action: { label: "Undo", onClick: function () { undoMerge(m.id); } },
            onGone: function () { delete S.mergeToasts[m.id]; } });
          focusAfterDupes(["ad-unmerge-" + m.id]);
          BD.announce(words + " Undo is available.");
        };
        // The merge is made: its Undo is offered even when the section then fails to reload.
        return loadDupes().then(offer, offer);
      }, function (e) {
        setBusy(btn, false);
        BD.toast(errText(e), { kind: "error" });
      });
    });
  }

  /** Undo one merge, from its toast or from Recently merged. Its Recently merged button is busy while
   *  the request runs. Focus moves to the pair put back; when Undo is refused (409: something changed
   *  since) or the section cannot reload, to this merge's Undo in Recently merged, else the section's
   *  heading, so it never drops to the page (the toast that held the focused button is gone). */
  function undoMerge(id) {
    if (S.merging[id]) return;
    S.merging[id] = true;
    var mine = "ad-unmerge-" + id;
    var btn = $(mine);
    if (btn) setBusy(btn, true);
    var free = function () {
      delete S.merging[id];
      var b = $(mine);
      if (b) setBusy(b, false);
    };
    if (typeof S.mergeToasts[id] === "function") S.mergeToasts[id]();
    Api.post(Api.path("contacts", "accounts", "merges", id, "undo"), {}).then(function (r) {
      var u = r.undone || {};
      var words = u.account && u.into ? "Put back: " + u.account.name + " and " + u.into.name + " are two companies again." : "Merge undone.";
      return loadDupes().then(function () {
        free();
        focusAfterDupes([u.account && u.into && "ad-merge-" + pairKeyOf(u.account.id, u.into.id), mine]);
        BD.toast(words, { kind: "ok" });
      });
    }, function (e) {
      free();
      focusAfterDupes([mine]);
      BD.toast(errText(e), { kind: "error" });
    });
  }

  function keepSeparate(btn) {
    var li = btn.closest(".ad-pair");
    var d = li && pairByKey(li.getAttribute("data-pair"));
    if (!d) return;
    // Kept for good: nothing on the page takes it back, so it asks first.
    BD.dialog({ title: "Not the same company?", yes: "Not the same",
      text: d.a.name + " and " + d.b.name + " won't be suggested as one company again." }).then(function (yes) {
      if (!yes) return;
      setBusy(btn, true);
      Api.post(Api.path("contacts", "accounts", "duplicates", "keep"), { accounts: [d.a.id, d.b.id] }).then(function () {
        var pairs = pairsOf();
        var at = pairs.indexOf(d);
        S.dupes.items = pairs.filter(function (x) { return x !== d; });
        renderDupes();
        var nextPair = S.dupes.items[at] || S.dupes.items[at - 1];
        focusAfterDupes([nextPair && "ad-merge-" + pairKey(nextPair)]);
        BD.toast("Marked as different companies: " + d.a.name + " and " + d.b.name + ".", { kind: "ok" });
      }, function (e) {
        setBusy(btn, false);
        BD.toast(errText(e), { kind: "error" });
      });
    });
  }

  function wireDupes() {
    $("ad-dupes").addEventListener("click", function (e) {
      var b = e.target.closest && e.target.closest("button[data-act]");
      if (!b || b.disabled) return;
      var act = b.getAttribute("data-act");
      if (act === "merge") merge(b);
      else if (act === "keep") keepSeparate(b);
      else if (act === "unmerge") undoMerge(b.getAttribute("data-id"));
    });
  }

  // ── settings (Friday, goals, pick lists) ─────────────────────────────────────────────────
  function loadSettings() {
    return Api.get("/api/bd/settings").then(function (res) {
      S.settings = res.settings;
      S.draft.lead_sources = (S.settings.lead_sources || []).slice();
      S.draft.industries = (S.settings.industries || []).slice();
      renderFriday();
      renderRules();
      renderLists();
    }).catch(function (e) {
      sectionError($("ad-friday"), e, loadSettings);
      sectionError($("ad-rules"), e, loadSettings);
      sectionError($("ad-lists"), e, loadSettings);
    });
  }

  // ── the section nav ──────────────────────────────────────────────────────────────────────
  /** The nav lists the sections this person sees; the one in view is marked (aria-current). */
  function wireNav() {
    var nav = $("ad-nav");
    var links = Array.prototype.slice.call(nav.querySelectorAll("a[data-sec]"));
    links.forEach(function (a) {
      var sec = $(a.getAttribute("data-sec"));
      if (!sec || sec.hidden) a.parentNode.removeChild(a);
    });
    links = Array.prototype.slice.call(nav.querySelectorAll("a[data-sec]"));
    // One section needs no nav.
    $("ad-navbar").hidden = links.length < 2;
    function mark(id) {
      links.forEach(function (a) {
        if (a.getAttribute("data-sec") === id) a.setAttribute("aria-current", "true");
        else a.removeAttribute("aria-current");
      });
    }
    mark(links.length ? links[0].getAttribute("data-sec") : "");
    nav.addEventListener("click", function (e) {
      var a = e.target.closest && e.target.closest("a[data-sec]");
      if (!a) return;
      var sec = $(a.getAttribute("data-sec"));
      if (!sec) return;
      e.preventDefault();
      mark(a.getAttribute("data-sec"));
      var reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      sec.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
      try { history.replaceState(null, "", "#" + sec.id); } catch (err) { /* the address just stays */ }
    });
    if (!window.IntersectionObserver) return;
    var seen = {};
    var io = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) { seen[en.target.id] = en.isIntersecting; });
      var first = links.filter(function (a) { return seen[a.getAttribute("data-sec")]; })[0];
      if (first) mark(first.getAttribute("data-sec"));
    }, { rootMargin: "-80px 0px -55% 0px" });
    links.forEach(function (a) { io.observe($(a.getAttribute("data-sec"))); });
  }

  // ── start ────────────────────────────────────────────────────────────────────────────────
  /** The page in place of the sections: a sentence and no data (a failed /api/bd/me, or a BD role
   *  with no part of Admin). */
  function renderNote(words) {
    var note = $("ad-note");
    if (!note) return;
    note.hidden = false;
    BD.note(note, words, "ad-note");
  }

  function show(id, on) {
    var sec = $(id);
    if (sec) sec.hidden = !on;
  }

  var auth = window.TWAuth;
  if (!auth || !auth.ready || typeof auth.bdMe !== "function" || typeof auth.bdFailure !== "function") return;
  auth.ready.then(function () { return auth.bdMe(); }).then(function (res) {
    var ok = res && res.status >= 200 && res.status < 300 && res.body && res.body.ok;
    if (!ok) { renderNote(auth.bdFailure(res && res.status, res && res.body).message); return null; }
    var me = res.body;
    S.can = me.can || {};
    S.me = me.user || null;
    S.today = me.today || BD.bizToday();
    // BD's page gate is admin_area (#810: import no longer opens it; the salesperson imports on Contacts).
    var calls = S.can.admin_area === true, imports = S.can["import"] === true;
    if (!full() && !calls) { renderNote("Admin isn't part of your BD role."); return null; }
    ["ad-s-users", "ad-s-friday", "ad-s-rules", "ad-s-lists", "ad-s-recorders"].forEach(function (id) { show(id, full()); });
    show("ad-s-phone", calls);
    show("ad-s-imports", imports);
    show("ad-s-dupes", mayMerge());
    // A link from Contacts (#ad-s-phone: "Attach to a contact"; #ad-s-imports: "Past imports") lands on
    // its section, now that it shows: the browser looked for it while every section was still hidden.
    var at = window.location && window.location.hash ? $(window.location.hash.slice(1)) : null;
    if (at && !at.hidden && at.scrollIntoView) at.scrollIntoView({ block: "start" });
    if (!full()) $("ad-h-phone").innerHTML = tip("unknown", "Calls from unknown numbers");
    ["ad-users", "ad-friday", "ad-rules", "ad-lists", "ad-phone", "ad-recorders", "ad-imports", "ad-dupes"].forEach(function (id) { wireRetry($(id)); });
    wireNav();
    var jobs = [];
    if (calls) { wirePhone(); jobs.push(loadPhone()); }
    if (imports) { wireImports(); jobs.push(loadImports()); }
    if (mayMerge()) { wireDupes(); jobs.push(loadDupes()); }
    if (!full()) return Promise.all(jobs);
    wireUsers();
    wireFriday();
    wireRules();
    wireLists();
    wireRecorders();
    // Users first: the Friday card's "Make it for" list and the recorder key's person list need them.
    return loadUsers().then(function () { return Promise.all(jobs.concat([loadSettings(), loadRecorders()])); });
  }).catch(function (e) {
    renderNote(errText(e));
  });
})();
