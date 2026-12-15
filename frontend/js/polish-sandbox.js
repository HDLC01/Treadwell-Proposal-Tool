// The polish BETA's sandbox: the beta never edits a live customer bid.
//
// WHY THIS IS ITS OWN FILE NOW.
//
// It lived inside js/polish-estimate.js while the beta was one page. The beta is two pages: the
// calculator (polish-estimate.html) writes the takeoff, and the beta intake form
// (polish-intake.html) writes the five job-condition toggles that used to be the calculator's
// step 2. Both need the same guarantee, and the intake page needs it if anything MORE than the
// calculator does — it opens straight onto whatever project you came from and saves a toggle
// within a second of the first click, so an unprotected intake page writing `conditions` onto a
// real live draft is precisely the edit this code exists to prevent.
//
// EVERY FUNCTION BODY BELOW WAS MOVED VERBATIM out of js/polish-estimate.js. This was an
// extraction, not a rewrite: the sandbox is the one thing standing between the beta and a
// customer's bid, and four defects were found in that page in a single day, so its behaviour is
// not up for tidying while it changes files. The comments came with the bodies, because each one
// records a defect somebody already paid for.
//
// WHAT THE BLOCK USED TO TAKE FROM THE PAGE IT LIVED IN, AND WHERE THAT WENT.
//
//   * `$(id)` — the one-line document.getElementById helper. COPIED into this file; there is
//     nothing worth sharing in two lines.
//   * `adopt(blob)` — the page's model-adopting callback. Now a PARAMETER of enterSandbox, since
//     the two pages adopt different models (the calculator rebuilds its worksheet cell map, the
//     intake page rebuilds its conditions) and this module cannot know either of them.
//   * `state` — the page's copy of the draft blob. Kept HERE too, read from TW.getState() at the
//     top of enterSandbox (which is exactly where the page's own `state` had just come from) and
//     re-pointed by adoptDraft. hasContent(state) and the copy's name both need it.
//
// TWO DELIBERATE ADDITIONS, both about there being a SECOND caller now:
//
//   * The three `$("loading").textContent = …` writes go through loadingNote(), which no-ops when
//     the page has no #loading element. Those writes are on the FAILURE path, and a throw there
//     would be caught by the caller and read as "carry on" — the one outcome with no undo. The
//     note banner (#sandbox-note) was already null-guarded and still is.
//   * repointWizardLinks() now also stamps ?d= onto the beta pages' own links. shared.js's
//     _WIZARD_PATH deliberately excludes /polish-intake.html and /polish-estimate.html, so those
//     hrefs arrive carrying no ?d= at all and the original rule — only touch a link shared.js
//     already stamped — walked straight past them.
(function () {
  "use strict";

  var $ = function (id) { return document.getElementById(id); };

  /** One drawn glyph out of js/icons.js, which every page loads before this file.
   *
   *  NEVER an emoji — an emoji is drawn by whatever font the machine has, cannot take the
   *  row's colour, and ignores every size token on the page. `typeof TWIcon` rather than
   *  `window.TWIcon` because the test harnesses lift these renderers into a bare Function
   *  scope with no `window`; an icons.js that failed to load then costs a page its pictures
   *  rather than its render.
   */
  function icon(name, size) {
    return typeof TWIcon === "function" ? TWIcon(name, size) : "";
  }

  // ── the beta is a sandbox: it never edits a live bid ────────────────────────
  //
  // Hanz, 2026-08-11: "The current polish excel sheet and the beta shuold be two different
  // workflows okay? The BETA is for testing and which means all data from that leads to the
  // 'test' Category of the proposals database." Asked what should happen when somebody opens a
  // REAL project in the beta, he chose: make a test copy, leave the real bid alone. It sits
  // under his standing rule from 2026-08-07: never test against a live Active project.
  //
  // So Kyle opening Nearman Creek here leaves Nearman Creek in Active exactly as it was, and
  // works on "Nearman Creek (beta test)" under Test. He can price one job both ways and compare
  // them, which is the whole reason the beta runs beside the old screen instead of replacing it.
  var BETA_SUFFIX = " (beta test)";

  // The draft blob this module is working ON, and the caller's own view of it. Reassigned
  // together by adopt(), because the page can switch drafts mid-boot: opening a real bid in the
  // beta works on a test copy instead (see enterSandbox), and leaving the caller rendering the
  // copy with the real bid's numbers still in hand would be the same silent mix-up in a
  // different direction.
  var state = {};
  var onAdopt = null;

  /** Point this module AND its caller at one draft's blob.
   *
   *  The caller's half is whatever it passed to enterSandbox: the calculator rebuilds its cell
   *  map and its worksheet model, the intake page rebuilds its conditions. Neither is this
   *  module's business — but both have to happen before anything is rendered from `blob`. */
  function adopt(blob) {
    state = blob || {};
    if (onAdopt) onAdopt(state);
  }

  /** The page's "stopped here, and why" line, when the page has somewhere to put it.
   *
   *  Null-guarded because this module has two callers now. Every use is on a failure path, where
   *  a throw would be swallowed by the caller's try and read as "carry on and open the project
   *  you were given" — which is the live-bid edit, arrived at by accident. */
  function loadingNote(msg) {
    var el = $("loading");
    if (el) el.textContent = msg;
  }

  /** The copy's id is DERIVED from the source's, not minted.
   *
   *  Idempotence is the reason, and there is no other cheap way to get it. Reopening the beta on
   *  the same real project has to find the copy it made last time or it mints a second, third and
   *  fourth; the projects list cannot be searched for it (_build_summaries in backend/drafts.py
   *  selects a fixed set of columns, and a "copy of" field is not one of them); and the obvious
   *  alternative, a pointer written onto the SOURCE, is exactly the write this whole feature
   *  exists to avoid. A derived id needs neither: one GET answers whether the copy exists. It
   *  also reads plainly in the database, which matters when Kyle is looking at two rows for one
   *  job. */
  function sandboxIdFor(id) { return id + "-beta"; }

  /** Recognisable at a glance in the Proposals Database, and it never stacks up: run the logic
   *  twice and the name still ends in ONE " (beta test)". */
  function betaName(name) {
    var n = String(name == null ? "" : name).trim();
    if (!n) return "Untitled" + BETA_SUFFIX;
    return n.slice(-BETA_SUFFIX.length) === BETA_SUFFIX ? n : n + BETA_SUFFIX;
  }

  function draftUrl(id, tail) {
    return TW.resolveApiBase() + "/api/draft/" + encodeURIComponent(id) + (tail || "");
  }

  /** Has anything actually been typed into this draft yet?
   *
   *  __draft_id is not content: it is shared.js's ownership stamp, and shared.js writes a
   *  stamped-EMPTY blob on purpose (initDraftSync's 404 floor, and again when its hydration guard
   *  trips). Counting it would read "nobody has touched this" as "there is work here". Same rule,
   *  and the same reason, as flushEvictedBlob in shared.js. */
  function hasContent(blob) {
    if (!blob) return false;
    return Object.keys(blob).filter(function (k) { return k !== "__draft_id"; }).length > 0;
  }

  /** A draft's blob, or null when that id has never been saved.
   *
   *  READ ONLY, deliberately: no method, no body. This is the one call that touches the real
   *  project, and it must not be able to change it.
   *
   *  Anything other than 200/404 throws rather than answering. An indeterminate reply read as
   *  "not filed as a test" would copy a project needlessly; read as "filed" it would edit a live
   *  bid, which is the one outcome there is no undoing. The caller stops the page instead. */
  async function loadRow(id) {
    var res = await fetch(draftUrl(id), { headers: TW.authHeaders() });
    if (res.status === 404) return null;
    if (!res.ok) throw new Error("HTTP " + res.status);
    var body = await res.json();
    return (body && body.data) || {};
  }

  /** File a draft under the Projects page's Test tab.
   *
   *  The route is "/test". An earlier pass named it after the handler instead
   *  (api_test_flag_draft), got a silent 405 on every call, and the project sat in Active looking
   *  fine. projects.js has always posted to "/test" and this has to agree with it.
   *
   *  keepalive because the estimator can navigate while this is in flight; a plain fetch is
   *  cancelled on unload, same reason shared.js carries its own saves that way. */
  function fileAsTest(id) {
    return fetch(draftUrl(id, "/test"), {
      method: "POST",
      headers: TW.authHeaders(),
      body: JSON.stringify({ is_test: true }),
      keepalive: true,
    });
  }

  /** Write `blob` under `id` AS A TEST. Both callers are tests by definition (a project nobody has saved, which this page
   *  edits and files under Test, and the copy of a real bid): the body says is_test true, so the row is created already
   *  filed, and "saved" and "filed" are one fact that one answer reports. There is no second request to file it (a POST
   *  /test here used to follow, and its answer was never read): a save that landed is a project that is filed, and a save
   *  that did not throws. Nothing is lost by sending the flag on a copy: the page's later saves carry a blob that does not
   *  say it, and the server keeps what the row has (drafts.save_draft keep_server_owned). The caller's blob is not touched.
   *
   *  "Landed" is not res.ok: api_save_draft catches its own failures and answers 200 with
   *  {"ok": false, "error": ...}, so a save that never happened looks like a success to anyone
   *  checking the status alone. The caller must not say the project is filed when this threw. */
  async function saveThenFileAsTest(id, blob) {
    // NEVER ANOTHER PROJECT'S BLOB (X1, round 4, F5): a blob stamped for a different id is some other project's copy, and writing it under
    // this id would put that project's name, address and stamp into this row. enterSandbox stops before it gets here; this is the same
    // rule held at the one place that writes, so that no path, present or future, can send it.
    if (blob && blob.__draft_id && blob.__draft_id !== id) {
      throw new Error("refusing to save the copy stamped for " + blob.__draft_id + " under " + id);
    }
    // Told to shared.js first: a row with this content is THIS page's, so the page's next save does not take it for another page's (X1, round 5, C1).
    if (typeof TW.noteOwnSave === "function") TW.noteOwnSave(id, blob);
    var res = await fetch(draftUrl(id), {
      method: "PUT",
      headers: TW.authHeaders(),
      body: JSON.stringify({ data: Object.assign({}, blob, { is_test: true }) }),
      // NO keepalive, and this is the whole bug it caused. Chromium caps a keepalive request
      // body at ~64KiB per origin, and blowing that cap fails SYNCHRONOUSLY with
      // "TypeError: Failed to fetch" -- so this PUT died for any project whose draft is bigger
      // than that, the catch upstream reported "Couldn't make the test copy", and the beta
      // refused to open. It worked on small test projects and failed on every real bid, which
      // is the worst possible shape for a bug: fine in testing, broken in use. Measured on prod
      // 2026-09-10 against a live draft.
      //
      // shared.js's putDraft learned this in PR #456 ("putDraft's unconditional keepalive
      // silently drops large-draft autosaves") and made keepalive an opt-in argument for the
      // one case that needs it. This file kept its own copy of the old pattern and was missed.
      //
      // keepalive exists for a save racing PAGE TEARDOWN. This call is not that: it runs during
      // the sandbox's own startup, it is awaited, and the form is not shown until it resolves.
      // If the estimator does navigate away mid-flight the cost is that no test copy was made
      // and the next visit makes one -- which is a retry, not a loss.
    });
    var body = res.ok ? await res.json().catch(function () { return null; }) : null;
    if (!res.ok || (body && body.ok === false)) {
      throw new Error("save refused: " + ((body && body.error) || res.status));
    }
  }

  // ── what a test copy takes from its source ──────────────────────────────────────────────
  //
  // AN ALLOWLIST, NOT A DENYLIST. The copy used to be `Object.assign({}, source)` minus the four
  // keys the server owns, which carried everything else across, and "everything else" included the
  // spreadsheet's PRICE: priced_tabs, proposal_lump_sum, computed_bid. The copy is priced in
  // Estimating Tool v2, which writes none of the first two (it prices itself and writes only
  // computed_bid), so the Proposal step found the SOURCE's spreadsheet total sitting where v2's own
  // belonged, read the sheet's first, and printed it. A denylist cannot fix that: the next key the
  // spreadsheet learns to write is carried across the day it is added. A key has to be listed to be
  // copied, so a new one is left behind until somebody decides it belongs.
  //
  // What is on the list is what a PERSON typed, plus the v2 estimate itself. What is not is
  // everything derived from the spreadsheet, which the copy works out again, and everything the
  // server owns (is_test, archived, assigned_estimator: _SERVER_OWNED_KEYS in backend/drafts.py;
  // copying is_test across would file the copy as a test and then put it back in Active seconds
  // later, because this page PUTs the whole blob on every autosave). The ownership stamp
  // (__draft_id) belongs to the source, and shared.js stamps the copy itself.
  //
  //   * the project and intake answers both intake forms save, and the quantities typed on them;
  //   * the county, which the remodel tax reads (remodel_rate_override is the rate typed on the live
  //     estimate screen, which v2 reads ahead of the county);
  //   * `polish_estimate`, the v2 model, for a source that already has one;
  //   * `cell_values`, but only the job-condition cells (COPYABLE_CELLS below). The other cells are
  //     the spreadsheet's own working, which v2 never reads;
  //   * `tax_flags_per_sheet`, the estimate screen's mark that every sheet holds its OWN Taxable and
  //     Remodel answer. It is not a price. It says how the tax cells just above are to be read: on a split
  //     draft the job's answer is the base sheet's own cell and every other sheet keeps its own
  //     (js/work-types.js writeCellsFor). A copy that lost it would read a split project as an unsplit one,
  //     and v2's first save would write the base's answer over the Leveling and Gypsum options';
  //   * the two marks buildCopy writes itself, listed so that this is everything a copy can hold.
  var COPYABLE_KEYS = [
    "project_name", "address", "city", "state", "zip", "city_state", "architect", "approx_start_date",
    "bid_date", "deadline", "source", "work_areas", "audience", "work_type",
    "contact_name", "contact_company", "contact_email", "contact_phone", "contact_notes",
    "drawings_dated", "spec_section", "finish_tag", "plan_sheet", "addenda_count",
    "system_1_sf", "system_2_sf", "polish_sf", "polish_2_sf", "cove_1_lf", "cove_2_lf",
    "gyp_soft_sf", "gyp_hard_sf", "gyp_corridor_sf", "system_thickness", "num_systems",
    "county", "county_tax_rate", "county_remodel_rate", "county_notes", "remodel_rate_override",
    "polish_estimate", "cell_values", "tax_flags_per_sheet",
    "beta_sandbox_of", "beta_sandbox_of_name",
  ];

  // The job-condition cells: every cell a job condition writes (local, prevailing wage, taxable, remodel
  // tax, renovation, dye, joint filler, bulk discount), which is where a job's answers live and what the
  // v2 intake reads back. READ FROM THE ONE TABLE (js/work-types.js copyableCells, Phase 7), where it
  // used to be a second copy of the live intake's table kept equal by test_v2_routing_guard.py. Every
  // job type's cells are kept, not only polish's: the copy is of whatever the source job was, and the
  // job's answers are the same cells on any of them. A condition added to the table is copied from the
  // day it is added. That includes the base sheets' own tax cells (Polish!B6, Polish!D6 ...) which a split
  // draft holds as the job's tax answer and a draft that is not split never writes: they travel with the
  // `tax_flags_per_sheet` mark above, so a copy of a split project arrives split, with its answers.
  var WT = window.TWWorkTypes;
  if (!WT) throw new Error("polish-sandbox.js needs work-types.js loaded before it");
  var COPYABLE_CELLS = WT.copyableCells();

  /** The source's answers under a new name, plus the marks that make the copy a copy.
   *
   *  Every key written below is a name from the two lists above, never one read out of the source,
   *  so nothing the source holds can name its own way into the copy. */
  function buildCopy(srcData, srcId) {
    var has = function (o, k) { return Object.prototype.hasOwnProperty.call(o, k); };
    var blob = {};
    COPYABLE_KEYS.forEach(function (k) {
      if (k !== "cell_values" && has(srcData, k)) blob[k] = srcData[k];
    });
    var cells = {};
    var srcCells = (srcData.cell_values && typeof srcData.cell_values === "object")
      ? srcData.cell_values : {};
    COPYABLE_CELLS.forEach(function (cell) {
      if (has(srcCells, cell)) cells[cell] = srcCells[cell];
    });
    // THE BID THIS COPY IS COMPARED WITH. v2 prices a POLISH bid, so on a split draft it reads and writes
    // Polish!B6 and Polish!D6 for Taxable and Remodel tax (js/work-types.js writeCellsFor). Those two cells
    // hold the answer the estimate screen stamped when it split the draft, and an estimator may have changed
    // the SOURCE job's own base answer since (Epoxy!B6 on an epoxy job, the gyp base's B8 on a gyp job).
    // So when the source's job is priced on other sheets than Polish, the copy starts with the source
    // base's answer in the Polish cells, and the beta price opens at the live bid's tax. A job that has a
    // Polish base (polish, combo) already holds its own answer there, and a source with no answer yet
    // leaves the cells as they were.
    if (WT.isSplit(srcData) && WT.isJobType(srcData.work_type)) {
      WT.CONDITIONS.filter(function (c) { return c.perSheet; }).forEach(function (c) {
        var from = WT.writeCellsFor(c.key, srcData.work_type, true);
        var to = WT.writeCellsFor(c.key, "polish", true)[0];
        if (from.indexOf(to) !== -1) return;
        for (var i = 0; i < from.length; i++) {
          if (has(cells, from[i]) && cells[from[i]] !== "" && cells[from[i]] != null) {
            cells[to] = cells[from[i]];
            break;
          }
        }
      });
    }
    if (Object.keys(cells).length) blob.cell_values = cells;
    blob.project_name = betaName(srcData.project_name);
    // Paired with the derived id, this is what makes reopening idempotent: a draft that says
    // whose sandbox it is never gets copied again, even if its test flag went missing.
    blob.beta_sandbox_of = srcId;
    blob.beta_sandbox_of_name = srcData.project_name || "";
    return blob;
  }

  /** Move the page, and the address bar, onto `id`, with `blob` as its state.
   *
   *  The URL matters as much as the id. A reload that still said ?d=<the real project> would land
   *  back on the live bid, and the next autosave would write to it.
   *
   *  clearState first so the source's blob is out of localStorage before anything is written: with
   *  it still there and stamped, shared.js refuses the setState below as a foreign write. */
  function adoptDraft(id, blob) {
    TW.clearState();
    try {
      var url = new URL(window.location.href);
      url.searchParams.set("d", id);
      window.history.replaceState({}, "", url);
    } catch (e) {}
    // shared.js keeps the id here for navigations that drop the query string and exports no
    // setter for it; projects.js reaches for the same key when it starts a fresh project.
    try { localStorage.setItem("treadwell.proposal_tool.draft_id", id); } catch (e) {}
    adopt(blob);
    TW.setState(state);
    repointWizardLinks();
  }

  // A beta page's OWN links. shared.js stamps ?d= onto the wizard's static step links at
  // DOMContentLoaded, but _WIZARD_PATH excludes both of these on purpose, so they arrive with no
  // ?d= at all — and the rule below only follows a link that already carries one.
  var BETA_PATH = /^\/polish-(intake|estimate)\.html$/;

  /** shared.js stamps ?d= onto the static wizard links at DOMContentLoaded, which is long before
   *  this page has settled which draft it is on. Left alone, "3 · Proposal" walks the estimator
   *  straight back onto the real bid — and "2 · Estimate" out of the beta intake form never
   *  carried an id in the first place. */
  function repointWizardLinks() {
    var id = TW.getDraftId();
    if (!id) return;
    document.querySelectorAll("a[href]").forEach(function (a) {
      try {
        var u = new URL(a.getAttribute("href"), location.origin);
        if (u.origin !== location.origin) return;
        if (!u.searchParams.has("d") && !BETA_PATH.test(u.pathname)) return;
        u.searchParams.set("d", id);
        a.setAttribute("href", u.pathname + u.search + u.hash);
      } catch (e) {}
    });
  }

  /** Say so, on screen. Working on a different project than the one clicked is worse than the bug
   *  being fixed if nobody is told. textContent throughout: a project name is not markup. */
  function showCopyNote(srcName, copyName) {
    var el = $("sandbox-note");
    if (!el) return;
    el.textContent = "";
    var ic = document.createElement("span");
    ic.className = "ic";
    ic.innerHTML = icon("copy", 14);
    el.appendChild(ic);
    var p = document.createElement("span");
    p.appendChild(document.createTextNode("You are editing a test copy. Everything here saves to "));
    var b1 = document.createElement("b");
    b1.textContent = copyName;
    p.appendChild(b1);
    p.appendChild(document.createTextNode(" under the Test tab. The real project, "));
    var b2 = document.createElement("b");
    b2.textContent = srcName || "the one you opened";
    p.appendChild(b2);
    p.appendChild(document.createTextNode(", is untouched in Active."));
    el.appendChild(p);
    el.hidden = false;
  }

  /** `pending` = the row does not exist yet, so nothing has been filed yet either. Saying "this
   *  project is filed as a test" over an empty page would be a claim about a row that is not
   *  there. */
  function showDirectNote(pending) {
    var el = $("sandbox-note");
    if (!el) return;
    el.textContent = "";
    var ic = document.createElement("span");
    ic.className = "ic";
    ic.innerHTML = icon("copy", 14);
    el.appendChild(ic);
    var p = document.createElement("span");
    p.textContent = pending
      ? "Nothing has been priced here yet. Whatever you enter is saved as a NEW test project, " +
        "under the Test tab. No real bid is involved."
      : "This project is filed as a test, so Estimating Tool v2 is editing it directly. " +
        "No real bid is involved.";
    el.appendChild(p);
    el.hidden = false;
  }

  /** The new project could not be saved to the server just now. Said plainly, and never as "filed": nothing is on the
   *  server to be filed. What is true of it, and all this note says: it stays on this computer (the browser's copy of the draft),
   *  and what the estimator writes next is said as a test by this page's own word (TW.startsAsTest), so a save the server stores
   *  creates the row under the Test tab. It promises no more than that. Left without anything typed, the project has no row at
   *  all (shared.js does not flush a draft nobody typed into: hasWork), a project that is only the GC tab's { audience: "GC" } is
   *  one of those, and if another page writes the project first this page stops saving and says so (showTakenOverNote), which
   *  replaces this note. */
  function showUnsavedNote() {
    var el = $("sandbox-note");
    if (!el) return;
    el.textContent = "";
    var ic = document.createElement("span");
    ic.className = "ic";
    ic.innerHTML = icon("copy", 14);
    el.appendChild(ic);
    var p = document.createElement("span");
    p.textContent = "This is a new test project, and it has not been saved to the server yet. It stays on this " +
      "computer and saves again as you work, and when it does it lands under the Test tab. " +
      "No real bid is involved.";
    el.appendChild(p);
    el.hidden = false;
  }

  /** Another page has written the project this page opened as NEW, so this page's copy of it is older than the project and shared.js has
   *  stopped it saving (TW.startsAsTest's callback, X1, round 4, F1). Said in place of the banner this page opened with ("saved as a NEW test
   *  project"), which is no longer true: leaving it up would claim a save that is not being made. Static words, no project name, so nothing
   *  here is markup. Reloading reads the project as the other page left it in this browser; what that page does with it is its own
   *  business (the sandbox asks the server about it again, as for any project it is opened on). */
  function showTakenOverNote() {
    var el = $("sandbox-note");
    if (!el) return;
    el.textContent = "";
    var ic = document.createElement("span");
    ic.className = "ic";
    ic.innerHTML = icon("copy", 14);
    el.appendChild(ic);
    var p = document.createElement("span");
    p.textContent = "Estimating Tool v2 stopped saving on this page: this project was changed in another tab after this page opened, " +
      "and saving this page's older copy would overwrite that. Nothing typed here is being saved. " +
      "Reload this page to carry on from the project as that tab left it.";
    el.appendChild(p);
    el.hidden = false;
  }

  /** Settle which draft this page may write to, BEFORE it can be typed into.
   *
   *  Returns false when it could not settle that safely, in which case the caller leaves the page
   *  on its loading message. Stopping is the correct failure: the alternative is a beta that
   *  edits a customer's bid because a fetch blipped.
   *
   *  `adoptFn` is the caller's own model-adopting callback — the page half of adopt(). It is
   *  taken here rather than at load time because it is the caller's ONLY way of hearing that the
   *  draft moved, and nothing may be rendered until it has. */
  async function enterSandbox(adoptFn) {
    if (adoptFn) onAdopt = adoptFn;
    // The page's blob, which is where the old in-page `state` had just come from (its init()
    // called adopt(TW.getState()) on the line above this one).
    state = TW.getState() || {};

    var id = TW.getDraftId();
    if (!id) return true;                        // no project at all, nothing to protect

    // A BLOB STAMPED FOR ANOTHER PROJECT IS NOT THIS PROJECT'S, AND NOTHING BELOW MAY TOUCH IT (X1, round 4, F5). The browser keeps ONE copy of
    // the draft, and another tab can have put its own project into it while this page is on a different id: a second tab's New project wipes
    // it, the first tab's next write refills it stamped for the first tab's project, and a page opened by its bare link resumes the second
    // tab's id over it (shared.js's hydration guard also leaves a page on its own id over a blob it did not adopt). The never-saved branch
    // below then saved that blob under THIS page's id, as a test: one project became a Test project holding another's name and address.
    // So this is asked before anything is read or written, and the page stops, as for every other read it cannot trust. Nothing is saved,
    // the other tab's project is left alone, and a reload finds the slot as the other tab left it.
    if (state.__draft_id && state.__draft_id !== id) {
      loadingNote("Estimating Tool v2 stopped rather than save another project's copy under this one. This browser's saved copy belongs " +
        "to a project that is open in another tab, and that tab has the keys. Close the other tab, then reload this page.");
      return false;
    }

    var row;
    try { row = await loadRow(id); }
    catch (e) {
      loadingNote("Couldn't check whether this project is filed as a test, so " +
        "Estimating Tool v2 stopped rather than risk editing a real bid. Reload to try again.");
      return false;
    }

    // Never saved: this id IS the sandbox, there is nothing to copy, and Hanz asked for
    // everything the beta touches to land under Test.
    //
    // THIS PAGE'S OWN FIRST WRITE SAYS "TEST" (TW.startsAsTest), AND A LOOK SAYS NOTHING. The sidebar door is a bare
    // /polish-estimate.html with no ?d=, so shared.js has already minted an id by the time this runs, and saving unconditionally
    // filed a nameless "Untitled" row under Test every time somebody opened the beta to look at it, `created` event and all
    // (the same thing ae23c5d stopped the server doing: "the server stops creating projects nobody asked for"). So a project with
    // nothing in it is not written here, and nothing is stored for another page to find: the word lives in this page's memory
    // and goes into the writes THIS page makes. It used to be a start written under the project's id, over whatever the
    // Projects page had left there, so a real bid started on the Active tab was born a test after a look at a v2 page.
    //
    // A PROJECT WITH CONTENT (the GC tab starts the bid with { audience: "GC" } in it) is saved at once, as a test, so that its row
    // exists. NOT when it was started as a real bid on the Active tab: a look at a v2 page must not create a test row for it, so
    // it is treated like a project with nothing in it.
    //
    // A PROJECT THAT HAS BEEN WRITTEN INTO, IS NOT KNOWN TO BE A TEST, AND HAS NO ROW YET STOPS THE PAGE. The live intake's "Continue
    // with Estimating Tool v2" waits for its save to be answered before it opens this page (js/index.js, bounded), so what gets here without a
    // row is a save that was refused, or one the server has not answered within that bound, or a row that is gone, or a page opened by a link
    // while another page's save is still on its way. The blob says what was written: is_test false is the Active
    // tab's bid, and content with no word at all is a project from the All tab; only is_test true is a test. Neither of those is a
    // sandbox. Saving it as one would file a bid under Test (the All tab's by SEEDING the row the other page's save then creates),
    // and editing it here would be the beta editing a bid under a note that says "a NEW test project". Stopping, as every other read
    // that cannot be trusted does, writes nothing; if the save on its way lands, reloading this page finds a project to copy (a save
    // that was refused does not land, and the note says only that it has not reached the server). What a
    // board's New button leaves ({ audience: "GC" }) is not written content.
    //
    // A SAVE THAT DID NOT LAND IS SAID, NEVER CLAIMED AS A FILING: there is no row on the server to be filed. The project
    // stays on this computer, and this page's writes say "test" in their own blob, so the first one the server stores creates the
    // row filed (unless another page has written the project first, in which case this page's writes are refused and it says so:
    // showTakenOverNote). (This page used to say "filed as a test" over it.)
    if (row === null) {
      var said = state.is_test;
      var written = Object.keys(state).some(function (k) { return k !== "__draft_id" && k !== "audience" && k !== "is_test"; });
      if (said === false || (said !== true && written)) {
        loadingNote("Estimating Tool v2 stopped rather than edit a project that has not been saved yet. Its first save has not " +
          "reached the server, so there is no test copy to make. Reload this page once it has saved.");
        return false;
      }
      var real = TW.startOf(id) === false;
      TW.startsAsTest(id, showTakenOverNote);
      if (hasContent(state) && !real) {
        var saved = true;
        try { await saveThenFileAsTest(id, state); }
        catch (e) { saved = false; console.warn("[polish beta] could not save the new project as a test", e); }
        if (saved) {
          showDirectNote(false);
        } else {
          showUnsavedNote();
        }
      } else {
        showDirectNote(true);
      }
      return true;
    }

    // Already filed as a test, or a copy this page made earlier. Work on it directly: no copy, no
    // rename. This is the normal path once somebody is working in the sandbox.
    //
    // `=== true` exactly, because is_test is a tri-state (see _tribool in backend/drafts.py):
    // `false` is a human saying "this IS a real bid" and absent is nobody having said. Both of
    // those are projects to copy, and a truthiness check would have read absent as filed.
    if (row.is_test === true || row.beta_sandbox_of) {
      showDirectNote(false);
      return true;
    }

    var copyId = sandboxIdFor(id);
    var copy;
    try { copy = await loadRow(copyId); }
    catch (e) {
      loadingNote("Couldn't check for this project's test copy, so Estimating Tool v2 " +
        "stopped rather than risk editing the real bid. Reload to try again.");
      return false;
    }

    if (copy) {
      // Second visit. Reuse the copy AS IT IS: re-seeding it from the source would throw away
      // whatever was priced here last time, which is the comparison the beta exists for.
      if (copy.is_test !== true) {
        fileAsTest(copyId).catch(function (e) { console.warn("[polish beta] refiling failed", e); });
      }
      adoptDraft(copyId, copy);
    } else {
      var blob = buildCopy(row, id);
      try { await saveThenFileAsTest(copyId, blob); }
      catch (e) {
        loadingNote("Couldn't make the test copy, so Estimating Tool v2 stopped rather than " +
          "edit the real project itself. Reload to try again.");
        return false;
      }
      adoptDraft(copyId, blob);
    }
    showCopyNote(row.project_name, state.project_name);
    return true;
  }

  window.TWPolishSandbox = {
    enterSandbox: enterSandbox,
    repointWizardLinks: repointWizardLinks,
    sandboxIdFor: sandboxIdFor,
    betaName: betaName,
    buildCopy: buildCopy,
    COPYABLE_KEYS: COPYABLE_KEYS,
    COPYABLE_CELLS: COPYABLE_CELLS,
    loadRow: loadRow,
    fileAsTest: fileAsTest,
    saveThenFileAsTest: saveThenFileAsTest,
    adoptDraft: adoptDraft,
    hasContent: hasContent,
    showCopyNote: showCopyNote,
    showDirectNote: showDirectNote,
    showUnsavedNote: showUnsavedNote,
    showTakenOverNote: showTakenOverNote,
  };
})();
