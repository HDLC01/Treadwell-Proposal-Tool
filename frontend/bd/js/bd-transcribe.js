/* Record a Call's transcript (#885; GLOSSARY.md "Record a Call", "Recorded call"), as window.BDTranscribe:
 * turn a saved recording into text in this browser and send it to its call. One transcript at a time.
 *
 *   BDTranscribe.run({interactionId, name, blob | url}) -> Promise<answer | null>
 *       blob: the recording still in the page (just uploaded); url: its Play address
 *       (i.recording.url), for Make transcript after a failure or a closed tab. The answer is
 *       POST /api/bd/interactions/{id}/transcript's ({heard, interaction, step_before, duplicate});
 *       null when it failed (the call then shows Make transcript, or, when the server no longer has
 *       the audio, says so).
 *   BDTranscribe.working(interactionId)     this call's transcript is being made now
 *
 * THE FLOW. The audio is decoded here to 16 kHz mono (the browser's own decoder, OfflineAudioContext),
 * handed to Whisper through the one seam, window.BDWhisper (bd-whisper.js), and Whisper's segments are
 * sent to the call: the server keeps the transcript and decides how the call went. A bar under the top
 * bar (the Record a Call bar's place) says what is happening:
 *     Dana Whitlow · Downloading the speech model… 35%      (the first time on a computer only, under
 *                                                            the note that explains it once)
 *     Dana Whitlow · Making the transcript… 40%
 * Nothing is lost when it fails or the tab closes: the audio is on the server, and the call offers
 * Make transcript. Never logged anywhere: the audio or a word of it.
 *
 * FOR A SCREEN READER the bar's one live region (role=status) holds the name and the phase only, and
 * changes only when the phase does: the percent and the progress bar beside it move on every tick
 * without being read out, and the first-use note is outside it (read once, when the bar appears).
 *
 * Each change is announced on document as "bd:transcript" ({detail: {interactionId, state: working |
 * done | failed | gone}}; gone: the saved audio is no longer on the server, so no transcript can be
 * made), so a page can redraw the call's line in its History.
 */
(function () {
  "use strict";

  var BD = window.BD, Api = window.BDApi;
  var RATE = 16000;
  var FAILED = "The transcript wasn't made. The recording is saved: press Make transcript on the call to try again.";
  var GONE = "The recording is no longer on the server, so its transcript can't be made.";

  var job = null;   // {id, name, phase: prepare | download | transcribe | save, pct, firstUse}

  function emit(id, state) {
    try {
      document.dispatchEvent(new CustomEvent("bd:transcript", { detail: { interactionId: id, state: state } }));
    } catch (e) { /* an old browser: the page redraws on its next load */ }
  }

  function working(id) { return !!job && String(job.id) === String(id); }

  // ── the bar ──────────────────────────────────────────────────────────────────────────────────
  /** The bar, made once: its live region (the name and the phase), the percent and the progress bar
   *  beside it (not read out on each tick), and the first-use note. */
  function barEl() {
    var el = document.getElementById("bd-txbar");
    if (!el) {
      el = document.createElement("div");
      el.id = "bd-txbar";
      el.className = "bd-txbar";
      el.hidden = true;
      el.innerHTML = '<div class="bd-txbar-row"><span class="bd-txbar-text" data-tx-text>' +
        '<span role="status" aria-live="polite" aria-atomic="true" data-tx-phase></span>' +
        '<span data-tx-pct aria-hidden="true"></span></span>' +
        '<progress class="bd-txbar-bar" max="100"></progress></div>' +
        '<p class="bd-txbar-note" data-tx-note hidden></p>';
      var rec = document.getElementById("bd-recbar");
      if (rec && rec.parentNode) rec.parentNode.insertBefore(el, rec.nextSibling);
      else document.body.insertBefore(el, document.body.firstChild);
    }
    return el;
  }

  function words(j) {
    if (j.phase === "download") return "Downloading the speech model…";
    if (j.phase === "transcribe") return "Making the transcript…";
    if (j.phase === "save") return "Saving the transcript…";
    return "Getting the recording ready for the transcript…";
  }

  /** Each part is written only when it changes, so the live region speaks once a phase. */
  function put(node, text) { if (node.textContent !== text) node.textContent = text; }

  function draw() {
    var el = barEl();
    var phase = el.querySelector("[data-tx-phase]"), pctEl = el.querySelector("[data-tx-pct]");
    var bar = el.querySelector("progress"), note = el.querySelector("[data-tx-note]");
    if (!job) {
      el.hidden = true;
      put(phase, ""); put(pctEl, "");
      note.hidden = true; put(note, "");
      return;
    }
    var pct = job.phase === "download" || job.phase === "transcribe" ? job.pct : null;
    note.hidden = !job.firstUse;
    put(note, job.firstUse ? "First time on this computer: BD downloads the speech model once (about " +
      window.BDWhisper.MODEL_MB + " MB). After that, transcripts start right away." : "");
    el.hidden = false;
    put(phase, job.name + " · " + words(job));
    put(pctEl, pct == null ? "" : " " + pct + "%");
    bar.setAttribute("aria-label", words(job));
    if (pct == null) bar.removeAttribute("value");
    else if (bar.getAttribute("value") !== String(pct)) bar.setAttribute("value", String(pct));
  }

  // ── the audio ────────────────────────────────────────────────────────────────────────────────
  /** The recording as 16 kHz mono samples (the browser decodes and resamples it). */
  function decode(blob) {
    return blob.arrayBuffer().then(function (buf) {
      var Ctx = window.OfflineAudioContext || window.webkitOfflineAudioContext;
      if (!Ctx) throw new Error("This browser can't read audio.");
      var ctx = new Ctx(1, RATE, RATE);
      return new Promise(function (resolve, reject) {
        var p = ctx.decodeAudioData(buf, resolve, reject);
        if (p && typeof p.then === "function") p.then(resolve, reject);
      });
    }).then(function (audio) {
      var n = audio.length, ch = audio.numberOfChannels;
      if (ch === 1) return new Float32Array(audio.getChannelData(0));
      var out = new Float32Array(n);
      for (var c = 0; c < ch; c++) {
        var d = audio.getChannelData(c);
        for (var i = 0; i < n; i++) out[i] += d[i] / ch;
      }
      return out;
    });
  }

  // ── run ──────────────────────────────────────────────────────────────────────────────────────
  function run(o) {
    o = o || {};
    var id = o.interactionId;
    if (job) {
      BD.toast("A transcript is already being made. Wait for it to finish.", { kind: "error" });
      return Promise.resolve(null);
    }
    if (!window.BDWhisper) {
      BD.toast(FAILED, { kind: "error" });
      return Promise.resolve(null);
    }
    var mine = { id: id, name: String(o.name || "this call"), phase: "prepare", pct: 0, firstUse: false };
    job = mine;
    draw();
    emit(id, "working");
    var gone = false;
    var audio = o.blob ? Promise.resolve(o.blob) : Api.blob(o.url).then(null, function (e) {
      gone = !!e && e.status === 404;            // the server no longer has it: trying again cannot help
      throw e;
    });
    return audio.then(decode).then(function (samples) {
      return window.BDWhisper.cached().then(function (has) {
        mine.firstUse = !has;
        draw();
        if (!samples.length) return [];
        return window.BDWhisper.transcribe(samples, function (s) {
          if (job !== mine || !s) return;
          if (s.phase === "download" && !mine.firstUse) return;   // reading its own copy: no download to show
          mine.phase = s.phase === "download" ? "download" : "transcribe";
          mine.pct = Math.max(0, Math.min(100, Math.round(Number(s.pct) || 0)));
          draw();
        });
      });
    }).then(function (segments) {
      mine.phase = "save";
      draw();
      return Api.post(Api.path("interactions", id, "transcript"), { segments: segments || [] });
    }).then(function (answer) {
      job = null;
      draw();
      emit(id, "done");
      return answer;
    }, function () {
      job = null;
      draw();
      emit(id, gone ? "gone" : "failed");
      BD.toast(gone ? GONE : FAILED, { kind: "error" });
      return null;
    });
  }

  window.BDTranscribe = { run: run, working: working };
})();
