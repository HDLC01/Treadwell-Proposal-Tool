"use strict";
/* RENDER the CRM project drawer, for real, on payloads shaped like production's.
 *
 * WHY THIS EXISTS. On 2026-08-12 the Active Projects board went down on production with
 * `ReferenceError: STAGE_CREATED is not defined` while every test was green, because every test
 * asserted the source TEXT of the renderer and none of them had ever run it. The drawer is the
 * biggest single block of markup in this app — five tab panels, eight cards, a chat thread and
 * about thirty ids that a handler binds to — and until this file nothing executed a line of it.
 *
 * WHAT IT RUNS. The real `renderDetail` and `renderNotSent` out of the real portal.js, with ONLY
 * the names portal.js actually binds in scope: crm-core's exports under their real names, taken
 * from portal.js's own destructuring lines, and the page's own helpers lifted from source rather
 * than reimplemented here — `esc`, `money`, `when`, `$`, `avatar`, `plainAvatar`, `fact`. A
 * reimplemented `esc` would prove the harness escapes, not that the page does.
 *
 * WHAT IT ASSERTS THROUGH THE PYTHON SIDE (test_drawer_renders.py):
 *   - the panel renders at all, on every shape of proposal, without throwing;
 *   - the customer's portal token appears NOWHERE in the drawer at all — not as text, not in an
 *     href, not in a title. The 2026-08-13 redesign stopped printing it; 2026-08-26 removed the
 *     two controls that carried it, so the count is now zero rather than one;
 *   - every id the wiring looks up was rendered by the paint it is wiring (the "handler bound
 *     to an id nobody renders" bug this file's siblings have caught twice by grep);
 *   - the signature guard genuinely skips an unchanged repaint, executed rather than read;
 *   - the Proposal tab's cards are read in the order Hanz asked for, files before versions.
 *
 * THE DOM STUB IS A BAG OF MARKUP, NOT A TREE. It answers `querySelector`/`getElementById` out
 * of the html the code just wrote, so "does this element exist" is answered by the renderer's
 * own output. That is deliberately not jsdom: a stubbed tree lets a missing import hide behind
 * a global, which is exactly how the outage above stayed invisible. The limit is stated plainly
 * so nobody mistakes it for a browser — it cannot tell you about layout, cascade or events it
 * was not asked to fire.
 *
 * Usage: node drawer-render-harness.js <frontend-dir>   →  one line of JSON
 */
const fs = require("fs");
const path = require("path");

// Resolved, because require() takes a relative path as relative to THIS file, not to the cwd —
// so a caller passing "frontend" would get a module-not-found that reads like a missing file.
const ROOT = path.resolve(process.argv[2]);
const C = require(path.join(ROOT, "js", "crm-core.js"));
const src = fs.readFileSync(path.join(ROOT, "js", "portal.js"), "utf8");

// ── lifting real code out of the IIFE ────────────────────────────────────────
function fnSrc(name) {
  const m = new RegExp("\\n\\s{2,6}(?:async\\s+)?function " + name + "\\s*\\(").exec(src);
  if (!m) throw new Error(name + "() is gone from portal.js — rewrite this harness, don't delete it");
  const i = src.indexOf("{", m.index + m[0].length - 1);
  let depth = 0;
  for (let j = i; j < src.length; j++) {
    if (src[j] === "{") depth++;
    else if (src[j] === "}" && --depth === 0) return src.slice(m.index, j + 1);
  }
  throw new Error("unbalanced braces reading " + name);
}

/** A module-level `const NAME = …;` / `let NAME = …;`, bracket-counted to its own semicolon.
 *
 *  Bracket-counted rather than line-based because half of these are multi-line object and arrow
 *  literals. It throws when a name is missing instead of returning "": a silently empty lift
 *  surfaces later as `ReferenceError: SEC_TABS is not defined` from the harness itself, which
 *  looks exactly like the product bug this file hunts. */
function declSrc(kind, name) {
  // The name is escaped because one of them IS `$` — portal.js's own getElementById shorthand —
  // and an unescaped `$` in a pattern means end-of-input, so the lift failed claiming the
  // declaration was gone.
  const m = new RegExp("\\n\\s*" + kind + " " + name.replace(/[$]/g, "\\$&") + " = ").exec(src);
  if (!m) throw new Error(kind + " " + name + " is gone from portal.js — rewrite this harness");
  let depth = 0;
  for (let j = m.index + m[0].length; j < src.length; j++) {
    const ch = src[j];
    if ("([{".includes(ch)) depth++;
    else if (")]}".includes(ch)) depth--;
    else if (ch === ";" && depth === 0) return src.slice(m.index, j + 1);
  }
  throw new Error("unterminated declaration reading " + name);
}

// EXACTLY what portal.js pulls off crm-core, read from its own destructuring lines so this cannot
// drift into binding something the page does not have.
const destructured = [];
for (const m of src.matchAll(/const \{([^}]*)\} = C;/g)) {
  for (const part of m[1].split(",")) {
    const t = part.trim();
    if (!t) continue;
    const [from, to] = t.includes(":") ? t.split(":").map((x) => x.trim()) : [t, t];
    if (!(from in C)) throw new Error("portal.js destructures C." + from + ", which crm-core does not export");
    destructured.push([to, C[from]]);
  }
}

// Order matters for the ones that run at declaration time: ALL_SEC_CARDS reads SEC_TABS, and
// fu/avatar read C.
/** The value of a module-level `const NAME = <number>;` in portal.js. One use: HOLD_MONTHS, which
 *  the sent drawer's close-out handler sends as `months`. Read rather than typed, so this harness
 *  cannot assert a pause length the page does not ship. */
function numConst(name) {
  const m = new RegExp("\\n\\s*const " + name + " = (\\d+);").exec(src);
  if (!m) throw new Error("const " + name + " is gone from portal.js — rewrite this harness");
  return Number(m[1]);
}
const HOLD_MONTHS = numConst("HOLD_MONTHS");

// What the two dialogs answer, and what they were asked. Mutable so one process can run both the
// yes and the no case; a fresh module per case would cost a node start per assertion.
const dlg = { answer: null, calls: [] };
const prompt = { answer: true, calls: [] };

const CONST_NAMES = [
  "$", "esc", "money", "when", "fu", "avatar", "plainAvatar", "pausedUntil", "ROLE_LABEL",
  "ACCT_TYPE_LABEL", "METHOD_LABEL", "METHOD_PHRASE", "CUSTOMER_EVENTS", "sideOf",
  "FU_KIND_LABEL", "FU_TEMPLATE_LABEL", "FU_ACTION", "STATUS_LABEL",
  "SEC_TABS", "ALL_SEC_CARDS", "SEC_ELIGIBLE", "setSecEligible",
  "REPLY_DRAFT", "NT_CACHE", "REV_CACHE", "DETAIL_CACHE", "fact", "metaLine", "headMoney",
  // attHtml reads nothing from it, but hydrateAtts owns it and the two are declared together --
  // lifting one name out of a pair is how a rename goes unnoticed.
  "ATT_URLS",
  // The drawer's one icon (2026-08-27), read by every disclosure in it: renderDetail's notify
  // card, paintRevisions' fold, followupPanelHtml, followupContactsHtml and threadHtml. SEVENTH
  // addition to these lists for the same reason as the six below, and it would be the widest of
  // them: a missing CHEV is a ReferenceError inside renderDetail itself, so the whole drawer.
  "CHEV",
  // The sentence an action leaves behind (2026-10-23). followupPanelHtml reads it on every paint.
  // FU_DRAFT left this list on 2026-10-28 with the remind-only email writer it belonged to.
  "FU_NOTICE",
  // The contacts the project's one email missed, per scope group (2026-10-24 hardening): the lifted
  // wireScope writes it on a partial send and re-reads it on every paint.
  "SCOPE_SEND_NOTICE",
];
// The page's mutable module state, lifted by name rather than re-declared here: rename one in
// portal.js and this file fails loudly instead of testing a variable the page no longer has.
const LET_NAMES = ["ALL", "ACTIVE_SEC", "CUR_PID", "RENDER_GEN", "DEEPLINK_USED", "DRAWER_SIG",
                   "DETAIL_RECIPIENTS", "DETAIL_GEN", "THREAD_SCROLL", "NS_MODE"];
const FN_NAMES = [
  // copyPortalLink and wirePortalLink came OFF this list on 2026-08-26 with the two controls they
  // served. Nothing in the drawer touches the customer's portal URL any more, so there is no
  // clipboard path left to lift and no navigator stub to give it.
  "drawerHead", "customerHtml", "approvalHtml",
  "contactsHtml", "recipientsHtml", "msgHtml", "splitSystem", "depositHtml", "mask4",
  // Who may press Show on a bank number (#981): depositHtml asks it on every card, so leaving it out
  // is a ReferenceError on every drawer with a deposit.
  "mayRevealBank",
  // The attachment renderer and its size formatter (2026-08-26). SIXTH addition to this list for
  // the same reason as the five below: msgHtml is lifted and now calls attHtml, so leaving it out
  // is a ReferenceError on every drawer that has a chat thread -- which is every sent one.
  // hydrateAtts comes with them because renderDetail calls it -- so leaving it out swaps one
  // ReferenceError for another. It is safe to run here: it is async and unawaited, every
  // request goes through the harness's own `api` stub, and a failure `continue`s, so a
  // renderer test neither waits for it nor is broken by it.
  // attFailed joins them for the same reason (2026-08-26): hydrateAtts calls it when a fetch
  // fails, and a lifted caller with an unlifted callee is a ReferenceError that only fires on
  // the error path -- the one nobody exercises by hand.
  "attHtml", "fileSize", "hydrateAtts", "attFailed",
  // The thread as a whole (2026-08-27): the day markers and the fold over replaced documents are
  // facts a per-row renderer cannot see, so renderDetail builds the thread through this instead of
  // mapping msgHtml. SEVENTH addition for the same reason as the six below: renderDetail calls it
  // on every payload, so leaving it out is a ReferenceError for the whole drawer rather than a
  // missing separator.
  "threadHtml",
  "followupPanelHtml", "followupContactsHtml", "followupRow", "followupState",
  // The Gmail button's slot (#956): followupPanelHtml calls it on every sent drawer, so leaving it
  // out is a ReferenceError on every one of them. It reads window.TWGmailConnect, which only the
  // gmail scenario at the end sets.
  "gmailSlotHtml",
  // The hold on a SENT bid (2026-08-21), read out of the follow-up log because portal_proposals
  // stores only the pause DATE. FIFTH addition to this list for the same reason as the four below,
  // and it would be the widest: followupPanelHtml, renderDetail's tab strip and wireFollowup's
  // bring-back all call it, so leaving it out is a ReferenceError on every sent drawer rather than
  // a missing sentence.
  "sentHold",
  "renderSecTabs", "secTab", "defaultSection", "unreadCount",
  // The resting-tab rule (2026-08-20), shared by BOTH renderers: defaultSection ends in it and
  // renderNotSent asks it directly. Fifth entry in this list added for the same reason as the four
  // below, and it would be the loudest: leaving it out is a ReferenceError inside defaultSection,
  // which every single render of either drawer goes through.
  "restingSection",
  "applySecPanel", "focusSection", "loadNotifyChips", "paintNtChips", "wireFollowup",
  "renderDetail", "renderNotSent",
  // renderNotSent calls this at the end of every render (the estimator picker on a project
  // nobody has sent). Omitting it made the whole panel a ReferenceError rather than a partial
  // render — which is the failure this harness exists to catch, so it caught its own gap.
  "wireNotSentAssign",
  // Sent versions, and the notification picker on an unsent project. Same gap as
  // wireNotSentAssign above: applySecPanel calls loadRevisions on the Proposal tab and
  // renderNotSent calls loadNotSentNotify at the end, so omitting either turns the whole panel
  // into a ReferenceError instead of a partial render — which is what this harness is for, and
  // it caught this the first time it ran.
  "loadRevisions", "paintRevisions", "downloadRevision",
  "loadNotSentNotify", "paintNotSentNotify",
  // Closing an unsent bid out (2026-08-19, and again 2026-08-20 when it grew a second outcome).
  // Third time this list has had to grow for the same reason: renderNotSent calls it
  // unconditionally, so leaving it out is a ReferenceError for the whole panel rather than a
  // missing button. nsHoldReason comes with it because the PANEL MARKUP calls it — three times,
  // in the ternary that chooses between closed lost, on hold and live — so it is not optional the
  // way an awaited dialog is. The dialog itself is stubbed below.
  // nsCloseNote joins them on the day the comment became required, for the same reason: the
  // closed-lost and on-hold arms both call it, so leaving it out is a ReferenceError for the
  // whole panel rather than a missing sentence.
  "wireNotSentLost", "nsHoldReason", "nsCloseNote",
  // Marking a project won by hand (2026-08-19). FOURTH time, and this pair is called from BOTH
  // renderers — wonControlHtml from renderNotSent and from followupPanelHtml, wireWon from
  // renderNotSent and from wireFollowup — so omitting either is a ReferenceError that takes out the
  // whole drawer on a sent project as well as an unsent one.
  "wonControlHtml", "wireWon",
  // The "customer opened it" card, synthesised from viewed_at/last_viewed_at (2026-08-20).
  // renderDetail builds the thread through it on EVERY payload, so leaving it out is a
  // ReferenceError for the whole drawer rather than a missing bubble.
  "withViewCard",
  // Deleting a project (2026-08-24). SIXTH addition to this list for the same reason as the five
  // above, and this pair is the widest yet: BOTH renderers embed deleteProjectHtml in their
  // Proposal panel and BOTH call wireDeleteProject at the end, so leaving either out is a
  // ReferenceError that takes out the sent drawer and the unsent one at once. Lifted for real
  // rather than stubbed because what the dialog SAYS is the feature: TW.confirmDanger is recorded
  // (see `danger` below) so the two bodies can be read back and compared.
  "deleteProjectHtml", "wireDeleteProject",
  // The drawer for a row the portal cannot be asked about (2026-09-02). SEVENTH addition to this
  // list for the same reason as the six above, and the most dangerous kind: openDetail reaches it
  // through `if (row && row.portal_unknown)`, a branch no existing fixture takes. Leaving it out
  // would NOT have failed anything — every drawer test would have stayed green while a rep
  // clicking any card during a portal outage got a ReferenceError, which is the precise shape of
  // the 2026-08-12 production outage this whole harness exists to prevent. So it is lifted, and
  // test_drawer_renders drives it with a row that takes that branch.
  "renderPortalUnknown",
  // `?open=<pid>` in the address bar (2026-09-18), so a reload comes back to the drawer that was
  // open instead of to the bare board. EIGHTH addition to this list for the same reason as the
  // seven above: the lifted openDetail calls it on every open, so leaving it out is a
  // ReferenceError on the FIRST line of every drawer scenario in this file. Its own body is
  // wrapped in a try, and this harness binds no `history`, so here it is a no-op that proves
  // nothing — what it is doing is keeping openDetail runnable. The behaviour is executed in
  // backend/tests/js/tab-memo-harness.js, which gives it a location and a history to write to.
  "markDrawerInUrl",
  // THE FOLLOW-UP TASK AND THE REMINDER SCHEDULE (2026-10-23, remind mode). NINTH addition for the
  // same reason as the eight above, and every one of them is reached from something already lifted:
  // followupPanelHtml paints the notice, the schedule and the task card (which paints the compose
  // box, which reads fuYmd); wireFollowup binds the schedule (saveFuPlan), the compose box
  // (wireFuCompose) and the four task buttons (fuTaskAct, fuSay, fuAddDays); applySecPanel fetches
  // the draft (loadFuDraft, which repaints through paintFuCompose); and fuTaskAct finishes through
  // fuSettle and words its outcome with the three fu*Text helpers. Leaving any one out is a
  // ReferenceError on every sent drawer, or worse, only on the press that reaches it.
  // 2026-10-28: the remind-only email writer (followupComposeHtml, wireFuCompose, paintFuCompose,
  // loadFuDraft, fuTaskAct, fuDoneText, fuGoneText, fuAddDays and the seven fuLink*/fuCta helpers
  // of the button in the email) went from portal.js, because the cadence emails the customer
  // itself again. What is left: the schedule's one date (saveFuPlan, fuErrText), the task card that
  // draws only the scope decision, and the notice and settle the decision card still uses.
  "fuNoticeHtml", "followupScheduleHtml", "followupTaskHtml", "fuYmd",
  "fuErrText", "fuSay", "fuSettle", "saveFuPlan",
  // THE PROJECT'S SCOPES (2026-10-24, RJ's split projects). ELEVENTH addition for the same reason:
  // BOTH renderers embed scopeHtml in their Proposal panel and BOTH call wireScope at the end, so
  // leaving either out is a ReferenceError on every drawer, sent and unsent at once.
  "scopeHtml", "wireScope",
  // scopeSendOutcome (the TWELFTH addition, 2026-10-24) MOVED to crm-core.js on 2026-10-27, so the
  // Files page words its "Send all proposals in one email" the same way: it is bound now through
  // portal.js's own `const { scopeSendOutcome } = C;` line, read above with the other imports.
  // A SCOPE GROUP'S FOLLOW-UP (2026-10-25): one reminder for the whole project, and the "Decide the
  // other scopes" card. THIRTEENTH addition: followupTaskHtml calls followupDecisionHtml on every
  // decision task (which reaches fuScopeNow, fuScopeOpen and fuScopeChip; fuIsGroup and fuGroupHtml
  // went on 2026-10-28 with the group reminder card),
  // and wireFollowup binds wireFuDecision, whose presses reach fuDecisionPicked, fuDecisionReady,
  // fuScopeNames, fuTaskOf, fuDecide and its two fuDecision*Text sentences. Executed in full by
  // group-followup-harness.js; lifted here so this harness's drawer stays runnable.
  "fuScopeNow", "fuScopeOpen", "fuScopeChip", "fuScopeNames",
  "followupDecisionHtml", "fuDecisionReady", "fuDecisionPicked", "fuTaskOf", "fuDecisionErrText",
  "fuDecisionDoneText", "fuDecide", "wireFuDecision",
  // "The automatic emails are done for this step" (#959). followupPanelHtml paints it on every
  // sent drawer, so leaving either out is a ReferenceError for the whole drawer.
  "followupStepDone", "followupDoneNoteHtml",
  // ADD TO BD (#1031): renderDetail asks it for the head's action on every sent drawer, so leaving it
  // out is a ReferenceError on every one of them. It reads window.TWBdAdd, which only the bdAdd
  // scenario at the end sets.
  "bdAddHead",
];

// openDetail, RENAMED so the module can hold both it and the stub the action helpers call.
//
// It is lifted because the ?sec= deep link lives in it and nowhere else: four lines that read the
// query string, gate the value against SEC_TABS and pre-set ACTIVE_SEC, which is the only thing
// that overrides defaultSection's routing. A source read cannot tell you whether the gate still
// runs before the render, and the routing changed on 2026-08-20 (Chat is now the resting tab), so
// the override had to become an executed claim.
//
// The rename is textual and touches the NAME only. Nothing inside it calls itself; the stub stays
// bound for `act()` and the reply button, which is what those really do in the browser — they
// re-enter through the same entry point, and a real re-entry here would fire a second fetch per
// click and make every won/deposit scenario depend on the network stub's payload.
const openDetailRealSrc = fnSrc("openDetail")
  .replace(/(^|\n)(\s*)async function openDetail\(/, "$1$2async function openDetailReal(");
if (!/function openDetailReal\(/.test(openDetailRealSrc)) {
  throw new Error("openDetail's declaration changed shape — the deep-link lift needs rewriting");
}

// THE SAVED-DRAFT EVENT (#957). gmail-connect.js tells the page a Write email draft was saved, and
// portal.js's handler re-reads the open drawer so "What has been done" gains its line. Lifted with
// its openDetail call pointed at the REAL one, so the re-read it asks for is a real GET of the
// drawer payload rather than a call into the no-op stub every action helper here uses.
const onGmailDraftSavedSrc = fnSrc("onGmailDraftSaved").replace(/\bopenDetail\(/g, "openDetailReal(");
if (!/openDetailReal\(/.test(onGmailDraftSavedSrc)) {
  throw new Error("onGmailDraftSaved no longer calls openDetail — the saved-draft lift needs rewriting");
}

// ── the DOM stub ─────────────────────────────────────────────────────────────
function makeDom() {
  const dom = {
    html: "",          // what was last written to #drawer
    parts: new Map(),  // every other innerHTML write, by element: the notify chips, the estimator
                       // select. Keyed and REPLACED rather than appended, or painting the chip
                       // strip twice (which is exactly what a tab switch back to Proposal does)
                       // would leave two of every chip in the bag and double every count.
    lookups: [],       // $() calls since the last #drawer paint
    paints: 0,
    focused: null,
    els: new Map(),
  };
  Object.defineProperty(dom, "extra",
    { get: () => Array.from(dom.parts.values()).join("") });
  const all = () => dom.html + dom.extra;

  // Every opening tag in the markup, with its attributes — so a stub element can carry the
  // data-* and href the renderer actually wrote. That matters more than it sounds: without it
  // `b.dataset.sec` is undefined inside applySecPanel and NO tab ever reads as selected, so the
  // aria contract of the strip would look broken while being fine, or fine while being broken.
  const OPEN = /<([a-zA-Z0-9]+)((?:\s+[-a-zA-Z0-9:_]+(?:="[^"]*")?)*)\s*\/?>/g;
  function tagsMatching(part) {
    const found = [];
    const src2 = all();
    OPEN.lastIndex = 0;
    let m;
    while ((m = OPEN.exec(src2))) {
      const attrs = {};
      const ar = /([-a-zA-Z0-9:_]+)(?:="([^"]*)")?/g;
      let a;
      while ((a = ar.exec(m[2] || ""))) attrs[a[1]] = a[2] === undefined ? "" : a[2];
      if (matchesTag(part, m[1], attrs)) found.push(attrs);
    }
    return found;
  }
  function matchesTag(part, tag, attrs) {
    if (part.startsWith(".")) return String(attrs.class || "").split(/\s+/).includes(part.slice(1));
    if (part.startsWith("#")) return attrs.id === part.slice(1);
    if (part.startsWith("[")) {
      const [k, v] = part.slice(1, -1).split("=");
      return v === undefined ? k in attrs : attrs[k] === v.replace(/^["']|["']$/g, "");
    }
    return tag.toLowerCase() === part.toLowerCase();
  }
  // No real ancestor test: a descendant selector is satisfied when each of its parts appears
  // somewhere. The drawer's selectors are ".dtabs .step" and ".dclose" over markup this file
  // renders itself, so the distinction cannot bite here — and it is written down rather than
  // discovered.
  const hasSimple = (part) => tagsMatching(part).length > 0;
  const parts = (sel) => sel.trim().split(/\s+/);

  function makeEl(key) {
    const classes = new Set();
    const el = {
      key,
      tagName: "DIV",
      dataset: {},
      style: {},
      attrs: {},
      listeners: {},
      textContent: "",
      value: "",
      href: "",
      disabled: false,
      hidden: false,
      tabIndex: 0,
      scrollTop: 0,
      scrollHeight: 0,
      clientHeight: 0,
      isContentEditable: false,
      _html: "",
      get innerHTML() { return this._html; },
      set innerHTML(v) {
        this._html = String(v);
        if (this.key === "#drawer") {
          dom.html = this._html;
          dom.parts.clear();
          dom.lookups.length = 0;   // a lookup only counts against the paint it is wiring
          dom.paints++;
          for (const k of Array.from(dom.els.keys())) if (k !== "#drawer") dom.els.delete(k);
        } else {
          dom.parts.set(this.key, this._html);
        }
      },
      classList: {
        add: (c) => classes.add(c),
        remove: (c) => classes.delete(c),
        contains: (c) => classes.has(c),
        toggle: (c, on) => { const v = on === undefined ? !classes.has(c) : !!on; v ? classes.add(c) : classes.delete(c); return v; },
      },
      cls: () => Array.from(classes),
      children: [],
      removed: false,
      appendChild(n) { this.children.push(n); if (n) n.parent = this; return n; },
      // The project workbook's download (wireScope, 2026-10-27): an <a download> appended to the
      // body, clicked, and taken out again. Counted, so "the file was saved" is read, not assumed.
      removeChild(n) { if (n) n.detached = true; return n; },
      click() { this.clicks = (this.clicks || 0) + 1; },
      remove() { this.removed = true; },
      addEventListener(t, f) { (this.listeners[t] = this.listeners[t] || []).push(f); },
      removeEventListener() {},
      setAttribute(k, v) { this.attrs[k] = String(v); },
      getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; },
      // Was missing until 2026-08-27, and attFailed's `removeAttribute("href")` had never run in
      // this harness because no scenario payload carried an attachment. It is the difference
      // between a failed tile that is dead and one that still navigates somewhere.
      removeAttribute(k) { delete this.attrs[k]; if (k === "href") this.href = ""; },
      focus() { dom.focused = this.key; },
      querySelector(sel) { return dom.query(sel); },
      querySelectorAll(sel) { return dom.queryAll(sel); },
      closest() { return null; },
      fire(t, ev) { return Promise.all((this.listeners[t] || []).map((f) => f(ev || { target: this }))); },
    };
    return el;
  }

  /** Copy the rendered attributes onto a stub, once, when it is first handed out. */
  function seed(el, attrs) {
    if (!attrs) return el;
    el.attrs = Object.assign({}, attrs);
    for (const k of Object.keys(attrs)) {
      if (k.startsWith("data-")) {
        el.dataset[k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = attrs[k];
      }
    }
    if (attrs.href) el.href = attrs.href;
    if (attrs.class) attrs.class.split(/\s+/).filter(Boolean).forEach((c) => el.classList.add(c));
    if ("disabled" in attrs) el.disabled = true;
    if (attrs.id) el.id = attrs.id;
    return el;
  }

  dom.el = (key, attrs) => {
    if (!dom.els.has(key)) dom.els.set(key, seed(makeEl(key), attrs));
    return dom.els.get(key);
  };
  // A node the page BUILT rather than one it rendered as markup. It is deliberately not parsed
  // back into the bag of markup: a created node is only ever reachable through the reference the
  // page holds, so what a test can honestly ask about it is where it was appended and what was
  // set on it — which is precisely the pair that regressed when the caption arrived.
  dom.made = [];
  dom.body = makeEl("body");
  dom.create = (tag) => {
    const el = makeEl("made:" + tag + ":" + dom.made.length);
    el.tagName = String(tag).toUpperCase();
    dom.made.push(el);
    return el;
  };
  dom.query = (sel) => {
    const p = parts(sel);
    if (!p.every(hasSimple)) return null;
    return dom.el(sel, tagsMatching(p[p.length - 1])[0]);
  };
  dom.queryAll = (sel) => {
    const p = parts(sel);
    if (!p.slice(0, -1).every(hasSimple)) return [];
    const hits = tagsMatching(p[p.length - 1]);
    return hits.map((attrs, i) => dom.el(sel + "#" + i, attrs));
  };
  dom.getElementById = (id) => {
    const hit = tagsMatching("#" + id)[0];
    const present = !!hit || id === "drawer" || id === "scrim";
    dom.lookups.push({ id, present });
    if (!present) return null;
    return dom.el(id === "drawer" ? "#drawer" : "#" + id, hit);
  };
  return dom;
}

// ── fixtures: the shapes production actually serves ──────────────────────────
// SYNTHETIC, and it has to be. The value here used to be a token that really existed in
// portal_proposals -- one of Hanz's own proposals, but a working bearer credential all the same,
// committed to a PUBLIC repository where anyone reading these tests could open that proposal,
// its pricing and its approval button with no login at all. It survived because it looked like a
// plausible fixture and nothing said otherwise. This one announces itself.
const URL_TOKEN = "NOT-A-REAL-TOKEN-0000000000000000";
const PORTAL_URL = "https://portal.wetreadwell.com/p/" + URL_TOKEN;

const BOARD_ROWS = [
  { proposal_id: "combo", project_name: "Combo Test", proposal_status: "approved",
    approved_total: 22763.0, assigned_estimator: "kyle@wetreadwell.com", unread: 0 },
  { proposal_id: "sent", project_name: "Maple Street Warehouse", proposal_status: "sent",
    approved_total: 41250.0, assigned_estimator: "will@wetreadwell.com", unread: 2 },
  { proposal_id: "bare", project_name: "Threadbare" },
  { proposal_id: "notsent", project_name: "Cedar Ridge Distribution Center", not_sent: true,
    bid_total: 88000.0, drafted_at: "2026-08-09T12:00:00Z", estimator_email: "kyle@wetreadwell.com",
    customer_email: "dave@cedarridge.com" },
  // Synthesised by _sent_unknown_rows while the portal is unreachable (2026-09-02): a bid that
  // definitely went out, with no portal state to describe what happened to it since. Carries no
  // proposal_status ON PURPOSE — stage() rests it on "Sent" — and no drafted_at, so it can never
  // be mistaken for a project nobody has sent.
  { proposal_id: "unknown", project_name: "Maple Street Warehouse", portal_unknown: true,
    bid_total: 41250.0, last_activity_at: "2026-09-01T12:00:00Z",
    assigned_estimator: "kyle@wetreadwell.com", customer_email: "buyer@maplest.com" },
  // The same, closed lost. We hold the close ourselves, so it survives the outage and the panel
  // has to say so — while chipsHtml deliberately does NOT draw the unknown chip on it.
  { proposal_id: "unknown-lost", project_name: "Old Mill Retrofit", portal_unknown: true,
    proposal_status: "closed_lost", followup_state: { closed_lost_reason: "price" },
    bid_total: 19000.0, last_activity_at: "2026-08-30T12:00:00Z" },
  // The Won-by-hand rows (2026-08-19). Separate from the four above so the click scenarios can
  // mutate them — the drawer patches the board row in place, which is the point — without changing
  // what every other scenario renders.
  { proposal_id: "wonsent", project_name: "Fairview Clinic", proposal_status: "sent" },
  { proposal_id: "marksent", project_name: "Northgate Fulfilment", proposal_status: "sent" },
  { proposal_id: "marknotsent", project_name: "Riverbend Logistics Hub", not_sent: true,
    bid_total: 41250.0, drafted_at: "2026-08-09T12:00:00Z", estimator_email: "kyle@wetreadwell.com" },
  { proposal_id: "paid", project_name: "Westport Retail Center", proposal_status: "approved" },
  // ── the view stamps (2026-08-20) ──
  // These live on the BOARD row and nowhere else: the portal's staff detail payload has no
  // viewed_at on `proposal` (checked against its own handler), so the drawer merges them off the
  // row exactly as it merges the won mark. Shaped after the real project Hanz was looking at:
  // sent 20:33, opened 20:36, and opened again the following afternoon.
  { proposal_id: "viewed", project_name: "Elmwood Cold Storage", proposal_status: "viewed",
    unread: 0, sent_at: "2026-08-18T20:33:55Z",
    viewed_at: "2026-08-18T20:36:04Z", last_viewed_at: "2026-08-19T14:02:00Z" },
  // Opened exactly once: first and last are the same stamp, so the card must NOT grow a "last
  // opened" footnote repeating the date beside it.
  { proposal_id: "viewedonce", project_name: "Brookfield Bakery", proposal_status: "viewed",
    unread: 0, viewed_at: "2026-08-18T20:36:04Z", last_viewed_at: "2026-08-18T20:36:04Z" },
  // Viewed AND the portal managed to write its own card — the post-2026-08-19 send. One bubble,
  // and it has to be the stored one, which names who opened it.
  { proposal_id: "viewedcard", project_name: "Ashford Plant", proposal_status: "viewed",
    unread: 0, viewed_at: "2026-08-18T20:36:04Z", last_viewed_at: "2026-08-19T14:02:00Z" },
  // Sent, and nobody has opened it. No stamps, no bubble.
  { proposal_id: "unviewed", project_name: "Larkspur Depot", proposal_status: "sent", unread: 0 },
  // Money in AND an unread message: the two top precedence rules against each other, which is the
  // only shape that can still prove the unread rule exists now that Chat is also the fallback.
  { proposal_id: "bothwait", project_name: "Halstead Cannery", proposal_status: "approved",
    unread: 2 },
  // ── the hold on a SENT bid (2026-08-21) ──
  // On the board as a live SENT row, which is half the claim: Hanz's rule is that a hold leaves the
  // card on the Active board, so nothing here may set proposal_status to closed_lost.
  { proposal_id: "held", project_name: "Nearman Creek", proposal_status: "sent",
    sent_at: "2026-08-10T12:00:00Z", assigned_estimator: "kyle@wetreadwell.com", unread: 0,
    followup_state: { enrolled: true, enabled: true, paused_until: "2026-12-21" } },
  // ── the redesign's two lists (2026-08-27) ──
  // Eight sends where the price moved once, one send, and a project sent before revisions existed:
  // the three shapes the Sent versions card has to answer for. And a thread carrying seven replaced
  // revisions plus a replaced invoice, which is the case the fold exists for.
  { proposal_id: "manyrevs", project_name: "Olathe Fire Station 4", proposal_status: "sent",
    sent_at: "2026-07-02T14:00:00Z", assigned_estimator: "kyle@wetreadwell.com", unread: 0,
    viewed_at: "2026-07-03T15:00:00Z", last_viewed_at: "2026-08-22T16:00:00Z" },
  { proposal_id: "onerev", project_name: "Gardner Transfer Station", proposal_status: "sent",
    sent_at: "2026-08-19T14:00:00Z", unread: 0 },
  { proposal_id: "norevs", project_name: "Shawnee Mission Annex", proposal_status: "sent",
    sent_at: "2026-05-01T14:00:00Z", unread: 0 },
  { proposal_id: "foldable", project_name: "Lenexa Cold Line", proposal_status: "sent",
    sent_at: "2026-07-02T14:00:00Z", unread: 0 },
  { proposal_id: "heldlost", project_name: "Cherrydale Annex", proposal_status: "closed_lost",
    sent_at: "2026-08-10T12:00:00Z", unread: 0,
    followup_state: { enrolled: true, enabled: true, paused_until: "2026-12-21",
                      closed_lost_reason: "different_gc", closed_at: "2026-08-21T12:00:00Z" } },
];

/** The drawer payload as /api/portal/proposal/<id> returns it. */
function payload(over) {
  return Object.assign({
    ok: true,
    proposal: {
      project_name: "Combo Test",
      customer_name: "HANZ URIEL A DE LA CRUZ",
      customer_email: "hdlcruz03@gmail.com",
      url: PORTAL_URL, token: URL_TOKEN,
      proposal_status: "approved",
      deposit_status: "requested",
      deposit_required: true,
      deposit_requested_at: "2026-08-11T15:04:00Z",
      contacts_status: "pending",
      assigned_estimator: "kyle@wetreadwell.com",
      followup_state: { enrolled: true, enabled: true },
    },
    approval: { name: "HANZ URIEL A DE LA CRUZ", title: "Owner", date: "2026-08-10",
                options: ["Polish", "Epoxy"], total: 22763.0,
                approver_email: "hdlcruz03@gmail.com" },
    deposit_ref: "TW-4821",
    messages: [
      { msg_type: "system", body: "Approved by HANZ URIEL A DE LA CRUZ — Polish, Epoxy",
        author_kind: "staff", created_at: "2026-08-10T18:00:00Z" },
      { msg_type: "text", body: "Can you start the week of the 24th?", author_kind: "customer",
        author_email: "hdlcruz03@gmail.com", created_at: "2026-08-11T14:00:00Z" },
      { msg_type: "deposit_request", body: "Your deposit invoice is attached.",
        author_kind: "staff", created_at: "2026-08-11T15:04:00Z",
        meta: { amount: 5690.75, invoice_no: "23.150-01", reference: "TW-4821" } },
    ],
    contacts: [
      { role: "primary", name: "Dave Smith", email: "dave@x.com", phone: "(913) 555-0134" },
      { role: "accounts_payable", name: "Ann Boyle", email: "ap@x.com" },
    ],
    deposits: [],
    recipients: ["hdlcruz03@gmail.com"],
    recipient_activity: [{ email: "hdlcruz03@gmail.com", name: "Hanz", viewed_at: "2026-08-10T12:00:00Z",
                           approved: true }],
    followups: [
      { kind: "auto_email", created_at: "2026-08-09T12:00:00Z", detail: { template: "not_viewed", audience: "customer" } },
      { kind: "staff_call", created_at: "2026-08-10T12:00:00Z", by: "kyle@wetreadwell.com",
        detail: { note: "Left a voicemail" } },
    ],
    next_invoice_no: "23.150-02",
  }, over || {});
}

const SCENARIOS = {
  // An approved proposal with a deposit invoice out: the shape in Hanz's screenshot.
  approved: { pid: "combo", data: payload() },
  // Two recipients, money submitted and unconfirmed, contacts in. Exercises the recipients card,
  // the deposit submission card (incl. the masked account number) and the Confirm-it tab state.
  submitted: {
    pid: "combo",
    data: payload({
      proposal: Object.assign(payload().proposal, { deposit_status: "submitted",
        contacts_status: "received", deposit_amount: 5690.75 }),
      deposits: [{ id: "dep-1", method: "ach", account_name: "Cedar Ridge LLC", account_type: "checking",
                   routing_masked: "••••0187", masked_ref: "••••8901",
                   bank_name: "Commerce", submitted_at: "2026-08-12T02:14:00Z",
                   submitted_by: "ap@x.com", note: "Sent this morning" },
                 { method: "check", check_number: "4471", account_name: "Cedar Ridge LLC",
                   submitted_at: "2026-08-12T03:00:00Z", masked_ref: "••••8901" }],
      recipient_activity: [
        { email: "hdlcruz03@gmail.com", name: "Hanz", viewed_at: "2026-08-10T12:00:00Z",
          view_count: 3, last_viewed_at: "2026-08-11T12:00:00Z", replied: true, approved: true },
        { email: "ap@x.com", name: "Ann Boyle", paid: true, followups: false }],
    }),
  },
  // Sent, nobody has approved: no approval card, unread messages, and a total that must NOT be
  // called "Approved" in the head.
  sent: {
    pid: "sent",
    data: payload({
      proposal: { project_name: "Maple Street Warehouse", customer_name: "", customer_email: "dave@x.com",
                  url: PORTAL_URL, token: URL_TOKEN, proposal_status: "sent", deposit_status: "pending",
                  contacts_status: "pending", followup_state: { enrolled: true, enabled: false } },
      approval: null, deposit_ref: null, contacts: [], deposits: [], recipient_activity: [],
      followups: [],
    }),
  },
  // Closed lost, no deposit wanted, and a payload stripped to almost nothing. This is the row
  // that catches a template assuming a field: a missing value must not print "undefined".
  //
  // Its url is a javascript: URL rather than an empty string, which does double duty. The panel
  // must fall back to "no customer link yet" (the same branch an absent url takes), and it must
  // never put that scheme in an href — esc() makes a value safe inside an attribute and says
  // nothing whatever about the scheme.
  // ── the "customer opened it" card, from the timestamps (2026-08-20) ──────────
  // Two ordinary messages STRADDLING the view, because where the card lands is half the claim:
  // Hanz asked for a bubble in the conversation, and a bubble pinned to the top or the bottom
  // regardless of its date is not part of the conversation.
  viewed: {
    pid: "viewed",
    data: payload({
      proposal: { project_name: "Elmwood Cold Storage", customer_name: "Dave Nunn",
                  customer_email: "dave@elmwood.com", url: PORTAL_URL, token: URL_TOKEN,
                  proposal_status: "viewed", deposit_status: "pending",
                  contacts_status: "pending", followup_state: { enrolled: true, enabled: true } },
      approval: null, contacts: [], deposits: [], recipient_activity: [], followups: [],
      messages: [
        { msg_type: "text", body: "Sending this over for the cold storage build.",
          author_kind: "staff", created_at: "2026-08-17T10:00:00Z" },
        { msg_type: "text", body: "Looks good, we will review it internally.",
          author_kind: "customer", author_email: "dave@elmwood.com",
          created_at: "2026-08-19T09:00:00Z" },
      ],
    }),
  },
  // Opened once. Same shape, one stamp.
  viewedOnce: {
    pid: "viewedonce",
    data: payload({
      proposal: { project_name: "Brookfield Bakery", customer_email: "ops@brookfield.com",
                  url: PORTAL_URL, token: URL_TOKEN, proposal_status: "viewed", deposit_status: "pending",
                  contacts_status: "pending", followup_state: { enrolled: true, enabled: true } },
      approval: null, contacts: [], deposits: [], recipient_activity: [], followups: [],
      messages: [{ msg_type: "text", body: "Proposal attached.", author_kind: "staff",
                   created_at: "2026-08-17T10:00:00Z" }],
    }),
  },
  // The portal DID write its own view card (a send after 2026-08-19). Exactly one bubble must
  // render, and it has to be this one — it names who opened it, which the stamps cannot.
  viewedStoredCard: {
    pid: "viewedcard",
    data: payload({
      proposal: { project_name: "Ashford Plant", customer_email: "dave@ashford.com",
                  url: PORTAL_URL, token: URL_TOKEN, proposal_status: "viewed", deposit_status: "pending",
                  contacts_status: "pending", followup_state: { enrolled: true, enabled: true } },
      approval: null, contacts: [], deposits: [], recipient_activity: [], followups: [],
      messages: [
        { msg_type: "text", body: "Proposal attached.", author_kind: "staff",
          created_at: "2026-08-17T10:00:00Z" },
        { msg_type: "system", body: "Dave opened the proposal.", author_kind: "staff",
          created_at: "2026-08-18T20:36:10Z", meta: { view: true, internal: true } },
      ],
    }),
  },
  // Sent, never opened. No stamps on the row, so no card at all.
  unviewed: {
    pid: "unviewed",
    data: payload({
      proposal: { project_name: "Larkspur Depot", customer_email: "ap@larkspur.com",
                  url: PORTAL_URL, token: URL_TOKEN, proposal_status: "sent", deposit_status: "pending",
                  contacts_status: "pending", followup_state: { enrolled: true, enabled: true } },
      approval: null, contacts: [], deposits: [], recipient_activity: [], followups: [],
      messages: [{ msg_type: "text", body: "Proposal attached.", author_kind: "staff",
                   created_at: "2026-08-17T10:00:00Z" }],
    }),
  },
  bare: {
    pid: "bare",
    data: { ok: true, proposal: { project_name: "Threadbare", customer_email: "",
                                  url: "javascript:alert(document.cookie)",
                                  proposal_status: "closed_lost", deposit_required: false,
                                  followup_state: { closed_lost_reason: "price" } } },
  },
};

// ── the page's collaborators, stubbed at the edges only ──────────────────────
const dom = makeDom();
const timers = [];                                // setTimeout, captured rather than scheduled
// The nine-person roster with only some of them on, which Hanz confirmed is deliberate, plus one
// override of each kind: `add` turns somebody on for this project alone and `mute` turns somebody
// off. Both directions matter — the effective state is the roster's answer OVERRIDDEN, and a
// mutation that reads only the roster or only the overrides passes if the fixture has one kind.
// One of the adds is the signed-in user, so the summary line's "including you" branch runs.
const NOTIFY = {
  ok: true,
  roster: ["dane", "greg", "hanz", "kyle", "kylene", "marisol", "rj", "tyler", "will"]
    .map((n, i) => ({ email: n + "@wetreadwell.com", enabled: i % 3 === 0 })),
  overrides: [{ email: "will@wetreadwell.com", mode: "add" },
              { email: "hanz@wetreadwell.com", mode: "add" },
              { email: "kyle@wetreadwell.com", mode: "mute" }],
};
// Every request the drawer makes, recorded. WHICH endpoint a button posts to is a behavioural claim
// no source read settles — the won control has to reach the DRAFT route even on a sent project,
// because the portal has no column for the mark — and `fails` lets one scenario prove that a refused
// write does not leave the rep looking at a panel claiming it saved.
const net = { requests: [], fails: false };
// The reveal route's answer, controllable per test independently of the general `net.fails` --
// a scenario proving the refused-reveal error message must not also break every OTHER request
// the same drawer makes on the same paint (the estimator picker, the notify chips, ...).
const revealStub = { fails: false, forbid: false };
const isRevealPost = (p, init) =>
  !!(init && init.method === "POST") && /^\/api\/portal\/deposit\/[^/]+\/reveal$/.test(p);
// THE SENT VERSIONS, per project, as /api/draft/<id>/revisions serves them: newest first, which is
// the order the real route returns and the order paintRevisions' "same price as the one before"
// test depends on. Shaped after the bid this redesign was measured against: eight sends where the
// price moved exactly once, which is the case the old card spent 456px on and the fold spends one
// line on. `norevs` is the project sent before revisions existed, and every other pid falls through
// to the same empty answer it always gave.
const REVISIONS = {
  manyrevs: [
    { revision_no: 8, created_at: "2026-08-19T14:00:00Z", created_by: "kyle@wetreadwell.com",
      total: 90885, has_documents: true },
    { revision_no: 7, created_at: "2026-08-14T14:00:00Z", created_by: "kyle@wetreadwell.com",
      total: 90885, has_documents: true },
    { revision_no: 6, created_at: "2026-08-04T14:00:00Z", created_by: "kyle@wetreadwell.com",
      total: 90885, has_documents: true },
    { revision_no: 5, created_at: "2026-07-28T14:00:00Z", created_by: "will@wetreadwell.com",
      total: 90885, has_documents: true },
    { revision_no: 4, created_at: "2026-07-21T14:00:00Z", created_by: "will@wetreadwell.com",
      total: 84200, has_documents: true },
    { revision_no: 3, created_at: "2026-07-15T14:00:00Z", created_by: "will@wetreadwell.com",
      total: 84200, has_documents: true },
    { revision_no: 2, created_at: "2026-07-09T14:00:00Z", created_by: "will@wetreadwell.com",
      total: 84200, has_documents: true },
    { revision_no: 1, created_at: "2026-07-02T14:00:00Z", created_by: "will@wetreadwell.com",
      total: 84200, has_documents: true },
  ],
  onerev: [{ revision_no: 1, created_at: "2026-08-19T14:00:00Z",
             created_by: "kyle@wetreadwell.com", total: 41250, has_documents: true }],
  norevs: [],
};
const revisionsFor = (path) => {
  const m = /^\/api\/draft\/([^/]+)\/revisions$/.exec(path);
  return m ? { revisions: REVISIONS[m[1]] || [] } : null;
};
// The drawer payload the lifted openDetail is served, set by the deep-link scenario. Only the
// bare detail GET reads it — every other path keeps the generic {ok:true} below, or a deposit
// request would answer with a whole proposal.
const detailFetch = { pid: null, data: null };
const isDetailGet = (p, init) =>
  !(init && init.method) && /^\/api\/portal\/proposal\/[^/]+$/.test(p);
// An attachment fetch, which is the ONE request in this drawer that wants bytes back rather than
// JSON. Answerable both ways: until this existed the generic {ok:true} below had no .blob(), so
// `await r.blob()` threw and hydrateAtts took its FAILURE branch on every call — the success path
// had never run in this harness while it reported the feature green.
const isFileGet = (p) => /\/file\/[^/]+$/.test(p);
const files = { fails: false };
// The follow-up TASK routes (remind mode, 2026-10-23), answerable per route with a real status, so
// a 409 can be told from a 502 and a 200 carrying `warnings` from a plain one. A list of
// [pattern, {status, body}], first match wins; empty means the generic answer below.
const fuNet = { answers: [] };
const fuAnswerFor = (p) => {
  for (const [re, ans] of fuNet.answers) if (re.test(p)) return ans;
  return null;
};
const api = (p, init) => {
  net.requests.push({ path: p, method: (init && init.method) || "GET",
                      body: init && init.body ? JSON.parse(init.body) : null });
  const fa = fuAnswerFor(p);
  if (fa) {
    return Promise.resolve({ ok: fa.status < 400, status: fa.status,
                             json: () => Promise.resolve(JSON.parse(JSON.stringify(fa.body))) });
  }
  if (isDetailGet(p, init) && detailFetch.data) {
    return Promise.resolve({ ok: true, status: 200,
                             json: () => Promise.resolve(detailFetch.data) });
  }
  if (isFileGet(p)) {
    return Promise.resolve(files.fails
      ? { ok: false, status: 404, json: () => Promise.resolve({ error: "gone" }) }
      : { ok: true, status: 200, blob: () => Promise.resolve({ size: 4, type: "image/png" }) });
  }
  if (isRevealPost(p, init)) {
    // The server's answer to somebody whose "See full bank numbers" was taken away while their
    // drawer stayed open (#981): the button was drawn, the route now refuses.
    if (revealStub.forbid) {
      return Promise.resolve({ ok: false, status: 403, json: () => Promise.resolve(
        { detail: "Only billing and the admin can see full bank numbers." }) });
    }
    return Promise.resolve(revealStub.fails
      ? { ok: false, status: 502, json: () => Promise.resolve({ error: "portal unreachable" }) }
      : { ok: true, status: 200,
          json: () => Promise.resolve({ ok: true, routing_number: "101000187",
                                        account_number: "12345678901", account_type: "checking" }) });
  }
  if (net.fails) {
    return Promise.resolve({ ok: false, status: 500,
                             json: () => Promise.resolve({ error: "postgrest down" }) });
  }
  const revs = revisionsFor(p);
  return Promise.resolve({
    ok: true,
    json: () => Promise.resolve(p.includes("notify-overrides") ? NOTIFY
      : p.includes("estimators") ? { estimators: [{ email: "kyle@wetreadwell.com", name: "Kyle" }] }
      : revs ? revs
      : { ok: true }),
  });
};
// TW.confirmDanger, ANSWERABLE and recorded. It used to be hardwired to `false`, which was enough
// while every caller of it in this drawer was a pause or a delete that the scenarios only needed to
// NOT happen. The automation switch changed that on 2026-08-21: on a paused project it now asks
// before it lifts the pause, so both answers are behaviour — no posts nothing, yes posts the toggle
// — and the wording of the ask is the thing that has to name what is being cleared. Default stays
// false so every scenario written before this keeps the answer it was written against.
const danger = { answer: false, calls: [] };
const TW = {
  fmtBizDate: (v) => (v ? String(v).slice(0, 10) : ""),
  fmtBizDay: (v) => String(v || ""),
  fmtBizDateTime: (v) => String(v || "").replace("T", " ").slice(0, 16),
  bizToday: () => "2026-08-13",
  confirmDanger: (o) => { danger.calls.push(o || {}); return Promise.resolve(danger.answer); },
};
// Where the page tried to navigate. The drawer's "Open the files" and "Info sheet" buttons are
// <button>s that call window.location.assign, so the URL they send is only visible by firing the
// click the renderer wired — an href assertion would prove nothing about a button.
const nav = [];
// The signed-in user, MUTABLE. Two controls read a role off it: the notify chips (which lock for
// anybody who is not an admin) and, since 2026-08-24, the Delete project section, which renders
// nothing at all for a non-admin. Hiding it is only half that claim and the endpoint refusing is
// the other, so this has to be answerable both ways rather than pinned to "admin". Every scenario
// written before it existed sees admin, which is what they were written against.
const me = { email: "hanz@wetreadwell.com", role: "admin" };
const windowStub = { TW, TWAuth: { user: () => Object.assign({}, me) },
                     location: { assign: (u) => nav.push(String(u)) } };
// The query string, for the lifted openDetail's ?sec= deep link. Mutated per scenario.
const locationStub = { search: "", assign: (u) => nav.push(String(u)) };

// Object URLs minted and revoked, so the per-id cache can be checked from outside ATT_URLS.
const minted = [];
const revoked = [];

const injected = [
  ["C", C],
  ...destructured,
  ["document", { getElementById: dom.getElementById, querySelector: dom.query,
                 querySelectorAll: dom.queryAll, addEventListener() {}, activeElement: null,
                 // hydrateAtts builds the <img> itself, once it has bytes — the whole reason the
                 // markup ships without a src. A created node is NOT in dom.html (nothing parses
                 // it back into the bag of markup), so what it proves is where the node was put
                 // and what was set on it, which is exactly what regressed.
                 createElement: (tag) => dom.create(tag), body: dom.body }],
  // No createObjectURL in Node, and portal.js never calls `new URL(...)`, so a two-method stub is
  // the whole surface. Recorded, because "was an object URL minted for this id" is how the
  // per-id cache is checked without reaching into ATT_URLS.
  ["URL", { createObjectURL: (b) => { minted.push(b); return "blob:att-" + minted.length; },
            revokeObjectURL: (u) => { revoked.push(u); } }],
  ["window", windowStub],
  ["location", locationStub],
  ["TW", TW],
  // No `navigator`. The only reader was copyPortalLink, and binding a stub for a global nothing
  // touches is how a harness starts testing its own furniture.
  ["api", api],
  ["setTimeout", (f, ms) => { timers.push({ f, ms }); return timers.length; }],
  ["requestAnimationFrame", (f) => f()],            // synchronous, so the scroll logic runs
  ["closeDrawer", () => {}],
  ["openDetail", () => Promise.resolve()],
  ["load", () => Promise.resolve()],
  ["loadEstimators", () => Promise.resolve([{ email: "kyle@wetreadwell.com", name: "Kyle" }])],
  ["editInvoiceDialog", () => Promise.resolve(null)],
  // The close-out dialog. ANSWERABLE, not hardwired: the answer decides which of the two
  // outcomes the sent drawer sends (six of Kyle's reasons close the bid, two put it on hold), so a
  // stub with one answer would leave one whole branch of the handler unexercised. The dialog's own
  // markup and its required comment are close-out-harness.js's subject; what this file drives is
  // what the drawer DOES with an answer. Every call is recorded, so "it asked before posting" is
  // an assertion rather than a hope.
  ["closeOutDialog", (p, opts) => { dlg.calls.push({ name: p && p.project_name, opts: opts || null });
                                    return Promise.resolve(dlg.answer); }],
  // The bring-back prompt. Answerable for the same reason, and defaulting to YES so the scenarios
  // that were written before it existed still press through their buttons — the ones about the
  // prompt itself set it to no. `calls` carries the row it was asked about, which is what proves
  // the prompt names the right project.
  // `extra` is recorded as well as the row, because the second argument is the only difference
  // between the prompt for a closed bid and the prompt for a held one: it is the sentence that
  // names the hold as the thing coming off. The prompt's own wording is not-sent-lost-harness's
  // subject (it lifts the real confirmBringBack); what this file drives is what each caller ASKS.
  // `undoing` too (2026-10-28): which mark the undo takes off decides whether the prompt may say
  // the follow-up emails start again.
  ["confirmBringBack", (p, extra, undoing) => { prompt.calls.push({ name: p && p.project_name,
                                                          extra: extra === undefined ? null : extra,
                                                          undoing: undoing === undefined ? null : undoing });
                                       return Promise.resolve(prompt.answer); }],
  // HOLD_MONTHS is a module const the sent drawer's close-out handler reads. Bound by NAME off
  // portal.js rather than typed here, so a change to the number cannot make this harness test a
  // different feature than the page ships.
  ["HOLD_MONTHS", HOLD_MONTHS],
];

const body = `"use strict";
  ${LET_NAMES.map((n) => declSrc("let", n)).join("\n")}
  ${CONST_NAMES.map((n) => declSrc("const", n)).join("\n")}
  ${FN_NAMES.map(fnSrc).join("\n")}
  ${openDetailRealSrc}
  ${onGmailDraftSavedSrc}
  return {
    // The page's answer to gmail-connect.js's saved-draft event, as the document hands it over.
    gmailDraftSaved: (e) => onGmailDraftSaved(e),
    renderDetail, renderNotSent, renderPortalUnknown, focusSection,
    // One card in isolation, for the masking-tolerance checks below (a legacy raw number, a row
    // with nothing to reveal at all) that do not need a whole drawer paint to prove.
    depositHtml: (x, i) => depositHtml(x, i),
    // The real entry point, under its lifted name: the ?sec= deep link and the per-project
    // ACTIVE_SEC reset live in it.
    openDetail: openDetailReal,
    // defaultSection, driven directly. The precedence above the fallback is four conditions over
    // three fields, and since the fallback became "chat" a test that only reads the tab a drawer
    // opened on can no longer tell "unread won" from "nothing matched" — so the rules are
    // exercised one at a time, with the sticky value set explicitly.
    // The thread is the fourth argument on purpose: the resting tab now depends on whether there
    // is a conversation to land on, so a caller that leaves it out is asking "and what about a
    // project with nothing in its thread?" rather than accidentally testing a default.
    // NB no backticks in this comment either: it is inside a template literal.
    route: (p, unread, sticky, thread) => {
      ACTIVE_SEC = sticky || null;
      return defaultSection(p, unread, thread);
    },
    withViewCard: (msgs, p) => withViewCard(msgs, p),
    setBoard: (v) => { ALL = v; },
    open: (pid) => { CUR_PID = pid; ACTIVE_SEC = null; DRAWER_SIG = ""; },
    // DEEPLINK_USED is a page-LIFETIME latch, which is correct in the browser (one navigation, one
    // deep link) and makes a second ?sec= scenario impossible to run in one process. Reset is the
    // only honest way to drive the query-string gate twice: the alternative was a scenario that set
    // location.search and then called renderDetail, which never reads it, and proved nothing at all
    // while claiming to cover the whitelist.
    resetDeepLink: () => { DEEPLINK_USED = false; },
    eligible: () => Array.from(SEC_ELIGIBLE),
    activeSec: () => ACTIVE_SEC,
    secTabs: () => SEC_TABS,
    allSecCards: () => ALL_SEC_CARDS,
    // Drive eligibility DIRECTLY, so a card can be present in the markup and still not eligible.
    // Every payload produces markup and eligibility together (an ineligible card renders as "" and
    // the DOM stub never creates an element for it), so no payload can put the two halves of
    // applySecPanel's condition in disagreement, and the SEC_ELIGIBLE half went unpinned: an
    // adversarial review deleted that half of the toggle and the whole suite stayed green.
    // NB no backticks in this string — it is inside a template literal.
    setEligible: (id, on) => setSecEligible(id, on),
    // openDetail is stubbed in this harness, and it is what fills DETAIL_CACHE in the browser
    // (before it ever renders). The won control's repaint on a SENT project reads the cache back,
    // so a scenario has to stand in for that one line or it would be testing the stub.
    cache: (pid, data) => { DETAIL_CACHE[pid] = data; },
    // The board row a renderer merged from, read back out of the module: the won mark lives on it
    // and nowhere else on the client (see the merge at the top of renderDetail).
    row: (pid) => ALL.filter((x) => x.proposal_id === pid)[0] || null,
    sig: () => DRAWER_SIG,
  };`;

// The REAL closeDrawer (and remaskDeposits, the one helper it calls), run against this same DOM
// stub. The injected closeDrawer above stays a no-op for the scenarios that only need the drawer
// to be closable; this one is what the reveal-then-close scenario drives.
const closeReal = new Function("$", "syncScrim", "markDrawerInUrl", "CUR_PID", "ACTIVE_SEC",
  "DRAWER_SIG", fnSrc("remaskDeposits") + "\n" + fnSrc("closeDrawer") + "\nreturn closeDrawer;")(
  (id) => dom.getElementById(id), () => {}, () => {}, null, null, "");
const page = new Function(...injected.map(([n]) => n), body)(...injected.map(([, v]) => v));
page.setBoard(BOARD_ROWS);

// ── run ──────────────────────────────────────────────────────────────────────
// secMap, not just the tab names: the python side needs to know which cards BELONG to a tab to
// assert that a tab shows those and only those. Read out of the running module, so it is the map
// applySecPanel actually consulted rather than a copy that can drift.
const out = { imported: destructured.map(([n]) => n), tabs: Object.keys(page.secTabs()),
  // The sent drawer's card ids. applySecPanel looks up every one of them to decide what to
  // hide and tolerates absence by design, so a panel that does not render them is not
  // "wiring an id it never rendered" — the not-sent test subtracts these.
  allSecCards: page.allSecCards(),
              secMap: page.secTabs(),
              scenarios: {}, notSent: {}, won: {}, closeOut: {}, hold: {},
              errors: {} };

/** What one tab looks like once focusSection has switched to it: which cards are on screen,
 *  which panel is, and which step reads as selected. Read off the classList the real
 *  applySecPanel toggled, not guessed from the markup. */
/** Which tab panels are on screen right now, read off the classList applySecPanel toggled.
 *  Separate from tabState because tabState CLICKS a tab first, and the deep-link scenarios need to
 *  see where a drawer landed on its own. */
function visiblePanels() {
  return Object.keys(page.secTabs()).filter((k) => {
    const el = dom.els.get("#dpanel-" + k);
    return el && !el.classList.contains("hidden");
  });
}

function tabState(sec) {
  page.focusSection(sec);
  const shown = [];
  for (const id of Object.values(page.secTabs()).flat()) {
    const el = dom.els.get("#" + id);
    if (el && !el.classList.contains("hidden")) shown.push(id);
  }
  const panels = Object.keys(page.secTabs())
    .filter((k) => { const el = dom.els.get("#dpanel-" + k); return el && !el.classList.contains("hidden"); });
  const steps = dom.queryAll(".dtabs .step")
    .filter((b) => b.getAttribute("aria-selected") === "true").length;
  return { shown, panels, selectedSteps: steps, focused: dom.focused };
}

async function tick() { await new Promise((r) => setImmediate(r)); }

async function runScenario(name, s) {
  page.open(s.pid);
  dom.paints = 0;
  page.renderDetail(s.pid, s.data);
  const firstPaints = dom.paints;
  const html = dom.html;
  const lookups = dom.lookups.slice();
  // BEFORE the tab walk below moves it. defaultSection answers "why is this drawer open?", and
  // ACTIVE_SEC is sticky within an open on purpose, so reading it after focusSection would only
  // ever report the last tab this harness clicked.
  const openedOn = page.activeSec();
  // Chips and the estimator select land on a microtask (both are fetches). Let them.
  await tick();
  await tick();
  // The masked bank numbers, revealed and re-masked through the real handler and the reveal
  // route it now depends on. Bank numbers are the one thing in this drawer that must not be in
  // the markup until a human asks, and now that asking means a network call, the request itself
  // is worth capturing too.
  const reveal = await (async () => {
    const b = dom.queryAll(".dep-show")[0];
    if (!b) return null;
    const acctCell = dom.query("#dep-acct-0");
    const rtgCell = dom.query("#dep-rtg-0");
    // Not .textContent: this stub's markup parser only reads opening-tag attributes, never the
    // text a real browser would show between the tags, so a freshly-seeded cell's .textContent is
    // always "" until something assigns it. data-masked carries the same value the visible text
    // does (depositHtml writes both from the one masked string) and is a faithful stand-in.
    const maskedBefore = { acct: acctCell.dataset.masked, rtg: rtgCell.dataset.masked };
    const before = net.requests.length;
    await b.fire("click");                 // Show
    await tick(); await tick();
    const shown = { acct: acctCell.textContent, rtg: rtgCell.textContent };
    const request = net.requests.slice(before).find((r) => /\/reveal$/.test(r.path)) || null;
    await b.fire("click");                 // Hide -- no network call, just re-masks
    // label/pressed read AFTER Hide, not after Show: what this proves is that the control
    // actually goes back to its resting state, not just that Show turned it into "Hide" once.
    const label = b.textContent, pressed = b.getAttribute("aria-pressed");
    return { inMarkup: /12345678901/.test(html) || /101000187/.test(html),
             maskedBefore, shown, label, pressed, request,
             remasked: { acct: acctCell.textContent, rtg: rtgCell.textContent } };
  })();
  // REVEAL, THEN CLOSE. The drawer is hidden, not destroyed, so a revealed number has to be
  // taken back out on close. Every node that ever held text is scanned, not just the two cells.
  const revealClose = await (async () => {
    const b = dom.queryAll(".dep-show")[0];
    if (!b) return null;
    await b.fire("click");                 // Show
    await tick(); await tick();
    const full = /12345678901|101000187/;
    const leaks = () => Array.from(dom.els.values()).filter((e) => full.test(e.textContent)).length;
    const during = leaks();
    closeReal();
    return { during, after: leaks(), label: b.textContent, pressed: b.getAttribute("aria-pressed"),
             acct: dom.query("#dep-acct-0").textContent, markup: full.test(dom.html + dom.extra) };
  })();
  const tabs = {};
  for (const sec of Object.keys(page.secTabs())) tabs[sec] = tabState(sec);
  // AFTER the walk, because the chips deliberately load only while the Proposal tab is on screen
  // ("so replying to a customer no longer costs a round-trip") — a drawer that opens on Chat has
  // no chips yet, and reading them before the walk reported an empty strip on three of four
  // fixtures. dom.extra survives a tab switch; only a drawer repaint clears it.
  await tick();
  const chips = dom.queryAll(".nt-chip");
  const notify = {
    count: chips.length,
    on: chips.filter((c) => c.classList.contains("on")).length,
    locked: chips.filter((c) => c.disabled).length,
    summary: (dom.els.get("#nt-count") || {}).textContent || "",
  };
  // Everything written into a node OTHER than the drawer, captured here rather than at the end:
  // the repaint checks below deliberately paint the drawer again, and that clears these. Leaving
  // it to the end reported an empty string, which quietly stopped the class-coverage assertion in
  // test_drawer_renders.py from ever seeing a chip.
  const written = dom.extra;
  // THE GUARD, EXECUTED. A second identical render must not touch the DOM: this is the
  // difference between the 12s poll being invisible and the drawer blinking four times a
  // minute, which is what Hanz reported on 2026-08-08.
  const before = dom.paints;
  page.renderDetail(s.pid, s.data);
  const repainted = dom.paints > before;
  // And a CHANGED payload must repaint, or the guard is just a freeze.
  const moved = JSON.parse(JSON.stringify(s.data));
  moved.proposal.contacts_status = "received";
  moved.proposal.project_name = String(moved.proposal.project_name || "") + " (renamed)";
  page.renderDetail(s.pid, moved);
  const repaintedOnChange = dom.paints > before + (repainted ? 1 : 0);

  return {
    paints: firstPaints,
    chars: html.length,
    html,
    written,
    eligible: page.eligible(),
    openedOn,
    notify,
    reveal,
    revealClose,
    lookups,
    missing: lookups.filter((l) => !l.present).map((l) => l.id),
    tabs,
    repaintedOnIdenticalPayload: repainted,
    repaintedOnChange,
  };
}

(async () => {
  for (const [name, s] of Object.entries(SCENARIOS)) {
    try {
      out.scenarios[name] = await runScenario(name, s);
    } catch (e) {
      out.errors[name] = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
    }
  }

  // ── the bank numbers: masking tolerance, a real re-render, and a refused reveal ────────────
  // The routine reveal/re-mask cycle is proven above as part of the "submitted" scenario. What is
  // left: a legacy row and a numberless row render the way requirement 1 asks (isolated
  // depositHtml calls, no full drawer needed), a Show press after a GENUINE repaint (not the
  // identical-payload guard, which skips the repaint and leaves the same button in place) calls
  // the reveal route again instead of replaying the first answer, and a refused call leaves the
  // masked numbers exactly as they were and says so in words rather than doing nothing.
  try {
    out.depositMasking = {
      // A row that still carries the FULL numbers (an older cached payload, from before the
      // portal stopped selecting them). It must never reach the DOM unmasked, but it does still
      // get a Show button, because the id is there to reveal against.
      legacy: page.depositHtml({ id: "dep-legacy", method: "ach", account_name: "Old Co",
                                  routing_number: "101000187", account_number: "12345678901" }, 9),
      // Nothing to reveal at all -- no Show button, because there is nothing behind it.
      none: page.depositHtml({ id: "dep-none", method: "ach", account_name: "No Numbers Co" }, 9),
      // The current shape: masked fields only, straight through.
      masked: page.depositHtml({ id: "dep-1", method: "ach", account_name: "Cedar Ridge LLC",
                                  routing_masked: "••••0187", masked_ref: "••••8901" }, 9),
    };
    // #981: the same masked card as each kind of signed-in person sees it. `me` is what
    // TWAuth.user() answers; it is put back afterwards so every later scenario is still the admin.
    {
      const row = { id: "dep-1", method: "ach", account_name: "Cedar Ridge LLC",
                    routing_masked: "••••0187", masked_ref: "••••8901" };
      const was = { role: me.role, had: "grants" in me, grants: me.grants };
      const as = (role, grants) => {
        me.role = role;
        if (grants) me.grants = grants; else delete me.grants;
        return page.depositHtml(row, 9);
      };
      out.depositMasking.memberNoGrant = as("user", null);
      out.depositMasking.memberOtherGrants = as("user", ["/portal.html", "/library.html"]);
      out.depositMasking.memberGranted = as("user", ["bank_numbers"]);
      out.depositMasking.superAdmin = as("super_admin", null);
      me.role = was.role;
      if (was.had) me.grants = was.grants; else delete me.grants;
    }

    const s = SCENARIOS.submitted;
    page.open(s.pid);
    dom.paints = 0;
    page.renderDetail(s.pid, s.data);

    // A real repaint: a field the signature covers has to move, or depositHtml never runs again
    // and the "same button" would prove nothing about a re-render.
    const moved = JSON.parse(JSON.stringify(s.data));
    moved.proposal.contacts_status = "received";
    moved.proposal.project_name = String(moved.proposal.project_name || "") + " (renamed)";
    page.renderDetail(s.pid, moved);

    const before = net.requests.length;
    const b = dom.queryAll(".dep-show")[0];
    await b.fire("click");
    await tick(); await tick();
    const secondRequest = net.requests.slice(before).find((r) => /\/reveal$/.test(r.path)) || null;
    const acctAfterRerenderShow = dom.query("#dep-acct-0").textContent;

    // A THIRD, further-changed payload so the error case starts from its own fresh, masked card
    // rather than the already-revealed one the check above just left behind.
    const movedAgain = JSON.parse(JSON.stringify(s.data));
    movedAgain.proposal.contacts_status = "pending";
    movedAgain.proposal.project_name = String(movedAgain.proposal.project_name || "") + " (renamed again)";
    page.renderDetail(s.pid, movedAgain);
    const acctCell = dom.query("#dep-acct-0");
    const rtgCell = dom.query("#dep-rtg-0");
    const errCell = dom.query("#dep-err-0");
    // Same reason as maskedBefore above: read the mask off data-masked, not .textContent.
    const maskedBeforeError = { acct: acctCell.dataset.masked, rtg: rtgCell.dataset.masked };
    const errHiddenBefore = errCell.classList.contains("hidden");
    revealStub.fails = true;
    const b3 = dom.queryAll(".dep-show")[0];
    await b3.fire("click");
    await tick(); await tick();
    revealStub.fails = false;

    // Refused by the server (#981): a fourth payload, so this starts from a fresh masked card too.
    const movedForbid = JSON.parse(JSON.stringify(s.data));
    movedForbid.proposal.contacts_status = "received";
    movedForbid.proposal.project_name = String(movedForbid.proposal.project_name || "") + " (renamed thrice)";
    page.renderDetail(s.pid, movedForbid);
    revealStub.forbid = true;
    const b4 = dom.queryAll(".dep-show")[0];
    await b4.fire("click");
    await tick(); await tick();
    revealStub.forbid = false;
    const forbidden = { errText: dom.query("#dep-err-0").textContent,
                        errHidden: dom.query("#dep-err-0").classList.contains("hidden"),
                        acct: dom.query("#dep-acct-0").textContent,
                        masked: dom.query("#dep-acct-0").dataset.masked,
                        label: b4.textContent };

    out.depositReveal = {
      forbidden,
      secondRequest, acctAfterRerenderShow,
      error: { maskedBeforeError, errHiddenBefore,
               masked: { acct: acctCell.dataset.masked, rtg: rtgCell.dataset.masked },
               errText: errCell.textContent, errHidden: errCell.classList.contains("hidden"),
               label: b3.textContent, pressed: b3.getAttribute("aria-pressed"),
               disabled: b3.disabled },
    };
  } catch (e) {
    out.errors.depositReveal = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
  }

  // ── the not-sent panel ─────────────────────────────────────────────────────
  try {
    page.open("notsent");
    dom.paints = 0;
    const row = BOARD_ROWS.find((r) => r.proposal_id === "notsent");
    page.renderNotSent("notsent", row);
    const html = dom.html;
    const before = dom.paints;
    page.renderNotSent("notsent", row);
    out.notSent = { html, chars: html.length, paints: before,
                    // WHICH tab this drawer landed on. It hard-codes its own landing tab (there is
                    // no portal payload for defaultSection to read), so it is the half of "Chat
                    // opens first" that the sent scenarios cannot speak for.
                    openedOn: page.activeSec(),
                    repaintedOnIdenticalPayload: dom.paints > before,
                    missing: dom.lookups.filter((l) => !l.present).map((l) => l.id) };
    // ── the eligibility half of applySecPanel, which no payload can reach ──────
    // A card present in the markup but NOT eligible. Impossible to produce from a payload, because
    // an ineligible card renders as "" — so this drives setSecEligible directly, which is the only
    // way to put SEC_TABS and SEC_ELIGIBLE in disagreement and see which one applySecPanel obeys.
    const rich = SCENARIOS.submitted;
    page.open(rich.pid);
    page.renderDetail(rich.pid, rich.data);
    const everything = page.eligible();
    const withheld = "dsec-notify";                  // on the Proposal tab in every arrangement
    page.setEligible(withheld, false);               // markup stays, eligibility goes
    page.focusSection("proposal");
    const el = dom.els.get("#" + withheld);
    out.eligibilityHalf = {
      cardIsInTheMarkup: !!el,
      wasEligibleBefore: everything.indexOf(withheld) >= 0,
      hiddenWhenNotEligible: !!(el && el.classList.contains("hidden")),
      // The others on that tab must still be on screen, or this proves nothing except that
      // something broke.
      siblingsStillShown: Object.values(page.secTabs()).flat()
        .filter((id) => id !== withheld && page.secTabs().proposal.indexOf(id) >= 0)
        .filter((id) => { const e2 = dom.els.get("#" + id); return e2 && !e2.classList.contains("hidden"); }),
    };
  } catch (e) {
    out.errors.notSent = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
  }

  // ── the drawer for a row the portal cannot be asked about ──────────────────
  // Driven through the REAL openDetail rather than by calling renderPortalUnknown directly,
  // because the claim under test is the ROUTE: during an outage every card on the board is one of
  // these, and openDetail's default path is a portal fetch that will not answer. A test that
  // called the renderer by hand would prove the panel renders while leaving the branch that
  // reaches it unexecuted — which is how a renderer nobody can get to ships green.
  //
  // Two rows: an ordinary one, and a LOST one, because _sent_unknown_rows mirrors the portal's
  // closed_lost shape from our own draft. The lost row is the one that proves the chip and the
  // panel disagree on purpose (chipsHtml suppresses the unknown chip on a dead deal; this panel
  // still has to say the customer side is unavailable).
  try {
    page.open("unknown");
    dom.paints = 0;
    net.requests.length = 0;
    await page.openDetail("unknown");
    const html = dom.html;
    const requests = net.requests.slice();
    const before = dom.paints;
    await page.openDetail("unknown");
    // MEASURED HERE, before the lost row is rendered below. Read after it, this flag was True on a
    // guard that works perfectly — the second drawer's own paint. A dedupe assertion has to be
    // taken between the two renders it is about and nowhere else.
    const repainted = dom.paints > before;
    const openedOn = page.activeSec();
    const missing = dom.lookups.filter((l) => !l.present).map((l) => l.id);
    page.open("unknown-lost");
    await page.openDetail("unknown-lost");
    out.portalUnknown = {
      html, chars: html.length,
      openedOn: openedOn,
      repaintedOnIdenticalPayload: repainted,
      // The whole reason this route exists: not one request may leave the page. The default path
      // is GET /api/portal/proposal/<id>, which during an outage is a 20s wait ending in an error
      // box — on every card.
      requests: requests,
      lostHtml: dom.html,
      missing: missing,
    };
  } catch (e) {
    out.errors.portalUnknown = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
  }

  // ── the customer's link, and the fact that there no longer is one ──────────
  // The clipboard scenarios that used to live here went with the controls on 2026-08-26: no
  // anchor, no copy button, no navigator. What replaced them is the strongest claim this harness
  // makes about the token, and it is asserted on the RENDERED markup rather than by driving a
  // handler, because the whole point is that no handler exists. See
  // test_drawer_renders.py::test_the_customer_token_reaches_the_drawer_nowhere_at_all, which
  // counts the token across every scenario's html and requires zero.

  // ── marking a project won, by hand, in BOTH drawers ────────────────────────
  // Hanz, 2026-08-19: "Is there any way to also mark as won for now other than after the deposit has
  // been received". Everything asserted here is behavioural: which route the button posts to, that
  // the panel it repaints into offers the undo, that the mark survives on the board row the next
  // poll will render from, and that a refused write claims nothing.
  try {
    /** Press one of the two won buttons and report what the drawer did about it.
     *
     *  BOTH buttons ask now (2026-08-27: it was the one control in that group without a prompt.
     *  The reason given then was that the mark moved the card to another tab; since 2026-08-28 it
     *  moves it to the Won/Approved column and the card stays put, and the prompt was kept anyway
     *  -- see the note above the test). `danger.answer` is the answer given, and the calls
     *  are recorded on `danger.calls` so what the dialog SAID is assertable as well as that it was
     *  asked. Every scenario below that presses through the mark says yes explicitly rather than
     *  leaning on the module default, which is `false` on purpose so a scenario written before a
     *  prompt existed cannot silently start pressing through one. */
    async function pressWon(id, answer) {
      net.requests.length = 0;
      danger.calls.length = 0;
      danger.answer = answer === undefined ? true : answer;
      const b = dom.getElementById(id);
      if (!b) return { pressed: false };
      b.textContent = id === "won-mark" ? "Mark won" : "Undo — not won yet";
      await b.fire("click");
      for (let i = 0; i < 6; i++) await tick();          // the dialog + api() + .json() + the repaint
      const r = { pressed: true, requests: net.requests.slice(), html: dom.html,
                  asked: danger.calls.slice(),
                  note: (dom.els.get("#won-note") || {}).textContent || "",
                  label: b.textContent, disabled: b.disabled };
      danger.answer = false;
      return r;
    }

    // ── the not-sent drawer ──
    page.open("marknotsent");
    const nsRow = page.row("marknotsent");
    page.renderNotSent("marknotsent", nsRow);
    out.won.notSentOffered = { html: dom.html };
    // CANCELLED FIRST, on a row nothing has touched yet, which is the only order that can prove
    // "Cancel sends nothing": run after a successful mark, the board row already carries a stamp
    // and an assertion about it would pass whatever the handler did.
    // `|| ""` because JSON.stringify DROPS an undefined value, and a fresh row has no won_at at
    // all: the python side would get a KeyError instead of a falsy answer, which reads as a broken
    // harness rather than as the claim it is making.
    out.won.markCancelled = Object.assign({}, await pressWon("won-mark", false),
      { rowWonAt: (page.row("marknotsent") || {}).won_at || "" });
    const nsMark = await pressWon("won-mark");
    out.won.notSentMarked = Object.assign({}, nsMark, { rowWonAt: (page.row("marknotsent") || {}).won_at,
                                                        sig: page.sig() });
    const nsUndo = await pressWon("won-undo");
    out.won.notSentUndone = Object.assign({}, nsUndo, { rowWonAt: (page.row("marknotsent") || {}).won_at });

    // ── the sent drawer: a project somebody already marked ──
    // won_at reaches this drawer ONLY through the board row (the portal payload has no such field),
    // so this is the merge at the top of renderDetail, executed.
    const wonRow = page.row("wonsent");
    wonRow.won_at = "2026-08-19T15:00:00+00:00";
    const wonData = payload({ proposal: { project_name: "Fairview Clinic", customer_email: "d@x.com",
                                          url: PORTAL_URL, token: URL_TOKEN, proposal_status: "sent",
                                          deposit_status: "pending", contacts_status: "pending",
                                          followup_state: { enrolled: true, enabled: true } },
                              approval: null, contacts: [], deposits: [], recipient_activity: [],
                              followups: [] });
    page.open("wonsent");
    page.cache("wonsent", wonData);
    page.renderDetail("wonsent", wonData);
    out.won.sentAlreadyWon = { html: dom.html, merged: wonData.proposal.won_at };
    // THE SAME DRAWER WITH ITS EMAILS ACTUALLY OFF, and handed off both ways (review finding: the
    // copy said "switched off" as a fact, which was false for a mark made before 2026-10-28, a
    // switch-off the portal did not answer, or automation turned back on). Restored after.
    wonData.proposal.followup_state = { enrolled: true, enabled: false };
    page.renderDetail("wonsent", wonData);
    out.won.sentAlreadyWonOff = { html: dom.html };
    wonData.proposal.handed_off_at = "2026-08-28T15:00:00+00:00";
    page.renderDetail("wonsent", wonData);
    out.won.sentHandedOffOff = { html: dom.html };
    wonData.proposal.followup_state = { enrolled: true, enabled: true };
    page.renderDetail("wonsent", wonData);
    out.won.sentHandedOffOn = { html: dom.html };
    delete wonData.proposal.handed_off_at;
    page.renderDetail("wonsent", wonData);
    // Undoing it, ASKED and refused: what the prompt says about the follow-up emails is the claim
    // (2026-10-28: the mark switched them off, and the undo must not promise they start again).
    prompt.calls.length = 0;
    const promptWas = prompt.answer;
    prompt.answer = false;
    out.won.sentUndoAsked = Object.assign({}, await pressWon("won-undo", false),
                                          { prompts: prompt.calls.slice() });
    // The hand-off undo, the same way: handed off, rendered, Bring it back pressed and refused.
    prompt.calls.length = 0;
    // On the PAYLOAD: renderDetail merges only won_at off the board row (portal.js), so this is the
    // one place a sent drawer can be drawn handed off from.
    wonData.proposal.handed_off_at = "2026-08-28T15:00:00+00:00";
    page.renderDetail("wonsent", wonData);
    out.won.sentHandoffUndoAsked = Object.assign({}, await pressWon("handoff-undo", false),
                                                 { prompts: prompt.calls.slice() });
    delete wonData.proposal.handed_off_at;
    page.renderDetail("wonsent", wonData);
    prompt.answer = promptWas;

    // ── the sent drawer: marking one from scratch ──
    const markData = payload({ proposal: { project_name: "Northgate Fulfilment",
                                           customer_email: "d@x.com", url: PORTAL_URL, token: URL_TOKEN,
                                           proposal_status: "sent", deposit_status: "pending",
                                           contacts_status: "pending",
                                           followup_state: { enrolled: true, enabled: true } },
                               approval: null, contacts: [], deposits: [], recipient_activity: [],
                               followups: [] });
    page.open("marksent");
    page.cache("marksent", markData);
    page.renderDetail("marksent", markData);
    out.won.sentOffered = { html: dom.html };
    const sentMark = await pressWon("won-mark");
    out.won.sentMarked = Object.assign({}, sentMark, { rowWonAt: (page.row("marksent") || {}).won_at });

    // ── saved, but the portal could not switch the follow-up emails off ──
    // The route answers 200 with `followups_note` (main.py _followups_off_note): the mark is saved
    // and the sentence has to reach the screen, in the note the repaint drew, not the one it replaced.
    page.row("marksent").won_at = "";
    page.open("marksent");
    page.cache("marksent", markData);
    page.renderDetail("marksent", markData);
    fuNet.answers = [[/^\/api\/draft\/[^/]+\/status$/, { status: 200, body: {
      ok: true, status: "won", followups_off: [], followups_failed: ["marksent"],
      followups_note: "Saved as won, but the automatic follow-up emails could not be switched off." } }]];
    out.won.sentMarkedFuFailed = await pressWon("won-mark");
    fuNet.answers = [];

    // ── saved, and the portal DID switch them off: the repaint says so straight away ──
    // The drawer copy reads the follow-up state (review finding: it used to state "switched off"
    // as a fact), so the route's followups_off has to reach the repainted payload.
    page.row("marksent").won_at = "";
    markData.proposal.followup_state = { enrolled: true, enabled: true };
    page.open("marksent");
    page.cache("marksent", markData);
    page.renderDetail("marksent", markData);
    fuNet.answers = [[/^\/api\/draft\/[^/]+\/status$/, { status: 200, body: {
      ok: true, status: "won", followups_off: ["marksent"], followups_failed: [],
      followups_note: "" } }]];
    out.won.sentMarkedFuOff = await pressWon("won-mark");
    fuNet.answers = [];
    markData.proposal.followup_state = { enrolled: true, enabled: true };

    // ── a refused write ──
    // The optimistic patch is the hazard in this design: the panel redraws from a row it patched
    // itself, so a failed save must leave the mark OFF the row as well as off the screen.
    const failRow = page.row("marknotsent");
    failRow.won_at = "";
    page.open("marknotsent");
    page.renderNotSent("marknotsent", failRow);
    net.fails = true;
    const failed = await pressWon("won-mark");
    net.fails = false;
    out.won.failed = Object.assign({}, failed, { rowWonAt: (page.row("marknotsent") || {}).won_at });

    // ── a closed-lost project offers nothing ──
    // Lost beats Won in every reader, so a Mark won press here would save and change nothing
    // visible, which reads as a broken control. Reactivate is the way back.
    page.open("bare");
    page.cache("bare", SCENARIOS.bare.data);
    page.renderDetail("bare", SCENARIOS.bare.data);
    out.won.lost = { html: dom.html };

    // ── a project won the DERIVED way says so, and offers no button ──
    const paidData = payload({ proposal: { project_name: "Westport Retail Center",
                                           customer_email: "d@x.com", url: PORTAL_URL, token: URL_TOKEN,
                                           proposal_status: "approved",
                                           approved_at: "2026-07-20T10:00:00Z",
                                           deposit_status: "received", contacts_status: "pending",
                                           followup_state: { enrolled: true, enabled: true } },
                               contacts: [], deposits: [], recipient_activity: [], followups: [] });
    page.open("paid");
    page.cache("paid", paidData);
    page.renderDetail("paid", paidData);
    out.won.derived = { html: dom.html };
  } catch (e) {
    out.errors.won = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
  }

  // ── closing a SENT bid out, and bringing one back ──────────────────────────
  // Hanz, 2026-08-20. Three claims, none of them visible in a source read: that the dialog is asked
  // BEFORE anything is posted, that a hold rides the `delayed` status while a loss rides
  // `closed_lost`, and that bringing a card back goes through the DRAFT route rather than the
  // portal's own — which is the fix for a job marked won and then closed lost, where clearing only
  // the portal row moves the card onto the Won tab instead of back to the board.
  try {
    /** Render a sent project's drawer, press one of the Follow-up tab's buttons, and report. */
    async function pressFu(pid, proposal, id) {
      const data = payload({ proposal: Object.assign(
        { project_name: "Nearman Creek", customer_email: "d@x.com", url: PORTAL_URL, token: URL_TOKEN,
          deposit_status: "pending", contacts_status: "pending",
          followup_state: { enrolled: true, enabled: true } }, proposal),
        approval: null, contacts: [], deposits: [], recipient_activity: [], followups: [] });
      page.open(pid);
      page.cache(pid, data);
      page.renderDetail(pid, data);
      const before = dom.html;
      net.requests.length = 0;
      dlg.calls.length = 0;
      prompt.calls.length = 0;
      const b = dom.getElementById(id);
      if (!b) return { pressed: false, html: before };
      await b.fire("click");
      for (let i = 0; i < 8; i++) await tick();
      return { pressed: true, html: before, requests: net.requests.slice(),
               asked: dlg.calls.slice(), prompted: prompt.calls.slice() };
    }

    const SENT = { proposal_status: "sent", sent_at: "2026-08-10T12:00:00Z" };
    const LOST = { proposal_status: "closed_lost", sent_at: "2026-08-10T12:00:00Z",
                   followup_state: { enrolled: true, enabled: true,
                                     closed_lost_reason: "not_low_bid",
                                     closed_at: "2026-08-18T12:00:00Z" } };

    // Dismissed: nothing posted at all.
    dlg.answer = null;
    out.closeOut.dismissed = await pressFu("co-dismiss", SENT, "fu-lost");

    // One of Kyle's six that DO close the bid.
    dlg.answer = { reason: "not_low_bid", note: "12% over Wilson on the pour.", outcome: "lost" };
    out.closeOut.lost = await pressFu("co-lost", SENT, "fu-lost");

    // One of the two that DO NOT. Hanz: the card stays on the Active board and the reminders
    // pause, which on a sent project is exactly what `delayed` does.
    dlg.answer = { reason: "on_hold", note: "GC pushed the whole job to spring.",
                   outcome: "hold" };
    out.closeOut.held = await pressFu("co-hold", SENT, "fu-lost");
    dlg.answer = { reason: "small_bid_pending", note: "Under 25k, waiting on their PM.",
                   outcome: "hold" };
    out.closeOut.heldSmall = await pressFu("co-hold2", SENT, "fu-lost");
    dlg.answer = null;

    // Bringing one back. The prompt is asked first, and answering no posts nothing.
    prompt.answer = false;
    out.closeOut.reopenCancelled = await pressFu("co-reopen-no", LOST, "fu-reopen");
    prompt.answer = true;
    out.closeOut.reopened = await pressFu("co-reopen", LOST, "fu-reopen");

    // Undoing a won mark asks the same prompt, and answering no leaves the mark alone.
    const undoRow = page.row("marknotsent");
    if (undoRow) undoRow.won_at = "2026-08-19T15:00:00Z";
    prompt.answer = false;
    page.open("marknotsent");
    page.renderNotSent("marknotsent", undoRow);
    net.requests.length = 0;
    prompt.calls.length = 0;
    const undoBtn = dom.getElementById("won-undo");
    if (undoBtn) await undoBtn.fire("click");
    for (let i = 0; i < 6; i++) await tick();
    out.closeOut.wonUndoCancelled = { pressed: !!undoBtn, requests: net.requests.slice(),
                                      prompted: prompt.calls.slice(),
                                      rowWonAt: (page.row("marknotsent") || {}).won_at };
    prompt.answer = true;
    if (undoRow) undoRow.won_at = "";
  } catch (e) {
    out.errors.closeOut = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
  }

  // ── A HOLD ON A SENT BID: the way out, and the copy that stops lying ──────
  // The close-out dialog has promised, in these words, that a held bid "stays on the Active board
  // and the reminder emails pause ... You can bring it back sooner" since holds shipped on
  // 2026-08-20. On the SENT half there was no control that brought it back: #fu-reopen rendered on
  // isLost only, a held bid is not lost, and the panel said "The customer asked us to come back to
  // this" about a hold a staff member had pressed for internal reasons. All three are behaviour, and
  // none of them is visible in a source read — the hold is not on the proposal row at all, it is the
  // newest `paused` entry in the follow-up log, so what this panel says depends on a payload.
  try {
    const HOLD_NOTE = "GC pushed the whole job to spring.";
    const HOLD_ROW = { kind: "staff_note", created_at: "2026-08-20T12:00:00Z",
                       by: "kyle@wetreadwell.com",
                       detail: { action: "paused", months: 4, until: "2026-12-21",
                                 reason: "on_hold", note: HOLD_NOTE } };
    const SMALL_ROW = { kind: "staff_note", created_at: "2026-08-20T12:00:00Z",
                        by: "kyle@wetreadwell.com",
                        detail: { action: "paused", months: 4, until: "2026-12-21",
                                  reason: "small_bid_pending",
                                  note: "Under 25k, waiting on their PM." } };
    // The customer's own "revisit in a month", as the portal writes it: kind customer_status,
    // detail.status, and NO reason. Newer than the hold above, which is the case that decides
    // whether sentHold quotes the newest pause or the newest one that happens to have a reason.
    const CUSTOMER_DELAY = { kind: "customer_status", created_at: "2026-08-21T09:00:00Z",
                             detail: { status: "delayed", months: 1, until: "2026-09-21" } };
    // A plain "Mark delayed": a staff pause with no reason on it. Must NOT read as a hold, or the
    // panel puts a reason on screen that nobody chose.
    const PLAIN_PAUSE = { kind: "staff_note", created_at: "2026-08-20T12:00:00Z",
                          by: "kyle@wetreadwell.com",
                          detail: { action: "paused", months: 2, until: "2026-10-20" } };
    const AUTO = { kind: "auto_email", created_at: "2026-08-12T12:00:00Z",
                   detail: { template: "not_viewed", audience: "customer" } };

    /** One sent project's drawer, rendered, with a real follow-up log behind it. */
    function paintHold(pid, fuState, log, over) {
      const data = payload(Object.assign({
        proposal: Object.assign(
          { project_name: (page.row(pid) || {}).project_name || "Nearman Creek",
            customer_email: "d@x.com", url: PORTAL_URL, token: URL_TOKEN, proposal_status: "sent",
            deposit_status: "pending", contacts_status: "pending",
            followup_state: fuState }, over || {}),
        approval: null, contacts: [], deposits: [], recipient_activity: [],
        followups: log || [],
      }));
      page.open(pid);
      page.cache(pid, data);
      page.renderDetail(pid, data);
      const tab = dom.query("#dtab-followup");
      return { html: dom.html, pill: tab ? tab.getAttribute("aria-label") : null, data };
    }
    const PAUSED = { enrolled: true, enabled: true, paused_until: "2026-12-21" };
    const held = paintHold("held", PAUSED, [HOLD_ROW, AUTO]);
    out.hold.held = { html: held.html, pill: held.pill };
    out.hold.heldSmall = paintHold("held", PAUSED, [SMALL_ROW, AUTO]);
    delete out.hold.heldSmall.data;
    // The same row with NO reason on its newest pause, and with the customer's own answer on top of
    // a hold. Both must read as the customer's pause, which is the sentence that was wrong before.
    out.hold.plainPause = (() => { const r = paintHold("held", PAUSED, [PLAIN_PAUSE, AUTO]);
                                   return { html: r.html, pill: r.pill }; })();
    out.hold.customerAfterHold = (() => {
      const r = paintHold("held", Object.assign({}, PAUSED, { paused_until: "2026-09-21" }),
                          [CUSTOMER_DELAY, HOLD_ROW, AUTO]);
      return { html: r.html, pill: r.pill };
    })();
    // The comment with markup in it. The one free-text field on this panel, typed by a person and
    // rendered as typed, so the escaping is a claim about the panel rather than about esc().
    out.hold.markupNote = (() => {
      const r = paintHold("held", PAUSED,
        [{ kind: "staff_note", created_at: "2026-08-20T12:00:00Z",
           detail: { action: "paused", months: 4, until: "2026-12-21", reason: "on_hold",
                     note: "GC said <b>no</b> for now." } }, AUTO]);
      return { html: r.html };
    })();
    // A hold that has LAPSED: the log still carries it for good, and the row is no longer paused.
    out.hold.lapsed = (() => {
      const r = paintHold("held", { enrolled: true, enabled: true, paused_until: "2026-08-01" },
                          [HOLD_ROW, AUTO]);
      return { html: r.html, pill: r.pill };
    })();
    // Held, then genuinely closed lost. Lost beats everything in every reader, so this must read as
    // closed and offer the reactivate rather than the bring-back-from-hold.
    out.hold.heldThenLost = (() => {
      const r = paintHold("heldlost",
                          { enrolled: true, enabled: true, paused_until: "2026-12-21",
                            closed_lost_reason: "different_gc" },
                          [{ kind: "staff_note", created_at: "2026-08-21T12:00:00Z",
                             detail: { action: "closed_lost", reason: "different_gc",
                                       note: "GC went with Wilson." } }, HOLD_ROW, AUTO],
                          { proposal_status: "closed_lost" });
      return { html: r.html, pill: r.pill };
    })();
    // WHERE THE CARD SITS, off crm-core rather than off this panel: the drawer cannot answer "is it
    // still on the Active board", and that is half of what a hold promises.
    const boardRow = page.row("held");
    out.hold.board = { isLost: C.isLost(boardRow), stage: C.stage(boardRow),
                       isWon: C.isWon(boardRow),
                       pausedUntil: C.pausedUntil(boardRow, "2026-08-13") };
    const lostRow = page.row("heldlost");
    out.hold.boardAfterLost = { isLost: C.isLost(lostRow), stage: C.stage(lostRow) };

    /** Press one of the panel's buttons on a rendered drawer and report what it sent. */
    async function press(id) {
      net.requests.length = 0;
      prompt.calls.length = 0;
      danger.calls.length = 0;
      const b = dom.getElementById(id);
      if (!b) return { pressed: false, requests: [], prompted: [], asked: [] };
      await b.fire("click");
      for (let i = 0; i < 8; i++) await tick();
      return { pressed: true, requests: net.requests.slice(), prompted: prompt.calls.slice(),
               asked: danger.calls.slice() };
    }

    // THE BRING-BACK, pressed. `bring_back` on the DRAFT route is what clears both stores, and the
    // portal's `active` leg is the one that calls resume_followups — so the pause coming off is a
    // claim about which route this button chooses.
    paintHold("held", PAUSED, [HOLD_ROW, AUTO]);
    prompt.answer = true;
    out.hold.broughtBack = await press("fu-reopen");
    // Answering no to the prompt must leave the hold exactly where it is.
    paintHold("held", PAUSED, [HOLD_ROW, AUTO]);
    prompt.answer = false;
    out.hold.bringBackDeclined = await press("fu-reopen");
    prompt.answer = true;

    // THE AUTOMATION SWITCH on a paused project. It used to flip a flag and leave the pause, so the
    // one obvious workaround for a missing bring-back silently sent nothing. It now lifts the pause
    // and asks first.
    paintHold("held", { enrolled: true, enabled: false, paused_until: "2026-12-21" },
              [HOLD_ROW, AUTO]);
    danger.answer = false;
    out.hold.toggleDeclined = await press("fu-toggle");
    paintHold("held", { enrolled: true, enabled: false, paused_until: "2026-12-21" },
              [HOLD_ROW, AUTO]);
    danger.answer = true;
    out.hold.toggleAccepted = await press("fu-toggle");
    danger.answer = false;
    // And an UNPAUSED project's switch is still one click: no confirm at all.
    paintHold("held", { enrolled: true, enabled: false }, [AUTO]);
    out.hold.toggleUnpaused = await press("fu-toggle");
    // A held bid can still be closed out without a round trip through the board, which is where the
    // sent half deliberately differs from the unsent one: bringing it back first would resume the
    // cadence and put an automated chase in front of a customer whose job we have just lost.
    paintHold("held", PAUSED, [HOLD_ROW, AUTO]);
    dlg.answer = { reason: "different_gc", note: "GC went with Wilson.", outcome: "lost" };
    out.hold.closedFromHold = await press("fu-lost");
    dlg.answer = null;
  } catch (e) {
    out.errors.hold = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
  }

  // ── the routing rules, one at a time ──────────────────────────────────────
  // Chat became the fallback on 2026-08-20 ("In the opening of a project, Chat should be the tab
  // thats the first to appear"), which quietly made the old proof of the unread rule vacuous: a
  // drawer opening on Chat no longer distinguishes "a customer is waiting" from "nothing matched".
  // So each rule is put against the tab it has to BEAT.
  try {
    const P = (o) => Object.assign({ proposal_status: "sent", deposit_status: "pending" }, o || {});
    // A thread with something in it, and one with nothing. The resting tab depends on which of
    // these the project has: Chat is only worth landing on when there is a conversation there.
    const SOME = [{ msg_type: "text", body: "Can you start the 24th?", author_kind: "customer",
                    created_at: "2026-08-11T14:00:00Z" }];
    const NONE = [];
    out.route = {
      // Nothing waiting, and something to read → the conversation.
      quiet: page.route(P(), 0, null, SOME),
      // Nothing waiting and NOTHING TO READ → Proposal. This is the shape that made the unsent
      // drawer open on its own empty panel: landing on Chat is only right when Chat has content.
      quietNoThread: page.route(P(), 0, null, NONE),
      // A customer message beats an unconfirmed payment, which is the only pairing that can still
      // fail if the unread rule is deleted.
      unreadBeatsDeposit: page.route(P({ deposit_status: "submitted" }), 2, null, SOME),
      depositSubmitted: page.route(P({ deposit_status: "submitted" }), 0, null, SOME),
      // Both precedence rules AGAINST an empty thread, because the fallback is now the thing that
      // changes with the thread: a rule that only wins when there is a conversation to fall back to
      // is not above the fallback at all.
      unreadNoThread: page.route(P({ deposit_status: "submitted" }), 2, null, NONE),
      depositNoThread: page.route(P({ deposit_status: "submitted" }), 0, null, NONE),
      // Approved, nothing invoiced yet: contacts and the deposit are the next step.
      approvedNoRequest: page.route(P({ proposal_status: "approved" }), 0, null, SOME),
      // Approved but the invoice is already out, and one that never wanted a deposit: neither has
      // anything to action on that tab, so both fall through to the resting tab.
      approvedRequested: page.route(P({ proposal_status: "approved",
                                        deposit_requested_at: "2026-08-11T15:04:00Z" }), 0, null, SOME),
      approvedNoDeposit: page.route(P({ proposal_status: "approved", deposit_required: false }),
                                    0, null, SOME),
      // STICKY within an open: renderDetail re-runs after every action and a rep who just replied
      // must not be thrown back to Chat — or, now, off the tab they walked to.
      sticky: page.route(P({ deposit_status: "submitted" }), 2, "followup", SOME),
      // Sticky wins over the resting tab too, empty thread and all: a rep standing on Chat with
      // nothing in it (they are about to type) must not be walked to Proposal by the next poll.
      stickyChatNoThread: page.route(P(), 0, "chat", NONE),
    };
  } catch (e) {
    out.errors.route = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
  }

  // ── where the view card lands in the thread ───────────────────────────────
  // The markup section above proves it renders; this proves it lands in the right SLOT, which is
  // the part Hanz's wording was about ("a chat bubble ... in this chatbox"). Labels rather than
  // markup, so the failure names the order it got.
  try {
    const label = (m) => ((m.meta && m.meta.synthetic) ? "VIEW" : m.body);
    const msgs = [
      { msg_type: "text", body: "A", author_kind: "staff", created_at: "2026-08-17T10:00:00Z" },
      { msg_type: "text", body: "B", author_kind: "customer", created_at: "2026-08-19T09:00:00Z" },
    ];
    const both = { viewed_at: "2026-08-18T20:36:04Z", last_viewed_at: "2026-08-19T14:02:00Z" };
    const stored = msgs.concat([{ msg_type: "system", body: "Dave opened the proposal.",
                                 author_kind: "staff", created_at: "2026-08-18T20:36:10Z",
                                 meta: { view: true, internal: true } }]);
    out.insertion = {
      middle: page.withViewCard(msgs, both).map(label),
      // The slot has to MOVE with the stamp, or it is a fixed position dressed up as an order.
      earliest: page.withViewCard(msgs, { viewed_at: "2026-08-16T00:00:00Z" }).map(label),
      latest: page.withViewCard(msgs, { viewed_at: "2026-08-20T00:00:00Z" }).map(label),
      // "+00:00" against "Z". Both come out of Postgres isoformat(), and a string compare orders
      // them wrongly while looking perfectly reasonable.
      offsetForm: page.withViewCard(
        [{ msg_type: "text", body: "B", created_at: "2026-08-19T09:00:00+00:00" }],
        { viewed_at: "2026-08-18T20:36:04Z" }).map(label),
      // An unparseable stamp must not throw and must not jump the card to the top.
      junkStamp: page.withViewCard(
        [{ msg_type: "text", body: "A", created_at: "not a date" }], both).map(label),
      never: page.withViewCard(msgs, {}).map(label),
      // A stored card suppresses the synthetic one, whatever the stamps say.
      storedWins: page.withViewCard(stored, both).map(label),
      syntheticCount: page.withViewCard(stored, both).filter((m) => m.meta && m.meta.synthetic).length,
    };
  } catch (e) {
    out.errors.insertion = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
  }

  // ── a customer re-reading the proposal must not repaint an open drawer ─────
  // `last_viewed_at` is stamped by EVERY customer view, and renderDetail reads it off the board row
  // a few lines before it takes the signature. It used to be merged onto the payload there, which
  // put it in the signature: a customer reloading the page they were already sent moved it, and the
  // 12s poll then rebuilt the whole drawer, thread and tab strip and the caret of whoever was
  // mid-sentence in the reply box. That is the exact cost the signature exists to avoid, so the
  // exclusion is asserted from both sides here.
  //
  // EXECUTED, because which fields end up inside a signature is not something a source read
  // settles: the answer depends on what those lines above chose to write onto the payload, and the
  // stamps arrive from the BOARD ROW rather than from the payload the caller passes in.
  try {
    const row = page.row("viewed");
    const keep = { viewed_at: row.viewed_at, last_viewed_at: row.last_viewed_at };
    const data = JSON.parse(JSON.stringify(SCENARIOS.viewed.data));
    page.open("viewed");
    dom.paints = 0;
    page.renderDetail("viewed", data);
    const opened = dom.paints;                            // the open itself
    row.last_viewed_at = "2026-08-20T09:15:00Z";          // the customer opened it a third time
    page.renderDetail("viewed", data);
    const afterReread = dom.paints;
    // THE CONTROL, on the same payload one line later. A quiet drawer and a frozen one look
    // identical from the re-read half alone, so something a human IS waiting on has to still get
    // through: money in and unconfirmed.
    data.proposal.deposit_status = "submitted";
    page.renderDetail("viewed", data);
    const afterRealChange = dom.paints;
    // And the stamp is still READ, which is a different thing from being in the signature: the
    // repaint above must carry the NEW footnote, not the one from the first paint.
    const footnote = /last opened 2026-08-20 09:15/.test(dom.html);
    // ── the FIRST view is news ──
    // It is what draws the bubble, so `viewed_at` must NOT have been excluded alongside its
    // neighbour. A project nobody had opened, opened.
    const unrow = page.row("unviewed");
    const unkeep = { viewed_at: unrow.viewed_at, last_viewed_at: unrow.last_viewed_at };
    const un = JSON.parse(JSON.stringify(SCENARIOS.unviewed.data));
    page.open("unviewed");
    page.renderDetail("unviewed", un);
    const beforeFirstView = dom.paints;
    const bubbleBefore = /opened the proposal/.test(dom.html);
    unrow.viewed_at = "2026-08-20T09:15:00Z";
    page.renderDetail("unviewed", un);
    out.reread = {
      opened,
      repaintedOnReread: afterReread > opened,
      repaintedOnRealChange: afterRealChange > afterReread,
      footnote,
      bubbleBefore,
      repaintedOnFirstView: dom.paints > beforeFirstView,
      bubbleAfter: /opened the proposal/.test(dom.html),
    };
    // Restored: ALL is the board itself and the blocks below render these two projects again.
    Object.assign(row, keep);
    Object.assign(unrow, unkeep);
  } catch (e) {
    out.errors.reread = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
  }

  // ── the ?sec= deep link still wins ────────────────────────────────────────
  // A notification links straight to a tab (?open=<id>&sec=deposit). That override is the one
  // thing above defaultSection, it is consumed ONCE per page, and it lives in openDetail — so
  // this runs the real openDetail, LAST, because DEEPLINK_USED is a page-lifetime latch.
  //
  // AND IT RESETS THAT LATCH FIRST, rather than trusting "last" to mean "first to call openDetail".
  // It stopped meaning that on 2026-09-01: the portal-unknown scenario above is also driven through
  // the real openDetail, so it spends the latch, and this block then read a search string nothing
  // was left to consume — ?sec=deposit lost to the ordinary routing and the failure named the
  // product rather than the ordering. The reset costs nothing and the next scenario inserted above
  // this one cannot repeat it.
  try {
    const s = SCENARIOS.viewed;
    page.resetDeepLink();
    detailFetch.data = JSON.parse(JSON.stringify(s.data));
    locationStub.search = "?open=viewed&sec=deposit";
    await page.openDetail("viewed");
    for (let i = 0; i < 6; i++) await tick();
    const first = page.activeSec();
    // A SECOND open must not be dragged back to that tab: the latch is what stops the deep link
    // becoming a sticky preference for the rest of the session.
    detailFetch.data = JSON.parse(JSON.stringify(SCENARIOS.unviewed.data));
    await page.openDetail("unviewed");
    for (let i = 0; i < 6; i++) await tick();
    out.deepLink = { openedOn: first, secondProject: page.activeSec() };

    // ── a ?sec= naming a tab that does not exist ──
    // THROUGH openDetail, and that is the whole point of this scenario. The gate that ignores an
    // unknown value is `if (want && SEC_TABS[want])` inside openDetail and nowhere else; the first
    // version of this scenario set location.search and then called renderDetail, which never reads
    // the query string, so deleting `SEC_TABS[want]` from portal.js left the entire suite green.
    // resetDeepLink is needed because DEEPLINK_USED is a page-lifetime latch already spent above.
    locationStub.search = "?open=viewed&sec=nonsense";
    page.resetDeepLink();
    detailFetch.data = JSON.parse(JSON.stringify(s.data));
    page.open("viewed");
    await page.openDetail("viewed");
    for (let i = 0; i < 6; i++) await tick();
    out.deepLink.junkSec = page.activeSec();
    // Not merely "some tab": the state and the paint have to AGREE. An ungated value survives as
    // ACTIVE_SEC while applySecPanel quietly falls back to Proposal, so the drawer shows one tab
    // and the routing believes another, and defaultSection then returns the junk for the rest of
    // the open because ACTIVE_SEC is truthy.
    out.deepLink.junkPanels = visiblePanels();
    out.deepLink.junkSelected = dom.queryAll(".dtabs .step")
      .filter((b) => b.getAttribute("aria-selected") === "true").map((b) => b.dataset.sec);
    locationStub.search = "";
  } catch (e) {
    out.errors.deepLink = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
  }

  // ── the files and the info sheet, in BOTH drawers ─────────────────────────
  // Fired, not read: these are <button>s that call window.location.assign, so the URL only exists
  // at click time. A sent project had NEITHER control until 2026-08-20 — the board card was its
  // only route to its own paperwork.
  try {
    nav.length = 0;
    const s = SCENARIOS.viewed;
    page.open("viewed");
    page.renderDetail("viewed", JSON.parse(JSON.stringify(s.data)));
    const sentFiles = dom.getElementById("go-files");
    const sentInfo = dom.getElementById("go-info");
    if (sentFiles) await sentFiles.fire("click");
    if (sentInfo) await sentInfo.fire("click");
    const sentNav = nav.slice();

    nav.length = 0;
    const nsRow = BOARD_ROWS.find((r) => r.proposal_id === "notsent");
    page.open("notsent");
    page.renderNotSent("notsent", nsRow);
    const nsFiles = dom.query("[data-go-files]");
    const nsInfo = dom.query("[data-go-info]");
    const nsEdit = dom.query("[data-go-edit]");
    if (nsFiles) await nsFiles.fire("click");
    if (nsInfo) await nsInfo.fire("click");
    if (nsEdit) await nsEdit.fire("click");
    out.paperwork = {
      sent: { files: !!sentFiles, info: !!sentInfo, nav: sentNav },
      notSent: { files: !!nsFiles, info: !!nsInfo, edit: !!nsEdit, nav: nav.slice() },
    };
  } catch (e) {
    out.errors.paperwork = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
  }

  // == DELETING A PROJECT, in BOTH drawers ===================================
  // Hanz, 2026-08-24: "In the proposals tab under the Active Projects create a 'delete project'
  // button", and "make sure there is a confirmation dialog". Five claims, none of them visible in
  // a source read: that the dialog is asked BEFORE anything is posted, that answering no posts
  // NOTHING, that the ask NAMES the project, that the two bodies genuinely differ between a sent
  // project and one nobody sent, and that a non-admin gets no control at all.
  try {
    /** Paint one of the two drawers, press #del-project, and report what happened. */
    async function pressDelete(pid, kind, answer) {
      danger.answer = answer;
      if (kind === "sent") {
        const data = payload({ proposal: { project_name: "Nearman Creek",
                                           customer_email: "d@x.com", url: PORTAL_URL, token: URL_TOKEN,
                                           proposal_status: "sent", deposit_status: "pending",
                                           contacts_status: "pending",
                                           followup_state: { enrolled: true, enabled: true } },
                               approval: null, contacts: [], deposits: [],
                               recipient_activity: [], followups: [] });
        page.open(pid);
        page.cache(pid, data);
        page.renderDetail(pid, data);
      } else {
        page.open(pid);
        page.renderNotSent(pid, { proposal_id: pid, project_name: "Cedar Ridge Distribution Center",
                                  not_sent: true, bid_total: 88000,
                                  drafted_at: "2026-08-09T12:00:00Z",
                                  estimator_email: "kyle@wetreadwell.com" });
      }
      const html = dom.html;
      net.requests.length = 0;
      danger.calls.length = 0;
      const b = dom.getElementById("del-project");
      if (!b) return { offered: false, html: html };
      b.textContent = "Delete project";
      await b.fire("click");
      for (let i = 0; i < 8; i++) await tick();
      return { offered: true, html: html, asked: danger.calls.slice(),
               requests: net.requests.slice(),
               label: b.textContent, disabled: b.disabled,
               note: (dom.els.get("#del-note") || {}).textContent || "" };
    }

    out.del = {};
    out.del.sentCancelled = await pressDelete("del-sent-no", "sent", false);
    out.del.sent = await pressDelete("del-sent", "sent", true);
    out.del.notSentCancelled = await pressDelete("del-ns-no", "notsent", false);
    out.del.notSent = await pressDelete("del-ns", "notsent", true);

    // A REFUSED WRITE. The panel must not close over a delete that did not happen, and the
    // button has to come back so it can be pressed again.
    net.fails = true;
    out.del.refused = await pressDelete("del-fail", "sent", true);
    net.fails = false;

    // AND THE NON-ADMIN, in both drawers. LAST, and the role is put back straight after: the
    // notify assertions above are written against an admin.
    me.role = "user";
    out.del.notAdminSent = await pressDelete("del-nonadmin-sent", "sent", true);
    out.del.notAdminNotSent = await pressDelete("del-nonadmin-ns", "notsent", true);
    me.role = "admin";
    danger.answer = false;
  } catch (e) {
    out.errors.del = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
    me.role = "admin";
  }

  // ── THE REDESIGN'S TWO LISTS (2026-08-27) ─────────────────────────────────
  // Both of these are collapses, and a collapse is the one kind of change that cannot be read off
  // the source: what matters is how many rows and cards a real payload produces, which is a fact
  // about the loop and not about the template inside it.
  try {
    /** Render a sent project's drawer, open the Proposal tab, and report the Sent versions card.
     *
     *  The card is painted asynchronously (loadRevisions is a fetch) into #rev-list, which is NOT
     *  the drawer's own innerHTML, so it has to be read out of the DOM stub's side table rather
     *  than out of dom.html. And it only paints on the PROPOSAL tab, because that is where
     *  applySecPanel calls loadRevisions from, so a project that opens on Chat has to be walked
     *  there first. */
    async function revisionCard(pid) {
      const data = payload({ proposal: { project_name: "Olathe Fire Station 4",
                                         customer_name: "Marcus Ellery",
                                         customer_email: "m.ellery@ellerycon.com", url: PORTAL_URL,
                                         proposal_status: "sent", deposit_status: "pending",
                                         contacts_status: "pending",
                                         followup_state: { enrolled: true, enabled: true } },
                             approval: null, contacts: [], deposits: [], recipient_activity: [],
                             followups: [] });
      page.open(pid);
      page.cache(pid, data);
      page.renderDetail(pid, data);
      page.focusSection("proposal");
      for (let i = 0; i < 4; i++) await tick();
      const box = dom.els.get("#rev-list");
      return { html: (box && box.innerHTML) || "",
               answer: (dom.els.get("#rev-count") || {}).textContent || "" };
    }
    out.revisions = {
      many: await revisionCard("manyrevs"),
      one: await revisionCard("onerev"),
      none: await revisionCard("norevs"),
    };

    // AN APPROVED PROPOSAL WITH NO VIEW STAMP ANYWHERE. Its own fixture rather than a tweak to the
    // `approved` scenario, and it has to be: that one carries a per-contact viewed_at, which the
    // Customer card falls back to, so its answer line never reaches this branch. A row like this is
    // real - it is any proposal approved before the portal started recording views - and it is the
    // one place "Not opened yet" would flatly contradict the Approved card two rows down.
    const unseen = payload({ proposal: { project_name: "Bonner Springs Depot",
                                         customer_name: "Ruth Alvarado",
                                         customer_email: "r.alvarado@bsdepot.com", url: PORTAL_URL,
                                         proposal_status: "approved", deposit_status: "pending",
                                         contacts_status: "pending",
                                         followup_state: { enrolled: true, enabled: true } },
                             contacts: [], deposits: [], recipient_activity: [], followups: [] });
    page.open("unseenapproved");
    page.cache("unseenapproved", unseen);
    page.renderDetail("unseenapproved", unseen);
    out.unseenApproved = { html: dom.html };
  } catch (e) {
    out.errors.revisions = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
  }

  try {
    // A thread carrying the live revision, seven replaced ones, a replaced invoice, the live
    // invoice, and two ordinary messages either side. Dates chosen so two different days are in
    // play, because the day markers are counted as well as the cards.
    const rev = (n, at, dead) => ({
      msg_type: "proposal_card", author_kind: "staff", created_at: at,
      body: "Revision " + n + " of your proposal is ready to review.",
      meta: dead ? { revision_no: n, superseded: true, superseded_by: n + 1 } : { revision_no: n },
    });
    const foldData = payload({
      proposal: { project_name: "Lenexa Cold Line", customer_email: "ap@lenexa.com",
                  url: PORTAL_URL, proposal_status: "sent", deposit_status: "requested",
                  contacts_status: "pending", followup_state: { enrolled: true, enabled: true } },
      approval: null, contacts: [], deposits: [], recipient_activity: [], followups: [],
      messages: [
        { msg_type: "text", body: "Here is the bid for the cold line.", author_kind: "staff",
          created_at: "2026-07-02T13:00:00Z" },
        rev(1, "2026-07-02T14:00:00Z", true),
        rev(2, "2026-07-09T14:00:00Z", true),
        rev(3, "2026-07-15T14:00:00Z", true),
        rev(4, "2026-07-21T14:00:00Z", true),
        rev(5, "2026-07-28T14:00:00Z", true),
        rev(6, "2026-08-04T14:00:00Z", true),
        rev(7, "2026-08-14T14:00:00Z", true),
        { msg_type: "deposit_request", body: "Your deposit invoice is attached.",
          author_kind: "staff", created_at: "2026-08-14T15:00:00Z",
          meta: { amount: 21050, invoice_no: "23.150-01", superseded: true,
                  superseded_by: "23.150-02" } },
        rev(8, "2026-08-19T14:00:00Z", false),
        { msg_type: "system", body: "Approved by Marcus Ellery — Polish, Epoxy",
          author_kind: "staff", created_at: "2026-08-22T15:00:00Z" },
        { msg_type: "text", body: "Signed copy attached.", author_kind: "customer",
          author_email: "ap@lenexa.com", created_at: "2026-08-22T16:26:00Z" },
      ],
    });
    page.open("foldable");
    page.cache("foldable", foldData);
    page.renderDetail("foldable", foldData);
    const html = dom.html;
    const count = (re) => (html.match(re) || []).length;
    out.fold = {
      html: html,
      cards: count(/class="chat-card /g),
      folds: count(/class="sup-list"/g),
      folded: count(/<div class="sup-list">[\s\S]*?<\/div>\s*<\/details>/g)
        ? (html.match(/<div class="sup-list">([\s\S]*?)<\/details>/) || ["", ""])[1]
        : "",
      days: count(/class="note sys is-day"/g),
      sysLines: count(/class="note sys"/g),
    };
  } catch (e) {
    out.errors.fold = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
  }

  // ── attachments: the caption, and the three states ─────────────────────────
  // Hanz, 2026-08-26, on the drawer thread: "when sending out files and images, also fix how this
  // looks I cant see the name of the file well." So the filename has to be VISIBLE, on the tile
  // as well as the chip, and it has to survive all three of the states an attachment passes
  // through -- which are reached through the NETWORK, not the payload. No message shape says
  // "and now the fetch fails", so the three passes below drive the fetch instead.
  //
  // The DOM stub is a bag of markup: an element-level querySelector answers out of the WHOLE
  // markup, not that element's subtree. So each pass renders ONE attachment, which makes every
  // ".att-size" lookup in it unambiguous. The multi-attachment case is asserted on the markup.
  try {
    const attMsg = (atts) => ({
      msg_type: "text", body: "Photos of the slab.", author_kind: "staff",
      created_at: "2026-08-26T10:00:00Z", meta: { attachments: atts },
    });
    // A DISTINCT ID PER PASS, because ATT_URLS caches the object URL by id for the life of the
    // page -- which is the point of it, the drawer re-renders on every poll. Reusing one id would
    // serve the failing pass out of the successful pass's cache and it would quietly assert
    // nothing. The names are long on purpose: an ellipsis is the case that matters.
    const IMG = (id) => ({ id, name: "Slab-north-bay-before-grinding-2026-08-26.jpg",
                           size: 2411724, image: true });
    const DOC = (id) => ({ id, name: "Ridgeline-Cold-Storage-schedule-rev-C.docx",
                           size: 41231, image: false });
    // Just the attachment list out of the whole drawer: `title=` and `aria-label=` appear on
    // thirty other controls in this panel, so counting them page-wide would prove nothing.
    const attList = (html) => (/<div class="att-list">[\s\S]*?<\/div>/.exec(html) || [""])[0];

    /** Render one attachment list into the thread, through the real entry point.
     *
     *  renderDetail fires hydrateAtts itself, unawaited, which is exactly how the browser runs
     *  it -- so this drives no hydrator of its own; it renders and then lets the microtasks the
     *  render started run to the end. `settle: false` returns the markup as the renderer emitted
     *  it, before any of that has landed. */
    const tick = () => new Promise((r) => setTimeout(r, 0));
    const paint = async (atts, settle) => {
      const data = JSON.parse(JSON.stringify(SCENARIOS.viewed.data));
      data.messages = [attMsg(atts)];
      dom.made.length = 0;
      minted.length = 0;
      page.open("attach");
      page.renderDetail("attach", data);
      const html = dom.html;
      if (settle) { await tick(); await tick(); }
      return html;
    };

    // The anchor stubs hydrateAtts actually mutated. It reaches them through
    // querySelectorAll("[data-att]"), so they are keyed by THAT selector and its index — reading
    // them back as ".att-img" would mint a fresh stub seeded from the markup's original classes
    // and report the state before hydration while looking like the state after.
    const touched = (i) => {
      const el = dom.els.get("[data-att]#" + i);
      if (!el) return null;
      return { classes: el.cls(), href: el.href || "", target: el.target || "",
               download: el.download || "", hasHref: "href" in el.attrs };
    };
    const text = (sel) => {
      const el = dom.els.get(sel);
      return el ? el.textContent : null;
    };
    const names = (html) => (html.match(/<span class="att-name">([^<]*)<\/span>/g) || [])
      .map((s) => s.replace(/<[^>]*>/g, ""));
    const sizes = (html) => (html.match(/<span class="att-size">([^<]*)<\/span>/g) || [])
      .map((s) => s.replace(/<[^>]*>/g, ""));

    // 1. LOADING — the markup as the renderer emitted it, before the fetch it started has
    //    landed. The one thing that must NOT be here is a src-less <img>: that is exactly how a
    //    browser draws a BROKEN image, torn page plus the alt text, and it was the whole bug.
    files.fails = false;
    const loading = attList(await paint([IMG("load1")], true));
    out.att = { loading: {
      html: loading,
      captionNames: names(loading),
      captionSizes: sizes(loading),
      srclessImgs: (loading.match(/<img(?![^>]*\ssrc=)[^>]*>/g) || []).length,
      spins: (loading.match(/class="att-spin"/g) || []).length,
      // The tile's own opening tag. No aria-label on it: the filename is VISIBLE text inside the
      // anchor now, so an aria-label would override that text and swallow the size in order to
      // announce the same thing the eye already reads.
      tileTag: (/<a class="att-img[\s\S]*?>/.exec(loading) || [""])[0],
      chipTag: (/<a class="att-file"[\s\S]*?>/.exec(loading) || [""])[0],
    } };

    // 2. LOADED — the <img> is BUILT, with a src, and it goes into the WELL. Into the well and
    //    not into the anchor: the anchor holds the caption now, and the version of this that
    //    emptied the anchor would take the filename out along with the spinner.
    await paint([IMG("ok1")], true);
    const img = dom.made.filter((n) => n.tagName === "IMG")[0] || null;
    out.att.loaded = {
      tile: touched(0),
      imgsCreated: dom.made.filter((n) => n.tagName === "IMG").length,
      imgSrc: img ? img.src : null,
      imgAlt: img ? img.alt : null,
      imgParentClasses: img && img.parent ? img.parent.cls() : [],
      spinnerRemoved: dom.els.has(".att-spin") ? !!dom.els.get(".att-spin").removed : null,
      minted: minted.length,
      captionNames: names(attList(dom.html)),
    };

    // 3. FAILED — a 404. The tile must keep its SHAPE (a chip in its place shrinks the bubble,
    //    which is a reflow on the error path, in the feature whose whole point is not reflowing)
    //    and the caption's second line must say what happened.
    files.fails = true;
    await paint([IMG("bad1")], true);
    out.att.failedImage = {
      tile: touched(0),
      note: text(".att-size"),
      brokeGlyphs: (attList(dom.html).match(/class="att-broke"/g) || []).length,
      imgsCreated: dom.made.filter((n) => n.tagName === "IMG").length,
    };

    // And a non-image, which fails as a chip and STAYS a chip — no shape change at all.
    await paint([DOC("bad2")], true);
    out.att.failedFile = { chip: touched(0), note: text(".att-size") };
    files.fails = false;

    // 4. TWO OF THEM, one of each kind: the shape a real bid message has. Both must carry a
    //    caption, and a very long name must be handed over WHOLE rather than cut in JS — the
    //    ellipsis is CSS's job, and a name truncated here could never be recovered from the title.
    const both = attList(await paint([IMG("two1"), DOC("two2")], true));
    out.att.both = { names: names(both), sizes: sizes(both),
                     tiles: (both.match(/class="att-img/g) || []).length,
                     chips: (both.match(/class="att-file"/g) || []).length,
                     chipTag: (/<a class="att-file"[\s\S]*?>/.exec(both) || [""])[0],
                     titles: (both.match(/title="([^"]*)"/g) || [])
                       .map((s) => s.slice(7, -1)) };
  } catch (e) {
    out.errors.att = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
    files.fails = false;
  }

  // ── AUTOMATIC FOLLOW-UP EMAILS: the schedule, and no email writer (2026-10-28) ────────────────
  // Hanz: "the follow ups should be a follow up email to the customer okay?" The portal's worker
  // emails the customer itself again, so the drawer has no email to write: a cadence reminder task
  // left on a row from the remind-only weeks must draw NO card and fetch NO AI draft, and the
  // schedule is the next email's date and nothing else. Everything below is pressed or painted
  // through the real renderDetail, focusSection and wireFollowup.
  try {
    out.fuTask = {};
    const FU_PID = "futask";
    const futRow = { proposal_id: FU_PID, project_name: "Nearman Creek", proposal_status: "sent",
                     sent_at: "2026-08-10T12:00:00Z", assigned_estimator: "kyle@wetreadwell.com",
                     unread: 0, followup_task: null,
                     followup_plan: { next_at: "2026-10-27", anchor_at: "2026-10-20T12:00:00Z" } };
    BOARD_ROWS.push(futRow);
    const fuData = (status, state) => payload({
      proposal: { project_name: "Nearman Creek", customer_name: "Dave Nunn",
                  customer_email: "dave@x.com", url: PORTAL_URL, token: URL_TOKEN,
                  proposal_status: status || "sent", deposit_status: "pending",
                  contacts_status: "pending", assigned_estimator: "kyle@wetreadwell.com",
                  followup_state: state || { enrolled: true, enabled: true } },
      approval: null, contacts: [], deposits: [], followups: [],
      recipient_activity: [{ email: "dave@x.com", name: "Dave Nunn", followups: true }],
    });
    const fuAll = [];                                  // every request any scenario below made
    net.requests.length = 0;                           // ...and none from the blocks above
    const reset = () => { fuAll.push(...net.requests); fuNet.answers.length = 0;
                          net.requests.length = 0; };
    const answer = (re, status, body) => fuNet.answers.push([re, { status, body }]);
    const settle = async () => { for (let i = 0; i < 10; i++) await tick(); };
    const reqs = (re) => net.requests.filter((r) => re.test(r.path))
      .map((r) => ({ path: r.path, method: r.method, body: r.body }));
    const el = (id) => dom.getElementById(id);
    async function open(task, status, state) {
      futRow.followup_task = task;
      futRow.proposal_status = status || "sent";
      const d = fuData(status, state);
      page.open(FU_PID);
      page.cache(FU_PID, d);
      page.renderDetail(FU_PID, d);
      return d;
    }

    // 1. A LEGACY CADENCE REMINDER TASK on the row: no card, no Send, and no paid AI draft fetched
    //    when the tab is opened. The worker sends that email itself now.
    reset();
    answer(/ai-draft$/, 200, { ok: true, draft: { title: "T", body: "B {link}", source: "ai" } });
    await open({ id: "t-1", status: "pending", template: "second_nudge", label: "Second nudge",
                 stage: "pre", due_at: "2026-10-22T12:00:00Z" });
    page.focusSection("followup");
    await settle();
    out.fuTask.legacy = { html: dom.html, requests: net.requests.map((r) => r.path) };

    // 2. THE DECISION TASK is still a card: it is a decision for a person, not an email.
    reset();
    await open({ id: "d-1", status: "pending", template: "scope_decision", stage: "decision",
                 label: "Decide the other scopes", scope_group: "grp-1",
                 scopes: [{ proposal_id: "s2", label: "Lab 1", status: "sent" }],
                 approved_scope: { proposal_id: FU_PID, label: "Breakroom" } }, "approved");
    page.focusSection("followup");
    await settle();
    out.fuTask.decision = { html: dom.html, requests: net.requests.map((r) => r.path) };

    // 3. WHAT THE PANEL SAYS while it is chasing, and once the proposal is approved.
    reset();
    await open(null, "sent");
    out.fuTask.leadOn = { html: dom.html };
    reset();
    await open(null, "approved");
    out.fuTask.leadApproved = { html: dom.html };

    // 4. THE SCHEDULE: rendered from the plan, saved on change, never per keystroke.
    reset();
    const SAVED_PLAN = { next_at: "2026-11-02", anchor_at: "2026-10-20T12:00:00Z" };
    answer(/\/followup-plan$/, 200, { ok: true, followup_plan: SAVED_PLAN });
    futRow.followup_plan = { next_at: "2026-10-27", anchor_at: "2026-10-20T12:00:00Z" };
    await open(null, "sent");
    const schedHtml = dom.html;
    const paintsBefore = dom.paints;
    const save = async (id, value, evt) => {
      const f = el(id);
      f.value = value;
      fuAll.push(...net.requests);
      net.requests.length = 0;
      await f.fire(evt || "change");
      await settle();
      const a = el("fu-sched-alert");
      return { bodies: reqs(/followup-plan/).map((r) => r.body),
               paths: reqs(/followup-plan/).map((r) => r.path),
               msg: a ? a.textContent : null, err: a ? a.classList.contains("is-err") : null };
    };
    const sched = {
      html: schedHtml,
      typed: await save("fu-next", "2026-11-02", "input"),
      next: await save("fu-next", "2026-11-02"),
      planAfter: JSON.parse(JSON.stringify(futRow.followup_plan)),
      cleared: await save("fu-next", ""),
      pastNext: await save("fu-next", "2026-08-01"),
      junk: await save("fu-next", "next week"),
    };
    sched.repaintedBySave = dom.paints > paintsBefore;
    fuNet.answers.length = 0;
    answer(/\/followup-plan$/, 400, { ok: false, error: "date_too_far", detail: "date_too_far" });
    sched.refused = await save("fu-next", "2027-12-01");
    out.fuTask.schedule = sched;

    // 5. THE SWITCH WHILE IT IS OFF. Turning a sent proposal's follow-ups back on keeps its send
    //    date, so the switch must not promise a cadence "from today"; a proposal that was never
    //    enrolled does start from today (set_followup_enabled stamps now()).
    reset();
    await open(null, "sent", { enrolled: true, enabled: false });
    out.fuTask.toggleReenable = { html: dom.html };
    reset();
    await open(null, "sent", { enrolled: false, enabled: false });
    out.fuTask.toggleNever = { html: dom.html };

    reset();
    out.fuTask.allPaths = fuAll.map((r) => r.path);
    futRow.followup_task = null;
    futRow.proposal_status = "sent";
  } catch (e) {
    out.errors.fuTask = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
  }

  // ── the project's scopes (2026-10-24: RJ's split projects) ─────────────────
  // Two rows of one scope group, added LAST so nothing above renders them: a scope nobody has built
  // files for yet (not sent, files_pending) and a published one waiting for the combined email.
  // Both drawers are rendered and every scope control is PRESSED, through the real wireScope.
  const scopeAdded = [];
  try {
    out.scope = {};
    const members = [{ id: "scope-a", label: "Breakroom", on_board: true },
                     { id: "scope-b", label: "Lab 1", on_board: true },
                     { id: "scope-c", label: "Lab <2>", on_board: false }];
    const grp = { scope_group: "grp_x", scope_count: 3, scope_members: members };
    const nsRow = Object.assign({ proposal_id: "scope-a", project_name: "Acme HQ", not_sent: true,
      files_pending: true, drafted_at: "2026-10-20T10:00:00Z", estimator_email: "kyle@wetreadwell.com",
      scope_label: "Breakroom", scope_index: 1 }, grp);
    const sentRow = Object.assign({ proposal_id: "scope-b", project_name: "Acme HQ", proposal_status: "sent",
      scope_label: "Lab 1", scope_index: 2, scope_send_pending: true }, grp);
    BOARD_ROWS.push(nsRow, sentRow);
    scopeAdded.push(nsRow, sentRow);
    page.setBoard(BOARD_ROWS);
    const q = (sel) => dom.query(sel);

    page.open("scope-a");
    dom.paints = 0;
    page.renderNotSent("scope-a", nsRow);
    out.scope.notSent = { html: dom.html, missing: dom.lookups.filter((l) => !l.present).map((l) => l.id) };
    // The siblings: one on the board opens its drawer, one that is not opens its estimate.
    nav.length = 0;
    const opens = dom.queryAll("[data-scope-open]");
    for (const b of opens) await b.fire("click");
    out.scope.siblingNav = nav.slice();
    out.scope.siblingButtons = opens.map((b) => b.dataset.scopeOpen);
    // A proposal made from another scope's estimate ("Create Multiple Proposals": its board member carries
    // proposal_of), not on the board yet: it is marked, and it opens on its own proposal page, not the intake.
    {
      const withChild = members.concat([{ id: "scope-d", label: "Base Bid 2", on_board: false, proposal_of: "scope-a" }]);
      page.open("scope-a");
      page.renderNotSent("scope-a", Object.assign({}, nsRow, { scope_members: withChild, scope_count: 4 }));
      nav.length = 0;
      const childOpens = dom.queryAll("[data-scope-open]");
      for (const b of childOpens) await b.fire("click");
      out.scope.proposalChild = { marks: childOpens.map((b) => [b.dataset.scopeOpen, b.dataset.scopeProposal || ""]),
                                  nav: nav.slice() };
      // THE PROJECT WORKBOOK (plan step 6): this group's home is scope-b, the member scope-d was made
      // from (NOT the first scope), and it is a v1 estimate, so the button opens scope-b's Files page
      // and builds nothing. Rendered on scope-d's own drawer, so "home" cannot be confused with "this
      // drawer's project" or with "the oldest scope". Every other scope was made from scope-b, so its
      // .xlsx really is the whole project.
      const childD = { id: "scope-d", label: "Base Bid 2", on_board: false, proposal_of: "scope-b" };
      const fromB = members.map((m) => (m.id === "scope-b" ? m : Object.assign({}, m, { proposal_of: "scope-b" })))
        .concat([childD]);
      // A v1 group's workbook button for these members, rendered on scope-d's drawer.
      const v1BookFor = (ms) => {
        page.open("scope-d");
        page.renderNotSent("scope-d", Object.assign({}, nsRow, { proposal_id: "scope-d", scope_members: ms,
                                                                scope_count: ms.length, scope_index: ms.length }));
        const b = q("#scope-workbook");
        return { present: !!b, files: b ? b.dataset.files : null, html: dom.html };
      };
      // Mixed: scope-d was made from scope-b, but Breakroom and Lab <2> have their own estimates,
      // which are not in scope-b's file.
      out.scope.v1Mixed = v1BookFor(members.concat([childD]));
      // A #711 group of independent v1 scopes (no proposal_of at all): no member's file is the project.
      out.scope.v1Independent = v1BookFor(members);
      page.open("scope-d");
      page.renderNotSent("scope-d", Object.assign({}, nsRow, { proposal_id: "scope-d", scope_members: fromB,
                                                              scope_count: 4, scope_index: 4 }));
      net.requests.length = 0;
      nav.length = 0;
      const v1Book = q("#scope-workbook");
      out.scope.v1Book = { present: !!v1Book, label: v1Book ? v1Book.dataset.files : null,
                           html: dom.html };
      if (v1Book) await v1Book.fire("click");
      await tick();
      out.scope.v1Book.nav = nav.slice();
      out.scope.v1Book.requests = net.requests.map((r) => r.path);
    }
    // A v2 group (every member an Estimating Tool v2 estimate): the button BUILDS the group workbook
    // through /api/scope-group/{gid}/workbook and saves the file under the server's name; a refusal is
    // said in the server's sentence and nothing is saved.
    {
      const v2Members = members.map((m) => Object.assign({}, m, { v2: true }));
      const v2Row = Object.assign({}, nsRow, { scope_members: v2Members });
      page.open("scope-a");
      page.renderNotSent("scope-a", v2Row);
      out.scope.v2Book = { html: dom.html };
      net.requests.length = 0;
      nav.length = 0;
      dom.body.children.length = 0;
      fuNet.answers = [[/\/api\/scope-group\/grp_x\/workbook$/, { status: 200,
        body: { ok: true, xlsx_download_url: "/api/file/tok-wb", filename: "Acme_HQ_scopes_estimate.xlsx", tabs: [] } }]];
      await q("#scope-workbook").fire("click");
      await tick();
      const saved = dom.body.children.filter((n) => n && n.tagName === "A");
      out.scope.v2Book.ok = { requests: net.requests.map((r) => [r.method, r.path]), nav: nav.slice(),
                              saved: saved.map((a) => ({ download: a.download, clicks: a.clicks || 0, detached: !!a.detached })),
                              note: q("#scope-note").textContent, disabled: q("#scope-workbook").disabled };
      net.requests.length = 0;
      dom.body.children.length = 0;
      fuNet.answers = [[/\/api\/scope-group\/grp_x\/workbook$/, { status: 409,
        body: { ok: false, code: "member_no_base", error: "“Lab 1” is not priced on one sheet. Make one sheet its base first." } }]];
      await q("#scope-workbook").fire("click");
      await tick();
      out.scope.v2Book.refused = { requests: net.requests.map((r) => r.path), saved: dom.body.children.length,
                                   note: q("#scope-note").textContent, disabled: q("#scope-workbook").disabled };
      fuNet.answers = [];
      // A project of ONE proposal (a group whose other scopes were deleted) has no project workbook
      // to offer: its own Files page is the workbook.
      page.open("scope-a");
      page.renderNotSent("scope-a", Object.assign({}, nsRow, { scope_count: 1, scope_members: [members[0]] }));
      out.scope.loneBook = /id="scope-workbook"/.test(dom.html);
    }

    // The sent drawer: the same card, in SEC_TABS, with the combined email's button.
    const sentData = JSON.parse(JSON.stringify(SCENARIOS.sent.data));
    sentData.proposal.project_name = "Acme HQ";
    page.open("scope-b");
    page.renderDetail("scope-b", sentData);
    out.scope.sent = { html: dom.html, eligible: page.eligible(),
                       missing: dom.lookups.filter((l) => !l.present).map((l) => l.id) };
    net.requests.length = 0;
    fuNet.answers = [[/\/api\/portal\/scope-group\/grp_x\/send(-all)?$/, { status: 409,
      body: { ok: false, error: "scopes_not_published", missing: ["scope-a", "scope-c"] } }]];
    await q("#scope-send").fire("click");
    await tick();
    out.scope.notPublished = { note: q("#scope-note").textContent,
                               requests: net.requests.filter((r) => /scope-group/.test(r.path)) };
    fuNet.answers = [[/\/api\/portal\/scope-group\/grp_x\/send(-all)?$/, { status: 200,
      body: { ok: true, already_sent: false, emailed: ["a@x.test", "b@x.test"] } }]];
    await q("#scope-send").fire("click");
    await tick();
    out.scope.sentOk = { note: q("#scope-note").textContent };
  } catch (e) {
    out.errors.scope = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
  } finally {
    fuNet.answers = [];
    for (const r of scopeAdded) BOARD_ROWS.splice(BOARD_ROWS.indexOf(r), 1);
  }

  // ── one proposal or several (2026-10-27, plan step 7) ───────────────────────
  // The card shows ONLY on a project with two or more proposals, and nowhere offers a new scope.
  // Rendered for real in both drawers: a project of one (no group, and a group left with one live
  // member), a project whose only sibling is not on the board yet, and a project of one that gains a
  // sibling and is painted again.
  const oneAdded = [];
  try {
    out.one = {};
    const q = (sel) => dom.query(sel);
    const sentData = () => {
      const d = JSON.parse(JSON.stringify(SCENARIOS.sent.data));
      d.proposal.project_name = "Solo Co";
      return d;
    };
    const card = () => ({ html: dom.html, eligible: page.eligible() });
    const soloSent = { proposal_id: "solo-s", project_name: "Solo Co", proposal_status: "sent" };
    const soloNs = { proposal_id: "solo-n", project_name: "Solo Co", not_sent: true,
      drafted_at: "2026-10-20T10:00:00Z", estimator_email: "kyle@wetreadwell.com" };
    // A group whose other member was archived: _stamp_scopes still says scope_count 1.
    const lone = { proposal_id: "lone-s", project_name: "Solo Co", proposal_status: "sent",
      scope_group: "grp_l", scope_label: "Base Bid 1", scope_index: 1, scope_count: 1,
      scope_members: [{ id: "lone-s", label: "Base Bid 1", on_board: true, sent: true }] };
    // Its only sibling is not on the board yet: still two proposals.
    const offBoard = { proposal_id: "pair-s", project_name: "Solo Co", proposal_status: "sent",
      scope_group: "grp_p", scope_label: "Base Bid 1", scope_index: 1, scope_count: 2, scope_send_pending: true,
      scope_members: [{ id: "pair-s", label: "Base Bid 1", on_board: true, sent: true },
                      { id: "pair-c", label: "Base Bid 2", on_board: false, sent: false, proposal_of: "pair-s" }] };
    const offBoardNs = Object.assign({}, offBoard, { proposal_id: "pair-n", proposal_status: undefined,
      not_sent: true, drafted_at: "2026-10-20T10:00:00Z", estimator_email: "kyle@wetreadwell.com",
      scope_members: [{ id: "pair-n", label: "Base Bid 1", on_board: true },
                      { id: "pair-c", label: "Base Bid 2", on_board: false }] });
    const grows = { proposal_id: "grow-s", project_name: "Solo Co", proposal_status: "sent" };
    BOARD_ROWS.push(soloSent, soloNs, lone, offBoard, offBoardNs, grows);
    oneAdded.push(soloSent, soloNs, lone, offBoard, offBoardNs, grows);
    page.setBoard(BOARD_ROWS);

    page.open("solo-s"); page.renderDetail("solo-s", sentData()); out.one.soloSent = card();
    page.open("solo-n"); page.renderNotSent("solo-n", soloNs); out.one.soloNotSent = card();
    page.open("lone-s"); page.renderDetail("lone-s", sentData()); out.one.loneSent = card();
    page.open("pair-s"); page.renderDetail("pair-s", sentData()); out.one.offBoardSent = card();
    nav.length = 0;
    const offOpen = dom.queryAll("[data-scope-open]");
    for (const b of offOpen) await b.fire("click");
    out.one.offBoardNav = nav.slice();
    page.open("pair-n"); page.renderNotSent("pair-n", offBoardNs); out.one.offBoardNotSent = card();
    // A project of one, then the server makes it a group of two and the poll paints again.
    page.open("grow-s"); page.renderDetail("grow-s", sentData()); out.one.growBefore = card();
    Object.assign(grows, { scope_group: "grp_g", scope_label: "Base Bid 1", scope_index: 1, scope_count: 2,
      scope_send_pending: true,
      scope_members: [{ id: "grow-s", label: "Base Bid 1", on_board: true, sent: true },
                      { id: "grow-c", label: "Base Bid 2", on_board: true, sent: false, proposal_of: "grow-s" }] });
    page.setBoard(BOARD_ROWS);
    // No page.open: the poll's own repaint, past the drawer's signature guard.
    page.renderDetail("grow-s", sentData()); out.one.growAfter = card();
    out.one.growSendPresent = !!q("#scope-send");
  } catch (e) {
    out.errors.one = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
  } finally {
    for (const r of oneAdded) BOARD_ROWS.splice(BOARD_ROWS.indexOf(r), 1);
    page.setBoard(BOARD_ROWS);
  }

  // ── the project's one email, told honestly (2026-10-24 hardening) ─────────────
  // A portal that reports the email's state (`scope_send`, main.py _scope_send_view): the button
  // names what it will send, and every answer of the send is PRESSED through the real wireScope and
  // worded by the real scopeSendOutcome: nobody reached, some reached (and the retry of only those),
  // a scope left out, nothing new, a sent scope the portal does not link yet, an old portal's bare
  // 404, and the tool's own portal_not_ready.
  const honestAdded = [];
  try {
    out.honest = {};
    const members = [{ id: "hs-a", label: "Breakroom", on_board: true, sent: true },
                     { id: "hs-b", label: "Lab 1", on_board: true, sent: true },
                     { id: "hs-c", label: "Lab 2", on_board: false, sent: false }];
    const view = { announced: true, pending: ["hs-b", "hs-c"], new: 1, revised: 1, not_included: [],
                   label: "Email again: 1 new, 1 revised", chip: "Email again: 1 new, 1 revised", mine: true };
    const row = { proposal_id: "hs-b", project_name: "Acme HQ", proposal_status: "sent",
      scope_group: "grp_h", scope_label: "Lab 1", scope_index: 2, scope_count: 3, scope_members: members,
      scope_send: view };
    BOARD_ROWS.push(row);
    honestAdded.push(row);
    page.setBoard(BOARD_ROWS);
    const q = (sel) => dom.query(sel);
    const sentData = JSON.parse(JSON.stringify(SCENARIOS.sent.data));
    sentData.proposal.project_name = "Acme HQ";
    const press = async (sel, answer) => {
      net.requests.length = 0;
      fuNet.answers = [[/\/api\/portal\/scope-group\/grp_h\/send(-all)?$/, answer]];
      await q(sel).fire("click");
      await tick();
      return { note: q("#scope-note").textContent,
               retryShown: q("#scope-retry-line").style.display !== "none",
               requests: net.requests.filter((r) => /scope-group/.test(r.path)) };
    };
    page.open("hs-b");
    page.renderDetail("hs-b", sentData);
    out.honest.html = dom.html;
    out.honest.noOne = await press("#scope-send", { status: 200,
      body: { ok: true, results: [{ email: "a@x.test", delivered: false }, { email: "b@x.test", delivered: false }] } });
    out.honest.legacyNoOne = await press("#scope-send", { status: 200,
      body: { ok: true, already_sent: false, send_no: null, emailed: [] } });
    out.honest.failed502 = await press("#scope-send", { status: 502,
      body: { ok: false, error: "delivery_failed", results: [{ email: "a@x.test", delivered: false }] } });
    out.honest.partial = await press("#scope-send", { status: 200,
      body: { ok: true, results: [{ email: "a@x.test", delivered: true }, { email: "b@x.test", delivered: false }],
              not_included: ["hs-c"] } });
    // THE POLL (refreshLive re-runs openDetail every 12s, and a send that reached anybody reloads):
    // the drawer is REBUILT, and the portal now calls every scope emailed. A fresh element has no
    // inline style in this fake DOM, so "shown" reads the markup's own style until a script sets one.
    const shown = (sel) => {
      const el = q(sel);
      if (el.style.display !== undefined) return el.style.display !== "none";
      const m = new RegExp('id="' + sel.slice(1) + '"[^>]*>').exec(dom.html);
      return !!m && !/display:\s*none/.test(m[0]);
    };
    const repaint = () => {
      page.open("hs-b");
      page.renderDetail("hs-b", JSON.parse(JSON.stringify(sentData)));
      return { note: q("#scope-note").textContent, retryShown: shown("#scope-retry-line"),
               allSentShown: /id="scope-all-sent"/.test(dom.html) && shown("#scope-all-sent") };
    };
    row.scope_send = Object.assign({}, view, { pending: [], new: 0, revised: 0, label: null, chip: null, mine: false });
    out.honest.afterPoll = repaint();
    out.honest.retry = await press("#scope-retry", { status: 200,
      body: { ok: true, results: [{ email: "b@x.test", delivered: true }] } });
    out.honest.afterRetryPoll = repaint();
    row.scope_send = view;
    page.open("hs-b");
    page.renderDetail("hs-b", JSON.parse(JSON.stringify(sentData)));
    out.honest.nothing = await press("#scope-send", { status: 409, body: { ok: false, error: "nothing_to_send" } });
    out.honest.notFound = await press("#scope-send", { status: 404, body: { detail: "Not Found" } });
    out.honest.notReady = await press("#scope-send", { status: 409,
      body: { ok: false, code: "portal_not_ready", error: "The customer portal has not been updated for projects with several proposals yet." } });
    out.honest.sentMissing = await press("#scope-send", { status: 409,
      body: { ok: false, error: "scopes_not_published", missing: ["hs-a", "hs-c"] } });
    // THE SEND-ALL'S OWN REFUSALS (2026-10-27): the press published nothing, or stopped midway, and
    // emailed nobody. The server's sentence names each proposal; the drawer says it as it is.
    out.honest.sendAllBlocked = await press("#scope-send", { status: 409,
      body: { ok: false, code: "not_ready_to_send", blocked: [{ id: "hs-c", label: "Lab 2", error: "x" }],
              error: "Nothing was sent. Lab 2: build its files on its Files page first." } });
    out.honest.sendAllPublishFailed = await press("#scope-send", { status: 502,
      body: { ok: false, code: "publish_failed", published: [{ id: "hs-b", label: "Lab 1", revision_no: 2 }],
              failed: { id: "hs-c", label: "Lab 2" },
              error: "Nothing was emailed. Lab 2 could not be published (Portal error.). Lab 1 was published and will go in the email. Press the button again in a minute to finish." } });
    // PROPOSALS THAT WERE NEVER BUILT (Hanz, 2026-10-28): the drawer starts Send all's walk
    // (window.TWSendAll, send-all-chain.js) with the list and a way back to this drawer, and says it
    // is building them; a page that cannot walk says the server's manual sentence and gives the
    // button back. Then the way back: the drawer reopened with `sendall_resume` presses ONCE.
    {
      const NEEDS = { status: 409, body: { ok: false, code: "needs_build", build: [{ id: "hs-c", label: "Lab 2" }],
        error: "Nothing was sent. Lab 2 has never been built. Open its Proposal step and press Continue to Done, then send again." } };
      const started = [];
      let walks = true;
      windowStub.TWSendAll = { start: (o) => { started.push(o); return walks; }, take: () => null };
      locationStub.pathname = "/portal.html";
      locationStub.search = "?open=hs-b";
      page.open("hs-b");
      page.renderDetail("hs-b", JSON.parse(JSON.stringify(sentData)));
      out.honest.needsBuild = await press("#scope-send", NEEDS);
      out.honest.needsBuild.started = started.slice();
      out.honest.needsBuild.disabled = q("#scope-send").disabled;
      walks = false;
      page.open("hs-b");
      page.renderDetail("hs-b", JSON.parse(JSON.stringify(sentData)));
      out.honest.needsBuildNoWalk = await press("#scope-send", NEEDS);
      out.honest.needsBuildNoWalk.disabled = q("#scope-send").disabled;
      // Back from the walk: take() hands it over once, for this project.
      const asked = [];
      let handed = 0;
      windowStub.TWSendAll = {
        start: (o) => { started.push(o); return true; },
        take: (params, group) => {
          asked.push([params.get("sendall_resume"), group]);
          return handed++ === 0 && group === "grp_h" ? { stash: null, built: ["hs-c"] } : null;
        } };
      locationStub.search = "?open=hs-b&sendall_resume=T9";
      net.requests.length = 0;
      fuNet.answers = [[/\/api\/portal\/scope-group\/grp_h\/send(-all)?$/, { status: 200,
        body: { ok: true, results: [{ email: "a@x.test", delivered: true }] } }]];
      const startsBefore = started.length;
      page.open("hs-b");
      page.renderDetail("hs-b", JSON.parse(JSON.stringify(sentData)));
      await tick();
      page.open("hs-b");                       // the poll's repaint: nothing is pressed again
      page.renderDetail("hs-b", JSON.parse(JSON.stringify(sentData)));
      await tick();
      out.honest.resumed = { asked, requests: net.requests.filter((r) => /scope-group/.test(r.path)),
                             note: q("#scope-note").textContent, startedAgain: started.length - startsBefore };
      // A resumed press answered needs_build AGAIN never starts another walk.
      handed = 0;
      net.requests.length = 0;
      fuNet.answers = [[/\/api\/portal\/scope-group\/grp_h\/send(-all)?$/, NEEDS]];
      page.open("hs-b");
      page.renderDetail("hs-b", JSON.parse(JSON.stringify(sentData)));
      await tick();
      out.honest.resumedNeedsBuild = { requests: net.requests.filter((r) => /scope-group/.test(r.path)).length,
                                       note: q("#scope-note").textContent, startedAgain: started.length - startsBefore };
      delete windowStub.TWSendAll;
      delete locationStub.pathname;
      locationStub.search = "";
      page.open("hs-b");
      page.renderDetail("hs-b", JSON.parse(JSON.stringify(sentData)));
    }
    // Nothing new to email: no button, the reason instead.
    row.scope_send = Object.assign({}, view, { pending: [], new: 0, revised: 0, label: null, chip: null, mine: false });
    page.renderDetail("hs-b", sentData);
    out.honest.allSentHtml = dom.html;
    // A SEND WHOSE RESULT WAS LOST (findings 9 and 16): the portal reports Lab 1 as unknown, not
    // pending, so there is no ordinary button; the drawer says so and offers an explicit resend.
    row.scope_send = Object.assign({}, view, { pending: [], new: 0, revised: 0, label: null, chip: null,
      mine: true, unknown: ["hs-b"], unknown_text: "The result of the last send was lost. Check the thread, then send again." });
    page.open("hs-b");
    page.renderDetail("hs-b", JSON.parse(JSON.stringify(sentData)));
    out.honest.lostHtml = dom.html;
    out.honest.lostResend = await press("#scope-resend-unknown", { status: 200,
      body: { ok: true, recorded: true, results: [{ email: "a@x.test", delivered: true }] } });
    page.open("hs-b");
    page.renderDetail("hs-b", JSON.parse(JSON.stringify(sentData)));
    out.honest.lostNothing = await press("#scope-resend-unknown", { status: 409,
      body: { ok: false, error: "nothing_to_send", not_included: [], unknown: ["hs-b"] } });
    out.honest.notRecorded = await press("#scope-resend-unknown", { status: 503,
      body: { ok: false, error: "send_not_recorded", emailed: [] } });
    out.honest.sentUnrecorded = await press("#scope-resend-unknown", { status: 200,
      body: { ok: true, recorded: false, results: [{ email: "a@x.test", delivered: true }] } });
    // ROUND 3, A SEND IN FLIGHT: the portal now reports Lab 1 as in flight (inflight_scope_ids),
    // neither pending nor lost. The poll rebuilds the drawer: it says an email is on its way, never
    // "the customer has every scope", and the unrecorded send's sentence is still on screen
    // (SCOPE_SEND_NOTICE) without offering a retry nobody needs.
    row.scope_send = Object.assign({}, view, { pending: [], new: 0, revised: 0, label: null, chip: null,
      mine: false, unknown: [], unknown_text: null, inflight: ["hs-b"] });
    out.honest.unrecordedPoll = repaint();
    out.honest.inflightHtml = dom.html;
    // ROUND 3, NOT PUBLISHED YET: Lab 2 is in the project but not published (the portal's
    // not_included). With nothing else to send the drawer says what to do, never "the customer has
    // every scope"; with two of them it says so in the plural; and a send the portal answers
    // nothing_to_send because of it says the same.
    row.scope_send = Object.assign({}, view, { pending: [], new: 0, revised: 0, label: null, chip: null,
      mine: false, unknown: [], unknown_text: null, inflight: [], not_included: ["hs-c"] });
    page.open("hs-b");
    page.renderDetail("hs-b", JSON.parse(JSON.stringify(sentData)));
    out.honest.unpublishedHtml = dom.html;
    // Two scopes the customer does not have (Breakroom here never sent): the plural.
    row.scope_send = Object.assign({}, row.scope_send, { not_included: ["hs-a", "hs-c"] });
    row.scope_members = members.map((m) => (m.id === "hs-a" ? Object.assign({}, m, { sent: false }) : m));
    page.open("hs-b");
    page.renderDetail("hs-b", JSON.parse(JSON.stringify(sentData)));
    out.honest.unpublishedTwoHtml = dom.html;
    row.scope_members = members;
    // A SENT PARENT NOT ADOPTED YET (TK2 review): Breakroom was emailed as an ordinary proposal
    // before it gained scopes, so its portal row has no scope_group and the portal lists it in
    // not_included. It is `sent`: never told to be published again.
    page.open("hs-b");
    page.renderDetail("hs-b", JSON.parse(JSON.stringify(sentData)));
    out.honest.sentApartHtml = dom.html;
    row.scope_send = Object.assign({}, row.scope_send, { not_included: ["hs-a"] });
    page.open("hs-b");
    page.renderDetail("hs-b", JSON.parse(JSON.stringify(sentData)));
    out.honest.sentApartOnlyHtml = dom.html;
    row.scope_send = Object.assign({}, view, { not_included: ["hs-c"] });
    page.open("hs-b");
    page.renderDetail("hs-b", JSON.parse(JSON.stringify(sentData)));
    out.honest.unpublishedWithButtonHtml = dom.html;
    out.honest.nothingUnpublished = await press("#scope-send", { status: 409,
      body: { ok: false, error: "nothing_to_send", not_included: ["hs-c"], unknown: [] } });
    out.honest.nothingUnpublishedLost = await press("#scope-send", { status: 409,
      body: { ok: false, error: "nothing_to_send", not_included: ["hs-c"], unknown: ["hs-b"] } });
    out.honest.nothingSentApart = await press("#scope-send", { status: 409,
      body: { ok: false, error: "nothing_to_send", not_included: ["hs-a", "hs-c"], unknown: [] } });
  } catch (e) {
    out.errors.honest = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
  } finally {
    fuNet.answers = [];
    for (const r of honestAdded) BOARD_ROWS.splice(BOARD_ROWS.indexOf(r), 1);
  }

  // ── THE GMAIL BUTTON (#956) ────────────────────────────────────────────────────────────────
  // The sent drawer's Follow-up tab draws the slot of the REAL gmail-connect.js (window.TWGmailConnect),
  // with the state it last read; the unsent drawer draws none (spec #955, decision 13). Every other
  // scenario runs WITHOUT the module, which is how a page that failed to load it still renders.
  try {
    const G = require(path.join(ROOT, "js", "gmail-connect.js"));
    // Write email's pop-up (#957) is appended to the page's body, outside the drawer: a body that
    // keeps what is appended to it, so the pop-up's markup can be read back.
    const popBody = { kids: [], appendChild(n) { this.kids.push(n); n.parentNode = this; return n; },
                      removeChild(n) { this.kids = this.kids.filter((k) => k !== n); return n; } };
    const g = G.create({
      document: { body: popBody, createElement: () => ({ innerHTML: "" }), getElementById: () => null },
      location: { pathname: "/portal.html", search: "" }, history: {},
      fetch: async () => ({ ok: true, json: async () => ({ ok: true, gmail: {
        available: true, connected: true, email: "kyle@wetreadwell.com",
        connected_at: "2026-12-03T08:15:00-06:00", message: null, dropped: false } }) }),
      base: () => "", authHeaders: () => ({}), go() {}, confirm: () => false,
    });
    await g.refresh();
    windowStub.TWGmailConnect = g;
    const s = SCENARIOS.approved;
    page.open(s.pid);
    // Two contacts, the second un-ticked under "Who gets chased": Write email goes To both.
    const sentData = JSON.parse(JSON.stringify(s.data));
    sentData.recipients = ["hdlcruz03@gmail.com", "ap@x.com"];
    sentData.recipient_activity = [
      { email: "hdlcruz03@gmail.com", name: "Hanz", followups: true },
      { email: "ap@x.com", name: "Ann", followups: false }];
    page.renderDetail(s.pid, sentData);
    const sentHtml = dom.html;
    // Write email, pressed on that drawer: the pop-up from what the drawer handed the script.
    g.openCompose(s.pid);
    const composeHtml = popBody.kids.map((k) => k.innerHTML).join("");
    g.closeCompose();
    // The draft was saved (#957): the open drawer reads its payload again, so "What has been done"
    // gains its line. The event's pid comes from the pop-up as a string; another Project's event
    // leaves this drawer alone.
    const detailGets = () => net.requests
      .filter((r) => r.method === "GET" && /^\/api\/portal\/proposal\/[^/]+$/.test(r.path)).map((r) => r.path);
    detailFetch.data = JSON.parse(JSON.stringify(sentData));
    net.requests.length = 0;
    await page.gmailDraftSaved({ detail: { pid: String(s.pid) } });
    for (let i = 0; i < 6; i++) await tick();
    const savedOpen = detailGets();
    net.requests.length = 0;
    await page.gmailDraftSaved({ detail: { pid: "another-project" } });
    for (let i = 0; i < 6; i++) await tick();
    const savedOther = detailGets();
    detailFetch.data = null;
    page.open("notsent");
    page.renderNotSent("notsent", BOARD_ROWS.find((r) => r.proposal_id === "notsent"));
    const notSentHtml = dom.html;
    // A sent Proposal whose portal is not answering: the connection is the person's, not the
    // portal's, so its Follow-up tab still draws the slot (and Google's result has somewhere to show).
    page.open("unknown");
    page.renderPortalUnknown("unknown", BOARD_ROWS.find((r) => r.proposal_id === "unknown"));
    out.gmail = { sentHtml, notSentHtml, unknownHtml: dom.html, pid: s.pid, composeHtml,
                  savedOpen, savedOther };
  } catch (e) {
    out.errors.gmail = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
  } finally {
    delete windowStub.TWGmailConnect;
  }

  // ── ADD TO BD (#1031) ──────────────────────────────────────────────────────────────────────────
  // The REAL bd-drawer-add.js (window.TWBdAdd), told by a stubbed /api/bd/me who is signed in. The head
  // action is on a sent Direct and a sent GC Project for a BD salesperson, and nowhere else: not on an
  // unsent drawer, a Test Project (flagged, or by its name), a scope still waiting for its project's one
  // email, a Project whose portal is not answering, for a tool user with no BD login or for a BD manager.
  // Every other scenario runs WITHOUT the module, which is how a page that failed to load it renders.
  out.bdAdd = {};
  const bdAdded = [];
  try {
    const B = require(path.join(ROOT, "js", "bd-drawer-add.js"));
    const bdMeAs = (status, role, review) => (status === 200
      ? { status, body: { ok: true, user: { id: 1, name: "Avery Quill", role }, can: { review_potential: review } } }
      : { status, body: { ok: false, message: "You don't have a BD role." } });
    const module = async (res) => {
      const b = B.create({ document: { body: { appendChild() {} }, createElement: () => ({}), getElementById: () => null },
        fetch: async () => ({ ok: true, json: async () => ({ ok: true, items: [] }) }), base: () => "",
        authHeaders: () => ({}), bdMe: async () => res });
      b.headHtml("warm-up", "");
      for (let i = 0; i < 6; i++) await tick();
      return b;
    };
    const sentPayload = (name) => payload({
      proposal: { project_name: name, customer_email: "dave@x.com", url: PORTAL_URL, token: URL_TOKEN,
                  proposal_status: "sent", deposit_status: "pending", contacts_status: "pending",
                  followup_state: { enrolled: true, enabled: true } },
      approval: null, contacts: [], deposits: [], recipient_activity: [], followups: [] });
    const rows = {
      direct: { proposal_id: "bda-direct", project_name: "Old Mill Retrofit", proposal_status: "sent",
                audience: "Direct", sent_at: "2026-03-02T15:00:00Z", unread: 0 },
      gc: { proposal_id: "bda-gc", project_name: "Bluestem Dock", proposal_status: "sent", audience: "GC",
            sent_at: "2026-10-20T15:00:00Z", unread: 0 },
      test: { proposal_id: "bda-test", project_name: "Fairway Dock", proposal_status: "sent", is_test: true,
              audience: "GC", unread: 0 },
      testByName: { proposal_id: "bda-testname", project_name: "Test Warehouse", proposal_status: "sent",
                    unread: 0 },
      scopePending: { proposal_id: "bda-pending", project_name: "Office Wing", proposal_status: "sent",
                      scope_group: "g-1", scope_label: "Office", scope_index: 1, scope_count: 2,
                      scope_send_pending: true, unread: 0 },
      pendingAlone: { proposal_id: "bda-alone", project_name: "Kiln Room", proposal_status: "sent",
                      scope_send_pending: true, unread: 0 },
    };
    for (const r of Object.values(rows)) { BOARD_ROWS.push(r); bdAdded.push(r); }
    const paintAs = async (res, gmail) => {
      windowStub.TWBdAdd = await module(res);
      const got = {};
      for (const [k, r] of Object.entries(rows)) {
        page.open(r.proposal_id);
        page.renderDetail(r.proposal_id, sentPayload(r.project_name));
        got[k] = dom.html;
      }
      page.open("notsent");
      page.renderNotSent("notsent", BOARD_ROWS.find((r) => r.proposal_id === "notsent"));
      got.notSent = dom.html;
      page.open("unknown");
      page.renderPortalUnknown("unknown", BOARD_ROWS.find((r) => r.proposal_id === "unknown"));
      got.unknown = dom.html;
      delete windowStub.TWBdAdd;
      return got;
    };
    out.bdAdd.salesperson = await paintAs(bdMeAs(200, "salesperson", true));
    out.bdAdd.admin = await paintAs(bdMeAs(200, "admin", true));
    out.bdAdd.manager = await paintAs(bdMeAs(200, "manager", false));
    out.bdAdd.noLogin = await paintAs(bdMeAs(403));
    // Beside the REAL Gmail buttons, connected: Add to BD, then Gmail Connected, Disconnect Gmail, the X.
    const G = require(path.join(ROOT, "js", "gmail-connect.js"));
    const g = G.create({
      document: { body: { appendChild() {} }, createElement: () => ({ innerHTML: "" }), getElementById: () => null },
      location: { pathname: "/portal.html", search: "" }, history: {},
      fetch: async () => ({ ok: true, json: async () => ({ ok: true, gmail: {
        available: true, connected: true, email: "kyle@wetreadwell.com",
        connected_at: "2026-12-03T08:15:00-06:00", message: null, dropped: false } }) }),
      base: () => "", authHeaders: () => ({}), go() {}, confirm: () => false,
    });
    await g.refresh();
    windowStub.TWGmailConnect = g;
    windowStub.TWBdAdd = await module(bdMeAs(200, "salesperson", true));
    page.open("bda-direct");
    page.renderDetail("bda-direct", sentPayload("Old Mill Retrofit"));
    out.bdAdd.withGmail = dom.html;
  } catch (e) {
    out.errors.bdAdd = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
  } finally {
    delete windowStub.TWBdAdd;
    delete windowStub.TWGmailConnect;
    for (const r of bdAdded) BOARD_ROWS.splice(BOARD_ROWS.indexOf(r), 1);
  }

  // ── "The automatic emails are done for this step" (#959) ─────────────────────────────────────
  // The note above the Follow-up tab's draft buttons, worked out in the browser from what the tab
  // already has: the follow-up log, the status, the automation switch and the opens. Each case is
  // a real drawer paint on a board row shaped like the pipeline's (sent_at and the view stamps
  // live on the ROW, not the detail payload), and the Python side reads the Follow-up panel back.
  //
  // The proposal was sent on Aug 1; the cadence's emails follow it. `auto` builds one log line the
  // way the follow-up worker writes it.
  const auto = (template, at, audience) => ({ kind: "auto_email", created_at: at,
    detail: { template, audience: audience || "customer" } });
  const SENT = "2026-08-01T14:00:00Z";
  const NV1 = auto("not_viewed", "2026-08-04T14:00:00Z");
  const NV2 = auto("not_viewed_2", "2026-08-07T14:00:00Z");
  const OP1 = auto("next_steps", "2026-08-05T14:00:00Z");
  const OP2 = auto("second_nudge", "2026-08-09T14:00:00Z");
  const doneCases = {
    // NOT OPENED STEP. One email gone: the tool is still chasing, so no note yet.
    notOpenedFirstOnly: { followups: [NV1] },
    // Both of the not-opened step's emails gone, and still nobody has opened it.
    notOpenedBoth: { followups: [NV2, NV1] },
    // A NEW STEP: the customer opened it after the not-opened emails ran out. The opened step's
    // emails have not gone yet, so the note goes away. Once through the per-contact stamp, once
    // through the proposal's own first-open stamp.
    openedAfterBoth: { followups: [NV2, NV1],
      recipient_activity: [{ email: "dave@x.com", name: "Dave", viewed_at: "2026-08-10T15:00:00Z",
                             last_viewed_at: "2026-08-10T15:00:00Z", view_count: 1, followups: true }] },
    openedAfterBothRowStamp: { followups: [NV2, NV1],
      row: { viewed_at: "2026-08-10T15:00:00Z", last_viewed_at: "2026-08-10T15:00:00Z" } },
    // OPENED STEP. One email gone: no note. Both gone: the note.
    openedFirstOnly: { followups: [OP1], row: { viewed_at: "2026-08-02T15:00:00Z" } },
    openedBoth: { followups: [OP2, OP1], row: { viewed_at: "2026-08-02T15:00:00Z" } },
    // A saved Gmail draft is a NOTE in the log. It does not move the step, so the note stays.
    openedBothThenDraftNote: { followups: [
      { kind: "staff_note", created_at: "2026-08-10T15:00:00Z", by: "kyle@wetreadwell.com",
        detail: { note: "AI draft saved to Gmail" } }, OP2, OP1],
      row: { viewed_at: "2026-08-02T15:00:00Z" } },
    // A REVISION WAS SENT after the step's 2nd email: the latest send starts a new step, so the
    // emails from before it no longer count.
    revisedAfterBoth: { followups: [OP2, OP1], row: { viewed_at: "2026-08-02T15:00:00Z",
                                                     sent_at: "2026-08-11T14:00:00Z" } },
    // THE 2ND EMAIL WAS SKIPPED (somebody logged a call, so the worker skipped it), or that step's
    // 2nd email is switched off and the estimator was told after the 1st. Either way the 2nd email
    // never went, so no note.
    secondSkipped: { followups: [
      { kind: "staff_note", created_at: "2026-08-07T14:00:00Z",
        detail: { action: "followup_skipped" } },
      { kind: "staff_call", created_at: "2026-08-06T14:00:00Z", by: "kyle@wetreadwell.com",
        detail: { note: "Talked to Dave" } }, NV1] },
    secondSwitchedOff: { followups: [
      auto("staff_followups_done", "2026-08-08T14:00:00Z", "staff"), NV1] },
    // CLOSED SCOPES: both emails gone, but the Scope is Approved, Lost or on hold.
    approved: { followups: [OP2, OP1], status: "approved", row: { viewed_at: "2026-08-02T15:00:00Z" } },
    lost: { followups: [OP2, OP1], status: "closed_lost", row: { viewed_at: "2026-08-02T15:00:00Z" },
            state: { closed_lost_reason: "price" } },
    onHold: { followups: [{ kind: "staff_note", created_at: "2026-08-10T12:00:00Z",
                            detail: { action: "paused", reason: "project_on_hold", until: "2026-12-21" } },
                          OP2, OP1],
              row: { viewed_at: "2026-08-02T15:00:00Z" }, state: { paused_until: "2026-12-21" } },
    // AUTOMATION OFF: nothing was chasing it, so "the automatic emails are done" says nothing true.
    automationOff: { followups: [NV2, NV1], state: { enabled: false } },
    // No GC-board case: both boards are portal.html and this same renderDetail, and the note reads
    // neither PIPELINE (not lifted here, so reading it would throw) nor the row's audience.
  };
  const doneAdded = [];
  out.doneNote = {};
  try {
    for (const [name, c] of Object.entries(doneCases)) {
      const pid = "done-" + name;
      const status = c.status || "sent";
      const state = Object.assign({ enrolled: true, enabled: true }, c.state || {});
      const row = Object.assign({ proposal_id: pid, project_name: "Done " + name, proposal_status: status,
                                  sent_at: SENT, assigned_estimator: "kyle@wetreadwell.com", unread: 0,
                                  followup_state: state }, c.row || {});
      BOARD_ROWS.push(row);
      doneAdded.push(row);
      page.open(pid);
      page.renderDetail(pid, payload({
        proposal: { project_name: row.project_name, customer_email: "dave@x.com", url: PORTAL_URL,
                    token: URL_TOKEN, proposal_status: status, deposit_status: "pending",
                    contacts_status: "pending", assigned_estimator: "kyle@wetreadwell.com",
                    followup_state: state },
        approval: status === "approved" ? payload().approval : null,
        contacts: [], deposits: [], messages: [],
        recipient_activity: c.recipient_activity || [],
        followups: c.followups,
      }));
      out.doneNote[name] = dom.html;
    }
  } catch (e) {
    out.errors.doneNote = e.constructor.name + ": " + e.message + "\n" + (e.stack || "");
  } finally {
    for (const r of doneAdded) BOARD_ROWS.splice(BOARD_ROWS.indexOf(r), 1);
  }

  console.log(JSON.stringify(out));
})();
