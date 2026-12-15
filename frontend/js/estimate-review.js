// Externalized from estimate-review.html (CSP: drop script-src 'unsafe-inline'). Do not add inline scripts.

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
// ─── HyperFormula engine ─────────────────────────────────────────────
// One global engine instance holds all 16 sheets. As the user edits
// a cell, HF recomputes downstream formulas and we update the DOM for
// every affected cell on the currently-visible sheet.
const HF = {
  instance: null,
  sheetIdByName: {},       // "Epoxy" -> 0, "Polish" -> 1, ...
  domBySheetAddr: {},      // "Epoxy!B4" -> input element
  nameAliases: {},         // HF-invalid name -> valid alias, e.g. "Glaze4" -> "Glaze_4"
  ready: false,

  init(sheetNames) {
    const hf = HyperFormula.buildEmpty({
      licenseKey: "gpl-v3",  // free for GPL-compatible use
      // smartRounding OFF, deliberately, and this is load-bearing.
      //
      // It was `smartRounding: true, precisionRounding: 4`, which did two damaging things.
      //
      // 1. It rounded every value READ out of the engine to 5 significant figures, so
      //    $59,642.37 came back as 59642 and $1,234,567.89 as 1234600. Cents could never
      //    appear on a five-figure bid.
      // 2. Worse, it nudged intermediate values, and the workbook's own ROUNDUP then rounded
      //    the nudged value up again. Double rounding, always upward.
      //
      // Audited against Excel on six real Treadwell estimates from the Dropbox folder --
      // 10,208 rounding and total cells compared to the cent. The old config disagreed with
      // Excel on 15 of them, every one reading HIGH: Project Jayhawk's bid showed $23,303
      // where the workbook says $23,301. With smartRounding off: zero disagreements.
      //
      // Display is unaffected -- formatValue applies each cell's number format with a fixed
      // number of decimals, so a raw 0.30000000000000004 still renders as 0.30.
      //
      // The audit harness lives in docs/excel-parity-audit/ and is re-runnable.
      smartRounding: false,
    });
    for (const name of sheetNames) {
      hf.addSheet(name);
      this.sheetIdByName[name] = hf.getSheetId(name);
    }
    this.instance = hf;
    this.ready = true;
  },

  /** Load all cells from one sheet's API payload into the engine. */
  loadSheet(sheetName, cells) {
    if (!this.instance) return;
    const sheetId = this.sheetIdByName[sheetName];
    if (sheetId === undefined) return;
    // Build a sparse array of values keyed by row/col then setSheetContent
    const maxRow = Math.max(...cells.map(c => c.row), 0);
    const maxCol = Math.max(...cells.map(c => c.col), 0);
    const data = [];
    for (let r = 0; r < maxRow; r++) {
      data.push(new Array(maxCol).fill(null));
    }
    for (const c of cells) {
      // Use the FORMULA TEXT when present (so HF computes it).
      // Otherwise the raw value. Rewrite any HF-invalid named-range tokens
      // (e.g. "Glaze4" -> "Glaze_4") so the formula resolves instead of #NAME?.
      const cellInput = c.formula != null ? this.rewriteNames(c.formula) : c.value;
      data[c.row - 1][c.col - 1] = cellInput;
    }
    try {
      // HF 2.7+ wants a raw sheetId number, NOT an object wrapper.
      this.instance.setSheetContent(sheetId, data);
    } catch (e) {
      console.warn(`HF setSheetContent failed for ${sheetName}:`, e);
    }
  },

  /** Replace HF-invalid named-range tokens in a formula with their valid
   *  aliases (whole-token only — never inside a longer identifier). */
  rewriteNames(formula) {
    if (typeof formula !== "string" || formula.charAt(0) !== "=") return formula;
    let out = formula;
    for (const orig in this.nameAliases) {
      const esc = orig.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      out = out.replace(new RegExp("(?<![A-Za-z0-9_.])" + esc + "(?![A-Za-z0-9_.])", "g"),
                        this.nameAliases[orig]);
    }
    return out;
  },

  /** Get the current computed value for a cell. */
  getValue(sheetName, addr) {
    if (!this.instance) return null;
    try {
      const sheetId = this.sheetIdByName[sheetName];
      if (sheetId === undefined) return null;
      const [colLetter, rowStr] = (addr.match(/^([A-Z]+)(\d+)$/) || []).slice(1);
      if (!colLetter || !rowStr) return null;
      const col = colLetter.split("").reduce((a, ch) => a * 26 + (ch.charCodeAt(0) - 64), 0) - 1;
      const row = parseInt(rowStr, 10) - 1;
      // SimpleCellAddress: { sheet, col, row } — note: 'sheet' is the property name
      const v = this.instance.getCellValue({ sheet: sheetId, col, row });
      return v;
    } catch (e) {
      return null;
    }
  },

  /** User typed something — push it into HF and return the affected cells.
   *
   *  NEVER a Hard Bid? cell (isHardBidFlagCell): this is the one door into the engine, so a
   *  saved draft, a keystroke, a paste, a copy or an AI answer all stop here and Kyle's template
   *  "No" is what his give-back formula reads. Same rule as estimate_writer.fill_estimate. */
  setCellValue(sheetName, addr, value) {
    if (!this.instance) return [];
    if (isHardBidFlagCell(sheetName, addr)) return [];
    const sheetId = this.sheetIdByName[sheetName];
    if (sheetId === undefined) return [];
    const [colLetter, rowStr] = (addr.match(/^([A-Z]+)(\d+)$/) || []).slice(1);
    if (!colLetter || !rowStr) return [];
    const col = colLetter.split("").reduce((a, ch) => a * 26 + (ch.charCodeAt(0) - 64), 0) - 1;
    const row = parseInt(rowStr, 10) - 1;
    // Coerce numeric strings to numbers so HF treats them as numbers
    let coerced = value;
    if (typeof value === "string" && value.trim() !== "" && !isNaN(Number(value))) {
      coerced = Number(value);
    }
    const changes = this.instance.setCellContents({ sheet: sheetId, col, row }, coerced);
    // Map HF "changes" back to {sheet, addr} pairs
    const affected = [];
    for (const ch of changes) {
      // Named-expression recalcs come back as changes with no `.address`
      // (they carry `.name` instead) — skip them so we don't deref undefined.
      if (!ch || !ch.address) continue;
      const sheet = Object.keys(this.sheetIdByName).find(
        n => this.sheetIdByName[n] === ch.address.sheet
      );
      const colLet = (() => {
        let n = ch.address.col + 1, s = "";
        while (n > 0) { n--; s = String.fromCharCode(65 + (n % 26)) + s; n = Math.floor(n / 26); }
        return s;
      })();
      affected.push({
        sheet,
        addr: `${colLet}${ch.address.row + 1}`,
        value: ch.newValue,
      });
    }
    return affected;
  },

  /** Register an input element so we can find it later when its value changes. */
  registerDom(sheetName, addr, inputEl) {
    this.domBySheetAddr[`${sheetName}!${addr}`] = inputEl;
  },

  unregisterAll() {
    this.domBySheetAddr = {};
  },

  /** Rebuild sheetIdByName from the engine (after add/rename/remove). */
  syncSheetIds() {
    if (!this.instance) return;
    this.sheetIdByName = {};
    for (const n of this.instance.getSheetNames()) {
      this.sheetIdByName[n] = this.instance.getSheetId(n);
    }
  },

  /** Add a new (empty) sheet. Returns false if the name is taken. */
  createSheet(name) {
    if (!this.instance || this.sheetIdByName[name] !== undefined) return false;
    try { this.instance.addSheet(name); } catch (e) { return false; }
    this.syncSheetIds();
    return true;
  },

  /** Rename a sheet; cross-sheet refs (=Epoxy!…) resolve via the registry so
   *  no formula text needs rewriting. Returns false on failure/collision. */
  renameSheet(oldName, newName) {
    if (!this.instance || this.sheetIdByName[oldName] === undefined) return false;
    try { this.instance.renameSheet(this.sheetIdByName[oldName], newName); }
    catch (e) { return false; }
    this.syncSheetIds();
    return true;
  },

  /** Remove a sheet (room tab delete). */
  removeSheet(name) {
    if (!this.instance || this.sheetIdByName[name] === undefined) return;
    try { this.instance.removeSheet(this.sheetIdByName[name]); } catch (e) {}
    this.syncSheetIds();
  },
};

const state = TW.getState();
if (!state.project_name) {
  document.querySelector("main").innerHTML = `
    <div style="padding:60px;text-align:center;">
      <h1 style="color: var(--ink-variant);">No project started</h1>
      <p>Start an intake first to enable the Estimate step.</p>
      <a href="/?edit=1" class="btn-primary" style="text-decoration:none;padding:12px 20px;">← Go to Intake</a>
    </div>
  `;
  throw new Error("estimate-review: no project in state");
}

// ─── A v2 estimate has no spreadsheet, so it does not open here ──────────────────────────────────
// Estimating Tool v2 (polish-estimate.html) prices itself and keeps its price in `computed_bid`.
// This page is the SPREADSHEET's step: opening a v2 draft here ran everything below, which
// snapshots the sheet's totals into the draft (priced_tabs, proposal_lump_sum, ...) and then writes
// `computed_bid` = null. The estimator lost v2's price and the proposal printed the spreadsheet's
// instead. Every step link and Back button that points at this page can reach it with a v2 draft,
// and listing them all is how one gets missed (test_v2_routing_guard.py scans for them), so the
// guard stands HERE, at the destination, and sends the draft to its own page.
//
// BEFORE anything that writes: no TW.setState, persistTabState, snapshotLumpSumsToState or autofill
// has run, and the throw below stops the rest of this script, so a redirected visit saves nothing.
// `replace`, so Back does not return to a page that would only bounce again.
//
// ONLY A BLOB THAT IS THIS PROJECT'S (TW.isThisDraft). A link opened on a machine whose storage
// holds another project runs this page once on that blob while shared.js fetches the right one and
// reloads; sending the first run to v2 would take a spreadsheet bid there because yesterday's open
// project was a v2 one. The reload runs this again on the right blob.
if (TW.isV2Draft(state) && TW.isThisDraft(state)) {
  document.querySelector("main").innerHTML = `
    <div style="padding:60px;text-align:center;">
      <h1 style="color: var(--ink-variant);">This project is priced in Estimating Tool v2</h1>
      <p>It has no spreadsheet. Opening it there now.</p>
    </div>
  `;
  window.location.replace(TW.withDraft("/polish-estimate.html"));
  throw new Error("estimate-review: a v2 draft has no spreadsheet, sent to polish-estimate.html");
}
// A PROPOSAL MADE FROM ANOTHER DRAFT'S ESTIMATE ("Create Multiple Proposals") has no estimate of its
// own: the server copies its parent's. Opened here it goes to the parent's estimate, before anything
// below can write a snapshot over the copy (TW.redirectProposalChild, the same rule as above).
if (typeof TW.redirectProposalChild === "function" && TW.redirectProposalChild("/estimate-review.html")) {
  throw new Error("estimate-review: a proposal made from another estimate, sent to that estimate");
}

// ─── Project Info canonicalization ──────────────────────────────────
// In the source xlsx, the Polish/Gyp/Seal/etc sheets reference Epoxy's
// project-info block via formulas (=Epoxy!B1, =Epoxy!B2, ...).
// In our editable UI we mirror that: rows 1-10, columns A-D are the
// "Project Info" zone and ALWAYS write to Epoxy!{addr} no matter which
// tab the user is currently on. Other tabs render the same value live.
const CANONICAL_SHEET = "Epoxy";
// The 5 gyp underlayment variants (identical layout). Their project-info block
// lives on the GYP base sheet (offset +1 row vs Epoxy, NOT =Epoxy! mirrors), so
// project-info edits on any gyp tab must canonicalize to the gyp base — NOT Epoxy.
const GYP_BASE = 'Gyp (USG 1-8")';
const GYP_SHEETS = [GYP_BASE, 'Gyp (USG N12ULTRA)', 'Gyp (USG N25 1-4")', 'Gyp (GWorx SC190)', 'Gyp (FR)'];
// The two sealed-concrete sheets. An estimator, 2026-08-13: "Working on an estimate and noticed
// that 'Seal' doesn't come up as an optional system to add." They were priceable but invisible to
// the bid strip, because `roleFor` returned "other" and `pricedTabs()` drops anything unpriced.
//
// They are the POLISH layout — every cell in TOTAL_CELLS.Polish holds an identical formula on both
// (verified against the workbook), and the one difference is that Polish's phase cell C85 is empty
// here, which `phaseAt` already guards. Hence no new coordinate map: TOTAL_CELLS.Seal is Polish
// minus `phase`.
//
// Seal is deliberately an OPTION only — never a work type and never a base bid. There is no Direct
// Sealer proposal template (only ("sealer","GC")), so a seal base bid would fall back to the epoxy
// template and print the wrong document.
const SEAL_SHEETS = ["Seal", "Seal (+Jnts)"];
// What a seal option is called on the customer's proposal. The same words the backend already uses
// for sealer work (`"sealer": "Sealed Concrete"` in main.py), so one job reads the same in both
// places; test_seal_option.py fails if the two ever disagree.
const SEAL_SYSTEM_NAME = "Sealed Concrete";
// Keyed by template LAYOUT so a copy of a seal tab inherits the name. The joints sheet must NOT
// share the plain one: both can be quoted on the same proposal, and two option lines with an
// identical description are unreadable. Its own D84 is "=D82-Seal!D82", labelled "Add Joint
// Filler" on the sheet, so the name says joints.
const LAYOUT_SYSTEM_NAME = {
  "Seal":         SEAL_SYSTEM_NAME,
  "Seal (+Jnts)": SEAL_SYSTEM_NAME + " with Joint Filler",
};

// WHICH TEMPLATES CAN PRINT AN OPTION AT ALL.
//
// An option reaches the customer through the `{{#price_line}}` block in the proposal template
// (Direct Epoxy / Polish / Combo, Gyp), or -- on a template with no such block -- as new paragraphs
// the writer prints directly under its free "Options & Unit Prices" heading (the three GC files,
// proposal_writer._insert_price_lines_under_headings). The only shipped template with neither is
// Direct Budget. On it, ticking "add as option" is silent — the estimator sees a configured option
// and the document has nothing, which is the complaint from 2026-08-13 ("There are two options but
// the PDF Shows one") in a different disguise. Until 2026-10-03 the GC files were in that group too.
//
// Keyed exactly like the backend's TEMPLATE_PICKER (work_type, audience), with gyp
// audience-agnostic. test_seal_option.py derives the truth from the .docx files themselves and
// fails if this list disagrees — so changing which templates have a region or a heading breaks the
// test until this is updated, which is the right way round.
const OPTION_CAPABLE = new Set([
  "epoxy:Direct", "epoxy:GC", "polish:Direct", "polish:GC", "combo:Direct", "combo:GC",
  "sealer:GC", "gyp:*",
]);
function templatePrintsOptions(wt, audience) {
  const w = String(wt || "epoxy").toLowerCase();
  const a = String(audience || "Direct");
  return OPTION_CAPABLE.has(w + ":*") || OPTION_CAPABLE.has(w + ":" + a);
}
function isProjectInfoCell(addr) {
  const m = (addr || "").match(/^([A-D])(\d+)$/);
  if (!m) return false;
  const row = parseInt(m[2], 10);
  return row >= 1 && row <= 10;
}
// Which sheet a tab's shared project-info canonicalizes to. Gyp-layout tabs →
// the gyp base; everything else → Epoxy (unchanged for epoxy/polish/seal/etc.).
function canonicalSheetFor(sheet) {
  try { return /^Gyp/i.test(layoutIdFor(sheet)) ? GYP_BASE : CANONICAL_SHEET; }
  catch { return CANONICAL_SHEET; }
}
// A project-info cell that really IS shared across the tabs of a layout. Taxable? and Remodel Tax?
// sit inside that block and are NOT: every sheet with a flag block keeps its own two answers
// (Hanz, 2026-09-30: "for the options we follow each worksheets tax options"), so a keystroke there
// stays on the sheet it was typed on. See jobFlagKindFor.
function isSharedInfoCell(sheet, addr) {
  return isProjectInfoCell(addr) && !jobFlagKindFor(sheet, addr);
}
function canonicalKey(sheet, addr) {
  return isSharedInfoCell(sheet, addr)
    ? `${canonicalSheetFor(sheet)}!${addr}`
    : `${sheet}!${addr}`;
}

// Same canonicalization but returns the {sheet, addr} pair separately —
// HF needs both, not a single combined key.
function canonicalTarget(sheet, addr) {
  return isSharedInfoCell(sheet, addr)
    ? { sheet: canonicalSheetFor(sheet), addr }
    : { sheet, addr };
}

// In-memory store of cell edits keyed by "{Sheet}!{Address}"
const cellValues = Object.assign({}, state.cell_values || {});

// Auto-fill Screen 1 intake values into the matching estimate cells.
// Mapping derived from the EPOXY_CELL_MAP in the backend (project name
// added explicitly; the sheet keeps it in B1 next to the "Project" label).
const FORM_TO_CELL = {
  // Intake → Epoxy tab
  project_name:      "Epoxy!B1",
  bid_date:          "Epoxy!B2",
  address:           "Epoxy!B3",
  city_state:        "Epoxy!C3",   // sits next to the address
  approx_start_date: "Epoxy!B7",
  architect:         "Epoxy!B8",
  // The GC forms' "Drawings ... dated" (intake, 2026-10-02). Polish!B9 and the other tabs'
  // B9 are =Epoxy!B9, so the one literal carries them, exactly as Architect's B8 does.
  drawings_dated:    "Epoxy!B9",
  // Quantities from Screen 1 → matching estimate cells. Without these
  // the user sees zero material/cost-per-SF on first load until they
  // re-type the same numbers they already gave us.
  system_1_sf:       "Epoxy!E20",
  cove_1_lf:         "Epoxy!E34",
  polish_sf:         "Polish!E18",   // E18 = polish SF (F18="SF"); E19 is LF — the bid reads E18

  // System 2 (the sheet is fully wired for two systems — see analysis).
  system_2_sf:       "Epoxy!E24",
  cove_2_lf:         "Epoxy!E37",
  // Systems 3+ have no estimate cells yet (template must be extended by
  // Kyle first — see docs); their intake values are captured but not
  // written to the sheet until those cells exist.
  // Bidding Contacts block (header lives in Epoxy!G1; estimator
  // historically filled the rows beneath by hand). Flow the intake
  // contact info into the rows so Troy sees it on the estimate.
  contact_name:      "Epoxy!G2",
  contact_email:     "Epoxy!H2",
  contact_phone:     "Epoxy!I2",
};

// Gyp intake → estimate cells. Project info lives on the gyp BASE sheet at a
// +1-row offset vs Epoxy and is NOT an =Epoxy! mirror, so it maps to its own
// cells (parity: mirrors backend GYP_CELL_MAP / GYP_SF_MAP).
const GYP_FORM_TO_CELL = {
  project_name:      `${GYP_BASE}!B2`,
  bid_date:          `${GYP_BASE}!B3`,
  address:           `${GYP_BASE}!B4`,
  city_state:        `${GYP_BASE}!C4`,
  approx_start_date: `${GYP_BASE}!B9`,
  architect:         `${GYP_BASE}!B10`,
  drawings_dated:    `${GYP_BASE}!B11`,
  contact_name:      `${GYP_BASE}!G2`,
  contact_email:     `${GYP_BASE}!H2`,
  contact_phone:     `${GYP_BASE}!I2`,
};
// The three SF buckets seed G9/I9/K9 on EVERY gyp variant so the estimator can
// compare variants / mark them as options without re-typing the takeoff.
const GYP_SF_CELLS = { gyp_soft_sf: "G9", gyp_hard_sf: "I9", gyp_corridor_sf: "K9" };

// SF / cove-LF INPUT cells per template LAYOUT (template coords — always read
// through txAddr so a copy tab with row edits still resolves). Snapshotted from
// the resolved BASE tab into state.sheet_area so the proposal's "Area" line
// follows the sheet (incl. a copy base) instead of only the intake fields.
// JS↔PY parity: backend/tests/test_area_sourcing.py greps this map. Gyp layouts
// reuse GYP_SF_CELLS (G9/I9/K9).
const AREA_SF_CELLS = {
  Epoxy:  { epoxy_sf: "E20", epoxy_sf_2: "E24", cove_lf: "E34", cove_lf_2: "E37" },
  Polish: { polish_sf: "E18" },
};

// Lookup-table automations layered on top of the raw intake → cell map.
// These never override the user's saved edits (we skip if cellValues
// already has the address). Each one cites the rule it's encoding.
function applyHeuristics(intake, putIfBlank) {
  // Gyp is mobilization-based and doesn't use the Epoxy crew/labor sheet — skip
  // the Epoxy!A47/B47/C47 heuristics entirely so a gyp job never seeds stale
  // crew/rate values onto the (reference-only) Epoxy tab.
  if ((intake.work_type || "epoxy").toLowerCase() === "gyp") return;
  const sf = Number(intake.system_1_sf || 0);
  // Crew + days heuristic — scale a baseline crew to floor SF.
  //   ≤ 5k SF  → 2 guys × 3 days
  //   ≤15k SF  → 3 guys × 5 days
  //   ≤30k SF  → 4 guys × 8 days
  //    >30k SF → 5 guys × 12 days
  //
  // A47/B47/C47/D5 are TEMPLATE coordinates — a row/column insert or delete on Epoxy moves the
  // real cells elsewhere, so every address here must go through txAddr like every other
  // coordinate-dependent read/write in this file. Without it, a struct-op leaves this
  // heuristic's blank-check pointed at the OLD, now-vacated address: on the next page load it
  // reads as blank and silently reseeds a fresh crew/rate value into whatever unrelated cell
  // now sits there, corrupting the sheet's totals ("went back to the estimate sheet and it
  // changed all my numbers"). A null translation (coordinate deleted outright) skips the write.
  if (sf > 0) {
    let crew = 2, days = 3;
    if (sf > 30000)      { crew = 5; days = 12; }
    else if (sf > 15000) { crew = 4; days = 8;  }
    else if (sf > 5000)  { crew = 3; days = 5;  }
    const a47 = txAddr("Epoxy", "A47");
    const b47 = txAddr("Epoxy", "B47");
    if (a47) putIfBlank("Epoxy!" + a47, crew);
    if (b47) putIfBlank("Epoxy!" + b47, days);
  }
  // Labor rate from Prevailing Wage flag (D5). Default $33.00 standard, $48.00 PW.
  // The flag itself gets set by the AI Autofill button.
  //
  // $33.00 since 2026-08-26 (Kyle: "The new epoxy/polish/sealed rate is $33/hr"), matching
  // Epoxy!C47 in the template. It has to match: putIfBlank only writes when the cell is empty,
  // so a stale default here re-seeds the OLD rate onto any project whose cell was cleared, and
  // the sheet would then disagree with itself depending on which screen touched it last.
  const d5 = txAddr("Epoxy", "D5");
  const pwRaw = (d5 && (intake.cell_values || {})["Epoxy!" + d5]) || "";
  const pw = String(pwRaw).toLowerCase() === "yes";
  const c47 = txAddr("Epoxy", "C47");
  if (c47) putIfBlank("Epoxy!" + c47, pw ? 48.00 : 33.00);
}

// Quantity fields that belong to ONE work type, and which types they belong to.
// Anything not listed here (project name, contacts, dates) applies to every job.
//
// Intake hides the fields a work type does not use, but it deliberately keeps the VALUES:
// somebody who types a polish SF under Combo and then switches to Epoxy should find it
// again if they switch back. That means a stale, orphaned quantity can still be sitting in
// the draft, and seeding it would write a polish area onto the sheet for an epoxy job.
// Filtering here — at the one place intake values reach cells — is what stops it.
const SCOPED_FIELDS = {
  system_1_sf: ["epoxy", "combo"],
  system_2_sf: ["epoxy", "combo"],
  cove_1_lf:   ["epoxy", "combo"],   // cove is an epoxy detail; polish never has it
  cove_2_lf:   ["epoxy", "combo"],
  polish_sf:   ["polish", "combo"],
};

function fieldAppliesTo(field, workType) {
  const types = SCOPED_FIELDS[field];
  return !types || types.includes((workType || "epoxy").toLowerCase());
}

(function autofillFromIntake() {
  const seed = (addr, v) => {
    if (v !== undefined && v !== null && v !== "" && cellValues[addr] === undefined) cellValues[addr] = v;
  };
  const wt = (state.work_type || "epoxy").toLowerCase();
  for (const [field, addr] of Object.entries(FORM_TO_CELL)) {
    if (!fieldAppliesTo(field, wt)) continue;
    seed(addr, state[field]);
  }
  // Gyp jobs additionally seed the gyp base sheet's project info + the three SF
  // buckets across all five gyp variants (Epoxy/Polish seeds above are inert
  // reference data — the gyp base is the actual bid driver here).
  if ((state.work_type || "epoxy").toLowerCase() === "gyp") {
    for (const [field, addr] of Object.entries(GYP_FORM_TO_CELL)) seed(addr, state[field]);
    for (const sheet of GYP_SHEETS)
      for (const [field, cell] of Object.entries(GYP_SF_CELLS)) seed(`${sheet}!${cell}`, state[field]);
  }
  applyHeuristics(state, (addr, val) => {
    if (cellValues[addr] === undefined) cellValues[addr] = val;
  });
})();

// ─── System Name + Texture inline inputs (flow into proposal too) ──
const sysNameInput = document.getElementById("sys-name");
let texInput       = document.getElementById("tex-name");
if (state.system_name) sysNameInput.value = state.system_name;

// Texture: Epoxy/Combo pick from a fixed dropdown; Polish keeps free text (the
// field there describes sheen, e.g. "Standard sheen, salt & pepper").
const TEXTURE_OPTIONS = ["Smooth", "Orange Peel", "Light", "Medium", "Heavy"];
(function buildTextureControl() {
  const wt = (state.work_type || "epoxy").toLowerCase();
  // Gyp underlayment has no texture/sheen selection — hide the whole control
  // (its label wrapper) so the ribbon doesn't show an irrelevant field.
  if (wt === "gyp") {
    const wrap = texInput.closest("label") || texInput;
    if (wrap) wrap.style.display = "none";
    return;
  }
  if (wt === "polish") { if (state.texture) texInput.value = state.texture; return; }
  const cur = state.texture || "";
  const sel = document.createElement("select");
  sel.id = "tex-name"; sel.className = "tex";
  const opts = TEXTURE_OPTIONS.slice();
  if (cur && !opts.includes(cur)) opts.unshift(cur);   // don't lose an off-list value
  // Built as elements, never as markup: an off-list value is whatever the AI autofill or a saved
  // draft left in state.texture, and as markup it could open a tag. As an option it is just words.
  const addOption = (value, label) => {
    const op = document.createElement("option");
    op.value = value; op.textContent = label;
    sel.appendChild(op);
  };
  addOption("", "—");
  opts.forEach(o => addOption(o, o));
  sel.value = cur;
  texInput.replaceWith(sel);
  texInput = sel;
})();

// ─── The polish beta's door, on polish jobs only ─────────────────────
// This was a banner above the grid until 2026-08-07, when Hanz had it removed: "remove this
// please I can barely see the sheet. The Estimate sheet is supposed to be the majority
// viewport." Right call, but it left the sidebar as the only way in, and on 2026-08-11 he asked
// why the journey never gets there: "why is it when I click intake and then proceed to estimate
// it doesnt lead me to the Estimate sheet in beta? instead it leads me to the excel sheet
// still". Continue stays on this workflow (he wants the two kept separate), so the beta gets a
// door in the toolbar row instead, which costs the grid no height.
//
// Runs here, synchronously, and NOT from init() where the banner used to be unhidden: init
// awaits /api/sheets plus every sheet in the workbook, so a slow or failed load meant no door
// at all on a page that otherwise still works.
function offerPolishBeta() {
  const link = document.getElementById("polish-beta-link");
  if (!link) return;
  // Polish only. Epoxy/combo/gyp have no beta page to send anyone to.
  if ((state.work_type || "").toLowerCase() !== "polish") return;
  // withDraft or nothing: shared.js's anchor rewriter only touches the four wizard paths
  // (_WIZARD_PATH), so a bare /polish-estimate.html can open with no project and read as
  // broken. The banner shipped exactly that bug in its first version.
  link.href = TW.withDraft("/polish-estimate.html");
  link.hidden = false;
}
offerPolishBeta();

// System Name auto-derives from the live System 1/2 picks (see refreshSystemName
// below). A non-empty manual edit sets `system_name_manual` (persisted in state,
// so the override survives reloads); clearing the field re-enables auto-derive.
let systemNameDirty = !!state.system_name_manual;
function pushSysTextureToState() {
  state.system_name = sysNameInput.value;
  state.texture     = texInput.value;
  TW.setState({ ...state, system_name: state.system_name, texture: state.texture,
                system_name_manual: state.system_name_manual });
}
sysNameInput.addEventListener("input", () => {
  const manual = sysNameInput.value.trim() !== "";
  systemNameDirty = manual; state.system_name_manual = manual;
  pushSysTextureToState();
  if (!manual) refreshSystemName();   // cleared → fall back to System 1/2 auto-name
});
texInput.addEventListener("input",  pushSysTextureToState);
texInput.addEventListener("change", pushSysTextureToState);

const tabBar    = document.getElementById("tab-bar");
const sheetGrid = document.getElementById("sheet-grid");
const badge     = document.getElementById("type-badge");

let sheets = [];
let activeSheet = null;
let sheetCache = {};  // name → fetched cell data

// ─── A read that needs the TOKEN but not the PROFILE ─────────────────
//
// Fires as soon as auth.js has the Supabase session, which is BEFORE /api/me comes back and
// so before `TWAuth.ready` settles. On this page that is worth a full round trip -- ~250ms
// from Manila -- because the workbook list has nothing to learn from the profile.
//
// Nothing here relaxes the /api/default-notes 401 race (#124): that bug was a fetch with NO
// token, and `tokenReady` is the promise that says a token exists. The rest of init() still
// waits on `ready` before it touches the DOM, the state or the engine, which is what keeps a
// REFUSED page silent -- showRefusal never settles `ready`, on purpose.
function bootFetch(path) {
  const p = (async () => {
    try { if (window.TWAuth && window.TWAuth.tokenReady) await window.TWAuth.tokenReady; } catch {}
    const r = await fetch(path, { headers: TW.authHeaders() });
    return r.json();
  })();
  // A prefetch is fired well before anything awaits it, and on the paths where init() returns
  // early nothing awaits it at all. Park a handler so a failure reaches the code that asked
  // for it rather than the console as an unhandled rejection; `await p` still throws, because
  // this attaches to p and discards the derived promise.
  p.catch(() => {});
  return p;
}

// ─── The four tabs the screen does not need in order to open ─────────
//
// init() used to fetch all sixteen worksheets before the grid was usable. Measured off the
// shipped estimate_sheet_5.7.xlsx: that is 482 KB gzipped (6.4 MB of JSON to parse) across
// sixteen requests, and proposals.wetreadwell.com speaks HTTP/1.1, so six connections per
// host means THREE waves of round trips rather than two. These four are 72 KB of the gzip
// and 910 KB of the JSON, and dropping them takes the wave count from three to two.
//
// ONLY FOUR, AND WHY EACH ONE QUALIFIES IS THE ENTIRE SAFETY ARGUMENT.
//
//  * NO FORMULA ANYWHERE REACHES THEM. Every cross-sheet reference in the workbook was
//    mapped: 'Epoxy blank', 'Leveling', 'Specs+Dwgs+Addn' and 'Unit Layouts' are cited by
//    nothing. A sheet the engine is never asked about is a sheet it does not need loaded.
//    test_deferred_workbook_tabs.py re-derives that from the real file on every run, so the
//    day Kyle adds the first reference the suite goes red instead of a bid going wrong.
//  * NONE CARRIES A PRICED ROLE. roleFor() answers "other" for all four -- BASE_ROLE covers
//    Epoxy, Polish, the five gyp variants and the two seal sheets -- so pricedTabs(),
//    renderBidOptions() and updateTotalBarFromHF() never read them.
//  * NONE CAN BE THE OPENING TAB. defaultBaseSheet() answers Epoxy, Polish or the gyp base.
//
// The other eleven were refused: the gyp variants, Seal, Seal (+Jnts), Takeoff, Stnd Alts and
// validation are each either cited by a live formula or priced.
//
// 'Epoxy blank' and 'Leveling' ARE WRITTEN TO -- ownJobFlags, applyMarkupRates and
// applyRemodelRateOverride all stamp cells on them at load. That is handled rather than
// wished away: every one of those writers records its write in `cellValues` BEFORE it touches
// the engine, and loadDeferredIntoEngine replays this sheet's own keys after the late
// setSheetContent (which would otherwise wipe them). The downloaded .xlsx never depended on
// the engine at all -- /api/generate fills from the saved draft's cell_values.
const DEFERRABLE_TABS = new Set(["Epoxy blank", "Leveling", "Specs+Dwgs+Addn", "Unit Layouts"]);

// Which of those four THIS draft may actually defer, and the one exception.
//
// A COPIED TAB IS REHYDRATED FROM ITS SOURCE'S CACHED GRID (`sheetCache[c.source]`, init step
// 3b). Defer a sheet somebody has copied and that rehydrate finds no source, gives up on it as
// an orphan, and leaves a tab on the bar with no worksheet behind it -- clicking it fetches
// /api/sheet/Copy3, gets a 404, and paints "Failed to load Copy3" over a priced option. So a
// source keeps its eager load however little else reads it.
//
// The copy BUTTON needs no such guard: it copies `activeSheet` (see the #copy-tab handler), so
// its source is by definition a tab showSheet has already fetched.
function deferrableNow() {
  const sources = new Set((state.tab_copies || []).map((c) => c && c.source).filter(Boolean));
  const out = new Set();
  for (const name of DEFERRABLE_TABS) if (!sources.has(name)) out.add(name);
  return out;
}

// The tabs THIS load actually deferred. Emptied one at a time, as each is opened.
let deferredTabs = new Set();

/** Put a tab that init() skipped into the formula engine, once, after showSheet fetched it.
 *
 *  `HF.loadSheet` calls setSheetContent, which REPLACES the sheet -- so anything written into
 *  it while it was still empty is gone. ownJobFlags (Leveling!B6, Leveling!D6),
 *  applyMarkupRates ('Epoxy blank'!B72/B73/B81) and applyRemodelRateOverride ('Epoxy blank'!B78,
 *  Leveling!B77) all write while these tabs hold nothing. Each records its write in
 *  `cellValues` first, so replaying this sheet's own keys puts all three back -- along with the
 *  saved draft's own overrides, which is the same replay init() does for every sheet at once.
 *
 *  A no-op for every other tab, and that is the guard rather than an accident. A copy never
 *  arrives here (it always has a cache, so showSheet's fetch branch is not taken), and a base
 *  tab init() DID load must never be re-loaded: setSheetContent would throw away every edit the
 *  estimator has typed since. */
function loadDeferredIntoEngine(name) {
  if (!deferredTabs.has(name)) return false;
  deferredTabs.delete(name);
  const data = sheetCache[name];
  if (!data || !HF || !HF.ready) return false;
  HF.loadSheet(name, data.cells);
  for (const key in cellValues) {
    const cut = key.indexOf("!");
    if (cut <= 0 || key.slice(0, cut) !== name) continue;
    HF.setCellValue(name, key.slice(cut + 1), cellValues[key]);
  }
  return true;
}

// ─── Worksheet tabs: rename + true copy ──────────────────────────────
// The user can RENAME any worksheet tab and DUPLICATE one ("copy with all of
// its contents"). To keep the many places that hardcode "Epoxy!"/"Polish!"
// (cell maps, intake autofill, totals, pricing engine, =Epoxy! formulas) safe,
// each tab has a STABLE internal id (the HF sheet name) and an editable DISPLAY
// label. Renaming changes only the label (nothing else moves); the downloaded
// .xlsx is retitled + its cross-sheet formulas rewritten at generate time.
//
//   • base tabs   → id = template name (Epoxy/Polish/Sealer/…), kind 'base'
//   • copied tabs → id = "Copy<N>" (stable), kind 'copy', cloned from a source
//
// Persisted in state.tab_labels {id→label}, state.tab_copies [{id,source,role}],
// state.tab_notes {id→[manual notes]}. Per-tab cell edits live in cellValues
// keyed "<id>!<addr>". A copied epoxy tab is one priced option in the proposal.
const MAX_COPIES = 12;
const BASE_ROLE = { Epoxy: "epoxy", Polish: "polish" };
GYP_SHEETS.forEach((s) => { BASE_ROLE[s] = "gyp"; });   // all 5 gyp variants are priced 'gyp'
SEAL_SHEETS.forEach((s) => { BASE_ROLE[s] = "seal"; }); // both seal sheets are priced 'seal'

// One-time migration of the old separate-"rooms" model → the tab model.
if (Array.isArray(state.rooms) && state.rooms.length && !Array.isArray(state.tab_copies)) {
  state.tab_copies = state.rooms.map(r => ({ id: String(r.name), source: r.source || "Epoxy", role: "epoxy" }));
  state.tab_labels = state.tab_labels || {};
  state.tab_notes  = state.tab_notes  || {};
  for (const r of state.rooms)
    if (Array.isArray(r.notes_manual) && r.notes_manual.length) state.tab_notes[String(r.name)] = r.notes_manual;
}
state.tab_copies = Array.isArray(state.tab_copies) ? state.tab_copies : [];
state.tab_labels = (state.tab_labels && typeof state.tab_labels === "object") ? state.tab_labels : {};
state.tab_notes  = (state.tab_notes  && typeof state.tab_notes  === "object") ? state.tab_notes  : {};
state.tab_order  = Array.isArray(state.tab_order) ? state.tab_order : [];   // drag-to-reorder
state.tab_opts   = (state.tab_opts && typeof state.tab_opts === "object") ? state.tab_opts : {};
state.base_tab_id = (typeof state.base_tab_id === "string") ? state.base_tab_id : null;
// Structural edits (insert/delete rows & columns), in the order made:
// [{sheet, kind: insert_rows|delete_rows|insert_cols|delete_cols, at, count}].
// The backend replays these onto the .xlsx; here they drive HF, the cached
// sheet data, and the coordinate translation below.
state.tab_structs = Array.isArray(state.tab_structs) ? state.tab_structs : [];
// Per-sheet cell-lock overrides from the "Lock cell" toolbar button:
// { sheetId: { lock: [addr...], unlock: [addr...] } }, addresses in CURRENT
// grid coordinates. Merged over the preset locks by lockedCellsFor / the
// backend. Rekeyed on structural edits like cellValues.
state.lock_overrides = (state.lock_overrides && typeof state.lock_overrides === "object" &&
                        !Array.isArray(state.lock_overrides)) ? state.lock_overrides : {};

// ─── Structural-edit coordinate translation ──────────────────────────
// Hardcoded TEMPLATE coordinates (lock cells, totals cells, derive reads)
// must follow the user's inserts/deletes. Mirrors _translate_addr in
// backend/estimate_writer.py exactly.
function structOpsFor(sheetId) { return (Array.isArray(state.tab_structs) ? state.tab_structs : []).filter(o => o.sheet === sheetId); }
function _shiftIdx(idx, at, count, insert) {
  if (insert) return idx >= at ? idx + count : idx;
  if (idx >= at && idx < at + count) return null;          // deleted
  return idx >= at + count ? idx - count : idx;
}
// Template-coordinate addr -> CURRENT addr for `sheetId` (null if deleted).
function txAddr(sheetId, addr) {
  const ops = structOpsFor(sheetId);
  if (!ops.length) return addr;
  const m = /^([A-Z]{1,3})([0-9]{1,7})$/i.exec(addr);
  if (!m) return addr;
  let col = m[1].toUpperCase().split("").reduce((a, ch) => a * 26 + (ch.charCodeAt(0) - 64), 0);
  let row = parseInt(m[2], 10);
  for (const op of ops) {
    const rows = op.kind.endsWith("_rows"), insert = op.kind.startsWith("insert");
    if (rows) row = _shiftIdx(row, op.at, op.count, insert);
    else col = _shiftIdx(col, op.at, op.count, insert);
    if (row === null || col === null) return null;
  }
  let s = "";
  while (col > 0) { col--; s = String.fromCharCode(65 + (col % 26)) + s; col = Math.floor(col / 26); }
  return s + row;
}
// HF read at a template coordinate, translated (0 / "" when the cell is gone).
const hfNumTx = (id, addr) => { const t = txAddr(id, addr); return t ? hfNum(id, t) : 0; };

const labelFor = (id) => state.tab_labels[id] || id;
function roleFor(id) {
  if (BASE_ROLE[id]) return BASE_ROLE[id];
  const c = state.tab_copies.find(x => x.id === id);
  return c ? (c.role || "epoxy") : "other";
}
// A tab's underlying TEMPLATE layout sheet: walk copy-source chains (a copy of a
// copy resolves to the original template tab). Mirrors lockedCellsFor's walk —
// used to guard coordinate reads that only make sense on Epoxy/Polish layouts.
function layoutIdFor(id) {
  let cur = id, guard = 0;
  while (guard++ < 20) {
    const c = state.tab_copies.find(x => x.id === cur);
    if (!c) break;
    cur = c.source || "Epoxy";
  }
  return cur;
}

// ─── Hard Bid?: always No ────────────────────────────────────────────
// Hanz, 2026-10-03: "We also need to remove the hard bid discount. Even on active projects and
// direct projects." Removed: the SWITCH -- Kyle's automatic give-back,
//   Epoxy!B74 = IF(B5="yes", IF(D70>=60000, -0.04, IF(B4="yes", IF(D70>=13000, -0.025, 0))))
// and its twins on the other layouts below. Kept: the "Hard Bid Discount" row itself, so a rate
// or a dollar figure the estimator TYPES there replaces Kyle's formula exactly as before.
//
// The rule is that a Hard Bid? cell is never written. Kyle's template ships every one as "No"
// ('Seal (+Jnts)'!B5 is `=Seal!B5`), and nothing else in the workbook reads it, so the automatic
// part prices at zero on every bid and nothing else moves. Held in TWO places because the price
// lives in two engines: HF.setCellValue above (the screen; the proposal's lump sum is its D88) and
// backend/estimate_writer.py fill_estimate (the .xlsx), whose HARD_BID_FLAG_CELLS this list must
// match -- test_no_hard_bid.py fails if it does not. Keyed on the LAYOUT, so a copy is covered,
// and on txAddr, so a row inserted above it is followed. Never a gyp layout: there B5 is Local?.
const HARD_BID_FLAG_LAYOUTS = ["Epoxy", "Polish", "Seal", "Seal (+Jnts)", "Epoxy blank", "Leveling"];
const HARD_BID_FLAG_ADDR = "B5";
function isHardBidFlagCell(sheet, addr) {
  if (!HARD_BID_FLAG_LAYOUTS.includes(layoutIdFor(sheet))) return false;
  // Compared in its CANONICAL spelling: the engine reads a row's leading zeros away ("B05" and
  // "B005" are B5 to it), and comparing the raw text let those through (review of #605).
  const m = /^([A-Za-z]{1,3})0*([0-9]{1,7})$/.exec(String(addr || "").trim());
  const canon = m ? m[1].toUpperCase() + m[2] : String(addr || "").toUpperCase();
  return canon === txAddr(sheet, HARD_BID_FLAG_ADDR);
}
/** Drop a saved "Yes" (anything but "No") off every Hard Bid? cell, so the draft stops carrying a
 *  switch the tool no longer honours. Returns how many went -- non-zero means persist. A saved
 *  "No" (what the intake used to write) is left: it is Kyle's own value, and dropping it would
 *  make every old draft save on open for nothing. */
function dropHardBidFlags() {
  let n = 0;
  for (const key of Object.keys(cellValues)) {
    const cut = key.indexOf("!");
    if (cut <= 0 || !isHardBidFlagCell(key.slice(0, cut), key.slice(cut + 1))) continue;
    if (String(cellValues[key] == null ? "" : cellValues[key]).trim().toLowerCase() === "no") continue;
    delete cellValues[key];
    n++;
  }
  return n;
}

// ─── Base bid + priced options ───────────────────────────────────────
// One tab is the Base bid (state.base_tab_id); the estimator marks OTHER
// priced tabs as proposal options, each shown/hidden and priced as a
// "total" (its own price) or a "deduct" (savings vs. the base). These
// controls live in #bid-bar here AND mirror onto the Proposal Review
// sidebar — both edit state.base_tab_id + state.tab_opts[id].
const PRICED_ROLES = new Set(["epoxy", "polish", "gyp", "seal"]);
// Priced, and yet NEVER the base bid.
//
// The base tab's role drives the proposal TEMPLATE (pick_template) and the whole narrative through
// proposal-review's effectiveWorkType, which deliberately has no seal branch — so a seal base bid
// falls back to the intake work type and prints the EPOXY document carrying the seal's money. That
// is one click away the moment a Seal chip renders, because renderBidOptions gives every visible
// chip a Base-bid radio. Suppressing that radio is the guard; the resolver below is the belt for a
// draft that already carries one.
const OPTION_ONLY_ROLES = new Set(["seal"]);
const isOptionOnlyRole = (r) => OPTION_ONLY_ROLES.has(r);
/** Priced tabs that may legitimately BE the base bid. */
const basePricedTabs = () => pricedTabs().filter(t => !isOptionOnlyRole(t.role));
const isPricedRole = (r) => PRICED_ROLES.has(r);
// role-aware total cells (fixes reading a polish tab at D88 instead of D82).
// TEMPLATE coordinates translated through the sheet's structural edits, so a
// tab with inserted/deleted rows still reads ITS actual totals. A deleted
// totals cell keeps the template addr (deletion of totals rows is blocked in
// the UI; direct API abuse just reads a stale cell, never a wrong-money one).
function totalCellsFor(id) {
  const role = roleFor(id);
  const base = role === "polish" ? TOTAL_CELLS.Polish
             : role === "gyp"    ? TOTAL_CELLS.Gyp
             : role === "seal"   ? TOTAL_CELLS.Seal
             : TOTAL_CELLS.Epoxy;
  if (!structOpsFor(id).length) return base;
  const out = {};
  for (const k in base) out[k] = txAddr(id, base[k]) || base[k];
  return out;
}
function pricedTabs() { return tabs.filter(t => isPricedRole(t.role)); }
const hfNum = (id, addr) => { const v = HF.getValue(id, addr); return typeof v === "number" ? v : 0; };

// ─── Sheet-sourced Area (SF / cove LF) for the proposal ─────────────
// Read a tab's SF / cove-LF input cells (by role/layout, through txAddr so a
// copy tab with row edits still resolves) into a plain {field: number}. Feeds
// state.sheet_area so the proposal's "Area" line follows the resolved BASE
// tab's sheet cells (incl. a copy base) instead of only the intake fields.
function sfFieldsFor(id) {
  const role = roleFor(id);
  const map = role === "gyp"    ? GYP_SF_CELLS
            : role === "polish" ? AREA_SF_CELLS.Polish
            // Seal shares Polish's single SF input (E18, rolled up by B35 on both sheets).
            : role === "seal"   ? AREA_SF_CELLS.Polish
            :                     AREA_SF_CELLS.Epoxy;
  const out = {};
  for (const f in map) out[f] = hfNumTx(id, map[f]);
  return out;
}
// The two epoxy system-name picks (A22/A26) for a tab, as raw strings — the
// caller filters "Options" placeholders (matching renderSystemPreview).
function sysNamesFor(id) {
  return ["A22", "A26"].map(a0 => {
    const a = txAddr(id, a0);
    const v = a ? HF.getValue(id, a) : "";
    return typeof v === "string" ? v : "";
  });
}
// Aggregate the Area buckets from the BASE tab(s) ONLY — options never
// contribute (per Hanz: "SF options should not be present in the proposal").
// combo default base = the epoxy + polish base-kind tabs. Stale snapshots
// (no .sf) contribute nothing. MIRRORS proposal-review.js:baseAreaFrom.
function baseAreaFrom(tabsSnap, baseIds) {
  const acc = {};
  const ids = new Set((baseIds || []).filter(Boolean));
  for (const t of tabsSnap || []) {
    if (!ids.has(t.id) || !t.sf) continue;
    for (const k in t.sf) acc[k] = (acc[k] || 0) + (Number(t.sf[k]) || 0);
  }
  return acc;
}
// The template sheet to open / fall back to for the current work type:
// gyp → the gyp base, polish → Polish, else Epoxy.
function defaultBaseSheet() {
  const wt = (state.work_type || "epoxy").toLowerCase();
  return wt === "gyp" ? GYP_BASE : wt === "polish" ? "Polish" : "Epoxy";
}
// The worksheet tab this draft OPENS on: the one the URL names while that tab still exists on
// this draft, and the work type's base sheet otherwise.
//
// CHECKED AGAINST `tabs`, WHICH IS THE LIVE STRIP, not against the sixteen template names. A
// copied tab is a real tab here and its id is a copy id, so `#sheet=Copy1` has to be honoured —
// and the day somebody deletes Copy1 and reloads an old link, the check is what sends them to the
// base bid instead of to "Failed to load Copy1" with an empty grid.
//
// Restoring one does NOT load the others. showSheet fetches the single tab it is opening and
// nothing else, exactly as a click does, so a remembered tab that init() deferred costs the one
// request a click would have cost — and it is the request the estimator was going to make anyway.
function openingSheet() {
  const fallback = defaultBaseSheet();
  if (typeof window === "undefined" || !window.TWTabMemo) return fallback;
  return window.TWTabMemo.pick(window.TWTabMemo.read(window, "sheet"),
                               tabs.map(t => t.id), fallback);
}
function resolveBaseTab() {
  // `!isOptionOnlyRole` as well as `isPricedRole`: a draft can name a base that is priced but may
  // never be one, and honouring it would price the bid off a seal sheet under the epoxy template.
  const byId = tabs.find(t => t.id === state.base_tab_id && isPricedRole(t.role)
                              && !isOptionOnlyRole(t.role));
  if (byId) return byId;
  const wt = (state.work_type || "epoxy").toLowerCase();
  if (wt === "gyp") {
    const g = tabs.filter(t => t.role === "gyp");             // gyp base = the USG 1-8" tab
    return g.find(t => t.id === GYP_BASE) || g.find(t => t.kind === "base") || g[0] || basePricedTabs()[0] || null;
  }
  if (wt === "polish") {                                      // polish-only base = the Polish tab
    const po = tabs.filter(t => t.role === "polish");
    return po.find(t => t.kind === "base") || po[0] || basePricedTabs()[0] || null;
  }
  const ep = tabs.filter(t => t.role === "epoxy");           // epoxy / combo fallback derivation
  return ep.find(t => t.kind === "base") || ep[0] || basePricedTabs()[0] || null;
}
// Is this sheet part of a COMBO job's combined base bid?
//
// Hanz, 2026-08-12: "If the work type is combo both epoxy and polish are base bids."
//
// ONE definition, used by the bid strip and by the rooms snapshot, because those two disagreeing
// is the bug: the strip showed a single-sheet base while the money summed two, and the snapshot
// would happily list a base sheet as an option against itself. `!state.base_tab_id` because an
// explicit pick narrows a combo to that one sheet — the estimator's deliberate override.
// COMBINED_BASE_ROLES, not "anything but gyp". Both seal sheets are `kind: "base"` template tabs,
// so when seal became a priced role the old exclusion list swept them into a combo job's combined
// base bid — tagging Seal "base bid", removing it from the options list it was just added for, and
// adding its total to the combined price the customer is quoted. Stated as the two roles a combo
// IS, so the next priced system cannot join by default.
const COMBINED_BASE_ROLES = new Set(["epoxy", "polish"]);
function isInCombinedBase(t) {
  if (!t || t.kind !== "base" || !COMBINED_BASE_ROLES.has(t.role)) return false;
  return (state.work_type || "epoxy").toLowerCase() === "combo" && !state.base_tab_id;
}
function ensureOpt(id) {
  if (!state.tab_opts[id]) state.tab_opts[id] =
    { show_system: true, show_diff: false, is_option: false, show: true, price_mode: "total" };
  return state.tab_opts[id];
}
function persistBidOptions() {
  TW.setState({ ...state, base_tab_id: state.base_tab_id, tab_opts: state.tab_opts });
}
const _escBB = (s) => String(s).replace(/[&<>"']/g,
  c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const _moneyBB = (n) => "$" + Number(n || 0).toLocaleString(undefined, { maximumFractionDigits: 0 });

// Render the per-sheet Base-bid toggles + option chips into #bid-bar. Every priced
// tab is a chip with a "Base bid" checkbox; non-base chips carry the option (show +
// total/deduct) controls. Plus, on a combo, the combined Epoxy + Polish chip.
function renderBidOptions() {
  const list = document.getElementById("bid-options-list");
  if (!list) return;
  const wt = (state.work_type || "epoxy").toLowerCase();
  const priced = pricedTabs();
  // Once per render, not per chip: the answer is the same for every option on the job.
  const canPrintOptions = templatePrintsOptions(state.work_type, state.audience);
  // Guard a stale explicit base from an old draft; never overwrite base_tab_id with
  // the auto-derived default (null base = auto; for combo that's Epoxy + Polish).
  // An option-only base is as stale as a deleted one: nulling it lets the derivation below resolve
  // and persist a real base instead of pricing the job off a seal sheet.
  if (state.base_tab_id && !priced.some(t => t.id === state.base_tab_id
                                             && !isOptionOnlyRole(t.role))) state.base_tab_id = null;
  let baseId = state.base_tab_id;
  const autoBase = resolveBaseTab();
  // Non-Combo bids always have one real worksheet as their base. Persist the
  // resolved default so a resumed draft cannot carry an ambiguous Auto base.
  if (!baseId && wt !== "combo" && autoBase) {
    state.base_tab_id = autoBase.id;
    baseId = autoBase.id;
    TW.setState({ base_tab_id: baseId });
  }
  // SEVERAL BASE BIDS (Create Multiple Proposals), the Proposal step's Pricing options card one step earlier. Hanz,
  // 2026-10-27: "we must be able to set a base bid in the excel sheet tab options at the top already". Each sheet's
  // Base-bid control is a CHECKBOX: every ticked sheet is a base bid, tagged "Base Bid N", and becomes its own
  // proposal; the pricing base (base_tab_id) is Base Bid 1. Numbered in this page's tab-strip order, which is the
  // order persistTabState writes priced_tabs in, and priced_tabs is the order the Proposal card numbers by, so
  // Base Bid N reads the same on both steps.
  const tabOrder = tabs.map(t => t.id);
  const tickIds = TWPrice.baseIds(state, tabOrder);
  // A child (a proposal the server made from another draft's estimate) is sent to its parent's estimate before
  // this page draws (TW.redirectProposalChild); its boxes are drawn disabled all the same.
  const childLocked = TWPrice.isProposalChild(state);
  // gyp is a priced role too, so all 5 gyp variants live in `priced` on EVERY
  // job. By default show only the job's own work-type chips (gyp → gyp variants;
  // else → epoxy/polish) plus anything engaged. Cross-type systems stay hidden
  // UNTIL the estimator clicks "+ Add another system" (state.reveal_systems) —
  // this supports the real, if uncommon, multi-system bid (e.g. a big gyp job
  // with a small epoxy scope). Engaged tabs always show, so a revealed option
  // survives a collapse. NOTE: don't treat "non-zero total" as engaged — every
  // sheet carries fixed overhead at 0 SF, so that would never hide anything. The
  // stale-base guard above still runs on the unfiltered `priced` list.
  const chipEngaged = (t) =>
    t.id === baseId || tickIds.indexOf(t.id) >= 0 ||
    (state.tab_opts[t.id] && state.tab_opts[t.id].is_option);
  // A gyp job shows gyp; every other job shows the non-gyp systems, which now includes Seal —
  // that IS the estimator's request ("Seal doesn't come up as an optional system to add"). Anything
  // cross-type stays behind "+ Add another system", engaged tabs always show.
  const defaultChipVisible = (t) => (wt === "gyp") ? (t.role === "gyp" || chipEngaged(t))
                                                   : (t.role !== "gyp" || chipEngaged(t));
  const revealSystems = !!state.reveal_systems;
  const visible = revealSystems ? priced.slice() : priced.filter(defaultChipVisible);
  const hasHiddenSystems = priced.some(t => !defaultChipVisible(t));
  // On a COMBO job both base-kind sheets are the base bid.
  //
  // Hanz, 2026-08-12: "If the work type is combo both epoxy and polish are base bids."
  //
  // That is what the money has always done — with no explicit pick, the lump sum below sums
  // Epoxy + Polish and the proposal prints an Option 1 / Option 2 breakout. This strip was the
  // only thing that disagreed: it rendered Epoxy's radio CHECKED with the "base bid" tag via
  // `soloBase` and offered Polish as "add as option", so the screen showed a single-system bid
  // while charging for two. Worse, clicking the radio that already looked checked collapsed the
  // sum to epoxy alone, dropped the breakout, and this screen had no control to undo it.
  //
  // The Proposal screen has told the truth about this all along (`isPartOfAutoBase` +
  // "Epoxy + Polish (combined)"), so this is that same, already-shipped control one screen
  // earlier — not the "Auto" pseudo-chip Hanz had removed, which named no real sheet.
  //
  // Off combo, nothing changes: the base bid is a real listed sheet, either the estimator's
  // pick or the auto-resolved tab, and every other sheet is an ordinary option chip.
  const comboBoth = wt === "combo" && !baseId;
  const soloBase = (baseId || comboBoth) ? null
                 : (autoBase ? autoBase.id
                             : (visible.length ? visible[0].id : null));
  // The two sheets the combined base bid is made of — the same predicate the rooms snapshot uses,
  // and the same rule proposal-review.js applies, so one draft cannot be described three ways.
  const isPartOfAutoBase = isInCombinedBase;
  // The combined chip's price: the same sheets `isPartOfAutoBase` tags, so the number and the
  // tags can never describe different pairs.
  // The same positive rule as isInCombinedBase, for the same reason: `role !== "gyp"` here would
  // silently add Seal's total to the combined base price.
  const comboComboTotal = () => priced
    .filter(t => t.kind === "base" && COMBINED_BASE_ROLES.has(t.role))
    .reduce((s, t) => s + (HF.ready ? hfNum(t.id, totalCellsFor(t.id).total) : 0), 0);
  const baseBox = (val, checked, label) =>
    `<label class="bb-baselbl" title="Base bid: tick to give this its own proposal"><input type="checkbox" class="bb-base" value="${_escBB(val)}"${checked ? " checked" : ""}${childLocked ? " disabled" : ""}> <span class="bb-name">${_escBB(label)}</span></label>`;
  // ONE CHOICE PER SHEET. Hanz, 2026-10-27: "There should be an option to make multiple base bids and there should be
  // an option to make it an option in one proposal". The base-bid box hid a sheet's option controls the moment it was
  // ticked and showed them only unticked, so the two choices never stood side by side and the option road was not
  // found. Each sheet now has one three-way switch: Base bid (its own proposal) | Option (inside the proposal, under
  // the base) | Off. `segs` names the segments drawn ("base", "option", "off"); `role` the one that is on; `lock` the
  // ones drawn disabled. The Base segment keeps the box's class (bb-base), so it takes the box's road in wireBidBar.
  const roleSwitch = (t, role, segs, lock) => {
    const v = _escBB(t.id), nm = _escBB("bb-role-" + t.id);
    const one = (seg, cls, label) => segs.indexOf(seg) < 0 ? "" :
      `<label class="bb-seg-btn${role === seg ? " on" : ""}"><input type="radio" class="${cls}" value="${v}" name="${nm}"` +
      `${role === seg ? " checked" : ""}${lock.indexOf(seg) >= 0 ? " disabled" : ""}> ${label}</label>`;
    return `<span class="bb-seg" role="radiogroup" aria-label="${_escBB(labelFor(t.id))}: base bid, option or off">` +
      one("base", "bb-base", "Base bid") + one("option", "bb-isopt", "Option") + one("off", "bb-off", "Off") + `</span>`;
  };
  let html = "";
  // Combo's combined base, as a real named chip and — the part this screen never had — the way
  // BACK from a single-sheet pick. Narrowing a combo to one sheet was one click and permanent
  // here; only the Proposal screen could restore the pair.
  if (wt === "combo") {
    html += `<span class="bb-opt bb-combined">` +
      baseBox("", !baseId, "Epoxy + Polish (combined)") +
      `<span class="bb-price">${_moneyBB(comboComboTotal())}</span>` +
      (comboBoth ? `<span class="bb-tag">base bid</span>`
                 : `<span class="bb-sub"><span class="bb-hint">Both sheets as one base bid</span></span>`) +
      `</span>`;
  }
  html += visible.map(t => {
    const o = state.tab_opts[t.id] || {};
    // A base bid: the pricing base, or another ticked sheet (Base Bid 2, 3...). Never an option-only sheet, which
    // has no box to tick.
    const isBase = !isOptionOnlyRole(t.role)
      && (baseId === t.id || soloBase === t.id || tickIds.indexOf(t.id) >= 0);
    const isOpt = !!o.is_option, show = o.show !== false, mode = o.price_mode === "deduct" ? "deduct" : "total";
    const tot = HF.ready ? hfNum(t.id, totalCellsFor(t.id).total) : 0;
    // An option-only sheet gets its NAME, not a Base-bid radio. Every visible chip used to carry
    // one, so the moment Seal became visible the base bid was one click from a document the tool
    // cannot produce: role "seal" has no template, so effectiveWorkType falls back to the intake
    // type and the customer receives the Epoxy proposal carrying the seal's price.
    const optOnly = isOptionOnlyRole(t.role);
    const nameCell = optOnly
      ? `<span class="bb-name" title="Priced as an option only, never as the base bid">${_escBB(labelFor(t.id))}</span>`
      : `<span class="bb-name">${_escBB(labelFor(t.id))}</span>`;
    // The switch. A sheet inside a combo's combined base offers only Base bid (to bid it on its own): it cannot be an
    // option against a base it is part of. A child's base bids are its parent's, so on a child the Base segment is
    // read-only everywhere and a base bid's whole switch is; its other sheets' Option / Off stay its own.
    const inCombined = !isBase && isPartOfAutoBase(t);
    const role = isBase ? "base" : (isOpt ? "option" : "off");
    const segs = inCombined ? ["base"] : (optOnly ? ["option", "off"] : ["base", "option", "off"]);
    const lock = childLocked ? (isBase ? ["base", "option", "off"] : ["base"]) : [];
    let inner = nameCell +
                `<span class="bb-price">${tot ? _moneyBB(tot) : ""}</span>` +
                roleSwitch(t, inCombined ? "" : role, segs, lock);
    if (isBase) {
      // "Base Bid N", the label the Proposal card prints for the same sheet (TWPrice.baseLabelFor).
      inner += `<span class="bb-tag">${_escBB(TWPrice.baseLabelFor(state, t.id, tabOrder) || "base bid")}</span>`;
      // THE ONE-CLICK BASE MOVE. The radio this box replaced moved the base in one click; a tick only adds a base
      // bid, so an estimator ticking Polish out of habit got Base Bid 2 while Epoxy went on being the price. A ticked
      // sheet that is not the pricing base carries this button, which makes it Base Bid 1 (the old base stays ticked).
      // (With a pricing base, `soloBase` is null, so a base chip here that is not the base is a ticked sheet.)
      if (baseId && t.id !== baseId && !childLocked) {
        inner += `<button type="button" class="bb-mkbase" data-id="${_escBB(t.id)}" title="Price the proposal from this sheet; ${_escBB(labelFor(baseId))} stays a base bid">Make Base Bid 1</button>`;
      }
    } else if (isPartOfAutoBase(t)) {
      // BOTH sheets carry the tag on a combo — that is the whole ask. No option controls: a
      // sheet already inside the base bid cannot also be an option against it, which is the
      // double-count the rooms snapshot used to build.
      inner += `<span class="bb-tag">base bid</span>` +
        `<span class="bb-sub"><span class="bb-hint">Part of the combined base bid — ` +
        `choose Base bid to bid this sheet on its own.</span></span>`;
    } else if (isOpt) {
      // An Option's own controls, under the switch, exactly as the "add as option" box opened them.
      inner += `<span class="bb-sub">` +
        `<span class="bb-optsub">` +
        `<label><input type="checkbox" class="bb-show"${show ? " checked" : ""}> show in proposal</label>` +
        // Marked an option but not shown = configured into thin air: the rooms snapshot drops
        // `show === false` rows, so it reaches neither the PDF nor the customer portal. That
        // combination was completely silent, and the ticked "add as option" reads as done.
        // Hanz, 2026-08-13: "There are two options but the PDF Shows one."
        ((isOpt && !show)
          ? `<span class="bb-inert">Not shown anywhere until “show in proposal” is ticked.</span>`
          : "") +
        // The other way an option reaches nobody: this job's template has no price-line block to
        // print it in. Same amber treatment, because it is the same class of surprise — and worth
        // saying even when the option is otherwise configured correctly.
        ((isOpt && show && !canPrintOptions)
          ? `<span class="bb-inert">This ${_escBB(state.audience || "Direct")} template does not print options, so nothing will reach the proposal.</span>`
          : "") +
        `<span class="bb-modewrap">price as <select class="bb-mode"><option value="total"${mode === "total" ? " selected" : ""}>total</option><option value="deduct"${mode === "deduct" ? " selected" : ""}>add/deduct</option></select></span>` +
        `</span></span>`;
    }
    return `<span class="bb-opt" data-id="${_escBB(t.id)}">${inner}</span>`;
  }).join("");
  // "+ Add another system" — reveals the cross-work-type chips (e.g. Epoxy/Polish
  // on a gyp job) so the estimator can mark them as options for a multi-system
  // bid. Only shown when there ARE hidden systems to reveal.
  // Hanz, 2026-10-27: "I couldn't add more base bids". A third base bid is often a sheet of another system (the Gyp
  // sheets on an epoxy job), and "+ Add another system" did not say that is where they were. The button names them.
  if (hasHiddenSystems) {
    // "Gyp, Leveling…": the systems behind the button, by role, in sheet order, three at most.
    const kinds = [];
    priced.filter(t => !defaultChipVisible(t)).forEach(t => {
      const r = String(t.role || "").toLowerCase();
      const n = r ? r.charAt(0).toUpperCase() + r.slice(1) : "";
      if (n && kinds.indexOf(n) < 0) kinds.push(n);
    });
    const lbl = revealSystems ? "− Fewer sheets"
      : "+ Show other sheets (" + kinds.slice(0, 3).join(", ") + (kinds.length > 3 ? "…" : "") + ")";
    html += `<span class="bb-opt bb-addsys"><button type="button" class="bb-addsys-btn">${_escBB(lbl)}</button></span>`;
  }
  list.innerHTML = html;
  // The legend explains base vs. option. On a combo it has to say the thing that is not obvious
  // from the controls: the price already covers both sheets, and picking one is how you narrow
  // the bid, not how you confirm it.
  // Redrawn on every render, so a refused untick's sentence (wireBidBar) goes once the bar changes again.
  const hint = document.getElementById("bid-options-hint");
  if (hint && wt === "combo") {
    hint.innerHTML = "A combo bid is <b>both</b> sheets: Epoxy&nbsp;+&nbsp;Polish are the " +
      "<b>base&nbsp;bid</b> and the proposal prices them as Option&nbsp;1 and Option&nbsp;2. " +
      "Pick a single sheet only to bid that system <b>on its own</b>.";
  } else if (hint) {
    // The same words estimate-review.html ships, and the Proposal step's Pricing options card prints.
    hint.innerHTML = "<b>Base&nbsp;bid</b> = its own proposal. <b>Option</b> = listed inside the proposal under the base. " +
      "<b>Off</b> = not on the proposal. With two or more base bids, press <b>Create Multiple Proposals</b> on the Proposal step.";
  }
}

// Delegated listeners on #bid-bar (static container — attach once).
function wireBidBar() {
  const list = document.getElementById("bid-options-list");
  if (!list) return;
  // A base-bid change, whichever control made it (a box, or "Make Base Bid 1"): the patch
  // { base_tab_id, base_tab_ids } lands, then the one base-change path runs.
  const applyBasePatch = (patch, priorBaseId) => {
    state.base_tab_id = patch.base_tab_id;
    state.base_tab_ids = patch.base_tab_ids;
    patch.base_tab_ids.forEach(id => { if (state.tab_opts[id]) state.tab_opts[id].is_option = false; });  // base ≠ option
    // The Proposal step's edits to the base's lines follow the new base, by THE SAME RULE its own
    // base picker applies (TWPrice.applyBasePick). This used to clear only
    // price_overrides.single_bid, so Hanz, 2026-09-26: "the base bid was not updating" -- a base
    // line saved with the old tab's figure went on printing it. And then: keep the words. His
    // words stay; the amount, the words for the tab's system and the tax wording are the new
    // base's. `roles` from this page's own tab list: a copy made a moment ago is not in
    // priced_tabs until persistTabState below prices it.
    if (state.base_tab_id !== priorBaseId) {
      TWPrice.applyBasePick(state.price_overrides, priorBaseId, state.base_tab_id, state.priced_tabs,
                            { workType: state.work_type,
                              roles: Object.fromEntries(tabs.map(t => [t.id, t.role])),
                              // The tax wording the base line prints before the pick, so a line
                              // in the old shape is read as drawing it would read it.
                              basePhrase: TWPrice.draftBasePhrase(state) });
    }
    // Base moved or only the ticked list changed, the same save: renderBidOptions redraws the tags, and
    // persistTabState lands base_tab_id, base_tab_ids and priced_tabs (the Proposal card numbers by its order).
    renderBidOptions();
    // PRICED AND SAVED: persistTabState takes the pricing snapshot (priced_tabs, the lump sum, the
    // rooms) and then saves, where persistBidOptions only saved. Picking a sheet the snapshot had
    // not priced yet (a copy made a moment ago, no cell edited since) and leaving by a step pill
    // sent the Proposal step a base it could not find, and it fell back to the Epoxy tab's price
    // and wrote that over the pick. It also carries this page's cell edits (`cellValues`), which
    // the `...state` in persistBidOptions put back to what they were when the page opened.
    persistTabState();   // a base bid change: priced and saved
    // The bottom Total bar follows the base tab, so a new base has to repaint it here: nothing
    // else on this path does, and the bar kept the previous base's lump sum until the next cell
    // edit or reload (Hanz, 2026-09-25: base back to Epoxy $7,696, bar still read $15,149).
    try { if (HF && HF.ready) updateTotalBarFromHF(); } catch {}
    // A PARENT THAT HAS SEPARATE PROPOSALS (Create Multiple Proposals). Hanz, 2026-10-28: "Why is there an extra epoxy
    // tab when we only have Epoxy and Polish?" Each proposal is matched to its sheet, so a new Base Bid 1 leaves the
    // proposal on that sheet out of step until Refresh moves it (drafts.refresh_proposals). Said on the bar's hint line
    // once the save is under way; the next redraw takes it away, like a refused untick's sentence.
    if (typeof TW === "object" && TW && typeof TW.readProposals === "function"
        && state.base_tab_id !== priorBaseId && !TWPrice.isProposalChild(state)) {
      Promise.resolve(TW.readProposals()).then((view) => {
        const hint = view && Array.isArray(view.members) && view.members.length > 1
          ? document.getElementById("bid-options-hint") : null;
        if (hint) hint.textContent = "This project has separate proposals: press Refresh on the Proposal step so they follow.";
      }).catch(() => {});
    }
  };
  // "+ Add another system" / "− Fewer systems" toggle (a button → click, not change).
  list.addEventListener("click", (e) => {
    if (e.target.classList.contains("bb-mkbase")) {   // "Make Base Bid 1" on a ticked sheet
      const to = e.target.dataset && e.target.dataset.id;
      const priorBaseId = state.base_tab_id;
      if (TWPrice.isProposalChild(state) || !to) return;   // a child's base is its parent's
      if (!priorBaseId || to === priorBaseId) return;
      // The same move the old radio made (TWPrice.moveBaseId with `keep`): the sheet becomes Base Bid 1 and the old
      // base stays ticked in its place, then the same base-change path a box takes.
      applyBasePatch({ base_tab_id: to,
                       base_tab_ids: TWPrice.moveBaseId(state, priorBaseId, to, tabs.map(t => t.id), true) },
                     priorBaseId);
      return;
    }
    if (!e.target.classList.contains("bb-addsys-btn")) return;
    state.reveal_systems = !state.reveal_systems;
    renderBidOptions();
    TW.setState({ ...state, reveal_systems: state.reveal_systems });
  });
  list.addEventListener("change", (e) => {
    const el = e.target;
    if (el.classList.contains("bb-base")) {          // Base-bid checkbox ticked or unticked
      // A child's boxes are drawn disabled; one that is fired at anyway changes nothing.
      if (TWPrice.isProposalChild(state)) return;
      const priorBaseId = state.base_tab_id;
      // THE PROPOSAL CARD'S RULE (TWPrice.toggleBaseId), numbered in this page's tab-strip order: a tick adds a
      // base bid; unticking the pricing base moves it to the next ticked sheet; the last one is refused. The
      // combo's combined chip (value "") is one base on its own, as it is there.
      const patch = TWPrice.toggleBaseId(state, el.value, el.checked, tabs.map(t => t.id));
      if (!patch) {
        if (!el.checked) {
          el.checked = true;
          const hint = document.getElementById("bid-options-hint");
          if (hint) hint.innerHTML = "A proposal needs a base bid. Tick another sheet first, then untick this one.";
        }
        return;
      }
      applyBasePatch(patch, priorBaseId);
      return;
    }
    const wrap = el.closest(".bb-opt"); if (!wrap || !wrap.dataset.id) return;
    const o = ensureOpt(wrap.dataset.id);
    if (el.classList.contains("bb-isopt") || el.classList.contains("bb-off")) {   // the switch's Option or Off
      // A BASE BID switched to Option or Off leaves the base bids first, by the box's own rule (TWPrice.toggleBaseId):
      // the pricing base hands Base Bid 1 to the next base bid, the last one is refused. A child's base bids are its
      // parent's: its switch on a base bid is drawn disabled, and one fired at anyway changes nothing.
      const order = tabs.map(t => t.id);
      const priorBaseId = state.base_tab_id;
      let patch = null;
      if (TWPrice.baseIds(state, order).indexOf(wrap.dataset.id) >= 0) {
        patch = TWPrice.isProposalChild(state) ? null : TWPrice.toggleBaseId(state, wrap.dataset.id, false, order);
        if (!patch) {
          renderBidOptions();   // the switch goes back to Base bid
          const hint = document.getElementById("bid-options-hint");
          if (hint && !TWPrice.isProposalChild(state)) {
            hint.innerHTML = "A proposal needs a base bid. Make another sheet a Base bid first, then switch this one.";
          }
          return;
        }
      }
      if (el.classList.contains("bb-isopt")) {
        o.is_option = el.checked;
        // Reset `show`, don't merely default it: an option un-shown earlier stayed un-shown when
        // re-enabled, so ticking "add as option" did nothing anywhere. Same fix as the Proposal
        // screen's pr-isopt handler — the two strips write the same state and must agree.
        if (o.is_option) { o.show = true; if (!o.price_mode) o.price_mode = "total"; }
      } else {
        o.is_option = false;
      }
      if (patch) {
        applyBasePatch(patch, priorBaseId);   // redraws, prices and saves (is_option with it)
      } else {
        renderBidOptions();   // the Option controls open or close under the switch
        persistBidOptions();
      }
      // The redraw replaced the switch: keep the keyboard on it (arrow keys walk a radio group).
      try {
        const again = Array.from(list.querySelectorAll("input." + (el.classList.contains("bb-off") ? "bb-off" : "bb-isopt")))
          .filter(x => x.value === wrap.dataset.id)[0];
        if (again) again.focus();
      } catch {}
      return;
    } else if (el.classList.contains("bb-show")) {
      o.show = el.checked;
    } else if (el.classList.contains("bb-mode")) {
      o.price_mode = el.value === "deduct" ? "deduct" : "total";
    }
    persistBidOptions();
  });
}

// Display order of tab ids: saved order first (filtered to ones that still
// exist), then any new/unsaved ids appended (so a fresh copy shows up at the end).
function orderedIds() {
  const all = [...sheets, ...state.tab_copies.map(c => c.id)];
  const seen = new Set();
  const ordered = [];
  for (const id of state.tab_order) if (all.includes(id) && !seen.has(id)) { ordered.push(id); seen.add(id); }
  for (const id of all) if (!seen.has(id)) ordered.push(id);
  return ordered;
}

let tabs = [];
function buildTabs() {
  const byId = {};
  for (const id of sheets) byId[id] = { id, label: labelFor(id), role: roleFor(id), kind: "base" };
  for (const c of state.tab_copies)
    byId[c.id] = { id: c.id, label: labelFor(c.id), role: c.role || "epoxy", kind: "copy", source: c.source };
  tabs = orderedIds().map(id => byId[id]).filter(Boolean);
}

// Drag-to-reorder (Excel-style): move draggedId to targetId's slot.
// Smooth pointer-based, horizontal-only drag-to-reorder. The grabbed tab follows
// the cursor (no transition → no lag); the other tabs slide to open a gap (CSS
// transition). On release the new order is committed and the bar re-renders.
let _drag = null;
let suppressNextClick = false;

function beginTabDrag(e, btn) {
  if (e.button != null && e.button !== 0) return;     // left button / primary only
  if (e.target.closest(".room-del")) return;          // let the × delete work
  const buttons = Array.from(tabBar.querySelectorAll("button"));
  const fromIndex = buttons.indexOf(btn);
  if (fromIndex < 0) return;
  const rects = buttons.map(b => {
    const r = b.getBoundingClientRect();
    return { el: b, center: r.left + r.width / 2 };
  });
  _drag = { btn, fromIndex, buttons, rects, startX: e.clientX,
            width: btn.getBoundingClientRect().width, toIndex: fromIndex,
            active: false, pointerId: e.pointerId };
  window.addEventListener("pointermove", onTabDragMove);
  window.addEventListener("pointerup", onTabDragEnd, { once: true });
}

function onTabDragMove(e) {
  if (!_drag) return;
  const dx = e.clientX - _drag.startX;
  if (!_drag.active) {
    if (Math.abs(dx) < 5) return;                     // threshold → preserve click/dblclick
    _drag.active = true;
    document.body.style.userSelect = "none";
    _drag.btn.classList.add("dragging");
    try { _drag.btn.setPointerCapture(_drag.pointerId); } catch (_) {}
  }
  _drag.btn.style.transform = `translateX(${dx}px)`;  // follow cursor, horizontal only
  const { rects, fromIndex, width } = _drag;
  const projected = rects[fromIndex].center + dx;
  let to = fromIndex;
  while (to < rects.length - 1 && projected > rects[to + 1].center) to++;
  while (to > 0 && projected < rects[to - 1].center) to--;
  _drag.toIndex = to;
  rects.forEach((r, i) => {                            // slide siblings to open the gap
    if (i === fromIndex) return;
    let shift = 0;
    if (fromIndex < to && i > fromIndex && i <= to) shift = -width;
    else if (fromIndex > to && i >= to && i < fromIndex) shift = width;
    r.el.style.transition = "transform .15s ease";
    r.el.style.transform = shift ? `translateX(${shift}px)` : "";
  });
}

function onTabDragEnd() {
  window.removeEventListener("pointermove", onTabDragMove);
  const d = _drag; _drag = null;
  if (!d) return;
  document.body.style.userSelect = "";
  d.rects.forEach(r => { r.el.style.transition = ""; r.el.style.transform = ""; });
  d.btn.classList.remove("dragging");
  if (!d.active) return;                               // never moved → it was a click
  suppressNextClick = true;                            // don't let the drop fire a tab switch
  setTimeout(() => { suppressNextClick = false; }, 60);
  if (d.toIndex === d.fromIndex) return;               // dropped in place
  const order = d.buttons.map(b => b.dataset.sheet);   // current displayed order
  const [moved] = order.splice(d.fromIndex, 1);
  order.splice(d.toIndex, 0, moved);
  state.tab_order = order;
  buildTabs();
  TW.setState({ ...state, tab_order: state.tab_order });
  renderTabs();
}

function allLabels(exceptId) {
  return new Set(tabs.filter(t => t.id !== exceptId).map(t => labelFor(t.id).toLowerCase()));
}
function validateLabel(label, exceptId) {
  const n = String(label || "").trim();
  if (!n) return "Enter a tab name.";
  if (n.length > 31) return "Name must be 31 characters or fewer.";
  if (/[!:\\/?*\[\]"]/.test(n)) return 'Name can\'t contain  ! : \\ / ? * [ ] "';
  if (allLabels(exceptId).has(n.toLowerCase())) return `"${n}" is already a tab name.`;
  return null;
}
function uniqueLabel(base) {
  const used = allLabels(null);
  const root = base.slice(0, 31);
  if (!used.has(root.toLowerCase())) return root;
  for (let i = 2; ; i++) {                                  // reserve room for the suffix
    const suffix = " " + i;
    const label = base.slice(0, 31 - suffix.length) + suffix;
    if (!used.has(label.toLowerCase())) return label;
  }
}
function nextCopyId() {
  // ids and display labels are SEPARATE namespaces — "Copy<N>" is only ever an id.
  const used = new Set([...sheets, ...state.tab_copies.map(c => c.id)]);
  let i = 1; while (used.has("Copy" + i)) i++; return "Copy" + i;
}

// True worksheet copy: clone the source's CURRENT contents (template cells +
// the user's own edits) into a fresh HF sheet, and mirror its "<src>!.." edits
// onto the copy's keys so the backend duplicate starts identical too.
function copyTab(sourceId) {
  const srcTab = tabs.find(t => t.id === sourceId);
  if (!srcTab) return;
  if (state.tab_copies.length >= MAX_COPIES) { alert(`Limit is ${MAX_COPIES} copied tabs.`); return; }
  const src = sheetCache[sourceId];
  if (!src || !src.cells) { alert("Open that sheet once before copying it."); return; }
  const newId = nextCopyId();
  if (!HF.createSheet(newId)) { alert("Couldn't create a copy."); return; }
  HF.loadSheet(newId, src.cells);
  sheetCache[newId] = { ...src, sheet: newId };
  for (const key of Object.keys(cellValues)) {           // replay source edits onto the copy
    if (key.startsWith(sourceId + "!")) {
      const addr = key.slice(sourceId.length + 1);
      // Project info (A1:D10) is shared via =Epoxy! mirrors — don't fork it onto the copy.
      if (isProjectInfoCell(addr)) continue;
      cellValues[newId + "!" + addr] = cellValues[key];
      HF.setCellValue(newId, addr, cellValues[key]);
    }
  }
  const label = uniqueLabel(labelFor(sourceId) + " copy");
  state.tab_copies = [...state.tab_copies, { id: newId, source: sourceId, role: srcTab.role }];
  // The copy starts from the source's CURRENT layout (transformed cache), so
  // it inherits the source's structural edits under its own id — that keeps
  // txAddr/lockedCellsFor right on the copy AND tells the backend to replay
  // the same inserts/deletes on the cloned worksheet.
  const srcOps = structOpsFor(sourceId);
  if (srcOps.length) state.tab_structs = [...state.tab_structs, ...srcOps.map(o => ({ ...o, sheet: newId }))];
  // The copy inherits the source's per-cell lock overrides under its own id —
  // coordinate spaces match (same op prefix on both), so a deep copy is valid.
  const srcOv = state.lock_overrides[sourceId];
  if (srcOv) state.lock_overrides[newId] = { lock: [...(srcOv.lock || [])], unlock: [...(srcOv.unlock || [])] };
  state.tab_labels = { ...state.tab_labels, [newId]: label };
  // Place the copy immediately to the RIGHT of the sheet it was copied from
  // (Excel behavior), not at the far end of the tab bar.
  const order = orderedIds();              // includes newId (appended at the end)
  const ni = order.indexOf(newId);
  if (ni >= 0) order.splice(ni, 1);
  const si = order.indexOf(sourceId);
  order.splice(si >= 0 ? si + 1 : order.length, 0, newId);
  state.tab_order = order;
  buildTabs();
  // Stamp the picked remodel rate onto the new tab. The cellValues replay above
  // already carries it when the source itself was overridden, but that is a side
  // effect of copying edits, not a guarantee: it does nothing when the source is
  // a layout the old override list never wrote (Seal, Leveling, Epoxy blank), and
  // nothing when the estimator copies BEFORE picking a county. Re-running the
  // override here means a priced option can never quote Kyle's 10% placeholder
  // while the pill overhead claims the real rate is applied automatically.
  // Runs after buildTabs() so `remodelRateTargets` can see the new tab.
  applyRemodelRateOverride(effectiveRemodelRate());
  // A copy starts with its SOURCE's Taxable? / Remodel Tax? answers, as its own. The
  // clone above carries the PRISTINE template's cell (a literal 'Yes' on four layouts,
  // a mirror of another sheet on the rest) and the cellValues replay deliberately skips
  // A1:D10, so without this a copy of an exempt sheet charged 9.475% while its box read
  // "No" -- Kyle's report. Also after buildTabs(), so the copy's layout resolves.
  copyJobFlags(sourceId, newId);
  // And the filed markup rates, for the third time the same reason: the backend
  // clones a copy from the PRISTINE template, so its rate cells arrive holding the
  // template's own percent. The cellValues replay above carries them when the source
  // was already written, which is a side effect of copying edits rather than a
  // guarantee — it does nothing for a copy made before the rules loaded. Also after
  // buildTabs(), so markupRateTargets can see the new tab.
  applyMarkupRates();
  TW.setState({ ...state, tab_copies: state.tab_copies, tab_labels: state.tab_labels,
                tab_order: state.tab_order, cell_values: cellValues });
  renderTabs();
  showSheet(newId);
}

// Rename = change the DISPLAY label only (id, cellValues, formulas untouched).
function renameTab(id, rawNew) {
  const newLabel = String(rawNew || "").trim();
  if (!newLabel || newLabel === labelFor(id)) { renderTabs(); return; }
  const err = validateLabel(newLabel, id);
  if (err) { alert(err); renderTabs(); return; }
  state.tab_labels = { ...state.tab_labels, [id]: newLabel };
  buildTabs();
  TW.setState({ ...state, tab_labels: state.tab_labels });
  renderTabs();
  if (activeSheet === id) badge.textContent = newLabel.toUpperCase();
}

/** Re-key the Proposal step's PRICE line entries when the line they belong to goes away.
 *
 *  price_overrides.lines / .lines2 hold a price line's edited words and .before / .after the lines
 *  the estimator typed above and below it, all keyed by the line: "option:<tab id>" (and that
 *  option's own tax rows, "option:<tab id>:sales_tax" / ":remodel" / ":total") or "manual:<i>" by
 *  position. Both keys get reused — a deleted copy's id goes to the NEXT copy (nextCopyId), and a
 *  removed manual line moves every later line up one — so an entry left behind prints on an
 *  unrelated line of the customer's proposal: the words typed under one option turning up under a
 *  new one. `rename(key)` answers the entry's new key, or null to forget it. */
function reKeyPriceLineOverrides(rename) {
  const pov = state.price_overrides;
  if (!pov || typeof pov !== "object" || Array.isArray(pov)) return;
  // ...and the bullets the estimator set on those lines (line_props) and on the lines typed around
  // them (before_props / after_props), keyed exactly the same way.
  for (const bucket of ["lines", "lines2", "before", "after", "line_props", "before_props", "after_props"]) {
    const m = pov[bucket];
    if (!m || typeof m !== "object" || Array.isArray(m)) continue;
    const moved = {};
    for (const k of Object.keys(m)) {
      const to = rename(k);
      if (to === k) continue;
      if (to != null) moved[to] = m[k];
      delete m[k];
    }
    Object.assign(m, moved);
  }
}

// Delete is offered for copied tabs only (base template tabs stay).
async function deleteTab(id) {
  // Invariant: never delete a base template tab — it would break the hardcoded
  // Epoxy!/Polish! reads + the canonical project-info block.
  if (BASE_ROLE[id] || sheets.includes(id) || !state.tab_copies.some(c => c.id === id)) return;
  const ok = await TW.confirmDanger({ title: "Delete tab?", before: "Delete the ", name: labelFor(id),
    after: " tab?", detail: "Its estimate is removed.", confirmText: "Delete", tone: "danger" });
  if (!ok) return;
  HF.removeSheet(id);
  for (const key of Object.keys(cellValues)) if (key.startsWith(id + "!")) delete cellValues[key];
  delete sheetCache[id];
  state.tab_copies = state.tab_copies.filter(c => c.id !== id);
  delete state.tab_labels[id];
  delete state.tab_notes[id];
  delete state.tab_opts[id];
  delete state.lock_overrides[id];   // freed copy ids get reused — don't leak locks
  // Same reuse hazard for the per-option PRICE display override: nextCopyId()
  // hands the freed "Copy<N>" id to the NEXT copy, so a leftover
  // price_overrides.options[id] would print this deleted tab's overridden
  // amount/label on the new (unrelated) option's customer proposal. Drop it.
  if (state.price_overrides && state.price_overrides.options) delete state.price_overrides.options[id];
  // ...and the option's edited words and the lines typed around it and its own tax rows.
  reKeyPriceLineOverrides(k => (k === "option:" + id || k.startsWith("option:" + id + ":")) ? null : k);
  const wasBase = state.base_tab_id === id;
  // A deleted sheet is no base bid of this estimate. (A proposal already made from it is not removed here: the
  // server only skips it on Refresh, `sheet_gone`.) When it was the pricing base and other sheets are ticked, the next one is the base, as unticking it
  // on the Proposal step would make it; else the base falls back to the derived one, below.
  const leftBases = Array.isArray(state.base_tab_ids) ? state.base_tab_ids.filter(x => x !== id && x !== state.base_tab_id) : null;
  if (leftBases) state.base_tab_ids = state.base_tab_ids.filter(x => x !== id);
  if (wasBase) state.base_tab_id = (leftBases && leftBases.length) ? leftBases[0] : null;   // else fall back to auto-derive
  buildTabs();
  // Deleting the BASE copy changes the base, to the one the sheet derives (renderBidOptions
  // persists it), so the copy's edited base lines follow it by THE SAME RULE both base pickers
  // apply (TWPrice.applyBasePick): his words stay, the amount, the words for the tab's system and
  // the tax wording are the derived base's. Applied NOW, while priced_tabs still holds the copy: a
  // base line frozen at the copy's figure is the tool's while a tab prices it, and the next pricing
  // takes the copy's figure off the draft. Without it the copy's figure printed under the derived
  // base's price, unasked. `roles`: the copy has left this page's tab list, not priced_tabs.
  if (wasBase) {
    const next = state.base_tab_id ? resolveBaseTab()
      : (state.work_type || "epoxy").toLowerCase() === "combo" ? null : resolveBaseTab();
    TWPrice.applyBasePick(state.price_overrides, id, next ? next.id : null, state.priced_tabs,
                          { workType: state.work_type,
                            roles: Object.fromEntries(tabs.map(t => [t.id, t.role])),
                            basePhrase: TWPrice.draftBasePhrase(state) });
  }
  TW.setState({ ...state, tab_copies: state.tab_copies, tab_labels: state.tab_labels,
                tab_notes: state.tab_notes, tab_opts: state.tab_opts,
                base_tab_id: state.base_tab_id, cell_values: cellValues });
  renderTabs();
  if (activeSheet === id) showSheet(defaultBaseSheet());
}

// Inline rename: double-click a tab → editable input (Enter commits, Esc cancels).
function startRename(btn, id) {
  const input = document.createElement("input");
  input.type = "text"; input.value = labelFor(id); input.className = "room-rename";
  input.maxLength = 31;
  btn.replaceWith(input);
  input.focus(); input.select();
  let done = false;
  const finish = (commit) => {
    if (done) return; done = true;
    if (commit) renameTab(id, input.value);
    else renderTabs();
  };
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); finish(true); }
    else if (e.key === "Escape") { e.preventDefault(); finish(false); }
  });
  input.addEventListener("blur", () => finish(true));
}

// Auto-derive per-tab notes (cove base) from the tab's cove LF cells.
function deriveNotes(id) {
  // E34/E37 are the EPOXY-layout cove cells. On Polish/Gyp/other layouts those
  // same coords hold unrelated takeoff numbers, so the cove heuristic would
  // false-positive — gate it to Epoxy-layout tabs (mirrors phaseAt's guard).
  if (layoutIdFor(id) !== "Epoxy") return [];
  // Template coords translated through the tab's structural edits.
  const out = [];
  if (hfNumTx(id, "E34") + hfNumTx(id, "E37") > 0) out.push('Includes 6" Cove Base');
  return out;
}

async function init() {
  // 0a. THE WORKBOOK LIST, ON THE WIRE BEFORE THE PROFILE COMES BACK.
  //
  //     Both of these are auth-gated GETs that read nothing off the signed-in user, and both
  //     used to sit behind `await TWAuth.ready` -- which settles only once /api/me has
  //     answered, a round trip made AFTER the bearer token they need was already in hand.
  //     bootFetch waits on TWAuth.tokenReady instead, so they overlap /api/me rather than
  //     queue behind it. The await below is unchanged and still gates every write.
  const _sheetsReady = bootFetch("/api/sheets");
  // 0b. And the named expressions, which are AWAITED at step 2b and were FETCHED there too --
  //     after `await /api/sheets`, although they depend on nothing that call returns. That is
  //     a second full round trip serialised behind the first for no reason. Only REGISTERING
  //     them needs the sheet ids, and that still happens at 2b where it always did.
  const _namedReady = bootFetch("/api/named-expressions");
  // Wait for the Supabase session/token to be ready before any /api/* call —
  // every endpoint is auth-gated, so firing before the token is set 401s and
  // the grid shows "Failed to load …".
  try { if (window.TWAuth && window.TWAuth.ready) await window.TWAuth.ready; } catch {}
  // 0c. The markup rates an admin filed, fetched now and AWAITED at step 3d. Fired
  //     here rather than awaited here so it overlaps the sheet load instead of
  //     adding a round trip to a page that already makes four; it must be after the
  //     auth await because every /api/* response is gated and a 401 would price
  //     nothing. loadMarkupRules never rejects — a failure is "no rules", which
  //     leaves every rate cell exactly as Kyle's template has it.
  const _markupRulesReady = loadMarkupRules();
  // 1. Tab bar + sheet list — fired at 0a, landing here.
  try {
    const j = await _sheetsReady;
    sheets = j.sheets || [];
  } catch (err) {
    sheetGrid.textContent = "Could not load sheets: " + err;
    return;
  }
  buildTabs();
  renderTabs();

  // 2. Initialize HyperFormula with ALL sheet names. We need the engine
  //    to know about every sheet up front so cross-sheet formulas
  //    (=Epoxy!B1 on Polish) resolve correctly.
  HF.init(sheets);

  // 2b. Register the workbook's named expressions (e.g. AT_Clear_Satin_w_Grit)
  //    so formulas referencing them resolve instead of throwing #NAME?
  try {
    const nameData = await _namedReady;
    // HyperFormula rejects names shaped like a cell reference — letters then
    // only digits, e.g. "Glaze4" (used by the MACRO Flake / quartz systems).
    // Alias those to a valid form ("Glaze4" -> "Glaze_4") and remember the map
    // so loadSheet() rewrites the same token in every formula. Without this the
    // whole product block returns #NAME? in the live preview.
    const aliasFor = (name) => {
      let a = name.replace(/(\d+)$/, "_$1");      // Glaze4 -> Glaze_4
      if (a === name) a = name + "_n";            // no trailing digits → suffix
      return a;
    };
    let registered = 0;
    for (const n of nameData.names || []) {
      const scopeId = (n.scope && HF.sheetIdByName[n.scope] !== undefined)
        ? HF.sheetIdByName[n.scope] : undefined;
      let regName = n.name;
      try {
        // If HF won't accept the raw name, register it under a valid alias and
        // record the rename so formula tokens get rewritten to match.
        if (!HF.instance.isItPossibleToAddNamedExpression(regName, n.expression, scopeId)) {
          regName = aliasFor(n.name);
          HF.nameAliases[n.name] = regName;
        }
        if (scopeId !== undefined) HF.instance.addNamedExpression(regName, n.expression, scopeId);
        else HF.instance.addNamedExpression(regName, n.expression);
        registered++;
      } catch (e) {
        // Couldn't register even the alias — drop the rename so we don't rewrite
        // formula tokens to a name that doesn't exist (would still be #NAME?,
        // but at least matches the unregistered original).
        delete HF.nameAliases[n.name];
      }
    }
    console.log(`Registered ${registered}/${(nameData.names || []).length} named expressions`,
                Object.keys(HF.nameAliases).length ? `(aliased: ${JSON.stringify(HF.nameAliases)})` : "");
  } catch (err) {
    console.warn("Failed to load named expressions:", err);
  }

  // 3. Fetch + load the sheets into HF up front. This is a one-time
  //    cost (~1-2 seconds) but lets formulas recompute live with no
  //    further server round-trips. Apply any saved cell_values overrides.
  //
  //    NOT ALL SIXTEEN — see DEFERRABLE_TABS for which four sit this out and the proof that
  //    they can. They arrive through showSheet the first time somebody opens one.
  sheetGrid.textContent = "Loading workbook into formula engine…";
  deferredTabs = deferrableNow();
  await Promise.all(sheets.filter((name) => !deferredTabs.has(name)).map(async (name) => {
    try {
      const r = await fetch("/api/sheet/" + encodeURIComponent(name), { headers: TW.authHeaders() });
      const data = await r.json();
      sheetCache[name] = data;
      HF.loadSheet(name, data.cells);
    } catch (err) {
      console.warn(`Failed to load ${name}:`, err);
    }
  }));
  // 3b. Rehydrate copied tabs BEFORE replaying cell edits, so each
  //     "<copyId>!<addr>" setCellValue below lands on an existing sheet.
  //     Load the source's template content first; the cellValues replay then
  //     re-applies the copy's own edits (persisted at copy time). Process so a
  //     copy-of-a-copy comes after its source (loop until no progress).
  let pending = state.tab_copies.filter(c => c && c.id);
  for (let guard = 0; pending.length && guard < pending.length + 2; guard++) {
    const next = [];
    for (const c of pending) {
      const src = sheetCache[c.source];                 // exact source only — no Epoxy fallback
      if (!src || !src.cells) { next.push(c); continue; } // source not materialized yet — retry
      if (HF.createSheet(c.id)) { HF.loadSheet(c.id, src.cells); sheetCache[c.id] = { ...src, sheet: c.id }; }
    }
    if (next.length === pending.length) break;           // no progress (orphan source) — stop
    pending = next;
  }
  // A draft saved with the Hard Bid? switch on loses it here, before anything replays it
  // (HF.setCellValue would refuse it anyway; this stops the draft carrying it). Persisted below.
  const _hardBidDropped = dropHardBidFlags();
  // Apply saved overrides
  for (const [key, val] of Object.entries(cellValues)) {
    const [sheet, addr] = key.split("!");
    if (sheet && addr) HF.setCellValue(sheet, addr, val);
  }

  // 3c. EVERY SHEET KEEPS ITS OWN Taxable? AND Remodel Tax? (Hanz, 2026-09-30). Runs
  //     here — after the copies exist in HF and after the saved cellValues have been
  //     replayed — so it sees the whole bid, and BEFORE showSheet so the first paint is
  //     already right.
  //
  //     A draft that has never been split (a new project, or one saved before this) is
  //     brought to exactly what opening it showed until now, ONCE: the old job-wide
  //     fan-out, then every flag-block sheet — template or copy, eager or deferred — is
  //     given the answer it evaluates to as its own literal. For a new project that is
  //     the intake's answer on every sheet; for an existing one no price and no wording
  //     moves. From then on each sheet is independent, and the marker says so, so the
  //     fan-out never runs on it again. A split draft that is already whole writes
  //     nothing, so opening it saves nothing.
  let _flagsHealed = 0;
  if (!state.tax_flags_per_sheet) {
    _flagsHealed += applyJobFlags();
    _flagsHealed += ownSealJointsRemodelRate();
  }
  _flagsHealed += ownJobFlags();
  if (!state.tax_flags_per_sheet) { state.tax_flags_per_sheet = true; _flagsHealed++; }

  // 3d. The filed markup rates, into Kyle's own rate cells. Same position and same
  //     reasons as 3c: after the copies exist in HF and after the saved cellValues
  //     have been replayed, so it sees the whole bid, and before showSheet so the
  //     first paint is already right.
  //
  //     ON PRODUCTION THIS IS A NO-OP TODAY — markup_rules is verified empty (0
  //     rows, 0 deleted), no rule matches, nothing is written and `changed` is 0.
  //     Once a rate IS filed, though, note what this means: opening an existing
  //     estimate adopts it, and the persist at the end of init() then stores the new
  //     figure. That is the intent of a tab-wide rate, but it is also the reason
  //     Hanz has to know a filed rate reprices open drafts on their next open.
  try { await _markupRulesReady; } catch {}
  const _ratesApplied = applyMarkupRates();

  // 4. Open the tab the estimator was last on — or, failing that, the right starting one
  //    (gyp → the gyp base, polish → Polish, else Epoxy). Asked here, after 3b has rehydrated
  //    the copied tabs, so a remembered copy is in `tabs` to be found.
  const initialSheet = openingSheet();
  badge.textContent = labelFor(initialSheet).toUpperCase();
  showSheet(initialSheet);

  // 4b. The polish beta used to be advertised here, in a banner above the grid. It is reached
  //     from the sidebar and from a link in the toolbar now: this screen IS the spreadsheet, and
  //     ~60px of announcement at the top of it cost the estimator rows they were reading. The
  //     toolbar link is wired by offerPolishBeta(), which runs before this and does not wait on
  //     the workbook load.
  //
  // 5. Re-render the bid bar + total bar now that EVERY sheet (incl. copied
  //    tabs) exists in HF with the saved overrides applied. Without this the
  //    chips keep their pre-HF render (blank prices) until the 1.2s delayed
  //    pricing IIFE fires — and that one can RACE this async load, leaving a
  //    copy's chip permanently blank after a back-navigation while its grid
  //    shows the real total (the "chip vs sheet not uniform" report).
  renderBidOptions();
  if (HF && HF.ready) updateTotalBarFromHF();
  // A self-heal that only reached memory would be undone by the next reload, and
  // /api/generate fills the workbook from the SAVED draft rather than from this
  // page — so a corrected answer that never got saved would still download a bid
  // charging tax the estimator switched off. Saved only when 3c actually moved
  // something, so merely opening a correct draft does not write one.
  if (_flagsHealed || _ratesApplied || _hardBidDropped) persistTabState();
}

function renderTabs() {
  tabBar.innerHTML = "";
  // Each tab: click = open, double-click = rename, drag = reorder (Excel-style),
  // × = delete (copies only). Display label is decoupled from the stable id.
  for (const t of tabs) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.dataset.sheet = t.id;
    btn.className = (t.kind === "copy" ? "room-tab" : "") + (t.id === activeSheet ? " active" : "");
    btn.title = "Click to open · double-click to rename · drag to reorder";
    // Declared early so the rename pencil's handler (below) can cancel a pending
    // single-click before opening the inline editor.
    let clickTimer = null;
    const cancelClick = () => { if (clickTimer) { clearTimeout(clickTimer); clickTimer = null; } };

    const label = document.createElement("span");
    label.textContent = t.label;
    btn.appendChild(label);

    // Visible pencil rename affordance on EVERY tab. Double-click still renames, but
    // Kyle couldn't discover that ("Not sure how to rename the tabs"), so expose
    // a button beside the name. stopPropagation so it neither opens nor drags the
    // tab; cancelClick so the pending single-click doesn't steal focus.
    const ren = document.createElement("span");
    ren.className = "tab-rename-btn";
    ren.innerHTML = icon("pencil", 12);
    ren.title = "Rename tab";
    ren.addEventListener("pointerdown", (e) => e.stopPropagation());
    ren.addEventListener("click", (e) => { e.stopPropagation(); cancelClick(); startRename(btn, t.id); });
    btn.appendChild(ren);

    if (t.kind === "copy") {
      const del = document.createElement("span");
      del.className = "room-del";
      del.textContent = "×";
      del.title = "Delete tab";
      del.addEventListener("click", (e) => { e.stopPropagation(); deleteTab(t.id); });
      btn.appendChild(del);
    }
    // Single click opens the tab; double click renames it. Disambiguate with a
    // short timer so the double-click's preceding single-clicks don't fire
    // showSheet (whose async grid reload would steal focus from the rename box).
    // suppressNextClick guards against a drag-release firing a tab switch.
    btn.addEventListener("click", () => {
      if (suppressNextClick) { suppressNextClick = false; return; }
      if (clickTimer) return;
      clickTimer = setTimeout(() => { clickTimer = null; showSheet(t.id); }, 220);
    });
    btn.addEventListener("dblclick", (e) => {
      e.preventDefault();
      if (clickTimer) { clearTimeout(clickTimer); clickTimer = null; }
      startRename(btn, t.id);
    });
    // Drag-to-reorder (smooth, pointer-based, horizontal only).
    btn.addEventListener("pointerdown", (e) => beginTabDrag(e, btn));
    tabBar.appendChild(btn);
  }
  renderBidOptions();   // keep the base-bid picker + option chips in sync with the tabs
}

// The "Copy sheet" button lives in the header (beside Texture) so it's always
// visible — the tab bar overflows horizontally and would hide a button at its end.
(function wireCopySheetButton() {
  const btn = document.getElementById("copy-sheet-btn");
  if (btn) btn.addEventListener("click", () => { if (activeSheet) copyTab(activeSheet); });
})();

// ─── "Lock cell" toolbar button (Excel ribbon model) ────────────────────
// Toggles the PERMANENT lock of the active cell — extends the preset
// rate/markup/tax locks to ANY cell. The per-cell 🔒 (temporary unlock-for-
// one-edit) is unchanged. Label + enabled-state track the active cell via
// syncFormulaBar(); the toggle writes state.lock_overrides then re-renders.
const lockCellBtn = document.getElementById("lock-cell-btn");
// The addr the active cell reports as its OWN (data-display-addr) — the same
// key lockedCellsFor()/the backend merge use. null when no cell is selected.
function _activeCellAddr() {
  const inp = _activeCellInput;
  return (inp && inp.isConnected && inp.dataset && inp.dataset.displayAddr) ? inp.dataset.displayAddr : null;
}
function refreshLockButton() {
  if (!lockCellBtn) return;
  const addr = _activeCellAddr();
  if (!addr || !activeSheet) {
    lockCellBtn.disabled = true;
    lockCellBtn.innerHTML = icon("lock", 14) + " Lock cell";
    lockCellBtn.title = "Select a cell, then lock or unlock it (locked cells can't be edited in Excel)";
    return;
  }
  lockCellBtn.disabled = false;
  // Label reflects the PERMANENT (merged) lock state, NOT inp.readOnly — a
  // per-cell temporary unlock leaves readOnly=false while still permanently locked.
  const locked = lockedCellsFor(activeSheet).has(addr);
  lockCellBtn.innerHTML = locked ? icon("unlock", 14) + ` Unlock ${addr}`
                                 : icon("lock", 14) + ` Lock ${addr}`;
  lockCellBtn.title = locked
    ? `Unlock ${addr} so it can be edited in Excel`
    : `Lock ${addr} so it can't be fat-fingered in Excel`;
}
if (lockCellBtn) {
  lockCellBtn.addEventListener("click", async () => {
    const addr = _activeCellAddr();
    if (!addr || !activeSheet) return;
    const wasLocked = lockedCellsFor(activeSheet).has(addr);
    const ov = state.lock_overrides[activeSheet] || { lock: [], unlock: [] };
    ov.lock = (ov.lock || []).filter(a => a !== addr);
    ov.unlock = (ov.unlock || []).filter(a => a !== addr);
    if (wasLocked) ov.unlock.push(addr);   // toggle -> unlocked (unlock wins over any preset)
    else ov.lock.push(addr);               // toggle -> locked
    if (ov.lock.length || ov.unlock.length) state.lock_overrides[activeSheet] = ov;
    else delete state.lock_overrides[activeSheet];
    const sheet = activeSheet;
    persistTabState();
    await showSheet(sheet);                 // re-render so the 🔒 icon / readonly follow
    // showSheet nulls _activeCellInput — re-focus the same cell so the button
    // keeps its target (and the label flips) instead of dead-ending.
    const again = sheetGrid.querySelector(`[data-display-addr="${addr}"]`);
    if (again) again.focus();
    refreshLockButton();
  });
}
wireBidBar();   // base-bid toggles + per-tab option controls (delegated, once)
// Collapse the bid bar to hand its height back to the worksheet (remembered).
(function wireBidCollapse() {
  const bar = document.getElementById("bid-bar");
  const btn = document.getElementById("bid-collapse");
  if (!bar || !btn) return;
  const apply = (c) => {
    bar.classList.toggle("collapsed", c);
    btn.innerHTML = c ? icon("chev-right", 12) + " Show" : icon("chev-down", 12) + " Hide";
  };
  let c = false; try { c = localStorage.getItem("tw_bidbar_collapsed") === "1"; } catch {}
  apply(c);
  btn.addEventListener("click", () => {
    c = !c;
    try { localStorage.setItem("tw_bidbar_collapsed", c ? "1" : "0"); } catch {}
    apply(c);
  });
})();

// Drag the splitter to trade height between the bid bar and the worksheet.
//
// The bid bar was capped at 30vh and sits ABOVE the grid, so on a laptop it could take a third
// of the window with no way to shrink it short of hiding it altogether. Hanz asked to be able
// to grab the sheet and make it bigger; this is that.
//
// It resizes the BID BAR, not the viewport. The viewport is `flex: 1 1 auto`, so every pixel
// taken off the bar is a pixel the sheet gains — and the sheet keeps filling the window on any
// screen size, which setting an explicit grid height would break.
(function wireBidResizer() {
  const bar = document.getElementById("bid-bar");
  const grip = document.getElementById("bid-resizer");
  const view = document.querySelector(".xl-viewport");
  if (!bar || !grip || !view) return;

  const KEY = "tw_bidbar_h";
  const MIN = 34;               // the header row stays reachable; use Hide to go further
  const GRID_FLOOR = 160;       // never squeeze the sheet down to a couple of rows

  /** The tallest the bar may be right now: whatever leaves the grid its floor. Recomputed per
   *  drag rather than cached, because the window resizes and the sidebar collapses. */
  function maxH() {
    const avail = bar.getBoundingClientRect().height + view.getBoundingClientRect().height;
    return Math.max(MIN, avail - GRID_FLOOR);
  }

  function setH(px, persist) {
    const h = Math.round(Math.max(MIN, Math.min(px, maxH())));
    bar.style.maxHeight = "none";     // the 30vh cap is what we are overriding
    bar.style.height = h + "px";
    if (persist) { try { localStorage.setItem(KEY, String(h)); } catch {} }
  }

  function reset() {
    bar.style.height = "";
    bar.style.maxHeight = "";         // back to the stylesheet's 30vh
    try { localStorage.removeItem(KEY); } catch {}
  }

  // Restore. Clamped on read: a height saved on a big monitor would bury the sheet on a laptop.
  try {
    const saved = parseInt(localStorage.getItem(KEY) || "", 10);
    if (isFinite(saved) && saved > 0) setH(saved, false);
  } catch {}

  let startY = 0, startH = 0, dragging = false;

  function onMove(e) {
    if (!dragging) return;
    const y = (e.touches ? e.touches[0].clientY : e.clientY);
    setH(startH + (y - startY), false);
  }

  function onUp() {
    if (!dragging) return;
    dragging = false;
    grip.classList.remove("dragging");
    document.body.classList.remove("bid-resizing");
    // Persist the settled height, not every intermediate frame.
    setH(bar.getBoundingClientRect().height, true);
    window.removeEventListener("mousemove", onMove);
    window.removeEventListener("mouseup", onUp);
    window.removeEventListener("touchmove", onMove);
    window.removeEventListener("touchend", onUp);
  }

  function onDown(e) {
    dragging = true;
    startY = (e.touches ? e.touches[0].clientY : e.clientY);
    startH = bar.getBoundingClientRect().height;
    grip.classList.add("dragging");
    document.body.classList.add("bid-resizing");
    // Listeners on WINDOW, not the grip: a fast drag outruns a 9px target, and releasing
    // outside it would leave the page stuck in resize mode.
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
    window.addEventListener("touchmove", onMove, { passive: false });
    window.addEventListener("touchend", onUp);
    e.preventDefault();
  }

  grip.addEventListener("mousedown", onDown);
  grip.addEventListener("touchstart", onDown, { passive: false });
  grip.addEventListener("dblclick", reset);

  // Keyboard: a mouse-only resize is unusable without one, and the grip is already focusable.
  grip.addEventListener("keydown", (e) => {
    const step = e.shiftKey ? 40 : 12;
    const h = bar.getBoundingClientRect().height;
    if (e.key === "ArrowUp")        setH(h - step, true);
    else if (e.key === "ArrowDown") setH(h + step, true);
    else if (e.key === "Home")      setH(MIN, true);
    else if (e.key === "End")       setH(maxH(), true);
    else if (e.key === "Escape")    reset();
    else return;
    e.preventDefault();
  });

  // A saved height that was fine on one window can bury the sheet on a smaller one.
  window.addEventListener("resize", () => {
    if (bar.style.height) setH(bar.getBoundingClientRect().height, false);
  });
})();

async function showSheet(name) {
  activeSheet = name;
  // AND THE ADDRESS BAR SAYS SO, so a reload comes back to this tab rather than to the base bid.
  // Here rather than in the tab bar's click handler because every way of opening a tab funnels
  // through this one function — a rename, a delete, a lock toggle and a structural op all re-open
  // a sheet, and every one of them is somewhere a reload has to land. Repeats cost nothing: the
  // write is a no-op when the fragment already says this.
  if (typeof window !== "undefined" && window.TWTabMemo) {
    window.TWTabMemo.write(window, { sheet: name });
  }
  for (const btn of tabBar.querySelectorAll("button")) {
    btn.classList.toggle("active", btn.dataset.sheet === name);
  }
  badge.textContent = labelFor(name).toUpperCase();
  // Clear stale DOM registrations from the previous sheet — those input
  // elements got detached when we tore down the prior grid.
  if (HF && HF.unregisterAll) HF.unregisterAll();
  // Same for the formula bar — its active cell is about to be detached
  // with the old grid, so drop the reference and blank the bar.
  _activeCellInput = null;
  // Any multi-cell selection belonged to the outgoing sheet's DOM — clear it so
  // the range never points at detached cells (also covers structural-op /
  // lock-toggle re-renders, which all route through showSheet).
  if (typeof _clearRangeSel === "function") { _rangeSel = null; _rangeEls = []; }
  syncFormulaBar();
  sheetGrid.className = "sheet-loading";
  sheetGrid.textContent = "Loading " + name + "…";

  if (!sheetCache[name]) {
    try {
      const r = await fetch("/api/sheet/" + encodeURIComponent(name), { headers: TW.authHeaders() });
      if (!r.ok) {
        if (activeSheet === name) sheetGrid.textContent = "Failed to load " + name;
        return;
      }
      sheetCache[name] = await r.json();
      // A tab init() deferred has nothing in the formula engine yet, and renderSheet paints
      // its formula cells out of HF. Load it HERE, before the render, or the grid comes up
      // holding blanks where the template has numbers. No-ops for every other tab.
      loadDeferredIntoEngine(name);
    } catch (err) {
      if (activeSheet === name) sheetGrid.textContent = "Failed to load " + name + ": " + err;
      return;
    }
  }
  // STALENESS GUARD, AND IT DECIDES WHICH SHEET AN EDIT LANDS ON.
  //
  // activeSheet is set at the top of this function, but the fetch above is awaited -- so a
  // second showSheet() can run to completion while the first is still on the wire. Without
  // this line the slow one comes back and renderSheet paints ITS grid over the tab the
  // estimator actually switched to, while the tab bar, the badge and activeSheet all still
  // say the other one.
  //
  // That is not a cosmetic mismatch. Every structural op reads activeSheet: right-click
  // "Delete row 55" on the grid in front of you and applyStructOp deletes row 55 from the
  // OTHER sheet -- rekeying its cell values and lock overrides and persisting the result.
  // Silent corruption of an estimator's priced tab.
  //
  // Latent until 2026-09-17, when deferring four worksheets made this branch reachable by
  // clicking a tab: before that every tab was already cached and the await never ran. The
  // window is the sheet fetch, measured at 425-925 ms on throttled 4G.
  //
  // IT GOES HERE, AFTER THE CACHE FILL AND THE ENGINE LOAD, not before them. Returning
  // earlier would leave sheetCache[name] populated while loadDeferredIntoEngine never ran,
  // and the NEXT showSheet(name) would skip this whole block as already-cached and paint a
  // deferred tab with blanks where the template has numbers. The fetched work is kept; only
  // the paint is dropped.
  if (activeSheet !== name) return;
  renderSheet(sheetCache[name]);
}

// Map Excel border styles → CSS border declarations
const _BORDER_STYLE_MAP = {
  thin:           "1px solid",
  medium:         "2px solid",
  thick:          "3px solid",
  double:         "3px double",
  hair:           "1px dotted",
  dotted:         "1px dotted",
  dashed:         "1px dashed",
  mediumDashed:   "2px dashed",
  dashDot:        "1px dashed",
  mediumDashDot:  "2px dashed",
  dashDotDot:     "1px dotted",
  mediumDashDotDot: "2px dotted",
  slantDashDot:   "1px dashed",
};

function applyBorders(el, borders) {
  for (const side of ["top", "right", "bottom", "left"]) {
    const b = borders[side];
    if (!b || !b.style) continue;
    const css = _BORDER_STYLE_MAP[b.style] || "1px solid";
    el.style["border-" + side] = `${css} ${b.color || "#000"}`;
  }
}

function formatNumericValue(v, fmt) {
  if (v === null || v === undefined) return "";
  if (typeof v !== "number") return String(v);
  fmt = fmt || "";
  // Currency
  if (/\$/.test(fmt)) {
    const decimals = /0\.0{2}/.test(fmt) ? 2 : 0;
    return "$" + v.toLocaleString(undefined, {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    });
  }
  // Percent
  if (/%/.test(fmt)) {
    const decimals = /0\.0/.test(fmt) ? 1 : 0;
    return (v * 100).toFixed(decimals) + "%";
  }
  // Generic number with commas
  if (/#,##0/.test(fmt)) {
    const decimals = /0\.0/.test(fmt) ? 2 : 0;
    return v.toLocaleString(undefined, {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    });
  }
  // Plain number — trim long decimals
  if (Math.floor(v) === v) return String(v);
  return String(Math.round(v * 10000) / 10000);
}

function colLetter(n) {
  // 1 -> A, 2 -> B, 27 -> AA, ...
  let s = "";
  while (n > 0) { n--; s = String.fromCharCode(65 + (n % 26)) + s; n = Math.floor(n / 26); }
  return s;
}

// ── Track sizing: Excel units → CSS pixels ─────────────────────────────────
// One place, used by BOTH the initial layout and the dblclick auto-fit, so the two can never
// disagree about how wide a character is. Pure functions so tests can execute them with the real
// workbook's measured values instead of grepping constants out of the source.
//
// THE CLIPPING BUG THESE NUMBERS FIX (Hanz, 2026-08-14, screenshot: "make sure we can see the
// text (default size for all rows, the text must be visible)"). Cell text paints in POINTS from
// the xlsx — the dominant cell in Kyle's workbook is 12pt (×467 cells), rendered at
// 12 × 0.92 = 11.04pt ≈ 14.7px, line box ≈ 17px — while the tracks were sized in px from
// constants calibrated for ~11px text. Worse, the cell's own padding and border were taken OUT
// of the Excel-sized track: Excel's row height is a LINE box (no padding, no border), ours is a
// border-box. A height-less row became a 20px track minus 5px of chrome = 15px of content for a
// 17px line box — glyphs sliced through the middle ("MATERIAL - Patch", "Quantity"). Columns cut
// "MATERIAL - Epoxy Liquids" to "MATERIAL - Epoxy Liq" the same way: 7.5px/char was measured for
// a smaller face than the one actually painted.
//
// 10px per character matches the 14.7px face the grid actually renders (Excel's own char unit is
// ~7px at its default 11pt — Kyle's sheet is mostly 12pt, and Excel hides the difference by
// letting text SPILL into empty neighbours, which inputs cannot do).
const PX_PER_CHAR = 10;

/** A column track in px from an xlsx width in Excel character units. 56px floor per
 *  info-sheet.js's grid, which never had the clipping complaint. */
function colTrackPx(w) {
  return Math.max(56, Math.round((w || 9) * PX_PER_CHAR));
}

/** A row track in px from an xlsx height in points.
 *  ×4/3 is pt→px at 96dpi; +5 adds the border-box chrome (2×2px padding + 1px border) ON TOP of
 *  Excel's line-box height instead of stealing it from the text; the 24px floor clears the
 *  dominant 12pt line box (~17px) plus chrome with a margin, so a row with no stored height —
 *  432 of the Epoxy tab's 648 rows — still shows its text whole. */
function rowTrackPx(h, defaultH) {
  return Math.max(24, Math.round((h || defaultH || 15.6) * (4 / 3)) + 5);
}

function renderSheet(data) {
  // Clip to a viewable size. Most sheets only really use rows 1-100 / cols A-H
  // for the actual estimate; the rest is reference tables we still want
  // available but at least show the workable area.
  const maxRow = Math.min(data.max_row, 100);
  const maxCol = Math.min(data.max_col, 30);

  // Build a sparse map address → cell
  const byAddr = new Map();
  for (const c of data.cells) byAddr.set(c.addr, c);

  // Build merged-cell lookups:
  //   anchorMap: addr → {rowSpan, colSpan} for cells that ARE the anchor
  //   insideMerged: Set of addresses that are inside a merge (but NOT the anchor) — skip rendering
  const anchorMap = new Map();
  const insideMerged = new Set();
  for (const m of (data.merged || [])) {
    if (!m.anchor) continue;
    anchorMap.set(m.anchor, { rowSpan: m.rowSpan, colSpan: m.colSpan });
    // Mark every cell inside the range (except the anchor) as hidden
    for (let rr = m.minRow; rr <= m.maxRow; rr++) {
      for (let cc = m.minCol; cc <= m.maxCol; cc++) {
        const addr = colLetter(cc) + rr;
        if (addr !== m.anchor) insideMerged.add(addr);
      }
    }
  }

  const colPx = [];
  for (let c = 1; c <= maxCol; c++) {
    colPx.push(colTrackPx(data.col_widths[colLetter(c)]));
  }
  const rowPx = [];
  for (let r = 1; r <= maxRow; r++) {
    // default_row_height is the workbook's own sheet_format value (15.6 in Kyle's file); older
    // cached payloads without the key fall back inside rowTrackPx.
    rowPx.push(rowTrackPx(data.row_heights[r], data.default_row_height));
  }

  // Build grid container
  const grid = document.createElement("div");
  grid.className = "xl-grid";
  grid.style.gridTemplateColumns = `40px ${colPx.map(p => p + "px").join(" ")}`;
  grid.style.gridTemplateRows    = `22px ${rowPx.map(p => p + "px").join(" ")}`;

  // Top-left corner
  grid.appendChild(makeCell("corner", "", { row: 1, col: 1 }));
  // Column letter headers — with draggable right-edge resize handle
  for (let c = 1; c <= maxCol; c++) {
    const header = makeCell("col-header", colLetter(c), { row: 1, col: c + 1 });
    header.dataset.colIndex = String(c);      // right-click insert/delete target
    const handle = document.createElement("div");
    handle.className = "resize-h";
    handle.dataset.colIndex = String(c);
    header.appendChild(handle);
    grid.appendChild(header);
  }
  // Row number headers — with draggable bottom-edge resize handle
  for (let r = 1; r <= maxRow; r++) {
    const header = makeCell("row-header", String(r), { row: r + 1, col: 1 });
    header.dataset.rowIndex = String(r);      // right-click insert/delete target
    const handle = document.createElement("div");
    handle.className = "resize-v";
    handle.dataset.rowIndex = String(r);
    header.appendChild(handle);
    grid.appendChild(header);
  }

  // Data cells — every cell in the visible grid gets an editable input,
  // matching Excel's behaviour where you can click any cell and type.
  // For merged ranges: render only the anchor with row/col spans applied,
  // skip the interior cells entirely.
  for (let r = 1; r <= maxRow; r++) {
    for (let c = 1; c <= maxCol; c++) {
      const addr = colLetter(c) + r;
      if (insideMerged.has(addr)) continue;   // hidden inside a merge
      const cell = byAddr.get(addr) || {
        addr, row: r, col: c,
        value: null, isFormula: false,
        fill: null, fontColor: null,
        bold: false, italic: false, fmt: "", align: "",
      };
      const cellEl = makeDataCell(cell, data.sheet, r, c, data.dropdowns);
      const span = anchorMap.get(addr);
      if (span) {
        // Stretch the anchor across its merged range
        cellEl.style.gridRow = `${r + 1} / span ${span.rowSpan}`;
        cellEl.style.gridColumn = `${c + 1} / span ${span.colSpan}`;
        cellEl.classList.add("merged-anchor");
      }
      grid.appendChild(cellEl);
    }
  }

  sheetGrid.className = "";
  sheetGrid.innerHTML = "";
  sheetGrid.appendChild(grid);

  // Wire up draggable column/row resizers
  attachResizers(grid, colPx, rowPx);
  // Wire up Excel-style keyboard nav between cells
  attachKeyboardNav(grid, maxRow, maxCol, data.sheet);
  // Bounds for range selection (clamp drag / Shift-arrow / paste to the grid).
  _rangeBounds.maxRow = maxRow; _rangeBounds.maxCol = maxCol;
  // Update the project/sheet labels in the bar (the rest is filled below)
  document.getElementById("tb-project").textContent = state.project_name || "—";
  document.getElementById("tb-sheet").textContent   = data.sheet;
  // Sync every formula cell's DOM with HF's live computed value so
  // we don't display stale xlsx-cached values when HF disagrees.
  refreshDomFromHF(data, grid);
  // Then pull bid totals from Epoxy/Polish via HF — these don't change
  // when the user switches tabs, only when they edit a driver cell.
  if (HF && HF.ready) updateTotalBarFromHF();
}

function refreshDomFromHF(data, grid) {
  if (!HF || !HF.ready) return;
  const sheet = data.sheet;
  for (const cell of data.cells) {
    // Template formula cells AND cells where the user TYPED a formula ("=…"
    // in cellValues) both display their computed value at rest.
    const uVal = cellValues[canonicalKey(sheet, cell.addr)];
    const userFormula = typeof uVal === "string" && uVal.trim().startsWith("=");
    if (!cell.isFormula && !userFormula) continue;
    // Look up the cell's DOM input via HF's registration map — avoids
    // having to CSS-escape sheet names that contain special chars like
    // 'Gyp (USG 1-8")'.
    const tgt = canonicalTarget(sheet, cell.addr);
    const inp = HF.domBySheetAddr[`${tgt.sheet}!${cell.addr}`];
    if (!inp) continue;
    if (document.activeElement === inp) continue; // don't clobber a focused cell

    // Project-info cells (rows 1-10) on a non-canonical tab are =<canonical>!Bn
    // mirrors: Polish/Seal/… mirror Epoxy; gyp VARIANTS mirror the gyp base. An
    // empty source makes that formula compute to 0 → "0" (text cells) or a date
    // artifact. Mirror the CANONICAL value so the block is identical on every
    // tab of that layout (blank when the source is blank).
    const canon = canonicalSheetFor(sheet);
    if (isSharedInfoCell(sheet, cell.addr) && sheet !== canon) {
      const cKey = `${canon}!${cell.addr}`;
      if (cellValues[cKey] != null) {
        inp.value = cellValues[cKey];
      } else {
        const srcSheet = sheetCache[canon];
        const src = srcSheet && srcSheet.cells ? srcSheet.cells.find(c => c.addr === cell.addr) : null;
        inp.value = (src && src.value !== null && src.value !== undefined)
          ? formatNumericValue(src.value, src.fmt) : "";
      }
      continue;
    }

    const hfVal = HF.getValue(sheet, cell.addr);
    let display;
    if (hfVal && typeof hfVal === "object" && "value" in hfVal) {
      // HF error wrapper. Match what Excel shows for the same condition,
      // BUT fall back to the cached value if HF errors AND we have a cache
      // (covers cells using named expressions HF doesn't know — DOM still
      // shows Excel's last-good value rather than #NAME?).
      const cached = cell.value;
      if (cached !== null && cached !== undefined) {
        display = formatNumericValue(cached, cell.fmt);
      } else {
        display = String(hfVal.value);
      }
    } else if (typeof hfVal === "number") {
      display = formatNumericValue(hfVal, cell.fmt);
    } else if (hfVal === null || hfVal === undefined) {
      // HF returned nothing — keep the cached value if we have one
      if (cell.value !== null && cell.value !== undefined) {
        display = formatNumericValue(cell.value, cell.fmt);
      } else {
        display = "";
      }
    } else {
      display = String(hfVal);
    }
    // Empty subsections (e.g. a "$ / SF" row with no SF, System 2 when only
    // System 1 is used) divide by zero and read as #DIV/0! in this live preview.
    // Show blank instead — the cell fills once the section has quantities, and
    // the proposal's price comes from the sheet's Total Lump Sum (D88/D82).
    if (typeof display === "string" && /^\s*#DIV\/0!?/.test(display)) display = "";
    inp.value = display;
  }
}

// Cell addresses where each sheet keeps its key totals. Verified against
// the actual Excel labels in templates/estimate_sheet_5.7.xlsx:
//   Epoxy   A16='Total Base Bid:' → B16=D88 (lump), D16=$/SF
//           A43='Material Total' → D43
//           A53='Install Labor'  → D53  (NOT D55 — D55 is just Labor Burden)
//           A57='TOOLING & CONSUMABLES' section → D62 (Tooling Total)
//   Polish  A15='Total Base Bid:' → B15=D82 (lump), D15=$/SF
//           A33='Material Total' → D33
//           A45='Labor Total'    → D45  (NOT D47 — D47 is Labor Burden)
//           A49='TOOLING & CONSUMABLES' section → D55 (Tooling Total)
//
// Per user direction: lump sum is based on Epoxy + Polish only. Other
// sheets (Seal, Gyp, Leveling, etc.) are reference tabs — the Total
// Bar shows the same bid totals regardless of which tab is active.
// `costs` / `man_hours` are the sheet's own summary cells, labelled on the
// template as Total "Estimated Costs" w/taxes + fees and Man Hour Budget
// (Raken) — the two figures the Project Info Sheet asks for. Reading Kyle's
// cells rather than re-adding the components keeps the hand-off matching the
// estimate even if he changes what rolls into either one.
const TOTAL_CELLS = {
  Epoxy:  { total: "D88", psf: "D16", material: "D43", labor: "D53", tooling: "D62", sales_tax: "D80", remodel: "D81", phase: "C91", costs: "F72", man_hours: "F73" },
  Polish: { total: "D82", psf: "D15", material: "D33", labor: "D45", tooling: "D55", sales_tax: "D74", remodel: "D75", phase: "C85", costs: "F66", man_hours: "F67" },
  // Gyp totals live in column E; mobilization-based → NO phase cell (phase_price
  // snapshots 0). All 5 gyp variants share this layout, so it's keyed by role,
  // not sheet name (see totalCellsFor / updateTotalBar's gyp-aware guards).
  Gyp:    { total: "E87", psf: "E18", material: "E41", labor: "E52", tooling: "E61", sales_tax: "E79", remodel: "E80", costs: "G71", man_hours: "G72" },
  // Seal + Seal (+Jnts) ARE the Polish layout — every address below holds an identical formula on
  // all three sheets (pinned cell-by-cell by test_seal_option.py against the real workbook). NO
  // phase key, deliberately, exactly as gyp has none: Polish's C85 carries 4500 and Seal's is
  // empty, so a phase read here would quietly bill a phase the sheet never priced.
  Seal:   { total: "D82", psf: "D15", material: "D33", labor: "D45", tooling: "D55", sales_tax: "D74", remodel: "D75", costs: "F66", man_hours: "F67" },
};

function updateTotalBar(data, byAddr) {
  // Variant tabs aren't named after their layout — "Gyp (USG N12ULTRA)" and "Seal (+Jnts)" both
  // miss the sheet-name lookup — so fall through to totalCellsFor (role-aware) for ANY priced
  // role rather than naming each layout here. Without this the bar reads dashes on those tabs.
  const map = (TOTAL_CELLS[data.sheet] || isPricedRole(roleFor(data.sheet))) ? totalCellsFor(data.sheet) : {};
  const cellVal = (addr) => {
    if (!addr) return null;
    const c = byAddr.get(addr);
    return c && c.value != null ? c.value : null;
  };
  document.getElementById("tb-sheet").textContent    = data.sheet;
  document.getElementById("tb-project").textContent  = state.project_name || "—";
  document.getElementById("tb-psf").textContent      = fmtMoney(cellVal(map.psf));
  document.getElementById("tb-material").textContent = fmtMoney(cellVal(map.material));
  document.getElementById("tb-labor").textContent    = fmtMoney(cellVal(map.labor));
  document.getElementById("tb-tooling").textContent  = fmtMoney(cellVal(map.tooling));
  document.getElementById("tb-total").textContent    = fmtMoney(cellVal(map.total));
}

function fmtMoney(v) {
  if (v == null || isNaN(v)) return "—";
  return "$" + Number(v).toLocaleString(undefined, {
    minimumFractionDigits: 2, maximumFractionDigits: 2,
  });
}

function attachKeyboardNav(grid, maxRow, maxCol, sheetName) {
  grid.addEventListener("keydown", (e) => {
    const inp = e.target;
    if (!(inp.tagName === "INPUT" || inp.tagName === "SELECT")) return;
    const addr = (inp.dataset.cellAddr || "").split("!")[1];
    if (!addr) return;
    const m = addr.match(/^([A-Z]+)(\d+)$/);
    if (!m) return;
    let col = m[1].split("").reduce((a, ch) => a * 26 + (ch.charCodeAt(0) - 64), 0);
    let row = parseInt(m[2], 10);

    let dRow = 0, dCol = 0;
    if (e.key === "ArrowDown")  dRow = 1;
    else if (e.key === "ArrowUp")    dRow = -1;
    else if (e.key === "ArrowRight" && (inp.selectionStart === inp.value.length || inp.tagName === "SELECT")) dCol = 1;
    else if (e.key === "ArrowLeft"  && (inp.selectionStart === 0 || inp.tagName === "SELECT")) dCol = -1;
    else if (e.key === "Tab")    { dCol = e.shiftKey ? -1 : 1; e.preventDefault(); }
    else if (e.key === "Enter")  { dRow = 1; e.preventDefault(); }
    else return;

    if (dRow === 0 && dCol === 0) return;

    const newRow = Math.max(1, Math.min(maxRow, row + dRow));
    const newCol = Math.max(1, Math.min(maxCol, col + dCol));
    if (newRow === row && newCol === col) return;
    e.preventDefault();
    const newAddr = `${sheetName}!${colLetter(newCol)}${newRow}`;
    const target = grid.querySelector(`[data-cell-addr="${newAddr}"]`);
    if (target) {
      target.focus();
      if (target.tagName === "INPUT" && target.type === "text") target.select();
    }
  });
}

function attachResizers(grid, colPx, rowPx) {
  // Resizing a 3000-cell CSS Grid on every mousemove pixel is what makes
  // the drag feel laggy — every change to gridTemplateColumns/Rows
  // reflows every cell. Excel's trick: show a thin "ghost line" at the
  // cursor during drag (cheap — one absolutely-positioned div), and
  // only commit the new size ONCE on mouseup (one reflow at the end).
  let dragging = null;  // { kind, index, startX, startY, startSize, ghost, viewport }

  function onMouseDown(e) {
    const target = e.target;
    const isCol = target.classList.contains("resize-h");
    const isRow = target.classList.contains("resize-v");
    if (!isCol && !isRow) return;

    const viewport = grid.closest(".xl-viewport");
    const vpRect = viewport.getBoundingClientRect();
    const ghost = document.createElement("div");
    ghost.style.cssText = `
      position: absolute;
      background: var(--treadwell-red);
      opacity: 0.55;
      z-index: 100;
      pointer-events: none;
    `;
    if (isCol) {
      ghost.style.top = "0";
      ghost.style.bottom = "0";
      ghost.style.width = "2px";
      ghost.style.left = (e.clientX - vpRect.left + viewport.scrollLeft) + "px";
    } else {
      ghost.style.left = "0";
      ghost.style.right = "0";
      ghost.style.height = "2px";
      ghost.style.top = (e.clientY - vpRect.top + viewport.scrollTop) + "px";
    }
    viewport.appendChild(ghost);

    const idx = parseInt(isCol ? target.dataset.colIndex : target.dataset.rowIndex, 10);
    dragging = {
      kind: isCol ? "col" : "row",
      index: idx,
      startX: e.clientX, startY: e.clientY,
      startSize: isCol ? colPx[idx - 1] : rowPx[idx - 1],
      ghost, viewport, vpRect,
    };
    target.classList.add("dragging");
    document.body.style.cursor = isCol ? "col-resize" : "row-resize";
    document.body.style.userSelect = "none";
    e.preventDefault();
  }

  // Pure visual update: just move the ghost line. No grid reflow.
  function onMouseMove(e) {
    if (!dragging) return;
    const { kind, ghost, viewport, vpRect } = dragging;
    if (kind === "col") {
      ghost.style.left = (e.clientX - vpRect.left + viewport.scrollLeft) + "px";
    } else {
      ghost.style.top  = (e.clientY - vpRect.top  + viewport.scrollTop)  + "px";
    }
  }

  function onMouseUp(e) {
    if (!dragging) return;
    const { kind, index, startX, startY, startSize, ghost } = dragging;
    // ONE commit at the end — single reflow.
    if (kind === "col") {
      const delta = e.clientX - startX;
      colPx[index - 1] = Math.max(24, startSize + delta);
      grid.style.gridTemplateColumns = `40px ${colPx.map(p => p + "px").join(" ")}`;
    } else {
      const delta = e.clientY - startY;
      // Same 24px floor as rowTrackPx: the old 14px floor let a drag shrink a row below anything
      // the renderer would ever produce, hand-recreating the clipped-glyph bug this fixes.
      rowPx[index - 1] = Math.max(24, startSize + delta);
      grid.style.gridTemplateRows = `22px ${rowPx.map(p => p + "px").join(" ")}`;
    }
    ghost.remove();
    document.querySelectorAll(".resize-h.dragging, .resize-v.dragging")
      .forEach(el => el.classList.remove("dragging"));
    document.body.style.cursor = "";
    document.body.style.userSelect = "";
    dragging = null;
  }

  grid.addEventListener("mousedown", onMouseDown);
  document.addEventListener("mousemove", onMouseMove);
  document.addEventListener("mouseup", onMouseUp);

  // Double-click handle to auto-size — simple approximation: longest cell text
  grid.addEventListener("dblclick", (e) => {
    if (!e.target.classList.contains("resize-h")) return;
    const idx = parseInt(e.target.dataset.colIndex, 10);
    let maxLen = 6;
    for (const inp of grid.querySelectorAll(
      `.gridcell:not(.col-header):not(.row-header):not(.corner) input, ` +
      `.gridcell:not(.col-header):not(.row-header):not(.corner) select`
    )) {
      const cell = inp.parentElement;
      // grid-column is "<idx+1>" because col 1 = row-headers
      if (parseInt(cell.style.gridColumn, 10) === idx + 1) {
        maxLen = Math.max(maxLen, (inp.value || "").length);
      }
    }
    // PX_PER_CHAR — the SAME constant the initial layout uses, or a dblclick auto-fit would
    // disagree with the first paint about how wide a character is.
    colPx[idx - 1] = Math.max(56, Math.min(480, maxLen * PX_PER_CHAR + 12));
    grid.style.gridTemplateColumns = `40px ${colPx.map(p => p + "px").join(" ")}`;
  });
}

function makeCell(kind, text, pos) {
  const d = document.createElement("div");
  d.className = "gridcell " + kind;
  d.textContent = text;
  d.style.gridRow = pos.row;
  d.style.gridColumn = pos.col;
  return d;
}

// ─── Locked cells ────────────────────────────────────────────────────
// The rate/markup/tax cells are LOCKED by default (read-only) so they can't be
// fat-fingered. A 🔒 on the cell unlocks it for a single edit (re-locks on blur).
// Keyed by the sheet's template LAYOUT; copies inherit their source's set; the
// generated .xlsx protects the same cells (backend/estimate_writer.py). Full set
// incl. the formula % cells (GP / Sales Tax / Remodel) — overwriting those breaks
// the calc, so they're worth locking most.
const LOCKED_CELLS = {
  "Epoxy":        ["B73", "B74", "B75", "B76", "D77", "B80", "B81", "B84"],
  "Polish":       ["B67", "B68", "B69", "B70", "D71", "B74", "B75", "B78"],
  "Seal":         ["B67", "B68", "B69", "B70", "D71", "B74", "B75", "B78"],
  "Seal (+Jnts)": ["B67", "B68", "B69", "B70", "D71", "B74", "B75"],
  "Leveling":     ["B69", "B70", "B71", "B72", "D73", "B76", "B77", "B80"],
  "Epoxy blank":  ["B70", "B71", "B72", "B73", "D74", "B77", "B78", "B81"],
};
const GYP_LOCKED = ["B72", "B74", "B75", "E76", "B79", "B80", "B83"];
// Resolve a sheet id to its layout's EFFECTIVE locked-cell Set:
// (preset rate/markup/tax cells, translated through the sheet's structural
// edits) ∪ user `lock` − user `unlock`. Presets resolve by the copy's SOURCE
// layout; user overrides are keyed by the sheet's OWN id and are already in
// current coordinates (rekeyed live on structural edits), matching the backend
// merge in estimate_writer._resolve_ws_layouts.
function lockedCellsFor(sheetId) {
  let id = sheetId, guard = 0;
  while (guard++ < 20) {
    const c = state.tab_copies.find(x => x.id === id);
    if (!c) break;
    // A copy's source can be blank on an odd/old draft; the backend defaults
    // that to "Epoxy" too (estimate_writer.py) — mirror it instead of falling
    // through to an unlocked grid that doesn't match the generated .xlsx.
    id = c.source || "Epoxy";
  }
  const base = /^Gyp/i.test(id) ? GYP_LOCKED : (LOCKED_CELLS[id] || []);
  // Preset addresses are TEMPLATE coordinates — follow the sheet's own
  // structural edits (a deleted rate cell drops out of the set).
  const preset = structOpsFor(sheetId).length
    ? base.map(a => txAddr(sheetId, a)).filter(Boolean)
    : base;
  const ov = (state.lock_overrides && state.lock_overrides[sheetId]) || null;
  const set = new Set(preset);
  if (ov) {
    (ov.lock || []).forEach(a => set.add(a));
    (ov.unlock || []).forEach(a => set.delete(a));
  }
  return set;
}

// The grid cell the formula bar is currently pointed at (Excel-style).
let _activeCellInput = null;
// True once the bar has written a keystroke through to the active cell this
// edit session. Blur is the only reliable commit point for a click-away (no
// Enter) — see the bar's `blur` listener in the ─── Formula bar ─── section.
let _fbarDirty = false;

function makeDataCell(cell, sheet, r, c, dropdowns) {
  const d = document.createElement("div");
  d.className = "gridcell";
  d.style.gridRow = r + 1;
  d.style.gridColumn = c + 1;

  // Visual styling from the original sheet
  if (cell.fill) d.style.background = cell.fill;
  if (cell.fontColor) d.style.color = cell.fontColor;
  if (cell.bold) d.classList.add("bold");
  if (cell.italic) d.classList.add("italic");
  if (cell.underline) d.style.textDecoration = "underline";
  if (cell.fontSize) d.style.fontSize = (cell.fontSize * 0.92) + "pt";
  if (cell.wrap) d.style.whiteSpace = "normal";
  // Horizontal alignment
  if (cell.align === "right") d.style.justifyContent = "flex-end";
  else if (cell.align === "center") d.style.justifyContent = "center";
  else if (cell.align === "left") d.style.justifyContent = "flex-start";
  if (cell.align === "right" || /[\\$#,0]/.test(cell.fmt || "")) d.classList.add("numeric");
  // Vertical alignment
  if (cell.valign === "top") d.style.alignItems = "flex-start";
  else if (cell.valign === "bottom") d.style.alignItems = "flex-end";
  else if (cell.valign === "center") d.style.alignItems = "center";
  // Borders from the source xlsx (overrides the default grid lines)
  if (cell.borders) applyBorders(d, cell.borders);

  // Canonical-key remap: Project Info cells (A1:D10) canonicalize to the
  // layout's source tab — Epoxy for epoxy/polish/seal/…, the gyp BASE for gyp
  // variants. Editing them on any tab writes to <canon>!{addr} so all tabs of
  // that layout stay in sync (mirroring the source xlsx's cross-sheet formulas).
  const addrKey = canonicalKey(sheet, cell.addr);
  const canon = canonicalSheetFor(sheet);
  const isYellow = cell.fill && /^#FFF[F4][0A][03A]/i.test(cell.fill);
  if (isYellow) d.classList.add("editable");
  // Visual cue when a cell is canonicalised but we're not on the source tab
  if (isSharedInfoCell(sheet, cell.addr) && sheet !== canon) {
    d.classList.add("canonical-mirror");
    d.title = `Project Info — canonical source: ${canon}!${cell.addr}`;
  }

  // Every cell is editable. Dropdowns become <select>; everything else
  // becomes <input>. Formula cells show the formula string in the input —
  // editing replaces the formula with the typed value.
  const dropOpts = dropdowns[cell.addr];
  let inp;
  if (dropOpts && dropOpts.length) {
    inp = document.createElement("select");
    const blank = document.createElement("option");
    blank.value = ""; blank.textContent = "";
    inp.appendChild(blank);
    for (const o of dropOpts) {
      const opt = document.createElement("option");
      opt.value = o; opt.textContent = o;
      inp.appendChild(opt);
    }
    inp.value = cellValues[addrKey] != null
        ? cellValues[addrKey]
        : (cell.value != null ? String(cell.value) : "");
  } else {
    inp = document.createElement("input");
    inp.type = "text";
    let displayVal;
    // For canonical-mirror cells: prefer the user's edit, else the canonical
    // source cell's cached value (Epoxy for epoxy/polish, the gyp base for gyp
    // variants), else fall back to the local cell's value. This way a mirror
    // tab's "Project Info" rows show what the source holds, not a stale 0.
    let displaySource = cell;
    if (isSharedInfoCell(sheet, cell.addr) && sheet !== canon && sheetCache[canon]) {
      const srcCells = sheetCache[canon].cells || [];
      const sourceCell = srcCells.find(c => c.addr === cell.addr);
      if (sourceCell) displaySource = sourceCell;
    }
    if (cellValues[addrKey] != null) {
      displayVal = cellValues[addrKey];
    } else if (displaySource.value !== null && displaySource.value !== undefined) {
      displayVal = formatNumericValue(displaySource.value, displaySource.fmt);
    } else {
      displayVal = "";
    }
    inp.value = displayVal;
    // Long text that outgrows its column shows whole on hover. Excel handles this by SPILLING
    // into empty neighbours; an <input> can't, so the extreme strings — "System 2 Options /
    // Walls (scroll down)" is 38 characters in a 19.8-char column — still clip even with the
    // widened tracks, and there'd otherwise be no way to read the tail short of clicking in.
    if (String(displayVal).length > 18) inp.title = displayVal;
    // Formula cells are editable but visually marked — matches Excel,
    // where you CAN overwrite a formula by typing over it (you just
    // lose the formula). Untouched formula cells still pass through
    // verbatim in the downloaded xlsx because we only write
    // cell_values keys the user actually edited.
    if (cell.isFormula) {
      d.classList.add("formula-cell");
      inp.title = "Formula cell — typing here will replace the formula";
    }
  }
  // Hard Bid? is shown, and cannot be changed: the tool no longer applies the automatic
  // discount (see HARD_BID_FLAG_LAYOUTS). The cell reads what the engine reads -- Kyle's "No",
  // or a mirror of it -- whatever an old draft saved there.
  if (isHardBidFlagCell(sheet, cell.addr)) {
    // readOnly, not disabled: a disabled input cannot take focus, so Enter and the arrow keys
    // stopped dead beside it, and multi-cell paste / clear (which skip only readOnly cells) wrote
    // through it. The lock block below leaves this cell alone, so no 🔓 can make it editable.
    inp.readOnly = true;
    d.classList.add("locked");
    inp.value = "No";
    inp.title = "Hard bid discount removed. Type a discount in the Hard Bid Discount row instead.";
  }
  inp.dataset.cellAddr = addrKey;
  // The formula bar's Name Box shows the cell's OWN address — cellAddr holds
  // the canonical key, which points at Epoxy for mirrored Project-Info cells.
  inp.dataset.displayAddr = cell.addr;
  // Register this input with HF using the CANONICAL key — that way
  // refreshDomFromHF and propagateChangesToDom can both find it whether
  // the cell is on its source sheet or mirrored from another.
  if (typeof HF !== "undefined" && HF.registerDom) {
    const tgt = canonicalTarget(sheet, cell.addr);
    HF.registerDom(tgt.sheet, tgt.addr, inp);
  }
  // Track only real edits (the original formula/value stays in the xlsx
  // unless the user actually types something different).
  const original = inp.value;
  // %-formatted cells (GP / discounts / tax rates) take whole-number entry
  // ("10" = 10%); see the "change" normalizer below. Declared here so the
  // "input" handler can skip the live HF push for them (no mid-type flash).
  const isPctCell = /%/.test(cell.fmt || "");
  inp.addEventListener("input", (e) => {
    const newVal = e.target.value;
    // Taxable? / Remodel Tax? are THIS sheet's own answer (Hanz, 2026-09-30): the
    // keystroke is written to the sheet it was typed on and to no other, so an option
    // keeps its answer when the base changes and the base keeps its answer when an
    // option does. Never the delete-on-revert branch below: a deleted key falls back to
    // the template's cell, which on most layouts is a mirror of ANOTHER sheet -- the
    // answer would quietly start following that sheet again.
    const flagKind = jobFlagKindFor(sheet, cell.addr);
    if (flagKind) { applySheetFlag(sheet, cell.addr, jobFlagWord(flagKind, newVal)); refreshActiveGridFromHF(); return; }
    if (newVal === original) {
      delete cellValues[addrKey];
    } else {
      cellValues[addrKey] = newVal;
    }
    // Push the edit into HyperFormula and update every dependent cell's DOM
    // value. This is what makes the grid "feel" like Excel.
    // IMPORTANT: route project-info edits to the CANONICAL source on Epoxy.
    // Editing Polish!B1 should update Epoxy!B1; the formula =Epoxy!B1 on
    // Polish!B1 then recomputes naturally without us touching it.
    // %-cells defer the HF write to the "change" normalizer (n/100) so the raw
    // whole number ("10") never lands in HF mid-type — that would flash a 1000%
    // total. cellValues bookkeeping above still tracks the raw text; "change"
    // fixes cellValues + HF + totals on commit (blur / Enter / paste).
    if (HF && HF.ready && !isPctCell) {
      const tgt = canonicalTarget(sheet, cell.addr);
      const affected = HF.setCellValue(tgt.sheet, tgt.addr, newVal);
      // During a bulk paste/clear the per-cell DOM propagate + total-bar refresh
      // are deferred to one _afterBulkWrite pass (HF itself still updates here).
      if (!_bulkWrite) { propagateChangesToDom(affected); updateTotalBarFromHF(); }
    }
  });
  // Percent entry on a %-formatted cell: the number you type IS the percent.
  // Kyle types whole numbers like in his sheet — hard-bid "-10" → -10%, soft
  // "10" → 10%, super "3" → 3%, "-17" → -17%. A trailing "%" is fine too
  // ("-17%" → -17%). Applied on commit (blur). Non-numeric text is left alone.
  if (isPctCell) {
    inp.addEventListener("change", (e) => {
      const raw = String(e.target.value || "").trim();
      if (raw === "" || raw === original) return;
      const n = Number(raw.replace(/%$/, "").replace(/,/g, ""));
      if (!isFinite(n)) return;                      // text — leave alone
      const norm = n / 100;                          // typed number = that percent
      cellValues[addrKey] = norm;
      e.target.value = formatNumericValue(norm, cell.fmt);
      if (HF && HF.ready) {
        const tgt = canonicalTarget(sheet, cell.addr);
        const affected = HF.setCellValue(tgt.sheet, tgt.addr, norm);
        if (!_bulkWrite) { propagateChangesToDom(affected); updateTotalBarFromHF(); }
      }
    });
  }
  // Rate/markup/tax cells LOCK by default — read-only until the estimator clicks
  // the 🔒 to unlock a single edit (auto re-locks on blur). A readonly input
  // never fires "input", so the edit writers above stay dormant while locked.
  // The generated .xlsx protects these same cells (backend/estimate_writer.py).
  if (lockedCellsFor(sheet).has(cell.addr) && !isHardBidFlagCell(sheet, cell.addr)) {
    inp.readOnly = true;
    d.classList.add("locked");
    const lk = document.createElement("span");
    lk.className = "cell-lock";
    lk.innerHTML = icon("lock", 11);
    lk.title = "Locked — click to unlock for editing";
    const setLocked = (lock) => {
      inp.readOnly = lock;
      d.classList.toggle("locked", lock);
      d.classList.toggle("unlocked", !lock);
      lk.innerHTML = icon(lock ? "lock" : "unlock", 11);
      lk.title = lock ? "Locked — click to unlock for editing" : "Unlocked — click to re-lock";
      // The formula bar mirrors this cell's lock — keep its readOnly in step
      // so the bar can't sidestep a 🔒 (or stay stuck locked after a 🔓).
      if (_activeCellInput === inp) syncFormulaBar();
    };
    // Exposed so the formula bar's blur handler can re-lock after ITS edit
    // session ends — the bar edits this cell by remote control, so the
    // re-lock decision has to live wherever that session actually finishes.
    inp._setLocked = setLocked;
    // `readOnly` is INERT on a <select> — block interaction ourselves while
    // locked, but still allow programmatic focus (mousedown re-focuses) so the
    // toolbar Lock/Unlock button can target a locked dropdown to unlock it.
    if (inp.tagName === "SELECT") {
      inp.addEventListener("mousedown", (e) => { if (inp.readOnly) { e.preventDefault(); inp.focus(); } });
      inp.addEventListener("keydown", (e) => { if (inp.readOnly) e.preventDefault(); });
    }
    lk.addEventListener("click", (e) => {
      e.stopPropagation();
      const willUnlock = inp.readOnly;
      setLocked(!willUnlock);
      // .select() exists on <input>, not <select> — guard so locking a
      // dropdown cell (now possible via the toolbar) doesn't throw.
      if (willUnlock) { inp.focus(); if (typeof inp.select === "function") inp.select(); }
    });
    // Don't re-lock when focus is moving INTO the formula bar to keep editing
    // this same cell — that would re-lock it before the bar ever got to use
    // the unlock. The bar's own blur listener re-locks once ITS session ends.
    inp.addEventListener("blur", (e) => { if (!inp.readOnly && e.relatedTarget !== fbarInput) setLocked(true); });
    d.appendChild(lk);
  }

  // ── Google-Sheets-style formula views ──
  // Resting view = the COMPUTED value; edit view (focus) = the formula text.
  // Covers user-typed formulas (a "=…" string in cellValues) and the
  // template's own formula cells alike, so clicking any calculated cell shows
  // the formula for editing — and blurring shows the number again. The
  // formula bar mirrors whichever view the cell is in.
  const _userFormula = () => {
    const v = cellValues[addrKey];
    return (typeof v === "string" && v.trim().startsWith("=")) ? v : null;
  };
  inp._editView = () => {
    if (inp.tagName === "SELECT") return;
    const f = _userFormula();
    if (f) inp.value = f;
    // Template formula cells carry the formula TEXT in cell.formula; cell.value
    // is the cached computed number the sheet was saved with.
    else if (cellValues[addrKey] == null && cell.isFormula) {
      inp.value = String(cell.formula != null ? cell.formula : cell.value);
    }
  };
  inp._restingView = () => {
    if (inp.tagName === "SELECT") return;
    if (!(_userFormula() || (cellValues[addrKey] == null && cell.isFormula))) return;
    if (!HF || !HF.ready) return;                 // initial render — refreshDomFromHF covers it
    const tgt = canonicalTarget(sheet, cell.addr);
    const v = HF.getValue(tgt.sheet, tgt.addr);
    if (v === null || v === undefined) { inp.value = ""; return; }
    inp.value = (v && typeof v === "object" && "value" in v) ? String(v.value)
      : (typeof v === "number" ? formatNumericValue(v, cell.fmt) : String(v));
  };
  // Skip the swap-back when focus moves INTO the formula bar — the bar is
  // still editing this cell and needs its raw text left alone.
  inp.addEventListener("blur", (e) => {
    if (e.relatedTarget !== fbarInput) { inp._restingView(); updateRefHighlights(); }
  });
  // A user formula re-rendered after a tab switch shows its raw "=…" text —
  // swap in the computed value right away (no-op before HF is ready).
  if (_userFormula()) inp._restingView();

  // Formula bar: reflect this cell in the top bar when it gets focus (Excel-style).
  inp.addEventListener("focus", () => { inp._editView(); _activeCellInput = inp; syncFormulaBar(); });

  d.appendChild(inp);
  return d;
}

// ─── Formula bar ─────────────────────────────────────────────────────
// Excel-style strip above the worksheet: a Name Box showing the focused
// cell's address plus a value input bound two-way to that cell. The bar
// never talks to HyperFormula itself — it writes by dispatching REAL
// input/change events on the cell input, so the edit handlers wired in
// makeDataCell (cellValues, HF push, % normalization) run unchanged.
const fbarName  = document.getElementById("fbar-name");
const fbarInput = document.getElementById("fbar-input");
// Tracks which cell input the bar last mirrored, so syncFormulaBar() can tell
// a genuine cell change (snapshot a fresh Escape target) apart from a repeat
// sync of the SAME cell (every keystroke, every HF recompute) — the latter
// must not clobber the snapshot mid-edit.
let _fbarSyncedInput = null;
// The active cell's value when the CURRENT bar session started — what Escape
// restores. Keystrokes typed in the bar write through live (see the "input"
// listener below), so re-syncing on Escape would just redisplay the
// already-edited value; only this snapshot lets Escape actually undo it.
let _fbarOrig = "";

function syncFormulaBar() {
  const inp = _activeCellInput;
  if (!inp || !inp.isConnected) {
    // No active cell (or it was detached by a grid re-render) — blank out.
    fbarName.value = "";
    fbarInput.value = "";
    fbarInput.readOnly = false;
    fbarInput.disabled = true;
    _fbarSyncedInput = null;
    clearRefHighlights();
    refreshLockButton();
    return;
  }
  if (_fbarSyncedInput !== inp) {
    // New cell under the bar — start a fresh Escape snapshot.
    _fbarOrig = inp.value;
    _fbarSyncedInput = inp;
  }
  fbarName.value = inp.dataset.displayAddr || "";
  // A multi-cell selection shows its range ("A1:C5") in the name box instead of
  // the single anchor address (a re-sync from a lock toggle / recompute must not
  // clobber it). _rangeIsMulti is a hoisted function declaration.
  if (_rangeIsMulti()) fbarName.value = _rangeRef();
  fbarInput.disabled = false;
  // Dropdown cells only accept their listed options, and locked rate cells
  // must not be editable through the back door — mirror both as read-only.
  fbarInput.readOnly = inp.tagName === "SELECT" || inp.readOnly;
  fbarInput.value = inp.value;
  updateRefHighlights();   // outline the cells this formula references
  refreshLockButton();     // keep the toolbar Lock/Unlock label on the active cell
}

// ─── Formula reference highlights (Excel-style) ─────────────────────
// While a formula is being edited (in the cell or the bar), outline the
// cells it references — color-cycled per reference, like Excel. Only refs
// on the CURRENT sheet get outlines (bare refs, or a sheet-qualified ref
// naming the active sheet); cross-sheet refs have no DOM to point at.
const _REF_HL_MAX = 6;                 // color classes ref-hl-0 … ref-hl-5
const _REF_HL_CELL_CAP = 400;          // don't outline a giant range cell-by-cell
let _refHlEls = [];
const _REF_TOKEN_RE = /(?:('(?:[^']|'')+'|[A-Za-z_][A-Za-z0-9_.]*)!)?(\$?[A-Z]{1,3}\$?[0-9]{1,7})(?::(\$?[A-Z]{1,3}\$?[0-9]{1,7}))?/gi;

function _colToNum(letters) {
  return letters.toUpperCase().split("").reduce((a, ch) => a * 26 + (ch.charCodeAt(0) - 64), 0);
}
function _numToCol(n) {
  let s = "";
  while (n > 0) { n--; s = String.fromCharCode(65 + (n % 26)) + s; n = Math.floor(n / 26); }
  return s;
}

function clearRefHighlights() {
  for (const el of _refHlEls) {
    for (let i = 0; i < _REF_HL_MAX; i++) el.classList.remove("ref-hl-" + i);
  }
  _refHlEls = [];
}

function updateRefHighlights() {
  clearRefHighlights();
  const inp = _activeCellInput;
  if (!inp || !inp.isConnected) return;
  const v = inp.value;
  if (typeof v !== "string" || !v.trim().startsWith("=")) return;

  // displayAddr -> .gridcell div, current sheet only (the grid IS the sheet)
  const byAddr = {};
  document.querySelectorAll("#sheet-grid .gridcell > input, #sheet-grid .gridcell > select").forEach(el => {
    if (el.dataset.displayAddr) byAddr[el.dataset.displayAddr] = el.parentElement;
  });

  let m, colorIdx = 0;
  _REF_TOKEN_RE.lastIndex = 0;
  while ((m = _REF_TOKEN_RE.exec(v)) !== null) {
    const [, sheetTok, a1, a2] = m;
    if (sheetTok) {
      const name = (sheetTok.startsWith("'") ? sheetTok.slice(1, -1).replace(/''/g, "'") : sheetTok);
      if (activeSheet && name.toLowerCase() !== String(activeSheet).toLowerCase()) continue;
    }
    const cls = "ref-hl-" + (colorIdx % _REF_HL_MAX);
    colorIdx++;
    const parse = (t) => {
      const mm = t.replace(/\$/g, "").match(/^([A-Z]+)([0-9]+)$/i);
      return mm ? { c: _colToNum(mm[1]), r: parseInt(mm[2], 10) } : null;
    };
    const p1 = parse(a1), p2 = a2 ? parse(a2) : p1;
    if (!p1 || !p2) continue;
    const cLo = Math.min(p1.c, p2.c), cHi = Math.max(p1.c, p2.c);
    const rLo = Math.min(p1.r, p2.r), rHi = Math.max(p1.r, p2.r);
    if ((cHi - cLo + 1) * (rHi - rLo + 1) > _REF_HL_CELL_CAP) continue;
    for (let c = cLo; c <= cHi; c++) {
      for (let r = rLo; r <= rHi; r++) {
        const el = byAddr[_numToCol(c) + r];
        if (el) { el.classList.add(cls); _refHlEls.push(el); }
      }
    }
  }
}

// Cell → bar: while the user types in a grid cell, the bar follows along.
// Delegated on the grid container so makeDataCell's handlers stay untouched;
// skipped while the bar itself has focus so the write-back echo (the bar's
// own dispatched input event bubbling back up) can't fight the user's caret.
sheetGrid.addEventListener("input", (e) => {
  if (e.target === _activeCellInput && document.activeElement !== fbarInput) {
    fbarInput.value = e.target.value;
    updateRefHighlights();   // live re-outline as the formula is typed
  }
});
// Commit-time rewrites too — the %-cell normalizer reformats on change
// ("3" → "3%"), and the bar should show what the cell now shows.
sheetGrid.addEventListener("change", (e) => {
  if (e.target === _activeCellInput && document.activeElement !== fbarInput) {
    fbarInput.value = e.target.value;
  }
});

// Bar → cell: typing in the bar writes the active cell and fires a real
// "input" event, so cellValues + HyperFormula update exactly as if the
// user had typed in the cell itself. Locked cells never get written.
fbarInput.addEventListener("input", () => {
  const inp = _activeCellInput;
  if (!inp || !inp.isConnected || inp.readOnly || inp.tagName === "SELECT") return;
  inp.value = fbarInput.value;
  inp.dispatchEvent(new Event("input", { bubbles: true }));
  // Mark the session dirty — a plain click-away never fires a native
  // "change" on its own, so the blur listener below has to commit for us.
  _fbarDirty = true;
  updateRefHighlights();   // live re-outline as the formula is typed in the bar
});
fbarInput.addEventListener("keydown", (e) => {
  const inp = _activeCellInput;
  if (!inp || !inp.isConnected) return;
  if (e.key === "Enter") {
    // Commit like blurring the cell would: "change" runs the %-cell
    // normalization, then re-read the (possibly reformatted) value and
    // hand focus back to the cell.
    e.preventDefault();
    if (!inp.readOnly && inp.tagName !== "SELECT") {
      inp.dispatchEvent(new Event("change", { bubbles: true }));
    }
    // Already committed above — clear dirty so the blur this inp.focus()
    // triggers doesn't dispatch a second "change" (the normalizer is
    // idempotent, but don't rely on that).
    _fbarDirty = false;
    syncFormulaBar();
    inp.focus();
  } else if (e.key === "Escape") {
    // Abandon the bar edit for real: keystrokes already wrote through live
    // (see the "input" listener above), so restore the value snapshotted
    // when this bar session started instead of just re-syncing — re-syncing
    // would only redisplay the already-edited value, undoing nothing.
    e.preventDefault();
    inp.value = _fbarOrig;
    inp.dispatchEvent(new Event("input", { bubbles: true }));
    inp.dispatchEvent(new Event("change", { bubbles: true }));
    _fbarDirty = false;
    syncFormulaBar();
    inp.focus();
  }
});
// The single commit choke point: blur fires whether the user tabs away,
// clicks another cell, or clicks Continue — none of which fire a native
// "change" on #fbar-input the way Enter's explicit dispatch above does.
// Blur also fires BEFORE the next element's focus, so _activeCellInput
// still points at the cell the bar was editing even when the user clicks
// straight into another cell.
fbarInput.addEventListener("blur", (e) => {
  const inp = _activeCellInput;
  if (_fbarDirty && inp && inp.isConnected && !inp.readOnly) {
    inp.dispatchEvent(new Event("change", { bubbles: true }));
  }
  _fbarDirty = false;
  // The unlock this bar session used covered exactly one edit — re-lock
  // unless focus is heading straight back into the same cell (the user is
  // still mid-edit, just bouncing focus between the cell and the bar).
  if (inp && inp._setLocked && !inp.readOnly && e.relatedTarget !== inp) {
    inp._setLocked(true);
  }
  // The cell blurred BEFORE this bar session started, so nothing else will
  // swap a just-committed formula back to its computed value — do it here
  // (unless focus is returning to the cell, i.e. the edit continues).
  if (inp && inp.isConnected && e.relatedTarget !== inp && inp._restingView) {
    inp._restingView();
  }
  syncFormulaBar();   // mirror whatever the commit/re-lock above left behind
});

// ─── Insert/delete rows & columns (Excel-style structural edits) ─────
// Right-click a row number / column letter for insert/delete. Each edit is
// recorded in state.tab_structs, pushed into HyperFormula (which rewrites
// its own formulas), and the cached sheet data + cellValues keys shift to
// the new coordinates before a full re-render. The backend replays the same
// op list onto the real .xlsx at generate time (estimate_writer.py).
const STRUCT_HEADER_GUARD_ROW = 10;   // rows 1-10 = project-info block, canonical across tabs

function _transformCacheForOp(data, op) {
  const rows = op.kind.endsWith("_rows"), insert = op.kind.startsWith("insert");
  const sh = (idx) => _shiftIdx(idx, op.at, op.count, insert);

  const cells = [];
  for (const c of data.cells) {
    const nr = rows ? sh(c.row) : c.row;
    const nc = rows ? c.col : sh(c.col);
    if (nr === null || nc === null) continue;          // deleted with its row/col
    c.row = nr; c.col = nc; c.addr = colLetter(nc) + nr;
    cells.push(c);
  }
  data.cells = cells;

  const merged = [];
  for (const m of (data.merged || [])) {
    let lo = rows ? m.minRow : m.minCol, hi = rows ? m.maxRow : m.maxCol;
    if (insert) {
      if (lo >= op.at) lo += op.count;
      if (hi >= op.at) hi += op.count;
    } else {
      const nlo = sh(lo), nhi = sh(hi);
      lo = nlo === null ? op.at : nlo;
      hi = nhi === null ? op.at - 1 : nhi;
      if (lo > hi) continue;                           // merge fully deleted
    }
    if (rows) { m.minRow = lo; m.maxRow = hi; } else { m.minCol = lo; m.maxCol = hi; }
    m.rowSpan = m.maxRow - m.minRow + 1;
    m.colSpan = m.maxCol - m.minCol + 1;
    m.anchor = colLetter(m.minCol) + m.minRow;
    merged.push(m);
  }
  data.merged = merged;

  if (rows) {
    const rh = {};
    for (const [r, h] of Object.entries(data.row_heights || {})) {
      const n = sh(parseInt(r, 10));
      if (n !== null) rh[n] = h;
    }
    data.row_heights = rh;
    data.max_row = Math.max(1, (data.max_row || 1) + (insert ? op.count : -op.count));
  } else {
    const cw = {};
    for (const [letter, w] of Object.entries(data.col_widths || {})) {
      const idx = letter.split("").reduce((a, ch) => a * 26 + (ch.charCodeAt(0) - 64), 0);
      const n = sh(idx);
      if (n !== null) cw[colLetter(n)] = w;
    }
    data.col_widths = cw;
    data.max_col = Math.max(1, (data.max_col || 1) + (insert ? op.count : -op.count));
  }

  const dd = {};
  for (const [addr, opts] of Object.entries(data.dropdowns || {})) {
    const m = /^([A-Z]{1,3})([0-9]+)$/i.exec(addr);
    if (!m) continue;
    let col = m[1].toUpperCase().split("").reduce((a, ch) => a * 26 + (ch.charCodeAt(0) - 64), 0);
    let row = parseInt(m[2], 10);
    if (rows) row = sh(row); else col = sh(col);
    if (row !== null && col !== null) dd[colLetter(col) + row] = opts;
  }
  data.dropdowns = dd;
}

function _rekeyCellValuesForOp(sheet, op) {
  const rows = op.kind.endsWith("_rows"), insert = op.kind.startsWith("insert");
  const moves = [], drops = [];
  for (const key of Object.keys(cellValues)) {
    if (!key.startsWith(sheet + "!")) continue;
    const m = /^([A-Z]{1,3})([0-9]+)$/i.exec(key.slice(sheet.length + 1));
    if (!m) continue;
    let col = m[1].toUpperCase().split("").reduce((a, ch) => a * 26 + (ch.charCodeAt(0) - 64), 0);
    let row = parseInt(m[2], 10);
    if (rows) row = _shiftIdx(row, op.at, op.count, insert);
    else col = _shiftIdx(col, op.at, op.count, insert);
    if (row === null || col === null) { drops.push(key); continue; }
    const nkey = sheet + "!" + colLetter(col) + row;
    if (nkey !== key) moves.push([key, nkey]);
  }
  for (const k of drops) delete cellValues[k];
  const vals = moves.map(([k]) => cellValues[k]);
  for (const [k] of moves) delete cellValues[k];          // two-phase: avoid clobbering
  moves.forEach(([, nk], i) => { cellValues[nk] = vals[i]; });
}

// Shift a sheet's user lock/unlock addresses through one structural op, the
// same way cellValues keys move — a deleted cell drops out of both lists.
function _rekeyLockOverridesForOp(sheet, op) {
  const ov = state.lock_overrides && state.lock_overrides[sheet];
  if (!ov) return;
  const rows = op.kind.endsWith("_rows"), insert = op.kind.startsWith("insert");
  const shiftList = (arr) => {
    const out = [];
    for (const a of (arr || [])) {
      const m = /^([A-Z]{1,3})([0-9]+)$/i.exec(String(a));
      if (!m) continue;
      let col = m[1].toUpperCase().split("").reduce((x, ch) => x * 26 + (ch.charCodeAt(0) - 64), 0);
      let row = parseInt(m[2], 10);
      if (rows) row = _shiftIdx(row, op.at, op.count, insert);
      else col = _shiftIdx(col, op.at, op.count, insert);
      if (row === null || col === null) continue;           // deleted -> drop
      out.push(colLetter(col) + row);
    }
    return out;
  };
  ov.lock = shiftList(ov.lock);
  ov.unlock = shiftList(ov.unlock);
  if (!ov.lock.length && !ov.unlock.length) delete state.lock_overrides[sheet];
}

function applyStructOp(sheet, kind, at, count = 1) {
  const rows = kind.endsWith("_rows");
  // The project-info block (rows 1-10) is canonical across every tab and the
  // intake pre-fill's anchor — structural edits start below it.
  if (rows && at <= STRUCT_HEADER_GUARD_ROW) {
    alert(`Rows 1–${STRUCT_HEADER_GUARD_ROW} are the project header — insert or delete below row ${STRUCT_HEADER_GUARD_ROW}.`);
    return;
  }
  // Never let a delete take out the sheet's own totals cells — the bid and
  // the proposal snapshot read them. (Priced roles = epoxy/polish/gyp.)
  if (kind.startsWith("delete") && isPricedRole(roleFor(sheet))) {
    const totals = Object.values(totalCellsFor(sheet));
    for (const a of totals) {
      const m = /^([A-Z]{1,3})([0-9]+)$/i.exec(a || "");
      if (!m) continue;
      const idx = rows ? parseInt(m[2], 10)
                       : m[1].toUpperCase().split("").reduce((x, ch) => x * 26 + (ch.charCodeAt(0) - 64), 0);
      if (idx >= at && idx < at + count) {
        alert("That would delete the sheet's bid totals — blocked.");
        return;
      }
    }
  }
  const sid = HF.sheetIdByName[sheet];
  if (sid === undefined || !HF.instance) return;
  try {
    if (kind === "insert_rows")      HF.instance.addRows(sid, [at - 1, count]);
    else if (kind === "delete_rows") HF.instance.removeRows(sid, [at - 1, count]);
    else if (kind === "insert_cols") HF.instance.addColumns(sid, [at - 1, count]);
    else                             HF.instance.removeColumns(sid, [at - 1, count]);
  } catch (e) {
    console.warn("structural op failed in HF:", e);
    alert("Couldn't apply that change.");
    return;
  }
  state.tab_structs = [...state.tab_structs, { sheet, kind, at, count }];
  const op = { sheet, kind, at, count };
  if (sheetCache[sheet]) _transformCacheForOp(sheetCache[sheet], op);
  _rekeyCellValuesForOp(sheet, op);
  _rekeyLockOverridesForOp(sheet, op);
  _activeCellInput = null;
  syncFormulaBar();
  showSheet(sheet);                       // full re-render from the shifted cache
  persistTabState();
}

// Right-click menu on the row/column HEADERS and grid CELLS (Sheets-style).
let _ctxMenuEl = null;
function _closeCtxMenu() { if (_ctxMenuEl) { _ctxMenuEl.remove(); _ctxMenuEl = null; } }
document.addEventListener("click", _closeCtxMenu);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") _closeCtxMenu(); });

// Build + show a context menu at (x,y). `items` is a list of
// {label, fn, danger?, disabled?, hint?} objects; a null entry renders a
// separator. Shared by the header menu and the cell menu.
function _openCtxMenu(x, y, items) {
  _closeCtxMenu();
  const menu = document.createElement("div");
  menu.className = "ctx-menu";
  for (const item of items) {
    if (!item) { const hr = document.createElement("div"); hr.className = "ctx-sep"; menu.appendChild(hr); continue; }
    const it = document.createElement("button");
    it.type = "button";
    it.className = "ctx-item" + (item.danger ? " danger" : "");
    if (item.disabled) it.disabled = true;
    const lbl = document.createElement("span");
    lbl.textContent = item.label;
    it.appendChild(lbl);
    if (item.hint) { const h = document.createElement("span"); h.className = "ctx-hint"; h.textContent = item.hint; it.appendChild(h); }
    if (!item.disabled) it.addEventListener("click", () => { _closeCtxMenu(); item.fn(); });
    menu.appendChild(it);
  }
  menu.style.left = x + "px";
  menu.style.top = y + "px";
  document.body.appendChild(menu);
  _ctxMenuEl = menu;
}

// ── Single-cell clipboard (Sheets-style Cut / Copy / Paste) ───────────────
// Hybrid: an internal buffer always works; we ALSO mirror to the OS clipboard
// (best-effort) so a cell copied here can paste into Excel, and Paste can pull
// a value copied FROM Excel. navigator.clipboard.readText is gated behind a
// user gesture (the menu click qualifies) + permission; any failure falls back
// to the internal buffer. No keyboard interception — native Ctrl+C/X/V on the
// focused input already runs the cell's own commit path.
let _cellClipboard = "";
function _clipboardWrite(text) {
  _cellClipboard = text;
  try { if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).catch(() => {}); } catch {}
}
async function _clipboardRead() {
  try {
    if (navigator.clipboard && navigator.clipboard.readText) {
      // Race a short timeout: in some contexts (permission pending, headless,
      // Brave shields) readText() HANGS forever instead of rejecting, which
      // would wedge Paste. Fall back to the internal buffer after 400ms.
      const t = await Promise.race([
        navigator.clipboard.readText(),
        new Promise((_, rej) => setTimeout(() => rej(new Error("clipboard-read-timeout")), 400)),
      ]);
      if (t != null && t !== "") return t;
    }
  } catch {}
  return _cellClipboard;
}
// External pastes (Excel gives tab/newline-delimited grids) collapse to this
// one cell: first cell of the first row.
function _sanitizeCellPaste(t) {
  return String(t == null ? "" : t).replace(/\r/g, "").split("\n")[0].split("\t")[0];
}
// Copy/Cut text for a cell: a user-typed FORMULA verbatim (so it re-pastes as a
// formula), else the displayed value (computed result for template formulas,
// the literal for value cells, the selected option for dropdowns).
function _cellCopyText(inp) {
  const addrKey = inp.dataset.cellAddr;
  const edited = addrKey != null ? cellValues[addrKey] : undefined;
  if (typeof edited === "string" && edited.charAt(0) === "=") return edited;
  return inp.value != null ? String(inp.value) : "";
}
// Write `text` into a cell through the SAME path a manual edit takes: set the
// value + dispatch bubbling "input" (HF + cellValues + totals) and "change"
// (%-cell normalize + the #sheet-grid persistTabState listener), then restore
// the resting view (so a pasted formula shows its computed result). Respects
// readonly + dropdown option constraints; returns false on a no-op.
function _commitCellWrite(inp, text) {
  if (inp.readOnly) return false;
  if (inp.tagName === "SELECT" && !Array.from(inp.options).some(o => o.value === text)) return false;
  inp.value = text;
  inp.dispatchEvent(new Event("input", { bubbles: true }));
  inp.dispatchEvent(new Event("change", { bubbles: true }));
  if (typeof inp._restingView === "function") { try { inp._restingView(); } catch {} }
  return true;
}

// ─── Multi-cell range selection (Excel-style) ───────────────────────────
// Drag / Shift-click / Shift-Arrow select a rectangle (shown as "F10:H14" in the
// name box); Ctrl+C copies it as TSV (pasteable into Excel), Ctrl+V spills a TSV
// block from the anchor, Delete clears every covered cell. Single-cell behavior
// is UNCHANGED whenever no multi-cell range is active — _rangeIsMulti() gates
// every new path. The anchor is always the focused input, so its existing
// :has(input:focus) outline marks it (the painter skips the anchor); the other
// covered cells get .sel-range. All listeners bind once to the persistent
// #sheet-grid / document (renderSheet only sets _rangeBounds each render).
let _rangeSel   = null;   // { anchor:{r,c}, extent:{r,c} } — grid coords, ACTIVE sheet only
let _rangeEls   = [];     // painted .gridcell wrappers (fast unpaint)
let _dragAnchor = null;   // {r,c} mousedown'd cell, before a drag activates
let _dragActive = false;
let _bulkWrite  = false;  // suppress per-cell propagate/total during paste/clear loops
const _rangeBounds = { maxRow: 1, maxCol: 1 };

function _rangeNorm() {
  const a = _rangeSel.anchor, e = _rangeSel.extent;
  return { rLo: Math.min(a.r, e.r), rHi: Math.max(a.r, e.r),
           cLo: Math.min(a.c, e.c), cHi: Math.max(a.c, e.c) };
}
function _rangeRef() {
  const { rLo, rHi, cLo, cHi } = _rangeNorm();
  return `${_numToCol(cLo)}${rLo}:${_numToCol(cHi)}${rHi}`;
}
function _rangeIsMulti() {
  return !!_rangeSel && (_rangeSel.anchor.r !== _rangeSel.extent.r || _rangeSel.anchor.c !== _rangeSel.extent.c);
}
function _cellRC(inp) {   // displayAddr "F10" -> {r,c}; null if not a plain cell
  const m = ((inp && inp.dataset && inp.dataset.displayAddr) || "").match(/^([A-Z]+)(\d+)$/);
  return m ? { c: _colToNum(m[1]), r: parseInt(m[2], 10) } : null;
}
function _gridInputsByAddr() {   // displayAddr -> input, for the current grid
  const map = {};
  sheetGrid.querySelectorAll("input[data-display-addr], select[data-display-addr]")
    .forEach(el => { map[el.dataset.displayAddr] = el; });
  return map;
}
function _clearRangeSel() {
  for (const el of _rangeEls) el.classList.remove("sel-range");
  _rangeEls = [];
  _rangeSel = null;
  syncFormulaBar();   // restore the single-cell name box
}
function _paintRangeSel() {
  for (const el of _rangeEls) el.classList.remove("sel-range");
  _rangeEls = [];
  if (!_rangeIsMulti()) { syncFormulaBar(); return; }
  const { rLo, rHi, cLo, cHi } = _rangeNorm();
  const anchor = _rangeSel.anchor;
  const byAddr = _gridInputsByAddr();
  for (let r = rLo; r <= rHi; r++) {
    for (let c = cLo; c <= cHi; c++) {
      if (r === anchor.r && c === anchor.c) continue;   // anchor keeps its focus outline
      const inp = byAddr[_numToCol(c) + r];
      const gc = inp && inp.closest(".gridcell");
      if (gc) { gc.classList.add("sel-range"); _rangeEls.push(gc); }
    }
  }
  if (fbarName) fbarName.value = _rangeRef();
}
// Extend (or start) the selection from the active cell to (r,c), clamped.
function _extendRangeTo(r, c) {
  const a = _cellRC(_activeCellInput);
  if (!a) return;
  r = Math.max(1, Math.min(_rangeBounds.maxRow, r));
  c = Math.max(1, Math.min(_rangeBounds.maxCol, c));
  _rangeSel = { anchor: (_rangeSel && _rangeSel.anchor) || a, extent: { r, c } };
  _paintRangeSel();
}
// TSV of the covered cells (row-major). The anchor sits in edit-view (raw
// formula) — swap it to resting so its cell matches the computed values the
// other cells report, then restore. Merged interiors (no input) emit "".
function _tsvFromRange() {
  const { rLo, rHi, cLo, cHi } = _rangeNorm();
  const byAddr = _gridInputsByAddr();
  const anchor = _activeCellInput;
  try { anchor && anchor._restingView && anchor._restingView(); } catch {}
  const rows = [];
  for (let r = rLo; r <= rHi; r++) {
    const cols = [];
    for (let c = cLo; c <= cHi; c++) {
      const inp = byAddr[_numToCol(c) + r];
      cols.push(inp ? _cellCopyText(inp) : "");
    }
    rows.push(cols.join("\t"));
  }
  try { anchor && anchor._editView && anchor._editView(); } catch {}
  return rows.join("\n");
}
function _tsvParse(text) {
  let s = String(text == null ? "" : text).replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  s = s.replace(/\n$/, "");   // drop the single trailing newline Excel appends
  return s.split("\n").map(line => line.split("\t"));
}
// End a bulk paste/clear: re-render the grid from HF + refresh the derived UI
// once (replicating what the per-cell events, suppressed via _bulkWrite, would
// have coalesced to via the 300ms persist debounce).
function _afterBulkWrite(sheet) {
  _bulkWrite = false;
  try { refreshDomFromHF(sheetCache[sheet], sheetGrid.querySelector(".xl-grid")); } catch {}
  try { updateTotalBarFromHF(); } catch {}
  try { refreshSystemName(); } catch {}
  clearTimeout(_cbTimer);
  _cbTimer = setTimeout(() => { _cbTimer = null; renderBidOptions(); persistTabState(); }, 300);
}
// Spill TSV `text` from `origin`. Multi-cell → _commitCellWrite per target (full
// edit path: HF + cellValues + % normalize), returning the skipped (locked /
// invalid-dropdown) count. Single-cell text → today's _sanitizeCellPaste path.
function _pasteTextInto(origin, text) {
  const rows = _tsvParse(text);
  const multi = rows.length > 1 || (rows[0] && rows[0].length > 1);
  if (!multi) { _commitCellWrite(origin, _sanitizeCellPaste(text)); return 0; }
  const rc = _cellRC(origin);
  if (!rc) return 0;
  const byAddr = _gridInputsByAddr();
  let skipped = 0, widest = 1;
  _bulkWrite = true;
  try {
    for (let i = 0; i < rows.length; i++) {
      const rr = rc.r + i;
      if (rr > _rangeBounds.maxRow) break;
      widest = Math.max(widest, rows[i].length);
      for (let j = 0; j < rows[i].length; j++) {
        const cc = rc.c + j;
        if (cc > _rangeBounds.maxCol) break;
        const inp = byAddr[_numToCol(cc) + rr];
        if (!inp) continue;                         // merged interior — skip silently
        if (!_commitCellWrite(inp, rows[i][j])) skipped++;
      }
    }
  } finally { _afterBulkWrite(activeSheet); }
  // Select the pasted block (Excel behavior).
  _rangeSel = { anchor: { r: rc.r, c: rc.c },
                extent: { r: Math.min(_rangeBounds.maxRow, rc.r + rows.length - 1),
                          c: Math.min(_rangeBounds.maxCol, rc.c + widest - 1) } };
  _paintRangeSel();
  return skipped;
}
function _clearRangeContents() {
  if (!_rangeIsMulti()) return;
  const { rLo, rHi, cLo, cHi } = _rangeNorm();
  const byAddr = _gridInputsByAddr();
  _bulkWrite = true;
  try {
    for (let r = rLo; r <= rHi; r++)
      for (let c = cLo; c <= cHi; c++) {
        const inp = byAddr[_numToCol(c) + r];
        if (inp) _commitCellWrite(inp, "");   // locked cells skip silently
      }
  } finally { _afterBulkWrite(activeSheet); }
}

// Mouse: drag-select + Shift-click. Plain click never preventDefaults (native
// focus + caret intact); Shift-click preventDefaults (keeps focus on the anchor).
sheetGrid.addEventListener("mousedown", (e) => {
  if (e.target.closest(".resize-h, .resize-v, .cell-lock, .row-header, .col-header, .corner")) return;
  const gc = e.target.closest(".gridcell");
  const inp = gc && gc.querySelector("input[data-display-addr], select[data-display-addr]");
  const rc = inp && _cellRC(inp);
  if (e.button !== 0) {   // right-click: keep the range if inside it (for the ctx menu), else clear
    if (_rangeIsMulti() && rc) {
      const { rLo, rHi, cLo, cHi } = _rangeNorm();
      if (!(rc.r >= rLo && rc.r <= rHi && rc.c >= cLo && rc.c <= cHi)) _clearRangeSel();
    }
    return;
  }
  if (!rc) return;
  if (e.shiftKey && _activeCellInput && _activeCellInput.isConnected) {
    e.preventDefault();                    // don't move focus off the anchor
    _extendRangeTo(rc.r, rc.c);
    return;
  }
  _clearRangeSel();                        // plain click starts fresh
  _dragAnchor = rc; _dragActive = false;   // NO preventDefault — input focuses as today
});
document.addEventListener("mousemove", (e) => {
  if (!_dragAnchor) return;
  const vp = sheetGrid.closest(".xl-viewport") || sheetGrid;
  const box = vp.getBoundingClientRect();
  const el = document.elementFromPoint(
    Math.max(box.left + 2, Math.min(box.right - 4, e.clientX)),
    Math.max(box.top + 2,  Math.min(box.bottom - 4, e.clientY)));
  const gc = el && el.closest && el.closest("#sheet-grid .gridcell");
  const inp = gc && gc.querySelector("input[data-display-addr], select[data-display-addr]");
  const rc = inp && _cellRC(inp);
  if (!rc) return;
  if (!_dragActive) {
    if (rc.r === _dragAnchor.r && rc.c === _dragAnchor.c) return;   // still in the origin cell
    _dragActive = true;
    document.body.style.userSelect = "none";
  }
  const sel = window.getSelection && window.getSelection();
  if (sel && !sel.isCollapsed) sel.removeAllRanges();
  _rangeSel = { anchor: _dragAnchor, extent: rc };
  _paintRangeSel();
  if (e.clientX > box.right - 16) vp.scrollLeft += 24;
  else if (e.clientX < box.left + 16) vp.scrollLeft -= 24;
  if (e.clientY > box.bottom - 16) vp.scrollTop += 24;
  else if (e.clientY < box.top + 16) vp.scrollTop -= 24;
});
document.addEventListener("mouseup", () => {
  _dragAnchor = null;
  if (_dragActive) { _dragActive = false; document.body.style.userSelect = ""; }
});
// Keyboard: CAPTURE on #sheet-grid so it runs before attachKeyboardNav's bubble
// nav. Consumes (preventDefault + stopPropagation) ONLY the keys it handles.
sheetGrid.addEventListener("keydown", (e) => {
  const inp = e.target;
  if (!(inp && inp.dataset && inp.dataset.displayAddr)) return;
  const rc = _cellRC(inp);
  if (!rc) return;
  const meta = e.ctrlKey || e.metaKey;
  const isArrow = e.key === "ArrowUp" || e.key === "ArrowDown" || e.key === "ArrowLeft" || e.key === "ArrowRight";
  if (e.shiftKey && !meta && isArrow) {
    const horiz = e.key === "ArrowLeft" || e.key === "ArrowRight";
    // Left/Right defer to native in-input caret selection UNLESS a range is
    // already active, it's a SELECT, or the field text is fully selected/empty
    // (mirrors attachKeyboardNav's caret gate).
    if (horiz && !_rangeIsMulti() && inp.tagName !== "SELECT" &&
        !(inp.selectionStart === 0 && inp.selectionEnd === (inp.value || "").length)) return;
    const cur = (_rangeSel && _rangeSel.extent) || rc;
    const dr = e.key === "ArrowDown" ? 1 : e.key === "ArrowUp" ? -1 : 0;
    const dc = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    e.preventDefault(); e.stopPropagation();
    _extendRangeTo(cur.r + dr, cur.c + dc);
    return;
  }
  if ((e.key === "Delete" || e.key === "Backspace") && _rangeIsMulti()) {
    e.preventDefault(); e.stopPropagation();
    _clearRangeContents();
    return;
  }
  if (meta && (e.key === "c" || e.key === "C") && _rangeIsMulti()) {
    e.preventDefault(); e.stopPropagation();
    _clipboardWrite(_tsvFromRange());
    return;
  }
  if (e.key === "Escape" && _rangeIsMulti()) { _clearRangeSel(); return; }   // don't consume (ctx-menu Esc)
  // Any other key with a range active (unshifted nav or a typed char): collapse
  // the range, DON'T consume — the keystroke lands in the anchor / nav proceeds.
  if (_rangeIsMulti() && !meta &&
      (e.key.length === 1 || isArrow || e.key === "Tab" || e.key === "Enter")) {
    _clearRangeSel();
  }
}, true);
// Paste: only intercept a MULTI-cell TSV; a single value takes the native path.
sheetGrid.addEventListener("paste", (e) => {
  const inp = e.target;
  if (!(inp && inp.dataset && inp.dataset.cellAddr)) return;
  const text = (e.clipboardData && e.clipboardData.getData("text/plain")) || "";
  const stripped = text.replace(/\r?\n$/, "");
  if (stripped.indexOf("\t") < 0 && stripped.indexOf("\n") < 0) return;   // single cell → native
  e.preventDefault();
  let origin = inp;
  if (_rangeIsMulti()) {
    const { rLo, cLo } = _rangeNorm();
    origin = _gridInputsByAddr()[_numToCol(cLo) + rLo] || inp;
  }
  const skipped = _pasteTextInto(origin, text);
  if (skipped > 0) alert(`Skipped ${skipped} locked/invalid cell(s).`);
});
// Clicking OUTSIDE the grid (and not the ctx menu / formula bar) clears the range.
document.addEventListener("mousedown", (e) => {
  if (!_rangeSel) return;
  if (e.target === fbarName || e.target === fbarInput) return;
  if (e.target.closest && (e.target.closest("#sheet-grid") || e.target.closest(".ctx-menu"))) return;
  _clearRangeSel();
}, true);

sheetGrid.addEventListener("contextmenu", (e) => {
  if (!activeSheet) return;
  // HEADER menu (insert/delete rows & columns).
  const head = e.target.closest(".row-header, .col-header");
  if (head) {
    const isRow = head.classList.contains("row-header");
    const idx = parseInt(head.dataset[isRow ? "rowIndex" : "colIndex"] || "0", 10);
    if (!idx) return;
    e.preventDefault();
    const label = isRow ? `row ${idx}` : `column ${colLetter(idx)}`;
    _openCtxMenu(e.pageX, e.pageY, isRow ? [
      { label: `Insert row above ${idx}`, fn: () => applyStructOp(activeSheet, "insert_rows", idx) },
      { label: `Insert row below ${idx}`, fn: () => applyStructOp(activeSheet, "insert_rows", idx + 1) },
      { label: `Delete ${label}`, danger: true, fn: () => applyStructOp(activeSheet, "delete_rows", idx) },
    ] : [
      { label: `Insert column left of ${colLetter(idx)}`, fn: () => applyStructOp(activeSheet, "insert_cols", idx) },
      { label: `Insert column right of ${colLetter(idx)}`, fn: () => applyStructOp(activeSheet, "insert_cols", idx + 1) },
      { label: `Delete ${label}`, danger: true, fn: () => applyStructOp(activeSheet, "delete_cols", idx) },
    ]);
    return;
  }
  // CELL menu (Sheets-style). Data cells are .gridcell (headers/corner are not).
  const gc = e.target.closest(".gridcell");
  if (!gc) return;
  const inp = gc.querySelector("input[data-cell-addr], select[data-cell-addr]");
  if (!inp) return;
  const m = (inp.dataset.displayAddr || "").match(/^([A-Z]+)(\d+)$/);   // OWN addr, never canonical
  if (!m) return;
  const col = m[1].split("").reduce((a, ch) => a * 26 + (ch.charCodeAt(0) - 64), 0);
  const row = parseInt(m[2], 10);
  e.preventDefault();
  // Right-clicking INSIDE a multi-cell range acts on the range (the mousedown
  // that preceded this already cleared the range if the click was outside it) —
  // keep the anchor (don't refocus) and show range Copy/Paste/Clear.
  const inRange = _rangeIsMulti();
  if (!inRange) inp.focus();   // Sheets-style: select the right-clicked single cell
  const ro = !!inp.readOnly;
  _openCtxMenu(e.pageX, e.pageY, inRange ? [
    { label: "Copy",  hint: "Ctrl+C", fn: () => { _clipboardWrite(_tsvFromRange()); } },
    { label: "Paste", hint: "Ctrl+V", fn: async () => {
        const { rLo, cLo } = _rangeNorm();
        const origin = _gridInputsByAddr()[_numToCol(cLo) + rLo] || inp;
        const skipped = _pasteTextInto(origin, await _clipboardRead());
        if (skipped > 0) alert(`Skipped ${skipped} locked/invalid cell(s).`);
      } },
    { label: "Clear contents", fn: () => { _clearRangeContents(); } },
  ] : [
    { label: "Cut",   hint: "Ctrl+X", disabled: ro, fn: () => { _clipboardWrite(_cellCopyText(inp)); _commitCellWrite(inp, ""); } },
    { label: "Copy",  hint: "Ctrl+C", fn: () => { _clipboardWrite(_cellCopyText(inp)); } },
    { label: "Paste", hint: "Ctrl+V", disabled: ro, fn: async () => { _commitCellWrite(inp, _sanitizeCellPaste(await _clipboardRead())); } },
    null,
    { label: "Insert 1 row above",   fn: () => applyStructOp(activeSheet, "insert_rows", row) },
    { label: "Insert 1 row below",   fn: () => applyStructOp(activeSheet, "insert_rows", row + 1) },
    { label: "Insert 1 column left", fn: () => applyStructOp(activeSheet, "insert_cols", col) },
    { label: "Insert 1 column right",fn: () => applyStructOp(activeSheet, "insert_cols", col + 1) },
    null,
    { label: `Delete row ${row}`,               danger: true, fn: () => applyStructOp(activeSheet, "delete_rows", row) },
    { label: `Delete column ${colLetter(col)}`, danger: true, fn: () => applyStructOp(activeSheet, "delete_cols", col) },
  ]);
});

function propagateChangesToDom(changes) {
  // changes is an array of {sheet, addr, value} from HF.setCellValue.
  // Walk each, find its DOM input on the *current* sheet, and update the
  // displayed value (formatted using the cell's number format if we have it).
  if (!changes || !changes.length) return;
  for (const ch of changes) {
    if (!ch.sheet || !ch.addr) continue;
    const inputEl = HF.domBySheetAddr[`${ch.sheet}!${ch.addr}`];
    if (!inputEl) continue;
    // Skip the cell the user is actively typing in
    if (document.activeElement === inputEl) continue;
    // Same skip one hop removed: while the FORMULA BAR is editing this cell,
    // focus sits in the bar, not the cell — overwriting here would feed HF's
    // formatted echo ("10" → "1000%") back into the blur-commit normalizer,
    // committing 100x the typed percent.
    if (inputEl === _activeCellInput && document.activeElement === fbarInput) continue;
    // Find the original cell from cache to get fmt
    const sourceCells = (sheetCache[ch.sheet] || {}).cells || [];
    const sourceCell = sourceCells.find(c => c.addr === ch.addr);
    let display;
    if (ch.value && typeof ch.value === "object" && "value" in ch.value) {
      // HF error wrapper, e.g. { value: '#DIV/0!', type: 'DIV_BY_ZERO' }
      display = String(ch.value.value);
    } else if (typeof ch.value === "number") {
      display = formatNumericValue(ch.value, sourceCell ? sourceCell.fmt : "");
    } else if (ch.value === null || ch.value === undefined) {
      display = "";
    } else {
      display = String(ch.value);
    }
    inputEl.value = display;
  }
}

function updateTotalBarFromHF() {
  // Refresh the sticky Total bar from HF. We always pull from Epoxy
  // and/or Polish (the bid-driver sheets) — never the currently-active
  // tab — because reference tabs like Seal/Gyp don't have their own
  // bid totals; they're lookup data.
  if (!HF.ready) return;
  const workType = (state.work_type || "epoxy").toLowerCase();
  // Gyp is priced off ONE base tab (mobilization-based, column-E totals) — the
  // Total bar mirrors that single gyp sheet, not the Epoxy/Polish bid drivers.
  if (workType === "gyp") {
    const baseTab = resolveBaseTab();
    const gid  = baseTab ? baseTab.id : GYP_BASE;
    const gmap = totalCellsFor(gid);
    const val = (key) => {
      const v = HF.getValue(gid, gmap[key]);
      if (v && typeof v === "object" && "value" in v) return null;   // HF error
      return typeof v === "number" ? v : null;
    };
    const setTB = (id, v) => { document.getElementById(id).textContent = v == null ? "—" : fmtMoney(v); };
    setTB("tb-material", val("material"));
    setTB("tb-labor",    val("labor"));
    setTB("tb-tooling",  val("tooling"));
    setTB("tb-total",    val("total"));
    setTB("tb-psf",      val("psf"));
    return;
  }
  // A DESIGNATED BASE drives the bar, on exactly the condition it drives proposal_lump_sum (see
  // the pricing snapshot's `state.base_tab_id && baseTab` branch): a copied tab ("Epoxy copy") or
  // an inverted base IS the bid, and the Epoxy/Polish sums below are only the fallback when nothing
  // is designated. Hanz, 2026-09-25: base = Epoxy copy at $14,224, the sheet's own Total Base Bid
  // said $14,224, and this bar read the Epoxy tab's $7,447.
  const _designated = state.base_tab_id ? resolveBaseTab() : null;
  if (_designated) {
    const bmap = totalCellsFor(_designated.id);
    const bval = (key) => {
      const v = HF.getValue(_designated.id, bmap[key]);
      if (v && typeof v === "object" && "value" in v) return null;   // HF error
      return typeof v === "number" ? v : null;
    };
    const setB = (id, v) => { document.getElementById(id).textContent = v == null ? "—" : fmtMoney(v); };
    setB("tb-material", bval("material"));
    setB("tb-labor",    bval("labor"));
    setB("tb-tooling",  bval("tooling"));
    setB("tb-total",    bval("total"));
    setB("tb-psf",      bval("psf"));
    return;
  }
  // Sums numeric HF values, skipping errors / nulls
  const sumCells = (sources) => sources.reduce((acc, src) => {
    const v = HF.getValue(src.sheet, src.addr);
    if (v && typeof v === "object" && "value" in v) return acc;  // HF error
    if (typeof v !== "number") return acc;
    return acc + v;
  }, 0);
  const cellsFor = (key) => {
    const out = [];
    if (workType !== "polish") out.push({ sheet: "Epoxy",  addr: totalCellsFor("Epoxy")[key]  });
    if (workType !== "epoxy")  out.push({ sheet: "Polish", addr: totalCellsFor("Polish")[key] });
    return out;
  };

  document.getElementById("tb-material").textContent = fmtMoney(sumCells(cellsFor("material")));
  document.getElementById("tb-labor").textContent    = fmtMoney(sumCells(cellsFor("labor")));
  document.getElementById("tb-tooling").textContent  = fmtMoney(sumCells(cellsFor("tooling")));
  document.getElementById("tb-total").textContent    = fmtMoney(sumCells(cellsFor("total")));

  // $/SF — for single work type, read that sheet's $/SF directly.
  // For combo, compute as total / total-SF.
  if (workType === "combo") {
    const totalLump = sumCells(cellsFor("total"));
    const epoxySF   = Number(HF.getValue("Epoxy", "E20") || 0);
    const polishSF  = Number(HF.getValue("Polish", "E19") || 0);
    const sumSF = epoxySF + polishSF;
    document.getElementById("tb-psf").textContent = sumSF > 0
      ? fmtMoney(totalLump / sumSF)
      : "—";
  } else {
    const srcSheet = workType === "polish" ? "Polish" : "Epoxy";
    const v = HF.getValue(srcSheet, totalCellsFor(srcSheet).psf);
    const isErr = v && typeof v === "object" && "value" in v;
    document.getElementById("tb-psf").textContent =
      isErr ? String(v.value) : (typeof v === "number" ? fmtMoney(v) : "—");
  }
}

// ─── County (Remodel Tax) searchable dropdown ──────────────────────
const countyInput    = document.getElementById("county-input");
const countyResults  = document.getElementById("county-results");
const countySelected = document.getElementById("county-selected");
let allCounties = [];
let countyHighlight = -1;

async function loadCounties() {
  try {
    if (window.TWAuth && window.TWAuth.ready) await window.TWAuth.ready;
    const r = await fetch("/api/reference/counties", { headers: TW.authHeaders() });
    const j = await r.json();
    allCounties = j.counties || [];
  } catch (err) {
    console.warn("Failed to load counties:", err);
  }
}

// HTML-escape a value before embedding it in innerHTML (XSS guard for the
// county picker + autofill banner, which build markup from search input,
// reference data, and server error text).
function escHtml(s) {
  return String(s == null ? "" : s).replace(/[&<>"']/g,
    c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

// A row is either a CITY (kind: "city" — the FULL combined local rate,
// correct for a job site inside that city's limits) or a COUNTY (kind:
// "county" — a floor rate, correct only for unincorporated land; see
// backend/reference_tax.py for why those are two different numbers).
// Only county rows get " County" appended to their display name.
function countyRowLabel(c) {
  return c.kind === "city" ? `${c.name}, ${c.state}` : `${c.name} County, ${c.state}`;
}

function renderCountyResults(query) {
  const q = query.trim().toLowerCase();
  if (!q) { countyResults.classList.remove("open"); return; }
  // Match name, state, or notes
  const matches = allCounties.filter(c => {
    return c.name.toLowerCase().includes(q)
        || (c.state || "").toLowerCase().includes(q)
        || (c.notes || "").toLowerCase().includes(q)
        || `${c.name} ${c.state}`.toLowerCase().includes(q)
        || `${c.name} county, ${c.state}`.toLowerCase().includes(q);
  }).slice(0, 30);
  if (!matches.length) {
    countyResults.innerHTML = `<div class="county-row" style="cursor:default;color:var(--ink-variant);">No matches for "${escHtml(q)}"</div>`;
    countyResults.classList.add("open");
    return;
  }
  countyHighlight = -1;
  countyResults.innerHTML = matches.map((c, i) => `
    <div class="county-row" data-idx="${i}">
      <div>
        <span class="county-name">${escHtml(c.kind === "city" ? c.name : `${c.name} County`)}</span>
        <span class="county-meta">${escHtml(c.state)}${c.remodel_rate != null
          ? ` · Remodel ${(c.remodel_rate * 100).toFixed(3)}%`
          : ` · ${(c.rate * 100).toFixed(3)}%`}</span>
      </div>
      ${c.notes ? `<div class="county-notes">${escHtml(c.notes)}</div>` : ""}
    </div>
  `).join("");
  countyResults._matches = matches;
  countyResults.classList.add("open");
  for (const row of countyResults.querySelectorAll(".county-row")) {
    row.addEventListener("click", () => pickCounty(matches[parseInt(row.dataset.idx, 10)]));
  }
}

// The workbook's remodel-tax FORMULA cells — NOT the K-column legend next to
// them, which is only a text label wired to nothing. Kyle's template hardcodes
// a 10% placeholder here (`=IF(D6="yes",0.1,0)` / `=IF(D8="yes",0.1,0)` on the
// Gyp variants) with his own comment calling it out as a placeholder to fix
// "if project awarded." The county picker used to tell the estimator to type
// the real rate into K81/K75/K80 — those are legend text, so following that
// instruction changed nothing about the actual tax. Write straight into the
// formula cell instead, one row per tab that has a remodel-tax line.
//
// Keyed by template LAYOUT, and enumerated by reading the real workbook rather
// than by reasoning from LOCK_MAP. The previous version of this list named only
// Epoxy, Polish and the gyp variants, and asserted in this comment that "Seal,
// Seal (+Jnts), Leveling and Epoxy blank have none". Three of those four DO:
// Seal!B75, Leveling!B77 and Epoxy blank!B78 all hold `=IF(D6="yes",0.1,0)`, so
// anything priced on them quoted the customer Kyle's 10% placeholder while the
// picker's pill claimed the real rate was "applied automatically".
//
// "Seal (+Jnts)" was absent until 2026-09-30: its B75 is `=Seal!B75`, a mirror, so
// writing Seal carried it. Since every sheet keeps its OWN Remodel Tax? answer, that
// mirror priced the joints sheet off SEAL's toggle, so it gets its own IF on its own
// D6 like every other sheet (ownSealJointsRemodelRate makes the fork once per draft).
const REMODEL_RATE_BY_LAYOUT = {
  "Epoxy":       ["B81", "D6"],
  "Polish":      ["B75", "D6"],
  "Seal":        ["B75", "D6"],
  "Seal (+Jnts)": ["B75", "D6"],
  "Leveling":    ["B77", "D6"],
  "Epoxy blank": ["B78", "D6"],
};
GYP_SHEETS.forEach((s) => { REMODEL_RATE_BY_LAYOUT[s] = ["B80", "D8"]; });

// Every sheet id the rate must be written to, as [id, addr, toggleCell].
//
// COPIED tabs are the reason this is computed per call instead of being a
// constant. A copy is a priced proposal option, and the backend clones it from
// the PRISTINE template (`estimate_writer._create_copied_tabs`), so its rate
// cell arrives holding the 10% placeholder. `addCopy` replays the source's
// existing `cellValues` onto the new tab, which covers "pick the county, then
// copy" — but not "copy, then pick the county", and not changing the county
// afterwards. Both of those shipped a 10% option on an otherwise correct bid.
//
// Addresses go through `txAddr` because a copy can have inserted or deleted
// rows, which moves the cell; a deleted one returns null and is skipped.
function remodelRateTargets() {
  const out = [];
  const seen = new Set();
  const add = (id, layout) => {
    const spec = REMODEL_RATE_BY_LAYOUT[layout];
    if (!spec || seen.has(id)) return;
    const addr = txAddr(id, spec[0]);
    const toggle = txAddr(id, spec[1]);
    if (!addr || !toggle) return;
    seen.add(id);
    out.push([id, addr, toggle]);
  };
  for (const layout in REMODEL_RATE_BY_LAYOUT) add(layout, layout);
  for (const t of (tabs || [])) add(t.id, layoutIdFor(t.id));
  return out;
}

// ─── The markup rates an admin filed on /markup.html ───────────────────────
//
// Until now the Markup page stored rates and nothing read them: an admin could
// change Super & PTO, watch it save, and no bid anywhere would move. This is the
// half that reaches the workbook — and it reaches it by writing the rate into
// KYLE'S OWN rate cell, so his formula, his SUM ranges and his ROUNDUPs still work
// out the dollars. Nothing here computes money.
//
// SCOPE IS THREE LINES, and the other four are excluded STRUCTURALLY — by having no
// address in this table, never by a "does this look like a plain number?" check on
// the formula. That distinction is the whole safety property:
//
//   gp        Its shipped built-in is `MARKUP(BAND(subtotal, 6500,52%, …))`, which
//             returns DOLLARS, not a rate, and `estimate_writer._coerce` refuses
//             MARKUP/BAND (they are not in `_SAFE_FORMULA_FUNCS`) so it would land
//             in the .xlsx as apostrophe-escaped TEXT and Kyle's
//             `=ROUNDUP(D70/(1-B73)…)` would read #VALUE!. Worse, an admin who
//             files gp as the bare literal "45%" IS a plain percent and WOULD pass
//             any formula-shape guard — flattening a 5-, 6- or 7-tier ladder to one
//             rate, pricing plausibly and wrongly with nothing on screen to show it.
//             So the exclusion is by LINE KEY. The guard is the second line of
//             defence, never the first.
//   hard_bid  Its discount is `=IF(B5="yes",…)` against `Hard Bid?`, and since
//             2026-10-03 every Hard Bid? cell is held at "No" on every layout and
//             copy (HARD_BID_FLAG_LAYOUTS). An admin would file a discount, get no
//             error, and get no discount.
//
//   bond      Excluded on EVERY layout, and the long note below the table says why:
//             Kyle's own bond formula counts the tax rows twice, and filing a rate
//             is the act that exercises it. That is the one exclusion here that is
//             about the WORKBOOK being wrong rather than about the line not being a
//             rate — so it is the one that goes away, one line per layout, when he
//             fixes it. The two notes below stay relevant on that day.
//
// One per-(layout, line_key) hole, which is why this is keyed by both:
//
//   Gyp!B75              soft costs, on all five variants:
//                        `=IF(OR(B5="Yes",B5="No"),IF(B5="Yes",0.09,0.1)
//                          - IF(E69>334900,0.05,IF(E69>234450,0.035,0)),"error")`
//                        — a local/away branch, a job-size taper, and Kyle's own
//                        refuse-to-price "error" sentinel. A flat percent silently
//                        deletes all three.
//
// Every address was read out of backend/templates/estimate_sheet_5.7.xlsx, not
// reasoned from LOCK_MAP, and every one is confirmed against the A-column label
// ('Superintendent & PTO' / 'Soft Costs'). All 17 carry number_format '0.00%', so
// `=0.027` displays as 2.7% — one decimal, because formatNumericValue's percent
// branch reads `/0\.0/` and stops at 1.
//
//   layout          super_pto  soft_costs  template values   bond (NOT WIRED)
//   Epoxy           B75        B76         0.03  / 0.13      B84
//   Polish          B69        B70         0.027 / 0.16      B78
//   Seal            B69        B70         0.027 / 0.16      B78
//   Seal (+Jnts)    B69        B70         0.027 / 0.16      B78 mirrors Seal
//   Leveling        B71        B72         0.03  / 0.13      B80
//   Epoxy blank     B72        B73         0.03  / 0.13      B81
//   Gyp (…) x5      B74        —           0.041 / (formula) B83
//
// The bond column is on record for the day Kyle's formula is fixed, and is checked
// against the workbook by the test module even though nothing writes it — a
// coordinate nobody checks is a coordinate that has quietly moved by then.
//
// All five gyp variants carry INDEPENDENT literals (B74=0.041 on each; none mirrors
// another), so all five are written. Extended by a GYP_SHEETS.forEach for the
// reason REMODEL_RATE_BY_LAYOUT is: a hand-typed variant list drifts from the
// shipped one.
// BOND IS DELIBERATELY ABSENT, and it is not an oversight — see
// test_bond_carries_a_dormant_tax_double_count_in_kyles_own_formula.
//
// Kyle's bond row multiplies a SUM whose range overlaps a subtotal inside itself:
// Epoxy!D84 = ROUNDUP(SUM(D70,D73,D74,D75:D77,D80,D81:D83)*B84,0) while
// D82 = SUM(D80:D81). D82 sits inside D81:D83, so sales tax and remodel tax are
// each counted TWICE in the bond base. The same shape is on all eleven priced
// sheets. Bond is 0 in the template everywhere, so the defect has never been
// exercised -- and filing a bond rate is precisely the act that exercises it.
// Measured on the template's Leveling tab ($157 of tax): 1% bond yields +$110
// where the honest figure is +$108, scaling with the tax, ~$28 on a $36.7k bid.
// Always an over-charge, in front of a customer.
//
// It is Kyle's formula, so it is his to correct. Re-adding bond here is one line
// per layout once D84 (and its ten siblings) reference the tax rows once each.
const MARKUP_RATE_TARGETS = {
  "Epoxy":        { super_pto: "B75", soft_costs: "B76" },
  "Polish":       { super_pto: "B69", soft_costs: "B70" },
  "Seal":         { super_pto: "B69", soft_costs: "B70" },
  "Seal (+Jnts)": { super_pto: "B69", soft_costs: "B70" },
  "Leveling":     { super_pto: "B71", soft_costs: "B72" },
  "Epoxy blank":  { super_pto: "B72", soft_costs: "B73" },
};
GYP_SHEETS.forEach((s) => { MARKUP_RATE_TARGETS[s] = { super_pto: "B74" }; });

// Template LAYOUT -> the markup_rules `layout` an admin files against. markup.py's
// LAYOUTS is five names against eleven priced sheets, so ONE filed `seal` row
// reaches two tabs and ONE filed `gyp` row reaches five. Getting this wrong in the
// other direction is the PR #432/#433 hole: a rate that reached the obvious sheet
// and left the rest of the bid on the old one.
const MARKUP_LAYOUT_OF = {
  "Epoxy": "epoxy", "Epoxy blank": "epoxy",
  "Polish": "polish",
  "Seal": "seal", "Seal (+Jnts)": "seal",
  "Leveling": "leveling",
};
GYP_SHEETS.forEach((s) => { MARKUP_LAYOUT_OF[s] = "gyp"; });

/** Every cell a filed rate must be written to, as [sheetId, markupLayout, lineKey, addr].
 *
 *  Computed per call for the reason remodelRateTargets and jobFlagTargets are: copies
 *  are made and deleted while the page is open, and a copy is the ordinary way to add
 *  a priced proposal option. The two-pass shape is jobFlagTargets' verbatim —
 *  template layouts first, so a sheet that ships in the .xlsx but is off screen is
 *  still written, then every live tab through layoutIdFor, which walks copy-of-copy
 *  chains 20 deep.
 *
 *  A DELETED row or column returns null from txAddr and drops THAT target rather than
 *  writing at a stale address — the same rule _resolve_ws_layouts applies to the lock
 *  preset (`[t for t in (...) if t]`), so the screen, the .xlsx and the protection all
 *  stay in agreement about a cell that is no longer there. It drops one line, not the
 *  whole sheet: these are per-(layout, line_key) decisions. */
function markupRateTargets() {
  const out = [];
  const seen = new Set();
  const add = (id, layout) => {
    const spec = MARKUP_RATE_TARGETS[layout];
    const mk = MARKUP_LAYOUT_OF[layout];
    if (!spec || !mk || seen.has(id)) return;
    seen.add(id);
    for (const lineKey in spec) {
      const addr = txAddr(id, spec[lineKey]);
      if (!addr) continue;
      out.push([id, mk, lineKey, addr]);
    }
  };
  for (const layout in MARKUP_RATE_TARGETS) add(layout, layout);
  for (const t of (tabs || [])) {
    let L;
    try { L = layoutIdFor(t.id); } catch (e) { continue; }
    add(t.id, L);
  }
  return out;
}

// ─── The Taxable? / Remodel Tax? answers, on every sheet that holds one ─────
//
// Kyle, mid-estimate on a TAX-EXEMPT job: he copied a tab to make an option and the
// copy charged 9.475% sales tax while its Taxable box read "No".
//
// The sales-tax RATE cell is sheet-relative on all eleven priced sheets —
// Epoxy!B80, Polish/Seal/'Seal (+Jnts)'!B74, 'Epoxy blank'!B77, Leveling!B76 are
// all `=IF($B$6="no",0,0.09475)`, and all five gyp B79 are
// `=IF($B$8="no",0,0.09475)`. `$B$6` is column/row-absolute but SHEET-relative, so
// every sheet reads its OWN flag cell. Four of those flag cells are LITERALS:
//
//     Epoxy!B6            'Yes'
//     Leveling!B6         'Yes'
//     'Gyp (USG 1-8")'!B8 'Yes'
//     'Gyp (FR)'!B8       'Yes'      <- does NOT mirror the gyp base, unlike the
//                                       other three gyp variants
//
// and the tool wrote the estimator's answer to exactly ONE of them, Epoxy!B6. Right
// for the seven mirrors (Polish/Seal/'Seal (+Jnts)'/'Epoxy blank'!B6 = `=Epoxy!B6`
// or `=Polish!B6`; the three other gyp B8 = `='Gyp (USG 1-8")'!B8`), unreachable
// for the other three literals — so EVERY tax-exempt gypsum and Leveling bid has
// been quoted carrying 9.475% it should not have.
//
// A COPY is the third hole and the one Kyle hit: `copyTab` clones the pristine
// template grid and then skips A1:D10 when it replays the source's edits, on the
// premise that project info is shared through `=Epoxy!` mirrors. That premise is
// false for a copy of a literal-holding layout — the clone carries the template's
// 'Yes' and the estimator's 'No' is deliberately not replayed. `canonicalTarget`
// then redirects any A1:D10 edit to the master, so typing "No" into the copy's own
// box cannot fix it, and the box is PAINTED from the master, so it displays "No"
// while the copy's engine holds "Yes".
//
// WHY LITERALS AND NOT MIRROR FORMULAS. Writing `='Gyp (USG 1-8")'!B8` into the
// copies looks tidier and breaks two things, both executed and confirmed rather
// than reasoned about:
//
//   1. `estimate_writer._coerce` turns a quoted-sheet-name formula into an
//      apostrophe-escaped TEXT literal — its whitelist regex reads the `'Gyp (…)'!`
//      prefix as a call to an unknown function `Gyp`. HyperFormula still gets the
//      working formula, so the SCREEN and the .docx would say tax-free while the
//      downloaded .xlsx charged 9.475%. Three artefacts, two answers.
//   2. `info_sheet_writer._flag` expects a literal Yes/No. A mirror string is
//      non-empty and not truthy, so it would print "Tax Exempt? Y" on every gypsum
//      job and fire the request-a-certificate instruction to Foundation.
//
// A literal is what `_coerce`, `_flag` and Excel all already expect, and it is what
// index.js already writes for Local?. The cost is that it has to be
// re-asserted on every toggle, copy and load — exactly the shape
// `applyRemodelRateOverride` above already has working in production.
//
// KEYED ON THE LAYOUT, NEVER ON A WORK TYPE OR A TAB LABEL, and every address goes
// through `txAddr`: that is the recorded lesson of PR #432/#433, where the remodel
// rate reached Epoxy and missed Seal, Leveling, blank tabs and copies. Mind the gyp
// row offsets — on a gyp layout B6 is "Miles Away", B5 is Local?, B7 is Hard Bid?,
// B8 is Taxable and D8 is Remodel Tax. Anything generalised on "B6" writes the tax
// answer into the mileage cell.
const JOB_FLAG_ADDR = {
  taxable: { epoxy: "B6", gyp: "B8" },
  remodel: { epoxy: "D6", gyp: "D8" },
};
// The layouts whose flag cell is a LITERAL in the shipped template. LEGACY since
// 2026-09-30: this list, jobFlagTargets, jobFlagAnswer, applyJobFlag and applyJobFlags
// are the old ONE-ANSWER-PER-JOB fan-out, and they now run exactly once per draft --
// the first time a draft saved before per-sheet answers is opened, so it opens showing
// what it always showed (see init() step 3c). After that every flag-block sheet holds
// its own literal (ownJobFlags) and nothing here is called on it again.
//
// Remodel has exactly one literal. Every other sheet's remodel toggle — including
// Leveling!D6, 'Gyp (FR)'!D8 and the gyp base's D8 — is `=Epoxy!D6`, so writing
// Epoxy!D6 carries all of them. Only a COPY of the Epoxy layout freezes it, and it
// freezes OFF, which underbids: the direction that costs Treadwell money.
const JOB_FLAG_LITERAL_LAYOUTS = {
  taxable: ["Epoxy", "Leveling", GYP_BASE, "Gyp (FR)"],
  remodel: ["Epoxy"],
};
// The template layouts that carry a flag block at all, so a stray sheet id (or a
// junk cellValues key) can never be mistaken for one. Takeoff / Stnd Alts /
// validation have their own meaning for B6 and must be left alone.
const JOB_FLAG_LAYOUTS = ["Epoxy", "Polish", "Seal", "Seal (+Jnts)", "Epoxy blank",
                          "Leveling"].concat(GYP_SHEETS);
// What Kyle's template holds in each flag-block layout's two cells: a literal word, or
// "=<sheet>" for a mirror of that sheet's same answer (`=Epoxy!B6`, `=Polish!B6`,
// `='Gyp (USG 1-8")'!B8` ...). A copy's clone holds its LAYOUT's entry, since
// copy_worksheet keeps the reference pointing where it pointed. Needed because two of
// these sheets ('Epoxy blank', Leveling) are not in the engine when init() splits the
// answers (DEFERRABLE_TABS), so their answer cannot be read off it.
// test_taxable_flag_reaches_every_sheet.py re-reads the workbook and fails on any drift.
const JOB_FLAG_TEMPLATE = {
  taxable: {
    "Epoxy": "Yes", "Leveling": "Yes", [GYP_BASE]: "Yes", "Gyp (FR)": "Yes",
    "Polish": "=Epoxy", "Epoxy blank": "=Epoxy", "Seal": "=Polish", "Seal (+Jnts)": "=Seal",
    "Gyp (USG N12ULTRA)": "=" + GYP_BASE, 'Gyp (USG N25 1-4")': "=" + GYP_BASE,
    "Gyp (GWorx SC190)": "=" + GYP_BASE,
  },
  remodel: {
    "Epoxy": "No",
    "Polish": "=Epoxy", "Epoxy blank": "=Epoxy", "Seal": "=Epoxy", "Seal (+Jnts)": "=Seal",
    "Leveling": "=Epoxy", [GYP_BASE]: "=Epoxy", "Gyp (FR)": "=Epoxy",
    "Gyp (USG N12ULTRA)": "=" + GYP_BASE, 'Gyp (USG N25 1-4")': "=" + GYP_BASE,
    "Gyp (GWorx SC190)": "=" + GYP_BASE,
  },
};

/** Where a flag lives on a layout. The gyp block sits one row lower. */
function jobFlagAddrFor(layout, flag) {
  const m = JOB_FLAG_ADDR[flag];
  if (!m) return null;
  return /^Gyp/i.test(String(layout || "")) ? m.gyp : m.epoxy;
}

/** Which job flag this tab's cell IS, or null. Resolved through the tab's own
 *  LAYOUT and its structural edits, so a copy with inserted rows still matches. */
function jobFlagKindFor(sheetId, addr) {
  let layout;
  try { layout = layoutIdFor(sheetId); } catch (e) { return null; }
  if (JOB_FLAG_LAYOUTS.indexOf(layout) < 0) return null;
  for (const flag in JOB_FLAG_ADDR) {
    const a = txAddr(sheetId, jobFlagAddrFor(layout, flag));
    if (a && a === addr) return flag;
  }
  return null;
}

/** Every cell the answer to `flag` must be stamped into, as [id, addr].
 *
 *  Computed per call, not a constant, for the reason remodelRateTargets is:
 *  copies are created and destroyed while the page is open. Addresses go through
 *  txAddr, and a DELETED flag cell returns null and is SKIPPED rather than written
 *  at a stale address. */
function jobFlagTargets(flag) {
  const out = [];
  const seen = new Set();
  const literal = JOB_FLAG_LITERAL_LAYOUTS[flag] || [];
  const add = (id, layout) => {
    if (seen.has(id)) return;
    const a0 = jobFlagAddrFor(layout, flag);
    const addr = a0 ? txAddr(id, a0) : null;
    if (!addr) return;
    seen.add(id);
    out.push([id, addr]);
  };
  // 1. the template sheets that hold this flag as a literal. Written whether or not
  //    the tab is on screen: all sixteen worksheets ship in the .xlsx Kyle opens.
  for (const layout of literal) add(layout, layout);
  // 2. every live tab — base or copy, at any depth — whose LAYOUT is one of those.
  for (const t of (tabs || [])) {
    let L;
    try { L = layoutIdFor(t.id); } catch (e) { continue; }
    if (literal.indexOf(L) >= 0) add(t.id, L);
  }
  // 3. a canonical store some earlier version of the tool ALREADY forked with a
  //    literal. `canonicalTarget` has always routed a gyp tab's Remodel keystroke to
  //    the gyp base's D8 — which is `=Epoxy!D6`, a mirror — so a draft can carry a
  //    literal there that outranks the master it was meant to follow. We do not
  //    create that fork (D8 is not in the list above) and we do not silently
  //    un-fork it either; we keep it in step, so the sheet cannot go on quoting a
  //    remodel tax the estimator switched off.
  for (const canon of [CANONICAL_SHEET, GYP_BASE]) {
    if (seen.has(canon)) continue;
    const a = txAddr(canon, jobFlagAddrFor(canon, flag));
    if (a && cellValues[canon + "!" + a] != null) add(canon, canon);
  }
  return out;
}

/** The answer in force for `flag`, or null when nobody has given one.
 *
 *  There are TWO canonical stores, because `canonicalSheetFor` splits project info
 *  by family: an epoxy-family keystroke lands on Epoxy!B6, a gyp one on the gyp
 *  base's B8. After this fix they cannot disagree — every write fans out to both —
 *  but a draft made BEFORE it can, and only in one shape: the intake wrote Epoxy!B6
 *  and the estimator then typed the real answer into the gyp tab's own box (which is
 *  the workaround being handed out for this very bug). Reading Epoxy first would
 *  throw that keystroke away and put the tax back on. So the BASE TAB's family wins
 *  — the base tab is the sheet the bid is priced from.
 *
 *  Null when nothing is set anywhere: an untouched draft already carries the
 *  template's own default on every one of these cells, so writing them back would
 *  only collect cell_values entries that restate the template. Same rule the
 *  remodel-rate self-heal applies to itself. */
function jobFlagAnswer(flag) {
  const read = (sheet) => {
    const a0 = jobFlagAddrFor(sheet, flag);
    const a = a0 ? txAddr(sheet, a0) : null;
    const v = a ? cellValues[sheet + "!" + a] : null;
    const s = String(v == null ? "" : v).trim();
    return s === "" ? null : s;
  };
  const order = [];
  let baseTab = null;
  try { baseTab = resolveBaseTab(); } catch (e) { baseTab = null; }
  if (baseTab) order.push(canonicalSheetFor(baseTab.id));
  order.push(CANONICAL_SHEET, GYP_BASE);
  for (const s of order) {
    const v = read(s);
    if (v != null) return v;
  }
  return null;
}

/** Stamp one answer into every cell that holds it. Returns how many cells actually
 *  CHANGED, so a caller can tell a self-heal from a no-op and only save for the
 *  former.
 *
 *  Reaches all three surfaces from one write: `cellValues` is forwarded verbatim
 *  into `estimate_writer.fill_estimate` for the downloaded .xlsx, the HF push moves
 *  the on-screen chip and total now, and the proposal's figure is snapshotted from
 *  those same HF totals. A fix that moved two of the three would be the bug again in
 *  a new disguise. */
function applyJobFlag(flag, answer) {
  if (answer == null) return 0;
  const text = String(answer).trim();
  const targets = jobFlagTargets(flag);
  let changed = 0;
  for (const [sheet, addr] of targets) {
    const key = `${sheet}!${addr}`;
    if (cellValues[key] !== text) { cellValues[key] = text; changed++; }
    if (HF && HF.ready) {
      try { HF.setCellValue(sheet, addr, text); }
      catch (e) { console.warn("HF.setCellValue failed for", sheet, addr, e); }
    }
  }
  // Refreshed whatever the open tab is, NOT only when a target is on it -- unlike
  // applyRemodelRateOverride, which writes a cell on every layout and so always
  // touches the active one. Here the four targets are Epoxy / Leveling / the two
  // literal gyp sheets, so an estimator typing the answer on the Polish, Seal or
  // 'Epoxy blank' tab is watching a sheet that is NOT written: its own B6 mirrors
  // Epoxy's and its totals recompute from it, and without this the grid and the
  // total bar would keep showing the pre-edit price until they clicked away and
  // back. `refreshActiveGridFromHF` no-ops before the first sheet is open, which
  // is the state the page-load self-heal runs in.
  if (targets.length) refreshActiveGridFromHF();
  return changed;
}

/** Re-assert BOTH flags from the answers already in the draft, job-wide. LEGACY: called
 *  only for a draft that has not yet been split per sheet (init() step 3c, and the
 *  autofill on such a draft), so it opens showing what it always showed. */
function applyJobFlags() {
  let changed = 0;
  for (const flag in JOB_FLAG_ADDR) changed += applyJobFlag(flag, jobFlagAnswer(flag));
  return changed;
}

// ─── Every sheet keeps its own Taxable? and Remodel Tax? ────────────────────
//
// Hanz, 2026-09-30: "for the options we follow each worksheets tax options", and "in the
// generation of the files, it would have the wording tax or not based off the worksheet".
// Asked whether an option should follow when the base changes, he chose "Stay independent".
//
// So each flag-block sheet -- the eleven priced template sheets and every copy of one --
// holds its two answers as its OWN literal, in `cellValues["<sheet>!<addr>"]`, where
// `estimate_writer.fill_estimate` writes it into the .xlsx and the engine prices it. An
// option's price (its tab's tax-inclusive total) and its tax wording in the .docx, the PDF
// and the portal both come off that sheet (snapshotLumpSumsToState's taxFlagsFor already
// reads each tab's own cells). A literal and not a mirror formula for the reasons above
// JOB_FLAG_ADDR: `_coerce` mangles a quoted-sheet mirror into text and
// `info_sheet_writer._flag` wants a word.

/** The answer `sheet` holds for `flag` right now, the way its own tax cell reads it: its own
 *  literal, else the template's -- a word, or the answer of the sheet it mirrors. null when the
 *  sheet has no flag block or its flag row was deleted. */
function jobFlagValue(sheet, flag) {
  let cur = sheet;
  for (let guard = 0; guard < 8; guard++) {
    let layout;
    try { layout = layoutIdFor(cur); } catch (e) { return null; }
    if (JOB_FLAG_LAYOUTS.indexOf(layout) < 0) return null;
    const a0 = jobFlagAddrFor(layout, flag);
    const a = a0 ? txAddr(cur, a0) : null;
    if (!a) return null;
    const own = cellValues[cur + "!" + a];
    if (own != null && String(own).trim() !== "") return String(own).trim();
    const t = (JOB_FLAG_TEMPLATE[flag] || {})[layout];
    if (t == null) return null;
    if (t.charAt(0) !== "=") return t;
    cur = t.slice(1);
  }
  return null;
}

/** The word a flag cell is stamped with, chosen so the sheet prices EXACTLY as the value it
 *  replaces did. Kyle's sales-tax rate is `=IF($B$6="no",0,…)` and his remodel rate
 *  `=IF(D6="yes",…,0)`, both case-blind, so anything that is not "no" -- a blank, the 0 an
 *  empty mirror computes to -- is taxable, and anything that is not "yes" is not remodel. */
function jobFlagWord(flag, v) {
  const s = String(v == null ? "" : v).trim().toLowerCase();
  if (flag === "taxable") return s === "no" ? "No" : "Yes";
  return s === "yes" ? "Yes" : "No";
}

/** Write ONE sheet's own flag cell: the draft (which the .xlsx is filled from) and the engine
 *  (which the chip, the total and the proposal snapshot are read from). Returns 1 when the
 *  draft changed. */
function applySheetFlag(sheet, addr, word) {
  const key = sheet + "!" + addr;
  const changed = cellValues[key] !== word ? 1 : 0;
  cellValues[key] = word;
  if (HF && HF.ready) {
    try { HF.setCellValue(sheet, addr, word); }
    catch (e) { console.warn("HF.setCellValue failed for", sheet, addr, e); }
  }
  return changed;
}

/** Give every flag-block sheet whose cell is not yet its own the answer it evaluates to NOW, as
 *  its own literal. All the values are read before any is written. Returns how many cells were
 *  written; 0 on a draft that is already split, so opening one saves nothing. */
function ownJobFlags() {
  const ids = JOB_FLAG_LAYOUTS.slice();
  for (const t of (tabs || [])) if (ids.indexOf(t.id) < 0) ids.push(t.id);
  const writes = [];
  for (const id of ids) {
    let layout;
    try { layout = layoutIdFor(id); } catch (e) { continue; }
    if (JOB_FLAG_LAYOUTS.indexOf(layout) < 0) continue;
    for (const flag in JOB_FLAG_ADDR) {
      const a = txAddr(id, jobFlagAddrFor(layout, flag));
      if (!a) continue;
      const own = cellValues[id + "!" + a];
      if (own != null && String(own).trim() !== "") continue;
      const v = jobFlagValue(id, flag);
      if (v != null) writes.push([id, a, jobFlagWord(flag, v)]);
    }
  }
  for (const [id, a, word] of writes) applySheetFlag(id, a, word);
  return writes.length;
}

/** A new copy's two answers: its SOURCE's, as the copy's own. */
function copyJobFlags(sourceId, newId) {
  let layout;
  try { layout = layoutIdFor(newId); } catch (e) { return 0; }
  if (JOB_FLAG_LAYOUTS.indexOf(layout) < 0) return 0;
  let changed = 0;
  for (const flag in JOB_FLAG_ADDR) {
    const a = txAddr(newId, jobFlagAddrFor(layout, flag));
    const v = jobFlagValue(sourceId, flag);
    if (a && v != null) changed += applySheetFlag(newId, a, jobFlagWord(flag, v));
  }
  return changed;
}

/** A tab's own two flag cells as "<id>!<addr>", keyed taxable / remodel ({} without a block).
 *  Snapshotted onto state.priced_tabs so the intake's two switches can find the base's. */
function jobFlagCellsFor(id) {
  let layout;
  try { layout = layoutIdFor(id); } catch (e) { return {}; }
  if (JOB_FLAG_LAYOUTS.indexOf(layout) < 0) return {};
  const out = {};
  for (const flag in JOB_FLAG_ADDR) {
    const a = txAddr(id, jobFlagAddrFor(layout, flag));
    if (a) out[flag] = id + "!" + a;
  }
  return out;
}

/** The sheet(s) the BASE bid is priced from -- the same resolution snapshotLumpSumsToState
 *  prices the proposal's base line with: gyp → the resolved gyp tab, an explicit base → that tab,
 *  else the work type's (combo → Epoxy AND Polish). */
function baseFlagSheets() {
  const wt = (state.work_type || "epoxy").toLowerCase();
  const baseTab = resolveBaseTab();
  if (wt === "gyp") return [baseTab ? baseTab.id : GYP_BASE];
  if (state.base_tab_id && baseTab) return [baseTab.id];
  return wt === "polish" ? ["Polish"] : wt === "combo" ? ["Epoxy", "Polish"] : ["Epoxy"];
}

/** The AI autofill's two tax answers. It keys all seven flags to `Epoxy!…` whatever the work
 *  type; on a split draft those two are the BASE bid's answers, so they land on the base sheet(s)
 *  and no option moves. An unsplit draft keeps the old fan-out. */
function applyAutofillJobFlags(aiFlags) {
  if (!state.tax_flags_per_sheet) return applyJobFlags();
  let changed = 0;
  for (const flag in aiFlags) {
    for (const id of baseFlagSheets()) {
      const cell = jobFlagCellsFor(id)[flag];
      if (!cell) continue;
      const cut = cell.lastIndexOf("!");
      changed += applySheetFlag(cell.slice(0, cut), cell.slice(cut + 1), jobFlagWord(flag, aiFlags[flag]));
    }
  }
  if (changed) refreshActiveGridFromHF();
  return changed;
}

/** 'Seal (+Jnts)'!B75 -- its remodel RATE -- is `=Seal!B75`, so its remodel tax is SEAL's and its
 *  own Remodel Tax? would move nothing. While Seal's rate cell is still the sheet-relative
 *  `=IF(D6="yes",<rate>,0)` (Kyle's, or the county's the tool wrote), the same text on the joints
 *  sheet reads ITS OWN D6 -- the same number today, because the split gives that D6 Seal's
 *  answer. A rate somebody typed as a bare number reads no D6 on either sheet and is left alone.
 *  Once per draft, from init() step 3c; after that REMODEL_RATE_BY_LAYOUT keeps it in step. */
function ownSealJointsRemodelRate() {
  const sa = txAddr("Seal", "B75");
  const src = sa ? cellValues["Seal!" + sa] : undefined;
  const text = src == null || src === "" ? '=IF(D6="yes",0.1,0)' : String(src).trim();
  const m = /^=IF\([A-Z]+[0-9]+="yes",([0-9.]+),0\)$/i.exec(text);
  if (!m) return 0;
  let changed = 0;
  for (const t of (tabs || [])) {
    let layout;
    try { layout = layoutIdFor(t.id); } catch (e) { continue; }
    if (layout !== "Seal (+Jnts)") continue;
    const a = txAddr(t.id, "B75");
    const toggle = txAddr(t.id, "D6");
    if (!a || !toggle || cellValues[t.id + "!" + a] != null) continue;
    changed += applySheetFlag(t.id, a, `=IF(${toggle}="yes",${m[1]},0)`);
  }
  return changed;
}

// ─── The remodel tax % the estimator read off the state's own site ──────────
//
// Kyle, on the bid he was working on: "the remodel tax calculator is not giving
// correct tax %. I'm not sure how that works but we use the link within the
// original excel sheet to go to the website, enter the address, and get the tax
// % from there." The county picker above gets close, but the authoritative
// figure is per-ADDRESS, not per-county, so there has to be somewhere to type
// the exact one the site returned.
//
// Two things this deliberately does NOT do.
//
//  1. **It does not round, and it does not divide.** These rates carry three
//     decimals, and in binary floating point a plain /100 or *100 does not
//     survive them. Measured, not assumed:
//
//         8.775 / 100   ->  0.08775000000000001
//         9.975 / 100   ->  0.09974999999999999      (a hair LOW)
//         0.07975 * 100 ->  7.9750000000000005
//
//     The first two would go verbatim into a spreadsheet formula; the third is
//     what the box would show the estimator. Note that 7.975 / 100 happens to
//     be exact, so spot-checking one rate proves nothing -- which is why the
//     decimal point is MOVED through the number's TEXT in both directions.
//  2. **It does not work out any tax itself.** The dollar figure stays Kyle's
//     own ROUNDUP(SUM(...)*B81,0); this only replaces the RATE that formula
//     multiplies by. So the screen, the sheet and the downloaded .xlsx cannot
//     disagree about how the tax was arrived at, and the whole-dollar rounding
//     in the bid is still his rather than ours.

// Move the decimal point through a number's TEXT. `places` is negative to shift
// left (percent -> rate) and positive to shift right (rate -> percent).
// Returns null for anything that is not a plain number, so a typo is refused
// rather than quietly becoming a price.
function shiftDecimalText(text, places) {
  const s = String(text == null ? "" : text).trim();
  if (!/^\d*\.?\d*$/.test(s)) return null;
  const dot = s.indexOf(".");
  const whole = dot >= 0 ? s.slice(0, dot) : s;
  const frac = dot >= 0 ? s.slice(dot + 1) : "";
  if (!(whole + frac).length) return null;      // "" and "." are not numbers
  let d = whole + frac;
  let point = whole.length + places;
  while (point < 0) { d = "0" + d; point += 1; }
  while (point > d.length) { d = d + "0"; }
  const ip = d.slice(0, point).replace(/^0+(?=\d)/, "") || "0";
  const fp = d.slice(point).replace(/0+$/, "");
  return fp ? ip + "." + fp : ip;
}

// The rate actually in force, in Kyle's own decimal form. A typed percentage
// beats the county table, which beats nothing at all -- and "nothing" means
// applyRemodelRateOverride writes his 10% placeholder back, which is what the
// untouched template already holds.
function effectiveRemodelRate() {
  if (state.remodel_rate_override != null) return state.remodel_rate_override;
  if (state.county_remodel_rate != null) return state.county_remodel_rate;
  return null;
}

// Is remodel tax switched on anywhere on this bid? Kyle's rate cell is
// =IF(D6="yes",<rate>,0), so on a tab whose D6/D8 reads "no" the tax is zero no
// matter what rate is typed. Saying so beats letting someone type 7.975 into a
// bid that will price at 0 and trust it -- the same reason the county picker
// states when it is not affecting the price.
function remodelTaxIsOn() {
  for (const t of remodelRateTargets()) {
    const v = HF && HF.ready ? HF.getValue(t[0], t[2]) : null;
    if (String(v == null ? "" : v).trim().toLowerCase() === "yes") return true;
  }
  return false;
}

// Paint the field and its note from whatever rate is in force.
//
// The value is NOT written back while the box has focus. This runs from the
// commit handler and from a county pick, and overwriting a box mid-keystroke is
// how a re-render steals the digits someone is still typing.
function renderRemodelRateField() {
  const input = document.getElementById("remodel-rate");
  const note = document.getElementById("remodel-rate-note");
  const rate = effectiveRemodelRate();
  if (input && document.activeElement !== input) {
    input.value = rate != null ? shiftDecimalText(String(rate), 2) || "" : "";
  }
  if (!note) return;
  if (rate == null) {
    note.textContent = "Not set — the sheet's own 10% placeholder is being used.";
    note.className = "rate-note rate-note-warn";
  } else if (!remodelTaxIsOn()) {
    note.textContent = "Remodel tax is switched off on this bid, so this % is not changing the price.";
    note.className = "rate-note rate-note-warn";
  } else if (state.remodel_rate_override != null) {
    note.textContent = "Typed in — this is the rate the bid is using.";
    note.className = "rate-note";
  } else {
    note.textContent = "From the county list. Type over it with the % the site gives for this address.";
    note.className = "rate-note";
  }
}

// Commit what was typed: percent text -> exact decimal -> every rate cell.
function commitRemodelRate() {
  const input = document.getElementById("remodel-rate");
  const note = document.getElementById("remodel-rate-note");
  if (!input) return;
  const typed = String(input.value == null ? "" : input.value).replace(/%/g, "").trim();
  if (!typed) {
    // Cleared, not deleted: TW.setState merges the object it is handed, so a
    // delete would leave the old override sitting in the saved blob.
    state.remodel_rate_override = null;
  } else {
    const asRate = shiftDecimalText(typed, -2);
    if (asRate == null) {
      if (note) {
        note.textContent = "That is not a number. Type it like 7.975 — no % sign needed.";
        note.className = "rate-note rate-note-bad";
      }
      return;                     // refuse it; the rate in force is unchanged
    }
    state.remodel_rate_override = Number(asRate);
  }
  const rate = effectiveRemodelRate();
  applyRemodelRateOverride(rate);
  TW.setState({ ...state, remodel_rate_override: state.remodel_rate_override,
                cell_values: cellValues });
  if (state.county) renderCountyPill(state.county, rate);
  renderRemodelRateField();
}

// Writes `rate` (or, with none picked, Kyle's own 10% placeholder) into every
// remodel-tax formula cell, keeping his own "$0 unless the toggle says yes"
// shape so flipping D6/D8 off still zeroes it. Reaches the .xlsx through the
// existing cell_values verbatim-write path (estimate_writer.fill_estimate
// step 2, which runs before the sheet is protected in step 6 — see LOCK_MAP),
// and also pushes into the live HF engine so the on-screen totals update now,
// same as the autofill apply path above does for its own cell writes.
function applyRemodelRateOverride(rate) {
  const rateText = rate != null ? String(rate) : "0.1";
  let touchedActiveSheet = false;
  for (const [sheet, addr, toggleCell] of remodelRateTargets()) {
    const formula = `=IF(${toggleCell}="yes",${rateText},0)`;
    cellValues[`${sheet}!${addr}`] = formula;
    if (HF && HF.ready) {
      try { HF.setCellValue(sheet, addr, formula); }
      catch (e) { console.warn("HF.setCellValue failed for", sheet, addr, e); }
    }
    if (sheet === activeSheet) touchedActiveSheet = true;
  }
  if (touchedActiveSheet) refreshActiveGridFromHF();
}

// ─── A filed markup rate -> Kyle's own rate cell ────────────────────────────
//
// THE RATE IS PARSED FROM TEXT AND NEVER EVALUATED. `TWMarkup.run` (the Markup
// page's own engine) treats a trailing % as a divide-by-100 at eval time, and binary
// floating point does not survive it. Measured against the real markup-core.js:
//
//     run("2.7%")  ->  0.027000000000000003     Polish/Seal!B69 holds 0.027
//     run("4.1%")  ->  0.040999999999999995     every Gyp!B74 holds 0.041
//
// What that costs, stated accurately rather than dramatically. Bare
// `Math.ceil(1000 * 0.027000000000000003)` is 28 where 0.027 gives 27, and round
// sub-totals are exactly what this sheet produces — but the shipped ROUNDUP is not
// Math.ceil. xl-excel-rounding.js snaps to 12 significant digits first, and Excel
// tidies up on its own side, so BOTH artefacts still say 27 today. Executed both
// ways before writing this.
//
// So the reason to parse is not that evaluating misprices; it is that evaluating
// puts `=0.027000000000000003` in the cell Kyle opens, and leaves the price correct
// only because a rounding override absorbs it. `shiftDecimalText` moves the point
// through the number's TEXT (written for this hazard; its comment above measures
// 9.975/100 landing on 0.09974999999999999) and all six built-ins — 3%, 13%, 2.7%,
// 16%, 4.1%, 0% — land EXACTLY on the template's literal, with no engine on the
// pricing screen to load or to be tempted by.
//
// THE `%` IS REQUIRED, which is stricter than the spec this was built from asked
// for. With it optional, the same digits mean a 100x different rate depending on a
// sign the admin may forget: "0.5" reads as 50% and "0.5%" as half a percent, and
// the >= 100% ceiling below cannot tell them apart because 0.5 is a perfectly
// ordinary-looking number. The asymmetry is also backwards from intuition — a bare
// "3" would be refused while a bare "0.5" was silently accepted as fifty percent.
// Every built-in on the Markup page carries an explicit % (`F("2.7%")`,
// `F("4.1%")`), so requiring it costs nothing and closes a 100x misprice. A
// refusal means THE CELL IS NOT TOUCHED and Kyle's own value stands.
const _RATE_LITERAL_RE = /^\s*(\d*\.?\d*)\s*%\s*$/;
function rateTextFrom(formula) {
  const m = _RATE_LITERAL_RE.exec(String(formula == null ? "" : formula));
  if (!m || !m[1] || m[1] === ".") return null;
  const t = shiftDecimalText(m[1], -2);
  // No Super & PTO, Soft Costs or Bond rate is ever 100% or more. A figure that
  // reads that way is a typo, and the sheet's own value is a better answer than it.
  if (t === null || Number(t) >= 1) return null;
  return t;
}

// Every rule the Markup page has filed, all layouts. Empty until loadMarkupRules
// says otherwise, and empty is the day-one state on production (markup_rules is
// verified 0 rows) — which is why filing nothing has to change nothing.
let markupRules = [];

/** One GET, no `?layout=`, because one bid can carry tabs from several layouts.
 *
 *  ANY failure leaves the cache empty and every rate cell alone: the feature going
 *  inert is a correct bid, a half-applied rate is not. Read is open to any
 *  signed-in role (`/api/markup/rules` GET has no `_require_admin`, and
 *  nav_access.py deliberately sets `api: ()` for /markup.html), so an estimator can
 *  be priced by a rate they are not allowed to edit — which is the point of a
 *  tab-wide rate. Called from init() AFTER `await window.TWAuth.ready`, so this
 *  cannot repeat the /api/default-notes 401 race: the endpoint is not in
 *  _AUTH_PUBLIC_PATHS and an unauthenticated call would simply come back 401 and
 *  price nothing. */
async function loadMarkupRules() {
  try {
    const res = await fetch("/api/markup/rules", { headers: TW.authHeaders() });
    if (!res.ok) { markupRules = []; return 0; }
    const j = await res.json();
    markupRules = Array.isArray(j && j.rules) ? j.rules : [];
  } catch (e) {
    console.warn("markup rules did not load; the workbook keeps its own rates", e);
    markupRules = [];
  }
  return markupRules.length;
}

/** Write every filed rate into the cell Kyle's formula multiplies by. Returns how
 *  many cells actually CHANGED, so a caller can tell a real apply from a no-op and
 *  only save for the former — the same contract applyJobFlag has.
 *
 *  WHY `=<rate>` AND NOT THE PLAIN NUMBER. `refreshDomFromHF` opens with
 *  `if (!cell.isFormula && !userFormula) continue;`, where userFormula is a
 *  cellValues string starting with "=". All 27 of these cells are PLAIN numbers in
 *  the template, so a plain-value write would move every total downstream while
 *  leaving the rate cell itself showing the old percent — the screen contradicting
 *  itself, which is how nobody trusts either figure. The alternative is the full
 *  re-render the autofill path uses (`delete sheetCache[activeSheet]; showSheet`),
 *  and on a COPIED tab that 404s and blanks the grid. `=0.027` keeps the cheap
 *  userFormula branch and needs no new repaint helper. Verified through the backend:
 *  `estimate_writer._coerce("=0.027")` returns the identical string as a FORMULA
 *  (`_is_safe_formula` passes; there is no function name in it to reject).
 *
 *  `applies === false` LEAVES THE CELL ALONE rather than writing a zero. markup.py's
 *  docstring is emphatic that "this line does not exist on this tab" and "this line
 *  prices to nothing" are different facts, and it is not this writer's place to turn
 *  the first into the second. The honest consequence — the tab goes on charging the
 *  template's own rate for a line the admin just marked absent — is said out loud on
 *  the Markup page's own row instead (see PRICES_THE_BID in markup.js). */
function applyMarkupRates() {
  const targets = markupRateTargets();
  let changed = 0;
  let touchedActiveSheet = false;
  for (const [sheet, layout, lineKey, addr] of targets) {
    const rule = markupRules.find((r) => r && r.layout === layout && r.line_key === lineKey);
    if (!rule || rule.applies === false || !rule.formula) continue;
    const rateText = rateTextFrom(rule.formula);
    if (rateText === null) continue;
    const formula = `=${rateText}`;
    const key = `${sheet}!${addr}`;
    // A draft with a saved value owns that cell. Reopening Estimate Review must
    // not silently rewrite an estimator's already-priced bid just because the
    // admin markup table changed after the draft was created.
    if (Object.prototype.hasOwnProperty.call(cellValues, key)) continue;
    if (cellValues[key] !== formula) { cellValues[key] = formula; changed++; }
    if (HF && HF.ready) {
      try { HF.setCellValue(sheet, addr, formula); }
      catch (e) { console.warn("HF.setCellValue failed for", sheet, addr, e); }
    }
    if (sheet === activeSheet) touchedActiveSheet = true;
  }
  if (touchedActiveSheet) refreshActiveGridFromHF();
  return changed;
}

// Re-draw the active grid after a programmatic write, WITHOUT discarding its cache.
//
// This used to `delete sheetCache[activeSheet]` and re-run `showSheet`. On a base
// tab that was merely wasteful — the refetch returns the template's own cached
// values, which `renderSheet` then immediately overwrites from HF anyway. On a
// COPIED tab it was destructive: a copy has no server-side worksheet (addCopy
// builds its cache client-side from the source), so `/api/sheet/<copyId>` 404s
// and the tab renders "Failed to load <id>" with its cache gone.
//
// Copies only became reachable from here when the remodel-rate targets stopped
// being a fixed list of template sheets, so this is the same change's other half
// — found by driving a real browser, which is the only place it was visible.
//
// Every write that lands here is a formula, so `refreshDomFromHF` picks it up via
// its `userFormula` branch along with everything downstream of it. A caller that
// writes a PLAIN value would need the full re-render instead (which is why the
// autofill path below still does one).
function refreshActiveGridFromHF() {
  const data = sheetCache[activeSheet];
  if (!data) return;
  try { refreshDomFromHF(data, sheetGrid.querySelector(".xl-grid")); } catch {}
  try { updateTotalBarFromHF(); } catch {}
}

// Renders the picked pill from an already-built label string, rather than
// re-deriving city-vs-county from what's saved — the saved `county` string
// is the label verbatim, so restoring a prior pick just replays it as-is
// instead of guessing its shape back apart.
function renderCountyPill(label, remodelRate) {
  // "applied automatically" is true of the county table and false of a rate the estimator
  // typed, and this pill sits inches from a note that says "Typed in". Reads `state` rather
  // than taking a new argument because every caller would have to be taught to pass it,
  // and because a new callee inside this function would be unbound in the lifted copy the
  // harness runs.
  const remodelNote = remodelRate == null
    ? ""
    : state.remodel_rate_override != null
      ? ` — remodel tax <b>${(remodelRate * 100).toFixed(3)}%</b> (the % you typed)`
      : ` — remodel tax <b>${(remodelRate * 100).toFixed(3)}%</b> applied automatically`;
  countySelected.innerHTML = `
    <span class="county-pill">${escHtml(label)}${remodelNote}
      <span class="x" id="county-clear">×</span>
    </span>
  `;
  countyInput.value = "";
  countyResults.classList.remove("open");
  document.getElementById("county-clear").addEventListener("click", () => {
    // Falsy values, not `delete`. TW.setState does Object.assign(cur, partial) against a
    // blob freshly re-parsed from localStorage, so any key the partial LACKS keeps its
    // stored value -- `delete` emptied the pill on screen and left the county sitting in
    // the saved draft, which the next reload brought straight back. Cosmetic while the
    // county was only a label; now that effectiveRemodelRate() falls back to it, a county
    // that refuses to clear is a rate that refuses to clear. Empty string and null match
    // the shape polish-intake.js already writes for a cleared county. These four
    // assignments ARE the fix: the payload below names each of these keys and reads it
    // back off `state`, so clearing them here is what puts them in the save.
    state.county = "";
    state.county_tax_rate = null;
    state.county_remodel_rate = null;
    state.county_notes = "";
    countySelected.innerHTML = "";
    // Clearing the COUNTY does not clear a typed %. That figure came off the
    // state's site for this address; dropping the county is not a retraction of
    // it. With neither, the template's own placeholder comes back.
    applyRemodelRateOverride(effectiveRemodelRate());
    renderRemodelRateField();
    // Saved AFTER the revert, and carrying cell_values, for the reason pickCounty
    // records above its own save: `cellValues` is a COPY of state.cell_values
    // (:282), so spreading `...state` would carry the OLD map and leave the
    // cleared county's rate formula sitting in the draft. Generate before the next
    // reload and the workbook would bill a rate for a county that is gone.
    TW.setState({ ...state, county: state.county, county_tax_rate: state.county_tax_rate,
                  county_remodel_rate: state.county_remodel_rate,
                  county_notes: state.county_notes, cell_values: cellValues });
  });
}

function pickCounty(c) {
  const label = countyRowLabel(c);
  // Persist to state FIRST (token: {{county}} on the proposal step).
  //
  // ORDER IS LOAD-BEARING. effectiveRemodelRate() and renderRemodelRateField()
  // both read state, so writing the county after them resolves against the
  // PREVIOUS county -- on a first pick, against nothing -- and writes Kyle's 10%
  // placeholder into every rate cell while the pill overhead claims the real
  // rate is applied automatically. That is the exact defect PR #432/#433 exists
  // to kill, and it came straight back the moment this stopped being handed
  // c.remodel_rate directly. Caught by remodel-rate-harness.js on its first run.
  state.county = label;
  state.county_tax_rate = c.rate;
  state.county_remodel_rate = c.remodel_rate != null ? c.remodel_rate : null;
  state.county_notes = c.notes;
  // A new county means a new address, so it supersedes a % typed for the old
  // one -- and does so VISIBLY, because renderRemodelRateField repaints the box
  // with the county's own figure rather than leaving a stale number sitting in it.
  state.remodel_rate_override = null;
  renderCountyPill(label, effectiveRemodelRate());
  applyRemodelRateOverride(effectiveRemodelRate());
  renderRemodelRateField();
  // cell_values goes along now. Without it the formula writes above reached the
  // engine but not the draft, which is why a reload needed the self-heal further
  // down to re-apply them; carrying them makes the pick durable on its own.
  TW.setState({ ...state, county: state.county, county_tax_rate: state.county_tax_rate, county_remodel_rate: state.county_remodel_rate, county_notes: state.county_notes, remodel_rate_override: state.remodel_rate_override, cell_values: cellValues });
}

countyInput.addEventListener("input", e => renderCountyResults(e.target.value));
countyInput.addEventListener("focus", e => { if (e.target.value) renderCountyResults(e.target.value); });
countyInput.addEventListener("keydown", e => {
  const matches = countyResults._matches || [];
  if (!matches.length) return;
  if (e.key === "ArrowDown") {
    e.preventDefault();
    countyHighlight = Math.min(countyHighlight + 1, matches.length - 1);
  } else if (e.key === "ArrowUp") {
    e.preventDefault();
    countyHighlight = Math.max(countyHighlight - 1, 0);
  } else if (e.key === "Enter" && countyHighlight >= 0) {
    e.preventDefault();
    pickCounty(matches[countyHighlight]);
    return;
  } else if (e.key === "Escape") {
    countyResults.classList.remove("open");
    return;
  } else {
    return;
  }
  for (const row of countyResults.querySelectorAll(".county-row")) {
    row.classList.toggle("active", parseInt(row.dataset.idx, 10) === countyHighlight);
  }
});

document.addEventListener("click", e => {
  if (!countyInput.contains(e.target) && !countyResults.contains(e.target)) {
    countyResults.classList.remove("open");
  }
});

// Restore prior selection if user revisits. `state.county` is already the
// exact label a pick rendered (city "Overland Park, KS" or county "Johnson
// County, KS") — replay it verbatim instead of re-deriving name/kind from
// its shape, which a city label (no "County" substring) can't round-trip.
if (state.county) {
  renderCountyPill(state.county, effectiveRemodelRate());
}
// Self-heal drafts saved before the formula-cell fix: a prior pick only ever
// reached state.county_remodel_rate, never the actual B81/B75/B80 formula cell
// (see applyRemodelRateOverride above), so re-apply it now.
//
// Outside the state.county guard on purpose -- a typed % needs no county, and
// under that guard it would have been saved and then never applied. Skipped
// entirely when nothing is in force, so an untouched draft does not collect
// cell_values entries that only restate the template.
if (effectiveRemodelRate() != null) applyRemodelRateOverride(effectiveRemodelRate());
renderRemodelRateField();

const _rateBox = document.getElementById("remodel-rate");
if (_rateBox) {
  _rateBox.addEventListener("change", commitRemodelRate);
  _rateBox.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();                 // Enter in a toolbar box would submit
    commitRemodelRate();
  });
}

loadCounties();

// Autofill button — calls Claude via the backend, applies inferred cell
// values to the estimate grid + stashes narrative for the proposal.
// Shows a sticky banner with the full breakdown so the estimator can
// verify what the AI did instead of guessing from a 2-second flash.
function showAutofillBanner(html, kind /* "success" | "error" */) {
  let b = document.getElementById("autofill-banner");
  if (!b) {
    b = document.createElement("div");
    b.id = "autofill-banner";
    b.style.cssText = "position:fixed;top:62px;right:16px;max-width:340px;" +
      "background:white;border:1px solid var(--xl-border);" +
      "border-left:4px solid #16a34a;padding:10px 14px;font-size:12px;" +
      "z-index:90;box-shadow:0 4px 14px rgba(0,0,0,0.12);border-radius:6px;";
    document.body.appendChild(b);
  }
  b.style.borderLeftColor = kind === "error" ? "#dc2626" : "#16a34a";
  b.innerHTML = html;
  const _closeBtn = document.createElement("button");
  _closeBtn.type = "button";
  _closeBtn.textContent = "×";
  _closeBtn.style.cssText = "float:right;border:none;background:none;cursor:pointer;font-size:14px;color:#666;margin:-2px -4px 0 6px;";
  _closeBtn.addEventListener("click", () => b.remove());
  b.appendChild(_closeBtn);
}

async function callAutofillEndpoint(payload, attempt = 1) {
  // claude -p occasionally returns slowly / non-JSON; quietly retry once
  // before surfacing failure. `X-Project-Id` (the draft id) is the per-project
  // bucket the server's rate limit counts against (max 3 / 5 min per project).
  const r = await fetch("/api/autofill", {
    method: "POST",
    // authHeaders() carries Content-Type + Authorization (Bearer) + X-Project-Id
    // (the draft id, the per-project rate-limit bucket). Without the Bearer the
    // gate 401s the paid endpoint.
    headers: TW.authHeaders({ "X-Project-Id": TW.getDraftId() || "no-draft" }),
    body: JSON.stringify(payload),
  });
  const text = await r.text();
  try {
    return JSON.parse(text);   // includes 429 bodies — they're valid JSON, no retry
  } catch (err) {
    if (attempt < 2) {
      console.warn("Autofill response wasn't JSON, retrying once…", text.slice(0,120));
      return callAutofillEndpoint(payload, attempt + 1);
    }
    throw new Error("Autofill timed out twice. Try once more or fill manually.");
  }
}

document.getElementById("autofill-btn").addEventListener("click", async (e) => {
  const btn = e.target;
  const orig = btn.textContent;
  btn.disabled = true;
  btn.textContent = "Thinking…";
  try {
    const j = await callAutofillEndpoint({
      project_name: state.project_name,
      address:      state.address,
      city_state:   state.city_state,
      // Intake renamed its textarea to contact_notes, so `notes` has been empty
      // since — autofill was reading name+address only. Lead-created drafts write
      // the raw email into `notes`, so keep both.
      notes:        state.notes || state.contact_notes || "",
    });
    if (j.ok && j.cell_values) {
      const FLAG_LABELS = {
        "Epoxy!B4":"Local",   "Epoxy!D5":"Prevailing Wage",
        "Epoxy!B6":"Taxable", "Epoxy!D6":"Remodel",  "Epoxy!B9":"Drawings dated",
        "Epoxy!B10":"New/Reno",
      };
      // DRAWINGS DATED REACHES THE PROPOSAL TOO. The AI writes it to Epoxy!B9 below, but the GC
      // proposal's spec line reads the intake's own `drawings_dated`, so an intake left blank would
      // print Kyle's placeholder date while the sheet shows the AI's. Filled into the intake ONLY
      // when the estimator left it blank -- a date they typed is theirs and wins. M/D/YY or ISO.
      try {
        const aiDate = String(j.cell_values["Epoxy!B9"] == null ? "" : j.cell_values["Epoxy!B9"]).trim();
        const live = (TW.getState() || {}).drawings_dated;
        if (aiDate && !(live && String(live).trim())) {
          let iso = "";
          const us = /^(\d{1,2})\/(\d{1,2})\/(\d{2}|\d{4})$/.exec(aiDate);
          const isoM = /^(\d{4})-(\d{2})-(\d{2})$/.exec(aiDate);
          if (us) {
            const yr = us[3].length === 2 ? "20" + us[3] : us[3];
            iso = yr + "-" + us[1].padStart(2, "0") + "-" + us[2].padStart(2, "0");
          } else if (isoM) {
            iso = aiDate;
          }
          if (iso) TW.setState({ drawings_dated: iso });
        }
      } catch (e) { /* a draft that cannot be written keeps the sheet's value only */ }
      // THE CONTACT'S COMPANY (#1030) fills the intake's Company box, which Potential BD Contacts reads.
      // The server keeps it only when the notes name the company outright (main._company_named_in), and
      // it is written ONLY when the box is blank: a company the estimator typed is theirs and wins.
      let filledCompany = "";
      try {
        const aiCompany = String(j.cell_values.contact_company == null ? "" : j.cell_values.contact_company).trim();
        const liveCompany = (TW.getState() || {}).contact_company;
        if (aiCompany && !(liveCompany && String(liveCompany).trim())) {
          TW.setState({ contact_company: aiCompany });
          // The page's own copy too: the proposal-text save below spreads `state`, which still holds the
          // blank box from when the page loaded, and would put it back over this.
          state.contact_company = aiCompany;
          filledCompany = aiCompany;
        }
      } catch (e) { /* a draft that cannot be written keeps its Company box as it was */ }
      const narrativeKeys = ["system_name","texture","scope_notes","schedule_notes","exclusions"];
      const carriedNarrative = {};
      const filledFlags = [];
      // The AI's Taxable? / Remodel Tax? answers, held back from Epoxy's own cells on a split
      // draft -- they are the BASE bid's (applyAutofillJobFlags below), and Epoxy may be an option.
      const aiFlags = {};
      let n = 0;
      for (const k of Object.keys(j.cell_values)) {
        const v = j.cell_values[k];
        if (v == null) continue;
        // An answer that still carries Hard Bid? (an older reply, or a model that sends it
        // anyway) is ignored: not written, not counted, not on the banner.
        if (k.includes("!") && isHardBidFlagCell(k.split("!")[0], k.split("!")[1])) continue;
        const aiFlag = (k.includes("!") && state.tax_flags_per_sheet)
          ? jobFlagKindFor(k.split("!")[0], k.split("!")[1]) : null;
        if (aiFlag) {
          aiFlags[aiFlag] = v;
          if (FLAG_LABELS[k]) filledFlags.push(`${escHtml(FLAG_LABELS[k])}: <b>${escHtml(v)}</b>`);
          n++;
        } else if (k.includes("!")) {
          cellValues[k] = v;
          // Also push the value into the live HF engine so downstream
          // formulas pick it up immediately. Without this the change
          // only shows up after a sheet reload + cellValues replay.
          const [sheet, addr] = k.split("!");
          if (sheet && addr) {
            try { HF.setCellValue(sheet, addr, v); }
            catch (e) { console.warn("HF.setCellValue failed for", k, v, e); }
          }
          // The value is the AI's answer, so it is escaped before it joins the banner's markup.
          if (FLAG_LABELS[k]) filledFlags.push(`${escHtml(FLAG_LABELS[k])}: <b>${escHtml(v)}</b>`);
          n++;
        } else if (narrativeKeys.includes(k)) {
          carriedNarrative[k] = v;
          n++;
        }
      }
      // The AI writes all seven flags to hardcoded `Epoxy!…` keys whatever the work
      // type, so on a gyp or polish bid its Taxable answer would land on a sheet that
      // bid is not priced from. Put the two tax answers on the base sheet(s) before
      // anything re-renders off them.
      applyAutofillJobFlags(aiFlags);
      if (Object.keys(carriedNarrative).length) {
        Object.assign(state, carriedNarrative);
        TW.setState({ ...state, ...carriedNarrative });
        if (carriedNarrative.system_name && !sysNameInput.value) {
          sysNameInput.value = carriedNarrative.system_name;
        }
        if (carriedNarrative.texture && !texInput.value) {
          texInput.value = carriedNarrative.texture;
        }
      }
      // Persistent banner showing exactly what got filled.
      const missingFlags = Object.keys(FLAG_LABELS)
        .filter(k => !(k in j.cell_values) || j.cell_values[k] == null)
        .map(k => FLAG_LABELS[k]);
      const narrFilled = Object.keys(carriedNarrative);
      const html =
        `<div style="font-weight:700;color:#0f5132;margin-bottom:4px;">${icon("check", 13)} Autofilled ${n} value${n===1?"":"s"}</div>` +
        `<div style="margin:4px 0;"><b>Flags:</b><br>${filledFlags.join("<br>")}</div>` +
        (narrFilled.length ? `<div style="margin:4px 0;"><b>Proposal text:</b><br>${narrFilled.map(escHtml).join(", ")}</div>` : "") +
        (filledCompany ? `<div><b>Company:</b> ${escHtml(filledCompany)}</div>` : "") +
        (missingFlags.length ? `<div style="margin-top:6px;color:#a16207;"><b>AI skipped:</b> ${missingFlags.map(escHtml).join(", ")}<br><span style="font-size:11px;">(re-click Autofill to retry, or edit manually)</span></div>` : "");
      showAutofillBanner(html, "success");
      btn.innerHTML = icon("check", 13) + ` Filled ${n}`;
      if (activeSheet) {
        delete sheetCache[activeSheet];
        await showSheet(activeSheet);
      }
    } else {
      btn.textContent = "Unavailable";
      showAutofillBanner(`<b>Autofill unavailable.</b><br>${escHtml(j.error) || "Check that the backend's claude CLI is reachable."}`, "error");
    }
  } catch (err) {
    btn.textContent = "Failed";
    showAutofillBanner(`<b>Autofill failed.</b><br>${escHtml(err.message || err)}`, "error");
  } finally {
    setTimeout(() => { btn.disabled = false; btn.textContent = orig; }, 3000);
  }
});

// Snapshot the audit-grade HF-computed lump sums into state so the
// Proposal Review can use the workbook's exact values instead of the
// rough Python approximation. Work-type-aware — Polish-only job
// snapshots only the Polish lump; Combo snapshots both.
function snapshotLumpSumsToState() {
  if (!HF.ready) return;
  const wt = (state.work_type || "epoxy").toLowerCase();
  const num = (s, a) => {
    const v = HF.getValue(s, a);
    return typeof v === "number" ? v : 0;
  };
  const epoxyLump  = num("Epoxy",  totalCellsFor("Epoxy").total);   // D88
  const polishLump = num("Polish", totalCellsFor("Polish").total);  // D82
  // Base bid = the estimator's designated tab (state.base_tab_id) or, when unset,
  // today's derivation (base-kind epoxy tab, or the gyp base on gyp jobs). A
  // designated base drives the proposal's Total Lump Sum + itemized taxes from
  // THAT tab's cells; with no designation we keep the work_type behavior
  // (combo = Epoxy + Polish sum; gyp = the single gyp base tab's col-E totals).
  const baseTab   = resolveBaseTab();
  const baseCells = baseTab ? totalCellsFor(baseTab.id) : TOTAL_CELLS.Epoxy;
  const baseTotal = baseTab ? num(baseTab.id, baseCells.total) : 0;
  // THE SHEET'S TWO TAX ANSWERS, per tab, for the proposal (Hanz, 2026-09-25: "Remodel Tax should
  // be triggered by remodel tax in the estimate form. Taxable is where base bid and other options
  // are taxable or not."). Read off each tab's OWN flag cells — through its layout and its
  // structural edits, exactly as the tax cells themselves read them (jobFlagAddrFor / txAddr), so
  // a copy answers for itself. The same comparisons the sheet makes: sales tax is charged unless
  // Taxable? says "no" (=IF($B$6="no",0,…)), remodel tax only when Remodel Tax? says "yes"
  // (=IF(D6="yes",…)). A tab with no flag block answers nothing and the proposal falls back to its
  // tax figures.
  const taxFlagsFor = (id) => {
    let layout;
    try { layout = layoutIdFor(id); } catch (e) { return {}; }
    if (JOB_FLAG_LAYOUTS.indexOf(layout) < 0) return {};
    const read = (flag) => {
      const a = txAddr(id, jobFlagAddrFor(layout, flag));
      if (!a) return null;
      const v = HF.getValue(id, a);
      return v == null ? "" : String(v).trim().toLowerCase();
    };
    const tx = read("taxable"), rm = read("remodel");
    const out = {};
    if (tx !== null) out.taxable = tx !== "no";
    if (rm !== null) out.remodel_on = rm === "yes";
    return out;
  };
  const gypLump   = (wt === "gyp" && baseTab) ? num(baseTab.id, baseCells.total) : 0;
  state.hf_lump_sums = {
    epoxy:    epoxyLump,
    polish:   polishLump,
    combined: epoxyLump + polishLump,
    gyp:      gypLump,
  };

  if (wt === "gyp") {
    // Gyp: one base tab, column-E totals, no combo. Always drive off the resolved
    // gyp base (resolveBaseTab picks Gyp (USG 1-8") when nothing is designated).
    const gid    = baseTab ? baseTab.id : GYP_BASE;
    const gCells = baseTab ? baseCells : TOTAL_CELLS.Gyp;
    state.proposal_lump_sum    = num(gid, gCells.total);
    state.proposal_sales_tax   = num(gid, gCells.sales_tax);
    state.proposal_remodel_tax = num(gid, gCells.remodel);
    const f = taxFlagsFor(gid);
    state.proposal_taxable = f.taxable; state.proposal_remodel_on = f.remodel_on;
  } else if (state.base_tab_id && baseTab) {
    state.proposal_lump_sum    = baseTotal;
    state.proposal_sales_tax   = num(baseTab.id, baseCells.sales_tax);
    state.proposal_remodel_tax = num(baseTab.id, baseCells.remodel);
    const f = taxFlagsFor(baseTab.id);
    state.proposal_taxable = f.taxable; state.proposal_remodel_on = f.remodel_on;
  } else {
    // Fallback (no explicit base): the single number the proposal shows, given
    // work_type; sheet's OWN sales tax (D80/D74) + remodel tax (D81/D75) so the
    // itemized breakdown matches the Total Lump Sum. Combo sums both.
    state.proposal_lump_sum =
      wt === "epoxy"  ? epoxyLump :
      wt === "polish" ? polishLump :
                        epoxyLump + polishLump;
    const pick = (e, p) => wt === "epoxy" ? e : wt === "polish" ? p : e + p;
    state.proposal_sales_tax = pick(num("Epoxy", totalCellsFor("Epoxy").sales_tax),
                                    num("Polish", totalCellsFor("Polish").sales_tax));
    state.proposal_remodel_tax = pick(num("Epoxy", totalCellsFor("Epoxy").remodel),
                                      num("Polish", totalCellsFor("Polish").remodel));
    // A combined base is taxed if either sheet is.
    const fe = taxFlagsFor("Epoxy"), fp = taxFlagsFor("Polish");
    const either = (a, b) => (a === undefined && b === undefined) ? undefined : (a === true || b === true);
    const f = wt === "epoxy" ? fe : wt === "polish" ? fp
      : { taxable: either(fe.taxable, fp.taxable), remodel_on: either(fe.remodel_on, fp.remodel_on) };
    state.proposal_taxable = f.taxable; state.proposal_remodel_on = f.remodel_on;
  }

  // Cost side + crew budget for the Project Info Sheet (its B58 / I58). Follows
  // the same tab the lump sum came from, so the hand-off describes the bid the
  // customer was actually given. Combo with no designated base sums both tabs,
  // matching how proposal_lump_sum is derived just above.
  const costAt = (id) => {
    const c = totalCellsFor(id);
    return { costs: num(id, c.costs), mh: num(id, c.man_hours) };
  };
  let _cs;
  if (wt === "gyp" || (state.base_tab_id && baseTab)) {
    _cs = costAt(baseTab ? baseTab.id : GYP_BASE);
  } else if (wt === "combo") {
    const e = costAt("Epoxy"), p = costAt("Polish");
    _cs = { costs: e.costs + p.costs, mh: e.mh + p.mh };
  } else {
    _cs = costAt(wt === "polish" ? "Polish" : "Epoxy");
  }
  state.cost_snapshot = { costs: _cs.costs || 0, man_hours: Math.round(_cs.mh || 0) };

  // Per-phase surcharge ("Add for additional phase" cell) — INFORMATIONAL: it
  // drives the proposal NOTES bullet only, never the bid total. Read the base
  // tab's phase cell (Epoxy!C91 / Polish!C85), guarded to tabs whose underlying
  // layout is actually Epoxy/Polish — Seal/Gyp/Leveling reuse those coords by
  // role fallback but have different layouts, so they must NOT read the phase
  // cell. 0 (unset / guarded out / row deleted) → proposal defaults to $4,500.
  const phaseAt = (id) => {
    const role = roleFor(id);
    if (role === "polish" ? layoutIdFor(id) !== "Polish" : layoutIdFor(id) !== "Epoxy") return 0;
    const t = txAddr(id, (role === "polish" ? TOTAL_CELLS.Polish : TOTAL_CELLS.Epoxy).phase);
    if (!t) return 0;
    const v = HF.getValue(id, t);
    const n = typeof v === "number" ? v : parseFloat(String(v == null ? "" : v).replace(/[$,]/g, ""));
    return isFinite(n) ? n : 0;
  };
  // Gyp is mobilization-based — it has NO phase cell, so phase_price stays 0
  // (the gyp notes use a "$8,600 / $10,800 per mobilization" bullet instead).
  let _phase = (state.base_tab_id && baseTab && wt !== "gyp") ? phaseAt(baseTab.id) : 0;
  if (!_phase && wt !== "gyp") _phase = phaseAt(wt === "polish" ? "Polish" : "Epoxy");
  state.phase_price = _phase || 0;

  // Priced options: the estimator EXPLICITLY marks OTHER priced tabs as options
  // (state.tab_opts[id].is_option) and toggles show + price_mode ("total" | "deduct").
  // state.rooms = base first, then each SHOWN option; the proposal renders the base
  // via {{#single_bid}} and each option as a "$total – … as described above" line or
  // a "($savings) – Deduct VE for … in lieu of <base>" line. No shown option ⇒ [].
  const baseDesc = baseTab ? deriveSystemNameFor(baseTab.id) : "";
  const shownBase = state.proposal_lump_sum;   // the base bid the proposal actually displays
  const mkRoom = (t, isBase) => {
    const c = totalCellsFor(t.id);
    const total = isBase ? shownBase : num(t.id, c.total);
    const o = state.tab_opts[t.id] || {};
    const desc = deriveSystemNameFor(t.id) || labelFor(t.id);
    // The option's own words (tab_opts[id].desc, typed in the Proposal step's sidebar): see
    // proposal-review.js's mkRoom, which this mirrors.
    const custom = isBase ? "" : String(o.desc || "").replace(/\s+/g, " ").trim().slice(0, 400);
    // The option's OWN tab's tax answers; the base row carries the base's.
    const f = isBase ? { taxable: state.proposal_taxable, remodel_on: state.proposal_remodel_on }
                     : taxFlagsFor(t.id);
    return {
      id: t.id, name: labelFor(t.id), is_base: !!isBase,
      bid: Object.assign({ total, sales_tax: num(t.id, c.sales_tax), remodel: num(t.id, c.remodel) },
                         typeof f.taxable === "boolean" ? { taxable: f.taxable } : {},
                         typeof f.remodel_on === "boolean" ? { remodel_on: f.remodel_on } : {}),
      base_total: shownBase,
      deduct_amount: shownBase - total,       // savings vs the shown base; <=0 ⇒ backend falls back to total
      price_mode: isBase ? "total" : (o.price_mode === "deduct" ? "deduct" : "total"),
      show: isBase ? true : (o.show !== false),
      system_desc: custom || desc,
      option_desc: custom || desc,
      custom_desc: custom,
      base_desc: baseDesc,
      show_system: o.show_system !== undefined ? o.show_system : true,
      show_diff:   o.show_diff   !== undefined ? o.show_diff   : false,
      notes_auto: deriveNotes(t.id),
      notes_manual: (state.tab_notes[t.id] || []),
    };
  };
  const optionTabs = pricedTabs().filter(t =>
    (!baseTab || t.id !== baseTab.id) &&
    state.tab_opts[t.id] && state.tab_opts[t.id].is_option &&
    state.tab_opts[t.id].show !== false &&
    // A sheet inside the combined base bid is not also an option against it. Without this,
    // ticking "add as option" on Polish in a combo put Polish in the base sum AND listed it as
    // an extra, so the proposal quoted the same work twice. It only ever looked harmless because
    // the Proposal screen rebuilds rooms on load and dropped it there (that screen has had this
    // guard since it shipped — see proposal-review.js's optionTabs).
    !isInCombinedBase(t));
  const shownOptions = optionTabs.map(t => mkRoom(t, false)).filter(o => o.bid.total > 0);
  state.rooms = (shownOptions.length && baseTab) ? [mkRoom(baseTab, true), ...shownOptions] : [];

  // Full per-tab pricing snapshot so the Proposal Review sidebar can switch the
  // base / toggle options WITHOUT the sheet engine (proposal-review's rebuildPricing
  // mirrors this). Every priced tab, not just the shown options. `sf`/`sys_names`
  // carry the tab's own Area inputs so the proposal's Area line can follow the
  // resolved BASE tab (see state.sheet_area below).
  // A tab whose layout cannot be read has no phase cell (taxFlagsFor guards the same read), not a broken snapshot.
  const tabPhase = (id) => { try { return phaseAt(id); } catch (e) { return 0; } };
  state.priced_tabs = pricedTabs().map(t => {
    const c = totalCellsFor(t.id);
    return Object.assign({
      id: t.id, name: labelFor(t.id), role: t.role, kind: t.kind,
      total: num(t.id, c.total), sales_tax: num(t.id, c.sales_tax), remodel: num(t.id, c.remodel),
      system_desc: deriveSystemNameFor(t.id), notes_auto: deriveNotes(t.id),
      sf: sfFieldsFor(t.id),
      sys_names: roleFor(t.id) === "polish" || roleFor(t.id) === "gyp" ? [] : sysNamesFor(t.id),
      // Where this tab's own Taxable? / Remodel Tax? live, so the intake's two switches can set
      // the BASE's answer on a split draft (index.js splitFlagCells).
      flag_cells: jobFlagCellsFor(t.id),
      // The tab's own phase surcharge and cost side, so a proposal the server makes of THIS tab (Create Multiple
      // Proposals: drafts._child_money) carries its phase_price and cost_snapshot, not the base's.
      phase: tabPhase(t.id), costs: costAt(t.id).costs, man_hours: costAt(t.id).mh,
    }, taxFlagsFor(t.id));   // {taxable, remodel_on}: the Proposal step's rebuildPricing reads them
  });
  // Area (SF / cove LF) for the proposal, sourced from the BASE tab(s) ONLY —
  // options never contribute. Mirrors the lump-sum base resolution above
  // (explicit base → that tab; else work_type default; combo = epoxy+polish
  // base-kind tabs). proposal-review.js:rebuildPricing recomputes this the same
  // way so a base switch there re-aggregates without the sheet engine.
  const _baseKindId = (role) => {
    const t = tabs.find(x => x.role === role && x.kind === "base") || tabs.find(x => x.role === role);
    return t ? t.id : null;
  };
  let _areaBaseIds;
  if (state.base_tab_id && baseTab) _areaBaseIds = [baseTab.id];
  else if (wt === "gyp")           _areaBaseIds = [baseTab ? baseTab.id : GYP_BASE];
  else if (wt === "polish")        _areaBaseIds = [_baseKindId("polish")];
  else if (wt === "combo")         _areaBaseIds = [_baseKindId("epoxy"), _baseKindId("polish")];
  else                             _areaBaseIds = [_baseKindId("epoxy")];
  state.sheet_area = baseAreaFrom(state.priced_tabs, _areaBaseIds);

  // The Reference Bid engine + Alternate system were removed; the proposal now
  // uses the sheet totals above. Null the engine/alternate results so a resumed
  // older draft can't leak a stale figure into the options doc (config kept).
  state.computed_bid = null;
  state.alternate_computed_bid = null;
}

function persistTabState() {
  snapshotLumpSumsToState();
  TW.setState({ ...state, cell_values: cellValues, rooms: state.rooms,
                tab_copies: state.tab_copies, tab_labels: state.tab_labels,
                tab_notes: state.tab_notes, tab_order: state.tab_order,
                tab_opts: state.tab_opts, lock_overrides: state.lock_overrides });
}
document.getElementById("back-btn").addEventListener("click", () => {
  persistTabState();
  window.location.assign(TW.withDraft("/?edit=1"));   // back to intake for the current draft (home is Projects)
});
// Continue goes to 3 · Generate Files (Hanz, 2026-10-28), which builds every proposal's files from
// the estimate as it stands, then leads on to the Proposal step.
document.getElementById("continue-btn").addEventListener("click", () => {
  persistTabState();
  window.location.assign(TW.withDraft("/generate.html"));
});
// EVERY STEP PILL LEAVES WITH THE EDIT THE GRID IS STILL HOLDING. A cell edit lives in `cellValues`
// and HyperFormula until the grid's `change` listener runs persistTabState 300ms later (`_cbTimer`),
// and `change` only fires as the cell loses focus — which clicking a pill does, a moment before the
// page is torn down. So "edit the price, click 4 · Files" left with the edit in neither the draft nor
// the totals the Proposal step prices from, and the Files page built the old price. Delegated,
// because the header folds the pills into itself (auth.js); the click still navigates as the link
// says.
//
// ONLY THAT PENDING SAVE, run now instead of 300ms from now. persistTabState writes the page's
// whole load-time snapshot, and a page opened before a colleague revised the project holds an
// older one: a pill click with no edit waiting must write nothing, exactly as it did before this
// listener existed, or merely walking through this step would put that old copy back over theirs.
document.addEventListener("click", (e) => {
  const pill = e.target && e.target.closest ? e.target.closest(".progress a.step[href]") : null;
  if (!pill || !_cbTimer) return;
  clearTimeout(_cbTimer); _cbTimer = null;
  try { persistTabState(); } catch {}
});

// ── System-name helpers (live reads off the grid / HF for the auto System Name) ──
const _cbNum = x => { const n = parseFloat(String(x).replace(/[$,]/g, "")); return isNaN(n) ? 0 : n; };
const _cbFmt = n => "$" + Number(n || 0).toLocaleString(undefined, { maximumFractionDigits: 0 });
let _cbTimer = null;
let VALID_SYSTEMS = new Set();
// Read a cell's LIVE value from the grid DOM (reflects autofill + the user's
// dropdown pick), falling back to the saved-edit map. cellValues only holds
// cells the user actually changed, so the DOM is the source of truth here.
const _cbCell = a => {
  const el = document.querySelector(`[data-cell-addr="${a}"]`);
  return (el && el.value != null && el.value !== "") ? el.value : (cellValues[a] ?? "");
};
// Dropdown header placeholders ("System 1 Options", "Cove 1 Options", "Walls…")
// are not real selections — only count a system the recipe set actually knows.
const _cbRealSystem = n => VALID_SYSTEMS.has(n);
const _cbRealCove = o => /^(Epoxy|WR)\s+\d/.test(o || "");

// Build "System Name" from the live System 1/2 picks (Epoxy!A22 / A26) plus the
// Polished Concrete option on combos, e.g. "Treadwell MACRO Flake Single
// Broadcast & Polished Concrete". Empty until a real system is picked.
function deriveSystemName() {
  // Gyp jobs name the system from the gyp base tab's B16 (e.g. 'N12 1/8"'),
  // not the Epoxy system dropdowns.
  if ((state.work_type || "epoxy").toLowerCase() === "gyp") {
    const b = resolveBaseTab();
    return b ? deriveSystemNameFor(b.id) : "";
  }
  const names = [];
  ["Epoxy!A22", "Epoxy!A26"].forEach(a => {
    const v = _cbCell(a);
    if (_cbRealSystem(v) && !names.includes(v)) names.push(v);
  });
  const psf = _cbNum(_cbCell("Polish!E18")) || _cbNum(state.polish_sf);
  if (psf > 0 && !names.includes("Polished Concrete")) names.push("Polished Concrete");
  return names.length ? "Treadwell " + names.join(" & ") : "";
}
// Per-tab system name — each room/copy can pick its own system. Reads the tab's
// OWN A22/A26 dropdown picks from HF (resolves for non-active tabs too).
function deriveSystemNameFor(id) {
  // A seal tab has no system-name cell at all — the epoxy layout's A22/A26 are empty on both Seal
  // sheets — so without this the description falls back to `labelFor(id)` and the customer's
  // proposal reads "Seal", the internal worksheet name. Worse, if it came through blank the
  // backend falls back to `_flooring_noun(work_type)`, keyed on the JOB's type, so a seal option
  // on an epoxy job would print "Epoxy flooring".
  //
  // SEAL_SYSTEM_NAME is the same wording the backend already uses for sealer work
  // (main.py's `"sealer": "Sealed Concrete"`), pinned by test_seal_option.py so the two cannot
  // drift into describing one job two ways.
  const _layoutName = LAYOUT_SYSTEM_NAME[layoutIdFor(id)];
  if (_layoutName) return _layoutName;
  // Gyp layouts hold the system name in B16 (e.g. 'N12 1/8"'); fall back to the
  // tab label when the cell is blank.
  if (roleFor(id) === "gyp") {
    const a = txAddr(id, "B16");
    const v = a ? HF.getValue(id, a) : "";
    const s = (typeof v === "string") ? v.trim() : (typeof v === "number" ? String(v) : "");
    return s || labelFor(id);
  }
  const names = [];
  for (const a0 of ["A22", "A26"]) {
    const a = txAddr(id, a0);            // template coords follow row/col edits
    if (!a) continue;
    const v = HF.getValue(id, a);
    const s = (typeof v === "string") ? v.trim() : "";
    if (s && _cbRealSystem(s) && !names.includes(s)) names.push(s);
  }
  return names.length ? "Treadwell " + names.join(" & ") : "";
}
// Push the derived name into the field unless the user has typed their own.
function refreshSystemName() {
  if (systemNameDirty) return;
  const derived = deriveSystemName();
  if (!derived || sysNameInput.value === derived) return;
  sysNameInput.value = derived;
  pushSysTextureToState();
}

// ── Proposal price lines (options / unit prices; display-only) ──────────
let PRICE_LINES = Array.isArray(state.price_lines) ? state.price_lines.slice() : [];
function getPriceLines() {
  return PRICE_LINES
    .map(p => ({ label: (p.label || "").trim(), amount: _cbNum(p.amount) }))
    .filter(p => p.label && p.amount);
}
function persistPriceLines() { state.price_lines = PRICE_LINES; TW.setState({ ...state, price_lines: PRICE_LINES }); }
function renderPriceLines() {
  const wrap = document.getElementById("cb-pricelines");
  if (!wrap) return;
  document.getElementById("cb-pricelines-head").style.display = PRICE_LINES.length ? "grid" : "none";
  wrap.innerHTML = "";
  PRICE_LINES.forEach((p, i) => {
    const row = document.createElement("div");
    row.style.cssText = "display:grid;grid-template-columns:1fr 120px 28px;gap:6px;align-items:center;margin-bottom:4px;";
    row.innerHTML =
      `<input type="text" data-k="label" placeholder="e.g. Onsite mockup" value="${escHtml(p.label || "")}" style="font-size:12.5px;padding:3px 6px;">
       <input type="number" data-k="amount" placeholder="0" value="${escHtml(p.amount ?? "")}" style="font-size:12.5px;padding:3px 6px;text-align:right;">
       <button type="button" data-act="rm" title="Remove" style="cursor:pointer;border:none;background:none;color:var(--treadwell-red,#c0392b);font-size:15px;">×</button>`;
    row.querySelectorAll("input").forEach(inp => inp.addEventListener("input", () => {
      PRICE_LINES[i][inp.dataset.k] = inp.value; persistPriceLines();
    }));
    row.querySelector('[data-act="rm"]').addEventListener("click", () => {
      PRICE_LINES.splice(i, 1);
      // Manual PRICE display overrides are positional (state.price_overrides.manual
      // indexed by price-line position). Splice in tandem so the deletion doesn't
      // shift a later line's override onto the wrong line in the customer proposal.
      const _mo = state.price_overrides && state.price_overrides.manual;
      if (Array.isArray(_mo) && i < _mo.length) _mo.splice(i, 1);
      // The whole-line and typed-line entries are positional too ("manual:<i>"): the removed
      // line's go, and every later line's move up one with its line.
      reKeyPriceLineOverrides(k => {
        const m = /^manual:(\d+)$/.exec(k);
        if (!m) return k;
        const n = Number(m[1]);
        return n === i ? null : n > i ? "manual:" + (n - 1) : k;
      });
      persistPriceLines(); renderPriceLines();
    });
    wrap.appendChild(row);
  });
}
document.getElementById("cb-add-priceline").addEventListener("click", () => {
  PRICE_LINES.push({ label: "", amount: "" });
  persistPriceLines(); renderPriceLines();
  const inputs = document.querySelectorAll("#cb-pricelines input[data-k='label']");
  if (inputs.length) inputs[inputs.length - 1].focus();
});

// Recompute the System Name + refresh the base-bid picker / option totals when
// any grid selection or SF changes (debounced). No engine round-trip anymore —
// the proposal uses the sheet's own Total Lump Sum.
//
// persistTabState() re-snapshots the sheet's live totals into state.priced_tabs /
// proposal_lump_sum — the ONLY source the Proposal screen reads for the Base Bid.
// Without this, a cell edit updated the grid + picker but NOT that snapshot, so
// the base bid only refreshed when the estimator clicked Back/Continue (or a
// lock/structural edit fired persistTabState). Navigating to the proposal any
// other way (step nav, browser back/forward) showed a stale base bid until a
// manual page refresh. Re-snapshotting on every settled edit keeps the proposal's
// base bid in lockstep with the sheet across every navigation path.
document.getElementById("sheet-grid").addEventListener("change", () => {
  if (_bulkWrite) return;   // bulk paste/clear coalesces into one _afterBulkWrite pass
  refreshSystemName();
  clearTimeout(_cbTimer);
  _cbTimer = setTimeout(() => { _cbTimer = null; renderBidOptions(); persistTabState(); }, 300);
});

init();

// Load the recipe-known system names so the base-bid picker + System Name only
// count real picks. Wait for the auth token first (gated endpoint) + send it,
// else it 401s and VALID_SYSTEMS stays empty.
(window.TWAuth && window.TWAuth.ready ? window.TWAuth.ready : Promise.resolve())
  .then(() => fetch(TW.absoluteUrl("/api/pricing/systems"), { headers: TW.authHeaders() }))
  .then(r => r.json())
  .then(d => { const list = (d.systems || d.epoxy || []); list.forEach(n => VALID_SYSTEMS.add(n)); })
  .catch(() => {})
  .finally(() => setTimeout(() => {
    renderPriceLines();
    refreshSystemName();
    renderBidOptions();
  }, 1200));

