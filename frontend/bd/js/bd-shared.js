/* Treadwell BD CRM - small helpers every BD page uses, as window.BD (#806: moved in from BD's
 * js/shared.js, beside the tool's own /shared.js and never in its place).
 *
 * The business-date block is the proposal tool's (frontend/shared.js, BIZ_TZ). PEOPLE are named by
 * the tool's js/crm-core.js (window.TWCrm, loaded before this file), the one place that decides a
 * person's name, initials and avatar colour, so a person looks the same here as on the tool's board.
 * BD adds only what its data needs: a UserRef or contact object ({name, email}) and a display name
 * kept as written.
 *
 * DATES. Treadwell works in Central time and the dev PC's clock runs ~13 hours ahead of it, so
 * nothing here reads a date off the viewer's clock zone. A bare "YYYY-MM-DD" is anchored at noon
 * UTC before formatting, which can never cross a day boundary when shifted into Central (the
 * mistake the tool's fmtBizDay documents). Pages take "today" from /api/bd/me (`today`);
 * bizToday() is the live clock's Central date.
 *
 * GLYPHS come from the tool's one icon set, window.TWIcon (js/icons.js). An open sheet or dialog
 * marks the page's <body> (the BD root, .bd-app) with bd-locked, so the page behind it does not scroll.
 */
(function () {
  "use strict";

  var BIZ_TZ = "America/Chicago";
  var DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/;

  /** A glyph from the tool's one icon set (window.TWIcon, js/icons.js) by its canonical name, as
   *  markup; "" when the icon set did not load. The one copy every BD script uses (BD.icon). */
  function icon(name, size) { return typeof window.TWIcon === "function" ? window.TWIcon(name, size) : ""; }

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  /** $42,800 (no cents unless asked). "$—" for nothing. */
  function money(n, cents) {
    if (n == null || n === "" || isNaN(Number(n))) return "$—";
    return new Intl.NumberFormat("en-US", { style: "currency", currency: "USD",
      minimumFractionDigits: cents ? 2 : 0, maximumFractionDigits: cents ? 2 : 0 }).format(Number(n));
  }

  function toDate(v) {
    if (!v) return null;
    var s = String(v);
    var d = new Date(DATE_ONLY.test(s) ? s + "T12:00:00Z" : s);
    return isNaN(d.getTime()) ? null : d;
  }

  /** A date or timestamp as a Central date.
   *  style "long" (default) "Nov 4, 2026" · "short" "Wed, Nov 4" · "numeric" "11/4/2026" · "monthday" "Nov 4". */
  function fmtBizDate(v, style) {
    var d = toDate(v);
    if (!d) return "—";
    var o = { timeZone: BIZ_TZ };
    if (style === "short") { o.weekday = "short"; o.month = "short"; o.day = "numeric"; }
    else if (style === "monthday") { o.month = "short"; o.day = "numeric"; }
    else if (style === "numeric") { o.year = "numeric"; o.month = "numeric"; o.day = "numeric"; }
    else { o.year = "numeric"; o.month = "short"; o.day = "numeric"; }
    return d.toLocaleDateString("en-US", o);
  }

  /** The Last connection (#858, GLOSSARY.md) of a person or a company, in words: "Last connection
   *  Mar 11, 2026" (its Central date, the year always shown), or "No connection yet". */
  function connWords(v) {
    return toDate(v) ? "Last connection " + fmtBizDate(v) : "No connection yet";
  }

  /** "Nov 4, 2026, 10:05 AM CST". */
  function fmtBizDateTime(v) {
    var d = toDate(v);
    if (!d) return "";
    return d.toLocaleString("en-US", { timeZone: BIZ_TZ, year: "numeric", month: "short",
      day: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "short" });
  }

  /** "Nov 4, 10:05 AM": fmtBizDateTime without the year and the time zone, for a tight space. */
  function fmtBizDateTimeShort(v) {
    var d = toDate(v);
    if (!d) return "";
    return d.toLocaleString("en-US", { timeZone: BIZ_TZ, month: "short", day: "numeric",
      hour: "numeric", minute: "2-digit" });
  }

  /** "10:05 AM". */
  function fmtBizTime(v) {
    var d = toDate(v);
    return d ? d.toLocaleTimeString("en-US", { timeZone: BIZ_TZ, hour: "numeric", minute: "2-digit" }) : "";
  }

  /** The Central calendar date of a date or timestamp, "YYYY-MM-DD"; "" for nothing. */
  function bizDateOf(v) {
    if (!v) return "";
    if (DATE_ONLY.test(String(v))) return String(v);
    var d = toDate(v);
    return d ? new Intl.DateTimeFormat("en-CA", { timeZone: BIZ_TZ, year: "numeric",
      month: "2-digit", day: "2-digit" }).format(d) : "";
  }

  /** Today's date in Central, "YYYY-MM-DD", from the live clock. */
  function bizToday() {
    return bizDateOf(new Date().toISOString());
  }

  /** The Monday of the week `v` falls in (default today), "YYYY-MM-DD" in Central.
   *  Monday because the BD week runs Monday to Sunday (the workbook's top box). */
  function bizWeekStart(v) {
    var day = bizDateOf(v || new Date().toISOString());
    if (!day) return "";
    var anchor = new Date(day + "T12:00:00Z");
    var back = (anchor.getUTCDay() + 6) % 7;          // Mon 0 .. Sun 6
    anchor.setUTCDate(anchor.getUTCDate() - back);
    return anchor.toISOString().slice(0, 10);
  }

  /** Whole Central days from a to b (b - a); null when either is missing. */
  function daysBetween(a, b) {
    var x = bizDateOf(a), y = bizDateOf(b);
    if (!x || !y) return null;
    return Math.round((Date.parse(y + "T12:00:00Z") - Date.parse(x + "T12:00:00Z")) / 86400000);
  }

  /** Now, as an ISO timestamp with the Central offset it has ("2026-11-04T10:05:00-06:00").
   *  `onDate` swaps the date part (a fixed "today" with the real time of day). */
  function bizNowISO(onDate) {
    var now = new Date();
    var parts = {};
    new Intl.DateTimeFormat("en-US", { timeZone: BIZ_TZ, hourCycle: "h23", year: "numeric",
      month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" })
      .formatToParts(now).forEach(function (p) { parts[p.type] = p.value; });
    var date = onDate || (parts.year + "-" + parts.month + "-" + parts.day);
    var time = parts.hour + ":" + parts.minute + ":" + parts.second;
    return date + "T" + time + centralOffset(date + "T" + time);
  }

  /** "-05:00" (CDT) or "-06:00" (CST) for a Central wall-clock "YYYY-MM-DDTHH:MM:SS". */
  function centralOffset(wall) {
    var guess = new Date(wall + "Z");
    var name = "";
    try {
      new Intl.DateTimeFormat("en-US", { timeZone: BIZ_TZ, timeZoneName: "shortOffset" })
        .formatToParts(new Date(guess.getTime() + 6 * 3600000)).forEach(function (p) {
          if (p.type === "timeZoneName") name = p.value;
        });
    } catch (e) { name = ""; }
    return name === "GMT-5" ? "-05:00" : "-06:00";
  }

  // ── people (named by the tool's crm-core.js) ─────────────────────────────────────────────

  function crm() { return window.TWCrm; }

  /** The display name of a UserRef or contact object, a name, or an address. A name is shown as
   *  written ("Dr. Ian Pruitt"); an address is named by crm-core ("avery.quill@example.com" ->
   *  "Avery Quill"). Exported as BD.nameOf. */
  function displayName(who) {
    if (who && typeof who === "object") return who.name ? String(who.name) : displayName(who.email);
    var s = String(who == null ? "" : who);
    return s.indexOf("@") === -1 ? s.trim() : crm().nameOf(s);
  }

  // ── matching ─────────────────────────────────────────────────────────────────────────────

  var COMPANY_SUFFIXES = ["inc", "incorporated", "llc", "co", "corp", "corporation", "company", "ltd", "lc", "pllc"];

  /** The duplicate-check key for a company name: lower case, non-breaking spaces made spaces,
   *  punctuation dropped, spaces collapsed, and trailing Inc/LLC/Co (and similar) removed.
   *  " Kestrelwood Gear Co. " -> "kestrelwood gear". The name itself is never stored this way. */
  function normalizeCompany(name) {
    var s = String(name == null ? "" : name).replace(/[   ]/g, " ").toLowerCase();
    s = s.replace(/&/g, " ").replace(/[^a-z0-9\s]/g, "").replace(/\s+/g, " ").trim();
    var words = s ? s.split(" ") : [];
    while (words.length > 1 && COMPANY_SUFFIXES.indexOf(words[words.length - 1]) !== -1) words.pop();
    return words.join(" ");
  }

  /** A phone number as E.164, or null (the same rule as backend/bd/phone.py to_e164 and the
   *  database's bd_e164). A US number is 10 digits, or 11 starting with 1, with dots, dashes,
   *  spaces and parentheses allowed ("816.555.0110", "(913) 555-0117", "+1 816 555 0110").
   *  Another country's number starts with + and its country code, 8 to 15 digits in all
   *  ("+44 20 7946 0958" -> "+442079460958"); a + number starting with 1 is US, so 11 digits; a
   *  "(0)" in another country's number ("+44 (0)20 ...") is dropped, and that number never starts
   *  with 1. "Starts with +" = the first character after
   *  spaces and tabs. */
  function e164(phone) {
    var text = String(phone == null ? "" : phone);
    var digits = text.replace(/[^0-9]/g, "");
    if (phone != null && /^[ \t]*\+/.test(text)) {
      if (digits.charAt(0) === "1") return digits.length === 11 ? "+" + digits : null;
      digits = text.split("(0)").join("").replace(/[^0-9]/g, "");
      return digits.length >= 8 && digits.length <= 15 && digits.charAt(0) !== "1" ? "+" + digits : null;
    }
    if (digits.length === 11 && digits.charAt(0) === "1") digits = digits.slice(1);
    return digits.length === 10 ? "+1" + digits : null;
  }

  /** A phone number for DISPLAY: a US one as "816-555-0110", whatever way it was typed (the
   *  workbook mixes "816.555.0110" and "816-555-0110"); another country's as its E.164
   *  ("+442079460958"). Anything else is shown as given. The stored value and edit fields keep what
   *  was entered. */
  function fmtPhone(phone) {
    var e = e164(phone);
    if (!e) return phone == null ? "" : String(phone);
    if (e.slice(0, 2) !== "+1" || e.length !== 12) return e;
    return e.slice(2, 5) + "-" + e.slice(5, 8) + "-" + e.slice(8);
  }

  // ── the phone fields' country picker (Hanz, 2026-12-01) ─────────────────────────────────────
  // window.BD_COUNTRIES (js/bd-countries.js, from libphonenumber): [iso, name, calling code, the
  // trunk digit(s) a local number starts with, 1 for the main country of its code]. Read at call
  // time, so a page that never shows a phone field need not load the list.
  function countries() { return window.BD_COUNTRIES || []; }
  function countryByIso(iso) {
    var list = countries();
    for (var i = 0; i < list.length; i++) if (list[i][0] === iso) return list[i];
    return ["US", "United States", "1", "1", 1];
  }

  /** The number to save, from the picked country and the number as typed: a typed + wins, and so
   *  do the international prefixes 00 (and 011 from a +1 country); a +1 country (the US, Canada,
   *  ...) keeps what was typed, so the US rule reads it as today; any other country drops its local
   *  trunk digit(s) ("020 ..." in the UK, "8 ..." in Russia, "06" in Hungary; Italy has none) when the
   *  number without them has one of the country's lengths, and puts its code in front
   *  ("+44 20 7946 0958"). "" for nothing typed. */
  function composePhone(iso, typed) {
    var t = String(typed == null ? "" : typed).trim();
    if (!t || t.charAt(0) === "+") return t;
    var c = countryByIso(iso);
    if (/^[^0-9]*00/.test(t)) return "+" + t.replace(/^[^0-9]*00[\s.-]*/, "");
    if (c[2] === "1" && /^[^0-9]*011/.test(t)) return "+" + t.replace(/^[^0-9]*011[\s.-]*/, "");
    if (c[2] === "1") return t;
    var digits = t.replace(/[^0-9]/g, ""), trunk = c[3] || "", lengths = c[5] || [];
    var out = t;
    if (trunk && digits.indexOf(trunk) === 0 &&
        (!lengths.length || lengths.indexOf(digits.length - trunk.length) !== -1)) {
      out = "";
      for (var i = 0, k = 0; i < t.length; i++) {
        var ch = t.charAt(i);
        if (k < trunk.length && ch >= "0" && ch <= "9") { k++; continue; }   // the first digits are the trunk
        out += ch;
      }
    }
    out = out.replace(/^[\s.-]+/, "").replace(/\(\s*\)/g, "").trim();
    return "+" + c[2] + " " + out;
  }

  /** The country a saved number belongs to: "US" for a +1 number or nothing usable; else the main
   *  country of its calling code (the longest code that starts the number). */
  function countryOfPhone(phone) {
    var e = e164(phone);
    if (!e || e.slice(0, 2) === "+1") return "US";
    var digits = e.slice(1), best = null, list = countries();
    for (var i = 0; i < list.length; i++) {
      var c = list[i];
      if (!c[4] || digits.indexOf(c[2]) !== 0) continue;
      if (!best || c[2].length > best[2].length) best = c;
    }
    return best ? best[0] : "US";
  }

  /** What the phone box shows for a saved number with `iso` picked: a +1 number as typed; another
   *  country's number the way it is written there, its trunk in front ("+44 20 7946 0958" ->
   *  "02079460958"), so saving it unchanged (composePhone) gives the same number back. */
  function nationalOfPhone(phone, iso) {
    var c = countryByIso(iso), e = e164(phone);
    if (!e || c[2] === "1" || e.indexOf("+" + c[2]) !== 0) return phone == null ? "" : String(phone);
    return (c[3] || "") + e.slice(1 + c[2].length);
  }

  /** The words under a phone box, or "" when the number reads (or nothing was typed). */
  function phoneError(iso, typed) {
    var t = String(typed == null ? "" : typed).trim();
    if (!t || e164(composePhone(iso, t))) return "";
    var c = countryByIso(iso);
    if (t.charAt(0) === "+" || c[2] === "1") return "Enter a 10-digit US number, like 816-555-0142, or pick the number's country";
    return "That doesn't look like a " + c[1] + " number.";
  }

  /** The picker's <option>s: the United States first, a divider, then every country by name. Typing
   *  a name with the list open jumps to it (the browser's own search of a <select>). */
  function countryOptions(selected) {
    var pick = selected || "US";
    var opt = function (c) {
      return '<option value="' + esc(c[0]) + '"' + (c[0] === pick ? " selected" : "") + ">" + esc(c[1]) + " +" + esc(c[2]) + "</option>";
    };
    return opt(countryByIso("US")) + '<option disabled>──────────</option>' +
      countries().filter(function (c) { return c[0] !== "US"; }).map(opt).join("");
  }

  // ── small utilities ──────────────────────────────────────────────────────────────────────

  function debounce(fn, ms) {
    var t = null;
    return function () {
      var self = this, args = arguments;
      clearTimeout(t);
      t = setTimeout(function () { fn.apply(self, args); }, ms == null ? 250 : ms);
    };
  }

  /** One query-string parameter, or null. */
  function qs(name) {
    try { return new URLSearchParams(location.search).get(name); } catch (e) { return null; }
  }

  // ── words the pages share (one place, so a status is called the same thing everywhere) ──

  var LABELS = {
    cadence: { never: "Never reached", behind: "Behind", on_track: "On track", complete: "Done for the year" },
    category: { bd: "BD", maintenance: "Maintenance" },
    task_kind: { "new": "New", followup: "Follow-up" },
    outcome: { answered: "Answered", meeting_set: "Meeting set", voicemail: "Voicemail", no_answer: "No answer" },
    kind: { call: "Call", voicemail: "Voicemail", meeting: "Meeting", email: "Email", sms: "Text",
      note: "Note", hosted: "Hosted event" },
    role: { salesperson: "Salesperson", assistant: "Assistant", manager: "Manager", admin: "Admin",
      super_admin: "Super admin" },
  };

  /** Timeline event words (api-contract.md, "event.action"). */
  var VERB = {
    created: "added this contact", confirmed: "confirmed this contact",
    unconfirmed: "marked this contact as not confirmed", duplicate_cleared: "marked this as not a duplicate",
    owner_changed: "changed the owner", frequency_changed: "changed how often to follow up",
    merged: "merged a duplicate into this contact", archived: "archived this contact",
    restored: "restored this contact", added_from_quote: "added this contact from a proposal",
    // A follow-up email saved in the person's Gmail drafts: never a live talk, never sent by the CRM.
    email_drafted: "drafted a follow-up email in Gmail",
    no_answer_email_drafted: "drafted a no-answer email in Gmail",
    // A Find email found detail someone used (#999).
    email_found: "used an email found on the web", phone_found: "used a phone found on the web",
    // A Primary contact marked or unmarked (#1015).
    contact_made_primary: "made this a primary contact", contact_primary_removed: "took this off the primary contacts",
    // Unconfirmed values (#1066): the Nightly search's fill, and a person's Confirmed / Wrong, remove.
    email_search_filled: "found an email by search, not confirmed",
    phone_search_filled: "found a phone by search, not confirmed",
    email_checked: "confirmed the email", phone_checked: "confirmed the phone",
    email_wrong: "removed the email: wrong", phone_wrong: "removed the phone: wrong",
    // Custom cadence (#1107): the return week (the events carry their own words in detail).
    return_week_set: "chose when the company comes back on This Week",
    return_week_changed: "changed when the company comes back on This Week",
    return_week_cleared: "cleared when the company comes back on This Week",
    return_week_dropped: "dropped the return week",
  };

  // ── the redesign's helpers (docs: the apply plan, section 1.6) ───────────────────────────
  // Every pure helper takes `today` ("YYYY-MM-DD", on a page the `today` of /api/bd/me) as an
  // argument and never reads a clock. This file is also loaded in a bare node vm (no document,
  // no storage), so DOM and storage are touched only inside function bodies.

  /** The one avatar: the person's initials on their colour, both crm-core's (the same colour as on
   *  the tool's board), hidden from screen readers (the name is beside it).
   *  size "" (40px) | "sm" (32) | "lg" (56) | "xl" (72); badge "done" (green check) | "off"
   *  (dashed ring, "Not this week") | null. The colour is one of crm-core's constants. */
  function avatarHTML(who, size, badge) {
    var cls = "avatar" + (size ? " avatar-" + size : "");
    var name = displayName(who);
    var mark = "";
    if (badge === "done") {
      var check = icon("check", 11);
      mark = '<span class="avatar-badge">' + check + "</span>";
    } else if (badge === "off") {
      mark = '<span class="avatar-badge-off"></span>';
    }
    return '<span class="' + cls + '" style="background:' + esc(crm().colorOf(name)) + '" aria-hidden="true">' +
      esc(crm().initialsOf(name)) + mark + "</span>";
  }

  /** A collapsible BD account row's building and chevron (Contacts #810, This Week #828), the same
   *  look on both pages (bd.css .bd-co-ico / .bd-co-chev). Put both inside the row's toggle button:
   *  its aria-expanded="true" draws them open. */
  function coIconHTML() { return '<span class="bd-co-ico" aria-hidden="true">' + icon("building", 18) + "</span>"; }
  function coChevHTML() { return '<span class="bd-co-chev" aria-hidden="true">' + icon("chev-right", 18) + "</span>"; }

  /** The star of a Primary contact (#1015, GLOSSARY.md): a person at an account marked as one to reach
   *  first; an account may have several. The same on This Week (left of a person's avatar and name, and
   *  of Next up's name), on Contacts' person rows and on the contact page, drawn full size (bd.css
   *  .bd-star .bd-pstar), filled bronze when on. A toggle button (data-act="primary-person",
   *  data-contact-primary = the contact's id, aria-pressed) for whom mayMarkPrimary allows; else, when
   *  `p` is primary, a plain filled star; else nothing. `p` is the person ({id, name, primary});
   *  `company` the company's name, for the words; `id` an optional id for the button (a page puts focus
   *  back on it after a redraw). */
  function primaryHTML(p, may, company, id) {
    var on = !!(p && p.primary);
    var cid = p && p.id != null ? ' data-contact-primary="' + esc(p.id) + '"' : "";
    var where = company ? " at " + company : "";
    if (!may) {
      return on ? '<span class="bd-star bd-pstar is-on is-static" role="img" aria-label="Primary contact"' + cid +
        ' title="' + esc("Primary contact" + where) + '">' + icon("star", 18) + "</span>" : "";
    }
    return '<button type="button" class="btn btn-icon btn-sm bd-star bd-pstar' + (on ? " is-on" : "") + '"' + (id ? ' id="' + esc(id) + '"' : "") +
      ' data-act="primary-person"' + cid + ' aria-pressed="' + (on ? "true" : "false") + '" aria-label="' +
      esc("Primary contact: " + ((p && p.name) || "this person")) + '" title="' +
      esc(on ? "Primary contact" + where + ". Click to take it off." : "Make a primary contact" + where) + '">' +
      icon("star", 18) + "</button>";
  }

  /** " is-primary" for a person line of a Primary contact (#1015: gold, bd.css), else "". */
  function primaryClass(p) { return p && p.primary ? " is-primary" : ""; }

  /** Mark (on) or unmark (off) contact `contactId` as a Primary contact (#1015): PUT or DELETE
   *  /api/bd/contacts/{id}/primary. Resolves the server's answer ({contact, company, primary}). */
  function setPrimary(contactId, on) {
    var Api = window.BDApi;
    if (on) return Api.put(Api.path("contacts", contactId, "primary"));
    return Api.del(Api.path("contacts", contactId, "primary"));
  }

  /** May the signed-in person (`me`) mark or unmark a Primary contact (#1015)? The rule PUT and DELETE
   *  /api/bd/contacts/{id}/primary apply: can.set_primary, then a BD admin on anyone, else the
   *  contact's owner (`owner`, a UserRef) only. Owning the account is not it. */
  function mayMarkPrimary(can, me, owner) {
    if (!can || can.set_primary !== true) return false;
    if (can.admin === true) return true;
    if (!me || me.id == null) return false;
    return !!(owner && owner.id === me.id);
  }

  /** What the page says after a person is marked or unmarked (#1015). Marking one never unmarks another. */
  function primaryWords(name, company, on) {
    if (!on) return name + " is no longer a primary contact.";
    return name + " is now a primary contact" + (company ? " at " + company : "") + ".";
  }

  /** "Good morning" / "Good afternoon" / "Good evening" from the wall-clock hour of a Central ISO
   *  timestamp (pages pass BD.bizNowISO(); tests pass a fixed string). */
  function greeting(nowISO) {
    var m = /T(\d{2}):/.exec(String(nowISO || ""));
    var h = m ? parseInt(m[1], 10) : 9;
    if (h < 12) return "Good morning";
    if (h < 17) return "Good afternoon";
    return "Good evening";
  }

  /** "1,234" (en-US grouping). */
  function fmtCount(n) {
    var x = Number(n);
    return isFinite(x) ? new Intl.NumberFormat("en-US").format(x) : "0";
  }

  /** "1 call" / "6 calls": the count and the right word. `many` defaults to `one` + "s". */
  function plural(n, one, many) {
    return fmtCount(n) + " " + (Number(n) === 1 ? one : (many || one + "s"));
  }

  // ── the pager: a page splits a list it already has (Contacts' 25 account rows a page) ──
  // The pattern and the page-number list of Plan vs Actual's pager (#819, js/project-calendar-core.js),
  // copied here because BD pages load no tool page script.
  var PAGE_MAX = 999999;          // the highest page the address may name (six digits)
  var PAGE_GAP = "…";

  /** The page numbers a pager shows: every one up to seven pages, else the first, the last and the
   *  ones around `page`, with an ellipsis (PAGE_GAP) for each gap (always seven items). */
  function pageItems(page, pages) {
    var out = [], i;
    if (pages <= 7) {
      for (i = 1; i <= pages; i++) out.push(i);
      return out;
    }
    if (page <= 4) return [1, 2, 3, 4, 5, PAGE_GAP, pages];
    if (page >= pages - 3) {
      out = [1, PAGE_GAP];
      for (i = pages - 4; i <= pages; i++) out.push(i);
      return out;
    }
    return [1, PAGE_GAP, page - 1, page, page + 1, PAGE_GAP, pages];
  }

  /** The pager for `total` rows at `per` a page, on `page` (a page past the end is the last page,
   *  anything else odd the first): which rows (start, end: slice(start, end)), "1–25 of 256" ("" for
   *  no rows), whether Previous and Next can be pressed, and the page numbers. */
  function pageModel(total, page, per) {
    var n = typeof total === "number" && isFinite(total) && total > 0 ? Math.floor(total) : 0;
    var size = typeof per === "number" && per >= 1 ? Math.floor(per) : 25;
    var pages = Math.max(1, Math.ceil(n / size));
    var p = typeof page === "number" && isFinite(page) && page >= 1 ? Math.floor(page) : 1;
    if (p > pages) p = pages;
    var start = (p - 1) * size;
    var end = Math.min(n, start + size);
    return { page: p, pages: pages, per: size, total: n, start: start, end: end,
      text: n ? fmtCount(start + 1) + "–" + fmtCount(end) + " of " + fmtCount(n) : "",
      prev: p > 1, next: p < pages, items: pageItems(p, pages) };
  }

  /** The page an address's ?page= names: a whole number from 1 to PAGE_MAX, written plainly; else 1. */
  function pageParam(raw) {
    return typeof raw === "string" && /^[1-9][0-9]{0,5}$/.test(raw) && Number(raw) <= PAGE_MAX ? Number(raw) : 1;
  }

  /** "Marcus" from "Marcus Ebner" (or from an address or a UserRef). */
  function firstName(who) {
    return displayName(who).split(/\s+/).filter(Boolean)[0] || "";
  }

  // ── who sent an email or text (#867): one copy for the after-a-call sheet and the history ──
  function isMessageKind(kind) { return kind === "email" || kind === "sms"; }
  /** "in" (They sent it) or "out" (I sent it, also for anything else). */
  function normDir(dir) { return dir === "in" ? "in" : "out"; }
  /** "Email from Dana" (they sent it) or "Text to Dana" (I sent it). */
  function messageWord(kind, dir, name) {
    return (kind === "sms" ? "Text" : "Email") + (normDir(dir) === "in" ? " from " : " to ") + (name || "them");
  }
  /** "Who sent it?" I sent it | They sent it: two aria-pressed buttons with data-act `o.act` and
   *  data-dir out | in, labelled by the span `o.id`; `o.cls` goes on the field. */
  function whoSentHTML(o) {
    var dir = normDir(o.dir);
    var b = function (k, label) {
      return '<button type="button" data-act="' + o.act + '" data-dir="' + k + '" aria-pressed="' + (dir === k) + '">' + label + "</button>";
    };
    return '<div class="field ' + o.cls + '"><span class="label" id="' + o.id + '">Who sent it?</span>' +
      '<div class="seg' + (o.segCls ? " " + o.segCls : "") + '" role="group" aria-labelledby="' + o.id + '">' +
      b("out", "I sent it") + b("in", "They sent it") + "</div></div>";
  }

  function ymd(iso) {
    var s = bizDateOf(iso);
    if (!s) return null;
    return { y: +s.slice(0, 4), m: +s.slice(5, 7), d: +s.slice(8, 10) };
  }
  function isoOf(y, m, d) {
    return String(y) + "-" + (m < 10 ? "0" : "") + m + "-" + (d < 10 ? "0" : "") + d;
  }
  function daysInMonth(y, m) { return new Date(Date.UTC(y, m, 0)).getUTCDate(); }
  function addDays(iso, n) {
    var d = new Date(bizDateOf(iso) + "T12:00:00Z");
    d.setUTCDate(d.getUTCDate() + n);
    return d.toISOString().slice(0, 10);
  }
  /** The same day `n` months on; a day that month does not have clamps to its last day. */
  function addMonths(iso, n) {
    var p = ymd(iso);
    if (!p) return "";
    var total = p.y * 12 + (p.m - 1) + n;
    var y = Math.floor(total / 12), m = (total % 12) + 1;
    return isoOf(y, m, Math.min(p.d, daysInMonth(y, m)));
  }

  /** "Mon, Nov 9"; "Mon, Jan 11, 2027" when the date is not in `today`'s year. "" for nothing. */
  function fmtDay(iso, today) {
    var d = toDate(iso);
    if (!d) return "";
    var o = { timeZone: BIZ_TZ, weekday: "short", month: "short", day: "numeric" };
    var t = ymd(today), p = ymd(iso);
    if (t && p && t.y !== p.y) o.year = "numeric";
    return d.toLocaleDateString("en-US", o);
  }

  /** A done row's line (#1011): "Done by Avery Quill · Wed, Nov 4", or "Done · Wed, Nov 4" when nobody is
   *  recorded (a row a logged call closed before only Done closed a row, or a login since deleted). */
  function doneWords(name, at, today) {
    var day = at ? fmtDay(at, today) : "";
    return (name ? "Done by " + name : "Done") + (day ? " \u00b7 " + day : "");
  }

  var MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  /** "2026-12-31" -> "Dec 31"; "Jan 31, 2027" when the date is not in `today`'s year. The date as
   *  written (no clock, no time zone), for a day the server stores as a date. "" for nothing. */
  function fmtMonthDay(iso, today) {
    var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ""));
    if (!m) return "";
    return MONTHS[+m[2] - 1] + " " + (+m[3]) + (today && m[1] !== String(today).slice(0, 4) ? ", " + m[1] : "");
  }

  /** How far off a date is, in plain words, from `today` (calendar days in Central):
   *  "today", "tomorrow", "in 3 days", "in a week", "in 2 weeks", "in 3 weeks", "in about a
   *  month", "about 3 months", "about a year", "about 2 years". A past date gives "". */
  function fmtRel(iso, today) {
    var days = daysBetween(today, iso);
    if (days == null || days < 0) return "";
    if (days === 0) return "today";
    if (days === 1) return "tomorrow";
    if (days <= 6) return "in " + days + " days";
    if (days <= 13) return "in a week";
    if (days <= 20) return "in 2 weeks";
    if (days <= 29) return "in 3 weeks";
    if (days <= 44) return "in about a month";
    if (days <= 364) {
      var n = Math.floor(days / 30.4);
      return n <= 1 ? "about a month" : "about " + n + " months";
    }
    var y = Math.floor(days / 365);
    return y <= 1 ? "about a year" : "about " + y + " years";
  }

  /** The date a quick-pick chip means, from `today`: "week" = 7 days on, "month" = the same day
   *  next month, "3months" = the same day three months on (a missing day clamps: Jan 31 + a month
   *  = Feb 28). */
  function chipDate(chip, today) {
    if (!bizDateOf(today)) return "";
    if (chip === "week") return addDays(today, 7);
    if (chip === "month") return addMonths(today, 1);
    if (chip === "3months") return addMonths(today, 3);
    return "";
  }

  /** "6 min", "1 min 35 s", "45 s". */
  function fmtDuration(s) {
    var n = Math.max(0, Math.round(Number(s) || 0));
    var m = Math.floor(n / 60), r = n % 60;
    if (!m) return r + " s";
    return r ? m + " min " + r + " s" : m + " min";
  }

  /** A logged entry's length: "7 min" (whole minutes) from a minute up, "40 s" under, "" for none. */
  function fmtMinutes(s) {
    var n = Number(s);
    if (!(n > 0)) return "";
    return n >= 60 ? Math.round(n / 60) + " min" : fmtDuration(n);
  }

  /** Whole weeks left in `today`'s year, today counted, at least 1 (2026-11-04: 58 days, 8 weeks). */
  function weeksLeft(today) {
    var t = ymd(today);
    if (!t) return 1;
    var daysLeft = daysBetween(today, isoOf(t.y, 12, 31)) + 1;
    return Math.max(1, Math.floor(daysLeft / 7));
  }

  /** The pace in words, one source for This Week (week.pace) and Analytics (interactions_vs_target):
   *  {completed, required_to_date, target_total, start?, state?} in. #1013: the pace counts companies
   *  marked Done from the person's start (`start`, "YYYY-MM-DD"; none or January 1 is "this year") against
   *  ten a week. `state` is the server's (ahead | close | behind); an answer without one (Analytics) gets
   *  the same rule: ahead at or above Today's pace, close less than 10% under it, else behind, compared in
   *  whole tenths. dueToday is Today's pace in tenths (12.8) and dueTodayText its words ("12.8", "13" for a
   *  whole number), so the marker never reads as on pace when the words say short. delta is whole companies
   *  over it, rounded down. Returns {pct, target, done, dueToday, dueTodayText, delta, state, word ("Ahead" | "Close" |
   *  "Behind"), short (the word), pill (ok | warn | danger), lead ("2 companies short of Today's pace."),
   *  sentence (lead plus "About 1 extra company a week catches up." when behind, or "Nice work."),
   *  caption ("11 of 35 companies done since Dec 7 · 2 weeks left")}. When the answer's done_before_crm
   *  (#1014) is above 0, `completed` already holds it and the caption says so: "31 of 55 companies done
   *  since Nov 23 · includes 20 done before the CRM · 2 weeks left". */
  function paceWords(pace, today) {
    var p = pace || {};
    var done = Number(p.completed) || 0;
    var target = Number(p.target_total) || 0;
    var req = Number(p.required_to_date) || 0;
    var reqTenths = Math.round(10 * req);
    var pct = target > 0 ? Math.round((100 * done) / target) : 0;
    var delta = target > 0 ? Math.floor((10 * done - reqTenths) / 10) : 0;
    if (delta === 0) delta = 0;
    var state = p.state;
    if (state !== "ahead" && state !== "close" && state !== "behind") {
      state = 10 * done >= reqTenths ? "ahead" : (100 * done > 9 * reqTenths ? "close" : "behind");
    }
    var weeks = weeksLeft(today);
    var gap = reqTenths - 10 * done;                   // tenths short of Today's pace (negative: over it)
    var co = function (n) { return plural(n, "company", "companies"); };
    var lead, more = "";
    if (state === "ahead") {
      var over = Math.floor(-gap / 10);
      if (over >= 1) { lead = co(over) + " more than Today's pace."; more = "Nice work."; }
      else lead = "Right on Today's pace.";
    } else {
      var short = Math.max(1, Math.ceil(gap / 10));
      lead = co(short) + " short of Today's pace.";
      if (state === "behind") {
        more = "About " + plural(Math.ceil(short / weeks), "extra company", "extra companies") + " a week catches up.";
      }
    }
    var word = state === "ahead" ? "Ahead" : (state === "close" ? "Close" : "Behind");
    var before = typeof p.done_before_crm === "number" && p.done_before_crm > 0 && Math.floor(p.done_before_crm) === p.done_before_crm
      ? p.done_before_crm : 0;
    var start = /^\d{4}-\d{2}-\d{2}$/.test(String(p.start || "")) ? String(p.start) : "";
    var when = !start || start.slice(5) === "01-01" ? "this year"
      : (today && start > String(today).slice(0, 10) ? "from " : "since ") + fmtBizDate(start, "monthday");
    return {
      pct: pct, target: target, done: done, dueToday: reqTenths / 10,
      dueTodayText: reqTenths % 10 === 0 ? String(reqTenths / 10) : (reqTenths / 10).toFixed(1),
      delta: delta, state: state,
      word: word, short: word, pill: state === "ahead" ? "ok" : (state === "close" ? "warn" : "danger"),
      lead: lead, sentence: more ? lead + " " + more : lead,
      caption: done + " of " + target + " " + (target === 1 ? "company" : "companies") + " done " + when +
        (before ? " · includes " + before + " done before the CRM" : "") + " · " + plural(weeks, "week") + " left",
    };
  }

  /** A pill: kind ok | warn | info | neutral | ai | outline, plain text, an optional 14 px glyph. */
  function pill(kind, text, glyph) {
    var ico = glyph ? icon(glyph, 14) : "";
    return '<span class="pill pill-' + kind + '">' + ico + esc(text) + "</span>";
  }

  /** The ONE status pill a person shows, most important first: Key account > Maintenance > none ("").
   *  `reasons` is a task's reasons list; `pinned` (a due maintenance task) drops only the neutral
   *  Maintenance pill. Never "Possible duplicate" or "Needs confirming", anywhere (Hanz, 2026-12-02):
   *  the flag is a notice on the contact page, and confirming is its "Still the right person?" switch. */
  function statusPill(contact, reasons, pinned) {
    var c = contact || {};
    var rs = reasons || [];
    var key = c.importance === 3 || rs.some(function (r) { return /^key account/i.test(String(r)); });
    if (key) return pill("info", "Key account");
    // A pinned maintenance task already wears "Maintenance · due": the neutral pill would repeat it.
    if (c.category === "maintenance" && !pinned) return pill("neutral", "Maintenance");
    return "";
  }

  /** The kind of a weekly task as a pill: "Follow-up" or "New" (outline), or "Maintenance \u00b7 due"
   *  (warn: a pinned maintenance follow-up, which says why it is on the list, so the neutral
   *  "Maintenance" status pill is not shown next to it). */
  function kindPill(task) {
    var k = task && task.kind;
    // Green: maintenance accounts are told apart from BD by colour (Hanz, 2026-12-02).
    if (k === "maintenance") return pill("ok", "Maintenance \u00b7 due");
    if (k !== "new" && k !== "followup") return "";
    return pill("outline", k === "new" ? "New" : "Follow-up");
  }

  /** The first "why this one" reason, without its trailing period; "" when none. It skips "Key account"
   *  (the status pill says it) and "Needs confirming: ...": no pill says that one any more, and the skip
   *  keeps it off This Week's reason line too (Hanz, 2026-12-02), so it is not dead code. It skips the
   *  old star reason too: a row built before #1010 (2026-12-15) may still hold it, and accounts have no
   *  star now, so the page ignores it until those rows age out. */
  function firstReason(task) {
    var rs = (task && task.reasons) || (task && task.reason ? [task.reason] : []);
    for (var i = 0; i < rs.length; i++) {
      var r = String(rs[i] || "").trim();
      if (!r || /^key account/i.test(r) || /^needs confirming/i.test(r) || /^starred\s+account\b/i.test(r)) continue;
      return r.replace(/\.+$/, "");
    }
    return "";
  }

  /** The full tel: link for a contact or a phone string ("tel:+18165550110"); "" without one. */
  function telHref(who) {
    var phone = who && typeof who === "object" ? (who.phone_e164 || who.phone) : who;
    if (!phone) return "";
    var n = e164(phone) || String(phone).replace(/[^\d+]/g, "");
    return n ? "tel:" + n : "";
  }

  /** localStorage / sessionStorage as JSON, never throwing: a blocked store reads null. */
  var store = {
    get: function (key, opts) {
      try {
        var s = opts && opts.session ? window.sessionStorage : window.localStorage;
        var v = s.getItem(key);
        return v == null ? null : JSON.parse(v);
      } catch (e) { return null; }
    },
    set: function (key, value, opts) {
      try {
        var s = opts && opts.session ? window.sessionStorage : window.localStorage;
        s.setItem(key, JSON.stringify(value));
        return true;
      } catch (e) { return false; }
    },
    del: function (key, opts) {
      try {
        var s = opts && opts.session ? window.sessionStorage : window.localStorage;
        s.removeItem(key);
      } catch (e) { /* nothing stored, nothing to remove */ }
    },
  };

  // ── overlays: sheet (phone bottom sheet / desktop right drawer), dialog, menu ──────────────
  var FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), ' +
    'select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
  var openSheets = [];

  function reducedMotion() {
    return !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  }
  function focusables(el) {
    return Array.prototype.filter.call(el.querySelectorAll(FOCUSABLE), function (n) {
      return n.offsetParent !== null || n === document.activeElement;
    });
  }

  /** Open `el` (a .sheet or a .dialog, appended to <body> if it is not in the page) as a modal:
   *  a scrim, the rest of the page inert, focus kept inside, Escape and a scrim click close it
   *  (reason "escape" / "scrim"), the page does not scroll behind it, focus goes back to the
   *  opener on close, and on a phone the pinned .sheet-bar stays above the keyboard.
   *  opts: {onClose(reason), initialFocus (an element or a selector), label, returnFocus (a
   *  function giving the element to focus on close when the opener has left the page, as when a
   *  save redrew the list behind the sheet)}.
   *  A .sheet that also has .sheet-pop opens as a centred pop-up from 768px up (bd.css), and as
   *  the usual bottom sheet on a phone.
   *  On a phone, opening one clears the toasts, which would cover its buttons. */
  function sheetOpen(el, opts) {
    var o = opts || {};
    if (!el || el._bdSheet) return;
    hideTip();                          // words from the control that opened it would cover the dialog
    var doc = document;
    if (!el.parentNode) doc.body.appendChild(el);
    var scrim = doc.createElement("div");
    scrim.className = "scrim" + (el.classList.contains("dialog") ? " scrim-dialog" : "");
    scrim.setAttribute("aria-hidden", "true");
    doc.body.insertBefore(scrim, el);
    el.setAttribute("role", el.getAttribute("role") || "dialog");
    el.setAttribute("aria-modal", "true");
    if (o.label) el.setAttribute("aria-label", o.label);
    el.hidden = false;

    var inerted = [];
    Array.prototype.forEach.call(doc.body.children, function (c) {
      if (c === el || c === scrim || c.id === "bd-toasts" || c.id === "bd-live" || c.id === "bd-alert" ||
          c.tagName === "SCRIPT" || c.hasAttribute("inert")) return;
      c.setAttribute("inert", "");
      inerted.push(c);
    });
    doc.body.classList.add("bd-locked");
    if (window.matchMedia && window.matchMedia("(max-width: 767px)").matches) clearToasts();

    var state = { scrim: scrim, inerted: inerted, opener: doc.activeElement, opts: o };
    state.onKey = function (e) {
      if (openSheets[openSheets.length - 1] !== el) return;
      if (e.key === "Escape") { e.preventDefault(); sheetClose(el, "escape"); return; }
      if (e.key !== "Tab") return;
      var f = focusables(el);
      if (!f.length) { e.preventDefault(); return; }
      var first = f[0], last = f[f.length - 1], at = doc.activeElement;
      if (e.shiftKey && (at === first || !el.contains(at))) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && (at === last || !el.contains(at))) { e.preventDefault(); first.focus(); }
    };
    state.onScrim = function () { sheetClose(el, "scrim"); };
    state.onViewport = function () {
      var vv = window.visualViewport;
      if (!vv || !el.classList.contains("sheet")) return;
      // A centred pop-up has no bottom edge to lift: setting one would squash it.
      if (el.classList.contains("sheet-pop") && window.matchMedia("(min-width: 768px)").matches) return;
      var kb = Math.max(0, window.innerHeight - (vv.height + vv.offsetTop));
      el.style.bottom = kb ? kb + "px" : "";
    };
    doc.addEventListener("keydown", state.onKey);
    scrim.addEventListener("click", state.onScrim);
    if (window.visualViewport) window.visualViewport.addEventListener("resize", state.onViewport);
    el._bdSheet = state;
    openSheets.push(el);

    var target = typeof o.initialFocus === "string" ? el.querySelector(o.initialFocus) : o.initialFocus;
    if (!target) target = focusables(el)[0] || el;
    if (target === el && !el.hasAttribute("tabindex")) el.setAttribute("tabindex", "-1");
    var focusIn = function () {
      try { target.focus({ preventScroll: true }); } catch (e) { target.focus(); }
    };
    // The sheet is visibility: hidden until .is-open lands (two frames later, for the slide-in),
    // and a hidden field cannot take focus: try now, then again once it shows, unless focus is
    // already inside it.
    var show = function () {
      scrim.classList.add("is-open");
      el.classList.add("is-open");
      if (el._bdSheet === state && !el.contains(doc.activeElement)) focusIn();
    };
    focusIn();
    if (reducedMotion()) {
      show();
      // Belt and braces: if the switch to visible has not landed yet, try once more next frame.
      requestAnimationFrame(function () { if (el._bdSheet === state && !el.contains(doc.activeElement)) focusIn(); });
    }
    else requestAnimationFrame(function () { requestAnimationFrame(show); });
  }

  /** Close a sheet or dialog opened with sheetOpen; `reason` reaches its onClose. */
  function sheetClose(el, reason) {
    var s = el && el._bdSheet;
    if (!s) return;
    el._bdSheet = null;
    openSheets = openSheets.filter(function (x) { return x !== el; });
    document.removeEventListener("keydown", s.onKey);
    if (window.visualViewport) window.visualViewport.removeEventListener("resize", s.onViewport);
    s.inerted.forEach(function (c) { c.removeAttribute("inert"); });
    if (!openSheets.length) document.body.classList.remove("bd-locked");
    el.classList.remove("is-open");
    s.scrim.classList.remove("is-open");
    var gone = function () {
      if (s.scrim.parentNode) s.scrim.parentNode.removeChild(s.scrim);
      if (!el._bdSheet) { el.hidden = true; el.style.bottom = ""; }
    };
    if (reducedMotion()) gone(); else setTimeout(gone, 200);
    var back = s.opener && s.opener.focus && document.contains(s.opener) ? s.opener : null;
    if (!back && typeof s.opts.returnFocus === "function") {
      var r = s.opts.returnFocus();
      back = r && r.focus && document.contains(r) ? r : null;
    }
    if (back) {
      try { back.focus({ preventScroll: true }); } catch (e) { back.focus(); }
    }
    if (typeof s.opts.onClose === "function") s.opts.onClose(reason || "close");
  }

  /** A centred confirm box (a bottom sheet on a phone). Resolves true for `yes`, false for `no`,
   *  Escape or a scrim click. {title, text, yes ("Yes"), no ("Cancel"), danger (red yes),
   *  field: {label, placeholder, maxlength} (one optional line of text: `yes` then resolves with
   *  what was typed, or true when it was left empty)}. */
  function dialog(opts) {
    var o = opts || {};
    return new Promise(function (resolve) {
      var el = document.createElement("div");
      el.className = "dialog";
      el.setAttribute("role", "alertdialog");
      var tid = "bd-dialog-" + Date.now();
      el.setAttribute("aria-labelledby", tid);
      var fid = tid + "-f";
      el.innerHTML = '<h2 class="dialog-title" id="' + tid + '">' + esc(o.title || "Are you sure?") + "</h2>" +
        (o.text ? '<p class="dialog-text">' + esc(o.text) + "</p>" : "") +
        (o.field ? '<div class="field dialog-field"><label for="' + fid + '">' + esc(o.field.label || "") + "</label>" +
          '<input class="input" type="text" id="' + fid + '" autocomplete="off"' +
          (o.field.maxlength ? ' maxlength="' + esc(o.field.maxlength) + '"' : "") +
          (o.field.placeholder ? ' placeholder="' + esc(o.field.placeholder) + '"' : "") + " /></div>" : "") +
        '<div class="dialog-actions">' +
        '<button type="button" class="btn" data-act="no">' + esc(o.no || "Cancel") + "</button>" +
        '<button type="button" class="btn ' + (o.danger ? "btn-danger-fill" : "btn-primary") + '" data-act="yes">' +
        esc(o.yes || "Yes") + "</button></div>";
      var answer = false;
      var input = o.field ? el.querySelector("#" + fid) : null;
      if (input) {
        input.addEventListener("keydown", function (e) {
          if (e.key !== "Enter") return;
          e.preventDefault();
          answer = true;
          sheetClose(el, "yes");
        });
      }
      el.addEventListener("click", function (e) {
        var b = e.target.closest && e.target.closest("[data-act]");
        if (!b) return;
        answer = b.getAttribute("data-act") === "yes";
        sheetClose(el, answer ? "yes" : "no");
      });
      sheetOpen(el, {
        initialFocus: input || '[data-act="no"]',
        onClose: function () {
          setTimeout(function () { if (el.parentNode) el.parentNode.removeChild(el); }, 220);
          resolve(answer && input ? (input.value.trim() || true) : answer);
        },
      });
    });
  }

  // ── Custom cadence (#1107, spec #1106): when a company comes back on This Week ─────────────────
  /** The Custom cadence choices, in the order the picker shows them (bd/return_weeks.py CHOICES). */
  var CADENCE_CHOICES = [
    { key: "1_week", label: "1 week" }, { key: "2_weeks", label: "2 weeks" },
    { key: "1_month", label: "1 month" }, { key: "3_months", label: "3 months" },
  ];

  /** The Monday a Custom cadence choice means: the server's own rule (bd/return_weeks.py parse), for the
   *  picker's "Week of" words. Weeks count from the row's week (`rowWeek`, a Monday), months from
   *  `today`, kept as that week's Monday; a picked day is kept as its week's Monday. "" when it cannot tell. */
  function cadenceWeek(choice, rowWeek, today) {
    if (choice === "1_week" || choice === "2_weeks") {
      return bizDateOf(rowWeek) ? addDays(rowWeek, choice === "1_week" ? 7 : 14) : "";
    }
    if (choice === "1_month" || choice === "3_months") {
      return bizDateOf(today) ? bizWeekStart(addMonths(today, choice === "1_month" ? 1 : 3)) : "";
    }
    return bizDateOf(choice) ? bizWeekStart(choice) : "";
  }

  /** "Back the week of Dec 28": the words a row taken off with Custom cadence reads, and the toast. */
  function backWords(week, today) {
    return "Back the week of " + fmtMonthDay(week, today);
  }

  /** "Back on This Week the week of Jan 11" (#1108): a return week where RJ looks for a company (the contact
   *  page's line, the Contacts list's flag, the Done tab's comes-back line). */
  function backOnWords(week, today) {
    return "Back on This Week the week of " + fmtMonthDay(week, today);
  }

  /** What a set or Change of a return week did (#1108, PUT .../accounts/{id}/return-week's answer `r`), for
   *  company `co`: "<co> is off this week's list." first when it took a row off (`taken_off`, a Change too),
   *  then the week it comes back, or, when that week's list was already built, whether the row went on it. */
  function returnWeekWords(co, r, today) {
    var off = r && r.taken_off && r.taken_off.length ? co + " is off this week's list. " : "";
    if (r && r.return_week) {
      return off + (off ? "It comes" : co + " comes") + " back on This Week the week of " +
        fmtMonthDay(r.return_week.week_start, today) + ".";
    }
    return off + co + (r && r.placed ? " is on that week's list now." : " is already on that week's list.");
  }

  /** The Custom cadence picker (#1107): 1 week, 2 weeks, 1 month, 3 months, or a picked date, named for the
   *  company. A centred pop-up from 768px up, a bottom sheet on a phone (.sheet-pop's own rule, here on a
   *  .dialog). Every choice is a button, so Tab and Enter work it; Escape or Cancel close it. opts:
   *  {company (its name), rowWeek (the row's week, its Monday), today (Central), text (#1108: the words under
   *  the title, for a choice that takes no row off: the contact page with no open row, Change)}. Resolves
   *  {return_week: "1_week" | "2_weeks" | "1_month" | "3_months" | "YYYY-MM-DD", week: the Monday it means}
   *  or null. A picked day in the row's week or earlier, or more than a year from today, is refused here
   *  with the server's own words, before anything is sent. */
  function customCadence(opts) {
    var o = opts || {};
    var co = o.company || "this company";
    var today = o.today || bizToday();
    var rowWeek = bizDateOf(o.rowWeek) ? o.rowWeek : bizWeekStart(today);
    var first = addDays(rowWeek, 7);
    var last = addMonths(today, 12);
    return new Promise(function (resolve) {
      var el = document.createElement("div");
      el.className = "dialog cc-dialog";
      var tid = "bd-cc-" + Date.now(), did = tid + "-d", fid = tid + "-f", hid = tid + "-h", eid = tid + "-e";
      el.setAttribute("aria-labelledby", tid);
      el.setAttribute("aria-describedby", did);
      el.innerHTML = '<h2 class="dialog-title" id="' + tid + '">' + esc("Custom cadence for " + co) + "</h2>" +
        '<p class="dialog-text" id="' + did + '">' + esc(o.text || ("When should " + co + " come back on This Week? It comes off this week's list now. It does not count as done.")) + "</p>" +
        '<div class="cc-choices" role="group" aria-labelledby="' + tid + '">' +
        CADENCE_CHOICES.map(function (c) {
          var wk = cadenceWeek(c.key, rowWeek, today);
          var when = wk ? "Week of " + fmtMonthDay(wk, today) : "";
          return '<button type="button" class="btn cc-choice" data-cc="' + esc(c.key) + '" aria-label="' +
            esc(c.label + ": " + co + " back" + (wk ? " the week of " + fmtMonthDay(wk, today) : "")) + '">' +
            '<span class="cc-word">' + esc(c.label) + "</span>" +
            (when ? '<span class="cc-when">' + esc(when) + "</span>" : "") + "</button>";
        }).join("") + "</div>" +
        '<div class="field dialog-field"><label for="' + fid + '">Or pick a date</label>' +
        '<div class="cc-date"><input class="input" type="date" id="' + fid + '" min="' + esc(first) + '" max="' + esc(last) +
        '" aria-describedby="' + hid + " " + eid + '" />' +
        '<button type="button" class="btn btn-primary" data-act="date" aria-label="' + esc("Use this date for " + co) + '">Use this date</button></div>' +
        '<p class="cc-hint" id="' + hid + '">Any day works: it counts as that Monday-to-Sunday week.</p>' +
        '<p class="cc-err" id="' + eid + '" role="alert" hidden></p></div>' +
        '<div class="dialog-actions"><button type="button" class="btn" data-act="no">Cancel</button></div>';
      var input = el.querySelector("#" + fid);
      var err = el.querySelector("#" + eid);
      var answer = null;
      var refuse = function (words) {
        err.textContent = words;
        err.hidden = false;
        input.setAttribute("aria-invalid", "true");
        input.focus();
      };
      var useDate = function () {
        var v = input.value;
        if (!/^\d{4}-\d{2}-\d{2}$/.test(v)) return refuse("Pick a date first.");
        if (bizWeekStart(v) <= rowWeek) return refuse("Pick a day after this row's week.");
        if (v > last) return refuse("Pick a day within a year from today.");
        answer = { return_week: v, week: bizWeekStart(v) };
        sheetClose(el, "date");
      };
      input.addEventListener("input", function () { err.hidden = true; input.removeAttribute("aria-invalid"); });
      input.addEventListener("keydown", function (e) {
        if (e.key !== "Enter") return;
        e.preventDefault();
        useDate();
      });
      el.addEventListener("click", function (e) {
        var b = e.target.closest && e.target.closest("button");
        if (!b || !el.contains(b)) return;
        var key = b.getAttribute("data-cc");
        if (key) {
          answer = { return_week: key, week: cadenceWeek(key, rowWeek, today) };
          sheetClose(el, "choice");
          return;
        }
        if (b.getAttribute("data-act") === "date") return useDate();
        if (b.getAttribute("data-act") === "no") sheetClose(el, "no");
      });
      sheetOpen(el, {
        initialFocus: ".cc-choice",
        onClose: function () {
          setTimeout(function () { if (el.parentNode) el.parentNode.removeChild(el); }, 220);
          resolve(answer);
        },
      });
    });
  }

  // ── delete a contact for good (#853): the Contacts list's trash icon, the contact page's button ──
  /** Where the contact page leaves the name it deleted (sessionStorage), for the Contacts page's one
   *  toast when it lands there. */
  var CONTACT_DELETED_KEY = "bd_contact_deleted";

  /** May the signed-in person delete `contact` for good? /api/bd/me's `can` and `user` (`me`), and the
   *  contact's owner: can.delete_contact, and then an admin on anyone, anyone else only on the people
   *  they own. The route's own rule (bd/auth.py may_delete_contact), so a page shows the control
   *  exactly when the delete would work. */
  function mayDeleteContact(can, me, contact) {
    if (!can || can.delete_contact !== true || !contact) return false;
    if (can.admin === true) return true;
    var owner = contact.owner;
    return !!(owner && owner.id != null && me && owner.id === me.id);
  }

  /** Asks before a delete for good. Resolves true for Delete for good, false for Cancel. */
  function confirmDeleteContact(name) {
    return dialog({ title: "Delete " + name + " for good?",
      text: "Their calls, notes and call transcripts are erased too. This can't be undone.",
      yes: "Delete for good", no: "Cancel", danger: true });
  }

  /** Delete contact `contactId` for good (DELETE /api/bd/contacts/{id}), the one call This Week, Contacts
   *  and the contact page make: resolves {ok} once they are gone, also when somebody else deleted them
   *  first (a 404: {ok, gone_already}); rejects with any other error. */
  function deleteContact(contactId) {
    var Api = window.BDApi;
    return Api.del(Api.path("contacts", contactId)).then(null, function (e) {
      if (e && e.status === 404) return { ok: true, gone_already: true };
      throw e;
    });
  }

  // ── delete a BD account and everyone at it for good (#904): This Week's row menu ──────────────
  /** May the signed-in person delete an account and its people? /api/bd/me's `can` and `user` (`me`),
   *  and the account's owner (`owner`, a UserRef: the WeekRow's account_owner): can.delete_company, and
   *  then an admin on any account, anyone else only on an account they own. The route's own rule
   *  (bd/auth.py may_delete_company), so the menu offers it exactly when the delete would work. */
  function mayDeleteCompany(can, me, owner) {
    if (!can || can.delete_company !== true) return false;
    if (can.admin === true) return true;
    return !!(owner && owner.id != null && me && owner.id === me.id);
  }

  // ── archive a company (#1017, GLOSSARY.md "Archived account") ─────────────────────────────────────
  /** May the signed-in person archive or restore an account? /api/bd/me's `can` and `user` (`me`), and the
   *  account's owner (`owner`, a UserRef): can.archive_company, and then an admin on any account, anyone
   *  else only on an account they own. The route's own rule (bd/auth.py may_archive_company). */
  function mayArchiveCompany(can, me, owner) {
    if (!can || can.archive_company !== true) return false;
    if (can.admin === true) return true;
    return !!(owner && owner.id != null && me && owner.id === me.id);
  }

  /** The confirm before an archive: "Archive Bluestem Logistics?" and "3 people. They leave every list
   *  until you restore the company." */
  function archiveConfirm(name, people) {
    return { title: "Archive " + name + "?",
      text: plural(Number(people) || 0, "person", "people") + ". They leave every list until you restore the company." };
  }

  /** "Bluestem Logistics is archived, by Avery Quill on Dec 15, 2026. Why: closed for winter." `a` carries
   *  archived_at, archived_by (UserRef or null) and archive_reason (or null): who, when, why. */
  function archivedWords(name, a) {
    a = a || {};
    var by = a.archived_by && a.archived_by.name;
    var when = a.archived_at ? fmtBizDate(a.archived_at) : "";
    var out = name + " is archived" + (by ? ", by " + by : "") + (when ? (by ? " on " : ", on ") + when : "") + ".";
    var why = String(a.archive_reason || "").trim();
    return out + (why ? " Why: " + why + (/[.!?]$/.test(why) ? "" : ".") : "");
  }

  /** Archive or restore account `id` (POST /api/bd/contacts/accounts/{id}/archive, body {archived, reason?}):
   *  the one call the contact page and the Contacts page's Archived tab make. */
  function archiveCompany(id, body) {
    var Api = window.BDApi;
    return Api.post(Api.path("contacts", "accounts", id, "archive"), body || {});
  }

  /** "A", "A and B", "A, B and C"; blanks are left out. The one list-of-names helper (the recorder chip's
   *  computer names use it too). */
  function andList(names) {
    var n = (names || []).filter(Boolean);
    if (n.length < 2) return n.join("");
    return n.slice(0, -1).join(", ") + " and " + n[n.length - 1];
  }

  /** The words of the dialog before an account's delete: it names the account, every person at it
   *  ("Delete Accent Controls and 1 person: Scott Miller?") and any account merged into it, which goes
   *  too. `names` and `merged` are GET .../people's people's and merged accounts' names. */
  function companyDeleteWords(company, names, merged) {
    var n = (names || []).length, m = (merged || []).filter(Boolean);
    return {
      title: "Delete " + company + (n ? " and " + plural(n, "person", "people") + ": " + andList(names) : "") + "?",
      text: (m.length ? andList(m) + (m.length === 1 ? " was merged into it and goes too. " : " were merged into it and go too. ") : "") +
        (n ? "Their history goes too. " : "") + "This can't be undone.",
      yes: "Delete for good",
    };
  }

  /** Asks before an account's delete. Resolves true for Delete for good, false for Cancel. */
  function confirmDeleteCompany(company, names, merged) {
    var w = companyDeleteWords(company, names, merged);
    return dialog({ title: w.title, text: w.text, yes: w.yes, no: "Cancel", danger: true });
  }

  /** Who an account's delete would take (GET /api/bd/contacts/accounts/{id}/people): resolves
   *  {company, merged: [CompanyRef], people: [{id, name}], check}. */
  function companyPeople(companyId) {
    var Api = window.BDApi;
    return Api.get(Api.path("contacts", "accounts", companyId, "people"));
  }

  /** Delete account `companyId` and exactly whom `asked` (companyPeople's answer, what the dialog named)
   *  holds: DELETE /api/bd/contacts/accounts/{id}?people=N&check=C. The server refuses, changing
   *  nothing, when anyone was added, taken off or swapped since. */
  function deleteCompany(companyId, asked) {
    var Api = window.BDApi;
    return Api.del(Api.path("contacts", "accounts", companyId) + "?people=" + encodeURIComponent((asked.people || []).length) +
      "&check=" + encodeURIComponent(asked.check || ""));
  }

  var openMenu = null;

  /** An href a menu item may carry: a same-site path ("/bd/...": one leading slash, not two, and no
   *  backslash, which a browser reads as a slash), or a mailto: or tel: link. Anything else (a
   *  javascript: or data: URL, another site) is "" and the item is drawn as a button. */
  function safeHref(href) {
    var h = String(href == null ? "" : href).trim();
    if (/[\u0000-\u001f\u007f\\]/.test(h)) return "";
    if (/^\/(?!\/)/.test(h)) return h;
    if (/^(mailto|tel):\S/i.test(h)) return h;
    return "";
  }

  /** A Gmail new-email window addressed to one person, opened in a new tab (Hanz, 2026-12-09: "we all
   *  use google workspace"). It replaces a mailto: link, which opens whatever email app the computer
   *  is set to (Outlook on Hanz's PC). Only the address goes in: anything after a "?" in a stored
   *  email is dropped, so a hidden copy or a written body never reaches the window. `from`, the
   *  signed-in person's email, opens it in that Google account when the browser holds several.
   *  "" when there is no usable address. */
  function gmailComposeHref(email, from) {
    var to = String(email == null ? "" : email).split("?")[0].trim();
    if (!to || to.indexOf("@") < 1 || /[\s\u0000-\u001f\u007f<>"'\u005c]/.test(to)) return "";
    var href = "https://mail.google.com/mail/?view=cm&fs=1&to=" + encodeURIComponent(to);
    var who = String(from == null ? "" : from).trim();
    if (who.indexOf("@") > 0 && !/[\s\u0000-\u001f\u007f]/.test(who)) href += "&authuser=" + encodeURIComponent(who);
    return href;
  }

  /** A /bd/ page's address ending in one id, with anything after it ("/bd/contact.html?id=", 21,
   *  "&from=week"), through safeHref: "" when the start is not a same-site path. */
  function pageHref(start, id, rest) { return safeHref(start + encodeURIComponent(id) + (rest || "")); }

  // ── what the BD page scripts share (#808: one copy, not one per page) ─────────────────────────
  /** The pick lists and the maintenance number a page offers when GET /api/bd/settings did not
   *  answer: bd/appsettings.py's defaults (test_bd_shared_helpers_js keeps the two the same). */
  var SETTING_FALLBACK = {
    lead_sources: ["Current Account", "DSBC Sales", "Website Lead", "Other/Misc", "Proposal"],
    industries: ["Manufacturing", "Other", "Food Processing", "GC", "Life Science", "Restaurant", "Education", "Warehouse", "Retail", "Healthcare"],
    stages: ["Meeting Set", "Met", "Proposal", "Won"],
    account_types: ["Utility", "Manufacturing", "Pharma", "GC"],
    default_frequency: { maintenance: 3 },
  };

  /** One setting from GET /api/bd/settings' answer, or the fallback when it is missing or empty. */
  function setting(settings, key) {
    var v = settings ? settings[key] : null;
    if (key === "default_frequency") return v && v.maintenance ? v : SETTING_FALLBACK[key];
    return v && v.length ? v : SETTING_FALLBACK[key];
  }

  /** What a failed BDApi call says: its first field's sentence, else its message. */
  function errText(e) {
    var f = e && e.fields;
    if (f) { var k = Object.keys(f)[0]; if (k && f[k]) return f[k]; }
    return (e && e.message) || "Something went wrong.";
  }

  /** A part of a page that did not load (#809): the server's reason and Try again, a data-retry
   *  button the page answers with one click handler on `el`, so a redraw never leaves a dead button.
   *  `el` is no longer busy. */
  function errorBox(el, e) {
    if (!el) return;
    el.setAttribute("aria-busy", "false");
    el.innerHTML = '<div class="error-box" role="alert"><p>' + esc(errText(e)) + "</p>" +
      '<button type="button" class="btn" data-retry>Try again</button></div>';
  }

  /** A sentence in place of a page's content (#809: a refused /api/bd/me, or a BD role with no part
   *  of the page), as an info panel with the words set as text. `cls` is the page's own class for
   *  the panel. `el` is no longer busy. */
  function note(el, words, cls) {
    if (!el) return;
    el.setAttribute("aria-busy", "false");
    el.innerHTML = '<div class="panel-info' + (cls ? " " + esc(cls) : "") + '" role="status">' + icon("info", 18) +
      "<span>" + esc(words) + "</span></div>";
  }

  /** A button waiting on the server: disabled, .is-busy and aria-busy while `on`. */
  function setBusy(btn, on) {
    if (!btn) return;
    btn.disabled = on;
    btn.classList.toggle("is-busy", on);
    if (on) btn.setAttribute("aria-busy", "true"); else btn.removeAttribute("aria-busy");
  }

  /** The people in a GET /api/bd/users list who hold one of `roles`, each once (by id; a workbook
   *  name with no login is left out), in the list's order. */
  function withRole(users, roles) {
    var seen = {}, out = [];
    (users || []).forEach(function (u) {
      if (u && u.id != null && !seen[u.id] && roles.indexOf(u.role) !== -1) { seen[u.id] = true; out.push(u); }
    });
    return out;
  }

  function closeMenu(focusAnchor) {
    var m = openMenu;
    if (!m) return;
    openMenu = null;
    document.removeEventListener("keydown", m.onKey, true);
    document.removeEventListener("pointerdown", m.onOutside, true);
    window.removeEventListener("resize", m.onResize);
    m.anchor.setAttribute("aria-expanded", "false");
    if (m.el.parentNode) m.el.parentNode.removeChild(m.el);
    if (m.scrim.parentNode) m.scrim.parentNode.removeChild(m.scrim);
    if (focusAnchor && document.contains(m.anchor)) m.anchor.focus();
  }

  /** A small menu for `anchorBtn`, on <body> (outside <main>): items [{act, label, icon, href,
   *  danger, sub}] (`sub`: an optional second, smaller line under the label; `href`: see safeHref). Choosing one dispatches a bubbling "bd-menu" CustomEvent {detail: {act, anchor}}
   *  on the anchor and closes the menu. When the page has redrawn the anchor away while the menu was
   *  open (a background refresh), the event goes to the document instead, still naming the old anchor,
   *  so the choice is not lost: a page that redraws its anchors while a menu can be open (This Week)
   *  listens on the document and matches on detail.anchor; a page that does not (Contacts, the
   *  contact page) may listen on a container. Arrow keys move, Escape closes, an outside click closes.
   *  On a phone it opens as a bottom action sheet. Opening the same anchor again closes it. */
  function menu(anchorBtn, items) {
    var again = openMenu && openMenu.anchor === anchorBtn;
    closeMenu(false);
    if (again || !anchorBtn) return;
    var doc = document;
    var el = doc.createElement("div");
    el.className = "menu";
    el.setAttribute("role", "menu");
    var label = anchorBtn.getAttribute("aria-label") || anchorBtn.textContent || "";
    if (label.trim()) el.setAttribute("aria-label", label.trim());
    el.innerHTML = (items || []).map(function (it) {
      var ico = it.icon ? icon(it.icon, 18) : "";
      var cls = "menu-item" + (it.danger ? " is-danger" : "");
      var inner = ico + (it.sub
        ? '<span class="menu-label"><span>' + esc(it.label) + '</span><span class="menu-sub">' + esc(it.sub) + "</span></span>"
        : "<span>" + esc(it.label) + "</span>");
      var href = safeHref(it.href);
      if (href) {
        return '<a class="' + cls + '" role="menuitem" tabindex="-1" data-act="' + esc(it.act) + '" href="' +
          esc(href) + '">' + inner + "</a>";
      }
      return '<button type="button" class="' + cls + '" role="menuitem" tabindex="-1" data-act="' +
        esc(it.act) + '">' + inner + "</button>";
    }).join("");
    var scrim = doc.createElement("div");
    scrim.className = "menu-scrim";
    scrim.setAttribute("aria-hidden", "true");
    doc.body.appendChild(scrim);
    doc.body.appendChild(el);
    anchorBtn.setAttribute("aria-haspopup", "menu");
    anchorBtn.setAttribute("aria-expanded", "true");

    var place = function () {
      var phone = window.matchMedia && !window.matchMedia("(min-width: 768px)").matches;
      el.classList.toggle("is-sheet", !!phone);
      if (phone) { el.style.top = ""; el.style.left = ""; return; }
      var r = anchorBtn.getBoundingClientRect();
      var w = el.offsetWidth, h = el.offsetHeight;
      var left = Math.min(Math.max(8, r.right - w), window.innerWidth - w - 8);
      var top = r.bottom + 6;
      if (top + h > window.innerHeight - 8 && r.top - h - 6 > 8) top = r.top - h - 6;
      el.style.left = Math.round(left + window.scrollX) + "px";
      el.style.top = Math.round(top + window.scrollY) + "px";
    };
    place();

    var list = function () { return Array.prototype.slice.call(el.querySelectorAll(".menu-item")); };
    var m = {
      el: el, scrim: scrim, anchor: anchorBtn,
      onKey: function (e) {
        var all = list(), i = all.indexOf(doc.activeElement);
        if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeMenu(true); }
        else if (e.key === "ArrowDown") { e.preventDefault(); all[(i + 1) % all.length].focus(); }
        else if (e.key === "ArrowUp") { e.preventDefault(); all[(i - 1 + all.length) % all.length].focus(); }
        else if (e.key === "Home") { e.preventDefault(); all[0].focus(); }
        else if (e.key === "End") { e.preventDefault(); all[all.length - 1].focus(); }
        else if (e.key === "Tab") closeMenu(false);
      },
      onOutside: function (e) {
        if (el.contains(e.target) || anchorBtn.contains(e.target)) return;
        closeMenu(false);
      },
      onResize: function () { closeMenu(false); },
    };
    el.addEventListener("click", function (e) {
      var it = e.target.closest && e.target.closest(".menu-item");
      if (!it) return;
      var act = it.getAttribute("data-act");
      closeMenu(!it.hasAttribute("href"));
      (doc.contains(anchorBtn) ? anchorBtn : doc).dispatchEvent(
        new CustomEvent("bd-menu", { bubbles: true, detail: { act: act, anchor: anchorBtn } }));
    });
    scrim.addEventListener("click", function () { closeMenu(true); });
    doc.addEventListener("keydown", m.onKey, true);
    doc.addEventListener("pointerdown", m.onOutside, true);
    window.addEventListener("resize", m.onResize);
    openMenu = m;
    var first = list()[0];
    if (first) first.focus();
  }

  // ── toasts (#807: moved in from BD's own shell, which the tool's shell replaced) ─────────────
  // The tool's Urgent pop-up (#tw-urgent, auth.js, #971) is the bell's; BD's toasts are the answers
  // to what the person just did ("Done. Nothing logged.", with Undo), so they keep their own stack,
  // #bd-toasts, styled by bd.css and above an open sheet.

  /** The two empty live regions (#bd-live polite, #bd-alert assertive), made on first use and
   *  left in the page, so the next message lands in a region that is already there. */
  function liveRegion(urgent) {
    var id = urgent ? "bd-alert" : "bd-live";
    var region = document.getElementById(id);
    if (!region) {
      region = document.createElement("div");
      region.id = id;
      region.className = "sr-only";
      if (urgent) region.setAttribute("role", "alert");
      else { region.setAttribute("role", "status"); region.setAttribute("aria-live", "polite"); }
      document.body.appendChild(region);
    }
    return region;
  }

  /** Screen-reader words (a toast's, or a change a redraw would not announce; BD.announce): errors
   *  interrupt, everything else waits its turn. One region on <body>, there before the words. */
  function announce(message, urgent) {
    var region = liveRegion(urgent);
    region.textContent = "";
    setTimeout(function () { region.textContent = message; }, 40);
  }

  var MAX_TOASTS = 3;          // a desktop shows at most 3 at once, a phone 2: older ones go first
  var MAX_TOASTS_PHONE = 2;

  /** A short message, bottom right (bottom, full width, on a phone). The text is set as text.
   *  opts: {kind: "ok"|"error"|"info", action: {label, onClick}, ms (default 4000, errors 7000,
   *  0 = stays until closed), onGone(reason)}. The timer pauses while the pointer is over the toast
   *  or focus is inside it. Returns a function that closes it; its .update(message) changes the
   *  text and starts the timer again. */
  /** Dismiss every toast on show (BD.clearToasts): a sheet that opens over them on a phone, or a pop-up
   *  whose buttons they would cover. */
  function clearToasts() {
    var box = document.getElementById("bd-toasts");
    if (!box) return;
    Array.prototype.slice.call(box.children).forEach(function (t) { if (t._bdDismiss) t._bdDismiss("dismissed"); });
  }

  function toast(message, opts) {
    var o = opts || {};
    var doc = document;
    var box = doc.getElementById("bd-toasts");
    if (!box) {
      box = doc.createElement("div");
      box.id = "bd-toasts";
      doc.body.appendChild(box);
    }
    var kind = o.kind === "error" || o.kind === "ok" ? o.kind : "info";
    var glyph = kind === "error" ? "warning" : (kind === "ok" ? "check-circle" : "info");
    var el = doc.createElement("div");
    el.className = "toast toast-" + kind;
    el.innerHTML = '<span class="toast-ico">' + icon(glyph, 18) + '</span><span class="toast-msg"></span>' +
      (o.action ? '<button type="button" class="toast-act"></button>' : "") +
      '<button type="button" class="toast-x" aria-label="Close">' + icon("x", 16) + "</button>";
    var msgEl = el.querySelector(".toast-msg");
    msgEl.textContent = String(message == null ? "" : message);
    announce(msgEl.textContent, kind === "error");

    var wait = o.ms == null ? (kind === "error" ? 7000 : 4000) : o.ms;
    var timer = null, left = wait, startedAt = 0, hover = false, focused = false, closed = false;
    var dismiss = function (reason) {
      if (closed) return;
      closed = true;
      clearTimeout(timer);
      el.classList.add("toast-out");
      el.classList.remove("toast-in");
      setTimeout(function () { if (el.parentNode) el.parentNode.removeChild(el); }, 220);
      if (typeof o.onGone === "function") o.onGone(typeof reason === "string" ? reason : "dismissed");
    };
    var run = function () {
      if (closed || wait <= 0 || timer || hover || focused) return;
      startedAt = Date.now();
      timer = setTimeout(function () { timer = null; dismiss("timeout"); }, left);
    };
    var hold = function () {
      if (!timer) return;
      clearTimeout(timer);
      timer = null;
      left = Math.max(1500, left - (Date.now() - startedAt));
    };
    el.addEventListener("mouseenter", function () { hover = true; hold(); });
    el.addEventListener("mouseleave", function () { hover = false; run(); });
    el.addEventListener("focusin", function () { focused = true; hold(); });
    el.addEventListener("focusout", function (e) {
      if (e.relatedTarget && el.contains(e.relatedTarget)) return;
      focused = false; run();
    });
    if (o.action) {
      var act = el.querySelector(".toast-act");
      act.textContent = o.action.label;
      act.addEventListener("click", function () { dismiss("action"); o.action.onClick(); });
    }
    el.querySelector(".toast-x").addEventListener("click", function () { dismiss("closed"); });
    box.appendChild(el);
    el._bdDismiss = dismiss;
    el._bdHasAction = !!o.action;

    // Cap the stack: drop the oldest plain messages first, then the oldest of the rest.
    var phone = window.matchMedia && !window.matchMedia("(min-width: 768px)").matches;
    var cap = phone ? MAX_TOASTS_PHONE : MAX_TOASTS;
    var live = Array.prototype.filter.call(box.children, function (t) { return !t.classList.contains("toast-out"); });
    while (live.length > cap) {
      var victim = live.filter(function (t) { return !t._bdHasAction && t !== el; })[0] || live[0];
      if (victim === el) break;
      if (victim._bdDismiss) victim._bdDismiss("replaced"); else victim.classList.add("toast-out");
      live = live.filter(function (t) { return t !== victim; });
    }

    requestAnimationFrame(function () { el.classList.add("toast-in"); });
    run();
    var handle = function () { dismiss("dismissed"); };
    handle.update = function (next) {
      if (closed) return;
      msgEl.textContent = String(next == null ? "" : next);
      announce(msgEl.textContent, kind === "error");
      clearTimeout(timer);
      timer = null;
      left = wait;
      run();
    };
    return handle;
  }

  // ── unknown calls and the workbook import (#810: Admin's, shared now that Contacts carries them
  // again; one copy, not one per page) ───────────────────────────────────────────────────────────

  /** A call that matched no contact (GET /api/bd/admin/unmatched-calls) in words: its number
   *  ("913-555-0199" as fmtPhone shows it, a number that is not a US one as sent, or "Unknown number"), when
   *  ("Tue, Nov 3, 4:42 PM", Central), how long ("2 min" from a minute up, or "No talk time") and
   *  which way it went ("Called us" / "We called"). */
  function callWords(u) {
    var c = u || {};
    return {
      phone: fmtPhone(c.from_e164) || "Unknown number",
      when: fmtBizDate(c.occurred_at, "short") + ", " + fmtBizTime(c.occurred_at),
      length: c.duration_s ? Math.max(1, Math.round(c.duration_s / 60)) + " min" : "No talk time",
      way: c.direction === "in" ? "Called us" : "We called",
    };
  }

  /** Asks "Dismiss this call?" and, on yes, dismisses it (POST /api/bd/admin/unmatched-calls/{id}/
   *  dismiss), `btn` busy meanwhile. Resolves true once the server has dismissed it and false when
   *  the person kept it; rejects with the server's error, the button no longer busy. */
  function dismissCall(u, btn) {
    var Api = window.BDApi;
    var w = callWords(u);
    return dialog({
      title: "Dismiss this call?",
      text: "The call from " + w.phone + " on " + w.when + " leaves this list for good. It is not logged on any contact.",
      yes: "Dismiss call",
      danger: true,
    }).then(function (yes) {
      if (!yes) return false;
      setBusy(btn, true);
      return Api.post(Api.path("admin", "unmatched-calls", u.id, "dismiss"), {}).then(function () { return true; },
        function (e) { setBusy(btn, false); throw e; });
    });
  }

  // The Call recorder (#846). A Call click on This Week or the contact page records a call intent
  // (POST /api/bd/contacts/{id}/call-intents) beside the tel: link, which dials as before: the
  // recorder on the person's computer records only after one. The warning "Recorder is off: this call
  // won't be recorded" shows wherever a page put recorderNoteHTML() while the person's recorder has
  // not been seen for about 30 s (GET /api/bd/me/recorder: "off"). A person with no recorder key
  // ("none") is never warned. The state is read when the page starts, every REC_POLL_MS while the tab
  // is shown (so a recorder that stops while the page stays open is warned about before the next Call
  // click, with no reload or focus), when the person comes back to the tab, and from every intent's
  // answer. On a page with the chip the timer runs in every state read, "none" included, so a key made
  // and a recorder set up while the page is open turn the chip green. On a page without it, a person
  // with no key (or whose state was never read) is not asked again on the timer. Nothing here ever
  // stops a call.
  //
  // THE RECORDER CHIP (#852). Every BD page puts a chip in the tool's top bar, left of the bell, for a
  // signed-in person who calls (/api/bd/me `can.send`): "Recorder connected" (green), "Recorder not
  // connected" (red, with "last seen <date, time>" or "never connected") or "Recorder not set up"
  // (grey). Clicking it says what to do (recorderView: the words, a pure function), naming the
  // computer the recorder reported when one is known. It is drawn from the same state as the warning,
  // read the same way (recorderWatch), so a recorder's check-in turns it green with no reload.
  var REC_OFF = "Recorder is off: this call won't be recorded";
  var REC_POLL_MS = 20000;
  var recState = null;
  var recInfo = null;
  var recTimer = null;
  var recWatching = false;
  var recChip = false;          // the chip is up: the timer also runs while the state is "none"

  function recorderShow(rec) {
    if (rec && rec.state) { recState = rec.state; recInfo = rec; }
    Array.prototype.forEach.call(document.querySelectorAll("[data-rec-off]"), function (n) {
      n.hidden = recState !== "off";
    });
    recorderChipShow();
  }

  /** The chip's words for a recorder state ({state, last_seen_at, computer_names}): {cls, label,
   *  sub, sub_short, help}. `sub_short` is `sub` as a phone shows it (no year, no time zone); `help`
   *  is the sentences shown when the chip is clicked. Pure (no DOM, no clock). */
  function recorderView(rec) {
    var r = rec || {};
    var names = (Array.isArray(r.computer_names) ? r.computer_names : []).filter(function (n) {
      return typeof n === "string" && n;
    });
    var where = andList(names);
    if (r.state === "on") {
      return { cls: "is-on", label: "Recorder connected", sub: "", sub_short: "",
        help: ["The Call recorder is running on " + (where || "your PC") +
               ". Calls you start here with a Call button are recorded."] };
    }
    if (r.state === "off" && r.last_seen_at) {
      var when = fmtBizDateTime(r.last_seen_at);
      return { cls: "is-off", label: "Recorder not connected", sub: "last seen " + when,
        sub_short: "last seen " + fmtBizDateTimeShort(r.last_seen_at),
        help: ["Last checked in " + when + (where ? " on " + where : "") + ".",
               "Start it on that PC: double-click Start Call Recorder, or sign out of Windows and back in."] };
    }
    if (r.state === "off") {
      return { cls: "is-off", label: "Recorder not connected", sub: "never connected", sub_short: "never connected",
        help: ["Your recorder has never connected. Install the Call recorder on this PC and paste your " +
               "recorder key into its settings."] };
    }
    return { cls: "is-none", label: "Recorder not set up", sub: "", sub_short: "",
      help: ["You don't have a recorder key yet. Ask the super admin for one, then install the Call recorder on this PC.",
             "Calls still dial and the after-a-call box still opens."] };
  }

  /** The chip and its help, redrawn from the last state read; hidden until one has been read. */
  function recorderChipShow() {
    var btn = document.getElementById("bd-rec-chip");
    var pop = document.getElementById("bd-rec-pop");
    if (!btn || !pop || !recInfo) return;
    var v = recorderView(recInfo);
    btn.className = "bd-rec-chip " + v.cls;
    // The full "last seen" on a wide screen, the short one on a phone (bd.css shows one of the two).
    btn.innerHTML = '<span class="bd-rec-dot" aria-hidden="true"></span><span class="bd-rec-chip-text">' +
      '<span class="bd-rec-chip-label">' + esc(v.label) + "</span>" +
      (v.sub ? '<span class="sr-only">, </span><span class="bd-rec-chip-sub">' + esc(v.sub) + "</span>" +
       '<span class="bd-rec-chip-sub bd-rec-chip-short">' + esc(v.sub_short) + "</span>" : "") + "</span>";
    btn.hidden = false;
    pop.innerHTML = '<p class="bd-rec-pop-title">' + esc(v.label) + "</p>" +
      v.help.map(function (t) { return "<p>" + esc(t) + "</p>"; }).join("");
  }

  function recorderPopOpen(open) {
    var btn = document.getElementById("bd-rec-chip");
    var pop = document.getElementById("bd-rec-pop");
    if (!btn || !pop) return;
    pop.hidden = !open;
    btn.setAttribute("aria-expanded", open ? "true" : "false");
  }

  /** Puts the chip in the tool's top bar, left of the bell (or the wizard header's right side). False
   *  when the page has no top bar. Its help opens on a click and closes on a click anywhere else, a
   *  second click on the chip, or Escape (focus back on the chip). */
  function recorderChipMount() {
    if (document.getElementById("bd-rec")) return true;
    var bar = document.getElementById("tw-topbar") || document.querySelector(".tw-hdr-right");
    if (!bar) return false;
    var wrap = document.createElement("div");
    wrap.className = "bd-rec";
    wrap.id = "bd-rec";
    wrap.innerHTML = '<button type="button" class="bd-rec-chip" id="bd-rec-chip" aria-expanded="false"' +
      ' aria-controls="bd-rec-pop" hidden></button>' +
      '<div class="bd-rec-pop" id="bd-rec-pop" role="dialog" aria-label="Call recorder" hidden></div>';
    var bell = document.getElementById("tw-bell");
    bar.insertBefore(wrap, bell && bell.parentNode === bar ? bell : null);
    var btn = document.getElementById("bd-rec-chip");
    btn.addEventListener("click", function () {
      recorderPopOpen(document.getElementById("bd-rec-pop").hidden);
    });
    document.addEventListener("click", function (e) {
      if (!wrap.contains(e.target)) recorderPopOpen(false);
    });
    document.addEventListener("keydown", function (e) {
      if (e.key !== "Escape" || document.getElementById("bd-rec-pop").hidden) return;
      recorderPopOpen(false);
      btn.focus();
    });
    recorderChipShow();
    return true;
  }

  /** Every BD page: once the tool's shell is up (TWAuth.ready: the top bar is drawn) and /api/bd/me
   *  says this person calls, the chip goes up and the state is watched. Nothing without a document
   *  (node) or the tool's sign-in (a page that is refused never settles TWAuth.ready). */
  function recorderBoot() {
    if (typeof document === "undefined") return;
    var A = window.TWAuth;
    if (!A || !A.ready || typeof A.bdMe !== "function") return;
    Promise.resolve(A.ready).then(function () { return A.bdMe(); }).then(function (res) {
      var me = res && res.body;
      if (!me || !me.ok || !me.can || !me.can.send) return;
      if (!recorderChipMount()) return;              // no top bar, no chip: a page's own warning still watches
      recChip = true;
      if (recWatching) recorderNext();               // a page's own watch may have stopped the timer at "none"
      else recorderWatch();
    }).catch(function () { /* no chip when the shell or /api/bd/me fails */ });
  }

  /** The warning, as markup, shown only while the recorder is off; recorderShow keeps it current. */
  function recorderNoteHTML(extraCls) {
    return '<p class="panel-warn bd-rec-off' + (extraCls ? " " + extraCls : "") + '" data-rec-off role="status"' +
      (recState === "off" ? "" : " hidden") + ">" + icon("warning", 18) + "<span>" + esc(REC_OFF) + "</span></p>";
  }

  function recorderLoad() {
    return window.BDApi.get("/api/bd/me/recorder").then(function (res) { recorderShow(res.recorder); },
      function () { /* no warning when the state cannot be read */ });
  }

  /** The next read, REC_POLL_MS on: only while the tab is shown, and either the person is known to
   *  have a recorder key (a state of on or off has been read) or the chip is up and "none" was read
   *  (the chip is watched while a recorder is being set up). Nothing read yet stops it. */
  function recorderNext() {
    clearTimeout(recTimer);
    recTimer = null;
    if (document.visibilityState === "hidden") return;
    if (recState !== "on" && recState !== "off" && !(recChip && recState === "none")) return;
    recTimer = setTimeout(function () { recorderLoad().then(recorderNext); }, REC_POLL_MS);
  }

  /** Starts reading the state for a person who calls: now, on a timer while the tab is shown, and
   *  each time the tab is shown again (visibilitychange; a window focus that comes with it adds
   *  nothing). A hidden tab stops the timer. Once per page: the chip (recorderBoot) and a page's own
   *  call both start it, and the second call changes nothing. */
  function recorderWatch() {
    if (recWatching) return;
    recWatching = true;
    recorderLoad().then(recorderNext);
    document.addEventListener("visibilitychange", function () {
      if (document.visibilityState === "visible") recorderLoad().then(recorderNext);
      else recorderNext();
    });
  }

  /** A Call click: the intent, sent without waiting (keepalive, so leaving for the phone app does not
   *  drop it). `phone` is the number dialled. A failure is silent: the call itself goes through. */
  function recorderCalled(contactId, phone) {
    if (contactId == null) return;
    var Api = window.BDApi;
    Api.post(Api.path("contacts", contactId, "call-intents"), { phone: phone || null }, { keepalive: true })
      .then(function (res) { recorderShow(res.recorder); }, function () { /* the call still dials */ });
  }

  // Gmail follow-up drafts (GLOSSARY.md "Follow-up email draft"; api-contract.md "Gmail follow-up
  // drafts"). A person who calls (can.send) connects their own Gmail once; the contact page's "Draft
  // follow-up email" asks Claude for the words and saves them in that person's Gmail drafts. The CRM
  // never sends an email. What lives here is what more than one page needs:
  //   * the person's connection (GET /api/bd/gmail), read once per page and shared (gmailStatus), and
  //     told to every page part that shows it with a "bd:gmail" event on the document when it changes;
  //   * Connect (POST /api/bd/gmail/connect): the browser goes to Google's consent page and Google
  //     sends it back to the page it came from, with ?gmail=<result>. gmailTakeReturn reads that once,
  //     takes it off the address and says what happened in plain words (gmailResultWords);
  //   * the account menu: a "Gmail" button in the tool's top bar, left of the recorder chip, while the
  //     person's Gmail is connected. Its menu has "Disconnect Gmail" (POST /api/bd/gmail/disconnect);
  //   * the envelope (gmailComposeClick): with Gmail connected, an Email link opens a blank draft in the
  //     person's own Gmail instead of Gmail's full-page new-email window.
  var GMAIL_EVENT = "bd:gmail";
  var gmailCache = null;        // the one GET /api/bd/gmail of this page: a promise of the status, or null
  var gmailNow = null;          // that status once it has answered, for a click that cannot wait for it
  var gmailReturned;            // undefined until gmailTakeReturn has run; then the result code or null

  /** The person's connection ({available, connected, email, connected_at, message}), read once and
   *  shared; `fresh` reads it again. Resolves null when it could not be read (the page then lets the
   *  server say what is wrong when the person tries). */
  function gmailStatus(fresh) {
    if (!gmailCache || fresh) {
      gmailCache = window.BDApi.get("/api/bd/gmail").then(function (r) { gmailNow = r.gmail || null; return gmailNow; },
        function () { gmailCache = null; return null; });
    }
    return gmailCache;
  }

  /** A new status from an answer (Disconnect's, a refused save's re-read): kept, and told to the page. */
  function gmailSet(status) {
    gmailNow = status || null;
    gmailCache = Promise.resolve(gmailNow);
    try { document.dispatchEvent(new CustomEvent(GMAIL_EVENT, { detail: status || null })); } catch (e) { /* no DOM */ }
    return status || null;
  }

  /** Google's consent page for this person, then back to `returnTo` (a /bd/ page of this site). Only a
   *  Google address is followed. Rejects with the server's words (a 409 when the feature is off). */
  function gmailConnect(returnTo) {
    return window.BDApi.post("/api/bd/gmail/connect", { return_to: returnTo || "/bd/" }).then(function (r) {
      var url = String(r && r.url || "");
      if (!/^https:\/\/accounts\.google\.com\//.test(url)) throw { message: "Google's sign-in page could not be opened. Try again." };
      window.location.assign(url);
      return url;
    });
  }

  /** A draft's "Open in Gmail" address as the server answered it (gmail_url), or "" when it is not a
   *  page of Gmail itself, so a bad answer can never send the new tab anywhere else. */
  function gmailDraftUrl(url) {
    var u = String(url == null ? "" : url);
    return /^https:\/\/mail\.google\.com\/mail\//.test(u) && !/[\s\u0000-\u001f\u007f]/.test(u) ? u : "";
  }

  /** The envelope's click (Hanz, 2026-12-09: "Why is it not in my gmail its only the draft"). Its link
   *  is Gmail's full-page new-email window, which is not the person's own Gmail. With their Gmail
   *  connected, a plain left click instead saves a blank draft To the contact (POST
   *  /api/bd/contacts/{id}/gmail-compose) and opens it in their normal Gmail, as the AI draft's Open in
   *  Gmail does. The new tab is opened HERE, in the click, so no pop-up blocker stops it, and is sent on
   *  once the server answers; on any failure it goes to the link's own window, so the person always gets
   *  one, and a 409 (not connected, the connection ended) reads the status again for the page. The one
   *  exception is the server refusing the ADDRESS (fields.to: none, not a plain address, or "Confirm the
   *  email first" for an Unconfirmed email, settled question 8 on #1064), or the COMPANY (fields.company,
   *  "Restore <Company> first.", #1019: it was archived since): the page was drawn before that changed, so
   *  going to the link's window would write To the very person the server refused.
   *  Then the tab is closed, the refusal is a toast, and `onRefused` (the page's, optional) reads the
   *  contact again. Not connected (or not known yet), a middle or modified click, or a blocked pop-up:
   *  false, and the link opens as it always has. True when it took the click. */
  function gmailComposeClick(e, link, contactId, onRefused) {
    if (!e || e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return false;
    if (!gmailNow || gmailNow.connected !== true || !link || !contactId) return false;
    var fallback = link.href;
    if (!fallback) return false;
    var w = window.open("", "_blank");
    if (!w) return false;
    e.preventDefault();
    try { w.opener = null; } catch (x) { /* the tab still opens */ }
    try { w.document.title = "Opening Gmail"; w.document.body.textContent = "Opening Gmail..."; } catch (x) { /* a blank tab */ }
    window.BDApi.post(window.BDApi.path("contacts", contactId, "gmail-compose"), {}).then(function (r) {
      w.location.replace(gmailDraftUrl(r && r.draft && r.draft.gmail_url) || fallback);
    }, function (err) {
      if (err && err.fields && (err.fields.to || err.fields.company)) {
        try { w.close(); } catch (x) { /* a blank tab is left; it never goes To the address */ }
        toast(errText(err), { kind: "error" });
        if (typeof onRefused === "function") onRefused(err);
        return;
      }
      w.location.replace(fallback);
      if (err && err.status === 409) gmailStatus(true).then(function (gs) { if (gs) gmailSet(gs); });
    });
    return true;
  }

  /** Disconnect Gmail: the status answered, kept and told to the page. */
  function gmailDisconnect() {
    return window.BDApi.post("/api/bd/gmail/disconnect", {}).then(function (r) { return gmailSet(r.gmail); });
  }

  /** What a ?gmail= result means, in plain words: {kind ("ok" | "info" | "error"), text}, or null for a
   *  value the server never sends. Pure. */
  function gmailResultWords(code) {
    var W = {
      connected: ["ok", "Gmail connected. Follow-up emails now save to your Gmail drafts."],
      denied: ["info", "Gmail isn't connected. Google's page was closed without allowing it."],
      expired: ["error", "That Gmail sign-in took too long or was used already. Connect Gmail again."],
      missing_permission: ["error", "Gmail isn't connected. Tick both boxes on Google's page, so the CRM can save drafts and read your signature."],
      not_allowed: ["error", "Your BD login can't connect Gmail. Ask a BD admin."],
      wrong_account: ["error", "That Google account isn't the one you sign in to the CRM with. Connect Gmail again and pick your own account."],
      failed: ["error", "Google didn't finish connecting your Gmail. Try again."],
      off: ["error", "Gmail drafts are not set up on this server yet."],
    };
    var w = Object.prototype.hasOwnProperty.call(W, code) ? W[code] : null;
    return w ? { kind: w[0], text: w[1] } : null;
  }

  /** The ?gmail= result Google's trip came back with: read once per page, said in a toast, and taken
   *  off the address (so a reload or a shared link never says it again). Every later call answers the
   *  same code without a second toast. Returns the code, or null. */
  function gmailTakeReturn() {
    if (gmailReturned !== undefined) return gmailReturned;
    gmailReturned = null;
    var code = qs("gmail");
    if (!code) return null;
    var words = gmailResultWords(code);
    gmailReturned = words ? code : null;
    try {
      var params = new URLSearchParams(location.search);
      params.delete("gmail");
      var rest = params.toString();
      history.replaceState(history.state, "", location.pathname + (rest ? "?" + rest : "") + (location.hash || ""));
    } catch (e) { /* the address keeps it; nothing else depends on it */ }
    if (words) toast(words.text, { kind: words.kind, ms: words.kind === "ok" ? 6000 : 10000 });
    return gmailReturned;
  }

  /** The account menu's Gmail button, shown while the person's Gmail is connected. */
  function gmailChipShow(status) {
    var btn = document.getElementById("bd-gmail-btn");
    if (!btn) return;
    var on = !!(status && status.available && status.connected);
    btn.hidden = !on;
    btn.setAttribute("aria-label", on ? "Gmail, connected as " + (status.email || "your Gmail") : "Gmail");
    btn.title = on ? "Drafts save to " + (status.email || "your Gmail") : "";
  }

  /** Puts the Gmail button in the tool's top bar, left of the recorder chip (or the bell). False when
   *  the page has no top bar. Its menu holds "Disconnect Gmail", which asks first. */
  function gmailChipMount() {
    if (document.getElementById("bd-gmail")) return true;
    var bar = document.getElementById("tw-topbar") || document.querySelector(".tw-hdr-right");
    if (!bar) return false;
    var wrap = document.createElement("div");
    wrap.className = "bd-gmail";
    wrap.id = "bd-gmail";
    wrap.innerHTML = '<button type="button" class="bd-gmail-btn" id="bd-gmail-btn" aria-label="Gmail" hidden>' +
      '<span class="bd-gmail-check">' + icon("check", 16) + '</span><span class="bd-gmail-mail">' + icon("mail", 16) + "</span>" +
      '<span class="bd-gmail-label">Gmail Connected</span>' + icon("chev-down", 14) + "</button>";
    var before = document.getElementById("bd-rec") || document.getElementById("tw-bell");
    bar.insertBefore(wrap, before && before.parentNode === bar ? before : null);
    var btn = document.getElementById("bd-gmail-btn");
    btn.addEventListener("click", function () {
      gmailStatus().then(function (g) {
        menu(btn, [{ act: "gmail-disconnect", label: "Disconnect Gmail", sub: g && g.email ? g.email : "", icon: "log-out" }]);
      });
    });
    document.addEventListener("bd-menu", function (e) {
      if (!e.detail || e.detail.anchor !== btn || e.detail.act !== "gmail-disconnect") return;
      gmailAskDisconnect();
    });
    return true;
  }

  /** "Disconnect Gmail?", then the disconnect. Focus goes to the page's heading once the button hides. */
  function gmailAskDisconnect() {
    gmailStatus().then(function (g) {
      var where = g && g.email ? g.email : "your Gmail";
      return dialog({ title: "Disconnect Gmail?", yes: "Disconnect", no: "Cancel", danger: true,
        text: "The CRM stops saving drafts to " + where + ". Drafts already saved stay in Gmail. You can connect again from any call." });
    }).then(function (yes) {
      if (!yes) return null;
      return gmailDisconnect().then(function () {
        var h = document.querySelector("#main h1");
        if (h) { if (!h.hasAttribute("tabindex")) h.setAttribute("tabindex", "-1"); h.focus(); }
        toast("Gmail disconnected.", { kind: "ok" });
      }, function (e) { toast(errText(e), { kind: "error" }); });
    });
  }

  /** Every BD page: once the tool's shell is up and /api/bd/me says this person calls, a ?gmail= result
   *  is said, and the Gmail button goes in the top bar (when the page has one). */
  function gmailBoot() {
    if (typeof document === "undefined") return;
    var A = window.TWAuth;
    if (!A || !A.ready || typeof A.bdMe !== "function") return;
    Promise.resolve(A.ready).then(function () { return A.bdMe(); }).then(function (res) {
      var me = res && res.body;
      if (!me || !me.ok || !me.can || !me.can.send) return;
      gmailTakeReturn();
      if (!gmailChipMount()) return;
      document.addEventListener(GMAIL_EVENT, function (e) { gmailChipShow(e.detail); });
      gmailStatus().then(gmailChipShow);
    }).catch(function () { /* no Gmail button when the shell or /api/bd/me fails */ });
  }

  // The workbook import, in a dialog: a test run first (dry_run), then "Import now" only when the
  // test run found something to add or change. BD drew it on Contacts; #809 put it on Admin's
  // Imports while Contacts had not moved, and #810 puts it back on Contacts. Both call this one.
  var importing = { file: null, dlg: null, opts: null };

  function postImport(file, dry) {
    var Api = window.BDApi;
    var fd = new FormData();
    fd.append("file", file);
    fd.append("dry_run", dry ? "true" : "false");
    return Api.post("/api/bd/admin/import", fd).then(function (r) { return r["import"]; });
  }

  function importProblems(errs) {
    return errs.map(function (x) {
      return "<li>" + esc(x.sheet) + ", row " + esc(x.row) + ": " + esc(x.message) + "</li>";
    }).join("");
  }

  function importSummary(r) {
    var el = importing.dlg;
    if (!el) return;
    var errs = (r.errors || []).slice(0, 10);
    // Import now only when the test run found something to add or change
    var changes = (Number(r.created) || 0) + (Number(r.updated) || 0) > 0;
    var body = el.querySelector("#bd-import-body");
    body.setAttribute("aria-busy", "false");
    body.innerHTML =
      '<p class="strong">' + esc(plural(r.rows_read, "contact")) + " read, " +
      esc(plural(r.possible_duplicates, "possible duplicate")) + ".</p>" +
      '<dl class="bd-import-kv"><dt>File</dt><dd>' + esc(r.file_name) + "</dd>" +
      "<dt>Would be added</dt><dd>" + esc(r.created) + "</dd>" +
      "<dt>Would be updated</dt><dd>" + esc(r.updated) + "</dd>" +
      "<dt>Already match</dt><dd>" + esc(r.skipped) + "</dd>" +
      "<dt>Possible duplicates</dt><dd>" + esc(r.possible_duplicates) + "</dd></dl>" +
      (errs.length ? '<p class="label">Rows with problems</p><ul class="bd-import-errors">' + importProblems(errs) + "</ul>" : "") +
      '<p class="panel-info">' + icon("info", 18) + "<span>" +
      (changes ? "This was a test run. Nothing has been imported yet." : "This was a test run. Importing this file would change nothing.") +
      "</span></p>";
    // Close stays where it is (focus is on it since the dialog opened): Import now is added beside
    // it, so the redraw never drops focus to the page behind the dialog.
    if (changes) {
      el.querySelector("#bd-import-actions").insertAdjacentHTML("beforeend",
        '<button type="button" class="btn btn-primary" data-act="import-now">Import now</button>');
    }
    announce(plural(r.rows_read, "contact") + " read, " + (Number(r.created) || 0) + " would be added, " +
      (Number(r.updated) || 0) + " would be updated. This was a test run.");
  }

  function importNow(btn) {
    var o = importing.opts || {};
    if (!importing.file) return;
    setBusy(btn, true);
    postImport(importing.file, false).then(function (r) {
      if (importing.dlg) sheetClose(importing.dlg, "done");
      toast("Imported: " + r.created + " added, " + r.updated + " updated.", { kind: "ok" });
      if (typeof o.onRun === "function") o.onRun(r);
      if (typeof o.onImported === "function") o.onImported(r);
    }, function (e) {
      setBusy(btn, false);
      toast(errText(e), { kind: "error" });
    });
  }

  /** Opens the import dialog for `file` and sends its test run. opts: returnFocus (a function
   *  giving the element focus goes back to when the dialog closes), onRun(r) after each run the
   *  server answered (the test run is a past import too), onImported(r) after the real one. */
  function importWorkbook(file, opts) {
    var o = opts || {};
    importing.file = file;
    importing.opts = o;
    var el = document.createElement("div");
    el.className = "dialog bd-import-dlg";
    el.setAttribute("aria-labelledby", "bd-import-title");
    el.innerHTML = '<h2 class="dialog-title" id="bd-import-title">Import a spreadsheet</h2>' +
      '<div class="bd-import-body" id="bd-import-body" aria-busy="true"><p class="bd-import-wait"><span class="spinner" aria-hidden="true"></span> Reading ' +
      esc(file.name) + "...</p></div>" +
      '<div class="dialog-actions" id="bd-import-actions"><button type="button" class="btn" data-act="close">Close</button></div>';
    el.addEventListener("click", function (e) {
      var b = e.target.closest && e.target.closest("[data-act]");
      if (!b) return;
      if (b.getAttribute("data-act") === "close") sheetClose(el, "close");
      else if (b.getAttribute("data-act") === "import-now") importNow(b);
    });
    importing.dlg = el;
    sheetOpen(el, {
      initialFocus: '[data-act="close"]',
      returnFocus: o.returnFocus,
      onClose: function () {
        if (importing.dlg === el) importing.dlg = null;
        setTimeout(function () { if (el.parentNode) el.parentNode.removeChild(el); }, 220);
      },
    });
    postImport(file, true).then(function (r) {
      if (importing.dlg !== el) return;
      importSummary(r);
      if (typeof o.onRun === "function") o.onRun(r);
    }, function (e) {
      if (importing.dlg !== el) return;
      var body = el.querySelector("#bd-import-body");
      body.setAttribute("aria-busy", "false");
      body.innerHTML = '<div class="error-box" role="alert">' + esc(errText(e)) + "</div>";
    });
  }

  // ── hover descriptions (BD.tips; Hanz, 2026-12-08: every control on BD Admin says what it does) ──
  // Modelled on the Project Analytics heading labels (js/plan-vs-actual.js, tip / showTip / hideTip /
  // placeTip), as one small helper any BD page can use. An element with data-help="key" shows the
  // page's words for that key in one box (#bd-tip, role="tooltip"):
  //   * on mouse hover, staying while the mouse is over the element or over the box itself, and
  //     going a moment after it leaves both (WCAG 1.4.13: the words can be hovered and read);
  //   * on keyboard focus of the element, or of a control inside it (a switch inside its <label>),
  //     going when the focus leaves. Focus from a click or a tap shows nothing of its own;
  //   * on a tap (a phone has no hover): a .tip button shows it on any click, and any other
  //     data-help control shows it on a tap as well as doing its own job. A tap elsewhere hides it;
  //   * Escape hides it first. With the focus on the control itself, or on nothing that takes keys,
  //     that Escape does nothing else (an open dialog stays open until a second Escape); with the
  //     focus in another text box or list, that box's own Escape still runs.
  // While it shows, the control lists #bd-tip in aria-describedby, after any ids it already had, which
  // are put back when it goes. The box sits under the control, above it when there is no room below,
  // always inside the screen. The words are the page's own, in ONE table, given once with
  // BD.tips.use(table); nothing is wired before that, so a page without a table pays nothing.
  // Delegated on the document, so controls drawn later need no wiring of their own.
  var TIP_ID = "bd-tip";
  var TIP_GAP = 8;                   // px between the control, its words and the screen's edge
  var TIP_LEAVE_MS = 150;            // the mouse may cross the gap onto the words meanwhile
  var OWN_ESCAPE = "input, select, textarea, [contenteditable]";
  // at: the element the words belong to; aria: the one carrying aria-describedby (ariaWas: what it
  // had before); keys: a key, not a pointer, was the last thing pressed; touch: the last press was a
  // finger or a pen; byKey: the words showing came from keyboard focus.
  var TIP = { words: null, wired: false, at: null, aria: null, ariaWas: null, dismissed: null, timer: 0,
              keys: true, touch: false, byKey: false };

  /** A heading, label or tag that shows the words of `key`: a button keeping the text's own look.
   *  `html` is markup already escaped; `cls` adds classes ("tip-bare": no dotted line). */
  function tipHTML(key, html, cls) {
    return '<button type="button" class="tip' + (cls ? " " + cls : "") + '" data-help="' + esc(key) + '">' + html + "</button>";
  }

  /** The words of `key` in the page's table, or "" when it has none. */
  function tipText(key) {
    var w = TIP.words && Object.prototype.hasOwnProperty.call(TIP.words, key) ? TIP.words[key] : "";
    return typeof w === "string" ? w : "";
  }

  function tipBox() {
    var box = document.getElementById(TIP_ID);
    if (!box) {
      box = document.createElement("div");
      box.id = TIP_ID;
      box.className = "tip-pop";
      box.setAttribute("role", "tooltip");
      box.hidden = true;
      document.body.appendChild(box);
    }
    return box;
  }
  function tipOf(node) { return node && node.closest ? node.closest("[data-help]") : null; }
  function inTip(node) {
    var box = document.getElementById(TIP_ID);
    return !!node && !!box && box.contains(node);
  }

  function tipAriaOff() {
    var a = TIP.aria;
    TIP.aria = null;
    if (!a) return;
    if (TIP.ariaWas) a.setAttribute("aria-describedby", TIP.ariaWas);
    else a.removeAttribute("aria-describedby");
    TIP.ariaWas = null;
  }

  function tipAriaOn(el) {
    var was = el.getAttribute("aria-describedby") || "";
    TIP.aria = el;
    TIP.ariaWas = was;
    if ((" " + was + " ").indexOf(" " + TIP_ID + " ") === -1) el.setAttribute("aria-describedby", (was ? was + " " : "") + TIP_ID);
  }

  /** Show the words of `t` (an element with data-help), tied to `focusEl` (the control that has the
   *  focus, when it is inside `t`) or to `t` itself. Words of its own (data-tip, already plain text: an
   *  Unconfirmed value's "Found on <page>", #1066) win over the page's table. A control whose box is open
   *  (aria-expanded) shows none to a mouse or the keyboard: the box says them; a tap still shows them, as
   *  the box is a sheet at the bottom of a phone. */
  function showTip(t, focusEl) {
    var words = t.hasAttribute("data-tip") ? String(t.getAttribute("data-tip") || "") : tipText(t.getAttribute("data-help"));
    if (!words) return;
    if (t.getAttribute("aria-expanded") === "true" && !TIP.touch) return;
    // A control a dialog now covers (the page behind an open BD.sheet is inert) shows nothing: its
    // words would float over the dialog, pointing at a button nobody can see.
    if (t.closest("[inert]")) return;
    var box = tipBox();
    clearTimeout(TIP.timer);
    tipAriaOff();
    // A dialog made the rest of the page inert, the box included: the words still show over it.
    box.removeAttribute("inert");
    box.textContent = words;
    box.hidden = false;
    TIP.at = t;
    TIP.byKey = false;
    TIP.dismissed = null;
    tipAriaOn(focusEl || t);
    placeTip();
  }

  function hideTip() {
    clearTimeout(TIP.timer);
    tipAriaOff();
    TIP.at = null;
    TIP.byKey = false;
    var box = document.getElementById(TIP_ID);
    if (box) box.hidden = true;
  }

  /** Hide the words a moment from now, unless the keyboard put the focus on the control. */
  function leaveTip() {
    clearTimeout(TIP.timer);
    TIP.timer = setTimeout(function () {
      if (TIP.at && !(TIP.byKey && TIP.aria && document.activeElement === TIP.aria)) hideTip();
    }, TIP_LEAVE_MS);
  }

  /** Under the control, or above it when there is no room below, never past the screen's edge. A
   *  control redrawn away, hidden or scrolled out of sight takes its words with it. */
  function placeTip() {
    var box = document.getElementById(TIP_ID);
    if (!TIP.at || !box || box.hidden) return;
    if (!TIP.at.isConnected || !TIP.at.getClientRects().length) { hideTip(); return; }
    var r = TIP.at.getBoundingClientRect();
    var vw = document.documentElement.clientWidth;
    var vh = window.innerHeight;
    if (r.bottom < 0 || r.top > vh || r.right < 0 || r.left > vw) { hideTip(); return; }
    var w = box.offsetWidth;
    var h = box.offsetHeight;
    var top = r.bottom + TIP_GAP;
    if (top + h > vh - TIP_GAP && r.top - TIP_GAP - h >= TIP_GAP) top = r.top - TIP_GAP - h;
    box.style.left = Math.max(TIP_GAP, Math.min(r.left, vw - w - TIP_GAP)) + "px";
    box.style.top = Math.max(TIP_GAP, Math.min(top, vh - h - TIP_GAP)) + "px";
  }

  function wireTips() {
    if (TIP.wired || typeof document.addEventListener !== "function") return;
    TIP.wired = true;
    document.addEventListener("pointerover", function (e) {
      if (e.pointerType === "touch") return;               // a tap shows it through the click
      if (inTip(e.target)) { clearTimeout(TIP.timer); return; }
      var t = tipOf(e.target);
      if (!t) return;
      if (t === TIP.at) clearTimeout(TIP.timer);
      else if (t !== TIP.dismissed) showTip(t);
    });
    document.addEventListener("pointerout", function (e) {
      if (e.pointerType === "touch") return;
      var to = e.relatedTarget;
      var t = tipOf(e.target);
      if (t && t === TIP.dismissed && !(to && t.contains(to))) TIP.dismissed = null;
      if (!TIP.at || !(t === TIP.at || inTip(e.target))) return;
      if (to && (TIP.at.contains(to) || inTip(to))) return;
      leaveTip();
    });
    document.addEventListener("keydown", function () { TIP.keys = true; }, true);
    document.addEventListener("pointerdown", function (e) {
      TIP.keys = false;
      TIP.touch = e.pointerType === "touch" || e.pointerType === "pen";
      if (TIP.at && !TIP.at.contains(e.target) && !inTip(e.target)) hideTip();
    }, true);
    document.addEventListener("focusin", function (e) {
      var t = tipOf(e.target);
      if (!t || !TIP.keys || t === TIP.dismissed) return;
      showTip(t, e.target);
      TIP.byKey = true;
    });
    document.addEventListener("focusout", function (e) {
      if (TIP.dismissed && TIP.dismissed.contains(e.target)) TIP.dismissed = null;
      if (TIP.at && (e.target === TIP.aria || e.target === TIP.at) && !TIP.at.matches(":hover")) hideTip();
    });
    document.addEventListener("click", function (e) {
      var t = tipOf(e.target);
      if (t && t.isConnected && (t.classList.contains("tip") || TIP.touch)) showTip(t);
    });
    // Escape hides the words first, ahead of a dialog's own Escape (the document's capture phase runs
    // before BD.sheet's listener, and stopPropagation keeps the dialog open).
    document.addEventListener("keydown", function (e) {
      if (e.key !== "Escape" || !TIP.at) return;
      var a = document.activeElement;
      var own = !!a && a !== TIP.aria && !!a.matches && a.matches(OWN_ESCAPE);
      TIP.dismissed = TIP.at;
      hideTip();
      if (own) return;
      e.preventDefault();
      e.stopPropagation();
    }, true);
    if (typeof window.addEventListener === "function") {
      window.addEventListener("scroll", placeTip, true);
      window.addEventListener("resize", placeTip);
    }
    // A redraw (a save, a removed row) takes the control away: its words go with it.
    if (typeof window.MutationObserver === "function" && document.body) {
      new window.MutationObserver(function () {
        if (TIP.at && !TIP.at.isConnected) hideTip();
      }).observe(document.body, { childList: true, subtree: true });
    }
  }

  /** Give the page's words (one table: {key: sentence}) and start showing them. */
  function tipsUse(table) {
    TIP.words = table || {};
    tipsWire();
  }

  /** Start showing words without a table of the page's own: controls carrying their own (data-tip). */
  function tipsWire() {
    if (document.body) tipBox();       // in place before any control names it
    wireTips();
  }

  // ── links to web pages (#999, moved here for #1066) ──────────────────────────────────────────
  /** An http or https link as it may be put in an href, or "" (then it is shown as text only): a host,
   *  no space and no control character. Every page link a search brought back goes through it. */
  function webHref(u) {
    var h = String(u == null ? "" : u).trim();
    if (!/^https?:\/\/[^\s\/?#]+/i.test(h) || /[\s\u0000-\u001f\u007f]/.test(h)) return "";
    return h;
  }
  /** A link's host, for "From example.com" and "Found on example.com". */
  function hostOf(u) { return String(u || "").replace(/^https?:\/\//i, "").split(/[\/?#]/)[0]; }

  // ── Unconfirmed email and Unconfirmed phone (#1066, spec #1064; GLOSSARY.md) ─────────────────
  // A value the Nightly search put into the contact's Email or Phone that nobody has confirmed. The
  // contact's unconfirmed_email / unconfirmed_phone ({found_detail_id, source_url, found}, or null) says
  // so. It is drawn in BD's caution style with a warning sign in front: a real button whose spoken label
  // names the field, the person and the state, whose words (BD.tips, per value: data-tip) show on hover,
  // keyboard focus and tap, and which opens the confirm box (BD.unconfirmed.open): the words again, the
  // page link, and Confirmed / Wrong, remove for anyone who can edit the contact (never a BD manager). Not
  // "Needs confirming" or "Not the right person", which are about the contact.
  var UNC_FIELD = { email: "email", phone: "phone" };
  var UNC_LEAD = "Found by search, not confirmed.";
  var UNC = { box: null, sign: null, o: null, placing: false };

  /** The hover words: "Found by search, not confirmed." and where it came from. */
  function uncWords(mark, kind) {
    if (!mark) return "";
    var src = webHref(mark.source_url);
    if (mark.found) return UNC_LEAD + " Found on " + (src ? hostOf(src) : "a page") + ".";
    if (kind === "email") return UNC_LEAD + (src ? " A guess from the company website's email pattern." : " A guess from co-workers' emails.");
    return UNC_LEAD + " A guess.";
  }

  /** The sign's spoken label: "Marisa Cole's email: found by search, not confirmed. Open to confirm."
   *  `wordsOnly`: a sign that opens no box (in the after-a-call box) ends at "not confirmed." */
  function uncLabel(name, kind, canAct, wordsOnly) {
    var said = (name ? name + "'s " : "The ") + UNC_FIELD[kind] + ": found by search, not confirmed.";
    if (wordsOnly) return said;
    return said + " " + (canAct ? "Open to confirm." : "Open to see where it came from.");
  }

  /** The warning sign. o: {kind, mark, name, canAct, wordsOnly}. `wordsOnly` (the after-a-call box, a modal
   *  sheet the confirm box cannot open over): a sign that shows its words and opens nothing, so it has no
   *  pop-up and its label says no "Open to ...". */
  function uncSignHTML(o) {
    return '<button type="button" class="unc-sign" data-unc="' + esc(o.kind) + '" data-help="unconfirmed" data-tip="' +
      esc(uncWords(o.mark, o.kind)) + '"' + (o.wordsOnly ? "" : ' aria-haspopup="dialog" aria-expanded="false"') + ' aria-label="' +
      esc(uncLabel(o.name, o.kind, o.canAct, o.wordsOnly)) + '">' + icon("warning", 16) + "</button>";
  }

  /** An email escaped, with a line break allowed after its @ and before each dot, so a long one wraps there on a
   *  phone and never mid-word ("example.co / m"). */
  function uncEmailHTML(v) {
    return esc(v == null ? "" : String(v)).replace(/@/g, "@<wbr>").replace(/\./g, "<wbr>.");
  }

  /** The value in the caution style, the sign in front. `inner` is markup already escaped (the value, or
   *  a tel: link around it: an unconfirmed phone still calls). */
  function uncValueHTML(o, inner) {
    return '<span class="unc-val" data-unc-field="' + esc(o.kind) + '">' + uncSignHTML(o) + '<span class="unc-text">' + inner + "</span></span>";
  }

  // The "Call <number>" buttons (#1067, settled question 20): an Unconfirmed phone shows the warning icon
  // inside the button, and "not confirmed" in its spoken label. Not a sign of its own: the button still calls.
  var UNC_CALL_WORDS = ", not confirmed";
  /** The warning icon to put after a Call button's words (hidden from a screen reader, which hears
   *  uncCallAttr's label): "" for a normal phone. */
  function uncCallHTML(on) { return on ? '<span class="unc-call" aria-hidden="true">' + icon("warning", 16) + "</span>" : ""; }
  /** ' aria-label="Call 913-555-0101, not confirmed"' for a Call button whose words are `words`; "" for a
   *  normal phone, whose words are its name. */
  function uncCallAttr(words, on) { return on ? ' aria-label="' + esc(words + UNC_CALL_WORDS) + '"' : ""; }
  /** Words to add to an icon-only Call button's aria-label: "" for a normal phone. */
  function uncCallWords(on) { return on ? UNC_CALL_WORDS : ""; }

  // What Confirmed and Wrong, remove change on a person a list page holds (the Contacts page's account
  // person, This Week's person and task contact): the server's answer's full Contact carries them all.
  var UNC_KEYS = ["email", "phone", "phone_e164", "unconfirmed_email", "unconfirmed_phone",
                  "results_waiting_email", "results_waiting_phone"];
  /** Copy the email, the phone, their unconfirmed marks and their Results waiting flags (#1104: Wrong, remove
   *  with other results left turns the field "Found, pick one") of `contact` onto `who`, when it is that person. */
  function uncPatch(who, contact) {
    if (!who || !contact || String(who.id) !== String(contact.id)) return;
    UNC_KEYS.forEach(function (k) { if (Object.prototype.hasOwnProperty.call(contact, k)) who[k] = contact[k]; });
  }

  // ── Results waiting (#1104, spec #1102 S1; GLOSSARY.md) ──────────────────────────────────────
  // An empty email or phone with a Found detail of that kind still to pick (the contact's
  // results_waiting_email / results_waiting_phone, worked out by the server). Drawn where the empty field
  // would read "None", "No email" or "No phone": a real link in BD's caution style with the warning icon and
  // words, never colour alone. The contact page's goes to its results box ("Found on the web, pick one"),
  // a list's to the contact page ("Found, pick one"). Picking is the box's Use (a confirmed value).
  var RW_WORDS = { page: "Found on the web, pick one", list: "Found, pick one" };

  /** Whether `c`'s email (kind "email") or phone ("phone") is "results waiting": the server says so and the
   *  field is still empty on the page. */
  function rwOn(c, kind) {
    if (!c || !c["results_waiting_" + kind]) return false;
    var v = kind === "phone" ? (c.phone || c.phone_e164) : c.email;
    return !String(v == null ? "" : v).trim();
  }

  /** The link. o: {kind, name, href, page (the contact page's own, to the box), act (its data-act, if any)}.
   *  Its spoken name starts with the words shown, then names the person and the field and where it goes.
   *  A list's goes to the contact page's results box (#cd-find): the page unfolds Details and focuses it. */
  function rwLinkHTML(o) {
    var words = o.page ? RW_WORDS.page : RW_WORDS.list;
    var href = o.page ? o.href : String(o.href).split("#")[0] + "#cd-find";
    var label = words + ": " + (o.name ? o.name + "'s " : "the ") + UNC_FIELD[o.kind] +
      (o.page ? ". Go to the results." : ". Open the contact page.");
    return '<a class="rw-link" data-rw="' + esc(o.kind) + '" href="' + esc(href) + '"' +
      (o.act ? ' data-act="' + esc(o.act) + '"' : "") + ' aria-label="' + esc(label) + '">' +
      icon("warning", 16) + '<span class="rw-text">' + esc(words) + "</span></a>";
  }

  /** Under the sign on a wide screen, above it when there is no room below, inside the screen; on a phone
   *  bd.css makes it a sheet at the bottom and nothing is set here. A sign redrawn away closes it. */
  function uncPlace() {
    var box = UNC.box, s = UNC.sign;
    if (!box) return;
    if (!s || !s.isConnected || !s.getClientRects().length) { uncClose(false); return; }
    var wideScreen = !window.matchMedia || window.matchMedia("(min-width: 768px)").matches;
    box.classList.toggle("is-sheet", !wideScreen);
    if (!wideScreen) { box.style.left = ""; box.style.top = ""; return; }
    var r = s.getBoundingClientRect();
    var vw = document.documentElement.clientWidth, vh = window.innerHeight;
    var w = box.offsetWidth, h = box.offsetHeight;
    var top = r.bottom + TIP_GAP;
    if (top + h > vh - TIP_GAP && r.top - TIP_GAP - h >= TIP_GAP) top = r.top - TIP_GAP - h;
    box.style.left = Math.max(TIP_GAP, Math.min(r.left, vw - w - TIP_GAP)) + "px";
    box.style.top = Math.max(TIP_GAP, Math.min(top, vh - h - TIP_GAP)) + "px";
  }

  /** Close the box; `back` puts the focus on its sign again (Escape, Close). */
  function uncClose(back) {
    var box = UNC.box, s = UNC.sign;
    UNC.box = null;
    UNC.sign = null;
    UNC.o = null;
    if (box && box.parentNode) box.parentNode.removeChild(box);
    if (s) {
      s.setAttribute("aria-expanded", "false");
      if (back && s.isConnected) s.focus();
    }
  }

  /** The box sits at the end of the page, so Tab past its last control (or Shift+Tab before its first)
   *  closes it and puts the focus back on its sign, never in the browser bar or at the page's far end. */
  function uncTab(e) {
    var all = Array.prototype.filter.call(UNC.box.querySelectorAll("a[href], button:not([disabled])"),
      function (el) { return el.getClientRects().length > 0; });
    if (!all.length || document.activeElement !== (e.shiftKey ? all[0] : all[all.length - 1])) return;
    e.preventDefault();
    uncClose(true);
  }

  function uncKey(e) {
    if (!UNC.box) return;
    if (e.key === "Tab" && UNC.box.contains(document.activeElement)) { uncTab(e); return; }
    if (e.key !== "Escape") return;
    // The words over the page close first (BD.tips' own Escape runs before this, in the capture phase).
    e.preventDefault();
    uncClose(true);
  }

  /** Focus moved off the box some other way (a shortcut, a script): the box closes and leaves it there. */
  function uncFocus(e) {
    if (!UNC.box) return;
    var t = e.target;
    if (UNC.box.contains(t) || (UNC.sign && UNC.sign.contains(t))) return;
    uncClose(false);
  }

  function uncOutside(e) {
    if (!UNC.box) return;
    var t = e.target;
    if (UNC.box.contains(t) || (UNC.sign && UNC.sign.contains(t))) return;
    uncClose(false);
  }

  /** Confirmed or Wrong, remove: the server's answer goes to o.done(answer, act); a refusal shows in the box. */
  function uncAct(btn, act) {
    var o = UNC.o;
    if (!o) return;
    var Api = window.BDApi;
    var err = UNC.box.querySelector(".unc-pop-err");
    Array.prototype.forEach.call(UNC.box.querySelectorAll("[data-unc-act]"), function (b) { setBusy(b, true); });
    err.hidden = true;
    var box = UNC.box;
    var did = o.mark.found_detail_id;
    Api.post(act === "confirm" ? Api.path("contacts", o.contactId, "found-details", did, "confirm-value")
      : Api.path("contacts", o.contactId, "found-details", did, "remove-value"), {}).then(function (r) {
      if (UNC.box === box) uncClose(false);
      if (typeof o.done === "function") o.done(r, act);
    }, function (e) {
      if (UNC.box !== box) return;
      Array.prototype.forEach.call(box.querySelectorAll("[data-unc-act]"), function (b) { setBusy(b, false); });
      err.textContent = errText(e);
      err.hidden = false;
      // The value changed meanwhile (typed over, or settled in another tab): the page reads it again.
      if (e && e.status === 409 && typeof o.stale === "function") o.stale(e);
    });
  }

  /** The sentence naming a Possible duplicate `dup` ({name, company}) in a toast, the same after Details,
   *  Use and Confirmed. "Prairie Ridge Builders, Inc." ends it with its own full stop, never two. */
  function dupWords(dup) {
    var at = String(dup && dup.company || "").replace(/\.+$/, "");
    return "This may be the same person as " + dup.name + (at ? " at " + at : "") + ".";
  }

  /** The toast after Confirmed or Wrong, remove, from the server's answer `r`. Confirmed runs the Possible
   *  duplicate check the way Use does (#1070): a match is named, as Use's toast names it. */
  function uncSettled(kind, act, r) {
    var word = kind === "email" ? "Email" : "Phone";
    if (act !== "confirm") { toast(word + " removed.", { kind: "ok" }); return; }
    var dup = ((r && r.possible_duplicates) || [])[0];
    if (dup) toast(word + " confirmed. " + dupWords(dup), { kind: "info", ms: 8000 });
    else toast(word + " confirmed.", { kind: "ok" });
  }

  /** Open the confirm box by `sign`. o: {kind, mark, name, value (as shown), canAct, contactId,
   *  done(answer, act), stale(error)}. Pressing the same sign again closes it. */
  function uncOpen(sign, o) {
    if (UNC.box && UNC.sign === sign) { uncClose(true); return; }
    uncClose(false);
    hideTip();
    var words = uncWords(o.mark, o.kind);
    var src = webHref(o.mark && o.mark.source_url);
    var box = document.createElement("div");
    box.className = "unc-pop";
    box.id = "unc-pop";
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-labelledby", "unc-pop-h");
    box.setAttribute("aria-describedby", "unc-pop-words");
    var title = (o.kind === "email" ? "Email" : "Phone") + " not confirmed";
    box.innerHTML = '<div class="unc-pop-head">' + icon("warning", 18) + '<h2 class="unc-pop-h" id="unc-pop-h">' + esc(title) + "</h2>" +
      '<button type="button" class="btn btn-icon unc-pop-x" data-unc-close aria-label="Close">' + icon("x", 20) + "</button></div>" +
      '<p class="unc-pop-val">' + (o.kind === "email" ? uncEmailHTML(o.value) : esc(o.value || "")) + "</p>" +
      '<p class="unc-pop-words" id="unc-pop-words">' + esc(words) + "</p>" +
      (src ? '<a class="unc-pop-src" href="' + esc(src) + '" target="_blank" rel="noopener noreferrer">Open the page: ' + esc(hostOf(src)) + "</a>" : "") +
      (o.canAct ? '<div class="unc-pop-acts"><button type="button" class="btn btn-primary" data-unc-act="confirm">Confirmed</button>' +
        '<button type="button" class="btn btn-tertiary" data-unc-act="remove">Wrong, remove</button></div>' : "") +
      '<p class="unc-pop-err" role="alert" hidden></p>';
    box.addEventListener("click", function (e) {
      var t = e.target.closest ? e.target.closest("[data-unc-close], [data-unc-act]") : null;
      if (!t) return;
      if (t.hasAttribute("data-unc-close")) uncClose(true);
      else uncAct(t, t.getAttribute("data-unc-act"));
    });
    document.body.appendChild(box);
    UNC.box = box;
    UNC.sign = sign;
    UNC.o = o;
    sign.setAttribute("aria-expanded", "true");
    if (!UNC.placing) {
      UNC.placing = true;
      document.addEventListener("keydown", uncKey);
      document.addEventListener("pointerdown", uncOutside, true);
      document.addEventListener("focusin", uncFocus);
      window.addEventListener("scroll", uncPlace, true);
      window.addEventListener("resize", uncPlace);
    }
    uncPlace();
    var first = box.querySelector("[data-unc-act]") || box.querySelector("[data-unc-close]");
    if (first) first.focus();
  }

  window.BD = {
    BIZ_TZ: BIZ_TZ,
    esc: esc,
    icon: icon,
    money: money,
    fmtBizDate: fmtBizDate,
    fmtBizDateTime: fmtBizDateTime,
    connWords: connWords,
    fmtBizTime: fmtBizTime,
    bizDateOf: bizDateOf,
    bizToday: bizToday,
    bizWeekStart: bizWeekStart,
    bizNowISO: bizNowISO,
    daysBetween: daysBetween,
    nameOf: displayName,
    initialsOf: function (who) { return crm().initialsOf(displayName(who)); },
    byTs: function (get) { return crm().byTs(get); },
    normalizeCompany: normalizeCompany,
    e164: e164,
    fmtPhone: fmtPhone,
    composePhone: composePhone,
    countryOfPhone: countryOfPhone,
    nationalOfPhone: nationalOfPhone,
    phoneError: phoneError,
    countryOptions: countryOptions,
    debounce: debounce,
    qs: qs,
    LABELS: LABELS,
    VERB: VERB,
    avatarHTML: avatarHTML,
    coIconHTML: coIconHTML,
    coChevHTML: coChevHTML,
    primaryHTML: primaryHTML,
    primaryClass: primaryClass,
    setPrimary: setPrimary,
    mayMarkPrimary: mayMarkPrimary,
    primaryWords: primaryWords,
    greeting: greeting,
    plural: plural,
    fmtCount: fmtCount,
    pageItems: pageItems,
    pageModel: pageModel,
    pageParam: pageParam,
    firstName: firstName,
    isMessageKind: isMessageKind,
    normDir: normDir,
    messageWord: messageWord,
    whoSentHTML: whoSentHTML,
    fmtDay: fmtDay,
    doneWords: doneWords,
    fmtMonthDay: fmtMonthDay,
    fmtRel: fmtRel,
    chipDate: chipDate,
    fmtDuration: fmtDuration,
    fmtMinutes: fmtMinutes,
    weeksLeft: weeksLeft,
    paceWords: paceWords,
    pill: pill,
    statusPill: statusPill,
    kindPill: kindPill,
    firstReason: firstReason,
    telHref: telHref,
    store: store,
    sheet: { open: sheetOpen, close: sheetClose },
    tips: { use: tipsUse, wire: tipsWire, html: tipHTML, text: tipText, hide: hideTip },
    dialog: dialog,
    customCadence: customCadence,
    cadenceWeek: cadenceWeek,
    backWords: backWords,
    backOnWords: backOnWords,
    returnWeekWords: returnWeekWords,
    CONTACT_DELETED_KEY: CONTACT_DELETED_KEY,
    mayDeleteContact: mayDeleteContact,
    confirmDeleteContact: confirmDeleteContact,
    deleteContact: deleteContact,
    mayDeleteCompany: mayDeleteCompany,
    mayArchiveCompany: mayArchiveCompany,
    archiveConfirm: archiveConfirm,
    archivedWords: archivedWords,
    archiveCompany: archiveCompany,
    andList: andList,
    companyDeleteWords: companyDeleteWords,
    confirmDeleteCompany: confirmDeleteCompany,
    companyPeople: companyPeople,
    deleteCompany: deleteCompany,
    menu: menu,
    safeHref: safeHref, gmailComposeHref: gmailComposeHref,
    webHref: webHref, hostOf: hostOf,
    unconfirmed: { words: uncWords, label: uncLabel, signHTML: uncSignHTML, valueHTML: uncValueHTML, emailHTML: uncEmailHTML,
                   callHTML: uncCallHTML, callAttr: uncCallAttr, callWords: uncCallWords, patch: uncPatch,
                   open: uncOpen, close: uncClose, settled: uncSettled },
    waiting: { on: rwOn, linkHTML: rwLinkHTML, words: RW_WORDS },
    pageHref: pageHref,
    setting: setting,
    errText: errText,
    errorBox: errorBox,
    note: note,
    setBusy: setBusy,
    withRole: withRole,
    closeMenu: closeMenu,
    toast: toast,
    clearToasts: clearToasts,
    dupWords: dupWords,
    announce: announce,
    callWords: callWords,
    dismissCall: dismissCall,
    importWorkbook: importWorkbook,
    recorder: { OFF: REC_OFF, noteHTML: recorderNoteHTML, watch: recorderWatch, called: recorderCalled,
                show: recorderShow, state: function () { return recState; }, view: recorderView },
    gmail: { EVENT: GMAIL_EVENT, status: gmailStatus, set: gmailSet, connect: gmailConnect, disconnect: gmailDisconnect,
             resultWords: gmailResultWords, takeReturn: gmailTakeReturn,
             composeClick: gmailComposeClick, draftUrl: gmailDraftUrl },
  };

  recorderBoot();
  gmailBoot();
})();
