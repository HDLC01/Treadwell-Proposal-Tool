"""Project Analytics: Budgeted hours from Raken (#1165, spec #1162).

Exercised through the HTTP API (GET and POST refresh) with test_plan_vs_actual's fake calendar and
test_raken_actuals' fake Raken, which answers GET /budgets with each project's cost-code entries.
"Today" is Wednesday 2026-11-18 (Central). PUBLIC REPO: every job, person, project, number and id
below is made up.
"""
import io
import logging

import openpyxl
import pytest

import raken
import raken_actuals
from _log_text import without_timestamps
from test_plan_vs_actual import mob
from test_raken_actuals import (JOB, _clean, by_key, card, client, fake, get, give_budget,  # noqa: F401
                                google, later, project, refresh, sign_in_again)
from test_raken import as_admin  # noqa: F401
from test_raken_mcp import connect, mcp  # noqa: F401

KEY = "job:26.501"
UUIDS = ["1111aaaa-0000-4000-8000-%012d" % i for i in range(1, 13)]


def one_job(google, fake, *hours, actual=16):
    google.events = [JOB]
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = [card("r-1", "2026-11-16", "w-1", actual / 2),
                  card("r-1", "2026-11-17", "w-1", actual / 2)]
    if hours:
        give_budget(fake, "r-1", *hours)


def the_row(body):
    return by_key(body)[KEY]


def test_budgeted_hours_are_every_raken_cost_code_added_up(client, google, fake):
    one_job(google, fake, 300, 80, 20, actual=312)
    r = the_row(refresh(client))
    side = r["raken"]
    assert side["budget"] == "shown" and side["budgeted_hours"] == 400
    assert side["budget_source"] == "raken" and r["budget_source"] == "raken"
    assert side["actual_hours"] == 312
    assert side["over_under"] == 400 - side["projected_total_hours"]
    assert r["statuses"] == ["on_plan"], "400 budgeted, 312 Actual, little ahead: not Over budget"
    assert fake.budget_calls == [["r-1"]]


def test_the_projection_does_not_change_with_the_budget(client, google, fake):
    one_job(google, fake)
    before = the_row(refresh(client))["raken"]["projected_total_hours"]
    give_budget(fake, "r-1", 10)
    raken_actuals.reset_for_tests()
    raken_actuals.STORE_FILE.unlink()
    r = the_row(refresh(client))
    assert r["raken"]["projected_total_hours"] == before
    assert r["statuses"] == ["over_budget"]
    assert r["raken"]["how_far_off"]["over_budget"]["budgeted_hours"] == 10


@pytest.mark.parametrize("hours", [(), (0,), (0, 0)])
def test_no_cost_codes_or_codes_adding_up_to_0_are_no_budget(client, google, fake, hours):
    one_job(google, fake, *hours, actual=40)
    body = refresh(client)
    r = the_row(body)
    assert r["raken"]["budget"] == "none" and r["raken"]["budgeted_hours"] is None
    assert r["raken"]["over_under"] is None and r["budget_source"] is None
    assert r["statuses"] == ["on_plan"]
    assert body["summary"]["budget"]["jobs"] == 0


def test_a_page_view_makes_no_raken_call(client, google, fake):
    one_job(google, fake, 400)
    refresh(client)
    calls = raken.calls_made()
    assert the_row(get(client))["raken"]["budgeted_hours"] == 400
    assert raken.calls_made() == calls and len(fake.budget_calls) == 1


def test_up_to_10_projects_a_call_only_for_numbers_on_exactly_one_project(client, google, fake):
    google.events = [mob("j%d" % i, "26.%d, Example %d (2)" % (600 + i, i), "2026-11-16",
                         "2026-11-20") for i in range(12)]
    google.events += [mob("twice", "26.700, Example Twice (2)", "2026-11-16", "2026-11-20"),
                      mob("none", "26.701, Example Nowhere (2)", "2026-11-16", "2026-11-20")]
    fake.projects = [project(UUIDS[i], "26.%d" % (600 + i), "Example %d" % i) for i in range(12)]
    fake.projects += [project("d-1", "26.700", "Example Twice"),
                      project("d-2", "26.700", "Example Twice Copy"),
                      project("other", "26.999", "Example Not On The Calendar")]
    for i in range(12):
        give_budget(fake, UUIDS[i], 100 + i)
    body = refresh(client)
    assert [len(c) for c in fake.budget_calls] == [10, 2]
    assert sorted(u for c in fake.budget_calls for u in c) == UUIDS
    assert by_key(body)["job:26.611"]["raken"]["budgeted_hours"] == 111
    assert by_key(body)["job:26.700"]["budget"] is None, "a Not linked row has no budget"
    assert body["summary"]["budget"]["jobs"] == 12


def test_a_second_page_of_cost_codes_is_read(client, google, fake):
    one_job(google, fake, 1, 2, 3, 4, 5)
    fake.page_size = 2
    assert the_row(refresh(client))["raken"]["budgeted_hours"] == 15
    assert len(fake.budget_calls) == 3


def test_entries_for_projects_not_asked_are_ignored(client, google, fake):
    one_job(google, fake, 40)
    fake.extra_budgets = [{"projectUuid": "someone-else", "budgetedHours": 999}]
    assert the_row(refresh(client))["raken"]["budgeted_hours"] == 40


@pytest.mark.parametrize("entry", [
    {"projectUuid": "r-1", "hoursBudgeted": 40}, {"project": "r-1", "budgetedHours": 40},
    {"projectUuid": "r-1", "budgetedHours": -1}, {"projectUuid": "r-1", "budgetedHours": "NaN"},
])
def test_entries_none_of_which_can_be_read_are_a_failed_read_never_no_budget(
        client, google, fake, entry):
    one_job(google, fake)
    fake.extra_budgets = [entry]
    body = refresh(client)
    r = the_row(body)
    assert r["raken"]["budget"] == "not_read" and r["statuses"] == []
    assert r["raken"]["actual_hours"] == 16, "the time cards still read"
    assert body["raken"]["budget_message"] == raken_actuals.BUDGETS_FAILED_MESSAGE


def test_one_unreadable_cost_code_is_a_failed_read_never_a_partial_total(
        client, google, fake, monkeypatch):
    one_job(google, fake, actual=50)
    fake.extra_budgets = [{"projectUuid": "r-1", "budgetedHours": 40},
                          {"projectUuid": "r-1", "budgetedHours": "n/a"}]
    body = refresh(client)
    r = the_row(body)
    assert r["raken"]["budget"] == "not_read" and r["raken"]["budgeted_hours"] is None
    assert r["statuses"] == [], "never Over budget on part of the cost codes"
    assert body["raken"]["budget_message"] == raken_actuals.BUDGETS_FAILED_MESSAGE
    fake.extra_budgets = []
    give_budget(fake, "r-1", 400)
    later(monkeypatch, 60)
    assert the_row(refresh(client))["raken"]["budgeted_hours"] == 400
    fake.extra_budgets = [{"projectUuid": "r-1", "budgetedHours": "n/a"}]
    later(monkeypatch, 120)
    body = refresh(client)
    assert the_row(body)["raken"]["budgeted_hours"] == 400, "the last good budget stays"
    assert body["raken"]["budget_message"] == raken_actuals.BUDGETS_FAILED_MESSAGE


def test_a_failed_budget_read_keeps_the_last_good_budgets(client, google, fake, monkeypatch):
    one_job(google, fake, 400)
    refresh(client)
    fake.budget_fail = 500
    google.events = [JOB, mob("k", "26.502, Example Depot (2)", "2026-11-16", "2026-11-20")]
    fake.projects.append(project("r-2", "26.502", "Example Depot"))
    later(monkeypatch, 60)
    body = refresh(client)
    rows = by_key(body)
    assert rows[KEY]["raken"]["budgeted_hours"] == 400
    assert rows["job:26.502"]["raken"]["budget"] == "not_read"
    assert rows["job:26.502"]["statuses"] == ["behind"]
    assert body["raken"]["stale"] is False and body["raken"]["message"] is None
    assert body["raken"]["budget_message"] == raken_actuals.BUDGETS_FAILED_MESSAGE
    assert body["summary"]["budget"]["jobs"] == 1


def test_out_of_calls_leaves_the_budgets_not_read_and_the_time_cards_read(
        client, google, fake, monkeypatch):
    one_job(google, fake, 400)
    # /projects and one piece of time cards: the cap is spent before /budgets.
    monkeypatch.setattr(raken_actuals, "CALL_CAP", 2)
    r = the_row(refresh(client))
    assert r["raken"]["actual_hours"] == 16 and r["raken"]["budget"] == "not_read"
    assert fake.budget_calls == []


def test_budget_calls_count_in_the_daily_budget(client, google, fake):
    one_job(google, fake, 400)
    before = raken.calls_today()
    refresh(client)
    assert raken.calls_today() - before == fake.project_calls + len(fake.card_calls) + 1


def test_a_budget_changed_in_raken_shows_after_the_next_refresh(client, google, fake, monkeypatch):
    one_job(google, fake, 400)
    refresh(client)
    give_budget(fake, "r-1", 500)
    later(monkeypatch, 60)
    assert the_row(refresh(client))["raken"]["budgeted_hours"] == 500
    fake.budgets = {}
    later(monkeypatch, 120)
    assert the_row(refresh(client))["raken"]["budget"] == "none"


def test_another_raken_sign_in_drops_the_budgets(client, google, fake, monkeypatch):
    one_job(google, fake, 400)
    refresh(client)
    sign_in_again()
    fake.budget_fail = 500
    later(monkeypatch, 60)
    assert the_row(refresh(client))["raken"]["budget"] == "not_read"


def test_through_the_mcp_no_budget_is_read_and_the_page_says_why(client, google, mcp, as_admin):
    google.events = [JOB]
    mcp.projects = [project("r-1", "26.501", "Example Clinic")]
    mcp.cards = [card("r-1", "2026-11-16", "w-1", 8), card("r-1", "2026-11-17", "w-1", 8)]
    assert connect(client, mcp).status_code == 200
    body = refresh(client)
    r = the_row(body)
    assert body["raken"]["source"] == "mcp"
    assert r["raken"]["actual_hours"] == 16
    assert r["raken"]["budget"] == "not_read" and r["statuses"] == []
    assert body["raken"]["budget_message"] == raken_actuals.BUDGETS_MCP_MESSAGE


def test_the_download_says_budgeted_hours_with_the_pages_notes(client, google, fake):
    google.events = [JOB, mob("k", "26.502, Example Depot (2)", "2026-11-16", "2026-11-20"),
                     mob("n", "26.503, Example Hall (2)", "2026-11-16", "2026-11-20")]
    fake.projects = [project("r-1", "26.501", "Example Clinic"),
                     project("r-2", "26.502", "Example Depot")]
    give_budget(fake, "r-1", 400)
    refresh(client)
    r = client.get("/api/project-analytics/export.xlsx")
    assert r.status_code == 200, r.text
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    ws = wb.worksheets[0]
    head = [c.value for c in ws[1]]
    assert "Budgeted hours" in head and "Budget" not in head
    rows = {ws.cell(row=n, column=1).value: {h: ws.cell(row=n, column=i + 1).value
                                             for i, h in enumerate(head)}
            for n in range(2, ws.max_row + 1)}
    assert rows["26.501"]["Budgeted hours"] == 400
    assert rows["26.502"]["Budgeted hours"] is None
    assert "No budget in Raken" in rows["26.502"]["Notes"]
    assert "budget" not in (rows["26.503"]["Notes"] or "").lower(), "Not linked has no budget"
    summary = {s[0].value: s[1].value for s in wb.worksheets[1].iter_rows(max_col=2)}
    assert summary["Budgeted hours"] == 400 and summary["Jobs with Budgeted hours"] == 1


def test_the_refresh_logs_counts_only(client, google, fake, caplog):
    caplog.set_level(logging.DEBUG)
    one_job(google, fake, 4321)
    refresh(client)
    text = without_timestamps(caplog.text)
    assert "budgets: asked for 1 project(s), 1 answered" in text
    for secret in ("4321", "made-up-code-r-1", "Example Clinic", "26.501"):
        assert secret not in text
