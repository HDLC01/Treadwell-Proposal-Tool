"""Give me another (#1016, spec #1009 P4; GLOSSARY.md "Give me another"): the This Week button that
used to add up to ten companies at once (Give Me 10 More) adds ONE per press.

Seams: backend/bd/weekly.py another (the database, under the owner's list lock) and its route
POST /api/bd/week/ten-more (the path keeps its old name, as task_batches.kind keeps 'ten_more': no
migration). The page's half (the button's words, one list, a row per press, the "covered" message) is
in tests/test_bd_e2e_week.py and tests/test_bd_week_page.py.

Criteria -> tests:
  one press adds one row; ten presses, ten companies in the old ten-at-once order
      test_one_press_adds_one_row, test_ten_presses_follow_the_old_ten_at_once_order
  the skips (this week's lists in any state, tried in the last 3 days, a Maintenance follow-up)
      test_the_seed_gives_lena_then_marisa_then_nobody, test_a_row_of_this_week_in_any_state_is_skipped
  every press adds to the week's ONE Give me another batch, one list on the week
      test_every_press_adds_to_the_weeks_one_batch, test_an_older_batch_of_the_week_is_reused,
      test_the_route_adds_one_and_the_week_shows_one_list
  "N of 10 done" never moves
      test_the_seed_gives_lena_then_marisa_then_nobody, test_the_route_adds_one_and_the_week_shows_one_list
  the 409 is unchanged
      test_the_route_adds_one_and_the_week_shows_one_list
  the contract and admin help, the old multi-list code gone
      test_the_contract_and_the_admin_help_say_one_company, test_the_multi_list_code_is_gone

Everything is made up: example.com emails, 555-01xx phones.
"""
from __future__ import annotations

import datetime as dt
import pathlib
import re

import pytest

from bd import weekly
from test_bd_week_api import as_, mk_batch, mk_contact, mk_task, team  # noqa: F401  (team is a fixture)
from test_bd_weekly import _finish, _salesperson, _tasks

AVERY = 1
D = dt.date.fromisoformat
ROOT = pathlib.Path(__file__).resolve().parents[2]
COVERED = "Everyone on your list is already covered this week."


def _more_batches(db, owner, week_start):
    return [r["id"] for r in db.execute(
        "select id from bd.task_batches where owner_id = %s and week_start = %s and kind = 'ten_more' order by id",
        (owner, week_start)).fetchall()]


def _old_ten(db, owner, day):
    """What one Give Me 10 More press would have added on `day`: the next ten BD companies of the same
    ranking, skips and tie order (pick_next over rank_owned, as the old ten_more read them)."""
    ws = bizdate_week(day)
    with weekly._transaction(db, day):
        ranked = weekly.rank_owned(db, owner, day, ws, any_status=True)
    return [p["contact_id"] for p in weekly.members(weekly.pick_next(ranked, 10))]


def bizdate_week(day):
    return day - dt.timedelta(days=day.weekday())


def _vary_scores(db, owner):
    """Importance 3, 2 or 1 across the owner's people, so the order is by score first and only ties fall
    to the week's random order."""
    ids = [r["id"] for r in db.execute("select id from bd.contacts where owner_id = %s order by id",
                                       (owner,)).fetchall()]
    for i, cid in enumerate(ids):
        db.execute("update bd.contacts set importance = %s where id = %s", (3 if i % 5 == 0 else 2 if i % 3 == 0 else 1,
                                                                            cid))
    return ids


# ── the database ──────────────────────────────────────────────────────────────────────────────
def test_one_press_adds_one_row(bd_db, bd_today):
    pat = _salesperson(bd_db, 12, 0)
    day = bd_today("2026-11-10")
    res = weekly.another(bd_db, pat, day)
    assert res["tasks_created"] == 1 and len(res["picks"]) == 1
    assert res["batch"]["kind"] == "ten_more" and res["batch"]["week_start"] == D("2026-11-09")
    assert [r["contact_id"] for r in _tasks(bd_db, res["batch"]["id"])] == [res["picks"][0]["contact_id"]]


def test_ten_presses_follow_the_old_ten_at_once_order(bd_db, bd_today):
    """Ten presses on one day add ten different companies, in score order (ties in the week's random
    order), exactly the ten the old button added at once."""
    pat = _salesperson(bd_db, 9, 9)
    _vary_scores(bd_db, pat)
    day = bd_today("2026-11-10")
    want = _old_ten(bd_db, pat, day)
    assert len(want) == 10
    got, scores = [], []
    for _ in range(10):
        res = weekly.another(bd_db, pat, day)
        assert res["tasks_created"] == 1
        got.append(res["picks"][0]["contact_id"])
        scores.append(res["picks"][0]["score"])
    assert got == want
    assert len(set(got)) == 10
    assert scores == sorted(scores, reverse=True) and scores[0] > scores[-1], scores
    assert len(_more_batches(bd_db, pat, "2026-11-09")) == 1


def test_the_seed_gives_lena_then_marisa_then_nobody(bd_seeded, bd_db, bd_today):
    """Wed Nov 4 on the fixture seed: 30, 21, 25 are on this week's list (in any state), Dana (Nov 2) and
    Priya (Nov 3) were tried in the last 3 days, and Nora (31) is a due Maintenance follow-up, so the
    presses give Lena (27, 68), then Marisa (23, 58), then nobody. The 10's "1 of 3 done" never moves."""
    from bd.routers.week import friday_counts

    day = bd_today("2026-11-04")
    first = weekly.another(bd_db, AVERY, day)
    assert [(p["contact_id"], p["kind"], p["score"]) for p in first["picks"]] == [(27, "new", 68)]
    assert friday_counts(bd_db, AVERY, D("2026-11-02")) == {"done_count": 1, "total": 3}
    second = weekly.another(bd_db, AVERY, day)
    assert [(p["contact_id"], p["kind"], p["score"]) for p in second["picks"]] == [(23, "followup", 58)]
    assert second["batch"]["id"] == first["batch"]["id"]
    with pytest.raises(weekly.NothingLeft) as exc:
        weekly.another(bd_db, AVERY, day)
    assert str(exc.value) == COVERED
    assert friday_counts(bd_db, AVERY, D("2026-11-02")) == {"done_count": 1, "total": 3}
    assert [r["contact_id"] for r in _tasks(bd_db, first["batch"]["id"])] == [27, 23]


@pytest.mark.parametrize("status", ["open", "done", "snoozed", "carried"])
def test_a_row_of_this_week_in_any_state_is_skipped(bd_db, bd_today, status):
    """A company on this week's Friday list is never added again, whatever its row's state."""
    pat = _salesperson(bd_db, 2, 0)
    day = bd_today("2026-11-10")
    ids = [r["id"] for r in bd_db.execute("select id from bd.contacts where owner_id = %s order by id",
                                          (pat,)).fetchall()]
    want = _old_ten(bd_db, pat, day)
    fri = mk_batch(bd_db, pat, "2026-11-09")
    mk_task(bd_db, fri, want[0], status=status, kind="new",
            done_at="2026-11-09T10:00:00-06:00" if status == "done" else None,
            snoozed_until="2026-11-16" if status == "snoozed" else None)
    res = weekly.another(bd_db, pat, day)
    assert [p["contact_id"] for p in res["picks"]] == [want[1]] and set(ids) == set(want)
    with pytest.raises(weekly.NothingLeft):
        weekly.another(bd_db, pat, day)


def test_every_press_adds_to_the_weeks_one_batch(bd_db, bd_today):
    """Across days of one week every press joins the same batch; the next week starts a new one."""
    pat = _salesperson(bd_db, 6, 0)
    a = weekly.another(bd_db, pat, bd_today("2026-11-10"))
    b = weekly.another(bd_db, pat, bd_today("2026-11-11"))
    c = weekly.another(bd_db, pat, bd_today("2026-11-15"))          # Sunday: the same week
    assert a["batch"]["id"] == b["batch"]["id"] == c["batch"]["id"]
    assert _more_batches(bd_db, pat, "2026-11-09") == [a["batch"]["id"]]
    assert len(_tasks(bd_db, a["batch"]["id"])) == 3
    _finish(bd_db, pat)
    d = weekly.another(bd_db, pat, bd_today("2026-11-16"))           # a new week, a new batch
    assert d["batch"]["id"] != a["batch"]["id"] and d["batch"]["week_start"] == D("2026-11-16")


def test_an_older_batch_of_the_week_is_reused(bd_db, bd_today):
    """A week that already holds Give Me 10 More lists (made before #1016) gets no new one: the press
    joins the latest. Another salesperson's list of the same week is never used."""
    pat = _salesperson(bd_db, 4, 0)
    other = bd_db.execute("insert into bd.users (email, name, role) values ('olive.test@example.com',"
                          " 'Olive Test', 'salesperson') returning id").fetchone()["id"]
    old1, old2 = mk_batch(bd_db, pat, "2026-11-09", "ten_more"), mk_batch(bd_db, pat, "2026-11-09", "ten_more")
    theirs = mk_batch(bd_db, other, "2026-11-09", "ten_more")
    res = weekly.another(bd_db, pat, bd_today("2026-11-10"))
    assert res["batch"]["id"] == old2 and old1 < old2
    assert _more_batches(bd_db, pat, "2026-11-09") == [old1, old2]
    assert _tasks(bd_db, theirs) == []


def test_build_batch_ten_more_is_one_press(bd_db, bd_today):
    pat = _salesperson(bd_db, 5, 0)
    res = weekly.build_batch(bd_db, pat, bd_today("2026-11-10"), kind="ten_more")
    assert res["tasks_created"] == 1 and res["batch"]["kind"] == "ten_more"


# ── the route ─────────────────────────────────────────────────────────────────────────────────
def test_the_route_adds_one_and_the_week_shows_one_list(team, bd_as_user, bd_db):  # noqa: F811
    sam = team["sam"]["id"]
    for _ in range(3):
        mk_contact(bd_db, sam)
    fri = mk_batch(bd_db, sam)
    on_list = mk_contact(bd_db, sam)
    mk_task(bd_db, fri, on_list, status="done", done_at="2026-11-03T10:00:00-06:00")
    mk_task(bd_db, fri, mk_contact(bd_db, sam))
    mk_contact(bd_db, team["sue"]["id"])                    # Sue's: never on Sam's list
    seen = set()
    for n in (1, 2, 3):
        r = as_(bd_as_user, team["sam"]).post("/api/bd/week/ten-more", json={})
        assert r.status_code == 200, r.text
        w = r.json()["week"]
        more = [t for t in w["tasks"] if t["batch_id"] != fri]
        assert len(more) == n, "one row per press"
        assert len({t["batch_id"] for t in more}) == 1 and [b["kind"] for b in w["batches"]] == ["friday", "ten_more"]
        rows = [row for row in w["rows"] if row["section"] == "more"]
        assert len(rows) == n and len({row["batch_id"] for row in rows}) == 1
        assert (w["done_count"], w["total"]) == (1, 2), "N of 10 done never moves"
        new = {t["contact"]["id"] for t in more} - seen
        assert len(new) == 1 and on_list not in new
        # The answer names the task it added, so the page's toast names that company even when another
        # press (the same person on another device) added a row the page has not drawn yet.
        assert [t["id"] for t in more if t["contact"]["id"] in new] == [r.json()["task_id"]]
        seen |= new
    r = as_(bd_as_user, team["sam"]).post("/api/bd/week/ten-more", json={})
    assert r.status_code == 409 and r.json() == {"ok": False, "error": "conflict", "message": COVERED}
    w = as_(bd_as_user, team["sam"]).get("/api/bd/week").json()["week"]
    assert (w["done_count"], w["total"]) == (1, 2) and len(w["tasks"]) == 5


# ── the words ─────────────────────────────────────────────────────────────────────────────────
def _section(text, head):
    start = text.index(head)
    nxt = text.find("\n####", start + len(head))
    return text[start:nxt if nxt != -1 else len(text)]


def test_the_contract_and_the_admin_help_say_one_company():
    contract = (ROOT / "docs" / "bd" / "api-contract.md").read_text(encoding="utf-8")
    route = _section(contract, "#### `POST /api/bd/week/ten-more`")
    assert "Give me another" in route and "**one** BD company" in route and '"task_id"' in route
    assert "next 10" not in route and COVERED in route
    assert "Give Me 10 More" not in contract.replace("Give Me 10 More (its old name", "")
    admin = (ROOT / "frontend" / "bd" / "js" / "bd-admin.js").read_text(encoding="utf-8")
    assert re.search(r'"friday": "(?:[^"]*"\s*\+\s*")*[^"]*Give me another adds one more company', admin), \
        "the Weekly call list help names the button"


def test_the_multi_list_code_is_gone():
    js = (ROOT / "frontend" / "bd" / "js" / "bd-week.js").read_text(encoding="utf-8")
    for gone in ("to get ahead", "extraBatches", "Give me 10 more", "Give Me 10 More"):
        assert gone not in js, gone
    assert '"Give me another</button>"' in js or "Give me another</button>" in js
    py = (ROOT / "backend" / "bd" / "weekly.py").read_text(encoding="utf-8")
    assert "def ten_more" not in py and "Give Me 10 More" not in py
