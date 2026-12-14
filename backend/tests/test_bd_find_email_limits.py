"""Find email's per-person limits (#1001, spec #947 decisions 1 and 2), at the HTTP seam: the real app, a real
Postgres, Claude faked at the runner (test_bd_find_email.py's FakeClaude).

A web search on the shared Claude Team seat costs far more than a text-only call, so each person gets:
    5 searches a minute   over it: 429 "That's a lot of searches in a minute. Wait a minute and try again."
    50 searches a day     the day in Central time; over it: 429 "You've used today's searches. Try again
                          tomorrow."
Both count the find runs that person started. A press that answers a search already open on the contact
starts nothing, so it is not a search and is never counted (and is answered even at the limit). A refusal
records no run, so the worker has nothing to hand Claude.

The fixture seed (bd/ops/fixture_seed.py), Wed 2026-11-04: Avery Quill (1, salesperson), Blair Fenn (2,
salesperson). 23 Marisa Cole (her email taken off), 22 Rory Sandell (email and phone taken off), 21 Dana
Whitlow (has both: the contact earlier searches are seeded on). Everything is made up.
"""
from __future__ import annotations

import threading
import time

import pytest

from test_bd_find_email import AVERY, BLAIR, DANA, MARISA, NOW, RORY, FakeClaude, ok, on, refused, runs, tick, url  # noqa: F401

BURST = "That's a lot of searches in a minute. Wait a minute and try again."
DAILY = "You've used today's searches. Try again tomorrow."


@pytest.fixture
def clock(monkeypatch, bd_today):
    """Move BD's clock: a moment in Central, and its date as BD's today."""
    def move(moment):
        monkeypatch.setenv("BD_NOW", moment)
        bd_today(moment[:10])
    return move


def search(client, cid):
    """One search, start to finish: the press starts it and the worker finishes it (Claude finds nothing)."""
    assert ok(client.post(url(cid)))["started"] is True
    tick(FakeClaude({"results": []}))


def earlier_searches(bd_db, n, first, every="15 minutes", by=AVERY):
    """n finished searches `by` started, on Dana, the first at `first` and then one every `every`."""
    bd_db.execute(
        "insert into bd.find_runs (contact_id, started_by, created_at, state, started_at, finished_at)"
        " select %s, %s, t, 'done', t, t from generate_series(%s::timestamptz, %s::timestamptz"
        " + (%s - 1) * %s::interval, %s::interval) t",
        (DANA, by, first, first, n, every, every))


def all_runs(bd_db):
    return bd_db.execute("select count(*) as n from bd.find_runs").fetchone()["n"]


# ── 5 a minute ───────────────────────────────────────────────────────────────────────────────────
def test_the_sixth_search_in_a_minute_is_refused_and_another_person_is_not(on, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    for cid in (MARISA, RORY, MARISA, RORY, MARISA):
        search(avery, cid)
    refused(avery.post(url(RORY)), 429, BURST)
    assert ok(bd_as_user(BLAIR).post(url(RORY)))["started"] is True


def test_a_minute_later_the_person_can_search_again(on, bd_as_user, clock):
    avery = bd_as_user(AVERY)
    for cid in (MARISA, RORY, MARISA, RORY, MARISA):
        search(avery, cid)
    clock("2026-11-04T10:30:59-06:00")
    refused(avery.post(url(RORY)), 429, BURST)
    clock("2026-11-04T10:31:01-06:00")
    assert ok(avery.post(url(RORY)))["started"] is True


def test_pressing_again_on_an_open_search_is_not_a_new_search(on, bd_as_user):
    avery = bd_as_user(AVERY)
    assert ok(avery.post(url(MARISA)))["started"] is True
    for _ in range(6):                     # a double-click, a second tab: the open search, every time
        again = ok(avery.post(url(MARISA)))
        assert again["started"] is False and again["find_email"]["open"] is True
    tick(FakeClaude({"results": []}))
    for cid in (RORY, MARISA, RORY, MARISA):
        search(avery, cid)                 # five searches in all
    refused(avery.post(url(RORY)), 429, BURST)


def test_at_the_limit_a_press_on_an_open_search_still_answers_it(on, bd_as_user):
    avery = bd_as_user(AVERY)
    for cid in (MARISA, RORY, MARISA, RORY):
        search(avery, cid)
    assert ok(avery.post(url(MARISA)))["started"] is True          # the fifth, still open
    again = ok(avery.post(url(MARISA)))
    assert again["started"] is False and again["find_email"]["run"]["state"] == "queued"


def test_two_presses_at_once_on_the_fifth_search_both_answer_it(on, bd_as_user, bd_db, bd_db_url):
    """Avery has 4 searches this minute and presses Find email on Marisa in two tabs at the same moment.
    Tab A's press is the 5th search: it holds Avery's turn and has recorded the run but not yet committed
    (the holder below stands in for it). Tab B's press must wait for that turn and then answer A's open
    search, never refuse it as a 6th."""
    import _bd_db
    from bd import find_email

    earlier_searches(bd_db, 4, "2026-11-04T10:29:40-06:00", every="5 seconds")
    avery, done = bd_as_user(AVERY), []
    with _bd_db.connect(bd_db_url, autocommit=False) as tab_a:
        tab_a.execute("select pg_advisory_xact_lock(%s, hashtext(%s))", (find_email._LIMIT_LOCK, str(AVERY)))
        tab_a.execute("insert into bd.find_runs (contact_id, started_by, created_at) values (%s, %s, %s)",
                      (MARISA, AVERY, NOW))
        t = threading.Thread(target=lambda: done.append(avery.post(url(MARISA))), daemon=True)
        t.start()
        time.sleep(0.8)
        assert done == [], "tab B went ahead while tab A held Avery's turn, so the race was never run"
        tab_a.commit()
    t.join(30)
    got = ok(done[0])
    assert got["started"] is False and got["find_email"]["open"] is True
    assert len(runs(bd_db, MARISA)) == 1


# ── 50 a day, the day in Central time ────────────────────────────────────────────────────────────
def test_the_51st_search_in_a_central_day_is_refused_and_another_person_is_not(on, bd_as_user, bd_db):
    earlier_searches(bd_db, 49, "2026-11-04T00:05:00-06:00", every="12 minutes")   # up to 09:41
    avery = bd_as_user(AVERY)
    search(avery, MARISA)                                           # the 50th
    refused(avery.post(url(RORY)), 429, DAILY)
    assert ok(bd_as_user(BLAIR).post(url(RORY)))["started"] is True


def test_the_count_is_by_the_central_day_and_starts_over_the_next_one(on, bd_as_user, bd_db, clock):
    # 50 searches from 1:00 PM to 10:48 PM Central on Nov 4. From 6 PM on, that is Nov 5 in UTC.
    earlier_searches(bd_db, 50, "2026-11-04T13:00:00-06:00", every="12 minutes")
    avery = bd_as_user(AVERY)
    clock("2026-11-04T23:45:00-06:00")                              # Nov 5 05:45 UTC: still Nov 4 here
    refused(avery.post(url(MARISA)), 429, DAILY)
    clock("2026-11-05T00:01:00-06:00")
    assert ok(avery.post(url(MARISA)))["started"] is True


def test_yesterdays_searches_do_not_count_today(on, bd_as_user, bd_db, clock):
    earlier_searches(bd_db, 50, "2026-11-03T08:00:00-06:00")        # the day before, 8 AM to 8:15 PM
    clock("2026-11-04T00:01:00-06:00")
    assert ok(bd_as_user(AVERY).post(url(MARISA)))["started"] is True


def test_an_open_search_pressed_again_at_the_daily_limit_is_not_counted(on, bd_as_user, bd_db):
    earlier_searches(bd_db, 48, "2026-11-04T00:05:00-06:00", every="12 minutes")
    avery = bd_as_user(AVERY)
    assert ok(avery.post(url(MARISA)))["started"] is True           # the 49th
    for _ in range(3):
        assert ok(avery.post(url(MARISA)))["started"] is False
    tick(FakeClaude({"results": []}))
    assert ok(avery.post(url(RORY)))["started"] is True             # the 50th
    refused(avery.post(url(MARISA)), 429, DAILY)


# ── a refusal starts nothing ─────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("which", ["burst", "daily"])
def test_a_refusal_records_no_run_and_claude_is_never_asked(on, bd_as_user, bd_db, which):
    avery = bd_as_user(AVERY)
    if which == "burst":
        earlier_searches(bd_db, 5, "2026-11-04T10:29:30-06:00", every="5 seconds")
        sentence = BURST
    else:
        earlier_searches(bd_db, 50, "2026-11-04T00:05:00-06:00", every="12 minutes")
        sentence = DAILY
    before = all_runs(bd_db)
    refused(avery.post(url(MARISA)), 429, sentence)
    assert all_runs(bd_db) == before and runs(bd_db, MARISA) == []
    claude = FakeClaude({"results": []})
    tick(claude)
    assert claude.calls == []
    got = ok(avery.get(url(MARISA)))["find_email"]
    assert got["run"] is None and got["open"] is False
