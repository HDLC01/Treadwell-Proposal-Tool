/* Whisper in the browser, as a module worker (#885; GLOSSARY.md "Record a Call"). Started by bd-whisper.js
 * (window.BDWhisper), the one seam the page uses; nothing else talks to it.
 *
 * WHAT IT LOADS, all pinned. This worker hears every recorded call, so no code it runs comes from
 * anywhere but this origin, and the one binary it fetches from outside is checked byte for byte
 * (docs/bd/api-contract.md, "Whisper in the browser", has the worker's own nginx CSP line):
 *   * LIB: Transformers.js 3.8.1, its self-contained ES module build (ONNX Runtime Web's JavaScript is
 *     inside it), SERVED FROM THIS ORIGIN: frontend/bd/vendor/transformers-3.8.1/, byte for byte the
 *     npm package's dist/transformers.min.js (SHA-384 in tests/test_bd_e2e_whisper_worker.py, checked
 *     against the npm tarball's own integrity). Its ONNX Runtime uses the copy of its glue inside it
 *     (wasmPaths unset: it imports no script of its own);
 *   * ENGINE: ONNX Runtime's WebAssembly (ort-wasm-simd-threaded.jsep.wasm, 21.6 MB) from the same
 *     package on jsDelivr, fetched here and used only when its SHA-384 is ENGINE_SHA384, then handed to
 *     ONNX Runtime as bytes (wasmBinary: it fetches nothing itself). Kept in Cache Storage
 *     (ENGINE_CACHE) and checked again each time it is read from there;
 *   * MODEL: onnx-community/whisper-base.en, English only, 8-bit (q8: encoder_model_quantized.onnx,
 *     23 MB, and decoder_model_merged_quantized.onnx, 54 MB, with its tokenizer), from Hugging Face at
 *     REVISION, a fixed commit, so the same files load every time. Data, not code. Base is a step up
 *     from tiny on a phone heard through a laptop microphone, and still runs on an office PC's CPU.
 * The first transcript on a computer downloads about 100 MB in all (bd-whisper.js MODEL_MB): the
 * engine, then the model, in one progress ("download", the engine weighed at its share of the whole).
 * The browser keeps both (Cache Storage, "transformers-cache" and ENGINE_CACHE), so later transcripts
 * start right away; cached() says whether this computer already has them.
 *
 * HOW IT RUNS. One thread of WebAssembly on the CPU (no WebGPU, no extra workers: the page is not
 * cross-origin isolated, and a worker of its own keeps the page responsive while Whisper works). The
 * audio is 16 kHz mono samples, decoded by the page. Whisper reads it in 30-second chunks that overlap
 * by 5 seconds on each side (the library's own stitching); progress is the chunks done.
 *
 * A LONG CALL (up to bd-record.js's 2 hours) is handed to the library a BLOCK at a time: BLOCK_S
 * seconds, with PAD_S more on each side so a sentence across the edge is heard whole in one of them.
 * The library works out every chunk's features before it reads the first one (about 1 MB a chunk:
 * 350 MB for 2 hours), so a block at a time keeps that to a block's worth, and the progress moves from
 * the start. Each block's segments are moved to the whole recording's time, and a segment is kept
 * from the block its middle falls in (the block itself, not its padding), so a stretch heard in two
 * blocks is kept once. A call up to BLOCK_S + PAD_S is one block.
 *
 * MESSAGES. In: {id, type: "cached"} | {id, type: "transcribe", samples: Float32Array}. Out:
 * {id, type: "status", phase: "download" | "transcribe", pct} while it works, then {id, type: "done",
 * cached} | {id, type: "done", segments: [{start, end, text}]} | {id, type: "error", name}. Never a word
 * of the audio leaves this worker except as the answer to the page that sent it.
 */
const LIB = "/bd/vendor/transformers-3.8.1/transformers.min.js";
const ENGINE = "https://cdn.jsdelivr.net/npm/@huggingface/transformers@3.8.1/dist/ort-wasm-simd-threaded.jsep.wasm";
const ENGINE_SHA384 = "u/bDsx39c+wt0LbHmOCydxt4fyiig3118hQgOTfOvrfkgScM4hRo2IwTtlxyoI02";
const ENGINE_BYTES = 21596019;
const ENGINE_CACHE = "bd-whisper-engine";
const MODEL_BYTES = 80000000;      // about: the model's files, to weigh the engine's share of the download
const MODEL = "onnx-community/whisper-base.en";
const REVISION = "51eefc0af78b103839eda9e7e4f4186acc6517fe";
const HUB = "https://huggingface.co/";
// The biggest of the model's files: when the browser has it, the model has been downloaded before.
const BIGGEST = [HUB + MODEL, "resolve", REVISION, "onnx", "decoder_model_merged_quantized.onnx"].join("/");
const RATE = 16000;
const CHUNK_S = 30;
const STRIDE_S = 5;
const BLOCK_S = 600;
const PAD_S = 5;

let ready = null;      // the pipeline, once loading has started
let say = null;        // where status goes: the request being answered

function post(msg) { self.postMessage(msg); }

/** How many chunks the library reads `n` samples in (its own chunking, CHUNK_S with STRIDE_S). */
function chunksFor(n) {
  const win = RATE * CHUNK_S, jump = win - 2 * RATE * STRIDE_S;
  return n <= win ? 1 : 1 + Math.ceil((n - win) / jump);
}

async function sha384(buf) {
  const d = new Uint8Array(await crypto.subtle.digest("SHA-384", buf));
  let s = "";
  for (let i = 0; i < d.length; i++) s += String.fromCharCode(d[i]);
  return btoa(s);
}

/** ENGINE's bytes, read as they come so the download shows (onBytes(got)). */
async function download(url, onBytes) {
  const res = await fetch(url, { credentials: "omit" });
  if (!res.ok) throw Object.assign(new Error("The speech engine could not be downloaded."), { name: "EngineDownloadError" });
  if (!res.body || !res.body.getReader) return res.arrayBuffer();
  const reader = res.body.getReader(), parts = [];
  let got = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    parts.push(value);
    got += value.length;
    onBytes(got);
  }
  const out = new Uint8Array(got);
  let at = 0;
  parts.forEach((p) => { out.set(p, at); at += p.length; });
  return out.buffer;
}

/** ONNX Runtime's WebAssembly, only as ENGINE_SHA384 says it is: this computer's checked copy, else a
 *  fresh download, checked, then kept. Anything else is refused (IntegrityError) and never run. */
async function engine(onBytes) {
  let cache = null;
  try { cache = await caches.open(ENGINE_CACHE); } catch (e) { cache = null; }
  if (cache) {
    try {
      const hit = await cache.match(ENGINE);
      const kept = hit ? await hit.arrayBuffer() : null;
      if (kept && (await sha384(kept)) === ENGINE_SHA384) return kept;
    } catch (e) { /* read it again from the network */ }
  }
  const buf = await download(ENGINE, onBytes);
  if ((await sha384(buf)) !== ENGINE_SHA384) {
    throw Object.assign(new Error("The speech engine is not the pinned one."), { name: "IntegrityError" });
  }
  if (cache) {
    try { await cache.put(ENGINE, new Response(buf.slice(0), { headers: { "Content-Type": "application/wasm" } })); } catch (e) { /* kept next time */ }
  }
  return buf;
}

function load() {
  if (!ready) {
    const sizes = {};
    const share = ENGINE_BYTES / (ENGINE_BYTES + MODEL_BYTES);    // the engine's part of the one download
    const shown = (frac) => { if (say) say("download", Math.min(99, Math.floor(100 * frac))); };
    ready = import(LIB).then(async (T) => {
      T.env.allowLocalModels = false;
      T.env.useBrowserCache = true;
      T.env.remoteHost = HUB;
      const wasm = T.env.backends.onnx.wasm;
      wasm.numThreads = 1;
      wasm.proxy = false;
      wasm.wasmPaths = undefined;              // the glue inside LIB, never a script from elsewhere
      wasm.wasmBinary = await engine((got) => shown(share * Math.min(1, got / ENGINE_BYTES)));
      return T.pipeline("automatic-speech-recognition", MODEL, {
        revision: REVISION, dtype: "q8", device: "wasm",
        progress_callback: (p) => {
          if (!p || p.status !== "progress" || !p.total) return;
          sizes[p.file] = [p.loaded || 0, p.total];
          let got = 0, all = 0;
          Object.keys(sizes).forEach((k) => { got += sizes[k][0]; all += sizes[k][1]; });
          shown(share + (1 - share) * (got / all));
        },
      });
    });
    ready.catch(() => { ready = null; });      // a failed load (offline, refused) is tried again next time
  }
  return ready;
}

/** This computer has the model and the engine already: nothing to download. */
async function cached() {
  try {
    const model = await (await caches.open("transformers-cache")).match(BIGGEST);
    const kept = await (await caches.open(ENGINE_CACHE)).match(ENGINE);
    return !!(model && kept);
  } catch (e) {
    return false;
  }
}

/** The blocks a recording of `n` samples is read in: [{from, to, keepFrom, keepTo}] in samples, where
 *  from..to is what the library is given and keepFrom..keepTo the block itself (see HOW IT RUNS). */
function blocksOf(n) {
  const block = RATE * BLOCK_S, pad = RATE * PAD_S;
  const count = Math.max(1, Math.ceil((n - pad) / block));
  const out = [];
  for (let k = 0; k < count; k++) {
    const last = k === count - 1;
    out.push({ from: Math.max(0, k * block - pad), to: last ? n : Math.min(n, (k + 1) * block + pad),
               keepFrom: k * block, keepTo: last ? Infinity : (k + 1) * block });
  }
  return out;
}

async function transcribe(samples) {
  if (!samples.length) return [];
  const asr = await load();
  const blocks = blocksOf(samples.length);
  let total = 0;
  blocks.forEach((b) => { total += chunksFor(b.to - b.from); });
  let done = 0;
  const generate = asr.model.generate.bind(asr.model);
  // One generate per chunk: counting them is the progress.
  asr.model.generate = async (...args) => {
    try {
      return await generate(...args);
    } finally {
      done += 1;
      if (say) say("transcribe", Math.min(99, Math.floor((100 * done) / total)));
    }
  };
  try {
    if (say) say("transcribe", 0);
    const segments = [];
    for (const b of blocks) {
      const out = await asr(samples.subarray(b.from, b.to),
                            { chunk_length_s: CHUNK_S, stride_length_s: STRIDE_S, return_timestamps: true });
      const offset = b.from / RATE, length = (b.to - b.from) / RATE;
      (out.chunks || []).forEach((c) => {
        const t = c.timestamp || [];
        const start = Math.max(0, Math.min(length, Number(t[0]) || 0));
        const end = t[1] == null ? length : Math.max(start, Math.min(length, Number(t[1]) || start));
        const middle = (offset + (start + end) / 2) * RATE;
        if (middle < b.keepFrom || middle >= b.keepTo) return;      // the next or the last block's to keep
        segments.push({ start: offset + start, end: offset + end, text: String(c.text || "") });
      });
    }
    return segments;
  } finally {
    asr.model.generate = generate;
  }
}

self.onmessage = async (e) => {
  // Only this page's own messages. A dedicated worker's come from the page that started it, with no origin
  // (""); one that names another origin is not the page's and is not answered.
  if (e.origin && e.origin !== self.location.origin) return;
  const m = e.data || {};
  const mine = (phase, pct) => post({ id: m.id, type: "status", phase: phase, pct: pct });
  try {
    if (m.type === "cached") {
      post({ id: m.id, type: "done", cached: await cached() });
    } else if (m.type === "transcribe") {
      say = mine;
      post({ id: m.id, type: "done", segments: await transcribe(m.samples) });
    } else {
      post({ id: m.id, type: "error", name: "UnknownRequest" });
    }
  } catch (err) {
    post({ id: m.id, type: "error", name: (err && err.name) || "Error" });
  } finally {
    if (say === mine) say = null;
  }
};
