/* One BD contact, /bd/contact.html?id= (optional &from=week) (#808: BD's js/contact.js, moved in as it
 * works today, restyled like the proposal tool by the approved BD mock-up).
 *
 * The redesign (the apply plan, section 2.3; the Contact artboard): a big avatar header with the
 * Log menu and the Email / Text links, then two columns. Main: the "Next step" card (the confirmed
 * step with Call / Change / Clear, a pending suggestion with Confirm / Change / Dismiss (under the
 * person's own step when they set one that is still ahead, the call summary's Option B, #848), the
 * missed-call follow-up, or "No next step yet." with the rule-based "Suggest one"), then History
 * (a note composer and the timeline with icons and "Live talk" pills). Side: This year, Follow-up
 * cadence, Details (one "Edit details" drawer), Others at the company, Archive and Delete for good. On a
 * phone: one column, Details folded, and a sticky bar with Call and Log.
 *
 * Every call entry point opens the one call sheet (bd-call.js, window.BDCall, This Week's). The
 * suggestion panel, the step editor and the follow-up block are BDCall.decide / stepEditor / followup,
 * each drawn into a fresh host inside the card; BDCall toasts what it saved and this page re-reads the
 * contact on every onChange.
 *
 * WHAT CHANGED IN THE MOVE:
 *   - BD's own shell (BDAuth) is gone. The page starts once the tool's shell settles (TWAuth.ready,
 *     which never settles on a page the tool refused, so its refusal card stays) and reads who this is
 *     from TWAuth.bdMe(), the one /api/bd/me answer the sidebar's BD group reads too. A failed answer
 *     is said in TWAuth.bdFailure's words, and the page shows no data.
 *   - WHAT A PERSON MAY DO COMES FROM can (bd/auth.py can()), never from a role name: send (log a
 *     call, meeting or email; Change and Clear the step), edit_contact (Edit details, a note, confirm,
 *     "Not the right person"), archive_company (Archive company and Restore, with the owner rule above), clear_duplicate, add_contact ("Add someone"), cadence (how
 *     often to follow up; a person with cadence and no edit_contact, the manager, gets only that
 *     sheet), manage_entries (delete any logged entry, or fix one somebody else logged) and
 *     delete_contact (Delete for good, with the owner rule below).
 *   - ARCHIVE COMPANY (#1017, GLOSSARY.md "Archived account"). There is no per-person archive: "Archive
 *     company" at the foot of the side column puts the whole company to sleep, for the account's owner or a
 *     BD admin (BD.mayArchiveCompany on can.archive_company and the contact's `account.owner`). It asks
 *     first, naming the company and how many people are there ("Archive <Company>? <N> people. They leave
 *     every list until you restore the company."), with an optional "Why?" (POST
 *     /api/bd/contacts/accounts/{id}/archive). While it is archived every person there reads "<Company> is
 *     archived", with who, when and why, and Restore for the same people; every gate that read the
 *     person's archive (Log only "Add a note", no Record a Call, no Draft email, no Done) reads the
 *     company's, through the contact's archived_at (the view's, the company's since migration 028).
 *   - DELETE FOR GOOD (#853). Next to Archive company, for the person who owns the contact and for the admins
 *     (BD.mayDeleteContact, the route's own rule), archived or not. It asks first
 *     (BD.confirmDeleteContact, as the Contacts page's trash icon does); Cancel changes nothing.
 *     Once deleted the page goes back to Contacts (the company's account opened, when anyone is left
 *     there), which says who was deleted.
 *   - EDIT AND DELETE AN ENTRY. BD's routes let the person who logged an entry change it and a BD
 *     admin change or delete any, but BD's page had no way to. Each logged entry in History now has
 *     Edit (its words) for the person who logged it and for manage_entries, and Delete for
 *     manage_entries.
 *   - BD'S LINKS, NOW THAT CONTACTS HAS MOVED (#810). The company name opens its account on Contacts
 *     (/bd/contacts.html?company=), and Back goes to This Week for a person who came from it
 *     (from=week) and to Contacts otherwise, as BD had them. Another contact and Add contact are /bd/
 *     pages, written through BD.safeHref.
 *   - BD's phone name bar was its own top bar and is gone: the tool's top bar is the only one.
 *     Toasts are BD.toast's; every route is under /api/bd/.
 *
 * PRIMARY CONTACT (#1015). The person's own primary star sits LEFT of their name (BD.primaryHTML, the
 * contact's `primary`, #cd-pstar): a button for whom BD.mayMarkPrimary allows (a BD admin, or the
 * contact's owner: not the account's owner), a plain filled star for anyone else when it is on. While
 * they are primary the header says "Primary contact at <Company>" (#cd-primary). Pressing it marks them
 * (PUT /api/bd/contacts/{id}/primary; an account may have several, so nobody else changes) or unmarks
 * them (DELETE), re-reads the page and keeps focus on the star. Others at the company shows its Primary
 * contacts in gold (ContactCompact.primary).
 *
 * The company in the header line has no star (#1010, 2026-12-15): only the person's own star above.
 *
 * THE CALL RECORDER (#846). The Call button's click also records a call intent (BD.recorder.called:
 * POST /api/bd/contacts/{id}/call-intents) and the Next step card warns "Recorder is off: this call
 * won't be recorded" while the person's recorder is off (GET /api/bd/me/recorder). A recorded call is
 * an ordinary logged call in History, its words under the Transcript toggle and, once Claude has read
 * it (the call summary, #848), its two or three lines on top as the entry's text.
 *
 * CHECK THE CALL (#1096). A Recorded call filed after the release waits for its salesperson's check: to the
 * person who may check it (i.check.can_check: the one who logged it, or a BD admin) its History entry is a
 * check box, "Waiting for you to check", with Claude's Call summary, the next step Claude suggests (held:
 * it goes nowhere until Accept) and Accept (one click, no confirm: POST /api/bd/interactions/{id}/accept).
 * Anyone else sees the call as before.
 *
 * EDIT THE CALL (#1097, GLOSSARY.md "Edited by"). Each part of the check box has an Edit, one part at a time
 * (S.editing = the call, S.editPart = summary | step | transcript): the Call summary and the transcript in a text
 * box (PATCH /api/bd/interactions/{id}), the held step in BDCall's step editor (PATCH {"held_step"}). The
 * transcript sits in the box, under its toggle. On a Recorded call the entry's own Edit (after Accept, or for
 * anyone who may edit it) has the Call summary and the transcript. Saving an edit keeps the call waiting. Once
 * anything was edited, everyone reading the call sees "Edited by <name>" and when, and the first transcript under
 * a First transcript toggle in the transcript.
 *
 * REDO SUMMARY (#1098, GLOSSARY.md "Redo summary"). Once a person fixed the transcript since Claude last wrote the
 * summary (i.check.can_redo: the person who may edit the call), the call has Redo summary: beside Accept in the
 * check box, or under an accepted call. It asks the server to have Claude write the summary and next step again
 * (POST /api/bd/interactions/{id}/redo-summary); the summary worker does it, so the call says "Claude is writing a
 * new summary." (i.check.redoing) until it lands, and has no Accept meanwhile (the server refuses one: nothing new
 * to check yet). While any call on the page says so (pressed here, in another tab, or by someone else) the page
 * reads History again every few seconds for a few minutes, then once a minute for most of an hour (Claude's retry
 * waits), and draws only the entries that changed, never one being edited (watchRedo). The new summary waits for
 * Accept like the first one.
 *
 * RECORD A CALL (#884). Beside Log, for a person with can.send on a contact that is not archived, when
 * the browser can record (window.BDRecord, bd-record.js: the red bar, the leave guard, the upload).
 * A call it filed shows in History as a "Recorded call" until its transcript says how it went (#885),
 * with Play: the audio is fetched with the person's sign-in (BDApi.blob of the address the server
 * gives, i.recording.url) and played from the page in a plain audio player.
 *
 * DRAFT A FOLLOW-UP EMAIL (Gmail follow-up drafts, api-contract.md). Each logged call with words on it
 * (its summary: the call summary, #848, or what the person typed) has "Draft follow-up email" in History,
 * for a person with can.send on a contact that is not archived. It is off, with the reason beside it,
 * when the contact has no email or Gmail drafts are not set up on the server (GET /api/bd/gmail's
 * message). Pressed with no Gmail connected, it asks "Connect your Gmail once" and goes through Google,
 * which sends the browser back here with &draft=<call> so the email opens by itself. Connected, a sheet
 * asks Claude for the email (POST .../gmail-draft/preview), shows Subject and Body to change, and "Save
 * to Gmail drafts" (POST .../gmail-draft) ends on "Saved to your Gmail drafts" with Open in Gmail. The
 * CRM never sends it. The history then shows a quiet "Email drafted" (an event, never a live talk).
 * The header has "Draft email" too (Hanz, 2026-12-08), for the same people, off for the same reasons:
 * the same sheet over the contact routes (POST /api/bd/contacts/{id}/gmail-draft[/preview]), where
 * Claude writes from the newest call with a summary or, with none, a short check-in. Its sheet says which,
 * the save sends that call's id back (or null), and the way back from Google is &draft=contact.
 * When the save is refused because the connection ended, the words typed are kept for this tab
 * (sessionStorage) while the person connects again, and come back in the sheet.
 * The sheet itself is the shared draft pop-up (bd-draft.js, window.BDDraft, #989), which This Week loads
 * too: this page decides whether it may open, hands it the routes above, and puts focus back.
 * CONFIRM THE EMAIL FIRST (#1068, spec #1064 decision 7). While the email is an Unconfirmed email, both
 * buttons stay on but read "Confirm the email first" and open the email's confirm box (BD.unconfirmed)
 * by the button, never the sheet and never Connect Gmail; so does arriving with &draft= (the Contacts
 * page's link, the way back from Google). After Confirmed the page reads the contact again and Draft
 * email works as before. The envelope is hidden and Details' email is text until then (settled question
 * 8); the server refuses a stale page's preview or save the same way, and the page then reads the
 * contact again.
 * AN ARCHIVED ACCOUNT (#1019). No email is written To anyone at a sleeping company: Draft email and Draft
 * follow-up email are gone, and so is the envelope, and Details' email is text. A page drawn before the
 * archive meets the server's 409 "Restore <Company> first." (fields.company): the sheet closes (any words
 * typed are kept for after the restore) and the envelope opens no Gmail window; either way the refusal is a
 * toast and the page reads the contact again, so the archived notice shows with focus on it.
 *
 * EMAIL TO WRITE (#991, spec #988). While the contact's company owes its No-answer email (GET's
 * no_answer_email, state "due"; it stays due after the row was marked Done, until it is saved or they answer),
 * the header says "Email to write", "Email to write (Avery's)" for anyone but its owner, and "To <name>" when it
 * goes To someone else there. This Week's Add an email comes here with &add=email: Details opens and the focus
 * goes to Edit details, READY to press. Nobody searches by hand since #1103 (the Nightly search is the only
 * search), so arriving here never starts a search.
 * THE NO-ANSWER EMAIL FROM THIS PAGE (#992). It works here as on This Week. Its owner (for_me) gets the button
 * its `blocked` names beside "Email to write": Write the email (the pop-up, BDDraft, on the words kept in this
 * tab under the same "noanswer:" key This Week uses), Add an email (Edit details here, or the person's own page
 * with &add=email when the email is To someone else), Confirm the email first (the email's confirm box),
 * Connect Gmail / Reconnect Gmail (Google, then back here with &noanswer=<id>, which opens the pop-up again),
 * or the words "Gmail drafts are not set up on this server yet." Anyone else gets no button. The pop-up opens
 * by itself once the after-a-call box closes when the entry just logged (the Log menu, the Call button, a
 * suggestion, a recorded call) is the Unanswered try that made the email due for me, and on load when an
 * email due for me was never shown (NoAnswer.shown), once. The after-a-call box is opened with noAnswerPopup,
 * so its "Send a follow-up?" card hides while the email is due for that entry, for anyone logging; the page's
 * own missed-call card hides while the company's email is due, for everyone. An "I sent it" email that
 * reaches the count is the round's email (NoAnswer state "saved", kind own_email): nothing opens.
 *
 * FIND EMAIL (#998, spec #947; nightly only since #1103, spec #1102). Nobody searches by hand: the header has no
 * Find button, no "Searching..." state and no line about how a search ended, the box has no Search again,
 * and the page never polls a search. The Nightly search is the only search (its switch is Find email's: the
 * contact's find_email is null with it off, and then there is no box). Details shows a missing email or
 * phone as "None", and Draft email's reason is "Add an email address for <name> in Details first."
 * RESULTS WAITING (#1104, spec #1102 S1). A missing email or phone with a found detail of that kind still to
 * pick (the contact's results_waiting_email / _phone) reads "Found on the web, pick one" instead (BD.waiting:
 * the caution style, the warning icon and words), a link to the box with the focus landing on it; Draft
 * email's reason is then "Pick one of the emails found for <name> in Details first." A BD manager sees the
 * same link, and the box read-only. Picking is the box's Use, which saves a confirmed value.
 * The box of results sits in Details, under Email, once a search has ended or found something: "Check this
 * is the right person before you use it." across the top, then each found detail (the email, the phone
 * shown the way the CRM shows every phone, or the profile link), its source page as a link, and "Found on
 * a page" or "A guess" ("A guess, not found" for an email); every link opens in a new tab and only an
 * http or https link is ever a link. Then "Searched on", or a plain line when nothing was found or the
 * search failed. A BD manager sees the box read-only. The state comes with the contact
 * (GET /api/bd/contacts/{id}'s find_email) and with each Use / Not them answer.
 * USE AND NOT THEM (#999). Under each found detail, for anyone who can edit the contact (never a BD manager,
 * never on an archived contact): "Use this email" / "Use this phone" on an email or a phone (POST .../found-details/
 * {id}/use) writes it into Details, so Draft email comes on with an email, and the history gets "Email found
 * on the web" / "Phone found on the web" with who used it and a link to the page it came from. When Details
 * already holds another value (typed in meanwhile), the server refuses and the page asks "Replace Marisa's
 * email?" and sends it again only on Replace. A used one is marked "Used". "Not them" on any found detail
 * (POST .../not-them) hides it for good and changes nothing on the contact. A found email that belongs to
 * someone else flags the contact as a possible duplicate, as an edit in Details does.
 *
 * A RECORDED CALL'S TRANSCRIPT (#885). Once the call is filed, the page makes the transcript from the recording still
 * in hand (window.BDTranscribe, bd-transcribe.js: Whisper in this browser, with its progress bar) and
 * then opens the after-a-call box on the outcome the recording says (BDCall.open's `recorded`): one
 * click confirms it, another tile changes it. A call whose transcript was not made (it failed, or the
 * tab closed) reads "Transcript not made yet · Make transcript"; Make transcript (for the person who
 * recorded it and the admins) runs it again from the saved audio. The transcript shows as one voice
 * track, marked "Recorded on speaker"; a recording with no speech says so under its No answer.
 * PICK THE OUTCOME (#993, spec #988). Until a transcript decides how a recorded call went, or a person picks it, its
 * No answer is a placeholder and does not count as an Unanswered try (Interaction recording.transcribed_at and
 * outcome_picked_at both null). Under it, for the person who may change the entry, "Not confirmed yet. How did it
 * go?" offers Talked | Voicemail | No answer: one PATCH of the outcome, the person's pick, after which it counts (a
 * No answer or Voicemail) and the No-answer email it makes due for me opens once.
 *
 * Counting rule (api-contract.md): only a live call, a meeting or a hosted event counts. Emails and
 * texts are logged as "Not a live talk". AI and the usual rule only suggest; a person confirms.
 *
 * After every change the page re-reads the contact and its timeline, so what is on screen is what
 * the server holds. Today is /api/bd/me's today (the server's Central date), never the PC clock.
 *
 * CUSTOM CADENCE AND THE RETURN WEEK (#1107, #1108; GLOSSARY.md "Custom cadence", "Return week"). The header's
 * Custom cadence button (bronze, beside Done; it replaced Not this week) opens This Week's picker
 * (BD.customCadence). On an open row this week, for whom the task routes let act on it, it takes the row off
 * as This Week's button does (POST /api/bd/tasks/{id}/snooze); with no open row it sets the company's return
 * week on the contact's owner's list (PUT /api/bd/contacts/accounts/{id}/return-week), for that salesperson
 * or a BD admin (the contact's may_set_return_week), and only while none is set. While one is set (the
 * contact's return_week) a line says "Back on This Week the week of Jan 11." with Change (the same picker)
 * and Clear for those allowed, the line alone for anyone else. Clear reopens nothing. A row taken off reads
 * "Taken off this week. Back the week of <date>." with Undo that week, as before.
 *
 * Routes (all in docs/bd/api-contract.md): GET /api/bd/contacts/{id} and its /interactions,
 * PATCH | DELETE /api/bd/contacts/{id}, POST /api/bd/contacts/{id}/confirm | archive | interactions,
 * PATCH | DELETE /api/bd/interactions/{id}, POST /api/bd/tasks/{id}/done | snooze | reopen,
 * PUT /api/bd/contacts/accounts/{id}/return-week,
 * GET /api/bd/companies (the Edit details company list), GET /api/bd/companies/{id} (Others),
 * GET /api/bd/users, GET /api/bd/settings,
 * POST /api/bd/contacts/{id}/found-details/{id}/use | not-them | confirm-value | remove-value; the call
 * sheet's own (bd-call.js).
 */
(function () {
  "use strict";

  var BD = window.BD, Api = window.BDApi;
  var esc = BD.esc, errText = BD.errText, setBusy = BD.setBusy;
  var TIMELINE_STEP = 20;
  var WIDE = "(min-width: 768px)";

  var IMPORTANCE = [[1, "Normal"], [2, "Important"], [3, "Key account"]];
  /** The value an owner select uses for a workbook person with no login yet (id null). */
  var KEEP = "keep";

  var S = {
    me: null, today: "", settings: null, users: null, companies: null,
    id: "", c: null, task: null, rec: null, missed: null, items: [], others: null,
    shown: TIMELINE_STEP, stepEdit: false, suggest: false, composing: false, asking: null,
    // From /api/bd/me's can (bd/auth.py can()), never worked out from a role name.
    canSend: false,
    canEdit: false,       // edit_contact: Edit details, a note, confirm, "Not the right person"
    account: null,        // GET's `account` (#1017): its id, name, owner, people count and archive
    rw: null,             // GET's `return_week` (#1108): the company's return week on the contact's owner's list
    maySetRw: false,      // GET's `may_set_return_week` (#1108): may set, change or clear it there
    canClearDup: false, canAdd: false, canFreq: false,
    cadenceOnly: false,   // cadence and not edit_contact (the manager): only the cadence sheet
    seeScore: false,      // pick_owner, as on This Week: the week's priority score
    canManage: false,     // manage_entries: delete any logged entry, or fix one somebody else logged
    canWeek: false,       // week: Back to This Week
    can: {},              // /api/bd/me's can, for Delete for good (BD.mayDeleteContact)
    editing: null,        // the id of the logged entry being edited in History, or null
    gmail: null,          // GET /api/bd/gmail's status (can.send only), or null when it was not read
    find: null,           // Find email's state (the contact's find_email), or null with its switch off
    stale: false,         // refresh() read the contact while the person typed: the page waits to redraw (settled)
    audioGone: {},        // recorded calls whose audio the server no longer has (a transcript answered 404)
  };
  var root;

  function $(id) { return document.getElementById(id); }
  function ico(name, size) { return BD.icon(name, size || 18); }
  function first() { return BD.firstName(S.c && S.c.name) || "them"; }
  function setting(key) { return BD.setting(S.settings, key); }
  /** Whose History entry it is (#1174): its own person, who may be someone else at the account. Every
   *  sentence on an entry names them, never the page's person. */
  function personOf(i) { return (i && i.contact) || S.c; }
  function entryFirst(i) { return BD.firstName(personOf(i).name) || "them"; }
  function ownEntry(i) { return Number(personOf(i).id) === Number(S.c.id); }
  /** The Name tag on a History line (#1176, GLOSSARY.md "Name tag"): plain for the page's own person, one
   *  colour for anyone else at the account. */
  function nameTag(i) {
    return '<span class="cd-nametag' + (ownEntry(i) ? "" : " is-other") + '">' +
      esc(personOf(i).name) + "</span>";
  }
  function archived() { return !!(S.c && S.c.archived_at); }
  /** The person's company, from GET's `account` (falls back to the contact's company ref). */
  function companyName() { return (S.account && S.account.name) || (S.c && S.c.company && S.c.company.name) || "this company"; }
  /** May the signed-in person archive or restore this company? The route's own rule (#1017). */
  function mayArchive() { return !!S.account && BD.mayArchiveCompany(S.can, S.me && S.me.user, S.account.owner); }
  /** The Email links: a Gmail new-email window to the address alone, in a new tab, signed in as the
   *  person using the CRM (BD.gmailComposeHref). A stored "?bcc=" or "&body=" never reaches it. With
   *  the person's Gmail connected, a plain click opens a blank draft in their own Gmail instead
   *  (BD.gmail.composeClick, Hanz 2026-12-09); the link stays for a middle click or no script. */
  function mailHref(email) { return BD.gmailComposeHref(email, S.me && S.me.user && S.me.user.email); }
  var NEW_TAB = ' target="_blank" rel="noopener noreferrer"';
  function taskOpen() { return !!(S.task && S.task.status === "open"); }
  /** May the signed-in person act on this week's task (Done, Custom cadence)? The task routes'
   *  rule (_salesperson_task): can.send, then a BD admin on anyone's list, else only the salesperson
   *  whose list it is on (open_task.owner_id). The contact's task can be on someone else's list. */
  function mayActOnTask() {
    if (!S.canSend || !S.task) return false;
    if (S.can && S.can.admin === true) return true;
    var me = S.me && S.me.user;
    return !!me && me.id != null && S.task.owner_id === me.id;
  }
  function wide() { return !!(window.matchMedia && window.matchMedia(WIDE).matches); }
  function fromWeek() { return BD.qs("from") === "week"; }
  // This Week, for a person who came from it (and has one); else Contacts, as BD had it.
  function back() { return fromWeek() && S.canWeek ? { href: "/bd/", label: "This Week" } : { href: "/bd/contacts.html", label: "Contacts" }; }
  /** "Today", or "Tue, Sep 15" ("Mon, Jan 11, 2027" in another year). */
  function dayWord(at) {
    var day = BD.bizDateOf(at);
    if (!day) return "";
    return day === S.today ? "Today" : BD.fmtDay(day, S.today);
  }

  function focusOn() {
    for (var i = 0; i < arguments.length; i++) {
      var el = typeof arguments[i] === "string" ? root.querySelector(arguments[i]) : arguments[i];
      if (!el || el.disabled) continue;
      if (!el.matches("a[href], button, input, select, textarea, [tabindex]")) el.setAttribute("tabindex", "-1");
      try { el.focus({ preventScroll: false }); } catch (e) { el.focus(); }
      return;
    }
  }
  function fail(e) { BD.toast(errText(e), { kind: "error" }); }

  // ── loading ────────────────────────────────────────────────────────────────────────────────
  function fetchContact() {
    return Promise.all([
      Api.get(Api.path("contacts", S.id)),
      Api.get(Api.path("contacts", S.id, "interactions")),
    ]).then(function (r) {
      var d = r[0];
      S.c = d.contact;
      S.account = d.account || null;
      S.task = d.open_task || null;
      S.rw = d.return_week || null;
      S.maySetRw = d.may_set_return_week === true;
      S.rec = d.pending_recommendation || null;
      S.missed = d.missed_call || null;
      S.na = d.no_answer_email || null;           // the company's No-answer email (#991)
      setFind(d.find_email);
      S.items = r[1].items || [];
    });
  }

  function reload() {
    S.stepEdit = false;
    S.suggest = false;
    S.editing = null;
    S.editPart = null;
    S.stale = false;
    return fetchContact().then(render).then(function () { watchRedo(true); });
  }

  /** Is the person in the middle of something on the page that a redraw would throw away: an entry,
   *  the next step or a suggestion being edited, the note box open, or words in any text box? */
  function typing() {
    if (S.editing != null || S.stepEdit || S.suggest || S.composing) return true;
    return Array.prototype.some.call(root.querySelectorAll("textarea, input[type=text], input:not([type])"), function (el) {
      return !!String(el.value || "").trim();
    });
  }

  /** reload(), unless the person is typing (typing()): something they did not start changed the
   *  contact (Record a Call's transcript, the box it opened, #885). Then the contact is read again and
   *  only History's timeline is drawn again (the note box is outside it), or, while an entry is being
   *  edited, just the entries that changed, never that one; the rest of the page waits (S.stale) until
   *  they save, which reloads, or cancel (settled()). */
  function refresh() {
    if (!typing()) return reload();
    var before = {};
    S.items.forEach(function (it) { if (it.interaction) before[it.interaction.id] = JSON.stringify(it.interaction); });
    return fetchContact().then(function () {
      S.stale = true;
      var slot = $("cd-tl-slot");
      if (slot && S.editing == null) { slot.innerHTML = timelineHtml(); return; }
      S.items.forEach(function (it) {
        var i = it.interaction;
        if (!i || i.id === S.editing || before[i.id] === JSON.stringify(i)) return;
        var li = root.querySelector('#cd-history li[data-interaction="' + i.id + '"]');
        if (li) li.outerHTML = interactionItem(i, Number(li.getAttribute("data-row")));
      });
    });
  }

  /** The address changed under the page (#1068: a draft or the envelope was refused for it, e.g. the
   *  Nightly search filled the email after the page was drawn): the contact is read again through
   *  refresh(), so nothing being typed is thrown away, and the header (its Draft email and envelope) is
   *  drawn again even when refresh() left the rest of the page waiting. The header has no text boxes. */
  function addressChanged() {
    return refresh().then(function () {
      var head = root.querySelector(".cd-head");
      if (S.stale && head) head.outerHTML = headHtml(S.c);
    });
  }

  /** The envelope's (or the Details email's) blank draft was refused for the address
   *  (BD.gmail.composeClick closed its tab and said why): nothing was sent, so no "Did you send
   *  something?", and the page catches up, with focus on the header's Draft email (now "Confirm the
   *  email first", or off with its reason). */
  function envelopeRefused() {
    if (S.asking === "email") { S.asking = null; redrawAsk(); }
    addressChanged().then(function () { focusOn('.cd-head [data-act="gmail-draft"]', "#cd-title"); }, fail);
  }

  /** After a cancel: when refresh() left the page waiting and nothing else is being typed, read the
   *  contact again (then `then`) and say so (true); else false, and the caller redraws as usual. */
  function settled(then) {
    if (!S.stale || typing()) return false;
    reload().then(then, fail);
    return true;
  }

  function fetchAll(path) {
    var out = [];
    function next() {
      return Api.get(path + (path.indexOf("?") === -1 ? "?" : "&") + "limit=500&offset=" + out.length).then(function (r) {
        var items = r.items || [];
        out = out.concat(items);
        return (items.length && out.length < (r.total || 0)) ? next() : out;
      });
    }
    return next();
  }

  /** The others at this contact's company (optional: a failure just says so). */
  function loadOthers() {
    var co = S.c && S.c.company;
    if (!co || co.id == null) { S.others = []; return Promise.resolve(); }
    return Api.get(Api.path("companies", co.id)).then(function (r) {
      S.others = (r.contacts || []).filter(function (x) { return String(x.id) !== String(S.c.id); });
    }, function () { S.others = "failed"; });
  }

  // ── header ─────────────────────────────────────────────────────────────────────────────────
  function backHtml() {
    var b = back();
    if (!b) return "";
    return '<a class="back-link cd-back" href="' + esc(b.href) + '">' + ico("arrow-left", 18) + esc(b.label) + "</a>";
  }

  function pillsHtml(c) {
    var out = "";
    var t = S.task;
    if (t && !c.archived_at) {
      if (t.status === "open") out += BD.kindPill(t) + '<span class="pill pill-info">On this week\'s list</span>';
      else if (t.status === "done") out += '<span class="pill pill-ok">' + ico("check", 14) + "Done this week</span>";
    }
    // "Maintenance · due" already says it: only the neutral "Maintenance" status pill is dropped (it would
    // repeat it); a Key account pill still shows.
    var pinned = t && t.status === "open" && t.kind === "maintenance" && !c.archived_at;
    out += BD.statusPill(c, t && t.reasons, !!pinned);
    return out;
  }

  function subHtml(c) {
    // The company opens its account on Contacts (#810), as BD had it; a maintenance person's on the
    // Maintenance tab, since a company can be on both and she is listed only there.
    var to = c.company ? BD.pageHref("/bd/contacts.html?company=", c.company.id,
      c.category === "maintenance" ? "&tab=maintenance" : "") : "";
    var company = c.company
      ? (to ? '<a class="cd-company" href="' + esc(to) + '">' : '<span class="cd-company">') + esc(c.company.name) + (to ? "</a>" : "</span>")
      : "";
    var who = c.title ? esc(c.title) + (company ? " at " + company : "") : company;
    var parts = [];
    if (who) parts.push(who);
    if (c.city) parts.push(esc(c.city));
    return parts.join(" · ") || "No title or company yet";
  }

  /** May the signed-in person mark or unmark this contact as a Primary contact (#1015)? The route's own
   *  rule (BD.mayMarkPrimary: a BD admin, or the contact's owner). */
  function mayMarkPrimary() {
    return !!S.c && BD.mayMarkPrimary(S.can, S.me && S.me.user, S.c.owner);
  }

  function togglePrimary(btn) {
    var c = S.c;
    if (!c) return;
    var on = !c.primary;
    setBusy(btn, true);
    BD.setPrimary(c.id, on).then(function (r) {
      var words = BD.primaryWords(c.name, c.company && c.company.name, !!r.primary);
      var said = function () { focusOn("#cd-pstar", "#cd-title"); BD.toast(words, { kind: "ok" }); BD.announce(words); };
      return reload().then(said, said);
    }, function (e) {
      setBusy(btn, false);
      fail(e);
    });
  }

  /** The Log menu's items, filtered by role (the plan's role matrix). */
  function logItems() {
    var out = [];
    if (archived()) return S.canEdit ? [{ act: "log-note", label: "Add a note", icon: "file" }] : [];
    if (S.canSend) {
      out.push({ act: "log-call", label: "Log a call", icon: "phone" });
      out.push({ act: "log-meeting", label: "Log a meeting", icon: "users" });
      out.push({ act: "log-hosted", label: "Log a hosted event", icon: "flag" });
      out.push({ act: "log-message", label: "Log an email or text", icon: "mail" });
    }
    if (S.canEdit) out.push({ act: "log-note", label: "Add a note", icon: "file" });
    // Custom cadence is the header's own button (#1108, mayCadence), never a second copy in this menu.
    if (S.canEdit) out.push({ act: "nrp", label: "Not the right person", icon: "user-x" });
    return out;
  }

  function logButton(extra) {
    return '<button type="button" class="btn cd-log' + (extra || "") + '" data-act="log-menu" aria-label="Log for ' + esc(S.c.name) + '">' +
      ico("pencil", 18) + "<span>Log</span>" + ico("chev-down", 16) + "</button>";
  }

  /** The one-click Done (Hanz, 2026-12-14: "quick access ... on the individual contact"): while the
   *  company's row is open on this week's list, the same as This Week's Done (POST /tasks/{id}/done,
   *  nothing logged). The same people and rows as Custom cadence, a maintenance row included (#1011:
   *  only Done closes a row; a logged call, meeting, email or text leaves it open). */
  function mayMarkDone() {
    return mayActOnTask() && !archived() && taskOpen();
  }

  /** The header's Custom cadence (#1107, #1108): on an open row for whom the task routes let act on it (a
   *  maintenance row too, #1011), else with no return week set for whom may set one (the contact's
   *  may_set_return_week). Never at an archived company. */
  function mayCadence() {
    if (archived()) return false;
    if (mayActOnTask() && taskOpen()) return true;
    return !S.rw && S.maySetRw;
  }

  function cadenceButton() {
    return '<button type="button" class="btn btn-warn cd-cadence-btn" data-act="snooze" aria-label="' + esc("Custom cadence for " + companyName()) +
      '" title="Pick when the company comes back on This Week. It does not count as done.">' + ico("clock", 18) +
      "<span>Custom cadence</span></button>";
  }

  function doneButton() {
    var co = (S.c.company && S.c.company.name) || S.c.name;
    return '<button type="button" class="btn btn-ok cd-done-btn" data-act="done" aria-label="' + esc("Done for " + co) +
      '" title="Mark this row done for this week. Nothing is logged.">' + ico("check", 18) + "<span>Done</span></button>";
  }

  function headHtml(c) {
    var score = S.seeScore && S.task && S.task.score != null && S.task.kind !== "maintenance" && !c.archived_at
      ? '<p class="cd-score">Priority ' + esc(S.task.score) + " this week</p>" : "";
    var actions = "";
    if (logItems().length) actions += logButton(" hide-phone");
    if (mayCadence()) actions += cadenceButton();
    if (mayMarkDone()) actions += doneButton();
    if (mayRecord()) actions += recordButton();
    if (headDraftShown()) actions += headDraftHtml();
    // An Unconfirmed email has no envelope until somebody confirms it (#1064 settled question 8), and an
    // Archived account none until it is restored (#1019).
    if (c.email && !c.unconfirmed_email && !c.archived_at && mailHref(c.email)) {
      actions += '<a class="btn btn-icon cd-iconbtn" data-act="mail-out" href="' + esc(mailHref(c.email)) + '"' + NEW_TAB + ' aria-label="Email ' + esc(c.name) + ' in Gmail">' + ico("mail", 20) + "</a>";
    }
    var sms = BD.telHref(c).replace(/^tel:/, "");
    if (sms) {
      actions += '<a class="btn btn-icon cd-iconbtn" data-act="sms-out" href="sms:' + esc(sms) + '" aria-label="Text ' + esc(c.name) + '">' + ico("message", 20) + "</a>";
    }
    if (headDraftShown()) actions += headDraftWhyHtml();
    return '<header class="cd-head">' +
      '<div class="cd-who">' + BD.avatarHTML(c.name, "xl") +
      '<div class="cd-id"><div class="cd-name-row">' + BD.primaryHTML(c, mayMarkPrimary() && !archived(), c.company && c.company.name, "cd-pstar") +
      '<h1 class="page-title cd-name" id="cd-title" tabindex="-1">' + esc(c.name) + "</h1>" +
      pillsHtml(c) + "</div>" +
      (c.primary ? '<p class="cd-primary" id="cd-primary">' + ico("star", 16) + "<span>" +
        esc("Primary contact" + (c.company && c.company.name ? " at " + c.company.name : "")) + "</span></p>" : "") +
      '<p class="cd-sub">' + subHtml(c) + "</p>" +
      '<p class="cd-conn" id="cd-conn">' + esc(BD.connWords(c.last_connection_at)) + "</p>" + naHtml(c) + score + "</div></div>" +
      (actions ? '<div class="cd-head-actions">' + actions + "</div>" : "") +
      "</header>";
  }

  // ── Email to write (#991) ──────────────────────────────────────────────────────────────────
  /** "Email to write" while the company's No-answer email is due: whose it is for anyone but its owner, and
   *  who it goes To when that is someone else at the company. "" otherwise. */
  function naHtml(c) {
    var na = naDue();
    if (!na) return "";
    var who = na.for_me === true ? "" : " (" + (BD.firstName(na.owner) || "the owner") + "'s)";
    var to = na.contact_id !== c.id && na.to && na.to.name ? '<span class="cd-na-to">' + esc("To " + na.to.name) + "</span>" : "";
    return '<div class="cd-na" id="cd-na">' + BD.pill("warn", "Email to write" + who, "mail") + to + naActHtml(na, c) + "</div>";
  }

  /** The owner's button for the due email (#992, by its `blocked`), or the words when nothing can be pressed;
   *  "" for anyone else, and at an archived account. */
  function naActHtml(na, c) {
    if (na.for_me !== true || !S.canSend || archived()) return "";
    var to = (na.to && na.to.name) || "them", here = na.contact_id === c.id;
    var b = function (act, cls, glyph, words, label, more) {
      return '<button type="button" class="btn cd-na-btn' + cls + '" data-act="' + act + '" aria-label="' + esc(label) + '"' +
        (more || "") + ">" + ico(glyph, 18) + "<span>" + esc(words) + "</span></button>";
    };
    var a = function (rest, cls, glyph, words, label) {
      return '<a class="btn cd-na-btn' + cls + '" href="' + esc(BD.pageHref("/bd/contact.html?id=", na.contact_id, rest)) +
        '" aria-label="' + esc(label) + '">' + ico(glyph, 18) + "<span>" + esc(words) + "</span></a>";
    };
    switch (na.blocked || null) {
      case null: return b("na-write", " btn-accent", "mail", "Write the email", "Write the email to " + to);
      case "NO_EMAIL": case "BAD_EMAIL":
        return here ? b("na-add", "", "plus", "Add an email", "Add an email for " + to)
          : a("&add=email", "", "plus", "Add an email", "Add an email for " + to);
      case "UNCONFIRMED_EMAIL":
        return here && confirmFirst()
          ? b("na-confirm", " btn-warn", "warning", CONFIRM_FIRST, "Confirm " + to + "'s email first",
            ' aria-haspopup="dialog" aria-expanded="false"')
          : a("", " btn-warn", "warning", CONFIRM_FIRST, "Confirm " + to + "'s email first");
      case "GMAIL_NOT_CONNECTED": return b("na-connect", "", "mail", "Connect Gmail", "Connect Gmail to save the email to " + to);
      case "GMAIL_ENDED": return b("na-connect", "", "mail", "Reconnect Gmail", "Reconnect Gmail to save the email to " + to);
      // The header's Draft email already says Gmail is not set up beside its button: once is enough.
      case "GMAIL_OFF": return headSaysGmailOff() ? "" : '<span class="cd-na-why">' + esc(NA_OFF) + "</span>";
      default: return "";
    }
  }

  /** Arrived from This Week's Add an email (&add=email): Details open and the focus on Edit details, ready to
   *  press. No search starts (#1103: the Nightly search is the only search). The address forgets it. */
  function takeAddEmail() {
    if (BD.qs("add") !== "email") return;
    try {
      var q = new URLSearchParams(location.search);
      q.delete("add");
      history.replaceState(history.state, "", location.pathname + "?" + q.toString() + (location.hash || ""));
    } catch (e) { /* the address keeps it */ }
    focusAddEmail();
  }

  /** Details open and the focus on Edit details (Add an email, here or from This Week): never a search. */
  function focusAddEmail() {
    var fold = $("cd-details-fold");
    if (fold && !fold.open) fold.open = true;
    var target = '#cd-details [data-act="edit"]';
    var el = root.querySelector(target);
    if (el && el.scrollIntoView) el.scrollIntoView({ block: "center" });
    focusOn(target, "#cd-det-h", "#cd-title");
  }

  // ── Record a Call (#884) ───────────────────────────────────────────────────────────────────
  /** A person who logs calls (can.send), on a contact not archived, in a browser that can record. */
  function mayRecord() {
    return S.canSend && !archived() && !!window.BDRecord && window.BDRecord.supported();
  }

  function recordButton() {
    return '<button type="button" class="btn cd-record" data-act="record" aria-label="Record a Call with ' + esc(S.c.name) + '"' +
      (window.BDRecord.active() ? " disabled" : "") + ">" + ico("mic", 18) + "<span>Record a Call</span></button>";
  }

  /** Record a Call: once the call is filed, the page reads the contact again and its History shows it;
   *  then the transcript is made from the recording still in hand (#885). */
  function startRecording() {
    var c = S.c;
    window.BDRecord.start({
      contactId: c.id, name: c.name,
      onFiled: function (i, blob) {
        var busy = typing();
        return refresh().then(function () {
          if (!busy) focusOn("#cd-hist-h");
          if (i && i.id != null && blob) transcribe(i.id, c.name, { blob: blob });
        }, fail);
      },
    });
  }

  /** Make the transcript (BDTranscribe), then read the contact again and open the after-a-call box on
   *  what the recording says. It can finish minutes later, while the person types something else on
   *  the page: refresh() keeps it. A failure has said so in a toast; History offers Make transcript. */
  function transcribe(id, name, from) {
    if (!window.BDTranscribe) return Promise.resolve(null);
    return window.BDTranscribe.run({ interactionId: id, name: name, blob: from.blob, url: from.url }).then(function (answer) {
      if (!answer) return null;
      return refresh().then(function () {
        if (!answer.duplicate && answer.interaction) openRecorded(answer);
      }, fail);
    });
  }

  /** The after-a-call box on a recorded call, its outcome picked as the recording says (#885). It opens
   *  by itself, so on close focus goes back to where the person was, when that is still there. */
  function openRecorded(answer) {
    if (!window.BDCall || typeof window.BDCall.open !== "function") return;
    var was = document.activeElement;
    window.BDCall.open({
      contact: S.c, task: null, recorded: { interaction: answer.interaction, kept: answer.step_before || null },
      aiEnabled: aiEnabled(), canSend: S.canSend, onChange: onCallChange, noAnswerPopup: true, noAnswer: S.na,
      returnFocus: function () {
        return was && was !== document.body && document.contains(was) && root.contains(was) ? was : callFocusTarget();
      },
    });
  }

  /** A transcript started, failed or found the audio gone (BDTranscribe's "bd:transcript"): only the
   *  call's own line under it changes, so nothing typed on the page and nothing focused is touched.
   *  When focus was on that line (Make transcript pressed), it stays on it. "done" is drawn by
   *  transcribe(), which reads the contact again. */
  function onTranscriptState(e) {
    var d = (e && e.detail) || {};
    var id = Number(d.interactionId);
    if (!S.c || d.state === "done") return;
    if (d.state === "gone") S.audioGone[id] = true;
    var slot = root.querySelector('[data-tx-slot="' + id + '"]');
    var i = interactionOf(id);
    if (!slot || !i) return;
    var had = slot.contains(document.activeElement);
    slot.innerHTML = transcriptStateHtml(i);
    if (had) focusOn(slot.querySelector('[data-act="make-transcript"]') || slot.querySelector("[data-tx-state]") || "#cd-hist-h");
  }

  /** Make transcript, on a recorded call whose transcript was not made. */
  function makeTranscript(btn) {
    var id = Number(btn.getAttribute("data-entry"));
    var i = S.items.map(function (it) { return it.interaction; }).filter(function (x) { return x && x.id === id; })[0];
    if (!i || !i.recording || !i.recording.url) return;
    transcribe(id, personOf(i).name, { url: i.recording.url });
  }

  /** May this person make this call's transcript? The one who recorded it, or an admin (the route's rule). */
  function mayTranscribe(i) {
    return S.canSend && mayEditEntry(i);
  }

  /** Under a recorded call: what its transcript says (txStateHtml), then, while its outcome is not confirmed yet,
   *  "How did it go?" (pickHtml, #993). */
  function transcriptStateHtml(i) {
    return txStateHtml(i) + pickHtml(i);
  }

  /** "Not confirmed yet. How did it go?" Talked | Voicemail | No answer, under a Record a Call recording whose
   *  outcome nobody has confirmed (#993, spec #988 story 14): no transcript decided it (recording.transcribed_at)
   *  and nobody picked it (recording.outcome_picked_at), so its No answer is only a placeholder and does not count
   *  as an Unanswered try. For the person who may change the entry (mayTranscribe: the one who recorded it, or a BD
   *  admin, with can.send) on a company that is not archived. A press is the person's pick (pickOutcome). */
  var PICKS = [["answered", "Talked"], ["voicemail", "Voicemail"], ["no_answer", "No answer"]];
  function pickHtml(i) {
    var r = i.recording;
    if (!r || r.transcribed_at || r.outcome_picked_at || i.kind === "note" || !mayTranscribe(i) || archived()) return "";
    var hid = "cd-pick-h-" + i.id;
    return '<div class="cd-tl-pick" data-pick="' + esc(i.id) + '"><p class="cd-tl-pick-q" id="' + esc(hid) + '">' +
      "Not confirmed yet. How did it go?</p>" +
      '<div class="seg cd-pick-seg" role="group" aria-labelledby="' + esc(hid) + '">' +
      PICKS.map(function (p) {
        return '<button type="button" data-act="pick-outcome" data-entry="' + esc(i.id) + '" data-outcome="' + p[0] + '">' +
          esc(p[1]) + "</button>";
      }).join("") + "</div></div>";
  }

  /** The person's pick of how a recorded call went (#993): one PATCH of its outcome, which the server records as a
   *  pick (recordings.mark_picked), so a No answer or Voicemail now counts as an Unanswered try. When that try made
   *  the company's No-answer email due for me, its pop-up opens once, as after the after-a-call box. */
  var PICK_WORDS = { answered: "Talked", voicemail: "Voicemail", no_answer: "No answer" };
  function pickOutcome(btn) {
    var id = Number(btn.getAttribute("data-entry")), outcome = btn.getAttribute("data-outcome");
    if (!PICK_WORDS[outcome]) return;
    setBusy(btn, true);
    Api.patch(Api.path("interactions", id), { kind: "call", outcome: outcome }).then(function (ans) {
      var na = noAnswerFor({ noAnswer: ans && ans.no_answer_email, iid: id });
      return reload().then(function () {
        focusOn('[data-act="play"][data-entry="' + id + '"]', '#cd-history li[data-interaction="' + id + '"]', "#cd-hist-h");
        BD.toast("Saved: " + PICK_WORDS[outcome] + ".", { kind: "ok" });
        if (na) openNoAnswer(na, false);
      });
    }, function (e) { setBusy(btn, false); fail(e); });
  }

  /** Under a recorded call: "Transcript not made yet · Make transcript", "Making the transcript…" while
   *  it is made, "No speech in the recording." once it was made with nothing in it, or, when the
   *  server no longer has the audio (the 90-day cleanup, or a file lost), that no transcript can be made. */
  function txStateHtml(i) {
    var r = i.recording;
    if (!r || i.kind === "note") return "";
    if (r.transcribed_at) {
      return i.transcript ? "" : '<p class="cd-tl-note" data-tx-none>No speech in the recording.</p>';
    }
    if (window.BDTranscribe && window.BDTranscribe.working(i.id)) {
      return '<p class="cd-tl-txstate" data-tx-state>Making the transcript…</p>';
    }
    if (!r.url || S.audioGone[i.id]) {
      return '<p class="cd-tl-txstate" data-tx-state>No transcript. The recording is no longer on the server.</p>';
    }
    var can = mayTranscribe(i);
    return '<p class="cd-tl-txstate" data-tx-state>Transcript not made yet' +
      (can ? ' <span aria-hidden="true">·</span> <button type="button" class="btn-link" data-act="make-transcript" data-entry="' +
        esc(i.id) + '">Make transcript</button>' : ".") + "</p>";
  }

  /** The Record a Call button is off while a recording is on or waits to be saved (one at a time). */
  function syncRecordButton() {
    var b = root && root.querySelector('[data-act="record"]');
    if (b && window.BDRecord) b.disabled = window.BDRecord.active();
  }

  /** Play: the saved audio, fetched with the person's sign-in, in a player under the entry. Pressed
   *  again it hides the player (and pauses it). */
  var audioUrls = {};
  function togglePlay(btn) {
    var id = btn.getAttribute("data-entry");
    var box = $(btn.getAttribute("aria-controls"));
    if (!box) return;
    var open = btn.getAttribute("aria-expanded") === "true";
    if (open) {
      var playing = box.querySelector("audio");
      if (playing) playing.pause();
      box.hidden = true;
      btn.setAttribute("aria-expanded", "false");
      return;
    }
    var show = function (url) {
      box.innerHTML = '<audio controls preload="auto"></audio>';
      var a = box.querySelector("audio");
      a.setAttribute("aria-label", "Recording of this call");
      a.src = url;
      box.hidden = false;
      btn.setAttribute("aria-expanded", "true");
      var p = a.play();
      if (p && typeof p.catch === "function") p.catch(function () { /* the player's own Play button is there */ });
    };
    if (audioUrls[id]) { show(audioUrls[id]); return; }
    setBusy(btn, true);
    Api.blob(btn.getAttribute("data-src")).then(function (blob) {
      setBusy(btn, false);
      audioUrls[id] = URL.createObjectURL(blob);
      show(audioUrls[id]);
    }, function (e) {
      setBusy(btn, false);
      fail(e);
    });
  }

  /** "Did you send something?" after the Email or Text link (salesperson, admin). */
  function askHtml() {
    if (!S.asking || !S.canSend) return "";
    return '<div class="cd-ask" role="status"><span class="cd-ask-text">Did you send something?</span>' +
      '<button type="button" class="btn" data-act="log-sent">Log it</button>' +
      '<button type="button" class="btn btn-tertiary" data-act="log-sent-no">No</button></div>';
  }

  /** Taken off this week, with Undo while the week lasts: "Taken off this week. Back on This Week the week of
   *  Dec 28." for a row Custom cadence took off while its company has a return week (#1108: this one line
   *  then carries the return week's Change and Clear too, rwButtons), "Taken off this week. Back the week of
   *  Dec 28." with only the task's snoozed_until (#1107), and "Taken off this week." for one an old Not this
   *  week took off or whose return week was cleared. Undo only for who may put the row back (mayActOnTask:
   *  the reopen route answers 403 to another salesperson). */
  function snoozedHtml() {
    if (!S.task || S.task.status !== "snoozed" || !S.canSend || archived()) return "";
    var rw = rwOnOffLine();
    var back = rw ? BD.backOnWords(S.rw.week_start, S.today)
      : S.task.custom_cadence && S.task.snoozed_until ? BD.backWords(S.task.snoozed_until, S.today) : "";
    var words = "Taken off this week." + (back ? " " + back + "." : "");
    return '<div class="cd-off" role="status"><span class="cd-off-text"><span class="cd-off-ring" aria-hidden="true"></span>' + esc(words) + "</span>" +
      (mayActOnTask() ? '<button type="button" class="btn btn-tertiary cd-undo" data-act="snooze-undo">Undo</button>' : "") +
      (rw ? rwButtons() : "") + "</div>";
  }

  /** Does the Taken off line say the return week (a row Custom cadence took off, while one is set)? Then it is
   *  the one line about it, and returnWeekHtml draws nothing. */
  function rwOnOffLine() {
    return !!(S.rw && S.task && S.task.status === "snoozed" && S.task.custom_cadence && S.canSend && !archived());
  }

  /** The company's return week on the contact's owner's list (#1108): "Back on This Week the week of Jan 11.",
   *  with Change and Clear for that salesperson or a BD admin (may_set_return_week), the line alone for anyone
   *  else. Another salesperson's return week at the company is theirs, and not shown here. */
  function returnWeekHtml() {
    if (!S.rw || archived() || rwOnOffLine()) return "";
    return '<div class="cd-off cd-rw" id="cd-rw"><span class="cd-off-text">' + ico("clock", 16) +
      esc(BD.backOnWords(S.rw.week_start, S.today) + ".") + "</span>" + rwButtons() + "</div>";
  }

  /** The return week's Change and Clear, named for the company, for whom may change it (may_set_return_week). */
  function rwButtons() {
    if (!S.maySetRw) return "";
    var co = companyName();
    return '<button type="button" class="btn btn-tertiary cd-undo" data-act="rw-change" aria-label="' + esc("Change when " + co + " comes back") + '">Change</button>' +
      '<button type="button" class="btn btn-tertiary cd-undo" data-act="rw-clear" aria-label="' + esc("Clear when " + co + " comes back") + '">Clear</button>';
  }

  /** This week's row is done, here or on This Week (#1011): "Done by Avery Quill · Mon, Nov 30" (who
   *  pressed Done; "Done · Mon, Nov 30" for a row closed before anyone was recorded), with Undo for who
   *  may put the row back (mayActOnTask: the reopen route answers 403 to another salesperson). */
  function doneHtml() {
    if (!S.task || S.task.status !== "done" || !S.canSend || archived()) return "";
    return '<div class="cd-off cd-done" role="status"><span class="cd-off-text">' + ico("check", 16) +
      esc(BD.doneWords(S.task.done_by_name, S.task.done_at, S.today)) + "</span>" +
      (mayActOnTask() ? '<button type="button" class="btn btn-tertiary cd-undo" data-act="done-undo">Undo</button>' : "") + "</div>";
  }

  function noticesHtml(c) {
    var out = "";
    if (c.archived_at) {
      out += '<div class="panel-info cd-notice cd-archived" id="cd-archived">' + ico("archive", 18) +
        '<span class="cd-notice-text">' + esc(BD.archivedWords(companyName(), S.account || c)) + "</span>" +
        (mayArchive() ? '<button type="button" class="btn" data-act="restore">' + ico("undo", 18) + "Restore " +
          '<span class="sr-only">' + esc(companyName()) + "</span></button>" : "") + "</div>";
    }
    if (c.duplicate_of) {
      var d = c.duplicate_of;
      out += '<div class="panel-warn cd-notice cd-dupe">' + ico("copy", 18) + '<span class="cd-notice-text">Possible duplicate of ' + esc(d.name) +
        (d.reason ? " (" + esc(d.reason) + ")" : "") + ".</span>" +
        '<span class="cd-notice-acts"><a class="btn-link" href="' + esc(BD.pageHref("/bd/contact.html?id=", d.contact_id)) + '">Open ' + esc(d.name) + ico("arrow-right", 16) + "</a>" +
        (S.canClearDup ? '<button type="button" class="btn" data-act="dup-clear">Not a duplicate</button>' : "") + "</span></div>";
    }
    return out;
  }

  // ── the Next step card ─────────────────────────────────────────────────────────────────────
  function callLink(cls) {
    var c = S.c;
    var href = BD.telHref(c);
    if (!S.canSend || archived() || !href) return "";
    var num = BD.fmtPhone(c.phone || c.phone_e164);
    // An Unconfirmed phone (#1067, settled question 20): the warning icon inside, "not confirmed" in the
    // spoken label; it still calls.
    var unc = !!c.unconfirmed_phone;
    return '<a class="btn btn-primary cd-call' + (cls || "") + '" data-act="call" href="' + esc(href) + '"' + BD.unconfirmed.callAttr("Call " + num, unc) + ">" +
      ico("phone", 18) + "Call " + esc(num) + BD.unconfirmed.callHTML(unc) + "</a>";
  }

  /** The date line: a calendar pill, then why ("Marcus asked for this date") or how far off. */
  function whenHtml(date, why) {
    if (!date) return why ? '<p class="cd-when"><span class="cd-why">' + esc(why) + "</span></p>" : "";
    var rel = BD.fmtRel(date, S.today);
    var tail = why || rel;
    return '<p class="cd-when"><span class="pill pill-neutral cd-date">' + ico("calendar", 16) + esc(BD.fmtDay(date, S.today)) + "</span>" +
      (tail ? '<span class="cd-why">' + esc(tail) + "</span>" : "") + "</p>";
  }

  /** D13: the rule-based suggestion for a reached contact with no step ("Call Marcus again" on
   *  the cadence's next due date, never before today). Null when it does not apply. */
  function cadenceSuggestion() {
    var c = S.c;
    if (!S.canSend || archived() || S.rec || !c.next_due_date || !c.last_live_at) return null;
    var date = c.next_due_date < S.today ? S.today : c.next_due_date;
    var freq = Number(c.frequency_per_year) || 0;
    return { action: "Call " + first() + " again", date: date, why: freq ? "Suggested: " + BD.plural(freq, "live talk") + " a year" : "" };
  }

  function hasStep() { return !!(S.c.next_step || S.c.next_step_date); }

  /** The card's shell; its body is filled by mountNext() (some states are BDCall's to draw). */
  function nextHtml() {
    return '<section id="cd-next" class="card cd-next" aria-labelledby="cd-next-h">' +
      '<h2 class="cd-label" id="cd-next-h">' + ico("flag", 18) + "Next step</h2>" +
      '<div class="cd-next-body" id="cd-next-body"></div>' +
      '<div class="cd-fu-slot" id="cd-fu-slot" hidden></div></section>';
  }

  function stepState() {
    if (S.stepEdit) return "edit";
    if (S.rec && S.canSend && !archived()) return "pending";
    if (hasStep()) return "set";
    return "none";
  }

  function mountNext() {
    var body = $("cd-next-body");
    if (!body) return;
    var c = S.c, state = stepState();
    if (state === "edit") {
      var e = S.stepEdit;
      drawEditor(callHost(body, "editor"), {
        action: e.action, date: e.date, promised: e.promised,
        promisedLabel: first() + " asked for this date", today: S.today,
        actionLabel: "What's next", dateLabel: "When",
        onSave: e.onSave,
        onCancel: function () {
          S.stepEdit = false;
          var back = function () { focusOn(e.returnTo || '[data-act="step-change"]', "#cd-next-h"); };
          if (settled(back)) return;
          mountNext(); back();
        },
      });
    } else if (state === "pending") {
      // A step a person set stays on top and the suggestion shows under it (the call summary's
      // Option B, #848: the AI never replaces a person's step that is still ahead). Their step keeps
      // its own Change and Clear while a suggestion waits under it.
      var host = body;
      if (hasStep()) {
        body.innerHTML = '<div class="cd-own-step" data-own-step>' +
          '<p class="cd-step-title">' + esc(c.next_step || "Get in touch with " + first()) + "</p>" +
          whenHtml(c.next_step_date, c.promised_date && c.promised_date === c.next_step_date ? first() + " asked for this date" : "") +
          '<div class="cd-actions"><button type="button" class="btn btn-tertiary" data-act="step-change">Change</button>' +
          '<button type="button" class="btn btn-tertiary" data-act="step-clear">Clear</button></div>' +
          '</div><div class="cd-next-sug" data-next-sug></div>';
        host = body.querySelector("[data-next-sug]");
      }
      // The follow-up for a missed call is drawn once, by mountFollowup() under the card's actions,
      // so decide gets no `missed`; the call itself still words "After a voicemail on Mon, Nov 2".
      drawDecide(callHost(host, "decide"), {
        contact: c, recommendation: S.rec, missed: null, interaction: interactionOf(S.missed ? S.missed.interaction_id : S.rec.interaction_id),
        aiEnabled: aiEnabled(), canSend: S.canSend, onChange: onCallChange, size: "lg", noAnswerPopup: true,
      });
      // Call keeps the red, on its own row under BDCall's Confirm / Change / Dismiss (outside
      // BDCall's host, so a redraw of the suggestion never takes it away).
      var call = callLink(" hide-phone");
      if (call) body.insertAdjacentHTML("beforeend", '<div class="cd-actions hide-phone">' + call + "</div>");
    } else if (state === "set") {
      var promised = c.promised_date && c.promised_date === c.next_step_date;
      var acts = callLink(" hide-phone");
      if (S.canSend && !archived()) {
        acts += '<button type="button" class="btn btn-tertiary" data-act="step-change">Change</button>' +
          '<button type="button" class="btn btn-tertiary" data-act="step-clear">Clear</button>';
      }
      body.innerHTML = '<p class="cd-step-title">' + esc(c.next_step || "Get in touch with " + first()) + "</p>" +
        whenHtml(c.next_step_date, promised ? first() + " asked for this date" : "") +
        (acts ? '<div class="cd-actions">' + acts + "</div>" : "");
    } else {
      var sug = cadenceSuggestion();
      var html, actsNone = callLink(" hide-phone");
      if (S.suggest && sug) {
        html = '<div class="panel cd-suggest" data-suggest>' +
          '<p class="cd-step-title">' + esc(sug.action) + "</p>" + whenHtml(sug.date, "") +
          (sug.why ? '<p class="cd-reason">' + esc(sug.why) + "</p>" : "") +
          '<div class="cd-actions"><button type="button" class="btn" data-act="suggest-confirm">' + ico("check", 18) + "Confirm</button>" +
          '<button type="button" class="btn btn-tertiary" data-act="suggest-change">Change</button>' +
          '<button type="button" class="btn btn-tertiary" data-act="suggest-cancel">Not now</button></div></div>';
      } else {
        html = '<p class="cd-none">No next step yet.</p>';
        if (sug) actsNone += '<button type="button" class="btn" data-act="suggest">' + ico("lightbulb", 18) + "Suggest one</button>";
      }
      body.innerHTML = html + (actsNone ? '<div class="cd-actions">' + actsNone + "</div>" : "");
    }
    // The Call recorder's warning (#846), under the card's Call: shown only while the person's
    // recorder is off (BD.recorder, bd-shared.js). The call still dials.
    if (state !== "edit" && callLink()) body.insertAdjacentHTML("beforeend", BD.recorder.noteHTML("cd-rec-off"));
    mountFollowup();
  }

  /** The timeline's interaction with this id ({id, kind, outcome, occurred_at}), or null. */
  function interactionOf(id) {
    var hit = null;
    S.items.forEach(function (it) { if (it.type === "interaction" && it.interaction && it.interaction.id === id) hit = it.interaction; });
    return hit;
  }

  /** The missed-call follow-up under the step (salesperson, admin; one per call). Hidden while the company's
   *  No-answer email is due (#992), whoever's it is: one question, not two. */
  function mountFollowup() {
    var slot = $("cd-fu-slot");
    if (!slot) return;
    var m = S.missed;
    if (!m || m.followup_sent || !S.canSend || archived() || S.stepEdit || naDue()) { slot.hidden = true; slot.innerHTML = ""; return; }
    slot.hidden = false;
    drawFollowup(callHost(slot, "followup"), {
      interactionId: m.interaction_id, contact: S.c, canSend: S.canSend, onDone: onFollowupDone,
    });
  }

  function aiEnabled() { return !!(S.settings && S.settings.ai_enabled); }

  /** A fresh element for one of BDCall's pieces: BDCall wires its own listeners on its host, so
   *  each redraw gets a new host and the old one (with its listeners) goes with the old markup.
   *  The page's delegated click handler steps aside inside [data-bdcall]. */
  function callHost(parent, kind) {
    parent.innerHTML = '<div class="cd-call-host" data-bdcall="' + kind + '"></div>';
    return parent.firstChild;
  }
  /** BDCall's pieces (js/call.js): the suggestion, the step editor and the follow-up. */
  function drawDecide(el, o) { window.BDCall.decide(el, o); }
  function drawEditor(el, o) { window.BDCall.stepEditor(el, o); }
  function drawFollowup(el, o) { window.BDCall.followup(el, o); }

  /** Change: the step editor in place, then one PATCH with all three fields. */
  function editStep(seed, returnTo) {
    S.stepEdit = {
      action: seed.action, date: seed.date, promised: !!seed.promised, returnTo: returnTo,
      onSave: function (v) {
        var body = { next_step: v.action, next_step_date: v.date || null, promised_date: v.promised && v.date ? v.date : null };
        return Api.patch(Api.path("contacts", S.id), body).then(function () {
          return reload().then(function () {
            focusOn('[data-act="step-change"]', "#cd-next-h");
            BD.toast("Next step saved: " + v.action + (v.date ? ", " + BD.fmtDay(v.date, S.today) : "") + ".", { kind: "ok" });
          });
        });
      },
    };
    mountNext();
    var f = root.querySelector('#cd-next-body [data-field="recaction"]');
    if (f) f.focus();
  }

  function clearStep(btn) {
    var c = S.c;
    var was = { next_step: c.next_step, next_step_date: c.next_step_date, promised_date: c.promised_date };
    setBusy(btn, true);
    Api.patch(Api.path("contacts", S.id), { next_step: null, next_step_date: null, promised_date: null }).then(function () {
      return reload().then(function () {
        focusOn('[data-act="suggest"]', "#cd-next-h");
        BD.toast("Next step cleared.", {
          kind: "ok", ms: 8000,
          action: { label: "Undo", onClick: function () {
            Api.patch(Api.path("contacts", S.id), was).then(function () { return reload(); }).then(function () {
              focusOn('[data-act="step-change"]', "#cd-next-h");
            }, fail);
          } },
        });
      });
    }, function (e) { setBusy(btn, false); fail(e); });
  }

  function confirmSuggestion(btn) {
    var sug = cadenceSuggestion();
    if (!sug) return;
    setBusy(btn, true);
    Api.patch(Api.path("contacts", S.id), { next_step: sug.action, next_step_date: sug.date }).then(function () {
      return reload().then(function () {
        focusOn('[data-act="step-change"]', "#cd-next-h");
        BD.toast("Next step saved: " + sug.action + ", " + BD.fmtDay(sug.date, S.today) + ".", { kind: "ok" });
      });
    }, function (e) { setBusy(btn, false); fail(e); });
  }

  /** Any change from BDCall (a saved call, a confirmed or dismissed suggestion, a closed sheet):
   *  read the contact again (refresh: what the person is typing on the page stays). BDCall says what
   *  it saved in its own toast; this page only moves the focus to what is there now. */
  function onCallChange(ev) {
    var type = ev && ev.type;
    var na = noAnswerFor(ev), seq = ++naSeq;
    return refresh().then(function () {
      // The No-answer email this entry made due opens once the after-a-call box has closed (#992), as the
      // box's latest answer has it (changed to Answered meanwhile, there is none).
      if (na && seq === naSeq && !(window.BDCall && window.BDCall.isOpen())) { naPending = null; openNoAnswer(na, false); return; }
      if (type === "closed" && seq === naSeq && naTakePending()) return;
      if (type === "confirmed") focusOn(hasStep() ? '[data-act="step-change"]' : '[data-act="suggest"]', "#cd-next-h");
      // The redraw replaced the focused element (the Call button the sheet came from): put focus
      // back on the page, never on <body>.
      var a = document.activeElement;
      if (window.BDCall && window.BDCall.isOpen()) return;
      if (!a || a === document.body || !document.contains(a)) focusOn(callFocusTarget());
    }, fail);
  }

  /** A visible Call (or Log) button on the page, else the contact's name. */
  function callFocusTarget() {
    var pick = function (sel) {
      return Array.prototype.filter.call(document.querySelectorAll(sel), function (n) { return n.getClientRects().length > 0; })[0] || null;
    };
    return pick('[data-act="call"]') || pick('[data-act="log-menu"]') || $("cd-title");
  }

  // ── The No-answer email (#992, spec #988; NoAnswer in docs/bd/api-contract.md) ───────────────
  var NA_OFF = "Gmail drafts are not set up on this server yet.";
  /** What a due email's `blocked` lets the pop-up do: Claude can write it (the save then asks for Gmail). */
  var NA_WRITABLE = { GMAIL_NOT_CONNECTED: true, GMAIL_ENDED: true };
  var naOpened = {}, naAsking = {}, naSeq = 0;
  /** An email that was to open by itself while a call box was open: it opens once that box closes. */
  var naPending = null;

  /** The company's No-answer email while it is due, else null. */
  function naDue() { var na = S.na; return na && na.state === "due" ? na : null; }

  /** May the pop-up open on this due email: mine, the account awake, and its words can be written now. */
  function naWritable(na) {
    return !!na && na.for_me === true && S.canSend && !archived() && (!na.blocked || NA_WRITABLE[na.blocked] === true);
  }

  /** The No-answer email an after-a-call event should open (due, mine, and made due by the entry just
   *  saved), or null. */
  function noAnswerFor(ev) {
    var na = ev && ev.noAnswer;
    if (!na || na.state !== "due" || !naWritable(na) || ev.iid == null || na.id !== ev.iid) return null;
    return naOpened[na.id] ? null : na;
  }

  /** The way back from Google: this page, with the email that opens again (&noanswer=<id>). */
  function naReturnTo(na) {
    return "/bd/contact.html?id=" + encodeURIComponent(S.id) + (fromWeek() ? "&from=week" : "") + "&noanswer=" + encodeURIComponent(na.id);
  }

  function naButton() { return root.querySelector('[data-act="na-write"]'); }

  /** The pop-up for `na`: opened by itself (`byButton` false: once per email on this page) or by Write the
   *  email (any time, on the words kept in this tab). `keepToasts`: back from Google, where the Gmail result
   *  must still be read. Saving leaves the row open; the Saved view offers "Mark <Company> Done". */
  function openNoAnswer(na, byButton, keepToasts) {
    if (!window.BDDraft || window.BDDraft.isOpen() || naAsking[na.id] || (!byButton && naOpened[na.id])) return;
    naAsking[na.id] = true;
    var to = na.to || {};
    var home = function () { return naButton() || callFocusTarget(); };
    BD.gmail.status().then(function (g) {
      delete naAsking[na.id];
      var callOpen = !!(window.BDCall && window.BDCall.isOpen());
      if ((!byButton && naOpened[na.id]) || window.BDDraft.isOpen() || callOpen) {
        if (!byButton && !naOpened[na.id] && callOpen) naPending = na.id;
        return;
      }
      if (naPending === na.id) naPending = null;
      naOpened[na.id] = true;
      // The call box's toast would sit over the pop-up's buttons.
      if (!keepToasts) BD.clearToasts();
      window.BDDraft.open({
        key: "noanswer:" + na.id,
        title: "No-answer email to " + (BD.firstName(to) || "them"),
        from: g && g.connected && g.email ? g.email : "",
        to: { name: to.name, email: to.email },
        source: null,
        waitText: "Claude is writing the email...",
        preview: function () { return Api.post("/api/bd/no-answer-emails/preview", { contact_id: na.contact_id }); },
        save: function (w) {
          return Api.post("/api/bd/no-answer-emails", { contact_id: na.contact_id, subject: w.subject, body: w.body });
        },
        connectTo: naReturnTo(na),
        auto: !byButton,
        returnFocus: home,
        refocus: function () { focusOn(naButton(), callFocusTarget()); },
        saved: function () { return reload(); },
        savedAction: function (ans) {
          var row = ans && ans.row;
          if (!row || row.status !== "open" || row.task_id == null) return null;
          var name = (row.company && row.company.name) || (S.c && S.c.company && S.c.company.name) || "the company";
          return {
            label: "Mark " + name + " Done",
            run: function () {
              return Api.post(Api.path("tasks", row.task_id, "done")).then(function () {
                BD.toast(name + " is done.", { kind: "ok" });
                reload();
              });
            },
          };
        },
        gmailRefused: function () { BD.gmail.status(true).then(function (gs) { if (gs) { S.gmail = gs; BD.gmail.set(gs); } }); },
        addressChanged: function () { addressChanged().then(null, fail); },
        companyRefused: function (e) {
          BD.toast(errText(e), { kind: "error" });
          addressChanged().then(function () { focusOn("#cd-archived", "#cd-title"); }, fail);
        },
      });
    });
  }

  /** Write the email (the header's button): the pop-up again, on the words typed in this tab. */
  function writeNoAnswer() {
    var na = naDue();
    if (naWritable(na)) openNoAnswer(na, true);
  }

  /** Connect Gmail / Reconnect Gmail: Google, then back here with the pop-up open. */
  function connectNoAnswer(btn) {
    var na = naDue();
    if (!na) return;
    setBusy(btn, true);
    BD.gmail.connect(naReturnTo(na)).then(null, function (e) { setBusy(btn, false); fail(e); });
  }

  /** Confirm the email first (#1068): the email's confirm box; Confirmed, the button reads Write the email. */
  function confirmNoAnswer(btn) {
    if (!confirmFirst()) return;
    var o = uncOpts("email");
    o.done = function (r, act) { settledValue("email", act, function () { focusOn(naButton(), "#cd-title"); }, r); };
    BD.unconfirmed.open(btn, o);
  }

  /** Back from Google with &noanswer=<id>: once connected, that email's pop-up opens again. True when it was
   *  there. The address forgets it either way. */
  function naResume(code) {
    var id = BD.qs("noanswer");
    if (!id) return false;
    try {
      var q = new URLSearchParams(location.search);
      q.delete("noanswer");
      history.replaceState(history.state, "", location.pathname + "?" + q.toString() + (location.hash || ""));
    } catch (e) { /* the address keeps it */ }
    var na = naDue();
    if (code === "connected" && na && String(na.id) === String(id) && naWritable(na)) openNoAnswer(na, false, true);
    return true;
  }

  /** The email that waited for a call box to close: its pop-up now, when it is still mine. True when it opens. */
  function naTakePending() {
    var id = naPending, na = naDue();
    naPending = null;
    if (id == null || naOpened[id] || !na || String(na.id) !== String(id) || !naWritable(na)) return false;
    if ((window.BDCall && window.BDCall.isOpen()) || window.BDDraft.isOpen()) return false;
    openNoAnswer(na, false);
    return true;
  }

  /** On load: an email due for me that was never shown opens its pop-up by itself, once. */
  function naAutoOpen() {
    var na = naDue();
    if (na && na.shown !== true && !naOpened[na.id] && naWritable(na)) openNoAnswer(na, false);
  }

  /** The follow-up was sent (or "Nothing" picked): BDCall toasted it; read the contact again. */
  function onFollowupDone() {
    return reload().then(function () { focusOn("#cd-next-h"); }, fail);
  }

  // ── History ────────────────────────────────────────────────────────────────────────────────
  function composerHtml() {
    if (!S.canEdit) return "";
    if (!S.composing) {
      return '<div class="cd-compose"><label class="sr-only" for="cd-note">Add a note</label>' +
        '<input class="input" id="cd-note" type="text" placeholder="Add a note" autocomplete="off" /></div>';
    }
    return '<div class="cd-compose is-open"><label class="sr-only" for="cd-note-text">Note</label>' +
      '<textarea class="textarea" id="cd-note-text" rows="3" placeholder="A line or two about ' + esc(first()) + '"></textarea>' +
      '<p class="field-error" id="cd-note-err" role="alert" hidden></p>' +
      '<div class="cd-actions"><button type="button" class="btn" data-act="note-save">Save note</button>' +
      '<button type="button" class="btn btn-tertiary" data-act="note-cancel">Cancel</button></div></div>';
  }

  function kindIcon(i) {
    if (i.kind === "call") return i.outcome === "no_answer" ? "phone-missed" : (i.direction === "in" ? "phone-incoming" : "phone");
    return { voicemail: "voicemail", meeting: "users", hosted: "flag", email: "mail", sms: "message", note: "pencil" }[i.kind] || "pencil";
  }

  function kindWord(i) {
    var inn = i.direction === "in";
    // Made with Record a Call and not heard yet (#884): how it went waits for its transcript (#885) or a person's
    // pick (#993).
    if (i.kind === "call" && i.recording && !i.recording.transcribed_at && !i.recording.outcome_picked_at) return "Recorded call";
    switch (i.kind) {
      case "call":
        if (i.outcome === "no_answer") return "No answer";
        if (i.outcome === "meeting_set") return "Meeting set";
        return inn ? "Incoming call" : "Call";
      case "voicemail": return inn ? "Voicemail received" : "Voicemail";
      // Which way it went (#867): "Email from Dana" (they sent it) or "Email to Dana" (I sent it).
      case "email": case "sms": return BD.messageWord(i.kind, i.direction, entryFirst(i));
      default: return BD.LABELS.kind[i.kind] || i.kind;
    }
  }

  var EVENT = {
    created: ["Added", "user-plus"], added_from_quote: ["Added from a proposal", "user-plus"],
    confirmed: ["Confirmed", "check-circle"], unconfirmed: ["Needs confirming", "help-circle"],
    duplicate_cleared: ["Not a duplicate", "copy"], owner_changed: ["Owner changed", "user"],
    frequency_changed: ["Cadence changed", "clock"], merged: ["Merged", "layers"],
    archived: ["Archived", "archive"], restored: ["Restored", "undo"],
    contact_made_primary: ["Made a primary contact", "star"], contact_primary_removed: ["No longer a primary contact", "star"],
    email_drafted: ["Email drafted", "mail"],
    no_answer_email_drafted: ["No-answer email drafted", "mail"],
    // A found detail someone used (Find email, #999, decision 15).
    email_found: ["Email found on the web", "search"], phone_found: ["Phone found on the web", "search"],
    // Unconfirmed values (#1066, spec #1064 settled question 18): the Nightly search's fill (no person),
    // and a person's Confirmed and Wrong, remove. Never "Confirmed" / "Needs confirming" (the contact's).
    email_search_filled: ["Email found by search, not confirmed", "search"],
    phone_search_filled: ["Phone found by search, not confirmed", "search"],
    email_checked: ["Email confirmed", "check-circle"], phone_checked: ["Phone confirmed", "check-circle"],
    email_wrong: ["Email removed", "x"], phone_wrong: ["Phone removed", "x"],
    // Custom cadence (#1107): the return week chosen, chosen again, cleared by Undo, or dropped by the Friday batch.
    return_week_set: ["Custom cadence", "clock"], return_week_changed: ["Custom cadence changed", "clock"],
    return_week_cleared: ["Custom cadence cleared", "clock"], return_week_dropped: ["Return week dropped", "clock"],
  };

  function interactionItem(i, n) {
    var when = [dayWord(i.occurred_at)];
    var dur = BD.fmtMinutes(i.duration_s);
    if (dur) when.push(dur);
    var sent = BD.isMessageKind(i.kind);
    var pill = i.counts_as_touch ? '<span class="pill pill-ok">Live talk</span>'
      : (sent ? '<span class="pill pill-neutral">Not a live talk</span>' : "");
    var links = "";
    if (i.recording_url && /^https?:\/\//i.test(i.recording_url)) {
      links += '<a href="' + esc(i.recording_url) + '" target="_blank" rel="noopener">Recording</a>';
    }
    var playable = !!(i.recording && i.recording.url);
    if (playable) {
      links += '<button type="button" class="btn-link cd-tl-play" data-act="play" data-entry="' + esc(i.id) +
        '" data-src="' + esc(i.recording.url) + '" aria-expanded="false" aria-controls="cd-audio-' + esc(i.id) + '">' +
        ico("play", 16) + "Play</button>";
    }
    var editing = S.editing != null && S.editing === i.id;
    // A Recorded call that waits for this person's check (#1096): its words, and its transcript (#1097), show in
    // the check box.
    var checking = !!(i.check && i.check.state === "waiting" && i.check.can_check);
    if (i.transcript && !checking) links += transcriptToggleHtml(i);
    var words = kindWord(i) + ", " + when.join(", ");
    return '<li class="tl-item cd-tl-item" data-row="' + n + '" data-interaction="' + esc(i.id) + '">' +
      '<span class="cd-tl-ico' + (i.counts_as_touch ? " is-touch" : "") + '" aria-hidden="true">' + ico(kindIcon(i), 20) + "</span>" +
      '<div class="cd-tl-main"><div class="cd-tl-top"><span class="cd-tl-kind"><span class="cd-tl-word">' + esc(kindWord(i)) + "</span>" + nameTag(i) + pill + "</span>" +
      '<span class="cd-tl-when">' + esc(when.join(" · ")) + "</span></div>" +
      (editing && !S.editPart ? entryEditorHtml(i) : (checking ? checkBoxHtml(i) : (i.summary ? '<p class="cd-tl-text">' + esc(i.summary) + "</p>"
        : (i.check && i.check.redoing ? '<p class="cd-tl-note" data-redoing>Claude is writing a new summary.</p>' : "")))) +
      editedHtml(i) +
      (sent && i.user && i.user.name ? '<p class="cd-tl-by">Logged by ' + esc(i.user.name) + ".</p>" : "") +
      (links ? '<p class="cd-tl-links">' + links + "</p>" : "") +
      (i.recording && i.kind !== "note" ? '<div class="cd-tl-txslot" data-tx-slot="' + esc(i.id) + '">' + transcriptStateHtml(i) + "</div>" : "") +
      (playable ? '<div class="cd-tl-audio" id="cd-audio-' + esc(i.id) + '" hidden></div>' : "") +
      (checking ? "" : transcriptHtml(i)) +
      (editing ? "" : entryActsHtml(i, words, checking)) +
      "</div></li>";
  }

  function transcriptToggleHtml(i) {
    return '<button type="button" class="btn-link cd-tl-tx" data-act="transcript" aria-expanded="false" aria-controls="cd-tx-' +
      esc(i.id) + '">Transcript</button>';
  }

  /** The call's transcript, hidden until its toggle opens it, and once a person changed it (#1097) the first
   *  transcript, as the machine made it, under its own First transcript toggle. */
  function transcriptHtml(i) {
    if (!i.transcript) return "";
    var first = i.check && i.check.first_transcript;
    return '<div class="cd-tl-transcript" id="cd-tx-' + esc(i.id) + '" hidden>' +
      // Record a Call hears the phone on speaker: one voice track, nobody's name on a line (#885).
      (i.recording ? '<p class="cd-tl-tx-mark">Recorded on speaker</p><div class="cd-tl-tx-text">' + esc(i.transcript) + "</div>"
        : esc(i.transcript)) +
      (first ? '<p class="cd-tl-first-toggle"><button type="button" class="btn-link cd-tl-tx" data-act="transcript"' +
        ' aria-expanded="false" aria-controls="cd-ftx-' + esc(i.id) + '">First transcript</button></p>' +
        '<div class="cd-tl-first" id="cd-ftx-' + esc(i.id) + '" hidden><p class="cd-tl-tx-mark">What the machine first heard</p>' +
        '<div class="cd-tl-tx-text">' + esc(first) + "</div></div>" : "") + "</div>";
  }

  /** "Edited by Avery Quill today at 3:04 PM." (#1097, GLOSSARY.md "Edited by"): the last person who changed the
   *  call's summary, held step or transcript, and when (Central), for everyone who reads the call. */
  function editedHtml(i) {
    var c = i.check;
    if (!c || !c.edited_by) return "";
    var day = dayWord(c.edited_at), time = BD.fmtBizTime(c.edited_at);
    var when = day === "Today" ? "today" : (day ? "on " + day : "");
    return '<p class="cd-tl-by" data-edited>Edited by ' + esc(c.edited_by.name || "someone") +
      (when ? " " + esc(when) + (time ? " at " + esc(time) : "") : "") + ".</p>";
  }

  /** The check box of a Recorded call that waits for this person's check (#1096, GLOSSARY.md "Waiting for you
   *  to check"): Claude's Call summary, then the next step Claude suggests (held: it goes nowhere until
   *  Accept), then Accept. The transcript stays under its Transcript toggle below. Only the person who may
   *  check the call (the one who logged it, or a BD admin: check.can_check) sees it; anyone else sees the call
   *  as before. */
  function checkBoxHtml(i) {
    var c = i.check, held = c.held_step;
    // The part being edited (#1097): its editor stands in its place, and no other Edit or Accept shows meanwhile.
    var part = S.editing === i.id ? S.editPart : null;
    // A Record a Call call whose transcript is still to be made: Claude writes the summary from it after.
    var noTranscriptYet = !i.transcript && !!(i.recording && !i.recording.transcribed_at);
    var coming = c.summary_coming || noTranscriptYet;
    var summary = part === "summary" ? partEditorHtml(i, "summary")
      : (i.summary ? '<p class="cd-tl-text" data-check-summary>' + esc(i.summary) + "</p>"
        : '<p class="cd-tl-note" data-check-summary>' + (noTranscriptYet ? "Claude writes the summary once the transcript is made."
          : (c.redoing ? "Claude is writing a new summary." : (c.summary_coming ? "Claude is writing the summary." : "No summary on this call."))) +
          "</p>");
    var step = part === "step" && held ? '<div class="cd-check-stepedit" data-check-step-editor></div>'
      // The day Accept gives it: a day already past becomes today (call_summary.accept), so none is shown here.
      : (held ? '<p class="cd-check-step" data-check-step>' + esc(held.action) +
        (held.due_date ? '<span class="cd-check-when">, ' + esc(BD.fmtDay(acceptDay(held.due_date, S.today), S.today)) + "</span>" : "") + "</p>"
      : '<p class="cd-tl-note" data-check-step>' + (coming ? "It comes with the summary." : "No next step suggested.") + "</p>");
    var tx = !i.transcript ? "" : partHeadHtml(i, "transcript", !part) +
      (part === "transcript" ? partEditorHtml(i, "transcript")
        : '<p class="cd-tl-links cd-check-txlink">' + transcriptToggleHtml(i) + "</p>" + transcriptHtml(i));
    // A BD admin checking someone else's call reads whose check it is.
    var me = S.me && S.me.user;
    var mine = !i.user || !!(me && i.user.id === me.id);
    var wait = mine ? "Waiting for you to check" : "Waiting for " + (i.user.name || "its salesperson") + " to check";
    return '<div class="cd-check" data-check="' + esc(i.id) + '">' +
      '<p class="cd-check-wait"><span class="pill pill-warn">' + esc(wait) + "</span></p>" +
      partHeadHtml(i, "summary", !part) + summary +
      partHeadHtml(i, "step", !part && !!held) + step + tx +
      (part || c.redoing ? "" : '<div class="cd-check-acts"><button type="button" class="btn" data-act="check-accept" data-entry="' + esc(i.id) +
        '" data-held="' + esc(held ? held.id : "") + '" aria-label="' + esc(acceptLabel(i)) +
        '">Accept</button>' + (c.can_redo ? redoButtonHtml(i, "btn btn-tertiary cd-check-redo") : "") + "</div>") + "</div>";
  }

  /** A held step's day as Accept saves it: its own day, or today once that day has passed. */
  function acceptDay(day, today) { return today && day < today ? today : day; }

  /** Redo summary (#1098): a button that names the call for a screen reader (its name starts with the words shown). */
  function redoButtonHtml(i, cls) {
    var day = dayWord(i.occurred_at);
    var label = day === "Today" ? "Redo summary of today's call" : (day ? "Redo summary of the call on " + day : "Redo summary");
    return '<button type="button" class="' + cls + '" data-act="redo-summary" data-entry="' + esc(i.id) + '" aria-label="' +
      esc(label) + '">' + ico("refresh", cls.indexOf("btn-link") === -1 ? 18 : 16) + "Redo summary</button>";
  }

  var EDIT_PART = { summary: "Edit the call summary", step: "Edit the suggested next step", transcript: "Edit the transcript" };
  var PART_LABEL = { summary: "Call summary", step: "Suggested next step", transcript: "Transcript" };

  /** Part `part`'s label in the check box (its id names the part's text box), with its Edit (#1097) when
   *  `editable`. */
  function partHeadHtml(i, part, editable) {
    return '<div class="cd-check-head"><p class="cd-check-label" id="cd-chk-' + part + "-" + esc(i.id) + '">' + esc(PART_LABEL[part]) + "</p>" +
      (editable ? '<button type="button" class="btn-link cd-check-edit" data-act="check-edit" data-part="' + part +
        '" data-entry="' + esc(i.id) + '" aria-label="' + esc(EDIT_PART[part]) + '">' + ico("pencil", 16) + "Edit</button>" : "") +
      "</div>";
  }

  /** The Call summary's or the transcript's words in a text box, in place, with Save and Cancel (Escape cancels). */
  function partEditorHtml(i, part) {
    var tx = part === "transcript";
    return '<div class="field cd-tl-edit"><textarea class="textarea" id="' + (tx ? "cd-entry-tx" : "cd-entry-text") +
      '" rows="' + (tx ? 8 : 3) + '" aria-labelledby="cd-chk-' + part + "-" + esc(i.id) + '">' +
      esc((tx ? i.transcript : i.summary) || "") + "</textarea>" +
      '<p class="field-error" id="cd-entry-err" role="alert" hidden></p>' +
      '<div class="cd-actions"><button type="button" class="btn" data-act="entry-save" data-entry="' + esc(i.id) + '">Save</button>' +
      '<button type="button" class="btn btn-tertiary" data-act="entry-cancel" data-entry="' + esc(i.id) + '">Cancel</button></div></div>';
  }

  /** Edit on one part of the check box (#1097): that part's editor in place. The held step uses BDCall's step
   *  editor (its words, its day, and whether the contact asked for that day). */
  function openCheckEdit(btn) {
    var id = Number(btn.getAttribute("data-entry")), part = btn.getAttribute("data-part");
    var it = interactionOf(id);
    if (!it || !it.check || !EDIT_PART[part]) return;
    S.editing = id;
    S.editPart = part;
    redrawHistory();
    if (part === "step") return;   // redrawHistory mounted the step editor
    var ta = $(part === "transcript" ? "cd-entry-tx" : "cd-entry-text");
    if (ta) { ta.focus(); try { ta.setSelectionRange(ta.value.length, ta.value.length); } catch (e) { /* not a text box */ } }
  }

  function mountHeldStep(it) {
    var held = it.check && it.check.held_step;
    var host = root.querySelector('#cd-history li[data-interaction="' + it.id + '"] [data-check-step-editor]');
    if (!host || !held) return;
    drawEditor(host, {
      action: held.action, date: held.due_date || "", promised: !!held.promised,
      promisedLabel: entryFirst(it) + " asked for this date", today: S.today,
      actionLabel: "What's next", dateLabel: "When",
      // A call left waiting past its step's day, or a step with no day: its words can be fixed and the day kept.
      keepDay: true,
      onSave: function (v) { saveHeldStep(it.id, held, v, host); },
      onCancel: function () { cancelEntry(it.id); },
    });
  }

  /** The held step changed (PATCH {"held_step"}): it stays held, nothing reaches the contact until Accept. The
   *  body names the step the box showed; when Claude's step changed since, the server takes nothing (409) and the
   *  page is read again. */
  function saveHeldStep(id, held, v, host) {
    // Nothing changed saves nothing, as the entry's own Save.
    if (v.action === held.action && (v.date || null) === (held.due_date || null) && !!v.promised === !!held.promised) {
      cancelEntry(id);
      return;
    }
    var btn = host.querySelector('[data-act="rec-save"]');
    if (btn) setBusy(btn, true);
    Api.patch(Api.path("interactions", id), { held_step: { id: held.id, action: v.action, due_date: v.date || null, promised: !!v.promised } })
      .then(function () {
        return reload().then(function () {
          focusOn(editReturn(id, "step"), '#cd-history li[data-interaction="' + id + '"]', "#cd-hist-h");
          BD.toast("Next step saved. Nothing changes on the contact until you accept the call.", { kind: "ok" });
        });
      }, function (e) {
        if (btn) setBusy(btn, false);
        fail(e);
        if (e && e.status === 409) reload().then(null, function () {});
      });
  }

  /** Where focus goes back to when an edit of call `id` ends: the Edit it was opened with. */
  function editReturn(id, part) {
    return part ? '[data-act="check-edit"][data-entry="' + id + '"][data-part="' + part + '"]'
      : '[data-act="entry-edit"][data-entry="' + id + '"]';
  }

  /** Accept's name for a screen reader, which names the call (a contact can have several waiting). */
  function acceptLabel(i) {
    var day = dayWord(i.occurred_at);
    return day === "Today" ? "Accept today's call" : (day ? "Accept the call on " + day : "Accept the call");
  }

  /** Accept (#1096): one click, no confirm. The call is checked and Claude's step goes on by today's rule
   *  (POST /api/bd/interactions/{id}/accept), so the whole contact is read again: its next step may change.
   *  The body names the step this box showed (null for none): when Claude's step changed after the page
   *  loaded the server accepts nothing (409), and the page is read again so the person sees the new step. */
  function acceptCall(btn) {
    var id = Number(btn.getAttribute("data-entry"));
    var held = btn.getAttribute("data-held");
    setBusy(btn, true);
    Api.post(Api.path("interactions", id, "accept"), { held_step_id: held ? Number(held) : null }).then(function (d) {
      var said = function () {
        focusOn('#cd-history li[data-interaction="' + id + '"]', "#cd-hist-h");
        BD.toast(acceptedWords(d), { kind: "ok" });
      };
      return reload().then(said, said);
    }, function (e) {
      setBusy(btn, false);
      fail(e);
      if (e && e.status === 409) reload().then(null, function () {});
    });
  }

  /** Redo summary (#1098): one click. Claude's summary and held step are cleared and the summary worker writes new
   *  ones from the transcript as it is now; the call waits for Accept again. The page is read again and watches for
   *  the new summary. Pressed while it is already being written, nothing changes. */
  function redoSummary(btn) {
    var id = Number(btn.getAttribute("data-entry"));
    setBusy(btn, true);
    Api.post(Api.path("interactions", id, "redo-summary")).then(function (d) {
      var said = function () {
        focusOn('#cd-history li[data-interaction="' + id + '"] [data-check-summary]',
          '#cd-history li[data-interaction="' + id + '"]', "#cd-hist-h");
        BD.toast(d && d.changed === false ? "Claude is already writing a new summary."
          : "Claude is writing a new summary. Check it when it comes.", { kind: "ok" });
        watchRedo(true);
      };
      return reload().then(said, said);
    }, function (e) {
      setBusy(btn, false);
      fail(e);
      if (e && e.status === 409) reload().then(null, function () {});
    });
  }

  var REDO_POLL_MS = 8000, REDO_POLLS = 40;           // every 8 seconds for about five minutes,
  var REDO_SLOW_MS = 60000, REDO_SLOW_POLLS = 45;     // then once a minute while Claude's retries wait
  var redoWatch = { timer: null, left: 0, slow: 0 };

  function redoingIds() {
    return (S.items || []).filter(function (it) { return it.interaction && it.interaction.check && it.interaction.check.redoing; })
      .map(function (it) { return it.interaction.id; });
  }

  /** While a call on the page waits for its new summary, read History again in a few seconds, later once a minute
   *  (watchRedo(true) starts a new round of polls). A hidden tab waits without using a poll. */
  function watchRedo(fresh) {
    if (fresh) { redoWatch.left = REDO_POLLS; redoWatch.slow = REDO_SLOW_POLLS; }
    if (redoWatch.timer || (redoWatch.left <= 0 && redoWatch.slow <= 0) || !redoingIds().length) return;
    redoWatch.timer = setTimeout(pollRedo, redoWatch.left > 0 ? REDO_POLL_MS : REDO_SLOW_MS);
  }

  /** History read again (GET .../interactions only: nothing else on the page changes when a summary lands on a call
   *  that waits for its check). Only entries that changed are drawn again, never one being edited; focus inside one
   *  goes to the same entry. */
  function pollRedo() {
    redoWatch.timer = null;
    if (document.hidden) { watchRedo(); return; }
    if (redoWatch.left > 0) redoWatch.left -= 1; else redoWatch.slow -= 1;
    var waiting = redoingIds(), before = {};
    S.items.forEach(function (it) { if (it.interaction) before[it.interaction.id] = JSON.stringify(it.interaction); });
    Api.get(Api.path("contacts", S.id, "interactions")).then(function (r) {
      S.items = r.items || [];
      var landed = [];
      S.items.forEach(function (it) {
        var i = it.interaction;
        if (!i || !(i.id in before) || before[i.id] === JSON.stringify(i)) return;
        if (waiting.indexOf(i.id) !== -1 && !(i.check && i.check.redoing)) landed.push(i.id);
        if (i.id === S.editing) return;
        var li = root.querySelector('#cd-history li[data-interaction="' + i.id + '"]');
        if (!li) return;
        var had = li.contains(document.activeElement);
        li.outerHTML = interactionItem(i, Number(li.getAttribute("data-row")));
        if (had) focusOn('#cd-history li[data-interaction="' + i.id + '"] [data-check-summary]', '#cd-history li[data-interaction="' + i.id + '"]');
      });
      if (landed.length) BD.toast(landed.length > 1 ? "Claude wrote the new summaries. Check them, then accept."
        : "Claude wrote a new summary. Check it, then accept.", { kind: "ok" });
      watchRedo();
    }, function () { watchRedo(); });
  }

  function acceptedWords(d) {
    var held = d && d.step;
    if (held === "confirmed") return "Call checked. Its next step is on the contact.";
    if (held === "pending") return "Call checked. Its next step is a suggestion under yours.";
    if (held === "set_aside") return "Call checked. A newer call's next step stays.";
    return "Call checked.";
  }

  /** May this person change this logged entry? The one who logged it, or manage_entries (BD's rule on
   *  PATCH /api/bd/interactions/{id}). An entry nobody logged (a phone system's) is manage_entries'. */
  function mayEditEntry(i) {
    var me = S.me && S.me.user;
    var mine = !!(i.user && i.user.id != null && me && me.id != null && i.user.id === me.id);
    return mine || S.canManage;
  }

  var NO_SUMMARY_WHY = "No summary on this call yet, so there is nothing to write the email from.";

  function callHasWords(i) { return !!String(i.summary || "").trim(); }

  /** Draft follow-up email shows under a logged call of the page's own person (#1174), with can.send and
   *  a contact not archived, that has words, or a recording or transcript whose summary may still be
   *  coming (then it is off, saying why). A voicemail, or a plain call with no words and nothing
   *  recorded, has none. */
  function draftShown(i) {
    return S.canSend && !archived() && !!i && ownEntry(i) && i.kind === "call" &&
      (callHasWords(i) || !!(i.recording || i.recording_url || i.transcript));
  }

  /** May Claude write an email from this call now? Shown, and its summary is there. */
  function mayDraft(i) { return draftShown(i) && callHasWords(i); }

  /** Why Draft follow-up email is off for this contact, or "" when it is on. */
  function draftBlock() {
    if (!S.c.email && waitingField("email")) return "Pick one of the emails found for " + first() + " in Details first.";
    if (!S.c.email) return "Add an email address for " + first() + " in Details first.";
    if (S.gmail && S.gmail.available === false) return S.gmail.message || "Gmail drafts are not set up on this server yet.";
    return "";
  }

  /** An Unconfirmed email (#1068, spec #1064 decision 7): Draft email and Draft follow-up email stay on,
   *  read this and open the email's confirm box instead of the sheet. Gmail not set up, no email or no
   *  summary on the call still turn them off first (confirming would not make a draft possible). */
  var CONFIRM_FIRST = "Confirm the email first";
  function confirmFirst() { return !!(S.c && S.c.email && S.c.unconfirmed_email); }

  /** The button's words, icon and spoken label while the email waits to be confirmed. */
  function confirmFirstInner(size) { return ico("warning", size) + "<span>" + esc(CONFIRM_FIRST) + "</span>"; }
  function confirmFirstAttrs(words) {
    return ' aria-haspopup="dialog" aria-expanded="false" aria-label="' + esc(CONFIRM_FIRST + ": " + words) + '"';
  }

  function draftButtonHtml(i, words) {
    var why = callHasWords(i) ? draftBlock() : NO_SUMMARY_WHY, wid = "cd-gd-why-" + esc(i.id);
    if (!why && confirmFirst()) {
      return '<button type="button" class="btn-link cd-tl-act cd-tl-draft is-confirm-first" data-act="gmail-draft" data-entry="' +
        esc(i.id) + '"' + confirmFirstAttrs("Draft follow-up email: " + words) + ">" + confirmFirstInner(16) + "</button>";
    }
    return '<button type="button" class="btn-link cd-tl-act cd-tl-draft" data-act="gmail-draft" data-entry="' + esc(i.id) +
      '" aria-label="' + esc("Draft follow-up email: " + words) + '"' + (why ? ' disabled aria-describedby="' + wid + '"' : "") + ">" +
      ico("mail", 16) + "Draft follow-up email</button>" +
      (why ? '<span class="cd-tl-why" id="' + wid + '">' + esc(why) + "</span>" : "");
  }

  /** Draft email in the header (Hanz, 2026-12-08): for the same people on the same contacts as the
   *  call's button, whether or not a call has words (the server writes from the newest call that has a
   *  summary, or a short check-in). Off, with the reason beside it, for the same reasons. */
  var HEAD = "contact";
  function isHead(id) { return id === HEAD; }
  function headDraftShown() { return S.canSend && !archived(); }
  /** The header's Draft email is shown off because Gmail drafts are not set up (draftBlock's reason beside it). */
  function headSaysGmailOff() { return headDraftShown() && !!S.c.email && !!S.gmail && S.gmail.available === false; }

  /** The button. Its icon is Claude's sparkles, not the envelope: the envelope beside it (mail-out)
   *  opens the person's own mail app, and the two must not be mistaken for each other. */
  function headDraftHtml() {
    var why = draftBlock(), wid = "cd-gd-why-" + HEAD;
    if (!why && confirmFirst()) {
      return '<button type="button" class="btn btn-warn cd-draft is-confirm-first" data-act="gmail-draft" data-entry="' + HEAD + '"' +
        confirmFirstAttrs("Draft email to " + S.c.name) + ">" + confirmFirstInner(18) + "</button>";
    }
    return '<button type="button" class="btn cd-draft" data-act="gmail-draft" data-entry="' + HEAD + '" aria-label="' +
      esc("Draft email to " + S.c.name) + '"' + (why ? ' disabled aria-describedby="' + wid + '"' : "") + ">" +
      ico("sparkles", 18) + "<span>Draft email</span></button>";
  }

  /** Why the header's Draft email is off, or "" (#1103: no "or press Find email" any more). */
  function headDraftWhy() { return draftBlock(); }

  /** Why the header's Draft email is off, as the hint slot under the action row: the LAST thing in the
   *  row, so it wraps under every button and icon link instead of splitting them. */
  function headDraftWhyHtml() {
    var why = headDraftWhy();
    return why ? '<span class="cd-head-why" id="cd-gd-why-' + HEAD + '">' + esc(why) + "</span>" : "";
  }

  /** The header again when the Gmail status changes what its Draft email says (on, or off and why). */
  function syncHeadDraft() {
    if (!S.c || !draftButton(HEAD)) return;
    var cur = $("cd-gd-why-" + HEAD);
    // The reason's words are enough: a Gmail status change never changes "Confirm the email first" alone
    // (only a reason from draftBlock() can come or go), and a changed address redraws the header itself
    // (addressChanged, settledValue).
    if ((cur ? cur.textContent : "") === headDraftWhy()) return;
    var head = root.querySelector(".cd-head");
    if (head) head.outerHTML = headHtml(S.c);
  }

  /** Draft follow-up email (a call, can.send), Edit (the person who logged it, manage_entries) and Delete
   *  (manage_entries) under an entry. */
  function entryActsHtml(i, words, checking) {
    var acts = draftShown(i) ? draftButtonHtml(i, words) : "";
    // A call in its check box has an Edit on each part (#1097) instead.
    if (mayEditEntry(i) && !checking) {
      acts += '<button type="button" class="btn-link cd-tl-act" data-act="entry-edit" data-entry="' + esc(i.id) +
        '" aria-label="' + esc("Edit: " + words) + '">' + ico("pencil", 16) + "Edit</button>";
    }
    // A Recorded call already checked whose transcript was fixed since (#1098): Redo summary (the check box has its own).
    if (!checking && i.check && i.check.can_redo) acts += redoButtonHtml(i, "btn-link cd-tl-act");
    if (S.canManage) {
      acts += '<button type="button" class="btn-link cd-tl-act cd-tl-del" data-act="entry-delete" data-entry="' + esc(i.id) +
        '" aria-label="' + esc("Delete: " + words) + '">' + ico("trash", 16) + "Delete</button>";
    }
    return acts ? '<p class="cd-tl-acts">' + acts + "</p>" : "";
  }

  /** The entry's words in place, with Save and Cancel (Escape cancels too). An email or text also
   *  has "Who sent it?" I sent it | They sent it (#867). */
  function entryEditorHtml(i) {
    var dir = BD.isMessageKind(i.kind) ? BD.whoSentHTML({ act: "entry-dir", dir: S.editDir, id: "cd-entry-dir", cls: "cd-tl-dir" }) : "";
    // A Recorded call (#1097): its Call summary and its transcript, each saved as the person's (Edited by).
    var recorded = !!i.check;
    return dir + '<div class="field cd-tl-edit"><label for="cd-entry-text">' + (recorded ? "Call summary" : "What happened") + "</label>" +
      '<textarea class="textarea" id="cd-entry-text" rows="3">' + esc(i.summary || "") + "</textarea>" +
      (recorded && i.transcript ? '</div><div class="field cd-tl-edit"><label for="cd-entry-tx">Transcript</label>' +
        '<textarea class="textarea" id="cd-entry-tx" rows="6">' + esc(i.transcript) + "</textarea>" : "") +
      '<p class="field-error" id="cd-entry-err" role="alert" hidden></p>' +
      '<div class="cd-actions"><button type="button" class="btn" data-act="entry-save" data-entry="' + esc(i.id) + '">Save</button>' +
      '<button type="button" class="btn btn-tertiary" data-act="entry-cancel" data-entry="' + esc(i.id) + '">Cancel</button></div></div>';
  }

  function eventItem(it, n) {
    var e = it.event || {};
    var m = EVENT[e.action] || [String(e.action || "").replace(/_/g, " "), "history"];
    var by = e.by && e.by.name;
    var text = e.detail ? e.detail + (by ? " by " + by : "") + "." : (by ? by + " " + (BD.VERB[e.action] || "changed this contact") + "." : "");
    if (FOUND_EVENT[e.action]) text = (e.detail || "") + (by ? ", used by " + by : "") + ".";
    if (SETTLED_EVENT[e.action]) text = settledWords(e, by);
    return '<li class="tl-item cd-tl-item is-event" data-row="' + n + '">' +
      '<span class="cd-tl-ico" aria-hidden="true">' + ico(m[1], 20) + "</span>" +
      '<div class="cd-tl-main"><div class="cd-tl-top"><span class="cd-tl-kind"><span class="cd-tl-word">' + esc(m[0].charAt(0).toUpperCase() + m[0].slice(1)) + "</span>" + nameTag(e) + "</span>" +
      '<span class="cd-tl-when">' + esc(dayWord(it.at)) + "</span></div>" +
      (text ? '<p class="cd-tl-note">' + esc(text) + "</p>" : "") + (PAGE_EVENT[e.action] ? foundSourceHtml(e) : "") + "</div></li>";
  }

  /** Where a used found detail came from (#999): a link to its page (new tab, http or https only), and
   *  "A guess" when it was not written there. */
  var FOUND_EVENT = { email_found: true, phone_found: true };
  // The Unconfirmed value lines (#1066): each names the value and, but for the search's own, who.
  var SETTLED_EVENT = { email_search_filled: "email", phone_search_filled: "phone", email_checked: "email",
                        phone_checked: "phone", email_wrong: "email", phone_wrong: "phone" };
  // Every line about a found detail shows its page (events.CARRIES_A_PAGE).
  var PAGE_EVENT = { email_found: true, phone_found: true, email_search_filled: true, phone_search_filled: true,
                     email_checked: true, phone_checked: true, email_wrong: true, phone_wrong: true };
  /** "dana@x.example.com." / "Avery Quill confirmed the email dana@x.example.com." /
   *  "Avery Quill removed the phone 913-555-0142: wrong." */
  function settledWords(e, by) {
    var field = SETTLED_EVENT[e.action], value = e.detail || "";
    if (/_search_filled$/.test(e.action)) return value ? value + "." : "";
    var who = by || "Somebody";
    if (/_checked$/.test(e.action)) return who + " confirmed the " + field + (value ? " " + value : "") + ".";
    return who + " removed the " + field + (value ? " " + value : "") + ": wrong.";
  }
  function foundSourceHtml(e) {
    var src = webHref(e.source_url);
    var link = src ? '<a class="cd-tl-src" href="' + esc(src) + '"' + NEW_TAB + ">" + esc(fromWords(e, src)) + "</a>" : "";
    var guess = e.found ? "" : (src ? "A guess." : "A guess, not found on a page.");
    return link || guess ? '<p class="cd-tl-links cd-tl-found">' + link + (guess ? '<span class="cd-tl-guess">' + esc(guess) + "</span>" : "") + "</p>" : "";
  }

  /** History's timeline and its Show more, without the note box (refresh() redraws this alone). */
  function timelineHtml() {
    var items = S.items.slice().sort(function (a, b) { return (Date.parse(b.at) || 0) - (Date.parse(a.at) || 0); });
    var rows = items.slice(0, S.shown).map(function (it, n) {
      return it.type === "event" ? eventItem(it, n) : interactionItem(it.interaction, n);
    }).join("");
    var left = items.length - S.shown;
    return (items.length ? '<ol class="timeline cd-tl">' + rows + "</ol>" : '<p class="cd-empty-line">Nothing logged yet.</p>') +
      (left > 0 ? '<div class="cd-more"><button type="button" class="btn" data-act="more-history">Show ' + Math.min(TIMELINE_STEP, left) + " more</button></div>" : "");
  }

  function historyHtml() {
    return '<section id="cd-history" class="card cd-history" aria-labelledby="cd-hist-h">' +
      '<h2 class="cd-card-title" id="cd-hist-h">History</h2>' +
      '<div id="cd-compose-slot">' + composerHtml() + "</div>" +
      '<div id="cd-tl-slot">' + timelineHtml() + "</div>" +
      "</section>";
  }

  function redrawHistory() {
    var hist = $("cd-history");
    if (hist) hist.outerHTML = historyHtml();
    // The held step's editor (#1097) lives in BDCall, outside the markup: mounted again after every redraw (Show
    // more, a settled transcript), so an open edit never loses its Save and Cancel.
    if (S.editing != null && S.editPart === "step") {
      var it = interactionOf(S.editing);
      if (it) mountHeldStep(it);
    }
  }

  function editEntry(id) {
    S.editing = id;
    var it = interactionOf(id);
    S.editDir = BD.normDir(it && it.direction);
    redrawHistory();
    var ta = $("cd-entry-text");
    if (ta) { ta.focus(); try { ta.setSelectionRange(ta.value.length, ta.value.length); } catch (e) { /* not a text box */ } }
  }

  function cancelEntry(id) {
    var part = S.editPart;
    S.editing = null;
    S.editPart = null;
    var back = function () { focusOn(editReturn(id, part), editReturn(id, null), "#cd-hist-h"); };
    if (settled(back)) return;
    redrawHistory();
    back();
  }

  /** Who sent an email or text, picked in the editor; drawn in place so the words typed stay. */
  function pickEntryDir(btn) {
    S.editDir = BD.normDir(btn.getAttribute("data-dir"));
    var seg = btn.closest(".seg");
    if (seg) {
      Array.prototype.forEach.call(seg.querySelectorAll('[data-act="entry-dir"]'), function (b) {
        b.setAttribute("aria-pressed", String(b.getAttribute("data-dir") === S.editDir));
      });
    }
  }

  /** One PATCH with the entry's new words and, for an email or text, who sent it; a note needs
   *  some words. Nothing changed saves nothing. */
  function saveEntry(btn, id) {
    var it = interactionOf(id);
    // The words box, and on a Recorded call the transcript box (#1097); a check box part has one of the two.
    var ta = $("cd-entry-text"), tx = $("cd-entry-tx"), err = $("cd-entry-err");
    if (!it || (!ta && !tx)) return;
    var text = ta ? ta.value.trim() : "";
    err.hidden = true;
    var body = {};
    if (ta && text !== String(it.summary || "").trim()) body.summary = text;
    if (tx && tx.value.trim() !== String(it.transcript || "").trim()) body.transcript = tx.value.trim();
    if (BD.isMessageKind(it.kind) && S.editDir !== BD.normDir(it.direction)) body.direction = S.editDir;
    if (!Object.keys(body).length) { cancelEntry(id); return; }
    if (ta && !text && it.kind === "note") { err.textContent = "Type the note first."; err.hidden = false; ta.focus(); return; }
    // A Recorded call's transcript is fixed, never emptied (#1097; the server refuses it too).
    if ("transcript" in body && !body.transcript && it.check) {
      err.textContent = "The transcript can't be empty. Press Cancel to keep it as it was."; err.hidden = false; tx.focus(); return;
    }
    var part = S.editPart;
    setBusy(btn, true);
    Api.patch(Api.path("interactions", id), body).then(function () {
      return reload().then(function () {
        focusOn(editReturn(id, part), editReturn(id, null), '#cd-history li[data-interaction="' + id + '"]', "#cd-hist-h");
        BD.toast(savedWords(it, body), { kind: "ok" });
      });
    }, function (e) { setBusy(btn, false); err.textContent = errText(e); err.hidden = false; (ta || tx).focus(); });
  }

  function savedWords(it, body) {
    if (!it.check) return "Entry saved.";
    if ("transcript" in body && "summary" in body) return "Call summary and transcript saved.";
    if ("transcript" in body) return "Transcript saved.";
    return "summary" in body ? "Call summary saved." : "Entry saved.";
  }

  /** A BD admin takes a wrong entry off the history, after asking. */
  function deleteEntry(id) {
    var it = interactionOf(id);
    if (!it) return;
    var what = kindWord(it);
    BD.dialog({ title: "Delete this " + what.charAt(0).toLowerCase() + what.slice(1) + "?",
      text: "It comes off " + entryFirst(it) + "'s history for good. This can't be undone.",
      yes: "Delete", no: "Cancel", danger: true })
      .then(function (yes) {
        if (!yes) { focusOn('[data-act="entry-delete"][data-entry="' + id + '"]', "#cd-hist-h"); return null; }
        return Api.del(Api.path("interactions", id)).then(function () {
          return reload().then(function () { focusOn("#cd-hist-h"); BD.toast("Entry deleted.", { kind: "ok" }); });
        }, fail);
      });
  }

  // ── Draft follow-up email (Gmail follow-up drafts) ─────────────────────────────────────────
  /** This page again, with the call whose email opens by itself when Google sends the person back. */
  function draftReturnTo(id) {
    return "/bd/contact.html?id=" + encodeURIComponent(S.id) + (fromWeek() ? "&from=week" : "") + "&draft=" + encodeURIComponent(id);
  }

  function draftButton(id) { return root.querySelector('[data-act="gmail-draft"][data-entry="' + id + '"]'); }

  /** Where focus goes when the button it came from is gone: the name for the header's, History for a call's. */
  function draftHome(id) { return isHead(id) ? "#cd-title" : "#cd-hist-h"; }

  /** The button's draft: "contact" for the header's, else the call's id. */
  function draftEntry(btn) {
    var v = btn.getAttribute("data-entry");
    return isHead(v) ? HEAD : Number(v);
  }

  /** The button: connect first when Gmail is known not to be connected, else the email sheet. */
  function startDraft(id) {
    var g = S.gmail;
    if (confirmFirst()) { openConfirmFirst(id); return; }
    if (g && g.available && !g.connected) { askConnect(id, g.message); return; }
    openDraft(id);
  }

  /** "Confirm the email first": the email's confirm box (BD.unconfirmed), by the button that asked for the
   *  draft `id` (else the header's). Confirmed puts the focus back on that button, which then reads Draft
   *  email; after Wrong, remove it is off, so the focus goes to the name or History. Never the sheet. */
  function openConfirmFirst(id) {
    var btn = draftButton(id) || draftButton(HEAD);
    if (!btn || !confirmFirst() || draftBlock()) return;
    var at = btn.getAttribute("data-entry");
    var back = function () { focusOn(draftButton(at), draftHome(at)); };
    var o = uncOpts("email");
    o.done = function (r, act) { settledValue("email", act, back, r); };
    BD.unconfirmed.open(btn, o);
  }

  /** "Connect your Gmail once": Google asks the person, then sends them back to this call's email. */
  function askConnect(id, why) {
    var ended = why && /ended/i.test(why) ? why + " " : "";
    BD.dialog({ title: "Connect your Gmail once",
      text: ended + "Google asks you to let the CRM save drafts in your Gmail and read your signature. The CRM never sends an email: you send it from Gmail yourself.",
      yes: "Connect Gmail", no: "Not now" })
      .then(function (yes) {
        if (!yes) { focusOn(draftButton(id), draftHome(id)); return null; }
        return BD.gmail.connect(draftReturnTo(id)).then(null, function (e) {
          fail(e);
          focusOn(draftButton(id), draftHome(id));
        });
      });
  }

  /** The header's "written from" line: the call Claude wrote from, or a check-in (BDDraft's sourceFor). */
  function headSource(call) {
    if (call === null) return { k: "Check-in", text: "No call with a summary yet, so Claude wrote a short check-in." };
    var it = interactionOf(call);
    return { k: "From the call", text: it ? kindWord(it) + ", " + dayWord(it.occurred_at) : "A logged call" };
  }

  /** The email pop-up (BDDraft, the shared part, #989) for call `id` (or the header's, `id` "contact"):
   *  Claude's words (or the ones kept from a refused save), Subject and Body to change, then Save to Gmail
   *  drafts. `auto`: opened by itself on the way back from Google, with no button pressed, so closing it
   *  puts focus on the button. This page decides whether it may open, which routes write and save it,
   *  and where focus goes. */
  function openDraft(id, auto) {
    if (window.BDDraft.isOpen()) return;
    var head = isHead(id);
    var it = head ? null : interactionOf(id);
    // confirmFirst(): a second guard; startDraft and resumeDraft already send an Unconfirmed email to the
    // confirm box, so this only stops a future caller from opening the sheet To it.
    if ((head ? !headDraftShown() : (!it || !mayDraft(it))) || draftBlock() || confirmFirst()) return;
    var c = S.c, g = S.gmail;
    window.BDDraft.open({
      key: id,
      contact: head ? S.id : null,
      fromCall: head,
      title: (head ? "Email to " : "Follow-up email to ") + first(),
      from: g && g.connected && g.email ? g.email : "",
      to: { name: c.name, email: c.email },
      source: head ? null : { k: "From the call", text: kindWord(it) + ", " + dayWord(it.occurred_at) },
      sourceFor: headSource,
      waitText: head ? "Claude is writing the email..." : "Claude is writing the email from the call...",
      again: head ? "Draft email" : "Draft follow-up email",
      preview: function () {
        return head ? Api.post(Api.path("contacts", S.id, "gmail-draft", "preview"), {})
          : Api.post(Api.path("interactions", id, "gmail-draft", "preview"), {});
      },
      save: function (w) {
        return head
          ? Api.post(Api.path("contacts", S.id, "gmail-draft"), { subject: w.subject, body: w.body, interaction_id: w.call == null ? null : w.call })
          : Api.post(Api.path("interactions", id, "gmail-draft"), { subject: w.subject, body: w.body });
      },
      connectTo: draftReturnTo(id),
      auto: auto,
      returnFocus: function () { return draftButton(id) || root.querySelector(draftHome(id)); },
      refocus: function () { focusOn(draftButton(id), draftHome(id)); },
      saved: function () { return reload(); },
      gmailRefused: function () {
        BD.gmail.status(true).then(function (gs) { if (gs) { S.gmail = gs; BD.gmail.set(gs); } });
      },
      addressChanged: function () { addressChanged().then(null, fail); },
      // The company was archived since the page was drawn (#1019: the server's 409 "Restore <Company>
      // first.", fields.company): the pop-up has closed (keeping any words typed for after a restore), the
      // refusal is a toast, and the page reads the contact again: the archived notice shows, with focus on it.
      companyRefused: function (e) {
        BD.toast(errText(e), { kind: "error" });
        addressChanged().then(function () { focusOn("#cd-archived", "#cd-title"); }, fail);
      },
    });
  }

  /** Back from Google with &draft=<call> (or &draft=contact, the header's): once connected, that email
   *  opens; the address forgets it either way. */
  function resumeDraft(code) {
    var id = BD.qs("draft");
    if (!id) return;
    try {
      var params = new URLSearchParams(location.search);
      params.delete("draft");
      history.replaceState(history.state, "", location.pathname + "?" + params.toString() + (location.hash || ""));
    } catch (e) { /* the address keeps it */ }
    // Opened from the Contacts list's Draft email (no ?gmail= from Google): the header's button, pressed,
    // so Connect Gmail comes first when it is not connected. Off (no email, archived, not set up): the
    // header already says why beside the button, so nothing opens.
    if (code == null && isHead(id)) {
      if (headDraftShown() && !draftBlock()) startDraft(HEAD);
      return;
    }
    if (code !== "connected") return;
    // An Unconfirmed email (#1068): the confirm box, by the button the draft would have come from.
    var next = function (key) { if (confirmFirst()) openConfirmFirst(key); else openDraft(key, true); };
    if (isHead(id)) { if (headDraftShown() && !draftBlock()) next(HEAD); return; }
    if (!/^\d+$/.test(id)) return;
    var it = interactionOf(Number(id));
    if (it && mayDraft(it) && !draftBlock()) next(Number(id));
  }

  function redrawComposer(focusSel) {
    var slot = $("cd-compose-slot");
    if (!slot) return;
    slot.innerHTML = composerHtml();
    if (focusSel) { var f = $(focusSel); if (f) f.focus(); }
  }

  function saveNote(btn) {
    var ta = $("cd-note-text"), err = $("cd-note-err");
    var text = ta.value.trim();
    err.hidden = true;
    if (!text) { err.textContent = "Type the note first."; err.hidden = false; ta.focus(); return; }
    setBusy(btn, true);
    Api.post(Api.path("contacts", S.id, "interactions"), { kind: "note", summary: text, occurred_at: BD.bizNowISO(S.today) }).then(function () {
      S.composing = false;
      return reload().then(function () { focusOn("#cd-note"); BD.toast("Note saved.", { kind: "ok" }); });
    }, function (e) { setBusy(btn, false); err.textContent = errText(e); err.hidden = false; });
  }

  // ── side: This year, Details, Others, Archive ──────────────────────────────────────────────
  var YEAR_PILL = {
    on_track: ["ok", "On track", "check"], behind: ["warn", "Behind", null],
    never: ["info", "Never reached", null], complete: ["ok", "Done for the year", "check"],
  };

  function yearHtml(c) {
    var freq = Number(c.frequency_per_year) || 0, t = Number(c.touches_this_year) || 0;
    var p = YEAR_PILL[c.cadence_status] || ["neutral", c.cadence_status, null];
    var bar;
    if (freq > 0 && freq <= 12) {
      var segs = "";
      for (var i = 0; i < freq; i++) segs += "<span" + (i < t ? ' class="is-done"' : "") + "></span>";
      bar = '<div class="seg-bar cd-year-bar" role="img" aria-label="' + esc(t + " of " + freq) + ' live talks this year">' + segs + "</div>";
    } else {
      bar = '<div class="progress cd-year-bar" role="img" aria-label="' + esc(t + " of " + freq) + ' live talks this year">' +
        '<div class="progress-fill" data-w="' + (freq > 0 ? Math.min(100, Math.round(100 * t / freq)) : 0) + '"></div></div>';
    }
    var due;
    if (c.cadence_status === "behind") due = "Due for a live talk";
    else if (c.cadence_status === "never" || !c.next_due_date) due = "No live talk yet.";
    else due = "Next one due by <strong>" + esc(BD.fmtDay(c.next_due_date, S.today)) + "</strong>";
    return '<section id="cd-year" class="card cd-year" aria-labelledby="cd-year-h">' +
      '<div class="cd-card-head"><h2 class="cd-card-title" id="cd-year-h">This year</h2>' +
      '<span class="pill pill-' + p[0] + '">' + (p[2] ? ico(p[2], 14) : "") + esc(p[1]) + "</span></div>" +
      '<p class="cd-year-num"><span class="cd-big">' + esc(t + " of " + freq) + '</span><span class="cd-year-unit">live talks</span></p>' +
      bar + '<p class="cd-year-due">' + due + "</p></section>";
  }

  // ── side: Follow-up cadence ────────────────────────────────────────────────────────────────
  /** "2027-01-31" -> "Jan 31", "Jan 31, 2027" in another year than this (Central) one. */
  function monDay(iso) { return BD.fmtMonthDay(iso, S.today); }
  /** The BD cadence everyone follows unless a contact has an override: weekly, monthly or quarterly. */
  function globalCadence() {
    var w = S.settings && S.settings.bd_cadence;
    return w === "weekly" || w === "monthly" || w === "quarterly" ? w : "";
  }
  function overrideActive(c) { return c.category !== "maintenance" && c.cadence_source === "override" && !!c.cadence_override_until; }
  /** The cadence the contact follows now: the active override, else the global one. */
  function cadenceWord(c) { return (overrideActive(c) ? c.cadence_override : c.cadence) || globalCadence(); }
  function capital(w) { return w ? w.charAt(0).toUpperCase() + w.slice(1) : ""; }
  var MAINT_RULE = "A follow-up comes due 120 days after the last call, meeting, email or text.";
  /** True when the account's restore day (c.cadence_from, #1018) sets the next follow-up date: it is the
   *  restore day + 120 days, so the last-follow-up rule above would not explain it. */
  function restoreSetsDue(c) {
    return !!(c.cadence_from && c.maintenance_due_date &&
      BDCore.addDays(c.cadence_from, BDCore.MAINTENANCE_TOUCH_DAYS) === c.maintenance_due_date);
  }

  function cadenceHtml(c) {
    var line, sub = "", pill = "";
    if (c.category === "maintenance") {
      sub = MAINT_RULE;
      if (c.maintenance_due) {
        line = "Follow-up due now.";
        pill = '<span class="pill pill-warn">Due now</span>';
        if (!c.last_followup_at) sub = "No follow-up logged yet. " + sub;
      } else if (c.start_week && c.maintenance_due_date === c.start_week && c.start_week > BD.bizWeekStart(S.today)) {
        line = "First follow-up: week of " + monDay(c.start_week) + ".";      // the account's Start week (#866)
      } else if (c.maintenance_due_date) {
        line = "Next follow-up due " + monDay(c.maintenance_due_date) + ".";
        if (restoreSetsDue(c)) sub = "Restored " + monDay(c.cadence_from) + ". The next follow-up comes due 120 days after the restore.";
      } else line = "No follow-up logged yet.";
    } else if (overrideActive(c)) {
      var back = globalCadence();
      line = "Follow up " + cadenceWord(c) + " until " + monDay(c.cadence_override_until) + ", then back to " + (back || "the BD cadence") + ".";
      pill = '<span class="pill pill-info">Override</span>';
    } else {
      var w = cadenceWord(c);
      line = w ? "Follow up " + w + "." : "Follows the BD cadence.";
    }
    var edit = S.canFreq && !archived()
      ? '<button type="button" class="btn cd-edit-btn" data-act="cadence">' + ico("pencil", 18) +
        (c.category === "maintenance" ? "Change live talks a year" : "Change cadence") + "</button>" : "";
    return '<section id="cd-cadence" class="card cd-cadence" aria-labelledby="cd-cad-h">' +
      '<div class="cd-card-head"><h2 class="cd-card-title" id="cd-cad-h">Follow-up cadence</h2>' + pill + "</div>" +
      '<p class="cd-cad-line">' + esc(line) + "</p>" +
      (sub ? '<p class="cd-cad-sub">' + esc(sub) + "</p>" : "") + edit + "</section>";
  }

  function pair(label, value, cls) {
    return '<div class="cd-kv-item' + (cls ? " " + cls : "") + '"><dt>' + esc(label) + "</dt><dd>" + value + "</dd></div>";
  }
  function plain(v) { return v == null || v === "" ? '<span class="cd-none-val">None</span>' : esc(v); }

  /** Results waiting (#1104): the email or phone is empty and the results box below holds one of that kind to
   *  pick. Only while the box is there (Find email's switch on; the server says false with it off anyway) and
   *  the account is not archived (nobody picks there until it is restored: the box has no Use). */
  function waitingField(kind) {
    var f = S.find;
    if (!f || archived() || !S.c) return false;
    // The box's own flag (FindEmail's results_waiting_*), which every Use / Not them answer brings, beside
    // the contact's still-empty field.
    var mark = {}; mark["results_waiting_" + kind] = f["results_waiting_" + kind];
    mark.email = S.c.email; mark.phone = S.c.phone; mark.phone_e164 = S.c.phone_e164;
    return BD.waiting.on(mark, kind);
  }
  /** Opened from a list's "Found, pick one" (#1104, BD.waiting: its link ends in #cd-find): the results box,
   *  Details unfolded on a phone, the focus on it. Once, on the first draw. */
  function landOnFind() {
    if (location.hash !== "#cd-find" || !$("cd-find")) return;
    var fold = $("cd-details-fold");
    if (fold) fold.open = true;
    focusOn("#cd-find");
  }

  /** The empty field's link to the box, "Found on the web, pick one" (#1104). */
  function waitingHtml(c, kind) {
    return BD.waiting.linkHTML({ kind: kind, name: c.name, href: "#cd-find", page: true, act: "find-go" });
  }

  function detailsHtml(c) {
    var phone = c.phone || c.phone_e164;
    var href = BD.telHref(c);
    var num = BD.fmtPhone(phone);
    var phoneVal = phone && href
      ? '<a class="cd-tel" href="' + esc(href) + '" aria-label="Call ' + esc(c.name) + ", " + esc(num) + '">' + esc(num) + "</a>"
      : !phone && waitingField("phone") ? waitingHtml(c, "phone") : plain(phone);
    // An Unconfirmed phone (#1066) still calls: its link sits in the caution style, the warning sign in front.
    if (phone && c.unconfirmed_phone) phoneVal = BD.unconfirmed.valueHTML(uncOpts("phone"), phone && href ? phoneVal : esc(num || phone));
    // An Unconfirmed email is text, never a Gmail link, until somebody confirms it (#1064 settled question 8);
    // so is anyone's at an Archived account, until it is restored (#1019).
    var emailVal = c.email && c.unconfirmed_email ? BD.unconfirmed.valueHTML(uncOpts("email"), BD.unconfirmed.emailHTML(c.email))
      : c.email && !c.archived_at && mailHref(c.email) ? '<a data-act="mail-detail" href="' + esc(mailHref(c.email)) + '"' + NEW_TAB + '>' + esc(c.email) + "</a>"
      : !c.email && waitingField("email") ? waitingHtml(c, "email") : plain(c.email || "");
    var imp = IMPORTANCE.filter(function (x) { return x[0] === Number(c.importance); })[0];
    var sw = S.canEdit
      ? '<span class="cd-switch"><button type="button" class="switch" role="switch" id="cd-confirm" data-act="confirm-toggle" aria-checked="' + (c.confirmed ? "true" : "false") +
        '" aria-labelledby="cd-confirm-label"></button><span class="cd-switch-word" aria-hidden="true">' + (c.confirmed ? "Yes" : "No") + "</span></span>"
      : (c.confirmed ? "Yes" : "No");
    // Two lists, so the box of what Find email found sits right under Email, before the rest.
    var reach = pair("Phone", phoneVal) + pair("City", plain(c.city)) +
      pair("Email", emailVal, "cd-kv-full");
    var rows = '<div class="cd-kv-rule" aria-hidden="true"></div>' +
      pair("Industry", plain(c.industry)) + pair("Lead source", plain(c.lead_source)) +
      pair("Stage", plain(c.stage)) + pair("Importance", plain(imp ? imp[1] : "")) +
      pair("Owner", plain(c.owner && c.owner.name)) + pair("Co-owner", plain(c.co_owner && c.co_owner.name)) +
      (c.category === "maintenance" ? pair("Category", "Maintenance") + pair("Account type", plain(c.account_type)) : "") +
      (c.category === "maintenance" ? pair("Live talks a year", plain(c.frequency_per_year))
        : pair("Follow-up cadence", plain(capital(cadenceWord(c)) + (overrideActive(c) ? " until " + monDay(c.cadence_override_until) : "")),
          overrideActive(c) ? "cd-kv-full" : "")) +
      '<div class="cd-kv-item"><dt id="cd-confirm-label">Still the right person?</dt><dd>' + sw + "</dd></div>" +
      ((c.tags || []).length ? pair("Tags", '<span class="wrap-row cd-tags">' + c.tags.map(function (t) { return '<span class="pill pill-neutral">' + esc(t) + "</span>"; }).join("") + "</span>", "cd-kv-full") : "") +
      (c.notes ? pair("Notes", '<span class="cd-pre">' + esc(c.notes) + "</span>", "cd-kv-full") : "");
    // A manager gets the cadence sheet only (never the full form): the same one the cadence card opens.
    var edit = S.canEdit ? "Edit details" : (S.cadenceOnly && !archived() ? "Edit follow-up cadence" : "");
    return '<section id="cd-details" class="card cd-details" aria-labelledby="cd-det-h">' +
      '<details class="cd-fold" id="cd-details-fold"><summary class="cd-fold-sum"><h2 class="cd-card-title" id="cd-det-h">Details</h2>' +
      '<span class="cd-fold-chev" aria-hidden="true">' + ico("chev-down", 20) + "</span></summary>" +
      '<dl class="cd-kv">' + reach + "</dl>" + findBoxHtml() + '<dl class="cd-kv">' + rows + "</dl>" +
      (edit ? '<button type="button" class="btn cd-edit-btn" data-act="edit">' + ico("pencil", 18) + esc(edit) + "</button>" : "") +
      "</details></section>";
  }

  function othersHtml(c) {
    var name = c.company ? c.company.name : "this company";
    var body;
    if (S.others === null) body = '<div class="skeleton cd-skel-line"></div>';
    else if (S.others === "failed") body = '<p class="cd-empty-line">Could not load them.</p>';
    else if (!S.others.length) {
      body = '<p class="cd-empty-line">No one else here yet.</p>' +
        // Never into an Archived account (#1017): its people stay off every list until it is restored.
        (S.canAdd && c.company && !archived() ? '<a class="btn cd-add-someone" href="' + esc(BD.pageHref("/bd/add.html?company=", c.company.id)) + '">' + ico("plus", 18) + "Add someone</a>" : "");
    } else {
      body = '<ul class="cd-others">' + S.others.map(function (o) {
        return '<li class="cd-other' + BD.primaryClass(o) + '">' + BD.avatarHTML(o.name, "sm") + '<span class="who"><a class="who-name" href="' + esc(BD.pageHref("/bd/contact.html?id=", o.id)) + '">' +
          esc(o.name) + "</a>" + (o.title ? '<span class="who-sub">' + esc(o.title) + "</span>" : "") + "</span></li>";
      }).join("") + "</ul>";
    }
    return '<section id="cd-others" class="card cd-others-card" aria-labelledby="cd-oth-h">' +
      '<h2 class="cd-card-title" id="cd-oth-h">Others at ' + esc(name) + "</h2>" + body + "</section>";
  }

  function archiveHtml() {
    if (!mayArchive() || archived()) return "";
    return '<button type="button" class="btn btn-tertiary cd-archive" data-act="archive">' + ico("archive", 18) + "Archive company" +
      '<span class="sr-only"> ' + esc(companyName()) + "</span></button>";
  }

  /** Archive company (#1017) and Delete for good (#853, BD.mayDeleteContact), side by side at the foot of the side
   *  column. */
  function leaveHtml() {
    var del = BD.mayDeleteContact(S.can, S.me && S.me.user, S.c)
      ? '<button type="button" class="btn btn-tertiary cd-delete" data-act="delete">' + ico("trash", 18) + "Delete for good</button>"
      : "";
    var both = archiveHtml() + del;
    return both ? '<div class="cd-leave">' + both + "</div>" : "";
  }

  function callbarHtml() {
    var call = callLink();
    var log = logItems().length ? logButton(" cd-callbar-log") : "";
    if (!call && !log) return "";
    return '<div class="cd-callbar show-phone' + (call ? "" : " is-log-only") + '">' + call + log + "</div>";
  }

  // ── Find email (#998) ──────────────────────────────────────────────────────────────────────
  /** Use and Not them under a found detail (#999): anyone who can edit the contact (can.edit_contact, never
   *  a BD manager), on a contact not archived, whether or not anything is still missing. */
  function mayTake() { return !!S.find && S.canEdit && !archived(); }

  /** Find email's state from the server (the contact's find_email, or a Use / Not them answer). */
  function setFind(v) { S.find = v || null; }

  // An http or https link as it may be put in an href, or "" (then it is shown as text only): BD's shared
  // check (BD.webHref, moved there for the Unconfirmed values' page link, #1066), and its host.
  var webHref = BD.webHref, hostOf = BD.hostOf;
  /** A link's words: the address without its scheme, cut to a line. */
  function linkWords(u) {
    var t = String(u || "").replace(/^https?:\/\//i, "").replace(/\/$/, "");
    return t.length > 60 ? t.slice(0, 59) + "…" : t;
  }

  function findMark(d) {
    if (d.found) return '<span class="pill pill-ok cd-find-mark">Found on a page</span>';
    return '<span class="pill pill-neutral cd-find-mark">' + (d.kind === "email" ? "A guess, not found" : "A guess") + "</span>";
  }
  /** The Found detail the Nightly search put into Details, while it is still there (#1066, settled
   *  question 24): a caution pill, and Confirmed / Wrong, remove instead of Use / Not them. One it filled
   *  that somebody has since typed over is an ordinary shown one. */
  function findFilledHtml(d) {
    if (!d.unconfirmed) return "";
    return '<span class="pill pill-warn cd-find-filled">Filled in by the nightly search, not confirmed' +
      (d.provider === "apollo" ? ". From Apollo" : "") + "</span>";
  }
  function findShownStatus(d) { return d.status === "shown" || (d.status === "filled" && !d.unconfirmed); }

  function findValueHtml(d) {
    if (d.kind === "phone") return '<span class="cd-find-val">' + esc(BD.fmtPhone(d.value)) + "</span>";
    // An email may break after its @ and before the domain's first dot, not mid-word (nor before
    // ".com"), in the narrow side column.
    if (d.kind === "email") return '<span class="cd-find-val">' + esc(d.value).replace(/@([^.@]*)\./, "@<wbr>$1<wbr>.") + "</span>";
    var href = webHref(d.value);
    return href ? '<a class="cd-find-val cd-find-link" href="' + esc(href) + '"' + NEW_TAB + ">" + esc(linkWords(href)) + "</a>"
      : '<span class="cd-find-val">' + esc(d.value) + "</span>";
  }

  var USE_WORDS = { email: "Use this email", phone: "Use this phone" };
  /** Use this email / Use this phone on a shown email or phone, Not them on any shown one. */
  function findActsHtml(d) {
    var shown = d.kind === "phone" ? BD.fmtPhone(d.value) : d.value;
    if (d.unconfirmed) {
      if (!mayConfirmValue()) return "";
      return '<div class="cd-find-acts"><button type="button" class="btn btn-sm" data-act="find-confirm" data-detail="' + esc(d.id) +
        '" aria-label="' + esc("Confirmed: " + shown) + '">Confirmed</button>' +
        '<button type="button" class="btn btn-sm btn-tertiary" data-act="find-remove" data-detail="' + esc(d.id) +
        '" aria-label="' + esc("Wrong, remove: " + shown) + '">Wrong, remove</button></div>';
    }
    if (!findShownStatus(d) || !mayTake()) return "";
    var use = USE_WORDS[d.kind]
      ? '<button type="button" class="btn btn-sm" data-act="find-use" data-detail="' + esc(d.id) + '" aria-label="' +
        esc(USE_WORDS[d.kind] + ": " + shown) + '">' + esc(USE_WORDS[d.kind]) + "</button>" : "";
    return '<div class="cd-find-acts">' + use +
      '<button type="button" class="btn btn-sm btn-tertiary" data-act="find-not-them" data-detail="' + esc(d.id) +
      '" aria-label="' + esc("Not them: " + shown) + '">Not them</button></div>';
  }

  /** Where a result came from: "From Apollo" (linking the person's Apollo record) or "From <host>". */
  function fromWords(x, src) { return x.provider === "apollo" ? "From Apollo" : "From " + hostOf(src); }

  function findItemHtml(d) {
    var src = webHref(d.source_url);
    return '<li class="cd-find-item" data-detail="' + esc(d.id) + '">' +
      '<div class="cd-find-top">' + findValueHtml(d) + findMark(d) + findFilledHtml(d) +
      (d.status === "used" ? '<span class="pill pill-ok cd-find-used">Used</span>' : "") + "</div>" +
      (src ? '<a class="cd-find-src" href="' + esc(src) + '"' + NEW_TAB + ">" + esc(fromWords(d, src)) + "</a>" : "") +
      (d.reason ? '<p class="cd-find-why">' + esc(d.reason) + "</p>" : "") + findActsHtml(d) + "</li>";
  }

  /** The foot's word on the next look (#1105): for an empty field that waits, the Central date after which the
   *  Nightly search looks again (FindEmail's looks_again_email / _phone), led by "Nothing found yet." when a
   *  finished search found nothing for it (nothing_found_email / _phone). A date already past (the contact waits
   *  its turn) reads "on one of the coming nights". One line when both fields read the same, else one per field
   *  ("Email: ", "Phone: "). Null for a field with no date. */
  function findNextWords(date, nothing) {
    if (!date) return null;
    var when = date < S.today ? "on one of the coming nights." : "after " + monDay(date) + ".";
    return (nothing ? "Nothing found yet. " : "") + "The nightly search looks again " + when;
  }

  function findNextHtml(f) {
    var e = findNextWords(f.looks_again_email, f.nothing_found_email);
    var p = findNextWords(f.looks_again_phone, f.nothing_found_phone);
    function line(words) { return '<p class="cd-find-when cd-find-next">' + esc(words) + "</p>"; }
    if (e && p && e !== p) return line("Email: " + e) + line("Phone: " + p);
    return e || p ? line(e || p) : "";
  }

  /** The box in Details, under Email (a named group, so the focus can land on it after Not them): nothing
   *  until a search has ended or found something. A search the Nightly search has open shows nothing of its
   *  own (#1103: the page does not watch it); its results show the next time the contact is read. */
  function findBoxHtml() {
    var f = S.find;
    var run = (f && f.run) || {}, details = (f && f.details) || [];
    var ended = run.state === "done" || run.state === "failed";
    if (!f || (!details.length && !ended)) return "";
    var lines = '<p class="cd-find-warn">' + ico("warning", 16) + "Check this is the right person before you use it.</p>";
    if (run.state === "failed") {
      lines += '<p class="cd-find-failed">' + esc(["The search didn't work.", run.failure || ""].filter(Boolean).join(" ")) + "</p>";
    } else if (run.state === "done" && !details.length) {
      lines += '<p class="cd-find-none">Nothing was found for ' + esc(first()) + " on the web.</p>";
    }
    var list = details.length ? '<ul class="cd-find-list">' + details.map(findItemHtml).join("") + "</ul>" : "";
    var when = (f.searched_on ? '<p class="cd-find-when">Searched on ' + esc(monDay(f.searched_on)) + "</p>" : "") + findNextHtml(f);
    return '<div id="cd-find" class="cd-find" role="group" aria-labelledby="cd-find-h"><h3 class="cd-find-h" id="cd-find-h">Found on the web</h3>' +
      lines + list + (when ? '<div class="cd-find-foot">' + when + "</div>" : "") + "</div>";
  }

  /** Where the focus is inside `el` (Details, or the header: `scope`, a selector for it), as a selector
   *  that finds the same control once it is drawn again, or null. */
  function focusWithin(el, scope) {
    var a = document.activeElement;
    if (!a || a === el || !el.contains(a)) return null;
    if (a.id) return "#" + a.id;
    // A found detail's Use / Not them (#999): that detail's own button, not the first of its kind.
    var det = a.getAttribute("data-detail") ? '[data-detail="' + a.getAttribute("data-detail") + '"]' : "";
    if (a.getAttribute("data-act")) return (scope || "#" + el.id) + ' [data-act="' + a.getAttribute("data-act") + '"]' + det;
    return null;
  }

  /** Draw Find email's box again (Details), keeping a phone's fold as it was and the focus on the control
   *  that had it (the box itself when that control is gone, as after Not them). The header shows nothing of
   *  Find email any more (#1103). */
  function redrawFind() {
    if (!S.c) return;
    var el = $("cd-details");
    if (!el) return;
    var fold = $("cd-details-fold"), open = !!(fold && fold.open);
    var had = focusWithin(el), hadAny = el.contains(document.activeElement);
    el.outerHTML = detailsHtml(S.c);
    var again = $("cd-details-fold");
    if (again && open) again.open = true;
    syncFold();
    if (hadAny) focusOn(had || "#cd-find", "#cd-find", "#cd-det-h");
  }

  function foundDetail(id) {
    return ((S.find && S.find.details) || []).filter(function (d) { return String(d.id) === String(id); })[0] || null;
  }

  /** Use this email / Use this phone (#999). Details holding another value by now (typed in meanwhile) is
   *  the server's 409 with fields.replace: ask, and send again with replace only on yes. */
  function useFound(btn, replace) {
    var d = foundDetail(btn.getAttribute("data-detail"));
    if (!d) return;
    var shown = d.kind === "phone" ? BD.fmtPhone(d.value) : d.value;
    setBusy(btn, true);
    Api.post(Api.path("contacts", S.id, "found-details", d.id, "use"), replace ? { replace: true } : {}).then(function (r) {
      var dup = (r && r.possible_duplicates || [])[0];
      // On a phone Details is a fold the person opened to press Use: the page drawn again keeps it open.
      var fold = $("cd-details-fold"), open = !!(fold && fold.open);
      return reload().then(function () {
        var again = $("cd-details-fold");
        if (again && open) again.open = true;
        focusOn(d.kind === "email" ? '#cd-details [data-act="mail-detail"]' : "#cd-details .cd-tel", "#cd-find", "#cd-det-h");
        if (dup) BD.toast("Saved. " + BD.dupWords(dup), { kind: "info", ms: 8000 });
        else BD.toast(d.kind === "email" ? "Email saved to Details." : "Phone saved to Details.", { kind: "ok" });
      });
    }, function (e) {
      setBusy(btn, false);
      if (!replace && e && e.status === 409 && e.fields && e.fields.replace) {
        return BD.dialog({ title: "Replace " + first() + "'s " + d.kind + "?",
          text: e.fields.replace.replace(/\.$/, "") + ". Use " + shown + " instead?", yes: "Replace", no: "Keep it" })
          .then(function (yes) {
            if (yes) useFound(btn, true);
            else focusOn(btn);
          });
      }
      fail(e);
    });
  }

  /** Not them (#999): that one found detail is hidden for good; nothing on the contact changes. */
  function notThem(btn) {
    var d = foundDetail(btn.getAttribute("data-detail"));
    if (!d) return;
    setBusy(btn, true);
    Api.post(Api.path("contacts", S.id, "found-details", d.id, "not-them"), {}).then(function (r) {
      setFind(r.find_email);
      redrawFind();
      // The last email to pick gone: Draft email's reasons (the header's and each call's) say to add one now.
      syncHeadDraft();
      if (!S.editing) redrawHistory();
      focusOn("#cd-find", "#cd-det-h");
      BD.toast("Hidden. It won't be suggested again.", { kind: "ok" });
    }, function (e) { setBusy(btn, false); fail(e); });
  }

  // ── Unconfirmed email and phone (#1066, spec #1064) ────────────────────────────────────────
  /** Confirmed and Wrong, remove: anyone who can edit the contact (never a BD manager), not archived. */
  function mayConfirmValue() { return !!S.canEdit && !archived(); }

  /** BD.unconfirmed's options for the contact's email or phone. */
  function uncOpts(kind) {
    var c = S.c || {};
    return { kind: kind, mark: c["unconfirmed_" + kind], name: c.name, canAct: mayConfirmValue(), contactId: c.id,
             value: kind === "phone" ? BD.fmtPhone(c.phone || c.phone_e164) : c.email,
             done: function (r, act) { settledValue(kind, act, null, r); },
             stale: function (e) { BD.unconfirmed.close(false); fail(e); reload(); } };
  }

  /** The warning sign in Details: its confirm box. */
  function openUnconfirmed(sign) {
    var kind = sign.getAttribute("data-unc");
    if (!S.c || !S.c["unconfirmed_" + kind]) return;
    BD.unconfirmed.open(sign, uncOpts(kind));
  }

  /** After Confirmed or Wrong, remove: the contact, its Found details and History read again (the line
   *  names who), Details kept open on a phone, the focus on the field. `r` is the server's answer: a
   *  Possible duplicate Confirmed found is named in the toast, and the page shows its notice (#1070). */
  function settledValue(kind, act, back, r) {
    var fold = $("cd-details-fold"), open = !!(fold && fold.open);
    return reload().then(function () {
      var again = $("cd-details-fold");
      if (again && open) again.open = true;
      if (back) back();
      else if (act === "confirm") focusOn(kind === "email" ? '#cd-details [data-act="mail-detail"]' : "#cd-details .cd-tel", "#cd-det-h");
      else focusOn('#cd-details [data-act="edit"]', "#cd-det-h");
      BD.unconfirmed.settled(kind, act, r);
    });
  }

  /** Confirmed / Wrong, remove on the Find email box's filled detail (settled question 24). */
  function settleFound(btn, act) {
    var d = foundDetail(btn.getAttribute("data-detail"));
    if (!d) return;
    setBusy(btn, true);
    Api.post(act === "confirm" ? Api.path("contacts", S.id, "found-details", d.id, "confirm-value")
      : Api.path("contacts", S.id, "found-details", d.id, "remove-value"), {}).then(function (r) {
      return settledValue(d.kind, act, null, r);
    }, function (e) {
      setBusy(btn, false);
      fail(e);
      if (e && e.status === 409) reload();
    });
  }

  // ── the whole page ─────────────────────────────────────────────────────────────────────────
  function render() {
    var c = S.c;
    document.title = c.name + " · BD CRM · Treadwell";
    var bar = callbarHtml();
    document.body.classList.toggle("cd-has-callbar", !!bar);
    root.removeAttribute("aria-busy");
    root.innerHTML = backHtml() + headHtml(c) +
      '<div id="cd-ask-slot">' + askHtml() + "</div>" + snoozedHtml() + doneHtml() + returnWeekHtml() + noticesHtml(c) +
      '<div class="layout-2 cd-layout"><div class="cd-main">' + nextHtml() + historyHtml() + "</div>" +
      '<aside class="cd-side" aria-label="About ' + esc(c.name) + '">' + yearHtml(c) + cadenceHtml(c) + detailsHtml(c) + othersHtml(c) + leaveHtml() + "</aside></div>" +
      bar;
    Array.prototype.forEach.call(root.querySelectorAll("[data-w]"), function (el) { el.style.width = el.getAttribute("data-w") + "%"; });
    mountNext();
    syncFold();
  }

  function redrawOthers() {
    var el = $("cd-others");
    if (el) el.outerHTML = othersHtml(S.c);
  }

  /** Details is open at 768px and up, folded under its heading on a phone. */
  function syncFold() {
    var f = $("cd-details-fold");
    if (!f) return;
    var w = wide();
    if (w) f.open = true;
    var sum = f.querySelector("summary");
    if (sum) sum.tabIndex = w ? -1 : 0;
  }

  function renderNotFound() {
    document.title = "Contact not found · BD CRM · Treadwell";
    root.removeAttribute("aria-busy");
    root.innerHTML = '<div class="empty empty-page"><div class="empty-ico">' + ico("user-x", 24) + "</div>" +
      '<h1 class="empty-title">That contact isn\'t here</h1>' +
      '<p class="empty-text">It may have been merged into another contact or deleted for good, or the link may be wrong.</p>' +
      '<a class="btn btn-primary" href="/bd/contacts.html">Back to Contacts</a></div>';
  }

  function renderError(e) {
    root.removeAttribute("aria-busy");
    root.innerHTML = '<div class="error-box" role="alert"><p>' + esc(errText(e)) + "</p>" +
      '<button type="button" class="btn" data-act="retry">Try again</button></div>';
  }

  // ── actions ────────────────────────────────────────────────────────────────────────────────
  function openCall(mode, extra) {
    if (!window.BDCall || typeof window.BDCall.open !== "function") return;
    var o = {
      contact: S.c, task: taskOpen() ? S.task : null, mode: mode, startedAt: BD.bizNowISO(S.today),
      recommendation: S.rec, missed: S.missed, aiEnabled: aiEnabled(), canSend: S.canSend, onChange: onCallChange,
      returnFocus: callFocusTarget, noAnswerPopup: true,
    };
    if (extra) Object.keys(extra).forEach(function (k) { o[k] = extra[k]; });
    window.BDCall.open(o);
  }

  function openLogMenu(btn) {
    BD.menu(btn, logItems());
  }

  function onMenu(e) {
    var act = e.detail && e.detail.act;
    switch (act) {
      case "log-call": openCall("call", { logPast: true }); break;
      case "log-meeting": openCall("meeting", { logPast: true }); break;
      case "log-hosted": openCall("meeting", { focusOutcome: "hosted", logPast: true }); break;
      case "log-message": openCall("message", { logPast: true }); break;
      case "nrp": openCall("nrp"); break;
      case "log-note": startNote(); break;
      default: break;
    }
  }

  function startNote() {
    S.composing = true;
    redrawComposer("cd-note-text");
    var ta = $("cd-note-text");
    if (ta && ta.scrollIntoView) ta.scrollIntoView({ block: "center" });
  }

  /** Custom cadence (#1107): the same picker as This Week (BD.customCadence, named for the company), then
   *  the company's row comes off this week with the return week it named. Cancel changes nothing. While the
   *  choice is being saved and the page read again, a second press does nothing (S.snoozing), so it never
   *  answers "Only an open task can be skipped." for the press that is still on its way. With no open row it
   *  may act on (#1108), it sets the company's return week on the contact's owner's list instead (setReturnWeek). */
  function snooze() {
    var t = S.task;
    if (S.snoozing) return;
    if (!t || !taskOpen() || !mayActOnTask()) { setReturnWeek(false); return; }
    var co = companyName();
    BD.customCadence({ company: co, rowWeek: BD.bizWeekStart(S.today), today: S.today }).then(function (pick) {
      if (!pick || S.snoozing) return;
      S.snoozing = true;
      Api.post(Api.path("tasks", t.id, "snooze"), { return_week: pick.return_week }).then(function (res) {
        return reload().then(function () {
          S.snoozing = false;
          focusOn('[data-act="snooze-undo"]', "#cd-title");
          var week = (res && res.return_week) || pick.week;
          BD.toast(co + " is off this week's list. " + BD.backWords(week, S.today) + ".", { kind: "ok" });
        });
      }, function (e) { S.snoozing = false; fail(e); }).catch(function () { S.snoozing = false; });
    });
  }

  /** Set (no row to take off) or Change the company's return week on the contact's owner's list (#1108): the
   *  same picker, then PUT .../accounts/{id}/return-week naming the contact, so its history gets the line. A
   *  week whose Friday batch is built puts the company on that list at once (`placed`). The server takes off
   *  any open row of the company on that list, a Change too, and from the Friday batch to Monday the open copy
   *  of a carried row: the picker says "It comes off this week's list now" when this page's row is open or
   *  carried, and the toast says what came off (BD.returnWeekWords). */
  function setReturnWeek(change) {
    var c = S.c, co = companyName();
    var owner = change && S.rw ? S.rw.owner : c && c.owner;
    if (!c || !c.company || !owner || owner.id == null || S.snoozing) return;
    var offNow = taskOpen() || !!(S.task && S.task.status === "carried");
    BD.customCadence({ company: co, rowWeek: BD.bizWeekStart(S.today), today: S.today,
      text: offNow ? "" : "When should " + co + " come back on This Week? It does not count as done." }).then(function (pick) {
      if (!pick || S.snoozing) return;
      S.snoozing = true;
      Api.put(Api.path("contacts", "accounts", c.company.id, "return-week"),
        { return_week: pick.return_week, owner: owner.id, contact_id: c.id }).then(function (r) {
        var words = BD.returnWeekWords(co, r, S.today);
        return reload().then(function () {
          S.snoozing = false;
          focusOn('[data-act="rw-change"]', '[data-act="snooze-undo"]', "#cd-title");
          BD.toast(words, { kind: "ok" });
          BD.announce(words);
        });
      }, function (e) { S.snoozing = false; fail(e); if (e && e.status === 409) reload(); }).catch(function () { S.snoozing = false; });
    });
  }

  /** Clear (#1108): the return week goes, and nothing reopens; the company comes up as usual again. While a
   *  Custom cadence or Change is still being saved, or this Clear is, a press does nothing (S.snoozing), so the
   *  last write never quietly wins. */
  function clearReturnWeek(btn) {
    var c = S.c, co = companyName();
    if (!c || !c.company || !S.rw || S.snoozing) return;
    S.snoozing = true;
    setBusy(btn, true);
    Api.put(Api.path("contacts", "accounts", c.company.id, "return-week"),
      { return_week: null, owner: S.rw.owner.id, contact_id: c.id }).then(function () {
      var words = co + " has no return week now. It comes up on This Week as usual.";
      return reload().then(function () {
        S.snoozing = false;
        focusOn('[data-act="snooze"]', "#cd-title");
        BD.toast(words, { kind: "ok" });
        BD.announce(words);
      });
    }, function (e) { S.snoozing = false; setBusy(btn, false); fail(e); }).catch(function () { S.snoozing = false; });
  }

  function unsnooze(btn) {
    var t = S.task;
    if (!t) return;
    setBusy(btn, true);
    Api.post(Api.path("tasks", t.id, "reopen"), {}).then(function () {
      return reload().then(function () { focusOn("#cd-title"); BD.toast("Back on this week's list.", { kind: "ok" }); });
    }, function (e) { setBusy(btn, false); fail(e); });
  }

  function markDone(btn) {
    var t = S.task;
    if (!t) return;
    setBusy(btn, true);
    Api.post(Api.path("tasks", t.id, "done"), {}).then(function () {
      return reload().then(function () {
        focusOn('[data-act="done-undo"]', "#cd-title");
        BD.toast("Done. Nothing logged.", { kind: "ok", action: { label: "Undo", onClick: function () { undoDone(null); } } });
      });
    }, function (e) { setBusy(btn, false); fail(e); });
  }

  function undoDone(btn) {
    var t = S.task;
    if (!t) return;
    if (btn) setBusy(btn, true);
    Api.post(Api.path("tasks", t.id, "reopen"), {}).then(function () {
      return reload().then(function () { focusOn('[data-act="done"]', "#cd-title"); BD.toast("Back on this week's list.", { kind: "ok" }); });
    }, function (e) { if (btn) setBusy(btn, false); fail(e); });
  }

  function logSent(btn) {
    var kind = S.asking;
    setBusy(btn, true);
    Api.post(Api.path("contacts", S.id, "interactions"), { kind: kind, occurred_at: BD.bizNowISO(S.today) }).then(function (ans) {
      S.asking = null;
      // A text (or email) that reaches the count opens the No-answer email it made due, as the Log menu does (#992).
      var na = noAnswerFor({ noAnswer: ans && ans.no_answer_email, iid: ans && ans.interaction ? ans.interaction.id : null });
      return reload().then(function () {
        focusOn("#cd-hist-h");
        BD.toast((kind === "email" ? "Email" : "Text") + " logged. It is not a live talk.", { kind: "ok" });
        if (na) openNoAnswer(na, false);
      });
    }, function (e) { setBusy(btn, false); fail(e); });
  }

  function toggleConfirm(btn) {
    var next = !S.c.confirmed;
    setBusy(btn, true);
    Api.post(Api.path("contacts", S.id, "confirm"), { confirmed: next }).then(function () {
      return reload().then(function () {
        focusOn("#cd-confirm");
        BD.toast(next ? "Marked as still the right person." : "Marked as needs confirming.", { kind: "ok" });
      });
    }, function (e) { setBusy(btn, false); fail(e); });
  }

  function archive() {
    var a = S.account;
    if (!a) return;
    var w = BD.archiveConfirm(a.name, a.people);
    BD.dialog({ title: w.title, text: w.text, yes: "Archive company", no: "Cancel", danger: true,
      field: { label: "Why? (optional)", placeholder: "For example: call us next year", maxlength: 200 } })
      .then(function (yes) {
        if (!yes) return null;
        var body = { archived: true };
        var reason = typeof yes === "string" ? yes.trim() : "";
        if (reason) body.reason = reason;
        return BD.archiveCompany(a.id, body).then(function () {
          return reload().then(function () {
            focusOn('[data-act="restore"]', "#cd-title");
            BD.toast("Archived. " + a.name + " is off every list.", {
              kind: "ok", ms: 8000, action: { label: "Undo", onClick: function () { restore(null); } },
            });
          });
        }, fail);
      });
  }

  function deleteForGood(btn) {
    var c = S.c;
    BD.confirmDeleteContact(c.name)
      .then(function (yes) {
        if (!yes) return null;
        setBusy(btn, true);
        var away = function () {
          BD.store.set(BD.CONTACT_DELETED_KEY, c.name, { session: true });
          window.location.assign(BD.pageHref("/bd/contacts.html?company=", c.company && c.company.id));
        };
        return BD.deleteContact(S.id).then(away, function (e) {   // a 404 (deleted already) resolves too
          setBusy(btn, false);
          fail(e);
        });
      });
  }

  function restore(btn) {
    var a = S.account;
    if (!a) return;
    setBusy(btn, true);
    BD.archiveCompany(a.id, { archived: false }).then(function () {
      return reload().then(function () {
        focusOn('[data-act="archive"]', "#cd-title");
        BD.toast("Restored. " + a.name + " can come back on a weekly list.", { kind: "ok" });
      });
    }, function (e) { setBusy(btn, false); fail(e); });
  }

  function clearDuplicate(btn) {
    setBusy(btn, true);
    Api.patch(Api.path("contacts", S.id), { duplicate_of: null }).then(function () {
      return reload().then(function () { focusOn("#cd-title"); BD.toast("Marked as not a duplicate.", { kind: "ok" }); });
    }, function (e) { setBusy(btn, false); fail(e); });
  }

  function showMore() {
    var from = S.shown;
    S.shown += TIMELINE_STEP;
    redrawHistory();
    focusOn('[data-row="' + from + '"]', "#cd-hist-h");
  }

  function toggleTranscript(btn) {
    var box = $(btn.getAttribute("aria-controls"));
    if (!box) return;
    var open = btn.getAttribute("aria-expanded") === "true";
    btn.setAttribute("aria-expanded", open ? "false" : "true");
    box.hidden = open;
  }

  // ── the Edit details drawer ────────────────────────────────────────────────────────────────
  /** The select value for an owner ref: its id, KEEP for a workbook name with no login, "" for none. */
  function refValue(u) { return u ? (u.id != null ? String(u.id) : KEEP) : ""; }

  function ownerChoices(key) {
    var c = S.c;
    var current = key === "owner" ? c.owner : c.co_owner;
    var roles = key === "owner" ? ["salesperson"] : ["salesperson", "manager"];
    var skip = key === "co_owner" && c.owner && c.owner.id != null ? String(c.owner.id) : null;
    var seen = {}, out = [];
    function add(u) {
      var v = refValue(u);
      if (!v || seen[v] || v === skip) return;
      seen[v] = true;
      out.push([v, u.name]);
    }
    BD.withRole(S.users, roles).forEach(add);
    add(current);
    out.sort(function (a, b) { return String(a[1]).localeCompare(String(b[1])); });
    return out;
  }

  function same(list) { return list.map(function (v) { return [v, v]; }); }

  function fieldDefs() {
    var c = S.c;
    var all = [
      { key: "name", label: "Name", type: "text", required: true, get: function () { return c.name; } },
      { key: "title", label: "Title", type: "text", get: function () { return c.title; } },
      { key: "company", label: "Company", type: "company", required: true, get: function () { return c.company ? c.company.name : ""; } },
      { key: "phone", label: "Phone", type: "tel", get: function () { return c.phone; } },
      { key: "email", label: "Email", type: "email", get: function () { return c.email; } },
      { key: "city", label: "City", type: "text", get: function () { return c.city; } },
      { key: "industry", label: "Industry", type: "select", pairs: same(setting("industries")), blank: "Not set", get: function () { return c.industry; } },
      { key: "lead_source", label: "Lead source", type: "select", pairs: same(setting("lead_sources")), get: function () { return c.lead_source; } },
      { key: "stage", label: "Stage", type: "select", pairs: same(setting("stages")), blank: "None", get: function () { return c.stage; } },
      { key: "category", label: "Category", type: "select", pairs: [["bd", "BD"], ["maintenance", "Maintenance"]], get: function () { return c.category; } },
      { key: "account_type", label: "Account type", type: "select", pairs: same(setting("account_types")), blank: "Not set", optional: true, get: function () { return c.account_type; } },
      { key: "owner", label: "Owner", type: "select", pairs: ownerChoices("owner"), blank: "Nobody", get: function () { return refValue(c.owner); },
        patch: function (v) { return idPatch("owner_id", v); } },
      { key: "co_owner", label: "Co-owner", type: "select", pairs: ownerChoices("co_owner"), blank: "Nobody", optional: true, get: function () { return refValue(c.co_owner); },
        patch: function (v) { return idPatch("co_owner_id", v); } },
      { key: "frequency_per_year", label: "Live talks a year", type: "number", get: function () { return c.frequency_per_year; },
        hint: "Answered calls, meetings and hosted events count." },
      { key: "importance", label: "Importance", type: "select", pairs: IMPORTANCE.map(function (p) { return [String(p[0]), p[1]]; }), get: function () { return String(c.importance || 1); },
        patch: function (v) { return { importance: Number(v) }; } },
      { key: "next_step", label: "Next step", type: "text", optional: true, get: function () { return c.next_step; } },
      { key: "next_step_date", label: "Next step date", type: "date", optional: true, future: true, get: function () { return c.next_step_date; } },
      { key: "promised_date", label: "Date we promised", type: "date", optional: true, future: true, get: function () { return c.promised_date; } },
      { key: "tags", label: "Tags", type: "text", optional: true, get: function () { return (c.tags || []).join(", "); },
        patch: function (v) { return { tags: v ? v.split(",").map(function (t) { return t.trim(); }).filter(Boolean) : [] }; },
        hint: "Separate with commas." },
      { key: "notes", label: "Notes", type: "textarea", optional: true, get: function () { return c.notes; } },
    ];
    // A BD contact's number is derived (override, else the BD cadence) and the server refuses it: only a
    // maintenance contact has it here. A BD contact's cadence is the cadence sheet's override fields.
    if (c.category !== "maintenance") all = all.filter(function (d) { return d.key !== "frequency_per_year"; });
    return all;
  }

  /** The cadence sheet's fields: the override (BD) or the number (maintenance). Never the full form. */
  function cadenceDefs() {
    var c = S.c;
    if (c.category === "maintenance") {
      return fieldDefs().filter(function (d) { return d.key === "frequency_per_year"; });
    }
    var on = overrideActive(c);
    return [
      { key: "cadence_override", label: "Follow up", type: "select", blank: "Use the BD cadence",
        pairs: [["weekly", "Weekly"], ["monthly", "Monthly"], ["quarterly", "Quarterly"]], get: function () { return on ? c.cadence_override : ""; } },
      { key: "cadence_override_until", label: "Until (last day)", type: "date", min: S.today, get: function () { return on ? c.cadence_override_until : ""; },
        hint: "After this day it goes back to the BD cadence" + (globalCadence() ? " (" + globalCadence() + ")" : "") + "." },
    ];
  }

  /** {owner_id: 3} or {owner_id: null}; a KEEP (a workbook name with no login) is never sent. */
  function idPatch(field, v) {
    var body = {};
    if (v === "") body[field] = null;
    else if (/^\d+$/.test(v)) body[field] = Number(v);
    else return null;
    return body;
  }

  function fieldHtml(d) {
    var id = "cd-f-" + d.key;
    // A hint is the field's description, read with it (an error joins it: showFieldErrors).
    var described = d.hint ? ' aria-describedby="' + id + '-hint"' : "";
    var v = d.get();
    v = v == null ? "" : String(v);
    var control;
    if (d.type === "select") {
      var pairs = d.pairs.slice();
      if (v && !pairs.some(function (p) { return String(p[0]) === v; })) pairs.push([v, v]);
      control = '<select class="select" id="' + id + '" name="' + d.key + '"' + described + ">" +
        (d.blank ? '<option value="">' + esc(d.blank) + "</option>" : "") +
        pairs.map(function (p) {
          return '<option value="' + esc(p[0]) + '"' + (String(p[0]) === v ? " selected" : "") + ">" + esc(p[1]) + "</option>";
        }).join("") + "</select>";
    } else if (d.type === "textarea") {
      control = '<textarea class="textarea" id="' + id + '" name="' + d.key + '" rows="4"' + described + ">" + esc(v) + "</textarea>";
    } else if (d.type === "tel") {
      // The country picker and the number the local way (BD.composePhone puts them together).
      var cc = BD.countryOfPhone(v);
      var shown = BD.nationalOfPhone(v, cc);
      // data-was: what it opened with, so an untouched box is never checked or sent.
      control = '<div class="phone-pair"><select class="select phone-cc" id="' + id + '-cc" aria-label="Country" data-was="' + esc(cc) + '">' +
        BD.countryOptions(cc) + "</select>" +
        '<input class="input" id="' + id + '" name="' + d.key + '" type="tel" inputmode="tel" autocomplete="off" value="' +
        esc(shown) + '" data-was="' + esc(shown) + '"' + described + " /></div>";
    } else {
      var type = { tel: "tel", email: "email", number: "number", date: "date" }[d.type] || "text";
      control = '<input class="input" id="' + id + '" name="' + d.key + '" type="' + type + '" value="' + esc(v) + '"' + described +
        (d.type === "tel" ? ' inputmode="tel" autocomplete="off"' : "") +
        (d.type === "number" ? ' inputmode="numeric" min="1" max="52" step="1"' : "") +
        (d.type === "date" && d.min ? ' min="' + esc(d.min) + '"' : "") +
        (d.type === "company" ? ' list="cd-companies" autocomplete="off"' : "") + " />" +
        (d.type === "company" ? '<datalist id="cd-companies">' + (S.companies || []).map(function (co) {
          return '<option value="' + esc(String(co.name).trim()) + '"></option>';
        }).join("") + "</datalist>" : "");
    }
    return '<div class="field" data-field="' + d.key + '"><label for="' + id + '">' + esc(d.label) +
      (d.optional ? ' <span class="opt">(optional)</span>' : "") + "</label>" + control +
      (d.hint ? '<p class="field-hint" id="' + id + '-hint">' + esc(d.hint) + "</p>" : "") +
      '<p class="field-error" id="' + id + '-err" hidden></p></div>';
  }

  /** mode "details": the full form (salesperson, assistant, admin). mode "cadence": only how often to
   *  follow up. A manager is always in cadence mode, whatever opened it. */
  function openEdit(opener, mode) {
    if ($("cd-edit-sheet")) return;
    if (!S.canEdit) mode = "cadence";
    setBusy(opener, true);
    var needs = [];
    if (mode === "details" && S.users === null) {
      needs.push(Api.get("/api/bd/users").then(function (r) {
        S.users = (r.items || []).filter(function (u) { return u.active !== false; });
      }, function () { S.users = []; }));
    }
    if (mode === "details" && S.companies === null) {
      needs.push(fetchAll("/api/bd/companies").then(function (r) { S.companies = r; }, function () { S.companies = []; }));
    }
    Promise.all(needs).then(function () {
      setBusy(opener, false);
      drawEdit(opener, mode);
    });
  }

  function drawEdit(opener, mode) {
    var cad = mode === "cadence";
    var defs = cad ? cadenceDefs() : fieldDefs();
    var back = opener && opener.getAttribute && opener.getAttribute("data-act") || "edit";
    var sheet = document.createElement("div");
    sheet.className = "sheet cd-edit-sheet";
    sheet.id = "cd-edit-sheet";
    sheet.setAttribute("aria-labelledby", "cd-edit-title");
    sheet.hidden = true;
    var bd = S.c.category !== "maintenance";
    var title = !cad ? "Edit details" : (bd ? "Change cadence" : "Change live talks a year");
    var clear = cad && bd && S.c.cadence_override != null
      ? '<div class="cd-cad-clear"><button type="button" class="btn" data-act="clear-override">Use the BD cadence</button></div>' : "";
    sheet.innerHTML = '<div class="sheet-grab" aria-hidden="true"></div>' +
      '<div class="sheet-head"><h2 class="sheet-title" id="cd-edit-title">' + esc(title) + "</h2>" +
      '<button type="button" class="btn btn-icon" data-act="edit-close" aria-label="Close">' + ico("x", 20) + "</button></div>" +
      '<div class="sheet-body"><form id="cd-edit" class="cd-edit-form" novalidate>' + defs.map(fieldHtml).join("") + clear +
      '<p class="field-error" id="cd-edit-err" role="alert" hidden></p></form></div>' +
      '<div class="sheet-bar"><button type="button" class="btn btn-tertiary" data-act="edit-close">Cancel</button>' +
      '<button type="submit" form="cd-edit" class="btn btn-primary" data-act="edit-save">Save</button></div>';
    document.body.appendChild(sheet);
    sheet.addEventListener("click", function (e) {
      var b = e.target.closest && e.target.closest('[data-act="edit-close"]');
      if (b) { BD.sheet.close(sheet, "close"); return; }
      var cl = e.target.closest && e.target.closest('[data-act="clear-override"]');
      if (cl) sendPatch(sheet, cl, { cadence_override: null }, back);
    });
    // A contact being switched to BD has no number of its own (the server refuses one): hide it and send none.
    // The last day only means something with a cadence picked: while "Use the BD cadence" is chosen it is locked.
    var syncUntil = function () {
      var pick = $("cd-f-cadence_override"), until = $("cd-f-cadence_override_until");
      if (pick && until) until.disabled = !pick.value;
    };
    var syncNumber = function () {
      var catCtl = $("cd-f-category"), numWrap = sheet.querySelector('.field[data-field="frequency_per_year"]');
      if (catCtl && numWrap) numWrap.hidden = catCtl.value === "bd";
    };
    syncNumber();
    sheet.addEventListener("change", function (e) {
      if (e.target && e.target.id === "cd-f-category") syncNumber();
      // "Use the BD cadence" has no last day: clear it so the form never says two things.
      if (e.target && e.target.id === "cd-f-cadence_override") {
        var until = $("cd-f-cadence_override_until");
        if (until && !e.target.value) until.value = "";
        syncUntil();
      }
    });
    syncUntil();
    sheet.querySelector("form").addEventListener("submit", function (e) {
      e.preventDefault();
      if (cad && bd) saveCadence(sheet, back); else saveEdit(sheet, defs, back);
    });
    var firstField = sheet.querySelector(!cad ? "#cd-f-name" : (bd ? "#cd-f-cadence_override" : "#cd-f-frequency_per_year"));
    BD.sheet.open(sheet, {
      initialFocus: firstField,
      onClose: function () {
        setTimeout(function () { if (sheet.parentNode) sheet.parentNode.removeChild(sheet); }, 220);
        if (opener && document.contains(opener)) opener.focus();
        else focusOn('[data-act="' + back + '"]', '[data-act="edit"]', '[data-act="cadence"]');
      },
    });
  }

  /** A field's description: its hint (when it has one), then its error (when one shows). */
  function describeField(wrap, inp, withError) {
    var h = wrap.querySelector(".field-hint[id]"), e = wrap.querySelector(".field-error");
    var ids = [h ? h.id : "", withError && e ? e.id : ""].filter(Boolean);
    if (ids.length) inp.setAttribute("aria-describedby", ids.join(" ")); else inp.removeAttribute("aria-describedby");
  }

  function showFieldErrors(sheet, errs) {
    Array.prototype.forEach.call(sheet.querySelectorAll(".field"), function (f) {
      f.classList.remove("has-error");
      var e = f.querySelector(".field-error");
      if (e) { e.hidden = true; e.textContent = ""; }
      var inp = $("cd-f-" + f.getAttribute("data-field")) || f.querySelector("input, select, textarea");
      if (inp) { inp.removeAttribute("aria-invalid"); describeField(f, inp, false); }
    });
    var firstBad = null;
    Object.keys(errs).forEach(function (k) {
      var key = k === "owner_id" ? "owner" : (k === "co_owner_id" ? "co_owner" : k);
      var wrap = sheet.querySelector('.field[data-field="' + key + '"]');
      if (!wrap) {
        var all = $("cd-edit-err");
        if (all) { all.textContent = errs[k]; all.hidden = false; }
        return;
      }
      wrap.classList.add("has-error");
      var e = wrap.querySelector(".field-error");
      e.textContent = errs[k]; e.hidden = false;
      var inp = $("cd-f-" + key) || wrap.querySelector("input, select, textarea");   // the field's own box, not its picker
      if (inp) { inp.setAttribute("aria-invalid", "true"); describeField(wrap, inp, true); if (!firstBad) firstBad = inp; }
    });
    if (firstBad) firstBad.focus();
  }

  function saveEdit(sheet, defs, back) {
    var save = sheet.querySelector('[data-act="edit-save"]');
    var body = {}, errs = {};
    defs.forEach(function (d) {
      var ctl = $("cd-f-" + d.key);
      if (!ctl) return;
      var v = String(ctl.value || "").trim();
      var was = d.get() == null ? "" : String(d.get()).trim();
      if (d.key === "phone") {
        var ccSel = $("cd-f-phone-cc"), cc = ccSel ? ccSel.value : "US";
        if (v === String(ctl.getAttribute("data-was") || "").trim() && (!ccSel || cc === ccSel.getAttribute("data-was"))) return;
        var bad = BD.phoneError(cc, v);
        if (bad) { errs.phone = bad; return; }
        v = BD.composePhone(cc, v);
        if (v && BD.e164(v) && BD.e164(v) === BD.e164(was)) return;   // the same number, another spelling
      }
      if (v === was) return;
      if (d.required && !v) { errs[d.key] = d.label + " can't be empty."; return; }
      if (d.key === "email" && v && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(v)) { errs.email = "That doesn't look like an email address."; return; }
      if (d.future && v && !/^\d{4}-\d{2}-\d{2}$/.test(v)) { errs[d.key] = "Pick a date."; return; }
      if (d.future && v && S.today && v < S.today) { errs[d.key] = "Pick today or a later day."; return; }
      if (d.key === "frequency_per_year") {
        var catNow = $("cd-f-category");
        if (catNow && catNow.value === "bd") return;
        var n = Number(v);
        if (!(v !== "" && n >= 1 && n <= 52 && Math.floor(n) === n)) { errs.frequency_per_year = "Use a whole number from 1 to 52."; return; }
        body.frequency_per_year = n;
        return;
      }
      if (d.patch) {
        var p = d.patch(v);
        if (p) Object.keys(p).forEach(function (k) { body[k] = p[k]; });
        return;
      }
      if (d.key === "company") {
        var exact = (S.companies || []).filter(function (co) { return String(co.name).trim().toLowerCase() === v.toLowerCase(); })[0];
        body.company = exact ? { id: exact.id } : { name: v };
        return;
      }
      body[d.key] = v === "" ? null : v;
    });
    showFieldErrors(sheet, errs);
    if (Object.keys(errs).length) return;
    if (!Object.keys(body).length) { BD.sheet.close(sheet, "close"); BD.toast("Nothing changed.", { kind: "info" }); return; }
    sendPatch(sheet, save, body, back);
  }

  /** One PATCH from the edit sheet: close and reload on success, the server's words under the field on a 400. */
  function sendPatch(sheet, btn, body, back) {
    // One request at a time: while it is out, Save and "Use the BD cadence" are both off, so a second
    // patch can never race the first and leave the opposite of what the sheet shows.
    if (sheet.getAttribute("data-sending")) return;
    sheet.setAttribute("data-sending", "true");
    var acts = Array.prototype.slice.call(sheet.querySelectorAll('[data-act="edit-save"], [data-act="clear-override"]'));
    acts.forEach(function (b) { if (b !== btn) b.disabled = true; });
    setBusy(btn, true);
    Api.patch(Api.path("contacts", S.id), body).then(function (r) {
      var dup = (r && r.possible_duplicates || [])[0];
      BD.sheet.close(sheet, "saved");
      return reload().then(function () {
        focusOn('[data-act="' + (back || "edit") + '"]', '[data-act="edit"]', '[data-act="cadence"]');
        if (dup) {
          BD.toast("Saved. " + BD.dupWords(dup), { kind: "info", ms: 8000 });
        } else BD.toast("Saved.", { kind: "ok" });
      });
    }, function (e) {
      sheet.removeAttribute("data-sending");
      acts.forEach(function (b) { b.disabled = false; });
      setBusy(btn, false);
      if (e && e.fields) showFieldErrors(sheet, e.fields);
      else { var all = $("cd-edit-err"); all.textContent = errText(e); all.hidden = false; }
    });
  }

  /** A BD contact's cadence sheet: the override word and its last day go together in ONE patch; "Use the
   *  BD cadence" sends null. The sentences are the server's, so a pre-check and the server read alike. */
  function saveCadence(sheet, back) {
    var c = S.c;
    var word = String($("cd-f-cadence_override").value || "").trim();
    var until = String($("cd-f-cadence_override_until").value || "").trim();
    var errs = {}, body = {};
    if (!word) {
      if (until && until !== c.cadence_override_until) errs.cadence_override = "Pick how often first.";
      else if (c.cadence_override != null) body.cadence_override = null;
    } else if (!until) errs.cadence_override_until = "Pick the last day of the override.";
    else if (!/^\d{4}-\d{2}-\d{2}$/.test(until)) errs.cadence_override_until = "Use a date (YYYY-MM-DD).";
    else if (overrideActive(c) && word === c.cadence_override && until === c.cadence_override_until) body = {};
    else if (S.today && until < S.today) errs.cadence_override_until = "Pick a day from today on.";
    else { body.cadence_override = word; body.cadence_override_until = until; }
    showFieldErrors(sheet, errs);
    if (Object.keys(errs).length) return;
    if (!Object.keys(body).length) { BD.sheet.close(sheet, "close"); BD.toast("Nothing changed.", { kind: "info" }); return; }
    sendPatch(sheet, sheet.querySelector('[data-act="edit-save"]'), body, back);
  }

  // ── events ─────────────────────────────────────────────────────────────────────────────────
  function onClick(e) {
    var t = e.target;
    if (!t.closest) return;
    if (t.closest(".menu")) return;
    // An Unconfirmed value's warning sign (#1066): its confirm box. Not a sign BDCall drew (a follow-up's To
    // line, Part of #1064): that one shows its words and opens nothing, as on This Week.
    var sign = t.closest("button.unc-sign");
    if (sign && root.contains(sign) && !sign.closest("[data-call-root]")) { openUnconfirmed(sign); return; }
    var btn = t.closest("[data-act]");
    if (!btn || !root.contains(btn)) return;
    var act = btn.getAttribute("data-act");
    // BDCall's pieces (every host it draws into carries data-call-root) handle their own buttons.
    if (btn.closest("[data-call-root]")) return;
    switch (act) {
      case "call":                                     // a tel: link: the dialer opens too (D14)
        // The Call recorder's intent (#846); the dialling is not touched.
        if (S.canSend) BD.recorder.called(S.c.id, (btn.getAttribute("href") || "").replace(/^tel:/, ""));
        // Recorder on: it records and files the call, nothing to fill in (Hanz, 2026-12-01); else the sheet.
        if (S.canSend && BD.recorder.state() === "on") { BD.toast("Recording this call. It shows up here when you hang up.", { kind: "info" }); break; }
        openCall("call");
        break;
      case "log-menu": openLogMenu(btn); break;
      case "na-write": writeNoAnswer(); break;
      case "na-connect": connectNoAnswer(btn); break;
      case "na-confirm": confirmNoAnswer(btn); break;
      case "na-add": focusAddEmail(); break;
      case "primary-person": togglePrimary(btn); break;
      // The envelope: a blank draft in the person's Gmail when it is connected, else the link's window;
      // "Did you send something?" either way.
      case "mail-out": BD.gmail.composeClick(e, btn, S.c && S.c.id, envelopeRefused); S.asking = "email"; redrawAsk(); break;
      case "mail-detail": BD.gmail.composeClick(e, btn, S.c && S.c.id, envelopeRefused); break;
      case "sms-out": S.asking = "sms"; redrawAsk(); break;
      case "log-sent": logSent(btn); break;
      case "log-sent-no": S.asking = null; redrawAsk(); focusOn("#cd-title"); break;
      case "snooze-undo": unsnooze(btn); break;
      case "snooze": snooze(); break;
      case "rw-change": setReturnWeek(true); break;
      case "rw-clear": clearReturnWeek(btn); break;
      case "done": markDone(btn); break;
      case "done-undo": undoDone(btn); break;
      case "step-change":
        editStep({ action: S.c.next_step || "", date: S.c.next_step_date || "", promised: !!(S.c.promised_date && S.c.promised_date === S.c.next_step_date) },
          '[data-act="step-change"]');
        break;
      case "step-clear": clearStep(btn); break;
      case "suggest": S.suggest = true; mountNext(); focusOn('[data-act="suggest-confirm"]'); break;
      case "suggest-cancel":
        S.suggest = false;
        if (!settled(function () { focusOn('[data-act="suggest"]', "#cd-next-h"); })) { mountNext(); focusOn('[data-act="suggest"]', "#cd-next-h"); }
        break;
      case "suggest-confirm": confirmSuggestion(btn); break;
      case "suggest-change": {
        var sug = cadenceSuggestion();
        if (sug) editStep({ action: sug.action, date: sug.date, promised: false }, '[data-act="suggest"]');
        break;
      }
      case "note-save": saveNote(btn); break;
      case "note-cancel": S.composing = false; if (!settled(function () { focusOn("#cd-note"); })) redrawComposer("cd-note"); break;
      case "more-history": showMore(); break;
      case "transcript": toggleTranscript(btn); break;
      case "record": startRecording(); break;
      case "play": togglePlay(btn); break;
      case "make-transcript": makeTranscript(btn); break;
      case "pick-outcome": pickOutcome(btn); break;
      case "check-accept": acceptCall(btn); break;
      case "check-edit": openCheckEdit(btn); break;
      case "redo-summary": redoSummary(btn); break;
      case "confirm-toggle": toggleConfirm(btn); break;
      case "edit": openEdit(btn, "details"); break;
      case "cadence": openEdit(btn, "cadence"); break;
      case "archive": archive(); break;
      case "delete": deleteForGood(btn); break;
      case "restore": restore(btn); break;
      case "dup-clear": clearDuplicate(btn); break;
      case "entry-edit": editEntry(Number(btn.getAttribute("data-entry"))); break;
      case "entry-cancel": cancelEntry(Number(btn.getAttribute("data-entry"))); break;
      case "entry-save": saveEntry(btn, Number(btn.getAttribute("data-entry"))); break;
      case "entry-dir": pickEntryDir(btn); break;
      case "entry-delete": deleteEntry(Number(btn.getAttribute("data-entry"))); break;
      case "gmail-draft": startDraft(draftEntry(btn)); break;
      // Results waiting's link (#1104): to the results box, the focus on it (a link to #cd-find alone would
      // only scroll there).
      case "find-go": e.preventDefault(); focusOn("#cd-find", "#cd-det-h"); break;
      case "find-use": useFound(btn, false); break;
      case "find-not-them": notThem(btn); break;
      case "find-confirm": settleFound(btn, "confirm"); break;
      case "find-remove": settleFound(btn, "remove"); break;
      case "retry": location.reload(); break;
      default: break;
    }
  }

  function redrawAsk() {
    var slot = $("cd-ask-slot");
    if (slot) slot.innerHTML = askHtml();
  }

  function wire() {
    root.addEventListener("click", onClick);
    // Words that belong to one value (an Unconfirmed email's "Found on <page>", #1066) show on hover,
    // keyboard focus and tap.
    BD.tips.wire();
    document.addEventListener("bd:recording", syncRecordButton);
    // A transcript started, failed or found its audio gone (#885): the call's line in History follows.
    document.addEventListener("bd:transcript", onTranscriptState);
    root.addEventListener("bd-menu", onMenu);
    // Gmail connected or disconnected elsewhere on the page (the account menu, a refused save).
    document.addEventListener(BD.gmail.EVENT, function (e) {
      S.gmail = e.detail || null;
      if (S.c && !S.editing) redrawHistory();
      syncHeadDraft();
    });
    root.addEventListener("focusin", function (e) {
      if (e.target && e.target.id === "cd-note" && !S.composing) {
        var typed = e.target.value;
        S.composing = true;
        redrawComposer("cd-note-text");
        if (typed) $("cd-note-text").value = typed;
      }
    });
    root.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && e.target && (e.target.id === "cd-entry-text" || e.target.id === "cd-entry-tx") && S.editing != null) {
        e.preventDefault();
        cancelEntry(S.editing);
        return;
      }
      if (e.key === "Escape" && e.target && e.target.id === "cd-note-text" && !e.target.value.trim()) {
        S.composing = false;
        if (!settled(function () { focusOn("#cd-note"); })) redrawComposer("cd-note");
      }
    });
    if (window.matchMedia) {
      var mq = window.matchMedia(WIDE);
      var on = function () { syncFold(); };
      if (mq.addEventListener) mq.addEventListener("change", on); else if (mq.addListener) mq.addListener(on);
    }
  }

  // ── start ──────────────────────────────────────────────────────────────────────────────────
  /** /api/bd/me did not answer ok (no BD login, a turned-off one, BD off, no network): the server's
   *  own sentence, in TWAuth.bdFailure's words, and no data. */
  function renderRefused(res) {
    document.title = "Contact · BD CRM · Treadwell";
    root.removeAttribute("aria-busy");
    root.innerHTML = '<div class="error-box" role="alert"><p>' +
      esc(window.TWAuth.bdFailure(res && res.status, res && res.body).message) + "</p></div>";
  }

  /** What this person may do, from /api/bd/me's can (bd/auth.py can()). */
  function readCan(can) {
    var c = can || {};
    S.canSend = c.send === true;
    S.canEdit = c.edit_contact === true;
    S.canClearDup = c.clear_duplicate === true;
    S.canAdd = c.add_contact === true;
    S.canFreq = c.cadence === true;
    S.cadenceOnly = S.canFreq && !S.canEdit;
    S.seeScore = c.pick_owner === true;
    S.canManage = c.manage_entries === true;
    S.canWeek = c.week === true;
    S.can = c;
  }

  root = $("cd-root");
  var auth = window.TWAuth;
  if (!root || !auth || !auth.ready || typeof auth.bdMe !== "function" || typeof auth.bdFailure !== "function") return;
  auth.ready.then(function () { return auth.bdMe(); }).then(function (res) {
    var ok = res && res.status >= 200 && res.status < 300 && res.body && res.body.ok;
    if (!ok) { renderRefused(res); return null; }
    var me = res.body;
    S.me = me;
    S.today = me.today || BD.bizToday();
    if (window.BDCall && typeof window.BDCall.setMe === "function") window.BDCall.setMe(me);
    readCan(me.can);
    if (S.canSend) BD.recorder.watch();
    wire();
    S.id = String(BD.qs("id") || "");
    if (!/^\d+$/.test(S.id)) { renderNotFound(); return null; }
    return Promise.all([
      Api.get("/api/bd/settings").then(function (r) { return r.settings; }, function () { return null; }),
      fetchContact(),
      // Gmail follow-up drafts: whether the button is on, and whether Connect comes first.
      S.canSend ? BD.gmail.status() : Promise.resolve(null),
    ]).then(function (r) {
      S.settings = r[0];
      S.gmail = r[2];
      render();
      watchRedo(true);      // a call already waiting for Redo summary's new summary (#1098)
      landOnFind();
      var back = S.canSend ? BD.gmail.takeReturn() : null;
      if (S.canSend) resumeDraft(back);
      takeAddEmail();
      // The No-answer email (#992): back from Google with &noanswer=, else one never shown opens once.
      if (S.canSend && !naResume(back)) naAutoOpen();
      return loadOthers().then(redrawOthers);
    }, function (e) {
      if (e && e.status === 404) renderNotFound(); else renderError(e);
    });
  }).catch(renderError);
})();
