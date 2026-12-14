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
// Read only: nothing here writes. Every text value is escaped; styling is by class only.
(function () {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const P = window.TWProjCal;

  let DATA = null;                     // the last good response Plan vs Actual took
  let LOAD_ERR = "";                   // why the last read failed, if it did
  let PERIOD = P.FOREMEN_PERIOD;       // This year
  let LAST_SIG = "";                   // anti-blink: skip identical repaints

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

  /** One Foreman's <tbody>: their row first (name, how many jobs, and the totals), their jobs
   *  under it. The job rows open nothing (figures only, spec #946 decision 13), so they carry no
   *  data-key: that is the mark Plan vs Actual's rows use for "click to open". */
  function groupHtml(f) {
    const head = '<tr class="fm-row">'
      + '<th scope="rowgroup"><span class="fm-name">' + esc(f.name) + "</span>"
      + "<small>" + esc(f.jobs) + "</small></th>"
      + "<td></td>"
      + '<td class="num">' + esc(f.budget) + "</td>"
      + '<td class="num rk">' + esc(f.actual) + "</td>"
      + '<td class="num"><b>' + esc(f.under) + "</b></td>"
      + '<td class="num"><b>' + esc(f.percent) + "</b></td></tr>";
    const rows = f.rows.map((r) => '<tr class="fm-job-row">'
      + '<td class="fm-job">' + (r.number ? '<span class="jn">' + esc(r.number) + "</span> " : "")
      + '<span class="jname">' + esc(r.name) + "</span></td>"
      + '<td><span class="dd">' + esc(r.deadline) + "</span></td>"
      + '<td class="num">' + esc(r.budget) + "</td>"
      + '<td class="num rk">' + esc(r.actual) + "</td>"
      + '<td class="num">' + esc(r.under) + "</td>"
      + '<td class="num">' + esc(r.percent) + "</td></tr>").join("");
    return '<tbody class="fm-group">' + head + rows + "</tbody>";
  }

  function paint() {
    const sig = JSON.stringify([DATA, LOAD_ERR, PERIOD]);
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
      return;
    }
    if (DATA.connected === false) {
      showAlert("");
      showState("The Treadwell Projects calendar is not connected yet",
        "Once it is connected, the Foremen figures show here.");
      return;
    }
    const st = P.foremenState(DATA);
    if (!st.show) {
      showAlert(LOAD_ERR ? "Couldn't refresh just now (" + LOAD_ERR + ")." : "");
      showState(st.title, st.text);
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
    $("fm-empty").textContent = v.empty;
    $("fm-empty").hidden = !v.empty;
    $("fm-out-list").innerHTML = v.left_out.map((x) => "<li>" + esc(x.label) + ": <b>"
      + esc(x.count) + "</b></li>").join("");
    $("fm-out-list").hidden = !v.left_out.length;
    $("fm-out-empty").textContent = v.left_out_empty;
    $("fm-out-empty").hidden = !v.left_out_empty;
  }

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
