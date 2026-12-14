"use strict";
/* RENDER the History feed, for real, on the events /api/history would send.
 *
 * history-verbs-harness.js proves every logged verb has a label; it never runs the row template.
 * This one runs the whole of frontend/js/history.js -- the real load(), the real row markup -- with
 * only the names the page reads from its own window stubbed: TWAuth.ready, TW.authHeaders,
 * TW.fmtBizDateTime, fetch and one #feed element. Added for #981, where what matters is the words
 * a person reads: which deposit a bank-number look was about, and that a look the portal never
 * answered does not read as one that happened.
 *
 * Usage: node history-render-harness.js <events-json>   ->  {"html": ..., "text": ...}
 */
const fs = require("fs");
const path = require("path");

const ROOT = path.resolve(__dirname, "..", "..", "..");
const src = fs.readFileSync(path.join(ROOT, "frontend", "js", "history.js"), "utf8");
const events = JSON.parse(process.argv[2] || "[]");

const feed = { className: "", textContent: "", innerHTML: "" };
const document = { getElementById: (id) => (id === "feed" ? feed : null) };
const window = { TWAuth: { ready: Promise.resolve() } };
const TW = { authHeaders: () => ({}), fmtBizDateTime: (iso) => String(iso || "") };
const fetch = async () => ({ json: async () => ({ ok: true, events }) });

new Function("window", "document", "TW", "fetch", src)(window, document, TW, fetch);

setTimeout(() => {
  const html = feed.innerHTML || "";
  const text = (html || feed.textContent).replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
  process.stdout.write(JSON.stringify({ html, text }));
}, 0);
