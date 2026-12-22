"use strict";
/* The Foreman directory on the Notification Sending page (#978), RUN, not read.
 *
 * notifications.js's real foremenHtml, saveForeman and removeForeman are lifted BY NAME, with the
 * page's real esc (its own const). What comes back is what an admin sees per Foreman, the controls
 * they get, whether markup in a name or a spelling reached the page as markup, and the requests a
 * save and a remove send.
 *
 * Usage: node foreman-directory-harness.js <frontend-dir>   ->   one line of JSON
 */
const path = require("path");
const L = require("./_lib.js");

const FRONTEND = process.argv[2];
const SRC = L.read(path.join(FRONTEND, "js", "notifications.js"));

const esc = new Function(L.grabConst(SRC, "esc") + "\nreturn esc;")();
const html = L.lift(SRC, "foremenHtml", { esc });
const spellingsOf = L.lift(SRC, "spellingsOf", {});
const adminFor = L.lift(SRC, "foremenAdminFor", {});

const PAY = '<img src=x onerror=alert(1)>';
const LIST = [
  { name: "Juan Ortiz", email: "juan@example.test", has_sign_in: false, other_spellings: ["Juan O."] },
  { name: "Ryan James", email: "rj@example.test", has_sign_in: true, other_spellings: [] },
  { name: "Ana " + PAY, email: "", has_sign_in: false, other_spellings: [PAY] },
];

function rows(markup) {
  return markup.split('<div class="fd-row"').slice(1).map((r) => ({
    name: (/data-name="([^"]*)"/.exec(r) || [])[1],
    text: L.stripTags('<div' + r).replace(/\s+/g, " ").trim(),
    edits: (r.match(/class="btn fd-btn fd-edit"/g) || []).length,
    removes: (r.match(/class="btn fd-btn fd-remove"/g) || []).length,
    rawImg: /<img/i.test(r),
  }));
}

async function requests() {
  const sent = [];
  const state = { reset: 0, loads: 0, alerts: [], editing: [] };
  const answer = { ok: true, foreman: {} };
  const deps = {
    api: async (url, opts) => {
      sent.push({ url, method: (opts && opts.method) || "GET",
                  body: opts && opts.body ? JSON.parse(opts.body) : null });
      return { ok: answer.ok, json: async () => answer.body || { ok: answer.ok } };
    },
    TW: { authHeaders: () => ({}) },
    $: (id) => (id === "fd-form" ? { reset: () => { state.reset += 1; } } : null),
    loadForemen: async () => { state.loads += 1; },
    editingForeman: (name) => { state.editing.push(name); },
    fdAlert: (kind, msg) => state.alerts.push([kind, msg]),
  };
  const save = L.lift(SRC, "saveForeman", deps);
  const remove = L.lift(SRC, "removeForeman", deps);
  await save({ name: "Juan Ortiz", email: "juan@example.test", other_spellings: ["Juan O."],
               has_sign_in: false });
  await save({ name: "", email: "x@example.test", other_spellings: [], has_sign_in: false });
  await remove("Ana & Co");
  answer.ok = false;
  answer.body = { detail: "Enter a valid email address." };
  await save({ name: "Juan Ortiz", email: "nope", other_spellings: [], has_sign_in: false });
  // The bell's tables are missing on this server: nothing was written, so neither "Saved." nor
  // "Removed." is said.
  answer.ok = true;
  answer.body = { ok: true, set_up: false, note: "The bell isn't set up on this server yet." };
  await save({ name: "Juan Ortiz", email: "juan@example.test", other_spellings: [], has_sign_in: false });
  await remove("Juan Ortiz");
  return { sent, state };
}

requests().then((r) => process.stdout.write(JSON.stringify({
  rows: rows(html(LIST)),
  empty: L.stripTags(html([])).replace(/\s+/g, " ").trim(),
  spellings: spellingsOf(" Juan O. ,J.  Ortiz,, "),
  admin: [adminFor({ role: "admin" }), adminFor({ role: "super_admin" }),
          adminFor({ role: "user", grants: ["/notifications.html"] }), adminFor(null)],
  sent: r.sent,
  state: r.state,
}) + "\n"));
