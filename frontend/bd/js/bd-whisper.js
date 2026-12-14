/* Whisper for Record a Call (#885), as window.BDWhisper: THE ONE SEAM between the page and the speech
 * model. bd-transcribe.js asks it; the browser tests serve a stand-in in this file's place, so no test
 * downloads a model.
 *
 *   BDWhisper.MODEL_MB                       the one-time download, about 100 MB (the first-use note says it):
 *                                            the model (about 80 MB) and ONNX Runtime's engine (21.6 MB)
 *   BDWhisper.cached() -> Promise<boolean>   this browser already has the speech model
 *   BDWhisper.transcribe(samples, onStatus) -> Promise<[{start, end, text}, ...]>
 *       samples: a Float32Array of 16 kHz mono audio; start and end are seconds into it.
 *       onStatus({phase: "download" | "transcribe", pct}) while it works.
 *
 * The work happens in a module worker, bd-whisper-worker.js (Transformers.js from this origin, ONNX
 * Runtime's engine from jsDelivr checked by its hash, the model from Hugging Face, all pinned), made on
 * first use only: a page that never makes a transcript never
 * starts it, and loading this file does nothing. A worker that fails (the model could not download,
 * the browser refused it) is dropped, so the next transcript starts a fresh one.
 */
(function () {
  "use strict";

  var WORKER = "/bd/js/bd-whisper-worker.js";
  var worker = null;
  var seq = 0;
  var waiting = {};   // id -> {resolve, reject, onStatus}

  function failAll(name) {
    var all = waiting;
    waiting = {};
    Object.keys(all).forEach(function (id) {
      var e = new Error("Whisper could not run.");
      e.name = name || "WhisperError";
      all[id].reject(e);
    });
  }

  function get() {
    if (worker) return worker;
    worker = new Worker(WORKER, { type: "module" });
    worker.onmessage = function (e) {
      var m = e.data || {};
      var w = waiting[m.id];
      if (!w) return;
      if (m.type === "status") {
        if (typeof w.onStatus === "function") {
          try { w.onStatus({ phase: m.phase, pct: m.pct }); } catch (err) { /* the page's own drawing */ }
        }
        return;
      }
      delete waiting[m.id];
      if (m.type === "done") w.resolve(m);
      else {
        var e2 = new Error("Whisper could not run.");
        e2.name = m.name || "WhisperError";
        w.reject(e2);
      }
    };
    worker.onerror = function (e) {
      if (e && typeof e.preventDefault === "function") e.preventDefault();
      try { worker.terminate(); } catch (err) { /* already gone */ }
      worker = null;
      failAll("WorkerError");
    };
    return worker;
  }

  function ask(msg, onStatus, transfer) {
    return new Promise(function (resolve, reject) {
      var w;
      try { w = get(); } catch (e) { reject(e); return; }
      seq += 1;
      msg.id = seq;
      waiting[seq] = { resolve: resolve, reject: reject, onStatus: onStatus };
      try { w.postMessage(msg, transfer || []); } catch (e) { delete waiting[msg.id]; reject(e); }
    });
  }

  window.BDWhisper = {
    MODEL_MB: 100,
    cached: function () {
      return ask({ type: "cached" }).then(function (m) { return !!m.cached; }, function () { return false; });
    },
    transcribe: function (samples, onStatus) {
      return ask({ type: "transcribe", samples: samples }, onStatus, [samples.buffer]).then(function (m) {
        return m.segments || [];
      });
    },
  };
})();
