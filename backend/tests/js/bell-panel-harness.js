"use strict";
/* The bell panel (#969), RUN, not read.
 *
 * auth.js's real mountNotifications (with its real esc and safeNotifLink) is lifted BY NAME and
 * mounted on a small DOM whose innerHTML is a real (if small) tokenizer, against a stub server that
 * answers /api/bell with the cards each scenario sets and records every request the panel makes.
 * What comes back is what a person sees and what the panel sent: the groups, each card's text and
 * buttons, the badge, the tab title, and the seen / read / dismiss requests.
 *
 * Usage: node bell-panel-harness.js <frontend-dir>   ->   one line of JSON
 */
const path = require("path");
const L = require("./_lib.js");

const FRONTEND = process.argv[2];
const AUTH = L.read(path.join(FRONTEND, "auth.js"));

// ── the smallest DOM this code touches, with a real tokenizer for innerHTML ─────
const ENT = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: " " };
const decode = (s) => String(s).replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (all, k) => {
  if (k[0] === "#") return String.fromCodePoint(k[1] === "x" || k[1] === "X"
    ? parseInt(k.slice(2), 16) : parseInt(k.slice(1), 10));
  return Object.prototype.hasOwnProperty.call(ENT, k) ? ENT[k] : all;
});
const VOID = new Set(["BR", "IMG", "HR", "INPUT", "META", "LINK"]);
const TOKEN = /<!--[\s\S]*?-->|<\/([a-zA-Z][\w-]*)\s*>|<([a-zA-Z][\w-]*)((?:\s+[^\s"'>\/=]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'=<>`]+))?)*)\s*\/?>|([^<]+)|(<)/g;
const ATTR = /([^\s"'>\/=]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;

class Text {
  constructor(v) { this.nodeType = 3; this.nodeValue = String(v); this.parentNode = null; }
  get textContent() { return this.nodeValue; }
}

class El {
  constructor(tag) {
    this.nodeType = 1;
    this.tagName = String(tag).toUpperCase();
    this.childNodes = [];
    this.parentNode = null;
    this.attrs = {};
    this.dataset = {};
    this.hidden = false;
    this._l = {};
    const self = this;
    this.classList = {
      add: (c) => { const s = new Set(self.className.split(/\s+/).filter(Boolean)); s.add(c); self.className = [...s].join(" "); },
      remove: (c) => { self.className = self.className.split(/\s+/).filter((x) => x && x !== c).join(" "); },
      contains: (c) => self.className.split(/\s+/).includes(c),
    };
  }
  get id() { return this.attrs.id || ""; }
  set id(v) { this.attrs.id = String(v); }
  get className() { return this.attrs.class || ""; }
  set className(v) { this.attrs.class = String(v); }
  get children() { return this.childNodes.filter((n) => n.nodeType === 1); }
  get textContent() { return this.childNodes.map((n) => n.textContent).join(""); }
  set textContent(v) {
    this.childNodes.slice().forEach((n) => this.removeChild(n));
    if (String(v) !== "") this.appendChild(new Text(v));
  }
  appendChild(c) {
    if (c.parentNode) c.parentNode.removeChild(c);
    c.parentNode = this;
    this.childNodes.push(c);
    return c;
  }
  removeChild(c) {
    const i = this.childNodes.indexOf(c);
    if (i >= 0) this.childNodes.splice(i, 1);
    c.parentNode = null;
    return c;
  }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  setAttribute(k, v) {
    this.attrs[String(k).toLowerCase()] = String(v);
    if (String(k).startsWith("data-")) this.dataset[String(k).slice(5)] = String(v);
  }
  getAttribute(k) { const v = this.attrs[String(k).toLowerCase()]; return v === undefined ? null : v; }
  set innerHTML(html) {
    this.childNodes.slice().forEach((n) => this.removeChild(n));
    const stack = [this];
    let m;
    TOKEN.lastIndex = 0;
    while ((m = TOKEN.exec(String(html)))) {
      const top = stack[stack.length - 1];
      if (m[1]) {
        const want = m[1].toUpperCase();
        for (let k = stack.length - 1; k > 0; k--) {
          if (stack[k].tagName === want) { stack.length = k; break; }
        }
      } else if (m[2]) {
        const el = new El(m[2]);
        ATTR.lastIndex = 0;
        let a;
        while ((a = ATTR.exec(m[3]))) {
          const v = a[2] !== undefined ? a[2] : a[3] !== undefined ? a[3] : a[4] !== undefined ? a[4] : "";
          el.attrs[a[1].toLowerCase()] = decode(v);
          if (a[1].startsWith("data-")) el.dataset[a[1].slice(5)] = decode(v);
        }
        top.appendChild(el);
        if (!VOID.has(el.tagName)) stack.push(el);
      } else if (m[4] !== undefined) {
        top.appendChild(new Text(decode(m[4])));
      } else if (m[5]) {
        top.appendChild(new Text("<"));
      }
    }
  }
  descendants() {
    const out = [];
    for (const c of this.children) { out.push(c); out.push(...c.descendants()); }
    return out;
  }
  querySelectorAll(sel) { return this.descendants().filter((e) => matches(e, sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  addEventListener(type, f) { (this._l[type] = this._l[type] || []).push(f); }
  fire(type) {
    const ev = { target: this, stopped: false, stopPropagation() { this.stopped = true; } };
    (this._l[type] || []).forEach((f) => f(ev));
  }
}

function matches(el, sel) {
  return String(sel).split(",").some((one) => {
    const part = one.trim();
    const tag = /^[a-zA-Z][\w-]*/.exec(part);
    if (tag && el.tagName !== tag[0].toUpperCase()) return false;
    const id = /#([\w-]+)/.exec(part);
    if (id && el.id !== id[1]) return false;
    for (const m of part.matchAll(/\.([\w-]+)/g)) if (!el.classList.contains(m[1])) return false;
    return true;
  });
}

// ── one page with the bell mounted, against a stub server ─────────────────────
async function settle() { for (let k = 0; k < 8; k++) await new Promise((r) => setImmediate(r)); }

async function page(feed, opts) {
  const o = opts || {};
  const body = new El("body");
  const listeners = {};
  const document = {
    body, hidden: false, title: o.title || "Direct Projects",
    createElement: (t) => new El(t),
    getElementById: (id) => body.descendants().find((e) => e.id === id) || null,
    addEventListener(type, f) { (listeners[type] = listeners[type] || []).push(f); },
  };
  const bellBtn = new El("button"); bellBtn.id = "tw-bell";
  bellBtn.innerHTML = '<span class="tw-bell-badge" id="tw-bell-badge" hidden></span>';
  bellBtn.querySelector("#tw-bell-badge").hidden = true;
  body.appendChild(bellBtn);
  const sent = [];
  const navigated = [];
  const location = {
    origin: "https://proposals.wetreadwell.com",
    get href() { return "https://proposals.wetreadwell.com/portal.html"; },
    set href(v) { navigated.push(String(v)); },
  };
  const fetch = async (url, init) => {
    const req = { method: (init && init.method) || "GET", path: String(url),
                  body: init && init.body ? JSON.parse(init.body) : null,
                  keepalive: !!(init && init.keepalive),
                  auth: init && init.headers ? init.headers.Authorization : null };
    sent.push(req);
    const answer = req.path === "/api/bell" ? feed
      : req.path === "/api/bell?view=team" ? (o.team || feed)
      : { ok: true, set_up: true, badge: o.badgeAfter || 0 };
    return { json: async () => JSON.parse(JSON.stringify(answer)) };
  };
  const deps = {
    document, location, window: { __TW_TOKEN: "tok" },
    icon: () => "",
    apiBase: () => "",
    localStorage: { getItem: () => null, setItem() {} },
    requestAnimationFrame: (f) => f(),
    setTimeout: () => 0,
    setInterval: () => 0,
  };
  const esc = L.lift(AUTH, "esc", {});
  const safeNotifLink = L.lift(AUTH, "safeNotifLink", { location, URL });
  const mount = L.lift(AUTH, "mountNotifications", Object.assign({ esc, safeNotifLink, fetch }, deps));
  mount();
  await settle();
  const badgeEl = () => body.querySelector("#tw-bell-badge");
  const list = () => body.querySelector("#tw-notif-list");
  const view = () => ({
    badge: badgeEl().hidden ? null : badgeEl().textContent,
    title: document.title,
    groups: list().querySelectorAll(".tw-notif-group").map((g) => g.textContent),
    cards: list().querySelectorAll(".tw-notif-card").map((c) => ({
      unread: c.classList.contains("is-unread"),
      href: c.querySelector("a.tw-notif-item").attrs.href,
      title: c.querySelector(".tw-notif-title").textContent,
      body: c.querySelector(".tw-notif-body").textContent,
      more: (c.querySelector(".tw-notif-more") || { textContent: null }).textContent,
      time: c.querySelector(".tw-notif-time").textContent,
      buttons: c.querySelectorAll("button").map((b) => b.textContent),
      tags: c.descendants().map((e) => e.tagName),
      styled: c.descendants().filter((e) => "style" in e.attrs).length,
    })),
    empty: (list().querySelector(".tw-notif-empty") || { textContent: null }).textContent,
    views: body.querySelectorAll(".tw-notif-view").map((b) => ({
      label: b.textContent, pressed: b.getAttribute("aria-pressed"),
      on: b.classList.contains("is-on") })),
    pop: popView(),
    pinned: list().querySelectorAll(".tw-notif-card").map((c) => c.classList.contains("is-pinned")),
    bellLabel: bellBtn.getAttribute("aria-label"),
  });
  // The Urgent pop-up (#971): shown or not, its words, and the live region they sit in.
  const popView = () => {
    const pop = body.querySelector("#tw-urgent");
    const live = pop.querySelector("#tw-urgent-live");
    const part = (id) => pop.querySelector("#tw-urgent-" + id).textContent;
    return { on: pop.classList.contains("is-on"), kicker: part("kicker"), title: part("title"),
             body: part("body"), more: part("more"),
             actsHidden: pop.querySelector("#tw-urgent-acts").hidden,
             role: live.getAttribute("role"), live: live.getAttribute("aria-live"),
             regions: body.querySelectorAll("#tw-urgent-live").length,
             tags: live.descendants().map((e) => e.tagName),
             styled: pop.descendants().filter((e) => "style" in e.attrs).length };
  };
  const card = (title) => list().querySelectorAll(".tw-notif-card")
    .find((c) => c.querySelector(".tw-notif-title").textContent.indexOf(title) >= 0);
  return {
    sent, navigated, view, card,
    serve: (f) => { feed = f; },          // what /api/bell answers from now on
    openBell: async () => { bellBtn.fire("click"); await settle(); },
    press: async (title, cls) => { card(title).querySelector(cls).fire("click"); await settle(); },
    switchTo: async (label) => {
      body.querySelectorAll(".tw-notif-view").find((b) => b.textContent === label).fire("click");
      await settle();
    },
    close: async () => { body.querySelector("#tw-notif-close").fire("click"); await settle(); },
    popPress: async (which) => {
      body.querySelector("#tw-urgent-" + which).fire("click"); await settle();
    },
  };
}

// ── the cards each scenario serves ───────────────────────────────────────────
const C = (over) => Object.assign({ id: "project|proposal:p", event_id: 1, kind: "portal_message",
  level: "urgent", unread: true, unseen: true, pinned: true, more: 0, row_id: 1, title: "", body: "",
  icon: "message", link: "/portal.html?open=p", is_test: false, group: "today",
  time_label: "9:40 AM" }, over);

const FEED = { ok: true, set_up: true, badge: 2, urgent: 1, popups: ["project|proposal:p1"], cards: [
  C({ id: "project|proposal:p1", event_id: 11, row_id: 14, title: "Dana · Jayhawk",
      body: "When can you start?", more: 2, link: "/portal.html?open=p1", time_label: "9:40 AM" }),
  C({ id: "project|proposal:p2", event_id: 7, row_id: 9, kind: "crm_step", level: "normal",
      title: "Sysco", body: "Opened the proposal", pinned: false, unseen: true,
      link: "/portal.html?open=p2", time_label: "8:05 AM" }),
  C({ id: "item|dbx:3", event_id: 3, row_id: 5, kind: "to_dropbox", level: "info", unread: false,
      unseen: false, pinned: false, title: "Nearman Creek", body: "Filed to Dropbox",
      group: "yesterday", time_label: "Yesterday 4:12 PM", link: "/?d=p3&edit=1" }),
  C({ id: "project|proposal:p4", event_id: 2, row_id: 2, kind: "deadline_none", level: "info",
      unread: true, unseen: false, pinned: false, title: "Test Warehouse", body: "No deadline set",
      is_test: true, group: "earlier", time_label: "Dec 9", link: "/?d=p4&edit=1" }),
] };

(async () => {
  const out = {};

  // 1. Closed: the badge and the tab title carry the count, and nothing is marked seen.
  let p = await page(FEED);
  out.closed = { ...p.view(), sent: p.sent.map((r) => r.method + " " + r.path),
                 auth: p.sent[0].auth };

  // 2. Opened: Today / Yesterday / Earlier, each card's line, and seen up to the newest row shown.
  await p.openBell();
  out.opened = { ...p.view(), sent: p.sent.slice(1) };

  // 3. Mark read: that card only, sent for this card, and the page stays where it is.
  p = await page(FEED, { badgeAfter: 1 });
  await p.openBell();
  await p.press("Jayhawk", ".tw-notif-read");
  out.read = { ...p.view(), sent: p.sent.slice(-1)[0], navigated: p.navigated };

  // 4. Dismiss: the card leaves the list, and only that card is sent.
  p = await page(FEED);
  await p.openBell();
  await p.press("Sysco", ".tw-notif-dismiss");
  out.dismiss = { ...p.view(), sent: p.sent.slice(-1)[0], navigated: p.navigated };

  // 5. Following a card's link marks it read with a request that outlives the page.
  p = await page(FEED);
  await p.openBell();
  p.card("Jayhawk").querySelector("a.tw-notif-item").fire("click");
  await settle();
  out.follow = { sent: p.sent.slice(-1)[0] };

  // 6. Nothing new: opening sends no seen at all.
  p = await page({ ok: true, set_up: true, badge: 0, cards: [FEED.cards[2]] });
  await p.openBell();
  out.quiet = { ...p.view(), sent: p.sent.map((r) => r.method + " " + r.path) };

  // 7. A title holding markup is shown as text.
  const PAY = `<img src=x onerror=alert(1)> & "q"`;
  p = await page({ ok: true, set_up: true, badge: 1, cards: [C({ title: PAY, body: PAY })] });
  await p.openBell();
  out.markup = { PAY, ...p.view() };

  // 8. A database without the bell's tables.
  p = await page({ ok: true, set_up: false, badge: 0, cards: [],
                   note: "The bell isn't set up on this server yet." });
  await p.openBell();
  out.notSetUp = p.view();

  // 9. The pop-up (#971) is for an Urgent card the feed names, not for a Normal one.
  p = await page(FEED);
  out.popup = p.view();

  // 12. Two Urgent cards: one pop-up, "1 more urgent item"; Close sends seen for that card and the
  //     next one shows; Close again and it is gone. Open sends read and goes to the card.
  const TWO = { ok: true, set_up: true, badge: 2, urgent: 2,
    popups: ["project|proposal:p2", "project|proposal:p1"], cards: [
      C({ id: "project|proposal:p2", event_id: 12, row_id: 15, title: "Dana · Sysco",
          body: "Is Monday still on?", link: "/portal.html?open=p2" }),
      C({ id: "project|proposal:p1", event_id: 11, row_id: 14, title: "Dana · Jayhawk",
          body: "When can you start?", link: "/portal.html?open=p1", time_label: "9:12 AM" }),
    ] };
  p = await page(TWO);
  out.two = { first: p.view().pop };
  await p.popPress("close");
  out.two.closeSent = p.sent.slice(-1)[0];
  out.two.second = p.view().pop;
  await p.popPress("close");
  out.two.third = p.view().pop;
  out.two.navigated = p.navigated;
  p = await page(TWO);
  await p.popPress("open");
  out.two.openSent = p.sent.slice(-1)[0];
  out.two.openNavigated = p.navigated;

  // 13. A pop-up's words are plain text, never markup.
  p = await page({ ok: true, set_up: true, badge: 1, urgent: 1, popups: ["project|proposal:p"],
                   cards: [C({ title: PAY, body: PAY })] });
  out.popMarkup = { PAY, pop: p.view().pop };

  // 14. Opening the panel marks seen, which is the pop-up's Close for every card it showed.
  p = await page(TWO);
  await p.openBell();
  out.panelHidesPop = { open: p.view().pop };
  await p.close();
  out.panelHidesPop.afterClose = p.view().pop;

  // 10. All team (#970): its own request, nothing marked seen, and a card that is not this
  //     person's has nothing to act on. Closing the panel goes back to Mine.
  const TEAM = { ok: true, set_up: true, view: "team", badge: 2, cards: [
    C({ id: "project|proposal:p1", event_id: 11, row_id: 14, title: "Dana · Jayhawk", mine: true }),
    C({ id: "basisboard|bb1", event_id: 20, row_id: 0, kind: "pipeline_stage", level: "info",
        unread: false, unseen: false, pinned: false, title: "Riverside Clinic",
        body: "Moved to Bidding", mine: false, link: "/crm.html" }),
  ] };
  p = await page(FEED, { team: TEAM });
  await p.openBell();
  const before = p.sent.length;
  await p.switchTo("All team");
  out.team = { ...p.view(), sent: p.sent.slice(before).map((r) => r.method + " " + r.path) };
  p.card("Riverside").querySelector("a.tw-notif-item").fire("click");
  await settle();
  out.team.afterFollow = p.sent.slice(before).map((r) => r.method + " " + r.path);
  await p.close();
  out.team.closed = { views: p.view().views,
                      last: p.sent.slice(-1).map((r) => r.method + " " + r.path)[0] };

  // 11. Mine is where the panel opens.
  p = await page(FEED);
  await p.openBell();
  out.mineFirst = p.view().views;

  // 15. Handled (#975): only on a card the feed marks `handle` (a Customer question, or its
  //     4-office-hour escalation); it sends that one card and the card is read here at once.
  const Q = { ok: true, set_up: true, badge: 2, urgent: 1, popups: [], cards: [
    C({ id: "project|proposal:p1", event_id: 11, row_id: 14, kind: "question_unanswered",
        title: "Jayhawk", body: "No staff reply in 4 office hours", handle: true }),
    C({ id: "project|proposal:p2", event_id: 7, row_id: 9, kind: "proposal_viewed",
        level: "normal", pinned: false, title: "Sysco", body: "Opened the proposal",
        handle: false }),
  ] };
  p = await page(Q);
  await p.openBell();
  out.handled = { before: p.view().cards.map((c) => ({ title: c.title, buttons: c.buttons })) };
  // The server, asked again after Handled: the question is read, the card has nothing unread.
  p.serve({ ok: true, set_up: true, badge: 1, urgent: 0, popups: [], cards: [
    C({ id: "project|proposal:p1", event_id: 11, row_id: 14, kind: "question_unanswered",
        level: "urgent", unread: false, pinned: false, title: "Jayhawk",
        body: "No staff reply in 4 office hours", handle: false }),
    Q.cards[1]] });
  const at = p.sent.length;
  await p.press("Jayhawk", ".tw-notif-handled");
  out.handled.sent = p.sent.slice(at).map((r) => ({ method: r.method, path: r.path, body: r.body }));
  out.handled.after = p.view().cards.map((c) => ({ title: c.title, unread: c.unread,
                                                    buttons: c.buttons }));
  out.handled.pinned = p.view().pinned;
  out.handled.navigated = p.navigated;

  // 16. Handled on a card whose newest line is another one (the Customer opened it again): that
  //     line stays unread here, and the server's answer is what the card then shows.
  const Q2 = { ok: true, set_up: true, badge: 1, urgent: 1, popups: [], cards: [
    C({ id: "project|proposal:p1", event_id: 12, row_id: 15, kind: "proposal_viewed", more: 1,
        title: "Jayhawk", body: "Opened the proposal", handle: true })] };
  p = await page(Q2);
  await p.openBell();
  p.serve({ ok: true, set_up: true, badge: 1, urgent: 0, popups: [], cards: [
    C({ id: "project|proposal:p1", event_id: 12, row_id: 15, kind: "proposal_viewed",
        level: "normal", pinned: false, title: "Jayhawk", body: "Opened the proposal",
        handle: false })] });
  await p.press("Jayhawk", ".tw-notif-handled");
  out.handledOther = p.view().cards.map((c) => ({ title: c.title, unread: c.unread,
                                                   buttons: c.buttons }));

  process.stdout.write(JSON.stringify(out) + "\n");
})().catch((e) => { process.stderr.write(String(e && e.stack || e) + "\n"); process.exit(1); });
