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


def by_name(body):
    return {p["name"]: p for p in body["projects"]}


# ── the Raken side's Budget pair and the statuses ─────────────────────────────


def test_a_job_with_no_budgeted_hours_can_be_on_plan_and_is_never_over_budget(
        client, google, drafts, fake):
    google.events = [JOB]
    linked(fake)
    p = by_key(refresh(client))["job:26.501"]
    assert p["raken"]["budget"] == "none" and p["raken"]["budgeted_hours"] is None
    assert p["statuses"] == ["on_plan"]


# ── confirmed links ───────────────────────────────────────────────────────────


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
