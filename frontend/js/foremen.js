// Project Analytics, the Foremen tab (#952, spec #946): who brought finished jobs in under budget.
// Externalized (no inline scripts; CSP). Do not add inline handlers.
//
// WHAT THE SERVER HAS ALREADY DONE (GET /api/project-analytics, "foremen"; backend/pva_foremen.py).
// Every finished job of this Central year whose Actual hours came in below its Budgeted hours, credited to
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
// JOBS WITH NO BUDGET. The "No budget in Raken" count opens a list of those jobs: Job number, name,
// Deadline and why (P.foremenNoBudget). A budget is added in Raken, so the list has no buttons.
//
// The page writes nothing. Every text value is escaped; styling is by class only.
(function () {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const P = window.TWProjCal;

  let DATA = null;                     // the last good response Plan vs Actual took
  let LOAD_ERR = "";                   // why the last read failed, if it did
  let PERIOD = P.FOREMEN_PERIOD;       // This year
  let LAST_SIG = "";                   // anti-blink: skip identical repaints
  let NB_OPEN = false;                 // the no-Budget list is open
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
  // Hours under is a bar and its number. The whole bar (.fm-track) is the Budgeted hours, its grey fill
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

  /** Budgeted hours, Actual hours, the Hours under bar and % under: the last four cells of a row. `row`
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

  /** Budgeted hours and Actual hours as a small list under a card's bar. */
  function figuresHtml(x) {
    return '<dl class="fm-card-figs"><div><dt>Budgeted hours</dt><dd>' + esc(x.budget) + "</dd></div>"
      + "<div><dt>Actual hours</dt><dd>" + esc(x.actual) + "</dd></div></dl>";
  }

  /** One Foreman as a phone card, in the table's order: name and % under, the job (or how many
   *  jobs), the bar, Budgeted hours and Actual hours; with more than one job, each job under it with its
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
      + '<p class="fm-card-sub">Budgeted hours ' + esc(r.budget) + " · Actual hours " + esc(r.actual)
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

  /** One job on the no-budget list: Job number and name, Deadline and why. */
  function noBudgetHtml(r) {
    return '<li class="fm-nb-job" data-key="' + esc(r.key) + '">'
      + '<p class="fm-nb-head">' + (r.number ? '<span class="jn">' + esc(r.number) + "</span> " : "")
      + '<span class="jname">' + esc(r.name) + "</span></p>"
      + '<p class="fm-nb-facts"><span class="dd">' + esc(r.deadline) + "</span> · "
      + '<span class="fm-nb-why">' + esc(r.why) + "</span></p></li>";
  }

  /** The no-budget list (open or not), for the period picked. */
  function paintNoBudget(v) {
    const rows = DATA ? P.foremenNoBudget(DATA, PERIOD) : [];
    // A period with no such job closes the list: only pressing the count opens it again.
    if (v && !rows.length) NB_OPEN = false;
    const open = NB_OPEN && !!rows.length && !!v;
    $("fm-nb").hidden = !open;
    $("fm-nb-list").innerHTML = open ? rows.map(noBudgetHtml).join("") : "";
  }

  function paint() {
    const sig = JSON.stringify([DATA, LOAD_ERR, PERIOD, NB_OPEN]);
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
    // The no-budget count opens its jobs (#953); the other counts are counts only.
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

  $("panel-foremen").addEventListener("click", (e) => {
    if (!e.target.closest("[data-fm-open]")) return;
    NB_OPEN = !NB_OPEN;
    paint();
    const again = $("fm-out-list").querySelector("[data-fm-open]");
    if (again) again.focus();
  });

  $("fm-period").addEventListener("change", (e) => {
    PERIOD = String(e.target.value || P.FOREMEN_PERIOD);
    paint();
  });

  /** Plan vs Actual's hand-over: the last good response, and why the last read failed, if it did.
   *  A failed read keeps the last good response, as Plan vs Actual does. */
  function take(data, err) {
    const why = typeof err === "string" ? err : "";
    if (data === DATA && why === LOAD_ERR) return;
    if (data && typeof data === "object") DATA = data;
    LOAD_ERR = why;
    paint();
  }

  window.TWForemen = { take: take };
  paint();
})();
