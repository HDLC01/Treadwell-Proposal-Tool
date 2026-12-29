"use strict";
/* Runs BD page scripts the way a BD page runs them (#806): in order, in one bare context, with the
 * tool's shell stood in for by what BD reads from it (TWAuth: ready, tokenReady, token, bdMe, and
 * bdFailure, which is the REAL one, lifted out of frontend/auth.js) and a fetch that answers what the
 * scenario says. Then it makes the BDApi calls the scenario lists.
 *
 * Usage: node bd-page-harness.js <frontend-dir> <scenario.json>  ->  one line of JSON
 *
 * scenario: { scripts: ["bd/js/bd-api.js", ...]       paths under frontend/, run in this order
 *             token: "..." | null                      what TWAuth.token() gives
 *             ready: true | false                       whether TWAuth.ready (and tokenReady) settle
 *             bdMe: {status, body} | null               what TWAuth.bdMe() resolves to
 *             now: "2026-11-04T09:30:00-06:00"         the clock the page reads
 *             responses: {"GET /api/bd/me": {status, body} | {status, text, type}}
 *             byQuery: {"GET /api/bd/x": {"category=bd": {status, body}}}   one route answered by
 *                                                       what its query string holds (#810); first match
 *             fetchFails: true                          every fetch rejects (no network)
 *             calls: [{fn: "get" | "post" | "blob" | ..., path, body}]   a call's `blob: {type, text}` is
 *                                                       sent as a Blob body (Record a Call, #884)
 *             ids: ["wk-greeting", ...]                  elements to report
 *             inside: {"[data-x]": "element-id"}         what querySelector on any element answers for a
 *                                                       selector holding that text (#1174)
 *             search: "?id=21", pathname: "/bd/contact.html" }   the page's address (#808; default
 *                                                       "" and "/bd/") 
 *             events: [{id, type, value, attrs, key, wait}]   after the page settles, in order: each
 *                                                       calls element `id`'s `type` listeners. `value`
 *                                                       is set on the element first; `attrs` makes the
 *                                                       event's target a stand-in carrying them, whose
 *                                                       closest("[name]") / closest('[name="v"]') is
 *                                                       itself when it has that attribute (else the
 *                                                       element is the target); then `wait` ms (20).
 * out:      { threw, calls: [{ok} | {error: {message, status, code, fields}}], fetches: [{url, method,
 *             headers, body}], els: {id: {text, html, hidden, attrs}}, globals: {name: typeof},
 *             replaced: [address, ...],                every location.replace (a role sent home, #807)
 *             addresses: [address, ...],               every history.replaceState's address
 *             focused: [id, ...] }                      every element focused, in order
 */
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const ROOT = path.resolve(process.argv[2]);
const SC = JSON.parse(fs.readFileSync(process.argv[3], "utf8"));

// Text a browser would show for this markup: everything outside <...>. A character walk, not a
// regex, so a tag split across a replacement (<scr<b>ipt) cannot survive into the text.
function stripTags(s) {
  let out = "", inTag = false;
  for (const ch of s) {
    if (ch === "<") inTag = true;
    else if (ch === ">" && inTag) inTag = false;
    else if (!inTag) out += ch;
  }
  return out;
}

const byId = {};
const focused = [];
function element(id) {
  const e = {
    id, hidden: false, className: "", attrs: {}, listeners: {},
    _text: "", _html: "",
    get textContent() { return e._text; },
    set textContent(v) { e._text = String(v); e._html = String(v).replace(/[&<>]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;" }[c])); },
    get innerHTML() { return e._html; },
    set innerHTML(v) { e._html = String(v); e._text = stripTags(String(v)); },
    setAttribute(k, v) { e.attrs[k] = String(v); },
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(e.attrs, k) ? e.attrs[k] : null; },
    hasAttribute(k) { return Object.prototype.hasOwnProperty.call(e.attrs, k); },
    removeAttribute(k) { delete e.attrs[k]; },
    addEventListener(t, fn) { (e.listeners[t] = e.listeners[t] || []).push(fn); },
    classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
    querySelector(sel) {
      const k = Object.keys(SC.inside || {}).filter((part) => String(sel).indexOf(part) !== -1)[0];
      return k ? byId[SC.inside[k]] || null : null;
    },
    querySelectorAll() { return []; }, appendChild() {},
    focus() { focused.push(id); }, contains(x) { return !!(x && x.inside); },
    // #809: the Admin and Analytics pages add a glyph or <option>s to an element that is there.
    insertAdjacentHTML(_where, v) { e.innerHTML = e._html + String(v); },
  };
  return e;
}
for (const id of SC.ids || []) byId[id] = element(id);

const fetches = [];
function respond(url, init) {
  const method = (init && init.method) || "GET";
  const sent = (init && init.body) || null;
  fetches.push({ url, method, headers: (init && init.headers) || {},
                 body: sent instanceof Blob ? { blob: { type: sent.type, size: sent.size } } : sent });
  if (SC.fetchFails) return Promise.reject(new TypeError("Failed to fetch"));
  const key = method + " " + String(url).split("?")[0];
  const query = String(url).split("?")[1] || "";
  const byQuery = (SC.byQuery || {})[key] || {};
  const hit = Object.keys(byQuery).filter((k) => query.split("&").indexOf(k) !== -1)[0];
  const r = (hit && byQuery[hit]) || (SC.responses || {})[key] ||
    { status: 404, body: { ok: false, error: "not_found", message: "No such route." } };
  const isJson = !("text" in r);
  const type = r.type || (isJson ? "application/json" : "text/html");
  return Promise.resolve({
    ok: r.status >= 200 && r.status < 300, status: r.status, statusText: r.statusText || "",
    headers: { get: (k) => (String(k).toLowerCase() === "content-type" ? type : null) },
    json: () => Promise.resolve(r.body),
    text: () => Promise.resolve(isJson ? JSON.stringify(r.body) : r.text),
    blob: () => Promise.resolve(new Blob([isJson ? JSON.stringify(r.body) : r.text], { type })),
  });
}

// TWAuth.bdFailure is auth.js's own: the one reader of a failed BD answer. It is self-contained (its
// constants are inside it), so its source is lifted by name and run here as it is.
function liftBdFailure() {
  const src = fs.readFileSync(path.join(ROOT, "auth.js"), "utf8").replace(/\r\n/g, "\n");
  const start = src.indexOf("  function bdFailure(status, body) {");
  if (start === -1) throw new Error("harness: auth.js has no bdFailure");
  const end = src.indexOf("\n  }\n", start);
  return vm.runInNewContext("(" + src.slice(start, end + 4).trim() + ")");
}

const never = new Promise(() => {});
const replaced = [];
const addresses = [];
const ctx = {
  console,
  setTimeout, clearTimeout,
  URLSearchParams, URL, Intl, JSON, Math, Promise,
  location: { pathname: SC.pathname || "/bd/", search: SC.search || "", hostname: "proposals.example.com", origin: "https://proposals.example.com",
              replace: (to) => { replaced.push(String(to)); } },
  history: { replaceState: (_state, _title, to) => { addresses.push(String(to)); } },
  document: {
    title: "", documentElement: element("html"), body: element("body"),
    getElementById: (id) => byId[id] || null,
    querySelector: () => null, querySelectorAll: () => [],
    createElement: () => element(""),
    addEventListener() {},
  },
  fetch: respond,
  Blob,
  TWAuth: {
    ready: SC.ready === false ? never : Promise.resolve({}),
    tokenReady: SC.ready === false ? never : Promise.resolve(SC.token || null),
    token: () => SC.token || null,
    bdMe: () => Promise.resolve(SC.bdMe || { status: 0, body: null }),
    bdFailure: liftBdFailure(),
  },
};
ctx.window = ctx;
if (SC.now) {
  const RealDate = Date;
  const fixed = RealDate.parse(SC.now);
  class FixedDate extends RealDate {
    constructor(...a) { if (a.length) super(...a); else super(fixed); }
    static now() { return fixed; }
  }
  ctx.Date = FixedDate;
}
vm.createContext(ctx);

let threw = null;
for (const rel of SC.scripts || []) {
  try {
    vm.runInContext(fs.readFileSync(path.join(ROOT, rel), "utf8"), ctx, { filename: rel });
  } catch (e) {
    threw = rel + ": " + String(e && e.stack || e);
    break;
  }
}

function settle(ms) { return new Promise((r) => setTimeout(r, ms || 20)); }

// An event's target: the element itself, or a stand-in carrying `attrs` (a button inside it).
function stub(attrs) {
  const t = {
    inside: true,     // a button inside the element: its contains() says so
    attrs, disabled: Object.prototype.hasOwnProperty.call(attrs, "disabled"),
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k) ? String(attrs[k]) : null; },
    closest(sel) {
      const m = /^\[([\w-]+)(?:="([^"]*)")?\]$/.exec(String(sel).trim());
      if (!m || !Object.prototype.hasOwnProperty.call(attrs, m[1])) return null;
      return m[2] === undefined || String(attrs[m[1]]) === m[2] ? t : null;
    },
  };
  return t;
}

(async function main() {
  const calls = [];
  for (const c of SC.calls || []) {
    try {
      const api = ctx.BDApi;
      const body = c.blob ? new Blob([c.blob.text], { type: c.blob.type }) : c.body;
      const p = c.fn === "get" || c.fn === "del" || c.fn === "blob" ? api[c.fn](c.path) : api[c.fn](c.path, body);
      const got = await p;
      calls.push({ ok: got instanceof Blob ? { blob: { type: got.type, text: await got.text() } } : got });
    } catch (e) {
      calls.push({ error: { message: e && e.message, status: e && e.status, code: e && e.code, fields: (e && e.fields) || null } });
    }
  }
  await settle();
  for (const ev of SC.events || []) {
    const el = byId[ev.id];
    if (!el) throw new Error("harness: no element " + ev.id + " to send " + ev.type + " to");
    if ("value" in ev) el.value = ev.value;
    const target = ev.attrs ? stub(ev.attrs) : el;
    const e = { type: ev.type, target, currentTarget: el, key: ev.key, detail: ev.detail || 0, preventDefault() {} };
    for (const fn of el.listeners[ev.type] || []) fn(e);
    await settle(ev.wait);
  }
  const els = {};
  for (const id of Object.keys(byId)) {
    els[id] = { text: byId[id].textContent, html: byId[id].innerHTML, hidden: !!byId[id].hidden, attrs: byId[id].attrs };
  }
  const globals = {};
  for (const g of ["BDApi", "BD", "BDCore", "TWIcon", "BD_MOCK", "BDMock", "BDAuth"]) globals[g] = typeof ctx[g];
  process.stdout.write(JSON.stringify({ threw, calls, fetches, els, globals, replaced, addresses, focused }) + "\n");
})();
