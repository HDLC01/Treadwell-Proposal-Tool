/* This Week, /bd/ (#807: BD's js/week.js, moved in as it works today) - the salesperson's one daily
 * screen. The approved redesign: the apply plan, section 2.1; the artboards Week.dc.html and
 * WeekPhone.dc.html; restyled like the proposal tool by the approved BD mock-up.
 *
 * WHAT CHANGED IN THE MOVE:
 *   - BD's own shell (BDAuth) is gone. The page starts once the tool's shell settles (TWAuth.ready,
 *     which never settles on a page the tool refused, so its refusal card stays) and reads who this
 *     is from TWAuth.bdMe(): the same single /api/bd/me answer the sidebar's BD group reads. A failed
 *     answer (no BD login, a turned-off one, BD off, no network) is said in TWAuth.bdFailure's words,
 *     and the page shows no data.
 *   - ROLE HOME. BD's old shell sent each role to its BD home; that redirect lives here now. A role
 *     whose home is Contacts (the assistant: can.week is false, and the week route refuses her) is
 *     sent to CONTACTS_HOME, the Contacts page (#810).
 *   - A person's name, Next up's "Open <name>" and the More menu's "Open contact" go to their contact
 *     page (/bd/contact.html, moved in #808), through BD.safeHref.
 *   - Toasts are BD.toast's; every route is under /api/bd/.
 *
 * The principle (docs/product-brief.md): the system manages the backlog, the salesperson manages
 * only the next 10. So this page shows ONLY this week's list: a greeting, the year's pace and the
 * week's 10 as dots, ONE "Next up" card, the rest of the 10 as compact rows, what is done (and what
 * was taken off), the next steps waiting to be confirmed, and "Give me another". It never shows an
 * overdue count, never lists the backlog, and the list never refills itself.
 *
 * Calling: every Call is a real tel: link whose click also opens the after-a-call sheet
 * (js/call.js, window.BDCall). The sheet saves the outcome and confirms the next step; this page
 * refreshes the row when it hears back (onChange). The row stays open: only Done or Custom cadence take
 * a row off (#1011, GLOSSARY.md "Done"; #1107, GLOSSARY.md "Custom cadence"). The click also records
 * a call intent for the Call recorder (#846, BD.recorder.called: POST /api/bd/contacts/{id}/call-intents),
 * and a line under the header warns "Recorder is off: this call won't be recorded" while the person's
 * recorder is off (GET /api/bd/me/recorder); neither ever stops the call.
 *
 * ONE ROW PER COMPANY (#828). The page draws the WeekView's `rows` (WeekRow: one company's tasks on
 * one list), never one row per task. A row closed shows the company, the person to call first, the
 * reason chip, the company's misses and its Last connection (#858: "Last connection Mar 11, 2026" or
 * "No connection yet", the row's last_connection_at; Next up shows the same line); opened (its toggle: a button, so click, Enter or Space, with
 * aria-expanded) it shows every person on the row with their title, phone, Call, last live talk,
 * tries and any promised call or next step. Calling someone opens the call sheet on THAT person (it
 * logs on them; logging never closes the row, #1011). "Not the right person" is per person (its
 * contact_id goes to the row's task); Done, Custom cadence and Reopen act on the whole row (any task id
 * of a row does). The company line has no Call (Hanz, 2026-12-15: "the call icon would be for the
 * contacts only"): its right end holds Custom cadence, Done and More, one click each, on every open
 * row, maintenance included (#1011); Next up keeps its Call, beside its own Custom cadence and Done. Both stay in More too. Next up is
 * the first open row, drawn as a card, with the others there under it.
 * "N of 10 done", the dots and the bar count the live Friday batch's rows (section "ten"), every
 * one of them, maintenance rows included.
 *
 * Maintenance follow-ups (cadence rules, 2026-11-10; inside the 10 since #859): a maintenance contact
 * whose follow-up is due is pinned at the TOP of the owner's list (task kind "maintenance"), one row
 * per company, light green. The week's build puts up to 3 of them INSIDE the 10 (section "ten"): they
 * count in "N of 10 done" and have their own "Maintenance" group of dots, first. A follow-up pinned on
 * a list of its own (a company move made one before 2026-12-02; nothing makes one now, #859) is
 * outside the 10 (section "due"). Either way the "Due now: N maintenance account(s)" line counts the open maintenance rows,
 * companies (WeekView due_count). The first one is Next up; the rest sit in a "Due now" group at the
 * top, above "Rest of your 10", which then holds the BD rows only. Like any row it comes off only with
 * Done or Custom cadence (#1011: the 409 is gone), and its Done has Undo; a logged call, meeting, email
 * or text clears the person's due state but leaves the row.
 *
 * Custom cadence (#1107, GLOSSARY.md "Custom cadence", "Return week"; it replaced Not this week): the
 * row's button opens BD.customCadence, a picker named for the company (1 week, 2 weeks, 1 month, 3 months
 * or a date), and POST /api/bd/tasks/{id}/snooze {return_week} takes the whole row off this week and
 * names the week the company comes back (the Friday batch gives it a row that week for sure). The row
 * then reads "Back the week of <date>" under "Taken off this week" (WeekRow taken_off "custom_cadence",
 * return_week), with Undo; a row an old Not this week took off still reads "Not this week". It is not
 * Done and does not count toward pace. The result is in a toast, which the live region reads out.
 *
 * Carry-over (#1012, GLOSSARY.md "Carried-over row"): the Friday batch moves every row left open (not
 * Done, not taken off) to the top of next week's 10. Such a row wears a "From last week" chip (WeekRow
 * carried_from_week), on the list, on Next up and in next week's preview. On the old week the row's
 * status is "carried": it is listed under "Taken off this week" as "Carried to next week", with no
 * Undo (but Done until the week ends: it counts for this week and its copy leaves next week's list,
 * decided 9), its dot is drawn as taken off, and the end card counts it. A Give me another press
 * after the build puts its company straight on next week's list: the toast says so. Undo on a row closed
 * before the build before Monday puts the row on next week's list at once (reopen answers "carried").
 *
 * Give me another (#1016, GLOSSARY.md "Give me another"): each press adds ONE company, the next by
 * score (POST /api/bd/week/ten-more, the path keeps its old name), to the week's one Give me another
 * batch. Its rows (section "more") are drawn as ONE list, "Extra companies", whatever batch holds them,
 * and never move "N of 10 done". When nobody is left the 409's sentence shows under the button.
 *
 * Accounts have no star (#1010, 2026-12-15): the 10 is up to 3 "Due now" rows, then BD by score. A row
 * an older build put first for a company's own star (its first reason the old star words) is drawn as
 * any row of its kind: light green only by WeekRow.category / a maintenance row, never by its reason.
 *
 * Primary contacts (#1015, GLOSSARY.md): people at a company marked as ones to reach first, several per
 * company. Every person on a row (opened, or under Next up's "Also at") and Next up's own person carry a
 * primary star (BD.primaryHTML, WeekRow.people[].primary) LEFT of their avatar and name: a button for
 * whom BD.mayMarkPrimary allows (a BD admin, or the person's owner, WeekRow.people[].owner: not the
 * account's owner), a plain filled star for anyone else when it is on, else a same-width gap so the names
 * line up. A Primary contact's line is gold (bd.css .is-primary), also inside a green maintenance row,
 * which stays green (decided 10). Pressing the star marks them (PUT /api/bd/contacts/{id}/primary) or
 * unmarks them (DELETE); marking one never unmarks another. It counts at once: every row of that company
 * orders its people again (BDCore.leadFirst, the server's weekly.lead_first: primaries by score, then the
 * rest by score, anyone not the right person last), so the row's first line, its Call and Next up's Call
 * dial the best-scoring primary; then the week is read again (the server's order is the truth) and focus
 * stays on that person's star. It moves no row and adds none.
 *
 * Delete for good (#904, GLOSSARY.md), the Contacts page's rules on This Week:
 *   - A PERSON: the trash icon at the end of each person's line, after Call (and under Next up's "Also at"), for
 *     whom BD.mayDeleteContact allows (a BD admin, or the person's owner, WeekRow.people[].owner). It
 *     asks first (BD.confirmDeleteContact); Cancel changes nothing. Delete (DELETE /api/bd/contacts/{id})
 *     takes them off the row at once (and the row, when nobody is left on it), then reads the week again.
 *     The company stays.
 *   - AN ACCOUNT: "Delete <account>..." in red at the bottom of a row's "..." menu (and Next up's), for
 *     whom BD.mayDeleteCompany allows (a BD admin, or the row's account_owner). On a phone, where a row
 *     has no "..." button, the opened row's foot has the same button. It first asks the server who is at
 *     the account (GET /api/bd/contacts/accounts/{id}/people, archived and maintenance people too, and
 *     any account merged into it) and names them all in the dialog (BD.confirmDeleteCompany: "Delete
 *     Accent Controls and 1 person: Scott Miller?"); Cancel sends nothing. Delete sends how many people
 *     it named and the GET's check of who they were (BD.deleteCompany: ?people=N&check=C; the server
 *     refuses, changing nothing, when anyone was added, taken off or swapped since). Every row of that
 *     account leaves this week's and next week's lists at once, focus goes to the row that came after it
 *     (else the one before, else Next up), then the week is read again. One account at a time: there is
 *     no multi-select.
 *
 * The maintenance banner (#wk-due-banner, under the page header, above the progress card): while the
 * list being looked at has open "Due now" rows it says "N maintenance account(s) due this week" (the
 * same count as the "Due now" line, dueNow()) and offers Show, which only moves focus (and scrolls)
 * to the first due row: Next up, which parts() always makes the first open "Due now" row (the "Due
 * now" heading is only a fallback in case that ever changes). It follows
 * the count at once (applyRow), is redrawn for the list "Whose list" switches to, and is absent at 0,
 * while loading, on a load error and before a list is chosen. A count change after the list's first
 * paint is said in #live; a redraw with the same count says nothing.
 *
 * THE NO-ANSWER EMAIL LEFT UNSAVED (#991, spec #988; NoAnswer in docs/bd/api-contract.md). While a row's
 * company has a No-answer email due (WeekRow.no_answer_email, state "due"), the row says "Email to write",
 * on Next up, an open row, a Done row, a carried row or one taken off alike: only its save (or the company
 * answering) ends it, never Done. Its owner (for_me) gets the button its `blocked` names: Write the email
 * (the pop-up again, with the words typed in this tab kept, BDDraft's kept words), Add an email (no email
 * or a bad one: the person's contact page with Edit details ready, &add=email, which never starts a search),
 * Confirm the email first (an Unconfirmed email: its confirm box), Connect Gmail / Reconnect Gmail (Google,
 * then back here with ?noanswer=<id>, which opens the pop-up again), or the words "Gmail drafts are not set
 * up on this server yet." Anyone else reads "Email to write (Avery's)" and gets no button. When the page
 * loads with an email due for me that was never shown (NoAnswer.shown), the pop-up opens by itself once,
 * for the first such row in list order, and only one at a time; every later opening is by the button. Its
 * preview records the showing, so a reload does not open it again. An email that cannot be written now
 * (no address, an Unconfirmed one, Gmail off) never opens by itself, after a call box either. Done and Not
 * this week ask nothing first.
 *
 * BETWEEN TRIES (#994, spec #988). While a company's Unanswered tries are short of its number and no email is
 * due (WeekRow.tries {count, needed}), an open row and Next up read "1 of 2 tries": a Maintenance account after
 * its first try (it needs 2 by default), or a BD account when a BD admin set its number above 1. Nothing else
 * changes on the row: Done and Custom cadence work as on any row, and a row left open carries over.
 *
 * READING THE WEEK AGAIN (#993, spec #988). The Call recorder files a call with nobody at this page, so the page
 * reads the week again each time the tab is shown again (back from the phone app) and, while a call it started
 * with the recorder on waits to be filed, every 15 seconds, then once a minute after 5 minutes, for up to 30 minutes
 * (reread, recWait), never while an action waits on the server (S.busy). A row whose call the recorder filed then
 * shows Email to write, and the pop-up opens by itself if it was never shown.
 *
 * CALLS TO CHECK (#1099, spec #1095; GLOSSARY.md "Calls to check"). At the top, above Next up (#wk-checks, its own
 * section outside #lists), every Recorded call of the week's person that still waits for its check, from any week,
 * oldest first (WeekView calls_to_check). A line shows the contact (to their contact page), the company, the call's
 * day and the first line of its Call summary (BDCheck.firstLine: or why there is none yet), with Accept (one click,
 * no confirm, the contact page's Accept: POST /api/bd/interactions/{id}/accept) and Open, which shows the full check
 * box in place (BDCheck.box, bd-check.js: Edit on the summary, the suggested step and the transcript, Redo summary,
 * Accept). Only one is open at a time (S.checkOpen). A call leaves the list the moment it is accepted, then the week
 * is read again (Accept can put a next step on the contact). It is not a row: it never counts in "N of 10 done", the
 * dots or the pace, never takes a row off, and is hidden when empty. Whoever may check the call (check.can_check:
 * the person who logged it, or a BD admin) gets the buttons; a BD manager sees the lines without them, under
 * "Waiting for <name> to check." While Claude's summary is still to come (the first one or a Redo summary) the line
 * has only Open, no one-click Accept (summaryPending): nobody has read the call yet, and accepting it would let
 * Claude's step reach the contact unchecked once it lands; the box keeps its Accept, in case Claude never answers.
 * A redraw (a read again: the tab shown again, the recorder's wait, an action) keeps the open box as it is while it
 * is being edited and draws the other lines around it, and puts focus back on the same line's button. While a
 * call's summary is still to come the week is read again every few seconds, then once a minute (watchChecks), so
 * the summary shows without a reload; that wait stops when the list hides, another person's week is picked, or the
 * tab is hidden.
 *
 * Hooks the tests use (the plan's 1.4 hook rules): exactly one node per ROW carries data-task, the
 * row's id (its first task; the Next up card or a list row), with data-status open | done | snoozed |
 * carried;
 * a person inside a row carries data-person (their contact id); the tracker dots carry
 * data-dot-task; tray items carry data-contact / data-rec; the menu's choices come back as the
 * "bd-menu" event, never as a click on a .menu node (heard on the document: a refresh that redrew
 * the row while its menu was open must not lose the choice).
 *
 * Routes (all in docs/bd/api-contract.md): GET /api/bd/week (?owner=, ?week_start=),
 * GET /api/bd/users, GET /api/bd/settings, GET /api/bd/contacts/{id},
 * GET /api/bd/contacts/{id}/interactions, POST /api/bd/tasks/{id}/done | snooze | reopen,
 * DELETE /api/bd/contacts/{id}, GET /api/bd/contacts/accounts/{id}/people, DELETE /api/bd/contacts/accounts/{id},
 * POST /api/bd/recommendations/{id}/confirm, POST /api/bd/week/ten-more,
 * POST /api/bd/interactions/{id}/accept (and through BDCheck: PATCH /api/bd/interactions/{id},
 * POST /api/bd/interactions/{id}/redo-summary),
 * POST /api/bd/admin/weekly/run. The week is drawn from what GET /api/bd/week answers: the page keeps
 * no list of its own.
 */
(function () {
  "use strict";

  var BD = window.BD, BDApi = window.BDApi;
  // The Contacts page (#810): the BD home of a role without a weekly list.
  var CONTACTS_HOME = "/bd/contacts.html";
  var esc = BD.esc;

  var CALL_KEY = "bd_call_started";
  var CALL_KEEP_MS = 2 * 60 * 60 * 1000;     // a dialled call reopens its sheet for 2 hours

  var S = {
    me: null,          // /api/bd/me's answer (TWAuth.bdMe())
    today: null,       // Central "today" from /api/bd/me
    week: null,        // the WeekView
    byId: {},          // row id AND every task id of a row -> its WeekRow
    taskById: {},      // task id -> Task (a row's first task carries the contact's pills)
    open: {},          // row ids opened in this page view
    details: {},       // contact id -> {contact, timeline, pending, missed}
    // What this person may do: /api/bd/me's can (bd/auth.py can()), never worked out from a role name.
    canAct: false,     // can.send: may call, take off, mark done, ask for more
    canSend: false,    // can.send: may decide next steps and send follow-ups (the tray)
    canRun: false,     // can.run_batch: may build the Friday list
    canPick: false,    // can.pick_owner: may look at any salesperson's week (sees the score)
    owner: null,       // the owner asked for (?owner= or the picker); null = none yet (a manager or admin is asked)
    chooser: false,    // manager or admin with no ?owner=: greeted and asked whose week to look at
    ai: false,         // settings.ai_enabled
    settings: null,    // GET /api/bd/settings (null until it answers; the empty week reads its run day and hour)
    loadToken: 0,
    busy: 0,           // actions waiting on the server (run): a read again (reread) waits for them
    nextWeek: undefined,   // undefined: not asked; null: none; else next week's WeekView
    preview: false,    // "See next week's 10" open
    showNames: false,  // the not-reached names shown
    doneOpen: null,    // null = the default for the width (open on desktop, closed on a phone)
    trayOpen: null,    // the contact id whose tray item is open (desktop)
    trayAll: false,    // "Show 2 more" pressed
    moreMsg: "",       // the 409 sentence under Give me another
    offNow: {},        // row ids taken off in this page view (their Undo is shown)
    dueSaid: null,     // the "Due now" count the banner last drew for this list (null: not drawn yet)
    bannerLostFocus: false, // the banner went (or lost Show) while it held focus: renderAll re-homes it
    doneSaid: null,    // the "N of 10 done" words last put in #live for this list
    checkOpen: null,   // Calls to check (#1099): the call id whose check box is open in place
    checkBox: null,    // ... and its BDCheck box ({editing(), interaction()})
  };

  var main = document.getElementById("main");
  var listsEl = document.getElementById("lists");
  var finishEl = document.getElementById("finish");
  var summaryEl = document.getElementById("summary");
  var subEl = document.getElementById("week-sub");
  var greetEl = document.getElementById("wk-greeting");
  var eyebrowEl = document.getElementById("wk-eyebrow");
  var liveEl = document.getElementById("live");
  var ownerField = document.getElementById("owner-field");
  var ownerPick = document.getElementById("owner-pick");
  var trayEl = document.getElementById("wk-tray");
  var layoutEl = document.getElementById("wk-layout");
  var bannerEl = document.getElementById("wk-due-banner");
  var checksEl = document.getElementById("wk-checks");

  var icon = BD.icon;
  function $(sel, root) { return (root || document).querySelector(sel); }
  function toast(msg, o) { return BD.toast(msg, o || {}); }
  function fail(e) { toast((e && e.message) || "Something went wrong. Try again.", { kind: "error" }); }
  function clamp(n) { n = Number(n) || 0; return n < 0 ? 0 : (n > 100 ? 100 : n); }
  function isPhone() { return !!(window.matchMedia && window.matchMedia("(max-width: 767px)").matches); }
  function plural(n, one, many) { return BD.plural(n, one, many); }

  /** Run one request with the clicked button shown as busy. Resolves to the response, or to
   *  undefined after showing the error (so callers just `if (!r) return;`). */
  function run(btn, work) {
    if (btn && btn.classList.contains("is-busy")) return Promise.resolve();
    if (btn) { btn.classList.add("is-busy"); btn.setAttribute("aria-busy", "true"); }
    S.busy++;
    var clear = function () {
      S.busy--;
      if (btn) { btn.classList.remove("is-busy"); btn.removeAttribute("aria-busy"); }
    };
    return work().then(function (r) { clear(); return r; }, function (e) { clear(); fail(e); });
  }

  // ── data ─────────────────────────────────────────────────────────────────────────────────

  function setWeek(w) {
    S.week = w;
    S.byId = {};
    S.taskById = {};
    (w.tasks || []).forEach(function (t) { S.taskById[t.id] = t; });
    rowsOf(w).forEach(function (r) {
      S.byId[r.id] = r;
      (r.task_ids || []).forEach(function (id) { if (!S.byId[id]) S.byId[id] = r; });
    });
  }

  /** The week's company rows (WeekView rows, #828), in the server's order. */
  function rowsOf(w) { return (w && w.rows) || []; }

  function weekPath(weekStart) {
    var q = [];
    if (S.canPick && S.owner != null) q.push("owner=" + encodeURIComponent(S.owner));
    if (weekStart) q.push("week_start=" + encodeURIComponent(weekStart));
    if (!q.length) return "/api/bd/week";
    return "/api/bd/week?" + q.join("&");
  }

  function loadWeek() {
    return BDApi.get(weekPath()).then(function (r) { setWeek(r.week); return r.week; });
  }

  function batches() {
    var w = S.week;
    var b = (w.batches || []).slice();
    if (!b.length && w.batch) b = [w.batch];
    return b;
  }

  /** The live Friday batch's rows (section "ten": the latest Friday batch, its maintenance rows
   *  included since #859; a batch a forced re-run replaced is still listed, not counted). The "did I
   *  do my 10?" headline counts only these, companies (WeekView done_count/total). */
  function fridayRows() {
    return rowsOf(S.week).filter(function (r) { return r.section === "ten"; });
  }

  /** The "Extra companies" list (#1016): every row Give me another added this week (section "more"), in
   *  one list whatever batch holds it. A pin a company move once made on a list of its own (#810, until
   *  #859) is under "Due now", never here, and a row a press after the Friday batch sent to next week
   *  (#1012) is not here either: it is listed as carried. */
  function extraRows() {
    return rowsOf(S.week).filter(function (r) { return r.section === "more" && !isCarried(r); });
  }

  function isOpen(r) { return r.status === "open"; }
  /** Moved to next week's list by the Friday batch (#1012). */
  function isCarried(r) { return r.status === "carried"; }
  /** The "From last week" chip on a row the Friday batch carried over (#1012), else "". */
  function fromLastWeekHTML(r) { return r && r.carried_from_week ? BD.pill("warn", "From last week") : ""; }
  /** A "Due now" row: maintenance follow-ups, pinned at the top (inside the 10 or on a pin's own list). */
  function isMaint(r) { return r.section === "due" || r.kind === "maintenance"; }
  /** Light green: a maintenance row, by its kind or section or WeekRow.category, never by its reason. */
  function isGreen(r) { return isMaint(r) || r.category === "maintenance"; }
  /** May the person looking mark or unmark person `p` on a row as a Primary contact (#1015)? The route's
   *  own rule (BD.mayMarkPrimary): a BD admin, or the person's owner (WeekRow.people[].owner). */
  function mayMarkPrimary(p) { return BD.mayMarkPrimary(S.can, S.me && S.me.user, p && p.owner); }
  /** Person `p`'s primary star on row `r` (#1015), with id `id`; "" when there is none to show. */
  function pStarOf(r, p, id) { return BD.primaryHTML(p, mayMarkPrimary(p), companyName(r), id); }
  /** May the person looking delete person `p` for good (#853's rule: a BD admin, or p's owner)? */
  function mayDeletePerson(p) { return BD.mayDeleteContact(S.can, S.me && S.me.user, p); }
  /** May the person looking delete row `r`'s account and everyone at it (#904: a BD admin, or the
   *  account's owner, WeekRow.account_owner)? */
  function mayDeleteCompany(r) { return !!r && BD.mayDeleteCompany(S.can, S.me && S.me.user, r.account_owner); }

  /** "Due now": the open "Due now" rows, companies. The server's WeekView due_count when it sent
   *  one (applyRow keeps it current), else counted here. */
  function dueNow() {
    var w = S.week;
    if (w && typeof w.due_count === "number") return w.due_count;
    return rowsOf(w).filter(function (r) { return isMaint(r) && isOpen(r); }).length;
  }

  /** Everything the page draws, worked out once per paint. */
  function parts() {
    var rows = rowsOf(S.week);
    var fri = fridayRows();
    var openFri = fri.filter(isOpen);
    var extras = extraRows();
    var openExtra = extras.filter(isOpen);
    // The open "Due now" rows (the server's order: they head every list) come first.
    var maint = rows.filter(function (r) { return isMaint(r) && isOpen(r); });
    var next = maint[0] || openFri[0] || openExtra[0] || null;
    var order = {};
    rows.forEach(function (r, i) { order[r.id] = i; });
    var done = rows.filter(function (r) { return r.status === "done"; }).sort(function (a, b) {
      var x = String(a.done_at || ""), y = String(b.done_at || "");
      return x < y ? -1 : (x > y ? 1 : order[a.id] - order[b.id]);
    });
    var off = rows.filter(function (r) { return r.status === "snoozed"; });
    var carried = rows.filter(isCarried);
    var friDone = fri.filter(function (r) { return r.status === "done"; }).length;
    var friOff = fri.filter(function (r) { return r.status === "snoozed"; }).length;
    var friCarried = fri.filter(isCarried).length;
    return {
      rows: rows, fri: fri, openFri: openFri, openExtra: openExtra, extras: extras, next: next,
      maint: maint, due: maint.filter(function (r) { return r !== next; }),
      // The 10's own maintenance rows are drawn in their group, never again here.
      rest: openFri.filter(function (r) { return r !== next && !isMaint(r); }),
      done: done, off: off, carried: carried, friDone: friDone, friOff: friOff, friCarried: friCarried,
    };
  }

  /** normal (something to call) | alldone | nothingleft | finished | empty. "finished" comes from
   *  data, never the clock: nothing open, something not done, and next week's Friday list already
   *  made (the Friday run carried what was left to it, #1012). */
  function weekState(p) {
    if (!p.rows.length) return "empty";
    if (p.next) return "normal";
    if (p.fri.length && p.friDone === p.fri.length) return "alldone";
    var nw = S.nextWeek;
    if (nw && rowsOf(nw).length) return "finished";
    return "nothingleft";
  }

  function own() {
    var w = S.week, meId = S.me && S.me.user && S.me.user.id;
    return !w.owner || w.owner.id === meId;
  }

  /** The contact page, back to This Week ("" for a contact with no id: then the name is plain text). */
  function contactHref(c) {
    return c && c.id != null ? BD.pageHref("/bd/contact.html?id=", c.id, "&from=week") : "";
  }

  /** The person to call first on a row: its first person (the server puts them on top). */
  function firstOf(r) { return ((r && r.people) || [])[0] || null; }

  /** A person on a row as a contact: the person, their company, and what their own task's contact
   *  adds (category, importance: what the pills read). `tasks`: task id -> Task
   *  (next week's, for its preview), else this week's. */
  function asContact(r, p, tasks) {
    var out = {};
    var t = (tasks || S.taskById)[p.task_id];
    var tc = t && t.contact && t.contact.id === p.id ? t.contact : {};
    Object.keys(tc).forEach(function (k) { out[k] = tc[k]; });
    Object.keys(p).forEach(function (k) { if (p[k] != null || out[k] == null) out[k] = p[k]; });
    out.company = r.company || out.company;
    return out;
  }

  /** The person a control belongs to: the data-person around it, else the row's first person. */
  function personOf(el, r) {
    var host = el && el.closest ? el.closest("[data-person]") : null;
    var id = host ? Number(host.getAttribute("data-person")) : null;
    var ps = (r && r.people) || [];
    for (var i = 0; i < ps.length; i++) if (ps[i].id === id) return ps[i];
    return firstOf(r);
  }

  /** The row's first person as a contact, with what GET /api/contacts/{id} added once it has landed. */
  function contactFor(r) {
    var c = asContact(r, firstOf(r) || {});
    var d = S.details[c.id];
    if (!d || !d.contact) return c;
    var out = {};
    Object.keys(d.contact).forEach(function (k) { out[k] = d.contact[k]; });
    Object.keys(c).forEach(function (k) { if (out[k] == null) out[k] = c[k]; });
    return out;
  }

  /** The contacts whose details the page needs: Next up's first person (city, last live talk), and for
   *  the tray everyone on a closed row and on an open row of the 10 or Due now (a logged call leaves
   *  its row open since #1011, so its next step waits there too, after a reload as well). An open row
   *  Give me another added joins the tray once someone on it is called. */
  function wantedIds() {
    var p = parts();
    var ids = [];
    var add = function (id) { if (id != null && ids.indexOf(id) === -1) ids.push(id); };
    if (p.next && firstOf(p.next)) add(firstOf(p.next).id);
    p.openFri.concat(p.maint, p.done, p.off, p.carried).forEach(function (r) { (r.people || []).forEach(function (x) { add(x.id); }); });
    return ids;
  }
  /** GET /api/contacts/{id} and its timeline for each id (all in parallel). A failure leaves
   *  that contact empty (no outcome, no tray item): these are extras, never an error on screen. */
  function loadDetails(ids, force) {
    var need = ids.filter(function (id) { return id != null && (force || !S.details[id]); });
    return Promise.all(need.map(function (id) {
      return Promise.all([
        BDApi.get(BDApi.path("contacts", id)),
        BDApi.get(BDApi.path("contacts", id, "interactions")),
      ]).then(function (rs) {
        var a = rs[0] || {}, b = rs[1] || {};
        // The History route answers for the whole account (#1176); This Week reads this person's own.
        var own = (b.items || []).filter(function (x) {
          var who = (x.interaction || x.event || {}).contact;
          return !who || String(who.id) === String(id);
        });
        S.details[id] = { contact: a.contact || null, pending: a.pending_recommendation || null,
          missed: a.missed_call || null, timeline: own };
      }, function () {
        S.details[id] = { contact: null, pending: null, missed: null, timeline: [], failed: true };
      });
    }));
  }

  /** Quietly pull fresh numbers after a change (and the details of `ids` again), then repaint.
   *  Only the newest answer is used. */
  function refreshAll(ids, quiet) {
    var token = ++S.loadToken;
    return Promise.all([
      BDApi.get(weekPath()).then(function (r) { return r.week; }),
      loadDetails(ids || [], true),
    ]).then(function (rs) {
      if (token !== S.loadToken) return;
      if (quiet && S.busy) return "skipped";     // a read again (`quiet`) never redraws under a waiting action
      setWeek(rs[0]);
      S.nextWeek = undefined;
      renderAll();
      return loadDetails(wantedIds()).then(function () {
        if (token === S.loadToken) { renderMain(); renderTray(); }
      });
    }, function () {
      if (token === S.loadToken) renderAll();   // the page keeps what the action returned
    });
  }

  /** "Nothing left" or "week finished"? Asked once, only when nothing is open and not all is
   *  done: is next week's Friday list already made? */
  function maybeNextWeek() {
    if (S.nextWeek !== undefined) return;
    var p = parts();
    if (!p.rows.length || p.next || !p.fri.length || p.friDone === p.fri.length) return;
    S.nextWeek = null;
    var monday = nextMonday();
    if (!monday) return;
    BDApi.get(weekPath(monday)).then(function (r) {
      var w = r && r.week;
      S.nextWeek = w && rowsOf(w).length ? w : null;
      if (S.nextWeek) renderAll();
    }, function () { /* no next week to show */ });
  }

  function nextMonday() {
    var ws = S.week && S.week.week_start;
    if (!ws) return "";
    var d = new Date(ws + "T12:00:00Z");
    d.setUTCDate(d.getUTCDate() + 7);
    return d.toISOString().slice(0, 10);
  }

  // ── words ────────────────────────────────────────────────────────────────────────────────

  function phoneOf(c) { return c && c.phone ? BD.fmtPhone(c.phone) : ""; }

  // ── Unconfirmed phone (#1067, spec #1064; BD.unconfirmed in bd-shared.js) ──────────────────────
  // This Week shows no email, so only the phone: on each person's line, in the preview and read-only rows
  // and on Next up's read-only phone line, each its own piece of markup.
  /** Confirmed and Wrong, remove: anyone who can edit a contact (never a BD manager), on a contact that is
   *  not archived, as on the Contacts and contact pages. A row's person does not say archived; the contact's
   *  details do, and a refusal ("This contact is archived") reads them again, so the buttons do not come back. */
  function mayConfirmValue(c) {
    var d = c && S.details[c.id];
    var archived = !!((c && c.archived_at) || (d && d.contact && d.contact.archived_at));
    return !!(S.can && S.can.edit_contact === true) && !archived;
  }

  function uncOpts(c) {
    return { kind: "phone", mark: c.unconfirmed_phone, name: c.name, canAct: mayConfirmValue(c), contactId: c.id,
             value: BD.fmtPhone(c.phone || c.phone_e164),
             done: function (r, act) { settledPhone(c.id, act, r); },
             stale: function (e) { BD.unconfirmed.close(false); fail(e); refreshAll([c.id]); } };
  }

  /** The phone of `c` as its own piece of markup: in the caution style with the warning sign while it is
   *  an Unconfirmed phone. With none: "Found, pick one" while a found phone waits to be picked (#1104,
   *  waitingHTML), else "". `noWaiting`: "" with none (a person line whose Call cell says it instead). */
  function phoneHTML(c, noWaiting) {
    var num = phoneOf(c);
    if (!num) return noWaiting ? "" : waitingHTML(c);
    return c.unconfirmed_phone ? BD.unconfirmed.valueHTML(uncOpts(c), esc(num)) : '<span class="wk-phone">' + esc(num) + "</span>";
  }

  /** Results waiting (#1104, spec #1102 S1; BD.waiting): no phone, and a found one waits to be picked on the
   *  contact page: "Found, pick one", a link to that page, instead of "No phone". "" otherwise. The Call
   *  buttons stay off: there is no number to call yet. */
  function waitingHTML(c) {
    var href = contactHref(c);
    return href && BD.waiting.on(c, "phone") ? BD.waiting.linkHTML({ kind: "phone", name: c.name, href: href }) : "";
  }

  /** The person a warning sign belongs to, as a contact: the person line's, else the row's first (a preview
   *  or read-only row, Next up). */
  function signContact(sign) {
    var host = sign.closest("[data-task], [data-preview-task]");
    if (!host) return null;
    if (host.hasAttribute("data-preview-task")) {
      var nw = S.nextWeek, id = host.getAttribute("data-preview-task"), tasks = {};
      ((nw && nw.tasks) || []).forEach(function (t) { tasks[t.id] = t; });
      var pr = rowsOf(nw).filter(function (x) { return String(x.id) === id; })[0];
      return pr ? asContact(pr, firstOf(pr) || {}, tasks) : null;
    }
    var r = rowOf(sign);
    if (!r) return null;
    var who = sign.closest("[data-person]");
    if (who) return asContact(r, personOf(sign, r));
    return sign.closest("#wk-next") ? contactFor(r) : asContact(r, firstOf(r) || {});
  }

  /** Where the focus goes once the week is drawn again after Confirmed or Wrong, remove on `sign`, in turn:
   *  the same person's line, else the place the sign was in (Next up, the row's toggle, or a preview row,
   *  which has no line or toggle), else Next up. Never the page's body. */
  function backOf(sign) {
    var num = function (el, attr) { return String(el.getAttribute(attr)).replace(/[^\d]/g, ""); };
    var who = sign.closest("[data-person]");
    var pre = sign.closest("[data-preview-task]"), task = sign.closest("[data-task]");
    var place = sign.closest("#wk-next") ? "#wk-next"
      : pre ? '#wk-preview [data-preview-task="' + num(pre, "data-preview-task") + '"]'
      : task ? '[data-task="' + num(task, "data-task") + '"]' : null;
    var out = [];
    if (place && who) out.push(place + ' [data-person="' + num(who, "data-person") + '"] .wk-p-name');
    if (place) out.push(task && !pre && place !== "#wk-next" ? "#wk-t-" + num(task, "data-task") : place);
    out.push("#wk-next");
    return out;
  }

  function openUnconfirmed(sign) {
    var c = signContact(sign);
    if (!c || !c.unconfirmed_phone) return;
    var o = uncOpts(c), back = backOf(sign);
    o.done = function (r, act) { settledPhone(c.id, act, r, back); };
    BD.unconfirmed.open(sign, o);
  }

  /** After Confirmed or Wrong, remove: every copy of the person the page holds (this week's and next
   *  week's rows and tasks, the contact details it loaded) takes the server's answer, and the week is drawn
   *  again in place, the focus going to the first of `back` on show (backOf). */
  function settledPhone(id, act, r, back) {
    var contact = r && r.contact;
    if (contact) {
      [S.week, S.nextWeek].forEach(function (w) {
        rowsOf(w).forEach(function (x) { (x.people || []).forEach(function (p) { BD.unconfirmed.patch(p, contact); }); });
        ((w && w.tasks) || []).forEach(function (t) { BD.unconfirmed.patch(t.contact, contact); });
      });
      var d = S.details[id];
      if (d) BD.unconfirmed.patch(d.contact, contact);
    }
    renderAll();
    var to = shownTarget(back || ["#wk-next"]);
    if (to) {
      // A preview row (or the page's heading) is not a control: it takes the focus by script only.
      if (to.tabIndex < 0 && !to.hasAttribute("tabindex")) to.setAttribute("tabindex", "-1");
      to.focus();
    }
    BD.unconfirmed.settled("phone", act, r);      // names a Possible duplicate Confirmed found (#1070)
  }

  /** The reason to show on a row: the first one the status pill does not already say, up to its
   *  first ";" ("Last live talk 7 months ago; needs 3 a year" -> "Last live talk 7 months ago"). */
  function reasonOf(t) {
    var r = BD.firstReason(t);
    return r ? r.split(";")[0].trim() : "";
  }

  /** A reason as HTML with each "Fri, Oct 23" date kept on one line (a row's reason column is narrow, and
   *  a date split across two lines reads untidy). The text itself is unchanged. */
  var DATE_IN_REASON = /\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun), [A-Z][a-z]{2} \d{1,2}\b/g;
  function reasonHTML(reason) {
    var out = "", last = 0, m;
    DATE_IN_REASON.lastIndex = 0;
    while ((m = DATE_IN_REASON.exec(reason))) {
      out += esc(reason.slice(last, m.index)) + '<span class="wk-nowrap">' + esc(m[0]) + "</span>";
      last = m.index + m[0].length;
    }
    return out + esc(reason.slice(last));
  }

  /** "Sep 15" from a date (fmtDay without the weekday). */
  function monthDay(iso) { return BD.fmtDay(iso, S.today).replace(/^[A-Za-z]+,\s*/, ""); }


  var KIND_WORD = { call: "call", meeting: "meeting", hosted: "hosted event", voicemail: "voicemail" };

  /** The newest live talk (a touch) on a contact's timeline, or null. */
  function lastLive(d) {
    var items = (d && d.timeline) || [];
    for (var i = 0; i < items.length; i++) {
      var x = items[i];
      if (x.type === "interaction" && x.interaction && x.interaction.counts_as_touch) return x.interaction;
    }
    return null;
  }

  /** "Done by Avery Quill · Mon, Nov 30" for a done row: who pressed Done (WeekRow.done_by_name, #1011)
   *  and when. A row a logged call closed before #1011 has no name: "Done · Mon, Nov 30". */
  function doneLine(r) {
    return BD.doneWords(r.done_by_name, r.done_at, S.today);
  }

  /** The company's misses (#828: voicemails and calls nobody answered, with anyone there, since the
   *  last live talk with anyone there): "Never reached after 2 tries", "2 tries since the last live
   *  talk"; "" with none. */
  function missesWords(r) {
    var n = Number(r && r.misses) || 0;
    if (!n) return "";
    return r.last_live_at ? plural(n, "try", "tries") + " since the last live talk" : "Never reached after " + plural(n, "try", "tries");
  }

  /** Where one person stands: their own last live talk and tries, then any promised call or next
   *  step, each a short line. */
  function personFacts(p) {
    var n = Number(p.attempts_since_live) || 0;
    var live = p.last_live_at ? "Last live talk " + BD.fmtDay(p.last_live_at, S.today) : "No live talk yet";
    var lines = [live + (n ? " · " + plural(n, "try", "tries") + (p.last_live_at ? " since" : "") : "")];
    var promisedIsStep = p.promised_date && p.promised_date === p.next_step_date;
    if (p.promised_date && !promisedIsStep) lines.push("Promised a call by " + BD.fmtDay(p.promised_date, S.today));
    if (p.next_step || p.next_step_date) {
      lines.push("Next step: " + [p.next_step || "Get in touch", p.next_step_date ? BD.fmtDay(p.next_step_date, S.today) : ""]
        .filter(Boolean).join(", ") + (promisedIsStep ? " (promised)" : ""));
    }
    return lines;
  }

  /** "Try again" from "Try Ray again": the action without the person's first name. */
  function shortAction(action, c) {
    var f = BD.firstName(c);
    var s = String(action || "");
    if (!f) return s;
    var re = new RegExp("\\s+" + f.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "(?=\\s|$)");
    return s.replace(re, "");
  }

  // ── the tray: next steps to confirm ──────────────────────────────────────────────────────

  /** Every decision left from this week's calls: a pending suggestion made this week and/or a
   *  missed call this week with no follow-up yet, one item per person whose details are in hand (see
   *  wantedIds: open rows too, since a logged call leaves its row open, #1011), soonest step first.
   *  A row taken off by its company's archive is left out (#1017): an Archived account leaves every list. */
  function trayItems() {
    if (!S.canSend || !S.week) return [];
    var ws = S.week.week_start;
    var seen = {}, items = [];
    rowsOf(S.week).forEach(function (r) {
      if (r.taken_off === "archived") return;
      (r.people || []).forEach(function (p) {
        var cid = p.id;
        if (seen[cid]) return;
        seen[cid] = true;
        var d = S.details[cid];
        if (!d) return;
        var rec = d.pending && BD.bizDateOf(d.pending.created_at) >= ws ? d.pending : null;
        var missed = d.missed && BD.bizDateOf(d.missed.occurred_at) >= ws ? d.missed : null;
        // The No-answer email due for that very try is its follow-up (#990): one question, not two.
        var na = r.no_answer_email;
        if (missed && na && na.state === "due" && na.id === missed.interaction_id) missed = null;
        if (!rec && !missed) return;
        var iid = missed ? missed.interaction_id : rec.interaction_id;
        var inter = null;
        (d.timeline || []).some(function (x) {
          if (x.type === "interaction" && x.interaction && x.interaction.id === iid) { inter = x.interaction; return true; }
          return false;
        });
        items.push({ cid: cid, row: r, contact: d.contact || asContact(r, p), rec: rec, missed: missed, interaction: inter });
      });
    });
    items.sort(function (a, b) {
      var x = a.rec ? a.rec.due_date : "9999", y = b.rec ? b.rec.due_date : "9999";
      return x < y ? -1 : (x > y ? 1 : String(a.contact.name).localeCompare(String(b.contact.name)));
    });
    return items;
  }

  /** The tray has its data: the details of everyone wantedIds names have landed. */
  function trayReady() {
    return wantedIds().every(function (id) { return !!S.details[id]; });
  }

  function traySub(it) {
    if (!it.rec) return "Send a follow-up?";
    return shortAction(it.rec.action, it.contact) + " " + BD.fmtDay(it.rec.due_date, S.today);
  }

  // ── drawing: header and progress ─────────────────────────────────────────────────────────

  function renderHead() {
    var w = S.week;
    var a = BD.fmtDay(w.week_start, S.today), b = BD.fmtDay(w.week_end, S.today);
    var sa = monthDay(w.week_start), sb = monthDay(w.week_end);
    var sameMonth = sa.split(" ")[0] === sb.split(" ")[0];
    eyebrowEl.innerHTML = '<span class="hide-phone">' + esc("This Week · " + a + " - " + b) + "</span>" +
      '<span class="show-phone">' + esc("This Week · " + sa + " - " + (sameMonth ? sb.split(" ")[1] : sb)) + "</span>";
    if (own()) {
      greetEl.textContent = BD.greeting(BD.bizNowISO()) + ", " + BD.firstName(S.me && S.me.user);
    } else {
      greetEl.textContent = BD.firstName(w.owner) + "'s week";
    }
    var p = parts(), st = weekState(p);
    var sub;
    if (st === "empty") sub = "Nothing on the list this week.";
    else if (p.openFri.length) sub = plural(p.openFri.length, "call") + " to go this week.";
    else if (p.maint.length) {
      sub = (p.fri.length && p.friDone === p.fri.length ? "All " + p.fri.length + " done. " : "") +
        plural(p.maint.length, "maintenance account") + " still due.";
    }
    else if (p.fri.length && p.friDone === p.fri.length) sub = "All " + p.fri.length + " done. Nice work.";
    else if (st === "finished") sub = "This week is finished.";
    else if (p.openExtra.length) sub = plural(p.openExtra.length, "extra call") + " to go.";
    else sub = "Nothing left this week.";
    subEl.textContent = sub;
  }

  function renderSummary() {
    var w = S.week;
    var pw = BD.paceWords(w.pace || {}, S.today);
    var year = (w.pace && w.pace.year) || String(S.today || "").slice(0, 4);
    var fri = fridayRows();
    var total = fri.length;
    var done = fri.filter(function (r) { return r.status === "done"; }).length;
    var mark = pw.target > 0 ? clamp(100 * pw.dueToday / pw.target) : 0;

    // #1013 (P3): the bar is green and says Ahead at or above Today's pace, amber and Close less than 10%
    // under it, red and Behind further under. The word is a pill at every width; the bar wears the state.
    var words = '<span class="wk-delta is-' + pw.state + '">' + esc(pw.lead) + "</span>" +
      (pw.sentence.length > pw.lead.length ? esc(pw.sentence.slice(pw.lead.length)) : "");
    var pace = '<div class="wk-pace">' +
      '<p class="wk-zone-label hide-phone">' + esc(year + " pace") + "</p>" +
      '<div class="wk-pace-line"><p class="wk-pace-big"><span class="wk-pace-num">' + esc(pw.pct + "%") + "</span> " +
      '<span class="wk-pace-of">' + esc("of the way to " + BD.fmtCount(pw.target)) + "</span></p>" +
      '<span class="pill pill-' + pw.pill + '" id="pace-state">' + esc(pw.word) + "</span></div>" +
      '<div class="progress wk-bar is-' + pw.state + '" role="img" aria-label="' + esc(pw.pct + "% of the way to " + pw.target + ": " + pw.done +
        " done. Where you should be today: " + pw.dueTodayText + ". " + pw.word + ".") + '">' +
      '<div class="progress-fill" data-w="' + clamp(pw.pct) + '"></div>' +
      (pw.target > 0 ? '<div class="progress-mark" data-l="' + mark + '"></div>' +
        '<span class="progress-mark-label' + (mark < 30 ? " is-start" : "") + '" data-l="' + mark + '">' + esc("Today's pace: " + pw.dueTodayText) + "</span>" : "") +
      "</div>" +
      '<p class="wk-pace-words hide-phone" id="pace-words">' + words + "</p>" +
      '<p class="wk-pace-caption hide-phone" id="pace-caption">' + esc(pw.caption) + "</p></div>";

    // Under the headline: the "Due now" companies still open. Absent at 0.
    var due = dueNow();
    var dueLine = due > 0
      ? '<p class="wk-due-line" id="wk-due-line">' + esc("Due now: " + plural(due, "maintenance account")) + "</p>" : "";
    var weekZone;
    if (!total) {
      weekZone = '<div class="wk-week"><p class="wk-zone-label hide-phone">This week</p>' +
        '<p class="wk-count" id="week-count">No list yet</p>' + dueLine + "</div>";
    } else {
      // One group of dots per kind: maintenance (#859), then new, then follow-ups.
      var maints = fri.filter(isMaint);
      var news = fri.filter(function (r) { return !isMaint(r) && r.kind === "new"; });
      var follows = fri.filter(function (r) { return !isMaint(r) && r.kind !== "new"; });
      var group = function (list, label) {
        if (!list.length) return "";
        var d = list.filter(function (t) { return t.status === "done"; }).length;
        // Filled from the left: done, then to do, then taken off (the artboards' order).
        // A row carried to next week (#1012) is drawn as taken off.
        var rank = function (t) { return t.status === "done" ? 0 : (t.status === "snoozed" || isCarried(t) ? 2 : 1); };
        var sorted = list.map(function (t, i) { return { t: t, i: i }; }).sort(function (a, b) {
          return rank(a.t) - rank(b.t) || a.i - b.i;
        }).map(function (x) { return x.t; });
        return '<div class="dots-group"><div class="dots-row">' + sorted.map(function (t) {
          var cls = t.status === "done" ? " is-done" : (t.status === "snoozed" || isCarried(t) ? " is-off" : "");
          var word = t.status === "done" ? "done" : (t.status === "snoozed" ? "taken off" : (isCarried(t) ? "carried to next week" : "to do"));
          return '<span class="dot' + cls + '" data-dot-task="' + esc(t.id) + '" title="' + esc((t.company && t.company.name) + ", " + word) + '"></span>';
        }).join("") + '</div><span class="dots-legend hide-phone">' + esc(label + ": " + d + " of " + list.length) + "</span></div>";
      };
      var all = done === total;
      var count = all
        ? '<p class="wk-count is-all" id="week-count">' + esc("All " + total + " done") + "</p>"
        : '<p class="wk-count" id="week-count"><span class="wk-count-n">' + done + '</span> <span class="wk-count-of">of ' + total + "</span> done</p>";
      var md = maints.filter(function (t) { return t.status === "done"; }).length;
      var nd = news.filter(function (t) { return t.status === "done"; }).length;
      var fd = follows.filter(function (t) { return t.status === "done"; }).length;
      var m = w.weekly_meetings || {};
      weekZone = '<div class="wk-week"><p class="wk-zone-label hide-phone">This week</p>' +
        '<div class="wk-week-line">' + count +
        '<div class="dots wk-dots" role="img" aria-label="' + esc(done + " of " + total + " done: " +
          (maints.length ? md + " of " + maints.length + " maintenance, " : "") + nd + " of " + news.length +
          " new, " + fd + " of " + follows.length + " follow-ups") + '">' +
        group(maints, "Maintenance") + group(news, "New") + group(follows, "Follow-ups") +
        "</div></div>" + dueLine +
        // The goal is the weekly meetings goal, so the count beside it is meetings (weekly_meetings.count).
        (m.goal ? '<p class="wk-live hide-phone">' + esc("Meetings this week: " + (Number(m.count) || 0) + " of " + m.goal) + "</p>" : "") +
        "</div>";
    }
    summaryEl.innerHTML = '<div class="wk-progress-in">' + pace + weekZone + "</div>";
    // Widths and lefts through the DOM (not style="" in markup) so a strict CSP cannot block them.
    Array.prototype.forEach.call(summaryEl.querySelectorAll("[data-w]"), function (el) { el.style.width = el.getAttribute("data-w") + "%"; });
    Array.prototype.forEach.call(summaryEl.querySelectorAll("[data-l]"), function (el) { el.style.left = el.getAttribute("data-l") + "%"; });
    // Said when it changes, not on every redraw (a redraw would also talk over the banner's words).
    var doneWords = done + " of " + total + " done";
    if (liveEl && total && doneWords !== S.doneSaid) { S.doneSaid = doneWords; liveEl.textContent = doneWords; }
  }

  // ── drawing: the maintenance banner ──────────────────────────────────────────────────────

  function dueWords(n) { return plural(n, "maintenance account") + " due this week"; }

  /** The id of the first due row on show, for Show. Next up is always the first open "Due now" row
   *  (parts()), so this is wk-next; wk-due-h is a fallback in case parts() ever stops putting due
   *  rows first. null when neither is drawn. */
  function dueTarget() {
    var p = parts();
    if (p.next && isMaint(p.next)) return "wk-next";
    return p.due.length ? "wk-due-h" : null;
  }

  function hideBanner() {
    if (!bannerEl) return;
    bannerEl.hidden = true;
    bannerEl.innerHTML = "";
  }

  /** The banner, from dueNow(): there while the count is above 0. A count different from the one
   *  last drawn for this list is said in #live (the list's first paint says nothing). */
  function renderBanner() {
    if (!bannerEl) return;
    var n = dueNow(), was = S.dueSaid;
    S.dueSaid = n;
    if (liveEl && was != null && was !== n) {
      liveEl.textContent = n > 0 ? dueWords(n) + "." : "No maintenance accounts due this week.";
    }
    // A redraw replaces Show: focus on it goes back to the new one, never to <body>. When Show goes,
    // the fallback waits for renderAll: picked now, it would be a node of the lists about to be
    // repainted (often Next up's Call on the very due row that has just closed).
    var hadFocus = bannerEl.contains(document.activeElement);
    if (!(n > 0)) { hideBanner(); if (hadFocus) S.bannerLostFocus = true; return; }
    var target = dueTarget();
    bannerEl.innerHTML = '<span class="wk-due-banner-ico">' + icon("bell", 20) + "</span>" +
      '<div class="wk-due-banner-text"><h2 class="wk-due-banner-title" id="wk-due-banner-h">' + esc(dueWords(n)) + "</h2>" +
      "</div>" +
      (target ? '<button type="button" class="btn wk-due-banner-show" data-act="show-due" data-target="' + target +
        '" aria-describedby="wk-due-banner-h">Show</button>' : "");
    bannerEl.hidden = false;
    if (hadFocus) {
      var show = bannerEl.querySelector('[data-act="show-due"]');
      if (show) { try { show.focus({ preventScroll: true }); } catch (e) { show.focus(); } } else S.bannerLostFocus = true;
    }
  }

  /** Show: focus (and scroll to) the first due row. It changes no data. */
  function showDue() {
    var id = dueTarget();
    var n = id ? document.getElementById(id) : null;
    if (!n) return;                                 // focus stays on Show, never on <body>
    var calm = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (n.scrollIntoView) n.scrollIntoView({ block: "start", behavior: calm ? "auto" : "smooth" });
    try { n.focus({ preventScroll: true }); } catch (e) { n.focus(); }
  }

  // ── drawing: the lists ───────────────────────────────────────────────────────────────────

  function moreBtnHTML(label, extraCls) {
    return '<button type="button" class="btn btn-icon wk-more' + (extraCls ? " " + extraCls : "") + '" data-act="more" aria-label="' +
      esc(label) + '" aria-haspopup="menu" aria-expanded="false">' + icon("more", 20) + "</button>";
  }

  function callBtnHTML(c) {
    var href = BD.telHref(c);
    if (!href) return waitingHTML(c) || '<span class="wk-nophone">No phone</span>';
    return '<a class="btn-call" href="' + esc(href) + '" data-act="call" aria-label="' +
      esc("Call " + c.name + ", " + phoneOf(c) + BD.unconfirmed.callWords(!!c.unconfirmed_phone)) + '">' + icon("phone", 20) + "</a>";
  }

  function companyName(r) { return (r && r.company && r.company.name) || ""; }

  /** The one-click Done on an open row and on Next up (Hanz, 2026-12-14: "a manual Done button ... quick
   *  access on the weekly list"): the only way a row is finished (#1011: nothing logged closes one), as
   *  More's "Done" is (doDone; Undo through reopen), on every open row, maintenance included.
   *  Where its word would not fit (a list under 720px, a phone) it is a check icon named for the
   *  company: a row's word shows from a 720px list up (bd.css .wk-row-word), Next up's off a phone. */
  function doneBtnHTML(r, onRow) {
    return '<button type="button" class="btn btn-ok ' + (onRow ? "wk-row-btn" : "wk-next-done") + '" data-act="done" aria-label="' +
      esc("Done for " + companyName(r)) + '" title="Mark this row done for this week. Nothing is logged.">' +
      icon("check", 18) + '<span class="' + (onRow ? "wk-row-word" : "hide-phone") + '">Done</span></button>';
  }

  /** The company line's Custom cadence (#1107; it replaced Not this week, Hanz 2026-12-15's "quick access
   *  buttons for the weekly list"): opens the picker, and the row comes off this week, as More's does
   *  (doSnooze; Undo through reopen). Named for the company, its word from a 720px list up, as Done's. On
   *  every open row, maintenance included (#1011). */
  var OFF_TITLE = "Take this row off this week and pick when the company comes back. It does not count as done.";
  function offBtnHTML(r) {
    return '<button type="button" class="btn btn-warn wk-row-btn" data-act="snooze" aria-label="' + esc("Custom cadence for " + companyName(r)) +
      '" title="' + esc(OFF_TITLE) + '">' + icon("clock", 18) +
      '<span class="wk-row-word">Custom cadence</span></button>';
  }

  /** One person on a company row (opened, or under Next up): name (to their contact page), title
   *  and phone, their own last live talk and tries, any promised call or next step, and Call. */
  function personHTML(r, p, tasks) {
    var c = asContact(r, p, tasks);
    var href = contactHref(c);
    // The title, then the phone as its own piece of markup (#1067): an Unconfirmed one carries its sign. On
    // a phone, where the sign and the whole number do not fit beside Call, an Unconfirmed phone moves to a
    // line of its own under the name (bd.css .wk-person.has-uphone).
    // With buttons, Call's cell says "Found, pick one" when a found phone waits (#1104), so the line does not.
    // On a phone it takes the Unconfirmed phone's line under the name instead (bd.css .wk-person.has-uphone),
    // out of the Call cell and the title's line, where its 48px would crowd them.
    var phone = phoneHTML(c, S.canAct);
    var wait = BD.telHref(c) ? "" : waitingHTML(c);
    var uphone = !!(phone && c.unconfirmed_phone) || !!wait;
    // The dot rides with the phone (bd.css: .wk-p-subphone keeps one line), never left at the title's end.
    var sub = (c.title ? esc(c.title) : "") + (phone ? (c.title ? " " : "") + '<span class="wk-p-subphone">' + (c.title ? "· " : "") + phone + "</span>" : "");
    // No "Needs confirming" flag (Hanz, 2026-12-02): only "Not the right person", what this week found.
    var flag = p.not_right_person ? BD.pill("warn", "Not the right person") : "";
    // The trash icon (#904), as on the Contacts page: the person's owner and the BD admins. The line's last
    // cell, after Call and More, the same width on every line (an empty one where the viewer may not delete
    // this person), so the trash icons line up down the row (Hanz, 2026-12-04: "far right, by the Call
    // button"). On a phone it sits under More instead, at the line's right edge, so the name keeps its
    // room at 320 (bd.css .wk-person.has-del).
    var mayDel = S.canAct && mayDeletePerson(p);
    var del = !S.canAct ? "" : mayDel ? '<button type="button" class="btn btn-icon btn-sm wk-p-del" data-act="delete-person" aria-label="' +
      esc("Delete " + c.name + " for good") + '" title="Delete for good">' + icon("trash", 16) + "</button>" :
      '<span class="wk-p-del-gap" aria-hidden="true"></span>';
    var acts = S.canAct ? '<div class="wk-p-acts">' + callBtnHTML(c) + moreBtnHTML("More for " + c.name, "wk-p-more") + "</div>" : "";
    // The person's primary star (#1015) left of their avatar and name: a button for who may mark them,
    // else a plain star when they are primary, else a same-width gap so the names line up. A Primary
    // contact's whole line is gold.
    var star = pStarOf(r, p, "wk-ps-" + r.id + "-" + p.id) || '<span class="wk-pstar-gap" aria-hidden="true"></span>';
    return '<div class="wk-person' + BD.primaryClass(p) + (del ? " has-del" : "") + (del && !mayDel ? " no-del" : "") + (uphone ? " has-uphone" : "") +
      '" role="listitem" data-person="' + esc(p.id) + '">' + star + BD.avatarHTML(c.name || "", "sm") +
      '<div class="wk-p-who">' + (href ? '<a class="wk-p-name" href="' + esc(href) + '">' + esc(c.name) + "</a>" :
        '<span class="wk-p-name">' + esc(c.name) + "</span>") +
      (sub ? '<span class="wk-p-sub">' + sub + "</span>" : "") + "</div>" +
      (uphone ? '<div class="wk-p-uphone">' + (wait || phone) + "</div>" : "") +
      '<div class="wk-p-facts">' + personFacts(p).map(function (l) { return "<span>" + esc(l) + "</span>"; }).join("") +
      (flag ? '<span class="wk-p-flag">' + flag + "</span>" : "") + "</div>" + acts + del + "</div>";
  }

  /** An opened row: everyone on it. Custom cadence and Done are on the company line, so the opened row
   *  does not repeat them. */
  function bodyHTML(r) {
    var foot = "";
    // A phone has no "..." button on a row: the account's delete (#904) sits in the opened row instead.
    if (S.canAct && mayDeleteCompany(r)) {
      foot += '<div class="wk-co-foot show-phone"><button type="button" class="btn btn-sm btn-danger" data-act="delete-company">' +
        icon("trash", 16) + esc("Delete " + companyName(r) + "…") + "</button></div>";
    }
    return '<div class="wk-co-body" id="wk-p-' + esc(r.id) + '"' + (S.open[r.id] ? "" : " hidden") + ">" +
      '<div class="wk-people" role="list" aria-label="' + esc("People at " + companyName(r)) + '">' +
      (r.people || []).map(function (p) { return personHTML(r, p); }).join("") + "</div>" + foot + "</div>";
  }

  // ── "Email to write" (#991) ──────────────────────────────────────────────────────────────────
  var NA_OFF = "Gmail drafts are not set up on this server yet.";
  /** What a due email's `blocked` lets the pop-up do: Claude can write it (the save then asks for Gmail),
   *  or not at all (no address, an Unconfirmed one, Gmail off on the server: the preview would refuse). */
  var NA_WRITABLE = { GMAIL_NOT_CONNECTED: true, GMAIL_ENDED: true };

  /** The row's company's No-answer email while it is due, else null. */
  function naDue(r) {
    var na = r && r.no_answer_email;
    return na && na.state === "due" ? na : null;
  }

  /** May the pop-up open on this due email: mine, and its words can be written now. */
  function naWritable(na) { return !!na && na.for_me === true && (!na.blocked || NA_WRITABLE[na.blocked] === true); }

  /** The person the email is To, as a contact on the row (for the confirm box), or null. */
  function naPerson(r, na) {
    var p = (r.people || []).filter(function (x) { return x.id === na.contact_id; })[0];
    return p ? asContact(r, p) : null;
  }

  /** The owner's button for `na` (its `blocked`), or the words when nothing can be pressed. */
  function naActHTML(r, na) {
    var to = (na.to && na.to.name) || "them";
    var b = function (act, cls, glyph, words, label) {
      return '<button type="button" class="btn wk-na-btn' + cls + '" data-act="' + act + '" aria-label="' + esc(label) + '">' +
        icon(glyph, 18) + "<span>" + esc(words) + "</span></button>";
    };
    switch (na.blocked || null) {
      case null: return b("na-write", " btn-accent", "mail", "Write the email", "Write the email to " + to);
      case "NO_EMAIL": case "BAD_EMAIL":
        return '<a class="btn wk-na-btn" data-act="na-add" href="' + esc(BD.pageHref("/bd/contact.html?id=", na.contact_id, "&from=week&add=email")) +
          '" aria-label="' + esc("Add an email for " + to) + '">' + icon("plus", 18) + "<span>Add an email</span></a>";
      case "UNCONFIRMED_EMAIL": {
        var who = naPerson(r, na);
        return who && who.unconfirmed_email
          ? b("na-confirm", " btn-warn", "warning", "Confirm the email first", "Confirm " + to + "'s email first")
          : '<a class="btn btn-warn wk-na-btn" data-act="na-add" href="' + esc(BD.pageHref("/bd/contact.html?id=", na.contact_id, "&from=week")) +
            '" aria-label="' + esc("Confirm " + to + "'s email first") + '">' + icon("warning", 18) + "<span>Confirm the email first</span></a>";
      }
      case "GMAIL_NOT_CONNECTED": return b("na-connect", "", "mail", "Connect Gmail", "Connect Gmail to save the email to " + to);
      case "GMAIL_ENDED": return b("na-connect", "", "mail", "Reconnect Gmail", "Reconnect Gmail to save the email to " + to);
      case "GMAIL_OFF": return '<span class="wk-na-why">' + esc(NA_OFF) + "</span>";
      default: return "";
    }
  }

  /** "Email to write" on a row whose company owes its No-answer email: the owner's button beside it, or
   *  whose it is for anyone else ("Email to write (Avery's)"). "" while nothing is due. */
  function naHTML(r) {
    var na = naDue(r);
    if (!na) return "";
    var mine = na.for_me === true;
    var who = mine ? "" : " (" + (BD.firstName(na.owner) || "the owner") + "'s)";
    return '<div class="wk-na" data-na="' + esc(na.id) + '">' + BD.pill("warn", "Email to write" + who, "mail") +
      (mine && S.canAct ? naActHTML(r, na) : "") + "</div>";
  }

  /** "1 of 2 tries" (#994) on an open row while the company's Unanswered tries are short of its number and
   *  no email is due (WeekRow.tries); "" otherwise. */
  function triesHTML(r) {
    var t = r && r.tries;
    if (!t || naDue(r)) return "";
    var n = Number(t.count) || 0, need = Number(t.needed) || 0;
    if (n < 1 || n >= need) return "";
    var words = n + " of " + plural(need, "try", "tries");
    return '<div class="wk-na wk-tries" data-tries="' + esc(n) + '">' +
      BD.pill("neutral", words, "phone") + '<span class="wk-na-why">' + esc("No email until " + plural(need, "try", "tries") +
      " with no answer.") + "</span></div>";
  }

  /** One company row (Due now, Rest of the 10, an extra 10, next week's preview). Closed: the
   *  company, the person to call first, the reason chip and the company's misses, with Custom cadence,
   *  Done and More for the whole row (no Call: each person inside has their own); its toggle opens
   *  everyone there. A preview row has no toggle and no buttons. */
  function rowHTML(r, opts) {
    var o = opts || {};
    var first = firstOf(r) || {};
    var c = asContact(r, first, o.tasks);
    var maint = isMaint(r);
    var hook = o.preview ? ' data-preview-task="' + esc(r.id) + '"'
      : ' data-task="' + esc(r.id) + '" data-status="' + esc(r.status) + '" data-company="' + esc(r.company && r.company.id) + '"';
    var reason = reasonOf(r);
    // A row with no buttons shows its first person's phone (.wk-row-meta): an Unconfirmed one, with its 44px
    // sign, takes a line of its own under the company on a phone (bd.css .wk-co.has-uphone).
    // "Found, pick one" (#1104) there does the same.
    var uphone = (o.preview || !S.canAct) && (!!(c.unconfirmed_phone && phoneOf(c)) || (!phoneOf(c) && !!waitingHTML(c)));
    // A pinned maintenance follow-up says "Maintenance · due" (the neutral "Maintenance" pill would repeat it,
    // but a Key account pill still shows beside it).
    var status = BD.statusPill(c, r.reasons, maint);
    var from = fromLastWeekHTML(r);
    var pill = (maint ? BD.kindPill(r) : "") + status + from;
    // Two pills or more: the middle column gives the pill cell more room.
    var two = (maint ? 1 : 0) + (status ? 1 : 0) + (from ? 1 : 0) > 1;
    // Admin acts AND picks: the manager's "Priority N" caption goes under the pill.
    if (!o.preview && S.canAct && S.canPick && r.score != null && !maint) pill += '<span class="wk-score">' + esc("Priority " + r.score) + "</span>";
    var acts;
    // The line's buttons (bd.css .wk-row-acts): Custom cadence and Done on every open row, maintenance
    // included (#1011), then More. A phone hides More (the row's Custom cadence and Done are on the line;
    // a person's own choices are in their More inside the opened row, the account's delete under them).
    var quick = !o.preview && S.canAct && isOpen(r);
    if (o.preview) {
      acts = '<span class="wk-row-meta">' + phoneHTML(c) + "</span>";
    } else if (S.canAct) {
      acts = '<span class="wk-row-acts">' + (quick ? offBtnHTML(r) + doneBtnHTML(r, true) : "") +
        moreBtnHTML("More for " + companyName(r), "hide-phone") + "</span>";
    } else {
      acts = '<span class="wk-row-meta">' + phoneHTML(c) +
        (S.canPick && r.score != null && !maint ? '<span class="wk-score">' + esc("Priority " + r.score) + "</span>" : "") + "</span>";
    }
    var n = (r.people || []).length;
    var firstLine = [first.name, first.title].filter(Boolean).join(" · ") + (n > 1 ? " · +" + (n - 1) + " more" : "");
    var misses = missesWords(r);
    var main = BD.coIconHTML() +
      '<span class="wk-co-main"><span class="wk-co-name bd-co-name">' + esc(companyName(r)) + "</span>" +
      '<span class="wk-co-first">' + esc(firstLine) + "</span>" +
      (misses ? '<span class="wk-co-misses">' + esc(misses) + "</span>" : "") +
      '<span class="wk-co-conn">' + esc(BD.connWords(r.last_connection_at)) + "</span></span>";
    var opened = !o.preview && !!S.open[r.id];
    var toggle = o.preview ? '<span class="wk-co-toggle is-static">' + main + "</span>"
      : '<button type="button" class="wk-co-toggle" data-act="toggle" id="wk-t-' + esc(r.id) + '" aria-expanded="' + opened +
        '" aria-controls="wk-p-' + esc(r.id) + '">' + main + BD.coChevHTML() + "</button>";
    return '<li class="list-row wk-row wk-co' + (isGreen(r) ? " wk-maint" : "") + (opened ? " is-open" : "") + (two ? " wk-row-two" : "") +
      (S.canAct && !o.preview ? "" : " is-readonly") + (uphone ? " has-uphone" : "") + '"' + hook + ">" +
      '<div class="wk-co-head"><span class="wk-who">' + toggle + "</span>" +
      '<span class="wk-reason">' + reasonHTML(reason) + "</span>" +
      '<span class="wk-pill">' + pill + "</span>" + acts + "</div>" +
      (o.preview ? "" : (naHTML(r) || triesHTML(r)) + bodyHTML(r)) + "</li>";
  }

  function nextHTML(r) {
    var c = contactFor(r);
    var first = firstOf(r) || {};
    var d = S.details[c.id];
    var reason = reasonOf(r);
    var kind = BD.kindPill(r) + fromLastWeekHTML(r);
    var maint = isMaint(r);
    var metaWide = [c.title, companyName(r), c.city].filter(Boolean).join(" · ");
    var acts = "";
    if (S.canAct) {
      var href = BD.telHref(c);
      acts = '<div class="wk-next-acts">' +
        (href
          ? '<a class="btn btn-primary wk-call" href="' + esc(href) + '" data-act="call"' + BD.unconfirmed.callAttr("Call " + phoneOf(c), !!c.unconfirmed_phone) + ">" +
            icon("phone", 18) + esc("Call " + phoneOf(c)) + BD.unconfirmed.callHTML(!!c.unconfirmed_phone) + "</a>"
          // No number: "Found, pick one" in Call's place while a found phone waits (#1104), else Call off.
          : waitingHTML(c) || '<button type="button" class="btn" disabled>No phone number</button>') +
        // Custom cadence and Done, maintenance included (#1011). The buttons after Call are one group
        // (bd.css .wk-next-acts-end): on a phone where Call's whole number and they do not fit one line,
        // they move together under Call instead of squeezing it.
        '<span class="wk-next-acts-end">' +
        '<button type="button" class="btn btn-warn hide-phone" data-act="snooze" aria-label="' + esc("Custom cadence for " + companyName(r)) +
        '" title="' + esc(OFF_TITLE) + '">' + icon("clock", 18) + "Custom cadence</button>" +
        doneBtnHTML(r, false) +
        moreBtnHTML("More for " + c.name, "wk-next-more") + "</span></div>" +
        (S.canPick && r.score != null && !maint ? '<p class="wk-score wk-next-score">' + esc("Priority " + r.score) + "</p>" : "");
    } else {
      var score = S.canPick && r.score != null && !maint ? "Priority " + r.score : "";
      var ph = phoneHTML(c);
      acts = '<p class="wk-next-phone">' + ph + (ph && score ? " · " : "") + esc(score) + "</p>";
    }
    var live = d ? lastLive(d) : null;
    var side, line;
    if (!d) {
      side = '<div class="skeleton wk-skel-line"></div><div class="skeleton wk-skel-line"></div>';
      line = '<span class="skeleton wk-skel-line"></span>';
    } else if (!live) {
      side = '<p class="wk-next-when">No live talk yet.</p>';
      line = "No live talk yet.";
    } else {
      var bits = [KIND_WORD[live.kind] || live.kind];
      if (BD.fmtMinutes(live.duration_s)) bits.push(BD.fmtMinutes(live.duration_s));
      side = '<p class="wk-next-when">' + esc(BD.fmtDay(live.occurred_at, S.today) + " · " + bits.join(", ")) + "</p>" +
        (live.summary ? '<p class="wk-next-sum">' + esc(live.summary) + "</p>" : "");
      line = esc("Last talk " + monthDay(live.occurred_at) + (live.summary ? ": " + String(live.summary).replace(/\.+$/, "") : ""));
    }
    // The company's misses, and the person's promised call or next step (their last live talk is beside).
    var more = [missesWords(r)].concat(personFacts(first).slice(1)).filter(Boolean);
    var others = (r.people || []).slice(1);
    var also = others.length
      ? '<div class="wk-next-also"><p class="wk-next-label2" id="wk-next-also-h">' + esc("Also at " + companyName(r)) + "</p>" +
        '<div class="wk-people" role="list" aria-labelledby="wk-next-also-h">' +
        others.map(function (p) { return personHTML(r, p); }).join("") + "</div></div>" : "";
    // tabindex -1: the banner's Show can move focus here (and a redraw puts it back by its id).
    return '<section class="wk-next-sec" id="wk-next" tabindex="-1" aria-labelledby="wk-next-name">' +
      '<article class="card wk-next' + (isGreen(r) ? " wk-maint" : "") + '" data-task="' + esc(r.id) + '" data-status="open" data-company="' + esc(r.company && r.company.id) + '">' +
      '<div class="wk-next-main">' +
      '<div class="wk-next-top"><p class="wk-next-label">Next up</p><span class="wk-next-kind-top">' + kind + "</span></div>" +
      '<div class="wk-next-who' + BD.primaryClass(first) + '">' + BD.avatarHTML(c.name || "", "lg") +
      // Next up's person's own primary star (#1015), left of their name; gold when they are primary.
      '<div class="wk-next-id"><div class="wk-next-namerow">' + pStarOf(r, first, "wk-next-pstar") + '<h2 class="wk-next-name" id="wk-next-name">' +
      (contactHref(c) ? '<a href="' + esc(contactHref(c)) + '">' + esc(c.name) + "</a>" : esc(c.name)) + "</h2>" +
      '<span class="wk-next-kind">' + kind + "</span></div>" +
      '<p class="wk-next-meta wk-meta-wide">' + esc(metaWide) + "</p>" +
      '<p class="wk-next-meta wk-meta-narrow"><span>' + esc(companyName(r)) + "</span>" +
      (c.title ? "<span>" + esc(c.title) + "</span>" : "") + "</p></div></div>" +
      (reason ? '<p class="wk-next-reason">' + icon("calendar", 18) + "<span>" + esc(reason) + "</span></p>" : "") +
      '<p class="wk-next-line">' + line + "</p>" +
      '<p class="wk-next-conn">' + esc(BD.connWords(r.last_connection_at)) + "</p>" +
      more.map(function (l) { return '<p class="wk-next-fact">' + esc(l) + "</p>"; }).join("") +
      (naHTML(r) || triesHTML(r)) + acts + "</div>" +
      '<div class="wk-next-side"><p class="wk-next-label2">Last live talk</p>' + side +
      (contactHref(c) ? '<a class="btn-link wk-next-open" href="' + esc(contactHref(c)) + '">' + esc("Open " + c.name) + icon("arrow-right", 16) + "</a>" : "") +
      "</div>" + also +
      "</article></section>";
  }

  function tenMoreHTML(note) {
    if (!S.canAct) return "";
    return '<div class="wk-ten"><button type="button" class="btn" id="ten-more-btn" data-act="ten-more">' + icon("plus", 18) + "Give me another</button>" +
      '<span class="wk-ten-note">' + esc(note) + "</span></div>" +
      (S.moreMsg ? '<p class="wk-ten-msg" role="status">' + esc(S.moreMsg) + "</p>" : "");
  }

  function endHTML(st, p) {
    var h;
    if (st === "finished") {
      var nw = S.nextWeek || {};
      h = '<p class="wk-end-title">' + esc("This week is finished: " + p.friDone + " of " + p.fri.length + " done" +
        (p.carried.length ? ", " + p.carried.length + " carried to next week." : ".")) + "</p>" +
        '<p class="wk-end-text">' + esc("Your next 10 are ready for " + BD.fmtDay(nw.week_start, S.today) + ".") + "</p>" +
        '<div class="wrap-row"><button type="button" class="btn" data-act="next-week" aria-expanded="' + S.preview + '" aria-controls="wk-preview">' +
        esc(S.preview ? "Hide next week's 10" : "See next week's 10") + "</button></div>";
    } else if (st === "alldone") {
      h = '<p class="wk-end-title">' + icon("check-circle", 20) + esc("All " + p.fri.length + " done this week.") + "</p>" + tenMoreHTML("Optional.");
    } else {
      // A week of only maintenance follow-ups has no 10: count everything closed.
      var nDone = p.fri.length ? p.friDone : p.done.length, nOff = p.fri.length ? p.friOff : p.off.length;
      var nCarried = p.fri.length ? p.friCarried : p.carried.length;
      h = '<p class="wk-end-title">' + esc("Nothing left this week. " + nDone + " done, " + nOff + " taken off" +
        (nCarried ? ", " + nCarried + " carried to next week." : ".")) + "</p>" + tenMoreHTML("Optional.");
    }
    return '<section class="wk-next-sec" id="wk-next" aria-label="This week"><div class="card wk-end' + (st === "alldone" ? " is-all" : "") + '">' + h + "</div></section>";
  }

  /** "Due now": the other open maintenance companies, from any batch of the week, at the top. */
  function dueHTML(p) {
    if (!p.due.length) return "";
    return '<section class="section wk-due" id="wk-due" aria-labelledby="wk-due-h">' +
      '<div class="section-head"><h2 class="section-title" id="wk-due-h" tabindex="-1">Due now</h2>' +
      '<span class="section-meta">' + esc(p.due.length + " to go") + "</span></div>" +
      '<div class="card card-flush"><ul class="list wk-list wk-due-list">' + p.due.map(function (r) { return rowHTML(r); }).join("") + "</ul></div></section>";
  }

  function restHTML(p) {
    if (!p.rest.length) return "";
    return '<section class="section wk-rest" id="wk-rest" aria-labelledby="wk-rest-h">' +
      '<div class="section-head"><h2 class="section-title" id="wk-rest-h">' + (own() ? "Rest of your 10" : "Rest of the 10") + "</h2>" +
      '<span class="section-meta">' + esc(p.rest.length + " to go") + "</span></div>" +
      '<div class="card card-flush"><ul class="list wk-list">' + p.rest.map(function (r) { return rowHTML(r); }).join("") + "</ul></div></section>";
  }

  /** "Extra companies" (#1016): the one list of what Give me another added, its open rows drawn (Next up
   *  is drawn above), its done ones counted. */
  function extrasHTML(p) {
    var mine = p.extras;
    if (!mine.length) return "";
    var d = mine.filter(function (r) { return r.status === "done"; }).length;
    var open = mine.filter(function (r) { return isOpen(r) && r !== p.next; });
    return '<section class="section wk-extra" id="wk-extra" aria-labelledby="wk-extra-h">' +
      '<div class="section-head"><h2 class="section-title" id="wk-extra-h" tabindex="-1">Extra companies</h2>' +
      '<span class="section-meta">' + esc(d + " of " + mine.length + " extra done") + "</span></div>" +
      (open.length ? '<div class="card card-flush"><ul class="list wk-list">' + open.map(function (r) { return rowHTML(r); }).join("") + "</ul></div>" : "") +
      "</section>";
  }

  function trayBannerHTML() {
    if (!S.canSend || !S.week || !rowsOf(S.week).length) return "";
    if (!trayReady()) return '<div class="section show-phone"><div class="skeleton wk-skel-banner"></div></div>';
    var items = trayItems();
    if (!items.length) return "";
    var it = items[0];
    var sub = it.contact.name + ": " + traySub(it).charAt(0).toLowerCase() + traySub(it).slice(1);
    return '<div class="section show-phone"><button type="button" class="card wk-tray-banner" id="wk-tray-banner" data-act="tray-sheet" aria-haspopup="dialog">' +
      '<span class="wk-tray-bulb">' + icon("lightbulb", 20) + "</span>" +
      '<span class="who"><span class="who-name">' + esc(plural(items.length, "next step") + " to confirm") + "</span>" +
      '<span class="who-sub">' + esc(sub) + "</span></span>" + icon("chev-right", 20) + "</button></div>";
  }

  /** A closed row's company and its people, each name a link to their contact page. */
  function coWhoHTML(r) {
    var ps = r.people || [];
    var names = ps.slice(0, 2).map(function (p) {
      var href = contactHref(p);
      return href ? '<a href="' + esc(href) + '">' + esc(p.name) + "</a>" : esc(p.name);
    }).join(", ") + (ps.length > 2 ? esc(" +" + (ps.length - 2) + " more") : "");
    return '<span class="who wk-who"><span class="who-name">' + esc(companyName(r)) + "</span>" +
      '<span class="who-sub">' + names + "</span></span>";
  }

  function doneRowHTML(r) {
    var line = doneLine(r);
    // Undo on the day it was marked Done, maintenance included (#1011).
    var undo = S.canAct && BD.bizDateOf(r.done_at) === S.today
      ? '<button type="button" class="btn-link wk-undo" data-act="reopen" aria-label="' + esc("Undo for " + companyName(r)) + '">Undo</button>' : "";
    var na = naHTML(r);
    return '<li class="list-row wk-row wk-done-row is-done' + (na ? " has-na" : "") + '" data-task="' + esc(r.id) + '" data-status="done">' +
      BD.avatarHTML(companyName(r), "", "done") +
      coWhoHTML(r) +
      '<span class="wk-outcome">' + esc(line) + "</span>" + undo + na + "</li>";
  }

  /** A row taken off with Custom cadence (#1107, WeekRow.taken_off "custom_cadence"): "Back the week of
   *  <date>" (its return_week), with Undo; "Taken off this week" once its return week was cleared on the
   *  contact page or the Contacts list (#1108: return_week null). One an old Not this week took off still
   *  reads "Not this week".
   *  One taken off because its company was archived (#1017, taken_off "archived") reads "Archived" and has
   *  no Undo (Restore the company). */
  function offWords(r) {
    if (r.taken_off === "archived") return "Archived";
    if (r.taken_off === "custom_cadence") return r.return_week ? BD.backWords(r.return_week, S.today) : "Taken off this week";
    return "Not this week";
  }
  function offRowHTML(r) {
    var arch = r.taken_off === "archived";
    var undo = S.canAct && S.offNow[r.id] && !arch
      ? '<button type="button" class="btn-link wk-undo" data-act="reopen" aria-label="' + esc("Undo for " + companyName(r)) + '">Undo</button>' : "";
    var na = naHTML(r);
    return '<li class="list-row wk-row wk-done-row is-off' + (na ? " has-na" : "") + '" data-task="' + esc(r.id) + '" data-status="snoozed">' +
      BD.avatarHTML(companyName(r), "", "off") +
      coWhoHTML(r) +
      '<span class="wk-outcome">' + esc(offWords(r)) + "</span>" + undo + na + "</li>";
  }

  /** A row the Friday batch carried to next week (#1012): in the taken-off part, no Undo (the row is on
   *  next week's list now). Until the week ends (Friday evening and the weekend) it has Done: it counts
   *  for this week and its copy comes off next week's list (decided 9; Undo through the toast). */
  function carriedRowHTML(r) {
    var w = S.week || {};
    var done = S.canAct && w.week_end && S.today && S.today <= w.week_end
      ? '<button type="button" class="btn btn-ok wk-row-btn wk-carried-done" data-act="done" aria-label="' +
        esc("Done for " + companyName(r)) + '" title="Mark this row done for this week. It comes off next week\'s list.">' +
        icon("check", 18) + '<span class="wk-row-word">Done</span></button>' : "";
    var na = naHTML(r);
    return '<li class="list-row wk-row wk-done-row is-off' + (na ? " has-na" : "") + '" data-task="' + esc(r.id) + '" data-status="carried">' +
      BD.avatarHTML(companyName(r), "", "off") +
      coWhoHTML(r) +
      '<span class="wk-outcome">Carried to next week</span>' + done + na + "</li>";
  }

  function doneHTML(p, st) {
    var finished = st === "finished";
    // Taken off: the rows carried to next week (#1012) first, then the ones taken off with Custom cadence
    // or because their company was archived (#1017; those stay "Archived", never "not reached").
    var isArch = function (r) { return r.taken_off === "archived"; };
    var off = p.carried.concat(finished ? p.off.filter(isArch) : p.off);
    var notReached = finished ? p.off.filter(function (r) { return !isArch(r); }) : [];
    if (!p.done.length && !off.length && !notReached.length) return "";
    var openNow = S.doneOpen == null ? !isPhone() : S.doneOpen;
    var cheer = p.done.length ? "Nice. " + p.done.length + " done." : "";
    var body = "";
    if (p.done.length || off.length) {
      body = '<div class="card card-flush">' +
        (p.done.length ? '<ul class="list wk-list">' + p.done.map(doneRowHTML).join("") + "</ul>" : "") +
        (off.length ? '<p class="wk-sublabel">Taken off this week</p><ul class="list wk-list">' +
          off.map(function (r) { return isCarried(r) ? carriedRowHTML(r) : offRowHTML(r); }).join("") + "</ul>" : "") +
        "</div>";
    }
    var reached = "";
    if (notReached.length) {
      reached = '<p class="wk-notreached">' + esc(notReached.length + " not reached this week. They go back on the list and can come up again.") +
        ' <button type="button" class="btn-link" data-act="show-names" aria-expanded="' + S.showNames + '">' + (S.showNames ? "Hide names" : "Show names") + "</button></p>" +
        (S.showNames ? '<ul class="wk-names">' + notReached.map(function (r) {
          return '<li data-task="' + esc(r.id) + '" data-status="snoozed">' + esc(companyName(r)) + "</li>";
        }).join("") + "</ul>" : "");
    }
    return '<section class="section wk-done" id="wk-done" aria-labelledby="wk-done-h">' +
      '<div class="section-head wk-done-head"><h2 class="section-title" id="wk-done-h">Done this week</h2>' +
      (cheer ? '<span class="wk-cheer">' + icon("check-circle", 18) + esc(cheer) + "</span>" : "") +
      (body ? '<button type="button" class="btn-link wk-done-hide" data-act="toggle-done" aria-expanded="' + openNow + '" aria-controls="wk-done-body">' +
        (openNow ? "Hide" : "Show") + "</button>" : "") + "</div>" +
      (body ? '<button type="button" class="card wk-done-toggle" data-act="toggle-done" aria-expanded="' + openNow + '" aria-controls="wk-done-body">' +
        '<span class="wk-done-ico">' + icon("check", 18) + "</span>" +
        '<span class="who"><span class="who-name wk-done-cheer">' + esc(cheer || "Done this week") + "</span>" +
        (cheer ? '<span class="who-sub">Done this week</span>' : "") + "</span>" + icon(openNow ? "chev-up" : "chev-down", 20) + "</button>" : "") +
      (body ? '<div class="wk-done-body" id="wk-done-body"' + (openNow ? "" : " hidden") + ">" + body + "</div>" : "") +
      reached + "</section>";
  }

  function previewHTML() {
    var nw = S.nextWeek;
    if (!S.preview || !nw) return "";
    var tasks = {};
    (nw.tasks || []).forEach(function (t) { tasks[t.id] = t; });
    return '<section class="section wk-preview" id="wk-preview" aria-labelledby="wk-preview-h">' +
      '<div class="section-head"><h2 class="section-title" id="wk-preview-h" tabindex="-1">Next week\'s 10</h2>' +
      '<span class="section-meta">Calls open on Monday.</span></div>' +
      '<div class="card card-flush"><ul class="list wk-list">' + rowsOf(nw).map(function (r) { return rowHTML(r, { preview: true, tasks: tasks }); }).join("") +
      "</ul></div></section>";
  }

  var DAY_WORD = { monday: "Monday", tuesday: "Tuesday", wednesday: "Wednesday", thursday: "Thursday",
                   friday: "Friday", saturday: "Saturday", sunday: "Sunday" };

  /** When the Friday worker makes the next list: settings.weekly.run_day and run_hour, the ones it
   *  runs on (bd/weekly_worker.py). Friday at 4 PM, the default, until the settings answer. */
  function nextListWords() {
    var w = (S.settings && S.settings.weekly) || {};
    var day = DAY_WORD[String(w.run_day || "").toLowerCase()] || "Friday";
    var hour = Number(w.run_hour);
    if (w.run_hour == null || w.run_hour === "" || !(hour >= 0 && hour <= 23) || Math.floor(hour) !== hour) hour = 16;
    return "The next list arrives " + day + " at " + (hour % 12 === 0 ? 12 : hour % 12) + (hour < 12 ? " AM." : " PM.");
  }

  function emptyHTML() {
    var run = S.canRun ? '<button type="button" class="btn" data-act="run-weekly">' + icon("refresh", 18) + "Make this week's list now</button>" : "";
    var more = S.canAct ? '<button type="button" class="btn" id="ten-more-btn" data-act="ten-more">' + icon("plus", 18) + "Give me another</button>" : "";
    return '<div class="card empty wk-empty"><div class="empty-ico">' + icon("calendar", 22) + "</div>" +
      '<p class="empty-title">Nothing on the list this week.</p>' +
      '<p class="empty-text">' + esc(nextListWords()) + "</p>" +
      (more || run ? '<div class="wrap-row wk-empty-acts">' + more + run + "</div>" : "") +
      (S.moreMsg ? '<p class="wk-ten-msg" role="status">' + esc(S.moreMsg) + "</p>" : "") + "</div>";
  }

  /** Where focus is inside the lists, as a selector that finds the same control after a repaint
   *  (a row's button by its row and person, or an id). */
  function focusKey() {
    var a = document.activeElement;
    if (!a || !main.contains(a) || a === main) return null;
    // A call to check (#1099): its line's button, or a button in its open box, by the call and the button.
    var chk = a.closest("[data-check-call]");
    if (chk) {
      var named = a.getAttribute("data-act") ? '[data-act="' + a.getAttribute("data-act") + '"]'
        : (a.getAttribute("data-chk") ? '[data-chk="' + a.getAttribute("data-chk") + '"]' +
          (a.getAttribute("data-part") ? '[data-part="' + a.getAttribute("data-part") + '"]' : "") : null);
      return named ? '[data-check-call="' + chk.getAttribute("data-check-call") + '"] ' + named : null;
    }
    var host = a.closest("[data-task]"), act = a.getAttribute("data-act"), who = a.closest("[data-person]");
    // A person's primary star (#1015) goes by whose it is: marking can move its person to the row's
    // front, and under Next up out of "Also at" into the name line (or back).
    if (host && a.hasAttribute("data-contact-primary")) {
      return '[data-task="' + host.getAttribute("data-task") + '"] [data-contact-primary="' + a.getAttribute("data-contact-primary") + '"]';
    }
    if (host && act) {
      return '[data-task="' + host.getAttribute("data-task") + '"] ' +
        (who ? '[data-person="' + who.getAttribute("data-person") + '"] ' : "") + '[data-act="' + act + '"]';
    }
    if (a.id) return "#" + a.id;
    if (act) return '[data-act="' + act + '"]';
    return null;
  }

  function renderMain() {
    if (!S.week) return;
    var key = focusKey();
    paintMain();
    if (key && !main.contains(document.activeElement)) focusLater(key);
  }

  function paintMain() {
    var p = parts(), st = weekState(p);
    var h = "";
    if (st === "empty") {
      h = emptyHTML();
    } else {
      h += st === "normal" ? nextHTML(p.next) : endHTML(st, p);
      h += dueHTML(p);
      h += restHTML(p);
      h += extrasHTML(p);
      h += trayBannerHTML();
      h += doneHTML(p, st);
      h += previewHTML();
    }
    listsEl.innerHTML = h;
    finishEl.innerHTML = st === "normal" ? '<div class="section wk-finish">' + tenMoreHTML("Adds one company. Your 10 stay as they are.") + "</div>" : "";
  }

  function renderTray() {
    if (!S.week) return;
    var show = S.canSend && rowsOf(S.week).length > 0;
    trayEl.hidden = !show;
    layoutEl.classList.toggle("wk-solo", !show);
    if (!show) { trayEl.innerHTML = ""; return; }
    var head = function (n) {
      return '<div class="section-head wk-tray-head"><h2 class="section-title" id="wk-tray-h">Next steps to confirm</h2>' +
        (n ? '<span class="count count-warn">' + n + '<span class="sr-only"> to confirm</span></span>' : "") + "</div>";
    };
    if (!trayReady()) {
      trayEl.innerHTML = head(0) + '<div class="card wk-tray-wait"><div class="skeleton wk-skel-line"></div><div class="skeleton wk-skel-line"></div></div>';
      return;
    }
    var items = trayItems();
    if (!items.length) {
      S.trayOpen = null;
      trayEl.innerHTML = head(0) + '<p class="wk-tray-empty" role="status">' + icon("check-circle", 18) + "All next steps are confirmed.</p>";
      return;
    }
    if (S.trayOpen != null && !items.some(function (it) { return it.cid === S.trayOpen; })) S.trayOpen = null;
    var shown = S.trayAll ? items : items.slice(0, 3);
    var li = shown.map(function (it) {
      var c = it.contact;
      var openIt = S.trayOpen === it.cid;
      var bodyId = "wk-tray-b-" + it.cid;
      var confirm = it.rec && !openIt
        ? '<button type="button" class="btn wk-tray-confirm" data-act="tray-confirm" data-rec="' + esc(it.rec.id) + '" data-contact="' + esc(it.cid) + '"' +
          ' aria-label="' + esc("Confirm: " + it.rec.action + ", " + BD.fmtDay(it.rec.due_date, S.today)) + '">Confirm</button>' : "";
      return '<li class="wk-tray-item' + (openIt ? " is-open" : "") + '" data-contact="' + esc(it.cid) + '">' +
        '<div class="wk-tray-row"><button type="button" class="wk-tray-line" data-act="tray-open" data-contact="' + esc(it.cid) + '"' +
        ' aria-expanded="' + openIt + '" aria-controls="' + bodyId + '">' + BD.avatarHTML(c.name || "", "sm") +
        '<span class="who"><span class="who-name">' + esc(c.name) + "</span>" +
        '<span class="who-sub">' + esc(traySub(it)) + "</span></span>" + icon(openIt ? "chev-up" : "chev-down", 18) + "</button>" +
        confirm + "</div>" + (openIt ? '<div class="wk-tray-body" id="' + bodyId + '"></div>' : "") + "</li>";
    }).join("");
    var more = !S.trayAll && items.length > 3
      ? '<button type="button" class="btn-link wk-tray-more" data-act="tray-more">' + esc("Show " + (items.length - 3) + " more") + "</button>" : "";
    trayEl.innerHTML = head(items.length) + '<div class="card card-flush"><ul class="wk-tray-list">' + li + "</ul></div>" + more;
    if (S.trayOpen != null) {
      var it = items.filter(function (x) { return x.cid === S.trayOpen; })[0];
      var body = trayEl.querySelector("#wk-tray-b-" + it.cid);
      if (body) window.BDCall.decide(body, decideOpts(it));
    }
  }

  /** Beside Next up the tray is never taller than it (bd.css: it scrolls inside, so the lists under it
   *  never move): an item opened near its foot is scrolled up into the tray's view, as much of it as fits. */
  function revealInTray(el) {
    if (!el || trayEl.scrollHeight <= trayEl.clientHeight + 1) return;
    var t = trayEl.getBoundingClientRect(), b = el.getBoundingClientRect();
    if (b.bottom > t.bottom) trayEl.scrollTop += Math.min(b.bottom - t.bottom, b.top - t.top);
  }

  function decideOpts(it) {
    return {
      contact: it.contact, recommendation: it.rec, missed: it.missed, interaction: it.interaction,
      aiEnabled: S.ai, canSend: S.canSend,
      onChange: function () { afterTrayChange(it.cid); },
    };
  }

  function afterTrayChange(cid) {
    var token = S.loadToken;
    loadDetails([cid], true).then(function () {
      if (token !== S.loadToken) return;
      renderMain();
      renderTray();
    });
  }

  function renderAll() {
    renderHead();
    renderSummary();
    renderBanner();
    renderChecks();
    renderMain();
    renderTray();
    if (S.bannerLostFocus) {
      S.bannerLostFocus = false;
      var a = document.activeElement;
      if (!a || a === document.body || !document.contains(a)) focusShown([]);
    }
    maybeNextWeek();
  }

  // ── Calls to check (#1099) ─────────────────────────────────────────────────────────────────
  function checkCalls() { return (S.week && S.week.calls_to_check) || []; }

  function checkCallOf(id) { return checkCalls().filter(function (i) { return i.id === id; })[0] || null; }

  /** May this person Accept or edit the call? The server's word (check.can_check), never worked out here. */
  function mayCheck(i) { return !!(i && i.check && i.check.can_check); }

  /** Is Claude's summary (and so its step) still to come: the first one, a Redo summary, or a transcript not made
   *  yet? Then the line has no one-click Accept: accepting a call nobody has read would let Claude's step reach the
   *  contact unchecked once it lands (Q1, Q2). The box keeps its Accept, in case Claude never answers. */
  function summaryPending(i) {
    var c = (i && i.check) || {};
    return !!(c.summary_coming || c.redoing || (i && !i.transcript && i.recording && !i.recording.transcribed_at));
  }

  /** The line's one-click Accept is on show (closed line, a summary to check, and the viewer may check it). */
  function lineAccepts(i) { return mayCheck(i) && S.checkOpen !== i.id && !summaryPending(i); }

  function hideChecks() {
    stopCheckWatch();
    S.checkOpen = null;
    S.checkBox = null;
    layoutEl.classList.remove("wk-has-checks");
    if (!checksEl) return;
    checksEl.hidden = true;
    checksEl.innerHTML = "";
  }

  /** One call's line: the contact (to their contact page), the company, the day, the summary's first line; then
   *  Accept and Open for whoever may check it. */
  function checkLineHTML(i) {
    var c = i.contact || {}, co = c.company || {};
    var href = contactHref(c), open = S.checkOpen === i.id, bodyId = "wk-chk-b-" + i.id;
    var day = window.BDCheck.dayWord(i.occurred_at, S.today);
    var name = esc(c.name || "");
    var acts = "";
    if (mayCheck(i)) {
      // While Claude's summary is still to come there is nothing to check yet: no one-click Accept (see summaryPending).
      var accept = !lineAccepts(i) ? "" : '<button type="button" class="btn wk-chk-accept" data-act="chk-accept" aria-label="' +
        esc((day === "Today" ? "Accept today's call with " : "Accept the call on " + day + " with ") + (c.name || "this contact")) + '">Accept</button>';
      // aria-controls only while the box is drawn: a closed line has no box to name.
      acts = '<div class="wk-chk-acts">' + accept +
        '<button type="button" class="btn btn-secondary wk-chk-open" data-act="chk-open" aria-expanded="' + open + '"' +
        (open ? ' aria-controls="' + bodyId + '"' : "") + ' aria-label="' + esc((open ? "Close the call with " : "Open the call with ") + (c.name || "this contact")) + '">' +
        icon(open ? "chev-up" : "chev-down", 18) + (open ? "Close" : "Open") + "</button></div>";
    }
    return '<div class="wk-chk-row"><div class="wk-chk-main"><p class="wk-chk-who">' +
      (href ? '<a href="' + esc(href) + '">' + name + "</a>" : name) +
      (co.name ? '<span class="wk-chk-co">' + esc(co.name) + "</span>" : "") + "</p>" +
      '<p class="wk-chk-line">' + (day ? '<span class="wk-chk-day">' + esc(day) + "</span>" : "") +
      '<span class="wk-chk-sum" data-chk-line>' + esc(window.BDCheck.firstLine(i)) + "</span></p></div>" + acts + "</div>";
  }

  /** The section, drawn from the week's calls_to_check. The open box is kept as it is (the same element, so its
   *  transcript stays open and focus stays inside) while it is being edited or waits on the server, or when its
   *  call has not changed; the other lines are drawn again around it, so Accept on another line takes that line off
   *  at once. Focus on a line's button goes back to the same button (or the same line's other one) after the
   *  redraw. Hidden when there is nothing to check. */
  function renderChecks() {
    if (!checksEl) return;
    var list = checkCalls();
    if (!S.week || S.chooser || !list.length) { hideChecks(); return; }
    if (S.checkOpen != null && !checkCallOf(S.checkOpen)) S.checkOpen = null;
    var kept = null, keptBox = S.checkBox;
    if (keptBox && S.checkOpen != null &&
        (keptBox.editing() || JSON.stringify(keptBox.interaction()) === JSON.stringify(checkCallOf(S.checkOpen)))) {
      kept = checksEl.querySelector("#wk-chk-b-" + S.checkOpen);
    }
    var hadFocus = !!(kept && kept.contains(document.activeElement)), focused = hadFocus ? document.activeElement : null;
    var lineKey = !hadFocus && checksEl.contains(document.activeElement) ? focusKey() : null;
    var lineOf = lineKey ? document.activeElement.closest("[data-check-call]") : null;
    var owner = S.week.owner, meId = S.me && S.me.user && S.me.user.id;
    var others = owner && owner.id !== meId ? '<p class="wk-chk-sub">Waiting for ' + esc(owner.name || "its salesperson") + " to check.</p>" : "";
    checksEl.innerHTML = '<div class="section-head"><h2 class="section-title" id="wk-checks-h">Calls to check</h2>' +
      '<span class="count count-warn">' + list.length + '<span class="sr-only"> to check</span></span></div>' + others +
      '<div class="card card-flush"><ul class="list wk-chk-list">' + list.map(function (i) {
        var open = S.checkOpen === i.id && mayCheck(i);
        return '<li class="wk-chk-item' + (open ? " is-open" : "") + '" data-check-call="' + esc(i.id) + '">' + checkLineHTML(i) +
          (open ? '<div class="wk-chk-body" id="wk-chk-b-' + esc(i.id) + '"></div>' : "") + "</li>";
      }).join("") + "</ul></div>";
    checksEl.hidden = false;
    layoutEl.classList.add("wk-has-checks");
    S.checkBox = null;
    var openCall = checkCallOf(S.checkOpen);
    var body = openCall ? checksEl.querySelector("#wk-chk-b-" + openCall.id) : null;
    if (body && kept) {
      body.parentNode.replaceChild(kept, body);
      S.checkBox = keptBox;
      if (focused && document.activeElement !== focused) { try { focused.focus({ preventScroll: true }); } catch (e) { focused.focus(); } }
    } else if (body) {
      S.checkBox = window.BDCheck.box(body, openCall, checkBoxOpts(openCall.id));
    }
    if (lineKey) {
      var a = document.activeElement;
      if (!a || a === document.body || !document.contains(a)) {
        var sameLine = lineOf ? '[data-check-call="' + lineOf.getAttribute("data-check-call") + '"] ' : null;
        focusLater(lineKey);
        if (sameLine && !checksEl.contains(document.activeElement)) focusLater(sameLine + '[data-act="chk-open"]');
      }
    }
    watchChecks();
  }

  function checkBoxOpts(id) {
    return {
      me: S.me && S.me.user, today: S.today,
      onAccepted: function (ans) { checkAccepted(id, ans); },
      onSaved: function (i) { checkSaved(i); },
      onStale: function () { rereadChecks(); },
    };
  }

  /** An edit or Redo summary in the open box went through: the call is the server's now. Its line follows in place;
   *  the box keeps its focus. */
  function checkSaved(i) {
    var list = checkCalls();
    for (var n = 0; n < list.length; n++) if (list[n].id === i.id) list[n] = i;
    var li = checksEl && checksEl.querySelector('[data-check-call="' + i.id + '"] .wk-chk-row');
    if (li) li.outerHTML = checkLineHTML(i);
    watchChecks(true);
  }

  /** Open or close a call's check box in place (one at a time); focus stays on the same button. */
  function openCheck(btn) {
    var id = Number(btn.closest("[data-check-call]").getAttribute("data-check-call"));
    if (S.checkBox && S.checkBox.editing() && S.checkOpen !== id) {
      toast("Save or cancel the open edit first.", { kind: "info" });
      return;
    }
    S.checkOpen = S.checkOpen === id ? null : id;
    S.checkBox = null;
    renderChecks();
    focusLater('[data-check-call="' + id + '"] [data-act="chk-open"]');
  }

  /** Accept from a line: one click, no confirm, the same route and body as the contact page's (the step the call
   *  holds, as this page has it). A 409 (the call changed meanwhile) reads the week again. */
  function acceptCheck(btn) {
    var id = Number(btn.closest("[data-check-call]").getAttribute("data-check-call"));
    var i = checkCallOf(id);
    if (!i || btn.disabled) return;
    var held = i.check && i.check.held_step;
    BD.setBusy(btn, true);
    S.busy++;
    BDApi.post(BDApi.path("interactions", id, "accept"), { held_step_id: held ? held.id : null }).then(function (ans) {
      S.busy--;
      checkAccepted(id, ans);
    }, function (e) {
      S.busy--;
      BD.setBusy(btn, false);
      fail(e);
      if (e && e.status === 409) rereadChecks();
    });
  }

  /** The call is checked: it leaves the list at once and focus goes to the next line (else the one before, else
   *  the week), then the week is read again (Accept can put a next step on the contact). */
  function checkAccepted(id, ans) {
    var list = checkCalls(), at = -1;
    for (var n = 0; n < list.length; n++) if (list[n].id === id) at = n;
    if (at >= 0) list.splice(at, 1);
    if (S.checkOpen === id) { S.checkOpen = null; S.checkBox = null; }
    renderChecks();
    var next = list[at] || list[at - 1];
    var cid = ans && ans.interaction && ans.interaction.contact_id;
    if (next) focusLater('[data-check-call="' + next.id + '"] [data-act="' + (lineAccepts(next) ? "chk-accept" : "chk-open") + '"]');
    else focusShown([]);
    toast(window.BDCheck.acceptedWords(ans), { kind: "ok" });
    refreshAll(cid != null ? [cid] : [], true);
  }

  /** The week again (a 409 from a call that changed, or Claude's new summary landing), with focus kept. */
  function rereadChecks() {
    var keep = focusKey();
    return refreshAll([], true).then(function () { refocusKey(keep); });
  }

  // While a listed call's summary is still to come (the first one, or a Redo summary, #1098), read the week again
  // every few seconds for about five minutes, then once a minute (Claude's retry waits). A new set of such calls
  // starts the count again. The timer is for the week on show: it stops when the list hides, when another person's
  // week is picked, and while the tab is hidden (showing it again reads the week, which arms it again). A read never
  // redraws while an action waits on the server, nor while the page chooses whose week to show.
  var CHECK_POLL_MS = 8000, CHECK_POLLS = 40;
  var CHECK_SLOW_MS = 60000, CHECK_SLOW_POLLS = 45;
  var checkWatch = { timer: null, left: CHECK_POLLS, slow: CHECK_SLOW_POLLS, ids: "", owner: null };

  function stopCheckWatch() {
    if (checkWatch.timer) { clearTimeout(checkWatch.timer); checkWatch.timer = null; }
  }

  function weekOwnerId() { return (S.week && S.week.owner && S.week.owner.id) || null; }

  function watchChecks(fresh) {
    var ids = checkCalls().filter(summaryPending).map(function (i) { return i.id; }).join(",");
    if (fresh || ids !== checkWatch.ids || weekOwnerId() !== checkWatch.owner) {
      checkWatch.left = CHECK_POLLS; checkWatch.slow = CHECK_SLOW_POLLS;
    }
    checkWatch.ids = ids;
    checkWatch.owner = weekOwnerId();
    if (checkWatch.timer || !ids || document.hidden || (checkWatch.left <= 0 && checkWatch.slow <= 0)) return;
    var owner = checkWatch.owner;
    checkWatch.timer = setTimeout(function () {
      checkWatch.timer = null;
      if (document.hidden || !S.week || S.chooser || weekOwnerId() !== owner) return;
      if (checkWatch.left > 0) checkWatch.left -= 1; else checkWatch.slow -= 1;
      if (S.busy) { watchChecks(); return; }        // an action is on its way: it reads the week itself; try later
      rereadChecks().then(function () { watchChecks(); });
    }, checkWatch.left > 0 ? CHECK_POLL_MS : CHECK_SLOW_MS);
  }

  // ── actions ──────────────────────────────────────────────────────────────────────────────

  /** What a task button answered (the row's first task: done, snooze and reopen act on the whole
   *  row), on the row. */
  function applyRow(r, x) {
    if (!r || !x) return;
    if (x.status) r.status = x.status;
    if ("done_at" in x) r.done_at = x.done_at;
    if ("done_by_name" in x) r.done_by_name = x.done_by_name;
    if ("snoozed_until" in x) r.snoozed_until = x.snoozed_until;
    // Custom cadence (#1107): the row reads "Back the week of <date>" at once; Undo (reopen) clears it.
    if ("custom_cadence" in x) {
      r.taken_off = x.status === "snoozed" && x.custom_cadence ? "custom_cadence" : (x.status === "snoozed" ? r.taken_off : null);
      r.return_week = x.status === "snoozed" && x.custom_cadence ? x.snoozed_until : null;
    }
    // "Due now" follows the change at once (the next refresh brings the server's own number).
    if (S.week && typeof S.week.due_count === "number" && isMaint(r)) {
      S.week.due_count = rowsOf(S.week).filter(function (y) { return isMaint(y) && isOpen(y); }).length;
    }
  }

  /** Mark a person on a row as a Primary contact, or unmark them (#1015). Marking one never unmarks
   *  another. Every row of that company, this week's and next week's, shows it and orders its people again
   *  at once (BDCore.leadFirst: the row's first line, its Call and Next up's Call dial the best-scoring
   *  primary); then the week is read again, as the server's order is the truth. Focus stays on that
   *  person's star. */
  function togglePrimary(r, btn) {
    var co = r.company || {};
    var pid = Number(btn.getAttribute("data-contact-primary"));
    var p = (r.people || []).filter(function (x) { return x.id === pid; })[0];
    if (!p) return;
    var on = !p.primary;
    var sel = '#main [data-task="' + r.id + '"] [data-contact-primary="' + pid + '"]';
    var refocus = function () {
      var a = document.activeElement;
      if (a && a !== document.body && document.contains(a)) return;
      focusLater($(sel) ? sel : ($("#wk-t-" + r.id) ? "#wk-t-" + r.id : "#wk-next"));
    };
    BD.setBusy(btn, true);
    BD.setPrimary(pid, on).then(function (res) {
      [S.week, S.nextWeek].forEach(function (w) {
        rowsOf(w).forEach(function (x) {
          if (!x.company || x.company.id !== co.id) return;
          (x.people || []).forEach(function (y) { if (y.id === pid) y.primary = !!res.primary; });
          if (window.BDCore) x.people = window.BDCore.leadFirst(x.people, x.category === "maintenance");
        });
      });
      renderMain();
      focusLater(sel);
      refocus();
      var words = BD.primaryWords(p.name, companyName(r), !!res.primary);
      toast(words, { kind: "ok" });
      BD.announce(words);
      return refreshAll().then(refocus, refocus);
    }, function (e) {
      BD.setBusy(btn, false);
      fail(e);
    });
  }

  /** Take deleted people (and, for an account, every row of it) off this week's and next week's lists at
   *  once, and a row nobody is left on; the week read again after it brings the server's own rows. */
  function dropFromWeek(companyId, personIds) {
    var without = function (x) {
      return Object.assign({}, x, { people: (x.people || []).filter(function (y) { return personIds.indexOf(y.id) === -1; }) });
    };
    var left = function (x) { return !(companyId != null && x.company && x.company.id === companyId) && x.people.length > 0; };
    [S.week, S.nextWeek].forEach(function (w) {
      if (w && w.rows) w.rows = w.rows.map(without).filter(left);
    });
    if (S.week) setWeek(S.week);
  }

  /** Where focus goes once the rows of account `companyId` are gone (#904), read before they go: the
   *  next row on show after them, else the one before them, else Next up; never <body>. */
  function focusAfterCompany(companyId) {
    var toggles = Array.prototype.filter.call(document.querySelectorAll("#lists .wk-co-toggle"), function (n) {
      return n.getClientRects().length > 0;
    });
    var mine = function (n) { var x = rowOf(n); return !!(x && x.company && x.company.id === companyId); };
    var at = toggles.map(mine), first = at.indexOf(true), last = at.lastIndexOf(true);
    var after = last < 0 ? toggles[0] : toggles.slice(last + 1).filter(function (n) { return !mine(n); })[0];
    var before = first < 0 ? null : toggles.slice(0, first).filter(function (n) { return !mine(n); }).pop();
    return [after, before].filter(Boolean).map(function (n) { return "#" + n.id; }).concat(["#wk-next"]);
  }

  /** Delete a person on a row for good (#904, #853's rule and words): ask first; Cancel changes nothing. */
  function deletePerson(r, btn) {
    var host = btn.closest("[data-person]");
    var pid = host ? Number(host.getAttribute("data-person")) : NaN;
    var p = (r.people || []).filter(function (x) { return x.id === pid; })[0];
    if (!p) return;
    BD.confirmDeleteContact(p.name).then(function (yes) {
      if (!yes) return;
      BD.setBusy(btn, true);
      BD.deleteContact(pid).then(function () {
        dropFromWeek(null, [pid]);
        renderAll();
        focusShown(["#wk-t-" + r.id, '#wk-next[data-task="' + r.id + '"]']);
        var words = p.name + " was deleted for good.";
        toast(words, { kind: "ok" });
        BD.announce(words);
        return refreshAll();
      }, function (e) {
        BD.setBusy(btn, false);
        fail(e);
        return null;
      });
    });
  }

  /** Delete row `r`'s account and everyone at it for good (#904): the dialog names them all, from the
   *  server; Cancel sends nothing; the delete carries how many it named and who they were. */
  function deleteCompany(r, btn) {
    var co = r.company || {};
    if (btn) BD.setBusy(btn, true);
    BD.companyPeople(co.id).then(function (res) {
      if (btn) BD.setBusy(btn, false);
      var people = res.people || [];
      var name = (res.company && res.company.name) || companyName(r);
      var merged = (res.merged || []).map(function (x) { return x.name; });
      return BD.confirmDeleteCompany(name, people.map(function (x) { return x.name; }), merged).then(function (yes) {
        if (!yes) return null;
        if (btn) BD.setBusy(btn, true);
        var gone = function () {
          var next = focusAfterCompany(co.id);
          dropFromWeek(co.id, people.map(function (x) { return x.id; }));
          renderAll();
          focusShown(next);
          var words = people.length ? name + " and " + BD.plural(people.length, "person", "people") + " were deleted for good."
            : name + " was deleted for good.";
          toast(words, { kind: "ok" });
          BD.announce(words);
          return refreshAll();
        };
        return BD.deleteCompany(co.id, res).then(gone, function (e) {
          if (e && e.status === 404) return gone();            // somebody else deleted it first
          if (btn) BD.setBusy(btn, false);
          fail(e);
          return refreshAll();
        });
      });
    }, function (e) {
      if (btn) BD.setBusy(btn, false);
      fail(e);
    });
  }

  function rowOf(el) {
    var host = el && el.closest ? el.closest("[data-task]") : null;
    return host ? S.byId[Number(host.getAttribute("data-task"))] || null : null;
  }

  function idsOf(r) { return (r.people || []).map(function (p) { return p.id; }); }

  function focusLater(sel) {
    var n = sel ? $(sel) : null;
    if (n) { try { n.focus({ preventScroll: true }); } catch (e) { n.focus(); } }
  }

  /** Open or close a row in place: the same toggle keeps focus and says open or closed
   *  (aria-expanded), and the people are shown or hidden. */
  function toggleRow(btn) {
    var r = rowOf(btn);
    if (!r) return;
    var on = !S.open[r.id];
    if (on) S.open[r.id] = true; else delete S.open[r.id];
    btn.setAttribute("aria-expanded", String(on));
    var li = btn.closest("[data-task]");
    if (li) li.classList.toggle("is-open", on);
    var body = document.getElementById("wk-p-" + r.id);
    if (body) body.hidden = !on;
  }

  /** Open the after-a-call sheet for a person on a row: "call" (from a Call link), "meeting",
   *  "message" (an email or text, either way: #867) or
   *  "nrp". It logs on THAT person; the row's task goes with it (not the right person names them). */
  function openCall(r, p, mode) {
    if (!S.canAct || !window.BDCall || !p) return;
    var c = p === firstOf(r) ? contactFor(r) : asContact(r, p);
    var t = S.taskById[r.id] || { id: r.id };
    if (mode === "call") BD.store.set(CALL_KEY, { contact_id: c.id, task_id: r.id, at: Date.now() }, { session: true });
    window.BDCall.open({
      contact: c, task: t, mode: mode, startedAt: mode === "call" ? BD.bizNowISO() : null,
      aiEnabled: S.ai, canSend: S.canSend, noAnswerPopup: true,
      returnFocus: function () { return callFocusTarget(r); },
      onChange: function (ev) { onCallChange(r, c, ev); },
    });
  }

  /** The first of `sels` that is on show (a hidden Undo in the closed Done section on a phone is
   *  not), else the next thing on show: Next up's Call, any Call, the Done toggle, the heading. */
  function shownTarget(sels) {
    var shown = function (sel) {
      return Array.prototype.filter.call(document.querySelectorAll(sel), function (n) { return n.getClientRects().length > 0; })[0] || null;
    };
    var all = sels.concat(['#wk-next [data-act="call"]', '#lists [data-act="call"]', ".wk-done-toggle"]);
    for (var i = 0; i < all.length; i++) {
      var n = shown(all[i]);
      if (n) return n;
    }
    return $("main h1");
  }

  /** Focus the first of `sels` on show (shownTarget), so focus never drops to <body> after a redraw. */
  function focusShown(sels) {
    var n = shownTarget(sels);
    if (!n) return;
    if (n.tagName === "H1" && !n.hasAttribute("tabindex")) n.setAttribute("tabindex", "-1");
    try { n.focus({ preventScroll: true }); } catch (e) { n.focus(); }
  }

  /** Where focus goes when the call sheet closes after a save redrew the row it was opened from:
   *  the row's Undo, else its Call, else shownTarget's next thing on show. */
  function callFocusTarget(r) {
    return shownTarget(['[data-task="' + r.id + '"] [data-act="reopen"]', '[data-task="' + r.id + '"] [data-act="call"]']);
  }

  var callSeq = 0;                                     // the latest after-a-call event, so an older one never opens the email

  function onCallChange(r, c, ev) {
    BD.store.del(CALL_KEY, { session: true });
    var res = ev && ev.result, closed = !!ev && ev.type === "closed";
    if (!res) {                                       // closed with nothing sent: nothing changed
      if (closed) naTakePending();
      return;
    }
    var na = noAnswerFor(ev), seq = ++callSeq;
    // A logged call leaves the row open (#1011): the refresh brings its people's new facts.
    refreshAll([c.id]).then(function () {
      // The No-answer email this entry made due opens once the after-a-call box has closed (#990), as the
      // sheet's latest answer has it (changed to Answered meanwhile, there is none).
      if (na && seq === callSeq && !window.BDCall.isOpen()) { naPending = null; openNoAnswer(r, na); return; }
      if (closed && seq === callSeq && naTakePending()) return;
      // The redraw replaced the focused element: put focus back on the row, not on <body>.
      var a = document.activeElement;
      if (window.BDCall.isOpen() || (a && a !== document.body && document.contains(a))) return;
      var n = callFocusTarget(r);
      if (n) {
        if (n.tagName === "H1" && !n.hasAttribute("tabindex")) n.setAttribute("tabindex", "-1");
        try { n.focus({ preventScroll: true }); } catch (e) { n.focus(); }
      }
    });
  }

  // ── The No-answer email (#990, spec #988) ─────────────────────────────────────────────────────
  // A call nobody answered or a voicemail we left, at a BD account, makes the company's No-answer email
  // due (NoAnswer, docs/bd/api-contract.md). The after-a-call sheet hands it over (ev.noAnswer, with the
  // saved entry's id): when it is due, it is mine (for_me: the contact's owner alone), and the entry just
  // logged is the try that made it due, the draft pop-up (BDDraft) opens by itself, already written, once
  // the sheet has closed, and once per email on this page. Saving it leaves the row open; its Saved view
  // offers "Mark <Company> Done", the row's own Done, never pressed for the person.
  var naOpened = {}, naAsking = {};
  /** An email that was to open by itself while a call box was open (back from Google with a dialled call
   *  not yet saved): it opens once that box closes, unless something opened meanwhile. */
  var naPending = null;

  /** The No-answer email an after-a-call event should open, or null. */
  function noAnswerFor(ev) {
    var na = ev && ev.noAnswer;
    if (!na || na.state !== "due" || !naWritable(na) || ev.iid == null || na.id !== ev.iid) return null;
    return naOpened[na.id] ? null : na;
  }

  /** The pop-up for `na` on row `r`: opened by itself (`byButton` false: once per email on this page, after
   *  a call box or on load) or by the row's Write the email (`byButton`: any time, on the words kept in this
   *  tab when it was closed unsaved). `keepToasts`: back from Google, where the only toast is the Gmail result
   *  ("Gmail connected."), which the person must still read; every other opening clears the toasts first. */
  function openNoAnswer(r, na, byButton, keepToasts) {
    if (!window.BDDraft || window.BDDraft.isOpen() || naAsking[na.id] || (!byButton && naOpened[na.id])) return;
    naAsking[na.id] = true;
    var to = na.to || {};
    var btnSel = '[data-task="' + r.id + '"] [data-act="na-write"]';
    var home = function () { return byButton ? shownTarget([btnSel, '[data-task="' + r.id + '"] [data-act="call"]']) : callFocusTarget(r); };
    BD.gmail.status().then(function (g) {
      delete naAsking[na.id];
      // Something else opened meanwhile: not marked opened, so the next closed call box tries again.
      if ((!byButton && naOpened[na.id]) || window.BDDraft.isOpen() || window.BDCall.isOpen()) {
        if (!byButton && !naOpened[na.id] && window.BDCall.isOpen()) naPending = na.id;
        return;
      }
      if (naPending === na.id) naPending = null;
      naOpened[na.id] = true;
      // The call box's toast ("...waits in Next steps", Show the sheet) would sit over the pop-up's buttons.
      if (!keepToasts) BD.clearToasts();
      window.BDDraft.open({
        key: "noanswer:" + na.id,
        title: "No-answer email to " + (BD.firstName(to) || "them"),
        from: g && g.connected && g.email ? g.email : "",
        to: { name: to.name, email: to.email },
        source: null,
        waitText: "Claude is writing the email...",
        preview: function () { return BDApi.post("/api/bd/no-answer-emails/preview", { contact_id: na.contact_id }); },
        save: function (w) {
          return BDApi.post("/api/bd/no-answer-emails", { contact_id: na.contact_id, subject: w.subject, body: w.body });
        },
        // Connect Gmail from a refused save comes back here with the pop-up open again (naResume).
        connectTo: naReturnTo(na),
        auto: !byButton,
        returnFocus: home,
        refocus: function () { focusShown([btnSel, '[data-task="' + r.id + '"] [data-act="call"]']); },
        saved: function () { return refreshAll([na.contact_id]); },
        savedAction: function (ans) {
          var row = ans && ans.row;
          if (!row || row.status !== "open" || row.task_id == null) return null;
          var name = (row.company && row.company.name) || companyName(r);
          return {
            label: "Mark " + name + " Done",
            run: function () {
              return BDApi.post(BDApi.path("tasks", row.task_id, "done")).then(function () {
                toast(name + " is done.", { kind: "ok" });
                refreshAll([]);
              });
            },
          };
        },
        gmailRefused: function () { BD.gmail.status(true).then(function (gs) { if (gs) BD.gmail.set(gs); }); },
        addressChanged: function () { refreshAll([na.contact_id]); },
        companyRefused: function (e) { fail(e); refreshAll([]); },
      });
    });
  }

  /** This Week again, with the email that opens once Google sends the person back (?noanswer=<id>). */
  function naReturnTo(na) {
    return "/bd/?" + (S.owner != null ? "owner=" + encodeURIComponent(S.owner) + "&" : "") + "noanswer=" + encodeURIComponent(na.id);
  }

  /** The rows in the order the page lists them: Next up, Due now, the rest of the 10, the extra companies,
   *  then the ones done, carried and taken off. */
  function listOrder() {
    var p = parts();
    return [p.next].concat(p.due, p.rest, p.openExtra.filter(function (r) { return r !== p.next; }), p.done, p.carried, p.off)
      .filter(Boolean);
  }

  /** The row (in list order) whose due email is `id`, with that email, or null. */
  function naRowOf(id) {
    var rows = listOrder();
    for (var i = 0; i < rows.length; i++) {
      var na = naDue(rows[i]);
      if (na && String(na.id) === String(id)) return { r: rows[i], na: na };
    }
    return null;
  }

  /** Write the email (the row's button): the pop-up again, on the words typed in this tab if it was
   *  closed unsaved. */
  function writeNoAnswer(r) {
    var na = naDue(r);
    if (na && naWritable(na)) openNoAnswer(r, na, true);
  }

  /** Connect Gmail / Reconnect Gmail (the row's button): Google, then back to This Week with the pop-up open. */
  function connectNoAnswer(r, btn) {
    var na = naDue(r);
    if (!na) return;
    BD.setBusy(btn, true);
    BD.gmail.connect(naReturnTo(na)).then(null, function (e) { BD.setBusy(btn, false); fail(e); });
  }

  /** Confirm the email first (an Unconfirmed email, #1068): the email's confirm box, as on the contact page.
   *  Confirmed, the week is read again and the button reads Write the email, with no page reload. */
  function confirmNoAnswer(r, btn) {
    var na = naDue(r), c = na && naPerson(r, na);
    if (!c || !c.unconfirmed_email) return;
    var back = '[data-task="' + r.id + '"] [data-act="na-write"]';
    BD.unconfirmed.open(btn, {
      kind: "email", mark: c.unconfirmed_email, name: c.name, canAct: mayConfirmValue(c), contactId: c.id, value: c.email,
      done: function (res, act) {
        refreshAll([c.id]).then(function () { focusShown([back, '[data-task="' + r.id + '"] [data-act="toggle"]']); });
        BD.unconfirmed.settled("email", act, res);
      },
      stale: function (e) { BD.unconfirmed.close(false); fail(e); refreshAll([c.id]); },
    });
  }

  /** Back from Google with ?noanswer=<id>: once connected, that email's pop-up opens again (its words kept
   *  in this tab). The address forgets it either way. True when it was there. */
  function naResume() {
    var id = BD.qs("noanswer");
    if (!id) return false;
    try {
      var q = new URLSearchParams(location.search);
      q.delete("noanswer");
      var rest = q.toString();
      history.replaceState(history.state, "", location.pathname + (rest ? "?" + rest : "") + (location.hash || ""));
    } catch (e) { /* the address keeps it */ }
    if (BD.gmail.takeReturn() !== "connected") return true;
    var hit = naRowOf(id);
    if (hit && naWritable(hit.na)) openNoAnswer(hit.r, hit.na, false, true);
    return true;
  }

  /** The email that waited for a call box to close (naPending): its pop-up now, when it is still mine to
   *  write and nothing else is open. True when it opens. */
  function naTakePending() {
    var id = naPending;
    naPending = null;
    if (id == null || naOpened[id] || window.BDCall.isOpen() || window.BDDraft.isOpen()) return false;
    var hit = naRowOf(id);
    if (!hit || !naWritable(hit.na)) return false;
    openNoAnswer(hit.r, hit.na, false);
    return true;
  }

  /** On load: the first row in list order with an email due for me that was never shown opens its pop-up
   *  by itself, once. Never over a call box or another pop-up. */
  function naAutoOpen() {
    if (!S.canAct || !window.BDDraft || window.BDDraft.isOpen() || (window.BDCall && window.BDCall.isOpen())) return;
    var rows = listOrder();
    for (var i = 0; i < rows.length; i++) {
      var na = naDue(rows[i]);
      if (na && na.shown !== true && !naOpened[na.id] && naWritable(na)) { openNoAnswer(rows[i], na, false); return; }
    }
  }

  /** Back from the phone app (or a reload) with a dialled call not saved: the sheet again. */
  function maybeReopenCall() {
    if (!S.canAct || !window.BDCall || window.BDCall.isOpen()) return;
    var rec = BD.store.get(CALL_KEY, { session: true });
    if (!rec) return;
    var r = S.byId[rec.task_id];
    var p = r ? (r.people || []).filter(function (x) { return x.id === rec.contact_id; })[0] : null;
    if (!r || !p || r.status !== "open" || !(Date.now() - Number(rec.at) < CALL_KEEP_MS)) {
      BD.store.del(CALL_KEY, { session: true });
      return;
    }
    openCall(r, p, "call");
  }

  function doDone(r, btn) {
    run(btn, function () { return BDApi.post(BDApi.path("tasks", r.id, "done")); }).then(function (res) {
      if (!res) return;
      applyRow(r, res.task);
      renderAll();
      focusShown(['[data-task="' + r.id + '"] [data-act="reopen"]']);
      toast("Done. Nothing logged.", { action: { label: "Undo", onClick: function () { doReopen(r, null); } } });
      refreshAll(idsOf(r));
    });
  }

  /** Custom cadence (#1107): the picker first (BD.customCadence, named for the company), then the whole row
   *  comes off this week with the return week it named. Cancel changes nothing. */
  function doSnooze(r, btn) {
    var name = companyName(r);
    BD.customCadence({ company: name, rowWeek: S.week && S.week.week_start, today: S.today }).then(function (pick) {
      if (!pick) return;
      run(btn, function () {
        return BDApi.post(BDApi.path("tasks", r.id, "snooze"), { return_week: pick.return_week });
      }).then(function (res) {
        if (!res) return;
        var task = res.task || {};
        if (res.return_week && !task.snoozed_until) task.snoozed_until = res.return_week;
        applyRow(r, task);
        S.offNow[r.id] = true;
        renderAll();
        // Next up's Call, else the row's own Undo under "Taken off this week" (the company line has no
        // Call, so a closed list has none to fall back on), else the next thing on show.
        focusShown(['#wk-next [data-act="call"]', '[data-task="' + r.id + '"] [data-act="reopen"]']);
        var week = r.return_week || res.return_week || pick.week;
        var said = name + " is off this week's list. " + (week ? BD.backWords(week, S.today) + "." : "");
        toast(said, { action: { label: "Undo", onClick: function () { doReopen(r, null); } } });
        refreshAll(idsOf(r));
      });
    });
  }

  function doReopen(r, btn) {
    run(btn, function () { return BDApi.post(BDApi.path("tasks", r.id, "reopen")); }).then(function (res) {
      if (!res) return;
      applyRow(r, res.task);
      delete S.offNow[r.id];
      renderAll();
      focusShown(['[data-task="' + r.id + '"] [data-act="call"]', '[data-task="' + r.id + '"] [data-act="toggle"]']);
      // Undo between the Friday batch and Monday puts the row on next week's list (#1012).
      BD.announce(companyName(r) + (isCarried(r) ? " is back on next week's list." : " is back on the list."));
      refreshAll([]);
    });
  }

  /** Give me another (#1016): one company a press. The toast names it (the answer's task_id, so a row
   *  another press added meanwhile is never named instead) and focus stays on the button, so pressing
   *  again needs no Tab or scroll back to it. Each press closes the last press's toast, so a phone's
   *  stack of two never covers the button (nor, on the 409, the sentence under it). */
  var anotherToast = null;
  function anotherSays(msg) {
    if (anotherToast) anotherToast();
    anotherToast = toast(msg, { kind: "ok" });
  }

  function tenMore(btn) {
    var w = S.week;
    var body = w.owner && w.owner.id != null ? { owner: w.owner.id } : {};
    if (btn.classList.contains("is-busy")) return;
    btn.classList.add("is-busy"); btn.setAttribute("aria-busy", "true");
    BDApi.post("/api/bd/week/ten-more", body).then(function (r) {
      S.moreMsg = "";
      setWeek(r.week);
      S.nextWeek = undefined;
      renderAll();
      focusLater("#ten-more-btn");
      var added = rowsOf(r.week).filter(function (x) { return (x.task_ids || [x.id]).indexOf(r.task_id) >= 0; })[0];
      if (!added) { anotherSays("Nothing new to add."); return; }
      // After the Friday batch the new row goes straight to next week's list, carried (#1012, decided 9).
      anotherSays(companyName(added) + (isCarried(added) ? " added to next week's list." : " added below."));
    }, function (e) {
      btn.classList.remove("is-busy"); btn.removeAttribute("aria-busy");
      if (e && e.status === 409) {
        if (anotherToast) anotherToast();   // so it never sits over the sentence under the button
        S.moreMsg = e.message || "Everyone on your list is already covered this week.";
        renderMain();
        focusLater("#ten-more-btn");
        return;
      }
      fail(e);
    });
  }

  function runWeekly(btn) {
    var w = S.week;
    var body = { week_start: w.week_start };
    if (w.owner && w.owner.id != null) body.owner = w.owner.id;
    run(btn, function () { return BDApi.post("/api/bd/admin/weekly/run", body); }).then(function (r) {
      if (!r) return;
      return loadWeek().then(function () {
        renderAll();
        toast("This week's list is ready.", { kind: "ok" });
        return loadDetails(wantedIds()).then(function () { renderMain(); renderTray(); });
      });
    });
  }

  function trayConfirm(btn) {
    var rid = Number(btn.getAttribute("data-rec"));
    var cid = Number(btn.getAttribute("data-contact"));
    var d = S.details[cid] || {};
    var rec = d.pending && d.pending.id === rid ? d.pending : null;
    run(btn, function () { return BDApi.post(BDApi.path("recommendations", rid, "confirm"), {}); }).then(function (r) {
      if (!r) return;
      var saved = (r && r.recommendation) || rec || {};
      toast("Next step saved: " + (saved.action || (rec && rec.action) || "") + ", " + BD.fmtDay(saved.due_date || (rec && rec.due_date), S.today) + ".", { kind: "ok" });
      if (S.details[cid]) S.details[cid].pending = null;
      renderMain();
      renderTray();
      focusLater("#wk-tray-h");
      afterTrayChange(cid);
    });
  }

  /** The phone's "N next steps to confirm" banner opens a sheet of the items; one opens the call
   *  sheet in decide mode. */
  function openTraySheet() {
    var items = trayItems();
    if (!items.length) return;
    var el = document.createElement("div");
    el.className = "sheet wk-traysheet";
    el.setAttribute("aria-labelledby", "wk-traysheet-h");
    el.innerHTML = '<div class="sheet-grab" aria-hidden="true"></div>' +
      '<div class="sheet-head"><h2 class="sheet-title" id="wk-traysheet-h">Next steps to confirm</h2>' +
      '<button type="button" class="btn btn-icon" data-act="close" aria-label="Close">' + icon("x", 20) + "</button></div>" +
      '<div class="sheet-body"><ul class="wk-traysheet-list">' + items.map(function (it) {
        return '<li><button type="button" class="wk-tray-line wk-traysheet-item" data-pick="' + esc(it.cid) + '">' +
          BD.avatarHTML(it.contact.name || "", "sm") +
          '<span class="who"><span class="who-name">' + esc(it.contact.name) + "</span>" +
          '<span class="who-sub">' + esc(traySub(it)) + "</span></span>" + icon("chev-right", 18) + "</button></li>";
      }).join("") + "</ul></div>";
    var picked = null;
    el.addEventListener("click", function (e) {
      var b = e.target.closest ? e.target.closest("[data-pick], [data-act]") : null;
      if (!b) return;
      if (b.hasAttribute("data-pick")) {
        picked = Number(b.getAttribute("data-pick"));
        BD.sheet.close(el, "pick");
      } else if (b.getAttribute("data-act") === "close") BD.sheet.close(el, "close");
    });
    document.body.appendChild(el);
    BD.sheet.open(el, {
      onClose: function () {
        setTimeout(function () { if (el.parentNode) el.parentNode.removeChild(el); }, 240);
        if (picked == null) return;
        var it = items.filter(function (x) { return x.cid === picked; })[0];
        if (!it) return;
        window.BDCall.open({
          contact: it.contact, task: S.taskById[it.row.id] || { id: it.row.id }, mode: "decide", recommendation: it.rec, missed: it.missed,
          interaction: it.interaction, aiEnabled: S.ai, canSend: S.canSend,
          onChange: function () { afterTrayChange(it.cid); },
        });
      },
    });
  }

  /** The More menu. A row's (or Next up's): Custom cadence and Done for the whole row, maintenance
   *  included (#1011), and the person to call first's own choices (named when the row has more than one
   *  person). A person's, inside an opened row: their own choices only. */
  function menuItems(r, where, p) {
    var items = [];
    var who = where === "person" ? p : firstOf(r);
    var named = where !== "person" && (r.people || []).length > 1 ? BD.firstName(who) : "";
    if (where !== "person" && (where === "row" || isPhone())) items.push({ act: "snooze", label: "Custom cadence", icon: "clock" });
    if (who) {
      items.push({ act: "log-meeting", label: named ? "Log a meeting with " + named : "Log a meeting", icon: "users" });
      // An email or text, either way (#867): one the person sent us moves the row's Last connection.
      items.push({ act: "log-message", label: named ? "Log an email or text with " + named : "Log an email or text", icon: "mail" });
      if (!who.not_right_person) items.push({ act: "nrp", label: named ? named + " is not the right person" : "Not the right person", icon: "user-x" });
    }
    if (where !== "person") items.push({ act: "done", label: "Done", icon: "check" });
    if (who && contactHref(who)) {
      items.push({ act: "open", label: named ? "Open " + named + "'s contact" : "Open contact", icon: "arrow-right", href: contactHref(who) });
    }
    // Last, in red (#904): the whole account and everyone at it, for its owner and the BD admins.
    if (where !== "person" && mayDeleteCompany(r)) {
      items.push({ act: "delete-company", label: "Delete " + companyName(r) + "…", icon: "trash", danger: true });
    }
    return items;
  }

  // ── events (one set, on the page) ────────────────────────────────────────────────────────

  main.addEventListener("click", function (e) {
    var target = e.target;
    if (!target.closest) return;
    if (target.closest("[data-call-root]") || target.closest(".menu")) return;   // BDCall's own, and the menu's
    // An Unconfirmed phone's warning sign (#1067): its confirm box, never the row's toggle.
    var sign = target.closest("button.unc-sign");
    if (sign && main.contains(sign)) { openUnconfirmed(sign); return; }
    var btn = target.closest("[data-act]");
    if (!btn || !main.contains(btn)) {
      // A click anywhere else on a row's head (its reason, its pills) opens or closes it too.
      var head = target.closest(".wk-co-head");
      var tg = head && !target.closest("a, button") ? head.querySelector('[data-act="toggle"]') : null;
      if (tg) toggleRow(tg);
      return;
    }
    var act = btn.getAttribute("data-act");
    var r = rowOf(btn);

    if (act === "chk-accept") return acceptCheck(btn);       // Calls to check (#1099): checkCall's own rule
    if (act === "chk-open") return openCheck(btn);
    if (act === "toggle") return toggleRow(btn);
    if (act === "show-due") return showDue();         // focus only: every viewer of a list has it
    if (act === "call") {                         // a real tel: link: no preventDefault
      if (!r) return;
      var callee = personOf(btn, r);
      // The Call recorder's intent (#846), for a person who calls; the dialling is not touched.
      if (S.canAct && callee) BD.recorder.called(callee.id, (btn.getAttribute("href") || "").replace(/^tel:/, ""));
      // Recorder on: it records and files the call, so there is nothing to fill in after it (Hanz,
      // 2026-12-01). Off, or no recorder: the after-a-call sheet, to log it by hand as before.
      if (S.canAct && BD.recorder.state() === "on") {
        BD.toast("Recording this call. It shows up here when you hang up.", { kind: "info" });
        if (callee) waitForRecorder(callee.id);         // read the week again until the recorder files it (#993)
        return;
      }
      openCall(r, callee, "call");
      return;
    }
    if (act === "ten-more") return tenMore(btn);
    if (act === "run-weekly") return runWeekly(btn);
    if (act === "toggle-done") {
      var openNow = S.doneOpen == null ? !isPhone() : S.doneOpen;
      S.doneOpen = !openNow;
      renderMain();
      focusLater(isPhone() ? ".wk-done-toggle" : ".wk-done-hide");
      return;
    }
    if (act === "next-week") {
      S.preview = !S.preview;
      renderMain();
      focusLater(S.preview ? "#wk-preview-h" : '[data-act="next-week"]');
      return;
    }
    if (act === "show-names") { S.showNames = !S.showNames; renderMain(); focusLater('[data-act="show-names"]'); return; }
    if (act === "tray-open") {
      var cid = Number(btn.getAttribute("data-contact"));
      S.trayOpen = S.trayOpen === cid ? null : cid;
      renderTray();
      if (S.trayOpen === cid) revealInTray(trayEl.querySelector('.wk-tray-item[data-contact="' + cid + '"]'));
      focusLater('.wk-tray-line[data-contact="' + cid + '"]');
      return;
    }
    if (act === "tray-confirm") return trayConfirm(btn);
    if (act === "tray-more") { S.trayAll = true; renderTray(); focusLater(".wk-tray-item:nth-child(4) .wk-tray-line"); return; }
    if (act === "tray-sheet") return openTraySheet();
    if (!r || !S.canAct) return;
    if (act === "primary-person") return togglePrimary(r, btn);
    if (act === "na-write") return writeNoAnswer(r);
    if (act === "na-connect") return connectNoAnswer(r, btn);
    if (act === "na-confirm") return confirmNoAnswer(r, btn);
    if (act === "delete-person") return deletePerson(r, btn);
    if (act === "delete-company") return deleteCompany(r, btn);
    if (act === "more") {
      var inPerson = btn.closest("[data-person]");
      BD.menu(btn, menuItems(r, inPerson ? "person" : (btn.closest("#wk-next") ? "next" : "row"), personOf(btn, r)));
      return;
    }
    if (act === "snooze") return doSnooze(r, btn);
    if (act === "done") return doDone(r, btn);
    if (act === "reopen") return doReopen(r, btn);
  });

  // The menu's choices, from BD.menu (dispatched on its anchor: a row, Next up, or a person in one).
  // Heard on the document: when a background refresh redrew the anchor away while the menu was open,
  // BD.menu sends the choice there, and the old anchor still names its row and person.
  document.addEventListener("bd-menu", function (e) {
    var d = e.detail || {};
    var r = rowOf(d.anchor);
    if (!r || !S.canAct) return;
    if (d.act === "snooze") doSnooze(r, null);
    else if (d.act === "done") doDone(r, null);
    else if (d.act === "log-meeting") openCall(r, personOf(d.anchor, r), "meeting");
    else if (d.act === "log-message") openCall(r, personOf(d.anchor, r), "message");
    else if (d.act === "nrp") openCall(r, personOf(d.anchor, r), "nrp");
    else if (d.act === "delete-company") deleteCompany(r, null);
  });

  // Hovering or focusing a company's row rings its dot in the tracker.
  function hot(id) {
    Array.prototype.forEach.call(summaryEl.querySelectorAll(".dot.is-hot"), function (d) { d.classList.remove("is-hot"); });
    if (id == null) return;
    var dot = summaryEl.querySelector('[data-dot-task="' + id + '"]');
    if (dot) dot.classList.add("is-hot");
  }
  function hotFrom(e) {
    var host = e.target.closest ? e.target.closest("[data-task]") : null;
    hot(host ? host.getAttribute("data-task") : null);
  }
  listsEl.addEventListener("mouseover", hotFrom);
  listsEl.addEventListener("focusin", hotFrom);
  listsEl.addEventListener("mouseleave", function () { hot(null); });
  listsEl.addEventListener("focusout", function (e) { if (!listsEl.contains(e.relatedTarget)) hot(null); });

  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState !== "visible") { armRecTimer(); return; }   // hidden: the wait's timer stops
    if (!S.week) return;
    maybeReopenCall();
    // Back on the tab (from the phone app, #993): the week again, so a call the recorder filed meanwhile shows.
    reread().then(armRecTimer);
  });

  // ── Reading the week again (#993, spec #988) ─────────────────────────────────────────────────────────
  // With the recorder on, a Call opens no after-a-call box (Hanz, 2026-12-01): the Call recorder files the call with
  // nobody at this page. So This Week reads the week again each time the tab is shown again, and every
  // REC_WAIT_POLL_MS while a call it started waits for the recorder (recWait), REC_WAIT_SLOW_POLL_MS once it has
  // waited REC_WAIT_SLOW_AFTER_MS (a long call, or a filing that never comes), for at most REC_WAIT_MAX_MS. The wait
  // ends once that person's facts on the week change (the call was filed: a try, a live talk or a connection), or
  // at the cap; a hidden tab stops its timer and coming back starts it again. A read never redraws while an action
  // still waits on the server (S.busy): the next tick tries again. Each read redraws the rows, so a
  // newly due No-answer email shows its Email to write badge, and its pop-up opens by itself if it was never shown
  // (naAutoOpen: once per email, never over a call box or another pop-up). Focus stays where it was.
  var REC_WAIT_POLL_MS = 15000;                  // how often the week is read while a call waits for the recorder
  var REC_WAIT_SLOW_AFTER_MS = 5 * 60 * 1000;    // ... for its first 5 minutes, then
  var REC_WAIT_SLOW_POLL_MS = 60000;             // once a minute
  var REC_WAIT_MAX_MS = 30 * 60 * 1000;          // a call's wait gives up after this; showing the tab still reads it
  var recWait = null;                            // {contactId, since, until, seen}: the call this page started, waiting
  var recTimer = null;

  /** What changes on the week when the recorder files a call to this person: their tries and live talks, and the
   *  company's count, as one string ("" when they are not on the week). */
  function recFacts(contactId) {
    var rows = rowsOf(S.week);
    for (var i = 0; i < rows.length; i++) {
      var p = (rows[i].people || []).filter(function (x) { return x.id === contactId; })[0];
      if (p) return JSON.stringify([p.attempts_since_live, p.last_live_at, p.last_connection_at, rows[i].tries]);
    }
    return "";
  }

  function waitForRecorder(contactId) {
    var now = Date.now();
    recWait = { contactId: contactId, since: now, until: now + REC_WAIT_MAX_MS, seen: recFacts(contactId) };
    armRecTimer();
  }

  /** The wait's next read, while a call waits and the tab is on show; otherwise no timer. */
  function armRecTimer() {
    if (recTimer) { clearTimeout(recTimer); recTimer = null; }
    if (!recWait || document.visibilityState === "hidden") return;
    var now = Date.now();
    if (now > recWait.until) { recWait = null; return; }
    var every = now - recWait.since < REC_WAIT_SLOW_AFTER_MS ? REC_WAIT_POLL_MS : REC_WAIT_SLOW_POLL_MS;
    recTimer = setTimeout(function () { recTimer = null; reread().then(armRecTimer); }, every);
  }

  /** The week again, with focus kept on the same control, then the waiting call checked and a never-shown email
   *  opened once. Never while the page is choosing whose week to show, nor while an action waits on the server
   *  (S.busy): a redraw would swap in its button without the busy state, and the action would then change a row
   *  object no longer on show. The action reads the week itself once it is answered. */
  function reread() {
    if (!S.week || S.chooser || S.busy) return Promise.resolve();
    var keep = focusKey();
    return refreshAll([], true).then(function (skipped) {
      if (skipped) return;
      if (recWait && recFacts(recWait.contactId) !== recWait.seen) recWait = null;     // the recorder filed it
      refocusKey(keep);
      naAutoOpen();
    });
  }

  /** Put focus back on the control `key` (renderMain's focusKey) names when the redraw dropped it (focus fell to
   *  <body>). */
  function refocusKey(key) {
    var a = document.activeElement;
    if (!key || (a && a !== document.body && document.contains(a))) return;
    var n = document.querySelector(key);
    if (n) { try { n.focus({ preventScroll: true }); } catch (e) { n.focus(); } }
  }

  // ── start ────────────────────────────────────────────────────────────────────────────────

  function showError(e) {
    hideChecks();
    summaryEl.innerHTML = "";
    hideBanner();
    finishEl.innerHTML = "";
    trayEl.hidden = true;
    layoutEl.classList.add("wk-solo");
    if (e && e.status === 403) {
      // The week route refused this role (the assistant is sent home before this runs; this is the
      // net). Trying again can't help: she goes to her own BD home.
      goHome();
      return;
    }
    listsEl.innerHTML = '<div class="error-box" role="alert"><p>' + esc((e && e.message) || "Could not load your week.") + "</p>" +
      '<button type="button" class="btn" id="retry">Try again</button></div>';
    var retry = document.getElementById("retry");
    if (retry) retry.addEventListener("click", start);
  }

  // ── owner picker (manager and admin: "Whose list") ───────────────────────────────────────

  /** Fill the picker with the salespeople (GET /api/users), plus whoever this week belongs to
   *  if that is someone else (an ?owner= link). Shown only to a manager or admin. */
  function fillOwners() {
    if (!S.canPick || !ownerPick) return Promise.resolve();
    return BDApi.get("/api/bd/users").then(function (r) {
      var all = r.items || [];
      var people = BD.withRole(all, ["salesperson"]);
      var cur = S.week && S.week.owner;
      if (cur && !all.some(function (u) { return u.id === cur.id; })) people.push(cur);
      ownerPick.innerHTML = (cur ? "" : '<option value="" disabled selected>Choose someone</option>') +
        people.map(function (u) {
          return '<option value="' + esc(u.id) + '"' + (cur && u.id === cur.id ? " selected" : "") + ">" + esc(u.name) + "</option>";
        }).join("");
      ownerField.hidden = !people.length;
    }, function () { ownerField.hidden = true; });
  }

  /** Keep ?owner= in the address so the view can be shared or reloaded. */
  function rememberOwner() {
    try {
      var q = new URLSearchParams(location.search);
      if (S.owner != null) q.set("owner", S.owner); else q.delete("owner");
      var s = q.toString();
      history.replaceState(null, "", location.pathname + (s ? "?" + s : "") + location.hash);
    } catch (e) { /* the view still changes; only the address does not */ }
  }

  /** A manager or admin has no weekly list of their own, and the page no longer opens on
   *  somebody else's: it greets whoever is signed in and asks whose week to look at. Opening a
   *  link with ?owner= still goes straight to that list. */
  function renderChooser() {
    eyebrowEl.textContent = "This Week";
    greetEl.textContent = BD.greeting(BD.bizNowISO()) + ", " + BD.firstName(S.me && S.me.user);
    subEl.textContent = "Choose whose week to look at.";
    summaryEl.innerHTML = "";
    summaryEl.hidden = true;          // no pace card until there is a week to show
    hideBanner();
    hideChecks();
    finishEl.innerHTML = "";
    trayEl.hidden = true;
    layoutEl.classList.add("wk-solo");
    return BDApi.get("/api/bd/users").then(function (r) {
      var people = (r.items || []).filter(function (u) { return u.role === "salesperson" && u.active !== false; });
      listsEl.innerHTML = people.length
        ? '<div class="section"><h2 class="section-title">Whose week?</h2><div class="wk-choices">' + people.map(function (u) {
            return '<button type="button" class="btn btn-secondary" data-pick="' + esc(u.id) + '">' + esc(u.name) + "</button>";
          }).join("") + "</div></div>"
        : '<div class="panel-info" role="status">' + icon("info", 18) +
          "<span>Nobody has a weekly list yet.</span></div>";
      return fillOwners();
    }, function (e) { listsEl.innerHTML = ""; fail(e); });
  }

  listsEl.addEventListener("click", function (e) {
    var b = e.target.closest && e.target.closest("[data-pick]");
    if (b) pickOwner(Number(b.getAttribute("data-pick")));
  });

  function showLoading() {
    listsEl.innerHTML = '<div class="section" id="loading" aria-hidden="true"><div class="stack-lg">' +
      '<div class="skeleton skeleton-card"></div><div class="skeleton skeleton-card"></div></div></div>';
    finishEl.innerHTML = "";
    hideBanner();                     // the list being loaded draws its own
    hideChecks();                     // ... and its own Calls to check
  }

  /** Show one salesperson's week (the picker and the "Whose week?" buttons both come here). */
  function pickOwner(v) {
    if (!v) return;
    stopCheckWatch();                      // the last person's re-read must not drop this pick's answer
    S.owner = v;
    S.chooser = false;
    summaryEl.hidden = false;
    rememberOwner();
    var token = ++S.loadToken;
    showLoading();
    BDApi.get(weekPath()).then(function (r) {
      if (token !== S.loadToken) return;   // a newer pick is on its way
      setWeek(r.week);
      S.nextWeek = undefined; S.preview = false; S.trayOpen = null; S.moreMsg = "";
      S.dueSaid = null; S.doneSaid = null;   // another list: its first paint is not a change
      if (ownerPick && ownerPick.querySelector('option[value="' + v + '"]')) ownerPick.value = String(v);
      renderAll();
      if (liveEl) liveEl.textContent = "Showing " + ((S.week.owner && S.week.owner.name) || "this") + "'s list.";
      return loadDetails(wantedIds()).then(function () {
        if (token === S.loadToken) { renderMain(); renderTray(); }
      });
    }).catch(showError);
  }

  if (ownerPick) {
    ownerPick.addEventListener("change", function () { pickOwner(Number(ownerPick.value)); });
  }

  /** A role whose BD home is Contacts: sent there, and this page is left out of the history. */
  function goHome() {
    try { window.location.replace(CONTACTS_HOME); } catch (e) { window.location.href = CONTACTS_HOME; }
  }

  /** /api/bd/me did not answer ok (no BD login, a turned-off one, BD off, no network): the
   *  server's own sentence, in TWAuth.bdFailure's words, and no data. */
  function showRefused(res) {
    eyebrowEl.textContent = "This Week";
    greetEl.textContent = "BD CRM";
    subEl.textContent = window.TWAuth.bdFailure(res && res.status, res && res.body).message;
    summaryEl.innerHTML = "";
    summaryEl.hidden = true;
    hideBanner();
    hideChecks();
    listsEl.innerHTML = "";
    finishEl.innerHTML = "";
    trayEl.hidden = true;
    layoutEl.classList.add("wk-solo");
  }

  var STOP = {};     // start() went no further: refused, or sent to the role's home

  function start() {
    var auth = window.TWAuth;
    if (!auth || !auth.ready || typeof auth.bdMe !== "function" || typeof auth.bdFailure !== "function") return;
    auth.ready.then(function () { return auth.bdMe(); }).then(function (res) {
      var ok = res && res.status >= 200 && res.status < 300 && res.body && res.body.ok;
      if (!ok) { showRefused(res); return STOP; }
      var me = res.body;
      if (!(me.can && me.can.week === true)) { goHome(); return STOP; }
      S.me = me;
      S.today = me.today || BD.bizToday();
      if (window.BDCall && typeof window.BDCall.setMe === "function") window.BDCall.setMe(me);
      S.canAct = S.canSend = me.can.send === true;
      // The Call recorder's warning (#846), one line under the header for everyone who calls from here:
      // shown only while their recorder is off (BD.recorder, bd-shared.js).
      if (S.canAct) {
        if (bannerEl) bannerEl.insertAdjacentHTML("afterend", BD.recorder.noteHTML("wk-rec-off"));
        BD.recorder.watch();
      }
      S.canRun = me.can.run_batch === true;
      S.canPick = me.can.pick_owner === true;
      S.can = me.can;                                  // the primary star (#1015): mayMarkPrimary(p)
      // Words that belong to one value (an Unconfirmed phone's "Found on <page>", #1067) show on hover,
      // keyboard focus and tap.
      BD.tips.wire();
      // ai_enabled only shows or hides "Suggest from my note", and the run day and hour only word the
      // empty week: a failure is just "off" and the default. A week drawn before they answer is
      // drawn again.
      BDApi.get("/api/bd/settings").then(function (r) {
        S.settings = (r && r.settings) || null;
        S.ai = !!(S.settings && S.settings.ai_enabled);
        if (S.week) renderMain();
      }, function () {});
      var asked = Number(BD.qs("owner"));
      S.owner = S.canPick && asked > 0 ? asked : null;
      S.chooser = S.canPick && S.owner == null;
      if (S.chooser) return null;
      return loadWeek().catch(function (e) {
        // An ?owner= link to someone who is not there any more, or who has no weekly list (only a
        // salesperson has one): say so and show the default list instead.
        if (!(e && e.status === 404 && S.owner != null)) throw e;
        S.owner = null;
        rememberOwner();
        return loadWeek().then(function (w) {
          toast(((e && e.message) || "That list was not found.") + " Showing " + ((w.owner && w.owner.name) || "the default") + "'s list.");
          return w;
        });
      });
    }).then(function (r) {
      if (r === STOP) return;
      if (S.chooser) return renderChooser();
      renderAll();
      fillOwners();
      var token = S.loadToken;
      return loadDetails(wantedIds()).then(function () {
        if (token !== S.loadToken) return;
        renderMain();
        renderTray();
        maybeReopenCall();
        // The No-answer email (#991): back from Google with ?noanswer=, else the first never shown opens once.
        if (!naResume()) naAutoOpen();
      });
    }).catch(showError);
  }

  start();
})();
