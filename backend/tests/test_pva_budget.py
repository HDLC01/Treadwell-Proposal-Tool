"""Project Analytics, Budgeted hours from estimates (#877, spec #875), THROUGH THE HTTP API.

Replaces Raken's production insights (#783) for the Budget pair: Raken will not give them to us.
Every GET sets each row's "budget" from the estimates in the tool (backend/pva_budget.py, whose rules
are in test_pva_budget_rules.py), whatever the state of Raken; the Raken side's Budget pair and the
statuses read it back. With test_raken_actuals' fake Google calendar and fake Raken, and
test_plan_vs_actual's fake drafts table carrying made-up estimates. The claims that cost something
when they are wrong:

  * a job's Budgeted hours are the man-hours of every estimate with its Job number, added up, and
    show before Raken is ever connected;
  * Raken's production insights are never read; Projected total hours stay no figure until #878, so
    no job is Over budget, and a job with no Budgeted hours can still be On plan;
  * the estimates not read is "not read", never "No estimate found";
  * an admin's Yes, or pick, is kept on the data volume and wins over every later match, after a
    refresh and after a restart; only an admin can make one, and the picker is theirs too;
  * no name, Job number or figure reaches the log.

"Today" is Wednesday 2026-11-18 (Central). PUBLIC REPO: every job, estimate and number is made up.
"""
import logging

import pytest

import main
import pva_budget
import supabase_client
from test_plan_vs_actual import FakeDrafts
from test_raken_actuals import (JOB, _clean, by_key, card, client, fake, get, google,  # noqa: F401
                                project, refresh)

LINK = "/api/project-analytics/budget-link"
PICK = "/api/project-analytics/estimates"
ON_TIME = [card("r-1", "2026-11-16", "w-1", 8), card("r-1", "2026-11-17", "w-1", 8)]


def estimate(eid, name, job_number="", man_hours=100, **extra):
    return dict({"id": eid, "created_at": "2026-09-01", "updated_at": "2026-09-01T00:00:00+00:00",
                 "job_number": job_number, "project_name": name, "man_hours": man_hours}, **extra)


@pytest.fixture
def drafts(google, monkeypatch, tmp_path):
    """The drafts table (after `google`, which installs one of its own) and an empty data folder."""
    db = FakeDrafts()
    monkeypatch.setattr(supabase_client, "get_client", lambda: db)
    monkeypatch.setattr(pva_budget, "LINKS_FILE", tmp_path / "pva_budget_links.json")
    pva_budget.reset_for_tests()
    yield db
    pva_budget.reset_for_tests()


@pytest.fixture
def as_admin(monkeypatch):
    monkeypatch.setattr(main.profiles, "get_by_email",
                        lambda e: {"id": "a1", "email": e, "role": "admin", "status": "active"})
    main._profile_cache_clear()


def linked(fake):
    fake.projects = [project("r-1", "26.501", "Example Clinic")]
    fake.cards = list(ON_TIME)


# ── Budgeted hours on every row ───────────────────────────────────────────────
def test_budgeted_hours_add_up_the_estimates_with_the_job_number_before_raken_is_connected(
        client, google, drafts):
    google.events = [JOB]
    drafts.rows = [estimate("d-1", "Example Clinic Base", "26.501", 120),
                   estimate("d-2", "Example Clinic Alternate", "26.501", 40),
                   estimate("d-3", "Example Clinic Old", "26.501", 999, deleted=True),
                   estimate("d-4", "Example Clinic Split", "26.501", 999, split_failed="true")]
    p = by_key(get(client))["job:26.501"]
    b = p["budget"]
    assert b["state"] == "found" and b["how"] == "job_number"
    assert b["budgeted_hours"] == 160, "trashed drafts and failed splits are not estimates"
    assert sorted(e["id"] for e in b["estimates"]) == ["d-1", "d-2"]
    assert p["raken"]["state"] == "not_connected", "the budget is the job's, not Raken's"
    assert drafts.estimate_queries == 1, "one read of the estimates for the whole list"


def test_the_estimates_are_read_page_by_page(client, google, drafts, monkeypatch):
    monkeypatch.setattr(pva_budget, "PAGE_ROWS", 2)
    google.events = [JOB]
    drafts.rows = [estimate("d-%d" % i, "Example %d" % i, "26.501" if i == 5 else "", 10)
                   for i in range(1, 6)]
    b = by_key(get(client))["job:26.501"]["budget"]
    assert b["budgeted_hours"] == 10 and drafts.estimate_queries == 3


def test_a_strong_name_match_says_so_and_an_unsure_one_is_a_suggestion(client, google, drafts):
    google.events = [JOB, mob_for("k", "26.502, Example Depot (2) (Lee)")]
    drafts.rows = [estimate("d-1", "Example Clinic, LLC", "", 240),
                   estimate("d-2", "Example Depot Annex", "", 90)]
    rows = by_key(get(client))
    assert rows["job:26.501"]["budget"]["how"] == "name"
    assert rows["job:26.501"]["budget"]["budgeted_hours"] == 240
    s = rows["job:26.502"]["budget"]
    assert s["state"] == "suggested" and s["budgeted_hours"] is None
    assert s["suggestion"]["id"] == "d-2"


def test_no_estimate_found_has_no_figure(client, google, drafts):
    google.events = [JOB]
    b = by_key(get(client))["job:26.501"]["budget"]
    assert b["state"] == "none" and b["reason"] == "no_estimate" and b["budgeted_hours"] is None


def test_estimates_not_read_is_not_read_never_no_estimate_found(client, google, drafts):
    google.events = [JOB]
    drafts.fail_estimates = True
    body = get(client)
    assert body["ok"] is True and body["projects"], "the calendar side still shows"
    assert by_key(body)["job:26.501"]["budget"]["state"] == "not_read"


# ── the Raken side's Budget pair and the statuses ─────────────────────────────
def test_the_budget_pair_reads_budgeted_hours_from_the_estimate_and_raken_insights_are_not_read(
        client, google, drafts, fake):
    google.events = [JOB]
    linked(fake)
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 1200)]
    p = by_key(refresh(client))["job:26.501"]
    r = p["raken"]
    assert r["state"] == "linked"
    assert r["budget"] == "shown" and r["budgeted_hours"] == 1200
    assert r["projected_total_hours"] is None and r["over_under"] is None, "#878 works it out"
    assert p["statuses"] == ["on_plan"], "never Over budget without a projection"
    assert fake.insight_calls == [], "Raken's production insights are no longer read"


def test_a_job_with_no_budgeted_hours_can_be_on_plan_and_is_never_over_budget(
        client, google, drafts, fake):
    google.events = [JOB]
    linked(fake)
    p = by_key(refresh(client))["job:26.501"]
    assert p["raken"]["budget"] == "none" and p["raken"]["budgeted_hours"] is None
    assert p["statuses"] == ["on_plan"]


def test_a_suggestion_is_no_budget_yet(client, google, drafts, fake):
    google.events = [JOB]
    linked(fake)
    drafts.rows = [estimate("d-1", "Example Clinic Annex", "", 300)]
    p = by_key(refresh(client))["job:26.501"]
    assert p["budget"]["state"] == "suggested"
    assert p["raken"]["budget"] == "none" and p["raken"]["budgeted_hours"] is None


def test_estimates_not_read_leave_a_linked_job_unflagged(client, google, drafts, fake):
    """Its budget is not known, so it is not called On plan (it could be Over budget once #878
    projects it): the summary counts it under none."""
    google.events = [JOB]
    linked(fake)
    drafts.fail_estimates = True
    body = refresh(client)
    p = by_key(body)["job:26.501"]
    assert p["raken"]["budget"] == "not_read" and p["statuses"] == []
    assert body["summary"]["unflagged"] == 1


def test_the_budget_totals_add_up_budgeted_hours_and_leave_the_projection_unknown(
        client, google, drafts, fake):
    google.events = [JOB, mob_for("k", "26.502, Example Depot (2) (Lee)")]
    fake.projects = [project("r-1", "26.501", "Example Clinic"),
                     project("r-2", "26.502", "Example Depot")]
    fake.cards = list(ON_TIME) + [card("r-2", "2026-11-16", "w-2", 8),
                                  card("r-2", "2026-11-17", "w-2", 8)]
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 100),
                   estimate("d-2", "Example Depot", "26.502", 50)]
    b = refresh(client)["summary"]["budget"]
    assert b["budgeted_hours"] == 150 and b["jobs"] == 2 and b["linked_jobs"] == 2
    assert b["projected_total_hours"] is None and b["over_under"] is None


# ── confirmed links ───────────────────────────────────────────────────────────
def test_an_admin_confirms_a_suggestion_and_it_wins_from_then_on(
        client, google, drafts, as_admin):
    google.events = [JOB]
    drafts.rows = [estimate("d-1", "Example Clinic Annex", "", 300)]
    assert by_key(get(client))["job:26.501"]["budget"]["state"] == "suggested"
    r = client.post(LINK, json={"key": "job:26.501", "draft_id": "d-1"})
    assert r.status_code == 200, r.text
    b = by_key(r.json())["job:26.501"]["budget"]
    assert b["state"] == "found" and b["how"] == "confirmed" and b["budgeted_hours"] == 300
    # A later estimate with the Job number never takes over, after a restart either.
    drafts.rows.append(estimate("d-2", "Example Clinic", "26.501", 999))
    pva_budget.reset_for_tests()
    b = by_key(get(client))["job:26.501"]["budget"]
    assert b["how"] == "confirmed" and [e["id"] for e in b["estimates"]] == ["d-1"]


def test_a_confirmed_link_survives_a_refresh(client, google, drafts, fake, as_admin):
    google.events = [JOB]
    linked(fake)
    drafts.rows = [estimate("d-1", "Made-up Old Estimate", "", 77)]
    assert client.post(LINK, json={"key": "job:26.501", "draft_id": "d-1"}).status_code == 200
    p = by_key(refresh(client))["job:26.501"]
    assert p["budget"]["how"] == "confirmed" and p["raken"]["budgeted_hours"] == 77


def test_only_an_admin_confirms_or_opens_the_picker(client, google, drafts):
    google.events = [JOB]
    drafts.rows = [estimate("d-1", "Example Clinic", "", 300)]
    assert client.post(LINK, json={"key": "job:26.501", "draft_id": "d-1"}).status_code == 403
    assert client.get(PICK, params={"name": "Example Clinic"}).status_code == 403
    assert not pva_budget.LINKS_FILE.exists()


@pytest.mark.parametrize("body, status", [
    ({"key": "job:26.501", "draft_id": "d-missing"}, 404),
    ({"key": "job:26.501", "draft_id": "d-zero"}, 404),
    ({"key": "", "draft_id": "d-1"}, 400),
    ({"key": "x" * 301, "draft_id": "d-1"}, 400),
])
def test_a_link_to_an_estimate_that_is_not_there_is_refused_plainly(
        client, google, drafts, as_admin, body, status):
    drafts.rows = [estimate("d-1", "Example Clinic", "", 300),
                   estimate("d-zero", "Example Clinic", "", 0)]
    r = client.post(LINK, json=body)
    assert r.status_code == status
    assert r.json()["detail"] == pva_budget.NOT_FOUND_MESSAGE
    assert not pva_budget.LINKS_FILE.exists()


def test_the_picker_lists_estimates_closest_first_and_searches(client, google, drafts, as_admin):
    drafts.rows = [estimate("d-1", "Sample Depot", "26.300", 90),
                   estimate("d-2", "Example Clinic", "26.501", 120),
                   estimate("d-3", "Example Clinic", "", 0)]
    got = client.get(PICK, params={"name": "Example Clinic"}).json()
    assert got["ok"] is True and [e["id"] for e in got["estimates"]] == ["d-2", "d-1"]
    got = client.get(PICK, params={"name": "Example Clinic", "q": "depot"}).json()
    assert [e["id"] for e in got["estimates"]] == ["d-1"]


def test_the_picker_says_plainly_when_the_estimates_cannot_be_read(
        client, google, drafts, as_admin):
    drafts.fail_estimates = True
    r = client.get(PICK, params={"name": "Example Clinic"})
    assert r.status_code == 503 and r.json()["detail"] == pva_budget.NOT_READ_MESSAGE


def test_no_name_job_number_or_figure_reaches_the_log(client, google, drafts, as_admin, caplog):
    caplog.set_level(logging.DEBUG)
    google.events = [JOB]
    drafts.rows = [estimate("d-1", "Secret Made-up Clinic", "", 4321)]
    get(client)
    client.post(LINK, json={"key": "job:26.501", "draft_id": "d-1"})
    drafts.fail_estimates = True
    get(client)
    text = caplog.text
    for secret in ("Secret Made-up Clinic", "26.501", "4321", "d-1"):
        assert secret not in text


def mob_for(eid, summary):
    from test_plan_vs_actual import mob
    return mob(eid, summary, "2026-11-16", "2026-11-20", "11")
