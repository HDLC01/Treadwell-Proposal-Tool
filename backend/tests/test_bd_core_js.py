"""frontend/bd/js/bd-core.js: the BD rules, as a table of cases run through node.

These functions are the product's rules: the annual pace bar, the cadence chip, the fallback
"next step", the priority score and the Friday pick of 5 new + 5 follow-ups. The backend
(backend/bd/priority.py, backend/bd/pace.py and the Friday batch) must give the same answers, so
this table is the shared spec. Change a row only when the rule changes.

The harness (tests/js/bd/bd-core-harness.js) LIFTS each function out of the file by name with
tests/js/bd/_lib.js, runs every case, then runs the same case through a whole-file VM load and
reports any disagreement.

All dates are Central calendar dates; "today" is always passed in, never read from a clock.
"""
import json
import pathlib

import pytest

from _node import last_json_line, require_node, run_node

ROOT = pathlib.Path(__file__).resolve().parents[2]
CORE = ROOT / "frontend" / "bd" / "js" / "bd-core.js"
HARNESS = pathlib.Path(__file__).resolve().parent / "js" / "bd" / "bd-core-harness.js"

DASH = "—"


# ── builders ────────────────────────────────────────────────────────────────────────────────
def contact(cid, freq=4, **kw):
    c = {"id": cid, "name": "Person %d" % cid, "category": "bd", "frequency_per_year": freq,
         "confirmed": True, "importance": 1, "last_live_at": None, "last_attempt_at": None,
         "attempts_since_live": 0, "touches_this_year": 0, "promised_date": None,
         "next_step_date": None, "last_quote_date": None}
    c.update(kw)
    return c


_next_iid = [5000]


def act(cid, kind, at, outcome=None, **kw):
    _next_iid[0] += 1
    i = {"id": _next_iid[0], "contact_id": cid, "kind": kind, "outcome": outcome,
         "occurred_at": at if "T" in at else at + "T10:00:00-06:00",
         "counts_as_touch": kind in ("meeting", "hosted") or outcome in ("answered", "meeting_set")}
    i.update(kw)
    return i


# ── pace (#1013: companies marked Done, from the person's Pace counts from date) ────────────────
# A pace task is {kind, batch_id, status, done_at, week_start, company_id}: what GET /api/bd/week reads
# off the owner's lists. Its row is its company on its batch (a maintenance task: its company in its
# week, whichever batch); a row is done by company_facts.row_status (BDCore.rowStatus); its done date is
# the latest Central done_at of its done tasks. The count is one per company per week, over the done
# rows whose done date is from the start to today.
# goal = floor(520 x days(start..Dec 31) / days_in_year); required = round(10 x 520 x days(start..today)
# / days_in_year) / 10, never above the goal; pct = round(100 x completed / goal); delta = round(completed
# - required); state: ahead (completed >= required), close (less than 10% under), behind.
def ptask(company, week, done_at=None, status=None, kind="new", batch=None):
    """One task on a list. `done_at` "YYYY-MM-DD" is 10 AM Central that day; status defaults to done
    when there is a done_at, else open. `batch` defaults to one batch per week."""
    if done_at and "T" not in done_at:
        done_at += "T10:00:00-06:00"
    return {"kind": kind, "batch_id": batch if batch is not None else int(week.replace("-", "")),
            "status": status or ("done" if done_at else "open"), "done_at": done_at,
            "week_start": week, "company_id": company}


def done_rows(first_company, days, week):
    """One done row per day in `days` ("YYYY-MM-DD"), companies numbered from `first_company`."""
    return [ptask(first_company + k, week, day) for k, day in enumerate(days)]


# RJ on prod, read Tue Dec 15, 2026 (spec #1009): 10 rows done the week of Dec 7 and 1 so far the week of
# Dec 14, after 5 done the week of Nov 30 (before his Dec 7 start). The rest of Dec 14's list is open, one
# Dec 7 row was taken off (snoozed) and one carried. He shows 11 done, not 78.
RJ_ROWS = (done_rows(1, ["2026-12-%02d" % d for d in (1, 2, 3, 4, 4)], "2026-11-30")
           + done_rows(11, ["2026-12-%02d" % d for d in (7, 7, 8, 8, 9, 9, 10, 10, 11, 11)], "2026-12-07")
           + [ptask(31, "2026-12-07", status="snoozed"), ptask(32, "2026-12-07", status="carried")]
           + [ptask(21, "2026-12-14", "2026-12-14")] + [ptask(c, "2026-12-14") for c in range(22, 31)])
DEC7, DEC14 = "2026-12-07", "2026-12-14"
# RJ's rows with nothing Done before Dec 7 (the release step's check on prod): 10 + 1.
RJ_CRM_ROWS = [t for t in RJ_ROWS if t["week_start"] != "2026-11-30"]
PACE_CASES = [
    ("rj_on_dec_15_counts_11_from_dec_7", [RJ_ROWS, "2026-12-15", DEC7],
     {"start": DEC7, "annual_target": 520, "target_total": 35, "required_to_date": 12.8, "completed": 11,
      "pct": 31, "delta": -2, "state": "behind", "label": "2026 BD Pace: 31% " + DASH + " 2 companies behind pace"}),
    # The goal is rounded DOWN: Nov 23 to Dec 31 is 39 days, 520 x 39 / 365 = 55.6, so 55 (half up: 56).
    ("goal_from_nov_23_is_55_not_56", [[], "2026-11-23", "2026-11-23"],
     {"start": "2026-11-23", "target_total": 55, "required_to_date": 1.4, "completed": 0, "pct": 0, "delta": -2,
      "state": "behind", "label": "2026 BD Pace: 0% " + DASH + " 2 companies behind pace"}),
    # From Nov 23, read Dec 15: 23 days, 32.8 due; the 5 rows done Dec 1 to Dec 4 count too.
    ("from_nov_23_read_dec_15", [RJ_ROWS, "2026-12-15", "2026-11-23"],
     {"target_total": 55, "required_to_date": 32.8, "completed": 16, "pct": 29, "delta": -17, "state": "behind"}),
    ("a_full_year_is_520", [[], "2027-01-01", None],
     {"start": "2027-01-01", "annual_target": 520, "target_total": 520, "required_to_date": 1.4, "completed": 0}),
    ("a_start_of_january_first_is_the_full_year", [[], "2027-01-01", "2027-01-01"],
     {"start": "2027-01-01", "target_total": 520, "required_to_date": 1.4}),
    # A leap year uses 366 days: Jul 1 to Dec 31 is 184 days, 520 x 184 / 366 = 261.4 (over 365: 262.1).
    ("leap_year_uses_366_days", [[], "2028-07-01", "2028-07-01"],
     {"target_total": 261, "required_to_date": 1.4}),
    ("leap_year_dec_31_asks_for_520", [[], "2028-12-31", None],
     {"target_total": 520, "required_to_date": 520.0, "delta": -520}),
    # One per company per week: the same company on the Friday list and a Give me another list of the same
    # week is one; the same company again the next week is another. A Give me another row counts.
    ("one_per_company_per_week", [[ptask(1, DEC7, "2026-12-08", batch=1), ptask(1, DEC7, "2026-12-09", batch=2),
                                   ptask(2, DEC7, "2026-12-09", batch=2), ptask(1, DEC14, "2026-12-14", batch=3)],
                                  "2026-12-15", DEC7],
     {"completed": 3}),
    # Undo reopens a row (done_at cleared): it leaves. Not this week, an archive and a carry never enter.
    ("undone_snoozed_and_carried_rows_never_count", [[ptask(1, DEC7), ptask(2, DEC7, status="snoozed"),
                                                      ptask(3, DEC7, status="carried")], "2026-12-15", DEC7],
     {"completed": 0}),
    # The Central day decides: 05:30Z on Dec 7 is 11:30 PM on Dec 6; 06:30Z on Dec 11 is tomorrow.
    ("central_days_decide", [[ptask(1, DEC7, "2026-12-07T05:30:00Z"), ptask(2, DEC7, "2026-12-07T06:30:00Z"),
                              ptask(3, DEC7, "2026-12-11T05:30:00Z"), ptask(4, DEC7, "2026-12-11T06:30:00Z")],
                             "2026-12-10", DEC7],
     {"completed": 2, "required_to_date": 5.7, "state": "behind"}),
    # A "Due now" (maintenance) row is done only once none of its tasks is open; a BD row once any is done
    # (company_facts.row_status). A maintenance company's tasks of the week are one row, on any batch.
    ("a_row_is_done_by_the_row_rule", [[ptask(5, DEC7, "2026-12-08", kind="maintenance", batch=1),
                                        ptask(5, DEC7, kind="maintenance", batch=1),
                                        ptask(6, DEC7, "2026-12-08", batch=1), ptask(6, DEC7, batch=1),
                                        ptask(7, DEC7, "2026-12-08", kind="maintenance", batch=1),
                                        ptask(7, DEC7, "2026-12-09", kind="maintenance", batch=2)],
                                       "2026-12-15", DEC7],
     {"completed": 2}),
    # A row's done date is its latest done task's: done Dec 5 and Dec 8 is a row done Dec 8.
    ("a_rows_done_date_is_its_latest", [[ptask(8, "2026-11-30", "2026-12-05"), ptask(8, "2026-11-30", "2026-12-08"),
                                         ptask(9, "2026-11-30", "2026-12-05")], "2026-12-15", DEC7],
     {"completed": 1}),
    # A start later than today owes nothing and counts nothing yet: Dec 20 to Dec 31 is 12 days, 17.1 -> 17.
    ("start_after_today_owes_nothing", [[ptask(1, DEC7, "2026-12-09")], "2026-12-10", "2026-12-20"],
     {"start": "2026-12-20", "target_total": 17, "required_to_date": 0.0, "completed": 0, "pct": 0, "delta": 0,
      "state": "ahead", "label": "2026 BD Pace: 0% " + DASH + " right on pace"}),
    # A date from an earlier year is January 1: last year's Done rows are not this year's.
    ("start_last_year_is_january_first", [[ptask(1, "2025-12-08", "2025-12-08"), ptask(2, "2026-01-05", "2026-01-05")],
                                          "2026-02-02", "2025-12-07"],
     {"start": "2026-01-01", "target_total": 520, "required_to_date": 47.0, "completed": 1, "delta": -46}),
    ("a_2026_date_on_jan_first_2027", [[ptask(1, "2026-12-28", "2026-12-30")], "2027-01-01", DEC7],
     {"start": "2027-01-01", "target_total": 520, "completed": 0}),
    # The last day asks for the whole goal, never a tenth more (35.6 exact, held at 35).
    ("dec_31_asks_for_the_whole_goal", [[], "2026-12-31", DEC7],
     {"target_total": 35, "required_to_date": 35.0, "delta": -35}),
    # The state's edges. Dec 1 to Dec 7 is 7 days: 520 x 7 / 365 = 9.97, due 10.0.
    ("exactly_at_todays_pace_is_ahead", [done_rows(1, ["2026-12-0%d" % (1 + k % 7) for k in range(10)], "2026-11-30"),
                                         "2026-12-07", "2026-12-01"],
     {"required_to_date": 10.0, "completed": 10, "target_total": 44, "pct": 23, "delta": 0, "state": "ahead",
      "label": "2026 BD Pace: 23% " + DASH + " right on pace"}),
    ("exactly_ten_percent_under_is_behind", [done_rows(1, ["2026-12-0%d" % (1 + k % 7) for k in range(9)], "2026-11-30"),
                                             "2026-12-07", "2026-12-01"],
     {"required_to_date": 10.0, "completed": 9, "delta": -1, "state": "behind"}),
    # Dec 7 to Dec 15, 12.8 due: 12 is 6% under (close), 11 is 14% under (behind), 13 is over (ahead).
    ("less_than_ten_percent_under_is_close", [done_rows(1, ["2026-12-%02d" % (7 + k % 9) for k in range(12)], DEC7),
                                              "2026-12-15", DEC7],
     {"required_to_date": 12.8, "completed": 12, "pct": 34, "delta": -1, "state": "close",
      "label": "2026 BD Pace: 34% " + DASH + " 1 company behind pace"}),
    # delta is whole companies over Today's pace, rounded DOWN, so it never contradicts the state: Dec 7 to
    # Dec 9 is 4.3 due, and 4 done is close and 1 behind (rounding to the nearest would say "right on pace").
    ("close_by_less_than_one_is_one_behind", [done_rows(1, ["2026-12-%02d" % (7 + k % 3) for k in range(4)], DEC7),
                                              "2026-12-09", DEC7],
     {"required_to_date": 4.3, "completed": 4, "target_total": 35, "pct": 11, "delta": -1, "state": "close",
      "label": "2026 BD Pace: 11% " + DASH + " 1 company behind pace"}),
    ("over_todays_pace_is_ahead", [done_rows(1, ["2026-12-%02d" % (7 + k % 9) for k in range(13)], DEC7),
                                   "2026-12-15", DEC7],
     {"completed": 13, "pct": 37, "delta": 0, "state": "ahead"}),
    ("bad_start_text_is_january_first", [[], "2026-07-02", "not a date"],
     {"start": "2026-01-01", "target_total": 520, "required_to_date": 260.7}),
    # Done before the CRM (#1014, spec #1009 P7): a BD admin's per-person number, added to the Done rows
    # while the start is the person's own stored date in today's year. 0 adds nothing.
    ("done_before_crm_0_adds_nothing", [RJ_ROWS, "2026-12-15", DEC7, 0],
     {"completed": 11, "done_before_crm": 0, "target_total": 35, "state": "behind"}),
    # The release step, read Dec 15: RJ from Nov 23 with 20 done before the CRM and no Done rows before
    # Dec 7 shows 20 + 11 = 31 against 55. 32.8 due: 31 is 5% under, Close, 2 behind.
    ("rj_release_20_from_nov_23_read_dec_15", [RJ_CRM_ROWS, "2026-12-15", "2026-11-23", 20],
     {"start": "2026-11-23", "completed": 31, "done_before_crm": 20, "target_total": 55, "required_to_date": 32.8,
      "pct": 56, "delta": -2, "state": "close", "label": "2026 BD Pace: 56% " + DASH + " 2 companies behind pace"}),
    # A start date from last year: the pace starts the full year again and the number stops counting.
    ("done_before_crm_stops_when_the_year_moves_on", [[ptask(1, "2026-12-28", "2027-01-02")], "2027-01-04",
                                                      "2026-11-23", 20],
     {"start": "2027-01-01", "completed": 1, "done_before_crm": 0, "target_total": 520}),
    ("done_before_crm_needs_a_start_date", [[], "2026-12-15", None, 20],
     {"start": "2026-01-01", "completed": 0, "done_before_crm": 0}),
    ("done_before_crm_waits_for_a_later_years_start", [[], "2026-12-15", "2027-01-04", 20],
     {"start": "2026-01-01", "completed": 0, "done_before_crm": 0}),
    # A start later than today in this year is that year's: the number counts from the day it is set.
    ("done_before_crm_counts_for_a_start_later_this_year", [[], "2026-12-10", "2026-12-20", 20],
     {"start": "2026-12-20", "completed": 20, "done_before_crm": 20, "required_to_date": 0.0, "state": "ahead"}),
    ("done_before_crm_that_is_not_a_whole_number_adds_nothing", [[], "2026-12-15", DEC7, -5],
     {"completed": 0, "done_before_crm": 0}),
    ("done_before_crm_as_text_adds_nothing", [[], "2026-12-15", DEC7, "20"],
     {"completed": 0, "done_before_crm": 0}),
]
# company_facts.row_status (BDCore.rowStatus): a BD row is done once any task is done; a "Due now" row
# is open while any task is open.
ROW_STATUS_CASES = [
    ("bd_any_done", [["open", "done"], False], "done"),
    ("bd_open", [["open", "snoozed"], False], "open"),
    ("bd_carried", [["carried", "snoozed"], False], "carried"),
    ("bd_snoozed", [["snoozed"], False], "snoozed"),
    ("bd_nothing", [[], False], "snoozed"),
    ("due_open_wins", [["done", "open"], True], "open"),
    ("due_done", [["done", "snoozed"], True], "done"),
    ("due_carried", [["carried", "snoozed"], True], "carried"),
]
# The goal (P8): floor(520 x days(start..Dec 31) / days_in_year), the start already effective.
GOAL_CASES = [
    ("nov_23_2026", ["2026-11-23"], 55),            # 55.6, rounded down (half up would say 56)
    ("dec_7_2026", ["2026-12-07"], 35),             # 35.6
    ("jan_1_2027", ["2027-01-01"], 520),
    ("dec_31_2026", ["2026-12-31"], 1),             # 1.42
    ("jul_1_2028_leap", ["2028-07-01"], 261),       # 520 x 184 / 366 = 261.4 (over 365: 262.1)
    ("jan_1_2028_leap", ["2028-01-01"], 520),
]
# The bar's state from completed and Today's pace in tenths: ahead at or above it, close when less than
# 10% under it, behind further under (exactly 10% under is behind).
STATE_CASES = [
    ("at_todays_pace", [10, 100], "ahead"),
    ("over", [11, 100], "ahead"),
    ("exactly_ten_percent_under", [9, 100], "behind"),
    ("just_under", [12, 128], "close"),
    ("further_under", [11, 128], "behind"),
    ("nothing_due", [0, 0], "ahead"),
    ("nothing_done_a_little_due", [0, 4], "behind"),
    ("a_tenth_under_ten_percent", [9, 99], "close"),     # 9 of 9.9 is 9.1% under
    ("a_tenth_over_ten_percent", [9, 101], "behind"),    # 9 of 10.1 is 10.9% under
]


# ── cadence ─────────────────────────────────────────────────────────────────────────────────
MAINT = {"category": "maintenance", "freq": 3}
CADENCE_CASES = [
    ("never_reached", contact(1), "2026-11-04", "never"),
    ("never_even_with_attempts", contact(1, attempts_since_live=3, last_attempt_at="2026-10-01T09:00:00-05:00"), "2026-11-04", "never"),
    # maintenance: due = last touch + 120 days (Jul 1 + 120 = Oct 29)
    ("maintenance_due_day_is_on_track", contact(1, **MAINT, last_live_at="2026-07-01T10:00:00-05:00", touches_this_year=1), "2026-10-29", "on_track"),
    ("maintenance_day_after_due_is_behind", contact(1, **MAINT, last_live_at="2026-07-01T10:00:00-05:00", touches_this_year=1), "2026-10-30", "behind"),
    ("maintenance_three_touches_complete", contact(1, **MAINT, last_live_at="2026-03-01T10:00:00-06:00", touches_this_year=3), "2026-11-04", "complete"),
    ("maintenance_two_touches_not_complete", contact(1, **MAINT, last_live_at="2026-10-01T10:00:00-05:00", touches_this_year=2), "2026-11-04", "on_track"),
    # bd, 4 a year: due = last live + 91 days (Aug 1 + 91 = Oct 31)
    ("bd_on_due_day_on_track", contact(1, 4, last_live_at="2026-08-01T10:00:00-05:00", touches_this_year=2), "2026-10-31", "on_track"),
    ("bd_after_365_over_freq_behind", contact(1, 4, last_live_at="2026-08-01T10:00:00-05:00", touches_this_year=2), "2026-11-01", "behind"),
    ("bd_frequency_met_complete", contact(1, 4, last_live_at="2026-02-01T10:00:00-06:00", touches_this_year=4), "2026-11-04", "complete"),
    ("bd_twice_a_year", contact(1, 2, last_live_at="2026-06-01T10:00:00-05:00", touches_this_year=1), "2026-11-04", "on_track"),
    # Maintenance is complete at 3 touches whatever its frequency says (the workbook's rule).
    ("maintenance_freq_4_complete_at_three", contact(1, 4, category="maintenance", last_live_at="2026-10-01T10:00:00-05:00",
                                                     touches_this_year=3), "2026-11-04", "complete"),
    # Frequency 0 (a bad import row) is the default 4, the same in pace, cadence and score:
    # Aug 1 + 91 = Oct 31, so Nov 4 is behind; 1 touch is not complete.
    ("frequency_zero_is_the_default", contact(1, 0, last_live_at="2026-08-01T10:00:00-05:00", touches_this_year=1), "2026-11-04", "behind"),
    ("frequency_zero_maintenance_needs_three", contact(1, 0, category="maintenance", last_live_at="2026-10-01T10:00:00-05:00",
                                                       touches_this_year=2), "2026-11-04", "on_track"),
]
NEXT_DUE_CASES = [
    ("maintenance_plus_120", contact(1, **MAINT, last_live_at="2026-07-01T10:00:00-05:00"), "2026-10-29"),
    ("bd_four_a_year_plus_91", contact(1, 4, last_live_at="2026-08-01T10:00:00-05:00"), "2026-10-31"),
    ("bd_twice_a_year_plus_182", contact(1, 2, last_live_at="2026-01-12T10:00:00-06:00"), "2026-07-13"),
    ("never_is_null", contact(1), None),
    ("frequency_zero_plus_91", contact(1, 0, last_live_at="2026-08-01T10:00:00-05:00"), "2026-10-31"),
]


# ── the BD cadence: the frequency a contact is held to ─────────────────────────────────────
# BD: the active override (its last day is today or later, the last day itself included), else the
# global cadence: weekly 52, monthly 12, quarterly 4, whatever frequency_per_year says.
# Maintenance: the stored number when it is 1 or more, else 3; never the cadence or an override.
# (case id, contact, global cadence, today, expected frequency)
TODAY = "2026-11-04"
FUTURE, EXPIRED = "2027-01-31", "2026-11-03"
OVR = {"cadence_override": "monthly", "cadence_override_until": FUTURE}
EFFECTIVE_FREQ_CASES = [
    ("bd_quarterly", contact(1), "quarterly", TODAY, 4),
    ("bd_monthly", contact(1), "monthly", TODAY, 12),
    ("bd_weekly", contact(1), "weekly", TODAY, 52),
    ("bd_stored_number_is_ignored", contact(1, 2), "quarterly", TODAY, 4),
    ("bd_stored_number_is_ignored_monthly", contact(1, 52), "monthly", TODAY, 12),
    ("bd_unknown_cadence_is_quarterly", contact(1), "daily", TODAY, 4),
    ("bd_no_cadence_is_quarterly", contact(1), None, TODAY, 4),
    ("bd_inherited_key_is_not_a_cadence", contact(1), "toString", TODAY, 4),
    ("override_beats_global", contact(1, **OVR), "quarterly", TODAY, 12),
    ("override_beats_a_weekly_global", contact(1, cadence_override="quarterly", cadence_override_until=FUTURE), "weekly", TODAY, 4),
    ("override_weekly", contact(1, cadence_override="weekly", cadence_override_until=FUTURE), "quarterly", TODAY, 52),
    ("override_last_day_is_inside", contact(1, cadence_override="monthly", cadence_override_until=TODAY), "quarterly", TODAY, 12),
    ("override_day_after_its_last_day_is_over", contact(1, cadence_override="monthly", cadence_override_until=EXPIRED), "quarterly", TODAY, 4),
    ("expired_override_falls_back_to_the_global", contact(1, cadence_override="monthly", cadence_override_until=EXPIRED), "weekly", TODAY, 52),
    ("override_without_a_last_day_is_ignored", contact(1, cadence_override="monthly"), "quarterly", TODAY, 4),
    ("last_day_without_an_override_is_ignored", contact(1, cadence_override_until=FUTURE), "quarterly", TODAY, 4),
    ("unknown_override_word_is_ignored", contact(1, cadence_override="daily", cadence_override_until=FUTURE), "quarterly", TODAY, 4),
    ("inherited_override_word_is_ignored", contact(1, cadence_override="constructor", cadence_override_until=FUTURE), "monthly", TODAY, 12),
    ("maintenance_keeps_its_number", contact(1, 2, category="maintenance"), "weekly", TODAY, 2),
    ("maintenance_four", contact(1, 4, category="maintenance"), "quarterly", TODAY, 4),
    ("maintenance_zero_is_three", contact(1, 0, category="maintenance"), "weekly", TODAY, 3),
    ("maintenance_missing_is_three", contact(1, None, category="maintenance"), "weekly", TODAY, 3),
    ("maintenance_below_one_is_three", contact(1, 0.5, category="maintenance"), "weekly", TODAY, 3),
    ("maintenance_ignores_an_override", contact(1, 2, category="maintenance", **OVR), "weekly", TODAY, 2),
]
# (case id, contact, global cadence, today, cadence, source)
CADENCE_OF_CASES = [
    ("global", contact(1), "monthly", TODAY, "monthly", "global"),
    ("global_unknown_is_quarterly", contact(1), "never", TODAY, "quarterly", "global"),
    ("override_active", contact(1, **OVR), "weekly", TODAY, "monthly", "override"),
    ("override_last_day", contact(1, cadence_override="weekly", cadence_override_until=TODAY), "monthly", TODAY, "weekly", "override"),
    ("override_expired", contact(1, cadence_override="weekly", cadence_override_until=EXPIRED), "monthly", TODAY, "monthly", "global"),
    ("maintenance_has_none", contact(1, category="maintenance", **OVR), "monthly", TODAY, None, None),
]


# ── follow-ups: when a maintenance contact is due ───────────────────────────────────────────
# These rows pass no clock inputs (no release day), so they are the rule from before #994, which still holds
# for entries dated before release day. MAINTENANCE_CLOCK_CASES below are the rule from release day on.
# last_followup_at = the latest call, voicemail, meeting, hosted, email or text (any outcome,
# never a note) dated on or before today. maintenance_due_date = that day + 120 (maintenance
# only); maintenance_due = never followed up, or the date has come (today counts).
# (case id, category, interactions, today, last follow-up as the timestamp or None, due date, due)
M1 = 1
MAINTENANCE_DUE_CASES = [
    ("never_followed_up_is_due_at_once", "maintenance", [], TODAY, None, None, True),
    ("a_note_alone_is_never_followed_up", "maintenance", [act(M1, "note", "2026-10-30")], TODAY, None, None, True),
    ("due_on_the_120th_day", "maintenance", [act(M1, "call", "2026-07-07", "no_answer")], TODAY,
     "2026-07-07T10:00:00-06:00", "2026-11-04", True),
    ("not_due_the_day_before", "maintenance", [act(M1, "call", "2026-07-08", "no_answer")], TODAY,
     "2026-07-08T10:00:00-06:00", "2026-11-05", False),
    ("an_answered_call_counts", "maintenance", [act(M1, "call", "2026-10-01", "answered")], TODAY,
     "2026-10-01T10:00:00-06:00", "2027-01-29", False),
    ("a_voicemail_counts", "maintenance", [act(M1, "voicemail", "2026-10-01", "voicemail")], TODAY,
     "2026-10-01T10:00:00-06:00", "2027-01-29", False),
    ("an_email_counts", "maintenance", [act(M1, "email", "2026-10-01")], TODAY, "2026-10-01T10:00:00-06:00", "2027-01-29", False),
    ("a_text_counts", "maintenance", [act(M1, "sms", "2026-10-01")], TODAY, "2026-10-01T10:00:00-06:00", "2027-01-29", False),
    ("a_meeting_counts", "maintenance", [act(M1, "meeting", "2026-10-01")], TODAY, "2026-10-01T10:00:00-06:00", "2027-01-29", False),
    ("a_hosted_event_counts", "maintenance", [act(M1, "hosted", "2026-10-01")], TODAY, "2026-10-01T10:00:00-06:00", "2027-01-29", False),
    ("a_later_note_does_not_move_the_date", "maintenance",
     [act(M1, "call", "2026-07-01", "answered"), act(M1, "note", "2026-10-30")], TODAY,
     "2026-07-01T10:00:00-06:00", "2026-10-29", True),
    ("the_latest_follow_up_wins", "maintenance",
     [act(M1, "call", "2026-03-01", "answered"), act(M1, "email", "2026-10-20"), act(M1, "sms", "2026-06-01")], TODAY,
     "2026-10-20T10:00:00-06:00", "2027-02-17", False),
    ("a_follow_up_after_today_is_not_one_yet", "maintenance",
     [act(M1, "call", "2026-07-07", "answered"), act(M1, "email", "2026-12-01")], TODAY,
     "2026-07-07T10:00:00-06:00", "2026-11-04", True),
    ("another_contacts_follow_up_is_not_mine", "maintenance", [act(2, "email", "2026-10-30")], TODAY, None, None, True),
    ("the_day_is_the_central_day", "maintenance", [act(M1, "call", "2026-07-08T03:00:00Z", "answered")], TODAY,
     "2026-07-08T03:00:00Z", "2026-11-04", True),
    ("late_evening_is_still_that_day", "maintenance", [act(M1, "email", "2026-07-07T23:30:00-05:00")], TODAY,
     "2026-07-07T23:30:00-05:00", "2026-11-04", True),
    ("a_bd_contact_has_no_date_and_is_never_due", "bd", [], TODAY, None, None, False),
    ("a_bd_contact_still_has_a_last_follow_up", "bd", [act(M1, "email", "2026-10-01")], TODAY,
     "2026-10-01T10:00:00-06:00", None, False),
]


# ── fallback next action ────────────────────────────────────────────────────────────────────
FALLBACK_CASES = [
    ("answered", ["answered", "", TODAY], "2027-02-17", "Check in again in about 3–4 months"),
    ("meeting_set", ["meeting_set", "", TODAY], "2027-02-17", "Check in again in about 3–4 months"),
    ("meeting_kind", ["meeting", None, TODAY], "2027-02-17", "Check in again in about 3–4 months"),
    ("voicemail", ["voicemail", "Left a voicemail.", TODAY], "2026-11-11", "Try again next week"),
    ("no_answer", ["no_answer", None, TODAY], "2026-11-11", "Try again next week"),
    ("call_me_next_month", ["answered", "Good talk. Call me next month.", TODAY], "2026-12-04", None),
    ("next_month_clamps_jan_31", ["answered", "call me next month", "2026-01-31"], "2026-02-28", None),
    ("in_3_weeks", ["answered", "Try me in 3 weeks", TODAY], "2026-11-25", None),
    ("in_two_weeks_words", ["voicemail", "Assistant said in two weeks", TODAY], "2026-11-18", None),
    ("in_a_couple_of_weeks", ["answered", "check back in a couple of weeks", TODAY], "2026-11-18", None),
    ("in_2_months", ["answered", "Budget opens in 2 months", TODAY], "2027-01-04", None),
    ("after_january", ["answered", "Busy until after January", TODAY], "2027-02-01", None),
    ("after_march_said_in_november", ["answered", "nothing until after March", TODAY], "2027-04-01", None),
    ("after_december_rolls_the_year", ["answered", "after December", TODAY], "2027-01-01", None),
    ("text_beats_voicemail_rule", ["voicemail", "VM said call next month", TODAY], "2026-12-04", None),
]


# ── score ───────────────────────────────────────────────────────────────────────────────────
SCORE_CASES = [
    ("never_contacted_unconfirmed", contact(1, confirmed=False), {}, 48,
     ["Never contacted", "Needs confirming: still the right person?"]),
    ("never_reached_with_tries_key", contact(1, importance=3, attempts_since_live=2,
                                             last_attempt_at="2026-10-20T09:00:00-05:00"), {}, 70,
     ["Never reached after 2 tries", "Key account"]),
    ("tries_capped_at_three", contact(1, attempts_since_live=7, last_attempt_at="2026-10-20T09:00:00-05:00"), {}, 55, None),
    ("promised_past_due", contact(1, last_live_at="2026-10-01T10:00:00-05:00", promised_date="2026-11-02"), {}, None,
     ["Promised a call by Mon, Nov 2"]),
    ("cadence_capped_at_40", contact(1, last_live_at="2025-01-01T10:00:00-06:00"), {}, 40, None),
    ("importance_two_adds_points_not_words", contact(1, importance=2, confirmed=False), {}, 58,
     ["Never contacted", "Needs confirming: still the right person?"]),
    ("recent_quote", contact(1, last_live_at="2026-10-28T10:00:00-05:00", last_quote_date="2026-10-21"), {}, 17,
     ["Recent quote activity (Wed, Oct 21)", "Last live talk 7 days ago; needs 4 a year"]),
    ("old_quote_ignored", contact(1, last_live_at="2026-10-28T10:00:00-05:00", last_quote_date="2026-09-01"), {}, 2, None),
    # A next step or promise dated on or before the last live talk was met by that talk: no +50.
    # Last live 5 days ago (round(30 * 5 / 91.25) = 2), next step due 10 days ago.
    ("stale_next_step_after_live_talk", contact(1, last_live_at="2026-10-30T10:00:00-05:00", next_step_date="2026-10-25"), {}, 2,
     ["Last live talk 5 days ago; needs 4 a year"]),
    ("promise_met_by_live_talk_same_day", contact(1, last_live_at="2026-10-30T10:00:00-05:00", promised_date="2026-10-30"), {}, 2, None),
    ("promise_after_live_talk_still_counts", contact(1, last_live_at="2026-10-30T10:00:00-05:00", promised_date="2026-11-02"), {}, 52,
     ["Promised a call by Mon, Nov 2"]),
    # Frequency 0 scores like the default 4: last live Jan 2 is 306 days, capped at 40.
    ("frequency_zero_scores_like_four", contact(1, 0, last_live_at="2026-01-02T10:00:00-06:00"), {}, 40,
     ["Last live talk 10 months ago; needs 4 a year"]),
    ("maintenance_needs_three", contact(1, 4, category="maintenance", last_live_at="2026-07-01T10:00:00-05:00"), {}, None,
     ["Last live talk 4 months ago; needs 3 a year"]),
]
# Promise windows: due or past +50, within 7 days +25, 8 days 0. Score minus the cadence part
# (last live 2026-10-28 is 7 days before TODAY: round(30 * 7 / 91.25) = 2 points).
PROMISE_CASES = [("past", "2026-11-03", 52), ("today", "2026-11-04", 52), ("in_7_days", "2026-11-11", 27),
                 ("in_8_days", "2026-11-12", 2)]


# ── weekly pick ─────────────────────────────────────────────────────────────────────────────
def news(ids):           # never reached -> "new"; ordered by a descending score via importance
    return [contact(i, confirmed=False, importance=3 if i % 2 else 1) for i in ids]


def follows(ids, base="2026-06-01T10:00:00-05:00"):
    return [contact(i, last_live_at=base, touches_this_year=1) for i in ids]


RECENT = "2026-11-02T09:00:00-06:00"     # 2 days before TODAY: still cooling off
THREE_AGO = "2026-11-01T09:00:00-05:00"  # 3 days before TODAY: eligible again
WEEKLY_CASES = [
    ("five_and_five", [news(range(1, 9)) + follows(range(101, 109)), None, [], TODAY], 10, 5, 5),
    ("short_new_filled_by_followups", [news([1, 2]) + follows(range(101, 111)), None, [], TODAY], 10, 2, 8),
    ("short_followups_filled_by_new", [news(range(1, 11)) + follows([101]), None, [], TODAY], 10, 9, 1),
    ("fewer_than_ten_returns_all", [news([1, 2, 3]) + follows([101, 102]), None, [], TODAY], 5, 3, 2),
    ("open_tasks_excluded", [news(range(1, 9)) + follows(range(101, 109)), None, [1, 3, 5, 101, 103], TODAY], 10, 5, 5),
    # "new" means never had a live talk. Unconfirmed does not change the kind (it adds +8 and a chip).
    ("unconfirmed_with_live_talk_is_followup",
     [[contact(1, confirmed=False, last_live_at="2026-06-01T10:00:00-05:00", touches_this_year=1)], None, [], TODAY], 1, 0, 1),
    # The reviewer's case: every contact unconfirmed (as the workbook imports them), half with a
    # past live talk. The 5 + 5 split must hold.
    ("all_unconfirmed_still_five_and_five",
     [[contact(i, confirmed=False) for i in range(1, 9)] +
      [contact(i, confirmed=False, last_live_at="2026-06-01T10:00:00-05:00", touches_this_year=1) for i in range(101, 109)],
      None, [], TODAY], 10, 5, 5),
]


# ── ties: random, the same all week (Hanz, 2026-12-02) ──────────────────────────────────────
# BD contacts with EQUAL scores are put in a pseudo-random order fixed for the week, not by id (an
# A-Z import tied by id filled every week from the top of the alphabet). The tie key is
# tieKey(week_start, owner, contact) = tieHash("<week>:<owner>:co:<company id>"), or
# "<week>:<owner>:p:<contact id>" for a contact with no company (the prefixes keep company 5000 and
# contact 5000 apart): FNV-1a 32-bit over the UTF-8 bytes, then murmur3's final mix (fmix32), as an
# unsigned integer; the contact id comes last. The values are pinned so the Python twin
# (weekly.tie_hash / weekly.tie_key) cannot drift.
TIE_HASH_CASES = [("empty", "", 2872998923), ("a", "a", 444641715), ("foobar", "foobar", 202221276),
                  ("key", "2026-11-30:7:p:1001", 651594844), ("next_week", "2026-12-07:7:p:1001", 3216076542),
                  ("other_owner", "2026-11-30:8:p:1001", 2241784959), ("no_owner", "2026-11-30::p:1001", 4273440469),
                  ("company", "2026-11-30:7:co:1001", 2901349838), ("person_5000", "2026-11-30:7:p:5000", 756570715),
                  ("company_5000", "2026-11-30:7:co:5000", 3589579351), ("utf8", "café:✓", 772270436)]
# Not a week: the week must be exactly "YYYY-MM-DD" (a real date), in both languages; a timestamp is
# refused, not cut down to its date (weekly.tie_key reads it with bizdate.parse_date).
BAD_WEEKS = ["2026-11-30T09:00:00-06:00", "2026-11-30 10:00", "2026-11-3", "2026-02-30", "11/30/2026",
             "", None, 20261130]
# The published FNV-1a 32-bit test vectors: tieHash is these, through fmix32.
FNV1A_VECTORS = {"": 0x811c9dc5, "a": 0xe40c292c, "foobar": 0xbf9cf968}
TIE_WEEK, TIE_OWNER = "2026-11-30", 7
# 380 made-up people, never contacted, not confirmed: 48 each. Named A to Z by id, as an A-Z import is.
TIES = [contact(i, confirmed=False, name="%s Person %d" % (chr(65 + (i - 1) * 26 // 380), i)) for i in range(1, 381)]
# 40 people at 20 companies, two each, all tied.
TIES_AT_COMPANIES = [contact(i, confirmed=False, company_id=500 + (i + 1) // 2) for i in range(1, 41)]


def fmix32(h):
    h ^= h >> 16
    h = (h * 0x85EBCA6B) & 0xFFFFFFFF
    h ^= h >> 13
    h = (h * 0xC2B2AE35) & 0xFFFFFFFF
    return h ^ (h >> 16)


def tie_cases():
    cases = [{"id": "hash:" + cid, "fn": "tieHash", "args": [text]} for cid, text, _ in TIE_HASH_CASES]
    cases.append({"id": "tiekey", "fn": "tieKey", "args": [TIE_WEEK, TIE_OWNER, {"id": 1001}]})
    cases.append({"id": "tiekey:no_owner", "fn": "tieKey", "args": [TIE_WEEK, None, {"id": 1001}]})
    cases.append({"id": "tiekey:company", "fn": "tieKey", "args": [TIE_WEEK, TIE_OWNER, {"id": 1, "company_id": 1001}]})
    # contact 5000 with no company, and someone at company 5000
    cases.append({"id": "tiekey:person_5000", "fn": "tieKey", "args": [TIE_WEEK, TIE_OWNER, {"id": 5000, "company_id": None}]})
    cases.append({"id": "tiekey:company_5000", "fn": "tieKey", "args": [TIE_WEEK, TIE_OWNER, {"id": 1, "company_id": 5000}]})
    for k, week in enumerate(BAD_WEEKS):
        cases.append({"id": "tiekey:bad:%d" % k, "fn": "tieKey", "args": [week, TIE_OWNER, {"id": 1001}]})
    cases.append({"id": "ties:timestamp_week", "fn": "rankContacts",
                  "args": [TIES[:3], None, [], TODAY, None, "2026-11-30T09:00:00-06:00", TIE_OWNER]})
    for i in (2, 4, 6, 8):                        # the even "new" ones of five_and_five, in TODAY's week
        cases.append({"id": "tiekey:even:%d" % i, "fn": "tieKey", "args": ["2026-11-02", None, {"id": i}]})
    for co in range(501, 521):
        cases.append({"id": "tiekey:company:%d" % co, "fn": "tieKey", "args": [TIE_WEEK, TIE_OWNER, {"company_id": co}]})
    for cid, contacts, week, owner in [("a", TIES, TIE_WEEK, TIE_OWNER), ("a_reversed", TIES[::-1], TIE_WEEK, TIE_OWNER),
                                       ("next_week", TIES, "2026-12-07", TIE_OWNER), ("other_owner", TIES, TIE_WEEK, 8),
                                       ("todays_week", TIES, "2026-11-02", None),
                                       ("companies", TIES_AT_COMPANIES, TIE_WEEK, TIE_OWNER)]:
        cases.append({"id": "ties:" + cid, "fn": "rankContacts", "args": [contacts, None, [], TODAY, None, week, owner]})
    cases.append({"id": "ties:default_week", "fn": "rankContacts", "args": [TIES, None, [], TODAY]})
    cases.append({"id": "ties:weekly", "fn": "pickWeekly", "args": [TIES, None, [], TODAY, 5, 5, None, TIE_WEEK, TIE_OWNER]})
    cases.append({"id": "ties:next", "fn": "pickNext", "args": [TIES, None, [], TODAY, 10, None, TIE_WEEK, TIE_OWNER]})
    return cases


# ── maintenance, pinned to the top ──────────────────────────────────────────────────────────
# A maintenance contact is on the list ONLY when due, as a "maintenance" task above the BD picks
# (most overdue first: the earliest follow-up date, never followed up before any date, then the
# lower id). Not due = excluded from both the Friday build and Give Me 10 More (exclusion 4, checked
# after archived / already in a batch / tried in the last 3 days).
LAST_FU = "2026-07-01T10:00:00-05:00"      # any follow-up timestamp: the reason reads the due date


def mdue(cid, due_date=None, **kw):
    """A DUE maintenance contact as the view hands it over: never followed up when due_date is None."""
    return contact(cid, 3, category="maintenance", maintenance_due=True, maintenance_due_date=due_date,
                   last_followup_at=LAST_FU if due_date else None, **kw)


def mwait(cid, **kw):
    """A maintenance contact that is NOT due yet."""
    return contact(cid, 3, category="maintenance", maintenance_due=False, maintenance_due_date="2027-01-29",
                   last_followup_at="2026-10-01T10:00:00-05:00", **kw)


# (case id, contact, expected kind)
TASK_KIND_CASES = [
    ("due_maintenance", mdue(1, "2026-10-01"), "maintenance"),
    ("due_maintenance_never_followed_up", mdue(1), "maintenance"),
    ("due_maintenance_with_a_live_talk", mdue(1, "2026-10-01", last_live_at="2026-06-01T10:00:00-05:00"), "maintenance"),
    ("not_due_maintenance_keeps_the_old_kind", mwait(1), "new"),
    ("not_due_maintenance_with_a_live_talk", mwait(1, last_live_at="2026-10-01T10:00:00-05:00"), "followup"),
    ("bd_never_reached", contact(1), "new"),
    ("bd_reached", contact(1, last_live_at="2026-10-01T10:00:00-05:00"), "followup"),
    ("bd_ignores_the_due_flag", contact(1, maintenance_due=True), "new"),
    ("bd_unconfirmed_is_still_new", contact(1, confirmed=False), "new"),
]

# (case id, contact, facts, excluded, why)
EXCLUSION_CASES = [
    ("maintenance_not_due", mwait(1), {}, True, "maintenance, not due yet"),
    ("maintenance_field_missing_is_not_due", contact(1, 3, category="maintenance"), {}, True, "maintenance, not due yet"),
    ("maintenance_due_is_in", mdue(1, "2026-10-01"), {}, False, None),
    ("maintenance_never_followed_up_is_in", mdue(1), {}, False, None),
    ("bd_with_a_false_flag_is_in", contact(1, maintenance_due=False), {}, False, None),
    # the order of the exclusions: archived, in a batch, tried in the last 3 days, then this one
    ("archived_comes_first", mwait(1, archived_at="2026-10-01T10:00:00-05:00"), {}, True, "archived"),
    ("open_task_before_not_due", mwait(1), {"has_open_task": True}, True, "already in this week's list"),
    ("tried_recently_before_not_due", mwait(1, last_attempt_at="2026-11-03T09:00:00-06:00"), {}, True, "tried in the last 3 days"),
    ("due_but_tried_recently", mdue(1, "2026-10-01", last_attempt_at="2026-11-03T09:00:00-06:00"), {}, True, "tried in the last 3 days"),
    ("due_but_in_a_batch", mdue(1, "2026-10-01"), {"has_open_task": True}, True, "already in this week's list"),
]

# (case id, contact, today, reason)
DUE_REASON_CASES = [
    ("never_followed_up", mdue(1), TODAY, "No follow-up logged yet"),
    ("due_today", mdue(1, TODAY), TODAY, "Follow-up due today"),
    ("was_due_yesterday", mdue(1, "2026-11-03"), TODAY, "Follow-up was due Tue, Nov 3"),
    ("was_due_weeks_ago", mdue(1, "2026-10-01"), TODAY, "Follow-up was due Thu, Oct 1"),
    ("was_due_last_year", mdue(1, "2025-12-31"), TODAY, "Follow-up was due Wed, Dec 31"),
    ("never_wins_over_a_stray_date", contact(1, 3, category="maintenance", maintenance_due=True,
                                             maintenance_due_date="2026-10-01", last_followup_at=None), TODAY,
     "No follow-up logged yet"),
]

# Contacts as the view hands them over (derived fields set), nothing derived from interactions.
RANK_CONTACTS = [
    mdue(9, "2026-10-20"),
    contact(1, importance=3, confirmed=False),                  # BD, a high score
    mdue(7, "2026-09-01"),                                      # the most overdue
    mdue(5),                                                    # never followed up: before every date
    mdue(3),                                                    # never followed up, lower id than 5
    mwait(11),                                                  # not due: not on the list
    contact(2, last_live_at="2026-10-01T10:00:00-05:00"),       # BD, a low score
    mdue(8, "2026-10-20"),                                      # same date as 9: lower id first
]


# bdSplit(room, settings new, settings follow-ups) -> [new, follow-ups]: the BD room shared in the
# settings' proportion, the new side rounded up (#859)
BD_SPLIT_CASES = [(10, 5, 5), (9, 5, 5), (8, 5, 5), (5, 5, 5), (1, 5, 5), (0, 5, 5), (7, 6, 4), (7, 4, 6),
                  (7, 10, 0), (7, 0, 10), (3, 3, 2), (4, 0, 0), (-1, 5, 5)]
BD_SPLIT_WANT = [[5, 5], [5, 4], [4, 4], [3, 2], [1, 0], [0, 0], [5, 2], [3, 4], [7, 0], [0, 7], [2, 1], [0, 0], [0, 0]]


# Carry-over (#1012, spec #1009 decided 2 and 3): the Friday batch puts last week's open rows on top and
# picks only the room left. pickWeekly's last two arguments are the carried rows and how many of them are
# maintenance rows: the week picks max(0, 10 - carried), its maintenance at most 3 - carried maintenance,
# and new : follow-up share what is left. (case id, (due maintenance, new, follow-ups to pick from),
# carried, carried maintenance, (settings new, follow-ups) or None, (maintenance, new, follow-ups) picked)
CARRY_CASES = [
    ("none", (2, 8, 8), 0, 0, None, (2, 4, 4)),
    ("two_bd", (2, 8, 8), 2, 0, None, (2, 3, 3)),
    ("one_maintenance", (3, 8, 8), 1, 1, None, (2, 4, 3)),
    ("three_maintenance", (5, 8, 8), 3, 3, None, (0, 4, 3)),
    ("four_maintenance", (5, 8, 8), 4, 4, None, (0, 3, 3)),
    ("nine", (3, 8, 8), 9, 0, None, (1, 0, 0)),
    ("ten", (2, 8, 8), 10, 1, None, (0, 0, 0)),
    ("twelve", (2, 8, 8), 12, 0, None, (0, 0, 0)),
    ("custom_split", (2, 8, 8), 3, 1, (3, 2), (2, 0, 0)),
    ("short_side", (0, 1, 10), 4, 0, None, (0, 1, 5)),
]


def carry_args(mix, carried, carried_m, split):
    """pickWeekly's arguments for a CARRY_CASES row."""
    n_new, n_follow = split or (None, None)
    return [pick_mix(*mix), None, [], TODAY, n_new, n_follow, None, None, None, carried, carried_m]


def pick_mix(n_maintenance, n_new, n_follow):
    """Due maintenance contacts 100.., BD 'new' 1.., BD follow-ups 300.. (ids ascending)."""
    return ([mdue(100 + i, "2026-10-%02d" % (1 + i % 20)) for i in range(n_maintenance)] +
            news(range(1, n_new + 1)) + follows(range(300, 300 + n_follow)))


# From interactions: the view's fields are derived by the same call (null interactions = trust the contact).
MAINT_FROM_INTERACTIONS = [
    contact(1, 3, category="maintenance"),                     # never followed up: due, first
    contact(2, 3, category="maintenance"),                     # a call on 2026-06-01: due 2026-09-29
    contact(3, 3, category="maintenance"),                     # an email on 2026-07-07: due today
    contact(4, 3, category="maintenance"),                     # an email on 2026-10-01: not due
    contact(5, 3, category="maintenance"),                     # a note only: still never followed up
    contact(6, 3, category="maintenance"),                     # a follow-up dated tomorrow: not one yet
    contact(7, 4, confirmed=False),                            # BD
]
MAINT_INTERACTIONS = [
    act(2, "call", "2026-06-01", "no_answer"),
    act(3, "email", "2026-07-07"),
    act(4, "email", "2026-10-01"),
    act(5, "note", "2026-10-30"),
    act(6, "email", "2026-11-05"),
]


# The maintenance clock from release day on (#994; GLOSSARY.md "Maintenance follow-up"): the 120 days run from
# the later of the last Real conversation and the round's email To them (`round_emails`); our own voicemails,
# unanswered calls, emails and texts dated from release day on restart nothing. The server's copy is
# contacts_summary.maintenance_clock_at (tests/test_bd_maintenance_clock.py runs a longer table through both).
# (case id, interactions, clock inputs, today, maintenance_due_date, maintenance_due)
CLOCK_RELEASE = "2026-11-01"
MAINTENANCE_CLOCK_CASES = [
    ("our_voicemail_after_release_day_restarts_nothing",
     [act(M1, "call", "2026-07-01", "answered"), act(M1, "voicemail", "2026-11-02", "voicemail")],
     {"release_day": CLOCK_RELEASE, "round_emails": []}, TODAY, "2026-10-29", True),
    ("our_email_after_release_day_restarts_nothing",
     [act(M1, "call", "2026-07-01", "answered"), act(M1, "email", "2026-11-03", direction="out")],
     {"release_day": CLOCK_RELEASE, "round_emails": []}, TODAY, "2026-10-29", True),
    ("an_email_they_sent_restarts_it",
     [act(M1, "call", "2026-07-01", "answered"), act(M1, "email", "2026-11-03", direction="in")],
     {"release_day": CLOCK_RELEASE, "round_emails": []}, TODAY, "2027-03-03", False),
    ("the_rounds_email_restarts_it",
     [act(M1, "call", "2026-07-01", "answered"), act(M1, "voicemail", "2026-11-02", "voicemail")],
     {"release_day": CLOCK_RELEASE, "round_emails": ["2026-11-03T16:00:00Z"]}, TODAY, "2027-03-03", False),
    ("before_release_day_our_voicemail_still_restarts_it",
     [act(M1, "call", "2026-07-01", "answered"), act(M1, "voicemail", "2026-10-01", "voicemail")],
     {"release_day": CLOCK_RELEASE, "round_emails": []}, TODAY, "2027-01-29", False),
]

# Spec #994's due order through the browser twin: Kaw Valley's Nora (last live talk Jul 1, due Oct 29), tried once
# on Monday Nov 2 (after release day Nov 1), and Older Co's Pat (last live talk Jun 1, due Sep 29). Built on Friday
# Nov 6 for the week of Nov 9; the server's copy is test_bd_no_answer_maintenance.py's
# test_one_marked_done_after_its_first_try_comes_back_in_the_normal_due_order. Both are due, most overdue first:
# [Older Co, Kaw Valley]. Without the clock inputs the old rule lets Nora's Nov 2 call restart her 120 days.
DUE_ORDER_CONTACTS = [contact(31, 3, category="maintenance", company_id=17),
                      contact(41, 3, category="maintenance", company_id=40)]
DUE_ORDER_INTERACTIONS = [act(31, "call", "2026-07-01", "answered"), act(41, "call", "2026-06-01", "answered"),
                          act(31, "call", "2026-11-02", "no_answer")]
DUE_ORDER_INPUTS = {"release_day": CLOCK_RELEASE, "round_emails": {}}


# deriveContact end to end: the cadence fields, the derived frequency, and what reads it.
LIVE_OCT1 = [act(1, "call", "2026-10-01", "answered")]
# (case id, args, expected fields)
DERIVE_CASES = [
    ("global_weekly", [contact(1, 2), LIVE_OCT1, TODAY, "weekly"],
     {"cadence": "weekly", "cadence_source": "global", "frequency_per_year": 52, "next_due_date": "2026-10-08",
      "cadence_status": "behind", "cadence_override": None, "cadence_override_until": None}),
    ("global_monthly", [contact(1, 2), LIVE_OCT1, TODAY, "monthly"],
     {"cadence": "monthly", "cadence_source": "global", "frequency_per_year": 12, "next_due_date": "2026-10-31",
      "cadence_status": "behind"}),
    ("global_quarterly", [contact(1, 2), LIVE_OCT1, TODAY, "quarterly"],
     {"cadence": "quarterly", "cadence_source": "global", "frequency_per_year": 4, "next_due_date": "2026-12-31",
      "cadence_status": "on_track"}),
    ("override_active", [contact(1, 4, **OVR), LIVE_OCT1, TODAY, "quarterly"],
     {"cadence": "monthly", "cadence_source": "override", "frequency_per_year": 12, "next_due_date": "2026-10-31",
      "cadence_status": "behind", "cadence_override": "monthly", "cadence_override_until": FUTURE}),
    ("override_last_day", [contact(1, 4, cadence_override="monthly", cadence_override_until=TODAY), LIVE_OCT1, TODAY, "quarterly"],
     {"cadence": "monthly", "cadence_source": "override", "frequency_per_year": 12}),
    ("override_expired_the_next_day", [contact(1, 12, cadence_override="monthly", cadence_override_until=TODAY),
                                       LIVE_OCT1, "2026-11-05", "quarterly"],
     {"cadence": "quarterly", "cadence_source": "global", "frequency_per_year": 4, "next_due_date": "2026-12-31",
      "cadence_override": "monthly", "cadence_override_until": TODAY}),
    ("override_expired_follows_a_weekly_global", [contact(1, 4, cadence_override="monthly", cadence_override_until=EXPIRED),
                                                  LIVE_OCT1, TODAY, "weekly"],
     {"cadence": "weekly", "cadence_source": "global", "frequency_per_year": 52}),
    ("maintenance_has_no_cadence", [contact(1, 2, category="maintenance", **OVR), LIVE_OCT1, TODAY, "weekly"],
     {"cadence": None, "cadence_source": None, "frequency_per_year": 2, "next_due_date": "2027-01-29",
      "cadence_override": "monthly"}),
    ("maintenance_bad_number_is_three", [contact(1, 0, category="maintenance"), LIVE_OCT1, TODAY, "weekly"],
     {"frequency_per_year": 3}),
    ("no_cadence_given_is_quarterly", [contact(1, 2), LIVE_OCT1, TODAY],
     {"cadence": "quarterly", "frequency_per_year": 4}),
]
# The same BD contact (last live talk Oct 1, 34 days ago) picked for the week under each global
# cadence: its cadence points follow the number a year (min(40, round(30 x days / (365 / freq)))).
GLOBAL_CHANGE_CASES = [("weekly", "weekly", 40, "Last live talk 4 weeks ago; needs 52 a year"),
                       ("monthly", "monthly", 34, "Last live talk 4 weeks ago; needs 12 a year"),
                       ("quarterly", "quarterly", 11, "Last live talk 4 weeks ago; needs 4 a year")]


# The BD hold-off after the round's email (#995, spec #988: BD auto email 7/7; GLOSSARY.md "Give me another",
# "Done tab"). holdOffUntil(emailAt, person, lastRealAt, bdCadence): the Central day a BD account's hold-off ends,
# or null. It is the Central day of the account's latest round's email (any kind) plus the emailed person's own
# cadence (their override as it stands now, if it ran through the email's day), else the BD follow-up cadence
# (settings.bd_cadence;
# quarterly when unknown), counted as cadenceIntervalDays counts it (weekly 7, monthly 30, quarterly 91 days). A
# Real conversation with anyone at the company after the email (lastRealAt later than it) ends it: null. The
# server's copy is priority.hold_off_until; test_bd_no_answer_hold_off.py runs these rows through both.
# (case id, args, want)
HOLD_EMAIL = "2026-11-04T10:00:00-06:00"
HOLD_END = "2027-02-03"                     # Nov 4 + 91 days (quarterly)
OWN_MONTHLY = {"cadence_override": "monthly", "cadence_override_until": "2027-03-01"}
HOLD_OFF_CASES = [
    ("bd_default_quarterly", [HOLD_EMAIL, contact(21), None, "quarterly"], HOLD_END),
    ("bd_default_monthly", [HOLD_EMAIL, contact(21), None, "monthly"], "2026-12-04"),
    ("bd_default_weekly", [HOLD_EMAIL, contact(21), None, "weekly"], "2026-11-11"),
    ("an_unknown_setting_is_quarterly", [HOLD_EMAIL, contact(21), None, "fortnightly"], HOLD_END),
    ("no_setting_is_quarterly", [HOLD_EMAIL, contact(21), None, None], HOLD_END),
    # Joe at Acme has "every month until March": Acme comes back in a month (spec #988).
    ("own_cadence_monthly", [HOLD_EMAIL, contact(21, **OWN_MONTHLY), None, "quarterly"], "2026-12-04"),
    ("own_weekly_beats_a_monthly_default",
     [HOLD_EMAIL, contact(21, cadence_override="weekly", cadence_override_until="2027-01-01"), None, "monthly"],
     "2026-11-11"),
    ("own_cadence_on_its_last_day",
     [HOLD_EMAIL, contact(21, cadence_override="monthly", cadence_override_until="2026-11-04"), None, "quarterly"],
     "2026-12-04"),
    ("own_cadence_over_before_the_email",
     [HOLD_EMAIL, contact(21, cadence_override="monthly", cadence_override_until="2026-11-03"), None, "quarterly"],
     HOLD_END),
    # Emailed Oct 20 while "every month until Oct 31" ran: a month from Oct 20, though the override is over today.
    ("an_earlier_email_reads_the_override_that_ran_through_its_day",
     ["2026-10-20T10:00:00-05:00", contact(21, cadence_override="monthly", cadence_override_until="2026-10-31"),
      None, "quarterly"], "2026-11-19"),
    ("an_override_with_a_bad_word_is_the_default",
     [HOLD_EMAIL, contact(21, cadence_override="daily", cadence_override_until="2027-03-01"), None, "monthly"],
     "2026-12-04"),
    ("nobody_to_read_is_the_default", [HOLD_EMAIL, None, None, "quarterly"], HOLD_END),
    # 04:30Z on Nov 5 is 10:30 PM on Nov 4 in Kansas City.
    ("a_late_email_counts_from_its_central_day", ["2026-11-05T04:30:00Z", contact(21), None, "weekly"], "2026-11-11"),
    ("a_real_conversation_after_it_ends_it", [HOLD_EMAIL, contact(21), "2026-11-10T09:00:00-06:00", "quarterly"], None),
    ("a_real_conversation_a_minute_later_ends_it",
     [HOLD_EMAIL, contact(21), "2026-11-04T10:01:00-06:00", "quarterly"], None),
    ("a_real_conversation_before_it_does_not",
     [HOLD_EMAIL, contact(21), "2026-10-20T10:00:00-05:00", "quarterly"], HOLD_END),
    # Only a Real conversation AFTER the email ends it; one stamped the same instant (16:00Z is 10 AM CST) does not.
    ("a_real_conversation_at_the_same_instant_does_not",
     [HOLD_EMAIL, contact(21), "2026-11-04T16:00:00Z", "quarterly"], HOLD_END),
    ("no_email_no_hold_off", [None, contact(21), None, "quarterly"], None),
]

# The hold-off is a priority exclusion (spec #988 "apart from the new hold-off exclusion"): `held_off_until`, on
# the contact or laid over it as a fact, leaves the person out of new picks while today is before it. It comes
# after archived, already on the list and tried in the last 3 days, and before "maintenance, not due yet" (the
# server lays it only on a BD account's people). The person is still scored. (case id, contact, facts, excluded,
# why)
HELD_OFF = "held off after its round's email"
HOLD_EXCLUSION_CASES = [
    ("held_off_until_tomorrow", contact(1), {"held_off_until": "2026-11-05"}, True, HELD_OFF),
    ("held_off_ends_today", contact(1), {"held_off_until": TODAY}, False, None),
    ("held_off_ended_last_week", contact(1), {"held_off_until": "2026-10-28"}, False, None),
    ("held_off_on_the_contact", contact(1, held_off_until=HOLD_END), {}, True, HELD_OFF),
    ("a_null_hold_off_is_none", contact(1), {"held_off_until": None}, False, None),
    ("archived_wins_the_reason", contact(1, archived_at="2026-10-01T10:00:00-05:00"), {"held_off_until": HOLD_END},
     True, "archived"),
    ("on_the_list_wins_the_reason", contact(1), {"has_open_task": True, "held_off_until": HOLD_END}, True,
     "already in this week's list"),
    ("tried_recently_wins_the_reason", contact(1, last_attempt_at=RECENT), {"held_off_until": HOLD_END}, True,
     "tried in the last 3 days"),
]

# New picks leave a held-off company out (the Friday batch and Give me another, spec #988 story 52). 1 and 3 have
# the best scores (key accounts); 1 is held off until Feb 3, 3's hold-off ended today. On Feb 3 itself 1 is back.
HOLD_PEOPLE = [dict(c, held_off_until=h) for c, h in zip(news(range(1, 7)), [HOLD_END, None, TODAY, None, None, None])]


def build_cases():
    cases = []
    for cid, args, _ in PACE_CASES:
        cases.append({"id": "pace:" + cid, "fn": "pace", "args": args})
    for cid, args, _ in ROW_STATUS_CASES:
        cases.append({"id": "rowstatus:" + cid, "fn": "rowStatus", "args": args})
    for cid, args, _ in GOAL_CASES:
        cases.append({"id": "goal:" + cid, "fn": "paceGoal", "args": args})
    for cid, args, _ in STATE_CASES:
        cases.append({"id": "state:" + cid, "fn": "paceState", "args": args})
    cases.append({"id": "progress", "fn": "weeklyProgress", "args": [
        [{"status": "done"}] * 7 + [{"status": "open"}, {"status": "snoozed"}, {"status": "open"}]]})
    cases.append({"id": "progress:empty", "fn": "weeklyProgress", "args": [[]]})
    for cid, c, today, _ in CADENCE_CASES:
        cases.append({"id": "cadence:" + cid, "fn": "cadenceStatus", "args": [c, today]})
    for cid, c, _ in NEXT_DUE_CASES:
        cases.append({"id": "due:" + cid, "fn": "nextDueDate", "args": [c]})
    for cid, c, cadence, today, _ in EFFECTIVE_FREQ_CASES:
        cases.append({"id": "freq:" + cid, "fn": "effectiveFrequency", "args": [c, cadence, today]})
    for cid, c, cadence, today, *_ in CADENCE_OF_CASES:
        cases.append({"id": "cadof:" + cid, "fn": "cadenceOf", "args": [c, cadence, today]})
    for cid, category, acts, today, *_ in MAINTENANCE_DUE_CASES:
        cases.append({"id": "mdue:" + cid, "fn": "deriveContact",
                      "args": [contact(M1, 3, category=category), acts, today, "quarterly"]})
    for cid, args, *_ in DERIVE_CASES:
        cases.append({"id": "derive:" + cid, "fn": "deriveContact", "args": args})
    for cid, acts, inputs, today, *_ in MAINTENANCE_CLOCK_CASES:
        cases.append({"id": "mclock:" + cid, "fn": "deriveContact",
                      "args": [contact(M1, 3, category="maintenance"), acts, today, "quarterly", None, inputs]})
    for name, inputs in (("clock", DUE_ORDER_INPUTS), ("old_rule", None)):
        cases.append({"id": "dueorder:rank:" + name, "fn": "rankContacts", "args": [
            DUE_ORDER_CONTACTS, DUE_ORDER_INTERACTIONS, [], "2026-11-06", "quarterly", "2026-11-09", 2, inputs]})
        cases.append({"id": "dueorder:pick:" + name, "fn": "pickWeekly", "args": [
            DUE_ORDER_CONTACTS, DUE_ORDER_INTERACTIONS, [], "2026-11-06", 5, 5, "quarterly", "2026-11-09", 2, 0, 0,
            inputs]})
        cases.append({"id": "dueorder:next:" + name, "fn": "pickNext", "args": [
            DUE_ORDER_CONTACTS, DUE_ORDER_INTERACTIONS, [], "2026-11-06", 10, "quarterly", "2026-11-09", 2, inputs]})
    for cid, cadence, *_ in GLOBAL_CHANGE_CASES:
        cases.append({"id": "global:" + cid, "fn": "pickWeekly", "args": [
            [contact(1, 2)], [act(1, "call", "2026-10-01", "answered")], [], TODAY, 5, 5, cadence]})
    for cid, args, _, _ in FALLBACK_CASES:
        cases.append({"id": "fallback:" + cid, "fn": "fallbackNextAction", "args": args})
    for cid, c, facts, _, _ in SCORE_CASES:
        cases.append({"id": "score:" + cid, "fn": "scoreContact", "args": [c, facts, TODAY]})
    for cid, date, _ in PROMISE_CASES:
        c = contact(1, last_live_at="2026-10-28T10:00:00-05:00", promised_date=date)
        cases.append({"id": "promise:" + cid, "fn": "scoreContact", "args": [c, {}, TODAY]})
    for cid, args, *_ in WEEKLY_CASES:
        cases.append({"id": "weekly:" + cid, "fn": "pickWeekly", "args": args})
    # The 3-day cooling-off: tried 2 days ago is left out, 3 days ago is back in.
    cooling = [contact(1, confirmed=False, attempts_since_live=1, last_attempt_at=RECENT),
               contact(2, confirmed=False, attempts_since_live=1, last_attempt_at=THREE_AGO),
               contact(3, confirmed=False, attempts_since_live=1, last_attempt_at="2026-11-04T08:00:00-06:00")]
    cases.append({"id": "weekly:cooling_off", "fn": "pickWeekly", "args": [cooling, None, [], TODAY]})
    # Derived from interactions: a voicemail today makes the contact "tried today" -> left out.
    cases.append({"id": "weekly:from_interactions", "fn": "pickWeekly", "args": [
        [contact(1, confirmed=False), contact(2, confirmed=False)],
        [act(1, "voicemail", "2026-11-04T09:00:00-06:00", "voicemail")], [], TODAY]})
    cases.append({"id": "next:ten_more_by_score", "fn": "pickNext", "args": [
        news(range(1, 9)) + follows(range(101, 109)), None, [1, 2], TODAY, 10]})
    for cid, c, _ in TASK_KIND_CASES:
        cases.append({"id": "kind:" + cid, "fn": "taskKind", "args": [c]})
    for cid, c, facts, *_ in EXCLUSION_CASES:
        cases.append({"id": "excl:" + cid, "fn": "scoreContact", "args": [c, facts, TODAY]})
    for cid, c, today, _ in DUE_REASON_CASES:
        cases.append({"id": "reason:" + cid, "fn": "maintenanceDueReason", "args": [c, today]})
    cases.append({"id": "rank:maintenance_first", "fn": "rankContacts", "args": [RANK_CONTACTS, None, [], TODAY]})
    cases.append({"id": "rank:skips_open_tasks", "fn": "rankContacts", "args": [RANK_CONTACTS, None, [3, 7, 1], TODAY]})
    for n in (0, 1, 2, 3, 5, 6, 12):
        cases.append({"id": "pickm:%d" % n, "fn": "pickWeekly", "args": [pick_mix(n, 8, 8), None, [], TODAY]})
    cases.append({"id": "pickm:too_few", "fn": "pickWeekly", "args": [pick_mix(1, 2, 3), None, [], TODAY]})
    for cid, mix, carried, carried_m, split, _ in CARRY_CASES:
        cases.append({"id": "carry:" + cid, "fn": "pickWeekly", "args": carry_args(mix, carried, carried_m, split)})
    for room, n_new, n_follow in BD_SPLIT_CASES:
        cases.append({"id": "split:%d:%d:%d" % (room, n_new, n_follow), "fn": "bdSplit", "args": [room, n_new, n_follow]})
    cases.append({"id": "pickm:short_bd_side", "fn": "pickWeekly", "args": [pick_mix(4, 2, 10), None, [], TODAY]})
    cases.append({"id": "pickm:custom_split", "fn": "pickWeekly", "args": [pick_mix(2, 8, 8), None, [], TODAY, 3, 2]})
    cases.append({"id": "pickm:only_maintenance", "fn": "pickWeekly", "args": [pick_mix(3, 0, 0), None, [], TODAY]})
    cases.append({"id": "pickm:only_not_due", "fn": "pickWeekly", "args": [[mwait(1), mwait(2)], None, [], TODAY]})
    cases.append({"id": "pickm:open_task_skipped", "fn": "pickWeekly", "args": [pick_mix(3, 2, 2), None, [100, 1], TODAY]})
    cases.append({"id": "pickm:from_interactions", "fn": "pickWeekly", "args": [
        MAINT_FROM_INTERACTIONS, MAINT_INTERACTIONS, [], TODAY]})
    cases.append({"id": "rankm:from_interactions", "fn": "rankContacts", "args": [
        MAINT_FROM_INTERACTIONS, MAINT_INTERACTIONS, [], TODAY]})
    cases.append({"id": "pickm:next_heads_with_maintenance", "fn": "pickNext", "args": [
        pick_mix(2, 8, 8), None, [], TODAY, 10]})
    cases.append({"id": "pickm:next_skips_what_is_on_the_list", "fn": "pickNext", "args": [
        pick_mix(3, 4, 4), None, [100, 2, 300], TODAY, 10]})
    cases.append({"id": "pickm:next_more_maintenance_than_n", "fn": "pickNext", "args": [
        pick_mix(5, 4, 4), None, [], TODAY, 3]})
    cases.append({"id": "pickm:next_from_interactions", "fn": "pickNext", "args": [
        MAINT_FROM_INTERACTIONS, MAINT_INTERACTIONS, [], TODAY, 10]})
    for cid, args, _ in HOLD_OFF_CASES:
        cases.append({"id": "holdoff:" + cid, "fn": "holdOffUntil", "args": args})
    for cid, c, facts, *_ in HOLD_EXCLUSION_CASES:
        cases.append({"id": "holdexcl:" + cid, "fn": "scoreContact", "args": [c, facts, TODAY]})
    cases.append({"id": "hold:pick", "fn": "pickWeekly", "args": [HOLD_PEOPLE, None, [], TODAY]})
    cases.append({"id": "hold:next", "fn": "pickNext", "args": [HOLD_PEOPLE, None, [], TODAY, 10]})
    cases.append({"id": "hold:pick_on_the_end_day", "fn": "pickWeekly", "args": [HOLD_PEOPLE, None, [], HOLD_END]})
    cases.append({"id": "hold:next_on_the_end_day", "fn": "pickNext", "args": [HOLD_PEOPLE, None, [], HOLD_END, 10]})
    return cases + tie_cases()


@pytest.fixture(scope="module")
def harness(tmp_path_factory):
    require_node()
    path = tmp_path_factory.mktemp("bdcore") / "cases.json"
    path.write_text(json.dumps(build_cases()), encoding="utf-8")
    proc = run_node(HARNESS, CORE, path)
    assert proc.returncode == 0, "the bd-core harness failed:\n" + proc.stderr
    return last_json_line(proc.stdout)


def result(harness, cid):
    r = harness["results"][cid]
    assert not (isinstance(r, dict) and set(r) == {"error"}), "%s raised: %s" % (cid, r["error"])
    return r


# ── the file itself ─────────────────────────────────────────────────────────────────────────
def test_every_case_agrees_with_the_whole_file_run(harness):
    """Lifted-by-name and loaded-whole must answer the same, or the lifting is lying."""
    assert harness["vm_disagrees"] == []


def test_file_creates_only_window_bdcore(harness):
    assert harness["vm_globals"] == []
    assert harness["vm_window_keys"] == ["BDCore"]


@pytest.mark.parametrize("name", ["pace", "weeklyProgress", "freqOf", "touchesNeeded", "cadenceStatus", "fallbackNextAction",
                                  "scoreContact", "pickWeekly", "pickNext", "deriveContact", "nextDueDate",
                                  "taskKind", "rankContacts", "maintenanceDueReason", "tieHash", "tieKey",
                                  "bdSplit", "rowStatus", "paceGoal", "paceState", "paceBeforeCrm", "holdOffUntil"])
def test_public_rules_are_exported(harness, name):
    assert name in harness["exports"]
    assert name in harness["lifted"]


# ── pace ────────────────────────────────────────────────────────────────────────────────────
PACE_KEYS = {"year", "as_of", "start", "annual_target", "required_to_date", "completed", "done_before_crm",
             "target_total", "pct", "delta", "state", "label"}


@pytest.mark.parametrize("cid, args, expected", PACE_CASES, ids=[c[0] for c in PACE_CASES])
def test_pace(harness, cid, args, expected):
    got = result(harness, "pace:" + cid)
    assert got["year"] == int(args[1][:4]) and got["as_of"] == args[1]
    assert set(got) == PACE_KEYS
    for key, value in expected.items():
        assert got[key] == value, "%s: %s is %r, expected %r" % (cid, key, got[key], value)


@pytest.mark.parametrize("cid, args, want", ROW_STATUS_CASES, ids=[c[0] for c in ROW_STATUS_CASES])
def test_row_status(harness, cid, args, want):
    assert result(harness, "rowstatus:" + cid) == want


@pytest.mark.parametrize("cid, args, want", GOAL_CASES, ids=[c[0] for c in GOAL_CASES])
def test_pace_goal(harness, cid, args, want):
    assert result(harness, "goal:" + cid) == want


@pytest.mark.parametrize("cid, args, want", STATE_CASES, ids=[c[0] for c in STATE_CASES])
def test_pace_state(harness, cid, args, want):
    assert result(harness, "state:" + cid) == want


def test_weekly_progress(harness):
    assert result(harness, "progress") == {"done": 7, "total": 10, "label": "7 of 10 done"}
    assert result(harness, "progress:empty") == {"done": 0, "total": 0, "label": "0 of 0 done"}


# ── cadence ─────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("cid, c, today, expected", CADENCE_CASES, ids=[c[0] for c in CADENCE_CASES])
def test_cadence_status(harness, cid, c, today, expected):
    assert result(harness, "cadence:" + cid) == expected


@pytest.mark.parametrize("cid, c, expected", NEXT_DUE_CASES, ids=[c[0] for c in NEXT_DUE_CASES])
def test_next_due_date(harness, cid, c, expected):
    assert result(harness, "due:" + cid) == expected


# ── the BD cadence and the follow-up clock ──────────────────────────────────────────────────
@pytest.mark.parametrize("cid, c, cadence, today, expected", EFFECTIVE_FREQ_CASES, ids=[c[0] for c in EFFECTIVE_FREQ_CASES])
def test_effective_frequency(harness, cid, c, cadence, today, expected):
    assert result(harness, "freq:" + cid) == expected


@pytest.mark.parametrize("cid, c, cadence, today, want, source", CADENCE_OF_CASES, ids=[c[0] for c in CADENCE_OF_CASES])
def test_cadence_of(harness, cid, c, cadence, today, want, source):
    assert result(harness, "cadof:" + cid) == {"cadence": want, "source": source}


@pytest.mark.parametrize("cid, category, acts, today, last, due_date, due", MAINTENANCE_DUE_CASES,
                         ids=[c[0] for c in MAINTENANCE_DUE_CASES])
def test_maintenance_due(harness, cid, category, acts, today, last, due_date, due):
    got = result(harness, "mdue:" + cid)
    assert got["last_followup_at"] == last
    assert got["maintenance_due_date"] == due_date
    assert got["maintenance_due"] is due


@pytest.mark.parametrize("cid, acts, inputs, today, due_date, due", MAINTENANCE_CLOCK_CASES,
                         ids=[c[0] for c in MAINTENANCE_CLOCK_CASES])
def test_maintenance_clock_from_release_day(harness, cid, acts, inputs, today, due_date, due):
    got = result(harness, "mclock:" + cid)
    assert (got["maintenance_due_date"], got["maintenance_due"]) == (due_date, due)


def test_the_twin_ranks_a_tried_once_maintenance_person_in_the_normal_due_order(harness):
    """rankContacts, pickWeekly and pickNext hand each contact its clock inputs, so they agree with the server."""
    ranked = result(harness, "dueorder:rank:clock")
    assert [r["contact"]["id"] for r in ranked] == [41, 31]
    assert [r["reasons"][0] for r in ranked] == ["Follow-up was due Tue, Sep 29", "Follow-up was due Thu, Oct 29"]
    assert ids_of(result(harness, "dueorder:pick:clock")) == [41, 31]
    assert result(harness, "dueorder:next:clock") == [], "Give me another never adds a maintenance follow-up"
    # Without the clock inputs Nora's Nov 2 call restarts her 120 days (the old rule): only Older Co is due.
    assert [r["contact"]["id"] for r in result(harness, "dueorder:rank:old_rule")] == [41]
    assert ids_of(result(harness, "dueorder:pick:old_rule")) == [41]


@pytest.mark.parametrize("cid, args, expected", DERIVE_CASES, ids=[c[0] for c in DERIVE_CASES])
def test_derive_contact_cadence_fields(harness, cid, args, expected):
    got = result(harness, "derive:" + cid)
    for key, value in expected.items():
        assert got[key] == value, "%s: %s is %r, expected %r" % (cid, key, got[key], value)


@pytest.mark.parametrize("cid, cadence, score, reason", GLOBAL_CHANGE_CASES, ids=[c[0] for c in GLOBAL_CHANGE_CASES])
def test_changing_the_global_cadence_changes_the_score(harness, cid, cadence, score, reason):
    tasks = result(harness, "global:" + cid)
    assert len(tasks) == 1
    assert tasks[0]["score"] == score
    assert tasks[0]["reasons"][0] == reason


def test_maintenance_due_fields_are_exported(harness):
    for name in ("effectiveFrequency", "cadenceOf", "lastFollowupAt", "maintenanceDueDate", "isMaintenanceDue"):
        assert name in harness["exports"] and name in harness["lifted"], name
    assert "CADENCE_FREQ" in harness["consts"]


def test_cadence_numbers_are_weekly_52_monthly_12_quarterly_4(harness):
    for _cid, cadence, *_ in GLOBAL_CHANGE_CASES:
        want = {"weekly": 52, "monthly": 12, "quarterly": 4}[cadence]
        assert result(harness, "freq:bd_" + cadence) == want


# ── fallback next action ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("cid, args, due, action", FALLBACK_CASES, ids=[c[0] for c in FALLBACK_CASES])
def test_fallback_next_action(harness, cid, args, due, action):
    got = result(harness, "fallback:" + cid)
    assert got["due_date"] == due
    assert got["source"] == "fallback"
    assert got["reason"].strip()
    if action:
        assert got["action"] == action


# ── score ───────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("cid, c, facts, score, reasons", SCORE_CASES, ids=[c[0] for c in SCORE_CASES])
def test_score_contact(harness, cid, c, facts, score, reasons):
    got = result(harness, "score:" + cid)
    if score is not None:
        assert got["score"] == score
    if reasons is not None:
        assert got["reasons"][:len(reasons)] == reasons


@pytest.mark.parametrize("cid, date, score", PROMISE_CASES, ids=[c[0] for c in PROMISE_CASES])
def test_promise_window(harness, cid, date, score):
    assert result(harness, "promise:" + cid)["score"] == score


# ── weekly pick ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("cid, args, total, n_new, n_follow", WEEKLY_CASES, ids=[c[0] for c in WEEKLY_CASES])
def test_pick_weekly_split(harness, cid, args, total, n_new, n_follow):
    tasks = result(harness, "weekly:" + cid)
    kinds = [t["kind"] for t in tasks]
    assert len(tasks) == total
    assert kinds.count("new") == n_new and kinds.count("followup") == n_follow
    excluded = set(args[2])
    assert not excluded & {t["contact_id"] for t in tasks}, "a contact with an open task came back"
    assert len({t["contact_id"] for t in tasks}) == len(tasks), "a contact was picked twice"
    scores = [t["score"] for t in tasks]
    assert scores == sorted(scores, reverse=True), "tasks are not best-first"
    assert all(t["reason"] and t["reasons"] for t in tasks), "every task says why it was picked"


def test_pick_weekly_takes_the_best_of_each_side(harness):
    tasks = result(harness, "weekly:five_and_five")
    new_ids = {t["contact_id"] for t in tasks if t["kind"] == "new"}
    # the odd ids are key accounts (+20), so they outrank the even ones. The fifth is one of the tied
    # evens: it was the lowest id (2) until ties went random (2026-12-02); now it is the even with the
    # lowest tie key of TODAY's week (no owner).
    fifth = min((2, 4, 6, 8), key=lambda i: (result(harness, "tiekey:even:%d" % i), i))
    assert new_ids == {1, 3, 5, 7, fifth}


def test_pick_weekly_skips_anyone_tried_in_the_last_three_days(harness):
    ids = [t["contact_id"] for t in result(harness, "weekly:cooling_off")]
    assert ids == [2]
    assert [t["contact_id"] for t in result(harness, "weekly:from_interactions")] == [2]


def test_pick_next_is_top_n_by_score_whatever_the_kind(harness):
    tasks = result(harness, "next:ten_more_by_score")
    assert len(tasks) == 10
    assert not {1, 2} & {t["contact_id"] for t in tasks}
    scores = [t["score"] for t in tasks]
    assert scores == sorted(scores, reverse=True)


# ── maintenance, pinned to the top ──────────────────────────────────────────────────────────
@pytest.mark.parametrize("cid, c, kind", TASK_KIND_CASES, ids=[c[0] for c in TASK_KIND_CASES])
def test_task_kind(harness, cid, c, kind):
    assert result(harness, "kind:" + cid) == kind


@pytest.mark.parametrize("cid, c, facts, excluded, why", EXCLUSION_CASES, ids=[c[0] for c in EXCLUSION_CASES])
def test_exclusion_four_maintenance_not_due(harness, cid, c, facts, excluded, why):
    got = result(harness, "excl:" + cid)
    assert got["excluded"] is excluded
    assert got["exclude_reason"] == why


def test_an_excluded_maintenance_contact_still_gets_its_score(harness):
    got = result(harness, "excl:maintenance_not_due")
    assert got["excluded"] is True
    assert got["score"] == 40 and got["reasons"] == ["Never contacted"], "scored as any contact is"


@pytest.mark.parametrize("cid, c, today, reason", DUE_REASON_CASES, ids=[c[0] for c in DUE_REASON_CASES])
def test_maintenance_due_reason(harness, cid, c, today, reason):
    assert result(harness, "reason:" + cid) == reason


def ids_of(tasks):
    return [t["contact_id"] for t in tasks]


def test_rank_puts_due_maintenance_first_most_overdue_first(harness):
    ranked = result(harness, "rank:maintenance_first")
    # never followed up (ids 3, 5), then by due date (Sep 1, then Oct 20 twice: 8 before 9), then BD by score
    assert [r["contact"]["id"] for r in ranked] == [3, 5, 7, 8, 9, 1, 2]
    assert [r["kind"] for r in ranked] == ["maintenance"] * 5 + ["new", "followup"]


def test_rank_leaves_a_not_due_maintenance_contact_out(harness):
    assert 11 not in [r["contact"]["id"] for r in result(harness, "rank:maintenance_first")]


def test_rank_skips_contacts_already_on_the_list(harness):
    assert [r["contact"]["id"] for r in result(harness, "rank:skips_open_tasks")] == [5, 8, 9, 2]


def test_a_maintenance_task_carries_the_normal_score_and_the_due_reason_first(harness):
    by_id = {r["contact"]["id"]: r for r in result(harness, "rank:maintenance_first")}
    assert by_id[3]["reasons"][0] == "No follow-up logged yet"
    assert by_id[7]["reasons"][0] == "Follow-up was due Tue, Sep 1"
    assert by_id[3]["score"] == 40, "the score is the priority score (never contacted = 40), not the pin"
    assert by_id[7]["reasons"][1:] == ["Never contacted"]
    assert by_id[7]["reason"] == "Follow-up was due Tue, Sep 1. Never contacted."


def test_the_reason_chip_is_the_top_two_reasons(harness):
    by_id = {r["contact"]["id"]: r for r in result(harness, "rank:maintenance_first")}
    # due reason, then the strongest scored reason
    assert by_id[9]["reason"] == "Follow-up was due Tue, Oct 20. Never contacted."


# (due maintenance, then maintenance, new, follow-ups picked) with 8 new and 8 follow-ups to pick from (#859)
CAP_WANT = [(0, (0, 5, 5)), (1, (1, 5, 4)), (2, (2, 4, 4)), (3, (3, 4, 3)), (5, (3, 4, 3)), (6, (3, 4, 3)),
            (12, (3, 4, 3))]


@pytest.mark.parametrize("n_maintenance, want", CAP_WANT, ids=[str(c[0]) for c in CAP_WANT])
def test_pick_weekly_is_at_most_ten_up_to_three_maintenance_then_bd(harness, n_maintenance, want):
    tasks = result(harness, "pickm:%d" % n_maintenance)
    kinds = [t["kind"] for t in tasks]
    m = want[0]
    assert (kinds.count("maintenance"), kinds.count("new"), kinds.count("followup")) == want
    assert len(tasks) == 10, "never more than 10 rows, and 10 whenever enough are left"
    assert kinds[:m] == ["maintenance"] * m
    # the most overdue come first; the ones held back are the least overdue (they wait a week)
    assert ids_of(tasks)[:m] == ids_of(result(harness, "pickm:12"))[:m]
    scores = [t["score"] for t in tasks[m:]]
    assert scores == sorted(scores, reverse=True), "the BD picks are best-first"


@pytest.mark.parametrize("cid, mix, carried, carried_m, split, want", CARRY_CASES, ids=[c[0] for c in CARRY_CASES])
def test_pick_weekly_fills_only_the_room_the_carried_rows_leave(harness, cid, mix, carried, carried_m, split, want):
    """#1012: carried rows take places in the ten and are never dropped, so the week picks
    max(0, 10 - carried); a carried maintenance row uses one of the three maintenance places, and the
    new : follow-up split shares what is left."""
    tasks = result(harness, "carry:" + cid)
    kinds = [t["kind"] for t in tasks]
    assert (kinds.count("maintenance"), kinds.count("new"), kinds.count("followup")) == want
    cap = sum(split) if split else 10
    assert len(tasks) <= max(0, cap - carried)
    assert kinds.count("maintenance") <= max(0, 3 - carried_m)
    m = want[0]
    assert kinds[:m] == ["maintenance"] * m


def test_pick_weekly_with_too_few_is_simply_shorter(harness):
    kinds = [t["kind"] for t in result(harness, "pickm:too_few")]
    assert kinds == ["maintenance", "new", "new", "followup", "followup", "followup"]


def test_bd_split_shares_the_room_new_rounded_up(harness):
    for case, want in zip(BD_SPLIT_CASES, BD_SPLIT_WANT):
        assert result(harness, "split:%d:%d:%d" % case) == want, case


def test_the_maintenance_cap_is_three_in_both_copies(harness):
    from bd import weekly
    assert harness["const_values"]["MAX_MAINTENANCE"] == weekly.MAX_MAINTENANCE == 3


def test_pick_weekly_orders_maintenance_by_due_date_then_id(harness):
    tasks = result(harness, "pickm:3")
    dates = [t["contact"]["maintenance_due_date"] for t in tasks[:3]]
    assert dates == sorted(dates)


def test_pick_weekly_fills_a_short_bd_side_from_the_other(harness):
    tasks = result(harness, "pickm:short_bd_side")
    kinds = [t["kind"] for t in tasks]
    assert kinds.count("maintenance") == 3, "4 due, 3 a week"
    assert kinds.count("new") == 2 and kinds.count("followup") == 5, "the short side is filled from the other"


def test_pick_weekly_custom_split_shares_what_maintenance_leaves(harness):
    """3 + 2 is a week of 5: 2 maintenance leave 3, shared 3 : 2 with new rounded up."""
    kinds = [t["kind"] for t in result(harness, "pickm:custom_split")]
    assert kinds.count("maintenance") == 2 and kinds.count("new") == 2 and kinds.count("followup") == 1


def test_pick_weekly_with_only_maintenance_due(harness):
    assert [t["kind"] for t in result(harness, "pickm:only_maintenance")] == ["maintenance"] * 3


def test_pick_weekly_never_lists_a_not_due_maintenance_contact(harness):
    assert result(harness, "pickm:only_not_due") == []


def test_pick_weekly_skips_a_maintenance_contact_already_in_a_batch(harness):
    tasks = result(harness, "pickm:open_task_skipped")
    assert 100 not in ids_of(tasks) and 1 not in ids_of(tasks)
    assert [t["kind"] for t in tasks].count("maintenance") == 2


def test_pick_weekly_derives_the_due_clock_from_the_interactions(harness):
    ranked = result(harness, "rankm:from_interactions")
    # never followed up (1, and 5: a note is not a follow-up), 6 (its email is dated tomorrow: not one
    # yet), then Sep 29 (2), then due today (3); BD last. 4 emailed on Oct 1: not due.
    assert [r["contact"]["id"] for r in ranked] == [1, 5, 6, 2, 3, 7]
    assert [r["kind"] for r in ranked] == ["maintenance"] * 5 + ["new"]
    assert [r["reasons"][0] for r in ranked[:5]] == ["No follow-up logged yet"] * 3 + [
        "Follow-up was due Tue, Sep 29", "Follow-up due today"]
    # the week takes the 3 most overdue; 2 and 3 wait for a later week
    tasks = result(harness, "pickm:from_interactions")
    assert ids_of(tasks) == [1, 5, 6, 7]
    assert [t["kind"] for t in tasks] == ["maintenance"] * 3 + ["new"]


def test_pick_next_never_adds_a_maintenance_follow_up(harness):
    tasks = result(harness, "pickm:next_heads_with_maintenance")
    assert len(tasks) == 10
    assert "maintenance" not in [t["kind"] for t in tasks]
    bd = [t["score"] for t in tasks]
    assert bd == sorted(bd, reverse=True)


def test_pick_next_skips_anyone_already_on_this_weeks_list(harness):
    ids = ids_of(result(harness, "pickm:next_skips_what_is_on_the_list"))
    assert not {100, 2, 300} & set(ids)
    assert not {101, 102} & set(ids), "the due maintenance contacts are not Give Me 10 More's"
    assert len(ids) == 6


def test_pick_next_takes_the_top_n_bd_however_many_are_due(harness):
    tasks = result(harness, "pickm:next_more_maintenance_than_n")
    assert [t["kind"] for t in tasks] == ["new"] * 3


def test_pick_next_derives_the_due_clock_from_the_interactions(harness):
    assert ids_of(result(harness, "pickm:next_from_interactions")) == [7]


# ── ties: random, the same all week ─────────────────────────────────────────────────────────
def test_tie_hash_is_fnv1a_32_then_fmix32_pinned(harness):
    for cid, text, want in TIE_HASH_CASES:
        assert result(harness, "hash:" + cid) == want, cid
    pinned = {text: want for _, text, want in TIE_HASH_CASES}
    for text, fnv in FNV1A_VECTORS.items():
        assert fmix32(fnv) == pinned[text], repr(text)
    assert result(harness, "tiekey") == 651594844                   # "2026-11-30:7:p:1001"
    assert result(harness, "tiekey:no_owner") == 4273440469         # "2026-11-30::p:1001"
    assert result(harness, "tiekey:company") == 2901349838          # "2026-11-30:7:co:1001"


def test_tie_key_keeps_a_company_and_a_person_of_the_same_number_apart(harness):
    """Contact 5000 with no company and company 5000 are different things: "p:5000" and "co:5000",
    never one shared "5000"."""
    person, company = result(harness, "tiekey:person_5000"), result(harness, "tiekey:company_5000")
    assert person == 756570715                                      # "2026-11-30:7:p:5000"
    assert company == 3589579351                                    # "2026-11-30:7:co:5000"
    assert person != company


def test_tie_key_refuses_a_week_that_is_not_exactly_a_date(harness):
    """As weekly.tie_key (bizdate.parse_date): a timestamp is refused, not sliced to its date, and so
    is anything else that is not a real "YYYY-MM-DD"."""
    for k, week in enumerate(BAD_WEEKS):
        got = harness["results"]["tiekey:bad:%d" % k]
        assert isinstance(got, dict) and set(got) == {"error"}, (week, got)
        assert "YYYY-MM-DD" in got["error"], (week, got)
    got = harness["results"]["ties:timestamp_week"]
    assert isinstance(got, dict) and set(got) == {"error"}, got


def _tie_ids(harness, cid):
    return [r["contact"]["id"] for r in result(harness, "ties:" + cid)]


def test_ties_are_shuffled_not_by_id_and_not_by_name(harness):
    ids = _tie_ids(harness, "a")
    assert sorted(ids) == list(range(1, 381))
    assert ids != sorted(ids) and ids != sorted(ids, reverse=True), "ties must not be in id order"
    names = [r["contact"]["name"] for r in result(harness, "ties:a")]
    assert names != sorted(names), "ties must not be alphabetical"
    assert len({n[0] for n in names[:10]}) >= 4, "the first ten should mix the alphabet, not start at A"


def test_ties_are_the_same_all_week_and_differ_next_week(harness):
    ids = _tie_ids(harness, "a")
    assert _tie_ids(harness, "a_reversed") == ids, "the order must not depend on the input order"
    assert _tie_ids(harness, "next_week") != ids, "a new week reshuffles"
    assert _tie_ids(harness, "other_owner") != ids, "each salesperson has their own shuffle"
    # without a week, the week is today's (TODAY is Wed 2026-11-04: Monday 2026-11-02, no owner)
    assert _tie_ids(harness, "default_week") == _tie_ids(harness, "todays_week")


def test_ties_pick_weekly_and_pick_next_follow_the_ranking(harness):
    ids = _tie_ids(harness, "a")
    assert ids_of(result(harness, "ties:weekly")) == ids[:10]
    assert ids_of(result(harness, "ties:next")) == ids[:10]


def test_ties_at_one_company_stay_together_lower_id_first(harness):
    ids = _tie_ids(harness, "companies")
    pairs = [ids[k:k + 2] for k in range(0, 40, 2)]
    assert all(b == a + 1 and a % 2 == 1 for a, b in pairs), "a company's tied people: lower id first, together"
    companies = [500 + (a + 1) // 2 for a, _ in pairs]
    assert companies == sorted(range(501, 521), key=lambda co: (result(harness, "tiekey:company:%d" % co), co))
    assert companies != sorted(companies)


# ── the BD hold-off after the round's email (#995) ───────────────────────────────────────────────
@pytest.mark.parametrize("cid, args, want", HOLD_OFF_CASES, ids=[c[0] for c in HOLD_OFF_CASES])
def test_hold_off_until(harness, cid, args, want):
    assert result(harness, "holdoff:" + cid) == want


@pytest.mark.parametrize("cid, c, facts, excluded, why", HOLD_EXCLUSION_CASES, ids=[c[0] for c in HOLD_EXCLUSION_CASES])
def test_the_hold_off_exclusion(harness, cid, c, facts, excluded, why):
    got = result(harness, "holdexcl:" + cid)
    assert (got["excluded"], got["exclude_reason"]) == (excluded, why)
    assert (got["score"], got["reasons"]) == (40, ["Never contacted"]), "a held-off person is still scored"


def test_new_picks_leave_a_held_off_company_out_until_its_end_day(harness):
    for name in ("hold:pick", "hold:next"):
        ids = ids_of(result(harness, name))
        assert sorted(ids) == [2, 3, 4, 5, 6], name
    for name in ("hold:pick_on_the_end_day", "hold:next_on_the_end_day"):
        assert sorted(ids_of(result(harness, name))) == [1, 2, 3, 4, 5, 6], name
