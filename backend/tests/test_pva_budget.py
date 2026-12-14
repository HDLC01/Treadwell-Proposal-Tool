"""Project Analytics, Budgeted hours from estimates (#877, spec #875), THROUGH THE HTTP API.

Replaces Raken's production insights (#783) for the Budget pair: Raken will not give them to us.
Every GET sets each row's "budget" from the estimates in the tool (backend/pva_budget.py, whose rules
are in test_pva_budget_rules.py), whatever the state of Raken; the Raken side's Budget pair and the
statuses read it back. With test_raken_actuals' fake Google calendar and fake Raken, and
test_plan_vs_actual's fake drafts table carrying made-up estimates. The claims that cost something
when they are wrong:

  * a job's Budgeted hours are the man-hours of every estimate with its Job number, added up, and
    show before Raken is ever connected;
  * Raken's production insights are never read; Projected total hours are Treadwell's own (#878,
    test_pva_projection.py), and a job with no Budgeted hours can still be On plan;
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
from _log_text import without_timestamps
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


def by_name(body):
    return {p["name"]: p for p in body["projects"]}


def test_a_job_with_no_number_finds_its_won_estimate_by_name_unless_the_number_is_on_the_calendar(
        client, google, drafts):
    """A won job's copied draft drops its Job number, so its calendar bar often has none while the
    estimate has one. A numbered estimate whose number is another job on the calendar stays that
    job's budget."""
    google.events = [JOB, mob_for("w", "Sample Storage Yard (2) (Lee)"),
                     mob_for("h", "Example Hall (2) (Lee)")]
    drafts.rows = [estimate("d-1", "Sample Storage Yard", "26.101", 210),
                   estimate("d-2", "Example Hall", "26.501", 50)]
    rows = by_name(get(client))
    w = rows["Sample Storage Yard"]["budget"]
    assert w["state"] == "found" and w["how"] == "name" and w["budgeted_hours"] == 210
    assert rows["Example Hall"]["budget"]["state"] == "none", "26.501 is Example Clinic's"
    assert rows["Example Clinic"]["budget"]["budgeted_hours"] == 50


def test_the_estimates_are_read_once_for_a_minute_of_gets_and_again_after_a_save(
        client, google, drafts, as_admin):
    """Every GET, polling during a refresh included, would otherwise read every draft. A read that
    failed is not kept."""
    google.events = [JOB]
    drafts.fail_estimates = True
    get(client)
    drafts.fail_estimates = False
    drafts.rows = [estimate("d-1", "Example Clinic Annex", "", 300)]
    get(client)
    get(client)
    assert drafts.estimate_queries == 2, "the failed read, then one good read for both GETs"
    assert client.post(LINK, json={"key": "job:26.501", "draft_id": "d-1"}).status_code == 200
    assert by_key(get(client))["job:26.501"]["budget"]["how"] == "confirmed"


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
    # #878: 16 Actual hours + Wed (today), Thu and Fri x 3 x 8 = 88; 1200 - 88 = 1112.
    assert r["projected_total_hours"] == 88 and r["over_under"] == 1112, "#878's projection"
    assert p["statuses"] == ["on_plan"]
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
    """Its budget is not known, so it is not called On plan (it could be Over budget): the summary
    counts it under none."""
    google.events = [JOB]
    linked(fake)
    drafts.fail_estimates = True
    body = refresh(client)
    p = by_key(body)["job:26.501"]
    assert p["raken"]["budget"] == "not_read" and p["statuses"] == []
    assert body["summary"]["unflagged"] == 1


def test_the_budget_totals_add_up_budgeted_hours_and_the_projections(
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
    # #878: the Clinic 16 + 3 days x 3 x 8 = 88, the Depot 16 + 3 days x 2 x 8 = 64.
    assert b["projected_total_hours"] == 88 + 64 and b["over_under"] == 150 - 152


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


def test_an_admin_puts_back_the_automatic_match_and_the_sum_returns(
        client, google, drafts, as_admin):
    """Change on a budget adding up two proposals saves one estimate; "Use the automatic match"
    removes that link, so the Job number's sum comes back, after a restart too."""
    google.events = [JOB]
    drafts.rows = [estimate("d-1", "Example Clinic Base", "26.501", 120),
                   estimate("d-2", "Example Clinic Alternate", "26.501", 40),
                   estimate("d-3", "Made-up Old Estimate", "", 70)]
    assert client.post(LINK, json={"key": "job:26.501", "draft_id": "d-3"}).status_code == 200
    r = client.delete(LINK, params={"key": "job:26.501"})
    assert r.status_code == 200, r.text
    b = by_key(r.json())["job:26.501"]["budget"]
    assert b["how"] == "job_number" and b["budgeted_hours"] == 160
    pva_budget.reset_for_tests()
    assert by_key(get(client))["job:26.501"]["budget"]["how"] == "job_number"
    assert client.delete(LINK, params={"key": "job:26.501"}).status_code == 200, \
        "nothing to remove is not an error"


def test_two_admins_saving_at_once_both_keep_their_link(drafts, monkeypatch):
    """Each save reads the kept links, adds one and writes them all back: without one lock across
    the three steps, two saves at once would each write back a list missing the other's."""
    import threading
    import time
    drafts.rows = [estimate("d-%d" % i, "Example %d" % i, "", 10) for i in range(6)]
    real_write = pva_budget.write_json

    def slow_write(path, data):
        time.sleep(0.05)
        real_write(path, data)

    monkeypatch.setattr(pva_budget, "write_json", slow_write)
    threads = [threading.Thread(target=pva_budget.confirm,
                                args=("job:26.50%d" % i, "d-%d" % i, "pat.admin@example.com"))
               for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    pva_budget.reset_for_tests()
    assert sorted(pva_budget.load_links()) == ["job:26.50%d" % i for i in range(6)]


def test_a_snapshot_keeps_each_jobs_own_budget_linked_to_raken_or_not(
        client, google, drafts, fake, monkeypatch, fake_supabase):
    import pva_snapshots
    snaps = fake_supabase()
    monkeypatch.setattr(pva_snapshots, "get_client", lambda: snaps)
    google.events = [JOB]
    fake.projects = [project("r-9", "26.999", "Sample Depot")]
    drafts.rows = [estimate("d-1", "Example Clinic", "26.501", 120)]
    p = by_key(refresh(client))["job:26.501"]
    assert p["statuses"] == ["not_linked"]
    kept = snaps.store["pva_snapshots"][0]["figures"]
    assert kept["budget"] == {"state": "found", "how": "job_number", "budgeted_hours": 120,
                              "reason": None}


def test_only_an_admin_confirms_or_opens_the_picker(client, google, drafts):
    google.events = [JOB]
    drafts.rows = [estimate("d-1", "Example Clinic", "", 300)]
    assert client.post(LINK, json={"key": "job:26.501", "draft_id": "d-1"}).status_code == 403
    assert client.get(PICK, params={"name": "Example Clinic"}).status_code == 403
    assert client.delete(LINK, params={"key": "job:26.501"}).status_code == 403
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
    drafts.rows = [estimate("d-secret-907", "Secret Made-up Clinic", "", 98765)]
    get(client)
    client.post(LINK, json={"key": "job:26.501", "draft_id": "d-secret-907"})
    drafts.fail_estimates = True
    get(client)
    # Clock readings out: the audit line's "ts" once held "4321" (".432128") and failed CI.
    text = without_timestamps(caplog.text)
    for secret in ("Secret Made-up Clinic", "26.501", "98765", "d-secret-907"):
        assert secret not in text


def mob_for(eid, summary):
    from test_plan_vs_actual import mob
    return mob(eid, summary, "2026-11-16", "2026-11-20", "11")
