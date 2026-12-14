/* Record a Call's transcript (#885; GLOSSARY.md "Record a Call", "Recorded call"), as window.BDTranscribe:
 * turn a saved recording into text in this browser and send it to its call. One transcript at a time.
 *
 *   BDTranscribe.run({interactionId, name, blob | url}) -> Promise<answer | null>
 *       blob: the recording still in the page (just uploaded); url: its Play address
 *       (i.recording.url), for Make transcript after a failure or a closed tab. The answer is
 *       POST /api/bd/interactions/{id}/transcript's ({heard, interaction, step_before, duplicate});
 *       null when it failed (the call then shows Make transcript).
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
 * Each change is announced on document as "bd:transcript" ({detail: {interactionId, state: working |
 * done | failed}}), so a page can redraw the call's line in its History.
 */
(function () {
  "use strict";

  var BD = window.BD, Api = window.BDApi;
  var esc = BD.esc;
  var RATE = 16000;
  var FAILED = "The transcript wasn't made. The recording is saved: press Make transcript on the call to try again.";

  var job = null;   // {id, name, phase: prepare | download | transcribe | save, pct, firstUse}

  function emit(id, state) {
    try {
      document.dispatchEvent(new CustomEvent("bd:transcript", { detail: { interactionId: id, state: state } }));
    } catch (e) { /* an old browser: the page redraws on its next load */ }
  }

  function working(id) { return !!job && String(job.id) === String(id); }

  // ── the bar ──────────────────────────────────────────────────────────────────────────────────
  function barEl() {
    var el = document.getElementById("bd-txbar");
    if (!el) {
      el = document.createElement("div");
      el.id = "bd-txbar";
      el.className = "bd-txbar";
      el.setAttribute("role", "status");
      el.setAttribute("aria-live", "polite");
      el.hidden = true;
      var rec = document.getElementById("bd-recbar");
      if (rec && rec.parentNode) rec.parentNode.insertBefore(el, rec.nextSibling);
      else document.body.insertBefore(el, document.body.firstChild);
    }
    return el;
  }

  function words(j) {
    if (j.phase === "download") return "Downloading the speech model… " + j.pct + "%";
    if (j.phase === "transcribe") return "Making the transcript… " + j.pct + "%";
    if (j.phase === "save") return "Saving the transcript…";
    return "Getting the recording ready for the transcript…";
  }

  function draw() {
    var el = barEl();
    if (!job) {
      el.hidden = true;
      el.innerHTML = "";
      return;
    }
    var pct = job.phase === "download" || job.phase === "transcribe" ? job.pct : null;
    var note = job.firstUse
      ? '<p class="bd-txbar-note" data-tx-note>First time on this computer: BD downloads the speech model once (about ' +
        esc(window.BDWhisper.MODEL_MB) + " MB). After that, transcripts start right away.</p>"
      : "";
    el.innerHTML = '<div class="bd-txbar-row"><span class="bd-txbar-text" data-tx-text>' + esc(job.name) + " · " +
      esc(words(job)) + "</span>" +
      (pct == null ? '<progress class="bd-txbar-bar" max="100" aria-label="' + esc(words(job)) + '"></progress>'
        : '<progress class="bd-txbar-bar" max="100" value="' + pct + '" aria-label="' + esc(words(job)) + '"></progress>') +
      "</div>" + note;
    el.hidden = false;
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
    var audio = o.blob ? Promise.resolve(o.blob) : Api.blob(o.url);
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
      emit(id, "failed");
      BD.toast(FAILED, { kind: "error" });
      return null;
    });
  }

  window.BDTranscribe = { run: run, working: working };
})();
