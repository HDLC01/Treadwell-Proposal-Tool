// Project Analytics, the Foremen tab (#952, spec #946): who brought finished jobs in under budget.
// Externalized (no inline scripts; CSP). Do not add inline handlers.
//
// WHAT THE SERVER HAS ALREADY DONE (GET /api/project-analytics, "foremen"; backend/pva_foremen.py).
// Every finished job of this Central year whose Actual hours came in below its Budget, credited to
// one Foreman, and every job left out with its Deadline and reason. Worked out from the cached
// calendar and the kept Raken reads: opening the page never calls Raken.
//
// WHAT THIS PAGE DOES. The period dropdown (This month, This quarter, This year; opens on This
// year) keeps the jobs whose Deadline falls in it; the core (P.foremenView) adds up each Foreman's
// jobs, works out % under and sorts, and counts the jobs left out by reason. Picking a period is a
// filter on data the page already has: it never asks the server again.
//
// WHERE THE DATA COMES FROM. js/plan-vs-actual.js owns the one GET and its five-minute poll and hands
// every response it takes to window.TWForemen.take(data, error), so the two tabs never read twice.
// This script loads first, so the hand-over is in place before Plan vs Actual's first paint.
//
// FIXING A MISSING BUDGET (#953, decision 6 on #946). The "No found or confirmed Budget" count
// opens a list of those jobs: Job number, name, Deadline and why (P.foremenNoBudget). An admin
// says Yes to a suggested estimate, or picks one, with Plan vs Actual's own confirm: the same
// admin-only routes (GET /api/project-analytics/estimates, POST and DELETE
// /api/project-analytics/budget-link). The answer is the whole response, handed to Plan vs Actual
// (window.TWPlanVsActual.use), which hands it back here: the job leaves the list and, under budget,
// shows under its Foreman at once. Everyone else reads the list with no button.
//
// The page's only writes are that admin's choices. Every text value is escaped; styling is by
// class only.
(function () {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const P = window.TWProjCal;

  // Every request waits for sign-in, then sends the headers (as js/plan-vs-actual.js's).
  const api = async (path, init) => {
    try { if (window.TWAuth && window.TWAuth.ready) await window.TWAuth.ready; } catch {}
    return fetch(TW.resolveApiBase() + path, Object.assign({ headers: TW.authHeaders() }, init));
  };

  let DATA = null;                     // the last good response Plan vs Actual took
  let LOAD_ERR = "";                   // why the last read failed, if it did
  let PERIOD = P.FOREMEN_PERIOD;       // This year
  let LAST_SIG = "";                   // anti-blink: skip identical repaints
  let NB_OPEN = false;                 // the no-Budget list is open
  // Its last word: saving, saved, or why not. Kept until the list closes, the period changes or
  // the next read of the figures that is not the save's own answer (OWN) arrives.
  let NB_MSG = "";
  let OWN = null;
  let SAVING = false;
  // The estimate picker while it is open for a job on the list: {job, key, name, work_type, title,
  // q, list, msg}. `key` is the budget's link key, the one Plan vs Actual's confirm takes.
  let PICK = null;
  let PICK_SEQ = 0;                    // only the latest picker search is shown
  // While the server says Dropbox reads for the search are pending, the same search is asked again
  // after each of these waits (as Plan vs Actual's picker does).
  const PICK_RETRY_MS = [1000, 2000, 3000, 4000];
  let PICK_RETRY = 0;
  let PICK_TIMER = 0;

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

  function showState(title, text) {
    $("fm-state").innerHTML = "<b>" + esc(title) + "</b>" + esc(text || "");
    $("fm-state").hidden = false;
    $("fm-main").hidden = true;
    $("fm-count").textContent = "";
  }

  function showAlert(text) {
    $("fm-alert").textContent = text || "";
    $("fm-alert").hidden = !text;
  }

  // ── the table and the phone's cards (option A, Hanz 2026-12-16) ──
  // Hours under is a bar and its number. The whole bar (.fm-track) is the Budget, its grey fill
  // (.fm-fill) the Actual hours, the green rest the Hours under; the number at its end is the
  // Hours under. Every figure is also text in its own cell or line, so the bar is aria-hidden.
  // The fill's width is set through the CSSOM (paintFills): the CSP forbids style attributes.

  /** A bar and its number. `fill` is the core's percent (0 to 100); 0 draws no fill. */
  function barHtml(x, unit) {
    return '<span class="fm-hu"><span class="fm-track" aria-hidden="true">'
      + (x.fill > 0 ? '<i class="fm-fill" data-w="' + esc(x.fill) + '"></i>' : "")
      + '</span><b class="fm-hu-n">' + esc(x.under)
      + (unit ? " <small>under</small>" : "") + "</b></span>";
  }

  /** A job's number and name. */
  function jobHtml(r) {
    return (r.number ? '<span class="jn">' + esc(r.number) + "</span> " : "")
      + '<span class="jname">' + esc(r.name) + "</span>";
  }

  /** Budget, Actual hours, the Hours under bar and % under: the last four cells of a row. `row`
   *  says which figures are bold: "sum" (a Foreman's total row) all of them, "solo" (a one-job
   *  Foreman's one row) only % under, so a one-job row never reads as a total; a job under a total
   *  row none. The Hours under number is always bold (.fm-hu-n). */
  function figureCells(x, row) {
    const b = (s, on) => (on ? "<b>" + esc(s) + "</b>" : esc(s));
    const sum = row === "sum";
    return '<td class="num">' + b(x.budget, sum) + "</td>"
      + '<td class="num rk">' + b(x.actual, sum) + "</td>"
      + '<td class="fm-under">' + barHtml(x, false) + "</td>"
      + '<td class="num">' + b(x.percent, sum || row === "solo") + "</td>";
  }

  /** One Foreman's <tbody>. With one job, one row: their name with the job under it, then that
   *  job's figures. With more, their total row first (name, how many jobs, the totals, on a light
   *  wash), then a row per job with a thinner bar. No row opens anything (figures only, spec #946
   *  decision 13), so none carries a data-key: the mark Plan vs Actual's rows use for "click to
   *  open". */
  function groupHtml(f) {
    if (f.rows.length === 1) {
      const r = f.rows[0];
      return '<tbody class="fm-group"><tr class="fm-row fm-solo">'
        + '<th scope="row"><span class="fm-name">' + esc(f.name) + "</span>"
        + '<span class="fm-jobline">' + jobHtml(r) + "</span></th>"
        + '<td><span class="dd">' + esc(r.deadline) + "</span></td>"
        + figureCells(f, "solo") + "</tr></tbody>";
    }
    const head = '<tr class="fm-row fm-sum">'
      + '<th scope="rowgroup"><span class="fm-name">' + esc(f.name) + "</span>"
      + "<small>" + esc(f.jobs) + "</small></th>"
      + "<td></td>" + figureCells(f, "sum") + "</tr>";
    const rows = f.rows.map((r) => '<tr class="fm-job-row">'
      + '<td class="fm-job">' + jobHtml(r) + "</td>"
      + '<td><span class="dd">' + esc(r.deadline) + "</span></td>"
      + figureCells(r, "job") + "</tr>").join("");
    return '<tbody class="fm-group">' + head + rows + "</tbody>";
  }

  /** Budget and Actual hours as a small list under a card's bar. */
  function figuresHtml(x) {
    return '<dl class="fm-card-figs"><div><dt>Budget</dt><dd>' + esc(x.budget) + "</dd></div>"
      + "<div><dt>Actual hours</dt><dd>" + esc(x.actual) + "</dd></div></dl>";
  }

  /** One Foreman as a phone card, in the table's order: name and % under, the job (or how many
   *  jobs), the bar, Budget and Actual hours; with more than one job, each job under it with its
   *  own thinner bar and its figures in one line. */
  function cardHtml(f) {
    const one = f.rows.length === 1 ? f.rows[0] : null;
    const head = '<div class="fm-card-head"><p class="fm-name">' + esc(f.name) + "</p>"
      + '<span class="fm-card-pct">' + esc(f.percent) + " under</span></div>";
    const what = one
      ? '<p class="fm-card-job">' + jobHtml(one) + '<span class="dd">Deadline '
        + esc(one.deadline) + "</span></p>"
      : '<p class="fm-card-job fm-card-n">' + esc(f.jobs) + "</p>";
    const jobs = one ? "" : '<ul class="fm-card-jobs">' + f.rows.map((r) => "<li>"
      + '<p class="fm-card-job">' + jobHtml(r) + '<span class="dd">Deadline ' + esc(r.deadline)
      + "</span></p>" + barHtml(r, true)
      + '<p class="fm-card-sub">Budget ' + esc(r.budget) + " · Actual hours " + esc(r.actual)
      + " · " + esc(r.percent) + " under</p></li>").join("") + "</ul>";
    return '<li class="fm-card">' + head + what + barHtml(f, true) + figuresHtml(f) + jobs
      + "</li>";
  }

  /** The fills' widths, through the CSSOM: a percent from 0 to 100, else none. */
  function paintFills(root) {
    root.querySelectorAll(".fm-fill[data-w]").forEach((el) => {
      const n = Number(el.dataset.w);
      el.style.width = isFinite(n) && n >= 0 && n <= 100 ? n + "%" : "";
    });
  }

  /** One estimate as a list item: its name, Job number, a Dropbox workbook's file name and its
   *  man-hours, and in the picker a button that chooses it. */
  function estimateHtml(e, use) {
    return '<li><span class="pd-est-name">' + esc(e.name) + "</span>"
      + (e.job_number ? '<span class="jn">' + esc(e.job_number) + "</span>" : "")
      + (e.file_label ? '<span class="pd-est-file">' + esc(e.file_label) + "</span>" : "")
      + '<span class="pd-est-hours">' + esc(e.hours) + "</span>"
      + (use ? '<button type="button" class="btn" data-fm-use="' + esc(e.id) + '">'
        + "Use this estimate</button>" : "") + "</li>";
  }

  const ACTION_LABEL = { confirm: "Yes", change: "Change", unlink: "Use the automatic match" };
  /** One job on the no-Budget list: Job number and name, Deadline and why, then the estimate box
   *  Plan vs Actual's job detail shows (the suggestion, and an admin's buttons). */
  function noBudgetHtml(r) {
    const box = r.box;
    const list = box.suggestion ? [box.suggestion] : box.estimates;
    const acts = box.actions.map((a) => '<button type="button" class="btn'
      + (a === "confirm" ? " primary" : "") + '" data-fm-act="' + esc(a) + '" data-fm-key="'
      + esc(box.key) + '" data-fm-job="' + esc(r.key) + '"'
      + (a === "confirm" && box.suggestion ? ' data-fm-id="' + esc(box.suggestion.id) + '"' : "")
      + (SAVING ? " disabled" : "") + ">"
      + esc(a === "pick" ? box.pick_label : ACTION_LABEL[a]) + "</button>").join("");
    return '<li class="fm-nb-job" data-key="' + esc(r.key) + '">'
      + '<p class="fm-nb-head">' + (r.number ? '<span class="jn">' + esc(r.number) + "</span> " : "")
      + '<span class="jname">' + esc(r.name) + "</span></p>"
      + '<p class="fm-nb-facts"><span class="dd">' + esc(r.deadline) + "</span> · "
      + '<span class="fm-nb-why">' + esc(r.why) + "</span></p>"
      + (box.line && box.line !== r.why ? '<p class="pd-est-line">' + esc(box.line) + "</p>" : "")
      + (list.length ? '<ul class="pd-est-list">'
        + list.map((e) => estimateHtml(e, false)).join("") + "</ul>" : "")
      + (box.reason ? '<p class="pd-est-msg">' + esc(box.reason) + "</p>" : "")
      + (box.skipped ? '<p class="pd-est-msg">' + esc(box.skipped) + "</p>" : "")
      + (acts ? '<div class="pd-est-actions">' + acts + "</div>" : "") + "</li>";
  }

  /** The no-Budget list (open or not), the picker and the last word, for the period picked. */
  function paintNoBudget(v) {
    const rows = DATA ? P.foremenNoBudget(DATA, PERIOD, isAdmin()) : [];
    // A period with no such job closes the list: only pressing the count opens it again.
    if (v && !rows.length) NB_OPEN = false;
    if (PICK && !rows.some((r) => r.key === PICK.job)) PICK = null;
    const open = NB_OPEN && !!rows.length && !!v;
    $("fm-nb").hidden = !open;
    $("fm-nb-list").innerHTML = open ? rows.map(noBudgetHtml).join("") : "";
    $("fm-nb-msg").textContent = NB_MSG;
    $("fm-nb-msg").hidden = !NB_MSG;
    paintPick();
  }

  /** The picker: shown while open for a job on the open list. Its search box is left alone, so a
   *  repaint never overwrites what the admin typed. */
  function paintPick() {
    const open = !!PICK && !$("fm-nb").hidden;
    $("fm-pick").hidden = !open;
    $("fm-pick-title").textContent = open ? PICK.title : "";
    $("fm-pick-options").innerHTML = open
      ? PICK.list.map((e) => estimateHtml(P.estimateLine(e), true)).join("") : "";
    $("fm-pick-msg").textContent = open ? PICK.msg : "";
  }

  function paint() {
    paintPick();
    const sig = JSON.stringify([DATA, LOAD_ERR, PERIOD, NB_OPEN, NB_MSG, SAVING, isAdmin(),
      PICK ? PICK.job : ""]);
    if (sig === LAST_SIG) return;
    LAST_SIG = sig;
    $("fm-period").value = PERIOD;
    $("fm-asof").textContent = DATA ? P.foremenAsOf(DATA) : "";
    if (!DATA) {
      showAlert("");
      if (LOAD_ERR) {
        showState("Couldn't load the Foremen figures", LOAD_ERR + " It will try again in a few minutes.");
      } else {
        showState("Loading the Foremen figures…", "");
      }
      paintNoBudget(null);
      return;
    }
    if (DATA.connected === false) {
      showAlert("");
      showState("The Treadwell Projects calendar is not connected yet",
        "Once it is connected, the Foremen figures show here.");
      paintNoBudget(null);
      return;
    }
    const st = P.foremenState(DATA);
    if (!st.show) {
      showAlert(LOAD_ERR ? "Couldn't refresh just now (" + LOAD_ERR + ")." : "");
      showState(st.title, st.text);
      paintNoBudget(null);
      return;
    }
    const notice = [];
    // A saved copy of the calendar already says what is shown (st.notice), as on Plan vs Actual.
    if (LOAD_ERR && !DATA.stale) {
      notice.push("Couldn't refresh just now (" + LOAD_ERR + "). Showing what was loaded before.");
    }
    if (st.notice) notice.push(st.notice);
    showAlert(notice.join(" "));

    const v = P.foremenView(DATA, PERIOD);
    $("fm-state").hidden = true;
    $("fm-main").hidden = false;
    const jobs = v.foremen.reduce((n, f) => n + f.rows.length, 0);
    $("fm-count").textContent = v.foremen.length
      ? v.foremen.length + (v.foremen.length === 1 ? " Foreman, " : " Foremen, ")
        + jobs + (jobs === 1 ? " job" : " jobs") + " under budget"
      : "";
    const table = $("fm-table");
    table.querySelectorAll("tbody").forEach((b) => b.remove());
    table.insertAdjacentHTML("beforeend", v.foremen.map(groupHtml).join(""));
    table.hidden = !v.foremen.length;
    $("fm-cards").innerHTML = v.foremen.map(cardHtml).join("");
    $("fm-cards").hidden = !v.foremen.length;
    $("fm-key").hidden = !v.foremen.length;
    // The headings' labels for when the cards stand in for the table (shown by the page's CSS).
    $("fm-card-help").hidden = !v.foremen.length;
    paintFills(table);
    paintFills($("fm-cards"));
    $("fm-empty").textContent = v.empty;
    $("fm-empty").hidden = !v.empty;
    // The no-Budget count opens its jobs (#953); the other counts are counts only.
    $("fm-out-list").innerHTML = v.left_out.map((x) => (x.reason === "no_budget"
      ? '<li class="fm-out-opens"><button type="button" class="fm-out-open"'
        + ' data-fm-open="no_budget" aria-controls="fm-nb" aria-expanded="'
        + (NB_OPEN ? "true" : "false") + '">' + esc(x.label) + ": <b>" + esc(x.count)
        + "</b></button></li>"
      : "<li>" + esc(x.label) + ": <b>" + esc(x.count) + "</b></li>")).join("");
    $("fm-out-list").hidden = !v.left_out.length;
    $("fm-out-empty").textContent = v.left_out_empty;
    $("fm-out-empty").hidden = !v.left_out_empty;
    paintNoBudget(v);
  }

  // ── fixing a missing Budget (#953) ────────────────────────────────
  /** The picker's list for its search, closest to the job's name first; only the latest search is
   *  shown. While the server says Dropbox is still being read for it, the same search is asked
   *  again (`tries` made so far), at most PICK_RETRY_MS.length times. */
  async function loadPick(tries) {
    if (!PICK) return;
    const done = typeof tries === "number" ? tries : 0;
    const seq = ++PICK_SEQ;
    const want = PICK;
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
    paintPick();
    if (again) {
      clearTimeout(PICK_RETRY);
      PICK_RETRY = setTimeout(() => loadPick(done + 1), PICK_RETRY_MS[done]);
    }
  }

  /** "Pick another", "Pick one" or "Change" on a job of the list: open the picker for it. */
  function openPick(jobKey) {
    const r = P.foremenNoBudget(DATA, PERIOD, true).find((x) => x.key === jobKey);
    if (!r) return;
    clearTimeout(PICK_RETRY);
    PICK = { job: r.key, key: r.box.key, name: r.name, work_type: r.work_type,
      title: "Pick the estimate for " + (r.number ? r.number + " " : "") + r.name,
      q: "", list: [], msg: "Loading estimates…" };
    NB_MSG = "";
    $("fm-pick-q").value = "";
    paint();
    $("fm-pick-q").focus();
    loadPick();
  }

  function closePick() {
    if (!PICK) return;
    const job = PICK.job;
    clearTimeout(PICK_RETRY);
    PICK = null;
    paint();
    const back = $("fm-nb-list").querySelector('[data-fm-act="pick"][data-fm-job="'
      + CSS.escape(job) + '"]');
    if (back) back.focus();
  }

  /** Hand a good answer to Plan vs Actual, which shows it and hands it back here (take). */
  function handOver(body) {
    if (window.TWPlanVsActual && typeof window.TWPlanVsActual.use === "function") {
      window.TWPlanVsActual.use(body);
    } else {
      take(body, "");
    }
  }

  async function send(url, init, done) {
    if (SAVING) return;
    SAVING = true;
    NB_MSG = "Saving…";
    paint();
    try {
      const r = await api(url, init);
      const body = await r.json().catch(() => null);
      if (r.ok && body && typeof body === "object" && body.ok !== false) {
        clearTimeout(PICK_RETRY);
        PICK = null;
        NB_MSG = done;
        SAVING = false;
        OWN = body;
        handOver(body);
      } else {
        NB_MSG = body && typeof body.detail === "string" ? body.detail
          : "Couldn't save just now. Try again in a minute.";
      }
    } catch (err) {
      NB_MSG = "Couldn't reach the server.";
    }
    SAVING = false;
    paint();
    $("fm-nb-msg").focus();
  }

  /** An admin's Yes, or their pick: Plan vs Actual's confirm, which answers with everything. */
  function saveEstimate(key, draftId) {
    if (!key || !draftId) return;
    send("/api/project-analytics/budget-link", { method: "POST",
      headers: Object.assign({ "Content-Type": "application/json" }, TW.authHeaders()),
      body: JSON.stringify({ key: key, draft_id: draftId }) },
    "Saved. This estimate is the job's budget from now on.");
  }

  /** "Use the automatic match" on a job whose confirmed estimate has no man-hours. */
  function removeEstimate(key) {
    if (!key) return;
    send("/api/project-analytics/budget-link?key=" + encodeURIComponent(key),
      { method: "DELETE", headers: TW.authHeaders() },
      "Done. The job's budget is found by its Job number, then its name, again.");
  }

  $("panel-foremen").addEventListener("click", (e) => {
    const opener = e.target.closest("[data-fm-open]");
    if (opener) {
      NB_OPEN = !NB_OPEN;
      if (!NB_OPEN) { clearTimeout(PICK_RETRY); PICK = null; NB_MSG = ""; }
      paint();
      const again = $("fm-out-list").querySelector("[data-fm-open]");
      if (again) again.focus();
      return;
    }
    const act = e.target.closest("[data-fm-act]");
    if (act && !act.disabled) {
      const a = act.dataset.fmAct;
      if (a === "confirm") saveEstimate(act.dataset.fmKey || "", act.dataset.fmId || "");
      else if (a === "unlink") removeEstimate(act.dataset.fmKey || "");
      else openPick(act.dataset.fmJob || "");
      return;
    }
    const use = e.target.closest("[data-fm-use]");
    if (use && PICK && !SAVING) saveEstimate(PICK.key, use.dataset.fmUse || "");
  });
  $("fm-pick-cancel").addEventListener("click", closePick);
  $("fm-pick-q").addEventListener("input", (e) => {
    if (!PICK) return;
    PICK = Object.assign({}, PICK, { q: String(e.target.value || "").slice(0, 200) });
    clearTimeout(PICK_RETRY);
    clearTimeout(PICK_TIMER);
    PICK_TIMER = setTimeout(loadPick, 250);
  });
  $("fm-pick-q").addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closePick(); }
  });

  $("fm-period").addEventListener("change", (e) => {
    PERIOD = String(e.target.value || P.FOREMEN_PERIOD);
    if (!SAVING) NB_MSG = "";
    paint();
  });

  /** Plan vs Actual's hand-over: the last good response, and why the last read failed, if it did.
   *  A failed read keeps the last good response, as Plan vs Actual does. */
  function take(data, err) {
    const why = typeof err === "string" ? err : "";
    if (data === DATA && why === LOAD_ERR) return;
    if (data && typeof data === "object" && data !== DATA && data !== OWN && !SAVING) NB_MSG = "";
    if (data && typeof data === "object") DATA = data;
    LOAD_ERR = why;
    paint();
  }

  window.TWForemen = { take: take };
  paint();
})();
