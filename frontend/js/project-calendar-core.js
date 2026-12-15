// Project Calendar engine: pure functions, no DOM, no fetch.
// Externalized (CSP: no inline scripts). Do not add inline scripts.
//
// WHAT THIS FILE KNOWS. The Project Calendar is a read-only view of the crews' Google calendar,
// "Treadwell Projects". The server has already parsed each event's free-text title into a Job
// number, Crew size, Mobilization and Foreman, and already turned Google's dates into inclusive
// Central days ("start" and "last_day", both "YYYY-MM-DD"). What is left for the page is layout and
// arithmetic, and all of it lives here so it can be pinned under node
// (backend/tests/test_project_calendar_core_js.py):
//
//   * laying a multi-day Mobilization across the visible weeks, so a bar spans its day columns
//     and wraps onto the next week row instead of being drawn once per day;
//   * stacking bars that overlap into lanes, so two crews on the same days never draw on top of
//     each other;
//   * workdays (Monday to Friday; a weekend never counts) and workdays left from a Central today;
//   * whether a Deadline has passed, is today, or is still ahead;
//   * the text filter, and the Work type a bar's colour stands for;
//   * which of the three tabs (Plan vs Actual, Schedule, Foremen) the address opens, and the
//     wording and search of the Plan vs Actual rows, which the SERVER builds (GET
//     /api/project-analytics);
//   * the Foremen tab's period, sums, order and left-out counts over the server's Foremen
//     figures (#952).
//
// DATES. Every day here is a "YYYY-MM-DD" string on the America/Chicago calendar, and the
// arithmetic is calendar-core.js's (TWCal): parse as UTC midnight, step in whole UTC days, so no
// daylight-saving change can produce a 23- or 25-hour day. The page loads calendar-core.js first;
// under node this file requires it from beside itself. The one place a clock is read is
// centralToday(), and it reads it through Intl with timeZone America/Chicago: the dev box runs about
// thirteen hours ahead of Central, so a naive local date is tomorrow for half of every day.
(function (root, factory) {
  var K = root && root.TWCal;
  if (!K && typeof require === "function") K = require("./calendar-core.js");
  var api = factory(K);
  if (root) root.TWProjCal = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;   // node, for tests
})(typeof self !== "undefined" ? self : this, function (K) {
  "use strict";

  var BIZ_TZ = "America/Chicago";

  // The two views this page offers. A one-week view would cut nearly every Mobilization in half,
  // so it is left out; the ids are calendar-core's, so its range and paging functions apply as-is.
  var MODES = [
    { id: "two", label: "Two weeks" },
    { id: "month", label: "Month" },
  ];

  // Google's own event palette, the fallback when an event arrives without `color` filled in.
  // Every bar is a job's Duration; its colour is the Work type (Darrin, Operations, 2026-11-12).
  var GOOGLE_COLORS = {
    "1": "#7986cb", "2": "#33b679", "3": "#8e24aa", "4": "#e67c73", "5": "#f6bf26",
    "6": "#f4511e", "7": "#039be5", "8": "#616161", "9": "#3f51b5", "10": "#0b8043",
    "11": "#d50000",
  };
  // The words shown for a job whose colour has no Work type (the server sends work_type: null).
  // Which colour is which Work type is the server's alone: see `work_types` in each response.
  var WORK_TYPE_UNKNOWN_LABEL = "Work type unknown";

  // ── days ─────────────────────────────────────────────────────────────
  var _dayFmt = null;
  /** Today on the Central calendar. `now` is injectable so tests can pin the clock. */
  function centralToday(now) {
    if (!_dayFmt) {
      // "en-CA" formats as YYYY-MM-DD.
      _dayFmt = new Intl.DateTimeFormat("en-CA", {
        timeZone: BIZ_TZ, year: "numeric", month: "2-digit", day: "2-digit",
      });
    }
    return _dayFmt.format(now || new Date());
  }

  function validDay(day) {
    return typeof day === "string" && !isNaN(K.ms(day));
  }

  /** The event's inclusive span, or null when it has no usable start.
   *  A missing or impossible last day is read as a one-day event rather than dropped: the page
   *  must never lose an event the server sent. */
  function spanOf(ev) {
    if (!ev || !validDay(ev.start)) return null;
    var last = validDay(ev.last_day) && K.diffDays(ev.start, ev.last_day) >= 0
      ? ev.last_day : ev.start;
    return { start: ev.start, last: last };
  }

  /** Monday to Friday. */
  function isWorkday(day) {
    var w = K.dow(day);
    return w >= 1 && w <= 5;
  }

  /** Workdays from `a` to `b`, both inclusive. 0 when b is before a or either is malformed.
   *  Counted with whole weeks plus a short walk, so a year-long event costs nothing. */
  function workdaysBetween(a, b) {
    if (!validDay(a) || !validDay(b)) return 0;
    var total = K.diffDays(a, b) + 1;
    if (total <= 0) return 0;
    var weeks = Math.floor(total / 7);
    var count = weeks * 5;
    var d = K.addDays(a, weeks * 7);
    for (var i = 0; i < total % 7; i++) {
      if (isWorkday(d)) count++;
      d = K.addDays(d, 1);
    }
    return count;
  }

  /** Workdays the event covers, start to last day. */
  function workdaysOf(ev) {
    var s = spanOf(ev);
    return s ? workdaysBetween(s.start, s.last) : 0;
  }

  /** Workdays still ahead of the crew on this event, counting today if today is a workday.
   *  Before the event starts this is all of its workdays; after its last day it is 0, never
   *  negative. */
  function workdaysLeft(ev, today) {
    var s = spanOf(ev);
    if (!s || !validDay(today)) return 0;
    if (K.diffDays(today, s.last) < 0) return 0;
    var from = K.diffDays(s.start, today) > 0 ? today : s.start;
    return workdaysBetween(from, s.last);
  }

  /** "overdue" (the Deadline has passed), "today", "upcoming", or null when there is none. */
  function deadlineStatus(deadline, today) {
    if (!validDay(deadline) || !validDay(today)) return null;
    var n = K.diffDays(today, deadline);
    if (n < 0) return "overdue";
    if (n === 0) return "today";
    return "upcoming";
  }

  /** Whole calendar days from today to the Deadline (negative once it has passed). */
  function daysUntil(deadline, today) {
    if (!validDay(deadline) || !validDay(today)) return null;
    return K.diffDays(today, deadline);
  }

  // ── colour ───────────────────────────────────────────────────────────
  /** The bar colour: the server's `color`, else Google's palette for `color_id`, else null
   *  (the page then draws its neutral token). Anything that is not a plain #rrggbb is refused,
   *  because the value ends up in a style property. */
  function colorOf(ev) {
    var c = ev && typeof ev.color === "string" ? ev.color.trim().toLowerCase() : "";
    if (/^#[0-9a-f]{6}$/.test(c)) return c;
    var id = ev && ev.color_id != null ? String(ev.color_id) : "";
    return GOOGLE_COLORS[id] || null;
  }

  /** The job's Work type as the server worked it out from the bar's colour, or "Work type
   *  unknown" when the server sent none. */
  function workTypeOf(ev) {
    return ev && ev.work_type ? String(ev.work_type) : WORK_TYPE_UNKNOWN_LABEL;
  }

  /** The text colour that reads best on `hex`: dark ink or white, whichever has the higher
   *  contrast (WCAG relative luminance). Google's yellow and light green need dark text. */
  function textOn(hex) {
    var m = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(hex || "");
    if (!m) return null;
    var lin = function (h) {
      var c = parseInt(h, 16) / 255;
      return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
    };
    var L = 0.2126 * lin(m[1]) + 0.7152 * lin(m[2]) + 0.0722 * lin(m[3]);
    var INK_L = 0.0118;                       // #1b1c1c
    var withWhite = 1.05 / (L + 0.05);
    var withInk = (L + 0.05) / (INK_L + 0.05);
    return withInk > withWhite ? "#1b1c1c" : "#ffffff";
  }

  // ── what a bar says ──────────────────────────────────────────────────
  /** The compact pieces of a bar: the tidied name first, then Job number, Crew size and
   *  Foreman. The raw title is never lost; the page puts it in the bar's title attribute. */
  function barParts(ev) {
    var name = String((ev && (ev.name || ev.title)) || "").trim() || "Untitled";
    var meta = [];
    if (ev && ev.job_number) meta.push(String(ev.job_number));
    if (ev && typeof ev.crew_size === "number" && isFinite(ev.crew_size)) {
      meta.push(ev.crew_size + " crew");
    }
    if (ev && ev.foreman) meta.push(String(ev.foreman));
    return { name: name, meta: meta.join(" · ") };
  }

  /** The flags worth a word in the details panel, in a fixed order. */
  function flagsOf(ev) {
    var out = [];
    if (!ev) return out;
    var mob = mobilizationLabel(ev.mobilization);
    if (mob) out.push(mob);
    if (ev.is_punch) out.push("Punch");
    return out.concat(jobFlags(ev));
  }

  /** "2nd Mobilization" for a Mobilization number above zero, else "". */
  function mobilizationLabel(n) {
    return typeof n === "number" && n > 0 ? ordinal(n) + " Mobilization" : "";
  }

  /** The flags an event or a whole job carries, in a fixed order: the one list both the Schedule's
   *  details panel (flagsOf) and Plan vs Actual's job detail (detailFlags) say. */
  function jobFlags(x) {
    var out = [];
    if (x && x.prevailing_wage) out.push("Prevailing wage");
    if (x && x.night_work) out.push("Night work");
    return out;
  }

  function ordinal(n) {
    var s = ["th", "st", "nd", "rd"], v = n % 100;
    return n + (s[(v - 20) % 10] || s[v] || s[0]);
  }

  // ── filtering ────────────────────────────────────────────────────────
  /** Text search across the raw title, the tidied name, Job number, Foreman and the matched
   *  Project's name. Every word typed must match somewhere, in any order. */
  function matches(ev, q) {
    var words = String(q || "").toLowerCase().split(/\s+/).filter(Boolean);
    if (!words.length) return true;
    var hay = [ev.title, ev.name, ev.job_number, ev.foreman,
               ev.project && ev.project.name]
      .map(function (v) { return String(v == null ? "" : v).toLowerCase(); }).join(" \u0001 ");
    for (var i = 0; i < words.length; i++) if (hay.indexOf(words[i]) < 0) return false;
    return true;
  }

  function filterEvents(events, opts) {
    var o = opts || {};
    return (Array.isArray(events) ? events : []).filter(function (ev) {
      if (!ev || typeof ev !== "object") return false;
      return matches(ev, o.q);
    });
  }

  /** Start, then title, then id: the server's order, re-applied so the page never depends on it. */
  function byStartThenTitle(a, b) {
    var sa = String(a.start || ""), sb = String(b.start || "");
    if (sa !== sb) return sa < sb ? -1 : 1;
    var ta = String(a.title || ""), tb = String(b.title || "");
    if (ta !== tb) return ta < tb ? -1 : 1;
    return String(a.id || "") < String(b.id || "") ? -1 : (a.id === b.id ? 0 : 1);
  }

  // ── layout ───────────────────────────────────────────────────────────
  /** Lay events out across the weeks of `range` (calendar-core's rangeFor: whole Sunday-first
   *  weeks).
   *
   *  Returns one entry per week row: its seven days, the bar segments that fall in it, and how
   *  many lanes it needs. A segment is the part of one event inside one week:
   *    col     0..6, the first column it covers in this row
   *    span    how many columns it covers
   *    lane    0-based stacking row inside the week
   *    starts  true when the event really begins here (false: it continues from the row above)
   *    ends    true when the event really ends here  (false: it carries on to the next row)
   *
   *  Lanes are packed greedily per week, longest-running first: the events carried over from the
   *  week before take the top lanes (they start in column 0), so a Mobilization that wraps keeps
   *  its place near the top of both rows. An event with no usable start is left out of the grid
   *  and counted in `unplaced`, never thrown on. */
  function layout(events, range) {
    var days = (range && range.days) || [];
    var list = (Array.isArray(events) ? events.slice() : []).filter(Boolean);
    list.sort(byStartThenTitle);
    var weeks = [], unplaced = 0;
    var spans = list.map(function (ev) {
      var s = spanOf(ev);
      if (!s) unplaced++;
      return s;
    });
    for (var w = 0; w + 7 <= days.length; w += 7) {
      var wDays = days.slice(w, w + 7);
      var wFrom = wDays[0], wTo = wDays[6];
      var segs = [];
      for (var i = 0; i < list.length; i++) {
        var s = spans[i];
        if (!s) continue;
        if (K.diffDays(s.last, wFrom) > 0 || K.diffDays(wTo, s.start) > 0) continue;
        var segStart = K.diffDays(s.start, wFrom) > 0 ? wFrom : s.start;
        var segEnd = K.diffDays(wTo, s.last) > 0 ? wTo : s.last;
        segs.push({
          ev: list[i],
          col: K.diffDays(wFrom, segStart),
          span: K.diffDays(segStart, segEnd) + 1,
          lane: -1,
          starts: segStart === s.start,
          ends: segEnd === s.last,
          order: i,
        });
      }
      segs.sort(function (a, b) {
        return (a.col - b.col) || (b.span - a.span) || (a.order - b.order);
      });
      var laneEnds = [];                         // last column taken in each lane
      for (var j = 0; j < segs.length; j++) {
        var sg = segs[j], placed = false;
        for (var l = 0; l < laneEnds.length; l++) {
          if (laneEnds[l] < sg.col) { sg.lane = l; laneEnds[l] = sg.col + sg.span - 1; placed = true; break; }
        }
        if (!placed) { sg.lane = laneEnds.length; laneEnds.push(sg.col + sg.span - 1); }
      }
      segs.forEach(function (sg) { delete sg.order; });
      weeks.push({ days: wDays, segments: segs, lanes: laneEnds.length });
    }
    return { weeks: weeks, unplaced: unplaced };
  }

  /** The day the viewer is looking at in `range`: today when it is in view, otherwise the
   *  middle day. Switching between two weeks and a month re-anchors on this, so the new view
   *  holds the days that were on screen, not the month of the range's first Sunday. */
  function focusDay(range, today) {
    if (!range || !validDay(range.from) || !validDay(range.to)) return today;
    if (validDay(today) && range.from <= today && today <= range.to) return today;
    return K.addDays(range.from, Math.floor(K.diffDays(range.from, range.to) / 2));
  }

  // ── the three tabs ───────────────────────────────────────────────────
  // Plan vs Actual is the default; the address "#schedule" opens the Schedule (the calendar), and
  // "#foremen" the Foremen tab (#952). Any other address opens Plan vs Actual.
  var TABS = [
    { id: "pva", label: "Plan vs Actual" },
    { id: "schedule", label: "Schedule" },
    { id: "foremen", label: "Foremen" },
  ];

  function tabFromHash(hash) {
    var id = String(hash || "").replace(/^#/, "").toLowerCase();
    return id !== "pva" && TABS.some(function (t) { return t.id === id; }) ? id : "pva";
  }

  // ── Plan vs Actual rows (the server builds them; these only word and filter them) ──
  // A row's `timing` and its Raken `state`: values backend/plan_vs_actual.py names too
  // (TIMING_*, RAKEN_NOT_CONNECTED). tests/test_project_calendar_core_js.py holds the two together,
  // so a state added on one side only fails there.
  var TIMING = { starts: "starts", running: "running", finished: "finished" };
  // A row's Raken state, its statuses and why it is Not linked (#782): backend/raken_actuals.py
  // names the same values (ROW_STATES, STATUSES, REASON_*); tests/test_project_calendar_core_js.py
  // holds the two together.
  var RAKEN = {
    not_connected: "not_connected", expired: "expired", not_provisioned: "not_provisioned",
    unreachable: "unreachable", not_refreshed: "not_refreshed", linked: "linked",
    not_linked: "not_linked",
  };
  var STATUS = {
    behind: "behind", over_budget: "over_budget", on_plan: "on_plan", not_linked: "not_linked",
  };
  // A linked row's Budget pair (#783): raken_actuals.py's BUDGET_*. Shown (the Budget from the
  // job's estimate, #877); none (no estimate found, or only a suggestion); not read.
  var BUDGET = { shown: "shown", none: "none", not_read: "not_read" };
  // A row's own budget (#877, `p.budget`): backend/pva_budget.py's STATE_*, HOW_* and REASON_*.
  // Found (by Job number, by name, or confirmed by an admin); suggested (an unsure match waiting for
  // an admin); none (no estimate, or one without man-hours); not read (the estimates were not read).
  var EST = { found: "found", suggested: "suggested", none: "none", not_read: "not_read" };
  var EST_HOW = { confirmed: "confirmed", job_number: "job_number", name: "name" };
  var EST_REASON = { no_estimate: "no_estimate", no_man_hours: "no_man_hours" };
  var REASON = {
    no_job_number: "no_job_number", no_raken_project: "no_raken_project", duplicate: "duplicate",
  };
  var RAKEN_NOT_CONNECTED = RAKEN.not_connected;

  // The most of the search box that is read: the box takes no more (maxlength), and the server
  // reads no more of the Excel download's `q` (plan_vs_actual.SEARCH_MAX).
  var SEARCH_MAX = 200;

  /** The search box: every word typed must match the Job number, the name, the Foreman or the
   *  Work type (as the page words it, so "unknown" finds the jobs with none). */
  function filterProjects(projects, q) {
    var words = String(q || "").slice(0, SEARCH_MAX).toLowerCase().split(/\s+/).filter(Boolean);
    return (Array.isArray(projects) ? projects : []).filter(function (p) {
      if (!p || typeof p !== "object") return false;
      if (!words.length) return true;
      var hay = [p.job_number, p.name, p.foreman, workTypeOf(p)]
        .map(function (v) { return String(v == null ? "" : v).toLowerCase(); }).join(" \u0001 ");
      for (var i = 0; i < words.length; i++) if (hay.indexOf(words[i]) < 0) return false;
      return true;
    });
  }

  /** The rows carrying `status` (one of STATUS), or every row when there is none: a count in the
   *  summary strip (#788) pressed. A row Behind and Over budget is in both lists. */
  function filterByStatus(projects, status) {
    var rows = (Array.isArray(projects) ? projects : []).filter(function (p) {
      return p && typeof p === "object";
    });
    if (!status) return rows;
    return rows.filter(function (p) {
      return Array.isArray(p.statuses) && p.statuses.indexOf(status) >= 0;
    });
  }

  /** The list as shown: the search box, the pressed count, and the Work type and Foreman filters
   *  (#819, `filters` {work_type, foreman}), all together. Each is applied as given: the page
   *  passes the ones in force (viewFilters), as it passes statusFilter's status. */
  function visibleProjects(projects, q, status, filters) {
    return filterByFields(filterByStatus(filterProjects(projects, q), status), filters);
  }

  // ── the Work type and Foreman filters (#819) ──
  // plan_vs_actual.py's work_type_filter, foreman_filter and visible_projects are the same rule on
  // the server (the Excel download); tests/test_plan_vs_actual_xlsx.py runs both on the same input.
  // The value "No foreman" stands for in the Foreman select and the address. No Foreman can be
  // written so on the calendar: a Foreman is the inside of a title's last parenthesis and starts
  // with a letter (project_calendar._NAME_RE).
  var FOREMAN_NONE = "(none)";
  var NO_FOREMAN_LABEL = "No foreman";

  /** A Foreman, a Work type or a filter value as compared: trimmed, case ignored. "" for none.
   *  plan_vs_actual._key is the same. */
  function filterKey(v) {
    return String(v == null ? "" : v).trim().toLowerCase();
  }

  /** The rows of the Work type `filters.work_type` (matched as the row's sub-line words it,
   *  workTypeOf, so "Work type unknown" picks the rows with none) and the Foreman
   *  `filters.foreman` (FOREMAN_NONE picks the rows with none). Case and surrounding spaces are
   *  ignored; an empty value is no filter. */
  function filterByFields(projects, filters) {
    var f = filters && typeof filters === "object" ? filters : {};
    var wt = filterKey(f.work_type);
    var fm = filterKey(f.foreman);
    return (Array.isArray(projects) ? projects : []).filter(function (p) {
      if (!p || typeof p !== "object") return false;
      if (wt && filterKey(workTypeOf(p)) !== wt) return false;
      if (fm === FOREMAN_NONE) return !filterKey(p.foreman);
      return !fm || filterKey(p.foreman) === fm;
    });
  }

  /** The Work type select's options: the server's colour-to-Work-type list (`work_types` in the
   *  response), in its order, then the words for any other colour or none. */
  function workTypeOptions(data) {
    var seen = Object.create(null);
    var out = [];
    var list = data && Array.isArray(data.work_types) ? data.work_types : [];
    list.concat([{ name: WORK_TYPE_UNKNOWN_LABEL }]).forEach(function (w) {
      var name = w && typeof w.name === "string" ? w.name.trim() : "";
      if (!name || seen[name.toLowerCase()]) return;
      seen[name.toLowerCase()] = true;
      out.push({ value: name, label: name });
    });
    return out;
  }

  /** The Foreman select's options: the distinct Foremen of the jobs in the list (trimmed, case
   *  ignored, the spelling first met kept), sorted without regard to case, then "No foreman" when
   *  a job has none. */
  function foremanOptions(projects) {
    var seen = Object.create(null);
    var out = [];
    var none = false;
    (Array.isArray(projects) ? projects : []).forEach(function (p) {
      if (!p || typeof p !== "object") return;
      var name = String(p.foreman == null ? "" : p.foreman).trim();
      if (!name) { none = true; return; }
      if (seen[name.toLowerCase()]) return;
      seen[name.toLowerCase()] = true;
      out.push({ value: name, label: name });
    });
    out.sort(function (a, b) {
      var x = a.value.toLowerCase(), y = b.value.toLowerCase();
      return x < y ? -1 : (x > y ? 1 : 0);
    });
    if (none) out.push({ value: FOREMAN_NONE, label: NO_FOREMAN_LABEL });
    return out;
  }

  /** The option `value` stands for, in the option's own spelling, or "" when no option is it. */
  function pickOption(options, value) {
    var k = filterKey(String(value == null ? "" : value).slice(0, SEARCH_MAX));
    if (!k) return "";
    for (var i = 0; i < options.length; i++) {
      if (options[i].value.toLowerCase() === k) return options[i].value;
    }
    return "";
  }

  /** The Work type filtering the list: `value` when the select offers it, else none. */
  function workTypeFilter(data, value) {
    return pickOption(workTypeOptions(data), value);
  }

  /** The Foreman filtering the list: `value` when the select offers it, else none. */
  function foremanFilter(data, value) {
    return pickOption(foremanOptions(data && data.projects), value);
  }

  /** Workdays left, or "Starts <date>" before the job starts and "Finished" after its Deadline,
   *  so the count is never negative. */
  function leftLabel(p) {
    if (!p) return "";
    if (p.timing === TIMING.starts) return "Starts " + dayLong(p.start);
    if (p.timing === TIMING.finished) return "Finished";
    var n = typeof p.workdays_left === "number" ? p.workdays_left : 0;
    return n + " workday" + (n === 1 ? "" : "s") + " left";
  }

  /** A whole number with thousands separators, or a dash when there is none. */
  function numLabel(n) {
    if (typeof n !== "number" || !isFinite(n)) return "—";
    return Math.round(n).toLocaleString("en-US");
  }

  // ── the Raken side (#782): the server's last "Refresh now" read, set beside each row ──
  // The states, statuses and reasons are RAKEN, STATUS and REASON above.
  // Statuses are flags (#783): a job Behind and Over budget shows both, in this order.
  var STATUS_LABELS = [[STATUS.not_linked, "Not linked"], [STATUS.behind, "Behind"],
    [STATUS.over_budget, "Over budget"], [STATUS.on_plan, "On plan"]];

  function rakenOf(p) {
    return p && p.raken && typeof p.raken === "object" ? p.raken : {};
  }

  /** Why a row's Raken cells are empty, in a few words; "" for a linked row (its numbers speak),
   *  the reason for a Not linked one. */
  function rakenLabel(p) {
    var st = rakenOf(p).state;
    if (!st || st === RAKEN_NOT_CONNECTED) return "Connect Raken to compare";
    if (st === RAKEN.linked) return "";
    if (st === RAKEN.not_linked) return notLinkedNote(p);
    if (st === RAKEN.expired) return "Raken sign-in expired";
    if (st === RAKEN.not_provisioned) return "Raken not turned on yet";
    if (st === RAKEN.unreachable) return "Raken not reached";
    if (st === RAKEN.not_refreshed) return "Press Refresh now";
    return "—";
  }

  /** A number with thousands separators and at most one decimal, or a dash. */
  function decLabel(n) {
    if (typeof n !== "number" || !isFinite(n)) return "—";
    return (Math.round(n * 10) / 10).toLocaleString("en-US", { maximumFractionDigits: 1 });
  }

  /** The Raken side of a row's pairs: Actual workdays, Actual crew size (average a day), Actual
   *  hours. Dashes unless the row is linked. Behind compares Actual workdays with the booked days
   *  the read covered (`days_booked`); when that differs from the row's Budgeted workdays, the
   *  days read "2 of 2" with `days_note` "through Nov 17", so the pair and the chip agree. */
  function rakenCells(p) {
    var r = rakenOf(p);
    if (r.state !== RAKEN.linked) return { days: "—", days_note: "", on_site: "—", hours: "—" };
    var days = numLabel(r.days_clocked);
    var note = "";
    if (typeof r.days_booked === "number" && r.days_booked !== (p && p.workdays_so_far)) {
      days += " of " + numLabel(r.days_booked);
      note = validDay(r.through) ? "through " + K.dayLabel(r.through, false) : "";
    }
    return { days: days, days_note: note, on_site: decLabel(r.avg_on_site),
             hours: decLabel(r.actual_hours) };
  }

  /** Over/under in whole hours, signed: "+12 h" under budget, "−130 h" (a real minus) over it,
   *  "0 h" on it, a dash when there is none. Under an hour either way reads "−<1 h" / "+<1 h",
   *  never "0 h": the server calls any Over/under below zero Over budget. */
  function overUnderLabel(n) {
    if (typeof n !== "number" || !isFinite(n)) return "—";
    if (n === 0) return "0 h";
    var r = Math.abs(Math.round(n));
    return (n > 0 ? "+" : "−") + (r === 0 ? "<1" : r.toLocaleString("en-US")) + " h";
  }

  /** A pair's small bar: the plan as a tick, Raken as the fill, both as percentages of the
   *  longer of the two (one decimal). `over` when Raken is past the plan. null when either is
   *  missing or negative, or both are zero: no bar beats a misleading one. */
  function pairBar(plan, raken) {
    var ok = function (n) { return typeof n === "number" && isFinite(n) && n >= 0; };
    if (!ok(plan) || !ok(raken)) return null;
    var scale = Math.max(plan, raken);
    if (scale <= 0) return null;
    var pct = function (n) { return Math.round(n / scale * 1000) / 10; };
    return { fill: pct(raken), tick: pct(plan), over: raken > plan };
  }

  /** The Hours pair's bar: Budgeted hours (the tick) against Actual hours (the fill). Linked
   *  rows only. */
  function hoursBar(p) {
    var r = rakenOf(p);
    if (r.state !== RAKEN.linked) return null;
    return pairBar(p.planned_hours, r.actual_hours);
  }

  /** The one wording for a budget still being read from Dropbox (#903, #954): the list's row, the
   *  job's detail and the Excel download (plan_vs_actual_xlsx.budget_note) all say it. */
  var BUDGET_READING = "Reading budget from Dropbox\u2026";

  /** A row's own budget (#877), or {} when it has none. */
  function budgetOf(p) {
    return p && p.budget && typeof p.budget === "object" ? p.budget : {};
  }

  /** The few words under a job's Budget (#877): how its estimate was found, or why there
   *  is none. "" for a budget found by Job number or confirmed by an admin. The Excel download says
   *  the same (plan_vs_actual_xlsx.budget_note). */
  function budgetNote(p) {
    var b = budgetOf(p);
    if (b.state === EST.found) return b.how === EST_HOW.name ? "Matched by name" : "";
    if (b.state === EST.suggested) return "Estimate to confirm";
    if (b.state === EST.none) {
      // Dropbox is still being read for the job (#903): never "No estimate found" meanwhile.
      if (b.looking) return BUDGET_READING;
      return b.reason === EST_REASON.no_man_hours ? "Estimate has no man-hours" : "No estimate found";
    }
    return "Budget not read";
  }

  /** Whether a job's budget is still being read from Dropbox (#903): after a restart the server
   *  answers at once with no estimate found and `looking`, while it reads Dropbox in the
   *  background (#954). */
  function budgetReading(p) {
    var b = budgetOf(p);
    return b.state === EST.none && b.looking === true;
  }

  /** The words the list writes where a job's budget bar would be while its budget is still being
   *  read (#954), never "No Budget"; "" for any other job. */
  function budgetReadingText(p) {
    return budgetReading(p) ? BUDGET_READING : "";
  }

  /** True while any job's budget is still being read from Dropbox (#954): the page asks the
   *  server again (the same GET a page load makes, never Raken), less often each time, until none
   *  is or it has asked READING_POLL_MS.length times. */
  function budgetsReading(data) {
    return readingKeys(data) !== "";
  }

  /** The jobs whose budget is still being read from Dropbox (#954), as one string ("" for none):
   *  when it changes, a job started or finished being read, and the page's asking starts over. */
  function readingKeys(data) {
    var rows = data && Array.isArray(data.projects) ? data.projects : [];
    return rows.filter(function (p) { return !!p && typeof p === "object" && budgetReading(p); })
      .map(function (p) { return String(p.key || ""); }).sort().join("\n");
  }

  /** The linked jobs whose budget is still being read (#954): the Budget tile's jobs. */
  function linkedReading(data) {
    var rows = data && Array.isArray(data.projects) ? data.projects : [];
    return rows.filter(function (p) {
      return !!p && typeof p === "object" && rakenOf(p).state === RAKEN.linked && budgetReading(p);
    }).length;
  }

  /** The Budget pair: Projected total hours against the Budget, with Over/under and the
   *  budget bar (budgetBar). The Budget is the job's own (#877, from its estimate), so it
   *  shows whether or not the job is linked to Raken; `shown` when there are any. Projected total hours
   *  need a linked row whose Raken side carries a projection (#878: Actual hours + the Workdays
   *  from today on the job's bars x Crew size x the hours a day, worked out on the server); they
   *  show with or without a Budget. Over/under (`projection`) needs both. `note` is
   *  budgetNote's, for the job's detail: the list writes nothing under Projected total hours
   *  (Hanz, 2026-12-05), its cell's hover says where the budget came from (budgetSource). */
  function budgetCells(p) {
    var b = budgetOf(p);
    var r = rakenOf(p);
    var out = { shown: false, projection: false, projected: "—", budgeted: "—", over_under: "—",
      over: false, note: budgetNote(p), bar: budgetBar(p) };
    var proj = r.state === RAKEN.linked && typeof r.projected_total_hours === "number"
      && isFinite(r.projected_total_hours) ? r.projected_total_hours : null;
    // Tenths, like Actual hours and Projected additional hours beside it (Hanz, 2026-12-14), so
    // the row adds up on screen: 139.3 + 72 = 211.3, not 211. The additional hours are whole
    // (Crew size x Hours a day, #945), so tenths of Actual plus them are tenths of the total.
    if (proj !== null) out.projected = decLabel(proj);
    var hours = b.state === EST.found && typeof b.budgeted_hours === "number"
      && isFinite(b.budgeted_hours) ? b.budgeted_hours : null;
    if (hours === null) return out;
    out.shown = true;
    out.budgeted = numLabel(hours);
    if (proj === null || r.budget !== BUDGET.shown) return out;
    out.projection = true;
    out.over_under = overUnderLabel(r.over_under);
    out.over = typeof r.over_under === "number" && r.over_under < 0;
    return out;
  }

  /** The Projected additional hours cell (Hanz, 2026-12-14): the hours still to come, so the row
   *  reads Actual hours + Projected additional hours = Projected total hours. The figure is the
   *  server's (raken.projected_additional_hours, Projected total minus Actual hours), never
   *  worked out here; written like Actual hours. A dash wherever Projected total hours show one:
   *  no projection, Not linked, Raken not read. */
  function additionalCell(p) {
    var r = rakenOf(p);
    return r.state === RAKEN.linked ? decLabel(r.projected_additional_hours) : "—";
  }

  /** Hours in whole hours for the budget bar's words: "2,885"; "<1" for anything above zero
   *  that rounds to 0, never "0". */
  function usedHours(n) {
    return n > 0 && Math.round(n) === 0 ? "<1" : numLabel(n);
  }

  /** The one budget bar (Hanz, 2026-12-05: "One budget bar, labeled"), under a job's Projected
   *  total hours: the track is the budget, the fill the Actual hours so far, a thin mark where
   *  the Projected total hours end, a line at the budget. One scale, the largest of the budget,
   *  the Actual hours and the projection, so nothing runs past the end; every place is a
   *  percentage of it, one decimal:
   *    fill    the grey part of the fill, from 0 to the Actual hours or the budget line, whichever
   *            comes first
   *    past    the red part past the budget line (starting at `line`), 0 when not over
   *    line    where the budget ends
   *    mark    where the Projected total hours end; null without a projection
   *    over    Actual hours past the budget
   *    label   in plain words, "465 of 808 h budget used · 58%" (whole hours, whole percent, "<1%" when
   *            tiny); `words` adds ", projected to end at 465 h" for a screen reader.
   *  Only for a job with a Budget above zero (its own, #877) and Actual hours (a linked
   *  row): null otherwise. No bar beats a misleading one, and a job not linked has used no hours
   *  anybody knows of, not none. The bar once set Actual hours against Budgeted hours, which
   *  count only the booked days, so a job worked on unbooked days read far "over" (Platte County:
   *  64 planned, 2,884.6 actual). */
  function budgetBar(p) {
    var b = budgetOf(p);
    var r = rakenOf(p);
    var num = function (n) { return typeof n === "number" && isFinite(n); };
    if (b.state !== EST.found || !num(b.budgeted_hours) || b.budgeted_hours <= 0) return null;
    if (r.state !== RAKEN.linked || !num(r.actual_hours) || r.actual_hours < 0) return null;
    var budget = b.budgeted_hours;
    var actual = r.actual_hours;
    var proj = num(r.projected_total_hours) && r.projected_total_hours >= 0
      ? r.projected_total_hours : null;
    var scale = Math.max(budget, actual, proj === null ? 0 : proj);
    var pct = function (n) { return Math.round(n / scale * 1000) / 10; };
    var used = pct(actual);
    var line = pct(budget);
    var over = actual > budget;
    var label = usedHours(actual) + " of " + numLabel(budget) + " h budget used · "
      + pctText(actual / budget * 100);
    return { fill: Math.min(used, line), past: over ? Math.round((used - line) * 10) / 10 : 0,
      line: line, mark: proj === null ? null : pct(proj), over: over, label: label,
      words: label + (proj === null ? "" : ", projected to end at " + numLabel(proj) + " h") };
  }

  /** How an estimate found was found, as the budget's source says it. */
  var EST_HOW_WORDS = {};
  EST_HOW_WORDS[EST_HOW.job_number] = "Found by Job number.";
  EST_HOW_WORDS[EST_HOW.name] = "Matched by name.";
  EST_HOW_WORDS[EST_HOW.confirmed] = "Confirmed by an admin.";

  /** Where a job's budget came from (Hanz, 2026-12-05: "instead just create a hover of the source
   *  where it came from"): the label of its Projected total hours cell, {from, tells}, shown as the
   *  headings' labels are. `from` names the estimate (in the tool, by name; a Dropbox estimate
   *  workbook, by file name and the sheet the server read it on, when it says) or says why there
   *  is no budget; `tells` how it was found (only when the server says how), the server's own
   *  sentence about a skipped workbook (`skipped`, as the detail shows it), and what an admin can
   *  do. Nothing is guessed: no "how", no sentence; no estimate listed, no "from". The admin's
   *  Yes, Pick another, Pick one and Change are in the job's detail (estimateBox). */
  function budgetSource(p) {
    var b = budgetOf(p);
    var nothing = "No Budget, so no budget bar.";
    var skipped = typeof b.skipped === "string" ? b.skipped.trim() : "";
    var says = function () {
      return Array.prototype.filter.call(arguments, Boolean).join(" ");
    };
    if (b.state === EST.found && typeof b.budgeted_hours === "number"
        && isFinite(b.budgeted_hours)) {
      var list = (Array.isArray(b.estimates) ? b.estimates : []).filter(function (e) {
        return e && typeof e === "object";
      }).map(estimateLine);
      var named = list.map(function (e) { return e.file || e.name; });
      var where = list.length === 1
        ? (list[0].file ? " from the estimate workbook in the job's Dropbox folder: " + list[0].file
          + (list[0].sheet ? ", sheet " + list[0].sheet : "")
          : " from the estimate in the tool: " + list[0].name)
        : list.length > 1 ? " from " + list.length + " estimates added up: " + andList(named) : "";
      return { from: "Budget: " + numLabel(b.budgeted_hours) + " h" + where + ".",
        tells: says(EST_HOW_WORDS[b.how], skipped, "An admin can change it in the job's detail.") };
    }
    if (b.state === EST.suggested) {
      var s = b.suggestion ? estimateLine(b.suggestion) : null;
      return { from: "Suggested estimate, waiting for an admin to confirm"
          + (s ? ": " + (s.file || s.name) : "") + ".",
        tells: says("No Budget until then.", skipped,
          "An admin confirms it, or picks another, in the job's detail.") };
    }
    if (b.state === EST.none) {
      if (b.looking) {
        return { from: "Reading budget from Dropbox.",
          tells: "No Budget until it is read." };
      }
      return { from: b.reason === EST_REASON.no_man_hours ? "Estimate has no man-hours."
          : "No estimate found.",
        tells: says(skipped, nothing, "An admin can pick one in the job's detail.") };
    }
    return { from: "The estimates could not be read just now.", tells: nothing };
  }

  /** "120 man-hours", for one estimate in the job detail and the picker. */
  function manHoursLabel(n) {
    return typeof n === "number" && isFinite(n) ? numLabel(n) + " man-hours" : "No man-hours";
  }

  /** Where a Dropbox estimate workbook is, as the page says it: "In Dropbox: <file name>" (#879);
   *  "" for no file. */
  function dropboxFileLabel(file) {
    var f = String(file || "").trim();
    return f ? "In Dropbox: " + f : "";
  }

  /** One estimate as the job detail and the picker list it: its name, Job number and man-hours,
   *  and, for an estimate workbook in Dropbox (#879), its `file` name and `file_label`. */
  function estimateLine(e) {
    var q = e && typeof e === "object" ? e : {};
    var out = { id: String(q.id || ""), name: String(q.name || "").trim() || "Untitled estimate",
      job_number: String(q.job_number || "").trim(), hours: manHoursLabel(q.man_hours) };
    if (q.file) {
      out.file = String(q.file).trim();
      out.file_label = dropboxFileLabel(out.file);
      // The sheet its man-hours were read on, when the server says (budgetSource names it).
      var sheet = String(q.sheet || "").trim();
      if (sheet) out.sheet = sheet;
    }

    return out;
  }

  /** The job detail's Estimate box (#877): where the Budget comes from, and what an admin
   *  (`admin`) can do about it. `actions` are "confirm" (Yes, this is the estimate), "pick" (Pick
   *  another / Pick one), "change" and "unlink" (Use the automatic match: the confirmed link is
   *  removed and the Job number, then the name, find the budget again). Only an admin gets any;
   *  everyone else reads the line. `warn` is what the picker says first when Change would replace
   *  several estimates added up with the one picked.
   *    found by Job number   the estimates added up; Change
   *    found by name         "Matched by name"; Change
   *    confirmed             "Confirmed by an admin"; Change, Use the automatic match
   *    suggested             "Is this the estimate?" and the suggestion; Yes, Pick another
   *    none                  "No estimate found" (or no man-hours); Pick one (and, when an admin
   *                          confirmed it, Use the automatic match)
   *    not read              "The estimates could not be read just now."
   *  `skipped` is the server's plain sentence when a Dropbox estimate workbook gave no figure
   *  (#879): why it was skipped, or that the folder holds none. `reason` is Claude's, when it
   *  picked the suggestion from estimates about equally close (#880): "Claude's reason: ...". */
  function estimateBox(p, admin) {
    var b = budgetOf(p);
    var out = { key: String(b.key || ""), line: "", estimates: [], suggestion: null, actions: [],
      pick_label: "", warn: "", skipped: typeof b.skipped === "string" ? b.skipped : "",
      reason: "" };
    var list = Array.isArray(b.estimates) ? b.estimates : [];
    var confirmed = b.how === EST_HOW.confirmed;
    if (b.state === EST.found) {
      out.estimates = list.map(estimateLine);
      if (b.how === EST_HOW.name) out.line = "Matched by name";
      else if (confirmed) out.line = "Confirmed by an admin";
      else out.line = list.length === 1 ? "From the estimate with this Job number"
        : "From " + list.length + " estimates with this Job number, added up";
      if (admin) out.actions = confirmed ? ["change", "unlink"] : ["change"];
      if (admin && !confirmed && list.length > 1) {
        out.warn = "Picking an estimate replaces the " + list.length + " added up now with that"
          + " one. Use the automatic match brings them back.";
      }
    } else if (b.state === EST.suggested) {
      out.suggestion = b.suggestion ? estimateLine(b.suggestion) : null;
      var why = b.suggestion && typeof b.suggestion.reason === "string"
        ? b.suggestion.reason.trim() : "";
      if (out.suggestion && why) out.reason = "Claude's reason: " + why;
      out.line = admin ? "Is this the estimate?" : "An estimate waits for an admin to confirm it.";
      if (admin && out.suggestion) { out.actions = ["confirm", "pick"]; out.pick_label = "Pick another"; }
    } else if (b.state === EST.none) {
      out.estimates = list.map(estimateLine);
      out.line = budgetNote(p);
      if (admin) {
        out.actions = confirmed ? ["pick", "unlink"] : ["pick"];
        out.pick_label = "Pick one";
      }
    } else {
      out.line = "The estimates could not be read just now.";
    }
    return out;
  }

  /** Claude's one line on a Behind or Over budget job (#880), shown under its row; "" for none.
   *  The server sends it only while the job's numbers are the ones it was written from. */
  function jobNote(p) {
    return p && typeof p.note === "string" ? p.note.trim() : "";
  }

  /** The row's status flags as chips, Not linked first. Only flags the page knows. */
  function statusChips(p) {
    var st = p && Array.isArray(p.statuses) ? p.statuses : [];
    var out = [];
    STATUS_LABELS.forEach(function (pair) {
      if (st.indexOf(pair[0]) >= 0) out.push({ id: pair[0], label: pair[1] });
    });
    return out;
  }

  // ── How far off (Hanz, 2026-12-04): the column right after Status ──
  // The server works the numbers out (raken_actuals' how_far_off), so the page and the Download say
  // the same; the page only words them. In the status chips' order: Behind, then Over budget.
  var OFF_WORDS = [[STATUS.behind, "behind"], [STATUS.over_budget, "over"]];

  /** A percent in whole numbers: "9%", "123%"; "<1%" for anything above zero that rounds to 0,
   *  never "0%". "" for no figure. */
  function pctText(n) {
    if (typeof n !== "number" || !isFinite(n)) return "";
    var r = Math.round(n);
    return (n > 0 && r === 0 ? "<1" : r.toLocaleString("en-US")) + "%";
  }

  /** Hours in whole hours: "48 h", "1,235 h"; "<1 h" for anything above zero that rounds to 0.
   *  "" for no figure. */
  function wholeHours(n) {
    if (typeof n !== "number" || !isFinite(n)) return "";
    var r = Math.round(n);
    return (n > 0 && r === 0 ? "<1" : r.toLocaleString("en-US")) + " h";
  }

  /** The row's how_far_off from the server, or {} (not linked, Raken not read). */
  function offOf(p) {
    var r = rakenOf(p);
    var off = r.state === RAKEN.linked ? r.how_far_off : null;
    return off && typeof off === "object" ? off : {};
  }

  /** The "How far off" cell, one line per flag the row carries, in the status chips' order:
   *  Behind as "9% behind · 48 h" (missed booked days as a share of the booked days so far, and the
   *  hours those days were planned for), Over budget as "3% over · 12 h" (Projected total hours past
   *  the Budget, as a share of it and in hours). [] for any other row: the page draws a dash. */
  function howFarOff(p) {
    var st = p && Array.isArray(p.statuses) ? p.statuses : [];
    var off = offOf(p);
    var out = [];
    OFF_WORDS.forEach(function (w) {
      var x = off[w[0]];
      if (st.indexOf(w[0]) < 0 || !x || typeof x !== "object") return;
      var pc = pctText(x.percent);
      // No percent (a Budget of 0): the hours alone, "12 h over".
      var text = pc ? [pc + " " + w[1], wholeHours(x.hours)].filter(Boolean).join(" · ")
        : [wholeHours(x.hours), w[1]].filter(Boolean).join(" ");
      out.push({ id: w[0], text: text });
    });
    return out;
  }

  // ── the summary strip (#788): the server's counts and figures, worded ──
  // The order the strip shows its four counts in.
  var SUMMARY_COUNTS = [STATUS.on_plan, STATUS.behind, STATUS.over_budget, STATUS.not_linked];
  // Last week's Actual hours: read, Raken not read, or the kept read stops before the week ends.
  // backend/plan_vs_actual.py's LAST_WEEK_*; tests/test_project_calendar_core_js.py holds the two.
  var LAST_WEEK = { read: "read", not_read: "not_read", not_covered: "not_covered" };

  function summaryOf(data) {
    var s = data && data.summary;
    return s && typeof s === "object" ? s : null;
  }

  /** A whole number of jobs the server counted, or 0 for anything else. */
  function jobCount(n) {
    return typeof n === "number" && isFinite(n) && n >= 0 ? Math.round(n) : 0;
  }

  /** "1 job", "2 jobs"; with an adjective, "2 linked jobs". */
  function jobsText(n, adjective) {
    return n + " " + (adjective ? adjective + " " : "") + "job" + (n === 1 ? "" : "s");
  }

  /** Whether the server could count the jobs: Raken was read. Until then no row carries a status,
   *  so its counts are no figure (null), never zeros. */
  function countsKnown(s) {
    return !!s && s.raken_read !== false && !!s.counts && typeof s.counts === "object";
  }

  function statusLabel(id) {
    for (var i = 0; i < STATUS_LABELS.length; i++) {
      if (STATUS_LABELS[i][0] === id) return STATUS_LABELS[i][1];
    }
    return "";
  }

  /** The four count tiles, On plan, Behind, Over budget, Not linked: the server's counts (a job
   *  Behind and Over budget is counted under both), and which one is filtering the list (`active`).
   *  With Raken not read each count is null (the page draws a dash) and the tile is disabled.
   *  [] when the response has no summary: no strip rather than a row of zeros. */
  function countTiles(data, active) {
    var s = summaryOf(data);
    if (!s) return [];
    var known = countsKnown(s);
    return SUMMARY_COUNTS.map(function (id) {
      return { id: id, label: statusLabel(id), count: known ? jobCount(s.counts[id]) : null,
        pressed: known && active === id, disabled: !known, help: "count_" + id };
    });
  }

  /** The count filtering the list: the one pressed, or none while the counts are not known (no row
   *  carries a status then, so it would empty the list). Only the four counts filter
   *  (plan_vs_actual.status_filter is the same rule on the server). */
  function statusFilter(data, status) {
    return countsKnown(summaryOf(data)) && SUMMARY_COUNTS.indexOf(status) >= 0 ? status : "";
  }

  /** The line under the count tiles: why they are not known, or why they add up to fewer jobs
   *  than the list holds (a job whose budget could not be read, or is still being read from
   *  Dropbox (#954), is in no count). "" otherwise. */
  function countsNote(data) {
    var s = summaryOf(data);
    if (!s) return "";
    if (!countsKnown(s)) return "Raken has not been read, so the counts are not known.";
    var n = jobCount(s.unflagged);
    if (!n) return "";
    // Of the jobs in no count, those whose budget is still being read: the server flags none of
    // them, so they are the ones carrying none of the four counts' flags.
    var rows = data && Array.isArray(data.projects) ? data.projects : [];
    var reading = Math.min(n, rows.filter(function (p) {
      if (!p || typeof p !== "object" || !budgetReading(p)) return false;
      var flags = Array.isArray(p.statuses) ? p.statuses : [];
      return !flags.some(function (f) { return SUMMARY_COUNTS.indexOf(f) >= 0; });
    }).length);
    var rest = n - reading;
    if (!reading) {
      return n === 1 ? "1 job is in no count: its budget could not be read."
        : jobsText(n) + " are in no count: their budgets could not be read.";
    }
    if (!rest) {
      return n === 1 ? "1 job is in no count: its budget is still being read from Dropbox."
        : jobsText(n) + " are in no count: their budgets are still being read from Dropbox.";
    }
    return jobsText(n) + " are in no count: " + reading + (reading === 1 ? " budget is" : " budgets are")
      + " still being read from Dropbox and " + rest + " could not be read.";
  }

  /** The status filter after a count is pressed: that count, or none when it was already the one
   *  pressed. Only the four counts filter. */
  function toggleStatus(active, id) {
    if (SUMMARY_COUNTS.indexOf(id) < 0) return "";
    return active === id ? "" : id;
  }

  /** The line beside the search box: "5 jobs", or "2 of 5 jobs" while the search, a count, or the
   *  Work type or Foreman filter (`filters`) narrows the list. */
  function listCountText(shown, total, q, status, filters) {
    var f = filters || {};
    if (String(q || "").trim() || status || f.work_type || f.foreman) {
      return shown + " of " + total + " jobs";
    }
    return jobsText(total);
  }

  /** What a list filtered down to nothing says, naming the filters. "" when nothing filters it. */
  function noMatchText(q, status, filters) {
    var f = filters || {};
    var label = statusLabel(status);
    var searched = !!String(q || "").trim();
    if (f.work_type || f.foreman) {
      var items = [];
      if (f.work_type) items.push(String(f.work_type));
      if (f.foreman) {
        items.push(filterKey(f.foreman) === FOREMAN_NONE ? NO_FOREMAN_LABEL
          : "Foreman " + String(f.foreman).trim());
      }
      if (label) items.push(label);
      return "No job matches " + (searched ? "the search and " : "") + "the filters: "
        + items.join(", ") + ".";
    }
    if (searched && label) return "No " + label + " job matches the search.";
    if (searched) return "No job matches the search.";
    return label ? "No job is " + label + "." : "";
  }

  // ── the Excel download (#785) ──
  var DOWNLOAD_PATH = "/api/project-analytics/export.xlsx";
  // The search and the three filters, in the order the download's and the address's query strings
  // name them. VIEW_KEYS add the page and the page size: the address's own keys (#819). Every other
  // key in the address belongs to someone else (Connect Raken's raken_code and raken_state, #781).
  var FILTER_KEYS = ["q", "status", "work_type", "foreman"];
  var VIEW_KEYS = FILTER_KEYS.concat(["page", "per"]);

  /** The download's address: the list as it is filtered on screen, the pressed count (`status`,
   *  one of the four counts), the search text (`q`) and the Work type and Foreman filters
   *  (`filters`, #819) as query parameters, each cut to SEARCH_MAX. Never the page or the page
   *  size: the file holds every matching job. The server filters with this file's own rule
   *  (plan_vs_actual.visible_projects mirrors visibleProjects). A GET: it writes nothing. */
  function downloadHref(q, status, filters) {
    var f = filters || {};
    var parts = [];
    if (status && SUMMARY_COUNTS.indexOf(status) >= 0) {
      parts.push("status=" + encodeURIComponent(status));
    }
    var given = { q: q, work_type: f.work_type, foreman: f.foreman };
    FILTER_KEYS.forEach(function (k) {
      if (k === "status") return;      // first, above: one of the four counts or nothing
      var text = String(given[k] == null ? "" : given[k]).slice(0, SEARCH_MAX);
      if (text.trim()) parts.push(k + "=" + encodeURIComponent(text));
    });
    return DOWNLOAD_PATH + (parts.length ? "?" + parts.join("&") : "");
  }

  // ── the pager (#819): the page splits the list it has; the server always sends it whole ──
  var PAGE_SIZES = [25, 50, 100];
  var PAGE_SIZE = 25;
  // The highest page the address may name (six digits); a page past the end shows the last page.
  var PAGE_MAX = 999999;
  var ELLIPSIS = "…";

  function perOf(n) {
    return PAGE_SIZES.indexOf(n) >= 0 ? n : PAGE_SIZE;
  }

  /** The page numbers the pager shows: every one up to seven pages, else the first, the last and
   *  the ones around the page shown, with an ellipsis for each gap (always seven items). */
  function pageItems(page, pages) {
    var out = [];
    var i;
    if (pages <= 7) {
      for (i = 1; i <= pages; i++) out.push(i);
      return out;
    }
    if (page <= 4) return [1, 2, 3, 4, 5, ELLIPSIS, pages];
    if (page >= pages - 3) {
      out = [1, ELLIPSIS];
      for (i = pages - 4; i <= pages; i++) out.push(i);
      return out;
    }
    return [1, ELLIPSIS, page - 1, page, page + 1, ELLIPSIS, pages];
  }

  /** The pager for `total` jobs at `per` a page (25, 50 or 100, else 25) on `page` (a page past
   *  the end is the last page, anything else odd the first): which rows (start, end), "Showing
   *  A–B of N" ("" for no jobs), whether Previous and Next can be pressed, and the page numbers. */
  function pageModel(total, page, per) {
    var n = typeof total === "number" && isFinite(total) && total > 0 ? Math.floor(total) : 0;
    var size = perOf(per);
    var pages = Math.max(1, Math.ceil(n / size));
    var p = typeof page === "number" && isFinite(page) && page >= 1 ? Math.floor(page) : 1;
    if (p > pages) p = pages;
    var start = (p - 1) * size;
    var end = Math.min(n, start + size);
    var text = !n ? "" : "Showing " + (start + 1 === end ? end : (start + 1) + "–" + end)
      + " of " + n;
    return { page: p, pages: pages, per: size, total: n, start: start, end: end, text: text,
      prev: p > 1, next: p < pages, items: pageItems(p, pages) };
  }

  /** The rows on the page `model` (pageModel) shows. */
  function pageSlice(rows, model) {
    return (Array.isArray(rows) ? rows : []).slice(model.start, model.end);
  }

  // ── the view in the address (#819) ──
  // The search, the three filters, the page and the page size live in the query string, so a
  // reload or a shared link opens the same list. The hash keeps choosing the tab (tabFromHash).
  /** A view with every value made safe: a status that is not one of the four counts, a page that
   *  is not a whole number from 1 to PAGE_MAX and a page size other than 25, 50 or 100 read as
   *  their defaults; each text is cut to SEARCH_MAX. */
  function cleanView(view) {
    var v = view && typeof view === "object" ? view : {};
    var text = function (x) { return typeof x === "string" ? x.slice(0, SEARCH_MAX) : ""; };
    var page = v.page;
    if (typeof page === "string") page = /^[1-9][0-9]{0,5}$/.test(page) ? Number(page) : 1;
    if (typeof page !== "number" || !(page >= 1 && page <= PAGE_MAX) || Math.floor(page) !== page) {
      page = 1;
    }
    var per = v.per;
    if (typeof per === "string") per = /^(25|50|100)$/.test(per) ? Number(per) : PAGE_SIZE;
    return { q: text(v.q), status: SUMMARY_COUNTS.indexOf(v.status) >= 0 ? v.status : "",
      work_type: text(v.work_type), foreman: text(v.foreman), page: page, per: perOf(per) };
  }

  /** The view a query string ("?q=…&status=…&work_type=…&foreman=…&page=…&per=…") asks for.
   *  Unknown keys are ignored, a repeated key's first value is read, junk is the default. */
  function readView(search) {
    var params = new URLSearchParams(String(search == null ? "" : search));
    var raw = {};
    VIEW_KEYS.forEach(function (k) { var x = params.get(k); if (x != null) raw[k] = x; });
    return cleanView(raw);
  }

  /** The query string for `view` ("" for the default view), defaults left out, so a plain list
   *  keeps a plain address. */
  function viewQuery(view) {
    var v = cleanView(view);
    var parts = [];
    FILTER_KEYS.forEach(function (k) {
      if (v[k].trim()) parts.push(k + "=" + encodeURIComponent(v[k]));
    });
    if (v.page !== 1) parts.push("page=" + v.page);
    if (v.per !== PAGE_SIZE) parts.push("per=" + v.per);
    return parts.length ? "?" + parts.join("&") : "";
  }

  /** The query string for the address `search` with `view` written into it: the view's own keys
   *  (VIEW_KEYS) replaced by viewQuery's, every other key kept as it was written, after them. The
   *  page writes the view with this, so another script's keys (Connect Raken's sign-in coming back
   *  to this page) are still in the address when that script reads them. */
  function addressSearch(search, view) {
    var own = viewQuery(view);
    var kept = String(search == null ? "" : search).replace(/^\?/, "").split("&")
      .filter(function (piece) {
        if (!piece) return false;
        var key = piece.split("=")[0];
        try { key = decodeURIComponent(key.replace(/\+/g, " ")); } catch (e) { /* as written */ }
        return VIEW_KEYS.indexOf(key) < 0;
      });
    if (!kept.length) return own;
    return (own ? own + "&" : "?") + kept.join("&");
  }

  /** The view after `patch`: a change to the search, a filter or the page size goes back to page
   *  1, so the list never sits on a page that no longer exists. `view` itself is not changed. */
  function nextView(view, patch) {
    var cur = cleanView(view);
    var next = cleanView(Object.assign({}, cur, patch || {}));
    var moved = FILTER_KEYS.concat(["per"]).some(function (k) {
      return next[k] !== cur[k];
    });
    if (moved) next.page = 1;
    return next;
  }

  /** Clear filters: no search and no filter, page 1. The page size is not a filter and stays. */
  function clearedView(view) {
    return cleanView({ per: cleanView(view).per });
  }

  /** Whether the search or any filter is set in `view` (Clear filters is shown then). */
  function filtersActive(view) {
    var v = cleanView(view);
    return FILTER_KEYS.some(function (k) { return !!v[k].trim(); });
  }

  /** The view once a list has loaded: a Work type or Foreman the selects do not offer is dropped,
   *  one they offer in another spelling takes theirs, and a Status is dropped while the counts are
   *  not known (it filters nothing then, statusFilter). Dropping one is a filter change, so the
   *  view goes back to page 1; a new spelling is not. Nothing is dropped before a job is listed. */
  function settleView(view, data) {
    var v = cleanView(view);
    if (!data || !Array.isArray(data.projects) || !data.projects.length) return v;
    var settled = { status: statusFilter(data, v.status),
      work_type: workTypeFilter(data, v.work_type), foreman: foremanFilter(data, v.foreman) };
    var dropped = Object.keys(settled).some(function (k) { return v[k].trim() && !settled[k]; });
    Object.assign(v, settled);
    if (dropped) v.page = 1;
    return v;
  }

  /** The filters in force for `view` over the list `data`: the search, the pressed count (none
   *  while the counts are not known, statusFilter), and the Work type and Foreman the selects
   *  offer. What the list, its count line, its no-match line and the download all use. */
  function viewFilters(data, view) {
    var v = cleanView(view);
    return { q: v.q, status: statusFilter(data, v.status), work_type: workTypeFilter(data, v.work_type),
      foreman: foremanFilter(data, v.foreman) };
  }

  /** The three selects' options, and whether the Status one can be used: like the count buttons,
   *  not while the counts are not known (Raken not read). */
  function filterOptions(data) {
    return { work_types: workTypeOptions(data), foremen: foremanOptions(data && data.projects),
      statuses: SUMMARY_COUNTS.map(function (id) { return { value: id, label: statusLabel(id) }; }),
      status_known: countsKnown(summaryOf(data)) };
  }

  /** The saved file's name: the server's (it carries the Central day the file was made), else
   *  one made from `today` (a Central "YYYY-MM-DD"). Only a plain .xlsx name is taken. */
  function downloadName(disposition, today) {
    var m = /filename="([A-Za-z0-9._-]+\.xlsx)"/.exec(String(disposition || ""));
    if (m && m[1].indexOf("..") < 0) return m[1];
    return "project-analytics-" + today + ".xlsx";
  }

  /** Last week's figure tile: the previous Monday to Friday, Budgeted hours for the week against
   *  Actual hours over the linked jobs in the list. When Raken has not been read the planned
   *  figure still shows (for every job with a Job number) and Actual hours are a dash, never 0, and
   *  the note says so plainly. A Workday with no Crew size adds nothing to Budgeted hours for
   *  the week, and the note says that too. null without a summary. The server's `raken` is one of
   *  LAST_WEEK. Never "Budgeted hours" alone: that is a job's figure up to yesterday, not one
   *  week's; and never the Budget, the job's whole allowance from its estimate. */
  function lastWeekTile(data) {
    var s = summaryOf(data);
    var w = s && s.last_week && typeof s.last_week === "object" ? s.last_week : null;
    if (!w) return null;
    var range = validDay(w.from) && validDay(w.to)
      ? DOW_SHORT[K.dow(w.from)] + ", " + K.dayLabel(w.from, false) + " – "
        + DOW_SHORT[K.dow(w.to)] + ", " + K.dayLabel(w.to, false)
      : "";
    var jobs = jobCount(w.jobs);
    var out = { range: range, planned: numLabel(w.planned_hours), actual: "—", note: "" };
    if (w.raken === LAST_WEEK.read) {
      out.actual = decLabel(w.actual_hours);
      out.note = jobs ? "Over the " + jobsText(jobs, "linked") + " in the list."
        : "No job is linked to Raken.";
    } else if (w.raken === LAST_WEEK.not_covered) {
      out.note = "Raken's last read stops before the end of last week.";
    } else {
      out.note = "Raken has not been read, so Actual hours are not known. Budgeted hours for the"
        + " week are for the " + jobsText(jobs) + " with a Job number.";
    }
    if (w.crew_size_missing === true) {
      out.note += typeof w.planned_hours === "number"
        ? " Some Workdays have no Crew size, so Budgeted hours for the week are short."
        : " No Workday last week has a Crew size, so Budgeted hours for the week are not known.";
    }
    return out;
  }

  /** The Budget totals' figure tile: the total Budget against total Projected total hours,
   *  Over/under signed, over the linked jobs with a Budget (#877), and how many of the
   *  linked jobs that is. Whether Raken was read is the summary's own `raken_read`. null without
   *  a summary. */
  function budgetTile(data) {
    var s = summaryOf(data);
    var b = s && s.budget && typeof s.budget === "object" ? s.budget : null;
    if (!b) return null;
    var jobs = jobCount(b.jobs);
    var linked = jobCount(b.linked_jobs);
    var out = { budgeted: numLabel(b.budgeted_hours), projected: numLabel(b.projected_total_hours),
      over_under: overUnderLabel(b.over_under),
      over: typeof b.over_under === "number" && b.over_under < 0, note: "" };
    // Linked jobs whose budget is still being read from Dropbox (#954): never "No linked job has
    // a Budget." meanwhile.
    var reading = s.raken_read === false ? 0 : linkedReading(data);
    var readingWords = reading + " still being read from Dropbox…";
    if (s.raken_read === false) out.note = "Raken has not been read.";
    else if (!jobs && reading) out.note = "Still reading the budgets from Dropbox…";
    else if (!jobs) out.note = "No linked job has a Budget.";
    else out.note = jobs + " of " + jobsText(linked, "linked") + (jobs === 1 ? " has" : " have")
      + " a Budget" + (reading ? ". " + readingWords : "");
    return out;
  }

  /** Why a Not linked row is not linked. "" for any other row. */
  function notLinkedNote(p) {
    var r = rakenOf(p);
    if (r.state !== RAKEN.not_linked) return "";
    var num = p && p.job_number ? String(p.job_number) : "";
    if (r.reason === REASON.no_job_number || !num) return "No Job number on the calendar";
    var dups = Array.isArray(r.duplicates) ? r.duplicates.filter(Boolean) : [];
    if (r.reason !== REASON.duplicate || dups.length < 2) {
      return "No Raken project carries Job number " + num;
    }
    var names = dups.map(function (d) {
      return d && typeof d.name === "string" && d.name.trim() ? d.name.trim() : "an unnamed project";
    });
    var list = names.length === 2 ? names[0] + " and " + names[1]
      : names.slice(0, -1).join(", ") + " and " + names[names.length - 1];
    var count = dups.length === 2 ? "Two" : String(dups.length);
    return count + " Raken projects carry Job number " + num + ": " + list;
  }

  /** True while the server says a "Refresh now" is reading Raken. */
  function rakenRefreshing(data) {
    return !!(data && data.raken && data.raken.refreshing === true);
  }

  /** "Raken as of <Central time>", what to do when Raken has not been read yet, and whether a
   *  refresh is running. Which way Raken was read (#876) is for the admin's Connect Raken line
   *  only: "MCP" and "Public API" mean nothing to the people reading this line. */
  function asOfText(data) {
    var r = data && data.raken && typeof data.raken === "object" ? data.raken : {};
    var at = centralStamp(r.as_of);
    if (rakenRefreshing(data)) {
      return at ? "Raken as of " + at + " (Central). Refreshing…" : "Refreshing Raken…";
    }
    if (at) return "Raken as of " + at + " (Central)";
    if (r.state === RAKEN.not_refreshed) return "Raken has not been read yet. Press Refresh now.";
    return "";
  }

  /** The one plain sentence about Raken the server sent (not connected, expired, unreachable…). */
  function rakenMessage(data) {
    var m = data && data.raken && data.raken.message;
    return typeof m === "string" ? m : "";
  }

  /** A Raken-only project's name, or words for one Raken sent without a name. */
  function rakenOnlyName(x) {
    return x && typeof x.name === "string" && x.name.trim() ? x.name.trim() : "Unnamed Raken project";
  }

  /** A whole positive number the server sent, or null. */
  function serverCount(data, key) {
    var n = data && data[key];
    return typeof n === "number" && isFinite(n) && n > 0 ? n : null;
  }

  /** The line under the list. The hours in a workday are the server's (`hours_per_workday`, an
   *  admin's setting, #878), as in Budgeted hours and Projected total hours. It ends saying
   *  how many jobs with a Punch were left out of the list (`punch_left_out`, Hanz 2026-12-04), and
   *  apart from them how many Punches that match no job (`punch_alone_left_out`): such a Punch is
   *  no job, so it is never counted as one. */
  function pvaFootText(data) {
    var through = dayLong(data && data.so_far_through);
    var n = serverCount(data, "hours_per_workday");
    var hours = n == null ? "the hours in a workday" : String(n);
    var punch = serverCount(data, "punch_left_out");
    var alone = serverCount(data, "punch_alone_left_out");
    return (through ? "Counts so far run through yesterday, " + through + ". " : "")
      + "Budgeted hours = Workdays so far × Crew size × " + hours
      + ". Projected total hours = Actual hours + Workdays after Raken's last read × Crew size × "
      + hours + ". Actual workdays, Actual crew size and Actual hours come from Raken time cards;"
      + " the Budget from each job's estimate, in the tool or in Dropbox."
      + (punch == null ? "" : punch === 1 ? " 1 job with a Punch is left out."
        : " " + punch + " jobs with a Punch are left out.")
      + (alone == null ? "" : alone === 1 ? " 1 Punch that matches no job is left out."
        : " " + alone + " Punches that match no job are left out.");
  }

  /** What an empty list says. The window is the server's (`window_days`). */
  function pvaEmptyText(data) {
    var n = serverCount(data, "window_days");
    return n == null
      ? "No jobs are running, finished lately, or starting soon."
      : "No jobs are running, finished in the last " + n + " days, or starting in the next "
        + n + " days.";
  }

  // ── the job detail (#789) ───────────────────────────────────────────
  /** The four pairs of the job detail, Plan (the calendar) against Actual (Raken), worded as the
   *  list words them, larger. The Budget pair's plan side is the Budget and its Raken side
   *  Projected total hours, with Over/under. `help` names the HEADING_HELP key of the pair's
   *  heading (`label`), of each figure (`plan`, `actual`) and of Over/under (`extra`). */
  function detailPairs(p) {
    var rc = rakenCells(p);
    var bc = budgetCells(p);
    var q = p && typeof p === "object" ? p : {};
    return [
      { id: "days", label: "Days", plan: numLabel(q.workdays_so_far),
        planSub: "Budgeted workdays", actual: rc.days, actualSub: "Actual workdays",
        note: rc.days_note, extra: "", over: false, bar: null,
        help: { label: "pair_days", plan: "workdays_so_far", actual: "days_clocked", extra: "" } },
      { id: "crew", label: "Crew", plan: numLabel(q.crew_size), planSub: "Budgeted crew size",
        actual: rc.on_site, actualSub: "Actual crew size, average a day", note: "", extra: "",
        over: false, bar: null,
        help: { label: "pair_crew", plan: "crew_size", actual: "on_site", extra: "" } },
      { id: "hours", label: "Hours so far", plan: numLabel(q.planned_hours),
        planSub: "Budgeted hours", actual: rc.hours, actualSub: "Actual hours", note: "",
        extra: "", over: false, bar: hoursBar(p),
        help: { label: "pair_hours", plan: "planned_hours", actual: "actual_hours", extra: "" } },
      { id: "budget", label: "Budget", plan: bc.budgeted, planSub: "Budget",
        actual: bc.projected, actualSub: "Projected total hours", note: bc.note,
        extra: bc.projection ? bc.over_under : "", over: bc.over, bar: bc.bar,
        help: { label: "pair_budget", plan: "budgeted_hours", actual: "projected_total_hours",
          extra: "over_under" } },
    ];
  }

  // ── How these numbers are worked out (Hanz, 2026-12-04) ──────────────
  /** "1 day", "3 days". */
  function plural(n, word) {
    return n + " " + word + (n === 1 ? "" : "s");
  }

  function isNum(n) {
    return typeof n === "number" && isFinite(n);
  }

  /** Hours as the working writes them: at the server's own precision (it rounds every figure to
   *  two decimals), trailing zeros dropped, "1,234.5". Never rounded to whole hours, so the sums
   *  the working shows add up as printed ("399.65 budget - 395.25 projected = +4.4", where whole
   *  hours would read "400 - 395 = +4"). The list and the pairs keep their whole hours. */
  function exactLabel(n) {
    if (!isNum(n)) return "—";
    return (Math.round(n * 100) / 100).toLocaleString("en-US", { maximumFractionDigits: 2 });
  }

  /** Over/under in the working: "+4.4 h", "−22.4 h", "0 h". */
  function signedExact(n) {
    if (!isNum(n)) return "—";
    return n === 0 ? "0 h" : (n > 0 ? "+" : "−") + exactLabel(Math.abs(n)) + " h";
  }

  /** " (2 days on a bar with no Crew size add nothing)", or "" for none. */
  function noCrewNote(n) {
    return n ? " (" + plural(n, "day") + " on a bar with no Crew size add" + (n === 1 ? "s" : "")
      + " nothing)" : "";
  }

  /** "A", "A and B", "A, B and C". */
  function andList(items) {
    return items.length < 2 ? items.join("") : items.slice(0, -1).join(", ") + " and "
      + items[items.length - 1];
  }

  /** The bottom of a job's detail: one plain line per figure, with that job's own numbers plugged
   *  in. Built ONLY from numbers the server sent for the row: each bar's own Workdays, Crew size and
   *  hours (planned_hours_so_far, workdays_ahead, hours_ahead), and every total is the row's own
   *  figure (planned_hours, projected_total_hours, how_far_off...), never added up here, so the
   *  working can never disagree with the figures on the page. `data` gives the Hours a day. Dates
   *  are Central days ("Dec 2"). Hours are written at the server's precision (exactLabel), so the
   *  sums shown add up, and a figure two lines both name is written the same way in each. A line
   *  shows only when its figure does: a job not linked has no Raken lines, a job with no Budget
   *  no budget lines. */
  function workingLines(p, data) {
    var q = p && typeof p === "object" ? p : {};
    var r = rakenOf(q);
    var linked = r.state === RAKEN.linked;
    var n = serverCount(data, "hours_per_workday");
    var h = n == null ? "the Hours a day" : n + " h";
    var bars = [].concat(Array.isArray(q.mobilizations) ? q.mobilizations : [],
      Array.isArray(q.punches) ? q.punches : []).filter(function (m) {
      return m && typeof m === "object";
    });
    var through = validDay(r.through) ? K.dayLabel(r.through, false) : "";
    var lines = [];

    var terms = [];
    var noCrew = 0;
    bars.forEach(function (m) {
      var d = isNum(m.workdays_so_far) ? m.workdays_so_far : 0;
      if (!d) return;
      if (isNum(m.planned_hours_so_far) && isNum(m.crew_size)) {
        terms.push(plural(d, "day") + " x " + m.crew_size + " crew x " + h);
      } else {
        noCrew += d;
      }
    });
    lines.push("Budgeted hours = " + (terms.length ? terms.join(" + ") + " = " : "")
      + exactLabel(q.planned_hours) + noCrewNote(noCrew));

    if (linked && isNum(r.projected_total_hours)) {
      var ahead = [];
      var noCrewAhead = 0;
      // Every day ahead at its own bar's Crew size, from the calendar alone (#945): the people on
      // site never change it, so an older response's recent_crew is not read.
      bars.forEach(function (m) {
        var d = isNum(m.workdays_ahead) ? m.workdays_ahead : 0;
        if (!d) return;
        if (isNum(m.hours_ahead) && isNum(m.crew_size)) {
          ahead.push(plural(d, "day") + " left x " + m.crew_size + " crew x " + h);
        } else {
          noCrewAhead += d;
        }
      });
      // The hours still to come: the days ahead and any day Raken has not read yet.
      // With no day ahead to write, say why only when nothing else is to come: days on a bar with
      // no Crew size are not "nothing left", and an unread day is itself a term.
      var toCome = ahead.slice();
      var unread = isNum(r.not_read_hours) && r.not_read_hours > 0;
      if (unread) {
        toCome.push(exactLabel(r.not_read_hours)
          + " h booked before today that Raken has not read yet");
      } else if (!ahead.length) {
        toCome.push(noCrewAhead ? "no days ahead with a Crew size" : "nothing left on the calendar");
      }
      var parts = [exactLabel(r.actual_hours) + " actual"].concat(toCome);
      // Projected additional hours (Hanz, 2026-12-14): the same terms without the Actual hours,
      // ending on the server's own figure. Shown only when the server sent it. The no-Crew-size
      // note is said once: on that line, whose terms the days are missing from, else (an older
      // response with no additional figure) on the Projected total hours line.
      var more = isNum(r.projected_additional_hours);
      lines.push("Projected total hours = " + parts.join(" + ") + " = "
        + exactLabel(r.projected_total_hours) + (more ? "" : noCrewNote(noCrewAhead)));
      if (more) {
        lines.push("Projected additional hours = " + toCome.join(" + ") + " = "
          + exactLabel(r.projected_additional_hours) + noCrewNote(noCrewAhead));
      }
    }

    var bc = budgetCells(q);
    var bud = budgetOf(q);
    if (bc.projection) {
      lines.push("Over/under = " + exactLabel(bud.budgeted_hours) + " budget - "
        + exactLabel(r.projected_total_hours) + " projected = " + signedExact(r.over_under));
    }

    var off = offOf(q);
    var st = Array.isArray(q.statuses) ? q.statuses : [];
    var b = st.indexOf(STATUS.behind) >= 0 && off.behind && typeof off.behind === "object"
      ? off.behind : null;
    if (b) {
      var groups = (Array.isArray(b.by_crew) ? b.by_crew : []).filter(function (g) {
        return g && isNum(g.days) && isNum(g.crew);
      }).map(function (g) { return plural(g.days, "day") + " x " + g.crew + " crew x " + h; });
      var none = isNum(b.days_no_crew) ? b.days_no_crew : 0;
      lines.push("Behind = " + numLabel(b.days_missed) + " missed of " + numLabel(b.days_booked)
        + " booked = " + pctText(b.percent) + "; "
        + (groups.length ? groups.join(" + ") + " = " : "") + exactLabel(b.hours) + " h"
        + (none ? " (" + plural(none, "missed day") + (none === 1 ? " has" : " have")
          + " no Crew size and add" + (none === 1 ? "s" : "") + " nothing)" : ""));
    }
    var o = st.indexOf(STATUS.over_budget) >= 0 && off.over_budget
      && typeof off.over_budget === "object" ? off.over_budget : null;
    if (o) {
      var hrs = exactLabel(o.hours);
      lines.push("Over budget = " + exactLabel(o.projected_total_hours) + " projected - "
        + exactLabel(o.budgeted_hours) + " budget = " + hrs + " h"
        + (pctText(o.percent) ? "; " + hrs + " of " + exactLabel(o.budgeted_hours) + " = "
          + pctText(o.percent) : ""));
    }

    if (linked) {
      lines.push("Actual workdays = " + numLabel(r.days_clocked) + " of " + numLabel(r.days_booked)
        + " booked weekdays so far" + (through ? " (through " + through + ")" : ""));
      lines.push("Actual hours = " + exactLabel(r.actual_hours) + ", from Raken time cards"
        + (through ? " through " + through : ""));
    }

    if (bc.shown) {
      var ests = (Array.isArray(bud.estimates) ? bud.estimates : []).filter(function (e) {
        return e && typeof e === "object" && isNum(e.man_hours);
      });
      var from = ests.map(function (e) {
        var x = estimateLine(e);
        return x.file ? "the Dropbox workbook " + x.file : "the estimate " + x.name;
      });
      lines.push("Budget = " + (ests.length > 1 ? ests.map(function (e) {
        return exactLabel(e.man_hours);
      }).join(" + ") + " = " : "") + exactLabel(bud.budgeted_hours)
        + (from.length ? ", from " + andList(from) : ""));
    }
    return lines;
  }

  // ── the heading labels (Hanz, 2026-12-04) ───────────────────────────
  // "A hover label for all the headers on where it comes from and what it does." Every figure
  // heading on the page names one key of this table (data-help), and the page shows its two parts
  // on hover, focus or tap: `from`, where the figure comes from, and `tells`, what it tells you.
  // The ONE place these words live, so a heading and its label cannot drift apart:
  // tests/test_pva_heading_help.py checks that every key the page names is here, every key here is
  // used, and every heading in the sources names one. The words are GLOSSARY.md's, and true to
  // backend/plan_vs_actual.py, raken_actuals.py and pva_budget.py: "so far" stops at yesterday,
  // Actual hours at Raken's last read, Workdays are Monday to Friday, a day booked on two bars counts
  // once, Raken is read at 7:30 AM Central (the Daily refresh) and on Refresh now. A figure the server
  // works out is "worked out by Project Analytics", never "by Treadwell" (read as a person, by hand).
  // "{hours}" is the server's Hours a day ("8 hours a day"), filled in by headingHelp().
  var RAKEN_READ = "read each morning at 7:30 AM Central and whenever someone presses Refresh now";
  var PRESS_COUNT = "Press it to show only those jobs.";
  var COUNTED = "Counted by Project Analytics from each job's Status, once Raken has been read.";
  // Actual hours stop at Raken's last read, so the plan takes over the day after it: the Workdays
  // from today (raken_actuals' hours ahead) and any day before today the read did not reach
  // (its not_read_hours).
  var PROJECTED_FROM = "Worked out by Project Analytics: Actual hours so far, plus each Workday from"
    + " the day after Raken's last read to each bar's last day, times its Crew size, times"
    + " {hours}.";
  var HEADING_HELP = {
    // The list's columns (and the same figures in the job detail).
    job: {
      from: "From the Treadwell Projects calendar: the job's name and Job number from its bars,"
        + " its Work type from their colour, and its Foreman.",
      tells: "Which job the row is; a job with a Punch on the calendar is left out of the list."
        + " Press the name to open the job's detail." },
    deadline: {
      from: "From the Treadwell Projects calendar: the last day of the job's last Mobilization.",
      tells: "When the work must be finished. With it, the Workdays left from today (Monday to"
        + " Friday only), the day the job starts, or Finished." },
    workdays_so_far: {
      from: "From the Treadwell Projects calendar: each Monday to Friday the job's bars cover,"
        + " up to yesterday. A day booked on two bars counts once.",
      tells: "How many days a crew was planned on site so far. Set against Actual workdays to"
        + " tell whether the job is Behind." },
    days_clocked: {
      from: "From Raken time cards, " + RAKEN_READ + ".",
      tells: "How many of the Budgeted workdays had anyone clocked in; fewer than budgeted"
        + " means the job is Behind. \"2 of 3\" means 2 Actual workdays of the 3 booked days"
        + " Raken's last read covered, shown when that read stopped before yesterday." },
    crew_size: {
      from: "From the Treadwell Projects calendar: the crew number on the job's bar running"
        + " today, else on the bar that started most recently, else on the next bar to start.",
      tells: "How many people the plan puts on site a day. Set against Actual crew size." },
    on_site: {
      from: "From Raken time cards: the people with hours on each day clocked in, added up, then"
        + " divided by the Actual workdays.",
      tells: "How many people were on the job a day, on average. Below the Budgeted crew size"
        + " means smaller crews than planned." },
    planned_hours: {
      from: "Worked out from the Treadwell Projects calendar: each bar's Workdays up to"
        + " yesterday, times its Crew size, times {hours}, added up.",
      tells: "The labor hours the schedule called for so far, not the job's whole Budget. Set"
        + " against Actual hours; a bar with no Crew size adds nothing." },
    actual_hours: {
      from: "From Raken time cards on the Raken project with the job's Job number, up to Raken's"
        + " last read: yesterday, unless a morning read failed.",
      // No bar under Actual hours (Hanz, 2026-12-05): they count every day, Budgeted hours
      // only the booked ones, so a bar setting one against the other misled.
      tells: "The labor hours really recorded on the job so far, on any day, booked or not, so"
        + " they can run past Budgeted hours. They fill the budget bar under Projected total"
        + " hours." },
    // Hanz, 2026-12-14: between Actual hours and Projected total hours, the hours still to come.
    // From the calendar alone (#945): each bar's own Crew size, never the people on site.
    projected_additional: {
      from: "Worked out by Project Analytics from the Treadwell Projects calendar: each Workday"
        + " from today to each bar's last day, times that bar's Crew size, times {hours}, plus"
        + " the plan of any earlier Workday Raken has not read yet.",
      tells: "The hours still to come; Actual hours plus these make the Projected total hours."
        + " A finished job has 0 once Raken has read every day; a bar with no Crew size adds"
        + " nothing." },
    projected_total: {
      from: PROJECTED_FROM + " The Budget comes from the job's estimate.",
      // The one budget bar under the figure, and the figure's own label: the budget's source.
      tells: "How many hours the job is on track to take in all, and Over/under against its"
        + " Budget. The bar fills the budget with Actual hours, red past it, and marks"
        + " where the projection ends; hover or tap the figure to see where the budget came"
        + " from." },
    status: {
      from: "Worked out by Project Analytics from the row's own figures, once Raken has been read.",
      tells: "On plan, or each flag that fits: Behind (a booked day was missed), Over budget or"
        + " Not linked (no Job number, no Raken project carrying it, or two). A job whose"
        + " estimates could not be read is never On plan, but can still be Behind." },
    how_far_off: {
      from: "Worked out by Project Analytics from the row's own figures: the booked days missed"
        + " and the hours they were planned for, and Projected total hours past the Budget.",
      tells: "How far a Behind job is behind (missed days as a share of the Budgeted workdays,"
        + " and the hours booked for them) and how far an Over budget job is over (as a share of"
        + " its Budget, and in hours)." },

    // The summary strip.
    count_on_plan: { from: COUNTED,
      tells: "Jobs linked to Raken, with estimates that could be read, that are neither"
        + " Behind nor Over budget. " + PRESS_COUNT },
    count_behind: { from: COUNTED,
      tells: "Jobs with fewer Actual workdays than Budgeted workdays; one also over budget is"
        + " counted under both. " + PRESS_COUNT },
    count_over_budget: { from: COUNTED,
      tells: "Jobs projected past their Budget. " + PRESS_COUNT },
    count_not_linked: { from: COUNTED,
      tells: "Jobs with nothing to compare: no Job number, no Raken project carrying it, or two"
        + " carrying it. " + PRESS_COUNT },
    last_week: {
      from: "From the Treadwell Projects calendar and Raken time cards, for the latest Monday to"
        + " Friday that is over, in Central time: on a Saturday or Sunday, the week just ended.",
      tells: "Budgeted hours for the week against the hours really recorded, added up over the"
        + " jobs linked to Raken." },
    last_week_planned: {
      from: "Worked out from the calendar: each Workday booked that week, times its Crew size,"
        + " times {hours}, over the jobs linked to Raken (before Raken is read, every job with a"
        + " Job number).",
      tells: "The hours the schedule called for last week. Short when a day has no Crew"
        + " size." },
    last_week_actual: {
      from: "From Raken time cards: every hour recorded that Monday to Friday on the linked"
        + " jobs, booked day or not.",
      tells: "The hours really recorded last week, to set against the plan." },
    budget_totals: {
      from: "Added up over the jobs linked to Raken that have a Budget.",
      tells: "Whether those jobs, taken together, are on track to finish within the hours they"
        + " are allowed." },
    sum_budgeted: {
      from: "From each job's estimate, in the tool or in its Dropbox folder: its man-hours,"
        + " added up over these jobs.",
      tells: "The labor hours these jobs are allowed in all." },
    sum_projected: {
      from: "Worked out by Project Analytics for each of these jobs (Actual hours so far, plus"
        + " each Workday from the day after Raken's last read times Crew size times {hours}),"
        + " then added up.",
      tells: "The hours these jobs are on track to take in all." },
    over_under: {
      from: "Worked out by Project Analytics: the Budget minus Projected total hours.",
      tells: "Above zero leaves hours to spare; below zero is Over budget." },

    // The job detail.
    pair_days: {
      from: "From the calendar's Budgeted workdays, beside the Actual workdays on Raken time"
        + " cards.",
      tells: "Whether crews showed up on every day the plan booked." },
    pair_crew: {
      from: "From the calendar's Budgeted crew size, beside the Actual crew size on Raken time"
        + " cards.",
      tells: "Whether the crews on site are the size the plan called for." },
    pair_hours: {
      from: "From the calendar's Budgeted hours, up to yesterday, beside Raken's Actual"
        + " hours up to its last read.",
      tells: "Whether the job used more or fewer hours than the schedule called for so far." },
    pair_budget: {
      from: "From the job's estimate, beside the projection Project Analytics works out from"
        + " Raken and the calendar.",
      tells: "Whether the job is on track to finish within the hours it is allowed." },
    budgeted_hours: {
      from: "From the job's estimate: its man-hours in the tool, found by Job number, else by"
        + " name, else the newest estimate workbook in the job's Dropbox folder. Several"
        + " estimates with one Job number are added up.",
      tells: "The labor hours the job is allowed; none when no estimate is found. A name match"
        + " that is not sure is only a suggestion, with none until an admin confirms it, and an"
        + " admin's pick always wins." },
    projected_total_hours: {
      from: PROJECTED_FROM,
      tells: "How many hours the job is on track to take in all. A finished job is projected at"
        + " its Actual hours once Raken has read every day." },
    sec_estimate: {
      from: "From the job's estimate in the tool, found by Job number, else by name, else the"
        + " newest estimate workbook in its Dropbox folder.",
      tells: "Which estimate the Budget comes from. An admin can confirm a suggested one"
        + " or pick another." },
    sec_day_by_day: {
      from: "From the calendar's booked Workdays, up to two weeks past today, with Raken time"
        + " cards for each day up to Raken's last read.",
      tells: "How many people were planned and clocked in each day, and the hours; a booked day"
        + " nobody clocked in is marked. From today on, and on every day of a job not linked to"
        + " Raken, only the plan shows." },
    // The Day by day chart's key.
    key_crew_planned: {
      from: "From the Treadwell Projects calendar: the Crew sizes of the bars booked that day,"
        + " added up.",
      tells: "How many people the plan puts on site that day, drawn as the line across the"
        + " day's column." },
    key_clocked_in: {
      from: "From Raken time cards: the people with hours on the job that day.",
      tells: "How many people really clocked in, drawn as the bar. A bar past the line means"
        + " more people than planned." },
    key_missed: {
      from: "From the calendar and Raken time cards: a booked Workday, up to Raken's last read,"
        + " with no hours on it.",
      tells: "A day the plan booked that nobody clocked in to. Any such day makes the job"
        + " Behind." },
    key_future: {
      from: "From the Treadwell Projects calendar: each booked Workday from today to two weeks"
        + " ahead.",
      tells: "Raken has no hours for these days yet, so only the plan shows." },
    key_crew_missing: {
      from: "From the Treadwell Projects calendar: a bar booked that day with no crew number in"
        + " its title.",
      tells: "That day's plan is short, or unknown when no bar that day has a Crew size." },
    sec_events: {
      from: "From the Treadwell Projects calendar: every bar of this job.",
      tells: "Each Mobilization with its dates, Crew size and Foreman, and a link to it in"
        + " Google Calendar." },
    sec_working: {
      from: "Worked out by Project Analytics from this job's own figures on this page, with its"
        + " numbers plugged in.",
      tells: "How each figure for this job is reached, one line each, so it can be checked by"
        + " hand." },
    fact_job_number: {
      from: "From the Treadwell Projects calendar: the number at the start of the bar's title.",
      tells: "The job's number. It is how the job's Raken project and estimate are found." },
    fact_work_type: {
      from: "From the colour of the job's bar on the Treadwell Projects calendar.",
      tells: "What kind of work the job is, such as Epoxy or Polish." },
    fact_foreman: {
      from: "From the Treadwell Projects calendar: the name in the last brackets of the bar's"
        + " title, as in \"(Pat)\".",
      tells: "Who runs the job on site." },
    fact_start: {
      from: "From the Treadwell Projects calendar: the first day of the job's first"
        + " Mobilization.",
      tells: "When the work begins." },
    fact_marked: {
      from: "From the Treadwell Projects calendar: words in the bar's title, such as PW or Night"
        + " Work.",
      tells: "Anything special about the work, such as Prevailing wage or Night work." },

    // The admin's Hours a day, under the list.
    hours_a_day: {
      from: "From an admin's setting here, the same for everyone: 8 unless an admin changes it,"
        + " as over 8 hours a day is overtime.",
      tells: "Budgeted hours, Projected total hours and Over/under are all worked out with"
        + " this one number." },

    // In Raken, not on the calendar.
    sec_raken_only: {
      from: "From Raken time cards in the last two weeks, and the Job numbers on the Treadwell"
        + " Projects calendar.",
      tells: "Raken projects with hours whose Job number matches no job on the calendar (a job"
        + " with a Punch is on it): work the schedule does not show. They are never counted with"
        + " the jobs." },
    only_project: {
      from: "From Raken: the project's Job number and name.",
      tells: "Which Raken project has hours but no job on the calendar." },
    only_actual: {
      from: "From Raken time cards: every hour on that project since the date under the heading,"
        + " up to Raken's last read.",
      tells: "How much work went into it with no job on the calendar to set it against." },
    only_last_day: {
      from: "From Raken time cards: the latest day in the last two weeks with hours on that"
        + " project.",
      tells: "When crews last clocked in to it." },

    // The Schedule's details panel: one bar.
    bar_dates: {
      from: "From the Treadwell Projects calendar: this bar's first and last day.",
      tells: "The days this bar books, its Duration." },
    bar_workdays: {
      from: "Counted from this bar's dates on the Treadwell Projects calendar.",
      tells: "How many Monday to Friday days the bar books. Weekends never count." },
    bar_workdays_left: {
      from: "Counted from this bar's dates and today's date in Central time.",
      tells: "How many of the bar's Workdays are left, today included." },
    bar_deadline: {
      from: "From the Treadwell Projects calendar: the last day of this bar.",
      tells: "When this bar's work must be finished, and how far off that is." },
    bar_crew_size: {
      from: "From the Treadwell Projects calendar: the crew number in the bar's title.",
      tells: "How many people this bar puts on site each Workday." },

    // The Foremen tab (#952): finished jobs that came in under budget, by Foreman.
    fm_foreman: {
      from: "From the Treadwell Projects calendar: the Foreman named on the job's bars. A job two"
        + " Foremen shared counts wholly for the one with the most Budgeted workdays on it.",
      tells: "A Foreman with one job shows it under their name. With more, their figures add up"
        + " their jobs in the period and each job is listed under them." },
    fm_deadline: {
      from: "From the Treadwell Projects calendar: the last day of the job's last bar.",
      tells: "When the job was finished. A job belongs to the period its Deadline falls in." },
    fm_budget: {
      from: "From each job's estimate, in the tool or in Dropbox, found or confirmed by an admin.",
      tells: "The labor hours the job was allowed in all. A Foreman's row adds up their jobs'." },
    fm_actual: {
      from: "From Raken time cards on the Raken project with the job's Job number, " + RAKEN_READ
        + ".",
      tells: "The labor hours really recorded on the job. Below the Budget means it came in under"
        + " budget." },
    fm_under: {
      from: "Worked out by Project Analytics: the Budget minus the Actual hours.",
      tells: "How many labor hours the job came in under budget. A Foreman's row adds up their"
        + " jobs'." },
    fm_percent: {
      from: "Worked out by Project Analytics: Hours under divided by the Budget.",
      tells: "For a Foreman, all their Hours under divided by all their Budget, never an average"
        + " of their jobs' percents. Foremen are sorted by it." },
    fm_left_out: {
      from: "Counted by Project Analytics from this year's finished jobs with a Deadline in the"
        + " period.",
      tells: "The jobs that could not be measured, by why; jobs on or over budget are not counted"
        + " here. No found or confirmed Budget opens its jobs, where an admin can confirm or pick"
        + " an estimate." },
  };

  /** The label of heading `key`: {from, tells}, with "{hours}" worded as the server's Hours a day
   *  ("8 hours a day") or "the Hours a day" when the response has none. null for a key the table
   *  does not hold. */
  function headingHelp(key, data) {
    if (typeof key !== "string" || !Object.prototype.hasOwnProperty.call(HEADING_HELP, key)) {
      return null;
    }
    var h = HEADING_HELP[key];
    var n = serverCount(data, "hours_per_workday");
    var hours = n == null ? "the Hours a day" : n + (n === 1 ? " hour a day" : " hours a day");
    var fill = function (s) { return s.split("{hours}").join(hours); };
    return { from: fill(h.from), tells: fill(h.tells) };
  }

  /** A whole number of people, or null: what a day's planned crew or people on site may be. */
  function people(n) {
    return typeof n === "number" && isFinite(n) && n >= 0 ? n : null;
  }

  /** The Monday a Workday's week starts on, so the chart can mark where each week begins. */
  function weekOf(day) {
    return K.addDays(day, -((K.dow(day) + 6) % 7));
  }

  /** The day-by-day chart (#789): one column per entry the server sent (one per Workday of the
   *  job's Mobilizations and Punches, in date order). One scale serves the line and the bars: the
   *  most people planned or on site on any day (at least 1), so a day with more people than
   *  planned draws its bar past the line. Each column:
   *    tick     the planned crew as a percentage of the scale (null: no Crew size that day)
   *    bar      the people clocked in as a percentage (null: no Raken figure for the day)
   *    over     more people clocked in than planned
   *    warn     a Crew size is missing that day (the server's crew_size_missing): the plan shown
   *             is partial, or unknown when no Mobilization that day has one
   *    kind     "clocked" or "missed" (a past day Raken read), "future" (today on: the plan only)
   *             or "plan" (a past day with no Raken figure: a Not linked job, Raken not read)
   *    actual   the day's Actual hours, "" when there is no Raken figure
   *    planned  the budgeted hours that day, a dash when its Crew size is missing
   *    week     "Nov 16" on the first column of each week, else ""
   *    label    the column in words, for a screen reader. One day's people are "clocked in":
   *             Actual crew size is the GLOSSARY's average a day, which the Crew pair shows. */
  function dayChart(entries) {
    var list = (Array.isArray(entries) ? entries : []).filter(function (e) {
      return e && typeof e === "object" && validDay(e.date);
    });
    var scale = 1;
    list.forEach(function (e) {
      var c = people(e.planned_crew), s = e.future ? null : people(e.on_site);
      if (c != null && c > scale) scale = c;
      if (s != null && s > scale) scale = s;
    });
    var pct = function (n) { return n == null ? null : Math.round(n / scale * 1000) / 10; };
    var prevWeek = null;
    var columns = list.map(function (e) {
      var crew = people(e.planned_crew);
      var onSite = e.future ? null : people(e.on_site);
      var hasHours = !e.future && typeof e.hours === "number" && isFinite(e.hours);
      var kind = e.future ? "future" : (e.missed === true ? "missed"
        : (onSite != null || hasHours ? "clocked" : "plan"));
      var wk = weekOf(e.date);
      var week = wk !== prevWeek ? K.dayLabel(e.date, false) : "";
      prevWeek = wk;
      var day = DOW_SHORT[K.dow(e.date)] + ", " + K.dayLabel(e.date, false);
      var warn = crew == null || e.crew_size_missing === true;
      var words = crew == null ? ["Crew size missing"]
        : [crew + " budgeted crew"].concat(warn ? ["a Crew size is missing"] : []);
      if (kind === "missed") words.push("nobody clocked in, missed");
      else if (kind === "clocked") {
        if (onSite != null) words.push(onSite + " clocked in");
        if (hasHours) {
          words.push(decLabel(e.hours) + (people(e.planned_hours) != null
            ? " of " + decLabel(e.planned_hours) : "") + " hours");
        }
      }
      return {
        dow: DOW_SHORT[K.dow(e.date)], dom: String(Number(e.date.slice(8, 10))),
        week: week, kind: kind, tick: pct(crew), bar: pct(onSite),
        over: onSite != null && crew != null && onSite > crew, warn: warn,
        actual: kind === "clocked" || kind === "missed" ? (hasHours ? decLabel(e.hours) : "0") : "",
        planned: decLabel(e.planned_hours),
        label: day + ": " + words.join(", "),
      };
    });
    return { scale: scale, columns: columns };
  }

  /** The Plan vs Actual row holding a Schedule event, found by the EVENT ID among each row's
   *  Mobilizations and Punches, never by Job number or name: rows merge (#792), so an unnumbered
   *  Mobilization can sit in a Job number's row, and a row can take a Punch's Job number. */
  function rowForEvent(projects, id) {
    if (id == null || id === "") return null;
    var key = String(id);
    var rows = Array.isArray(projects) ? projects : [];
    for (var i = 0; i < rows.length; i++) {
      var p = rows[i];
      if (!p || typeof p !== "object") continue;
      var evs = [].concat(Array.isArray(p.mobilizations) ? p.mobilizations : [],
                          Array.isArray(p.punches) ? p.punches : []);
      for (var j = 0; j < evs.length; j++) {
        if (evs[j] && evs[j].id != null && String(evs[j].id) === key) return p;
      }
    }
    return null;
  }

  /** What a Schedule bar opens: "found" (that row's detail), "absent" (the list has loaded and no
   *  row holds the event: the details panel, saying why) or "unknown" (the list has not loaded:
   *  the details panel, saying nothing it cannot know). */
  function pvaLookup(data, id) {
    if (!data || !Array.isArray(data.projects)) return { state: "unknown", row: null };
    var row = rowForEvent(data.projects, id);
    return row ? { state: "found", row: row } : { state: "absent", row: null };
  }

  /** The details panel's line for a bar whose job is not in the list: a bar of a job with a Punch
   *  (`punch_left_out_ids`, the bar's event `id`) says that is why; any other is outside the
   *  window. The window is the server's (`window_days`); without it the line names no number, as
   *  pvaEmptyText does. */
  function notInPvaLine(data, id) {
    var punch = data && Array.isArray(data.punch_left_out_ids) ? data.punch_left_out_ids : [];
    if (id != null && punch.indexOf(String(id)) >= 0) {
      return "Not in Plan vs Actual: a job with a Punch is left out";
    }
    var n = serverCount(data, "window_days");
    return "Not in Plan vs Actual: outside "
      + (n == null ? "its window" : "the " + n + "-day window");
  }

  /** Where the detail's Back button goes: the Schedule when it was opened from there, else the
   *  list. */
  function detailBack(origin) {
    return origin === "schedule" ? { tab: "schedule", label: "Back to the Schedule" }
      : { tab: "pva", label: "Back to Plan vs Actual" };
  }

  /** "Open project": the job's Project in the tool, opened on its intake, which sends a v2 draft
   *  on to its own page (tests/test_v2_routing_guard.py lists this door). "" with no Project. */
  function projectHref(project) {
    var id = project && typeof project === "object" ? project.id : null;
    if ((typeof id !== "string" && typeof id !== "number") || String(id) === "") return "";
    return "/?d=" + encodeURIComponent(String(id)) + "&edit=1";
  }

  /** The words that end both the Schedule's details panel and Plan vs Actual's job detail:
   *  {href, label} for "Open project", {note} when no Project has the Job number yet, or null. */
  function projectFoot(project, jobNumber) {
    var href = projectHref(project);
    if (href) return { href: href, label: "Open project: " + (project.name || "this project") };
    if (jobNumber) return { note: "No project in this tool has Job number " + jobNumber + " yet." };
    return null;
  }

  /** A link the page may offer: https only, so a typed "javascript:" never becomes a link. */
  function httpsLink(u) {
    return typeof u === "string" && /^https:\/\//i.test(u.trim()) ? u.trim() : "";
  }

  /** The job's Mobilizations and Punches in date order, each with its dates, Crew size and the link
   *  to its event in Google Calendar. */
  function detailEvents(p) {
    var q = p && typeof p === "object" ? p : {};
    var out = [];
    [[q.mobilizations, false], [q.punches, true]].forEach(function (pair) {
      (Array.isArray(pair[0]) ? pair[0] : []).forEach(function (m) {
        if (!m || typeof m !== "object") return;
        out.push({
          id: m.id == null ? "" : String(m.id), start: String(m.start || ""),
          last: String(m.last_day || ""),
          kind: pair[1] ? "Punch" : (mobilizationLabel(m.mobilization) || "Mobilization"),
          dates: spanLabel(m) || "No readable date",
          crew: typeof m.crew_size === "number" && isFinite(m.crew_size)
            ? "Crew size " + m.crew_size : "Crew size missing",
          foreman: m.foreman ? String(m.foreman) : "",
          link: httpsLink(m.html_link),
        });
      });
    });
    out.sort(function (a, b) {
      return a.start < b.start ? -1 : a.start > b.start ? 1
        : a.last < b.last ? -1 : a.last > b.last ? 1 : a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
    });
    out.forEach(function (e) { delete e.start; delete e.last; });
    return out;
  }

  /** The job's flags, as the details panel words them (jobFlags). */
  function detailFlags(p) {
    return jobFlags(p);
  }

  /** The same event can arrive twice (a range fetch and the side list's own fetch). One row per id. */
  function uniqueById(events) {
    var seen = {}, out = [];
    (Array.isArray(events) ? events : []).forEach(function (ev) {
      if (!ev) return;
      var k = ev.id == null ? "" : String(ev.id);
      if (k && seen[k]) return;
      if (k) seen[k] = true;
      out.push(ev);
    });
    return out;
  }

  // ── labels ───────────────────────────────────────────────────────────
  var DOW_SHORT = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

  /** "Thu, Nov 12, 2026". */
  function dayLong(day) {
    if (!validDay(day)) return "";
    return DOW_SHORT[K.dow(day)] + ", " + K.dayLabel(day, true);
  }

  /** "Nov 12 – Nov 20", or a single day when start and last day are the same. */
  function spanLabel(ev) {
    var s = spanOf(ev);
    if (!s) return "";
    if (s.start === s.last) return dayLong(s.start);
    var withYear = s.start.slice(0, 4) !== s.last.slice(0, 4);
    return DOW_SHORT[K.dow(s.start)] + ", " + K.dayLabel(s.start, withYear) + " – "
      + DOW_SHORT[K.dow(s.last)] + ", " + K.dayLabel(s.last, true);
  }

  /** An ISO instant as Central wall-clock, e.g. "Nov 12, 3:04 PM". "" when unreadable. */
  function centralStamp(iso) {
    if (!iso) return "";
    var d = new Date(iso);
    if (isNaN(d.getTime())) return "";
    return d.toLocaleString("en-US", {
      timeZone: BIZ_TZ, month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
    });
  }

  // ── the Foremen tab (#952, spec #946) ─────────────────────────────────
  // The SERVER (backend/pva_foremen.py) sends `foremen`: every finished job of this Central year
  // whose Actual hours came in below its Budget, credited to one Foreman ("jobs"), and every job
  // left out with its Deadline and reason ("left_out"). The page only keeps the jobs whose Deadline
  // falls in the period picked, adds up each Foreman's jobs, works out % under and sorts. Picking a
  // period never asks the server again. The words are GLOSSARY.md's: Foreman, Deadline, Budget,
  // Actual hours, Hours under, % under.
  var FOREMEN_PERIODS = [
    { id: "month", label: "This month" },
    { id: "quarter", label: "This quarter" },
    { id: "year", label: "This year" },
  ];
  var FOREMEN_PERIOD = "year";               // the dropdown opens on This year
  // Why a job is left out: pva_foremen.py's REASONS, in its order, each on its own line.
  var FOREMEN_REASONS = [
    { id: "punch", label: "Has a Punch" },
    { id: "not_linked", label: "Not linked to Raken" },
    { id: "no_budget", label: "No found or confirmed Budget" },
    { id: "budget_being_read", label: "Budget still being read" },
    { id: "hours_not_read", label: "Actual hours not read yet" },
    { id: "no_foreman", label: "No Foreman named" },
  ];
  // The Foremen read's Raken state when it was read (raken_actuals.STATE_CONNECTED), and the
  // server's sentence when the figures could not be worked out at all (pva_foremen.ERR_BUILD).
  var FOREMEN_READ = "connected";
  var FOREMEN_NOT_BUILT = "The Foremen figures could not be worked out just now.";

  function foremenPeriodOf(id) {
    for (var i = 0; i < FOREMEN_PERIODS.length; i++) {
      if (FOREMEN_PERIODS[i].id === id) return FOREMEN_PERIODS[i];
    }
    return foremenPeriodOf(FOREMEN_PERIOD);
  }

  /** The first and last day of the period `id` holding `today` ("YYYY-MM-DD", Central): the
   *  calendar month, the calendar quarter (January to March, April to June, July to September,
   *  October to December) or the year. An unknown period is the year. */
  function foremenSpan(id, today) {
    var y = Number(today.slice(0, 4));
    var m = Number(today.slice(5, 7));
    var p = foremenPeriodOf(id).id;
    var first = p === "month" ? m : p === "quarter" ? m - ((m - 1) % 3) : 1;
    var last = p === "month" ? m : p === "quarter" ? first + 2 : 12;
    var pad = function (n) { return (n < 10 ? "0" : "") + n; };
    var end = new Date(Date.UTC(y, last, 0)).getUTCDate();
    return { from: y + "-" + pad(first) + "-01", to: y + "-" + pad(last) + "-" + pad(end) };
  }

  /** The server's Central today (`today` in the response), else Central today from the clock. */
  function foremenToday(data) {
    return data && validDay(data.today) ? data.today : centralToday();
  }

  function foremenBlock(data) {
    var f = data && data.foremen;
    return f && typeof f === "object" ? f : null;
  }

  function hoursOf(n) {
    return typeof n === "number" && isFinite(n) ? n : 0;
  }

  /** What the Foremen tab shows for the period `id`:
   *    foremen         each Foreman with a job in the period, sorted by % under, then Hours under,
   *                    then name: {name, jobs ("2 jobs"), budget, actual, under, percent, rows},
   *                    each figure worded with its unit; % under is the Foreman's total Hours
   *                    under over their total Budget, never an average of their jobs' percents;
   *                    rows are their jobs by % under: {key, number, name, deadline, budget,
   *                    actual, under, percent}. The Foreman and each row also carry the bar's
   *                    numbers: budget_h, actual_h, under_h (hours) and fill (Actual hours over
   *                    Budget as a percent, one decimal, 0 to 100; 0 with no Budget);
   *    left_out        the jobs left out in the period, one line per reason that has any, in the
   *                    server's order: {reason, label, count ("1 job")};
   *    empty           the plain line for a period with no job under budget ("" when it has one);
   *    left_out_empty  the same for no job left out. */
  function foremenView(data, id) {
    var per = foremenPeriodOf(id);
    var words = per.label.toLowerCase();
    var span = foremenSpan(per.id, foremenToday(data));
    var f = foremenBlock(data) || {};
    var inSpan = function (x) {
      return !!x && typeof x === "object" && validDay(x.deadline)
        && x.deadline >= span.from && x.deadline <= span.to;
    };
    var pct = function (under, budget) { return budget > 0 ? under * 100 / budget : 0; };
    var byKey = {};
    var order = [];
    (Array.isArray(f.jobs) ? f.jobs : []).filter(inSpan).forEach(function (j) {
      var name = String(j.foreman || "").replace(/\s+/g, " ").trim();
      var k = name.toLowerCase();
      if (!byKey[k]) { byKey[k] = { name: name, budget: 0, actual: 0, under: 0, jobs: [] }; order.push(k); }
      var g = byKey[k];
      g.budget += hoursOf(j.budget_hours);
      g.actual += hoursOf(j.actual_hours);
      g.under += hoursOf(j.hours_under);
      g.jobs.push(j);
    });
    var near = function (a, b) { return Math.abs(a - b) < 1e-9; };
    var groups = order.map(function (k) {
      var g = byKey[k];
      g.pct = pct(g.under, g.budget);
      return g;
    });
    groups.sort(function (a, b) {
      if (!near(a.pct, b.pct)) return b.pct - a.pct;
      if (!near(a.under, b.under)) return b.under - a.under;
      var an = a.name.toLowerCase(), bn = b.name.toLowerCase();
      return an < bn ? -1 : an > bn ? 1 : 0;
    });
    // The bar (option A, Hanz 2026-12-16): the whole bar is the Budget, the fill the Actual
    // hours, the rest the Hours under. Its fill as a percent of the bar, one decimal, never below
    // none or past the whole bar; no Budget, no fill.
    var fill = function (actual, budget) {
      if (!(budget > 0) || !(actual > 0)) return 0;
      return Math.min(100, Math.round(actual / budget * 1000) / 10);
    };
    var foremen = groups.map(function (g) {
      var rows = g.jobs.map(function (j) {
        return { j: j, pct: pct(hoursOf(j.hours_under), hoursOf(j.budget_hours)) };
      });
      rows.sort(function (a, b) {
        if (!near(a.pct, b.pct)) return b.pct - a.pct;
        if (!near(hoursOf(a.j.hours_under), hoursOf(b.j.hours_under))) {
          return hoursOf(b.j.hours_under) - hoursOf(a.j.hours_under);
        }
        return String(a.j.deadline) < String(b.j.deadline) ? -1
          : String(a.j.deadline) > String(b.j.deadline) ? 1 : 0;
      });
      return {
        name: g.name, jobs: jobsText(g.jobs.length), budget: wholeHours(g.budget),
        actual: wholeHours(g.actual), under: wholeHours(g.under), percent: pctText(g.pct),
        budget_h: g.budget, actual_h: g.actual, under_h: g.under, fill: fill(g.actual, g.budget),
        rows: rows.map(function (r) {
          var j = r.j;
          var b = hoursOf(j.budget_hours), a = hoursOf(j.actual_hours), u = hoursOf(j.hours_under);
          return { key: String(j.key || ""), number: j.job_number ? String(j.job_number) : "",
            name: String(j.name || ""), deadline: dayLong(j.deadline),
            budget: wholeHours(b), actual: wholeHours(a), under: wholeHours(u),
            percent: pctText(r.pct), budget_h: b, actual_h: a, under_h: u, fill: fill(a, b) };
        }),
      };
    });
    var counts = {};
    (Array.isArray(f.left_out) ? f.left_out : []).filter(inSpan).forEach(function (x) {
      counts[x.reason] = (counts[x.reason] || 0) + 1;
    });
    var left = FOREMEN_REASONS.filter(function (r) { return counts[r.id]; }).map(function (r) {
      return { reason: r.id, label: r.label, count: jobsText(counts[r.id]) };
    });
    return {
      period: per.id, foremen: foremen, left_out: left,
      empty: foremen.length ? "" : "No finished job came in under budget " + words + ".",
      left_out_empty: left.length ? "" : "No job was left out " + words + ".",
    };
  }

  /** The jobs behind the "No found or confirmed Budget" count for the period `id` (#953), in the
   *  server's order (Deadline first): {key, number, name, deadline, why, work_type, box}. `why` is
   *  the few words Plan vs Actual writes under a Budget (budgetNote: "Estimate to confirm", "No
   *  estimate found", "Estimate has no man-hours"); `box` is the job detail's Estimate box
   *  (estimateBox) for the same budget, so an admin (`admin`) gets the same Yes / Pick another /
   *  Pick one, under the key Plan vs Actual's confirm takes, and everyone else the line alone. */
  function foremenNoBudget(data, id, admin) {
    var span = foremenSpan(foremenPeriodOf(id).id, foremenToday(data));
    var f = foremenBlock(data) || {};
    return (Array.isArray(f.left_out) ? f.left_out : []).filter(function (x) {
      return !!x && typeof x === "object" && x.reason === "no_budget" && validDay(x.deadline)
        && x.deadline >= span.from && x.deadline <= span.to;
    }).map(function (x) {
      var p = { key: x.key, name: x.name, budget: x.budget };
      return { key: String(x.key || ""), number: x.job_number ? String(x.job_number) : "",
        name: String(x.name || ""), deadline: dayLong(x.deadline), why: budgetNote(p),
        work_type: String(x.work_type || ""), box: estimateBox(p, !!admin) };
    });
  }

  /** The calendar's own words over the Foremen figures, as Plan vs Actual words them: the last
   *  copy of the calendar when the read was a saved copy, then the calendar's error and notice. */
  function foremenCalendarNotice(data) {
    var out = [];
    if (data && data.stale) {
      var at = centralStamp(data.fetched_at);
      out.push(at ? "Showing the last copy from " + at + " (Central)."
        : "Showing the last copy of the calendar.");
    }
    if (data && typeof data.error === "string" && data.error) out.push(data.error);
    if (data && typeof data.notice === "string" && data.notice) out.push(data.notice);
    return out;
  }

  /** Whether the Foremen figures can show, else the plain message in their place:
   *  {show, title, text, notice}. They show once Raken has been read; `notice` carries the
   *  calendar's words (foremenCalendarNotice) and the server's Raken sentence when a later read
   *  failed and the last good one is shown. A calendar that could not be read, leaving no job and
   *  no job left out, says so: an empty tab must never read as "nobody came in under budget". */
  function foremenState(data) {
    var f = foremenBlock(data);
    var none = !f || ((!Array.isArray(f.jobs) || !f.jobs.length)
      && (!Array.isArray(f.left_out) || !f.left_out.length));
    if (none && data && typeof data.error === "string" && data.error) {
      return { show: false, title: "Couldn't read the Treadwell Projects calendar",
        text: data.error, notice: "" };
    }
    if (!f) {
      return { show: false, title: "The Foremen figures are not available",
        text: "They show here once the server sends them.", notice: "" };
    }
    var r = f.raken && typeof f.raken === "object" ? f.raken : {};
    var message = typeof r.message === "string" ? r.message : "";
    if (message === FOREMEN_NOT_BUILT) {
      return { show: false, title: "Couldn't work out the Foremen figures",
        text: "It will try again in a few minutes.", notice: "" };
    }
    if (r.state === FOREMEN_READ) {
      var notice = foremenCalendarNotice(data);
      if (message) notice.push(message);
      return { show: true, title: "", text: "", notice: notice.join(" ") };
    }
    if (r.state === RAKEN.not_refreshed) {
      return { show: false, title: "Raken has not been read yet",
        text: "The Foremen figures show once Raken is read: each morning at 7:30 AM Central, or"
          + " when someone presses Refresh now on Plan vs Actual.", notice: "" };
    }
    if (r.state === RAKEN.not_connected) {
      return { show: false, title: "Raken is not connected yet", text: message, notice: "" };
    }
    return { show: false, title: "Raken can't be read just now", text: message, notice: "" };
  }

  /** The Foremen figures' "Raken as of" line, worded as Plan vs Actual's (asOfText), from the
   *  time of the oldest Raken read they use. Before Raken's first read it is blank: the tab has no
   *  Refresh now, and its state box already says where to press it. */
  function foremenAsOf(data) {
    var f = foremenBlock(data);
    var r = f && f.raken && typeof f.raken === "object" ? f.raken : {};
    var refreshing = rakenRefreshing(data);
    if (r.state === RAKEN.not_refreshed && !centralStamp(r.as_of) && !refreshing) return "";
    return asOfText({ raken: Object.assign({}, r, { refreshing: refreshing }) });
  }

  return {
    BIZ_TZ: BIZ_TZ, MODES: MODES, GOOGLE_COLORS: GOOGLE_COLORS,
    WORK_TYPE_UNKNOWN_LABEL: WORK_TYPE_UNKNOWN_LABEL,
    centralToday: centralToday, validDay: validDay, spanOf: spanOf,
    isWorkday: isWorkday, workdaysBetween: workdaysBetween, workdaysOf: workdaysOf,
    workdaysLeft: workdaysLeft, deadlineStatus: deadlineStatus, daysUntil: daysUntil,
    colorOf: colorOf, workTypeOf: workTypeOf, textOn: textOn,
    barParts: barParts, flagsOf: flagsOf, ordinal: ordinal,
    matches: matches, filterEvents: filterEvents, byStartThenTitle: byStartThenTitle,
    layout: layout, focusDay: focusDay, uniqueById: uniqueById,
    dayLong: dayLong, spanLabel: spanLabel, centralStamp: centralStamp,
    TABS: TABS, tabFromHash: tabFromHash, filterProjects: filterProjects, leftLabel: leftLabel,
    SEARCH_MAX: SEARCH_MAX,
    filterByStatus: filterByStatus, visibleProjects: visibleProjects,
    SUMMARY_COUNTS: SUMMARY_COUNTS, LAST_WEEK: LAST_WEEK, countTiles: countTiles,
    toggleStatus: toggleStatus, statusFilter: statusFilter, countsNote: countsNote,
    lastWeekTile: lastWeekTile, budgetTile: budgetTile, listCountText: listCountText,
    noMatchText: noMatchText, downloadHref: downloadHref, downloadName: downloadName,
    FOREMAN_NONE: FOREMAN_NONE, filterByFields: filterByFields, workTypeOptions: workTypeOptions,
    foremanOptions: foremanOptions, workTypeFilter: workTypeFilter, foremanFilter: foremanFilter,
    PAGE_SIZES: PAGE_SIZES, PAGE_SIZE: PAGE_SIZE, pageModel: pageModel, pageSlice: pageSlice,
    readView: readView, viewQuery: viewQuery, addressSearch: addressSearch, nextView: nextView,
    clearedView: clearedView,
    filtersActive: filtersActive, settleView: settleView, viewFilters: viewFilters,
    filterOptions: filterOptions,
    numLabel: numLabel, rakenLabel: rakenLabel, TIMING: TIMING,
    RAKEN_NOT_CONNECTED: RAKEN_NOT_CONNECTED, pvaFootText: pvaFootText, pvaEmptyText: pvaEmptyText,
    RAKEN: RAKEN, STATUS: STATUS, REASON: REASON, rakenRefreshing: rakenRefreshing,
    decLabel: decLabel, rakenCells: rakenCells, BUDGET: BUDGET, overUnderLabel: overUnderLabel,
    pairBar: pairBar, hoursBar: hoursBar, budgetCells: budgetCells, budgetBar: budgetBar,
    additionalCell: additionalCell,
    budgetSource: budgetSource, budgetReadingText: budgetReadingText,
    budgetsReading: budgetsReading, readingKeys: readingKeys,
    EST: EST, EST_HOW: EST_HOW, EST_REASON: EST_REASON, budgetNote: budgetNote,
    estimateBox: estimateBox, estimateLine: estimateLine, manHoursLabel: manHoursLabel,
    dropboxFileLabel: dropboxFileLabel, jobNote: jobNote,
    statusChips: statusChips, notLinkedNote: notLinkedNote, asOfText: asOfText,
    howFarOff: howFarOff, workingLines: workingLines,
    rakenMessage: rakenMessage, rakenOnlyName: rakenOnlyName,
    detailPairs: detailPairs, HEADING_HELP: HEADING_HELP, headingHelp: headingHelp,
    dayChart: dayChart, rowForEvent: rowForEvent, pvaLookup: pvaLookup,
    notInPvaLine: notInPvaLine, detailBack: detailBack, projectHref: projectHref,
    projectFoot: projectFoot,
    httpsLink: httpsLink, detailEvents: detailEvents, detailFlags: detailFlags,
    FOREMEN_PERIODS: FOREMEN_PERIODS, FOREMEN_PERIOD: FOREMEN_PERIOD,
    FOREMEN_REASONS: FOREMEN_REASONS, FOREMEN_READ: FOREMEN_READ,
    FOREMEN_NOT_BUILT: FOREMEN_NOT_BUILT, foremenSpan: foremenSpan, foremenView: foremenView,
    foremenState: foremenState, foremenAsOf: foremenAsOf, foremenNoBudget: foremenNoBudget,
  };
});
