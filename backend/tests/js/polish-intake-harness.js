"use strict";
/* Execute the REAL functions out of frontend/js/polish-intake.js and report what they did.
 *
 * WHY EXECUTED. Every interesting way this page can be wrong is invisible to a source assertion:
 *
 *   * "the save merges into polish_estimate" is a claim about an OBJECT, not about the word
 *     `Object.assign` appearing in the file. The way it fails is a finished takeoff disappearing
 *     when somebody flips a toggle, and the only honest check is to put takeoff rows on the model,
 *     flip a toggle, and look at what was actually queued.
 *   * `paintCondition` finds its switch by `#cond-<key>`, an id `switchHtml` writes in a different
 *     function. A grep proves both mention it; rendering the block and then flipping a toggle
 *     proves the repaint lands on the element that was rendered.
 *   * "nothing renders before the sandbox settles" is an ORDERING. Recorded here as a log of what
 *     the page wrote and when, with the sandbox's own entries in the same log.
 *   * An unbound identifier in a handler is exactly what a source test cannot see, and that class
 *     of mistake took the board down on prod on 2026-08-12.
 *
 * The condition KEYS are compared against the real js/bid-model.js, so this cannot pass
 * against a list that has drifted from the one markupChain() reads. That anchor moved when the
 * beta stopped writing worksheet cells: the keys used to have to match cellWrites() in the old
 * polish-estimate-core.js, and now they have to match the pricing engine that consumes them —
 * a toggle whose key the chain does not read is a toggle that silently does nothing.
 *
 * The COUNTY picker is executed the same way, and for the same reason. "The pick writes
 * county_remodel_rate" is a claim about a draft: it fails as a Kansas job priced at the state
 * fallback, or a Missouri job charged a Kansas rate, with the right-looking sentence on screen
 * either way. So the list is fetched, a search is typed, a row is clicked, and what landed on the
 * draft is priced through the real markupChain.
 *
 * Only the network's stand-in (TW, the sandbox module, fetch) and the clock are stubbed. The
 * renders, the model arithmetic, the handlers and the boot sequence are the page's own code, and
 * the county rows are the server's own reference table.
 *
 * Usage: node polish-intake-harness.js <frontend-dir>   →  one line of JSON
 */
const fs = require("fs");
const path = require("path");

const ROOT = path.resolve(process.argv[2]);

// Normalised on read: this harness matches the page's source text, and git hands these files out
// with CRLF on a Windows checkout. See the longer note in polish-estimate-harness.js — an
// exact-substring anchor misses on CRLF, CI stays green on LF, and the developer sees every test
// in the file report "the harness crashed" instead of anything about the product.
const read = (p) => fs.readFileSync(p, "utf8").replace(/\r\n/g, "\n");

const src = read(path.join(ROOT, "js", "polish-intake.js"));
const pageHtml = read(path.join(ROOT, "polish-intake.html"));
const P = require(path.join(ROOT, "js", "bid-model.js"));
// The one vocabulary (js/work-types.js). The page reads its questions off it as it parses
// (`var T = window.TWWorkTypes`), so it is handed to every window below under its real global name.
const W = require(path.join(ROOT, "js", "work-types.js"));
// The intake's quantity fields and Job type choice (js/intake-scope.js), and the shared county control
// (js/county-picker.js): both are loaded by the page ahead of its own script, so both are handed to the
// window below. The county control is a browser script, so it is kept as source and executed per page.
const IS = require(path.join(ROOT, "js", "intake-scope.js"));
const COUNTY_SRC = read(path.join(ROOT, "js", "county-picker.js"));

/** The REAL work-types.js and intake-scope.js, evaluated from source with the named job types set to
 *  `ready: true` (readyKeys) or `ready: false` (notReadyKeys). This is how "a later phase enables a type by flipping
 *  data, not code" is executed: nothing else in the files changes, so whatever the page does with the flipped type it
 *  does from the data. Every job type is ready now (Gyp was the last, Phase 14), so the not-ready case is the one a
 *  test has to make: it marks Gyp not ready and the page must go on treating a type that is not ready as one. */
function vocabularyWith(readyKeys, notReadyKeys) {
  let wsrc = read(path.join(ROOT, "js", "work-types.js"));
  const flip = (keys, from, to) => keys.forEach((k) => {
    if (!/^[a-z]+$/.test(k)) throw new Error("a job type key is lower-case letters: " + k);
    const re = new RegExp('(key: "' + k + '",[^\n]*ready: )' + from);
    if (!re.test(wsrc)) throw new Error("no job type " + k + " with ready: " + from + " in work-types.js");
    wsrc = wsrc.replace(re, "$1" + to);
  });
  flip(readyKeys || [], "false", "true");
  flip(notReadyKeys || [], "true", "false");
  const load = (src, req) => {
    const mod = { exports: {} };
    new Function("module", "exports", "require", "self", src)(mod, mod.exports, req, {});
    return mod.exports;
  };
  const W2 = load(wsrc, () => { throw new Error("work-types.js requires nothing"); });
  const IS2 = load(read(path.join(ROOT, "js", "intake-scope.js")), () => W2);
  return { W: W2, IS: IS2 };
}

// ── the REAL county table, out of the server module that serves it ────────────
//
// backend/reference_tax.py is what GET /api/reference/counties returns, and its rates were pulled
// one by one from the KS DOR Address Tax Rate Locator. Parsed here rather than retyped so that
// 0.07975 is the DOR's number for Johnson County and not one this test invented: a fixture with a
// made-up rate would keep passing after the table it is meant to be pinning had changed.
//
// Each row in that file is one line of double-quoted keys and plain numbers, which is already JSON.
//
// Bounded to the COUNTIES literal itself (bracket-balanced), NOT sliced to end-of-file: a CITIES
// table was added below COUNTIES in reference_tax.py, shaped as the same `{"name": ...}` dicts, and
// an unbounded slice-to-EOF swept those city rows in too — untagged (no `kind`), so the real
// countyRowLabel() then mislabelled a city ("Shawnee" in Johnson Co.) as a county ("Shawnee
// County, KS"). Bracket-balancing is safe here because no row has a nested `[`.
const COUNTIES = (function () {
  const py = read(path.join(ROOT, "..", "backend", "reference_tax.py"));
  const decl = "COUNTIES: list[dict] = [";
  const from = py.indexOf(decl);
  if (from < 0) throw new Error("COUNTIES is gone from backend/reference_tax.py — rewrite this");
  // The declaration's own type annotation ("list[dict]") has a "[" before the list literal's own —
  // start the bracket search at the "[" the decl string ends on, not the first one after `from`.
  const open = from + decl.length - 1;
  let depth = 0, end = -1;
  for (let i = open; i < py.length; i++) {
    if (py[i] === "[") depth++;
    else if (py[i] === "]" && --depth === 0) { end = i; break; }
  }
  if (end < 0) throw new Error("COUNTIES list never closes — rewrite this");
  const body = py.slice(open, end + 1);
  const rows = (body.match(/\{"name":[^}]*\}/g) || []).map((s) => JSON.parse(s));
  if (rows.length < 20) throw new Error("only parsed " + rows.length + " counties — rewrite this");
  if (rows.some((c) => "county" in c && !("fips" in c))) {
    throw new Error("parsed a CITIES-shaped row into COUNTIES — the bracket bound broke, rewrite this");
  }
  return rows;
})();

const JOHNSON_KS = COUNTIES.filter((c) => c.name === "Johnson" && c.state === "KS")[0];
if (!JOHNSON_KS || JOHNSON_KS.remodel_rate == null) {
  throw new Error("Johnson County, KS has no remodel_rate in reference_tax.py");
}

/** Lift a named function out of the page's IIFE (two-space indent), braces balanced. */
function fn(name) {
  const m = new RegExp("\\n  (?:async )?function " + name + "\\s*\\(").exec(src);
  if (!m) {
    throw new Error(name + "() is gone from polish-intake.js — rewrite this harness, don't stub it");
  }
  const i = src.indexOf("{", m.index + m[0].length - 1);
  let depth = 0;
  for (let j = i; j < src.length; j++) {
    if (src[j] === "{") depth++;
    else if (src[j] === "}" && --depth === 0) return src.slice(m.index, j + 1);
  }
  throw new Error("unbalanced braces reading " + name);
}

function grab(re, what) {
  const m = re.exec(src);
  if (!m) throw new Error(what + " is gone from polish-intake.js — rewrite this harness");
  return m[0];
}

// The server serves the CITIES table too (each row tagged kind "city"), so a search for a town finds the city's
// own full combined rate as well as its county's floor. The block above is bounded to COUNTIES on purpose;
// this reads CITIES the same way and tags its rows the way the endpoint does.
const CITY_ROWS = (function () {
  const py = read(path.join(ROOT, "..", "backend", "reference_tax.py"));
  const decl = "CITIES: list[dict] = [";
  const from = py.indexOf(decl);
  if (from < 0) throw new Error("CITIES is gone from backend/reference_tax.py — rewrite this");
  const open = from + decl.length - 1;
  let depth = 0, end = -1;
  for (let i = open; i < py.length; i++) {
    if (py[i] === "[") depth++;
    else if (py[i] === "]" && --depth === 0) { end = i; break; }
  }
  if (end < 0) throw new Error("CITIES list never closes — rewrite this");
  const rows = (py.slice(open, end + 1).match(/\{"name":[^}]*\}/g) || [])
    .map((s) => Object.assign(JSON.parse(s), { kind: "city" }));
  if (rows.length < 10) throw new Error("only parsed " + rows.length + " cities — rewrite this");
  return rows;
})();

// ── a DOM stub, only as much as this page touches ─────────────────────────────
//
// The child nodes for the switches are created FROM renderConditions' own output, which is the
// whole point: paintCondition addresses `#cond-<key>`, and a hand-written fixture could agree with
// the repaint while disagreeing with what the page rendered.
function makeDom(log, formValues) {
  const nodes = {};
  // Which element last had focus() called on it. repaintCondition puts the caret back after the
  // re-render Joint filler forces, and until this existed the page's own `again.focus &&` guard
  // short-circuited against the stub -- so the restore was unobservable and a regression that
  // dropped it would have gone on passing. Browser walks find keyboard bugs; a stub without a
  // focus() cannot.
  let focused = null;

  function node(id) {
    let html = "", hidden = false, cls = "", text = "";
    const self = {
      id, value: "", attrs: {}, listeners: [], style: {},
      get innerHTML() { return html; },
      set innerHTML(v) { html = v; log.push("html:" + id); adoptIds(v); },
      get hidden() { return hidden; },
      set hidden(v) { hidden = !!v; log.push((v ? "hide:" : "show:") + id); },
      get className() { return cls; },
      set className(v) { cls = v; log.push("class:" + id); },
      get textContent() { return text; },
      set textContent(v) { text = String(v); log.push("text:" + id); },
      setAttribute(k, v) { self.attrs[k] = v; },
      getAttribute(k) { return Object.prototype.hasOwnProperty.call(self.attrs, k)
        ? self.attrs[k] : null; },
      addEventListener(type, handler) { self.listeners.push({ type, handler }); },
      focus() { focused = id; log.push("focus:" + id); },
      // Either quote style, because the page uses both: hydrate reaches for [name='bid_date'] and
      // applyVerbal/paintProjLine build [name="…"]. A stub that only understood one silently
      // returned null for half the page's own lookups.
      querySelector(sel) {
        const m = /^\[name=['"]([^'"]+)['"]\]$/.exec(sel);
        if (m) return fields[m[1]] || null;
        return null;
      },
      querySelectorAll() { return []; },
      // What a delegated document click walks up to reach the thing it was aimed at. Attribute and
      // id selectors only, and SELF only — every click fired below is aimed at the element the page
      // rendered, so a real ancestor walk would only be able to invent a match.
      closest(sel) {
        const attr = /^\[([a-z-]+)\]$/.exec(sel);
        if (attr) {
          return Object.prototype.hasOwnProperty.call(self.attrs, attr[1]) ? self : null;
        }
        const byId = /^#([\w-]+)$/.exec(sel);
        if (byId) return self.id === byId[1] ? self : null;
        return null;
      },
    };
    return self;
  }

  // Form fields the page reaches for by name. `bid_date` is the only one it touches directly.
  const fields = {};
  Object.keys(formValues || {}).forEach((k) => { fields[k] = { name: k, value: "" }; });
  if (!fields.bid_date) fields.bid_date = { name: "bid_date", value: "" };
  // The two SF boxes the page finds by NAME (paintSfBoxes): js/intake-scope.js draws them, so a lookup that
  // asked for an id would find nothing.
  ["polish_sf", "polish_2_sf"].forEach((k) => { if (!fields[k]) fields[k] = { name: k, value: "" }; });

  /** Register a node for every id the rendered markup carries, with the attributes it carries,
   *  so a later lookup finds the element the page actually produced. */
  function adoptIds(markup) {
    String(markup).split("<div").slice(1).forEach((chunk) => {
      const head = chunk.split(">")[0];
      const id = (/id="([^"]+)"/.exec(head) || [])[1];
      if (!id) return;
      const n = node(id);
      let m;
      const attr = /([a-z-]+)="([^"]*)"/g;
      while ((m = attr.exec(head))) n.attrs[m[1]] = m[2];
      n.className = (/class="([^"]*)"/.exec(head) || ["", ""])[1];
      nodes[id] = n;
    });
  }

  const el = (id) => (nodes[id] = nodes[id] || node(id));
  return { el, nodes, fields, focusedId: () => focused };
}

function makeDocument(log) {
  const listeners = [];
  return {
    listeners,
    addEventListener(type, handler) { listeners.push({ type, handler }); log.push("listen:" + type); },
    querySelectorAll() { return []; },
    fire(type, event) {
      listeners.filter((l) => l.type === type).forEach((l) => l.handler(event));
    },
  };
}

/** A hand-cranked clock, so "the save is debounced" is observable rather than timed. */
function makeClock() {
  let due = [];
  return {
    setTimeout: (f) => { due.push({ f, live: true }); return due.length; },
    clearTimeout: (id) => { if (due[id - 1]) due[id - 1].live = false; },
    armed: () => due.filter((t) => t.live).length,
    fire: () => { const now = due; due = []; now.forEach((t) => { if (t.live) t.f(); }); },
  };
}

const scope = new Function("$", "TW", "SB", "document", "window", "clock", "fetch", `
  "use strict";
  var setTimeout = clock.setTimeout, clearTimeout = clock.clearTimeout;
  ${grab(/^  var esc = function[\s\S]*?\n  \};$/m, "esc")}
  ${grab(/^  var B = window\.TWBidModel;[^\n]*$/m, "the window.TWBidModel binding")}
  // THE VOCABULARY BINDING, then the page's one line that reads its questions off it. CONDITIONS used
  // to be a literal lifted by a regex that ran to the closing bracket; it is the table's own rows now
  // (js/work-types.js conditionsFor), so what this lifts is the call, and what it runs is the real module.
  ${grab(/^  var T = window\.TWWorkTypes;[^\n]*$/m, "the window.TWWorkTypes binding")}
  ${grab(/^  var CONDITIONS = T\.conditionsFor\("polish", "v2Intake"\);$/m, "CONDITIONS")}
  ${grab(/^  var DEFAULT_CONDITIONS = [^\n]*;$/m, "DEFAULT_CONDITIONS")}
  // Added 2026-09-03 with the cell map. adoptModel() and save() both reach for it now,
  // and a const the lifted function cannot see is a ReferenceError at boot, not a
  // product bug -- which is the whole reason grab() names what it is looking for.
  //
  // Repointed 2026-09-15: the map moved into bid-model.js, because the Review step became a
  // second writer of these same five cells and two copies is how the two screens drift. This line
  // is now an alias, and it resolves through the window.TWBidModel binding lifted above --
  // which is why that grab has to stay ahead of this one.
  ${grab(/^  var CONDITION_CELLS = B\.CONDITION_CELLS;$/m, "CONDITION_CELLS")}
  // Added 2026-09-11 with the four carry-through toggles, then down to one (reno) on
  // 2026-09-16. Gone entirely since 2026-09-23: Hanz asked for Renovation removed from this
  // page, not relocated -- see polish-intake.js's own note above CONDITIONS. CARRY_CONDITIONS,
  // carrySpec() and the carry binding no longer exist in the source, so nothing here lifts
  // or scopes them any more.
  ${grab(/^  var S = window\.TWIntakeScope;[^\n]*$/m, "the window.TWIntakeScope binding")}
  ${grab(/^  var JOB = "polish";$/m, "JOB")}
  ${grab(/^  var county = null;$/m, "county")}
  var state = {};
  var M = null;
  var form = null;
  // Who settled each of the five. A real binding rather than a stub: a click through onClick has
  // to land in humanConditions, which is what stops a second verbal run overriding it.
  var humanConditions = {};
  var saveTimer = null;
  // Set while Continue is waiting for its save or has asked the browser to leave: a second press does nothing.
  var leaving = false;
  ${fn("condOn")}
  ${fn("adoptModel")}
  ${fn("conditionCells")}
  ${fn("isCondition")}
  ${fn("switchHtml")}
  ${fn("renderConditions")}
  ${fn("paintCondition")}
  ${fn("toggleCondition")}
  // LIFTED, not stubbed, and BEFORE boot() which awaits it. This page mints the first
  // polish_estimate, so it is where a company-wide condition default has to land -- by the
  // time polish-estimate.html opens, migrateModel has already stated all nine conditions and
  // that page's own gate correctly refuses to touch them.
  ${fn("loadConditionDefaults")}
  ${fn("mountCounty")}
  ${fn("renderCountyNote")}
  ${fn("countyKeys")}
  ${fn("paintProjLine")}
  ${fn("saveSoon")}
  ${fn("sfMeasured")}
  ${fn("paintSfBoxes")}
  ${fn("save")}
  ${fn("paintSaveBlocked")}
  ${fn("renderJobTypes")}
  ${fn("renderScope")}
  ${fn("pickJobType")}
  ${fn("hydrate")}
  ${fn("onClick")}
  ${fn("onSubmit")}
  ${fn("wire")}
  ${fn("boot")}
  return { boot: boot, save: save, sfMeasured: sfMeasured, paintSfBoxes: paintSfBoxes, saveSoon: saveSoon, toggleCondition: toggleCondition,
           renderConditions: renderConditions, adoptModel: adoptModel, hydrate: hydrate,
           onClick: onClick, onSubmit: onSubmit, CONDITIONS: CONDITIONS,
           DEFAULT_CONDITIONS: DEFAULT_CONDITIONS, COUNTY_LIMIT: window.TWCounty.LIMIT,
           CONDITION_CELLS: CONDITION_CELLS, conditionCells: conditionCells,
           // The county list's load, and the picked county's four keys: both are the SHARED control's.
           loadCounties: function () { return county.load(); }, countyKeys: countyKeys,
           pickJobType: pickJobType, jobType: function () { return JOB; },
           model: function () { return M; }, state: function () { return state; },
           countyPick: function () { return county && county.hasPick() ? county.keys() : null; } };
`);

// ── a project, with the calculator's own work already on it ───────────────────
// The calculator's own v2 shapes, not an approximation of them. A model that says version 2 while
// carrying v1-shaped rows is not a model the calculator would ever write, and testing against one
// hides the normalisation migrateModel actually performs: it replaces a non-array `labor` with the
// seeded rows, so an object here would look like "the save deleted my crew" for the wrong reason.
const TAKEOFF = [
  { assembly_id: "asm-sp", assembly_name: "Salt & Pepper polish", measurement: 12500, unit: "SF" },
  { assembly_id: "asm-edge", assembly_name: "Edge grind", measurement: 900, unit: "LF" },
];
const LABOR = [
  { id: "polishing", label: "Polishing", guys: 4, days: 3, rate: 32.2 },
  { id: "mockup", label: "Mock-up", guys: 3, days: 0.5, rate: 32.2 },
];

function blob(over) {
  return Object.assign({
    __draft_id: "proj-1",
    project_name: "Nearman Creek",
    address: "1 Water Works Dr",
    city: "Kansas City", state: "KS", zip: "66101",
    bid_date: "2026-09-01",
    contact_name: "Kyle", contact_email: "kyle@example.com",
    polish_estimate: {
      version: 2,
      takeoff: JSON.parse(JSON.stringify(TAKEOFF)),
      labor: JSON.parse(JSON.stringify(LABOR)),
      conditions: { local: true, prevailing_wage: false,
                    taxable: true, remodel_tax: false },
    },
  }, over || {});
}

const FORM_VALUES = {
  project_name: "Nearman Creek", address: "1 Water Works Dr",
  city: "Kansas City", state: "ks", zip: "66101", bid_date: "2026-09-01",
  contact_name: "Kyle", contact_email: "kyle@example.com",
};

function build(opts) {
  opts = opts || {};
  const log = [];
  const rec = { saves: [], written: [], navigated: [], fetched: [], flushed: 0 };
  const store = { blob: JSON.parse(JSON.stringify(opts.blob === undefined ? blob() : opts.blob)),
                  id: opts.id || "proj-1" };
  const dom = makeDom(log, opts.formValues || FORM_VALUES);
  const doc = makeDocument(log);
  // The Continue button as the page ships it, so that "give the label back" has the page's own label to give. The write
  // that puts it there is not the page's, so it is taken back out of the log.
  const shipped = /<button\b[^>]*\bid="continue-btn"[^>]*>([^<]*)<\/button>/.exec(pageHtml);
  if (shipped) { dom.el("continue-btn").textContent = shipped[1]; log.pop(); }

  const TW = {
    getState: () => JSON.parse(JSON.stringify(store.blob)),
    setState: (partial) => {
      rec.saves.push(JSON.parse(JSON.stringify(partial)));
      store.blob = Object.assign(store.blob, JSON.parse(JSON.stringify(partial)));
      return store.blob;
    },
    // A box the page's own `input` listener saw typed into (fromUser, set by a test's typeInto) hands
    // over what is in it NOW, as a real form would; every other field is the fixture's.
    readForm: opts.readForm || (() => {
      const v = Object.assign({}, opts.formValues || FORM_VALUES);
      ["polish_sf", "polish_2_sf"].forEach((k) => {
        if (dom.fields[k] && dom.fields[k].fromUser) v[k] = dom.fields[k].value;
      });
      return v;
    }),
    writeForm: (f, values) => { rec.written.push({ isForm: f === dom.nodes["intake-form"],
                                                   values: values }); },
    withDraft: (p) => p + (p.indexOf("?") >= 0 ? "&" : "?") + "d=" + store.id,
    getDraftId: () => store.id,
    draftReady: Promise.resolve(),
    authHeaders: () => ({}),
    resolveApiBase: () => "",
    // The pagehide flush in wire() calls both of these. saveBlocked defaults to "answered" (null)
    // so every existing test keeps seeing a hidden #save-note unless a test opts into the
    // foreign-blob case via opts.saveBlockedReason -- mirrors the real shared.js contract.
    // `opts.flushState` is the answer to the save, handed over by a test that wants to hold it (Continue waits for it).
    flushState: opts.flushState ? (o) => { rec.flushed++; (rec.flushOpts = rec.flushOpts || []).push(o); return opts.flushState(); }
                                : (o) => { rec.flushed++; (rec.flushOpts = rec.flushOpts || []).push(o); },
    saveBlocked: () => (opts.saveBlockedReason || null),
    // What the page tells shared.js about its own pagehide save (X1, round 4, F4): "I will save what I hold and send it, once, as I go", asked by
    // shared.js's pagehide handler just before it would send its own. Kept so a scenario can ask it as shared.js would.
    pageSavesOnLeave: (fn) => { rec.leaveCheck = fn; },
  };

  const SB = {
    enterSandbox: async function (adoptFn) {
      log.push("sandbox:in");
      await new Promise((r) => setImmediate(r));      // it settles over two real fetches
      if (opts.copyBlob) {
        store.blob = JSON.parse(JSON.stringify(opts.copyBlob));
        store.id = "proj-1-beta";
        adoptFn(JSON.parse(JSON.stringify(opts.copyBlob)));
      }
      log.push("sandbox:out");
      return opts.sandboxOk !== false;
    },
    repointWizardLinks: function () { log.push("repoint"); },
  };

  const clock = makeClock();
  const winListeners = [];
  const vocab = (opts.fakeReady || opts.fakeNotReady)
    ? vocabularyWith(opts.fakeReady, opts.fakeNotReady) : { W: W, IS: IS };
  const win = {
    TWAuth: { ready: Promise.resolve() },
    // The REAL pricing core, under the real global name. The page's own
    // `var B = window.TWBidModel` line is lifted below, so renaming the global breaks this
    // harness instead of quietly leaving B undefined at runtime.
    TWBidModel: P,
    TWWorkTypes: vocab.W,
    TWIntakeScope: vocab.IS,
    location: { href: "https://x/polish-intake.html?d=proj-1",
                assign: (u) => rec.navigated.push(u) },
    // wire() registers its own pagehide flush directly on window (mirrors shared.js's own net
    // at shared.js:513) -- exposed so a test can fire it like a real tab close/switch.
    listeners: winListeners,
    addEventListener(type, handler) { winListeners.push({ type, handler }); },
    fire(type, event) { winListeners.filter((l) => l.type === type).forEach((l) => l.handler(event)); },
  };
  win.TW = TW;                         // js/county-picker.js reads window.TW, not an injected parameter
  if (opts.winExtra) Object.assign(win, opts.winExtra);   // e.g. TWAudienceBox, which js/audience-box.js publishes
  doc.getElementById = dom.el;         // ... and document.getElementById, for the field it fills
  // THE REAL SHARED CONTROL, executed from its own file the way the browser loads it: it sets
  // window.TWCounty, which the page's mountCounty() reads.
  // Its fetch is the page's fetch stand-in too, bound late because the stand-in is chosen below.
  let pageFetch = null;
  new Function("window", "document", "fetch", COUNTY_SRC)(win, doc, function () {
    return pageFetch.apply(null, arguments);
  });
  // The ONLY source of the county list. Nothing is seeded into the page, so a hardcoded table in
  // polish-intake.js would show up here as a search that works with the fetch never called.
  const fetchStub = async function (url, init) {
    rec.fetched.push({ url: String(url), headers: (init || {}).headers || null });
    // Reference data is a READ. A method or a body here would mean this page had started writing
    // through a path that bypasses the sandbox's draft check entirely.
    if (init && init.method) throw new Error("the intake page must not " + init.method + " " + url);
    if (init && init.body) throw new Error("the intake page must not send a body to " + url);
    // GET /api/condition-defaults -- the company's answers for the three Takeoff
    // conditions. Answered separately because this page has to survive it failing:
    // `condition_defaults` is applied to NEITHER database yet, so today it has no table
    // behind it anywhere. Default [] rather than a fixture list, so a page that seeded
    // when it had no business to shows up as an empty answer rather than silently
    // rewriting an estimator's conditions.
    if (/condition-defaults/.test(String(url))) {
      if (opts.conditionFetchFails) throw new Error("the table is not there");
      return { ok: true, json: async () => ({ ok: true,
        conditions: JSON.parse(JSON.stringify(opts.conditionDefaults || [])) }) };
    }
    return { ok: true, json: async () => ({ counties: JSON.parse(JSON.stringify(
      COUNTIES.concat(opts.extraRows || []))) }) };
  };

  pageFetch = opts.countyFetchFails
    ? async function (url) { rec.fetched.push({ url: String(url), failed: true });
                             throw new Error("reference data is down"); }
    : fetchStub;
  const api = scope(dom.el, TW, SB, doc, win, clock, pageFetch);
  return { api, dom, doc, win, TW, SB, clock, log, rec, store };
}

/** The switches as they were rendered: key, label, why, whether the track is on, and whether it
 *  is greyed out. */
function readSwitches(markup) {
  return String(markup).split('<div class="sw').slice(1).map((chunk) => {
    // The rest of the class attribute, tokenised rather than prefix-matched. A dependent switch
    // greys itself with `inert`, so "sw on inert" has to keep reading as ON; the old prefix test
    // matched the first word and would have called that switch off -- a harness bug that would
    // have looked exactly like a page bug.
    //
    // NO SWITCH ON THIS FORM IS INERT TODAY: Remove existing joint filler was the only one, and it
    // moved to the Takeoff step on 2026-09-16. Renovation, the one entry that outlived that move,
    // named no `needs` of its own and left the page entirely on 2026-09-23. The tokeniser stays
    // because it is the correct way to read a class list whatever is in it, not because anything
    // on this form still uses `inert`.
    const rest = (/^([^"]*)"/.exec(chunk) || ["", ""])[1];
    const words = rest.split(/\s+/).filter(Boolean);
    return {
      key: (/data-cond="([^"]*)"/.exec(chunk) || [])[1] || null,
      id: (/id="([^"]*)"/.exec(chunk) || [])[1] || null,
      on: words.indexOf("on") >= 0,
      inert: words.indexOf("inert") >= 0,
      cls: ["sw"].concat(words).join(" "),
      ariaChecked: (/aria-checked="([^"]*)"/.exec(chunk) || [])[1] || null,
      label: (/<span class="t">([^<]*)</.exec(chunk) || [])[1] || null,
      why: (/<span class="c">([^<]*)</.exec(chunk) || [])[1] || null,
      hasTrack: /<span class="track">/.test(chunk),
      // The cell chips came off with the step. B4/B5/D5/B6/D6 must not be back.
      namesACell: /class="cell"/.test(chunk),
    };
  });
}

/** Fire the page's own delegated click listener at one switch. */
function clickSwitch(built, key) {
  const el = built.dom.nodes["cond-" + key];
  if (!el) throw new Error("nothing was rendered with id cond-" + key);
  built.doc.fire("click", { target: el });
  return el;
}

/** Fire the page's own delegated click listener at any element it rendered, by id. */
function clickId(built, id) {
  const el = built.dom.nodes[id];
  if (!el) throw new Error("nothing was rendered with id " + id);
  built.doc.fire("click", { target: el });
  return el;
}

/** Fire a listener the page attached to one of its own elements. */
function fireOn(built, id, type, event) {
  const el = built.dom.nodes[id];
  if (!el) throw new Error("the page never reached for #" + id);
  const hits = el.listeners.filter((l) => l.type === type);
  if (!hits.length) throw new Error("#" + id + " has no " + type + " listener — wire() forgot it");
  hits.forEach((l) => l.handler(event || {}));
}

/** Type into the search box the way an estimator does: set the value, then let the page's own
 *  `input` handler see it. */
function typeCounty(built, text) {
  built.dom.nodes["county-input"].value = text;
  fireOn(built, "county-input", "input");
  return readCountyRows(built);
}

/** The county rows as they were rendered: id, index, name and the rate line. */
function readCountyRows(built) {
  const box = built.dom.nodes["county-results"];
  return String((box && box.innerHTML) || "").split('<div class="c-row').slice(1).map((chunk) => ({
    id: (/id="([^"]*)"/.exec(chunk) || [])[1] || null,
    idx: (/data-county="([^"]*)"/.exec(chunk) || [])[1] || null,
    name: (/<span class="c-name">([^<]*)</.exec(chunk) || [])[1] || null,
    rate: (/<span class="c-rate">([^<]*)</.exec(chunk) || [])[1] || null,
  }));
}

/** Which rendered row currently carries the keyboard cursor, by index. */
function highlightedRow(built) {
  const rows = readCountyRows(built);
  for (let i = 0; i < rows.length; i++) {
    const el = built.dom.nodes["county-row-" + i];
    if (el && / on$/.test(el.className)) return i;
  }
  return -1;
}

/** What the county field is showing, all of it, in one object. */
function readCountyField(built) {
  const n = built.dom.nodes;
  return {
    input: n["county-input"] ? n["county-input"].value : null,
    note: n["county-note"] ? n["county-note"].textContent : null,
    resultsHidden: n["county-results"] ? n["county-results"].hidden : null,
    clearShown: !!n["county-clear"] && n["county-clear"].hidden === false,
  };
}

/** What markupChain charges for the remodel tax, given a save this page wrote.
 *
 *  TWO calls on purpose, and the pair is the point. The engine documents `null` ("nobody has said
 *  which county" → stand the Kansas state rate up) and an explicit `0` ("we know, and it is
 *  nothing" → Missouri exempts remodel labor) as DIFFERENT inputs. js/polish-estimate.js hands it
 *  `B.num(state.county_remodel_rate)`, which flattens both to 0. So `raw` is the engine's contract
 *  and `asWired` is what a beta bid is actually charged today; where they disagree, the disagreement
 *  belongs in the open rather than inside one number.
 */
function enginePcts(save) {
  const call = (rate) => P.markupChain({
    material: 10000, labor: 20000, sf: 10000,
    conditions: save.polish_estimate.conditions, remodel_rate: rate,
  }).remodel_pct;
  return { raw: call(save.county_remodel_rate), asWired: call(P.num(save.county_remodel_rate)) };
}

/** The four draft keys off a recorded save. */
function countyOf(save) {
  return { county: save.county, county_tax_rate: save.county_tax_rate,
           county_remodel_rate: save.county_remodel_rate, county_notes: save.county_notes };
}

// Everything the page ever painted, across every scenario below. The remodel rate the workbook
// hardcodes must not appear in any of it — see the note on out.rendered.
const RENDERED = [];
function snap(built) {
  ["conditions", "county-results", "county-note", "proj-line"].forEach((id) => {
    const n = built.dom.nodes[id];
    if (!n) return;
    RENDERED.push(String(n.innerHTML || "") + " " + String(n.textContent || ""));
  });
}

// The keys the PRICING engine reads. freshModel() is where markupChain's conditions come from, so
// a toggle the page renders under any other name is a toggle that moves no money.
const out = { coreKeys: Object.keys(P.freshModel().conditions) };

// WHAT THE ENGINE READS, asked of the engine itself and of no list. The questions this page asks and the
// keys the model carries both come from the one table now (js/work-types.js), so comparing them with each
// other can no longer catch a key the table spells wrongly for both. Pricing the same job with each
// question answered both ways can: a key markupChain does not read is a toggle that moves nothing. Bond
// is the documented exception (markupChain takes bond_pct from RATES.BOND unconditionally).
out.engineMoves = (function () {
  const base = { material: 10000, labor: 8000, travel: 0, contingency: 0, fees: 0, sf: 5000, remodel_rate: 0.07975 };
  const fresh = P.freshModel().conditions;
  const total = (conditions) => P.markupChain(Object.assign({}, base, { conditions })).total;
  return Object.fromEntries(W.conditionsFor("polish", "v2Intake").map((c) => [c.key,
    total(Object.assign({}, fresh, { [c.key]: false })) !== total(Object.assign({}, fresh, { [c.key]: true }))]));
})();

(async function () {
  // ── the five toggles, from the data the page ships ──────────────────────────
  {
    const b = build();
    await b.api.boot();
    const rendered = readSwitches(b.dom.nodes["conditions"].innerHTML);
    out.conditions = {
      pageKeys: b.api.CONDITIONS.map((c) => c.key),
      defaults: b.api.DEFAULT_CONDITIONS,
      rendered,
      // Every switch keeps its plain-English line, and none of them names a worksheet cell.
      allHaveWhy: rendered.every((s) => s.why && s.why.length > 12),
      allAreSwitches: rendered.every((s) => s.hasTrack),
      noCellChips: rendered.every((s) => !s.namesACell),
    };

    // A brand-new project has no model at all: the documented defaults have to come from
    // somewhere, and "somewhere" is not the estimate page.
    const fresh = build({ blob: { __draft_id: "new-1" } });
    await fresh.api.boot();
    out.conditions.freshRender = readSwitches(fresh.dom.nodes["conditions"].innerHTML)
      .map((s) => [s.key, s.on]);

    // A v1 model — {areas: […]} with no `version` — carries conditions in the same shape.
    const v1 = build({ blob: { __draft_id: "v1", polish_estimate: {
      areas: [{ name: "Bay", sf: 1000 }],
      conditions: { local: false, prevailing_wage: true } } } });
    await v1.api.boot();
    out.conditions.v1Render = readSwitches(v1.dom.nodes["conditions"].innerHTML)
      .map((s) => [s.key, s.on]);
  }

  // ── THE THREE THAT MOVED STILL REACH THE WORKBOOK FROM HERE ─────────────────
  //
  // THIS IS THE RISK THE 2026-09-16 MOVE CARRIES, and this block is the only place a test can see
  // it. Dye, joint filler and remove-existing used to be written into cell_values by this page's
  // own `carry` loop, from this page alone. That loop is gone. Nothing on screen would notice if
  // nothing had replaced it: the questions would still be ASKED (on Takeoff), still be SAVED (on
  // the model) and still be shown back there -- and Polish!E25/E29/F29 would quietly go blank in
  // every workbook a save from THIS page touched. A blank Yes/No cell is not "No" to Kyle's
  // formulas, it is whatever his IF() falls through to, so the bid would come back wrong with the
  // screen still right.
  //
  // What replaced the loop is B.conditionCellWrites -- the one writer both screens call, driven by
  // M.conditions. So the probe has to be a round trip through the product: answer them on the
  // OTHER screen, arrive here, save for an unrelated reason, and read the cells that came out.
  {
    /** One visit to this page by a project whose three moved answers were settled on Takeoff.
     *
     *  Saved by touching a DIFFERENT switch, which is both the realistic visit and the only one
     *  that proves anything: the estimator came back to fix the address or to set Prevailing wage,
     *  not to re-answer these. A page that wrote a condition cell only when that condition was
     *  clicked would sail through a test that clicked it. */
    const visitAfterTakeoff = async (id, answers) => {
      const pg = build({ blob: { __draft_id: id, polish_estimate: {
        version: 2, takeoff: [], labor: [],
        conditions: Object.assign({ local: true, prevailing_wage: false,
                                    taxable: true, remodel_tax: false, bond: false },
                                  answers) } } });
      await pg.api.boot();
      clickSwitch(pg, "prevailing_wage");
      pg.clock.fire();
      return { page: pg, wrote: pg.rec.saves[pg.rec.saves.length - 1] };
    };

    // As Kyle's sheet ships: joint filler on, the other two off.
    const shipped = await visitAfterTakeoff("takeoff-as-shipped",
      { dye: false, joint_filler: true, remove_existing_jf: false });
    // All three the other way. Remove-existing is YES while joint filler is OFF, which is exactly
    // the combination the Takeoff step dims -- and a dimmed switch's answer still has to reach the
    // workbook, because dimming says "this moves no money here", not "nobody answered".
    const flipped = await visitAfterTakeoff("takeoff-all-flipped",
      { dye: true, joint_filler: false, remove_existing_jf: true });
    // Nothing to remove, and nothing to do the removing. F29's "No" here is the write a tidy-up
    // deletes on the grounds that it changes nothing; it is the one that must not go missing.
    const nothing = await visitAfterTakeoff("takeoff-nothing-to-remove",
      { dye: false, joint_filler: false, remove_existing_jf: false });

    const CELLS = ["Polish!E25", "Polish!E29", "Polish!F29"];
    const KEYS = ["dye", "joint_filler", "remove_existing_jf"];
    // PRESENT, not merely equal to "No". Once a key stops being written, `undefined` is what every
    // downstream reader sees, and it is falsy in exactly the places "No" is -- so the way this
    // fails is invisible to a check that only compares values.
    const written = (save) => CELLS.filter(
      (c) => Object.prototype.hasOwnProperty.call(save.cell_values, c));
    const literals = (save) => CELLS.reduce(
      (acc, c) => { acc[c] = save.cell_values[c]; return acc; }, {});

    out.moved = {
      shippedCells: literals(shipped.wrote),
      flippedCells: literals(flipped.wrote),
      nothingCells: literals(nothing.wrote),
      shippedWritten: written(shipped.wrote),
      flippedWritten: written(flipped.wrote),
      nothingWritten: written(nothing.wrote),
      // ON THE MODEL NOW, which is the inversion this change made. They were deliberately kept OFF
      // it before -- migrateModel would have dropped them -- and the whole move was into it.
      inTheModel: KEYS.filter((k) => k in shipped.page.api.model().conditions),
      savedConditions: shipped.wrote.polish_estimate.conditions,
      // AND THEY SURVIVE THE READ-BACK. migrateModel whitelists against freshModel().conditions,
      // which is the exact mechanism that used to drop them. Run over the blob the page just
      // saved rather than a hand-built one, so this is the trip the estimator's next visit takes.
      readBack: KEYS.map((k) => [k, P.migrateModel(
        JSON.parse(JSON.stringify(flipped.wrote.polish_estimate))).conditions[k]]),
      // The intake form no longer renders any of the three. Asked rather than assumed, because
      // "they moved" is only true if they left.
      stillOnScreen: readSwitches(shipped.page.dom.nodes["conditions"].innerHTML)
        .map((sw) => sw.key).filter((k) => KEYS.indexOf(k) >= 0),
    };

    // MOVES NO MONEY, AND THAT IS A NEW RISK RATHER THAN AN OLD REASSURANCE. Until today these
    // three were physically incapable of changing the beta price: they were not on the model, and
    // the model is what markupChain() is handed. They are on it now, so "they price nothing" has
    // stopped being a fact about the data shape and become a claim about the engine -- proven here
    // over two saves this page really wrote, which differ in nothing but these three keys.
    const priced = (conds) => P.markupChain({ sf: 12500, material: 8000, labor: 30000,
                                              conditions: conds, remodel_rate: null });
    out.moved.priceIdentical =
      JSON.stringify(priced(shipped.wrote.polish_estimate.conditions)) ===
      JSON.stringify(priced(flipped.wrote.polish_estimate.conditions));
    out.moved.priceTotal = priced(shipped.wrote.polish_estimate.conditions).total;
    // ONE CONDITION VECTOR IS A HIDING PLACE, so the pair is priced twice. Both saves have
    // Prevailing wage ON, because flipping it is what triggered them -- and a branch written as
    // `prevailing_wage || joint_filler` moves no money at all while prevailing wage is on.
    // Pricing the same pair again with the engine five turned the other way takes that hiding
    // place away: whichever half a masked read is hiding behind, one of the two runs has it the
    // other way round. Found by mutation: the first version of this probe stayed green with the
    // engine reading joint_filler.
    const ENGINE = ["local", "prevailing_wage", "taxable", "remodel_tax", "bond"];
    const invert = (conds) => ENGINE.reduce(
      (acc, k) => { acc[k] = !acc[k]; return acc; }, Object.assign({}, conds));
    out.moved.priceIdenticalInverted =
      JSON.stringify(priced(invert(shipped.wrote.polish_estimate.conditions))) ===
      JSON.stringify(priced(invert(flipped.wrote.polish_estimate.conditions)));
    // NOT A VACUOUS PAIR. The two saved condition sets have to really disagree about these three,
    // or "the price did not move" is a statement about two identical inputs.
    out.moved.pricedInputsDiffer = KEYS.filter(
      (k) => shipped.wrote.polish_estimate.conditions[k] !==
             flipped.wrote.polish_estimate.conditions[k]);

    // ── and they come back off their cells, through the SAME loop the engine five use ──
    // Their read-back used to be a second loop, over CARRY_CONDITIONS, sitting next to the engine
    // five's. It is one loop over CONDITION_CELLS now, which is what makes "the cell wins where
    // there is one" true of all eight rather than of five. A draft with cells and no model at all
    // is the case that proves the loop runs: every answer here is the opposite of freshModel's.
    const fromCells = build({ blob: { __draft_id: "moved-from-cells", cell_values: {
      "Polish!E25": "Yes", "Polish!E29": "No", "Polish!F29": "Yes" } } });
    await fromCells.api.boot();
    out.moved.hydrated = KEYS.map((k) => [k, fromCells.api.model().conditions[k]]);
  }

  // -- the caret, which a browser walk found once already --
  //
  // repaintCondition doesn't exist any more: toggleCondition calls paintCondition directly now,
  // because the ONLY thing that ever forced the other path -- Joint filler's dependent switch --
  // left this form on 2026-09-16, and Renovation, the one entry that outlived that move, named no
  // `needs` of its own and left entirely on 2026-09-23. What is worth pinning is what that leaves:
  // a switch flipped here must not throw away a caret the estimator tabbed somewhere else.
  {
    const b = build();
    await b.api.boot();
    // The estimator has tabbed to Remodel tax and is reading it. The click below lands somewhere
    // else entirely, the way a mouse does.
    b.dom.nodes["cond-remodel_tax"].focus();
    const beforeFlip = b.dom.nodes["conditions"].innerHTML;
    clickSwitch(b, "taxable");
    b.clock.fire();
    out.caret = {
      // Nothing on this form greys itself out because of another switch, so nothing takes the
      // re-render path. Read off the real list rather than asserted in a comment.
      dependsOn: [],
      focusUnmoved: b.dom.focusedId(),
      // The container is deliberately NOT re-rendered, so its string still carries the pre-click
      // markup while the element itself has had its class repainted in place.
      containerUntouched: beforeFlip === b.dom.nodes["conditions"].innerHTML,
      elementRepainted: b.dom.nodes["cond-taxable"].className,
    };
  }

  {
    // ── AN ANSWER GIVEN ON THE REVIEW STEP SURVIVES ARRIVING HERE ────────────
    // The exact blob the Estimate page writes when its Sales tax switch is turned off: the model
    // says taxable=false AND the cell says "No", because that page writes both. Before it wrote
    // the cell, the model said false, Epoxy!B6 still said "Yes", and this page's cell-wins rule
    // handed the estimator their old answer straight back -- then save() rewrote the model from
    // it, making the revert permanent.
    const fromReview = build({ blob: { __draft_id: "review-said-no",
      polish_estimate: { version: 2, takeoff: [], labor: [],
        conditions: { local: true, prevailing_wage: false,
                      taxable: false, remodel_tax: false, bond: false } },
      cell_values: { "Epoxy!B4": "Yes", "Polish!B4": "Yes", "Epoxy!B5": "No", "Polish!B5": "No",
                     "Epoxy!D5": "No", "Epoxy!B6": "No", "Epoxy!D6": "No" } } });
    await fromReview.api.boot();
    const rt = readSwitches(fromReview.dom.nodes["conditions"].innerHTML);
    out.roundTrip = {
      taxableOnScreen: (rt.filter((sw) => sw.key === "taxable")[0] || {}).on,
      model: fromReview.api.model().conditions.taxable,
    };

    // And the half that made the revert PERMANENT: this page's own save must not put the old
    // answer back. Driven by touching a DIFFERENT switch, which is the realistic visit -- the
    // estimator came here to set Prevailing wage, not to re-answer Sales tax.
    clickSwitch(fromReview, "prevailing_wage");
    fromReview.clock.fire();
    const wrote = fromReview.rec.saves[fromReview.rec.saves.length - 1] || {};
    out.roundTrip.savedModel = ((wrote.polish_estimate || {}).conditions || {}).taxable;
    out.roundTrip.savedCell = (wrote.cell_values || {})["Epoxy!B6"];
    out.roundTrip.theOtherOneLanded =
      ((wrote.polish_estimate || {}).conditions || {}).prevailing_wage;

    // THE COUNTERFACTUAL, so this pair cannot pass vacuously. The same visit with the cell still
    // saying "Yes" -- which is exactly what a Review step that wrote only the model would leave
    // behind -- must show the revert. If this does not disagree with the case above, the cell-wins
    // rule is not actually running and the assertions prove nothing.
    const stale = build({ blob: { __draft_id: "review-said-no-cell-stale",
      polish_estimate: { version: 2, takeoff: [], labor: [],
        conditions: { local: true, prevailing_wage: false,
                      taxable: false, remodel_tax: false, bond: false } },
      cell_values: { "Epoxy!B6": "Yes" } } });
    await stale.api.boot();
    out.roundTrip.revertsWhenCellNotWritten =
      stale.api.model().conditions.taxable === true;
  }

  // ── clicking one flips the model, queues a save, and keeps the siblings ─────
  {
    const b = build();
    await b.api.boot();
    const before = b.rec.saves.length;
    const el = clickSwitch(b, "prevailing_wage");
    const queued = { model: b.api.model().conditions.prevailing_wage,
                     armed: b.clock.armed(), savedYet: b.rec.saves.length - before };
    b.clock.fire();
    const save = b.rec.saves[b.rec.saves.length - 1];
    out.toggle = {
      flippedInTheModel: queued.model,
      // Debounced, like the calculator's: armed, not sent, until the timer runs.
      debounced: queued.armed === 1 && queued.savedYet === 0,
      savedOnce: b.rec.saves.length - before === 1,
      savedValue: save.polish_estimate.conditions.prevailing_wage,
      // THE REGRESSION. takeoff and labor live under the same key; a save that replaced the
      // object instead of merging into it would delete a finished takeoff to record one toggle.
      takeoffKept: JSON.stringify(save.polish_estimate.takeoff),
      laborKept: JSON.stringify(save.polish_estimate.labor),
      versionKept: save.polish_estimate.version,
      // The other three are untouched by flipping the fourth.
      siblingConditions: [["local", save.polish_estimate.conditions.local],
                          ["taxable", save.polish_estimate.conditions.taxable],
                          ["remodel_tax", save.polish_estimate.conditions.remodel_tax]],
      workType: save.work_type,
      cityState: save.city_state,
      // The switch that was clicked shows it, on the element renderConditions produced.
      repaintedOn: el.className,
      repaintedAria: el.getAttribute("aria-checked"),
    };

    // Off again, and the model + the class go back.
    clickSwitch(b, "prevailing_wage");
    b.clock.fire();
    out.toggle.flipsBack = b.rec.saves[b.rec.saves.length - 1]
      .polish_estimate.conditions.prevailing_wage;
    out.toggle.repaintedOff = b.dom.nodes["cond-prevailing_wage"].className;

    // Two flips inside one debounce window send ONE save carrying both. remodel_tax and bond,
    // not hard_bid (removed 2026-09-22) -- both ship false, so both flip true, same proof.
    const c = build();
    await c.api.boot();
    const n = c.rec.saves.length;
    clickSwitch(c, "remodel_tax");
    clickSwitch(c, "bond");
    c.clock.fire();
    out.toggle.coalesced = c.rec.saves.length - n;
    const last = c.rec.saves[c.rec.saves.length - 1].polish_estimate.conditions;
    out.toggle.coalescedBoth = last.remodel_tax === true && last.bond === true;
  }

  // ── a model whose only content is a takeoff ─────────────────────────────────
  // Deliberately WITHOUT a conditions object: the defaults have to be filled in without
  // disturbing what is already there.
  {
    const b = build({ blob: { __draft_id: "t1", project_name: "Takeoff only",
      polish_estimate: { takeoff: JSON.parse(JSON.stringify(TAKEOFF)),
                         labor: JSON.parse(JSON.stringify(LABOR)) } } });
    await b.api.boot();
    clickSwitch(b, "taxable");
    b.clock.fire();
    const save = b.rec.saves[b.rec.saves.length - 1];
    out.takeoffOnly = {
      takeoff: JSON.stringify(save.polish_estimate.takeoff),
      labor: JSON.stringify(save.polish_estimate.labor),
      taxable: save.polish_estimate.conditions.taxable,
      local: save.polish_estimate.conditions.local,
    };
  }

  // ── THE HIDDEN LOCAL ANSWER (Kyle 9/18; Hanz, 2026-10-05) ──────────────────
  // No "Local job" switch is drawn, but `local` is still on the model and still written to both
  // B4 cells on every save: the Labor step sets it from the job's distance, and this page must
  // carry it through untouched when somebody flips an unrelated switch.
  {
    const b = build({ blob: { __draft_id: "far-job",
      polish_estimate: { version: 2, takeoff: [], labor: [],
        conditions: { local: false, prevailing_wage: false, taxable: true,
                      remodel_tax: false, bond: false } },
      cell_values: { "Epoxy!B4": "No", "Polish!B4": "No" } } });
    await b.api.boot();
    clickSwitch(b, "taxable");
    b.clock.fire();
    const save = b.rec.saves[b.rec.saves.length - 1];
    out.hiddenLocal = {
      drawn: Object.prototype.hasOwnProperty.call(b.dom.nodes, "cond-local"),
      modelLocal: save.polish_estimate.conditions.local,
      polishB4: save.cell_values["Polish!B4"], epoxyB4: save.cell_values["Epoxy!B4"],
      switchKeys: b.api.CONDITIONS.map((c) => c.key),
      // Nothing can flip it from this page, the verbal panel included (applyVerbal gates on the
      // same isCondition that toggleCondition does): a spoken "it is local" changes nothing.
      modelLocalAfterToggle: (b.api.toggleCondition("local"), b.api.model().conditions.local),
    };
  }

  // ── THE SEAM: a brand-new project, handed to the calculator ─────────────────
  //
  // This is the one case neither page can test on its own, and it was broken. A new beta project
  // has NO polish_estimate at all, so this page writes the first one. If that blob goes out
  // without a version, two silent failures follow on the very next click: the calculator's
  // migrateModel reads it as unrecognised and replaces the estimator's toggles with defaults, and
  // backend/drafts.py — which decides "resume this project on the beta intake" by reading
  // polish_estimate.version — sends the project back to the spreadsheet intake instead.
  //
  // So the assertion is a ROUND TRIP: what this page saved, read back through the real
  // bid-model the calculator prices with.
  {
    const b = build({ blob: { __draft_id: "brand-new", project_name: "Fresh beta job" } });
    await b.api.boot();
    clickSwitch(b, "prevailing_wage");
    clickSwitch(b, "taxable");
    b.clock.fire();
    const saved = b.rec.saves[b.rec.saves.length - 1].polish_estimate;
    const readBack = P.migrateModel(JSON.parse(JSON.stringify(saved)));
    out.seam = {
      savedVersion: saved.version,
      savedConditions: saved.conditions,
      readBackConditions: readBack.conditions,
      // What backend/drafts.py._polish_beta() is handed. PostgREST gives it back as text.
      routingFlagSees: saved.version === undefined ? null : String(saved.version),
    };
  }

  // ── Continue ───────────────────────────────────────────────────────────────
  {
    const b = build();
    await b.api.boot();
    const n = b.rec.saves.length;
    let prevented = false;
    b.dom.nodes["intake-form"].listeners
      .filter((l) => l.type === "submit")
      .forEach((l) => l.handler({ preventDefault: () => { prevented = true; } }));
    out.continue_ = {
      wired: b.dom.nodes["intake-form"].listeners.some((l) => l.type === "submit"),
      prevented,
      navigated: b.rec.navigated,
      // Saved on the way out, not left on the 600ms timer that a navigation would kill.
      savedBeforeLeaving: b.rec.saves.length - n === 1,
      savedConditions: b.rec.saves.length > n
        ? !!b.rec.saves[b.rec.saves.length - 1].polish_estimate.conditions : false,
    };
  }

  // ── Continue waits for the save to be answered, then leaves (X1) ────────────────────────────────
  //
  // onSubmit used to save and navigate in the same breath, so a project's first PUT left through shared.js's
  // pagehide handler and no page ever saw its reply (tests/js/new-estimate-test-flag-harness.js runs that on the
  // real shared.js). It now asks TW.flushState to send the save and leaves when it has been ANSWERED, or when the
  // wait is over. Here the answer is given BY HAND, so the order is observable: nothing has gone while the save
  // is out, the page's own bound timer is the only thing armed, and it is cleared once the page has left.
  //
  // The four ways a wait can end that the real flushState can produce are all here, and one it cannot: it
  // answers true or false and never throws, so the throw is the page's own `catch`, which nothing else reaches.
  //
  // THE BUTTON (F5 of the audit of round 1). While it waits Continue says so (disabled, "Saving…"), a second press does
  // nothing, and once it has asked the browser to leave it says that ("Opening the estimate…"). If the browser does not
  // go, or the page throws before it asks, the button is given back with its own label and works again: the page's own
  // timer (armed once it has asked the browser to leave, so it is the one timer left after the wait's own is cleared)
  // is cranked by hand to stand for the time it takes.
  {
    const press = (b) => b.dom.nodes["intake-form"].listeners
      .filter((l) => l.type === "submit").map((l) => l.handler({ preventDefault() {} }));
    const tick = () => new Promise((r) => setImmediate(r));
    // Until the presses have finished, or a few turns of the event loop have gone by. A Continue that waits for
    // ever must show up as a page that has not left, not as a harness that never prints anything.
    const finished = async (presses) => {
      let over = false;
      Promise.all(presses).then(() => { over = true; }, () => { over = true; });
      for (let i = 0; i < 20 && !over; i++) await tick();
      return over;
    };
    const btnOf = (b) => { const n = b.dom.el("continue-btn"); return { disabled: !!n.disabled, label: n.textContent }; };

    let answer = null;
    const held = new Promise((r) => { answer = r; });
    const b = build({ flushState: () => held });
    await b.api.boot();
    const labelBefore = btnOf(b);
    const savesBefore = b.rec.saves.length;
    const pressed = press(b);
    await tick();
    const whileWaiting = { navigated: b.rec.navigated.length, savedFirst: b.rec.saves.length - savesBefore,
                           flushes: b.rec.flushed, armed: b.clock.armed(), button: btnOf(b) };
    const second = press(b);                                           // a second press while it waits
    await tick();
    whileWaiting.flushesAfterASecondPress = b.rec.flushed;
    whileWaiting.savesAfterASecondPress = b.rec.saves.length - savesBefore;
    answer(true);
    await finished(pressed.concat(second));
    const afterAnswer = { navigated: b.rec.navigated.slice(), armed: b.clock.armed(), button: btnOf(b) };
    b.clock.fire();                                                    // the browser has not gone: its timer, by hand
    const afterGiveBack = { armed: b.clock.armed(), button: btnOf(b), navigated: b.rec.navigated.length };
    await finished(press(b));                                          // and Continue works again
    const pressedAgain = { navigated: b.rec.navigated.length, flushes: b.rec.flushed, button: btnOf(b) };

    const c = build({ flushState: () => new Promise(() => {}) });      // never answered
    await c.api.boot();
    const pressedC = press(c);
    await tick();
    const beforeBound = c.rec.navigated.length;
    const buttonBeforeBound = btnOf(c);
    c.clock.fire();                                                    // the page's own wait, cranked by hand
    await finished(pressedC);

    const d = build({ flushState: () => Promise.resolve(false) });     // the save failed
    await d.api.boot();
    await finished(press(d));

    const e = build({ flushState: () => Promise.reject(new Error("boom")) });
    await e.api.boot();
    await finished(press(e));

    // the page throws BEFORE it asks the browser to leave (a draft it cannot read): nothing is saved, nothing is
    // asked of the browser, and the button is not left saying "Saving…"
    const f = build({ readForm: () => { throw new Error("cannot read the form"); } });
    await f.api.boot();
    const threwBefore = await press(f)[0].then(() => null, (err) => String(err && err.message));

    out.continueWaits = {
      labelBefore, whileWaiting, afterAnswer, afterGiveBack, pressedAgain,
      neverAnswered: { beforeBound, afterBound: c.rec.navigated.slice(), armedAfter: c.clock.armed(),
                       buttonBeforeBound, buttonAfter: btnOf(c) },
      failedSave: { navigated: d.rec.navigated.slice(), armedAfter: d.clock.armed(), button: btnOf(d) },
      threw: { navigated: e.rec.navigated.slice(), armedAfter: e.clock.armed(), saved: e.rec.saves.length > 0 },
      threwBefore: { error: threwBefore, navigated: f.rec.navigated.length, flushes: f.rec.flushed, button: btnOf(f), armed: f.clock.armed() },
    };
  }

  // ── Fault 1, the actual bug: typing must arm the debounce ──────────────────────
  //
  // wire() had no `input` listener at all -- see wire()'s own comment. NAMED fields only: the
  // county box has no `name`, and its keystrokes are a search (onCountyInput), not a draft
  // edit -- a listener that could not tell them apart would save on every character typed while
  // searching for a county, which is not what the county note is supposed to govern.
  {
    const b = build();
    await b.api.boot();
    b.dom.nodes["intake-form"].listeners
      .filter((l) => l.type === "input")
      .forEach((l) => l.handler({ target: { name: "project_name" } }));
    const armedOnNamedField = b.clock.armed();
    b.clock.fire();

    const c = build();
    await c.api.boot();
    c.dom.nodes["intake-form"].listeners
      .filter((l) => l.type === "input")
      .forEach((l) => l.handler({ target: c.dom.nodes["county-input"] }));  // the real element,
                                                                             // no `name` attribute
    out.typing = {
      wired: b.dom.nodes["intake-form"].listeners.some((l) => l.type === "input"),
      armedOnNamedField,
      savedFromTyping: b.rec.saves.length,
      quietOnCountyInput: c.clock.armed(),
    };
  }

  // ── The "0" trap: focusing a box that holds "0" must select it ─────────────────
  {
    const b = build();
    await b.api.boot();
    const fire = (t) => b.dom.nodes["intake-form"].listeners
      .filter((l) => l.type === "focusin").forEach((l) => l.handler({ target: t }));
    const mk = (over) => Object.assign({ type: "number", value: "0", selected: 0,
      select() { this.selected++; } }, over);
    const zero = mk({}), typed = mk({ value: "8000" });
    fire(zero); fire(typed);
    out.zeroTrap = {
      wired: b.dom.nodes["intake-form"].listeners.some((l) => l.type === "focusin"),
      zeroSelected: zero.selected, typedSelected: typed.selected,
    };
  }

  // ── Fault 3: nothing flushed the 600ms timer before a tab close/switch ─────────────
  //
  // shared.js's OWN pagehide net only flushes a timer THIS page armed -- see shared.js:513 -- and
  // before the fix nothing here ever armed one from typing at all. wire() now pushes a save
  // through synchronously and forces the network flush, rather than trusting the 600ms window.
  {
    const b = build();
    await b.api.boot();
    b.dom.nodes["intake-form"].listeners
      .filter((l) => l.type === "input")
      .forEach((l) => l.handler({ target: { name: "project_name" } }));
    const armedBeforeLeaving = b.clock.armed();
    const leaveCheckArmed = b.rec.leaveCheck ? b.rec.leaveCheck() : null;       // what shared.js would be told as the page goes
    b.win.fire("pagehide");
    out.pagehideFlush = {
      wired: b.win.listeners.some((l) => l.type === "pagehide"),
      // The page says, to shared.js, when its own handler will send the save: while its timer is pending, and not otherwise.
      leaveCheck: { registered: typeof b.rec.leaveCheck === "function", armed: leaveCheckArmed,
                    afterLeaving: b.rec.leaveCheck ? b.rec.leaveCheck() : null },
      armedBeforeLeaving,
      savedSynchronously: b.rec.saves.length,       // save() ran inline, not on the timer
      armedAfterLeaving: b.clock.armed(),            // the timer it cleared
      flushedTheNetwork: b.rec.flushed,              // TW.flushState(), forcing the PUT now
      flushedAsKeepalive: (b.rec.flushOpts || []).map((o) => !!(o && o.keepalive)),   // and what it asked for: a request that outlives the page
    };

    // Nothing typed, nothing armed: leaving must not manufacture a save out of thin air.
    const d = build();
    await d.api.boot();
    d.win.fire("pagehide");
    out.pagehideFlush.quietWhenNothingArmed = d.rec.saves.length === 0 && d.rec.flushed === 0;
    out.pagehideFlush.leaveCheck.quiet = d.rec.leaveCheck ? d.rec.leaveCheck() : null;

    // A save that THROWS on the way out still sends what is pending. shared.js's own handler stands down when the page's will send, so if the
    // page's save threw before it asked for the flush, nothing would be sent at all (the edit would be left on this computer).
    const flag = { fail: false };
    const t = build({ readForm: () => { if (flag.fail) throw new Error("the form could not be read"); return Object.assign({}, FORM_VALUES); } });
    await t.api.boot();
    t.dom.nodes["intake-form"].listeners
      .filter((l) => l.type === "input")
      .forEach((l) => l.handler({ target: { name: "project_name" } }));
    flag.fail = true;
    let threw = false;
    try { t.win.fire("pagehide"); } catch (e) { threw = true; }
    out.pagehideFlush.whenTheSaveThrows = { threw: threw, flushed: t.rec.flushed, asKeepalive: (t.rec.flushOpts || []).map((o) => !!(o && o.keepalive)) };
  }

  // ── Fault 2 made visible: a refused cross-tab write now says so ──────────────────
  //
  // shared.js silently refuses a write when another tab has re-stamped the shared blob onto a
  // different draft -- a console.warn only, nothing an estimator can see. TW.saveBlocked() names
  // the reason; paintSaveBlocked() is what now puts it on screen, in a note separate from
  // #sandbox-note (the test-copy identity banner, which must never be clobbered by this).
  {
    const b = build({ saveBlockedReason: "foreign-blob" });
    await b.api.boot();
    clickSwitch(b, "taxable");
    b.clock.fire();
    const blocked = b.dom.nodes["save-note"];

    const c = build();
    await c.api.boot();
    clickSwitch(c, "taxable");
    c.clock.fire();
    const clear = c.dom.nodes["save-note"];

    out.saveBlockedNote = {
      shownWhenBlocked: blocked.hidden === false,
      textMentionsAnotherTab: /another tab/i.test(blocked.textContent),
      hiddenWhenNotBlocked: clear.hidden === true,
    };
  }

  // ── nothing renders before the sandbox settles ──────────────────────────────
  {
    const b = build();
    await b.api.boot();
    const paints = b.log.filter((e) => /^(html|show|text|class|listen):/.test(e));
    out.bootOrder = {
      log: b.log,
      sandboxFirst: b.log.indexOf("sandbox:out") < b.log.indexOf(paints[0]),
      anyPaintBeforeSandbox: b.log.slice(0, b.log.indexOf("sandbox:in"))
        .some((e) => /^(html|show|text|class|listen):/.test(e)),
      repointedAfterSandbox: b.log.indexOf("repoint") > b.log.indexOf("sandbox:out"),
      loadingHidden: b.dom.nodes["loading"].hidden,
      mainShown: b.dom.nodes["main"].hidden === false,
    };

    // The sandbox could not settle safely: the page stays where it is. Rendering the form anyway
    // would offer an estimator a box to type a real customer's job into.
    const stopped = build({ sandboxOk: false });
    await stopped.api.boot();
    out.bootOrder.stopped = {
      renders: stopped.log.filter((e) => /^(html|show|text|class|listen):/.test(e)),
      // Never even asked for: an element the page never reached for was never un-hidden.
      mainStillHidden: !stopped.dom.nodes["main"] || stopped.dom.nodes["main"].hidden !== false,
      noListeners: stopped.doc.listeners.length === 0,
      formNeverRead: stopped.rec.written.length === 0,
      nothingSaved: stopped.rec.saves.length,
    };
  }

  // ── the sandbox switched drafts: the COPY is what gets rendered ─────────────
  {
    const b = build({ copyBlob: { __draft_id: "proj-1-beta",
      project_name: "Nearman Creek (beta test)", city: "Bonner Springs", state: "KS",
      beta_sandbox_of: "proj-1",
      // The cell-borne answers, in the only place the copy states them. Both are the OPPOSITE of
      // the documented default, so "the page read the copy" and "the page read nothing" cannot
      // produce the same screen.
      //
      // THE ANSWER LANDS ON THE MODEL, which is why the probe below reads it there. Joint filler
      // came off this form on 2026-09-16 and comes back onto M.conditions, where it is invisible
      // to the rendered block. adoptModel reassigns the model along with everything else, and a
      // page that switched drafts mid-boot and never re-read it would carry the source project's
      // joint filler answer into the copy's workbook with nothing on screen to show for it.
      cell_values: { "Polish!E29": "No" },
      polish_estimate: { takeoff: [{ area: "Copy bay", sf: 500 }],
                         conditions: { local: false, prevailing_wage: false,
                                       taxable: true, remodel_tax: false } } } });
    await b.api.boot();
    out.copyAdopted = {
      // The form is hydrated from the copy, not from the project that was clicked.
      hydratedFrom: b.rec.written.length ? b.rec.written[0].values.project_name : null,
      hydratedIntoTheForm: b.rec.written.length ? b.rec.written[0].isForm : false,
      projLine: b.dom.nodes["proj-line"].textContent,
      rendered: readSwitches(b.dom.nodes["conditions"].innerHTML).map((s) => [s.key, s.on]),
      // The half of the re-read that no longer shows on this screen. Polish!E29 says "No" on the
      // copy and joint filler ships ON, so a model still carrying the source project's answer is
      // the visible failure -- visible here, that is, and nowhere on the page.
      //
      // COPIED, NOT REFERENCED. api.model() hands back the page's LIVE M, and the remodel_tax
      // click below mutates it in place -- so a bare reference here is serialised at the end of
      // the run, after the click, and reports a condition this line never saw. Everything else in
      // this file reads out of rec.saves, which build() already deep-copies; this is the one probe
      // that reaches into the page's own object.
      modelConds: JSON.parse(JSON.stringify(b.api.model().conditions)),
    };
    // And a save lands on the copy's model, with the copy's takeoff intact.
    clickSwitch(b, "remodel_tax");
    b.clock.fire();
    const save = b.rec.saves[b.rec.saves.length - 1];
    out.copyAdopted.savedTakeoff = JSON.stringify(save.polish_estimate.takeoff);
    out.copyAdopted.savedRemodel = save.polish_estimate.conditions.remodel_tax;
  }

  // ── the bid date defaults to today, and a stated one is left alone ──────────
  {
    const b = build({ formValues: Object.assign({}, FORM_VALUES, { bid_date: "" }) });
    await b.api.boot();
    out.bidDate = { defaulted: b.dom.fields.bid_date.value };

    const kept = build();
    kept.dom.fields.bid_date.value = "2026-12-24";
    await kept.api.boot();
    out.bidDate.keptWhatWasThere = kept.dom.fields.bid_date.value;
  }

  // ── a stray data-cond invents nothing ──────────────────────────────────────
  {
    const b = build();
    await b.api.boot();
    const before = JSON.stringify(b.api.model().conditions);
    b.doc.fire("click", { target: { attrs: { "data-cond": "made_up" },
      getAttribute: (k) => (k === "data-cond" ? "made_up" : null),
      closest: function (sel) { return sel === "[data-cond]" ? this : null; } } });
    out.strayKey = { unchanged: JSON.stringify(b.api.model().conditions) === before,
                     armed: b.clock.armed() };
    // A click on something that is not a switch at all must be a quiet no-op.
    b.doc.fire("click", { target: { closest: () => null } });
    out.strayKey.plainClickIsQuiet = b.clock.armed() === 0;
  }

  // ── the county, and the real remodel-tax rate ───────────────────────────────
  //
  // Kyle's workbook hardcodes the remodel tax at 10%. That is not a real rate anywhere: Kansas
  // charges sales tax on commercial remodel LABOR at the state rate plus the county portion, which
  // is 7.975% in Johnson County. Hanz, 2026-08-18: "For the Remodel tax please use the real state
  // tax or city tax, DONT USE 10%". markupChain() takes `remodel_rate` as an input, and this field
  // is where it comes from — so what is executed here is: the list arrives from the API, a search
  // narrows it, a click writes the four keys the live estimate screen also writes, and the note on
  // screen says what that does to the price.
  out.ksStateRate = P.RATES.KS_STATE;
  out.johnsonKs = JOHNSON_KS;

  {
    const b = build();
    await b.api.boot();
    // The list is not on the page. It arrives from GET /api/reference/counties, and until it does
    // there is nothing to match — a hardcoded copy in the page would search fine right here.
    const beforeLoad = typeCounty(b, "johnson");
    await b.api.loadCounties();

    const rows = typeCounty(b, "johnson");
    const ksIdx = rows.map((r) => r.name).indexOf("Johnson County, KS");
    if (ksIdx < 0) throw new Error("the picker never offered Johnson County, KS for 'johnson'");

    const before = b.rec.saves.length;
    clickId(b, "county-row-" + ksIdx);
    const queued = { armed: b.clock.armed(), savedYet: b.rec.saves.length - before };
    b.clock.fire();
    const save = b.rec.saves[b.rec.saves.length - 1];

    out.county = {
      // Where the rows came from, and what the page sent to get them.
      fetched: b.rec.fetched,
      searchedBeforeTheListArrived: beforeLoad.length,
      // Both Johnsons are real and they charge different rates, so the picker has to offer both.
      offeredForJohnson: rows.map((r) => [r.name, r.rate]),
      clicked: rows[ksIdx].name,
      // THE FOUR KEYS.
      keys: countyOf(save),
      // Through the page's own debounced save, like every other write on this form.
      debounced: queued.armed === 1 && queued.savedYet === 0,
      savedOnce: b.rec.saves.length - before === 1,
      // THE MERGE REGRESSION, from the county's direction this time: the pick shares one save with
      // the calculator's model, and that model must arrive intact.
      takeoffKept: JSON.stringify(save.polish_estimate.takeoff),
      laborKept: JSON.stringify(save.polish_estimate.labor),
      versionKept: save.polish_estimate.version,
      conditionsKept: save.polish_estimate.conditions,
      field: readCountyField(b),
    };

    // The consequence, with the toggle off and then on. Same county, two different sentences,
    // because with Remodel tax off the county is not moving any money yet.
    clickSwitch(b, "remodel_tax");
    b.clock.fire();
    out.county.noteWithRemodelOn = readCountyField(b).note;
    out.county.remodelRateReachedTheDraft =
      b.rec.saves[b.rec.saves.length - 1].county_remodel_rate;
    // The whole point of the field, priced through the real engine: 7.975% on the bid, not 10%.
    out.county.enginePct = enginePcts(b.rec.saves[b.rec.saves.length - 1]);

    // The cap: "county" matches every row in the table, and the box offers a typed-down list
    // rather than a scrollable copy of the whole thing.
    out.county.cappedRows = typeCounty(b, "county").length;
    out.county.cap = b.api.COUNTY_LIMIT;
    snap(b);
  }

  // ── the Job type choice (Phase 9b) ────────────────────────────────────────────
  // Drawn from js/work-types.js by js/intake-scope.js. The page holds no list of job types, so a type that
  // the vocabulary marks ready is enabled by that flag alone, and one that it does not is disabled.
  {
    // A click on a radio, the way the page's delegated listener meets it. `detail` is 0 for a click the
    // keyboard made (a radio group's arrow keys and Space fire one) and 1 for the mouse.
    const jobClick = (b, key, detail) => {
      const t = { getAttribute: (k) => (k === "data-jobtype" ? key : null),
                  closest: (sel) => (sel === "[data-jobtype]" ? t : null) };
      b.doc.fire("click", { target: t, detail: detail });
    };
    const radios = (b) => (String(b.dom.nodes["job-type"].innerHTML).match(/<label[\s\S]*?<\/label>/g) || [])
      .map((chunk) => ({
        value: (/value="([^"]*)"/.exec(chunk) || [])[1],
        label: (/<span>([^<]*)<\/span>/.exec(chunk) || [])[1],
        disabled: /\sdisabled[\s>]/.test(chunk),
        checked: /\schecked[\s>]/.test(chunk),
      }));
    const noteOf = (b) => ({ text: b.dom.nodes["job-type-note"].textContent,
                             hidden: b.dom.nodes["job-type-note"].hidden });

    const b = await (async () => { const x = build(); await x.api.boot(); return x; })();
    out.jobTypes = {
      vocabulary: W.JOB_TYPES.map((j) => ({ key: j.key, label: j.label, ready: j.ready })),
      radios: radios(b), note: noteOf(b), current: b.api.jobType(),
      savedOnOpen: b.rec.saves.length, armedOnOpen: b.clock.armed(),
    };
    // EVERY JOB TYPE IS READY NOW (Gyp was the last, Phase 14), so a type that is not ready has to be made: the same
    // page, with a vocabulary that marks Gyp not ready. It is shown and disabled with the plain note, a click or a key
    // on it does nothing, and nothing is saved.
    const d = build({ fakeNotReady: ["gyp"] });
    await d.api.boot();
    const markupBefore = d.dom.nodes["job-type"].innerHTML;
    const attempts = {};
    ["gyp", "seal", "leveling", "nonsense", ""].forEach((key) => {
      jobClick(d, key, 1);                    // the mouse
      jobClick(d, key, 0);                    // the keyboard
      attempts[key || "(empty)"] = { current: d.api.jobType(), armed: d.clock.armed(), saves: d.rec.saves.length };
    });
    out.jobTypes.disabledClicks = {
      attempts: attempts, markupUnchanged: d.dom.nodes["job-type"].innerHTML === markupBefore,
    };
    out.jobTypes.notReady = { radios: radios(d), note: noteOf(d), current: d.api.jobType() };

    // The page as it ships: Gyp is ready, so a click on it picks it and saves it, and a name that is not a job type is
    // still refused.
    const f = build({});
    await f.api.boot();
    out.jobTypes.fakeReady = { radios: radios(f), note: noteOf(f), before: f.api.jobType() };
    jobClick(f, "gyp", 1);
    const armed = f.clock.armed();
    f.clock.fire();
    out.jobTypes.fakeReady.afterPick = { current: f.api.jobType(), armed: armed, radios: radios(f),
      savedWorkType: (f.rec.saves[f.rec.saves.length - 1] || {}).work_type };
    jobClick(f, "seal", 0);
    out.jobTypes.fakeReady.sealStillRefused = f.api.jobType();

    // Saved drafts open unchanged: no job type reads as Polish, one v2 cannot price yet reads as Polish,
    // and opening writes nothing. The county the draft holds is still shown.
    const picked = { county: "Wyandotte County, KS", county_tax_rate: 0.01, county_remodel_rate: 0.075,
                     county_notes: "KCK, Bonner Springs." };
    const none = build({ blob: blob(picked) });                  // no work_type at all
    await none.api.boot();
    const combo = build({ blob: blob(Object.assign({ work_type: "gyp" }, picked)), fakeNotReady: ["gyp"] });
    await combo.api.boot();
    const realGyp = build({ blob: blob(Object.assign({ work_type: "gyp" }, picked)) });
    await realGyp.api.boot();
    const realCombo = build({ blob: blob(Object.assign({ work_type: "combo" }, picked)) });
    await realCombo.api.boot();
    // THE GYPSUM BOX (Phase 14): the live intake's three area boxes, shown for a Gyp job and hidden for the rest, with
    // the two-system block the other way round.
    const gypBox = (x) => ({ gyp: x.dom.nodes["gyp-sf-container"].style.display, systems: x.dom.nodes["systems-container"].style.display });
    const noneOpenSaves = none.rec.saves.length;
    none.api.save();
    out.jobTypes.savedDrafts = {
      absent: { current: none.api.jobType(), checked: radios(none).filter((r) => r.checked).map((r) => r.value),
                saved: none.rec.saves[none.rec.saves.length - 1].work_type,
                county: readCountyField(none).input, savedOnOpen: noneOpenSaves },
      combo: { current: combo.api.jobType(), checked: radios(combo).filter((r) => r.checked).map((r) => r.value),
               county: readCountyField(combo).input, savedOnOpen: combo.rec.saves.length,
               armedOnOpen: combo.clock.armed() },
      gypBoxes: { gypJob: gypBox(realGyp), polishJob: gypBox(none) },
      readyGyp: { current: realGyp.api.jobType(), checked: radios(realGyp).filter((r) => r.checked).map((r) => r.value),
                  savedOnOpen: realGyp.rec.saves.length, armedOnOpen: realGyp.clock.armed() },
      readyCombo: { current: realCombo.api.jobType(), checked: radios(realCombo).filter((r) => r.checked).map((r) => r.value),
                    savedOnOpen: realCombo.rec.saves.length, armedOnOpen: realCombo.clock.armed() },
    };

    // The quantity boxes a polish job does not ask for are drawn (hidden, never removed) and so are swept
    // into the form's values. A save leaves them off the draft unless the draft already holds them.
    const swept = { system_1_sf: "0", cove_1_lf: "0", system_2_sf: "0", cove_2_lf: "0",
                    gyp_soft_sf: "0", gyp_hard_sf: "0", gyp_corridor_sf: "0" };
    const fresh = build({ formValues: Object.assign({}, FORM_VALUES, swept) });
    await fresh.api.boot();
    fresh.api.save();
    const held = build({ blob: blob({ system_1_sf: 750, cove_1_lf: 40 }),
                         formValues: Object.assign({}, FORM_VALUES, swept, { system_1_sf: "750", cove_1_lf: "40" }) });
    await held.api.boot();
    held.api.save();
    const savedKeys = (bb) => Object.keys(bb.rec.saves[bb.rec.saves.length - 1]);
    out.jobTypes.hiddenQuantities = {
      freshKeys: savedKeys(fresh).filter((k) => k in swept),
      heldKeys: savedKeys(held).filter((k) => k in swept).sort(),
      heldValues: { system_1_sf: held.rec.saves[held.rec.saves.length - 1].system_1_sf,
                    cove_1_lf: held.rec.saves[held.rec.saves.length - 1].cove_1_lf },
    };
  }

  // ── the county picker, as a GOLDEN ───────────────────────────────────────────
  // Captured from this page's OWN copy of the picker before that copy was deleted in favour of
  // js/county-picker.js (Phase 9b), and kept as a fixture: every row the box offers for a sample of
  // searches, and for every one of those rows what a click writes (the four draft keys), what the
  // note says with Remodel tax off and on, and what the real engine charges. The shared module must
  // reproduce all of it, so "same county list, same remodel rate" is a comparison and not a promise.
  {
    const b = build({ extraRows: CITY_ROWS });
    await b.api.boot();
    await b.api.loadCounties();
    const queries = ["johnson", "wyandotte", "warrensburg", "overland park", "shawnee", "lenexa",
                     "kansas city", "douglas", "sedgwick", "jackson", "county", "zzzz", "", "olathe", "leawood",
                     "topeka", "prairie", "paola", "manhattan"];
    const golden = [];
    for (const remodelOn of [false, true]) {
      if (remodelOn) { clickSwitch(b, "remodel_tax"); b.clock.fire(); }
      for (const q of queries) {
        const rows = typeCounty(b, q);
        const picks = [];
        for (let i = 0; i < rows.length; i++) {
          typeCounty(b, q);
          clickId(b, "county-row-" + i);
          b.clock.fire();
          const save = b.rec.saves[b.rec.saves.length - 1];
          picks.push({ row: rows[i].name, keys: countyOf(save), note: readCountyField(b).note,
                       input: readCountyField(b).input, enginePct: enginePcts(save) });
        }
        golden.push({ remodelOn, query: q, offered: rows.map((r) => [r.name, r.rate]), picks });
      }
    }
    out.countyGolden = golden;
  }

  // ── a Missouri county ───────────────────────────────────────────────────────
  // MO rows carry no `remodel_rate` and that is CORRECT, not missing data: Missouri remodel labor
  // is generally exempt. The note has to say so, and the key has to stay null rather than being
  // filled in with a Kansas number.
  {
    const b = build();
    await b.api.boot();
    await b.api.loadCounties();
    // Searched by TOWN, which is what is on the drawing set. Warrensburg is in Johnson County, MO.
    const rows = typeCounty(b, "warrensburg");
    if (!rows.length) throw new Error("searching the notes for a town found nothing");
    clickId(b, "county-row-0");
    b.clock.fire();
    out.countyMo = {
      offered: rows.map((r) => [r.name, r.rate]),
      keys: countyOf(b.rec.saves[b.rec.saves.length - 1]),
      noteWithRemodelOff: readCountyField(b).note,
    };
    clickSwitch(b, "remodel_tax");
    b.clock.fire();
    out.countyMo.noteWithRemodelOn = readCountyField(b).note;
    // What the ENGINE charges on this bid, priced through the real module the calculator prices
    // with, off the keys this page just wrote. A Missouri job must not be charged a Kansas rate.
    out.countyMo.enginePct = enginePcts(b.rec.saves[b.rec.saves.length - 1]);
    snap(b);
  }

  // ── Remodel tax on, no county ───────────────────────────────────────────────
  // The engine falls back to the Kansas state rate. The page has to say which rate that is, and
  // must never offer the workbook's 10% as an alternative.
  {
    const b = build();
    await b.api.boot();
    out.countyFallback = { noteWithRemodelOff: readCountyField(b).note };
    clickSwitch(b, "remodel_tax");
    b.clock.fire();
    const save = b.rec.saves[b.rec.saves.length - 1];
    out.countyFallback.note = readCountyField(b).note;
    out.countyFallback.field = readCountyField(b);
    // Nothing invented on the draft: no county was picked, so no rate was written.
    out.countyFallback.keys = countyOf(save);
    // And the rate the engine stands up for that draft — the number the note on screen promises.
    out.countyFallback.enginePct = enginePcts(save);
    snap(b);
  }

  // ── hydration: the county was picked on the LIVE estimate screen ────────────
  // The four keys are that screen's own. A project that chose its county there has to show it here,
  // or the estimator picks it a second time — and an unrelated toggle on this page must not wipe it.
  {
    const picked = { county: "Wyandotte County, KS", county_tax_rate: 0.01,
                     county_remodel_rate: 0.075, county_notes: "KCK, Bonner Springs." };
    const b = build({ blob: blob(Object.assign({}, picked, { polish_estimate: {
      version: 2, takeoff: JSON.parse(JSON.stringify(TAKEOFF)),
      labor: JSON.parse(JSON.stringify(LABOR)),
      conditions: { local: true, prevailing_wage: false,
                    taxable: true, remodel_tax: true } } })) });
    await b.api.boot();
    out.countyHydrated = { field: readCountyField(b) };
    // An unrelated toggle, whose save rewrites the whole blob. Not hard_bid, which is gone.
    clickSwitch(b, "prevailing_wage");
    b.clock.fire();
    out.countyHydrated.keysAfterAnUnrelatedToggle = countyOf(b.rec.saves[b.rec.saves.length - 1]);

    // Hydration reads the DRAFT, not the API: with reference data down the field still shows the
    // county this project chose. Anything else would look like the county had been lost.
    const down = build({ countyFetchFails: true, blob: blob(picked) });
    await down.api.boot();
    await down.api.loadCounties();
    out.countyHydrated.withReferenceDataDown = readCountyField(down).input;
    out.countyHydrated.searchWithReferenceDataDown = typeCounty(down, "johnson").length;
    snap(b);
  }

  // ── the keyboard, and Clear ─────────────────────────────────────────────────
  {
    const b = build();
    await b.api.boot();
    await b.api.loadCounties();
    typeCounty(b, "johnson");
    const openedOnTyping = b.dom.nodes["county-results"].hidden === false;
    let prevented = 0;
    const steps = [];
    const press = (key) => {
      fireOn(b, "county-input", "keydown", { key, preventDefault: () => { prevented++; } });
      steps.push(highlightedRow(b));
    };
    press("ArrowDown"); press("ArrowDown"); press("ArrowUp"); press("ArrowDown");
    const before = b.rec.saves.length;
    press("Enter");
    b.clock.fire();
    out.countyKeyboard = {
      openedOnTyping,
      highlightSteps: steps,
      preventedDefaults: prevented,
      picked: countyOf(b.rec.saves[b.rec.saves.length - 1]).county,
      savedOnce: b.rec.saves.length - before === 1,
      closedAfterPick: b.dom.nodes["county-results"].hidden,
      // Enter inside the form must NEVER reach the submit handler while the list is open: that
      // handler navigates to the estimate, and the estimator was choosing a row.
      navigated: b.rec.navigated,
    };

    // Escape closes without choosing anything.
    typeCounty(b, "wyandotte");
    const savesBeforeEscape = b.rec.saves.length;
    fireOn(b, "county-input", "keydown", { key: "Escape", preventDefault: () => {} });
    b.clock.fire();
    out.countyKeyboard.escapeClosed = b.dom.nodes["county-results"].hidden;
    out.countyKeyboard.escapeSaved = b.rec.saves.length - savesBeforeEscape;
    // The abandoned search is put back to the county that is actually saved, rather than left
    // showing "wyandotte" on a draft that says Johnson.
    out.countyKeyboard.escapeRestoredTheField = readCountyField(b).input;

    // Clear puts the four keys back to empty — the same shape a project that never picked one has.
    typeCounty(b, "johnson");
    clickId(b, "county-clear");
    b.clock.fire();
    out.countyClear = {
      keys: countyOf(b.rec.saves[b.rec.saves.length - 1]),
      field: readCountyField(b),
    };
    snap(b);
  }

  // ── the list closes when you click away, and not when you click into it ─────
  {
    const b = build();
    await b.api.boot();
    await b.api.loadCounties();
    typeCounty(b, "johnson");
    // The page's own markup puts data-county-keep on the input; test_..._page.py pins that, so this
    // stand-in is not making the attribute up.
    b.dom.nodes["county-input"].attrs["data-county-keep"] = "";
    b.doc.fire("click", { target: b.dom.nodes["county-input"] });
    out.countyOutside = { openAfterClickingTheBox: b.dom.nodes["county-results"].hidden === false };
    b.doc.fire("click", { target: { closest: () => null } });
    out.countyOutside.closedAfterClickingAway = b.dom.nodes["county-results"].hidden;
    // Nothing was ever chosen, so the abandoned search text does not stay in the box pretending to
    // be a county.
    out.countyOutside.inputAfterClickingAway = readCountyField(b).input;
    out.countyOutside.savedNothing = b.clock.armed();
    snap(b);
  }

  // Every string the page painted, in every scenario above. The workbook's flat 10% must not be in
  // any of it — not as a rate, not as an "or", not as a leftover from the sheet's own wording.
  out.rendered = RENDERED;

  // ── EXECUTED: the real sandbox module, on this page's real pill links ───────
  //
  // Not the stub used above — frontend/js/polish-sandbox.js itself, run over the anchors parsed out
  // of polish-intake.html, after shared.js's OWN rule (read out of shared.js, so it cannot drift)
  // has had its turn. That is the whole situation in one: shared.js stamps the three wizard pages
  // with the id the page opened on, skips both beta pages entirely, and the sandbox then has to
  // move all of them onto the draft it settled on.
  {
    const sbSrc = read(path.join(ROOT, "js", "polish-sandbox.js"));
    const sharedSrc = read(path.join(ROOT, "shared.js"));
    const wizardSrc = (/const _WIZARD_PATH = \/(.*)\/;/.exec(sharedSrc) || [])[1];
    if (!wizardSrc) throw new Error("_WIZARD_PATH is gone from shared.js — rewrite this block");
    const wizard = new RegExp(wizardSrc);

    // THE STEP ROW, out of the page. `<div class="progress">` … `</header>` since 2026-09-10, when
    // this page dropped its private `<nav class="steps">` for the live intake's shared shell —
    // auth.js finds the pills by that exact class and folds them into its one-line header.
    //
    // GUARDED, and that is the point of the guard rather than politeness: the old slice was
    // `indexOf(open) … indexOf(close)`, and when a markup change made both miss it returned -1 and
    // -1, `slice(-1, -1)` gave "", and `raw` came back as an empty array. The harness did not
    // crash. Every assertion downstream that compares two derived lists would then have compared
    // [] to [] and PASSED — a test that proves nothing while reporting green is worse than a red
    // one. So a slice that cannot find its ends, or that finds no pills, is a harness fault and
    // says so, in the same voice as fn() and grab() above.
    const navFrom = pageHtml.indexOf('<div class="progress">');
    const navTo = pageHtml.indexOf("</header>", navFrom);
    if (navFrom < 0 || navTo < 0) {
      throw new Error('the step row is no longer `<div class="progress">` inside <header> in ' +
        "polish-intake.html — retarget this slice, don't let it return an empty list");
    }
    const nav = pageHtml.slice(navFrom, navTo);
    const raw = (nav.match(/href="([^"]+)"/g) || []).map((h) => h.slice(6, -1));
    if (raw.length !== 4) {
      throw new Error("parsed " + raw.length + " step links out of polish-intake.html, expected 4 " +
        "— rewrite this block rather than testing an empty list");
    }

    function run(draftId, hrefs) {
      const anchors = hrefs.map((h) => {
        const a = { href: h, getAttribute: (k) => (k === "href" ? a.href : null),
                    setAttribute: (k, v) => { if (k === "href") a.href = v; } };
        return a;
      });
      const win = { location: { href: "https://x/polish-intake.html" }, history: {}, TWWorkTypes: W };
      const doc = { querySelectorAll: (sel) => (sel === "a[href]" ? anchors : []),
                    getElementById: () => null };
      const make = new Function("window", "document", "TW", "location", "localStorage", "fetch",
        sbSrc + "\nreturn window.TWPolishSandbox;");
      const SBreal = make(win, doc, { getDraftId: () => draftId }, { origin: "https://x" },
                          { setItem() {}, getItem() { return null; } }, () => {});
      SBreal.repointWizardLinks();
      return anchors.map((a) => a.href);
    }

    // What shared.js would have left behind on this page, by its own rule.
    const stamped = raw.map((h) => (wizard.test(h.split("?")[0]) ? h + "?d=proj-1" : h));
    out.pills = {
      raw,
      stampedBySharedJs: stamped,
      afterSandbox: run("proj-1-beta", stamped),
      // No draft at all: nothing to stamp, and nothing invented.
      withNoDraft: run(null, stamped),
    };
  }

  // -- labor is not this page's to state -------------------------------------
  //
  // This page has no labor UI at all, and its save() says out loud that only `conditions` is its
  // own. It stated labor anyway until 2026-09-17, by accident: migrateModel fills a missing
  // `labor` in from freshModel() before it hands the model back, so the first save on a brand-new
  // project persisted four crew rows nobody had been shown.
  //
  // Harmless on its own, and not harmless at all in the seam: js/polish-estimate.js adds the
  // library's default labor lines to a bid whose labor has never been stated (B.laborUnstated),
  // and a model minted here had already stated it -- so "+ Add a labor line" on the library page
  // could never reach a project that started where every project starts.
  {
    // A brand-new beta project, saved by flipping a toggle, exactly as the seam probe above does.
    const fresh = build({ blob: { __draft_id: "brand-new-labor", project_name: "Fresh beta job" } });
    await fresh.api.boot();
    clickSwitch(fresh, "prevailing_wage");
    fresh.clock.fire();
    const minted = fresh.rec.saves[fresh.rec.saves.length - 1].polish_estimate;

    // Saved again, because this page saves on every keystroke and the guard reads what is ALREADY
    // SAVED. A second save that re-stated labor would close the door just as firmly as the first.
    clickSwitch(fresh, "remodel_tax");
    fresh.clock.fire();
    const mintedAgain = fresh.rec.saves[fresh.rec.saves.length - 1].polish_estimate;

    // An estimator's own rows, arriving here from the calculator. Flipping a toggle on this page
    // must not touch them -- this is the guard's other direction, and the expensive one.
    const worked = build({ blob: { __draft_id: "worked-on", project_name: "Worked on",
      polish_estimate: { version: 2, takeoff: JSON.parse(JSON.stringify(TAKEOFF)),
        labor: [{ id: "polishing", label: "Polishing", guys: 4, days: 6, rate: 33 },
                { id: "lab-densify", label: "Densify", guys: 2, days: 1, rate: 55,
                  unit: "days", guys_auto: false }],
        conditions: { local: true } } } });
    await worked.api.boot();
    clickSwitch(worked, "taxable");
    worked.clock.fire();
    const kept = worked.rec.saves[worked.rec.saves.length - 1].polish_estimate;

    out.laborNotStated = {
      // The key is absent, not empty: absent is what B.laborUnstated reads as "never stated".
      mintedHasLaborKey: Object.prototype.hasOwnProperty.call(minted, "labor"),
      mintedStillHasConditions: !!minted.conditions,
      mintedVersion: minted.version,
      mintedHasTakeoff: minted.takeoff instanceof Array,
      secondSaveHasLaborKey: Object.prototype.hasOwnProperty.call(mintedAgain, "labor"),
      // THE SEAM, asked of the real core the calculator gates on.
      calculatorWouldSeed: P.laborUnstated(JSON.parse(JSON.stringify(minted))),
      calculatorWouldSeedAfterTwoSaves: P.laborUnstated(JSON.parse(JSON.stringify(mintedAgain))),
      // NOTHING IS LOST ON SCREEN: the calculator fills the display copy in from freshModel(),
      // which is what it did with the rows this page used to persist.
      readBackLabor: P.migrateModel(JSON.parse(JSON.stringify(minted))).labor
        .map((r) => [r.id, r.guys, r.rate]),
      // …and a bid that HAS been worked on is left strictly alone.
      keptHasLaborKey: Object.prototype.hasOwnProperty.call(kept, "labor"),
      keptLabor: kept.labor,
      keptCalculatorWouldSeed: P.laborUnstated(JSON.parse(JSON.stringify(kept))),
      keptTaxable: kept.conditions.taxable,
    };
  }


  // -- the Takeoff conditions' company answers are minted HERE ----------------
  //
  // The three conditions moved OFF this form on 2026-09-16 and it draws none of them. It still
  // has to seed them, and the reason is the seam: THIS PAGE MINTS THE MODEL. A brand-new project
  // has no polish_estimate; the first save here writes a well-formed v2 through migrateModel,
  // which fills all nine conditions in from freshModel -- so by the time polish-estimate.html
  // opens, the three are STATED and its own gate correctly refuses to touch them. Seed only there
  // and the Defaults tab reaches nothing but a project that skipped intake.
  {
    // Every stored answer disagrees with what the tool ships, or this proves nothing about the
    // seed. All three ship OFF from 2026-09-19, so all three rows say on.
    const COND = [{ key: "joint_filler", on: true },
                  { key: "dye", on: true },
                  { key: "remove_existing_jf", on: true }];

    const fresh = build({ blob: { __draft_id: "brand-new-cond", project_name: "Fresh beta job" },
                          conditionDefaults: COND });
    await fresh.api.boot();
    clickSwitch(fresh, "prevailing_wage");
    fresh.clock.fire();
    const mintedCond = fresh.rec.saves[fresh.rec.saves.length - 1].polish_estimate.conditions;
    const mintedCells = fresh.rec.saves[fresh.rec.saves.length - 1].cell_values;

    // A PROJECT SOMEBODY HAS ALREADY WORKED ON, with all three answered the opposite way.
    const worked = build({ blob: { __draft_id: "worked-cond", project_name: "Worked job",
      polish_estimate: { version: 2,
        takeoff: [{ assembly_id: "", assembly_name: "", measurement: 9000, unit: "SF" }],
        // All three the opposite of COND above, so the library has an answer for every one that
        // COULD have landed on this project and the gate is the only thing stopping it.
        conditions: { local: true, prevailing_wage: false, taxable: true,
                      remodel_tax: false, bond: false,
                      joint_filler: false, dye: false, remove_existing_jf: false },
        contingency: 0, fees: 0, totals: {} } },
      conditionDefaults: COND });
    await worked.api.boot();
    clickSwitch(worked, "taxable");
    worked.clock.fire();
    const keptCond = worked.rec.saves[worked.rec.saves.length - 1].polish_estimate.conditions;

    // THE CELL WINS. An answer already in a cell -- from the AI autofill or an earlier visit --
    // must not be replaced by a company default on a project with no polish_estimate yet.
    //
    // ALL THREE CELLS, not one -- exactly what a real step-1 save on the live intake screen
    // leaves behind, and each one the OPPOSITE of what COND above says. A fixture that answered
    // only one of the three could pass against a page that seeds the other two from the company
    // default regardless of what their cells said.
    //
    // AND A NARROWED LIST FOR THIS ONE CASE. With all three shipping OFF, a row saying "on"
    // against a cell saying "No" leaves false -- which is also what a page that read NEITHER
    // would show, so that pairing alone cannot prove the cell was read. Two of the three are
    // that pairing (they prove the cell BEATS the default); remove_existing_jf is left OUT of
    // the list with its cell saying Yes, so `true` there can only have come from the cell.
    const COND_FOR_CELLS = [{ key: "joint_filler", on: true }, { key: "dye", on: true }];
    const celled = build({ blob: { __draft_id: "celled-cond", project_name: "Autofilled job",
                                   cell_values: { "Polish!E29": "No", "Polish!E25": "No",
                                                  "Polish!F29": "Yes" } },
                           conditionDefaults: COND_FOR_CELLS });
    await celled.api.boot();
    clickSwitch(celled, "prevailing_wage");
    celled.clock.fire();
    const celledCond = celled.rec.saves[celled.rec.saves.length - 1].polish_estimate.conditions;

    // PRODUCTION TODAY: the table is not there.
    const down = build({ blob: { __draft_id: "down-cond", project_name: "No table" },
                         conditionFetchFails: true });
    await down.api.boot();
    clickSwitch(down, "prevailing_wage");
    down.clock.fire();
    const downCond = down.rec.saves[down.rec.saves.length - 1].polish_estimate.conditions;

    out.conditionDefaults = {
      minted: mintedCond,
      // The literals reach Kyle's workbook on the same save, through the one writer both screens
      // use -- a seeded answer the cells did not carry would be reverted on the next load.
      mintedCells: { "Polish!E29": mintedCells["Polish!E29"],
                     "Polish!E25": mintedCells["Polish!E25"],
                     "Polish!F29": mintedCells["Polish!F29"] },
      fetched: fresh.rec.fetched.some((f) => /condition-defaults/.test(f.url)),
      // A worked project is left strictly alone, and never even asks.
      kept: keptCond,
      keptFetched: worked.rec.fetched.some((f) => /condition-defaults/.test(f.url)),
      celled: { dye: celledCond.dye, jointFiller: celledCond.joint_filler,
                removeExistingJf: celledCond.remove_existing_jf,
                fetched: celled.rec.fetched.some((f) => /condition-defaults/.test(f.url)) },
      down: { conditions: downCond, shipped: P.freshModel().conditions },
    };

    // THE CARD MAP RIDES THE FIRST SAVE (Hanz, 2026-10-01: what is on the Defaults tab appears on
    // the estimate grayed; what is not, does not). This page mints the model, so the estimate
    // never sees it unstated -- the snapshot has to be taken HERE, and saved, or it never lands.
    const LISTED = [{ key: "dye", on: false, listed: false }];
    const listed = build({ blob: { __draft_id: "listed-cond", project_name: "Listed job" },
                           conditionDefaults: LISTED });
    await listed.api.boot();
    clickSwitch(listed, "prevailing_wage");
    listed.clock.fire();
    const listedSave = listed.rec.saves[listed.rec.saves.length - 1].polish_estimate;
    // …and a worked project never takes one, whatever the Defaults tab says now.
    const workedL = build({ blob: { __draft_id: "worked-listed", project_name: "Worked job",
      polish_estimate: { version: 2,
        takeoff: [{ assembly_id: "", assembly_name: "", measurement: 9000, unit: "SF" }],
        conditions: { local: true, prevailing_wage: false, taxable: true, remodel_tax: false,
                      bond: false, joint_filler: false, dye: false, remove_existing_jf: false },
        contingency: 0, fees: 0, totals: {} } },
      conditionDefaults: LISTED });
    await workedL.api.boot();
    clickSwitch(workedL, "taxable");
    workedL.clock.fire();
    const workedSave = workedL.rec.saves[workedL.rec.saves.length - 1].polish_estimate;
    out.conditionsShown = {
      minted: listedSave.conditions_shown || null,
      survivesReadBack: (P.migrateModel(JSON.parse(JSON.stringify(listedSave))).conditions_shown
                         || null),
      worked: Object.prototype.hasOwnProperty.call(workedSave, "conditions_shown")
        ? workedSave.conditions_shown : "absent",
    };
  }

  // ── Scope (quick): the two SF boxes mirror the takeoff's first and second measured areas ─────────
  //
  // Hanz, 2026-10-05: "Add SF, seed the takeoff". Hanz, 2026-10-12: the boxes stay editable once the
  // takeoff is measured, so they are NEVER read-only. System 1 mirrors the first measured SF row
  // of the takeoff and System 2 the second; typing changes that row (System 2 adds one when there is
  // none); a third area and beyond is left alone with a note and a link; polish_sf always ends as
  // the takeoff total, and a box nobody typed in never writes.
  {
    // The REAL readForm, lifted out of shared.js: it takes every NAMED input, so what a stale or
    // untyped box could leak turns on what this function hands to save(), not on a stub.
    const shared = read(path.join(ROOT, "shared.js"));
    const rf = /function readForm\(formEl\) \{[\s\S]*?\n  \}/.exec(shared);
    if (!rf) throw new Error("readForm() is gone from shared.js — rewrite this, don't stub it");
    const realReadForm = new Function(rf[0] + " return readForm;")();
    const fakeForm = { elements: [
      { name: "polish_sf", type: "number", value: "999" },
      { name: "polish_2_sf", type: "number", value: "5" },
      { name: "", type: "number", value: "77" },
      { name: "project_name", type: "text", value: "Nearman Creek" },
    ] };
    const viaReal = realReadForm(fakeForm);

    const sfOf = (st) => ({ sf1: st.polish_sf, sf2: st.polish_2_sf });
    const lastSave = (bb) => bb.rec.saves[bb.rec.saves.length - 1];
    const clone = (x) => JSON.parse(JSON.stringify(x));
    const sfRows = (model) => model.takeoff.filter((r) => r.unit === "SF").map((r) => r.measurement);
    const savedModel = (bb) => bb.store.blob.polish_estimate;
    const modelWith = (takeoff) => ({ version: 2, takeoff: clone(takeoff), labor: clone(LABOR),
      conditions: { local: true, prevailing_wage: false, taxable: true, remodel_tax: false } });
    const SF_ROW = { assembly_id: "asm-sp", assembly_name: "Salt & Pepper polish", measurement: 12500, unit: "SF" };
    const SF_2 = { assembly_id: "asm-sp", assembly_name: "Dock", measurement: 11000, unit: "SF" };
    const SF_3 = { assembly_id: "asm-sp", assembly_name: "Mezzanine", measurement: 4000, unit: "SF" };
    const LF_ROW = { assembly_id: "asm-edge", assembly_name: "Edge grind", measurement: 900, unit: "LF" };
    const withSf = (sf, rows) => blob({ polish_sf: sf, polish_2_sf: "", polish_estimate: modelWith(rows) });
    const typedBox = (v1, v2) => Object.assign({}, FORM_VALUES, { polish_sf: v1, polish_2_sf: v2 });
    // What an estimator does: the box takes the text, the page's own `input` listener sees it.
    const typeInto = (bb, name, value) => {
      bb.dom.fields[name].value = value;
      bb.dom.fields[name].fromUser = true;
      bb.dom.nodes["intake-form"].listeners.filter((l) => l.type === "input")
        .forEach((l) => l.handler({ target: bb.dom.fields[name] }));
    };
    // ...and leaving the box: a `change` event.
    const blur = (bb, name) => bb.dom.nodes["intake-form"].listeners.filter((l) => l.type === "change")
      .forEach((l) => l.handler({ target: bb.dom.fields[name] }));
    const priceOf = (model) => P.priceSection(P.migrateModel(model), P.ROOT_TAB,
      { material: (e) => 0.5 * P.takeoffSf(e.section.takeoff) }).total;
    const boxes = (bb) => ({ v1: bb.dom.fields.polish_sf.value, v2: bb.dom.fields.polish_2_sf.value,
      ro1: bb.dom.fields.polish_sf.readOnly === true, ro2: bb.dom.fields.polish_2_sf.readOnly === true });
    const note = (bb) => ({ hidden: bb.dom.nodes["sf-areas-note"].hidden !== false,
      text: bb.dom.nodes["sf-areas-note"].textContent || "",
      linkRowHidden: bb.dom.nodes["sf-takeoff-row"].hidden !== false,
      href: bb.dom.nodes["sf-takeoff-link"].href || "" });
    const settle = (bb) => { bb.clock.fire(); };

    // ── 0 measured areas: the boxes seed, exactly as before ──
    const fresh = build({ blob: blob({ polish_estimate: null, polish_sf: 4000, polish_2_sf: 1500 }),
      formValues: typedBox(4000, 1500) });
    await fresh.api.boot();
    const freshPaint = Object.assign(boxes(fresh), { noteHidden: note(fresh).hidden });
    const hydratedWith = fresh.rec.written.map((w) => sfOf(w.values))[0];
    fresh.api.save();
    const freshSaved = sfOf(lastSave(fresh));
    const reload = build({ blob: fresh.store.blob, formValues: FORM_VALUES });
    await reload.api.boot();
    const reloadWritten = reload.rec.written.map((w) => sfOf(w.values))[0];
    const seedB = build({ blob: blob({ polish_estimate: null, polish_sf: 4000, polish_2_sf: 1500 }),
      formValues: typedBox(52000, 1500) });
    await seedB.api.boot();
    typeInto(seedB, "polish_sf", 52000);
    settle(seedB);
    const seeded = sfOf(lastSave(seedB));
    // a takeoff of linear-foot rows alone has no SF to mirror: still seeding
    const lfOnly = build({ blob: blob({ polish_estimate: modelWith([LF_ROW]), polish_sf: 0 }) });
    await lfOnly.api.boot();

    // ── 1 measured area (plus an LF row, which has no SF) ──
    const oneBlob = withSf(12500, [SF_ROW, LF_ROW]);
    const oneB = build({ blob: oneBlob, formValues: typedBox(50000, "") });
    await oneB.api.boot();
    const oneBoot = Object.assign(boxes(oneB), { note: note(oneB), writesAtBoot: oneB.rec.saves.length });
    const totalBefore = priceOf(oneBlob.polish_estimate);
    typeInto(oneB, "polish_sf", 50000);
    const armed = oneB.clock.armed();
    settle(oneB);
    const oneModel = savedModel(oneB);
    const oneAfter = { sf: sfRows(oneModel), lf: oneModel.takeoff.filter((r) => r.unit === "LF").map((r) => r.measurement),
      rows: oneModel.takeoff.length, polishSf: oneB.store.blob.polish_sf, polishSf2: oneB.store.blob.polish_2_sf,
      totalBefore, totalAfter: priceOf(oneModel), pageInput: oneBlob.polish_estimate.takeoff[0].measurement };
    oneB.api.save();
    const oneSecond = { sf: sfRows(savedModel(oneB)), polishSf: oneB.store.blob.polish_sf };

    // System 2 on a one-area takeoff ADDS the second area (the seed's own row shape)
    const addB = build({ blob: withSf(12500, [SF_ROW, LF_ROW]), formValues: typedBox(12500, 8000) });
    await addB.api.boot();
    typeInto(addB, "polish_2_sf", 8000);
    settle(addB);
    const addModel = savedModel(addB);
    const addReload = build({ blob: addB.store.blob, formValues: FORM_VALUES });
    await addReload.api.boot();
    const added = { rows: addModel.takeoff.map((r) => [r.unit, r.measurement]),
      newRow: addModel.takeoff[addModel.takeoff.length - 1], polishSf: addB.store.blob.polish_sf,
      polishSf2: addB.store.blob.polish_2_sf, totalBefore: priceOf(oneBlob.polish_estimate), totalAfter: priceOf(addModel),
      reloadBoxes: boxes(addReload) };

    // clearing System 2 while it mirrors a row deletes nothing and shows the row's figure back
    const clearB = build({ blob: withSf(20500, [SF_ROW, Object.assign({}, SF_2, { measurement: 8000 }), LF_ROW]),
      formValues: typedBox(12500, "") });
    await clearB.api.boot();
    typeInto(clearB, "polish_2_sf", "");
    settle(clearB);
    const clearedSave = lastSave(clearB);
    const beforeBlur = clearB.dom.fields.polish_2_sf.value;
    blur(clearB, "polish_2_sf");
    const cleared = { rows: clearB.rec.saves.length ? sfRows(savedModel(clearB)) : null,
      saveHasSf: clearedSave ? ("polish_sf" in clearedSave || "polish_2_sf" in clearedSave) : null,
      beforeBlur, afterBlur: clearB.dom.fields.polish_2_sf.value };

    // ── 2 measured areas: both mirror, both editable ──
    const twoBlob = withSf(23500, [SF_ROW, Object.assign({}, SF_2, { measurement: 11000 }), LF_ROW]);
    const twoB = build({ blob: twoBlob, formValues: typedBox(12500, 9000) });
    await twoB.api.boot();
    const twoBoot = Object.assign(boxes(twoB), { note: note(twoB) });
    typeInto(twoB, "polish_2_sf", 9000);
    settle(twoB);
    const twoAfter2 = { sf: sfRows(savedModel(twoB)), polishSf: twoB.store.blob.polish_sf };
    typeInto(twoB, "polish_sf", 30000);
    settle(twoB);
    const twoAfter1 = { sf: sfRows(savedModel(twoB)), polishSf: twoB.store.blob.polish_sf,
      polishSf2: twoB.store.blob.polish_2_sf, rowCount: savedModel(twoB).takeoff.length };

    // ── 3 measured areas: both boxes editable, the third left alone, a note and a link ──
    const threeBlob = withSf(27500, [SF_ROW, SF_2, SF_3, LF_ROW]);
    const threeB = build({ blob: threeBlob, formValues: typedBox(70000, "") });
    await threeB.api.boot();
    const threeBoot = Object.assign(boxes(threeB), { note: note(threeB) });
    typeInto(threeB, "polish_sf", 70000);
    settle(threeB);
    const threeAfter = { sf: sfRows(savedModel(threeB)), polishSf: threeB.store.blob.polish_sf,
      rowCount: savedModel(threeB).takeoff.length };
    const fourB = build({ blob: withSf(40500, [SF_ROW, SF_2, SF_3, Object.assign({}, SF_3, { measurement: 13000 })]),
      formValues: FORM_VALUES });
    await fourB.api.boot();
    const fourNote = note(fourB).text;

    // ── same_floor rows (a defaults load): they follow the total they carried ──
    const SAME = { kind: "item", item_id: "i-1", item_name: "Densifier", measurement: 12500, unit: "SF", same_floor: true };
    const sameB = build({ blob: withSf(12500, [SF_ROW, SAME, LF_ROW]), formValues: typedBox(30000, "") });
    await sameB.api.boot();
    typeInto(sameB, "polish_sf", 30000);
    settle(sameB);
    const sameRows = savedModel(sameB).takeoff.map((r) => [r.unit, r.measurement, !!r.same_floor]);
    const samePolishSf = sameB.store.blob.polish_sf;
    const same2B = build({ blob: withSf(12500, [SF_ROW, SAME, LF_ROW]), formValues: typedBox(12500, 5000) });
    await same2B.api.boot();
    typeInto(same2B, "polish_2_sf", 5000);
    settle(same2B);
    const same2Rows = savedModel(same2B).takeoff.map((r) => [r.unit, r.measurement, !!r.same_floor]);
    const same2PolishSf = same2B.store.blob.polish_sf;

    // ── a box nobody typed in, or typed after another tab moved the takeoff ──
    const untouchedB = build({ blob: withSf(12500, [SF_ROW, LF_ROW]), formValues: typedBox(999, 888) });
    await untouchedB.api.boot();
    untouchedB.api.save();
    const untouchedSave = lastSave(untouchedB);
    const untouched = { sf: sfRows(savedModel(untouchedB)), saveHasSf: "polish_sf" in untouchedSave || "polish_2_sf" in untouchedSave,
      polishSf: untouchedB.store.blob.polish_sf };
    // another tab made it three areas after this one painted: an UNTYPED stale box writes nothing
    const staleB = build({ blob: withSf(12500, [SF_ROW, LF_ROW]), formValues: typedBox(999, 888) });
    await staleB.api.boot();
    staleB.store.blob.polish_estimate = modelWith([SF_ROW, SF_2, SF_3]);
    staleB.store.blob.polish_sf = 27500;
    staleB.api.save();
    const stale = { sf: sfRows(savedModel(staleB)), saveHasSf: "polish_sf" in lastSave(staleB), polishSf: staleB.store.blob.polish_sf };
    // ...and a TYPED one goes to the first row of what is saved NOW, and polish_sf is that takeoff's total
    const staleTypedB = build({ blob: withSf(12500, [SF_ROW, LF_ROW]), formValues: typedBox(999, "") });
    await staleTypedB.api.boot();
    staleTypedB.store.blob.polish_estimate = modelWith([SF_ROW, SF_2, SF_3]);
    staleTypedB.store.blob.polish_sf = 27500;
    typeInto(staleTypedB, "polish_sf", 999);
    settle(staleTypedB);
    const staleTyped = { sf: sfRows(savedModel(staleTypedB)), polishSf: staleTypedB.store.blob.polish_sf };
    // A TYPED MARK IS GOOD FOR ONE SAVE. Typed while the takeoff is EMPTY (the seed save), the mark
    // used to stay on. The takeoff is then measured elsewhere, and this page (not re-booted: Back,
    // a second tab) saves for an unrelated edit: the old box figure went over the first row.
    const emptyB = build({ blob: blob({ polish_estimate: null, polish_sf: "", polish_2_sf: "" }),
      formValues: typedBox(4000, "") });
    await emptyB.api.boot();
    typeInto(emptyB, "polish_sf", 4000);
    settle(emptyB);
    const emptySeeded = emptyB.store.blob.polish_sf;
    emptyB.store.blob.polish_estimate = modelWith([SF_ROW]);
    emptyB.store.blob.polish_sf = 12500;
    typeInto(emptyB, "project_name", "Renamed");
    settle(emptyB);
    const staleMark = { seeded: emptySeeded, sf: sfRows(savedModel(emptyB)), polishSf: emptyB.store.blob.polish_sf };
    // ...and a box typed AGAIN after that save is a fresh figure and does reach the row
    typeInto(emptyB, "polish_sf", 7000);
    settle(emptyB);
    staleMark.retyped = { sf: sfRows(savedModel(emptyB)), polishSf: emptyB.store.blob.polish_sf };
    // Only same_floor rows hold the floor (the carrier was deleted): System 2 ADDS an area, and the
    // floor grows by it rather than shrinking to it.
    const SAME_A = { assembly_id: "asm-sp", assembly_name: "Floor", measurement: 8000, unit: "SF", same_floor: true };
    const onlySameB = build({ blob: withSf(8000, [SAME_A, Object.assign({}, SAME_A)]), formValues: typedBox(8000, 3000) });
    await onlySameB.api.boot();
    typeInto(onlySameB, "polish_2_sf", 3000);
    settle(onlySameB);
    const onlySame = { rows: savedModel(onlySameB).takeoff.map((r) => [r.unit, r.measurement, !!r.same_floor]),
      polishSf: onlySameB.store.blob.polish_sf };
    const onlySameReload = build({ blob: onlySameB.store.blob, formValues: FORM_VALUES });
    await onlySameReload.api.boot();
    onlySame.reloadBoxes = boxes(onlySameReload);
    // the REAL readForm hands over 999 / 5 for the two boxes; untyped, neither reaches the draft
    const realB = build({ blob: withSf(12500, [SF_ROW, LF_ROW]),
      readForm: () => Object.assign({}, FORM_VALUES, viaReal) });
    await realB.api.boot();
    realB.api.save();
    const realSave = lastSave(realB);
    realB.api.saveSoon();
    realB.win.fire("pagehide", {});
    const flushSave = lastSave(realB);

    // blank, 0 or negative is not a figure: nothing is written, no row is wiped
    const junk = {};
    for (const v of ["", 0, -5]) {
      const jb = build({ blob: withSf(12500, [SF_ROW, LF_ROW]), formValues: typedBox(v, v) });
      await jb.api.boot();
      typeInto(jb, "polish_sf", v);
      typeInto(jb, "polish_2_sf", v);
      settle(jb);
      junk[String(v === "" ? "blank" : v)] = { sf: sfRows(savedModel(jb)),
        hasKey: "polish_sf" in lastSave(jb) || "polish_2_sf" in lastSave(jb) };
    }

    // the F5 case: the only SF row switched OFF is still a measured floor, and still editable
    const offRow = Object.assign({}, SF_ROW, { enabled: false });
    const offB = build({ blob: withSf(12500, [offRow]), formValues: typedBox(40000, "") });
    await offB.api.boot();
    const offBoot = boxes(offB);
    typeInto(offB, "polish_sf", 40000);
    settle(offB);
    const offAfter = { sf: sfRows(savedModel(offB)), enabled: savedModel(offB).takeoff[0].enabled,
      polishSf: offB.store.blob.polish_sf };

    // SEPARATE AREAS (Hanz, 2026-10-13): a new bid seeded with System 1 5,000 and System 2 3,000 holds two
    // areas, each a carrier plus the rows that follow it. The boxes show 5,000 and 3,000, and typing into
    // one changes that area (its follower too) and nothing of the other, even when both hold one number.
    const area = (n, m, over) => Object.assign({ assembly_id: "asm-sp", assembly_name: "Floor " + n, measurement: m,
      unit: "SF", floor_area: n }, over || {});
    const follow = (n, m) => ({ kind: "item", item_id: "i-1", item_name: "Densifier " + n, coverage: "", measurement: m,
      unit: "SF", same_floor: true, same_floor_of: n });
    const areaRows = (a, b) => [area(1, a), follow(1, a), area(2, b), follow(2, b)];
    const rowsOf = (bb) => savedModel(bb).takeoff.map((r) => [r.measurement, r.floor_area || 0, r.same_floor_of || 0]);
    const sepBoot = build({ blob: withSf(8000, areaRows(5000, 3000)), formValues: typedBox(5000, 3000) });
    await sepBoot.api.boot();
    const separate = { boot: boxes(sepBoot) };
    const sep2 = build({ blob: withSf(8000, areaRows(5000, 3000)), formValues: typedBox(5000, 3500) });
    await sep2.api.boot();
    typeInto(sep2, "polish_2_sf", 3500);
    settle(sep2);
    separate.sys2 = { rows: rowsOf(sep2), polishSf: sep2.store.blob.polish_sf, total: priceOf(savedModel(sep2)) };
    const sep2Reload = build({ blob: sep2.store.blob, formValues: FORM_VALUES });
    await sep2Reload.api.boot();
    separate.sys2.reloadBoxes = boxes(sep2Reload);
    const sep1 = build({ blob: withSf(8000, areaRows(5000, 3000)), formValues: typedBox(4000, 3000) });
    await sep1.api.boot();
    typeInto(sep1, "polish_sf", 4000);
    settle(sep1);
    separate.sys1 = { rows: rowsOf(sep1), polishSf: sep1.store.blob.polish_sf };
    const sepEq = build({ blob: withSf(8000, areaRows(4000, 4000)), formValues: typedBox(5000, 4000) });
    await sepEq.api.boot();
    typeInto(sepEq, "polish_sf", 5000);
    settle(sepEq);
    separate.equal = { rows: rowsOf(sepEq), polishSf: sepEq.store.blob.polish_sf };

    out.sfAreas = { freshPaint, hydratedWith, freshSaved, reloadWritten, seeded, separate,
      lfOnly: boxes(lfOnly),
      one: { boot: oneBoot, armed, after: oneAfter, second: oneSecond }, added, cleared,
      two: { boot: twoBoot, after2: twoAfter2, after1: twoAfter1 },
      three: { boot: threeBoot, after: threeAfter, fourNote },
      same: { rows: sameRows, polishSf: samePolishSf, rows2: same2Rows, polishSf2: same2PolishSf },
      untouched, stale, staleTyped, staleMark, onlySame,
      real: { leaks: { sf1: viaReal.polish_sf, sf2: viaReal.polish_2_sf, unnamedRead: Object.keys(viaReal).indexOf("") >= 0 },
        saveKeys: { hasSf1: "polish_sf" in realSave, hasSf2: "polish_2_sf" in realSave },
        flushKeys: { hasSf1: "polish_sf" in flushSave, hasSf2: "polish_2_sf" in flushSave },
        blobAfter: sfOf(realB.store.blob) },
      junk, off: { boot: offBoot, after: offAfter } };
  }

  // ── F5: saved-bid safety on the intake page ────────────────────────────────────
  {
    const lastSave = (bb) => bb.rec.saves[bb.rec.saves.length - 1];
    // AN OLD INTAKE BLOB: no Drawings fields, no local answer in the model, blank Project name.
    //     The two `required` attributes are the browser's gate on the Continue button only; this
    //     page's autosave and save() never ask for validity, so nothing is withheld from a draft.
    const oldBlob = { __draft_id: "old-intake", address: "1 Water Works Dr", city: "Kansas City",
      state: "KS", zip: "66101", work_type: "polish", polish_sf: 8000,
      polish_estimate: { version: 2,
        takeoff: [{ assembly_id: "a1", assembly_name: "Polish", measurement: 8000, unit: "SF" }],
        labor: JSON.parse(JSON.stringify(LABOR)),
        conditions: { prevailing_wage: false, taxable: true, remodel_tax: false } } };
    const oldB = build({ blob: oldBlob, formValues: { project_name: "", bid_date: "", address:
      "1 Water Works Dr", city: "Kansas City", state: "KS", zip: "66101" } });
    await oldB.api.boot();
    const dateAfterBoot = oldB.dom.fields.bid_date.value;
    let threw = null;
    try { oldB.api.save(); } catch (e) { threw = String(e); }
    const oldSave = lastSave(oldB);
    // submit (Continue) with the blank name: onSubmit saves and navigates, no validity gate in JS.
    // AWAITED since X1: onSubmit waits for the save (TW.flushState) before it navigates, so it is async.
    const subB = build({ blob: oldBlob, formValues: { project_name: "", bid_date: "" } });
    await subB.api.boot();
    await subB.api.onSubmit({ preventDefault() {} });
    out.f5 = {
      oldBlob: { threw: threw, saved: !!oldSave, dateAfterBoot: dateAfterBoot,
        savedName: oldSave && oldSave.project_name,
        localInModel: oldSave && oldSave.polish_estimate.conditions.local,
        takeoffKept: oldSave && oldSave.polish_estimate.takeoff.length,
        navigated: subB.rec.navigated.length, submitSaved: subB.rec.saves.length > 0 },
    };
  }

  // ── the Drawings & specs box: a typed Spec section reaches the saved draft (Will, 2026-10-12) ──
  //
  // Through the REAL readForm (lifted from shared.js) over a form whose named inputs are the REAL
  // polish-intake.html's, so a field renamed or pulled out of #intake-form, or a save that stopped
  // spreading the form, shows up as a spec that never reaches the draft. Then a second page over the
  // saved blob, which is what the proposal step and a reopened intake read.
  {
    const shared = read(path.join(ROOT, "shared.js"));
    const rf = /function readForm\(formEl\) \{[\s\S]*?\n  \}/.exec(shared);
    if (!rf) throw new Error("readForm() is gone from shared.js — rewrite this, don't stub it");
    const realReadForm = new Function(rf[0] + " return readForm;")();
    const from = pageHtml.indexOf('<form id="intake-form">');
    const to = pageHtml.indexOf("</form>", from);
    if (from < 0 || to < 0) throw new Error("#intake-form is gone from polish-intake.html");
    const inputs = pageHtml.slice(from, to).match(/<input\b[^>]*>/g) || [];
    const attr = (tag, k) => {
      const i = tag.indexOf(" " + k + '="');
      if (i < 0) return null;
      const start = i + k.length + 3;
      return tag.slice(start, tag.indexOf('"', start));
    };
    const elements = inputs.map((t) => ({ name: attr(t, "name") || "", type: attr(t, "type") || "text",
      value: attr(t, "value") || "", checked: /\schecked\b/.test(t) }))
      .filter((e) => e.name);
    const el = (name) => elements.filter((e) => e.name === name)[0];
    const specBox = el("spec_section");
    if (!specBox) throw new Error("polish-intake.html has no spec_section input in #intake-form");
    specBox.value = "033543-A";
    elements.filter((e) => e.name === "audience").forEach((e) => { e.checked = e.value === "GC"; });
    el("project_name").value = "Spec QA";
    el("bid_date").value = "2026-10-12";

    let syncs = 0;
    const b = build({ blob: blob({ polish_estimate: null }),
      readForm: () => realReadForm({ elements: elements }),
      winExtra: { TWAudienceBox: { sync: () => { syncs++; } } } });
    await b.api.boot();
    const syncsAfterBoot = syncs;
    b.api.save();
    const saved = JSON.parse(JSON.stringify(b.store.blob));
    // A second page over what was saved: the form is written back from it.
    const again = build({ blob: saved, readForm: () => ({}) });
    await again.api.boot();
    // Blanking the box saves a blank: the draft does not hang on to the old spec.
    specBox.value = "";
    b.api.save();
    out.gcSpec = {
      savedSpec: saved.spec_section, savedAudience: saved.audience,
      reopenedWith: again.rec.written.map((w) => w.values.spec_section)[0],
      reopenedAudience: again.rec.written.map((w) => w.values.audience)[0],
      blankSaved: b.store.blob.spec_section,
      syncsAfterBoot: syncsAfterBoot,
      formNames: elements.map((e) => e.name),
    };

    // ── the Company box (#1030): a typed company reaches the saved draft and comes back on a reopen;
    // a blank one saves blank. Through the same real readForm over the real page's inputs.
    const companyBox = el("contact_company");
    if (companyBox) {
      companyBox.value = "Nearman Builders";
      b.api.save();
      const withCompany = JSON.parse(JSON.stringify(b.store.blob));
      const reopened = build({ blob: withCompany, readForm: () => ({}) });
      await reopened.api.boot();
      companyBox.value = "";
      b.api.save();
      out.company = {
        saved: withCompany.contact_company,
        reopenedWith: reopened.rec.written.map((w) => w.values.contact_company)[0],
        blankSaved: b.store.blob.contact_company,
      };
    } else {
      out.company = { missing: true };
    }
  }

  console.log(JSON.stringify(out));
})().catch((err) => { console.error(err); process.exit(1); });
