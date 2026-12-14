"""Record a Call's Whisper seam (#885), in a real Chromium: frontend/bd/js/bd-whisper.js (window.BDWhisper)
and the module worker it starts, bd-whisper-worker.js, both as served, with a FAKE Transformers.js answered
at the worker's pinned jsDelivr address. No speech model is downloaded and no request leaves the test: the
page's origin (http://localhost:9, a secure context, so Cache Storage works) is answered from disk, the
pinned library by the fake below, and anything else is aborted.

What it pins down:
  * the worker loads the EXACT pinned library (an exact version) and asks for the pinned model at its
    fixed revision, 8-bit, on WebAssembly with one thread, never from the page's own /models folder;
  * it runs in a worker, so the page keeps working while Whisper does;
  * a long call is read in BLOCKS of BLOCK_S seconds (each with PAD_S seconds of the next and the last
    one on its sides), so a 2-hour call (bd-record.js's MAX_SECONDS) never holds every 30-second window's
    features at once; the segments come back in the whole recording's time, each spoken stretch once;
  * progress: the download's bytes ("download"), then the windows done ("transcribe"), never 100 before
    the answer;
  * cached() says whether this browser already has the model (Cache Storage) without loading anything.

The fake reads the audio's own values: the test fills sample i with its second, floor(i / 16000), so a
segment the fake makes at a block's second s says which second of the WHOLE recording it is. It makes one
2-second segment at each whole second that is a multiple of 10.
"""
from __future__ import annotations

import pathlib
import re

import pytest

from _bd_browser import browser, require_playwright

ROOT = pathlib.Path(__file__).resolve().parents[2]
JS = ROOT / "frontend" / "bd" / "js"
WORKER_JS = (JS / "bd-whisper-worker.js").read_text(encoding="utf-8")
LIB = re.search(r'const LIB = "([^"]+)";', WORKER_JS).group(1)
MODEL = re.search(r'const MODEL = "([^"]+)";', WORKER_JS).group(1)
REVISION = re.search(r'const REVISION = "([^"]+)";', WORKER_JS).group(1)
ORIGIN = "http://localhost:9"
RATE = 16000
BLOCK_S = 600            # what the worker is expected to read at a time
PAD_S = 5                # and on each side of it
TWO_HOURS = 2 * 60 * 60  # bd-record.js MAX_SECONDS

PAGE = '<!doctype html><html><head><meta charset="utf-8"><title>Whisper seam</title></head><body>' \
       '<script src="/bd/js/bd-whisper.js"></script></body></html>'

# The stand-in for Transformers.js, as an ES module. It keeps what it saw on self.__fakeT, in the worker.
FAKE_LIB = r"""
const RATE = 16000;
const T = self.__fakeT = {
  inWorker: typeof WorkerGlobalScope !== "undefined" && self instanceof WorkerGlobalScope,
  pipelines: [], reads: [], generates: 0,
};
export const env = { allowLocalModels: true, useBrowserCache: false, remoteHost: "https://elsewhere.example/",
                     backends: { onnx: { wasm: { numThreads: 4, proxy: true } } } };
export async function pipeline(task, model, opts) {
  const w = env.backends.onnx.wasm;
  T.pipelines.push({ task: task, model: model, revision: opts.revision, dtype: opts.dtype, device: opts.device,
                     numThreads: w.numThreads, proxy: w.proxy, allowLocalModels: env.allowLocalModels,
                     useBrowserCache: env.useBrowserCache, remoteHost: env.remoteHost });
  const cb = opts.progress_callback;
  if (cb) {
    cb({ status: "initiate", file: "onnx/encoder_model_quantized.onnx" });
    cb({ status: "progress", file: "onnx/encoder_model_quantized.onnx", loaded: 50, total: 100 });
    cb({ status: "progress", file: "onnx/decoder_model_merged_quantized.onnx", loaded: 0, total: 100 });
  }
  const asr = async function (samples, o) {
    T.reads.push({ length: samples.length, chunk: o.chunk_length_s, stride: o.stride_length_s,
                   timestamps: o.return_timestamps });
    const win = RATE * o.chunk_length_s, jump = win - 2 * RATE * o.stride_length_s;
    const windows = samples.length <= win ? 1 : 1 + Math.ceil((samples.length - win) / jump);
    for (let i = 0; i < windows; i++) await asr.model.generate({});
    const chunks = [];
    for (let s = 0; s + 2 <= samples.length / RATE; s++) {
      const second = samples[s * RATE];
      if (second % 10 === 0) chunks.push({ timestamp: [s, s + 2], text: " s" + second });
    }
    return { text: chunks.map((c) => c.text).join(""), chunks: chunks };
  };
  asr.model = { generate: async function () { T.generates += 1; await new Promise((r) => setTimeout(r, 0)); return []; } };
  return asr;
}
"""


@pytest.fixture(scope="module")
def chromium():
    with browser() as b:
        yield b


@pytest.fixture
def seam(chromium):
    """A page with bd-whisper.js on it; returns (page, requests seen, aborted outside requests)."""
    ctx = chromium.new_context()
    seen, aborted, errors = [], [], []

    def route(r):
        url = r.request.url
        seen.append(url)
        if url == LIB:
            r.fulfill(status=200, body=FAKE_LIB, content_type="application/javascript",
                      headers={"Access-Control-Allow-Origin": "*"})
        elif url == ORIGIN + "/":
            r.fulfill(status=200, body=PAGE, content_type="text/html")
        elif url.startswith(ORIGIN + "/bd/js/"):
            path = JS / url[len(ORIGIN + "/bd/js/"):].split("?")[0]
            r.fulfill(status=200, body=path.read_bytes(), content_type="application/javascript")
        else:
            aborted.append(url)
            r.abort()
    ctx.route("**/*", route)
    page = ctx.new_page()
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(ORIGIN + "/")
    page.wait_for_function("!!window.BDWhisper")
    yield page, seen, aborted
    ctx.close()
    assert errors == [], errors
    assert aborted == [], "nothing may leave the test: %s" % aborted


def transcribe(page, seconds):
    """BDWhisper.transcribe on `seconds` of made-up audio whose sample i holds its second; returns
    {segments, statuses, left} (left: how many samples the page still holds afterwards)."""
    return page.evaluate("""async (seconds) => {
      const n = seconds * 16000, samples = new Float32Array(n);
      for (let i = 0; i < n; i++) samples[i] = Math.floor(i / 16000);
      const statuses = [];
      const segments = await window.BDWhisper.transcribe(samples, (s) => statuses.push([s.phase, s.pct]));
      return { segments: segments, statuses: statuses, left: samples.length };
    }""", seconds)


def fake(page):
    """What the fake library saw, read inside the worker."""
    workers = page.workers
    assert len(workers) == 1, "one worker, made on first use"
    return workers[0].evaluate("self.__fakeT")


def expected(seconds):
    return [(float(s), float(s + 2), "s%d" % s) for s in range(0, seconds - 1, 10) if s + 2 <= seconds]


def windows(n, chunk=30, stride=5):
    win, jump = RATE * chunk, RATE * (chunk - 2 * stride)
    return 1 if n <= win else 1 + -(-(n - win) // jump)


def test_loading_the_seam_starts_nothing(seam):
    page, seen, _aborted = seam
    assert page.workers == [], "no worker until a transcript is asked for"
    assert LIB not in seen


def test_the_worker_loads_the_pinned_library_and_model(seam):
    page, seen, _aborted = seam
    assert re.fullmatch(r"https://cdn\.jsdelivr\.net/npm/@huggingface/transformers@\d+\.\d+\.\d+/dist/"
                        r"transformers\.min\.js", LIB)
    assert re.fullmatch(r"[0-9a-f]{40}", REVISION)
    got = transcribe(page, 12)
    assert [(s["start"], s["end"], s["text"]) for s in got["segments"]] == [(0.0, 2.0, " s0"), (10.0, 12.0, " s10")]
    assert seen.count(LIB) == 1
    t = fake(page)
    assert t["inWorker"] is True, "Whisper runs in a worker: the page keeps working"
    assert t["pipelines"] == [{
        "task": "automatic-speech-recognition", "model": MODEL, "revision": REVISION, "dtype": "q8",
        "device": "wasm", "numThreads": 1, "proxy": False, "allowLocalModels": False, "useBrowserCache": True,
        "remoteHost": "https://huggingface.co/"}]
    assert got["left"] == 0, "the audio is handed to the worker, not copied"


def test_progress_is_the_download_then_the_windows_done_and_never_100_before_the_answer(seam):
    page, _seen, _aborted = seam
    got = transcribe(page, 95)                    # 95 s: 5 windows of 30 s, 20 s apart
    phases = [p for p, _pct in got["statuses"]]
    assert phases[0] == "download" and set(phases) == {"download", "transcribe"}
    assert phases.index("transcribe") > max(i for i, p in enumerate(phases) if p == "download")
    assert [pct for p, pct in got["statuses"] if p == "download"] == [50, 25]
    done = [pct for p, pct in got["statuses"] if p == "transcribe"]
    assert done == sorted(done) and done[0] == 0 and done[-1] == 99
    assert fake(page)["generates"] == windows(95 * RATE) == 5


def test_a_short_call_is_read_whole(seam):
    page, _seen, _aborted = seam
    got = transcribe(page, BLOCK_S + PAD_S)
    reads = fake(page)["reads"]
    assert [r["length"] for r in reads] == [(BLOCK_S + PAD_S) * RATE]
    assert reads[0]["chunk"] == 30 and reads[0]["stride"] == 5 and reads[0]["timestamps"] is True
    assert [(s["start"], s["end"], s["text"].strip()) for s in got["segments"]] == expected(BLOCK_S + PAD_S)


@pytest.mark.parametrize("seconds", [25 * 60 + 7, TWO_HOURS], ids=["25 minutes", "2 hours"])
def test_a_long_call_is_read_in_blocks_and_comes_back_in_the_recordings_time(seam, seconds):
    page, _seen, _aborted = seam
    got = transcribe(page, seconds)
    t = fake(page)
    lengths = [r["length"] for r in t["reads"]]
    assert len(lengths) == -(-(seconds - PAD_S) // BLOCK_S), "one read a block"
    assert max(lengths) <= (BLOCK_S + 2 * PAD_S) * RATE, "never the whole call at once"
    assert sum(lengths) >= seconds * RATE, "every second is read"
    # In the whole recording's time, each stretch once, in order.
    assert [(s["start"], s["end"], s["text"].strip()) for s in got["segments"]] == expected(seconds)
    done = [pct for p, pct in got["statuses"] if p == "transcribe"]
    assert done == sorted(done) and done[-1] == 99
    assert t["generates"] == sum(windows(n) for n in lengths)


def test_no_audio_is_no_segments(seam):
    page, _seen, _aborted = seam
    assert transcribe(page, 0)["segments"] == []


def test_cached_reads_cache_storage_and_loads_nothing(seam):
    page, seen, _aborted = seam
    assert page.evaluate("window.BDWhisper.cached()") is False
    biggest = "https://huggingface.co/%s/resolve/%s/onnx/decoder_model_merged_quantized.onnx" % (MODEL, REVISION)
    page.evaluate("""async (url) => {
      const c = await caches.open("transformers-cache");
      await c.put(url, new Response("made-up model bytes"));
    }""", biggest)
    assert page.evaluate("window.BDWhisper.cached()") is True
    assert LIB not in seen, "asking whether the model is here never downloads the library"
