"""Project Analytics: Hours a day is a range (#896, spec #895), THROUGH THE HTTP API.

GLOSSARY.md, Hours a day: how long one crew member works on a Workday, as a range, 8 to 10 hours
unless an admin changes it. Every figure that depends on it is worked out at both ends:

  * Planned hours (so far, and Last week's), Projected total hours and Over/under carry a low end
    (at the low hours a day) and a high end (at the high hours a day);
  * Over budget = Over/under below zero at the LOW end (the job goes over even on short days);
  * Might go over = Over/under below zero ONLY at the high end; never both; Behind combines with
    either; neither is On plan;
  * the summary strip counts Might go over too, and the status filter and the download take it;
  * the admin sets a low and a high (whole numbers, 1 to 24, low <= high); a saved single value
    from #878 reads as both ends; both ends equal gives one figure and no Might go over;
  * the Excel download carries two columns each for Planned, Projected and Over/under, headed
    with their hours.

Every expected number is worked by hand from the made-up calendar below, never recomputed the way
the code does. "Today" is Wednesday 2026-11-18 (Central): so far runs through Tuesday 2026-11-17
and the days ahead start today. PUBLIC REPO: every job, number and person is made up.
"""
import datetime as dt
import json

import pytest

import plan_vs_actual
import project_calendar as pc
import pva_settings
import pva_snapshots
from test_plan_vs_actual import mob
from test_plan_vs_actual_xlsx import download, summary
from test_pva_budget import as_admin, drafts, estimate  # noqa: F401
from test_raken_actuals import (_clean, by_key, card, client, fake, get, google,  # noqa: F401
                                project, refresh)

SETTINGS = "/api/project-analytics/settings"


@pytest.fixture(autouse=True)
def _settings(monkeypatch, tmp_path):
    """An empty data folder for the setting: 8 to 10 until a test changes it."""
    monkeypatch.setattr(pva_settings, "SETTINGS_FILE", tmp_path / "pva_settings.json")
    pva_settings.reset_for_tests()
    yield
    pva_settings.reset_for_tests()


# Example Library: Mon Nov 16 to Mon Nov 23, three people. So far: Mon and Tue = 6 man-days, so
# Planned hours 48 to 60. Ahead: Wed (today), Thu, Fri and Mon = 4 Workdays x 3 = 12 man-days, so
# 96 to 120 hours. Mon and Tue clocked by all three, 8 hours each: 48 Actual hours. Projected total
# hours: 48 + 96 = 144 to 48 + 120 = 168.
LIBRARY = mob("l", "26.601, Example Library (3) (Pat)", "2026-11-16", "2026-11-23", "11")
ALL_THREE = [card("r-1", day, w, 8) for day in ("2026-11-16", "2026-11-17")
             for w in ("w-1", "w-2", "w-3")]


def library(fake, drafts, budget=None, cards=None):
    fake.projects = [project("r-1", "26.601", "Example Library")]
    fake.cards = list(ALL_THREE if cards is None else cards)
    drafts.rows = [] if budget is None else [estimate("d-1", "Example Library", "26.601", budget)]


def lib(body):
    return by_key(body)["job:26.601"]


def put(client, low, high):
    return client.put(SETTINGS, json={"hours_a_day_low": low, "hours_a_day_high": high})


# ── the figures at both ends ──────────────────────────────────────────────────
def test_planned_and_projected_hours_are_worked_out_at_8_and_at_10_hours_a_day(
        client, google, drafts, fake):
    google.events = [LIBRARY]
    library(fake, drafts, budget=200)
    body = refresh(client)
    assert body["hours_a_day"] == {"low": 8, "high": 10}, "the range the figures were built with"
    p = lib(body)
    assert (p["planned_hours"], p["planned_hours_high"]) == (48, 60)
    assert (p["planned_hours_ahead"], p["planned_hours_ahead_high"]) == (96, 120)
    r = p["raken"]
    assert r["actual_hours"] == 48, "Actual hours do not depend on the hours a day"
    assert (r["projected_total_hours"], r["projected_total_hours_high"]) == (144, 168)
    assert (r["over_under"], r["over_under_high"]) == (56, 32)
    assert p["statuses"] == ["on_plan"]
    tue = {d["date"]: d for d in p["day_by_day"]}["2026-11-17"]
    assert (tue["planned_hours"], tue["planned_hours_high"]) == (24, 30)


def test_a_job_within_budget_at_8_hours_but_over_at_10_might_go_over(client, google, drafts, fake):
    """144 to 168 against 150 Budgeted hours: +6 to -18."""
    google.events = [LIBRARY]
    library(fake, drafts, budget=150)
    p = lib(refresh(client))
    assert (p["raken"]["over_under"], p["raken"]["over_under_high"]) == (6, -18)
    assert p["statuses"] == ["might_go_over"], "not Over budget, and not On plan"


def test_a_job_over_budget_even_at_8_hours_is_over_budget_and_never_might_go_over_too(
        client, google, drafts, fake):
    """144 to 168 against 140: -4 to -28."""
    google.events = [LIBRARY]
    library(fake, drafts, budget=140)
    p = lib(refresh(client))
    assert (p["raken"]["over_under"], p["raken"]["over_under_high"]) == (-4, -28)
    assert p["statuses"] == ["over_budget"]


@pytest.mark.parametrize("budget,over_under,statuses", [
    (144, (0, -24), ["might_go_over"]),     # exactly on budget at 8 hours a day
    (168, (24, 0), ["on_plan"]),            # exactly on budget at 10 hours a day
])
def test_exactly_on_budget_is_never_over_at_that_end(client, google, drafts, fake, budget,
                                                     over_under, statuses):
    google.events = [LIBRARY]
    library(fake, drafts, budget=budget)
    p = lib(refresh(client))
    assert (p["raken"]["over_under"], p["raken"]["over_under_high"]) == over_under
    assert p["statuses"] == statuses


def test_a_job_can_be_behind_and_might_go_over_at_once(client, google, drafts, fake):
    """Nobody clocked in on Tuesday: 24 Actual hours, so 24 + 96 = 120 to 24 + 120 = 144 against
    130 Budgeted hours: +10 to -14."""
    google.events = [LIBRARY]
    library(fake, drafts, budget=130, cards=[c for c in ALL_THREE if c["date"] == "2026-11-16"])
    p = lib(refresh(client))
    assert (p["raken"]["projected_total_hours"], p["raken"]["projected_total_hours_high"]) == (
        120, 144)
    assert p["statuses"] == ["behind", "might_go_over"]


def test_a_job_with_no_budgeted_hours_has_a_projection_range_and_no_over_under(
        client, google, drafts, fake):
    google.events = [LIBRARY]
    library(fake, drafts)
    p = lib(refresh(client))
    assert (p["raken"]["projected_total_hours"], p["raken"]["projected_total_hours_high"]) == (
        144, 168)
    assert (p["raken"]["over_under"], p["raken"]["over_under_high"]) == (None, None)
    assert p["statuses"] == ["on_plan"]


def test_days_a_raken_read_from_an_earlier_day_missed_count_at_both_ends(
        client, google, drafts, fake, monkeypatch):
    """Raken was read on Wednesday (through Tuesday: 48 Actual hours) and the list is opened on
    Friday Nov 20. Wednesday and Thursday are in neither the read nor the days ahead: 6 man-days,
    48 to 60 hours. Friday (today) and Monday are ahead: 6 man-days, 48 to 60 hours. So 48 + 48 +
    48 = 144 to 48 + 60 + 60 = 168."""
    google.events = [LIBRARY]
    library(fake, drafts, budget=150)
    refresh(client)
    monkeypatch.setattr(pc, "today_central", lambda: dt.date(2026, 11, 20))
    pc.cache_clear()
    body = get(client)
    assert body["raken"]["stale"] is True
    r = lib(body)["raken"]
    assert (r["projected_total_hours"], r["projected_total_hours_high"]) == (144, 168)
    assert lib(body)["statuses"] == ["might_go_over"]


def test_a_finished_job_is_projected_at_its_actual_hours_at_both_ends(client, google, drafts, fake):
    """Example Depot ran Mon Nov 9 to Fri Nov 13 with two people: Planned hours 10 man-days, 80 to
    100. Nothing is ahead, so it is projected at its 70 Actual hours at both ends."""
    google.events = [mob("d", "26.602, Example Depot (2) (Lee)", "2026-11-09", "2026-11-13", "11")]
    fake.projects = [project("r-2", "26.602", "Example Depot")]
    fake.cards = ([card("r-2", "2026-11-%02d" % d, "w-1", 8) for d in range(9, 14)]
                  + [card("r-2", "2026-11-%02d" % d, "w-2", 6) for d in range(9, 14)])
    drafts.rows = [estimate("d-2", "Example Depot", "26.602", 75)]
    p = by_key(refresh(client))["job:26.602"]
    assert (p["planned_hours"], p["planned_hours_high"]) == (80, 100)
    assert (p["raken"]["projected_total_hours"], p["raken"]["projected_total_hours_high"]) == (
        70, 70)
    assert (p["raken"]["over_under"], p["raken"]["over_under_high"]) == (5, 5)
    assert p["statuses"] == ["on_plan"]


# ── the summary strip, the filter, the download and the snapshots ─────────────
# Library: 144 to 168 of 150, Might go over. Depot (Mon Nov 16 to Fri Nov 20, four people, all four
# clocked in Mon and Tue at 8 hours = 64 Actual hours; ahead Wed to Fri = 12 man-days, 96 to 120):
# 160 to 184 of 150, Over budget. Hall (Mon Nov 16 to Fri Nov 20, one person, nobody on Tuesday:
# 8 Actual hours; ahead 3 man-days, 24 to 30): 32 to 38 of 35, Behind and Might go over.
TRIO = [LIBRARY,
        mob("k", "26.602, Example Depot (4) (Sam)", "2026-11-16", "2026-11-20", "2"),
        mob("h", "26.603, Example Hall (1) (Lee)", "2026-11-16", "2026-11-20", "9")]


def trio(fake, drafts):
    fake.projects = [project("r-1", "26.601", "Example Library"),
                     project("r-2", "26.602", "Example Depot"),
                     project("r-3", "26.603", "Example Hall")]
    fake.cards = (list(ALL_THREE)
                  + [card("r-2", day, w, 8) for day in ("2026-11-16", "2026-11-17")
                     for w in ("w-4", "w-5", "w-6", "w-7")]
                  + [card("r-3", "2026-11-16", "w-8", 8)])
    drafts.rows = [estimate("d-1", "Example Library", "26.601", 150),
                   estimate("d-2", "Example Depot", "26.602", 150),
                   estimate("d-3", "Example Hall", "26.603", 35)]


def test_the_summary_strip_counts_might_go_over_and_totals_both_ends(client, google, drafts, fake):
    google.events = list(TRIO)
    trio(fake, drafts)
    body = refresh(client)
    rows = by_key(body)
    assert rows["job:26.601"]["statuses"] == ["might_go_over"]
    assert rows["job:26.602"]["statuses"] == ["over_budget"]
    assert rows["job:26.603"]["statuses"] == ["behind", "might_go_over"]
    s = body["summary"]
    assert s["counts"] == {"on_plan": 0, "behind": 1, "over_budget": 1, "might_go_over": 2,
                           "not_linked": 0}, "a job Behind and Might go over is in both"
    assert s["budget"] == {"budgeted_hours": 335,
                           "projected_total_hours": 144 + 160 + 32,
                           "projected_total_hours_high": 168 + 184 + 38,
                           "over_under": 335 - 336, "over_under_high": 335 - 390,
                           "jobs": 3, "linked_jobs": 3}


def test_last_weeks_planned_hours_are_a_range(client, google, drafts, fake):
    """Last week is Mon Nov 9 to Fri Nov 13. Example Depot ran it with two people: 10 man-days,
    80 to 100 Planned hours; its time cards put 70 hours on it."""
    google.events = [mob("d", "26.602, Example Depot (2) (Lee)", "2026-11-09", "2026-11-13", "11")]
    fake.projects = [project("r-2", "26.602", "Example Depot")]
    fake.cards = ([card("r-2", "2026-11-%02d" % d, "w-1", 8) for d in range(9, 14)]
                  + [card("r-2", "2026-11-%02d" % d, "w-2", 6) for d in range(9, 14)])
    lw = refresh(client)["summary"]["last_week"]
    assert (lw["from"], lw["to"]) == ("2026-11-09", "2026-11-13")
    assert (lw["planned_hours"], lw["planned_hours_high"], lw["actual_hours"]) == (80, 100, 70)


def test_the_might_go_over_filter_and_the_download_list_the_same_jobs(client, google, drafts, fake):
    google.events = list(TRIO)
    trio(fake, drafts)
    body = refresh(client)
    shown = plan_vs_actual.visible_projects(body, "", "might_go_over")
    assert [p["key"] for p in shown] == ["job:26.603", "job:26.601"], "Deadline first"
    _, wb = download(client, status="might_go_over")
    ws = wb["Plan vs Actual"]
    header = [c.value for c in ws[1]]
    got = [dict(zip(header, (c.value for c in row))) for row in ws.iter_rows(min_row=2)]
    assert [x["Job number"] for x in got] == ["26.603", "26.601"]
    assert got[0]["Statuses"] == "Behind, Might go over"
    assert summary(wb)["Status filter"] == "Might go over"


def test_the_download_has_two_columns_each_for_planned_projected_and_over_under(
        client, google, drafts, fake):
    google.events = list(TRIO)
    trio(fake, drafts)
    refresh(client)
    _, wb = download(client)
    ws = wb["Plan vs Actual"]
    header = [c.value for c in ws[1]]
    assert header == ["Job number", "Name", "Work type", "Foreman", "Deadline", "Workdays left",
                      "Workdays booked so far", "Days clocked in", "Crew size",
                      "On site (average a day)", "Planned (8 h)", "Planned (10 h)",
                      "Actual hours", "Budgeted hours", "Projected (8 h)", "Projected (10 h)",
                      "Over/under (8 h)", "Over/under (10 h)", "Statuses", "Notes"]
    got = {r[0].value: dict(zip(header, (c.value for c in r))) for r in ws.iter_rows(min_row=2)}
    library_row = got["26.601"]
    assert [library_row[h] for h in ("Planned (8 h)", "Planned (10 h)", "Projected (8 h)",
                                     "Projected (10 h)", "Over/under (8 h)",
                                     "Over/under (10 h)")] == [48, 60, 144, 168, 6, -18]
    hall = got["26.603"]
    assert [hall[h] for h in ("Planned (8 h)", "Planned (10 h)", "Projected (8 h)",
                              "Projected (10 h)", "Over/under (8 h)", "Over/under (10 h)")] == [
        16, 20, 32, 38, 3, -3]
    s = summary(wb)
    assert s["Hours a day"] == "8 to 10"
    assert s["Might go over"] == 2
    assert (s["Last week Planned hours (8 h)"], s["Last week Planned hours (10 h)"]) == (0, 0)
    assert (s["Projected total hours (8 h)"], s["Projected total hours (10 h)"]) == (336, 390)
    assert (s["Over/under (8 h)"], s["Over/under (10 h)"]) == (-1, -55)


def test_a_snapshot_keeps_both_ends_and_the_range(client, google, drafts, fake, monkeypatch,
                                                   fake_supabase):
    db = fake_supabase()
    monkeypatch.setattr(pva_snapshots, "get_client", lambda: db)
    google.events = [LIBRARY]
    library(fake, drafts, budget=150)
    refresh(client)
    snap = {r["project_key"]: r["figures"] for r in db.store.get("pva_snapshots", [])}["job:26.601"]
    assert snap["hours_a_day"] == {"low": 8, "high": 10}
    assert (snap["planned_hours"], snap["planned_hours_high"]) == (48, 60)
    assert (snap["planned_hours_ahead"], snap["planned_hours_ahead_high"]) == (96, 120)
    r = snap["raken"]
    assert (r["projected_total_hours"], r["projected_total_hours_high"]) == (144, 168)
    assert (r["over_under"], r["over_under_high"]) == (6, -18)
    assert snap["statuses"] == ["might_go_over"]


# ── the setting ───────────────────────────────────────────────────────────────
def test_an_admin_sets_the_low_and_the_high_and_the_answer_is_the_whole_list(
        client, google, drafts, fake, as_admin):
    """At 9 to 12: Planned 6 man-days = 54 to 72; ahead 12 man-days = 108 to 144; Projected
    48 + 108 = 156 to 48 + 144 = 192 against 150: -6 to -42, Over budget."""
    google.events = [LIBRARY]
    library(fake, drafts, budget=150)
    refresh(client)
    r = put(client, 9, 12)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["hours_a_day"] == {"low": 9, "high": 12}
    p = lib(body)
    assert (p["planned_hours"], p["planned_hours_high"]) == (54, 72)
    assert (p["raken"]["projected_total_hours"], p["raken"]["projected_total_hours_high"]) == (
        156, 192)
    assert p["statuses"] == ["over_budget"]


def test_both_ends_the_same_give_one_figure_and_no_might_go_over(
        client, google, drafts, fake, as_admin):
    """8 to 8: 144 against 150 is +6 at both ends, On plan (at 8 to 10 it Might go over)."""
    google.events = [LIBRARY]
    library(fake, drafts, budget=150)
    refresh(client)
    assert put(client, 8, 8).status_code == 200
    p = lib(get(client))
    assert get(client)["hours_a_day"] == {"low": 8, "high": 8}
    assert p["planned_hours"] == p["planned_hours_high"] == 48
    assert p["raken"]["projected_total_hours"] == p["raken"]["projected_total_hours_high"] == 144
    assert p["statuses"] == ["on_plan"]
    assert get(client)["summary"]["counts"]["might_go_over"] == 0


def test_a_low_above_the_high_is_refused_plainly_and_changes_nothing(
        client, google, drafts, fake, as_admin):
    google.events = [LIBRARY]
    r = put(client, 10, 8)
    assert r.status_code == 400
    assert r.json()["detail"] == "The low hours a day can't be more than the high."
    assert get(client)["hours_a_day"] == {"low": 8, "high": 10}


@pytest.mark.parametrize("low,high", [(0, 10), (8, 25), (7.5, 10), (8, "ten"), ("", 10),
                                      (None, 10), (8, None), (True, 10), ([8], 10), ("１", 10),
                                      (8, "٣")])
def test_ends_that_are_not_whole_numbers_from_1_to_24_are_refused_plainly(
        client, google, drafts, fake, as_admin, low, high):
    google.events = [LIBRARY]
    r = put(client, low, high)
    assert r.status_code == 400
    assert r.json()["detail"] == "Hours a day must be whole numbers from 1 to 24."
    assert get(client)["hours_a_day"] == {"low": 8, "high": 10}


def test_whole_numbers_sent_as_text_are_taken(client, google, drafts, fake, as_admin):
    google.events = [LIBRARY]
    assert put(client, "9", "11").status_code == 200
    assert get(client)["hours_a_day"] == {"low": 9, "high": 11}


def test_the_setting_survives_a_restart(client, google, drafts, fake, as_admin):
    google.events = [LIBRARY]
    assert put(client, 7, 9).status_code == 200
    pva_settings.reset_for_tests()
    assert get(client)["hours_a_day"] == {"low": 7, "high": 9}


def test_a_single_value_saved_before_reads_as_both_ends(client, google, drafts, fake):
    """The #878 setting kept one number; no migration: 9 reads as 9 to 9."""
    pva_settings.SETTINGS_FILE.write_text(json.dumps(
        {"version": 1, "hours_per_workday": 9, "by": "pat.admin@example.com",
         "at": "2026-11-10T09:00:00-06:00"}), encoding="utf-8")
    google.events = [LIBRARY]
    library(fake, drafts, budget=150)
    body = refresh(client)
    assert body["hours_a_day"] == {"low": 9, "high": 9}
    p = lib(body)
    assert p["planned_hours"] == p["planned_hours_high"] == 54
    assert p["raken"]["projected_total_hours"] == p["raken"]["projected_total_hours_high"] == 156


def test_a_kept_setting_that_is_backwards_or_broken_reads_as_8_to_10(client, google, drafts, fake):
    google.events = [LIBRARY]
    for kept in ({"version": 2, "hours_a_day_low": 10, "hours_a_day_high": 8},
                 {"version": 2, "hours_a_day_low": "eight", "hours_a_day_high": 10},
                 "{not json"):
        pva_settings.SETTINGS_FILE.write_text(
            kept if isinstance(kept, str) else json.dumps(kept), encoding="utf-8")
        pva_settings.reset_for_tests()
        assert get(client)["hours_a_day"] == {"low": 8, "high": 10}, kept


def test_only_an_admin_changes_the_hours_a_day(client, google, drafts, fake):
    google.events = [LIBRARY]
    assert put(client, 9, 9).status_code == 403
    assert get(client)["hours_a_day"] == {"low": 8, "high": 10}


def test_a_setting_that_cannot_be_saved_says_so_and_keeps_the_old_one(
        client, google, drafts, fake, as_admin, monkeypatch):
    def refuse(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(pva_settings, "write_json", refuse)
    google.events = [LIBRARY]
    r = put(client, 9, 9)
    assert r.status_code == 503
    assert r.json()["detail"] == pva_settings.NOT_SAVED_MESSAGE
    assert get(client)["hours_a_day"] == {"low": 8, "high": 10}
