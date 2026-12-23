/* Treadwell BD CRM - the rules, as pure functions.
 *
 * PURE: no DOM, no network, no clock. Every function that needs "today" is handed it as an ISO
 * date ("2026-11-04", Central). The only thing this file writes is window.BDCore.
 *
 * WHY ONE FILE. The weekly 10, the pace bar, the cadence chip and the fallback next step are the
 * product's rules. The pages run them, and the backend (backend/bd/priority.py, backend/bd/pace.py
 * and the Friday batch) must give the same answers; the table tests in
 * backend/tests/test_bd_core_js.py are the shared spec.
 *
 * SHAPE. Every function is a declaration at exactly two spaces of indent inside the IIFE, so
 * backend/tests/js/bd/_lib.js can lift each one by name. Constants are `var` at the same indent
 * (lifted with grabConst). No nested declaration reuses a top-level name.
 *
 * The rules (BD's build plan, docs/bd/api-contract.md):
 *   touch      only a live call (answered / meeting_set), a meeting, or a hosted event
 *   pace       companies marked Done (#1013): the owner's done rows with a done date from the person's
 *              start (the stored date in today's year, else January 1, #941) to today, one per company
 *              per week; touches never count. Plus the person's "Done before the CRM" number (#1014)
 *              while their stored start is a real date in today's year (paceBeforeCrm), else nothing.
 *              goal = floor(520 x days(start..Dec 31) / days_in_year);
 *              required = 520 x days(start..today) / days_in_year (tenths); state ahead / close / behind
 *   frequency  frequency_per_year, or 4 (bd) / 3 (maintenance) when it is missing, 0 or bad.
 *              A BD contact's frequency is DERIVED, never typed: its active cadence override (until
 *              date on or after today) else the global bd_cadence setting, as weekly 52 / monthly 12 /
 *              quarterly 4 (CADENCE_FREQ). A maintenance contact's stays its stored number.
 *   follow-up  last_followup_at = the latest call, voicemail, meeting, hosted event, email or text
 *              (any outcome, never a note) dated on or before today. It still says whether someone was
 *              ever followed up ("No follow-up logged yet", the never-followed-up-first order).
 *   clock      a maintenance contact's 120 days run from maintenance_clock_at (#994): the latest of their
 *              last Real conversation (a live talk, or an email or text they sent us), the last round's
 *              email To them (a saved No-answer email or header Draft email, or our own "I sent it" email
 *              that reached the count) and, dated before release day only, their last follow-up of any
 *              kind (the old rule; with no release day every follow-up counts). They are due once that
 *              + 120 days has come, or when they have no clock; never before their account's Start week
 *              (start_week, #866), from which week the same rule holds; and for a restored account
 *              (cadence_from, #1018) never before the restore day + 120 days. At a Maintenance account
 *              a try counts toward the No-answer email only on or after that due date
 *              (maintenanceTryCounts).
 *   cadence    never -> complete (touches this year >= frequency; maintenance: >= 3) -> behind
 *              (due before today) -> on_track; due = cadenceStart + 365/frequency days
 *              (maintenance: + 120 days). cadenceStart is the last live talk's day, or the account's
 *              restore day (cadence_from, #1018) when that is later; tries count only from it on.
 *   score      the priority table; attempted in the last 3 days or already in a batch = skipped.
 *              A promised or next-step date on or before the last live talk is already met.
 *   hold-off   after a BD account's round's email (#995), its people are left out of new picks (the
 *              Friday batch and Give me another) while today is before `held_off_until`: the email's
 *              Central day plus the emailed person's own cadence (override now, if it ran that day), else the BD
 *              follow-up cadence (holdOffUntil). A Real conversation after the email ends it. A carried
 *              row is not a pick, so it still comes back.
 *   weekly     at most 10 rows (#859): up to MAX_MAINTENANCE (3) due maintenance contacts first,
 *              then BD for the room left, split
 *              between new (never had a live talk) and follow-ups as the settings' 5 : 5 says (bdSplit:
 *              new takes the odd slot), short side filled from the other. An unconfirmed contact
 *              keeps its kind; it only gets +8 and a "Not confirmed" chip. Rows carried over from last
 *              week (#1012) come first and take their places: pickWeekly's `carried` and
 *              `carriedMaintenance` leave max(0, 10 - carried) to pick, carried maintenance first.
 *   ties       equal scores go in a random order that is the same all week (Hanz, 2026-12-02):
 *              tieKey(week_start, owner, contact), keyed on "co:<company id>", else
 *              "p:<contact id>", then the contact id. A new week reshuffles; a higher score always
 *              comes first.
 *   lead       a company's row leads with its best-scoring Primary contact (#1015, leadFirst): its
 *              people go primaries by score, then the rest by score (on a Due now row, the people it is
 *              for before the owner's other maintenance people there), anyone marked not the right
 *              person on the row last. It moves a person, never a company: the build picks and places the
 *              company by its best person as before.
 *   maintenance  a maintenance contact is on the list ONLY when due, and then it is pinned at the top
 *              as a "maintenance" task (most overdue first, never followed up first), inside the 10:
 *              at most 3 a week, the rest wait for a later week in the same order. Give me another
 *              never adds one. A not-due one is excluded.
 */
(function () {
  "use strict";

  var MS_DAY = 86400000;
  var MAINTENANCE_TOUCH_DAYS = 120;
  var MAINTENANCE_TOUCHES = 3;
  var GOAL_PER_YEAR = 520;             // the pace's goal: ten companies a week (#1013, P8); pace.GOAL_PER_YEAR
  var MAX_MAINTENANCE = 3;           // due maintenance rows a week holds at most (#859); weekly.MAX_MAINTENANCE
  // Two of scoreContact's exclusion reasons (the 3-day rest and the due clock);
  // priority.TRIED_RECENTLY / NOT_DUE_YET.
  var TRIED_RECENTLY = "tried in the last 3 days";
  var NOT_DUE_YET = "maintenance, not due yet";
  var HELD_OFF = "held off after its round's email";    // priority.HELD_OFF (#995)
  var DEFAULT_FREQUENCY_BD = 4;
  var DEFAULT_BD_CADENCE = "quarterly";
  var CADENCE_FREQ = { weekly: 52, monthly: 12, quarterly: 4 };
  var FOLLOWUP_KINDS = ["call", "voicemail", "meeting", "hosted", "email", "sms"];
  var ATTEMPT_COOLDOWN_DAYS = 3;
  var LIVE_FOLLOWUP_DAYS = 105;
  var RETRY_DAYS = 7;
  var MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december"];
  var MONTHS_SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  var WEEKDAYS_SHORT = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  var WEEKDAYS_LONG = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
  var NUMBER_WORDS = { a: 1, an: 1, one: 1, two: 2, three: 3, four: 4, five: 5, six: 6, seven: 7,
    eight: 8, nine: 9, ten: 10, eleven: 11, twelve: 12, couple: 2 };

  // ── dates (ISO strings in, ISO strings out; day maths in UTC, which has no DST) ──────────────

  /** "YYYY-MM-DD" -> days since 1970-01-01. */
  function dayNum(iso) {
    var s = String(iso).slice(0, 10);
    return Math.round(Date.UTC(+s.slice(0, 4), +s.slice(5, 7) - 1, +s.slice(8, 10)) / MS_DAY);
  }

  /** days since 1970-01-01 -> "YYYY-MM-DD". */
  function isoOfDay(n) {
    return new Date(n * MS_DAY).toISOString().slice(0, 10);
  }

  function addDays(iso, n) {
    return isoOfDay(dayNum(iso) + n);
  }

  /** Whole days from a to b (b - a). Both are dates or Central-offset timestamps. */
  function daysBetween(a, b) {
    return dayNum(bizDateOf(b)) - dayNum(bizDateOf(a));
  }

  /** The Central calendar date of a date or timestamp, as "YYYY-MM-DD"; "" for nothing.
   *  A bare date is returned as is. A timestamp that carries a Central offset (-05:00 / -06:00,
   *  which is how the API sends them) is read off the string. Anything else (UTC "Z", another
   *  offset) goes through Intl in America/Chicago. */
  function bizDateOf(v) {
    if (!v) return "";
    var s = String(v);
    if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return s;
    if (/^\d{4}-\d{2}-\d{2}T[\d:.]+-0[56]:00$/.test(s)) return s.slice(0, 10);
    var d = new Date(s);
    if (isNaN(d.getTime())) return "";
    return new Intl.DateTimeFormat("en-CA", { timeZone: "America/Chicago", year: "numeric",
      month: "2-digit", day: "2-digit" }).format(d);
  }

  function isLeap(y) {
    return (y % 4 === 0 && y % 100 !== 0) || y % 400 === 0;
  }

  function daysInYear(y) {
    return isLeap(y) ? 366 : 365;
  }

  /** 1 for Jan 1. */
  function dayOfYear(iso) {
    return dayNum(iso) - dayNum(String(iso).slice(0, 4) + "-01-01") + 1;
  }

  /** "2026-11-06" -> "Fri, Nov 6". */
  function shortDate(iso) {
    var n = dayNum(iso);
    var wd = WEEKDAYS_SHORT[((n % 7) + 11) % 7];   // 1970-01-01 was a Thursday
    var s = isoOfDay(n);
    return wd + ", " + MONTHS_SHORT[+s.slice(5, 7) - 1] + " " + (+s.slice(8, 10));
  }

  /** The same day next month, clamped to the month's last day (Jan 31 -> Feb 28). */
  function addMonths(iso, k) {
    var y = +iso.slice(0, 4), m = +iso.slice(5, 7) - 1 + k, d = +iso.slice(8, 10);
    y += Math.floor(m / 12); m = ((m % 12) + 12) % 12;
    var last = new Date(Date.UTC(y, m + 1, 0)).getUTCDate();
    return isoOfDay(Math.round(Date.UTC(y, m, Math.min(d, last)) / MS_DAY));
  }

  function plural(n, one, many) {
    return n + " " + (n === 1 ? one : (many || one + "s"));
  }

  // ── the counting rule ───────────────────────────────────────────────────────────────────────

  /** A meaningful touch: a live call, a meeting, or a hosted event. Emails, texts, notes,
   *  voicemails and unanswered calls never count, whatever a `counts_as_touch` flag says. */
  function isTouch(i) {
    if (!i) return false;
    if (i.kind === "meeting" || i.kind === "hosted") return true;
    return i.kind === "call" && (i.outcome === "answered" || i.outcome === "meeting_set");
  }

  /** A phone attempt, any outcome. */
  function isAttempt(i) {
    return !!i && (i.kind === "call" || i.kind === "voicemail");
  }

  // ── frequency ───────────────────────────────────────────────────────────────────────────

  /** Live talks a year this contact needs. A missing, 0, negative or non-number frequency (a bad
   *  import row) falls back to the category default, so cadence and score agree. */
  function freqOf(c) {
    var f = Number(c && c.frequency_per_year);
    if (f > 0) return f;
    return c && c.category === "maintenance" ? MAINTENANCE_TOUCHES : DEFAULT_FREQUENCY_BD;
  }

  /** Touches this year that make the cadence "complete": 3 for maintenance (the workbook's rule,
   *  whatever its frequency says), the frequency for bd. */
  function touchesNeeded(c) {
    return c && c.category === "maintenance" ? MAINTENANCE_TOUCHES : freqOf(c);
  }

  /** weekly, monthly or quarterly (and not an inherited key such as "toString"). */
  function isCadenceWord(w) {
    return typeof w === "string" && Object.prototype.hasOwnProperty.call(CADENCE_FREQ, w);
  }

  /** True while the contact's cadence override applies: both fields set, a known cadence word, and
   *  the last day (cadence_override_until) is today or later, so the last day itself is still
   *  inside it. */
  function overrideActive(c, todayISO) {
    var until = c && c.cadence_override_until ? String(c.cadence_override_until).slice(0, 10) : "";
    return !!(c && isCadenceWord(c.cadence_override) && until && until >= todayISO);
  }

  /** The cadence a contact follows: { cadence, source }. BD: the active override ("override")
   *  else the global cadence ("global"; an unknown word is the default, quarterly).
   *  Maintenance has none: both are null. */
  function cadenceOf(c, bdCadence, todayISO) {
    if (c && c.category === "maintenance") return { cadence: null, source: null };
    if (overrideActive(c, todayISO)) return { cadence: c.cadence_override, source: "override" };
    return { cadence: isCadenceWord(bdCadence) ? bdCadence : DEFAULT_BD_CADENCE, source: "global" };
  }

  /** The follow-ups a year a contact is held to. BD: from its cadence (weekly 52, monthly 12,
   *  quarterly 4), whatever is stored. Maintenance: the stored number when it is 1 or more, else 3. */
  function effectiveFrequency(c, bdCadence, todayISO) {
    if (c && c.category === "maintenance") {
      var f = Number(c.frequency_per_year);
      return f >= 1 ? f : MAINTENANCE_TOUCHES;
    }
    return CADENCE_FREQ[cadenceOf(c, bdCadence, todayISO).cadence];
  }

  // ── follow-ups, the maintenance clock and the maintenance due date ────────────────────────────

  /** The timestamp of the latest follow-up action (call, voicemail, meeting, hosted event, email
   *  or text, any outcome; never a note) dated on or before today, or null. `interactions` are
   *  this contact's; a later one is picked by the instant, whatever offset it is written in. */
  function lastFollowupAt(interactions, todayISO) {
    var best = null, bestMs = -Infinity;
    (interactions || []).forEach(function (i) {
      if (!i || FOLLOWUP_KINDS.indexOf(i.kind) === -1 || bizDateOf(i.occurred_at) > todayISO) return;
      var t = new Date(i.occurred_at).getTime();
      if (t > bestMs) { bestMs = t; best = i.occurred_at; }
    });
    return best;
  }

  /** A Real conversation (spec #988): a live talk, or an email or text they sent us. What moves the Last
   *  connection; it restarts a maintenance person's 120 days. */
  function isRealConversation(i) {
    return isTouch(i) || (!!i && (i.kind === "email" || i.kind === "sms") && i.direction === "in");
  }

  /** A maintenance contact's clock (#994): the latest of their last Real conversation, the round's emails
   *  To them (`roundEmails`, timestamps: the saved No-answer emails and header Draft emails To them, and our
   *  own "I sent it" emails that reached the count) and, dated before release day (`releaseISO`, the
   *  settings' no_answer_tries_from) only, their last follow-up of any kind but a note. With no release day
   *  every follow-up counts, as before. Everything dated after today is left out. `interactions` are this
   *  contact's. Null when there is none. The server's copy is contacts_summary.maintenance_clock_at
   *  (migration 036). */
  function maintenanceClockAt(interactions, roundEmails, releaseISO, todayISO) {
    var best = null, bestMs = -Infinity;
    var take = function (at) {
      var t = new Date(at).getTime();
      if (t > bestMs) { bestMs = t; best = at; }
    };
    (interactions || []).forEach(function (i) {
      if (!i || bizDateOf(i.occurred_at) > todayISO) return;
      var old = FOLLOWUP_KINDS.indexOf(i.kind) !== -1 && (!releaseISO || bizDateOf(i.occurred_at) < releaseISO);
      if (old || isRealConversation(i)) take(i.occurred_at);
    });
    (roundEmails || []).forEach(function (at) { if (at) take(at); });
    return best;
  }

  /** Whether a try made at `tryAt` counts toward a maintenance person's No-answer email (#994): only tries
   *  made while they are due, on or after their follow-up date `dueISO` (maintenanceDueDate). No date
   *  (never followed up, or a BD person) counts. bd_no_answer_walk is the server's copy. */
  function maintenanceTryCounts(dueISO, tryAt) {
    return !dueISO || bizDateOf(tryAt) >= dueISO;
  }

  /** A maintenance contact's follow-up date, the day it is (or was) due: the latest of its account's
   *  Start week (c.start_week, a Monday, #866), the day of its clock (maintenanceClockAt; before #994
   *  the last follow-up) + 120 days and its account's restore day (c.cadence_from, #1018) + 120 days.
   *  Null for BD, and for a maintenance contact with no clock whose account has no start week and was
   *  never restored. The server's copy is contacts_summary.maintenance_due_date (migrations 011, 029,
   *  036). */
  function maintenanceDueDate(c, clock) {
    if (!c || c.category !== "maintenance") return null;
    var start = c.start_week ? bizDateOf(c.start_week) : null;
    var after = clock ? addDays(bizDateOf(clock), MAINTENANCE_TOUCH_DAYS) : null;
    var fresh = c.cadence_from ? addDays(bizDateOf(c.cadence_from), MAINTENANCE_TOUCH_DAYS) : null;
    return [start, after, fresh].reduce(function (best, d) { return d && (!best || d > best) ? d : best; }, null);
  }

  /** Maintenance, its account's start week has come, and no clock or the clock (maintenanceClockAt)
   *  + 120 days has come (today counts). Before its start week a contact is never due, whatever its
   *  history. "Come" is for the week whose list is looked at or built: `listWeek` (a Monday; default
   *  todayISO's), so the Friday build of next week's list takes an account starting that week, as
   *  the server's bd_list_week() does (migration 011). */
  function isMaintenanceDue(c, clock, todayISO, listWeek) {
    if (!c || c.category !== "maintenance") return false;
    var start = c.start_week ? bizDateOf(c.start_week) : null;
    if (start && start > (listWeek || mondayOf(todayISO))) return false;
    // A restored account (#1018) is due 120 days after the restore day at the earliest.
    if (c.cadence_from && addDays(bizDateOf(c.cadence_from), MAINTENANCE_TOUCH_DAYS) > todayISO) return false;
    return !clock || addDays(bizDateOf(clock), MAINTENANCE_TOUCH_DAYS) <= todayISO;
  }

  // ── pace and weekly progress ────────────────────────────────────────────────────────────────

  /** The day a person's pace counts from (#941): their stored "pace counts from" date ("YYYY-MM-DD")
   *  when it is a real date in today's year, else January 1 of today's year. A date later than today
   *  is kept (nothing is due until it); an earlier or a later year's date, a date that does not exist
   *  and anything that is not a bare date are January 1. backend/bd/pace.py effective_start agrees. */
  function paceStart(stored, todayISO) {
    var year = +String(todayISO).slice(0, 4);
    var s = stored == null ? "" : String(stored);
    if (/^\d{4}-\d{2}-\d{2}$/.test(s) && +s.slice(0, 4) === year && isoOfDay(dayNum(s)) === s) return s;
    return year + "-01-01";
  }

  /** How many of a person's "Done before the CRM" (`n`, #1014, spec #1009 P7) the pace adds as of
   *  `todayISO`: all of them while their stored "pace counts from" date is a real date in today's year,
   *  else 0 (no date, or one from another year: RJ's 20 count for 2026 and stop on Jan 1, 2027). A value
   *  that is not a whole number of 0 or more adds 0. backend/bd/pace.py done_before_crm agrees. */
  function paceBeforeCrm(stored, todayISO, n) {
    var year = +String(todayISO).slice(0, 4);
    var s = stored == null ? "" : String(stored);
    if (!(/^\d{4}-\d{2}-\d{2}$/.test(s) && +s.slice(0, 4) === year && isoOfDay(dayNum(s)) === s)) return 0;
    return typeof n === "number" && isFinite(n) && Math.floor(n) === n && n >= 0 ? n : 0;
  }

  /** The goal from `begin` (an effective start, "YYYY-MM-DD") to Dec 31 of its year: ten companies a
   *  week, 520 x days(start..Dec 31) / days_in_year, rounded DOWN (P8: 55 from Nov 23, 2026, which is
   *  55.6; 520 from January 1). backend/bd/pace.py pace_goal agrees. */
  function paceGoal(begin) {
    var year = +String(begin).slice(0, 4);
    var daysLeft = dayNum(year + "-12-31") - dayNum(begin) + 1;
    return Math.floor(GOAL_PER_YEAR * daysLeft / daysInYear(year));
  }

  /** "ahead" at or above Today's pace, "close" when less than 10% under it, else "behind" (P3).
   *  Today's pace comes in whole tenths (128 for 12.8), so the comparison is exact integers. */
  function paceState(completed, requiredTenths) {
    if (10 * completed >= requiredTenths) return "ahead";
    if (100 * completed > 9 * requiredTenths) return "close";
    return "behind";
  }

  /** The status of a row of tasks (backend/bd/company_facts.py row_status): a BD row is done once any
   *  task is done, else open while any is open, else carried, else snoozed; a "Due now" row (`due`) is
   *  open while any is open, else done, else carried, else snoozed. */
  function rowStatus(statuses, due) {
    var found = {};
    (statuses || []).forEach(function (s) { found[s] = true; });
    var order = due ? ["open", "done", "carried"] : ["done", "open", "carried"];
    for (var k = 0; k < order.length; k++) if (found[order[k]]) return order[k];
    return "snoozed";
  }

  /** The pace (#1013) over `tasks`: the tasks on the owner's lists, each {kind, batch_id, status,
   *  done_at, week_start, company_id}, with the person's start date (`startISO`, see paceStart; none is
   *  January 1). It counts the ROWS marked Done with a done date from the start to today, one per
   *  company per week. A task's row is its company on its batch; a maintenance task's is its company in
   *  its week, on any batch. A row is done by rowStatus, and its done date is the latest Central done_at
   *  of its done tasks. Touches never count. The goal is paceGoal; required_to_date ("Today's pace") is
   *  520 x days(start..today) / days_in_year in tenths, 0 before the start and never above the goal.
   *  `beforeCrm` is the person's "Done before the CRM" number, added as paceBeforeCrm says (#1014). */
  function pace(tasks, todayISO, startISO, beforeCrm) {
    var year = +String(todayISO).slice(0, 4);
    var begin = paceStart(startISO, todayISO);
    var extra = paceBeforeCrm(startISO, todayISO, beforeCrm);
    var rows = {};
    var order = [];
    (tasks || []).forEach(function (t) {
      var week = String(t.week_start || "").slice(0, 10);
      var key = t.kind === "maintenance" ? "due|" + week + "|" + t.company_id : "batch|" + t.batch_id + "|" + t.company_id;
      if (!rows[key]) { rows[key] = []; order.push(key); }
      rows[key].push(t);
    });
    var counted = {};
    var completed = 0;
    order.forEach(function (key) {
      var row = rows[key];
      var status = rowStatus(row.map(function (t) { return t.status; }), key.indexOf("due|") === 0);
      if (status !== "done") return;
      var last = "";
      row.forEach(function (t) {
        var d = t.status === "done" ? bizDateOf(t.done_at) : "";
        if (d && d > last) last = d;
      });
      if (!last || last < begin || last > todayISO) return;
      var one = String(row[0].week_start || "").slice(0, 10) + "|" + row[0].company_id;
      if (!counted[one]) { counted[one] = true; completed += 1; }
    });
    completed += extra;
    var goal = paceGoal(begin);
    var daysSoFar = begin <= todayISO ? dayNum(todayISO) - dayNum(begin) + 1 : 0;     // start..today
    var tenths = Math.min(Math.round(10 * GOAL_PER_YEAR * daysSoFar / daysInYear(year)), 10 * goal);
    var required = tenths / 10;
    var pct = goal > 0 ? Math.round(100 * completed / goal) : 0;
    // Rounded DOWN, so it never contradicts the state: 4 done of 4.3 due is -1 ("1 behind"), not 0.
    var delta = Math.floor((10 * completed - tenths) / 10);
    if (delta === 0) delta = 0;                      // no "-0"
    return {
      year: year,
      as_of: todayISO,
      start: begin,
      annual_target: GOAL_PER_YEAR,
      required_to_date: required,
      completed: completed,
      done_before_crm: extra,
      target_total: goal,
      pct: pct,
      delta: delta,
      state: paceState(completed, tenths),
      label: paceLabel(year, pct, delta),
    };
  }

  function paceLabel(year, pct, delta) {
    var head = year + " BD Pace: " + pct + "% — ";
    if (delta === 0) return head + "right on pace";
    return head + plural(Math.abs(delta), "company", "companies") + (delta > 0 ? " ahead of pace" : " behind pace");
  }

  /** "Did I do my 10?" Snoozed tasks still count in the total: a slot is never refilled. */
  function weeklyProgress(tasks) {
    var list = tasks || [];
    var done = list.filter(function (t) { return t.status === "done"; }).length;
    return { done: done, total: list.length, label: done + " of " + list.length + " done" };
  }

  // ── cadence ─────────────────────────────────────────────────────────────────────────────────

  /** Days between live touches this contact needs. */
  function cadenceIntervalDays(contact) {
    if (contact.category === "maintenance") return MAINTENANCE_TOUCH_DAYS;
    return Math.floor(365 / freqOf(contact));
  }

  /** The Central day the cadence clock runs from (#1018): the day of the last live talk, or the
   *  account's restore day (cadence_from) when that is later; "" when never reached ("Never
   *  contacted" still applies). The server's copy is contacts_summary's clock_start (migration 029). */
  function cadenceStart(contact) {
    var live = bizDateOf(contact && contact.last_live_at);
    if (!live) return "";
    var fresh = bizDateOf(contact.cadence_from);
    return fresh && fresh > live ? fresh : live;
  }

  /** cadenceStart + the interval, or null when never reached. */
  function nextDueDate(contact) {
    var start = cadenceStart(contact);
    return start ? addDays(start, cadenceIntervalDays(contact)) : null;
  }

  /** The Central day a BD account's hold-off after its round's email ends (#995, spec #988), or null when
   *  there is none. `emailAt` is the timestamp of the account's latest round's email of any kind (a saved
   *  No-answer email, a header Draft email, or our own "I sent it" email that reached the count); `person`
   *  is the contact it went To (null when nobody is left to read); `lastRealAt` the account's last Real
   *  conversation with anyone there. The end is the email's Central day plus the person's own cadence (their
   *  override as it stands now, if it ran through the email's day), else the BD follow-up cadence `bdCadence`, in
   *  cadenceIntervalDays (weekly 7, monthly 30, quarterly 91). A Real conversation after the email ends it
   *  at once (null). The account is held off while today is before the end; on the end day it is back.
   *  The server's copy is priority.hold_off_until. */
  function holdOffUntil(emailAt, person, lastRealAt, bdCadence) {
    if (!emailAt) return null;
    if (lastRealAt && new Date(lastRealAt).getTime() > new Date(emailAt).getTime()) return null;
    var day = bizDateOf(emailAt);
    var cad = cadenceOf({ cadence_override: person ? person.cadence_override : null,
      cadence_override_until: person ? person.cadence_override_until : null }, bdCadence, day).cadence;
    return addDays(day, cadenceIntervalDays({ category: "bd", frequency_per_year: CADENCE_FREQ[cad] }));
  }

  /** "never" | "complete" | "behind" | "on_track", checked in that order (api-contract.md).
   *  Maintenance: complete at 3 touches this year (MAINTENANCE_TOUCHES), behind once last touch +
   *  120 days has passed. BD: behind once the days since the last live talk pass 365/frequency. */
  function cadenceStatus(contact, todayISO) {
    if (!contact.last_live_at) return "never";
    if ((Number(contact.touches_this_year) || 0) >= touchesNeeded(contact)) return "complete";
    return nextDueDate(contact) < todayISO ? "behind" : "on_track";
  }

  /** The derived fields of one contact, recomputed from its interactions (the server's
   *  contacts_summary view does the same). `bdCadence` is the global setting (weekly | monthly |
   *  quarterly; anything else is quarterly). Besides the touch fields it sets the cadence fields
   *  (cadence, cadence_source), the DERIVED frequency_per_year of a BD contact, and the follow-up
   *  clock (start_week, last_followup_at, maintenance_clock_at, maintenance_due_date, maintenance_due).
   *  `listWeek` is the Monday of the week whose list is being built (default todayISO's; see
   *  isMaintenanceDue). `clockInputs` (#994) is what the maintenance clock reads besides the
   *  interactions: { release_day: the settings' no_answer_tries_from or null, round_emails: timestamps
   *  of the round's emails To this contact }; without it there is no release day, so every follow-up
   *  restarts the clock as before. A restored account's restore day (contact.cadence_from, #1018) is
   *  passed through; tries count only from it on. Returns a NEW object; the input is not touched. */
  function deriveContact(contact, interactions, todayISO, bdCadence, listWeek, clockInputs) {
    var year = String(todayISO).slice(0, 4);
    var fresh = bizDateOf(contact.cadence_from);
    var mine = (interactions || []).filter(function (i) {
      return i.contact_id === contact.id && bizDateOf(i.occurred_at) <= todayISO;
    }).sort(function (a, b) { return a.occurred_at < b.occurred_at ? -1 : (a.occurred_at > b.occurred_at ? 1 : 0); });
    var lastLive = null, lastAttempt = null, since = 0, touches = 0;
    mine.forEach(function (i) {
      if (isAttempt(i)) lastAttempt = i.occurred_at;
      if (isTouch(i)) {
        lastLive = i.occurred_at; since = 0;
        if (bizDateOf(i.occurred_at).slice(0, 4) === year) touches += 1;
      } else if (isAttempt(i) && !(fresh && bizDateOf(i.occurred_at) < fresh)) {
        since += 1;
      }
    });
    var out = {};
    Object.keys(contact).forEach(function (k) { out[k] = contact[k]; });
    var cad = cadenceOf(contact, bdCadence, todayISO);
    var followup = lastFollowupAt(mine, todayISO);
    out.cadence_override = contact.cadence_override || null;
    out.cadence_override_until = contact.cadence_override_until || null;
    out.cadence = cad.cadence;
    out.cadence_source = cad.source;
    out.frequency_per_year = effectiveFrequency(contact, bdCadence, todayISO);
    out.start_week = contact.start_week || null;
    out.cadence_from = contact.cadence_from || null;
    var ci = clockInputs || {};
    var clock = contact.category === "maintenance"
      ? maintenanceClockAt(mine, ci.round_emails, ci.release_day || null, todayISO) : null;
    out.last_followup_at = followup;
    out.maintenance_clock_at = clock;
    out.maintenance_due_date = maintenanceDueDate(contact, clock);
    out.maintenance_due = isMaintenanceDue(contact, clock, todayISO, listWeek);
    out.last_live_at = lastLive;
    out.last_attempt_at = lastAttempt;
    out.attempts_since_live = since;
    out.touches_this_year = touches;
    out.next_due_date = nextDueDate(out);
    out.cadence_status = cadenceStatus(out, todayISO);
    return out;
  }

  // ── the fallback next step (used whenever the AI is off or fails) ───────────────────────────

  /** A date the customer asked for, read from free text, or null.
   *  Understands "next month", "next week", "in N days|weeks|months" (digits or words, "a couple
   *  of"), and "after <Month>" (the 1st of the following month, this year or next). */
  function parseAskedDate(text, todayISO) {
    var said = String(text || "").replace(/\s+/g, " ");      // the words as typed, for the reason
    var t = said.toLowerCase();
    if (!t) return null;
    var m = /\bin (?:about |around )?(\d{1,2}|a couple of|a couple|an|a|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve) (day|week|month)s?\b/.exec(t);
    if (m) {
      var word = m[1].replace(/ of$/, "").replace(/^a couple$/, "couple");
      var n = /^\d+$/.test(word) ? +word : NUMBER_WORDS[word];
      if (n > 0) {
        var unit = m[2];
        var due = unit === "day" ? addDays(todayISO, n) : (unit === "week" ? addDays(todayISO, 7 * n) : addMonths(todayISO, n));
        return { due_date: due, phrase: said.substr(m.index, m[0].length) };
      }
    }
    m = /\bafter (january|february|march|april|may|june|july|august|september|october|november|december)\b/.exec(t);
    if (m) {
      var mi = MONTHS.indexOf(m[1]);
      var y = +todayISO.slice(0, 4);
      var cur = +todayISO.slice(5, 7) - 1;
      if (mi < cur) y += 1;                      // "after March" said in November = next March
      var next = mi + 1;
      if (next > 11) { next = 0; y += 1; }
      return { due_date: y + "-" + (next < 9 ? "0" : "") + (next + 1) + "-01", phrase: said.substr(m.index, m[0].length) };
    }
    if (/\bnext month\b/.test(t)) return { due_date: addMonths(todayISO, 1), phrase: "next month" };
    if (/\bnext week\b/.test(t)) return { due_date: addDays(todayISO, 7), phrase: "next week" };
    return null;
  }

  /** The rule-based next action after an interaction. `outcome` is the call outcome
   *  (answered | meeting_set | voicemail | no_answer) or the kind for a meeting/hosted event.
   *  A date the customer asked for in `text` wins over the outcome rule. */
  function fallbackNextAction(outcome, text, todayISO) {
    var asked = parseAskedDate(text, todayISO);
    if (asked) {
      return { action: "Call back on the date they asked for", due_date: asked.due_date,
        reason: "They said “" + asked.phrase + "”. Call on " + shortDate(asked.due_date) + ".",
        source: "fallback" };
    }
    var live = outcome === "answered" || outcome === "meeting_set" || outcome === "meeting" || outcome === "hosted";
    if (live) {
      return { action: "Check in again in about 3–4 months", due_date: addDays(todayISO, LIVE_FOLLOWUP_DAYS),
        reason: (outcome === "meeting_set" ? "Meeting set." : (outcome === "answered" ? "Good live call." : "Met in person.")) +
          " Check in again in about 3–4 months.",
        source: "fallback" };
    }
    return { action: "Try again next week", due_date: addDays(todayISO, RETRY_DAYS),
      reason: (outcome === "voicemail" ? "Voicemail." : "No answer.") + " Try again in a week.",
      source: "fallback" };
  }

  // ── priority ────────────────────────────────────────────────────────────────────────────────

  /** "3 months ago" / "2 weeks ago" / "5 days ago" for a gap in days. The ONE way the app says
   *  how long ago something was: the reason chip and the card's "Last talked" line both use it. */
  function agoText(days) {
    if (days <= 0) return "today";
    if (days === 1) return "yesterday";
    if (days >= 45) return plural(Math.floor(days / 30), "month") + " ago";
    if (days >= 14) return plural(Math.floor(days / 7), "week") + " ago";
    return plural(days, "day") + " ago";
  }

  /** When an attempt happened, in words for a follow-up message: "today", "yesterday",
   *  "on Monday" (within the past week), else "on Jun 25". */
  function whenPhrase(iso, todayISO) {
    var day = bizDateOf(iso);
    if (!day) return "recently";
    var gap = dayNum(todayISO) - dayNum(day);
    if (gap <= 0) return "today";
    if (gap === 1) return "yesterday";
    if (gap < 7) return "on " + WEEKDAYS_LONG[((dayNum(day) % 7) + 11) % 7];
    return "on " + shortDate(day).slice(5);
  }

  /** The priority points of one contact and the plain-English reasons, strongest first.
   *  `facts` overrides or adds to the contact: { has_open_task, last_quote_date, ... }.
   *  Returns { score, reasons, excluded, exclude_reason }. An excluded contact still gets a
   *  score (managers may want to see it); pickWeekly leaves it out. The exclusions are checked in
   *  this order: archived, already in a batch, tried in the last 3 days, held off after its round's
   *  email (`held_off_until` after today, #995), maintenance but not due. */
  function scoreContact(contact, facts, todayISO) {
    var c = {};
    Object.keys(contact || {}).forEach(function (k) { c[k] = contact[k]; });
    Object.keys(facts || {}).forEach(function (k) { c[k] = facts[k]; });
    var parts = [];        // {points, text, order}
    function add(points, text) { parts.push({ points: points, text: text, order: parts.length }); }

    var triesAll = Number(c.attempts_since_live) || 0;
    if (!c.last_live_at) {
      // One phrase for a never-reached contact: "2 tries since the last live talk" would describe
      // a live talk that never happened.
      add(40, triesAll > 0 ? "Never reached after " + plural(triesAll, "try", "tries") : "Never contacted");
    } else {
      // From the restore day when that is later (#1018): a restored company is not overdue at once.
      var start = cadenceStart(c);
      var restored = !!start && start !== bizDateOf(c.last_live_at);
      var since = daysBetween(restored ? start : c.last_live_at, todayISO);
      var interval = c.category === "maintenance" ? MAINTENANCE_TOUCH_DAYS : 365 / freqOf(c);
      var cadence = Math.min(40, Math.round(30 * since / interval));
      var need = "needs " + touchesNeeded(c) + " a year";
      if (cadence > 0) add(cadence, (restored ? "Restored " : "Last live talk ") + agoText(since) + "; " + need);
    }

    // A date on or before the last live talk was met by that talk: it never adds points again.
    var lastLive = bizDateOf(c.last_live_at);
    var dates = [c.promised_date, c.next_step_date].filter(function (x) {
      return x && !(lastLive && lastLive >= bizDateOf(x));
    }).sort();
    if (dates.length) {
      var d = dates[0];
      var promised = d === c.promised_date;
      var gap = daysBetween(todayISO, d);
      var what = promised ? "Promised a call by " : "Next step due ";
      if (gap <= 0) add(50, what + shortDate(d));
      else if (gap <= 7) add(25, what + shortDate(d));
    }

    if (c.last_quote_date) {
      var q = daysBetween(c.last_quote_date, todayISO);
      // Worded as a sign of an active account, never as a quote to chase: quote follow-up stays in
      // the proposal tool and the portal.
      if (q >= 0 && q <= 30) add(15, "Recent quote activity (" + shortDate(c.last_quote_date) + ")");
    }

    var imp = Number(c.importance) || 1;
    // Importance 2 adds points but no words: "Important account" on half the cards says nothing.
    if (imp >= 3) add(20, "Key account");
    else if (imp === 2) add(10, null);

    var tries = Math.min(3, triesAll);
    if (tries > 0) add(5 * tries, c.last_live_at ? plural(triesAll, "try", "tries") + " since the last live talk" : null);

    if (c.confirmed === false) add(8, "Needs confirming: still the right person?");

    var score = parts.reduce(function (s, p) { return s + p.points; }, 0);
    var reasons = parts.filter(function (p) { return p.text; })
      .sort(function (a, b) { return b.points - a.points || a.order - b.order; })
      .map(function (p) { return p.text; });

    var excluded = false, why = null;
    if (c.archived_at) { excluded = true; why = "archived"; }
    else if (c.has_open_task) { excluded = true; why = "already in this week's list"; }
    else if (c.last_attempt_at && daysBetween(c.last_attempt_at, todayISO) < ATTEMPT_COOLDOWN_DAYS) {
      excluded = true; why = TRIED_RECENTLY;
    }
    else if (c.held_off_until && todayISO < bizDateOf(c.held_off_until)) {
      excluded = true; why = HELD_OFF;
    }
    else if (c.category === "maintenance" && !c.maintenance_due) {
      excluded = true; why = NOT_DUE_YET;
    }
    return { score: score, reasons: reasons, excluded: excluded, exclude_reason: why };
  }

  /** The chip text: the top two reasons as sentences. */
  function reasonText(reasons) {
    return (reasons || []).slice(0, 2).map(function (r) { return /[.?!]$/.test(r) ? r : r + "."; }).join(" ");
  }

  /** "maintenance" (a due maintenance contact), "new" (never had a live talk) or "followup"
   *  (everyone else). Whether the contact is confirmed does not change the kind: an unconfirmed
   *  contact with a promised call is still a follow-up (it gets +8 points and a "Not confirmed"
   *  chip instead). */
  function taskKind(contact) {
    if (contact.category === "maintenance" && contact.maintenance_due) return "maintenance";
    return !contact.last_live_at ? "new" : "followup";
  }

  /** Why a due maintenance contact is on the list, first among its reasons: "No follow-up logged
   *  yet" (never followed up), "Follow-up due today", or "Follow-up was due Fri, Nov 6". */
  function maintenanceDueReason(contact, todayISO) {
    var due = contact.maintenance_due_date ? bizDateOf(contact.maintenance_due_date) : "";
    if (!contact.last_followup_at || !due) return "No follow-up logged yet";
    if (due === todayISO) return "Follow-up due today";
    return "Follow-up was due " + shortDate(due);
  }

  /** The random tie-break's hash: FNV-1a 32-bit over the UTF-8 bytes of `text`, then murmur3's
   *  final mix (fmix32: without it, ids that differ in their last digit land next to each other),
   *  as an unsigned 32-bit integer. Math.imul and >>> 0 keep it exact; weekly.tie_hash is the same. */
  function tieHash(text) {
    var s = encodeURIComponent(String(text));
    var h = 0x811c9dc5;
    for (var i = 0; i < s.length; i++) {
      var b = s.charCodeAt(i);
      if (b === 37) { b = parseInt(s.substr(i + 1, 2), 16); i += 2; }   // "%XX" is one UTF-8 byte
      h = Math.imul(h ^ b, 0x01000193);
    }
    h ^= h >>> 16;
    h = Math.imul(h, 0x85ebca6b);
    h ^= h >>> 13;
    h = Math.imul(h, 0xc2b2ae35);
    h ^= h >>> 16;
    return h >>> 0;
  }

  /** Where a BD contact goes among equal scores (Hanz, 2026-12-02: random among ties), the same
   *  all week: tieHash("<week_start>:<owner id>:<item>"), item "co:<company id>", else
   *  "p:<contact id>" for a contact with no company (the prefixes keep company 5000 and contact
   *  5000 apart). A null owner is "". `weekStart` must be a real "YYYY-MM-DD", read as
   *  weekly.tie_key's bizdate.parse_date reads it (surrounding spaces trimmed); anything else, a
   *  timestamp included, throws rather than being cut down to its date. */
  function tieKey(weekStart, ownerId, contact) {
    var week = String(weekStart == null ? "" : weekStart).trim();
    if (!/^\d{4}-\d{2}-\d{2}$/.test(week) || isoOfDay(dayNum(week)) !== week) {
      throw new Error("not a YYYY-MM-DD date: " + String(weekStart));
    }
    var co = contact.company_id;
    var item = co != null ? "co:" + co : "p:" + contact.id;
    return tieHash(week + ":" + (ownerId == null ? "" : String(ownerId)) + ":" + item);
  }

  // Re-derives the week's Monday on purpose: bd-core.js must stay pure (no clock, no bd-shared dependency).
  /** The Monday of the (Monday-Sunday) week an ISO date falls in. */
  function mondayOf(iso) {
    var n = dayNum(iso);
    return isoOfDay(n - ((((n + 3) % 7) + 7) % 7));       // 1970-01-01 was a Thursday
  }

  /** Due maintenance contacts first (most overdue first: never followed up before anyone followed up,
   *  whatever the Start week, #857/#866; then the earliest follow-up date, no date before any date;
   *  then the lower id), then everyone else by score, best first (ties: the week's tie key, then the
   *  lower id). The two tiers never mix. */
  function rankOrder(a, b) {
    var am = a.kind === "maintenance", bm = b.kind === "maintenance";
    if (am !== bm) return am ? -1 : 1;
    if (am) {
      var af = a.contact.last_followup_at ? 1 : 0, bf = b.contact.last_followup_at ? 1 : 0;
      if (af !== bf) return af - bf;                          // never followed up first
      var ad = a.contact.maintenance_due_date || "", bd = b.contact.maintenance_due_date || "";
      if (ad !== bd) return ad < bd ? -1 : 1;                // "" (no start week) sorts first
      return a.contact.id - b.contact.id;
    }
    return b.score - a.score || a.tie - b.tie || a.contact.id - b.contact.id;
  }

  /** Every contact that may be suggested, scored, in list order: due maintenance first, then BD by
   *  score, equal scores in the random order of `weekStart` and `ownerId` (no weekStart: todayISO's
   *  week; no owner: ""). A maintenance contact that is not due is not suggested at all. A due one's
   *  reasons start with why it is due; its score is the normal priority score. `clockInputs` (#994) is
   *  what each maintenance clock reads besides the interactions: { release_day: the settings'
   *  no_answer_tries_from or null, round_emails: { contact id: [timestamps of the round's emails To
   *  them] } }; deriveContact gets that contact's part. Without it there is no release day (the old
   *  rule: every follow-up restarts the 120 days). */
  function rankContacts(contacts, interactions, excludeIds, todayISO, bdCadence, weekStart, ownerId, clockInputs) {
    var week = weekStart == null ? mondayOf(todayISO) : weekStart;
    var skip = {};
    (excludeIds || []).forEach(function (id) { skip[id] = true; });
    var ci = clockInputs || {};
    var emails = ci.round_emails || {};
    var out = [];
    (contacts || []).forEach(function (raw) {
      var c = interactions ? deriveContact(raw, interactions, todayISO, bdCadence, week,
        { release_day: ci.release_day || null, round_emails: emails[raw.id] || [] }) : raw;
      var s = scoreContact(c, { has_open_task: !!skip[c.id] }, todayISO);
      if (s.excluded) return;
      var kind = taskKind(c);
      var reasons = kind === "maintenance" ? [maintenanceDueReason(c, todayISO)].concat(s.reasons) : s.reasons;
      out.push({ contact: c, kind: kind, score: s.score, reasons: reasons, reason: reasonText(reasons),
        tie: tieKey(week, ownerId, c) });
    });
    out.sort(rankOrder);
    out.forEach(function (r) { delete r.tie; });
    return out;
  }

  /** How the `room` BD rows a week has left are shared: in the proportion of the settings'
   *  wantNew : wantFollow, the new side rounded up (5 : 5 is half each, new taking the odd one).
   *  Returns [new, follow-ups]. */
  function bdSplit(room, wantNew, wantFollow) {
    var total = wantNew + wantFollow;
    if (room <= 0 || total <= 0) return [0, 0];
    var n = Math.floor((room * wantNew + total - 1) / total);
    return [n, room - n];
  }

  /** The Friday batch: THE WEEK, at most nNew + nFollow rows (10). First the first MAX_MAINTENANCE due
   *  maintenance contacts (most overdue first; the
   *  rest wait for a later week, still first in the same order), then BD for the room left, shared
   *  by bdSplit, best first. When one BD side is short the other fills the gap, so the week reaches
   *  its 10 whenever enough people are left. `openTaskContactIds` (ids already in a batch this
   *  week) and anyone tried in the last 3 days are left out. `interactions` may be null to trust
   *  the contacts' derived fields. The picks keep the ranking's order (rankContacts: best first,
   *  equal scores by the tie key of weekStart and ownerId): the first takeNew "new" and the first
   *  takeFollow "followup" of it. `carried` rows (#1012: last week's open rows, on top of the batch)
   *  take places in the week, so it picks only max(0, cap - carried), and `carriedMaintenance` of them
   *  use maintenance places (at most MAX_MAINTENANCE - carriedMaintenance more); both default to 0.
   *  weekly.pick_weekly is the same. `clockInputs` is rankContacts'.
   *  Returns [{contact_id, contact, kind, score, reason, reasons}]. */
  function pickWeekly(contacts, interactions, openTaskContactIds, todayISO, nNew, nFollow, bdCadence, weekStart, ownerId,
                      carried, carriedMaintenance, clockInputs) {
    var wantNew = nNew == null ? 5 : nNew;
    var wantFollow = nFollow == null ? 5 : nFollow;
    // Counts only: anything else (a caller from before #1012 passing an old trailing list of starred
    // company ids, #1010) counts as 0.
    var nCarried = typeof carried === "number" ? carried : 0;
    var nCarriedM = typeof carriedMaintenance === "number" ? carriedMaintenance : 0;
    var room = Math.max(Math.max(wantNew + wantFollow, 0) - nCarried, 0);
    var mRoom = Math.max(Math.min(MAX_MAINTENANCE - nCarriedM, room), 0);
    var rest = rankContacts(contacts, interactions, openTaskContactIds, todayISO, bdCadence, weekStart, ownerId,
      clockInputs);
    var pinned = rest.filter(function (r) { return r.kind === "maintenance"; }).slice(0, mRoom);
    var split = bdSplit(room - pinned.length, wantNew, wantFollow);
    wantNew = split[0];
    wantFollow = split[1];
    var news = rest.filter(function (r) { return r.kind === "new"; });
    var follows = rest.filter(function (r) { return r.kind === "followup"; });
    var takeNew = Math.min(wantNew, news.length);
    var takeFollow = Math.min(wantFollow, follows.length);
    var room = wantNew + wantFollow - takeNew - takeFollow;
    if (room > 0 && takeNew < news.length) { var a = Math.min(room, news.length - takeNew); takeNew += a; room -= a; }
    if (room > 0 && takeFollow < follows.length) { takeFollow += Math.min(room, follows.length - takeFollow); }
    var leftNew = takeNew, leftFollow = takeFollow;
    var picked = rest.filter(function (r) {
      if (r.kind === "new" && leftNew > 0) { leftNew--; return true; }
      if (r.kind === "followup" && leftFollow > 0) { leftFollow--; return true; }
      return false;
    });
    return pinned.concat(picked).map(toTask);
  }

  /** The next n BD picks of the same ranking (the same week's tie order; n defaults to 10). Give me
   *  another (#1016) takes one, the next company, each press (weekly.another on the server). It never
   *  adds a maintenance follow-up (#859): those come only through the week's build, at most
   *  MAX_MAINTENANCE a week. `clockInputs` is rankContacts'. */
  function pickNext(contacts, interactions, excludeIds, todayISO, n, bdCadence, weekStart, ownerId, clockInputs) {
    return rankContacts(contacts, interactions, excludeIds, todayISO, bdCadence, weekStart, ownerId, clockInputs)
      .filter(function (r) { return r.kind !== "maintenance"; })
      .slice(0, n == null ? 10 : n).map(toTask);
  }

  /** A This Week row's `people` (WeekRow.people: `id`, `primary`, `score`, `not_right_person`,
   *  `task_id`, `maintenance_due`) in the order the row leads with them (#1015): Primary contacts
   *  first, best score first, then everyone else by score; anyone marked not the right person on the
   *  row last, primary or not, so the row's Call never dials someone this week found is not the one.
   *  On a "Due now" maintenance row (`due`), after the primaries come the people the row is for
   *  (holding its task or due now), then the owner's other maintenance people there. Equal scores: the
   *  lower id first. A new array; weekly.lead_first is the same. */
  function leadFirst(people, due) {
    var num = function (v) { var n = Number(v); return n === n ? n : 0; };
    var idKey = function (p) { return typeof p.id === "number" ? [0, p.id] : [1, String(p.id)]; };
    var theirs = function (p) { return (p.task_id !== null && p.task_id !== undefined) || !!p.maintenance_due; };
    return (people || []).map(function (p, i) { return { p: p, i: i }; }).sort(function (a, b) {
      var x = a.p, y = b.p;
      var d = (!!x.not_right_person ? 1 : 0) - (!!y.not_right_person ? 1 : 0);
      if (d) return d;
      d = (x.primary ? 0 : 1) - (y.primary ? 0 : 1);
      if (d) return d;
      if (due) {
        d = (theirs(x) ? 0 : 1) - (theirs(y) ? 0 : 1);
        if (d) return d;
      }
      var sx = num(x.score), sy = num(y.score);
      if (sx !== sy) return sy > sx ? 1 : -1;
      var kx = idKey(x), ky = idKey(y);
      if (kx[0] !== ky[0]) return kx[0] - ky[0];
      if (kx[1] !== ky[1]) return kx[1] < ky[1] ? -1 : 1;
      return a.i - b.i;
    }).map(function (e) { return e.p; });
  }

  function toTask(r) {
    return { contact_id: r.contact.id, contact: r.contact, kind: r.kind, score: r.score,
      reason: r.reason, reasons: r.reasons };
  }

  window.BDCore = {
    CADENCE_FREQ: CADENCE_FREQ,
    MAINTENANCE_TOUCH_DAYS: MAINTENANCE_TOUCH_DAYS,
    MAINTENANCE_TOUCHES: MAINTENANCE_TOUCHES,
    MAX_MAINTENANCE: MAX_MAINTENANCE,
    ATTEMPT_COOLDOWN_DAYS: ATTEMPT_COOLDOWN_DAYS,
    dayNum: dayNum,
    addDays: addDays,
    addMonths: addMonths,
    daysBetween: daysBetween,
    bizDateOf: bizDateOf,
    dayOfYear: dayOfYear,
    daysInYear: daysInYear,
    shortDate: shortDate,
    agoText: agoText,
    whenPhrase: whenPhrase,
    isTouch: isTouch,
    isAttempt: isAttempt,
    pace: pace,
    paceStart: paceStart,
    paceBeforeCrm: paceBeforeCrm,
    paceGoal: paceGoal,
    paceState: paceState,
    paceLabel: paceLabel,
    rowStatus: rowStatus,
    weeklyProgress: weeklyProgress,
    freqOf: freqOf,
    cadenceOf: cadenceOf,
    effectiveFrequency: effectiveFrequency,
    lastFollowupAt: lastFollowupAt,
    isRealConversation: isRealConversation,
    maintenanceClockAt: maintenanceClockAt,
    maintenanceTryCounts: maintenanceTryCounts,
    maintenanceDueDate: maintenanceDueDate,
    isMaintenanceDue: isMaintenanceDue,
    touchesNeeded: touchesNeeded,
    cadenceIntervalDays: cadenceIntervalDays,
    cadenceStart: cadenceStart,
    nextDueDate: nextDueDate,
    holdOffUntil: holdOffUntil,
    cadenceStatus: cadenceStatus,
    deriveContact: deriveContact,
    parseAskedDate: parseAskedDate,
    fallbackNextAction: fallbackNextAction,
    scoreContact: scoreContact,
    reasonText: reasonText,
    taskKind: taskKind,
    maintenanceDueReason: maintenanceDueReason,
    rankContacts: rankContacts,
    bdSplit: bdSplit,
    pickWeekly: pickWeekly,
    pickNext: pickNext,
    leadFirst: leadFirst,
    tieHash: tieHash,
    tieKey: tieKey,
  };
})();
