/* The BD CRM's draft pop-up, as window.BDDraft (#989, spec #988: BD auto email 1/7). The pop-up the
 * contact header's Draft email and a call's Draft follow-up email open (Gmail follow-up drafts,
 * api-contract.md) moved here out of the contact page's own code, so This Week can open the same one
 * for the No-answer email (#991). It needs only the BD shell (BD.* from bd-shared.js); /bd/ and the
 * contact page load it after the shell and bd-call.js, before their own page script. Nothing changed for
 * the person using it: the same look, words, focus and kept words as before the move.
 *
 * ONE pop-up (div.sheet.sheet-pop#cd-gd-sheet on <body>, opened with BD.sheet): a centred pop-up on a
 * computer or tablet, a bottom sheet on a phone (Hanz, 2026-12-09). From and To, the line it was written
 * from, "Claude is writing the email..." while the page's preview runs, then Subject and Email to change
 * and Save to Gmail drafts, which ends on "Saved to your Gmail drafts" with Open in Gmail (Google's own
 * address only). The CRM never sends it. Words not yet saved (the pop-up closed, or a refused save) are
 * kept in this tab (sessionStorage "bd_gmail_draft", one entry per email, the latest KEEP_MAX) and open
 * again, without asking Claude, the next time the same email is opened.
 *
 * The page decides whether the email may be written at all (the button's reasons), which routes write
 * and save it, and where focus goes; the pop-up asks no route itself.
 *
 *   BDDraft.open({key, contact, fromCall, title, from, to, source, sourceFor, waitText, again, preview,
 *                 save, connectTo, auto, returnFocus, refocus, saved, gmailRefused, addressChanged,
 *                 companyRefused, savedAction})
 *       key           what the kept words belong to: a call's id, or "contact" for the header's. The tab
 *                     keeps words for each email apart (a list in one slot, matched on key, and with
 *                     `contact` also on the contact), so closing one email never loses another's (#991:
 *                     several No-answer emails can wait at once). A new caller's keys must never equal
 *                     another's: a plain number is a call's id, so This Week's No-answer email uses a
 *                     prefixed key ("noanswer:" + id).
 *       contact       set when `key` is the same on every contact (the header's): the contact's id, so
 *                     words kept on one contact are never opened on another's.
 *       fromCall      Claude picks the call it writes from (the header's): the preview's
 *                     email.interaction_id (or null, a check-in) is shown with sourceFor(call), sent with
 *                     the save as words.call, and kept with the words.
 *       title         "Follow-up email to Dana"; from: the connected Gmail address, or "";
 *       to            {name, email}; source: {k, text}, the fixed "written from" line, or null;
 *       sourceFor     (call) -> {k, text} or null, with fromCall; waitText: the words while Claude writes;
 *       again         the button's name, for "Your email is kept: press <again> again." (left out: "Save
 *                     to Gmail drafts");
 *       preview()     -> a promise of {email: {subject, body, interaction_id}}; nothing is saved.
 *       save(words)   words {subject, body} (and call, with fromCall) -> a promise of {draft: {from, gmail_url}}.
 *       connectTo     the page Google sends the person back to, for Connect Gmail after a refused save.
 *       auto          opened by itself (the way back from Google): closing it calls refocus().
 *       returnFocus() the button it came from, for BD.sheet; refocus(): focus that button (or its home)
 *                     when closing left focus nowhere.
 *       saved(open)   after the save, the page reads again (a promise); open: the Saved view shows.
 *       gmailRefused() the Gmail connection was refused: the page reads the Gmail status again.
 *       addressChanged() the address changed under the page (fields.to, #1068), or the company was
 *                     archived while the pop-up was closing (fields.company): the page reads it again.
 *       companyRefused(e) the company was archived since the page was drawn (#1019, fields.company):
 *                     the pop-up has closed (its words kept for after a restore); the page says why.
 *       savedAction(answer) the save's answer -> {label, run()} or null: one more button on the Saved view
 *                     beside Close (This Week's "Mark <Company> Done", #990); run() returns a promise, and
 *                     the pop-up closes when it resolves (a failure is a toast and the button stays).
 *   BDDraft.isOpen()
 *
 * Every value goes in as text (BD.esc). No inline script or handler (the CSP).
 */
(function () {
  "use strict";

  var BD = window.BD;
  var esc = BD.esc, errText = BD.errText, setBusy = BD.setBusy;
  /** Where the words of a refused save wait while the person connects Gmail again (this tab only): a list
   *  of entries, one per email, newest last. */
  var KEY = "bd_gmail_draft";
  /** The most emails whose words are kept at once; the oldest goes first. */
  var KEEP_MAX = 20;
  var ID = "cd-gd-sheet";

  function ico(name, size) { return BD.icon(name, size || 18); }
  function isOpen() { return !!document.getElementById(ID); }

  function focusOn(el) {
    if (!el || el.disabled) return;
    if (!el.matches("a[href], button, input, select, textarea, [tabindex]")) el.setAttribute("tabindex", "-1");
    try { el.focus({ preventScroll: false }); } catch (e) { el.focus(); }
  }

  /** Every email's kept words in this tab (an entry kept before the list, a lone object, reads as one). */
  function kept() {
    var s = BD.store.get(KEY, { session: true });
    if (!s) return [];
    return (Array.isArray(s) ? s : [s]).filter(function (x) { return x && typeof x === "object"; });
  }

  /** Is kept entry `s` this email's (o.key, and o.contact when given)? */
  function isFor(s, o) {
    return String(s.id) === String(o.key) && (o.contact == null || String(s.contact) === String(o.contact));
  }

  /** The kept entries, written back (the slot removed when none is left). */
  function putKept(list) {
    if (list.length) BD.store.set(KEY, list.slice(-KEEP_MAX), { session: true });
    else BD.store.del(KEY, { session: true });
  }

  /** The words kept from a refused save for this email (and forgotten), or null. With `contact` (the
   *  header's, whose key is the same on every contact page) they are only this contact's; with fromCall
   *  they also keep the call Claude wrote from (`call`: its id, or null for a check-in). */
  function takeStash(o) {
    var all = kept(), s = null;
    for (var i = all.length - 1; i >= 0; i--) {
      if (isFor(all[i], o)) { s = all[i]; break; }
    }
    if (!s) return null;
    putKept(all.filter(function (x) { return !isFor(x, o); }));
    var out = { subject: String(s.subject || ""), body: String(s.body || "") };
    if (o.fromCall && (s.call === null || typeof s.call === "number")) out.call = s.call;
    return out;
  }

  /** Keep the words for this tab (a refused save, or the pop-up closed before saving). */
  function stash(o, st, subject, body) {
    var s = { id: o.key, subject: subject, body: body };
    if (o.contact != null) s.contact = String(o.contact);
    if (o.fromCall && st.call !== undefined) s.call = st.call;
    putKept(kept().filter(function (x) { return !isFor(x, o); }).concat([s]));
  }

  /** Closing the pop-up (Escape, a tap outside, Cancel) with words not yet saved keeps them for this
   *  tab: the next time this email opens, it opens on them, without asking Claude again. A save still
   *  running keeps them itself if it fails (saveDraft). */
  function keepUnsaved(sheet, o, st) {
    if (st.saved || st.saving) return;
    var form = sheet.querySelector("#cd-gd-form");
    if (!form || form.hidden) return;
    var subject = sheet.querySelector("#cd-gd-subject").value, body = sheet.querySelector("#cd-gd-text").value;
    if (!subject.trim() && !body.trim()) return;
    stash(o, st, subject, body);
  }

  /** A "written from" line: its label, then its words. */
  function lineHtml(src) {
    return src ? '<span class="cd-gd-k">' + esc(src.k) + "</span> " + esc(src.text) : "";
  }

  /** The line for the call Claude wrote from (fromCall), once it is known. */
  function showSource(sheet, o, st) {
    var line = sheet.querySelector("#cd-gd-src");
    if (!line || !o.fromCall) return;
    line.innerHTML = st.call === undefined ? "" : lineHtml(o.sourceFor ? o.sourceFor(st.call) : null);
    line.hidden = !line.innerHTML;
  }

  /** The pop-up: Claude's words (or the ones kept from a refused save), Subject and Email to change,
   *  then Save to Gmail drafts. */
  function open(o) {
    if (isOpen()) return;
    var src = o.fromCall ? '<p class="cd-gd-line" id="cd-gd-src" hidden></p>'
      : (o.source ? '<p class="cd-gd-line" id="cd-gd-src">' + lineHtml(o.source) + "</p>" : "");
    var sheet = document.createElement("div");
    // A centred pop-up on a computer or tablet, a bottom sheet on a phone (Hanz, 2026-12-09).
    sheet.className = "sheet sheet-pop cd-gd-sheet";
    sheet.id = ID;
    sheet.setAttribute("aria-labelledby", "cd-gd-title");
    sheet.hidden = true;
    var from = o.from ? '<p class="cd-gd-line"><span class="cd-gd-k">From</span> ' + esc(o.from) + "</p>" : "";
    var to = o.to || {};
    sheet.innerHTML = '<div class="sheet-grab" aria-hidden="true"></div>' +
      '<div class="sheet-head"><h2 class="sheet-title" id="cd-gd-title">' + esc(o.title) + "</h2>" +
      '<button type="button" class="btn btn-icon" data-act="gd-close" aria-label="Close">' + ico("x", 20) + "</button></div>" +
      '<div class="sheet-body" id="cd-gd-body-wrap">' +
      '<div class="cd-gd-head">' + from + '<p class="cd-gd-line"><span class="cd-gd-k">To</span> ' + esc(to.name) + " &lt;" + esc(to.email) + "&gt;</p>" +
      src + "</div>" +
      '<p class="cd-gd-wait" id="cd-gd-wait" role="status"><span class="spinner" aria-hidden="true"></span>' +
      esc(o.waitText || "Claude is writing the email...") + "</p>" +
      '<form id="cd-gd-form" class="cd-gd-form" novalidate hidden>' +
      '<div class="field" data-field="subject"><label for="cd-gd-subject">Subject</label>' +
      '<input class="input" id="cd-gd-subject" name="subject" type="text" maxlength="200" autocomplete="off" />' +
      '<p class="field-error" id="cd-gd-subject-err" hidden></p></div>' +
      '<div class="field" data-field="body"><label for="cd-gd-text">Email</label>' +
      '<textarea class="textarea cd-gd-text" id="cd-gd-text" name="body" rows="12" maxlength="10000" aria-describedby="cd-gd-hint"></textarea>' +
      '<p class="field-hint" id="cd-gd-hint">Your Gmail signature goes under it when it is saved. Nothing is sent: you send it from Gmail.</p>' +
      '<p class="field-error" id="cd-gd-body-err" hidden></p></div>' +
      '<div class="cd-gd-err" id="cd-gd-err" role="alert" hidden></div></form>' +
      '<div class="cd-gd-done" id="cd-gd-done" hidden></div></div>' +
      '<div class="sheet-bar" id="cd-gd-bar"><button type="button" class="btn btn-tertiary" data-act="gd-close">Cancel</button>' +
      '<button type="submit" form="cd-gd-form" class="btn btn-primary" data-act="gd-save" disabled>Save to Gmail drafts</button></div>';
    document.body.appendChild(sheet);
    var st = { open: true, saving: false };
    var kept = takeStash(o);
    if (kept && "call" in kept) st.call = kept.call;
    showSource(sheet, o, st);
    if (kept) showWords(sheet, kept, "");
    sheet.addEventListener("click", function (e) {
      var b = e.target.closest && e.target.closest("[data-act]");
      if (!b || !sheet.contains(b)) return;
      var act = b.getAttribute("data-act");
      if (act === "gd-close") BD.sheet.close(sheet, "close");
      else if (act === "gd-retry") askClaude(sheet, o, st, b);
      else if (act === "gd-connect") connectFromSheet(sheet, o, b);
      else if (act === "gd-saved-act") runSavedAction(sheet, st, b);
    });
    sheet.querySelector("form").addEventListener("submit", function (e) {
      e.preventDefault();
      saveDraft(sheet, o, st);
    });
    BD.sheet.open(sheet, {
      // While Claude writes, focus waits on Close (the one thing to do); kept words open on the email.
      initialFocus: kept ? "#cd-gd-text" : '[data-act="gd-close"]',
      returnFocus: function () { return o.returnFocus ? o.returnFocus() : null; },
      onClose: function () {
        st.open = false;
        keepUnsaved(sheet, o, st);
        setTimeout(function () { if (sheet.parentNode) sheet.parentNode.removeChild(sheet); }, 220);
        // Opened by itself (the way back from Google), it had no button to return to: focus its button.
        var a = document.activeElement;
        if ((o.auto || !a || a === document.body || !document.contains(a)) && o.refocus) o.refocus();
      },
    });
    if (!kept) askClaude(sheet, o, st, null);
  }

  /** Claude's subject and body (nothing is saved). A failure keeps the boxes open, empty, so the person
   *  can write it themselves or ask again. */
  function askClaude(sheet, o, st, btn) {
    var wait = sheet.querySelector("#cd-gd-wait"), form = sheet.querySelector("#cd-gd-form");
    var body = sheet.querySelector("#cd-gd-body-wrap");
    wait.hidden = false;
    form.hidden = true;
    body.setAttribute("aria-busy", "true");
    sheet.querySelector('[data-act="gd-save"]').disabled = true;
    if (btn) setBusy(btn, true);
    o.preview().then(function (r) {
      if (!st.open) return;
      var e = r.email || {};
      // fromCall: the call Claude wrote from, or null for a check-in (sent back with the save).
      if (o.fromCall) { st.call = typeof e.interaction_id === "number" ? e.interaction_id : null; showSource(sheet, o, st); }
      showWords(sheet, { subject: e.subject || "", body: e.body || "" }, "");
    }, function (e) {
      if (!st.open) return;
      if (e && e.fields && e.fields.company) { companyRefused(sheet, o, e); return; }
      var subj = sheet.querySelector("#cd-gd-subject"), text = sheet.querySelector("#cd-gd-text");
      // The address is the problem (none, wrong, or "Confirm the email first", #1068): the page was out of
      // date, so it reads the contact again, and asking Claude again would not help.
      var stale = !!(e && e.fields && e.fields.to);
      showWords(sheet, { subject: subj.value, body: text.value }, errText(e), !stale);
      if (stale && o.addressChanged) o.addressChanged();
    });
  }

  /** The boxes, filled; `problem` (with Ask Claude again when `retry`) above the bar. */
  function showWords(sheet, words, problem, retry) {
    var wait = sheet.querySelector("#cd-gd-wait"), form = sheet.querySelector("#cd-gd-form");
    sheet.querySelector("#cd-gd-body-wrap").setAttribute("aria-busy", "false");
    wait.hidden = true;
    form.hidden = false;
    var subj = sheet.querySelector("#cd-gd-subject"), text = sheet.querySelector("#cd-gd-text");
    subj.value = words.subject;
    text.value = words.body;
    sheet.querySelector('[data-act="gd-save"]').disabled = false;
    sheetProblem(sheet, problem, retry ? '<button type="button" class="btn" data-act="gd-retry">' + ico("sparkles", 18) + "Ask Claude again</button>" : "");
    var f = problem ? sheet.querySelector('[data-act="gd-retry"]') || subj : (words.subject ? text : subj);
    focusInSheet(sheet, f);
  }

  /** Focus `el` in the pop-up once it shows: BD.sheet slides it in over two frames and focuses its first
   *  control then, so an answer that comes back sooner waits for that before moving focus. */
  function focusInSheet(sheet, el) {
    var tries = 0;
    var go = function () {
      if (!el || !document.contains(el) || !sheet._bdSheet) return;
      if (sheet.classList.contains("is-open")) {
        try { el.focus({ preventScroll: true }); } catch (x) { el.focus(); }
        if (document.activeElement === el) return;
      }
      if (tries++ < 30) requestAnimationFrame(go);
    };
    go();
  }

  /** The company was archived since the page was drawn (#1019: the server's 409 "Restore <Company> first.",
   *  fields.company). Nothing can be written To anyone there, so the pop-up closes (onClose keeps any words
   *  typed for after a restore) and the page says why. */
  function companyRefused(sheet, o, e) {
    BD.sheet.close(sheet, "close");
    if (o.companyRefused) o.companyRefused(e);
  }

  /** The pop-up's one problem line (with an optional button after it), or none. */
  function sheetProblem(sheet, words, actHtml) {
    var box = sheet.querySelector("#cd-gd-err");
    if (!words) { box.hidden = true; box.innerHTML = ""; return; }
    box.innerHTML = '<p class="cd-gd-err-text">' + esc(words) + "</p>" + (actHtml || "");
    box.hidden = false;
  }

  function fieldProblem(sheet, key, words) {
    var wrap = sheet.querySelector('.field[data-field="' + key + '"]');
    var err = sheet.querySelector("#cd-gd-" + key + "-err");
    var box = sheet.querySelector(key === "subject" ? "#cd-gd-subject" : "#cd-gd-text");
    wrap.classList.toggle("has-error", !!words);
    err.textContent = words || "";
    err.hidden = !words;
    var described = (key === "body" ? ["cd-gd-hint"] : []).concat(words ? [err.id] : []);
    if (described.length) box.setAttribute("aria-describedby", described.join(" ")); else box.removeAttribute("aria-describedby");
    if (words) box.setAttribute("aria-invalid", "true"); else box.removeAttribute("aria-invalid");
  }

  /** Save to Gmail drafts: one save with the boxes' words. A refused connection offers Connect Gmail and
   *  keeps the words for this tab; the server's field words go under their box. */
  function saveDraft(sheet, o, st) {
    if (st.saving) return;
    var subj = sheet.querySelector("#cd-gd-subject"), text = sheet.querySelector("#cd-gd-text");
    var subject = subj.value.trim(), body = text.value.replace(/\s+$/, "");
    var errs = {};
    if (!subject) errs.subject = "Write a subject.";
    else if (/[\r\n]/.test(subject)) errs.subject = "Keep the subject on one line.";
    if (!body.trim()) errs.body = "Write the email first.";
    fieldProblem(sheet, "subject", errs.subject);
    fieldProblem(sheet, "body", errs.body);
    // A box left empty keeps any problem above (Claude's, with Ask Claude again) where it was.
    if (errs.subject) { subj.focus(); return; }
    if (errs.body) { text.focus(); return; }
    sheetProblem(sheet, "");
    var save = sheet.querySelector('[data-act="gd-save"]');
    st.saving = true;
    setBusy(save, true);
    var words = { subject: subject, body: body };
    if (o.fromCall) words.call = st.call;
    o.save(words).then(function (r) {
      st.saving = false;
      st.saved = true;
      if (!st.open) { BD.toast("Saved to your Gmail drafts.", { kind: "ok" }); return o.saved ? o.saved(false) : null; }
      st.action = o.savedAction ? o.savedAction(r || {}) : null;
      showSaved(sheet, r.draft || {}, st.action);
      return Promise.resolve(o.saved ? o.saved(true) : null).then(null, function () { /* the email is saved; History shows it next time */ });
    }, function (e) {
      st.saving = false;
      setBusy(save, false);
      var f = e && e.fields || {};
      var recheck = function () { if (o.gmailRefused) o.gmailRefused(); };
      if (!st.open) {
        // Closed while saving: the save failed with nobody watching, so say so and keep the words.
        stash(o, st, subject, body);
        if (f.gmail) recheck();
        if (f.company && o.addressChanged) o.addressChanged();    // archived since (#1019)
        BD.toast(errText(e) + " Your email is kept: press " + (o.again || "Save to Gmail drafts") + " again.", { kind: "error" });
        return;
      }
      if (f.gmail) {
        stash(o, st, subject, body);
        recheck();
        sheetProblem(sheet, f.gmail, '<button type="button" class="btn btn-primary" data-act="gd-connect">' + ico("mail", 18) + "Connect Gmail</button>");
        focusOn(sheet.querySelector('[data-act="gd-connect"]'));
        return;
      }
      if (f.company) { companyRefused(sheet, o, e); return; }   // archived since (#1019); onClose keeps the words
      if (f.to && o.addressChanged) o.addressChanged();   // the address changed under the page (#1068)
      if (f.subject || f.body) {
        fieldProblem(sheet, "subject", f.subject);
        fieldProblem(sheet, "body", f.body);
        (f.subject ? subj : text).focus();
        return;
      }
      sheetProblem(sheet, errText(e));
      save.focus();
    });
  }

  /** Connect Gmail from the pop-up (the save was refused): the words wait in this tab. */
  function connectFromSheet(sheet, o, btn) {
    setBusy(btn, true);
    BD.gmail.connect(o.connectTo).then(null, function (e) {
      setBusy(btn, false);
      sheetProblem(sheet, errText(e));
    });
  }

  /** The Saved view's own button (savedAction): run it, then close the pop-up; a failure is a toast. */
  function runSavedAction(sheet, st, btn) {
    if (!st.action || btn.classList.contains("is-busy")) return;
    setBusy(btn, true);
    Promise.resolve(st.action.run()).then(function () {
      BD.sheet.close(sheet, "done");
    }, function (e) {
      setBusy(btn, false);
      BD.toast(errText(e), { kind: "error" });
    });
  }

  /** "Saved to your Gmail drafts", with Open in Gmail (Google's own address only), Close and the page's
   *  own `action` (savedAction), when it gave one. */
  function showSaved(sheet, d, action) {
    var url = /^https:\/\/mail\.google\.com\//.test(String(d.gmail_url || "")) ? d.gmail_url : "";
    var done = sheet.querySelector("#cd-gd-done");
    sheet.querySelector("#cd-gd-form").hidden = true;
    sheet.querySelector("#cd-gd-wait").hidden = true;
    done.innerHTML = '<div class="cd-gd-done-ico" aria-hidden="true">' + ico("check-circle", 24) + "</div>" +
      '<h3 class="cd-gd-done-title" id="cd-gd-done-title" tabindex="-1">Saved to your Gmail drafts</h3>' +
      '<p class="cd-gd-done-text">' + esc(d.from ? "It is in " + d.from + "'s drafts. " : "") +
      "Look it over in Gmail and send it from there.</p>" +
      (url ? '<a class="btn btn-primary cd-gd-open" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' +
        ico("external", 18) + "Open in Gmail</a>" : "");
    done.hidden = false;
    var bar = sheet.querySelector("#cd-gd-bar"), act = !!(action && action.label);
    bar.classList.toggle("cd-gd-bar-act", act);
    bar.innerHTML = '<button type="button" class="btn" data-act="gd-close">Close</button>' +
      (act ? '<button type="button" class="btn cd-gd-saved-act" data-act="gd-saved-act">' + ico("check", 18) + esc(action.label) + "</button>" : "");
    BD.announce("Saved to your Gmail drafts.");
    focusOn(done.querySelector(".cd-gd-open") || done.querySelector("#cd-gd-done-title"));
  }

  window.BDDraft = { open: open, isOpen: isOpen };
})();
