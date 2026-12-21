"""Basisboard and Leads on the worker's clock (#973, spec #967, seam 1).

Driven the way the app drives it: the notification worker ticks at the world's time
(tests/bell_world.py), and a signed-in person then reads the feed. Basisboard is answered at the
HTTP layer by tests/bb_http_fake.py, so the real basisboard_client runs (its paging, caches and
breaker) and every Basisboard request the server makes is counted.

  * Basisboard is read every 15 minutes during Central office hours (Monday to Friday, 7 AM to
    5 PM), never at night or at the weekend, within a daily request budget (1,000). The interval,
    the budget and an on/off switch are settings; staging's compose keeps the switch off, so
    staging reads Basisboard only when switched on by hand.
  * A day of it asks Basisboard far less than today does, whatever tabs are open: the bell's check
    reads nothing, and the Lead autopilot works from the worker's read instead of its own.
  * Stage moves (and new opportunities) are one Info item per sweep. Awarded is Normal. A Bid
    Calendar opportunity with no Project, its bid date 7 days out or closer, is Normal.
  * New Lead is Info and opens the Lead itself. A "pursue" score and an Estimate drafted are Normal,
    for the Estimating head.
  * The Lead autopilot is started by the worker, never by the bell's request or the Leads page.
  * The first read records a baseline only.

PUBLIC REPO: every Project, opportunity and person below is made up.
"""
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import basisboard_client
import bell
import leads
import leads_worker
import main
import notification_store
import notification_worker
import notifications
from bb_http_fake import FakeBasisboard, install
from bell_world import KYLE, RJ, WILL, client, launch, world  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]


def central(day, hour, minute=0):
    """`hour`:`minute` Central on `day` December 2026 (CST, UTC-6). The 15th is a Tuesday."""
    return datetime(2026, 12, day, 6, tzinfo=timezone.utc) + timedelta(hours=hour, minutes=minute)


def clock(when):
    local = when - timedelta(hours=6)
    return "%d:%02d" % (local.hour, local.minute)


@pytest.fixture
def bb(world, monkeypatch):
    fake = install(monkeypatch, lambda: world.now, FakeBasisboard())
    world.roles(estimating_head=[KYLE])
    monkeypatch.delenv("BELL_BASISBOARD_ENABLED", raising=False)
    monkeypatch.delenv("BELL_BASISBOARD_EVERY_MIN", raising=False)
    monkeypatch.delenv("BELL_BASISBOARD_DAILY_BUDGET", raising=False)
    leads_worker.offer_inbox(None)
    yield fake
    leads_worker.offer_inbox(None)


def run(world, start, minutes, every=1, each=None):
    """The worker's thread: one tick a minute (or every `every`) from `start`. `each(minute)` runs
    after each tick (a tab checking the bell)."""
    for m in range(0, minutes, every):
        world.now = start + timedelta(minutes=m)
        world.tick(scan=False)
        if each is not None:
            each(m)


def read_times(world, bb, start, minutes, **kw):
    """The times the worker read the board."""
    out = []
    for m in range(0, minutes, kw.pop("every", 1)):
        world.now = start + timedelta(minutes=m)
        before = bb.builds("pipeline")
        world.tick(scan=False)
        if bb.builds("pipeline") > before:
            out.append(clock(world.now))
    return out


def events(world, rule):
    return [e for e in world.store.get("notification_events", [])
            if (e.get("data") or {}).get("rule") == rule]


def later(world, minutes=15):
    world.now += timedelta(minutes=minutes)
    world.tick(scan=False)


# ── the clock: every 15 minutes, office hours only ───────────────────────────
def test_basisboard_is_read_every_15_minutes_in_central_office_hours(world, bb):
    world.now = central(15, 5)

    times = read_times(world, bb, central(15, 5), 14 * 60)            # 5 AM to 7 PM Tuesday

    assert times == ["%d:%02d" % (h, m) for h in range(7, 17) for m in (0, 15, 30, 45)]
    assert bb.builds("inbox") == 40, "the Lead inbox is read on the same clock"


def test_no_reads_at_night_or_at_the_weekend(world, bb):
    world.now = central(15, 17)
    run(world, central(15, 17), 14 * 60)                             # Tuesday 5 PM to Wednesday 7 AM
    assert bb.count() == 0
    run(world, central(19, 0), 48 * 60, every=5)                     # Saturday and Sunday
    assert bb.count() == 0


def test_the_interval_is_a_setting(world, bb, monkeypatch):
    monkeypatch.setenv("BELL_BASISBOARD_EVERY_MIN", "30")
    world.now = central(15, 7)

    times = read_times(world, bb, central(15, 7), 10 * 60)

    assert times == ["%d:%02d" % (h, m) for h in range(7, 17) for m in (0, 30)]


def test_a_full_day_stays_within_the_daily_budget(world, bb):
    world.now = central(15, 0)
    run(world, central(15, 0), 24 * 60)

    assert 0 < bb.count() <= 1000, bb.count()
    assert bb.builds("pipeline") == 40


def test_a_small_budget_stops_the_reads_for_the_rest_of_the_day(world, bb, monkeypatch):
    monkeypatch.setenv("BELL_BASISBOARD_DAILY_BUDGET", "100")
    world.now = central(15, 0)
    run(world, central(15, 0), 24 * 60, every=5)
    tuesday = bb.count()
    assert 0 < tuesday <= 100, tuesday
    assert bb.builds("pipeline") < 40, "the budget stopped the reads"

    run(world, central(16, 0), 24 * 60, every=5)                     # a new Central day
    assert 0 < bb.count() - tuesday <= 100


def test_the_budget_is_kept_across_a_restart(world, bb, monkeypatch):
    monkeypatch.setenv("BELL_BASISBOARD_DAILY_BUDGET", "100")
    world.now = central(15, 7)
    run(world, central(15, 7), 60, every=5)
    assert bb.count() > 0

    notification_worker.reset_for_tests()                             # the container restarts
    run(world, central(15, 8), 9 * 60, every=5)

    assert bb.count() <= 100, bb.count()


def test_with_the_basisboard_switch_off_nothing_is_read_but_the_portal_still_comes_in(
        world, bb, monkeypatch):
    monkeypatch.setenv("BELL_BASISBOARD_ENABLED", "off")
    world.project("p1", "Jayhawk")
    world.now = central(15, 7)
    run(world, central(15, 7), 10 * 60, every=5)
    world.customer_message("p1", "Jayhawk")
    world.tick(scan=False)

    assert bb.count() == 0
    assert world.card("kyle", "Jayhawk", tick=False)["level"] == "urgent"


def test_staging_reads_basisboard_only_when_switched_on_by_hand():
    staging = (ROOT / "docker-compose.staging.yml").read_text()
    prod = (ROOT / "docker-compose.yml").read_text()
    assert "BELL_BASISBOARD_ENABLED=${BELL_BASISBOARD_ENABLED:-off}" in staging
    assert "BELL_BASISBOARD_ENABLED" not in prod, "prod reads it on the default (on)"


# ── never more Basisboard requests than today ────────────────────────────────
def _autopilot(monkeypatch):
    """The Lead autopilot with nothing to score: its sweeps are what is counted."""
    monkeypatch.setitem(leads_worker._HOOKS, "prequalify", lambda msg, actor_email=None: {})
    monkeypatch.setitem(leads_worker._HOOKS, "create_estimate", lambda *a, **k: {})
    monkeypatch.setattr(leads, "get_lead_states",
                        lambda ids: {i: {"ai": {"fit_score": 1}} for i in ids})


def test_a_day_asks_basisboard_far_less_than_today(world, bb, monkeypatch):
    """Today (the bell before #973): every minute a tab is in view, 7 AM to 5 PM, today's builder
    reads Basisboard and the Lead inbox, and the Lead autopilot reads the inbox itself every 90
    seconds around the clock. Now: the worker ticks every minute, a tab checks every minute in office
    hours and a hidden one every 5 minutes all day, and the autopilot sweeps every 90 seconds. Both
    counted in Basisboard requests over a whole weekday."""
    _autopilot(monkeypatch)
    for second in range(0, 24 * 3600, 30):
        world.now = central(15, 0) + timedelta(seconds=second)
        if second % 60 == 0 and 7 * 3600 <= second < 17 * 3600:
            notifications.collect_items([], from_audit_log=False, basisboard=True)
        if second % 90 == 0:
            basisboard_client.get_inbox()                    # the old autopilot's own read
    today = bb.count()
    bb.requests.clear()

    for second in range(0, 24 * 3600, 30):
        world.now = central(16, 0) + timedelta(seconds=second)
        if second % 60 == 0:
            world.tick(scan=False)
            if 7 * 3600 <= second < 17 * 3600:
                world.bell("kyle", tick=False)
        if second % 300 == 0:
            world.bell("will", tick=False, hidden=1)
        if second % 90 == 0:
            leads_worker._sweep()
    now = bb.count()

    assert now <= 1000 and now * 10 < today, (today, now)


def test_open_tabs_add_no_basisboard_requests(world, bb):
    world.now = central(15, 0)
    run(world, central(15, 0), 24 * 60)
    alone = bb.count()
    bb.requests.clear()

    def tabs(minute):
        if 7 * 60 <= minute < 17 * 60:
            world.bell("kyle", tick=False)
        if minute % 5 == 0:
            world.bell("will", tick=False, hidden=1)
    run(world, central(16, 0), 24 * 60, each=tabs)

    assert bb.count() == alone, (alone, bb.count())


def test_the_bell_check_and_the_old_route_read_no_basisboard(world, bb):
    world.now = central(15, 10)
    launch(world)
    bb.requests.clear()
    for _ in range(3):
        world.now += timedelta(minutes=2)
        world.bell("kyle", tick=False)
        world.bell("will", tick=False, hidden=1)
        r = client.get("/api/notifications", headers={"Authorization": "Bearer kyle"})
        assert r.status_code == 200 and r.json()["ok"] is True

    assert bb.requests == []


# ── the first read is a baseline ─────────────────────────────────────────────
def test_the_first_read_records_a_baseline_only(world, bb):
    """The old bell's snapshot is days old (the board has moved since) and the inbox holds 200 Leads:
    the worker's first read announces none of it."""
    world.state["pipeline_snapshot"] = {"o1": {"stage_id": "s3", "stage_name": "Won",
                                               "awarded": False, "name": "Old bid 1"}}
    world.state["leads_snapshot"] = ["m1"]
    bb.opportunity("n1", "Riverside Clinic", deadline=central(18, 14))
    world.now = central(15, 10)

    launch(world)

    assert world.bell("kyle", tick=False)["badge"] == 0
    assert [e for e in world.store.get("notification_events", [])
            if (e.get("data") or {}).get("rule", "").startswith(("basisboard", "lead"))
            and not _seen_by(world, e)] == []
    assert events(world, "basisboard_moved") == [] and events(world, "lead_new") == []

    bb.move("o2", "s2")
    later(world)
    assert len(events(world, "basisboard_moved")) == 1, "the second read is news"


def _seen_by(world, ev):
    rows = [r for r in world.store["notifications"] if r["event_id"] == ev["id"]]
    cards = {(c["person_email"], c["subject_kind"], c["subject_key"]): c
             for c in world.store.get("notification_cards", [])}
    return all(int((cards.get((r["person_email"], r["subject_kind"], r["subject_key"])) or {})
                   .get("seen_up_to") or 0) >= int(r["id"]) for r in rows)


# ── stage moves, Awarded, and no Project ─────────────────────────────────────
def test_twenty_moves_in_one_sweep_are_one_info_item(world, bb):
    world.now = central(15, 10)
    launch(world)
    for i in range(100, 120):
        bb.move("o%d" % i, "s2")
    bb.opportunity("new1", "Riverside Clinic")
    bb.opportunity("new2", "Nearman Creek")

    later(world)

    cards = world.bell("kyle", tick=False)["cards"]
    assert len(cards) == 1 and cards[0]["level"] == "info", cards
    assert cards[0]["title"] == "BasisBoard: 20 moves, 2 new", "spelt as the app spells it"
    assert cards[0]["body"] == ("Old bid 100 to Submitted, Old bid 101 to Submitted, "
                                "Old bid 102 to Submitted, plus 19 others")
    assert world.bell("kyle", tick=False)["badge"] == 0
    assert len(events(world, "basisboard_moved")) == 1
    assert world.bell("will", tick=False)["cards"] == [], "Basisboard news is the Estimating head's"


def test_each_sweep_is_its_own_item(world, bb):
    world.now = central(15, 10)
    launch(world)
    bb.move("o1", "s2")
    later(world)
    bb.move("o2", "s2")
    later(world)
    later(world)                                            # nothing moved: no item

    assert len(events(world, "basisboard_moved")) == 2
    assert world.titles("kyle", tick=False) == ["Old bid 2", "Old bid 1"]


def test_a_sweep_recorded_before_this_is_not_announced_again(world, bb):
    """The bell recorded Basisboard moves one row per opportunity before #973. The same moves, still
    in the old bell's list, are not recorded again as a sweep."""
    world.now = central(15, 10)
    launch(world)
    world.basisboard_moved("o3", "Old bid 3")
    item = world.state["pipeline_events"][-1]
    notification_store.record([{
        "type": "pipeline_stage", "level": "info", "subject_kind": "basisboard",
        "subject_key": "o3", "source": "bell_items", "source_key": item["id"],
        "data": {"title": "Old bid 3", "rule": "basisboard_moved"}, "to": [(KYLE, "info")]}])

    later(world)

    assert [e for e in world.store["notification_events"]
            if e["source_key"].startswith("pl:sweep:")] == []


def test_awarded_is_a_normal_item(world, bb):
    world.now = central(15, 10)
    launch(world)
    bb.award("o5", world.now)
    bb.move("o6", "s2")

    later(world)

    card = world.card("kyle", "Old bid 5", tick=False)
    assert card["level"] == "normal" and card["unread"] is True
    assert world.bell("kyle", tick=False)["badge"] == 1, "the move beside it does not count"


def test_a_bid_calendar_opportunity_with_no_project_is_a_normal_item(world, bb):
    world.now = central(15, 10)
    launch(world)
    bb.opportunity("n1", "Riverside Clinic", deadline=central(18, 14))

    later(world)
    later(world)

    card = world.card("kyle", "Riverside Clinic", tick=False)
    assert card["level"] == "normal" and card["body"] == "Bid date Dec 18 on the Bid Calendar, " \
        "no Project started"
    assert card["link"] == "/calendar.html"
    assert len(events(world, "basisboard_no_project")) == 1, "raised once"
    assert events(world, "basisboard_no_project")[0]["data"]["page"] == "/calendar.html", \
        "All team shows it to the people who may open the page it links to"


@pytest.mark.parametrize("flags", [{"awardedAt": "2026-12-14T15:00:00.000Z"},
                                   {"submittedAt": "2026-12-14T15:00:00.000Z"},
                                   {"lostAt": "2026-12-14T15:00:00.000Z"},
                                   {"archivedAt": "2026-12-14T15:00:00.000Z"}])
def test_an_opportunity_already_decided_is_not_raised(world, bb, flags):
    world.now = central(15, 10)
    launch(world)
    bb.opportunity("n1", "Riverside Clinic", deadline=central(18, 14), **flags)
    later(world)
    assert events(world, "basisboard_no_project") == []


def test_an_opportunity_with_a_project_of_its_name_is_not_raised(world, bb):
    world.project("p9", "Riverside  CLINIC.")
    world.now = central(15, 10)
    launch(world)
    bb.opportunity("n1", "Riverside Clinic", deadline=central(18, 14))
    later(world)
    assert events(world, "basisboard_no_project") == []


def test_an_opportunity_is_raised_once_its_bid_date_is_7_days_out(world, bb):
    world.now = central(15, 10)
    launch(world)
    bb.opportunity("n1", "Riverside Clinic", deadline=central(23, 14))     # 8 days out
    bb.opportunity("n2", "Nearman Creek", deadline=central(14, 14))        # already past
    later(world)
    assert events(world, "basisboard_no_project") == []

    world.now = central(16, 10)                                           # 7 days out
    world.tick(scan=False)
    assert [e["data"]["title"] for e in events(world, "basisboard_no_project")] == \
        ["Riverside Clinic"]


def test_the_item_is_read_by_the_system_once_a_project_is_started(world, bb):
    world.now = central(15, 10)
    launch(world)
    bb.opportunity("n1", "Riverside Clinic", deadline=central(18, 14))
    later(world)
    assert world.bell("kyle", tick=False)["badge"] == 1

    world.project("p9", "Riverside Clinic")
    later(world)

    assert world.card("kyle", "Riverside Clinic", tick=False)["level"] == "info", \
        "only the Info line of its arrival is left unread"
    assert [r for r in world.store["notifications"] if r.get("read_at") is None
            and r["event_id"] in {e["id"] for e in events(world, "basisboard_no_project")}] == []
    assert world.bell("kyle", tick=False)["badge"] == 0


# ── Leads ────────────────────────────────────────────────────────────────────
def test_a_new_lead_is_an_info_item_that_opens_the_lead(world, bb):
    world.now = central(15, 10)
    launch(world)
    bb.lead("m900", "Riverside Clinic")

    later(world)

    card = world.card("kyle", "Riverside Clinic", tick=False)
    assert card["level"] == "info" and card["link"] == "/leads.html?open=m900"
    assert world.bell("kyle", tick=False)["badge"] == 0


def test_the_leads_page_opens_the_lead_named_in_its_address():
    js = (ROOT / "frontend" / "js" / "leads.js").read_text()
    assert 'searchParams.get("open")' in js


def _prequalify_seams(monkeypatch, ai):
    monkeypatch.setattr(leads, "get_lead_states", lambda ids: {})
    monkeypatch.setattr(leads, "fetch_email_text", lambda mid: {"text": "Bid due Friday."})
    monkeypatch.setattr(leads, "upsert_lead", lambda *a, **k: {})
    monkeypatch.setattr(main, "_autofill_via_cli", lambda *a, **k: dict(ai))
    main._AUTOFILL_HITS.clear()


def test_a_pursue_score_is_a_normal_item_for_the_estimating_head(world, bb, monkeypatch):
    world.now = central(15, 10)
    launch(world)
    bb.lead("m900", "Riverside Clinic")
    later(world)
    _prequalify_seams(monkeypatch, {"fit_score": 82, "recommendation": "pursue"})

    r = client.post("/api/leads/m900/prequalify", headers={"Authorization": "Bearer rj"})
    assert r.status_code == 200 and r.json()["ok"] is True

    card = world.card("kyle", "Riverside Clinic", tick=False)
    assert card["level"] == "normal" and card["body"] == "Scored pursue · fit 82 · Acme Builders"
    assert card["link"] == "/leads.html?open=m900"
    assert world.bell("kyle", tick=False)["badge"] == 1
    assert world.bell("rj", tick=False)["cards"] == []


def test_a_pass_score_is_not_news_and_your_own_score_is_not_news_to_you(world, bb, monkeypatch):
    world.now = central(15, 10)
    launch(world)
    bb.lead("m900", "Riverside Clinic")
    bb.lead("m901", "Nearman Creek")
    later(world)

    _prequalify_seams(monkeypatch, {"fit_score": 20, "recommendation": "pass"})
    client.post("/api/leads/m900/prequalify", headers={"Authorization": "Bearer rj"})
    _prequalify_seams(monkeypatch, {"fit_score": 90, "recommendation": "pursue"})
    client.post("/api/leads/m901/prequalify", headers={"Authorization": "Bearer kyle"})

    assert events(world, "lead_pursue")[0]["data"]["title"] == "Nearman Creek"
    assert world.bell("kyle", tick=False)["badge"] == 0


def test_the_autopilot_works_from_the_workers_read_and_rings_for_pursue(world, bb, monkeypatch):
    world.now = central(15, 10)
    launch(world)
    bb.lead("m900", "Riverside Clinic")
    later(world)
    _prequalify_seams(monkeypatch, {"fit_score": 88, "recommendation": "pursue"})
    monkeypatch.setattr(leads, "get_lead_states", lambda ids: {
        i: {"ai": {"fit_score": 1}} for i in ids if i != "m900"})
    monkeypatch.setitem(leads_worker._HOOKS, "prequalify", main._prequalify_lead)
    bb.requests.clear()

    leads_worker._sweep()

    assert bb.requests == [], "the autopilot asked Basisboard itself"
    card = world.card("kyle", "Riverside Clinic", tick=False)
    assert card["level"] == "normal" and "Scored pursue" in card["body"]


def test_an_estimate_drafted_from_a_lead_is_a_normal_item(world, bb, monkeypatch):
    monkeypatch.setenv("LEADS_AUTOPILOT", "create")
    world.now = central(15, 10)
    launch(world)
    bb.lead("m900", "Riverside Clinic")
    later(world)
    monkeypatch.setattr(leads, "get_lead_states", lambda ids: {
        i: {"ai": {"fit_score": 1}} for i in ids if i != "m900"})
    monkeypatch.setitem(leads_worker._HOOKS, "prequalify", lambda msg, actor_email=None: {
        "fit_score": 90, "recommendation": "pursue"})

    def create(msg, actor_email=None, auto=False):
        world.project("d1", "Riverside Clinic", owner_email="autopilot")
        return {"ok": True, "draft_id": "d1", "existing": False}
    monkeypatch.setitem(leads_worker._HOOKS, "create_estimate", create)

    leads_worker._sweep()
    world.tick(scan=False)

    cards = [c for c in world.bell("kyle", tick=False)["cards"]
             if c["body"].startswith("Estimate drafted from a lead")]
    assert len(cards) == 1 and cards[0]["level"] == "normal", cards


def test_the_autopilot_does_nothing_outside_office_hours(world, bb, monkeypatch):
    world.now = central(15, 10)
    launch(world)
    bb.lead("m900", "Riverside Clinic")
    later(world)
    scored = []
    monkeypatch.setattr(leads, "get_lead_states", lambda ids: {})
    monkeypatch.setitem(leads_worker._HOOKS, "prequalify",
                        lambda msg, actor_email=None: scored.append(msg["id"]) or {})

    for when in (central(15, 18), central(16, 6, 59), central(19, 11)):   # night, dawn, Saturday
        world.now = when
        leads_worker._sweep()
    assert scored == []

    world.now = central(16, 7)
    leads_worker._sweep()
    assert scored, "it works again in office hours"


# ── who starts the Lead autopilot ────────────────────────────────────────────
def test_the_worker_starts_the_autopilot_not_the_bell_or_the_leads_page(world, bb, monkeypatch):
    started = []
    monkeypatch.setattr(leads_worker, "ensure_started", lambda **k: started.append(1) or True)
    monkeypatch.setattr(leads, "get_lead_states", lambda ids: {})
    world.now = central(15, 6)
    world.tick(scan=False)
    world.bell("kyle", tick=False)
    client.get("/api/notifications", headers={"Authorization": "Bearer kyle"})
    client.get("/api/leads", headers={"Authorization": "Bearer kyle"})
    assert started == [], "a request started the autopilot"

    world.now = central(15, 7)
    world.tick(scan=False)
    assert started, "the worker's office-hours read starts it"


def test_with_basisboard_off_the_worker_never_starts_the_autopilot(world, bb, monkeypatch):
    monkeypatch.setenv("BELL_BASISBOARD_ENABLED", "off")
    started = []
    monkeypatch.setattr(leads_worker, "ensure_started", lambda **k: started.append(1) or True)
    world.now = central(15, 7)
    run(world, central(15, 7), 120, every=5)
    assert started == []


# ── what a read costs, a partial first read, a failing store (#973 review) ──────
def test_only_the_workers_own_requests_are_charged_to_its_budget(world, bb, monkeypatch):
    """The day's spend is the worker's own Basisboard requests, its pool's pages included. A page,
    the Analytics refresh or the autopilot asking Basisboard on another thread during the worker's
    read is not charged to the bell's budget (it would stop the bell's reads early)."""
    world.now = central(15, 7)
    world.tick(scan=False)
    first = notification_worker._bb_state()["spent"]
    assert first == bb.count() > 20, "every page of the read, from every pool thread, is counted"

    real, others = bell.record_todays_items, []

    def read_beside_a_busy_page(**kw):
        before = bb.count()
        page = threading.Thread(target=basisboard_client.get_inbox, args=("linked",))
        page.start()
        page.join()
        others.append(bb.count() - before)
        return real(**kw)
    monkeypatch.setattr(bell, "record_todays_items", read_beside_a_busy_page)
    world.now = central(15, 7, 15)
    before = bb.count()
    world.tick(scan=False)

    own = bb.count() - before - others[0]
    assert others[0] > 0 and own > 0, (others, own)
    assert notification_worker._bb_state()["cost"] == own
    assert notification_worker._bb_state()["spent"] == first + own


@pytest.mark.parametrize("missed", ["pipeline", "inbox", "both"])
def test_a_source_the_first_read_missed_takes_its_baseline_on_its_next_read(
        world, bb, monkeypatch, missed):
    """The first read after the deploy is a baseline for the board and for the Lead inbox, each on
    its own: when one of them did not answer, its next answer is the baseline, never compared with
    the old bell's days-old snapshot (a flood of moves, Leads and "no Project" items on launch
    day)."""
    world.state["pipeline_snapshot"] = {"o1": {"stage_id": "s3", "stage_name": "Won",
                                               "awarded": False, "name": "Old bid 1"}}
    world.state["leads_snapshot"] = ["m1"]
    bb.opportunity("n1", "Riverside Clinic", deadline=central(18, 14))
    real_board, real_inbox = basisboard_client.get_pipeline, basisboard_client.get_inbox
    if missed in ("pipeline", "both"):
        monkeypatch.setattr(basisboard_client, "get_pipeline", lambda: {
            "ok": False, "configured": True, "busy": True})
    if missed in ("inbox", "both"):
        monkeypatch.setattr(basisboard_client, "get_inbox", lambda status="unlinked": {
            "ok": False, "configured": True, "messages": [], "stats": {}, "busy": True})
    world.now = central(15, 10)
    launch(world)

    monkeypatch.setattr(basisboard_client, "get_pipeline", real_board)
    monkeypatch.setattr(basisboard_client, "get_inbox", real_inbox)
    later(world)

    assert events(world, "basisboard_moved") == [] and events(world, "lead_new") == []
    assert [e for e in events(world, "basisboard_no_project") if not _seen_by(world, e)] == []
    assert world.bell("kyle", tick=False)["badge"] == 0

    bb.move("o2", "s2")
    bb.lead("m900", "Nearman Creek")
    later(world)
    assert len(events(world, "basisboard_moved")) == 1 and len(events(world, "lead_new")) == 1, \
        "the read after the baseline is news"


def test_a_copy_kept_from_an_outage_is_not_read_as_news(world, bb, monkeypatch):
    """While Basisboard is down the client serves its last good copy, flagged stale. The bell
    neither compares it nor checks it for "no Project" (the opportunity was submitted since), and
    the Lead autopilot is not handed the old inbox."""
    world.now = central(15, 10)
    launch(world)
    bb.opportunity("n1", "Riverside Clinic", deadline=central(23, 14))     # 8 days out
    later(world)
    assert events(world, "basisboard_no_project") == []
    offered = []
    monkeypatch.setattr(leads_worker, "offer_inbox", offered.append)

    bb.opps["n1"]["submittedAt"] = "2026-12-16T15:00:00.000Z"
    bb.down = True
    world.now = central(16, 10)                                           # 7 days out
    world.tick(scan=False)

    assert events(world, "basisboard_no_project") == []
    assert offered == [], "the outage's inbox is not handed to the autopilot"


def test_a_failed_write_of_the_read_clock_does_not_stop_the_tick(world, bb, monkeypatch):
    world.now = central(15, 10)
    launch(world)
    real = notification_store.save_source

    def flaky(name, **kw):
        if name == notification_worker.BASISBOARD:
            raise RuntimeError("a database blip")
        return real(name, **kw)
    monkeypatch.setattr(notification_store, "save_source", flaky)
    world.now = central(15, 10, 15)
    out = world.tick(scan=True)

    assert out["ran"] is True and out["set_up"] is True and out["basisboard"] is True
    assert out["scanned"] is True, "the Project scan still ran"
    monkeypatch.setattr(notification_store, "save_source", real)
    before = bb.builds("pipeline")
    world.now = central(15, 10, 20)
    world.tick(scan=False)
    assert bb.builds("pipeline") == before, "the read is still on the clock, and in the spend"
    assert notification_worker._bb_state()["spent"] > 0


def test_a_failed_read_of_the_read_clock_skips_basisboard_for_that_tick_only(
        world, bb, monkeypatch):
    world.now = central(15, 10)
    launch(world)
    notification_worker.reset_for_tests()                             # a restart
    real = notification_store.source

    def flaky(name):
        if name == notification_worker.BASISBOARD:
            raise RuntimeError("a database blip")
        return real(name)
    monkeypatch.setattr(notification_store, "source", flaky)
    before = bb.count()
    world.now = central(15, 10, 30)
    out = world.tick(scan=True)

    assert out["ran"] is True and out["basisboard"] is False and out["scanned"] is True
    assert bb.count() == before, "no read without knowing the day's spend"
    monkeypatch.setattr(notification_store, "source", real)
    world.now = central(15, 10, 31)
    assert world.tick(scan=False)["basisboard"] is True


# ── the budget, said on the bell ─────────────────────────────────────────────
PAUSED = {"source": "basisboard",
          "line": "News from BasisBoard and the Lead inbox is paused until tomorrow: today's "
                  "request budget is spent."}


def test_a_spent_budget_says_so_on_the_bell(world, bb, monkeypatch):
    monkeypatch.setenv("BELL_BASISBOARD_DAILY_BUDGET", "100")
    world.now = central(15, 7)
    assert PAUSED not in world.bell("kyle", tick=False)["sources"]
    run(world, central(15, 7), 3 * 60, every=5)

    assert PAUSED in world.bell("kyle", tick=False)["sources"], "never a quiet-looking day"

    world.now = central(16, 7)                                            # a new Central day
    assert PAUSED not in world.bell("kyle", tick=False)["sources"]
