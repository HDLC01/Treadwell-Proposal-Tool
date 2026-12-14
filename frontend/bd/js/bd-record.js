/* Record a Call (#884; GLOSSARY.md "Record a Call"), as window.BDRecord: one recording at a time, on any
 * BD page that offers the button (the contact page today; This Week's Next up and row menus, #886).
 *
 *   BDRecord.supported()                 the browser can record (a microphone API and MediaRecorder)
 *   BDRecord.active()                    a recording is on, being saved, or waiting to be saved again
 *   BDRecord.start({contactId, name, onFiled(interaction, blob)})
 *   BDRecord.stop()                      Stop Recording: the same as the bar's button
 *
 * THE FLOW. start() asks the browser for the microphone (the browser asks the person once and
 * remembers), records it with MediaRecorder in the first format the browser offers of TYPES (Opus in
 * WebM on Chrome, Edge and Firefox; MP4 on Safari) at about 24 kbit/s, so two hours fit under the
 * server's 24 MB, and shows the red bar at the top of the page, under the tool's top bar (in the
 * page's flow, so it pushes the page down and never covers the bell or the menu; it stays there as
 * the page scrolls):
 *     Recording Dana Whitlow · 03:12 · Stop Recording
 * The timer is the page's own clock (Date.now, a tick each second). Stop Recording ends it and the
 * audio is uploaded FIRST (POST /api/bd/contacts/{id}/recordings, the body the audio itself, its
 * length and start in the query): the server saves it and files the call on the contact as a
 * Recorded call. Then the bar goes, a toast says it is saved and onFiled(interaction, blob) lets the page
 * redraw and make the transcript from the recording still in hand (bd-transcribe.js, #885). A call that
 * reaches MAX_SECONDS (2 hours) is stopped and saved by itself.
 *
 * NOTHING IS LOST. Until the upload has been answered the recording stays in the page:
 *   * a failed upload turns the bar into "Recording of Dana Whitlow not saved · Upload failed · Try
 *     again · Download", and Try again sends the same recording under the same id (the server files
 *     it once);
 *   * a recording that can never be saved (over MAX_BYTES, which is never sent, or one the server
 *     refuses: a 4xx such as nginx's own 413 or a 415) turns it into "Recording of Dana Whitlow can't
 *     be saved · Download · Discard": Download saves the browser's own file ("Recorded call - Dana
 *     Whitlow - 2026-11-04.webm", the Central day it began), Discard asks and lets it go;
 *   * leaving the page while recording asks "Stop and save this recording?": a link on the page gets
 *     BD's own dialog (Keep recording | Stop and save, which saves and then goes), and closing the tab
 *     or going elsewhere gets the browser's own question (beforeunload). While it is being saved the
 *     link waits for the save; while it waits to be saved again, the dialog asks before leaving it.
 *
 * Every change of state is announced on document as a "bd:recording" event ({detail: {state,
 * contactId}}: recording | saving | failed | refused | idle), so a page can redraw its button.
 */
(function () {
  "use strict";

  var BD = window.BD, Api = window.BDApi;
  var esc = BD.esc;

  var TYPES = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"];
  var BITS = 24000;                 // about 10.8 MB an hour: two hours under the server's 24 MB
  var MAX_SECONDS = 2 * 60 * 60;    // stopped and saved by itself here
  var SLICE_MS = 1000;              // a chunk a second, so a stop never waits for one long chunk
  var MAX_BYTES = 24 * 1024 * 1024; // the server's cap (bd/recordings.py MAX_BYTES): over it, never sent
  var TOO_BIG = "That recording is too big to save. The limit is 24 MB, about 2 hours.";
  var LEAVE = "Stop and save this recording?";

  var cur = null;   // {contactId, name, onFiled, id, mime, stream, rec, chunks, startedAt, startedISO,
                    //  timer, state, blob, url (its object URL, for Download), duration, thenGo}

  function supported() {
    return !!(window.navigator && navigator.mediaDevices && typeof navigator.mediaDevices.getUserMedia === "function" &&
      typeof window.MediaRecorder === "function");
  }

  function active() { return !!cur; }

  /** The first of TYPES the browser records, or "" (let it pick). */
  function pickType() {
    var can = window.MediaRecorder && typeof MediaRecorder.isTypeSupported === "function" ? MediaRecorder.isTypeSupported : null;
    if (!can) return "";
    for (var i = 0; i < TYPES.length; i++) if (can.call(MediaRecorder, TYPES[i])) return TYPES[i];
    return "";
  }

  /** 192000 -> "03:12"; an hour and more "1:02:03". */
  function clock(ms) {
    var s = Math.max(0, Math.floor((Number(ms) || 0) / 1000));
    var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
    var two = function (n) { return (n < 10 ? "0" : "") + n; };
    return (h ? h + ":" + two(m) : two(m)) + ":" + two(r);
  }

  /** The recording's own id, made here: the server files a recording sent twice once. */
  function newId() {
    if (window.crypto && typeof crypto.randomUUID === "function") return crypto.randomUUID();
    var out = "";
    for (var i = 0; i < 32; i++) out += Math.floor(Math.random() * 16).toString(16);
    return out;
  }

  function elapsed() { return cur ? Date.now() - cur.startedAt : 0; }

  /** Let the recording go (saved, discarded or left), with its object URL. */
  function drop() {
    if (cur && cur.url) { try { URL.revokeObjectURL(cur.url); } catch (e) { /* already gone */ } }
    cur = null;
  }

  /** Download's address: the recording itself, made once. */
  function fileUrl(c) {
    if (!c.url) c.url = URL.createObjectURL(c.blob);
    return c.url;
  }

  /** "Recorded call - Dana Whitlow - 2026-11-04.webm": the contact and the Central day it began. */
  function fileName(c) {
    var type = String((c.blob && c.blob.type) || c.mime || "");
    var ext = /mp4/i.test(type) ? "mp4" : /ogg/i.test(type) ? "ogg" : "webm";
    var who = String(c.name).replace(/[\\\/:*?"<>|]+/g, "").trim() || "contact";
    return "Recorded call - " + who + " - " + BD.bizDateOf(c.startedISO) + "." + ext;
  }

  function emit() {
    try {
      document.dispatchEvent(new CustomEvent("bd:recording", {
        detail: { state: cur ? cur.state : "idle", contactId: cur ? cur.contactId : null } }));
    } catch (e) { /* an old browser: the pages redraw on their own reloads */ }
  }

  // ── the red bar ────────────────────────────────────────────────────────────────────────────────
  function barEl() {
    var el = document.getElementById("bd-recbar");
    if (!el) {
      el = document.createElement("div");
      el.id = "bd-recbar";
      el.className = "bd-recbar";
      el.setAttribute("role", "region");
      el.setAttribute("aria-label", "Call recording");
      el.addEventListener("click", function (e) {
        var b = e.target.closest && e.target.closest("[data-rec-act]");
        if (!b) return;
        var act = b.getAttribute("data-rec-act");
        if (act === "stop") stop();
        else if (act === "retry") upload();
        else if (act === "discard") discard();
        // "download" is a plain download link: the browser saves the file.
      });
      // First in the page's flow, so it pushes the page down (bd.css keeps it under the tool's top bar).
      document.body.insertBefore(el, document.body.firstChild);
    }
    return el;
  }

  function draw() {
    var el = barEl();
    if (!cur || cur.state === "starting") {
      el.hidden = true;
      el.innerHTML = "";
      return;
    }
    var name = "<strong>" + esc(cur.name) + "</strong>";
    var dot = '<span class="bd-recbar-dot" aria-hidden="true"></span>';
    var sep = '<span class="bd-recbar-sep" aria-hidden="true">·</span>';
    var html;
    if (cur.state === "recording") {
      html = dot + '<span class="bd-recbar-text">Recording ' + name + ' <span aria-hidden="true">·</span> ' +
        '<span class="bd-recbar-time" data-rec-time>' + clock(elapsed()) + "</span></span>" +
        '<span class="bd-recbar-sep" aria-hidden="true">·</span>' +
        '<button type="button" class="bd-recbar-btn" data-rec-act="stop">Stop Recording</button>';
    } else if (cur.state === "failed" || cur.state === "refused") {
      var download = '<a class="bd-recbar-btn" data-rec-act="download" href="' + esc(fileUrl(cur)) + '" download="' +
        esc(fileName(cur)) + '">Download</a>';
      html = cur.state === "failed"
        ? '<span class="bd-recbar-text">Recording of ' + name + " not saved " +
          '<span aria-hidden="true">·</span> Upload failed</span>' + sep +
          '<button type="button" class="bd-recbar-btn" data-rec-act="retry">Try again</button>' + sep + download
        : '<span class="bd-recbar-text">Recording of ' + name + " can't be saved</span>" + sep + download + sep +
          '<button type="button" class="bd-recbar-btn" data-rec-act="discard">Discard</button>';
    } else {
      html = '<span class="bd-recbar-text">Saving the recording of ' + name + "…</span>";
    }
    el.className = "bd-recbar is-" + cur.state;
    el.innerHTML = html;
    el.hidden = false;
  }

  function tick() {
    if (!cur || cur.state !== "recording") return;
    var t = document.querySelector("#bd-recbar [data-rec-time]");
    if (t) t.textContent = clock(elapsed());
    if (elapsed() >= MAX_SECONDS * 1000) stop();
  }

  // ── start, stop, upload ────────────────────────────────────────────────────────────────────────
  function start(o) {
    o = o || {};
    if (cur) {
      BD.toast(cur.state === "failed" ? "Save or leave the last recording first."
        : cur.state === "refused" ? "Download or discard the last recording first."
        : "You are already recording " + cur.name + ".", { kind: "error" });
      return Promise.resolve(false);
    }
    if (!supported()) {
      BD.toast("This browser can't record. Use Chrome, Edge, Firefox or Safari.", { kind: "error" });
      return Promise.resolve(false);
    }
    var mine = { contactId: o.contactId, name: String(o.name || "this contact"), onFiled: o.onFiled,
                 id: newId(), mime: pickType(), chunks: [], state: "starting" };
    cur = mine;
    return navigator.mediaDevices.getUserMedia({ audio: true }).then(function (stream) {
      var opts = { audioBitsPerSecond: BITS };
      if (mine.mime) opts.mimeType = mine.mime;
      var rec = new MediaRecorder(stream, opts);
      rec.addEventListener("dataavailable", function (e) { if (e.data && e.data.size) mine.chunks.push(e.data); });
      mine.stream = stream;
      mine.rec = rec;
      rec.start(SLICE_MS);
      mine.startedAt = Date.now();
      mine.startedISO = new Date(mine.startedAt).toISOString();
      mine.state = "recording";
      mine.timer = setInterval(tick, 1000);
      draw();
      emit();
      BD.announce("Recording " + mine.name + ". Press Stop Recording when the call ends.");
      return true;
    }).catch(function (e) {
      if (mine.stream) stopTracks(mine.stream);
      drop();
      draw();
      emit();
      var blocked = e && (e.name === "NotAllowedError" || e.name === "SecurityError");
      BD.toast(blocked ? "The browser didn't let BD use the microphone. Allow it for this site, then try again."
        : "The microphone could not start. Check it is plugged in, then try again.", { kind: "error" });
      return false;
    });
  }

  function stopTracks(stream) {
    try { stream.getTracks().forEach(function (t) { t.stop(); }); } catch (e) { /* already stopped */ }
  }

  /** Stop Recording: the length is the page's clock, the audio every chunk so far; then upload. */
  function stop() {
    var c = cur;
    if (!c || c.state !== "recording") return Promise.resolve(null);
    clearInterval(c.timer);
    c.duration = Math.max(0, Math.floor(elapsed() / 1000));
    c.state = "saving";
    draw();
    emit();
    return new Promise(function (resolve) {
      if (!c.rec || c.rec.state === "inactive") { resolve(); return; }
      c.rec.addEventListener("stop", function () { resolve(); }, { once: true });
      try { c.rec.stop(); } catch (e) { resolve(); }
    }).then(function () {
      stopTracks(c.stream);
      c.blob = new Blob(c.chunks, { type: (c.rec && c.rec.mimeType) || c.mime || "audio/webm" });
      c.chunks = [];
      return upload();
    });
  }

  function uploadPath(c) {
    return Api.path("contacts", c.contactId, "recordings") + "?recording_id=" + encodeURIComponent(c.id) +
      "&duration_s=" + encodeURIComponent(c.duration) + "&started_at=" + encodeURIComponent(c.startedISO);
  }

  /** A refusal that sending the same recording again can never get past: any 4xx but a lapsed sign-in
   *  (401), a timeout (408) or too many requests (429). Network failures (0) and 5xx can be tried again. */
  function refusedBy(e) {
    var s = e && e.status;
    return s >= 400 && s < 500 && s !== 401 && s !== 408 && s !== 429;
  }

  /** The recording can't be saved: keep it for Download (or Discard) and say why. */
  function refuse(c, why) {
    c.state = "refused";
    c.thenGo = null;
    draw();
    emit();
    BD.toast(why + " Download it to keep it.", { kind: "error" });
    return null;
  }

  /** Discard a recording that can't be saved, after asking. */
  function discard() {
    var c = cur;
    if (!c || c.state !== "refused") return Promise.resolve(false);
    return BD.dialog({ title: "Discard this recording?", text: "Only a copy you downloaded will be left.",
                       yes: "Discard", no: "Keep it", danger: true }).then(function (yes) {
      if (!yes || cur !== c) return false;
      drop();
      draw();
      emit();
      return true;
    });
  }

  /** Send the saved audio (again, after a failure). The recording stays here until it is answered. */
  function upload() {
    var c = cur;
    if (!c || !c.blob || (c.state !== "saving" && c.state !== "failed")) return Promise.resolve(null);
    if (c.blob.size > MAX_BYTES) return Promise.resolve(refuse(c, TOO_BIG));
    c.state = "saving";
    draw();
    emit();
    return Api.post(uploadPath(c), c.blob).then(function (r) {
      var go = c.thenGo;
      drop();
      draw();
      emit();
      var first = BD.firstName(c.name) || c.name;
      BD.toast("Recording saved. The call with " + first + " is in History.", { kind: "ok" });
      if (typeof c.onFiled === "function") {
        try { c.onFiled(r && r.interaction, c.blob); } catch (e) { /* the page redraws on its own next load */ }
      }
      if (go) window.location.assign(go);
      return r;
    }, function (e) {
      if (refusedBy(e)) return refuse(c, BD.errText(e));
      c.state = "failed";
      c.thenGo = null;
      draw();
      emit();
      BD.toast(BD.errText(e) + " The recording is still here: press Try again.", { kind: "error" });
      return null;
    });
  }

  // ── leaving the page ───────────────────────────────────────────────────────────────────────────
  function onBeforeUnload(e) {
    if (!cur || cur.state === "starting") return undefined;
    e.preventDefault();
    e.returnValue = LEAVE;
    return LEAVE;
  }
  if (typeof window.addEventListener === "function") window.addEventListener("beforeunload", onBeforeUnload);

  /** A link that leaves this page (not a tel:, mailto: or sms: link, a #, a new tab or a download). */
  function leavingHref(a, e) {
    if (!a || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return "";
    if ((a.getAttribute("target") || "").toLowerCase() === "_blank" || a.hasAttribute("download")) return "";
    var raw = a.getAttribute("href") || "";
    if (!raw || raw.charAt(0) === "#" || /^(tel|mailto|sms|javascript):/i.test(raw)) return "";
    return a.href;
  }

  document.addEventListener("click", function (e) {
    if (!cur || cur.state === "starting") return;
    var a = e.target.closest && e.target.closest("a[href]");
    var href = leavingHref(a, e);
    if (!href) return;
    e.preventDefault();
    e.stopPropagation();
    var c = cur;
    if (c.state === "saving") { c.thenGo = href; return; }
    if (c.state === "failed" || c.state === "refused") {
      BD.dialog({ title: "Leave without saving this recording?",
                  text: c.state === "failed" ? "The upload failed. Stay to try again, or download it first."
                    : "It can't be saved. Download it first to keep it.",
                  yes: "Leave without saving", no: "Stay", danger: true }).then(function (yes) {
        if (!yes || cur !== c) return;
        drop();
        draw();
        emit();
        window.location.assign(href);
      });
      return;
    }
    BD.dialog({ title: LEAVE, text: "You are recording your call with " + c.name + ". Save it before you go.",
                yes: "Stop and save", no: "Keep recording" }).then(function (yes) {
      if (!yes || cur !== c || c.state !== "recording") return;
      c.thenGo = href;
      stop();
    });
  }, true);

  window.BDRecord = { supported: supported, active: active, start: start, stop: stop, clock: clock, pickType: pickType };
})();
