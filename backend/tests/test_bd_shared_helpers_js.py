"""BD's page helpers in frontend/bd/js/bd-shared.js (window.BD), run in node (#806: BD's
test_shared_helpers_js, moved with the file).

bd-shared.js is loaded the way test_bd_normalize.py loads it: a bare `vm` context (`ctx.window = ctx`,
no document, no storage, no matchMedia), which is itself the proof that the file touches the DOM
only inside function bodies. The tool's js/crm-core.js runs first, as on a BD page: BD names people
through it (window.TWCrm), so a person's name, initials and colour are the tool's. Every date helper takes `today` as an argument (on a page, the `today`
of /api/bd/me) and never reads a clock.
"""
from __future__ import annotations

import json
import pathlib
import tempfile

import pytest

from _bd_pages import CRM_CORE_JS, SHARED_JS
from _node import last_json_line, require_node, run_node


RUNNER = """
const fs = require("fs"), vm = require("vm");
const ctx = {}; ctx.window = ctx; vm.createContext(ctx);
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), ctx);
vm.runInContext(fs.readFileSync(process.argv[3], "utf8"), ctx);
const calls = JSON.parse(fs.readFileSync(process.argv[4], "utf8"));
const out = calls.map(([name, args]) => {
  try {
    const root = name.indexOf("TWCrm.") === 0 ? ctx : ctx.BD;
    const fn = name.split(".").reduce((o, k) => o[k], root);
    return { ok: fn.apply(root, args) };
  } catch (e) { return { error: String(e) }; }
});
console.log(JSON.stringify(out));
"""

TODAY = "2026-11-04"


def call(*calls):
    """Run BD.<name>(*args) (or TWCrm.<name>) for each (name, args) in one node process; returns the
    results."""
    require_node()
    with tempfile.TemporaryDirectory() as tmp:
        js = pathlib.Path(tmp) / "run.js"
        data = pathlib.Path(tmp) / "calls.json"
        js.write_text(RUNNER, encoding="utf-8")
        data.write_text(json.dumps([[n, list(a)] for n, a in calls]), encoding="utf-8")
        proc = run_node(js, CRM_CORE_JS, SHARED_JS, data)
    assert proc.returncode == 0, proc.stderr[-3000:]
    res = last_json_line(proc.stdout)
    errors = [r["error"] for r in res if "error" in r]
    assert not errors, errors
    return [r["ok"] for r in res]


def one(name, *args):
    return call((name, args))[0]


def plus_days(n):
    import datetime
    return (datetime.date(2026, 11, 4) + datetime.timedelta(days=n)).isoformat()


@pytest.mark.parametrize("days,want", [
    (0, "today"), (1, "tomorrow"), (2, "in 2 days"), (6, "in 6 days"), (7, "in a week"), (13, "in a week"),
    (14, "in 2 weeks"), (20, "in 2 weeks"), (21, "in 3 weeks"), (29, "in 3 weeks"), (30, "in about a month"),
    (44, "in about a month"), (45, "about a month"), (105, "about 3 months"), (364, "about 11 months"),
    (365, "about a year"), (730, "about 2 years"), (-3, ""),
])
def test_fmt_rel(days, want):
    assert one("fmtRel", plus_days(days), TODAY) == want


def test_fmt_day_shows_the_year_only_across_a_year_boundary():
    assert call(("fmtDay", ["2026-11-09", TODAY]), ("fmtDay", ["2027-01-11", TODAY]),
                ("fmtDay", ["2026-11-09T23:30:00-06:00", TODAY])) == \
        ["Mon, Nov 9", "Mon, Jan 11, 2027", "Mon, Nov 9"]


def test_done_words_name_who_pressed_done_else_just_done_with_its_day():
    """#1011: a done row reads "Done by <name> · <day>"; a row closed before anyone was recorded (a
    logged call closed it, or the login is gone) reads "Done · <day>"; no date, no day."""
    assert call(("doneWords", ["Avery Quill", "2026-11-04T15:00:00Z", TODAY]),
                ("doneWords", [None, "2026-11-02T15:00:00Z", TODAY]),
                ("doneWords", ["", "2026-11-02T15:00:00Z", TODAY]),
                ("doneWords", ["Sam Seller", None, TODAY]),
                ("doneWords", [None, None, TODAY])) == \
        ["Done by Avery Quill \u00b7 Wed, Nov 4", "Done \u00b7 Mon, Nov 2", "Done \u00b7 Mon, Nov 2", "Done by Sam Seller", "Done"]


def test_fmt_month_day_is_the_date_as_written_with_the_year_only_in_another_year():
    """#810: one month-day formatter for Contacts' "Monthly until Dec 31" pill and the contact page's
    follow-up lines (they had a copy each). A date as written: no clock, no time zone."""
    assert call(("fmtMonthDay", ["2026-12-31", TODAY]), ("fmtMonthDay", ["2027-01-31", TODAY]),
                ("fmtMonthDay", ["2026-03-01", TODAY]), ("fmtMonthDay", ["2027-01-31", ""]),
                ("fmtMonthDay", ["", TODAY]), ("fmtMonthDay", [None, TODAY])) ==         ["Dec 31", "Jan 31, 2027", "Mar 1", "Jan 31", "", ""]


@pytest.mark.parametrize("e164,want", [
    ("+19135550199", "913-555-0199"),
    ("+447911123456", "+447911123456"),          # not a US number: shown as given, never a made-up US one
    (None, "Unknown number"),
    ("", "Unknown number"),
])
def test_an_unknown_calls_number_reads_as_the_phone_pages_show_it(e164, want):
    assert one("callWords", {"from_e164": e164, "occurred_at": "2026-11-03T16:42:00-06:00"})["phone"] == want


def test_chip_dates():
    assert call(("chipDate", ["week", TODAY]), ("chipDate", ["month", TODAY]), ("chipDate", ["3months", TODAY]),
                ("chipDate", ["month", "2027-01-31"]), ("chipDate", ["month", "2028-01-31"]),
                ("chipDate", ["3months", "2026-11-30"])) == \
        ["2026-11-11", "2026-12-04", "2027-02-04", "2027-02-28", "2028-02-29", "2027-02-28"]


@pytest.mark.parametrize("choice,row_week,today", [
    ("1_week", "2026-11-02", "2026-11-04"), ("2_weeks", "2026-11-02", "2026-11-04"),
    ("1_month", "2026-11-02", "2026-11-04"), ("3_months", "2026-11-02", "2026-11-04"),
    ("1_month", "2027-01-25", "2027-01-31"),          # Feb 28 (clamped) is a Sunday: its Monday is Feb 22
    ("3_months", "2026-11-30", "2026-11-30"),         # Feb 28, 2027: Monday Feb 22
    ("1_week", "2026-12-28", "2026-12-31"),           # across the year: Jan 4, 2027
    ("2026-11-12", "2026-11-02", "2026-11-04"),       # a Thursday: its Monday, Nov 9
    ("2026-11-16", "2026-11-02", "2026-11-04"),       # a Monday stays
])
def test_the_custom_cadence_picker_names_the_week_the_server_will_keep(choice, row_week, today):
    """#1107: the picker's "Week of" words are the server's own rule (bd/return_weeks.parse), so the week a
    salesperson reads is the week that is saved."""
    from bd import return_weeks
    assert one("cadenceWeek", choice, row_week, today) == return_weeks.parse(choice, row_week, today).isoformat()


def test_back_words_name_the_return_week_with_the_year_only_in_another_year():
    assert call(("backWords", ["2026-11-16", TODAY]), ("backWords", ["2027-01-04", TODAY])) == \
        ["Back the week of Nov 16", "Back the week of Jan 4, 2027"]


def test_weeks_left():
    assert call(("weeksLeft", [TODAY]), ("weeksLeft", ["2026-12-31"]), ("weeksLeft", ["2027-01-01"])) == [8, 1, 52]


def test_pace_words_for_rj_on_dec_15():
    """#1013: RJ read Tue Dec 15, counted from Dec 7: 11 companies done of 35, 12.8 due by today. 11 is 14%
    under Today's pace: red, Behind."""
    p = one("paceWords", {"completed": 11, "required_to_date": 12.8, "target_total": 35, "start": "2026-12-07",
                          "state": "behind"}, "2026-12-15")
    assert (p["pct"], p["target"], p["done"], p["dueToday"], p["delta"]) == (31, 35, 11, 12.8, -2)
    assert p["dueTodayText"] == "12.8"
    assert (p["state"], p["word"], p["short"], p["pill"]) == ("behind", "Behind", "Behind", "danger")
    assert p["lead"] == "2 companies short of Today's pace."
    assert p["sentence"] == "2 companies short of Today's pace. About 1 extra company a week catches up."
    assert p["caption"] == "11 of 35 companies done since Dec 7 · 2 weeks left"


@pytest.mark.parametrize("done, state, word, pill, sentence", [
    (13, "ahead", "Ahead", "ok", "Right on Today's pace."),                       # 13 of 12.8: 0.2 over
    (15, "ahead", "Ahead", "ok", "2 companies more than Today's pace. Nice work."),
    (14, "ahead", "Ahead", "ok", "1 company more than Today's pace. Nice work."),
    (12, "close", "Close", "warn", "1 company short of Today's pace."),           # 6% under
    (11, "behind", "Behind", "danger",
     "2 companies short of Today's pace. About 1 extra company a week catches up."),
])
def test_pace_words_for_each_state(done, state, word, pill, sentence):
    p = one("paceWords", {"completed": done, "required_to_date": 12.8, "target_total": 35, "start": "2026-12-07",
                          "state": state}, "2026-12-15")
    assert (p["state"], p["word"], p["pill"], p["sentence"]) == (state, word, pill, sentence)


def test_todays_pace_shows_in_tenths_so_the_marker_and_the_words_agree():
    """Review of #1013: 4.3 due and 4 done is Close and "1 company short". A marker rounded to "4" would
    read as on pace; it says 4.3. A whole number has no ".0"."""
    close, whole, none = call(
        ("paceWords", [{"completed": 4, "required_to_date": 4.3, "target_total": 85, "state": "close"}, "2026-11-04"]),
        ("paceWords", [{"completed": 10, "required_to_date": 10, "target_total": 44, "state": "ahead"}, "2026-12-07"]),
        ("paceWords", [{"completed": 0, "required_to_date": 0, "target_total": 17, "state": "ahead"}, "2026-12-10"]))
    assert (close["dueToday"], close["dueTodayText"], close["delta"]) == (4.3, "4.3", -1)
    assert close["lead"] == "1 company short of Today's pace."
    assert (whole["dueTodayText"], whole["delta"], whole["lead"]) == ("10", 0, "Right on Today's pace.")
    assert none["dueTodayText"] == "0"


def test_pace_words_work_the_state_out_when_the_answer_has_none():
    """Analytics' interactions_vs_target has no state: the words use the same rule (at Today's pace is
    Ahead, exactly 10% under is Behind, less than 10% under is Close)."""
    at, ten, close, nothing = call(
        ("paceWords", [{"completed": 10, "required_to_date": 10, "target_total": 44}, "2026-12-07"]),
        ("paceWords", [{"completed": 9, "required_to_date": 10, "target_total": 44}, "2026-12-07"]),
        ("paceWords", [{"completed": 12, "required_to_date": 12.8, "target_total": 35}, "2026-12-15"]),
        ("paceWords", [{"completed": 0, "required_to_date": 0, "target_total": 0}, TODAY]))
    assert (at["state"], ten["state"], close["state"]) == ("ahead", "behind", "close")
    assert nothing["state"] == "ahead" and nothing["pct"] == 0 and nothing["sentence"] == "Right on Today's pace."


def test_pace_words_say_this_year_from_january_first_or_without_a_start():
    jan = one("paceWords", {"completed": 1, "required_to_date": 438.8, "target_total": 520, "start": "2026-01-01",
                            "state": "behind"}, TODAY)
    none = one("paceWords", {"completed": 1, "required_to_date": 438.8, "target_total": 520}, TODAY)
    assert jan["caption"] == none["caption"] == "1 of 520 companies done this year · 8 weeks left"
    assert jan["sentence"] == "438 companies short of Today's pace. About 55 extra companies a week catches up."


def test_pace_words_for_a_start_in_the_future_and_in_the_new_year():
    soon = one("paceWords", {"completed": 0, "required_to_date": 0, "target_total": 17, "start": "2026-12-20",
                             "state": "ahead"}, "2026-12-10")
    assert (soon["state"], soon["word"], soon["dueToday"]) == ("ahead", "Ahead", 0)
    assert soon["caption"] == "0 of 17 companies done from Dec 20 · 3 weeks left"
    jan = one("paceWords", {"completed": 1, "required_to_date": 1.4, "target_total": 520, "start": "2027-01-01",
                            "state": "behind"}, "2027-01-01")
    assert jan["caption"] == "1 of 520 companies done this year · 52 weeks left"
    one_of = one("paceWords", {"completed": 1, "required_to_date": 0, "target_total": 1, "start": "2026-12-31"},
                 "2026-12-31")
    assert one_of["caption"] == "1 of 1 company done since Dec 31 · 1 week left"


def test_the_caption_says_what_was_done_before_the_crm_when_it_counts():
    """#1014 (P7): the pace already adds the number (`completed` holds it); the caption says so. At 0, or
    once the year has moved on (the server sends 0), it says nothing about it."""
    rj, zero, gone, bad = call(
        ("paceWords", [{"completed": 31, "done_before_crm": 20, "required_to_date": 32.8, "target_total": 55,
                        "start": "2026-11-23", "state": "close"}, "2026-12-15"]),
        ("paceWords", [{"completed": 11, "done_before_crm": 0, "required_to_date": 32.8, "target_total": 55,
                        "start": "2026-11-23", "state": "behind"}, "2026-12-15"]),
        ("paceWords", [{"completed": 0, "done_before_crm": 0, "required_to_date": 1.4, "target_total": 520,
                        "start": "2027-01-01", "state": "behind"}, "2027-01-01"]),
        ("paceWords", [{"completed": 1, "done_before_crm": "<b>", "required_to_date": 1, "target_total": 35,
                        "start": "2026-12-07"}, "2026-12-15"]))
    assert rj["caption"] == "31 of 55 companies done since Nov 23 · includes 20 done before the CRM · 2 weeks left"
    assert (rj["done"], rj["word"]) == (31, "Close")
    assert zero["caption"] == "11 of 55 companies done since Nov 23 · 2 weeks left"
    assert gone["caption"] == "0 of 520 companies done this year · 52 weeks left"
    assert "before the CRM" not in bad["caption"]
    one_co = one("paceWords", {"completed": 1, "done_before_crm": 1, "required_to_date": 0, "target_total": 17,
                               "start": "2026-12-20"}, "2026-12-10")
    assert one_co["caption"] == "1 of 17 companies done from Dec 20 · includes 1 done before the CRM · 3 weeks left"
    half = one("paceWords", {"completed": 3, "done_before_crm": 2.5, "required_to_date": 1, "target_total": 35,
                            "start": "2026-12-07"}, "2026-12-15")   # never a part company
    assert "before the CRM" not in half["caption"]


def test_a_pace_date_in_words():
    assert call(("fmtBizDate", ["2026-12-07", "monthday"]), ("fmtBizDate", ["2027-03-08", "monthday"]),
                ("fmtBizDate", ["", "monthday"])) == ["Dec 7", "Mar 8", "—"]


def test_the_values_are_numbers_from_any_answer():
    p = one("paceWords", {"completed": "11", "required_to_date": "12.8", "target_total": "35", "state": "<b>"},
            "2026-12-15")
    assert (p["done"], p["target"], p["state"]) == (11, 35, "behind"), "an unknown state is worked out again"


@pytest.mark.parametrize("iso,want", [
    ("2026-11-04T11:59:00-06:00", "Good morning"), ("2026-11-04T12:00:00-06:00", "Good afternoon"),
    ("2026-11-04T16:59:00-06:00", "Good afternoon"), ("2026-11-04T17:00:00-06:00", "Good evening"),
])
def test_greeting(iso, want):
    assert one("greeting", iso) == want


def test_status_pill_precedence():
    """Key account > Maintenance > none. No "Possible duplicate" and no "Needs confirming" pill anywhere
    (Hanz, 2026-12-02): a flagged or unconfirmed person falls through to the next pill."""
    dup, nc, key, key_reason, maint, none = call(
        ("statusPill", [{"duplicate_of": {"contact_id": 3}, "confirmed": False, "importance": 3}, []]),
        ("statusPill", [{"confirmed": False, "importance": 1, "category": "maintenance"}, []]),
        ("statusPill", [{"importance": 3, "category": "maintenance"}, []]),
        ("statusPill", [{"importance": 1}, ["Key account."]]),
        ("statusPill", [{"category": "maintenance"}, []]),
        ("statusPill", [{"category": "bd", "confirmed": True}, []]))
    assert "pill-info" in dup and "Key account" in dup
    assert "pill-neutral" in nc and "Maintenance" in nc
    assert "pill-info" in key and "Key account" in key and "Key account" in key_reason
    assert "pill-neutral" in maint and "Maintenance" in maint
    assert none == ""


def test_status_pill_never_says_possible_duplicate_or_needs_confirming():
    """Hanz, 2026-12-02: neither badge on the Contacts list, This Week or the contact page."""
    dup, nc, both = call(
        ("statusPill", [{"duplicate_of": {"contact_id": 3}, "category": "bd"}, []]),
        ("statusPill", [{"confirmed": False, "category": "bd"}, ["Needs confirming: still the right person?"]]),
        ("statusPill", [{"duplicate_of": {"contact_id": 3}, "confirmed": False}, []]))
    assert (dup, nc, both) == ("", "", "")


def test_status_pill_for_a_pinned_task_drops_only_the_neutral_maintenance_pill():
    dup, nc, key, maint, plain = call(
        ("statusPill", [{"duplicate_of": {"contact_id": 3}, "category": "maintenance"}, [], True]),
        ("statusPill", [{"confirmed": False, "category": "maintenance"}, [], True]),
        ("statusPill", [{"importance": 3, "category": "maintenance"}, [], True]),
        ("statusPill", [{"category": "maintenance"}, [], True]),
        ("statusPill", [{"category": "maintenance"}, [], False]))
    assert dup == "" and nc == "" and "Key account" in key
    assert maint == "", "the neutral pill would repeat Maintenance . due"
    assert "pill-neutral" in plain


def test_kind_pill_and_first_reason():
    fu, new, reason, none = call(
        ("kindPill", [{"kind": "followup"}]), ("kindPill", [{"kind": "new"}]),
        ("firstReason", [{"reasons": ["Key account", "Needs confirming the person", "Promised a call by Fri, Nov 6."]}]),
        ("firstReason", [{"reasons": ["Key account"]}]))
    assert "pill-outline" in fu and "Follow-up" in fu and "New" in new
    assert reason == "Promised a call by Fri, Nov 6"
    assert none == ""


def test_an_old_star_reason_is_never_the_rows_reason():
    """Accounts have no star (#1010): a row built before then still holds the reason "Starred account";
    the page skips it, as it skips "Key account", so the next real reason (or none) is shown."""
    after, alone, lower = call(
        ("firstReason", [{"reasons": ["Starred account", "Key account", "Last live talk 7 months ago"]}]),
        ("firstReason", [{"reasons": ["Starred account"]}]),
        ("firstReason", [{"reason": "starred account."}]))
    assert (after, alone, lower) == ("Last live talk 7 months ago", "", "")


def test_plural_count_duration_tel():
    p1, p2, c, d1, d2, d3, tel, tel2 = call(
        ("plural", [1, "call"]), ("plural", [1234, "call"]), ("fmtCount", [1234567]),
        ("fmtDuration", [360]), ("fmtDuration", [95]), ("fmtDuration", [45]),
        ("telHref", [{"phone": "816.555.0102"}]), ("telHref", ["(913) 555-0117"]))
    assert (p1, p2, c) == ("1 call", "1,234 calls", "1,234,567")
    assert (d1, d2, d3) == ("6 min", "1 min 35 s", "45 s")
    assert (tel, tel2) == ("tel:+18165550102", "tel:+19135550117")


def test_avatar_escapes_its_text_and_hides_from_screen_readers():
    html = one("avatarHTML", "<b>Bo</b> X", "sm", "done")
    assert "<b>" not in html and "&lt;" in html
    assert 'aria-hidden="true"' in html and "avatar avatar-sm" in html and "avatar-badge" in html


# A person is named once, by the tool's crm-core.js: BD's pages show the same name, initials and
# colour as the proposal tool's board. Expected values by hand from crm-core's rules (first and last
# word; colour keyed on the first name), and checked against TWCrm itself.
@pytest.mark.parametrize("who,name,initials", [
    ("dana.whitfield@example.com", "Dana Whitfield", "DW"),
    ({"name": "Marcus Ebner", "email": "m.e@example.com"}, "Marcus Ebner", "ME"),
    ({"email": "avery.quill@example.com"}, "Avery Quill", "AQ"),
    ("Dr. Ian Pruitt", "Dr. Ian Pruitt", "IP"),
])
def test_bd_names_a_person_the_way_the_tool_does(who, name, initials):
    got_name, got_ini, crm_ini, html, colour = call(
        ("nameOf", [who]), ("initialsOf", [who]), ("TWCrm.initialsOf", [name]),
        ("avatarHTML", [who]), ("TWCrm.colorOf", [name]))
    assert (got_name, got_ini) == (name, initials)
    assert got_ini == crm_ini
    assert 'style="background:%s"' % colour in html, "the avatar's colour is crm-core's"
    assert ">%s<" % initials in html


def test_one_person_is_one_colour_whatever_bd_knows_them_by():
    a, b = call(("avatarHTML", ["kyle.loseke@example.com"]), ("avatarHTML", [{"name": "Kyle Loseke"}]))
    colour = lambda h: h.split('style="background:', 1)[1].split('"', 1)[0]
    assert colour(a) == colour(b)


def test_initials_leave_out_titles_and_suffixes():
    got = call(("initialsOf", ["Dr. Ian Pruitt"]), ("initialsOf", ["Dana Whitfield"]),
               ("initialsOf", ["avery@example.com"]), ("initialsOf", ["Ray Duchene Jr."]),
               ("initialsOf", ["Mrs Ana de la Cruz"]), ("initialsOf", ["Dr."]), ("initialsOf", [""]),
               ("initialsOf", ["Drew Penn"]))
    assert got == ["IP", "DW", "A", "RD", "AC", "D", "", "DP"]
    # the avatar shows the same letters
    assert ">IP<" in one("avatarHTML", "Dr. Ian Pruitt").replace(" ", "")


def test_pill_is_shared_and_escapes_its_text():
    ok, plain = call(("pill", ["ok", "Added to BD", "check"]), ("pill", ["neutral", "<i>x</i>"]))
    assert ok.startswith('<span class="pill pill-ok">') and "Added to BD" in ok
    assert plain == '<span class="pill pill-neutral">&lt;i&gt;x&lt;/i&gt;</span>'


def test_store_without_storage_reads_null_and_never_throws():
    got, wrote = call(("store.get", ["x"]), ("store.set", ["x", 1]))
    assert got is None and wrote is False

# A menu item's href is written into an <a>. Only a same-site path, mailto: or tel: survives; anything
# else (a contact's website typed as javascript:, a data: URL, another site) leaves a plain button.
@pytest.mark.parametrize("href,want", [
    ("/bd/contacts.html?id=7", "/bd/contacts.html?id=7"),
    ("mailto:rowan.pike@example.com", "mailto:rowan.pike@example.com"),
    ("tel:+18165550102", "tel:+18165550102"),
    ("javascript:alert(1)", ""), (" JavaScript:alert(1)", ""), ("data:text/html,<b>x</b>", ""),
    ("//evil.example/x", ""), ("/\\evil.example/x", ""), ("https://example.com", ""),
    ("/bd/\tx", ""), ("vbscript:x", ""), ("", ""), (None, ""),
])
def test_a_menu_href_is_a_site_path_mailto_or_tel(href, want):
    assert one("safeHref", href) == want


# The envelope opens a Gmail new-email window (Hanz, 2026-12-09: "we all use google workspace"),
# addressed to the person and signed in as the CRM user's own account. Anything after a "?" in a stored
# email is dropped, and a value that is not an address gives no link at all.
@pytest.mark.parametrize("email,me,want", [
    ("dana@prairie.example.com", "avery@wetreadwell.com",
     "https://mail.google.com/mail/?view=cm&fs=1&to=dana%40prairie.example.com&authuser=avery%40wetreadwell.com"),
    ("dana@prairie.example.com", None, "https://mail.google.com/mail/?view=cm&fs=1&to=dana%40prairie.example.com"),
    (" dana@prairie.example.com?bcc=x@y.example&body=Hi", "",
     "https://mail.google.com/mail/?view=cm&fs=1&to=dana%40prairie.example.com"),
    ("a+b&c@x.example", "not an address", "https://mail.google.com/mail/?view=cm&fs=1&to=a%2Bb%26c%40x.example"),
    ("", "avery@wetreadwell.com", ""), (None, None, ""), ("no-at-sign", None, ""), ("@x.example", None, ""),
    ("dana smith@x.example", None, ""), ("dana@x.example\nBcc: z@y", None, ""), ('d"<x>@x.example', None, ""),
])
def test_an_email_link_opens_gmail_addressed_to_the_person(email, me, want):
    assert one("gmailComposeHref", email, me) == want


# With Gmail connected the envelope opens the blank draft's "Open in Gmail" address the server answered
# (Hanz, 2026-12-09). Only a page of Gmail itself is followed; anything else sends the new tab to the
# envelope's own full-page window instead.
@pytest.mark.parametrize("url,want", [
    ("https://mail.google.com/mail/?authuser=avery@wetreadwell.com#drafts?compose=18c2f3a9b7d4e1f0",
     "https://mail.google.com/mail/?authuser=avery@wetreadwell.com#drafts?compose=18c2f3a9b7d4e1f0"),
    ("https://evil.example.com/mail/", ""), ("http://mail.google.com/mail/", ""),
    ("https://mail.google.com.evil.example/mail/", ""), ("javascript:alert(1)", ""),
    ("https://mail.google.com/mail/?x=1\nInjected", ""), ("https://mail.google.com/mail/ x", ""), ("", ""), (None, ""),
])
def test_only_a_gmail_address_is_opened_for_a_blank_draft(url, want):
    assert one("gmail.draftUrl", url) == want


# ── what the BD pages share (#808: one copy instead of one in each page script) ─────────────────
def test_err_text_names_the_first_field_else_the_message():
    assert call(("errText", [{"fields": {"phone": "Use a phone number.", "email": "Use an email."},
                              "message": "Fix the fields."}]),
                ("errText", [{"fields": {}, "message": "That contact does not exist."}]),
                ("errText", [{}]), ("errText", [None])) == \
        ["Use a phone number.", "That contact does not exist.", "Something went wrong.", "Something went wrong."]


def test_page_href_puts_one_id_on_a_bd_page_through_safe_href():
    assert call(("pageHref", ["/bd/contact.html?id=", 21]),
                ("pageHref", ["/bd/contact.html?id=", 21, "&from=week"]),
                ("pageHref", ["/bd/contact.html?id=", "21&owner=2"]),
                ("pageHref", ["javascript:alert(1)//", 21])) == \
        ["/bd/contact.html?id=21", "/bd/contact.html?id=21&from=week", "/bd/contact.html?id=21%26owner%3D2", ""]


def test_with_role_keeps_each_person_once_in_the_lists_order():
    users = [{"id": 2, "name": "Blair Fenn", "role": "salesperson"}, {"id": 4, "name": "Devon Hale", "role": "manager"},
             {"id": 1, "name": "Avery Quill", "role": "salesperson"}, {"id": 2, "name": "Blair Fenn", "role": "salesperson"},
             {"id": 3, "name": "Casey Moret", "role": "assistant"}, {"id": None, "name": "Jules", "role": "salesperson"}]
    sales, both, nobody = call(("withRole", [users, ["salesperson"]]), ("withRole", [users, ["salesperson", "manager"]]),
                               ("withRole", [None, ["salesperson"]]))
    assert [u["name"] for u in sales] == ["Blair Fenn", "Avery Quill"]
    assert [u["name"] for u in both] == ["Blair Fenn", "Devon Hale", "Avery Quill"]
    assert nobody == []


@pytest.mark.parametrize("seconds,want", [(None, ""), (0, ""), (-5, ""), ("soon", ""), (35, "35 s"), (40, "40 s"),
                                          (59.4, "59 s"), (60, "1 min"), (95, "2 min"), (420, "7 min")])
def test_a_logged_entrys_length_is_whole_minutes_from_a_minute_up(seconds, want):
    assert one("fmtMinutes", seconds) == want


def test_a_pick_list_falls_back_to_the_servers_defaults_when_settings_did_not_load():
    """The one fallback copy (BD.setting) holds bd/appsettings.py's defaults for the keys the pages
    read, so a page whose GET /api/bd/settings failed offers what the server would have."""
    from bd import appsettings
    server = appsettings.defaults()
    keys = list(appsettings.PICK_LISTS) + ["default_frequency"]
    assert call(*[("setting", [None, k]) for k in keys]) == [server[k] for k in keys]
    assert call(("setting", [{"stages": ["Met"]}, "stages"]), ("setting", [{"stages": []}, "stages"]),
                ("setting", [{"default_frequency": {"maintenance": 6}}, "default_frequency"]),
                ("setting", [{"default_frequency": {}}, "default_frequency"])) == \
        [["Met"], ["Meeting Set", "Met", "Proposal", "Won"], {"maintenance": 6}, {"maintenance": 3}]


# ── the pager (Contacts, 25 account rows a page; the pattern of Plan vs Actual's #819) ──────────────
GAP = "…"


@pytest.mark.parametrize("page,pages,want", [
    (1, 1, [1]), (1, 2, [1, 2]), (3, 7, [1, 2, 3, 4, 5, 6, 7]),
    (1, 11, [1, 2, 3, 4, 5, GAP, 11]), (4, 11, [1, 2, 3, 4, 5, GAP, 11]),
    (5, 11, [1, GAP, 4, 5, 6, GAP, 11]), (6, 11, [1, GAP, 5, 6, 7, GAP, 11]),
    (8, 11, [1, GAP, 7, 8, 9, 10, 11]), (11, 11, [1, GAP, 7, 8, 9, 10, 11]),
])
def test_page_items_shows_every_page_up_to_seven_else_the_ends_and_around_with_ellipses(page, pages, want):
    assert one("pageItems", page, pages) == want


def test_page_model_splits_26_accounts_into_two_pages_of_25():
    first, second = call(("pageModel", [26, 1, 25]), ("pageModel", [26, 2, 25]))
    assert (first["page"], first["pages"], first["start"], first["end"], first["text"]) == (1, 2, 0, 25, "1–25 of 26")
    assert (first["prev"], first["next"], first["items"]) == (False, True, [1, 2])
    assert (second["page"], second["start"], second["end"], second["text"]) == (2, 25, 26, "26–26 of 26")
    assert (second["prev"], second["next"]) == (True, False)


def test_page_model_counts_the_real_list_and_a_page_past_the_end_is_the_last():
    big, past, zero, odd, fits = call(("pageModel", [256, 1, 25]), ("pageModel", [26, 9, 25]), ("pageModel", [0, 3, 25]),
                                      ("pageModel", [30, -2, 25]), ("pageModel", [25, 1, 25]))
    assert (big["pages"], big["text"], big["items"]) == (11, "1–25 of 256", [1, 2, 3, 4, 5, GAP, 11])
    assert (past["page"], past["start"], past["end"]) == (2, 25, 26)
    assert (zero["page"], zero["pages"], zero["text"], zero["next"]) == (1, 1, "", False)
    assert odd["page"] == 1
    assert (fits["pages"], fits["text"]) == (1, "1–25 of 25")


def test_may_delete_contact_is_the_flag_and_then_an_admin_on_anyone_else_the_owner():
    """BD.mayDeleteContact (#853), the Contacts list's trash icon and the contact page's Delete for
    good: can.delete_contact, then can.admin on anyone, else only a contact the signed-in person owns
    (bd/auth.py may_delete_contact; test_bd_contact_delete checks it against the route)."""
    me = {"id": 1}
    own, theirs, nobodys, no_owner = {"owner": {"id": 1}}, {"owner": {"id": 2}}, {"owner": {"id": None}}, {}
    seller, admin, other = {"delete_contact": True}, {"delete_contact": True, "admin": True}, {"delete_contact": False}
    cases = [
        (seller, me, own, True), (seller, me, theirs, False), (seller, me, nobodys, False),
        (seller, me, no_owner, False), (seller, None, own, False),
        (admin, me, theirs, True), (admin, me, no_owner, True),
        (other, me, own, False), ({"admin": True}, me, own, False), (None, me, own, False), (seller, me, None, False),
        (seller, {"id": "1"}, own, False),
    ]
    got = call(*[("mayDeleteContact", [can, who, contact]) for can, who, contact, _ in cases])
    assert got == [want for *_, want in cases]


def test_no_star_helper_is_left():
    """Accounts have no star since #1010, and the person star became the Primary contact (#1015): BD.starHTML
    / setStar / mayStar / starWords and the person star's helpers are gone; the primary helpers stay."""
    src = pathlib.Path(SHARED_JS).read_text(encoding="utf-8")
    for name in ("starHTML", "setStar", "mayStar", "starWords",
                 "personStarHTML", "setPersonStar", "mayStarPerson", "personStarWords"):
        assert "function %s(" % name not in src and "    %s: %s," % (name, name) not in src, name
    for name in ("primaryHTML", "primaryClass", "setPrimary", "mayMarkPrimary", "primaryWords"):
        assert "    %s: %s," % (name, name) in src, name
    assert "star_account" not in src and "/star" not in src


# ── Primary contacts (#1015, GLOSSARY.md "Primary contact") ─────────────────────────────────────
def test_may_mark_a_primary_contact_is_the_flag_then_an_admin_or_the_contacts_owner():
    """BD.mayMarkPrimary, the primary star on This Week, Contacts and the contact page: can.set_primary
    (the door), then can.admin on anyone, else the contact's owner only, the rule PUT / DELETE
    /api/bd/contacts/{id}/primary apply. Owning the ACCOUNT is not enough."""
    me, avery, blair = {"id": 1}, {"id": 1}, {"id": 2}
    seller, admin, other = {"set_primary": True}, {"set_primary": True, "admin": True}, {"set_primary": False}
    cases = [
        (seller, me, avery, True), (seller, me, blair, False), (seller, me, None, False),
        (seller, None, avery, False), (seller, {"id": "1"}, avery, False), (seller, {}, avery, False),
        (admin, me, blair, True), (admin, me, None, True),
        (other, me, avery, False), ({"admin": True}, me, avery, False), (None, me, avery, False),
        ({"star_account": True}, me, avery, False),
    ]
    got = call(*[("mayMarkPrimary", [can, who, owner]) for can, who, owner, _ in cases])
    assert got == [want for *_, want in cases]


def test_the_primary_star_is_a_toggle_for_who_may_press_it_else_a_plain_star_when_on_else_nothing():
    nora = {"id": 31, "name": "Nora Lindqvist", "primary": False}
    off, on, plain, none = call(("primaryHTML", [nora, True, "Kaw Valley Cold Storage", "wk-ps-1"]),
                                ("primaryHTML", [dict(nora, primary=True), True, "Kaw Valley Cold Storage", ""]),
                                ("primaryHTML", [dict(nora, primary=True), False, "Kaw Valley Cold Storage"]),
                                ("primaryHTML", [nora, False, "Kaw Valley Cold Storage"]))
    assert off.startswith('<button type="button" class="btn btn-icon btn-sm bd-star bd-pstar" id="wk-ps-1"')
    for want in ('data-act="primary-person"', 'data-contact-primary="31"', 'aria-pressed="false"',
                 'aria-label="Primary contact: Nora Lindqvist"', 'title="Make a primary contact at Kaw Valley Cold Storage"'):
        assert want in off, want
    assert 'class="btn btn-icon btn-sm bd-star bd-pstar is-on"' in on and 'aria-pressed="true"' in on and " id=" not in on
    assert 'title="Primary contact at Kaw Valley Cold Storage. Click to take it off."' in on
    assert plain.startswith('<span class="bd-star bd-pstar is-on is-static" role="img" aria-label="Primary contact"')
    assert "<button" not in plain and none == ""
    esc = call(("primaryHTML", [{"id": "<x>", "name": "<b>Al</b>", "primary": True}, True, "<i>Co</i>", "a\"b"]))[0]
    assert "<b>" not in esc and "<i>" not in esc and "<x>" not in esc and 'id="a\"b"' not in esc


def test_a_primary_contacts_line_is_marked_gold():
    assert call(("primaryClass", [{"primary": True}]), ("primaryClass", [{"primary": False}]),
                ("primaryClass", [None]), ("primaryClass", [{}])) == [" is-primary", "", "", ""]


def test_the_primary_words_say_what_changed():
    got = call(("primaryWords", ["Nora Lindqvist", "Kaw Valley Cold Storage", True]),
               ("primaryWords", ["Nora Lindqvist", "", True]),
               ("primaryWords", ["Nora Lindqvist", "Kaw Valley Cold Storage", False]))
    assert got == [
        "Nora Lindqvist is now a primary contact at Kaw Valley Cold Storage.",
        "Nora Lindqvist is now a primary contact.",
        "Nora Lindqvist is no longer a primary contact.",
    ]


def test_the_history_has_words_for_a_primary_contact():
    src = pathlib.Path(SHARED_JS).read_text(encoding="utf-8")
    assert 'contact_made_primary: "made this a primary contact"' in src
    assert 'contact_primary_removed: "took this off the primary contacts"' in src
    assert "contact_starred" not in src


@pytest.mark.parametrize("raw,want", [
    ("2", 2), ("11", 11), ("999999", 999999), (None, 1), ("", 1), ("0", 1), ("-3", 1), ("2.5", 1), ("abc", 1),
    ("02", 1), ("1000000", 1), (" 3", 1),
])
def test_page_param_reads_a_whole_page_number_from_the_address_else_page_1(raw, want):
    assert one("pageParam", raw) == want


# ── the recorder chip's words (#852): BD.recorder.view(rec) ──────────────────────────────────────
def view(rec):
    return one("recorder.view", rec)


def test_each_gmail_connect_result_is_said_in_plain_words():
    """The ?gmail= result Google's trip comes back with (api-contract.md, the callback), one sentence
    each; a value the server never sends says nothing."""
    codes = ["connected", "denied", "expired", "missing_permission", "not_allowed", "wrong_account", "failed", "off",
             "bogus", "__proto__"]
    got = dict(zip(codes, call(*[("gmail.resultWords", (c,)) for c in codes])))
    assert got["connected"] == {"kind": "ok", "text": "Gmail connected. Follow-up emails now save to your Gmail drafts."}
    assert got["off"] == {"kind": "error", "text": "Gmail drafts are not set up on this server yet."},         "the server's own sentence for the feature being off"
    assert got["denied"]["kind"] == "info"
    for c in ("expired", "missing_permission", "not_allowed", "wrong_account", "failed"):
        assert got[c]["kind"] == "error" and got[c]["text"], c
    assert got["bogus"] is None and got["__proto__"] is None
    words = " ".join(v["text"] for v in got.values() if v)
    assert "\u2014" not in words, "no em dashes"
    assert "send" not in got["connected"]["text"].lower(), "the CRM never sends"


def test_the_recorder_chip_reads_the_state_in_plain_words():
    on = view({"state": "on", "last_seen_at": "2026-11-04T10:05:12-06:00", "computer_names": ["QUILL-PC"]})
    assert (on["cls"], on["label"], on["sub"], on["sub_short"]) == ("is-on", "Recorder connected", "", "")
    assert on["help"] == ["The Call recorder is running on QUILL-PC. Calls you start here with a Call button are recorded."]
    two = view({"state": "on", "last_seen_at": "2026-11-04T10:05:12-06:00", "computer_names": ["QUILL-LAPTOP", "QUILL-PC"]})
    assert two["help"][0].startswith("The Call recorder is running on QUILL-LAPTOP and QUILL-PC.")
    unnamed = view({"state": "on", "last_seen_at": "2026-11-04T10:05:12-06:00", "computer_names": []})
    assert unnamed["help"][0].startswith("The Call recorder is running on your PC.")

    seen = view({"state": "off", "last_seen_at": "2026-11-03T14:05:00-06:00", "computer_names": ["QUILL-PC"]})
    assert (seen["cls"], seen["label"], seen["sub"]) == ("is-off", "Recorder not connected",
                                                         "last seen Nov 3, 2026, 2:05 PM CST")
    assert seen["sub_short"] == "last seen Nov 3, 2:05 PM", "the phone's shorter line: no year, no time zone"
    assert seen["help"] == ["Last checked in Nov 3, 2026, 2:05 PM CST on QUILL-PC.",
                            "Start it on that PC: double-click Start Call Recorder, or sign out of Windows and back in."]
    seen_unnamed = view({"state": "off", "last_seen_at": "2026-11-03T14:05:00-06:00"})
    assert seen_unnamed["help"][0] == "Last checked in Nov 3, 2026, 2:05 PM CST."

    never = view({"state": "off", "last_seen_at": None, "computer_names": []})
    assert (never["cls"], never["label"], never["sub"]) == ("is-off", "Recorder not connected", "never connected")
    assert never["sub_short"] == "never connected"
    assert never["help"] == ["Your recorder has never connected. Install the Call recorder on this PC and paste "
                             "your recorder key into its settings."]

    none = view({"state": "none", "last_seen_at": None, "computer_names": []})
    assert (none["cls"], none["label"], none["sub"], none["sub_short"]) == ("is-none", "Recorder not set up", "", "")
    assert none["help"] == ["You don't have a recorder key yet. Ask the super admin for one, then install the "
                            "Call recorder on this PC.",
                            "Calls still dial and the after-a-call box still opens."]
    for v in (on, two, seen, never, none):
        assert "\u2014" not in " ".join([v["label"], v["sub"], v["sub_short"]] + v["help"]), "no em dashes"
