/* Whisper in the browser, as a module worker (#885; GLOSSARY.md "Record a Call"). Started by bd-whisper.js
 * (window.BDWhisper), the one seam the page uses; nothing else talks to it.
 *
 * WHAT IT LOADS, all pinned, from the two places the staff tool's Content-Security-Policy allows
 * (docs/bd/api-contract.md, "Whisper in the browser", has the exact nginx lines):
 *   * LIB: Transformers.js 3.8.1 from jsDelivr, its self-contained ES module build. It brings ONNX
 *     Runtime Web, which loads its WebAssembly (ort-wasm-simd-threaded.jsep.mjs and .wasm) from the
 *     same pinned folder;
 *   * MODEL: onnx-community/whisper-base.en, English only, 8-bit (q8: encoder_model_quantized.onnx,
 *     23 MB, and decoder_model_merged_quantized.onnx, 54 MB, with its tokenizer: about 80 MB), from
 *     Hugging Face at REVISION, a fixed commit, so the same files load every time. Base is a step up
 *     from tiny on a phone heard through a laptop microphone, and still runs on an office PC's CPU.
 * The browser keeps the model (Cache Storage, "transformers-cache"), so only the first transcript on a
 * computer downloads it; cached() says whether this one already has it.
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
const LIB = "https://cdn.jsdelivr.net/npm/@huggingface/transformers@3.8.1/dist/transformers.min.js";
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

function load() {
  if (!ready) {
    const sizes = {};
    ready = import(LIB).then((T) => {
      T.env.allowLocalModels = false;
      T.env.useBrowserCache = true;
      T.env.remoteHost = HUB;
      const wasm = T.env.backends.onnx.wasm;
      wasm.numThreads = 1;
      wasm.proxy = false;
      return T.pipeline("automatic-speech-recognition", MODEL, {
        revision: REVISION, dtype: "q8", device: "wasm",
        progress_callback: (p) => {
          if (!p || p.status !== "progress" || !p.total) return;
          sizes[p.file] = [p.loaded || 0, p.total];
          let got = 0, all = 0;
          Object.keys(sizes).forEach((k) => { got += sizes[k][0]; all += sizes[k][1]; });
          if (say) say("download", Math.min(99, Math.floor((100 * got) / all)));
        },
      });
    });
    ready.catch(() => { ready = null; });      // a failed load (offline, refused) is tried again next time
  }
  return ready;
}

async function cached() {
  try {
    const cache = await caches.open("transformers-cache");
    return !!(await cache.match(BIGGEST));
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
