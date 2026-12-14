"""Project Analytics, the Foremen figures (#951, spec #946), THROUGH THE HTTP API.

Kyle and Hanz want to know which Foremen bring their jobs in under budget. Plan vs Actual drops a
job 14 days after its Deadline, so the response gains a Foremen part ("foremen"): every finished
job whose Deadline is in this Central year and whose Actual hours came in below its Budget,
credited to one Foreman, plus every job left out, with its Deadline and why. The page (ticket 2)
filters by period, adds up and sorts; the rules live here. The claims that cost something when
they are wrong:

  * finished means today (Central) is after the Deadline; under budget means Actual hours below
    the Budget. Running, over-budget and exactly-on-budget jobs are neither shown nor counted;
  * a shared job goes wholly to the Foreman with the most Budgeted workdays on it (a day on two of
    their bars counted once); a tie to the latest bar naming one of the tied Foremen (latest last
    day, then latest start);
  * Foreman names match ignoring capitals; the row shows the spelling used most;
  * left out, each with its Deadline and reason: a Punch on the job, Not linked, no found or
    confirmed Budget (a suggestion is none), the Budget still being read, Actual hours not read
    from its Start through its Deadline (never shown on part of its hours), no Foreman named;
  * a Budget an admin confirms counts on the next page load, with no refresh;
  * opening the page never calls Raken;
  * the Raken read reaches back to the earliest Start of this year's finished jobs (no further
    than 365 days), read APART from Plan vs Actual's own span: when that extra read fails or runs
    past the call cap or the day's call budget, Plan vs Actual's refresh still succeeds and the
    Foremen figures keep their last good read and its "as of";
  * Plan vs Actual's own figures never move (decision 12 on #946): its Actual hours count only the
    dates its own span reads;
  * the Foremen jobs' budget lookup asks Claude nothing.

With test_raken_actuals' fake Google calendar and fake Raken (an httpx.MockTransport) and
test_plan_vs_actual's fake drafts table. "Today" is Wednesday 2026-11-18 (Central). PUBLIC REPO:
every job, person, number and figure is made up.
"""
import datetime as dt

import pytest

import project_calendar as pc
import pva_claude
import raken
import raken_actuals
from test_plan_vs_actual import TODAY, mob
from test_pva_budget import LINK, as_admin, drafts, estimate  # noqa: F401
from test_pva_claude import claude  # noqa: F401
from test_raken_actuals import (JOB, _clean, by_key, card, client, fake, get, google,  # noqa: F401
                                later, project, refresh)


def bar(eid, title, first, last):
    return mob(eid, title, first, last, "11")


# Each job: its calendar bars, its Raken project, its time cards and its estimate.
PLAZA = [bar("pl", "26.050, Example Plaza (3) (Sam)", "2026-03-02", "2026-03-06")]
DOCK = [bar("dk", "26.601, Example Dock (2) (Lee)", "2026-11-09", "2026-11-17")]
DEPOT = [bar("dp", "26.602, Example Depot (2) (Lee)", "2026-11-10", "2026-11-18")]
MILL = [bar("ml", "26.603, Example Mill (2) (Pat)", "2026-10-05", "2026-10-09")]
KILN = [bar("kn", "26.604, Example Kiln (2) (Pat)", "2026-10-12", "2026-10-16")]
# Kim 5 Workdays; Pat 4 distinct Workdays over two bars that share the 15th and 16th (6 if each
# bar's days were counted on their own).
YARD = [bar("y1", "26.605, Example Yard (2) (Kim)", "2026-09-07", "2026-09-11"),
        bar("y2", "26.605, Example Yard (2) (Pat)", "2026-09-14", "2026-09-16"),
        bar("y3", "26.605, Example Yard (2) (Pat)", "2026-09-15", "2026-09-17")]
# Kim 3, Pat 3: a tie. The last bar names nobody, so the latest bar naming a tied Foreman is Pat's.
PIER = [bar("p1", "26.606, Example Pier (2) (Kim)", "2026-08-03", "2026-08-05"),
        bar("p2", "26.606, Example Pier (2) (Pat)", "2026-08-10", "2026-08-12"),
        bar("p3", "26.606, Example Pier (2)", "2026-08-17", "2026-08-17")]
# Kim 10, Pat 10: a tie. Kim's bar and Pat's second both end on the 12th; Pat's starts later.
QUAY = [bar("q1", "26.607, Example Quay (2) (Kim)", "2026-06-01", "2026-06-12"),
        bar("q2", "26.607, Example Quay (2) (Pat)", "2026-05-25", "2026-05-29"),
        bar("q3", "26.607, Example Quay (2) (Pat)", "2026-06-08", "2026-06-12")]
WAREHOUSE = [bar("w1", "25.178, Example Warehouse (3) (Pat)", "2026-06-15", "2026-06-19"),
             bar("w2", "25.178, Example Warehouse Punch (2) (Pat)", "2026-06-29", "2026-06-29")]
BARN = [bar("bn", "26.608, Example Barn (2) (Kim)", "2026-05-04", "2026-05-08")]
GRANGE = [bar("gr", "26.609, Example Grange (2) (Kim)", "2026-04-06", "2026-04-10")]
SILO = [bar("sl", "26.610, Example Silo (2)", "2026-04-13", "2026-04-17")]
# One Foreman, spelled two ways: "Juan Garcia" twice, " juan GARCIA " (other capitals, spaces
# around it) once.
BARROW = [bar("br", "26.611, Example Barrow (2) (Juan Garcia)", "2026-02-02", "2026-02-06")]
CELLAR = [bar("cl", "26.612, Example Cellar (2) ( juan GARCIA )", "2026-02-09", "2026-02-13")]
ATTIC = [bar("at", "26.613, Example Attic (2) (Juan Garcia)", "2026-02-16", "2026-02-20")]
# Started last December, finished in January: every hour counts, December's too.
LOFT = [bar("lf", "26.614, Example Loft (2) (Sam)", "2025-12-08", "2026-01-09")]
# Finished last year: not this year's.
DEN = [bar("dn", "26.615, Example Den (2) (Sam)", "2025-12-01", "2025-12-05")]

EVENTS = ([JOB] + PLAZA + DOCK + DEPOT + MILL + KILN + YARD + PIER + QUAY + WAREHOUSE + BARN
          + GRANGE + SILO + BARROW + CELLAR + ATTIC + LOFT + DEN)

PROJECTS = [project("r-1", "26.501", "Example Clinic"), project("r-50", "26.050", "Example Plaza"),
            project("r-60", "26.601", "Example Dock"), project("r-61", "26.602", "Example Depot"),
            project("r-62", "26.603", "Example Mill"), project("r-63", "26.604", "Example Kiln"),
            project("r-64", "26.605", "Example Yard"), project("r-65", "26.606", "Example Pier"),
            project("r-66", "26.607", "Example Quay"),
            project("r-9", "25.178", "Example Warehouse"),
            project("r-69", "26.609", "Example Grange"), project("r-70", "26.610", "Example Silo"),
            project("r-71", "26.611", "Example Barrow"),
            project("r-72", "26.612", "Example Cellar"),
            project("r-73", "26.613", "Example Attic"), project("r-74", "26.614", "Example Loft"),
            project("r-75", "26.615", "Example Den")]


def cards():
    return [card("r-1", "2026-11-16", "w-1", 8), card("r-1", "2026-11-17", "w-1", 8),
            card("r-50", "2026-03-02", "w-1", 40), card("r-50", "2026-03-03", "w-1", 40),
            card("r-60", "2026-11-09", "w-2", 8), card("r-60", "2026-11-10", "w-2", 8),
            card("r-61", "2026-11-10", "w-3", 8),
            card("r-62", "2026-10-05", "w-4", 50),
            card("r-63", "2026-10-12", "w-4", 40),
            card("r-64", "2026-09-08", "w-5", 30),
            card("r-65", "2026-08-04", "w-5", 10),
            card("r-66", "2026-06-02", "w-5", 10),
            card("r-9", "2026-06-16", "w-6", 5),
            card("r-69", "2026-04-07", "w-7", 10),
            card("r-70", "2026-04-14", "w-7", 10),
            card("r-71", "2026-02-03", "w-8", 10), card("r-72", "2026-02-10", "w-8", 20),
            card("r-73", "2026-02-17", "w-8", 30),
            card("r-74", "2025-12-09", "w-9", 30), card("r-74", "2026-01-06", "w-9", 10),
            card("r-75", "2025-12-02", "w-9", 10)]


ESTIMATES = [estimate("d-1", "Example Clinic", "26.501", 100),
             estimate("d-50", "Example Plaza", "26.050", 100),
             estimate("d-60", "Example Dock", "26.601", 40),
             estimate("d-61", "Example Depot", "26.602", 100),
             estimate("d-62", "Example Mill", "26.603", 40),
             estimate("d-63", "Example Kiln", "26.604", 40),
             estimate("d-64", "Example Yard", "26.605", 100),
             estimate("d-65", "Example Pier", "26.606", 100),
             estimate("d-66", "Example Quay", "26.607", 100),
             estimate("d-9", "Example Warehouse", "25.178", 100),
             estimate("d-68", "Example Barn", "26.608", 100),
             # Only close by name, with no Job number: a suggestion, never a Budget by itself.
             estimate("d-69", "Example Grange Hall", "", 100),
             estimate("d-70", "Example Silo", "26.610", 50),
             estimate("d-71", "Example Barrow", "26.611", 100),
             estimate("d-72", "Example Cellar", "26.612", 100),
             estimate("d-73", "Example Attic", "26.613", 100),
             estimate("d-74", "Example Loft", "26.614", 100),
             estimate("d-75", "Example Den", "26.615", 100)]


@pytest.fixture
def world(google, fake, drafts):
    google.events = list(EVENTS)
    fake.projects = list(PROJECTS)
    fake.cards = cards()
    drafts.rows = list(ESTIMATES)
    return google, fake, drafts


def jobs(body):
    return {j["key"]: j for j in body["foremen"]["jobs"]}


def left_out(body):
    return {j["key"]: (j["reason"], j["deadline"]) for j in body["foremen"]["left_out"]}


# ── which jobs appear, with which figures ─────────────────────────────────────
def test_a_finished_under_budget_job_appears_under_its_foreman_with_its_figures(client, world):
    j = jobs(refresh(client))["job:26.050"]
    assert j == {"key": "job:26.050", "job_number": "26.050", "name": "Example Plaza",
                 "deadline": "2026-03-06", "foreman": "Sam", "budget_hours": 100,
                 "actual_hours": 80, "hours_under": 20, "percent_under": 20}


def test_a_job_finished_in_march_is_on_foremen_and_still_not_on_plan_vs_actual(client, world):
    body = refresh(client)
    assert "job:26.050" in jobs(body)
    assert "job:26.050" not in by_key(body)


def test_running_over_budget_and_exactly_on_budget_jobs_neither_show_nor_count(client, world):
    """The Depot's Deadline is today, so it is still running; the Mill went 10 hours over; the
    Kiln used its 40 hours exactly; the Clinic runs to Friday."""
    body = refresh(client)
    for key in ("job:26.602", "job:26.603", "job:26.604", "job:26.501"):
        assert key not in jobs(body), key
        assert key not in left_out(body), key


def test_a_job_whose_deadline_was_yesterday_appears(client, world):
    j = jobs(refresh(client))["job:26.601"]
    assert j["deadline"] == "2026-11-17" and j["foreman"] == "Lee"
    assert (j["budget_hours"], j["actual_hours"], j["hours_under"], j["percent_under"]) == \
        (40, 16, 24, 60)


def test_a_job_that_finished_last_year_is_not_this_years(client, world):
    body = refresh(client)
    assert "job:26.615" not in jobs(body) and "job:26.615" not in left_out(body)


def test_a_job_that_started_last_year_counts_every_hour_back_to_its_start(client, world):
    """Decision 1 on #946: the read goes back to the job's own Start, not only to January 1."""
    j = jobs(refresh(client))["job:26.614"]
    assert j["actual_hours"] == 40, "30 in December and 10 in January"
    assert j["hours_under"] == 60 and j["percent_under"] == 60


# ── whose job it is ───────────────────────────────────────────────────────────
def test_a_shared_job_goes_to_the_foreman_with_the_most_budgeted_workdays(client, world):
    """Kim has 5 Workdays; Pat's two bars cover 4 distinct Workdays (6 counted bar by bar)."""
    assert jobs(refresh(client))["job:26.605"]["foreman"] == "Kim"


def test_a_tie_goes_to_the_latest_bar_naming_a_tied_foreman_when_the_last_names_nobody(
        client, world):
    assert jobs(refresh(client))["job:26.606"]["foreman"] == "Pat"


def test_a_tie_on_the_same_last_day_goes_to_the_bar_that_started_later(client, world):
    assert jobs(refresh(client))["job:26.607"]["foreman"] == "Pat"


def test_foreman_names_match_ignoring_capitals_and_spaces_and_show_the_spelling_used_most(
        client, world):
    body = refresh(client)
    assert {jobs(body)[k]["foreman"] for k in ("job:26.611", "job:26.612", "job:26.613")} == \
        {"Juan Garcia"}


# ── left out ──────────────────────────────────────────────────────────────────
def test_each_job_left_out_is_sent_with_its_deadline_and_reason(client, world):
    """The Warehouse has a Punch; the Barn has no Raken project; the Grange's only estimate is a
    suggestion; the Silo names no Foreman."""
    out = left_out(refresh(client))
    assert out == {"job:25.178": ("punch", "2026-06-19"),
                   "job:26.608": ("not_linked", "2026-05-08"),
                   "job:26.609": ("no_budget", "2026-04-10"),
                   "job:26.610": ("no_foreman", "2026-04-17")}
    shown = jobs(refresh(client))
    assert not set(out) & set(shown), "a job left out is never also shown"


def test_a_job_left_out_carries_its_job_number_and_name(client, world):
    row = next(j for j in refresh(client)["foremen"]["left_out"] if j["key"] == "job:26.608")
    assert row == {"key": "job:26.608", "job_number": "26.608", "name": "Example Barn",
                   "deadline": "2026-05-08", "reason": "not_linked"}


def test_a_budget_not_read_is_counted_apart_as_still_being_read(client, world):
    world[2].fail_estimates = True
    body = refresh(client)
    out = left_out(body)
    assert out["job:26.050"] == ("budget_being_read", "2026-03-06")
    assert out["job:25.178"][0] == "punch", "a Punch still comes first"
    assert out["job:26.608"][0] == "not_linked"
    assert jobs(body) == {}


def test_a_budget_an_admin_confirms_counts_on_the_next_page_load(client, world, as_admin):
    before = refresh(client)
    assert left_out(before)["job:26.609"][0] == "no_budget"
    calls = (world[1].project_calls, len(world[1].card_calls), len(world[1].changed_calls))
    r = client.post(LINK, json={"key": "job:26.609", "draft_id": "d-69"})
    assert r.status_code == 200, r.text
    j = jobs(get(client))["job:26.609"]
    assert (j["foreman"], j["budget_hours"], j["actual_hours"], j["hours_under"]) == \
        ("Kim", 100, 10, 90)
    assert (world[1].project_calls, len(world[1].card_calls),
            len(world[1].changed_calls)) == calls, "no refresh was needed"


# ── fixing a missing Budget from the Foremen tab (#953, decision 6 on #946) ────
def test_a_job_left_out_for_no_budget_carries_its_estimate_so_an_admin_can_confirm_it(
        client, world):
    """The Grange's only estimate is a suggestion: its line says which, under the key Plan vs
    Actual's confirm takes, with the job's Work type for the picker."""
    row = next(j for j in refresh(client)["foremen"]["left_out"] if j["key"] == "job:26.609")
    assert (row["job_number"], row["name"], row["deadline"], row["reason"]) == \
        ("26.609", "Example Grange", "2026-04-10", "no_budget")
    assert row["work_type"] == "Epoxy"
    b = row["budget"]
    assert (b["state"], b["key"], b["budgeted_hours"]) == ("suggested", "job:26.609", None)
    assert (b["suggestion"]["id"], b["suggestion"]["name"], b["suggestion"]["man_hours"]) == \
        ("d-69", "Example Grange Hall", 100)


def test_a_job_with_no_estimate_at_all_is_sent_with_why(client, world):
    world[2].rows = [e for e in world[2].rows if e["id"] != "d-69"]
    row = next(j for j in refresh(client)["foremen"]["left_out"] if j["key"] == "job:26.609")
    assert row["reason"] == "no_budget"
    assert (row["budget"]["state"], row["budget"]["reason"]) == ("none", "no_estimate")


def test_confirming_from_the_foremen_tab_answers_with_the_job_under_its_foreman(
        client, world, as_admin):
    """The same confirm Plan vs Actual uses answers with the whole response: the Grange has left
    the left-out list and shows under Kim, 90 hours under its 100."""
    refresh(client)
    r = client.post(LINK, json={"key": "job:26.609", "draft_id": "d-69"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert "job:26.609" not in left_out(body)
    j = jobs(body)["job:26.609"]
    assert (j["foreman"], j["budget_hours"], j["hours_under"], j["percent_under"]) == \
        ("Kim", 100, 90, 90)


def test_someone_not_an_admin_cannot_confirm_and_the_job_stays_left_out(client, world):
    refresh(client)
    assert client.post(LINK, json={"key": "job:26.609", "draft_id": "d-69"}).status_code == 403
    assert left_out(get(client))["job:26.609"][0] == "no_budget"


# ── reading Raken ─────────────────────────────────────────────────────────────
def test_opening_the_page_makes_no_raken_call(client, world):
    refresh(client)
    calls = (world[1].project_calls, list(world[1].card_calls), list(world[1].changed_calls))
    body = get(client)
    assert (world[1].project_calls, world[1].card_calls, world[1].changed_calls) == calls
    assert jobs(body)["job:26.050"]["actual_hours"] == 80


def test_before_raken_is_read_the_foremen_figures_say_so_and_show_no_job(client, world):
    f = get(client)["foremen"]
    assert f["raken"]["state"] == "not_refreshed" and f["raken"]["as_of"] is None
    assert f["jobs"] == [] and f["left_out"] == []


def test_the_read_reaches_back_to_the_earliest_start_of_this_years_finished_jobs(client, world):
    body = refresh(client)
    assert min(a for a, _b in world[1].windows()) == "2025-12-08", "the Loft's Start"
    assert body["foremen"]["raken"]["read_from"] == "2025-12-08"
    assert body["foremen"]["raken"]["as_of"] == "2026-11-18T09:05:00-06:00"
    assert body["foremen"]["raken"]["stale"] is False


def test_the_read_never_reaches_back_more_than_365_days(client, world):
    """The Annex started 380 days ago and finished in January: the read starts 365 days back, and
    its hours count from there."""
    world[0].events.append(bar("ax", "26.616, Example Annex (2) (Sam)", "2025-11-03",
                               "2026-01-16"))
    world[1].projects.append(project("r-76", "26.616", "Example Annex"))
    world[1].cards += [card("r-76", "2025-11-10", "w-9", 30), card("r-76", "2025-11-20", "w-9", 10)]
    world[2].rows.append(estimate("d-76", "Example Annex", "26.616", 100))
    body = refresh(client)
    assert min(a for a, _b in world[1].windows()) == "2025-11-18"
    assert body["foremen"]["raken"]["read_from"] == "2025-11-18"
    assert jobs(body)["job:26.616"]["actual_hours"] == 10


def test_plan_vs_actuals_own_span_and_actual_hours_never_move(client, world):
    """Decision 12 on #946. The Dock is listed on Plan vs Actual; a time card clocked to it on
    October 20, before Plan vs Actual's own span (from November 4), is read by the longer read
    but never counts on Plan vs Actual, and the Dock reads the same on both."""
    world[1].cards.append(card("r-60", "2026-10-20", "w-2", 5))
    body = refresh(client)
    assert body["raken"]["read_from"] == "2026-11-04", "Plan vs Actual's own span"
    dock = by_key(body)["job:26.601"]["raken"]
    assert dock["actual_hours"] == 16
    assert jobs(body)["job:26.601"]["actual_hours"] == 16, "the same figure on both"
    assert jobs(body)["job:26.050"]["actual_hours"] == 80, "the longer read did read March"


def test_the_longer_read_stays_inside_the_call_cap_and_never_fails_plan_vs_actual(
        client, world, monkeypatch):
    """Plan vs Actual's own read needs 2 calls (the projects and one 31-day piece); the Foremen
    figures' longer read, back to December 8, needs 12 more. With a cap of 5, only the longer read
    stops."""
    monkeypatch.setattr(raken_actuals, "CALL_CAP", 5)
    body = refresh(client)
    sent = world[1].project_calls + len(world[1].card_calls) + len(world[1].changed_calls)
    assert sent <= 5
    assert body["raken"]["state"] == "connected" and body["raken"]["message"] is None
    assert by_key(body)["job:26.501"]["raken"]["actual_hours"] == 16
    assert by_key(body)["job:26.601"]["raken"]["actual_hours"] == 16
    f = body["foremen"]
    assert f["raken"]["message"] == raken_actuals.TOO_MANY_MESSAGE and f["raken"]["stale"] is True
    assert left_out(body)["job:26.050"] == ("hours_not_read", "2026-03-06"), \
        "never shown on part of its hours"
    assert jobs(body)["job:26.601"]["actual_hours"] == 16, "Plan vs Actual's own dates still count"


def test_a_used_up_day_keeps_the_foremen_figures_last_good_read_and_its_as_of(
        client, world, monkeypatch):
    """The second refresh, an hour later, reads only what changed: Plan vs Actual's three calls fit
    the day's budget, the longer read's do not. Plan vs Actual moves on; the Plaza keeps the
    figure and the "as of" of the last good read."""
    monkeypatch.setattr(raken, "utc_today", lambda: "2026-11-18")
    refresh(client)
    world[1].edit(next(c for c in world[1].cards if c["project"]["uuid"] == "r-50"), totalHours=50)
    world[1].cards.append(card("r-1", "2026-11-17", "w-2", 4))
    monkeypatch.setenv("RAKEN_DAILY_CALL_BUDGET", str(raken.calls_today() + 3))
    later(monkeypatch, 60)
    body = refresh(client)
    assert body["raken"]["message"] is None and body["raken"]["as_of"] == "2026-11-18T10:05:00-06:00"
    assert by_key(body)["job:26.501"]["raken"]["actual_hours"] == 20, "Plan vs Actual moved on"
    f = body["foremen"]
    assert f["raken"]["message"] == raken.BUDGET_MESSAGE and f["raken"]["stale"] is True
    assert f["raken"]["as_of"] == "2026-11-18T09:05:00-06:00"
    assert jobs(body)["job:26.050"]["actual_hours"] == 80, "the last good read, not 90"


def test_the_next_days_failed_longer_read_still_keeps_the_last_good_figures(
        client, world, monkeypatch):
    """Thursday, Plan vs Actual's own span starts a day later than Wednesday's; the longer read
    finds the day's calls used up. The Plaza still shows Wednesday's figure and "as of"."""
    monkeypatch.setattr(raken, "utc_today", lambda: "2026-11-18")
    refresh(client)
    monkeypatch.setattr(pc, "today_central", lambda: TODAY + dt.timedelta(days=1))
    pc.cache_clear()
    monkeypatch.setenv("RAKEN_DAILY_CALL_BUDGET", str(raken.calls_today() + 3))
    later(monkeypatch, 24 * 60)
    body = refresh(client)
    assert body["raken"]["message"] is None and body["raken"]["read_from"] == "2026-11-05"
    f = body["foremen"]
    assert f["raken"]["message"] == raken.BUDGET_MESSAGE and f["raken"]["stale"] is True
    assert f["raken"]["as_of"] == "2026-11-18T09:05:00-06:00"
    assert jobs(body)["job:26.050"]["actual_hours"] == 80
    assert jobs(body)["job:26.601"]["actual_hours"] == 16


def test_a_calendar_outage_keeps_the_foremen_figures_last_good_read(client, world, monkeypatch):
    """A refresh while Google Calendar cannot be reached knows no Foremen job; once the calendar
    is back, the Plaza still shows the last good read without another refresh."""
    refresh(client)
    pc.cache_clear()
    world[0].fail = True
    later(monkeypatch, 60)
    assert refresh(client)["error"]
    world[0].fail = False
    pc.cache_clear()
    assert jobs(get(client))["job:26.050"]["actual_hours"] == 80


def test_a_job_whose_deadline_is_past_the_longer_reads_last_day_is_never_shown_on_part_of_its_hours(
        client, world, monkeypatch):
    """The Rink runs October 26 to November 20. Wednesday's longer read reads through November 17;
    from then on it fails (here, past the call cap). On Monday December 7 the Rink is finished and
    off Plan vs Actual, and its November 19 hours were never read: it is left out as hours not
    read, never shown 70 hours under on its October hours alone."""
    world[0].events += [bar("rk", "26.617, Example Rink (2) (Sam)", "2026-10-26", "2026-11-20"),
                        bar("rp", "26.618, Example Rampart (2) (Lee)", "2026-11-30",
                            "2026-12-11")]
    world[1].projects += [project("r-77", "26.617", "Example Rink"),
                          project("r-78", "26.618", "Example Rampart")]
    world[1].cards.append(card("r-77", "2026-10-27", "w-9", 30))
    world[2].rows += [estimate("d-77", "Example Rink", "26.617", 100),
                      estimate("d-78", "Example Rampart", "26.618", 100)]
    refresh(client)
    world[1].cards += [card("r-77", "2026-11-19", "w-9", 30), card("r-78", "2026-12-01", "w-9", 8)]
    monkeypatch.setattr(raken_actuals, "CALL_CAP", 5)
    monkeypatch.setattr(pc, "today_central", lambda: dt.date(2026, 12, 7))
    pc.cache_clear()
    later(monkeypatch, 19 * 24 * 60)
    body = refresh(client)
    assert body["raken"]["message"] is None, "Plan vs Actual's own read went through"
    assert "job:26.617" not in by_key(body), "the Rink is off Plan vs Actual"
    assert body["foremen"]["raken"]["through"] == "2026-11-17"
    assert body["foremen"]["raken"]["stale"] is True
    assert "job:26.617" not in jobs(body)
    assert left_out(body)["job:26.617"] == ("hours_not_read", "2026-11-20")
    assert jobs(body)["job:26.050"]["actual_hours"] == 80, "a job the longer read covers still shows"


def test_a_later_good_read_brings_the_foremen_figures_up_to_date(client, world, monkeypatch):
    monkeypatch.setattr(raken_actuals, "CALL_CAP", 5)
    assert left_out(refresh(client))["job:26.050"][0] == "hours_not_read"
    monkeypatch.setattr(raken_actuals, "CALL_CAP", 400)
    later(monkeypatch, 60)
    body = refresh(client)
    assert body["foremen"]["raken"]["message"] is None
    assert body["foremen"]["raken"]["stale"] is False
    assert jobs(body)["job:26.050"]["actual_hours"] == 80


# ── Claude ────────────────────────────────────────────────────────────────────
def test_the_foremen_jobs_budget_lookup_asks_claude_nothing(client, world, claude):  # noqa: F811
    """The Grange (on Foremen only) and the Depot (on Plan vs Actual) each have two estimates
    about equally close by name. Only Plan vs Actual's tie is asked about after a refresh."""
    drafts = world[2]
    drafts.rows = [e for e in drafts.rows if e["id"] not in ("d-61", "d-69")] + [
        estimate("d-81", "Example Grange North", "", 90),
        estimate("d-82", "Example Grange South", "", 75),
        estimate("d-83", "Example Depot North", "", 90),
        estimate("d-84", "Example Depot South", "", 75)]
    get(client)
    refresh(client)
    assert pva_claude.wait_idle(10)
    get(client)
    refresh(client)
    assert pva_claude.wait_idle(10)
    asked = [j["job"]["name"] for call in claude.calls
             for j in (call.get("jobs") or {}).values() if isinstance(j, dict) and "estimates" in j]
    assert asked == ["Example Depot"], "only Plan vs Actual's tie is asked about"
    assert "Example Grange" not in repr(claude.calls)
    assert left_out(get(client))["job:26.609"][0] == "no_budget"
