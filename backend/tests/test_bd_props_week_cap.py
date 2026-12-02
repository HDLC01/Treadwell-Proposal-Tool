"""Generated (property) coverage of the week's cap (#859): backend/bd/weekly.py pick_weekly / pick_next.

test_bd_weekly.py pins the ticket's cases (6 due, 2 due, 12 due, a short side, too few companies) and
checks random maintenance-heavy weeks against bd-core.js. This file says what must hold for EVERY
week, found by hypothesis over ranked lists of any mix (due maintenance, new, follow-up) and any
settings split that adds up to 10:

  * never more than 10 rows, never more than 3 maintenance, and as many as there are up to 3;
  * the maintenance rows come first and are the head of the ranking's maintenance (the most overdue:
    the ones held back are always the later ones, so they come first in a later week);
  * the week is full (10) whenever enough people are left, else it takes everyone;
  * a short BD side takes everyone it has and the other side fills the rest;
  * with the default 5 : 5, two plentiful sides differ by at most one, new taking the odd slot;
  * one more due maintenance account never adds a BD row;
  * the picks keep the ranking's order;
  * Give Me 10 More never adds a maintenance follow-up and is the ranking's next BD picks.

STARRED ACCOUNTS (#860) come first, before the maintenance; for every mix of stars (0 to 5, the most a
salesperson has), due maintenance and BD:

  * every star is in the week, at the top, in the ranking's order;
  * never more than 10 rows, never more than 3 maintenance, and as many as fit up to 3;
  * the BD room is what the stars and the maintenance leave, and the week is full whenever enough
    people are left;
  * one more star never adds a maintenance or BD row; Give Me 10 More never takes a star.

All data is made up: a "pick" here is the minimal shape the rules read (contact_id, kind, score).
"""
from hypothesis import given, settings
from hypothesis import strategies as st

from bd import weekly

FAST = settings(max_examples=200, deadline=None)


def ranked(n_due, n_new, n_follow, order):
    """A ranking as rank_contacts makes one: due maintenance first (ids 1000.., most overdue first),
    then the BD picks in score order, new (1..) and follow-up (500..) interleaved as `order` says."""
    out = [{"contact_id": 1000 + i, "kind": "maintenance", "score": 0} for i in range(n_due)]
    news = [{"contact_id": 1 + i, "kind": "new"} for i in range(n_new)]
    follows = [{"contact_id": 500 + i, "kind": "followup"} for i in range(n_follow)]
    bd = []
    for take_new in order:
        if take_new and news:
            bd.append(news.pop(0))
        elif follows:
            bd.append(follows.pop(0))
        elif news:
            bd.append(news.pop(0))
    bd += news + follows
    for k, p in enumerate(bd):
        p["score"] = 200 - k
    return out + bd


WEEKS = st.tuples(st.integers(0, 15), st.integers(0, 14), st.integers(0, 14),
                  st.lists(st.booleans(), max_size=30), st.integers(0, 10))


def kinds(picks):
    k = [p["kind"] for p in picks]
    return k.count("maintenance"), k.count("new"), k.count("followup")


@FAST
@given(WEEKS)
def test_never_more_than_ten_rows_and_at_most_three_maintenance_first(w):
    n_due, n_new, n_follow, order, new_count = w
    r = ranked(n_due, n_new, n_follow, order)
    picks = weekly.pick_weekly(r, new_count, 10 - new_count)
    m, _, _ = kinds(picks)
    assert len(picks) <= 10
    assert m == min(3, n_due)
    assert [p["contact_id"] for p in picks[:m]] == [1000 + i for i in range(m)], "the most overdue, first"
    assert all(p["kind"] != "maintenance" for p in picks[m:])
    assert len(picks) == min(10, m + n_new + n_follow), "full whenever enough are left"
    positions = [r.index(p) for p in picks]
    assert positions == sorted(positions), "the picks keep the ranking's order"


@FAST
@given(WEEKS)
def test_a_short_side_takes_everyone_and_the_other_fills(w):
    n_due, n_new, n_follow, order, new_count = w
    picks = weekly.pick_weekly(ranked(n_due, n_new, n_follow, order), new_count, 10 - new_count)
    m, new, follow = kinds(picks)
    room = 10 - m
    share_new, share_follow = weekly.bd_split(room, new_count, 10 - new_count)
    if n_new + n_follow <= room:
        assert (new, follow) == (n_new, n_follow)
    elif n_new >= share_new and n_follow >= share_follow:     # both sides have their share
        assert (new, follow) == (share_new, share_follow)
    elif n_new < share_new:                                   # new is short: follow-up fills
        assert (new, follow) == (n_new, room - n_new)
    else:                                                     # follow-up is short: new fills
        assert (new, follow) == (room - n_follow, n_follow)


@FAST
@given(WEEKS)
def test_with_five_and_five_the_bd_room_is_shared_evenly_new_taking_the_odd_one(w):
    n_due, n_new, n_follow, order, _ = w
    picks = weekly.pick_weekly(ranked(n_due, n_new, n_follow, order))
    m, new, follow = kinds(picks)
    room = 10 - m
    if n_new >= room and n_follow >= room:              # both sides plentiful
        assert new - follow in (0, 1) and new + follow == room
        assert new == (room + 1) // 2


@FAST
@given(WEEKS)
def test_one_more_due_account_never_adds_a_bd_row(w):
    n_due, n_new, n_follow, order, new_count = w
    before = kinds(weekly.pick_weekly(ranked(n_due, n_new, n_follow, order), new_count, 10 - new_count))
    after = kinds(weekly.pick_weekly(ranked(n_due + 1, n_new, n_follow, order), new_count, 10 - new_count))
    assert after[1] + after[2] <= before[1] + before[2]


def with_stars(n_star, rest):
    """A ranking as rank_companies makes one with stars: the starred picks first (ids 2000..)."""
    return [{"contact_id": 2000 + i, "kind": "followup" if i % 2 else "new", "score": 10 - i, "starred": True}
            for i in range(n_star)] + rest


@FAST
@given(WEEKS, st.integers(0, 5))
def test_stars_first_then_at_most_three_maintenance_then_bd(w, n_star):
    n_due, n_new, n_follow, order, new_count = w
    r = with_stars(n_star, ranked(n_due, n_new, n_follow, order))
    picks = weekly.pick_weekly(r, new_count, 10 - new_count)
    assert [p["contact_id"] for p in picks[:n_star]] == [2000 + i for i in range(n_star)], "every star, at the top"
    assert not any(p.get("starred") for p in picks[n_star:])
    m, _, _ = kinds(picks[n_star:])
    assert m == min(3, n_due)
    assert [p["kind"] for p in picks[n_star:n_star + m]] == ["maintenance"] * m
    assert len(picks) == min(10, n_star + m + n_new + n_follow), "full whenever enough are left"
    positions = [r.index(p) for p in picks]
    assert positions == sorted(positions), "the picks keep the ranking's order"


@FAST
@given(WEEKS, st.integers(0, 4))
def test_one_more_star_never_adds_a_maintenance_or_bd_row(w, n_star):
    n_due, n_new, n_follow, order, new_count = w
    before = weekly.pick_weekly(with_stars(n_star, ranked(n_due, n_new, n_follow, order)), new_count, 10 - new_count)
    after = weekly.pick_weekly(with_stars(n_star + 1, ranked(n_due, n_new, n_follow, order)), new_count, 10 - new_count)
    assert len([p for p in after if not p.get("starred")]) <= len([p for p in before if not p.get("starred")])
    assert kinds(after)[0] <= kinds(before)[0]


@FAST
@given(WEEKS, st.integers(0, 5), st.integers(0, 12))
def test_give_me_10_more_never_takes_a_star(w, n_star, n):
    n_due, n_new, n_follow, order, _ = w
    more = weekly.pick_next(with_stars(n_star, ranked(n_due, n_new, n_follow, order)), n)
    assert not any(p.get("starred") for p in more)


@FAST
@given(WEEKS, st.integers(0, 12))
def test_give_me_10_more_never_adds_maintenance(w, n):
    n_due, n_new, n_follow, order, _ = w
    r = ranked(n_due, n_new, n_follow, order)
    more = weekly.pick_next(r, n)
    assert all(p["kind"] != "maintenance" for p in more)
    assert more == [p for p in r if p["kind"] != "maintenance"][:n]
