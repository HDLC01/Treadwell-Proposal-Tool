"""Urgent cards pinned, and the pop-up (#971, spec #967), the server's half (seam 1).

Driven through the feed API as a signed-in person (tests/bell_world.py). What is checked is what a
person sees: which cards are pinned, how many Urgent cards are unread, which cards may pop up and in
what order, and what closing or opening a pop-up does to that. The page's half (the red pinned
cards, one pop-up at a time, the shared check between tabs) is test_e2e_bell_urgent.py.

  * An unread Urgent card is pinned: it sits above every other card, however old it is.
  * The feed names the pop-up candidates: Mine's cards holding an Urgent row the person has neither
    read nor seen, newest first.
  * Closing a pop-up marks that one card seen (POST /api/bell/seen {"card": ..., "up_to": row}), no
    further than the Urgent row it showed (the feed's `popup_rows`); it stays unread and pinned. The
    next check, in this tab or any other, no longer offers it, but a newer Urgent row still does.
  * Opening it marks it read: no longer pinned, no longer a candidate.
  * A later Normal line on a card whose Urgent row was already closed does not pop it up again; a new
    Urgent row does.
  * A hidden tab's check (`?hidden=1`) never makes the worker read Basisboard or the Lead inbox
    and never wakes the Lead autopilot: a tab left open overnight costs Basisboard nothing
    (basisboard-429-outage). Since #973 no check does: the worker reads Basisboard on its own
    office-hours clock, and starts the autopilot then.

The demo: today's Customer message items pop up as Urgent.
"""
from datetime import timedelta

import basisboard_client
import main
import notification_store
from bell_world import KYLE, WILL, client, launch, world  # noqa: F401
from conftest import FakeTable


def feed(w, who="kyle", **params):
    return w.bell(who, **params)


def close(w, who, card_id, up_to=None):
    """What the pop-up's Close sends: seen, for that one card, up to the Urgent row it showed."""
    body = {"card": card_id}
    if up_to is not None:
        body["up_to"] = up_to
    return w.post(who, "seen", body)


# ── the demo ─────────────────────────────────────────────────────────────────
def test_a_customers_message_today_is_an_urgent_pinned_card_that_pops_up(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")

    f = feed(world)
    card = world.card("kyle", "Jayhawk")
    assert card["level"] == "urgent" and card["pinned"] is True and card["unread"] is True
    assert f["urgent"] == 1
    assert f["popups"] == [card["id"]]


def test_an_approval_pops_up_and_opening_the_proposal_does_not(world):
    """A CRM step pops up by its level (#971), not by its kind: the Customer approving is Urgent,
    the Customer opening the Proposal is Normal."""
    world.project("p1", "Jayhawk")
    world.project("p2", "Sysco")
    launch(world)
    world.approved("p1", "Jayhawk")
    world.opened("p2", "Sysco")

    f = feed(world)
    assert f["popups"] == [world.card("kyle", "Jayhawk")["id"]]


def test_a_normal_card_never_pops_up_and_is_not_pinned(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.opened("p1", "Jayhawk")

    f = feed(world)
    card = world.card("kyle", "Jayhawk")
    assert card["level"] == "normal" and card["pinned"] is False
    assert f["urgent"] == 0 and f["popups"] == []


def test_somebody_elses_urgent_card_is_not_a_pop_up_for_me(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")

    will = feed(world, "will")
    assert will["popups"] == [] and will["urgent"] == 0
    team = feed(world, "will", view="team")
    assert team.get("popups", []) == [], "All team is for looking: it never pops anything up"


# ── pinned ───────────────────────────────────────────────────────────────────
def test_an_unread_urgent_card_is_pinned_above_newer_cards(world):
    """Kyle's Customer asked on Monday; since then two Projects had Normal and Info news. The
    question still comes first."""
    world.project("p1", "Jayhawk")
    world.project("p2", "Sysco")
    world.project("p3", "Nearman Creek")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    feed(world)
    world.now += timedelta(days=1)
    world.opened("p2", "Sysco")
    feed(world)
    world.now += timedelta(hours=2)
    world.filed_to_dropbox("p3", "Nearman Creek")

    cards = feed(world)["cards"]
    assert [c["title"] for c in cards][0] == "Dana · Jayhawk"
    assert [c["pinned"] for c in cards] == [True, False, False]


def test_reading_an_urgent_card_unpins_it(world):
    world.project("p1", "Jayhawk")
    world.project("p2", "Sysco")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    feed(world)
    world.now += timedelta(minutes=5)
    world.opened("p2", "Sysco")
    jay = world.card("kyle", "Jayhawk")

    world.post("kyle", "read", {"card": jay["id"]})

    f = feed(world)
    assert f["urgent"] == 0 and f["popups"] == []
    assert [c["title"] for c in f["cards"]] == ["Sysco", "Dana · Jayhawk"], "read sinks below unread"
    assert f["cards"][1]["pinned"] is False


# ── the pop-up candidates ────────────────────────────────────────────────────
def test_pop_ups_come_newest_first(world):
    world.project("p1", "Jayhawk")
    world.project("p2", "Sysco")
    launch(world)
    world.customer_message("p1", "Jayhawk", body="First question")
    feed(world)
    world.now += timedelta(minutes=3)
    world.customer_message("p2", "Sysco", body="Second question")

    f = feed(world)
    ids = {c["title"]: c["id"] for c in f["cards"]}
    assert f["popups"] == [ids["Dana · Sysco"], ids["Dana · Jayhawk"]]
    assert f["urgent"] == 2


def test_closing_a_pop_up_marks_that_card_seen_and_leaves_it_unread_and_pinned(world):
    world.project("p1", "Jayhawk")
    world.project("p2", "Sysco")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    feed(world)
    world.now += timedelta(minutes=3)
    world.customer_message("p2", "Sysco")
    f = feed(world)
    ids = {c["title"]: c["id"] for c in f["cards"]}
    assert f["badge"] == 2

    answer = close(world, "kyle", ids["Dana · Sysco"])

    assert answer["ok"] is True and answer["found"] is True and answer["badge"] == 1
    f = feed(world)
    assert f["popups"] == [ids["Dana · Jayhawk"]], "the other one is next"
    sysco = world.card("kyle", "Sysco")
    assert sysco["unread"] is True and sysco["pinned"] is True and sysco["unseen"] is False
    assert f["urgent"] == 2, "closing is not reading: both are still unread Urgent cards"


def test_closing_does_not_mark_older_cards_seen(world):
    """A card id, not a row watermark: closing the newest pop-up must not mark every older card seen
    (which is what seen up to its row id would do)."""
    world.project("p1", "Jayhawk")
    world.project("p2", "Sysco")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    feed(world)
    world.now += timedelta(minutes=3)
    world.customer_message("p2", "Sysco")
    newest = world.card("kyle", "Sysco")

    close(world, "kyle", newest["id"])

    assert world.card("kyle", "Jayhawk")["unseen"] is True


def test_closing_is_kyles_alone(world):
    world.recipients.append({"id": 1, "email": WILL, "kind": "question", "enabled": True})
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    card = world.card("kyle", "Jayhawk")

    close(world, "kyle", card["id"])

    assert feed(world, "will")["popups"] == [card["id"]], "Kyle closing it closed it for Will"
    assert feed(world)["popups"] == []


def test_closing_a_card_that_is_not_yours_changes_nothing(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    card = world.card("kyle", "Jayhawk")

    answer = close(world, "will", card["id"])

    assert answer["found"] is False
    assert feed(world)["popups"] == [card["id"]]
    assert close(world, "kyle", "not a card id")["found"] is False


def test_opening_a_pop_up_marks_it_read(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    card = world.card("kyle", "Jayhawk")

    world.post("kyle", "read", {"card": card["id"]})

    f = feed(world)
    assert f["popups"] == [] and f["urgent"] == 0 and f["badge"] == 0


def test_opening_the_panel_clears_the_pop_ups_it_showed(world):
    """Every pop-up action is also possible from the panel: opening it marks seen up to the newest
    row it showed, which is what Close does for one card."""
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")

    world.open_panel("kyle")

    f = feed(world)
    assert f["popups"] == [] and f["urgent"] == 1


def test_a_normal_line_after_a_closed_pop_up_does_not_pop_it_up_again(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    card = world.card("kyle", "Jayhawk")
    close(world, "kyle", card["id"])
    world.now += timedelta(minutes=10)

    world.opened("p1", "Jayhawk")

    f = feed(world)
    assert f["popups"] == [], "a Normal line is not an Urgent item"
    jay = world.card("kyle", "Jayhawk")
    assert jay["pinned"] is True and jay["unseen"] is True, "it is new news, in the badge"


def test_a_new_urgent_line_on_a_closed_card_pops_it_up_again(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk", body="When can you start?")
    card = world.card("kyle", "Jayhawk")
    close(world, "kyle", card["id"])
    world.now += timedelta(minutes=10)

    world.customer_message("p1", "Jayhawk", body="Hello again")

    assert feed(world)["popups"] == [card["id"]]


def test_the_feed_names_the_urgent_row_each_pop_up_shows(world):
    """The page keys a Close on the card AND this row, so a newer Urgent row on the same card is a
    new pop-up, and Close sends it back as the row it showed."""
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk", body="First")
    first = feed(world)
    card = world.card("kyle", "Jayhawk")
    assert first["popup_rows"] == {card["id"]: card["row_id"]}

    world.now += timedelta(minutes=1)
    world.customer_message("p1", "Jayhawk", body="Second")

    second = feed(world)
    assert second["popup_rows"][card["id"]] > first["popup_rows"][card["id"]]


def test_closing_marks_seen_only_up_to_the_row_the_pop_up_showed(world):
    """The mark-seen race (spec #967): the pop-up shows the first message; the Customer writes again
    and somebody else's check records it; Kyle presses Close on the pop-up still showing the first.
    The second message has not been seen by anyone here, so it still pops up."""
    world.recipients.append({"id": 1, "email": WILL, "kind": "question", "enabled": True})
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk", body="First")
    card = world.card("kyle", "Jayhawk")
    shown = feed(world)["popup_rows"][card["id"]]
    world.now += timedelta(minutes=1)
    world.customer_message("p1", "Jayhawk", body="Second")
    feed(world, "will")                                     # Will's check records it for both

    assert close(world, "kyle", card["id"], up_to=shown)["found"] is True

    f = feed(world)
    assert f["popups"] == [card["id"]], "the second message was swallowed by a Close on the first"
    assert f["popup_rows"][card["id"]] > shown

    close(world, "kyle", card["id"], up_to=f["popup_rows"][card["id"]])
    assert feed(world)["popups"] == []


def test_an_up_to_beyond_the_card_never_marks_more_than_it_holds(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    card = world.card("kyle", "Jayhawk")

    close(world, "kyle", card["id"], up_to=10 ** 9)

    assert feed(world)["popups"] == []
    world.now += timedelta(minutes=1)
    world.customer_message("p1", "Jayhawk", body="Hello again")
    assert feed(world)["popups"] == [card["id"]], "seen stopped at the card's own newest row"


def test_the_pop_up_check_reads_only_the_rows_it_could_offer(world, monkeypatch):
    """It runs on every check of every tab. Urgent rows already seen (the launch baseline, closed
    pop-ups) build up for 90 days and are never read again by it: an unbounded read would be cut
    at PostgREST's row cap, unordered, and could drop the newest row."""
    for i in range(30):
        world.project("p%d" % i, "Job %d" % i)
    launch(world)
    for i in range(30):
        world.customer_message("p%d" % i, "Job %d" % i)
    world.open_panel("kyle")                   # all 30 seen, still unread and pinned
    world.now += timedelta(minutes=1)
    world.customer_message("p7", "Job 7", body="Are you coming?")
    read = []
    real = FakeTable.execute

    def spy(self):
        res = real(self)
        if (self.name == notification_store.ROWS and self._op == "select"
                and ("level", notification_store.URGENT) in self._filters):
            read.append(len(res.data or []))
        return res

    monkeypatch.setattr(FakeTable, "execute", spy)

    f = feed(world)

    assert f["urgent"] == 30
    assert f["popups"] == [world.card("kyle", "Job 7")["id"]]
    assert read and max(read) <= 2, "the pop-up check read %r Urgent rows" % read


def test_a_dismissed_card_never_pops_up(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    card = world.card("kyle", "Jayhawk")

    world.post("kyle", "dismiss", {"card": card["id"]})

    f = feed(world)
    assert f["popups"] == [] and f["urgent"] == 0


def test_seen_up_to_still_works_for_the_panel(world):
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    card = world.card("kyle", "Jayhawk")

    assert world.post("kyle", "seen", {"up_to": card["row_id"]})["badge"] == 0


# ── a hidden tab's check (basisboard-429-outage) ─────────────────────────────
def _count_basisboard(monkeypatch):
    calls = {"pipeline": 0, "inbox": 0, "autopilot": 0}

    def pipeline():
        calls["pipeline"] += 1
        return {"ok": True, "projects": []}

    def inbox(status="unlinked"):
        calls["inbox"] += 1
        return {"ok": True, "messages": []}

    def autopilot(**kw):
        calls["autopilot"] += 1

    monkeypatch.setattr(basisboard_client, "is_configured", lambda: True)
    monkeypatch.setattr(basisboard_client, "get_pipeline", pipeline)
    monkeypatch.setattr(basisboard_client, "get_inbox", inbox)
    monkeypatch.setattr(main.leads_worker, "ensure_started", autopilot)
    return calls


def test_a_hidden_tab_left_open_all_night_reads_basisboard_not_once(world, monkeypatch):
    """A tab left open overnight checks every 5 minutes (it used to check never). Those checks still
    bring in a Customer's 10 PM question, from the portal, but they never ask Basisboard or the Lead
    inbox, and never start the Lead autopilot: at night the worker does not either (#973)."""
    world.project("p1", "Jayhawk")
    launch(world)
    calls = _count_basisboard(monkeypatch)

    start = world.now.replace(hour=23, minute=0)                # 5 PM Central
    for tick in range(14 * 12):                                 # until 7 AM, every 5 minutes
        world.now = start + timedelta(minutes=5 * tick)
        if tick == 5 * 12:                                      # 10 PM Central
            world.customer_message("p1", "Jayhawk", body="Are you open tomorrow?")
        f = feed(world, hidden=1)
        assert f["ok"] is True

    assert calls == {"pipeline": 0, "inbox": 0, "autopilot": 0}
    assert f["popups"] == [world.card("kyle", "Jayhawk", hidden=1)["id"]], (
        "a hidden tab still hears the Customer")


def test_basisboard_calls_a_day_do_not_grow_with_a_hidden_tab(world, monkeypatch):
    """The same office day twice: one visible tab checking every minute, 7 AM to 5 PM; then the same
    tab plus a second, hidden one checking every 5 minutes all day and all night. The notification
    worker ticks every minute around the clock both days (#972). Basisboard is asked exactly as often
    both times."""
    world.project("p1", "Jayhawk")
    launch(world)
    calls = _count_basisboard(monkeypatch)
    midnight = world.now.replace(hour=6, minute=0)              # 12 AM Central

    def day(with_hidden_tab):
        for minute in range(24 * 60):
            world.now = midnight + timedelta(days=2 if with_hidden_tab else 1, minutes=minute)
            world.tick(scan=False)
            if 7 * 60 <= minute < 17 * 60:
                feed(world, tick=False)
            if with_hidden_tab and minute % 5 == 0:
                feed(world, "will", tick=False, hidden=1)
        out = dict(calls)
        for k in calls:
            calls[k] = 0
        return out

    alone = day(False)
    both = day(True)
    assert alone["pipeline"] > 0 and alone["inbox"] > 0
    assert both["pipeline"] == alone["pipeline"] and both["inbox"] == alone["inbox"], (alone, both)


def test_a_visible_check_reads_nothing_and_starts_nothing(world, monkeypatch):
    """The visible check itself reads nothing (#972) and no longer wakes the autopilot (#973): the
    worker's office-hours read does both, once per 15 minutes."""
    world.project("p1", "Jayhawk")
    launch(world)
    world.now += timedelta(minutes=1)
    world.tick()
    calls = _count_basisboard(monkeypatch)

    feed(world, tick=False)
    assert calls == {"pipeline": 0, "inbox": 0, "autopilot": 0}
    world.now += timedelta(minutes=1)
    world.tick()
    world.now += timedelta(minutes=1)
    world.tick()

    assert calls == {"pipeline": 1, "inbox": 1, "autopilot": 1}


def test_an_email_in_the_close_body_is_never_trusted(world):
    """The person is the verified sign-in: a close names a card, never a person."""
    world.project("p1", "Jayhawk")
    launch(world)
    world.customer_message("p1", "Jayhawk")
    card = world.card("kyle", "Jayhawk")

    r = client.post("/api/bell/seen", json={"card": card["id"], "person": KYLE},
                    headers={"Authorization": "Bearer will"})
    assert r.status_code == 200 and r.json()["found"] is False
    assert feed(world)["popups"] == [card["id"]]
