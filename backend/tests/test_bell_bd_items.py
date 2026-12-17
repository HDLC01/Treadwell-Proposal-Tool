"""BD items on the bell (#979, spec #967): what the BD CRM puts on a salesperson's own bell.

Driven the way the app drives it: the BD side hands each item to the bell through its one door
(bd/notify.py -> backend/bell_bd.py -> the notification store), the worker ticks at the world's time
(tests/bell_world.py), and a signed-in person reads the feed. The BD database is faked here where
the bell reads it (the morning list's reader); tests/test_bd_bell_items.py runs the same items from
the real BD routes and workers on a real Postgres.

    Normal  one morning item listing each salesperson's This Week calls due (decision 17: every
            salesperson, each for their own); a BD contact given to a new salesperson; a Gmail
            connection that ended, to whoever owns it (decision 21: a BD salesperson, or an
            estimator using the Follow-up tab).
    Info    the Friday batch built; a call summary that left a suggested next step pending.

  * Each goes to that one person and nobody else: a BD item never fills an estimator's Mine, and
    nobody gets an item for what they did themselves.
  * On All team a BD item shows only to someone with a BD role, and a Gmail item only to its owner.
  * The morning list is read once a Central office day, from 7 AM, never inside a BD transaction,
    and yesterday's list is read by the system when today's comes. It has its own switch
    (BELL_BD_MORNING_ENABLED), off on staging, whose BD data holds RJ's real contacts.
  * It never adds a BasisBoard call (basisboard-429-outage): a day of ticks with the morning list
    on makes exactly the BasisBoard calls of a day with it off.

PUBLIC REPO: every person, contact and company below is made up.
"""
import re
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import bell
import bell_bd
import notification_routing as routing
import notification_store
import notification_worker
from bd import notify
from bell_world import ADMIN, KYLE, RJ, WILL, launch, world  # noqa: F401
from test_bell_worker import _count_sources

AVERY_ID = 11


def central(hour, minute=0, day=15):
    """`hour`:`minute` Central on that day of December 2026 (Tue 15, Wed 16, Sat 19, Mon 21)."""
    return datetime(2026, 12, day, 6, 0, tzinfo=timezone.utc) + timedelta(hours=hour, minutes=minute)


def bd_events(world, kind=None):
    return [e for e in world.store.get("notification_events", [])
            if e["source"] == "bd" or e["type"] == "gmail_ended"
            if kind is None or e["type"] == kind]


def early(world, day=16):
    """The first bell after the deploy, at 6 AM Central (before the office opens, so that tick
    reads no morning list)."""
    world.now = central(6, day=day)
    launch(world)


def rows_of(world, person):
    return [r for r in world.store.get("notifications", []) if r["person_email"] == person]


@pytest.fixture
def morning(world, monkeypatch):
    """The BD database's answer to "whose This Week has calls due", faked where the bell reads it.
    `morning.lists` is what it answers; `morning.reads` counts the reads."""
    class Morning:
        lists = [{"owner_id": AVERY_ID, "email": RJ, "name": "RJ Example",
                  "companies": ["Prairie Ridge LLC", "Cottonwood Paving", "Bluestem Builders",
                                "Kaw Valley Supply", "Cedar Creek Homes"]}]
        reads = 0
    m = Morning()

    def read(day):
        m.reads += 1
        m.day = day
        return [dict(x) for x in m.lists]
    monkeypatch.setattr(bell_bd, "_read_calls_due", read)
    monkeypatch.delenv("BELL_BD_MORNING_ENABLED", raising=False)
    return m


# ── routing: one person, at the item's level ─────────────────────────────────
@pytest.mark.parametrize("rule, level", [
    ("bd_calls_due", "normal"), ("bd_contact_given", "normal"), ("gmail_ended", "normal"),
    ("bd_friday_built", "info"), ("bd_next_step_pending", "info")])
def test_each_bd_item_goes_to_its_one_person_at_its_level(rule, level):
    facts = routing.Facts(person=RJ, estimator=KYLE, roles={"bd": [RJ, WILL], "company_owner": [WILL]})
    assert routing.route(rule, facts) == [(RJ, level)]


@pytest.mark.parametrize("rule", ["bd_contact_given", "bd_friday_built"])
def test_nobody_gets_a_bd_item_for_what_they_did_themselves(rule):
    assert routing.route(rule, routing.Facts(person=RJ, actor=" rj@EXAMPLE.test ")) == []


# ── a BD contact given to a new salesperson ──────────────────────────────────
def test_a_contact_given_to_rj_is_a_normal_item_on_his_bell_only(world):
    launch(world)
    bell_bd.contact_given(contact_id=21, contact_name="Dana Whitlow", company_name="Prairie Ridge LLC",
                          to_email=RJ, to_name="RJ Example", actor_email=KYLE, actor_name="Kyle Example")

    card = world.card("rj", "Dana Whitlow")
    assert (card["level"], card["unread"], card["subject_kind"]) == ("normal", True, "bd_contact")
    assert card["body"] == "Given to you by Kyle Example · Prairie Ridge LLC"
    assert card["link"] == "/bd/contact.html?id=21"
    assert world.badge("rj") == 1
    assert world.bell("kyle")["cards"] == [] and world.bell("will")["cards"] == []
    assert {r["person_email"] for r in world.store["notifications"]} == {RJ}


def test_taking_a_contact_yourself_is_not_news_to_you(world):
    launch(world)
    bell_bd.contact_given(contact_id=21, contact_name="Dana Whitlow", company_name="",
                          to_email=RJ, to_name="RJ Example", actor_email=RJ, actor_name="RJ Example")

    assert world.bell("rj")["cards"] == []


def test_the_same_hand_over_told_twice_is_one_item(world):
    launch(world)
    at = central(10).isoformat()
    for _ in range(2):
        bell_bd.contact_given(contact_id=21, contact_name="Dana Whitlow", company_name="",
                              to_email=RJ, to_name="RJ Example", actor_email=KYLE,
                              actor_name="Kyle Example", at=at)

    assert len(bd_events(world, "bd_contact_given")) == 1


# ── the Friday batch and a call summary's suggested next step ────────────────
def test_the_friday_batch_built_is_an_info_item_that_never_counts(world):
    launch(world)
    bell_bd.friday_built(owner_id=AVERY_ID, owner_email=RJ, owner_name="RJ Example",
                         week_start="2026-12-21", batch_id=7, tasks_created=10)

    card = world.card("rj", "Weekly 10")
    assert (card["level"], card["subject_kind"], card["link"]) == ("info", "bd_week", "/bd/")
    assert card["body"] == "Next week's list, the week of Dec 21, is ready: 10 rows"
    assert world.badge("rj") == 0, "Info is listed, never counted"
    assert world.bell("kyle")["cards"] == []


@pytest.mark.parametrize("week_start, words", [
    ("2026-12-21", "Next week's list, the week of Dec 21, is ready: 4 rows"),
    ("2026-12-14", "This week's list, the week of Dec 14, is ready: 4 rows"),
    ("2026-12-07", "The list for the week of Dec 7 is ready: 4 rows"),
    ("2026-12-28", "The list for the week of Dec 28 is ready: 4 rows")])
def test_the_friday_batch_says_which_week_it_built(world, week_start, words):
    """An admin's "Run Friday batch now" can build this week's list on a Wednesday: the words say
    this week's, not next week's."""
    launch(world)
    bell_bd.friday_built(owner_id=AVERY_ID, owner_email=RJ, owner_name="RJ Example",
                         week_start=week_start, batch_id=7, tasks_created=4,
                         this_week="2026-12-14")

    assert world.card("rj", "Weekly 10")["body"] == words


def test_the_friday_batch_reads_this_week_off_its_own_moment_when_not_told(world):
    launch(world)
    bell_bd.friday_built(owner_id=AVERY_ID, owner_email=RJ, owner_name="RJ Example",
                         week_start="2026-12-14", batch_id=7, tasks_created=4,
                         at=central(10, day=16).isoformat())

    assert world.card("rj", "Weekly 10")["body"].startswith("This week's list")


def test_an_admin_building_rjs_batch_tells_rj_but_building_your_own_tells_nobody(world):
    launch(world)
    bell_bd.friday_built(owner_id=AVERY_ID, owner_email=RJ, owner_name="RJ Example",
                         week_start="2026-12-21", batch_id=7, tasks_created=4, actor_email=KYLE)
    bell_bd.friday_built(owner_id=AVERY_ID, owner_email=RJ, owner_name="RJ Example",
                         week_start="2026-12-21", batch_id=8, tasks_created=4, actor_email=RJ)

    assert [r["event_id"] for r in rows_of(world, RJ)] == [bd_events(world)[0]["id"]]
    assert rows_of(world, KYLE) == []


def test_a_pending_next_step_is_an_info_item_for_that_salesperson(world):
    launch(world)
    bell_bd.next_step_pending(contact_id=21, contact_name="Dana Whitlow", person_email=RJ,
                              action="Call Dana about the sample board", interaction_id=501)

    card = world.card("rj", "Dana Whitlow")
    assert (card["level"], card["subject_kind"]) == ("info", "bd_contact")
    assert card["body"] == ("The call summary suggests a next step: Call Dana about the sample "
                            "board. Confirm, change or dismiss it.")
    assert card["link"] == "/bd/contact.html?id=21"
    assert world.badge("rj") == 0


# ── a Gmail connection that ended ────────────────────────────────────────────
def test_a_bd_salespersons_gmail_ended_is_a_normal_item_for_them(world):
    launch(world)
    bell_bd.gmail_ended(email=" RJ@example.test ", bd_login=True)

    card = world.card("rj", "Gmail")
    assert (card["level"], card["subject_kind"], card["link"]) == ("normal", "gmail", "/bd/")
    assert card["body"] == ("Your Gmail connection ended. Connect Gmail again so your next email "
                            "draft saves.")
    assert world.badge("rj") == 1
    assert world.bell("will")["cards"] == []


def test_an_estimators_gmail_ended_goes_to_the_estimator_and_opens_the_board(world):
    launch(world)
    bell_bd.gmail_ended(email=KYLE, bd_login=False)

    card = world.card("kyle", "Gmail")
    assert (card["level"], card["link"]) == ("normal", "/portal.html")
    assert world.bell("rj")["cards"] == []


def test_all_team_shows_a_gmail_item_to_its_owner_only(world):
    launch(world)
    bell_bd.gmail_ended(email=KYLE, bd_login=False)

    assert [c["title"] for c in world.team("kyle")["cards"]] == ["Gmail"]
    assert world.team("will")["cards"] == [] and world.team("admin")["cards"] == []


def test_all_team_shows_bd_items_only_to_people_with_a_bd_role(world, monkeypatch):
    launch(world)
    bell_bd.contact_given(contact_id=21, contact_name="Dana Whitlow", company_name="",
                          to_email=RJ, to_name="RJ Example", actor_email=KYLE,
                          actor_name="Kyle Example")
    monkeypatch.setattr(bell, "has_bd_role", lambda email: email in (RJ, WILL))

    assert [c["title"] for c in world.team("will")["cards"]] == ["Dana Whitlow"]
    assert world.team("will")["cards"][0]["body"] == "Given to RJ Example by Kyle Example"
    assert world.team("kyle")["cards"] == []


def test_bell_worker_only_limits_bd_items_to_the_fixture_users(world, monkeypatch):
    monkeypatch.setenv("BELL_WORKER_ONLY", WILL)
    launch(world)
    bell_bd.gmail_ended(email=RJ, bd_login=True)

    assert world.store.get("notifications", []) == []


def test_every_bd_item_draws_an_icon_the_bell_has():
    icons = (Path(__file__).resolve().parents[2] / "frontend" / "js" / "icons.js").read_text()
    for name in bell_bd._ICON.values():
        assert re.search(r"^\s*['\"]?%s['\"]?\s*:" % re.escape(name), icons, re.M), name


# ── BD's one door: best-effort, after the BD change ──────────────────────────
def test_a_bell_that_cannot_record_never_fails_the_bd_change(world, monkeypatch, caplog):
    launch(world)

    def broken(*a, **k):
        raise RuntimeError("the data store is down: rj@example.test")
    monkeypatch.setattr(notification_store, "record", broken)

    notify.send("gmail_ended", email=RJ, bd_login=True)       # no exception

    assert "RuntimeError" in caplog.text and RJ not in caplog.text


def test_a_bell_that_is_not_set_up_is_quiet(world, monkeypatch, caplog):
    launch(world)

    def missing(*a, **k):
        raise notification_store.NotSetUp()
    monkeypatch.setattr(notification_store, "record", missing)

    notify.send("gmail_ended", email=RJ, bd_login=True)

    assert "bell" not in caplog.text


def test_the_door_takes_only_the_bd_items():
    with pytest.raises(ValueError):
        notify.send("record", events=[])


def test_a_call_site_that_passes_the_wrong_words_is_logged_as_an_error(world, caplog):
    """A misspelt keyword is a programming error, not a bell that is down: it still never fails the
    BD change, but it is logged at error level, so it is not lost among the warnings."""
    launch(world)

    notify.send("gmail_ended", emial=RJ, bd_login=True)

    [rec] = [r for r in caplog.records if r.name == "bd.notify"]
    assert rec.levelname == "ERROR" and "TypeError" in rec.getMessage()
    assert RJ not in caplog.text


def test_bell_bd_uses_only_the_bells_public_helpers():
    """bell_bd.py leans on bell.py through public names, so renaming a private helper there cannot
    silently stop every BD item (notify.send would swallow the AttributeError)."""
    src = (Path(__file__).resolve().parents[1] / "bell_bd.py").read_text()
    assert not re.search(r"\bbell\._", src), re.findall(r"\bbell\._\w+", src)
    for name in ("only_staff", "staff_or_none", "plural"):
        assert callable(getattr(bell, name)), name


# ── the morning list ─────────────────────────────────────────────────────────
def test_at_seven_on_a_weekday_rj_gets_one_item_listing_his_calls_due(world, morning):
    early(world)
    world.now = central(7, 5, day=16)                      # Wednesday 7:05 AM Central

    world.tick(scan=False)

    card = world.card("rj", "This Week")
    assert (card["level"], card["subject_kind"], card["link"]) == ("normal", "bd_week", "/bd/")
    assert card["body"] == ("5 calls due: Prairie Ridge LLC, Cottonwood Paving, Bluestem Builders, "
                            "plus 2 others")
    assert world.badge("rj") == 1
    assert world.bell("kyle")["cards"] == [], "a BD item never fills an estimator's Mine"
    assert str(morning.day) == "2026-12-16", "the list is the Central day's"


def test_every_salesperson_gets_their_own_list(world, morning):
    morning.lists = morning.lists + [{"owner_id": 12, "email": WILL, "name": "Will Example",
                                      "companies": ["Kaw Valley Supply"]}]
    early(world)
    world.now = central(8, day=16)

    world.tick(scan=False)

    assert world.card("will", "This Week")["body"] == "1 call due: Kaw Valley Supply"
    assert "5 calls due" in world.card("rj", "This Week")["body"]
    assert len(rows_of(world, RJ)) == 1 and len(rows_of(world, WILL)) == 1


def test_a_salesperson_with_nothing_due_gets_no_item(world, morning):
    morning.lists = [dict(morning.lists[0], companies=[])]
    early(world)
    world.now = central(8, day=16)

    world.tick(scan=False)

    assert bd_events(world, "bd_calls_due") == []


def test_the_list_is_read_once_a_day_however_often_the_worker_ticks(world, morning):
    early(world)
    for minute in range(0, 10 * 60, 1):                    # 7 AM to 5 PM, every minute
        world.now = central(7, minute, day=16)
        world.tick(scan=False)

    assert morning.reads == 1
    assert len(bd_events(world, "bd_calls_due")) == 1


def test_before_seven_at_the_weekend_and_after_five_there_is_no_list(world, morning):
    early(world)
    for when in (central(6, 59, day=16), central(17, 0, day=16), central(9, day=19),
                 central(9, day=20)):
        world.now = when
        world.tick(scan=False)

    assert morning.reads == 0 and bd_events(world, "bd_calls_due") == []


def test_a_restarted_worker_reads_again_but_tells_nothing_twice(world, morning):
    early(world)
    world.now = central(7, 5, day=16)
    world.tick(scan=False)
    notification_worker.reset_for_tests()                  # the app restarted
    world.now = central(9, day=16)
    world.tick(scan=False)

    assert morning.reads == 2 and len(bd_events(world, "bd_calls_due")) == 1


def test_todays_list_replaces_yesterdays_on_the_one_this_week_card(world, morning):
    early(world, day=15)
    world.now = central(7, 5, day=15)
    world.tick(scan=False)
    morning.lists = [dict(morning.lists[0], companies=["Cedar Creek Homes"])]
    world.now = central(7, 5, day=16)
    world.tick(scan=False)

    card = world.card("rj", "This Week")
    assert card["body"] == "1 call due: Cedar Creek Homes"
    assert card["more"] == 0, "yesterday's list was read by the system, not left as 'and 1 more'"
    assert world.badge("rj") == 1
    old = [r for r in rows_of(world, RJ) if r.get("read_at")]
    assert len(old) == 1 and old[0]["read_by"] == "system"


def test_a_bd_database_that_does_not_answer_is_tried_again_fifteen_minutes_later(world, morning,
                                                                                  monkeypatch, caplog):
    """A BD database that is down (mid-deploy, say) is not knocked on every minute: one warning, then
    the next try a quarter of an hour later."""
    early(world)
    real = bell_bd._read_calls_due
    tries = {"n": 0}

    def down(day):
        tries["n"] += 1
        raise OSError("connection refused for rj@example.test")
    monkeypatch.setattr(bell_bd, "_read_calls_due", down)
    for minute in range(5, 20):                            # 7:05 to 7:19
        world.now = central(7, minute, day=16)
        assert world.tick(scan=False)["ran"] is True
    assert tries["n"] == 1, "one try, not one a minute"
    assert caplog.text.count("the BD morning list was not read") == 1
    monkeypatch.setattr(bell_bd, "_read_calls_due", real)
    world.now = central(7, 20, day=16)
    world.tick(scan=False)

    assert len(bd_events(world, "bd_calls_due")) == 1
    assert "OSError" in caplog.text and RJ not in caplog.text


def test_a_bd_database_behind_its_migrations_waits_quietly(world, morning, monkeypatch, caplog):
    """BD's database behind the code (a deploy half done) is not an error: nothing is read, nothing
    is logged as a warning, and the list comes once the migrations have run."""
    early(world)
    real = bell_bd._read_calls_due

    def behind(day):
        raise bell_bd.NotReady()
    monkeypatch.setattr(bell_bd, "_read_calls_due", behind)
    world.now = central(7, 5, day=16)
    world.tick(scan=False)
    assert bd_events(world, "bd_calls_due") == []
    assert "morning list" not in caplog.text
    monkeypatch.setattr(bell_bd, "_read_calls_due", real)
    world.now = central(7, 21, day=16)
    world.tick(scan=False)

    assert len(bd_events(world, "bd_calls_due")) == 1


def test_the_morning_list_is_not_read_from_a_bd_database_behind_its_migrations(monkeypatch):
    from bd import config as bd_config
    from bd import db as bd_db
    from bd import ledger

    @contextmanager
    def connect(*a, **k):
        yield object()
    monkeypatch.setattr(bd_config, "BD_ENABLED", True)
    monkeypatch.setattr(bd_db, "is_configured", lambda: True)
    monkeypatch.setattr(bd_db, "connect", connect)
    monkeypatch.setattr(ledger, "ledger_behind", lambda conn: True)

    def never(conn, day):
        raise AssertionError("a database behind the code is not read")
    monkeypatch.setattr("bd.calls_due.calls_due", never)

    with pytest.raises(bell_bd.NotReady):
        bell_bd.read_calls_due(central(8, day=16).date())


def test_with_bd_off_the_morning_list_reads_nothing(world, monkeypatch):
    from bd import config as bd_config
    monkeypatch.setattr(bd_config, "BD_ENABLED", False)
    early(world)
    world.now = central(8, day=16)

    world.tick(scan=False)

    assert bd_events(world) == []


def test_the_morning_list_has_its_own_switch(world, morning, monkeypatch):
    for off in ("off", "0", "false", "no", "OFF"):
        monkeypatch.setenv("BELL_BD_MORNING_ENABLED", off)
        assert notification_worker.bd_morning_enabled() is False
    monkeypatch.setenv("BELL_BD_MORNING_ENABLED", "off")
    early(world)
    world.now = central(8, day=16)

    world.tick(scan=False)

    assert morning.reads == 0
    monkeypatch.delenv("BELL_BD_MORNING_ENABLED")
    assert notification_worker.bd_morning_enabled() is True


def test_staging_keeps_the_morning_list_off_whatever_its_env_file_says():
    compose = (Path(__file__).resolve().parents[2] / "docker-compose.staging.yml").read_text()
    assert "- BELL_BD_MORNING_ENABLED=off\n" in compose.replace("\r\n", "\n")
    prod = (Path(__file__).resolve().parents[2] / "docker-compose.yml").read_text()
    assert "BELL_BD_MORNING_ENABLED" not in prod, "prod leaves it at its default, on"


def test_the_morning_list_is_read_outside_any_bd_transaction(world, morning, monkeypatch):
    """The list is read on BD's own connection, which is closed before anything reaches the store:
    a BD change and its notification are never one transaction (spec #967)."""
    from bd import config as bd_config
    from bd import db as bd_db
    open_now = {"n": 0}

    class Conn:
        def execute(self, *a, **k):
            raise AssertionError("not reached: calls_due is faked")

    @contextmanager
    def connect(*a, **k):
        open_now["n"] += 1
        try:
            yield Conn()
        finally:
            open_now["n"] -= 1
    seen = []
    real_record = notification_store.record

    def record(*a, **k):
        seen.append(open_now["n"])
        return real_record(*a, **k)
    monkeypatch.setattr(bd_config, "BD_ENABLED", True)
    monkeypatch.setattr(bd_db, "is_configured", lambda: True)
    monkeypatch.setattr(bd_db, "connect", connect)
    monkeypatch.setattr("bd.ledger.ledger_behind", lambda conn: False)
    monkeypatch.setattr("bd.calls_due.calls_due", lambda conn, day: [dict(morning.lists[0])])
    monkeypatch.setattr(notification_store, "record", record)
    monkeypatch.setattr(bell_bd, "_read_calls_due", bell_bd.read_calls_due)
    early(world)
    world.now = central(8, day=16)

    world.tick(scan=False)

    assert seen and seen == [0] * len(seen)
    assert len(bd_events(world, "bd_calls_due")) == 1


def test_a_day_of_ticks_with_the_morning_list_makes_no_more_basisboard_calls(world, morning,
                                                                              monkeypatch):
    """basisboard-429-outage: the morning list reads BD's own database and nothing else, so a
    weekday of ticks with it on spends exactly the BasisBoard calls of a weekday with it off."""
    early(world)
    calls = _count_sources(world, monkeypatch)

    def day(n):
        for minute in range(24 * 60):
            world.now = central(0, minute, day=16 + n)
            world.tick(scan=False)
        out = dict(calls)
        for k in calls:
            calls[k] = 0
        return out

    monkeypatch.setenv("BELL_BD_MORNING_ENABLED", "off")
    without = day(0)                                       # Wednesday
    monkeypatch.delenv("BELL_BD_MORNING_ENABLED")
    reads_before = morning.reads
    with_it = day(1)                                       # Thursday

    assert without["pipeline"] > 0, "BasisBoard was read, so this proves something"
    assert (with_it["pipeline"], with_it["inbox"]) == (without["pipeline"], without["inbox"])
    assert morning.reads - reads_before == 1
