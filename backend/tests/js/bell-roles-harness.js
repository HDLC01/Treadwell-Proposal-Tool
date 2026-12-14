"use strict";
/* The bell's role lists on the Notification Sending page (#970), RUN, not read.
 *
 * notifications.js's real bellRolesHtml is lifted BY NAME, with the page's real esc (its own
 * const), and rendered for an editor and for somebody who may only look. What comes back is the
 * text a person sees per role, the buttons and fields they get, and whether any markup in an
 * address reached the page as markup.
 *
 * Usage: node bell-roles-harness.js <frontend-dir>   ->   one line of JSON
 */
const path = require("path");
const L = require("./_lib.js");

const FRONTEND = process.argv[2];
const SRC = L.read(path.join(FRONTEND, "js", "notifications.js"));

const esc = new Function(L.grabConst(SRC, "esc") + "\nreturn esc;")();
const deps = { esc, avatar: () => "", nameOf: (e) => "Name(" + e + ")" };
const html = L.lift(SRC, "bellRolesHtml", deps);

const PAY = '<img src=x onerror=alert(1)>@x.test';
const LISTS = [
  { role: "billing", label: "Billing", emails: ["kylene@example.test"] },
  { role: "company_owner", label: "Company owner", emails: [] },
  { role: "estimating_head", label: "Estimating head", emails: [PAY] },
];

function rows(markup) {
  return markup.split('<div class="br-row"').slice(1).map((r) => ({
    role: (/data-role="([^"]*)"/.exec(r) || [])[1],
    text: L.stripTags('<div' + r).replace(/\s+/g, " ").trim(),
    adds: (r.match(/class="btn btn-p br-add"/g) || []).length,
    inputs: (r.match(/class="br-input"/g) || []).length,
    removes: (r.match(/class="x br-x"/g) || []).length,
    rawImg: /<img/i.test(r),
  }));
}

process.stdout.write(JSON.stringify({
  editor: rows(html(LISTS, true)),
  viewer: rows(html(LISTS, false)),
  PAY,
}) + "\n");
