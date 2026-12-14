// Project Analytics: the three tabs, and the Plan vs Actual list (#780).
// Externalized (no inline scripts; CSP). Do not add inline handlers.
//
// THE TABS. [Plan vs Actual] [Schedule] [Foremen]. Plan vs Actual is the default; the address
// "#schedule" opens the Schedule, which is the calendar drawn by js/project-calendar.js, unchanged
// except that its old 60-day side list of Deadlines is gone, and "#foremen" the Foremen tab (#952,
// js/foremen.js), which this script hands every response it takes (window.TWForemen).
//
// WHAT THE SERVER HAS ALREADY DONE (GET /api/project-analytics, backend/plan_vs_actual.py). It
// reads a year of the Treadwell Projects calendar, groups it into Projects (Punches with their
// jobs), keeps the ones in its window (`window_days` either side of today) and works out each one's calendar side: Deadline,
// Workdays left, Budgeted workdays, the Budgeted crew size and Budgeted hours, all up to
// yesterday in Central. This page only lays the rows out, filters them (the search box and the
// filters below) and splits them into pages.
//
// THE RAKEN SIDE (#782) is the server's last "Refresh now" read of Raken's time cards, set beside
// each row: Actual workdays, Actual crew size, Actual hours, and the row's statuses (Behind,
// Not linked) as chips; the Raken projects with recent hours and no job in the list get their own
// section; the read's "as of" time is shown in Central, and when Raken cannot be read the server's
// one plain sentence goes in the notice. A GET never reads Raken; "Refresh now" does.
//
// THE BUDGET PAIR (#783): Projected total hours against the Budget, with Over/under signed
// ("+12 h", "−130 h"). The Budget (#877) is the job's own, from its estimate in the tool, or
// from the estimate workbook in its Dropbox folder (#879). ONE BUDGET BAR, LABELED (Hanz,
// 2026-12-05): under a job's Projected total hours, when it has a Budget and Actual hours,
// the budget is the track, Actual hours the fill (red past the budget line), a mark where the
// projection ends, and "465 of 808 h budget used · 58%" under it (P.budgetBar); nothing else is written
// there, and Actual hours have no bar. The Projected cell itself shows where the budget came from
// (P.budgetSource) in the headings' label box, on hover, focus or tap. The job detail's Hours pair
// keeps its small bar, the plan a tick and Raken the fill. Widths are set through the CSSOM.
// Statuses are flags: On plan, or any of Behind and
// Over budget (both when both), or Not linked alone. Projected total hours (#878) are worked out on
// the server (Actual hours + the Workdays from today on the job's bars x Crew size x the hours a
// day); the page only shows them. Projected additional hours (Hanz, 2026-12-14), the column between
// Actual hours and Projected total hours, are the server's too: the hours still to come.
//
// THE HOURS A DAY (#878): an admin sees a small box under the list holding the server's number (8
// until changed); Save PUTs it to /api/project-analytics/settings, which answers with the whole list
// worked out with the new number. A refusal shows the server's sentence. Nobody else sees the box.
//
// CLAUDE (#880) only adds words, never a number: a Behind or Over budget job's one-line note (the
// server's "note") shows under its row, marked as Claude's; and when Claude picked a suggestion
// from estimates about equally close, the job detail shows its reason under it. Either is text the
// server checked; it is escaped like every other value.
//
// THE ESTIMATE (#877), in the job detail: where its Budget comes from (P.estimateBox). An
// admin can say Yes to a suggested estimate, or pick another (or one, when none was found, or
// Change one found): the picker lists the
// estimates closest to the job's name first, with a search box (GET
// /api/project-analytics/estimates), and a choice is saved on the server (POST
// /api/project-analytics/budget-link), which answers with the whole list, as the GET does. A
// confirmed choice can be taken back ("Use the automatic match", DELETE on the same route), so a
// Change on a budget adding up several proposals is never for good; the picker warns first.
//
// THE JOB DETAIL (#789). A row's name is a button: it opens that job's detail in place of the list
// (a view inside the page, not a new page): the four pairs larger, the status chips, the day-by-day
// chart (one column per Workday the server sent in `day_by_day`: the planned crew as a tick, the
// people clocked in that day as a bar, a missed day marked out, a day missing a Crew size marked,
// Actual hours over budgeted hours under it, days from today on the plan only), the Mobilizations
// and Punches with their links to Google Calendar, the Foreman, the flags and "Open project". A
// Schedule bar opens the same detail through window.TWPva.openEvent, found by the bar's EVENT ID
// (P.pvaLookup). "Back", or Esc, returns to where it was opened from: the list, or the Schedule.
// Leaving by the tab bar closes the detail.
//
// THE SUMMARY STRIP (#788), above the list, from the server's `summary`: four counts (On plan,
// Behind, Over budget, Not linked; a job Behind and Over budget is counted under both), Last week
// (Budgeted hours for the week against Actual hours), and the Budget totals. Each count is a button
// (aria-pressed): pressing it shows only the jobs carrying that status, together with the search
// box; pressing it again, or "Show all jobs", clears it, and the focus stays on the count. Until
// Raken is read the counts are not known: each is a dash, cannot be pressed, and a line under them
// says why. The two figure tiles are the job detail's own pair (pairHtml).
//
// THE FILTERS AND THE PAGER (#819). Beside the search box, three labelled selects: Work type (the
// server's colour-to-Work-type list and "Work type unknown"), Foreman (the list's own Foremen and
// "No foreman") and Status. Status is the summary strip's count filter, not a second one: choosing
// it presses the count, pressing a count sets it, "Show all jobs" and Clear filters clear both, and
// it is disabled while the counts are not known. Everything combines (AND). Under the list, the
// pager shows 25, 50 or 100 jobs a page; the server still sends the whole list. Any change to the
// search, a filter or the page size goes back to page 1, and a page past the end shows the last.
// THE VIEW (search, filters, page, page size) lives in the address's query string, written with
// replaceState as it changes, so a reload or a shared link opens the same list; what the list does
// not offer falls back to "All" (P.readView, P.settleView). The "#schedule" hash still picks the tab,
// and every other key in the address is left alone: Connect Raken (js/raken-connect.js, loaded
// after this script) comes back here with raken_code and raken_state and reads them later.
//
// THE DOWNLOAD (#785): "Download" fetches the list as it is filtered on screen (the search box, the
// pressed count and the Work type and Foreman filters go as `q`, `status`, `work_type` and
// `foreman`; never the page) as an Excel file, a GET built on the server.
//
// THE HEADING LABELS (Hanz, 2026-12-04): every figure heading (the list's columns, the summary
// strip's counts and figures, the job detail's pairs, sections and facts, the In Raken list and the
// Schedule's details panel) carries data-help, the key of its words in P.HEADING_HELP, the one
// place they live. Its label, where the figure comes from and what it tells you, shows on hover,
// on keyboard focus and on a tap, in one box (#pva-tip, role="tooltip") tied to the heading by
// aria-describedby; Escape hides it first. See "the heading labels" below.
//
// READ ONLY, with THREE writes: "Refresh now" POSTs /api/project-analytics/refresh, which reads
// Raken and keeps the result on the server; an admin's estimate choice, or taking it back; and an
// admin's hours a day (above). Nothing in Google Calendar or Raken is ever changed. Every
// text value is escaped, and every colour is set through element.style once the markup is in
// place, never as a style attribute.
(function () {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const P = window.TWProjCal;
  const icon = (name, size) => (typeof window.TWIcon === "function" ? window.TWIcon(name, size) : "");

  // Every request, the GET and "Refresh now" alike: waits for sign-in, then sends the headers.
  const api = async (path, init) => {
    try { if (window.TWAuth && window.TWAuth.ready) await window.TWAuth.ready; } catch {}
    return fetch(TW.resolveApiBase() + path, Object.assign({ headers: TW.authHeaders() }, init));
  };

  const POLL_MS = 5 * 60 * 1000;
  const REFRESH_POLL_MS = 5 * 1000;    // while the server says a refresh is reading Raken
  // While any budget is still being read from Dropbox (#954), the waits before each ask again:
  // twice as long each time, all under the 5-minute poll. A folder whose read keeps failing says
  // "still being read" on every answer, so the asking stops after the last; it starts over when a
  // job starts or finishes being read.
  const READING_POLL_MS = [3, 6, 12, 24, 48, 96, 192].map((s) => s * 1000);

  let DATA = null;                     // the last good response
  let LOAD_ERR = "";                   // why the last read failed, if it did
  // The list's view (#819): the search, the pressed count (`status`), the Work type and Foreman
  // filters, the page and the page size. Read from the address; written back by writeView().
  let VIEW = P.readView(location.search);
  let LAST_SIG = "";                   // anti-blink: skip identical repaints
  let REFRESHING = false;              // a "Refresh now" is on its way
  let FOLLOW = 0;                      // the timer polling while the server is refreshing
  let READING = "";                    // the jobs whose budget was still being read (P.readingKeys)
  let READING_TRIES = 0;               // the asks made for them so far
  // Answers to a write taken so far: a confirm here or on the Foremen tab, or "Refresh now". A GET
  // that left before the latest of them was built before that write, so its answer is dropped.
  let WRITES = 0;
  let DETAIL = null;                   // {key, origin, barKey} while a job's detail is open
  let SCROLLED_FOR = "";               // the detail whose chart was last scrolled to today
  // The estimate picker (#877) while it is open in a job's detail: {row, key, name, q, list, msg}.
  let PICK = null;
  let EST_MSG = "";                    // the estimate box's last word: saving, saved, or why not
  let SAVING = false;
  let PICK_SEQ = 0;                    // only the latest picker search is shown
  // While the server says Dropbox reads for the picker's search are pending (#879), the same
  // search is asked again after each of these waits; a new search, or closing the picker, stops it.
  const PICK_RETRY_MS = [1000, 2000, 3000, 4000];
  let PICK_RETRY = 0;                  // the timer of the next ask

  // ── tabs ──────────────────────────────────────────────────────────
  function showTab(id, focus) {
    // Leaving Plan vs Actual by a tab closes an open detail: coming back shows the list, and Esc on
    // the Schedule never acts on a view nobody can see. (closeDetail clears DETAIL before it
    // switches, so its own way back to the Schedule is unaffected.)
    if (id !== "pva" && DETAIL) { DETAIL = null; paint(); }
    P.TABS.forEach((t) => {
      const on = t.id === id;
      const btn = $("tab-" + t.id);
      btn.setAttribute("aria-selected", on ? "true" : "false");
      btn.tabIndex = on ? 0 : -1;
      $("panel-" + t.id).hidden = !on;
    });
    const want = id === "pva" ? "" : "#" + id;
    if (location.hash !== want) {
      try { history.replaceState(null, "", location.pathname + location.search + want); } catch {}
    }
    if (focus) $("tab-" + id).focus();
  }

  // ── fetch ─────────────────────────────────────────────────────────
  /** Take a response from the GET (`at`: WRITES when it left) or from a write. A GET overtaken by
   *  a write's answer is dropped: the older figures never replace the newer ones. */
  async function take(r, at) {
    const body = await r.json().catch(() => null);
    if (typeof at === "number" && at !== WRITES) return;
    if (!r.ok || !body || body.ok === false) {
      const why = (body && (body.detail || body.error)) || ("HTTP " + r.status);
      LOAD_ERR = typeof why === "string" ? why : "The server refused the request.";
      return;
    }
    use(body);
    if (typeof at !== "number") WRITES++;
  }

  /** A good response's body, from this script's own requests or handed over by the Foremen tab
   *  (window.TWPlanVsActual.use), after an admin's confirm there answers with the whole list. */
  function use(body) {
    body.projects = (Array.isArray(body.projects) ? body.projects : [])
      .filter((p) => p && typeof p === "object");
    body.raken_only = (Array.isArray(body.raken_only) ? body.raken_only : [])
      .filter((x) => x && typeof x === "object");
    DATA = body;
    LOAD_ERR = "";
    // A shared link's Work type or Foreman the list does not offer falls back to "All".
    VIEW = P.settleView(VIEW, DATA);
    writeView();
    // Every answer, a save's included: an admin's pick of a Dropbox estimate not read yet comes
    // back still being read (#954), and the page asks again until it is.
    follow();
  }

  // ── the view in the address (#819) ────────────────────────────────
  /** The address carries the view: replaceState, so Back is not flooded. Only the view's own keys
   *  are rewritten (P.addressSearch); any other key and the hash (the tab) are kept as they are. */
  function writeView() {
    const want = location.pathname + P.addressSearch(location.search, VIEW) + location.hash;
    if (location.pathname + location.search + location.hash !== want) {
      try { history.replaceState(null, "", want); } catch {}
    }
  }

  /** A change to the view: a new search, filter or page size goes back to page 1 (P.nextView). */
  function setView(patch) {
    VIEW = P.nextView(VIEW, patch);
    writeView();
    paint();
  }

  /** While the server says a refresh is reading Raken (someone else's press, or this one's
   *  answered early), poll the GET until it is done. While any job's budget is still being read
   *  from Dropbox (#954, after a restart), ask again after each READING_POLL_MS wait, never while
   *  the tab is in the background (it asks at once when it is back). The GET never reads Raken.
   *  One timer at a time. */
  function follow() {
    clearTimeout(FOLLOW);
    FOLLOW = 0;
    if (P.rakenRefreshing(DATA)) {
      FOLLOW = setTimeout(load, REFRESH_POLL_MS);
      return;
    }
    const reading = P.readingKeys(DATA);
    if (reading !== READING) {
      READING = reading;
      READING_TRIES = 0;
    }
    const wait = reading && !document.hidden ? READING_POLL_MS[READING_TRIES] : 0;
    if (wait) FOLLOW = setTimeout(askAgain, wait);
  }

  /** One ask again while a budget is still being read: counted, so the asking ends. */
  function askAgain() {
    READING_TRIES += 1;
    load();
  }

  /** The button reads "Refreshing…" while this page's press or the server's refresh runs. */
  function paintButton() {
    const busy = REFRESHING || P.rakenRefreshing(DATA);
    const btn = $("pva-refresh");
    btn.disabled = busy;
    btn.textContent = busy ? "Refreshing…" : "Refresh now";
  }

  async function load() {
    if (REFRESHING) return;            // the refresh's own answer is on its way
    const at = WRITES;
    try {
      await take(await api("/api/project-analytics"), at);
    } catch (err) {
      if (at === WRITES) LOAD_ERR = "Couldn't reach the server.";
    }
    follow();
    paint();
  }

  // "Refresh now": the page's one write. The server reads Raken and answers with the whole list,
  // as the GET does; when a refresh is already running it answers at once with refreshing: true,
  // and follow() polls until that one is done.
  async function refreshNow() {
    if (REFRESHING || P.rakenRefreshing(DATA)) return;
    REFRESHING = true;
    paintButton();
    try {
      await take(await api("/api/project-analytics/refresh", { method: "POST" }));
    } catch (err) {
      LOAD_ERR = "Couldn't reach the server.";
    }
    REFRESHING = false;
    follow();
    paint();
  }

  // ── the Excel download (#785) ─────────────────────────────────────
  /** The download's address right now: the filters in force (P.viewFilters: no count while the
   *  counts are not known, as the list itself ignores a pressed count then), never the page. */
  function downloadPath() {
    const f = P.viewFilters(DATA, VIEW);
    return P.downloadHref(f.q, f.status, f);
  }

  // "Download": a GET of the list as it is filtered on screen. Every /api route needs the sign-in
  // header, which a plain link cannot send (so the control is a button with no address), so a
  // click fetches the file and saves it under the server's name (it carries the Central day it
  // was made). A read, never a write.
  let DOWNLOADING = false;
  async function downloadNow() {
    if (DOWNLOADING) return;
    DOWNLOADING = true;
    const btn = $("pva-download");
    btn.disabled = true;
    btn.textContent = "Downloading…";
    try {
      const r = await api(downloadPath());
      if (!r.ok) throw new Error("HTTP " + r.status);
      const buf = await r.arrayBuffer();
      const url = URL.createObjectURL(new Blob([buf], { type: "application/octet-stream" }));
      const a = document.createElement("a");
      a.href = url;
      a.download = P.downloadName(r.headers.get("content-disposition"), P.centralToday());
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1500);
    } catch (err) {
      showAlert("Couldn't download the list just now. Try again in a minute.");
    }
    DOWNLOADING = false;
    btn.disabled = false;
    btn.textContent = "Download";
  }

  // ── rendering ─────────────────────────────────────────────────────
  function showAlert(text) {
    $("pva-alert").textContent = text || "";
    $("pva-alert").hidden = !text;
  }

  function showState(html) {
    $("pva-state").innerHTML = html;
    $("pva-state").hidden = false;
    $("pva-main").hidden = true;
    $("pva-count").textContent = "";
  }

  /** A pair's small bar (P.pairBar): empty spans carrying the widths as data, set through the
   *  CSSOM by paintBars() once the markup is in place. "" when there is no bar. */
  function barHtml(bar, colourOver) {
    if (!bar) return "";
    return '<span class="pbar' + (colourOver && bar.over ? " over" : "") + '" aria-hidden="true">'
      + '<i class="pbar-fill" data-w="' + esc(bar.fill) + '"></i>'
      + '<i class="pbar-tick" data-l="' + esc(bar.tick) + '"></i></span>';
  }

  /** The one budget bar (P.budgetBar, Hanz 2026-12-05): the budget the track, Actual hours the
   *  fill (grey to the budget line, red past it), a mark where the projection ends, and its words
   *  under it. Its places are data, set through the CSSOM by paintBars(). The bar is an image
   *  named by its words and the projection; the line under it says the same, so a screen reader
   *  skips it. "" when there is no bar. */
  function budgetBarHtml(bar) {
    if (!bar) return "";
    return '<span class="bbar' + (bar.over ? " over" : "") + '" role="img" aria-label="'
      + esc(bar.words) + '">'
      + '<i class="bbar-fill" data-w="' + esc(bar.fill) + '"></i>'
      + '<i class="bbar-past" data-l="' + esc(bar.line) + '" data-w="' + esc(bar.past) + '"></i>'
      + '<i class="bbar-line" data-l="' + esc(bar.line) + '"></i>'
      + (bar.mark == null ? "" : '<i class="bbar-mark" data-l="' + esc(bar.mark) + '"></i>')
      + "</span>"
      + '<small class="bbar-label' + (bar.over ? " over" : "") + '" aria-hidden="true">'
      + esc(bar.label) + "</small>";
  }

  /** The Projected total hours cell: the figure, Over/under and the budget bar, and nothing else
   *  (Hanz, 2026-12-05). The cell is one button that shows where the budget came from
   *  (P.budgetSource) in the headings' label box: data-source names the job. */
  function budgetHtml(p) {
    const bc = P.budgetCells(p);
    // After a restart the budget is still being read from Dropbox (#954): said where the bar
    // would be, never as no Budget.
    const reading = P.budgetReadingText(p);
    return '<button type="button" class="tip src" data-source="' + esc(p.key) + '">'
      + "<b>" + esc(bc.projected) + "</b>"
      + (bc.projection
        ? '<small class="ou' + (bc.over ? " over" : "") + '">' + esc(bc.over_under) + "</small>" : "")
      + budgetBarHtml(bc.bar)
      + (reading ? '<small class="reading">' + esc(reading) + "</small>" : "") + "</button>";
  }

  /** The line under a job's name: Work type, Foreman, and how many Punches it carries. */
  function subOf(p) {
    return [P.workTypeOf(p), p.foreman ? "Foreman " + p.foreman : "",
      !p.is_punch && Array.isArray(p.punches) && p.punches.length
        ? "+ " + p.punches.length + " Punch" + (p.punches.length === 1 ? "" : "es") : ""]
      .filter(Boolean).join(" · ");
  }

  /** The Punch label and "Crew size missing", as chips. */
  function labelChips(p) {
    return (p.label ? ' <span class="chip">' + esc(p.label) + "</span>" : "")
      + (p.crew_size_missing ? ' <span class="chip warn">Crew size missing</span>' : "");
  }

  /** The row's statuses (On plan, Behind, Over budget, Not linked) as chips: the list and the
   *  detail both say them. */
  function statusChipsHtml(p) {
    return P.statusChips(p).map((c) =>
      '<span class="chip st-' + esc(c.id) + '">' + esc(c.label) + "</span>").join("");
  }

  function rowHtml(p) {
    const sub = subOf(p);
    const chips = labelChips(p);
    const rc = P.rakenCells(p);
    const flags = statusChipsHtml(p);
    const why = P.rakenLabel(p);
    // The row opens the job's detail: its name is the button (keyboard), the whole row the target.
    return '<tr data-key="' + esc(p.key) + '">'
      + '<td><div class="job"><i class="sw" data-color="' + esc(P.colorOf(p) || "") + '"></i><div>'
      + (p.job_number ? '<span class="jn">' + esc(p.job_number) + "</span>" : "")
      + '<button type="button" class="jlink" data-key="' + esc(p.key) + '">'
      + esc(p.name || "Untitled") + "</button>" + chips
      + '<span class="jsub">' + esc(sub) + "</span></div></div></td>"
      + '<td><span class="dd">' + esc(P.dayLong(p.deadline)) + "</span>"
      + "<small>" + esc(P.leftLabel(p)) + "</small></td>"
      + '<td class="num"><b>' + esc(P.numLabel(p.workdays_so_far)) + "</b></td>"
      + '<td class="num rk"><b>' + esc(rc.days) + "</b>"
      + (rc.days_note ? "<small>" + esc(rc.days_note) + "</small>" : "") + "</td>"
      + '<td class="num"><b>' + esc(P.numLabel(p.crew_size)) + "</b></td>"
      + '<td class="num rk"><b>' + esc(rc.on_site) + "</b></td>"
      + '<td class="num"><b>' + esc(P.numLabel(p.planned_hours)) + "</b></td>"
      + '<td class="num rk"><b>' + esc(rc.hours) + "</b></td>"
      + '<td class="num rk"><b>' + esc(P.additionalCell(p)) + "</b></td>"
      + '<td class="num rk">' + budgetHtml(p) + "</td>"
      + '<td class="status">' + flags + (why ? "<small>" + esc(why) + "</small>" : "") + "</td>"
      + '<td class="off">' + offHtml(p) + "</td>"
      + "</tr>" + noteRowHtml(p);
  }

  /** The "How far off" cell (Hanz, 2026-12-04): one line per flag, in the status chips' order,
   *  worded by P.howFarOff from the server's own numbers; a dash for any other row. */
  function offHtml(p) {
    const lines = P.howFarOff(p);
    if (!lines.length) return '<span class="off-none">—</span>';
    return lines.map((x) => '<span class="off-' + esc(x.id) + '">' + esc(x.text) + "</span>")
      .join("");
  }

  /** Claude's note on a Behind or Over budget job (#880), a row of its own under the job's,
   *  spanning every column the list's header has. */
  function noteRowHtml(p) {
    const note = P.jobNote(p);
    if (!note) return "";
    return '<tr class="pva-note"><td colspan="' + listColumns() + '">'
      + '<span class="pva-note-by">Claude</span> '
      + '<span class="pva-note-text">' + esc(note) + "</span></td></tr>";
  }

  function listColumns() {
    const head = $("pva-body").closest("table").tHead;
    return head && head.rows.length ? head.rows[0].cells.length : 1;
  }

  function onlyRowHtml(x) {
    return "<tr>"
      + "<td>" + (x.number ? '<span class="jn">' + esc(x.number) + "</span>" : "")
      + '<span class="jname">' + esc(P.rakenOnlyName(x)) + "</span></td>"
      + '<td class="num"><b>' + esc(P.decLabel(x.actual_hours)) + "</b></td>"
      + '<td><span class="dd">' + esc(P.dayLong(x.last_day)) + "</span></td>"
      + "</tr>";
  }

  /** The Raken-only section, shown whenever the server listed any, even with no calendar rows. */
  function paintOnly() {
    const list = DATA && Array.isArray(DATA.raken_only) ? DATA.raken_only : [];
    $("pva-only").hidden = !list.length;
    $("pva-only-body").innerHTML = list.map(onlyRowHtml).join("");
    const from = DATA && DATA.raken ? P.dayLong(DATA.raken.read_from) : "";
    $("pva-only-from").textContent = from ? "since " + from : "";
  }

  function paintSwatches(root) {
    root.querySelectorAll(".sw[data-color]").forEach((el) => {
      const c = el.dataset.color;
      if (c && /^#[0-9a-f]{6}$/i.test(c)) el.style.background = c;
    });
  }

  /** A percentage from 0 to 100 as a CSS length, else "": the only value ever set below. */
  const pct = (v) => {
    const n = Number(v);
    return isFinite(n) && n >= 0 && n <= 100 ? n + "%" : "";
  };

  /** The bars' widths and places, through the CSSOM (the CSP forbids style attributes): the
   *  pair bars' fills and ticks, and the budget bar's parts. */
  function paintBars(root) {
    root.querySelectorAll(".pbar-fill[data-w], .bbar [data-w]").forEach((el) => {
      el.style.width = pct(el.dataset.w);
    });
    root.querySelectorAll(".pbar-tick[data-l], .bbar [data-l]").forEach((el) => {
      el.style.left = pct(el.dataset.l);
    });
  }

  // ── the summary strip (#788) ──────────────────────────────────────
  /** Put the focus on the count tile `id`. A paint rebuilds the strip's buttons, so the one just
   *  pressed is gone and the focus would drop to <body>. */
  function focusTile(id) {
    const tile = Array.from($("pva-sum").querySelectorAll("[data-st]"))
      .find((b) => b.dataset.st === id);
    if (tile) tile.focus();
  }

  /** A count pressed: show only its jobs, or every job when it was already the one pressed. The
   *  focus stays on the count pressed. */
  function setStatus(id) {
    setView({ status: P.toggleStatus(VIEW.status, id) });
    focusTile(id);
  }

  /** "Show all jobs": clear the count filter (the search box stays), and put the focus back on the
   *  count that was pressed, since the button itself goes away. */
  function clearStatus() {
    if (!VIEW.status) return;
    const was = VIEW.status;
    setView({ status: "" });
    focusTile(was);
  }

  // ── the filters and the pager (#819) ──────────────────────────────
  /** Clear filters: no search and no filter, page 1 (the page size stays). The button goes away,
   *  so the focus goes to the search box. */
  function clearFilters() {
    VIEW = P.clearedView(VIEW);
    $("pva-q").value = "";
    writeView();
    paint();
    $("pva-q").focus();
  }

  /** "All", then one option per value the list offers. */
  function optionsHtml(list) {
    return '<option value="">All</option>' + list.map((o) =>
      '<option value="' + esc(o.value) + '">' + esc(o.label) + "</option>").join("");
  }

  let OPTS_SIG = "";                   // the options last written, so an open select is not rebuilt
  /** The three selects show the filters in force (`f`, P.viewFilters); Status cannot be used
   *  while the counts are not known, like the count buttons. */
  function paintFilters(f) {
    const o = P.filterOptions(DATA);
    const sig = JSON.stringify([o.work_types, o.foremen, o.statuses]);
    if (sig !== OPTS_SIG) {
      OPTS_SIG = sig;
      $("pva-wt").innerHTML = optionsHtml(o.work_types);
      $("pva-fm").innerHTML = optionsHtml(o.foremen);
      $("pva-st").innerHTML = optionsHtml(o.statuses);
    }
    $("pva-wt").value = f.work_type;
    $("pva-fm").value = f.foreman;
    $("pva-st").value = f.status;
    $("pva-st").disabled = !o.status_known;
    // Disabled, it points at the line under the counts that says why (paintSummary).
    if (o.status_known) $("pva-st").removeAttribute("aria-describedby");
    else $("pva-st").setAttribute("aria-describedby", "pva-sum-note");
    $("pva-per").value = String(VIEW.per);
    $("pva-clear").hidden = !P.filtersActive(f);   // what filters the list, not what the view holds
  }

  /** Previous, the page numbers (the one shown is aria-current="page"; a gap is an ellipsis) and
   *  Next, disabled at the ends. */
  function pagerHtml(pg) {
    const btn = (page, label, extra) => '<button type="button" class="btn pg" data-page="'
      + esc(page) + '"' + extra + ">" + esc(label) + "</button>";
    return btn("prev", "Previous", pg.prev ? "" : " disabled")
      + pg.items.map((n) => (typeof n !== "number"
        ? '<span class="pg-gap" aria-hidden="true">' + esc(n) + "</span>"
        : btn(n, n, ' aria-label="Page ' + esc(n) + '"'
          + (n === pg.page ? ' aria-current="page"' : "")))).join("")
      + btn("next", "Next", pg.next ? "" : " disabled");
  }

  // One live region speaks at a time: "M of N jobs" (#pva-count) says a search or filter change,
  // and "Showing A–B of N" (#pva-range) is live only while the page itself moved (goPage).
  let PAGE_MOVED = false;
  function paintPager(pg) {
    $("pva-pager").hidden = !pg.total;
    $("pva-range").setAttribute("aria-live", PAGE_MOVED ? "polite" : "off");
    $("pva-range").textContent = pg.text;
    $("pva-pages").innerHTML = pg.total ? pagerHtml(pg) : "";
  }

  /** A pager button: "prev", "next" or a page number. A paint rebuilds the buttons, so the focus
   *  goes back to the one pressed, or to the page shown when that one is now disabled. A pointer
   *  click (`pointer`) also brings the top of the list back into view when it has scrolled away;
   *  a keyboard press does not, so the focused button stays on screen. */
  function goPage(which, pointer) {
    const n = which === "prev" ? VIEW.page - 1 : (which === "next" ? VIEW.page + 1 : Number(which));
    if (!(n >= 1) || n === VIEW.page) return;
    PAGE_MOVED = true;
    try { setView({ page: n }); } finally { PAGE_MOVED = false; }
    const btns = Array.from($("pva-pages").querySelectorAll("[data-page]"));
    const same = btns.find((b) => b.dataset.page === String(which) && !b.disabled);
    const cur = btns.find((b) => b.getAttribute("aria-current") === "page");
    if (same || cur) (same || cur).focus({ preventScroll: !!pointer });
    const main = $("pva-main");
    if (pointer && main.getBoundingClientRect().top < 0) main.scrollIntoView({ block: "start" });
  }

  /** A count tile. An unknown count (Raken not read) is a dash and the tile is disabled. Beside
   *  it, in its corner, a "?" showing the same label: a tap on the tile presses the count, so a
   *  phone reads the label there, and a disabled tile takes no focus, so then the "?" does. While
   *  the tile can take the focus, the "?" stays out of the Tab order (one stop per count). */
  function countTileHtml(t) {
    return '<div class="sum-cell"><button type="button" class="sum-tile st-' + esc(t.id)
      + '" data-st="' + esc(t.id) + '" data-help="' + esc(t.help) + '"'
      + ' aria-pressed="' + (t.pressed ? "true" : "false") + '"' + (t.disabled ? " disabled" : "")
      + ">"
      + "<b>" + esc(t.count === null ? "—" : t.count) + "</b><span>" + esc(t.label) + "</span></button>"
      + '<button type="button" class="tip sum-i" data-help="' + esc(t.help) + '" aria-label="About '
      + esc(t.label) + '"' + (t.disabled ? "" : ' tabindex="-1"') + ">?</button></div>";
  }

  /** The strip: the four counts, a line saying why they fall short (or are not known), and two
   *  figure tiles drawn as the job detail's own plan-beside-Raken pair (pairHtml). */
  function paintSummary() {
    const tiles = P.countTiles(DATA, VIEW.status);
    const lw = P.lastWeekTile(DATA);
    const bt = P.budgetTile(DATA);
    const note = P.countsNote(DATA);
    const box = $("pva-sum");
    box.hidden = !tiles.length;
    let html = tiles.map(countTileHtml).join("");
    if (tiles.length && note) html += '<p id="pva-sum-note" class="sum-note">' + esc(note) + "</p>";
    if (tiles.length && lw) {
      html += pairHtml({ label: "Last week", sub: lw.range, plan: lw.planned,
        planSub: "Budgeted hours for the week", actual: lw.actual, actualSub: "Actual hours",
        note: lw.note,
        help: { label: "last_week", plan: "last_week_planned", actual: "last_week_actual" } });
    }
    if (tiles.length && bt) {
      html += pairHtml({ label: "Budget", plan: bt.budgeted,
        planSub: "Budget", actual: bt.projected, actualSub: "Projected total hours",
        extra: bt.over_under, over: bt.over, note: bt.note,
        help: { label: "budget_totals", plan: "sum_budgeted", actual: "sum_projected", extra: "over_under" } });
    }
    box.innerHTML = html;
  }

  function paint() {
    // The Foremen tab (js/foremen.js, #952) shows from the same response: handed over on every
    // paint, it repaints only when the response or its error has changed.
    if (window.TWForemen) window.TWForemen.take(DATA, LOAD_ERR);
    paintButton();
    paintHours();
    const sig = JSON.stringify([VIEW, LOAD_ERR, DATA, DETAIL, PICK, EST_MSG, SAVING]);
    if (sig === LAST_SIG) return;
    LAST_SIG = sig;
    paintList();
    paintDetail();
    syncPin();
    recheckTip();
  }

  function paintList() {
    $("pva-asof").textContent = DATA ? P.asOfText(DATA) : "";
    paintOnly();
    if (!DATA) {
      showAlert("");
      if (LOAD_ERR) {
        showState("<b>Couldn't load Plan vs Actual</b>" + esc(LOAD_ERR)
          + " It will try again in a few minutes.");
      } else {
        showState("Loading Plan vs Actual…");
      }
      return;
    }
    if (DATA.connected === false) {
      showAlert(P.rakenMessage(DATA));
      showState("<b>The Treadwell Projects calendar is not connected yet</b>"
        + "Once it is connected, each job's plan from Google Calendar shows here.");
      return;
    }

    const projects = DATA.projects;
    const notice = [];
    if (DATA.stale) {
      const at = P.centralStamp(DATA.fetched_at);
      notice.push(at ? "Showing the last copy from " + at + " (Central)."
                    : "Showing the last copy of the calendar.");
    } else if (LOAD_ERR) {
      notice.push("Couldn't refresh just now (" + LOAD_ERR + "). Showing what was loaded before.");
    }
    if (DATA.error && projects.length) notice.push(String(DATA.error));
    if (DATA.notice) notice.push(String(DATA.notice));
    if (P.rakenMessage(DATA)) notice.push(P.rakenMessage(DATA));
    showAlert(notice.join(" "));

    if (!projects.length && DATA.error) {
      showState("<b>Couldn't read the Treadwell Projects calendar</b>" + esc(DATA.error));
      return;
    }

    $("pva-state").hidden = true;
    $("pva-main").hidden = false;
    paintSummary();

    // The filters in force: the count only while the counts are known, a Work type or Foreman only
    // when the list offers it. Then the page of the matching jobs.
    const f = P.viewFilters(DATA, VIEW);
    paintFilters(f);
    const shown = P.visibleProjects(projects, f.q, f.status, f);
    const pg = P.pageModel(shown.length, VIEW.page, VIEW.per);
    // A page past the end shows the last page, and the address says so. The one place a paint
    // changes the view, on purpose: only here is the number of matching jobs known. The next paint
    // sees a new signature, which is harmless.
    if (pg.page !== VIEW.page) {
      VIEW = P.nextView(VIEW, { page: pg.page });
      writeView();
    }
    $("pva-count").textContent = P.listCountText(shown.length, projects.length, f.q, f.status, f);
    $("pva-showall").hidden = !f.status;
    const body = $("pva-body");
    body.innerHTML = P.pageSlice(shown, pg).map(rowHtml).join("");
    paintSwatches(body);
    paintBars(body);
    paintPager(pg);

    const empty = !projects.length
      ? P.pvaEmptyText(DATA)
      : (!shown.length ? P.noMatchText(f.q, f.status, f) : "");
    $("pva-empty").textContent = empty;
    $("pva-empty").hidden = !empty;

    $("pva-foot").textContent = P.pvaFootText(DATA);
  }

  // ── one job's detail (#789) ───────────────────────────────────────
  // Drawn from the current DATA on every paint, so a refresh updates an open detail in place.
  function rowByKey(key) {
    const list = DATA && Array.isArray(DATA.projects) ? DATA.projects : [];
    return list.find((p) => p.key === key) || null;
  }

  /** Open a job's detail. `origin` is "pva" (its row) or "schedule" (its bar, `barKey` the bar's
   *  data-k, so Back can put the focus on it again). */
  function openDetail(key, origin, barKey) {
    if (key == null) return;
    DETAIL = { key: String(key), origin: origin === "schedule" ? "schedule" : "pva",
      barKey: barKey ? String(barKey) : "" };
    PICK = null;
    EST_MSG = "";
    if (DETAIL.origin === "schedule") showTab("pva", false);
    paint();
    $("pd-title").focus();
  }

  /** Back (or Esc): to the list, or to the Schedule when the detail was opened from there, with
   *  the focus on the row or bar it was opened from. */
  function closeDetail() {
    if (!DETAIL) return;
    const was = DETAIL;
    DETAIL = null;
    PICK = null;
    paint();
    if (P.detailBack(was.origin).tab === "schedule") {
      showTab("schedule", false);
      const bar = Array.from(document.querySelectorAll("#grid [data-k]"))
        .find((b) => b.dataset.k === was.barKey);
      (bar || $("tab-schedule")).focus();
    } else {
      const btn = Array.from($("pva-body").querySelectorAll(".jlink"))
        .find((b) => b.dataset.key === was.key);
      if (btn) btn.focus();
    }
  }

  /** One of the job's facts, its heading showing the label of `key` (P.HEADING_HELP). */
  function fact(key, label, valueHtml) {
    return valueHtml ? "<dt>" + tip(key, esc(label)) + "</dt><dd>" + valueHtml + "</dd>" : "";
  }

  /** One of the four pairs, larger: the plan (the calendar) beside Raken's figure. The summary
   *  strip's two figure tiles are drawn with it too, with a `sub` beside the heading. `help` names
   *  the label keys of the heading (`label`), the two figures (`plan`, `actual`) and Over/under
   *  (`extra`). */
  function pairHtml(x) {
    const h = x.help || {};
    const word = (key, html) => (key ? tip(key, html) : html);    // `html` already escaped
    const ou = word(h.extra, "Over/under");
    return '<div class="pd-pair"><h3>' + word(h.label, esc(x.label))
      + (x.sub ? "<small>" + esc(x.sub) + "</small>" : "") + "</h3>"
      + '<div class="pd-two"><div><b>' + esc(x.plan) + "</b><small>"
      + word(h.plan, esc(x.planSub)) + "</small></div>"
      + '<div class="rk"><b>' + esc(x.actual) + "</b><small>"
      + word(h.actual, esc(x.actualSub)) + "</small></div></div>"
      + (x.extra ? '<small class="ou' + (x.over ? " over" : "") + '">' + ou + " " + esc(x.extra) + "</small>" : "")
      + (x.note ? "<small>" + esc(x.note) + "</small>" : "")
      + (x.id === "budget" ? budgetBarHtml(x.bar) : barHtml(x.bar, false)) + "</div>";
  }

  /** One column of the day-by-day chart (P.dayChart). Its bar height and tick place are carried
   *  as data and set through the CSSOM by paintChart(). The column's words are its aria-label. */
  function colHtml(c) {
    return '<div class="pd-col ' + esc(c.kind) + (c.week ? " wk" : "") + (c.over ? " over" : "")
      + (c.warn ? " warn" : "")
      + '" role="listitem" aria-label="' + esc(c.label) + '">'
      + '<span class="pd-wk" aria-hidden="true">' + esc(c.week) + "</span>"
      + '<span class="pd-plot" aria-hidden="true">'
      + (c.bar != null ? '<i class="pd-bar" data-h="' + esc(c.bar) + '"></i>' : "")
      + (c.tick != null ? '<i class="pd-tick" data-b="' + esc(c.tick) + '"></i>' : "")
      + (c.kind === "missed" ? '<span class="pd-x">\u2715</span>' : "")
      + "</span>"
      + '<span class="pd-dow" aria-hidden="true">' + esc(c.dow) + "</span>"
      + '<span class="pd-dom" aria-hidden="true">' + esc(c.dom) + "</span>"
      + '<span class="pd-hrs" aria-hidden="true"><span class="pd-a">' + esc(c.actual) + "</span>"
      + '<span class="pd-p">' + esc(c.planned) + "</span></span></div>";
  }

  /** The chart's bar heights and tick places, through the CSSOM (the CSP forbids style
   *  attributes). */
  function paintChart(root) {
    root.querySelectorAll(".pd-bar[data-h]").forEach((el) => { el.style.height = pct(el.dataset.h); });
    root.querySelectorAll(".pd-tick[data-b]").forEach((el) => { el.style.bottom = pct(el.dataset.b); });
  }

  /** The Mobilizations and Punches, each with its dates, Crew size and Google Calendar link. */
  function eventHtml(e) {
    return '<li><span class="pd-kind">' + esc(e.kind) + "</span>"
      + '<span class="pd-when">' + esc(e.dates) + "</span>"
      + '<span class="pd-crew">' + esc(e.crew) + (e.foreman ? " · Foreman " + esc(e.foreman) : "") + "</span>"
      + (e.link ? '<a href="' + esc(e.link) + '" target="_blank" rel="noopener noreferrer">'
        + "Open in Google Calendar " + icon("external", 13) + "</a>" : "")
      + "</li>";
  }

  function paintDetail() {
    $("pva-list").hidden = !!DETAIL;
    $("pva-detail").hidden = !DETAIL;
    if (!DETAIL) { SCROLLED_FOR = ""; return; }
    $("pd-back").textContent = P.detailBack(DETAIL.origin).label;
    $("pd-asof").textContent = DATA ? P.asOfText(DATA) : "";
    const p = rowByKey(DETAIL.key);
    $("pd-body").hidden = !p;
    if (!p) {
      // A refresh can drop a job out of the window while its detail is open.
      $("pd-title").textContent = "This job is no longer in Plan vs Actual";
      $("pd-sub").textContent = "";
      $("pd-chips").innerHTML = "";
      $("pd-sw").style.background = "";
      return;
    }

    $("pd-title").textContent = (p.job_number ? p.job_number + " " : "") + (p.name || "Untitled");
    $("pd-sub").textContent = subOf(p);
    $("pd-sw").style.background = P.colorOf(p) || "";
    const why = P.rakenLabel(p);
    $("pd-chips").innerHTML = statusChipsHtml(p) + labelChips(p)
      + (why ? "<small>" + esc(why) + "</small>" : "");

    const pairs = $("pd-pairs");
    pairs.innerHTML = P.detailPairs(p).map(pairHtml).join("");
    paintBars(pairs);
    paintEstimate(p);

    const chart = P.dayChart(p.day_by_day);
    const box = $("pd-chart");
    box.innerHTML = chart.columns.map(colHtml).join("");
    paintChart(box);
    $("pd-scale").textContent = chart.columns.length
      ? "Top of the chart: " + chart.scale + (chart.scale === 1 ? " person" : " people")
      : "No Workdays are booked for this job.";
    if (SCROLLED_FOR !== DETAIL.key) {
      // A long job opens on its latest days: scroll the chart box (never the page) so the last day
      // before today is in view.
      SCROLLED_FOR = DETAIL.key;
      const scroller = box.parentElement;
      const future = box.querySelector(".pd-col.future");
      scroller.scrollLeft = future
        ? Math.max(0, future.offsetLeft - box.offsetLeft - scroller.clientWidth * 0.6)
        : scroller.scrollWidth;
    }

    const events = P.detailEvents(p);
    $("pd-events").innerHTML = events.length ? events.map(eventHtml).join("")
      : '<li class="muted">No Mobilizations read.</li>';

    // How these numbers are worked out: one line per figure, from the row's own numbers.
    $("pd-work").innerHTML = P.workingLines(p, DATA).map((line) => "<li>" + esc(line) + "</li>")
      .join("");

    const flags = P.detailFlags(p).map((f) => '<span class="chip">' + esc(f) + "</span>").join("");
    $("pd-facts").innerHTML =
      fact("fact_job_number", "Job number", esc(p.job_number || ""))
      + fact("fact_work_type", "Work type", esc(P.workTypeOf(p)))
      + fact("fact_foreman", "Foreman", esc(p.foreman || ""))
      + fact("fact_start", "Start", esc(P.dayLong(p.start)))
      + fact("deadline", "Deadline", esc(P.dayLong(p.deadline)) + " <span class=\"chip\">" + esc(P.leftLabel(p)) + "</span>")
      + fact("fact_marked", "Marked", flags);

    // "Open project": the same door, in the same words, as the Schedule's details panel.
    const pf = P.projectFoot(p.project, p.job_number);
    let foot = "";
    if (pf && pf.href) {
      foot = '<a class="btn" href="' + esc(pf.href) + '">' + icon("folder", 14) + " "
        + esc(pf.label) + "</a>";
    } else if (pf) {
      foot = '<span class="muted">' + esc(pf.note) + "</span>";
    }
    $("pd-foot").innerHTML = foot;
    $("pd-foot").hidden = !foot;
  }

  // ── the estimate behind the Budget (#877) ─────────────────────────
  const ADMIN_ROLES = ["admin", "super_admin"];
  /** Whether the person signed in is an admin: only they confirm or pick an estimate (the server
   *  refuses anyone else anyway). */
  function isAdmin() {
    try {
      const u = window.TWAuth && window.TWAuth.user ? window.TWAuth.user() : null;
      return !!u && ADMIN_ROLES.indexOf(String(u.role || "")) !== -1;
    } catch (e) {
      return false;
    }
  }

  // ── the hours a day (#878), admins only ───────────────────────────
  let HOURS_SAVING = false;
  let HOURS_MSG = "";

  /** Shown to an admin once the list has loaded, holding the server's number. The box is left
   *  alone while the admin is typing in it, so a poll never overwrites what they typed. */
  function paintHours() {
    const box = $("pva-hours");
    const n = DATA ? DATA.hours_per_workday : null;
    box.hidden = !isAdmin() || typeof n !== "number";
    if (box.hidden) return;
    const input = $("pva-hours-n");
    if (document.activeElement !== input && !HOURS_SAVING) input.value = String(n);
    $("pva-hours-save").disabled = HOURS_SAVING;
    $("pva-hours-msg").textContent = HOURS_MSG;
  }

  /** An admin's Save: PUT on the server, which answers with the whole list worked out with the new
   *  number. A refusal shows the server's own sentence. */
  async function saveHours() {
    if (HOURS_SAVING) return;
    const value = String($("pva-hours-n").value || "").trim();
    HOURS_SAVING = true;
    HOURS_MSG = "Saving…";
    paintHours();
    try {
      const r = await api("/api/project-analytics/settings", { method: "PUT",
        headers: Object.assign({ "Content-Type": "application/json" }, TW.authHeaders()),
        body: JSON.stringify({ hours_per_workday: value }) });
      if (r.ok) {
        await take(r);
        const n = DATA ? DATA.hours_per_workday : value;
        HOURS_MSG = "Saved. Budgeted hours and Projected total hours now count " + n
          + " hours a day.";
      } else {
        const body = await r.json().catch(() => null);
        HOURS_MSG = body && typeof body.detail === "string" ? body.detail
          : "Couldn't save just now. Try again in a minute.";
      }
    } catch (err) {
      HOURS_MSG = "Couldn't reach the server.";
    }
    HOURS_SAVING = false;
    $("pva-hours-n").blur();
    paint();
  }

  /** One estimate as a list item: its name, Job number, the file name of a Dropbox workbook, and
   *  man-hours, and in the picker a button that chooses it. */
  function estimateHtml(e, choose) {
    return '<li><span class="pd-est-name">' + esc(e.name) + "</span>"
      + (e.job_number ? '<span class="jn">' + esc(e.job_number) + "</span>" : "")
      + (e.file_label ? '<span class="pd-est-file">' + esc(e.file_label) + "</span>" : "")
      + '<span class="pd-est-hours">' + esc(e.hours) + "</span>"
      + (choose ? '<button type="button" class="btn" data-est-use="' + esc(e.id) + '">'
        + "Use this estimate</button>" : "") + "</li>";
  }

  const ACTION_LABEL = { confirm: "Yes", change: "Change", unlink: "Use the automatic match" };
  /** The job detail's Estimate box: P.estimateBox's line, estimates and an admin's buttons, and
   *  the picker when it is open for this job. */
  function paintEstimate(p) {
    const box = P.estimateBox(p, isAdmin());
    $("pd-est-line").textContent = box.line;
    const list = box.suggestion ? [box.suggestion] : box.estimates;
    $("pd-est-list").innerHTML = list.map((e) => estimateHtml(e, false)).join("");
    $("pd-est-list").hidden = !list.length;
    $("pd-est-why").textContent = box.reason;
    $("pd-est-why").hidden = !box.reason;
    $("pd-est-skip").textContent = box.skipped;
    $("pd-est-skip").hidden = !box.skipped;
    $("pd-est-actions").innerHTML = box.actions.map((a) => '<button type="button" class="btn'
      + (a === "confirm" ? " primary" : "") + '" data-est-act="' + esc(a) + '"'
      + (a === "confirm" && box.suggestion ? ' data-est-id="' + esc(box.suggestion.id) + '"' : "")
      + (SAVING ? " disabled" : "") + ">"
      + esc(a === "pick" ? box.pick_label : ACTION_LABEL[a]) + "</button>").join("");
    $("pd-est-actions").hidden = !box.actions.length;
    const open = !!PICK && PICK.row === p.key && PICK.key === box.key;
    $("pd-est-pick").hidden = !open;
    $("pd-est-options").innerHTML = open
      ? PICK.list.map((e) => estimateHtml(P.estimateLine(e), true)).join("") : "";
    $("pd-est-pmsg").textContent = open ? PICK.msg : "";
    $("pd-est-warn").textContent = open ? box.warn : "";
    $("pd-est-warn").hidden = !open || !box.warn;
    $("pd-est-msg").textContent = EST_MSG;
    $("pd-est-msg").hidden = !EST_MSG;
  }

  /** The picker's list for its search, closest to the job's name first. Only the latest search
   *  is shown when several are on their way. While the server says Dropbox is still being read
   *  for it, the same search is asked again (`tries` made so far), at most PICK_RETRY_MS.length
   *  times, so a folder read meanwhile shows without retyping. */
  async function loadPick(tries) {
    if (!PICK) return;
    const done = typeof tries === "number" ? tries : 0;
    const seq = ++PICK_SEQ;
    const want = PICK;
    // The job's Work type says which sheet a Dropbox estimate workbook is read on (#879).
    const qs = "?name=" + encodeURIComponent(want.name) + "&q=" + encodeURIComponent(want.q)
      + "&work_type=" + encodeURIComponent(want.work_type || "");
    let list = [];
    let msg = "";
    let again = false;
    try {
      const r = await api("/api/project-analytics/estimates" + qs);
      const body = await r.json().catch(() => null);
      if (r.ok && body && Array.isArray(body.estimates)) {
        list = body.estimates.filter((e) => e && typeof e === "object");
        again = body.pending === true && done < PICK_RETRY_MS.length;
        msg = again ? "Looking in Dropbox…"
          : body.pending === true ? "Dropbox is still being read. Search again in a minute."
            : list.length ? "" : "No estimate matches.";
      } else {
        msg = body && typeof body.detail === "string" ? body.detail
          : "Couldn't load the estimates just now.";
      }
    } catch (err) {
      msg = "Couldn't reach the server.";
    }
    if (seq !== PICK_SEQ || PICK !== want) return;
    PICK = Object.assign({}, want, { list: list, msg: msg });
    paint();
    if (again) {
      clearTimeout(PICK_RETRY);
      PICK_RETRY = setTimeout(() => loadPick(done + 1), PICK_RETRY_MS[done]);
    }
  }

  /** "Pick another", "Pick one" or "Change": open the picker for the job in the detail. */
  function openPick() {
    const p = DETAIL && rowByKey(DETAIL.key);
    if (!p) return;
    const box = P.estimateBox(p, true);
    clearTimeout(PICK_RETRY);
    PICK = { row: p.key, key: box.key, name: String(p.name || ""),
      work_type: String(p.work_type || ""), q: "", list: [], msg: "Loading estimates…" };
    EST_MSG = "";
    $("pd-est-q").value = "";
    paint();
    $("pd-est-q").focus();
    loadPick();
  }

  function closePick() {
    if (!PICK) return;
    clearTimeout(PICK_RETRY);
    PICK = null;
    paint();
    const first = $("pd-est-actions").querySelector("[data-est-act]");
    if (first) first.focus();
  }

  /** An admin's Yes, or their pick: saved on the server, which answers with the whole list. */
  function saveEstimate(key, draftId) {
    if (!key || !draftId) return;
    sendEstimate("/api/project-analytics/budget-link", { method: "POST",
      headers: Object.assign({ "Content-Type": "application/json" }, TW.authHeaders()),
      body: JSON.stringify({ key: key, draft_id: draftId }) },
    "Saved. This estimate is the job's budget from now on.");
  }

  /** "Use the automatic match": the confirmed link is removed on the server, which answers with
   *  the whole list, the job's budget found again by its Job number, then its name. */
  function removeEstimate(key) {
    if (!key) return;
    sendEstimate("/api/project-analytics/budget-link?key=" + encodeURIComponent(key),
      { method: "DELETE", headers: TW.authHeaders() },
      "Done. The job's budget is found by its Job number, then its name, again.");
  }

  async function sendEstimate(url, init, done) {
    if (SAVING) return;
    SAVING = true;
    EST_MSG = "Saving…";
    paint();
    try {
      const r = await api(url, init);
      if (r.ok) {
        await take(r);
        PICK = null;
        EST_MSG = done;
      } else {
        const body = await r.json().catch(() => null);
        EST_MSG = body && typeof body.detail === "string" ? body.detail
          : "Couldn't save just now. Try again in a minute.";
      }
    } catch (err) {
      EST_MSG = "Couldn't reach the server.";
    }
    SAVING = false;
    paint();
    const first = $("pd-est-actions").querySelector("[data-est-act]");
    (first || $("pd-title")).focus();
  }

  function onEstimateClick(e) {
    const act = e.target.closest("[data-est-act]");
    if (act && !act.disabled) {
      const p = DETAIL && rowByKey(DETAIL.key);
      const key = p ? P.estimateBox(p, true).key : "";
      if (act.dataset.estAct === "confirm") saveEstimate(key, act.dataset.estId || "");
      else if (act.dataset.estAct === "unlink") removeEstimate(key);
      else openPick();
      return;
    }
    const use = e.target.closest("[data-est-use]");
    if (use && PICK) saveEstimate(PICK.key, use.dataset.estUse || "");
  }

  /** Esc closes the picker when it is open, else the detail, only while it is in view: never
   *  from the Schedule, and never under the Schedule's details panel, which handles its own Esc. */
  function onEscape(e) {
    if (e.key !== "Escape" || !DETAIL || $("dlg").open || $("panel-pva").hidden) return;
    e.preventDefault();
    if (PICK) closePick();
    else closeDetail();
  }

  // ── the heading labels (Hanz, 2026-12-04) ─────────────────────────
  // A heading with data-help shows its label (P.headingHelp: where the figure comes from, what it
  // tells you) in the one box #pva-tip:
  //   * on mouse hover, staying while the mouse is over the heading or the label itself, and going
  //     a moment after it leaves both (WCAG 1.4.13: the label can be hovered and read);
  //   * on keyboard focus, going when the focus leaves. Focus from a mouse click or a tap shows
  //     nothing of its own, so a heading clicked, or a count pressed, lets its label go when the
  //     mouse leaves (TIP.keys: a key was the last thing pressed);
  //   * on a tap (a phone has no hover): the click shows it, and a tap anywhere else hides it. A
  //     count tile's tap presses the count, so its label is on the "?" in the tile's corner;
  //   * Escape hides it. With the focus on the heading, or on nothing that takes keys, it does
  //     nothing else: the job detail and the Schedule's details panel stay open until a second
  //     Escape. With the focus in a text box or a list (the search, the Hours a day), that box's
  //     own Escape still runs. A heading whose label was dismissed so does not show it again on
  //     hover until the mouse or the focus has left it.
  // The box is tied to its heading by aria-describedby while it shows. It sits under the heading,
  // above it when there is no room below, always inside the screen; inside a modal <dialog> (the
  // Schedule's details panel) it is moved into the dialog, which would otherwise cover it.
  // Delegated on the document, so headings drawn later need no wiring of their own.

  // A job's Projected total hours cell (data-source, its row's key) shows where its budget came
  // from (P.budgetSource) in the same box, the same ways (Hanz, 2026-12-05).

  /** A heading that shows the label of `key`: a button keeping the heading's own look. `html` is
   *  markup already escaped. js/project-calendar.js writes its details panel's the same way. */
  function tip(key, html) {
    return '<button type="button" class="tip" data-help="' + esc(key) + '">' + html + "</button>";
  }

  const TIP_GAP = 8;                   // px between the heading, its label and the screen's edge
  const TIP_LEAVE_MS = 150;            // the mouse may cross the gap onto the label meanwhile
  // keys: a key, not a pointer, was the last thing pressed. byKey: the label showing came from
  // keyboard focus, so it stays while the heading has the focus.
  const TIP = { at: null, dismissed: null, timer: 0, keys: true, byKey: false };

  const tipBox = () => $("pva-tip");
  const helpOf = (node) => (node && node.closest ? node.closest("[data-help], [data-source]") : null);
  const inTip = (node) => !!node && !!tipBox() && tipBox().contains(node);

  function showTip(target) {
    const words = target.dataset.source != null
      ? P.budgetSource(rowByKey(target.dataset.source))
      : P.headingHelp(target.dataset.help, DATA);
    const box = tipBox();
    if (!words || !box) return;
    clearTimeout(TIP.timer);
    if (TIP.at && TIP.at !== target) TIP.at.removeAttribute("aria-describedby");
    const host = target.closest("dialog") || document.body;
    if (box.parentNode !== host) host.appendChild(box);
    box.querySelector(".tip-from").textContent = words.from;
    box.querySelector(".tip-tells").textContent = words.tells;
    box.hidden = false;
    TIP.at = target;
    TIP.byKey = false;
    TIP.dismissed = null;
    target.setAttribute("aria-describedby", "pva-tip");
    placeTip();
  }

  function hideTip() {
    clearTimeout(TIP.timer);
    if (TIP.at) TIP.at.removeAttribute("aria-describedby");
    TIP.at = null;
    TIP.byKey = false;
    const box = tipBox();
    if (box) box.hidden = true;
  }

  /** Hide the label a moment from now, unless the keyboard put the focus on the heading. */
  function leaveTip() {
    clearTimeout(TIP.timer);
    TIP.timer = setTimeout(() => {
      if (TIP.at && !(TIP.byKey && document.activeElement === TIP.at)) hideTip();
    }, TIP_LEAVE_MS);
  }

  /** Under the heading, or above it when there is no room below, never past the screen's edge.
   *  A heading scrolled out of sight takes its label with it. */
  function placeTip() {
    const box = tipBox();
    if (!TIP.at || !box || box.hidden) return;
    const r = TIP.at.getBoundingClientRect();
    const vw = document.documentElement.clientWidth;
    const vh = window.innerHeight;
    if (r.bottom < 0 || r.top > vh || r.right < 0 || r.left > vw) { hideTip(); return; }
    const w = box.offsetWidth;
    const h = box.offsetHeight;
    let top = r.bottom + TIP_GAP;
    if (top + h > vh - TIP_GAP && r.top - TIP_GAP - h >= TIP_GAP) top = r.top - TIP_GAP - h;
    box.style.left = Math.max(TIP_GAP, Math.min(r.left, vw - w - TIP_GAP)) + "px";
    box.style.top = Math.max(TIP_GAP, Math.min(top, vh - h - TIP_GAP)) + "px";
  }

  /** After a repaint: the heading the label belongs to may be gone, or hidden with its view. */
  function recheckTip() {
    if (TIP.at && (!TIP.at.isConnected || !TIP.at.getClientRects().length)) hideTip();
    else placeTip();
  }

  document.addEventListener("pointerover", (e) => {
    if (e.pointerType === "touch") return;               // a tap shows it through focus or click
    if (inTip(e.target)) { clearTimeout(TIP.timer); return; }
    const t = helpOf(e.target);
    if (!t) return;
    if (t === TIP.at) clearTimeout(TIP.timer);
    else if (t !== TIP.dismissed) showTip(t);
  });
  document.addEventListener("pointerout", (e) => {
    if (e.pointerType === "touch") return;
    const to = e.relatedTarget;
    const t = helpOf(e.target);
    if (t && t === TIP.dismissed && !(to && t.contains(to))) TIP.dismissed = null;
    if (!TIP.at || !(t === TIP.at || inTip(e.target))) return;
    if (to && (TIP.at.contains(to) || inTip(to))) return;
    leaveTip();
  });
  window.addEventListener("keydown", () => { TIP.keys = true; }, true);
  window.addEventListener("pointerdown", () => { TIP.keys = false; }, true);
  document.addEventListener("focusin", (e) => {
    const t = helpOf(e.target);
    if (!t || t !== e.target || !TIP.keys) return;
    showTip(t);
    TIP.byKey = true;
  });
  document.addEventListener("focusout", (e) => {
    if (e.target === TIP.dismissed) TIP.dismissed = null;
    if (TIP.at && e.target === TIP.at && !TIP.at.matches(":hover")) hideTip();
  });
  document.addEventListener("click", (e) => {
    const t = helpOf(e.target);
    if (t && t.classList.contains("tip")) showTip(t);
  });
  document.addEventListener("pointerdown", (e) => {
    if (TIP.at && !TIP.at.contains(e.target) && !inTip(e.target)) hideTip();
  });
  // Escape hides the label first, before the job detail's or the details panel's own Escape: the
  // window's capture phase runs ahead of both, and preventDefault keeps the <dialog> open. A text
  // box or a list with the focus keeps its own Escape (the search box's clears it).
  const OWN_ESCAPE = "input, select, textarea, [contenteditable]";
  window.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || !TIP.at) return;
    const a = document.activeElement;
    const own = !!a && a !== TIP.at && a.matches(OWN_ESCAPE);
    TIP.dismissed = TIP.at;
    hideTip();
    if (own) return;
    e.preventDefault();
    e.stopPropagation();
  }, true);
  // ── the list's headings stay on screen (#902) ───────────────────────
  // project-calendar.html's .pva-pin says why the heading row that sticks under the top bar is a
  // copy. It is filled once from the table's own heading row (the headings never change), its
  // buttons out of the tab order: the keyboard uses the real ones.
  const PIN = { filled: false, widths: "" };

  function fillPin(pin, real) {
    const copy = pin.querySelector("table");
    copy.querySelector("colgroup").innerHTML = "<col>".repeat(real.rows[0].cells.length);
    const head = real.cloneNode(true);
    head.querySelectorAll("button").forEach((btn) => { btn.tabIndex = -1; });
    copy.appendChild(head);
    PIN.filled = true;
  }

  /** Show the copy while the table's own heading row is above the top bar and rows are still below
   *  it, then line it up: the table's width and each column's, and the sideways scroll. Runs on
   *  every scroll (the window's and the list's own sideways one), resize and paint; it writes the
   *  widths only when they changed. A label showing from the copy goes when the copy does. */
  function syncPin() {
    const pin = $("pva-pin");
    const table = $("pva-body").parentNode;
    if (!table || !table.tHead) return;          // no heading row to copy (the tests' stand-in DOM)
    if (!PIN.filled) fillPin(pin, table.tHead);
    const stick = parseFloat(getComputedStyle(pin).top) || 0;
    const t = table.getBoundingClientRect();
    const h = table.tHead.getBoundingClientRect();
    const show = table.getClientRects().length > 0 && h.top < stick && t.bottom > stick + h.height;
    // A focused row scrolls clear of the copy, however tall its headings wrap (a wider font wraps
    // them to more lines): the copy's real bottom, plus a little room.
    pin.parentElement.style.setProperty("--pin-bottom", Math.ceil(stick + h.height + 12) + "px");
    if (pin.hidden === show) pin.hidden = !show;
    if (!show) {
      if (TIP.at && pin.contains(TIP.at)) hideTip();
      return;
    }
    const ws = Array.from(table.tHead.rows[0].cells, (c) => c.getBoundingClientRect().width);
    const sig = t.width + "|" + ws.join(",");
    if (sig !== PIN.widths) {
      PIN.widths = sig;
      const copy = pin.querySelector("table");
      copy.style.width = t.width + "px";
      copy.querySelectorAll("col").forEach((col, i) => { col.style.width = ws[i] + "px"; });
    }
    pin.firstElementChild.scrollLeft = table.parentElement.scrollLeft;
  }
  // Ahead of placeTip, so a label follows the copy where it is now.
  window.addEventListener("scroll", syncPin, true);
  window.addEventListener("resize", syncPin);
  // A click or tap on the copy shows the label (the click listener above) but never focuses its
  // button: the copy is aria-hidden, and when it hides on a scroll up the focus would fall to the
  // page. Cancelling pointerdown stops the focus and leaves the click. Not `inert`, which would
  // stop the hover labels too.
  $("pva-pin").addEventListener("pointerdown", (e) => e.preventDefault());
  if (window.ResizeObserver && $("pva-body").parentNode) {
    new ResizeObserver(syncPin).observe($("pva-body").parentNode);
  }

  window.addEventListener("scroll", placeTip, true);
  window.addEventListener("resize", placeTip);
  $("dlg").addEventListener("close", hideTip);

  /** The Schedule's one question (js/project-calendar.js), by a bar's event id: open that job's
   *  detail ({opened: true}), or say what the details panel should ({opened: false, line}), the
   *  line "" while the list has not loaded, since the page cannot know the job is outside it. */
  function openEvent(id, barKey) {
    const found = P.pvaLookup(DATA, id);
    if (found.state === "found" && found.row.key != null) {
      openDetail(found.row.key, "schedule", barKey);
      return { opened: true, line: "" };
    }
    return { opened: false, line: found.state === "absent" ? P.notInPvaLine(DATA, id) : "" };
  }

  window.TWPva = { openEvent: openEvent };

  // ── wiring (delegated; CSP forbids inline handlers) ───────────────
  $("pva-refresh").addEventListener("click", refreshNow);
  $("pva-download").addEventListener("click", downloadNow);
  $("pva-hours-save").addEventListener("click", saveHours);
  $("pva-hours-n").addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); saveHours(); }
  });
  $("pva-sum").addEventListener("click", (e) => {
    const b = e.target.closest("[data-st]");
    if (b) setStatus(b.dataset.st);
  });
  $("pva-showall").addEventListener("click", clearStatus);
  $("pva-clear").addEventListener("click", clearFilters);
  $("pva-wt").addEventListener("change", (e) => setView({ work_type: e.target.value || "" }));
  $("pva-fm").addEventListener("change", (e) => setView({ foreman: e.target.value || "" }));
  $("pva-st").addEventListener("change", (e) => setView({ status: e.target.value || "" }));
  $("pva-per").addEventListener("change", (e) => setView({ per: Number(e.target.value) }));
  $("pva-pages").addEventListener("click", (e) => {
    const b = e.target.closest("[data-page]");
    if (b && !b.disabled) goPage(b.dataset.page, e.detail > 0);   // detail 0: the keyboard
  });
  $("pva-body").addEventListener("click", (e) => {
    // A link leaves; the Projected cell shows its budget's source (the label box's own click).
    if (e.target.closest("a, .tip")) return;
    const tr = e.target.closest("tr[data-key]");
    if (tr) openDetail(tr.dataset.key, "pva", "");
  });
  $("pd-back").addEventListener("click", closeDetail);
  $("pd-est").addEventListener("click", onEstimateClick);
  $("pd-est-cancel").addEventListener("click", closePick);
  let PICK_TIMER = 0;
  $("pd-est-q").addEventListener("input", (e) => {
    if (!PICK) return;
    PICK = Object.assign({}, PICK, { q: String(e.target.value || "").slice(0, 200) });
    clearTimeout(PICK_RETRY);
    clearTimeout(PICK_TIMER);
    PICK_TIMER = setTimeout(loadPick, 250);
  });
  document.addEventListener("keydown", onEscape);
  $("pva-q").value = VIEW.q;
  $("pva-q").addEventListener("input", (e) => setView({ q: e.target.value || "" }));
  $("pva-q").addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.target.value = ""; setView({ q: "" }); }
  });

  const tablist = document.querySelector('[role="tablist"]');
  tablist.addEventListener("click", (e) => {
    const b = e.target.closest('[role="tab"]');
    if (b) showTab(b.id.replace(/^tab-/, ""), false);
  });
  // The tab pattern's keys. Stopped here, so the Schedule's own arrow keys never page the calendar
  // because a tab had focus.
  tablist.addEventListener("keydown", (e) => {
    const ids = P.TABS.map((t) => t.id);
    const cur = ids.indexOf((e.target.id || "").replace(/^tab-/, ""));
    if (cur < 0) return;
    let next = -1;
    if (e.key === "ArrowRight") next = (cur + 1) % ids.length;
    else if (e.key === "ArrowLeft") next = (cur - 1 + ids.length) % ids.length;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = ids.length - 1;
    if (next < 0) return;
    e.preventDefault();
    e.stopPropagation();
    showTab(ids[next], true);
  });
  window.addEventListener("hashchange", () => showTab(P.tabFromHash(location.hash), false));

  // The Foremen tab's confirm (#953) answers with the whole response: both tabs show it at once.
  window.TWPlanVsActual = { use: (body) => { use(body); WRITES++; follow(); paint(); } };

  writeView();                         // the view's junk values leave the address at once
  showTab(P.tabFromHash(location.hash), false);
  paint();
  load();
  setInterval(() => { if (!document.hidden) load(); }, POLL_MS);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
})();
