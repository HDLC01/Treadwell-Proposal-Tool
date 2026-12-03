/* Record a Call (#884; GLOSSARY.md "Record a Call"), as window.BDRecord: one recording at a time, on any
 * BD page that offers the button (the contact page today; This Week's Next up and row menus, #886).
 *
 *   BDRecord.supported()                 the browser can record (a microphone API and MediaRecorder)
 *   BDRecord.active()                    a recording is on, being saved, or waiting to be saved again
 *   BDRecord.start({contactId, name, onFiled(interaction)})
 *   BDRecord.stop()                      Stop Recording: the same as the bar's button
 *
 * THE FLOW. start() asks the browser for the microphone (the browser asks the person once and
 * remembers), records it with MediaRecorder in the first format the browser offers of TYPES (Opus in
 * WebM on Chrome, Edge and Firefox; MP4 on Safari) at about 24 kbit/s, so two hours fit under the
 * server's 24 MB, and shows the red bar fixed at the top of the window:
 *     Recording Dana Whitlow · 03:12 · Stop Recording
 * The timer is the page's own clock (Date.now, a tick each second). Stop Recording ends it and the
 * audio is uploaded FIRST (POST /api/bd/contacts/{id}/recordings, the body the audio itself, its
 * length and start in the query): the server saves it and files the call on the contact as a
 * Recorded call. Then the bar goes, a toast says it is saved and onFiled(interaction) lets the page
 * redraw. A call that reaches MAX_SECONDS (2 hours) is stopped and saved by itself.
 *
 * NOTHING IS LOST. Until the upload has been answered the recording stays in the page:
 *   * a failed upload turns the bar into "Recording of Dana Whitlow not saved · Upload failed · Try
 *     again", and Try again sends the same recording under the same id (the server files it once);
 *   * leaving the page while recording asks "Stop and save this recording?": a link on the page gets
 *     BD's own dialog (Keep recording | Stop and save, which saves and then goes), and closing the tab
 *     or going elsewhere gets the browser's own question (beforeunload). While it is being saved the
 *     link waits for the save; while it waits to be saved again, the dialog asks before leaving it.
 *
 * Every change of state is announced on document as a "bd:recording" event ({detail: {state,
 * contactId}}: recording | saving | failed | idle), so a page can redraw its button.
 */
(function () {
  "use strict";

  var BD = window.BD, Api = window.BDApi;
  var esc = BD.esc;

  var TYPES = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"];
  var BITS = 24000;                 // about 10.8 MB an hour: two hours under the server's 24 MB
  var MAX_SECONDS = 2 * 60 * 60;    // stopped and saved by itself here
  var SLICE_MS = 1000;              // a chunk a second, so a stop never waits for one long chunk
  var LEAVE = "Stop and save this recording?";

  var cur = null;   // {contactId, name, onFiled, id, mime, stream, rec, chunks, startedAt, startedISO,
                    //  timer, state, blob, duration, thenGo}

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
      });
      document.body.appendChild(el);
    }
    return el;
  }

  function draw() {
    var el = barEl();
    if (!cur || cur.state === "starting") {
      el.hidden = true;
      el.innerHTML = "";
      document.body.classList.remove("bd-recording");
      return;
    }
    var name = "<strong>" + esc(cur.name) + "</strong>";
    var dot = '<span class="bd-recbar-dot" aria-hidden="true"></span>';
    var html;
    if (cur.state === "recording") {
      html = dot + '<span class="bd-recbar-text">Recording ' + name + ' <span aria-hidden="true">·</span> ' +
        '<span class="bd-recbar-time" data-rec-time>' + clock(elapsed()) + "</span></span>" +
        '<span class="bd-recbar-sep" aria-hidden="true">·</span>' +
        '<button type="button" class="bd-recbar-btn" data-rec-act="stop">Stop Recording</button>';
    } else if (cur.state === "failed") {
      html = '<span class="bd-recbar-text">Recording of ' + name + " not saved " +
        '<span aria-hidden="true">·</span> Upload failed</span>' +
        '<span class="bd-recbar-sep" aria-hidden="true">·</span>' +
        '<button type="button" class="bd-recbar-btn" data-rec-act="retry">Try again</button>';
    } else {
      html = '<span class="bd-recbar-text">Saving the recording of ' + name + "…</span>";
    }
    el.className = "bd-recbar is-" + cur.state;
    el.innerHTML = html;
    el.hidden = false;
    document.body.classList.add("bd-recording");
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
      BD.toast(cur.state === "failed" ? "Save or leave the last recording first." : "You are already recording " + cur.name + ".",
        { kind: "error" });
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
      cur = null;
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

  /** Send the saved audio (again, after a failure). The recording stays here until it is answered. */
  function upload() {
    var c = cur;
    if (!c || !c.blob || (c.state !== "saving" && c.state !== "failed")) return Promise.resolve(null);
    c.state = "saving";
    draw();
    emit();
    return Api.post(uploadPath(c), c.blob).then(function (r) {
      var go = c.thenGo;
      cur = null;
      draw();
      emit();
      var first = BD.firstName(c.name) || c.name;
      BD.toast("Recording saved. The call with " + first + " is in History.", { kind: "ok" });
      if (typeof c.onFiled === "function") {
        try { c.onFiled(r && r.interaction); } catch (e) { /* the page redraws on its own next load */ }
      }
      if (go) window.location.assign(go);
      return r;
    }, function (e) {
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
    if (c.state === "failed") {
      BD.dialog({ title: "Leave without saving this recording?", text: "The upload failed. Stay to try again.",
                  yes: "Leave without saving", no: "Stay", danger: true }).then(function (yes) {
        if (!yes || cur !== c) return;
        cur = null;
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
