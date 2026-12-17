"""The notification worker (#972, spec #967, seam 1): the server reads the sources, the feed reads
only the store.

Driven the way the app drives it: the worker ticks at the world's time (tests/bell_world.py,
`world.tick()`), and a signed-in person then reads the feed. What is checked is what a person sees:
which cards they get, at what level, once, and the plain line that says a source is down.

  * A worker starts with the app, behind a switch (BELL_WORKER_ENABLED, default on; staging's
    compose keeps it off unless the box's .env turns it on), and BELL_WORKER_ONLY limits who gets
    rows to a list of fixture users.
  * The feed never calls a source: no portal, no Basisboard, no Projects list. A Customer's message
    reaches the bell on the worker's next tick.
  * Basisboard is read by the worker only after a visible tab has checked since its last read, so
    a day of it never asks Basisboard more often than today's feed did (basisboard-429-outage).
  * Bid dates: unsent only (the portal's pipeline says what is sent), not Won, Lost, archived or
    Test; one per Project; within 7 days, today and overdue, each raised once; every Project, not
    the board's 300; paused while the portal can't be reached. A bid date alert that stops being
    true (the Proposal was sent) is read by the system.
  * A Normal item when an On hold until-date ends.
  * Source health: "Can't reach the portal since 10:00 AM; items may be missing" after 15 minutes.

PUBLIC REPO: every Project and person below is made up.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import basisboard_client
import drafts
import main
import notification_store
import notification_worker
import notifications
from bell_world import KYLE, RJ, WILL, World, client, launch, world  # noqa: F401

BID_TYPES = ("bid_date_soon", "bid_date_today", "bid_date_overdue")


def bid_events(world, pid=None):
    return [e for e in world.store.get("notification_events", [])
            if e["type"] in BID_TYPES and (pid is None or e["proposal_id"] == pid)]


def central(world, hour, minute=0, days=0):
    """`days` from the world's day, at `hour`:`minute` Central (the world starts Tuesday 15 Dec)."""
    base = datetime(2026, 12, 15, 6, 0, tzinfo=timezone.utc)      # 12 AM Central
    return base + timedelta(days=days, hours=hour, minutes=minute)


# ── the worker and its switch ────────────────────────────────────────────────
def test_the_worker_starts_from_a_startup_hook_like_the_digest():
    hooks = [getattr(f, "__name__", "") for f in main.app.router.on_startup]
    assert "_start_bell_worker" in hooks


def test_the_worker_never_starts_a_thread_under_pytest():
    assert notification_worker.ensure_started() is False


def test_the_switch_is_on_unless_said_off(monkeypatch):
    monkeypatch.delenv("BELL_WORKER_ENABLED", raising=False)
    assert notification_worker.enabled() is True
    for off in ("off", "0", "false", "no", "OFF"):
        monkeypatch.setenv("BELL_WORKER_ENABLED", off)
        assert notification_worker.enabled() is False


def test_staging_keeps_the_worker_off_unless_its_env_file_turns_it_on():
    compose = (Path(__file__).resolve().parents[2] / "docker-compose.staging.yml").read_text()
    assert "BELL_WORKER_ENABLED=${BELL_WORKER_ENABLED:-off}" in compose
    assert "BELL_WORKER_ONLY=${BELL_WORKER_ONLY:-}" in compose


def test_with_the_switch_off_a_tick_records_and_reads_nothing(world, monkeypatch):
    world.project("p1", "Jayhawk")
    launch(world)
    monkeypatch.setenv("BELL_WORKER_ENABLED", "off")
    world.portal_down = True                       # any portal call would be a failure to record
    world.customer_message("p1", "Jayhawk")
    before = {k: len(v) for k, v in world.store.items()}
    reads = dict(world.list_reads)

    world.tick()

    assert {k: len(v) for k, v in world.store.items()} == before
    assert world.list_reads == reads
    assert notification_store.source("portal") is None, "a switched-off worker judged the portal"


def test_with_the_switch_off_the_bell_says_so(world, monkeypatch):
    world.project("p1", "Jayhawk")
    launch(world)
    monkeypatch.setenv("BELL_WORKER_ENABLED", "off")

    lines = [s["line"] for s in world.bell("kyle")["sources"]]

    assert lines == ["News from the portal and BasisBoard is switched off on this server; "
                     "items may be missing."]


def test_limited_to_fixture_users_only_they_get_rows(world, monkeypatch):
    """BELL_WORKER_ONLY (staging): the worker gives rows to the listed people and nobody else."""
    monkeypatch.setenv("BELL_WORKER_ONLY", " Will@Example.test , someone@example.test")
    world.recipients.append({"id": 1, "email": WILL, "kind": "question", "enabled": True})
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")

    assert world.badge("will") == 1
    assert world.badge("kyle") == 0 and world.bell("kyle")["cards"] == []
    people = {r["person_email"] for r in world.store["notifications"]}
    assert people == {WILL}


# ── the feed never calls a source ────────────────────────────────────────────
def _count_sources(world, monkeypatch):
    calls = {"portal": 0, "pipeline": 0, "inbox": 0}
    real = main.bell._HOOKS["portal"]

    def portal(*a, **k):
        calls["portal"] += 1
        return real(*a, **k)

    def pipeline():
        calls["pipeline"] += 1
        return {"ok": True, "projects": []}

    def inbox(status="unlinked"):
        calls["inbox"] += 1
        return {"ok": True, "messages": []}
    monkeypatch.setitem(main.bell._HOOKS, "portal", portal)
    monkeypatch.setattr(basisboard_client, "is_configured", lambda: True)
    monkeypatch.setattr(basisboard_client, "get_pipeline", pipeline)
    monkeypatch.setattr(basisboard_client, "get_inbox", inbox)
    return calls


def test_reading_the_bell_calls_no_source(world, monkeypatch):
    world.project("p1", "Jayhawk")
    launch(world)
    calls = _count_sources(world, monkeypatch)
    reads = dict(world.list_reads)
    real_collect = notifications.collect_items
    collected = []
    monkeypatch.setattr(notifications, "collect_items",
                        lambda *a, **k: collected.append(1) or real_collect(*a, **k))

    for who, params in (("kyle", {}), ("will", {"view": "team"}), ("kyle", {"hidden": 1})):
        assert world.bell(who, tick=False, **params)["ok"] is True

    assert calls == {"portal": 0, "pipeline": 0, "inbox": 0}
    assert world.list_reads == reads, "the feed read the Projects list"
    assert collected == [], "the feed ran today's item builder"


def test_a_customer_message_reaches_the_bell_on_the_workers_next_tick(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")

    assert world.bell("kyle", tick=False)["cards"] == [], "the feed recorded it itself"
    world.tick()
    card = world.card("kyle", "Jayhawk", tick=False)
    assert card["level"] == "urgent" and card["unread"] is True


def test_a_slow_portal_never_holds_the_feed(world, monkeypatch):
    """The portal hangs: the feed still answers at once with what is stored."""
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    world.tick()

    def hang(*a, **k):
        raise AssertionError("the feed waited on the portal")
    monkeypatch.setitem(main.bell._HOOKS, "portal", hang)

    assert world.card("kyle", "Jayhawk", tick=False)["unread"] is True


# ── Basisboard: never more calls a day than today ────────────────────────────
def test_basisboard_is_read_only_after_a_visible_check(world, monkeypatch):
    world.project("p1", "Jayhawk")
    launch(world)                             # a visible check: the next tick answers it
    world.now += timedelta(minutes=1)
    world.tick()
    calls = _count_sources(world, monkeypatch)

    world.now += timedelta(minutes=2)
    world.tick()
    assert calls["pipeline"] == 0 and calls["inbox"] == 0, "nobody has looked: nothing to read for"

    world.bell("kyle", tick=False, hidden=1)
    world.now += timedelta(minutes=1)
    world.tick()
    assert calls["pipeline"] == 0, "a hidden tab is not somebody looking"

    world.bell("kyle", tick=False)
    world.now += timedelta(minutes=1)
    world.tick()
    assert calls["pipeline"] == 1 and calls["inbox"] == 1

    world.now += timedelta(minutes=1)
    world.tick()
    assert calls["pipeline"] == 1, "one visible check is one read at most"


def test_a_full_day_of_the_worker_asks_basisboard_no_more_than_todays_feed(world, monkeypatch):
    """One visible tab checks every minute from 7 AM to 5 PM, and a hidden one every 5 minutes all
    day and all night. Today the visible check itself read Basisboard (through today's builder);
    now the worker, ticking every minute around the clock, reads it. Counted over a whole day each
    way: the worker never asks more often, and never at night."""
    world.project("p1", "Jayhawk")
    launch(world)
    calls = _count_sources(world, monkeypatch)
    midnight = central(world, 0, days=1)

    def reset():
        out = dict(calls)
        for k in calls:
            calls[k] = 0
        return out

    # Today: the visible check runs today's builder, Basisboard included (bell before #972).
    for minute in range(24 * 60):
        world.now = midnight + timedelta(minutes=minute)
        if 7 * 60 <= minute < 17 * 60:
            notifications.collect_items([], from_audit_log=False, basisboard=True)
    today = reset()

    night = []
    for minute in range(24 * 60):
        world.now = midnight + timedelta(days=1, minutes=minute)
        world.tick(scan=False)
        if 7 * 60 <= minute < 17 * 60:
            world.bell("kyle", tick=False)
        if minute % 5 == 0:
            world.bell("will", tick=False, hidden=1)
        if minute == 23 * 60:
            night.append(dict(calls))
    worker = reset()

    assert today["pipeline"] > 0 and today["inbox"] > 0
    assert worker["pipeline"] <= today["pipeline"], (today, worker)
    assert worker["inbox"] <= today["inbox"], (today, worker)
    assert worker["pipeline"] >= today["pipeline"] - 2, "Basisboard news still comes in"
    # Nothing after the office tab went quiet at 5 PM: the 11 PM count equals the day's.
    assert night[0]["pipeline"] == worker["pipeline"]


def test_a_hidden_tab_adds_no_basisboard_calls_to_the_workers_day(world, monkeypatch):
    world.project("p1", "Jayhawk")
    launch(world)
    calls = _count_sources(world, monkeypatch)
    midnight = central(world, 0, days=1)

    def day(n, with_hidden_tab):
        for minute in range(24 * 60):
            world.now = midnight + timedelta(days=n, minutes=minute)
            world.tick(scan=False)
            if 7 * 60 <= minute < 17 * 60:
                world.bell("kyle", tick=False)
            if with_hidden_tab and minute % 5 == 0:
                world.bell("will", tick=False, hidden=1)
        out = dict(calls)
        for k in calls:
            calls[k] = 0
        return out

    alone = day(0, False)
    both = day(1, True)
    assert alone["pipeline"] > 0
    assert both["pipeline"] == alone["pipeline"] and both["inbox"] == alone["inbox"], (alone, both)


# ── bid dates ────────────────────────────────────────────────────────────────
def test_a_sent_proposal_gets_no_bid_date_card(world):
    world.project("p1", "Jayhawk", deadline="2026-12-14")      # overdue
    world.project("p2", "Sysco", deadline="2026-12-14")
    world.sent("p2", "Sysco")
    launch(world)
    world.project("p3", "Nearman Creek", deadline="2026-12-15")
    world.project("p4", "Bluestem", deadline="2026-12-15")
    world.sent("p4", "Bluestem")
    world.now += timedelta(minutes=1)

    titles = world.titles("kyle")
    assert "Nearman Creek" in titles and "Bluestem" not in titles
    assert {e["proposal_id"] for e in bid_events(world)} == {"p1", "p3"}


@pytest.mark.parametrize("mark", [
    {"won": {"at": "2026-12-10T15:00:00+00:00"}},
    {"closed_lost": {"reason": "price", "note": "We were high"}},
    {"archived": True},
    {"is_test": True},
    {"handed_off": {"at": "2026-12-10T15:00:00+00:00"}},
])
def test_won_lost_archived_and_test_projects_get_no_bid_date_card(world, mark):
    world.project("p0", "Control", deadline="2026-12-15")
    launch(world)
    world.project("p1", "Jayhawk", deadline="2026-12-15", **mark)
    world.now += timedelta(minutes=1)

    world.bell("kyle")

    assert {e["proposal_id"] for e in bid_events(world)} == {"p0"}


def test_three_scopes_of_one_project_make_one_bid_date_card(world):
    launch(world)
    for i, label in enumerate(("Floor A", "Floor B", "Floor C")):
        world.project("s%d" % i, "Bluestem", deadline="2026-12-15",
                      scope_group={"id": "g1", "label": label})
        world.now += timedelta(seconds=1)
    world.now += timedelta(minutes=1)

    feed = world.bell("kyle")

    assert len(bid_events(world)) == 1
    assert [c["title"] for c in feed["cards"]] == ["Bluestem"]
    assert feed["cards"][0]["level"] == "urgent"


def test_soon_then_today_then_overdue_each_raised_once(world):
    launch(world)
    world.project("p1", "Jayhawk", deadline="2026-12-24")     # 9 days away: nothing yet
    seen = []
    for day in range(12):
        for hour in (0, 1, 11, 17):                           # ticks through each Central day
            when = central(world, hour, minute=1, days=day)
            if when > world.now:
                world.now = when
                world.tick(scan=True)
        seen.append(sorted(e["type"] for e in bid_events(world)))

    assert seen[0] == [] and seen[1] == []
    assert seen[2] == ["bid_date_soon"]                       # Dec 17: within 7 days
    assert seen[9] == ["bid_date_soon", "bid_date_today"]     # Dec 24
    assert seen[10] == ["bid_date_overdue", "bid_date_soon", "bid_date_today"]
    assert seen[11] == seen[10], "each step is raised once"
    levels = {e["type"]: e["level"] for e in bid_events(world)}
    assert levels == {"bid_date_soon": "normal", "bid_date_today": "urgent",
                      "bid_date_overdue": "urgent"}


def test_each_step_is_dated_from_the_central_moment_it_starts(world):
    launch(world)
    world.project("p1", "Jayhawk", deadline="2026-12-14")
    world.now = central(world, 11)
    world.tick()

    ev = bid_events(world)[0]
    assert ev["type"] == "bid_date_overdue"
    assert datetime.fromisoformat(ev["occurred_at"]) == central(world, 0)   # Dec 15, 12 AM Central
    card = world.card("kyle", "Jayhawk")
    assert card["body"] == "Bid date overdue: Dec 14"
    assert "Deadline" not in card["body"] and "Due" not in card["body"]


def test_every_project_is_checked_not_just_the_boards_300(world):
    for i in range(320):
        world.project("old%03d" % i, "Old bid %03d" % i, deadline="2027-06-01")
    launch(world)
    # Updated longest ago, so the board's list (the 300 most recent) leaves it out.
    world.store["drafts"].insert(0, {
        "id": "far", "data": {"project_name": "Far Back", "deadline": "2026-12-16"},
        "owner_email": KYLE, "created_at": world.now.isoformat(), "updated_at": "2026-01-01",
        "deleted_at": None})
    world.store["drafts"].append(world.store["drafts"].pop(0))
    assert "far" not in [s["id"] for s in drafts.list_drafts()]
    world.now += timedelta(minutes=1)

    assert world.card("kyle", "Far Back")["body"] == "Bid date soon: Dec 16"


def test_every_project_is_read_a_page_at_a_time_past_the_databases_cap(monkeypatch):
    """drafts.list_all_drafts: the database answers at most 1,000 rows a request; every active
    Project still comes back, the Trash's left out."""
    from conftest import FakeClient

    class Capped(FakeClient):
        pages = 0

        def table(self, name):
            t = super().table(name)
            run = t.execute

            def execute():
                Capped.pages += 1
                res = run()
                res.data = (res.data or [])[:1000]
                return res
            t.execute = execute
            return t
    rows = [{"id": "d%04d" % i, "owner_email": KYLE, "created_at": "2026-01-01",
             "updated_at": "2026-01-01", "deleted_at": None} for i in range(2345)]
    # As PostgREST answers the select's `notify_picks:data->notify_picks` (a Project's own mutes).
    rows[7]["notify_picks"] = {"add": [], "mute": [KYLE]}
    rows += [{"id": "gone", "owner_email": KYLE, "created_at": "2026-01-01",
              "updated_at": "2026-01-01", "deleted_at": "2026-02-01"}]
    monkeypatch.setattr(drafts, "get_client", lambda: Capped({"drafts": rows}))

    found = drafts.list_all_drafts()

    assert len(found) == 2345 and "gone" not in {d["id"] for d in found}
    assert Capped.pages == 3
    assert found[7]["notify_picks"] == {"add": [], "mute": [KYLE]}
    assert found[8]["notify_picks"] is None


def test_a_project_list_that_cannot_be_read_raises_rather_than_reads_as_none(monkeypatch):
    class Down:
        def table(self, name):
            raise RuntimeError("the database is down")
    monkeypatch.setattr(drafts, "get_client", lambda: Down())
    with pytest.raises(RuntimeError):
        drafts.list_all_drafts()


def test_a_scan_that_cannot_read_the_projects_closes_nothing(world, monkeypatch):
    launch(world)
    world.project("p1", "Jayhawk", deadline="2026-12-14")
    world.now += timedelta(minutes=1)
    assert world.card("kyle", "Jayhawk")["pinned"] is True

    def down():
        raise RuntimeError("the database is down")
    monkeypatch.setattr(drafts, "list_all_drafts", down)
    world.now += timedelta(minutes=5)

    assert world.card("kyle", "Jayhawk")["pinned"] is True


def test_with_the_portal_unreachable_no_overdue_is_raised(world):
    """Only the portal knows what is sent. While it can't be reached the bid date check waits,
    rather than treat a sent job as unsent; it catches up once the portal answers."""
    launch(world)
    world.project("p1", "Jayhawk", deadline="2026-12-14")
    world.sent("p1", "Jayhawk")
    world.project("p2", "Sysco", deadline="2026-12-14")
    world.portal_down = True
    bell_mod = main.bell
    bell_mod.reset_for_tests()                # a fresh process: no earlier answer from the portal
    notification_worker.reset_for_tests()
    world.now += timedelta(minutes=1)

    world.tick()
    assert bid_events(world) == []

    world.portal_down = False
    world.now += timedelta(minutes=1)
    world.tick()
    assert {e["proposal_id"] for e in bid_events(world)} == {"p2"}


def test_a_bid_date_alert_stops_once_the_proposal_is_sent(world):
    launch(world)
    world.project("p1", "Jayhawk", deadline="2026-12-14")
    world.now += timedelta(minutes=1)
    assert world.card("kyle", "Jayhawk")["pinned"] is True

    world.sent("p1", "Jayhawk")
    world.now += timedelta(minutes=5)
    card = world.card("kyle", "Jayhawk")

    assert card["pinned"] is False and card["unread"] is False
    row = next(r for r in world.store["notifications"] if r["person_email"] == KYLE)
    assert row["read_by"] == "system"


def test_a_moved_bid_date_closes_the_old_alert(world):
    launch(world)
    world.project("p1", "Jayhawk", deadline="2026-12-15")
    world.now += timedelta(minutes=1)
    world.tick()
    world.set("p1", deadline="2026-12-20")
    world.now += timedelta(minutes=5)

    card = world.card("kyle", "Jayhawk")
    assert card["body"] == "Bid date soon: Dec 20"
    assert card["level"] == "normal" and card["pinned"] is False, "the old Urgent row stayed open"


def test_the_first_scan_records_existing_bid_dates_as_seen(world):
    world.project("p1", "Jayhawk", deadline="2026-12-01")
    world.project("p2", "Sysco", deadline="2026-12-18")

    feed = world.bell("kyle")

    assert {c["title"] for c in feed["cards"]} == {"Jayhawk", "Sysco"}
    assert feed["badge"] == 0 and feed["popups"] == []
    # Seen is not enough: an Urgent row left unread pins its card. A bid forgotten months ago must
    # not sit at the top of the bell, red, from the first minute after the deploy (story 86).
    assert feed["urgent"] == 0
    assert [c["title"] for c in feed["cards"] if c["pinned"]] == []


def test_after_the_launch_a_later_step_still_comes_in(world):
    world.project("p2", "Sysco", deadline="2026-12-18")
    launch(world)                                          # "soon", recorded as already read

    world.now = central(world, 7, days=3)                  # Dec 18: the bid day
    card = world.card("kyle", "Sysco")

    assert card["body"] == "Bid date today: Dec 18"
    assert card["pinned"] is True and card["unread"] is True


def test_the_project_scan_runs_every_few_minutes_not_every_tick(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.list_reads["all"] = 0
    start = central(world, 10, minute=30)
    for minute in range(10):
        world.now = start + timedelta(minutes=minute)
        world.tick(scan=None)
    assert world.list_reads["all"] == 2, "the scan ran at 10:30 and 10:35"


def test_the_project_scan_runs_again_at_the_central_day_boundary(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.now = central(world, 23, minute=59)
    world.tick(scan=True)
    world.list_reads["all"] = 0
    world.project("p2", "Sysco", deadline="2026-12-16")       # due tomorrow: today at midnight

    world.now = central(world, 0, minute=0, days=1) + timedelta(seconds=30)
    world.tick(scan=None)

    assert world.list_reads["all"] == 1
    assert [e["type"] for e in bid_events(world, "p2")] == ["bid_date_today"]


# ── holds ending ─────────────────────────────────────────────────────────────
def _held(until):
    return {"on_hold": {"reason": "on_hold", "note": "GC went quiet", "until": until,
                        "at": "2026-08-15T15:00:00+00:00", "by": WILL}}


def test_an_unsent_hold_ending_is_a_normal_item_for_the_estimator(world):
    launch(world)
    world.project("p1", "Jayhawk", **_held("2026-12-15"))
    world.now = central(world, 23)
    world.tick()
    assert world.bell("kyle")["cards"] == [], "the hold runs through its until-date"

    world.now = central(world, 7, days=1)
    card = world.card("kyle", "Jayhawk")

    assert card["level"] == "normal" and card["unread"] is True
    assert card["body"] == "Hold ended (it was until Dec 15)"
    assert world.bell("will")["cards"] == []
    world.now += timedelta(hours=3)
    world.tick()
    assert len([e for e in world.store["notification_events"] if e["type"] == "hold_ended"]) == 1


def test_a_sent_proposals_pause_ending_is_a_normal_item_for_its_estimator(world):
    launch(world)
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", estimator_email=KYLE, proposal_status="delayed",
               followup_state={"paused_until": "2026-12-15"})
    world.now = central(world, 7, days=1)

    card = world.card("kyle", "Jayhawk")

    assert card["level"] == "normal" and card["body"] == "Pause ended (it was until Dec 15)"


def test_a_hold_that_ended_long_ago_is_not_news(world):
    launch(world)
    world.project("p1", "Jayhawk", **_held("2026-10-01"))
    world.now += timedelta(minutes=1)

    assert world.bell("kyle")["cards"] == []


# ── source health ────────────────────────────────────────────────────────────
def test_the_portal_down_for_15_minutes_shows_a_plain_line(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.now = central(world, 10)
    world.portal_down = True

    world.tick()
    world.now += timedelta(minutes=14)
    assert world.bell("kyle")["sources"] == [], "a blip is not worth a line"

    world.now += timedelta(minutes=1)
    feed = world.bell("kyle")

    assert [s["line"] for s in feed["sources"]] == [
        "Can't reach the portal since 10:00 AM; items may be missing."]
    assert feed["sources"][0]["source"] == "portal"
    assert [s["line"] for s in world.bell("will", view="team")["sources"]] == [
        "Can't reach the portal since 10:00 AM; items may be missing."]


def test_the_line_names_the_day_when_the_outage_began_before_today(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.now = central(world, 14, minute=14)
    world.portal_down = True
    world.tick()
    world.now = central(world, 9, days=1)

    assert [s["line"] for s in world.bell("kyle")["sources"]] == [
        "Can't reach the portal since Dec 15, 2:14 PM; items may be missing."]


def test_the_line_goes_when_the_portal_answers_again(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.portal_down = True
    world.tick()
    world.now += timedelta(minutes=20)
    assert world.bell("kyle")["sources"]

    world.portal_down = False
    world.now += timedelta(minutes=1)

    assert world.bell("kyle")["sources"] == []
    assert notification_store.source("portal")["first_failure_at"] is None


def test_a_worker_that_stopped_ticking_says_so(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.now = central(world, 10)
    world.tick()

    world.now += timedelta(minutes=10)
    assert world.bell("kyle", tick=False)["sources"] == []
    world.now += timedelta(minutes=6)

    assert [s["line"] for s in world.bell("kyle", tick=False)["sources"]] == [
        "The bell stopped updating at 10:00 AM; items may be missing."]


def test_a_missing_table_leaves_the_worker_idle_not_crashed(world, monkeypatch):
    def boom(*a, **k):
        raise notification_store.NotSetUp()
    monkeypatch.setattr(notification_store, "source", boom)
    monkeypatch.setattr(notification_store, "record", boom)

    out = world.tick()

    assert out["set_up"] is False


# ── review fixes (#972) ──────────────────────────────────────────────────────
def _cap_every_answer_at_1000(monkeypatch):
    """The database answers at most 1,000 rows to one request, whatever limit was asked for."""
    from conftest import FakeTable
    real = FakeTable.execute

    def capped(self):
        res = real(self)
        if self._op == "select" and isinstance(res.data, list):
            res.data = res.data[:1000]
        return res
    monkeypatch.setattr(FakeTable, "execute", capped)


def _filler(world, n, source, *, read, kind="portal_message"):
    """`n` events of one source, each with one row for Will: the bell's history piling up."""
    evs = world.store.setdefault("notification_events", [])
    rows = world.store.setdefault("notifications", [])
    eid = max([e["id"] for e in evs] + [0])
    rid = max([r["id"] for r in rows] + [0])
    for i in range(n):
        eid, rid = eid + 1, rid + 1
        key = "proposal:old%s%04d" % (source, i)
        evs.append({"id": eid, "type": kind, "level": "normal", "subject_kind": "project",
                    "subject_key": key, "project_key": key, "proposal_id": key[9:],
                    "actor_kind": "system", "occurred_at": "2026-11-01T15:00:00+00:00",
                    "detected_at": "2026-11-01T15:00:00+00:00", "source": source,
                    "source_key": "old:%s:%d" % (source, i), "data": {"due": "2026-11-01"},
                    "is_test": False})
        rows.append({"id": rid, "event_id": eid, "person_email": WILL, "level": "normal",
                     "subject_kind": "project", "subject_key": key,
                     "read_at": "2026-11-02T15:00:00+00:00" if read else None,
                     "read_by": "person" if read else None})


def test_a_sent_bid_is_closed_however_many_unread_rows_the_bell_holds(world, monkeypatch):
    """Seen is not read: Info items and the launch baseline stay unread for good, so unread rows
    pass the database's 1,000 a request within days. The alert must still be found and closed."""
    _cap_every_answer_at_1000(monkeypatch)
    launch(world)
    _filler(world, 1100, main.bell.SOURCE, read=False)                 # other sources, unread
    _filler(world, 1100, main.bell.SCAN_SOURCE, read=True,             # the scan's own history
            kind="bid_date_soon")
    world.project("p1", "Jayhawk", deadline="2026-12-14")
    world.now += timedelta(minutes=1)
    assert world.card("kyle", "Jayhawk")["pinned"] is True

    world.sent("p1", "Jayhawk")
    world.now += timedelta(minutes=5)
    card = world.card("kyle", "Jayhawk")

    assert card["pinned"] is False and card["unread"] is False


def test_open_events_answers_only_that_sources_unread_events_of_those_types(world):
    launch(world)
    _filler(world, 3, main.bell.SCAN_SOURCE, read=False, kind="bid_date_today")
    _filler(world, 2, main.bell.SCAN_SOURCE, read=True, kind="bid_date_today")
    _filler(world, 2, main.bell.SCAN_SOURCE, read=False, kind="hold_ended")
    _filler(world, 4, main.bell.SOURCE, read=False, kind="bid_date_today")

    found = notification_store.open_events(main.bell.SCAN_SOURCE, ["bid_date_today"])

    assert len(found) == 3
    assert {e["type"] for e in found} == {"bid_date_today"}
    assert {e["source"] for e in found} == {main.bell.SCAN_SOURCE}
    assert len(notification_store.open_events(main.bell.SCAN_SOURCE)) == 5


@pytest.mark.parametrize("board_copy", [None, []])
def test_a_pipeline_answer_without_its_rows_never_makes_sent_jobs_overdue(world, monkeypatch,
                                                                          board_copy):
    """The portal answers 200 but without its `proposals` list. The board reads that as an empty
    board; the bell must not read it as "nothing is sent" and raise "Bid date overdue" on every
    sent job, whether it asks itself or the board has just cached that empty answer."""
    world.project("p1", "Jayhawk", deadline="2026-12-01")
    world.sent("p1", "Jayhawk")
    launch(world)
    # Prod's read path: the app's own pipeline reader (main._bell_sent_rows), on a broken answer.
    monkeypatch.setitem(main.bell._HOOKS, "pipeline", main._bell_sent_rows)
    monkeypatch.setattr(main, "_portal", lambda path, method="GET", body=None: {"ok": False})
    monkeypatch.setitem(main._PIPELINE_CACHE, "rows", board_copy)
    monkeypatch.setitem(main._PIPELINE_CACHE, "fetched_at",
                        None if board_copy is None else main.time.time())
    monkeypatch.setattr(main.bell, "_TTL_S", 60)       # the board's copy is fresh enough to take
    world.now += timedelta(minutes=5)

    world.tick(scan=True)

    assert bid_events(world, "p1") == []
    assert world.bell("kyle", tick=False)["urgent"] == 0


def test_a_portal_with_nothing_sent_is_believed(world, monkeypatch):
    """A real answer with an empty list is a company with nothing sent: the scan runs on it."""
    monkeypatch.setitem(main.bell._HOOKS, "pipeline", main._bell_sent_rows)
    monkeypatch.setattr(main, "_portal",
                        lambda path, method="GET", body=None: {"ok": True, "proposals": []})
    monkeypatch.setitem(main._PIPELINE_CACHE, "rows", None)
    monkeypatch.setitem(main._PIPELINE_CACHE, "fetched_at", None)
    launch(world)
    world.project("p1", "Jayhawk", deadline="2026-12-15")
    world.now += timedelta(minutes=5)

    world.tick(scan=True)

    assert [e["type"] for e in bid_events(world, "p1")] == ["bid_date_today"]


def test_the_boards_pipeline_read_still_shows_an_empty_board_for_a_rowless_answer(monkeypatch):
    """`strict` is the bell's alone: the board's reading of the same answer is unchanged."""
    monkeypatch.setattr(main, "_portal", lambda path, method="GET", body=None: {"ok": False})
    monkeypatch.setitem(main._PIPELINE_CACHE, "rows", None)
    monkeypatch.setitem(main._PIPELINE_CACHE, "fetched_at", None)

    assert main._pipeline_read(quiet=True)[:2] == ([], "live")
    assert main._pipeline_read(quiet=True, strict=True)[1] != "live"


def test_a_server_with_no_portal_still_scans(world, monkeypatch):
    """Local work: no portal at all is known to have nothing sent, not an odd answer."""
    monkeypatch.setitem(main.bell._HOOKS, "portal_ready", lambda: False)
    launch(world)
    world.project("p1", "Jayhawk", deadline="2026-12-15")
    world.now += timedelta(minutes=5)

    world.tick(scan=True)

    assert [e["type"] for e in bid_events(world, "p1")] == ["bid_date_today"]


def test_a_project_that_gains_a_scope_is_not_told_its_bid_date_again(world):
    """On the bid day Kyle splits Jayhawk into a second Scope. Its Project key changes
    (proposal:p1 becomes group:g1): the alert he has is still the alert, and no second
    "Bid date today" pops up."""
    launch(world)
    world.project("p1", "Jayhawk", deadline="2026-12-15")
    world.now += timedelta(minutes=1)
    world.tick(scan=True)
    assert [e["type"] for e in bid_events(world)] == ["bid_date_today"]

    world.set("p1", scope_group={"id": "g1", "label": "Floor A"})
    world.now += timedelta(seconds=1)
    world.project("p2", "Jayhawk", deadline="2026-12-15",
                  scope_group={"id": "g1", "label": "Floor B"})
    world.now += timedelta(minutes=5)
    world.tick(scan=True)

    assert [e["type"] for e in bid_events(world)] == ["bid_date_today"]
    rows = [r for r in world.store["notifications"]
            if r["event_id"] == bid_events(world)[0]["id"]]
    assert rows and all(r.get("read_at") is None for r in rows), "the alert was closed as stale"


def test_a_projects_bid_date_is_its_soonest_scopes(world):
    launch(world)
    world.project("s0", "Bluestem", deadline="2026-12-20",
                  scope_group={"id": "g1", "label": "Floor A"})
    world.now += timedelta(seconds=1)
    world.project("s1", "Bluestem", deadline="2026-12-16",
                  scope_group={"id": "g1", "label": "Floor B"})
    world.now += timedelta(minutes=1)

    assert world.card("kyle", "Bluestem")["body"] == "Bid date soon: Dec 16"


def test_the_old_bells_deadline_items_are_closed_by_the_scan(world):
    """#969 recorded the old builder's per-Proposal deadline items; they are open on staging and
    prod. The scan's one card per Project replaces them, so the scan reads them by the system."""
    launch(world)
    world.project("p1", "Jayhawk", deadline="2027-03-01")
    notification_store.record([{
        "type": "deadline_overdue", "level": "urgent", "subject_kind": "project",
        "subject_key": "proposal:p1", "project_key": "proposal:p1", "proposal_id": "p1",
        "occurred_at": world.now.isoformat(), "source": main.bell.SOURCE,
        "source_key": "dl:overdue:p1", "data": {"title": "Jayhawk", "body": "Overdue"},
        "to": [(KYLE, "urgent")]}])
    assert world.card("kyle", "Jayhawk", tick=False)["pinned"] is True

    world.now += timedelta(minutes=5)
    world.tick(scan=True)

    row = next(r for r in world.store["notifications"] if r["person_email"] == KYLE)
    assert row["read_by"] == "system"
    assert world.card("kyle", "Jayhawk", tick=False)["pinned"] is False


@pytest.mark.parametrize("status", ["closed_lost", "approved"])
def test_a_closed_or_approved_proposals_pause_ending_is_not_news(world, status):
    launch(world)
    world.project("p1", "Jayhawk")
    world.sent("p1", "Jayhawk", estimator_email=KYLE, proposal_status=status,
               followup_state={"paused_until": "2026-12-15"})
    world.now = central(world, 7, days=1)

    world.tick(scan=True)

    assert [e for e in world.store["notification_events"] if e["type"] == "hold_ended"] == []


@pytest.mark.parametrize("mark", [{"is_test": True},
                                  {"closed_lost": {"reason": "price", "note": "We were high"}}])
def test_a_test_or_lost_projects_hold_ending_is_not_news(world, mark):
    launch(world)
    world.project("p1", "Jayhawk", **dict(_held("2026-12-15"), **mark))
    world.now = central(world, 7, days=1)

    world.tick(scan=True)

    assert [e for e in world.store["notification_events"] if e["type"] == "hold_ended"] == []


def test_three_scopes_paused_to_one_day_are_one_hold_ended_item(world):
    launch(world)
    for i, label in enumerate(("Floor A", "Floor B", "Floor C")):
        world.project("s%d" % i, "Bluestem", scope_group={"id": "g1", "label": label},
                      **_held("2026-12-15"))
        world.now += timedelta(seconds=1)
    world.now = central(world, 7, days=1)

    world.tick(scan=True)

    assert len([e for e in world.store["notification_events"] if e["type"] == "hold_ended"]) == 1


@pytest.mark.parametrize("where", ["draft", "portal"])
def test_a_per_project_mute_removes_the_scans_normal_items(world, where):
    """Decision 7: a per-project mute removes that person's Normal and Info cards, never an Urgent
    one. Kyle muted himself on Jayhawk: no "Bid date soon", but "Bid date today" still comes."""
    launch(world)
    if where == "draft":
        world.project("p1", "Jayhawk", deadline="2026-12-18",
                      notify_picks={"add": [], "mute": [KYLE]})
    else:
        world.project("p1", "Jayhawk", deadline="2026-12-18")
        world.overrides.append({"proposal_id": "p1", "email": KYLE, "mode": "mute"})
    world.now += timedelta(minutes=5)
    world.tick(scan=True)

    assert [e["type"] for e in bid_events(world)] == ["bid_date_soon"]
    assert world.bell("kyle", tick=False)["cards"] == []

    world.now = central(world, 7, days=3)
    assert world.card("kyle", "Jayhawk")["body"] == "Bid date today: Dec 18"


def test_a_roster_the_portal_will_not_give_counts_as_the_portal_down(world, monkeypatch):
    world.project("p1", "Jayhawk")
    launch(world)
    real = main.bell._HOOKS["portal"]

    def portal(path, method="GET", body=None):
        if path == "/api/admin/notify-recipients":
            raise RuntimeError("the portal is down")
        return real(path, method, body)
    monkeypatch.setitem(main.bell._HOOKS, "portal", portal)
    world.now = central(world, 10)
    world.tick()
    world.now += timedelta(minutes=15)

    assert [s["source"] for s in world.bell("kyle")["sources"]] == ["portal"]


def test_a_portal_failure_inside_todays_builder_counts_as_the_portal_down(world, monkeypatch):
    world.project("p1", "Jayhawk")
    launch(world)
    real = notifications.collect_items

    def collect(*a, **k):
        out = real(*a, **k)
        if k.get("health") is not None:
            k["health"]["portal"] = False         # its messages read failed
        return out
    monkeypatch.setattr(notifications, "collect_items", collect)
    world.now = central(world, 10)
    world.tick()
    world.now += timedelta(minutes=15)

    assert [s["source"] for s in world.bell("kyle")["sources"]] == ["portal"]
