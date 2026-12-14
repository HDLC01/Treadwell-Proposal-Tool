"""Each person has their own read state for today's items (#969, spec #967, seam 1).

Driven through the feed API as a signed-in person, the way the bell on every page drives it. The
sources are faked where today's item builder reads them (the drafts list, the portal's message
cache, the events log), the store is the in-memory data-store fake with identity ids, and the clock
is set in Central. What is checked is what a person sees: their cards, their badge, their order.

The demo: Kyle opens his bell and Will's badge stays where it was.
"""
import threading
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

import basisboard_client
import bell
import main
import notification_store
import notifications
import profiles
import project_facts
import supabase_client
from conftest import FakeClient

client = TestClient(main.app)

KYLE, WILL, RJ, KYLENE = ("kyle@wetreadwell.com", "will@wetreadwell.com", "rj@wetreadwell.com",
                          "kylene@wetreadwell.com")
GONE = "paused@wetreadwell.com"
TOKENS = {"kyle": KYLE, "will": WILL, "rj": RJ, "kylene": KYLENE}

# 10:00 AM Central on Tuesday 15 December 2026.
NOON_ISH = datetime(2026, 12, 15, 16, 0, tzinfo=timezone.utc)


class World:
    def __init__(self):
        self.now = NOON_ISH
        self.state = {}                    # the old bell's JSON state (its source caches)
        self.projects = []                 # the drafts list
        self.events = []                   # the tool's events log
        self.store = {"profiles": [
            {"id": "u%d" % i, "email": e, "role": "user", "status": s}
            for i, (e, s) in enumerate([(KYLE, "active"), (WILL, "active"), (RJ, "active"),
                                        (KYLENE, "active"), (GONE, "paused")])]}
        self.db = FakeClient(self.store, identity=("notification_events", "notifications"))
        self._msg = 100

    # ── the sources ──
    def project(self, pid, name, **kw):
        self.projects.append(dict({"id": pid, "project_name": name, "archived": False,
                                   "deadline": "2027-03-01"}, **kw))

    def customer_message(self, pid, name, body="When can you start?", at=None):
        self._msg += 1
        self.state.setdefault("portal_messages", []).insert(0, {
            "id": self._msg, "proposal_id": pid, "project_name": name, "customer_name": "Dana",
            "body": body, "created_at": (at or self.now).isoformat()})
        return self._msg

    def filed_to_dropbox(self, pid, name):
        self.events.insert(0, {"id": len(self.events) + 1, "action": "to_dropbox", "project_id": pid,
                               "created_at": self.now.isoformat(),
                               "detail": {"project_name": name, "label": "Commercial"}})

    # ── a signed-in person ──
    def bell(self, who, **params):
        r = client.get("/api/bell", params=params, headers={"Authorization": "Bearer " + who})
        assert r.status_code == 200, r.text
        return r.json()

    def post(self, who, action, body):
        r = client.post("/api/bell/" + action, json=body,
                        headers={"Authorization": "Bearer " + who})
        assert r.status_code == 200, r.text
        return r.json()

    def open_panel(self, who):
        """What the bell does when the panel opens: read, then seen up to the newest row shown."""
        feed = self.bell(who)
        newest = max([c["row_id"] for c in feed["cards"]] or [0])
        return feed, self.post(who, "seen", {"up_to": newest})

    def badge(self, who):
        return self.bell(who)["badge"]

    def card(self, who, title_part):
        hits = [c for c in self.bell(who)["cards"] if title_part in c["title"]]
        assert len(hits) == 1, [c["title"] for c in self.bell(who)["cards"]]
        return hits[0]


@pytest.fixture
def world(monkeypatch):
    w = World()
    monkeypatch.setattr(notification_store, "get_client", lambda: w.db)
    monkeypatch.setattr(profiles, "get_client", lambda: w.db)
    monkeypatch.setattr(project_facts, "now_utc", lambda: w.now)
    monkeypatch.setattr(notifications, "_load_state", lambda: w.state)
    monkeypatch.setattr(notifications, "_save_state", lambda st: None)
    monkeypatch.setattr(notifications.drafts_mod, "list_drafts", lambda *a, **k: list(w.projects))
    monkeypatch.setattr(notifications.drafts_mod, "list_events", lambda *a, **k: list(w.events))
    monkeypatch.setattr(basisboard_client, "is_configured", lambda: False)
    monkeypatch.delenv("PORTAL_ADMIN_URL", raising=False)
    monkeypatch.delenv("SERVICE_TOKEN", raising=False)
    monkeypatch.setattr(main.leads_worker, "ensure_started", lambda **k: None)
    monkeypatch.setattr(supabase_client, "verify_token",
                        lambda authorization: TOKENS[(authorization or "").split()[-1]])
    bell.reset_for_tests()
    yield w
    bell.reset_for_tests()


def launch(world):
    """The first time anybody opens the bell after the deploy."""
    world.bell("kyle")


# ── the demo ─────────────────────────────────────────────────────────────────
def test_kyle_opening_his_bell_leaves_wills_badge_where_it_was(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    assert world.badge("kyle") == 1 and world.badge("will") == 1

    world.open_panel("kyle")

    assert world.badge("kyle") == 0
    assert world.badge("will") == 1, "Kyle opening his bell cleared Will's badge"


def test_and_will_opening_his_leaves_kyles(world):
    """The other way round too: whose rows were written first must not decide it."""
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")

    world.open_panel("will")

    assert world.badge("will") == 0
    assert world.badge("kyle") == 1, "Will opening his bell cleared Kyle's badge"


def test_marking_a_card_read_is_kyles_alone(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    card = world.card("kyle", "Jayhawk")
    assert card["unread"] is True

    world.post("kyle", "read", {"card": card["id"]})

    assert world.card("kyle", "Jayhawk")["unread"] is False
    assert world.card("will", "Jayhawk")["unread"] is True
    assert world.badge("kyle") == 0 and world.badge("will") == 1


# ── launch day is quiet ──────────────────────────────────────────────────────
def test_the_first_run_records_what_already_exists_as_seen(world):
    """Overdue bids and Customer messages that exist at launch are in the list, and no badge."""
    world.project("p1", "Jayhawk", deadline="2026-12-01")
    world.project("p2", "Sysco")
    world.customer_message("p2", "Sysco", at=NOON_ISH - timedelta(days=3))

    for who in ("kyle", "will", "rj"):
        feed = world.bell(who)
        assert {c["title"] for c in feed["cards"]} >= {"Jayhawk", "Dana · Sysco"}, who
        assert feed["badge"] == 0, who


def test_news_after_launch_reaches_every_active_staff_member(world):
    """For this ticket every item goes to everybody, as the old bell did. RJ, who had never opened
    the bell, finds it waiting."""
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    world.bell("kyle")                      # recorded on Kyle's request
    assert world.badge("rj") == 1
    assert world.badge("kylene") == 1
    people = {r["person_email"] for r in world.store["notifications"]}
    assert GONE not in people, "a paused account was given the item"


# ── seen is up to the newest row the panel showed ────────────────────────────
def test_an_item_found_after_the_panel_was_drawn_still_counts(world):
    """Seen goes up to a row id, never a time. The panel was drawn, then an older message was
    found (the portal was slow); marking seen for what the panel showed must not swallow it."""
    world.project("p1", "Jayhawk")
    world.project("p2", "Sysco")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    drawn = world.bell("kyle")
    newest_shown = max(c["row_id"] for c in drawn["cards"])

    world.customer_message("p2", "Sysco", body="Found late", at=NOON_ISH - timedelta(hours=20))
    world.bell("will")                      # somebody else's request records it
    after = world.post("kyle", "seen", {"up_to": newest_shown})

    assert after["badge"] == 1
    late = world.card("kyle", "Sysco")
    assert late["unseen"] is True and late["time_label"].startswith("Yesterday")


def test_a_stale_tab_cannot_make_seen_go_backwards(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    _, first = world.open_panel("kyle")
    old_tab = max(c["row_id"] for c in world.bell("kyle")["cards"])
    world.customer_message("p1", "Jayhawk", body="And another thing")
    world.open_panel("kyle")
    assert world.badge("kyle") == 0

    world.post("kyle", "seen", {"up_to": old_tab})     # a tab drawn before the second message

    assert world.badge("kyle") == 0


def test_an_info_line_on_a_card_already_seen_does_not_bring_the_badge_back(world):
    """The badge counts Urgent and Normal news. Filing a seen Project to Dropbox is Info: the card
    takes the new line and moves up, and the badge stays at nought."""
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    world.open_panel("kyle")
    world.now += timedelta(minutes=2)

    world.filed_to_dropbox("p1", "Jayhawk")

    assert world.card("kyle", "Jayhawk")["body"].startswith("Filed to Dropbox")
    assert world.badge("kyle") == 0


# ── cards ────────────────────────────────────────────────────────────────────
def test_all_news_on_one_project_is_one_card_with_and_n_more(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk", body="First question")
    world.now += timedelta(minutes=5)
    world.customer_message("p1", "Jayhawk", body="Second question")
    world.now += timedelta(minutes=5)
    world.filed_to_dropbox("p1", "Jayhawk")

    cards = [c for c in world.bell("kyle")["cards"] if "Jayhawk" in c["title"]]
    assert len(cards) == 1
    assert cards[0]["more"] == 2
    assert cards[0]["body"].startswith("Filed to Dropbox"), "the card shows its newest line"
    assert cards[0]["level"] == "urgent", "the highest unread level stays on the card"


def test_a_scope_group_is_one_project(world):
    world.project("s1", "Warehouse", scope_group_id="g1")
    world.project("s2", "Warehouse", scope_group_id="g1")
    launch(world)
    world.customer_message("s1", "Warehouse", body="About scope one")
    world.customer_message("s2", "Warehouse", body="About scope two")
    assert len([c for c in world.bell("kyle")["cards"] if "Warehouse" in c["title"]]) == 1


def test_dismiss_takes_a_card_off_until_something_new_happens_on_it(world):
    world.project("p1", "Jayhawk")
    world.project("p2", "Sysco")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    world.customer_message("p2", "Sysco")
    card = world.card("kyle", "Jayhawk")

    out = world.post("kyle", "dismiss", {"card": card["id"]})

    titles = [c["title"] for c in world.bell("kyle")["cards"]]
    assert not any("Jayhawk" in t for t in titles)
    assert out["badge"] == 1 == world.badge("kyle"), "only Sysco still counts"
    assert any("Jayhawk" in c["title"] for c in world.bell("will")["cards"]), "Will still has it"

    world.now += timedelta(minutes=1)
    world.customer_message("p1", "Jayhawk", body="Are you there?")
    back = world.card("kyle", "Jayhawk")
    assert back["unread"] is True and back["body"] == "Are you there?"


def test_unread_cards_come_first_newest_change_first(world):
    for pid, name in (("p1", "Alpha"), ("p2", "Bravo"), ("p3", "Charlie")):
        world.project(pid, name)
    launch(world)
    for pid, name in (("p1", "Alpha"), ("p2", "Bravo"), ("p3", "Charlie")):
        world.now += timedelta(minutes=1)
        world.customer_message(pid, name)
    world.post("kyle", "read", {"card": world.card("kyle", "Charlie")["id"]})

    order = [c["title"].split(" · ")[-1] for c in world.bell("kyle")["cards"]
             if c["title"].startswith("Dana")]
    assert order == ["Bravo", "Alpha", "Charlie"]


def test_info_is_listed_and_never_counted(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.filed_to_dropbox("p1", "Jayhawk")
    card = world.card("will", "Jayhawk")
    assert card["level"] == "info" and card["unread"] is True
    assert world.badge("will") == 0


# ── time is the real time, in Central ────────────────────────────────────────
def test_cards_are_grouped_today_yesterday_earlier_by_central_time(world):
    for pid, name in (("p1", "Late"), ("p2", "Morning"), ("p3", "Old")):
        world.project(pid, name)
    launch(world)
    # 11:30 PM Central on the 14th is already the 15th in UTC: still Yesterday here.
    world.customer_message("p1", "Late", at=datetime(2026, 12, 15, 5, 30, tzinfo=timezone.utc))
    world.customer_message("p2", "Morning", at=datetime(2026, 12, 15, 14, 5, tzinfo=timezone.utc))
    world.customer_message("p3", "Old", at=datetime(2026, 12, 9, 18, 0, tzinfo=timezone.utc))

    late, morning, old = (world.card("kyle", n) for n in ("Late", "Morning", "Old"))
    assert (late["group"], late["time_label"]) == ("yesterday", "Yesterday 11:30 PM")
    assert (morning["group"], morning["time_label"]) == ("today", "8:05 AM")
    assert (old["group"], old["time_label"]) == ("earlier", "Dec 9")


# ── bid dates are calendar days in Central ───────────────────────────────────
def test_a_bid_due_today_is_filed_under_today_not_the_evening_before(world):
    """A bid date is a day, not a moment in UTC. Read as UTC midnight it lands at 6 PM Central the
    day before, so a bid due today would sit under Yesterday."""
    world.project("p1", "Jayhawk", deadline="2026-12-15")
    world.project("p2", "Sysco", deadline="2026-12-14")      # went overdue at midnight

    due, overdue = world.card("kyle", "Jayhawk"), world.card("kyle", "Sysco")

    assert due["group"] == "today", due["time_label"]
    assert overdue["group"] == "today", overdue["time_label"]
    assert "Yesterday" not in due["time_label"] and "Dec 13" not in overdue["time_label"]


def test_an_overdue_card_does_not_freeze_a_count_of_days(world):
    """The card is recorded once, so a "1 day" in it would still say "1 day" a week later."""
    world.project("p1", "Jayhawk", deadline="2026-12-14")
    world.bell("kyle")
    world.now += timedelta(days=5)

    body = world.card("kyle", "Jayhawk")["body"]

    assert "Dec 14" in body and "1 day" not in body


def test_a_moved_bid_date_brings_a_new_line(world):
    """Moving the bid date is news on the same card: the new date, not the old one."""
    world.project("p1", "Jayhawk", deadline="2026-12-20")
    launch(world)
    assert "Dec 20" in world.card("kyle", "Jayhawk")["body"]

    world.projects[0]["deadline"] = "2026-12-21"
    world.now += timedelta(minutes=1)

    card = world.card("kyle", "Jayhawk")
    assert "Dec 21" in card["body"] and card["unseen"] is True


# ── every card the badge counts can be reached ───────────────────────────────
def test_news_below_a_long_pinned_list_is_still_in_the_panel(world):
    """At launch every overdue bid is a pinned Urgent card, recorded as seen. A new Normal card
    sorts below all of them; it must still be in the panel, or the badge says 1 for a card that
    can never be opened, and opening the panel never clears it."""
    for i in range(205):
        world.project("old%03d" % i, "Old bid %03d" % i, deadline="2026-12-01")
    launch(world)
    world.project("new", "Newcomer", deadline="2026-12-19")     # due in 4 days: Normal
    world.now += timedelta(minutes=1)

    feed = world.bell("kyle")
    assert feed["badge"] == 1
    assert any(c["title"] == "Newcomer" and c["unseen"] for c in feed["cards"])

    world.open_panel("kyle")
    assert world.badge("kyle") == 0


# ── two people at once ───────────────────────────────────────────────────────
class _RacingDb(FakeClient):
    """Runs `race` once, just before the next card upsert: after a poll has read the cards it is
    about to change and before it writes them back."""
    race = None

    def table(self, name):
        t = super().table(name)
        if name == "notification_cards":
            run = t.execute

            def execute():
                if t._op == "upsert" and self.race:
                    race, self.race = self.race, None
                    race()
                return run()
            t.execute = execute
        return t


def _racing(world, monkeypatch, action):
    """Will's poll records news on Jayhawk while Kyle does `action` at the worst moment."""
    db = _RacingDb(world.store, identity=("notification_events", "notifications"))
    monkeypatch.setattr(notification_store, "get_client", lambda: db)
    done = []

    def race():
        t = threading.Thread(target=lambda: done.append(action()))
        t.start()
        t.join(0.5)              # Kyle's request finishes first unless something holds it back
        done.append(t)
    db.race = race
    world.now += timedelta(minutes=1)
    world.filed_to_dropbox("p1", "Jayhawk")
    world.bell("will")
    for x in done:
        if isinstance(x, threading.Thread):
            x.join(5)


def test_another_persons_poll_cannot_undo_kyle_opening_his_bell(world, monkeypatch):
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    newest = max(c["row_id"] for c in world.bell("kyle")["cards"])
    assert world.badge("kyle") == 1

    _racing(world, monkeypatch, lambda: world.post("kyle", "seen", {"up_to": newest}))

    assert world.badge("kyle") == 0, "Will's poll brought Kyle's badge back after he opened it"


def test_another_persons_poll_cannot_undo_kyle_marking_a_card_read(world, monkeypatch):
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    card = world.card("kyle", "Jayhawk")

    _racing(world, monkeypatch, lambda: world.post("kyle", "read", {"card": card["id"]}))

    after = world.card("kyle", "Jayhawk")
    assert after["unread"] is False and after["pinned"] is False, after


# ── the person is the sign-in ────────────────────────────────────────────────
def test_an_email_sent_by_the_browser_is_never_trusted(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    will_card = world.card("will", "Jayhawk")

    world.post("kyle", "seen", {"up_to": 10 ** 9, "email": WILL, "person": WILL})
    world.post("kyle", "read", {"card": will_card["id"], "email": WILL})
    world.bell("kyle", email=WILL, person=WILL)

    assert world.badge("will") == 1
    assert world.card("will", "Jayhawk")["unread"] is True


# ── recorded once ────────────────────────────────────────────────────────────
def test_asking_again_and_again_records_nothing_twice(world):
    world.project("p1", "Jayhawk", deadline="2026-12-01")
    world.customer_message("p1", "Jayhawk")
    for who in ("kyle", "will", "kyle", "rj", "kyle"):
        world.bell(who)
    keys = [e["source_key"] for e in world.store["notification_events"]]
    assert sorted(keys) == sorted(set(keys)) and len(keys) == 2
    assert len(world.store["notifications"]) == 2 * 4        # two items, four active people


# ── setup and the old routes ─────────────────────────────────────────────────
class _Missing(Exception):
    code = "PGRST205"


class _NoTables:
    """A database without the bell's DDL: PostgREST answers PGRST205 when the request runs."""
    def table(self, name):
        real = FakeClient({}).table(name)
        if not name.startswith("notification"):
            return real

        def boom():
            raise _Missing("Could not find the table in the schema cache")
        real.execute = boom
        return real


def test_a_missing_table_is_bell_not_set_up_not_an_error(world, monkeypatch):
    monkeypatch.setattr(notification_store, "get_client", lambda: _NoTables())
    feed = world.bell("kyle")
    assert feed["ok"] is True and feed["set_up"] is False
    assert feed["cards"] == [] and feed["badge"] == 0
    assert "isn't set up" in feed["note"]
    r = client.post("/api/bell/seen", json={"up_to": 3}, headers={"Authorization": "Bearer kyle"})
    assert r.status_code == 200 and r.json()["set_up"] is False


def test_the_old_routes_still_answer_in_their_old_shape(world):
    """Tabs opened before the deploy still run the old script: it must neither break nor error."""
    world.project("p1", "Jayhawk")
    world.customer_message("p1", "Jayhawk")
    r = client.get("/api/notifications", headers={"Authorization": "Bearer kyle"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and set(body) >= {"notifications", "unread", "last_seen_at"}
    assert [x["title"] for x in body["notifications"]] == ["Dana · Jayhawk"]
    assert client.post("/api/notifications/seen",
                       headers={"Authorization": "Bearer kyle"}).json() == {"ok": True}
