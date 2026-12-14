"""Hours a day is ONE number again, 8 until an admin changes it (Hanz, 2026-12-04), THROUGH THE API.

Treadwell's rule: over 8 hours a day, or 40 a week, is overtime, so a crew member's Workday counts
for 8 hours, one figure, everywhere. The 8-to-10 range (#896) is gone: no "_high" figure, no Might
go over status, count or filter, and one column per figure in the download. A settings file kept
while the range was live ({"hours_a_day_low": 9, "hours_a_day_high": 11}) reads as its LOW end; a
file from before the range ({"hours_per_workday": 7}) reads as itself; nothing kept reads as 8.

With test_raken_actuals' fake Google calendar and fake Raken. "Today" is Wednesday 2026-11-18
(Central): so far runs through Tuesday 2026-11-17. PUBLIC REPO: every job and number is made up.
"""
import json

import pytest

import pva_settings
from test_plan_vs_actual import mob
from test_plan_vs_actual_xlsx import HEADERS, download, rows as sheet_rows, summary
from test_pva_budget import as_admin, drafts, estimate  # noqa: F401
from test_raken_actuals import (_clean, by_key, card, client, fake, get, google,  # noqa: F401
                                project, refresh)

SETTINGS = "/api/project-analytics/settings"
# Mon Nov 16 to Fri Nov 20, 3 people: Mon and Tue so far, Wed (today), Thu and Fri ahead.
HALL = mob("h", "26.602, Example Hall (3) (Lee)", "2026-11-16", "2026-11-20", "11")


@pytest.fixture(autouse=True)
def _settings(monkeypatch, tmp_path):
    monkeypatch.setattr(pva_settings, "SETTINGS_FILE", tmp_path / "pva_settings.json")
    pva_settings.reset_for_tests()
    yield
    pva_settings.reset_for_tests()


def keep(data):
    """A settings file on the volume, as an earlier version of the tool left it."""
    pva_settings.SETTINGS_FILE.write_text(json.dumps(data), encoding="utf-8")
    pva_settings.reset_for_tests()


def hall(google, fake, drafts):
    """The Hall clocked in Mon and Tue, 3 people x 8 hours: 48 Actual hours; 200 Budgeted."""
    google.events = [HALL]
    fake.projects = [project("r-2", "26.602", "Example Hall")]
    fake.cards = [card("r-2", day, w, 8) for day in ("2026-11-16", "2026-11-17")
                  for w in ("w-1", "w-2", "w-3")]
    drafts.rows = [estimate("d-2", "Example Hall", "26.602", 200)]


def walk(value, path=""):
    """Every (path, key) in a JSON value."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield path, k
            yield from walk(v, path + "/" + str(k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from walk(v, "%s[%d]" % (path, i))


# ── the setting ───────────────────────────────────────────────────────────────
def test_with_nothing_kept_the_hours_a_day_are_8(client, google, fake, drafts):
    hall(google, fake, drafts)
    body = refresh(client)
    assert body["hours_per_workday"] == 8
    p = by_key(body)["job:26.602"]
    assert p["planned_hours"] == 48, "2 days x 3 people x 8"
    assert p["raken"]["projected_total_hours"] == 120, "48 + 3 days x 3 x 8"


def test_a_file_kept_while_the_range_was_live_reads_as_its_low_end(client, google, fake, drafts):
    keep({"version": 2, "hours_a_day_low": 9, "hours_a_day_high": 11, "by": "pat@example.com",
          "at": "2026-12-03T09:00:00-06:00"})
    hall(google, fake, drafts)
    body = refresh(client)
    assert body["hours_per_workday"] == 9
    p = by_key(body)["job:26.602"]
    assert p["planned_hours"] == 54, "2 days x 3 people x 9, never x 11"
    assert p["raken"]["projected_total_hours"] == 48 + 81, "48 + 3 days x 3 x 9"
    assert p["raken"]["over_under"] == 200 - 129


def test_a_file_from_before_the_range_reads_as_its_own_number(client, google, fake, drafts):
    keep({"version": 1, "hours_per_workday": 7, "by": "pat@example.com",
          "at": "2026-11-20T09:00:00-06:00"})
    hall(google, fake, drafts)
    assert get(client)["hours_per_workday"] == 7
    assert pva_settings.hours_per_workday() == 7


@pytest.mark.parametrize("kept", [
    {"version": 2, "hours_a_day_low": 30, "hours_a_day_high": 31},
    {"version": 2, "hours_a_day_low": "eight", "hours_a_day_high": 10},
    {"version": 2, "hours_a_day_high": 10},
    ["not", "a", "dict"],
])
def test_a_kept_low_end_that_is_no_whole_number_from_1_to_24_reads_as_8(kept):
    keep(kept)
    assert pva_settings.hours_per_workday() == 8


def test_an_admins_save_keeps_one_number_and_drops_the_old_range(client, google, fake, drafts,
                                                               as_admin):
    keep({"version": 2, "hours_a_day_low": 9, "hours_a_day_high": 11})
    hall(google, fake, drafts)
    r = client.put(SETTINGS, json={"hours_per_workday": 10})
    assert r.status_code == 200, r.text
    assert r.json()["hours_per_workday"] == 10
    kept = json.loads(pva_settings.SETTINGS_FILE.read_text(encoding="utf-8"))
    assert kept["hours_per_workday"] == 10
    assert "hours_a_day_low" not in kept and "hours_a_day_high" not in kept
    pva_settings.reset_for_tests()
    assert pva_settings.hours_per_workday() == 10, "read back after a restart"


def test_a_save_of_two_numbers_is_refused_plainly(client, google, fake, drafts, as_admin):
    hall(google, fake, drafts)
    r = client.put(SETTINGS, json={"low": 8, "high": 10})
    assert r.status_code == 400
    assert r.json()["detail"] == "Hours a day must be a whole number from 1 to 24."


# ── every figure single ───────────────────────────────────────────────────────
def test_no_figure_in_the_response_is_a_range_and_no_job_might_go_over(client, google, fake,
                                                                       drafts):
    """The Hall is projected at 120 against 200; at a high end of 10 it was never a second figure."""
    hall(google, fake, drafts)
    body = refresh(client)
    keys = list(walk(body))
    assert not [pk for pk in keys if pk[1].endswith("_high") or pk[1].endswith("_low")], keys
    assert not [pk for pk in keys if "might" in pk[1]], "no Might go over anywhere"
    assert "hours_a_day" not in body
    assert set(body["summary"]["counts"]) == {"on_plan", "behind", "over_budget", "not_linked"}
    p = by_key(body)["job:26.602"]
    assert p["statuses"] == ["on_plan"]
    assert [d["planned_hours"] for d in p["day_by_day"]] == [24, 24, 24, 24, 24]
    lw = body["summary"]["last_week"]
    assert set(lw) == {"from", "to", "planned_hours", "actual_hours", "crew_size_missing",
                       "jobs", "raken"}
    assert set(body["summary"]["budget"]) == {"budgeted_hours", "projected_total_hours",
                                              "over_under", "jobs", "linked_jobs"}
    assert body["summary"]["budget"]["projected_total_hours"] == 120


def test_a_might_go_over_filter_in_the_address_filters_nothing(client, google, fake, drafts):
    hall(google, fake, drafts)
    refresh(client)
    _r, wb = download(client, status="might_go_over")
    assert [x["Name"] for x in sheet_rows(wb)] == ["Example Hall"]
    assert summary(wb)["Status filter"] == "All jobs"


def test_the_download_has_one_column_per_figure(client, google, fake, drafts):
    hall(google, fake, drafts)
    refresh(client)
    _r, wb = download(client)
    assert not [h for h in HEADERS if "high" in h.lower() or " to " in h or "might" in h.lower()]
    (x,) = sheet_rows(wb)
    assert (x["Budgeted hours so far"], x["Projected total hours"], x["Over/under"]) == (48, 120, 80)
    labels = [r[0].value for r in wb["Summary"].iter_rows() if r[0].value]
    assert not [label for label in labels if "high" in str(label).lower()
                or "might" in str(label).lower()]
