/* The check box of a Recorded call, as window.BDCheck (#1099, spec #1095; GLOSSARY.md "Waiting for you to check",
 * "Calls to check"): This Week's Calls to check opens it in place, so a salesperson can check a call without going
 * to the contact page. It does what the contact page's check box does (#1096 to #1098) and draws with the same
 * classes (bd.css .cd-check), so the two read alike:
 *
 *   BDCheck.box(host, interaction, opts) -> {editing(), interaction()}
 *       draws the box of `interaction` (an Interaction whose check waits and whose check.can_check is true) in
 *       `host` and answers its own clicks. opts:
 *         me        the signed-in BD user ({id, name}): "Waiting for you to check", else "Waiting for <name> to
 *                   check" (a BD admin on someone else's call, spec #1095 open question 10)
 *         today     Central today (YYYY-MM-DD), for the step's day
 *         onAccepted(answer)   Accept went through (POST /api/bd/interactions/{id}/accept's answer)
 *         onSaved(interaction) an edit or Redo summary went through: the call as the server now has it
 *         onStale()            the server refused because the call changed meanwhile (409): read it again
 *   BDCheck.firstLine(interaction)  the line This Week shows for the call: its Call summary's first line, or why
 *                                   there is none yet
 *   BDCheck.dayWord(at, today)      "Today", or "Tue, Nov 3"
 *   BDCheck.acceptedWords(answer)   what the toast says after Accept
 *
 * THE BOX: Claude's Call summary, the next step Claude suggests (held: it reaches nothing until Accept), and the
 * transcript under its toggle (with the first transcript under its own toggle once a person changed it), each with
 * an Edit, one part at a time; then Accept (one click, no confirm) and, once the transcript was fixed since Claude
 * last wrote the summary, Redo summary. While Claude writes a new summary the box says so and has no Accept (the
 * server refuses one). Saving an edit keeps the call waiting.
 *
 * Routes (docs/bd/api-contract.md): PATCH /api/bd/interactions/{id} ({summary} | {transcript} | {held_step}),
 * POST /api/bd/interactions/{id}/accept ({held_step_id}), POST /api/bd/interactions/{id}/redo-summary. Every value
 * goes in as text; nothing is logged.
 */
(function () {
  "use strict";

  var BD = window.BD, Api = window.BDApi;
  var esc = BD.esc, ico = BD.icon;

  var PART_LABEL = { summary: "Call summary", step: "Suggested next step", transcript: "Transcript" };
  var EDIT_PART = { summary: "Edit the call summary", step: "Edit the suggested next step", transcript: "Edit the transcript" };

  function dayWord(at, today) {
    var day = BD.bizDateOf(at);
    if (!day) return "";
    return day === today ? "Today" : BD.fmtDay(day, today);
  }

  /** Why a call has no summary to show yet, or "" when it has one. */
  function noSummaryWords(i) {
    var c = i.check || {};
    if (!i.transcript && i.recording && !i.recording.transcribed_at) return "Claude writes the summary once the transcript is made.";
    if (c.redoing) return "Claude is writing a new summary.";
    if (c.summary_coming) return "Claude is writing the summary.";
    return "No summary on this call.";
  }

  function firstLine(i) {
    var s = String((i && i.summary) || "").trim();
    return s ? s.split(/\r?\n/)[0] : noSummaryWords(i || {});
  }

  function acceptedWords(d) {
    var held = d && d.step;
    if (held === "confirmed") return "Call checked. Its next step is on the contact.";
    if (held === "pending") return "Call checked. Its next step is a suggestion under yours.";
    if (held === "set_aside") return "Call checked. A newer call's next step stays.";
    return "Call checked.";
  }

  function box(host, interaction, opts) {
    var o = opts || {};
    var i = interaction;
    var st = { part: null, tx: false, ftx: false, busy: false };
    var key = "wk-chk-" + Number(i.id);

    function fail(e) { BD.toast(BD.errText(e), { kind: "error" }); }

    function q(sel) { return host.querySelector(sel); }

    function focusOn() {
      for (var n = 0; n < arguments.length; n++) {
        var el = q(arguments[n]);
        if (!el || el.disabled) continue;
        if (!el.matches("a[href], button, input, select, textarea, [tabindex]")) el.setAttribute("tabindex", "-1");
        try { el.focus({ preventScroll: true }); } catch (e) { el.focus(); }
        return;
      }
    }

    function head(part, editable) {
      return '<div class="cd-check-head"><p class="cd-check-label" id="' + key + "-" + part + '">' + esc(PART_LABEL[part]) + "</p>" +
        (editable ? '<button type="button" class="btn-link cd-check-edit" data-chk="edit" data-part="' + part + '" aria-label="' +
          esc(EDIT_PART[part]) + '">' + ico("pencil", 16) + "Edit</button>" : "") + "</div>";
    }

    function textEditor(part) {
      var tx = part === "transcript";
      return '<div class="field cd-tl-edit"><textarea class="textarea" id="' + key + "-ta" + '" rows="' + (tx ? 8 : 3) +
        '" aria-labelledby="' + key + "-" + part + '">' + esc((tx ? i.transcript : i.summary) || "") + "</textarea>" +
        '<p class="field-error" id="' + key + '-err" role="alert" hidden></p>' +
        '<div class="cd-actions"><button type="button" class="btn" data-chk="save">Save</button>' +
        '<button type="button" class="btn btn-tertiary" data-chk="cancel">Cancel</button></div></div>';
    }

    function transcriptHTML() {
      var first = i.check && i.check.first_transcript;
      return '<p class="cd-tl-links cd-check-txlink"><button type="button" class="btn-link cd-tl-tx" data-chk="tx" aria-expanded="' + st.tx +
        '" aria-controls="' + key + '-tx">Transcript</button></p>' +
        '<div class="cd-tl-transcript" id="' + key + '-tx"' + (st.tx ? "" : " hidden") + ">" +
        (i.recording ? '<p class="cd-tl-tx-mark">Recorded on speaker</p><div class="cd-tl-tx-text">' + esc(i.transcript) + "</div>"
          : esc(i.transcript)) +
        (first ? '<p class="cd-tl-first-toggle"><button type="button" class="btn-link cd-tl-tx" data-chk="ftx" aria-expanded="' + st.ftx +
          '" aria-controls="' + key + '-ftx">First transcript</button></p>' +
          '<div class="cd-tl-first" id="' + key + '-ftx"' + (st.ftx ? "" : " hidden") + '><p class="cd-tl-tx-mark">What the machine first heard</p>' +
          '<div class="cd-tl-tx-text">' + esc(first) + "</div></div>" : "") + "</div>";
    }

    function editedHTML() {
      var c = i.check;
      if (!c || !c.edited_by) return "";
      var day = dayWord(c.edited_at, o.today), time = BD.fmtBizTime(c.edited_at);
      var when = day === "Today" ? "today" : (day ? "on " + day : "");
      return '<p class="cd-tl-by" data-chk-edited>Edited by ' + esc(c.edited_by.name || "someone") +
        (when ? " " + esc(when) + (time ? " at " + esc(time) : "") : "") + ".</p>";
    }

    function acceptLabel() {
      var day = dayWord(i.occurred_at, o.today);
      var who = i.contact && i.contact.name ? " with " + i.contact.name : "";
      return day === "Today" ? "Accept today's call" + who : (day ? "Accept the call on " + day + who : "Accept the call" + who);
    }

    function draw() {
      var c = i.check, held = c.held_step, part = st.part;
      var summary = part === "summary" ? textEditor("summary")
        : (i.summary ? '<p class="cd-tl-text" data-chk-summary>' + esc(i.summary) + "</p>"
          : '<p class="cd-tl-note" data-chk-summary>' + esc(noSummaryWords(i)) + "</p>");
      var coming = c.summary_coming || (!i.transcript && !!(i.recording && !i.recording.transcribed_at));
      var step = part === "step" && held ? '<div class="cd-check-stepedit" data-chk-step-editor></div>'
        // The day Accept gives it: a day already past becomes today (call_summary.accept), so none is shown here.
        : (held ? '<p class="cd-check-step" data-chk-step>' + esc(held.action) +
          (held.due_date ? '<span class="cd-check-when">, ' + esc(BD.fmtDay(o.today && held.due_date < o.today ? o.today : held.due_date, o.today)) + "</span>" : "") + "</p>"
          : '<p class="cd-tl-note" data-chk-step>' + (coming ? "It comes with the summary." : "No next step suggested.") + "</p>");
      var tx = !i.transcript ? "" : head("transcript", !part) + (part === "transcript" ? textEditor("transcript") : transcriptHTML());
      var me = o.me || {};
      var mine = !i.user || i.user.id === me.id;
      var wait = mine ? "Waiting for you to check" : "Waiting for " + (i.user.name || "its salesperson") + " to check";
      host.innerHTML = '<div class="cd-check cd-check-inline" data-check="' + esc(i.id) + '">' +
        '<p class="cd-check-wait"><span class="pill pill-warn">' + esc(wait) + "</span></p>" +
        head("summary", !part) + summary + head("step", !part && !!held) + step + tx + editedHTML() +
        (part || c.redoing ? "" : '<div class="cd-check-acts"><button type="button" class="btn" data-chk="accept" aria-label="' +
          esc(acceptLabel()) + '">Accept</button>' +
          (c.can_redo ? '<button type="button" class="btn btn-tertiary cd-check-redo" data-chk="redo">' + ico("refresh", 18) +
            "Redo summary</button>" : "") + "</div>") + "</div>";
      if (part === "step" && held) mountStep(held);
    }

    function mountStep(held) {
      var slot = q("[data-chk-step-editor]");
      if (!slot) return;
      window.BDCall.stepEditor(slot, {
        action: held.action, date: held.due_date || "", promised: !!held.promised,
        promisedLabel: ((i.contact && i.contact.name) || "They").split(" ")[0] + " asked for this date", today: o.today,
        actionLabel: "What's next", dateLabel: "When", keepDay: true,
        onSave: function (v) { saveStep(held, v); },
        onCancel: function () { endEdit("step"); },
      });
      focusOn('[data-field="recaction"]');
    }

    function endEdit(part) {
      st.part = null;
      draw();
      focusOn('[data-chk="edit"][data-part="' + part + '"]', '[data-chk="accept"]', "[data-check]");
    }

    function openEdit(part) {
      if (!PART_LABEL[part] || st.busy) return;
      st.part = part;
      draw();
      if (part === "step") return;
      var ta = q("#" + key + "-ta");
      if (ta) { ta.focus(); try { ta.setSelectionRange(ta.value.length, ta.value.length); } catch (e) { /* not a text box */ } }
    }

    function saved(ans, part, words) {
      i = ans.interaction || i;
      st.busy = false;
      if (typeof o.onSaved === "function") o.onSaved(i);
      endEdit(part);
      BD.toast(words, { kind: "ok" });
    }

    function refused(e, btn) {
      st.busy = false;
      BD.setBusy(btn, false);
      fail(e);
      if (e && e.status === 409 && typeof o.onStale === "function") o.onStale();
    }

    function saveText(btn) {
      var part = st.part, ta = q("#" + key + "-ta"), err = q("#" + key + "-err");
      if (!ta || st.busy) return;
      var text = ta.value.trim(), was = String((part === "transcript" ? i.transcript : i.summary) || "").trim();
      err.hidden = true;
      if (text === was) { endEdit(part); return; }
      // A Recorded call's transcript is fixed, never emptied (#1097; the server refuses it too).
      if (part === "transcript" && !text) {
        err.textContent = "The transcript can't be empty. Press Cancel to keep it as it was."; err.hidden = false; ta.focus(); return;
      }
      var body = {};
      body[part] = text;
      st.busy = true;
      BD.setBusy(btn, true);
      Api.patch(Api.path("interactions", i.id), body).then(function (ans) {
        saved(ans, part, part === "transcript" ? "Transcript saved." : "Call summary saved.");
      }, function (e) {
        st.busy = false;
        BD.setBusy(btn, false);
        err.textContent = BD.errText(e);
        err.hidden = false;
        ta.focus();
      });
    }

    /** The held step changed (PATCH {"held_step"}): it stays held; the body names the step the box showed. */
    function saveStep(held, v) {
      if (v.action === held.action && (v.date || null) === (held.due_date || null) && !!v.promised === !!held.promised) {
        endEdit("step");
        return;
      }
      var btn = q('[data-act="rec-save"]');
      st.busy = true;
      BD.setBusy(btn, true);
      Api.patch(Api.path("interactions", i.id), { held_step: { id: held.id, action: v.action, due_date: v.date || null, promised: !!v.promised } })
        .then(function (ans) {
          saved(ans, "step", "Next step saved. Nothing changes on the contact until you accept the call.");
        }, function (e) { refused(e, btn); });
    }

    function accept(btn) {
      if (st.busy) return;
      var held = i.check.held_step;
      st.busy = true;
      BD.setBusy(btn, true);
      Api.post(Api.path("interactions", i.id, "accept"), { held_step_id: held ? held.id : null }).then(function (ans) {
        st.busy = false;
        if (typeof o.onAccepted === "function") o.onAccepted(ans);
      }, function (e) { refused(e, btn); });
    }

    function redo(btn) {
      if (st.busy) return;
      st.busy = true;
      BD.setBusy(btn, true);
      Api.post(Api.path("interactions", i.id, "redo-summary")).then(function (ans) {
        i = ans.interaction || i;
        st.busy = false;
        draw();
        focusOn("[data-chk-summary]", "[data-check]");
        BD.toast(ans && ans.changed === false ? "Claude is already writing a new summary."
          : "Claude is writing a new summary. Check it when it comes.", { kind: "ok" });
        if (typeof o.onSaved === "function") o.onSaved(i);
      }, function (e) { refused(e, btn); });
    }

    function toggle(btn, which) {
      st[which] = !st[which];
      btn.setAttribute("aria-expanded", String(st[which]));
      var panel = q("#" + btn.getAttribute("aria-controls"));
      if (panel) panel.hidden = !st[which];
    }

    host.addEventListener("click", function (e) {
      var btn = e.target.closest ? e.target.closest("[data-chk]") : null;
      if (!btn || !host.contains(btn)) return;
      var act = btn.getAttribute("data-chk");
      if (act === "accept") accept(btn);
      else if (act === "redo") redo(btn);
      else if (act === "edit") openEdit(btn.getAttribute("data-part"));
      else if (act === "save") saveText(btn);
      else if (act === "cancel") endEdit(st.part);
      else if (act === "tx") toggle(btn, "tx");
      else if (act === "ftx") toggle(btn, "ftx");
    });
    host.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && st.part && st.part !== "step" && e.target && e.target.tagName === "TEXTAREA") {
        e.preventDefault();
        e.stopPropagation();
        endEdit(st.part);
      }
    });

    draw();
    return {
      editing: function () { return st.part != null || st.busy; },
      interaction: function () { return i; },
    };
  }

  window.BDCheck = { box: box, firstLine: firstLine, dayWord: dayWord, acceptedWords: acceptedWords };
})();
