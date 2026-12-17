"""The account star is gone (#1010, spec #1009, GLOSSARY.md "BD account": accounts have no star since
2026-12-15). The Weekly 10 is maintenance first, then BD by score; nothing reads the old account-star
columns (companies.starred_by / starred_at, migration 012), which stay in the database, inert, until
the cleanup ticket (#1021) drops them. The person star (companies.starred_contact_id, the `lead` key of a
merge event) still works until Primary contacts (#1015) replace it.

On the fixture seed (bd/ops/fixture_seed.py, today Wed 2026-11-04) Avery (1) owns Dana 21 (Prairie
Ridge LLC, 10; tried Nov 2: resting), Marisa 23 (Cottonwood & Sons, 12), Priya 25 (Cedar Creek, 14;
tried Nov 3: resting), Lena 27 (Bluestem, 16) and the maintenance people Hal 30 and Nora 31 at Kaw
Valley (17): Nora was never followed up (due), Hal is not due until Dec 18. Built on Wed Nov 4 for
the week of Nov 9 the list is Nora (maintenance), then Lena, then Marisa, starred columns or not.

Seams: the pure rules (weekly.py), the page's core script against them (bd-core.js through node), the
Friday build and Give Me 10 More on the test database, and the BD HTTP API. Everything here is made up.
"""
from __future__ import annotations

import json
import pathlib
import random
import re

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from bd import contacts_service, weekly
from bd.routers import account_merge
from bd.routers import week as week_router
from _node import last_json_line, require_node, run_node
from test_bd_core_js import CORE, HARNESS, TODAY, contact, follows, mdue, mwait, news

ROOT = pathlib.Path(__file__).resolve().parents[2]
AVERY, BLAIR, CASEY = 1, 2, 3
PRAIRIE, COTTONWOOD, CEDAR, BLUESTEM, KAW = 10, 12, 14, 16, 17
DANA, LENA, HAL, NORA = 21, 27, 30, 31
WEEK, PAT = "2026-11-09", 41
RECENT = "2026-11-03T09:00:00-06:00"     # the day before TODAY: inside the 3-day rest
OLD_REASON = "Starred account"           # what the build wrote first on a starred pick before #1010
BASELINE = [(NORA, "maintenance"), (LENA, "new"), (23, "followup")]


def _star(db, companies, owner=AVERY):
    """An old account star left in the inert columns (as on staging), set straight in the table."""
    db.execute("update bd.companies set starred_by = %s, starred_at = bd_now() where id = any(%s)", (owner, companies))


# ── the pure rules: no star tier, no star key ────────────────────────────────────────────────────
def test_the_build_has_no_star_rule_left():
    for name in ("STARRED_REASON", "STAR_OVERRIDES", "load_stars"):
        assert not hasattr(weekly, name), name
    assert not hasattr(contacts_service, "star_holders")
    assert not hasattr(contacts_service, "star_owners")


def _ranked(n_due, n_new, n_follow):
    out = [{"contact_id": 1000 + i, "kind": "maintenance", "score": 0} for i in range(n_due)]
    out += [{"contact_id": 1 + i, "kind": "new", "score": 200 - i} for i in range(n_new)]
    out += [{"contact_id": 500 + i, "kind": "followup", "score": 100 - i} for i in range(n_follow)]
    return out


@settings(max_examples=150, deadline=None)
@given(st.integers(0, 8), st.integers(0, 12), st.integers(0, 12), st.integers(0, 10), st.data())
def test_a_stray_starred_flag_changes_no_pick(n_due, n_new, n_follow, new_count, data):
    """A pick still carrying an old `starred` key is picked as if it had none: up to 3 due maintenance
    first, then the BD split, and Give Me 10 More takes it like any BD pick."""
    plain = _ranked(n_due, n_new, n_follow)
    flags = data.draw(st.lists(st.booleans(), min_size=len(plain), max_size=len(plain)))
    flagged = [dict(p, starred=f) for p, f in zip(plain, flags)]
    ids = lambda picks: [p["contact_id"] for p in picks]                      # noqa: E731
    assert ids(weekly.pick_weekly(flagged, new_count, 10 - new_count)) == ids(
        weekly.pick_weekly(plain, new_count, 10 - new_count))
    assert ids(weekly.pick_next(flagged, 10)) == ids(weekly.pick_next(plain, 10))


def test_a_pick_has_no_starred_key_and_rank_takes_no_stars():
    people = [dict(contact(1), company_id=901), dict(mdue(2, "2026-10-01"), company_id=902)]
    for p in weekly.rank_contacts(people, {}, TODAY, WEEK, PAT):
        assert "starred" not in p
    with pytest.raises(TypeError):
        weekly.rank_contacts(people, {}, TODAY, WEEK, PAT, starred=[901])
    with pytest.raises(TypeError):
        weekly.rank_companies(people, {}, {}, TODAY, starred=[901])


def test_a_resting_person_is_left_out_whatever_their_company_was():
    """Before #1010 a star overrode the 3-day rest. Now a person tried yesterday is never picked."""
    resting = dict(contact(900, last_live_at="2026-10-20T10:00:00-05:00", attempts_since_live=1,
                           last_attempt_at=RECENT), company_id=2000)
    picks = weekly.pick_weekly(weekly.rank_companies([resting], {}, {}, TODAY, (), WEEK, PAT))
    assert picks == []


# ── the page's core script agrees (node) ─────────────────────────────────────────────────────────
def _at(c, company):
    c = dict(c)
    c["company_id"] = company
    return c


def _js(cases, tmp_path):
    require_node()
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases), encoding="utf-8")
    proc = run_node(HARNESS, CORE, path)
    assert proc.returncode == 0, "the bd-core harness failed:\n" + proc.stderr
    out = last_json_line(proc.stdout)
    assert out["vm_disagrees"] == []
    return out


def _cases(n_sets=60, seed=1010):
    """Random weeks; each case also passes an OLD trailing list of starred company ids, which the page's
    rules must ignore (the Python twin never sees it)."""
    rnd = random.Random(seed)
    out = []
    for k in range(n_sets):
        people = []
        for i in range(rnd.randint(0, 30)):
            cid = 1 + i
            kind = rnd.random()
            if kind < 0.2:
                c = mdue(cid, rnd.choice([None, "2026-09-01", "2026-10-01"]))
            elif kind < 0.3:
                c = mwait(cid)
            elif kind < 0.6:
                c = contact(cid, confirmed=rnd.random() < 0.5, importance=rnd.choice([1, 2, 3]))
            else:
                c = contact(cid, last_live_at=rnd.choice(["2026-06-01T10:00:00-05:00", "2026-10-20T10:00:00-05:00"]),
                            touches_this_year=1, importance=rnd.choice([1, 3]))
            if rnd.random() < 0.3:
                c.update(last_attempt_at=RECENT, attempts_since_live=1)
            people.append(_at(c, 3000 + rnd.randint(0, 14)))
        starred = rnd.sample(range(3000, 3015), rnd.randint(0, 5))
        skip = rnd.sample(range(1, 31), rnd.randint(0, 3))
        out.append({"id": "w:%d" % k, "fn": "pickWeekly", "args": [people, None, skip, TODAY, 5, 5, None, WEEK, PAT, starred]})
        out.append({"id": "n:%d" % k, "fn": "pickNext", "args": [people, None, skip, TODAY, 10, None, WEEK, PAT, starred]})
    pool = ([_at(c, 1000 + c["id"]) for c in news(range(1, 9))] + [_at(c, 1000 + c["id"]) for c in follows(range(300, 308))]
            + [_at(mdue(100 + i, "2026-10-%02d" % (1 + i)), 1100 + i) for i in range(6)])
    out.append({"id": "w:six_due", "fn": "pickWeekly", "args": [pool, None, [], TODAY, 5, 5, None, WEEK, PAT, [1100, 1001]]})
    return out


def _py(case):
    people, _, skip, today = case["args"][:4]
    ranked = weekly.rank_contacts(people, weekly.facts_from_ids(skip), today, WEEK, PAT)
    if case["fn"] == "pickWeekly":
        return weekly.pick_weekly(ranked, 5, 5)
    return weekly.pick_next(ranked, 10)


def _slim(picks):
    return [(p["contact_id"], p["kind"], p["score"], p["reasons"]) for p in picks]


def test_the_page_picks_the_same_week_and_ignores_old_star_ids(tmp_path):
    cases = _cases()
    out = _js(cases, tmp_path)
    assert "STARRED_REASON" not in out["const_values"]
    for case in cases:
        got, want = out["results"][case["id"]], _py(case)
        assert _slim(got) == _slim(want), case["id"]
        assert all("starred" not in p for p in got), case["id"]
        if case["fn"] == "pickWeekly":
            kinds = [p["kind"] for p in want]
            m = kinds.count("maintenance")
            assert m <= 3 and kinds[:m] == ["maintenance"] * m, "maintenance first, then BD"
    six = out["results"]["w:six_due"]
    assert [p["kind"] for p in six[:3]] == ["maintenance"] * 3 and len(six) == 10


# ── the Friday build, the forced run and Give Me 10 More on the database ─────────────────────────
def _build(db, force=False):
    # The seed week's open rows marked Done first, so nothing carries over (#1012) and the batch is
    # picked whole.
    db.execute("update bd.tasks t set status = 'done', done_at = bd_now() from bd.task_batches b"
               " where b.id = t.batch_id and b.owner_id = %s and t.status = 'open'", (AVERY,))
    res = weekly.build_batch(db, AVERY, "2026-11-04", week_start=WEEK, force=force)
    return [(p["contact_id"], p["kind"]) for p in res["picks"]]


def test_the_friday_build_reads_no_star(bd_seeded, bd_db):
    """Cedar Creek (Priya resting) and Kaw Valley starred in the old columns: the list is as without."""
    _star(bd_db, [CEDAR, KAW])
    assert _build(bd_db) == BASELINE
    reasons = [r["reasons"] for r in bd_db.execute(
        "select t.reasons from bd.tasks t join bd.task_batches b on b.id = t.batch_id"
        " where b.owner_id = %s and b.week_start = %s order by t.id", (AVERY, WEEK)).fetchall()]
    assert not any(OLD_REASON in r for r in reasons)


def test_the_forced_run_reads_no_star(bd_seeded, bd_db):
    assert _build(bd_db) == BASELINE
    _star(bd_db, [CEDAR, KAW])
    assert _build(bd_db, force=True) == BASELINE


def test_give_me_10_more_reads_no_star(bd_seeded, bd_db):
    """Bluestem starred in the old columns: Lena is still the first of the next ones (she was dropped
    as a starred pick before #1010)."""
    _star(bd_db, [BLUESTEM])
    res = weekly.ten_more(bd_db, AVERY, "2026-11-04")
    assert [p["contact_id"] for p in res["picks"]] == [LENA, 23]


# ── the routes ───────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("method", ["put", "delete"])
def test_the_account_star_routes_are_gone(bd_seeded, bd_as_user, bd_db, method):
    r = getattr(bd_as_user(AVERY), method)("/api/bd/contacts/accounts/%d/star" % CEDAR)
    assert r.status_code in (404, 405), r.text
    row = bd_db.execute("select starred_by from bd.companies where id = %s", (CEDAR,)).fetchone()
    assert row["starred_by"] is None
    assert bd_db.execute("select count(*) as n from bd.events where kind in ('account_starred', 'account_unstarred')"
                         ).fetchone()["n"] == 0


def test_no_account_star_route_is_registered(bd_app):
    import _bd_routes

    routes = _bd_routes.real_routes()
    assert {r for r in routes if r[1] == "/api/bd/contacts/accounts/{id}/star"} == set()
    assert {("PUT", "/api/bd/contacts/{id}/star"), ("DELETE", "/api/bd/contacts/{id}/star")} <= routes, \
        "the person star still works until #1015"


def _old_star_week(db):
    """A list for the week of Nov 9 built before #1010: Kaw Valley's row is an old star pick (a BD kind on
    a maintenance account, first reason "Starred account"), Prairie Ridge's too, Lena's a plain BD row."""
    _star(db, [PRAIRIE, KAW])
    bid = db.execute("insert into bd.task_batches (owner_id, week_start, kind) values (%s, %s, 'friday') returning id",
                     (AVERY, WEEK)).fetchone()["id"]
    for cid, kind, reasons in ((HAL, "followup", [OLD_REASON, "Key account"]), (DANA, "followup", [OLD_REASON]),
                               (LENA, "new", ["New"])):
        db.execute("insert into bd.tasks (batch_id, contact_id, kind, reason, reasons, score)"
                   " values (%s, %s, %s, %s, %s, 10)", (bid, cid, kind, " · ".join(reasons), reasons))


def test_an_old_starred_row_is_an_ordinary_row(bd_seeded, bd_as_user, bd_db):
    """The row's tab is its category only: Kaw Valley's old star row is a BD row now (it is not a due
    maintenance row), and no row carries the star fields any more."""
    _old_star_week(bd_db)
    week = bd_as_user(AVERY).get("/api/bd/week?week_start=%s" % WEEK).json()["week"]
    rows = {r["company"]["id"]: r for r in week["rows"]}
    assert {co: r["category"] for co, r in rows.items()} == {KAW: "bd", PRAIRIE: "bd", BLUESTEM: "bd"}
    assert [p["id"] for p in rows[KAW]["people"]] == [HAL], "a BD row lists the owner's BD people there"
    for r in rows.values():
        assert "starred" not in r and "starred_by" not in r
        assert "account_owner" in r, "account delete still names the account's owner"
    assert rows[KAW]["account_owner"] == {"id": AVERY, "name": "Avery Quill"}
    assert week["due_count"] == 0


def test_the_contacts_rows_and_the_contact_answer_carry_no_account_star(bd_seeded, bd_as_user, bd_db):
    _star(bd_db, [PRAIRIE, KAW])
    avery = bd_as_user(AVERY)
    for category in ("bd", "maintenance"):
        items = avery.get("/api/bd/contacts/accounts?category=%s&limit=100" % category).json()["items"]
        assert items and all(not ({"starred", "starred_by"} & set(a)) for a in items), category
        assert all("account_owner" in a for a in items), "account delete still names the account's owner"
    body = avery.get("/api/bd/contacts/%d" % DANA).json()
    assert "account" not in body, "the contact answer's account key only carried the star"


# ── merge and Undo ───────────────────────────────────────────────────────────────────────────────
MERGE_URL = "/api/bd/contacts/accounts/%s/merge"
UNDO_URL = "/api/bd/contacts/accounts/merges/%s/undo"


def _stars(db, *ids):
    return [(r["id"], r["starred_by"]) for r in db.execute(
        "select id, starred_by from bd.companies where id = any(%s) order by id", (list(ids),)).fetchall()]


def _merge(client, loser, into):
    r = client.post(MERGE_URL % loser, json={"into": into, "name_from": into})
    assert r.status_code == 200, r.text
    return r.json()["merge"]["id"]


def test_a_merge_moves_no_account_star(bd_seeded, bd_as_user, bd_db):
    _star(bd_db, [PRAIRIE])
    casey = bd_as_user(CASEY)
    mid = _merge(casey, PRAIRIE, COTTONWOOD)
    assert _stars(bd_db, PRAIRIE, COTTONWOOD) == [(PRAIRIE, AVERY), (COTTONWOOD, None)], "the columns are inert"
    data = bd_db.execute("select data from bd.events where id = %s", (mid,)).fetchone()["data"]
    assert "star" not in data
    assert casey.post(UNDO_URL % mid).status_code == 200
    assert _stars(bd_db, PRAIRIE, COTTONWOOD) == [(PRAIRIE, AVERY), (COTTONWOOD, None)]


def test_undo_of_an_old_merge_event_holding_star_ignores_it(bd_seeded, bd_as_user, bd_db):
    """A merge made before #1010 moved the star and wrote "star": {"by", "at"} in its event. Its Undo
    still works, puts the people back, and leaves the inert star columns as they are."""
    casey = bd_as_user(CASEY)
    mid = _merge(casey, PRAIRIE, COTTONWOOD)
    at = bd_db.execute("update bd.companies set starred_by = %s, starred_at = bd_now() where id = %s"
                       " returning starred_at", (AVERY, COTTONWOOD)).fetchone()["starred_at"]
    bd_db.execute("update bd.events set data = data || jsonb_build_object('star', jsonb_build_object('by', %s::bigint,"
                  " 'at', %s::text)) where id = %s", (AVERY, at.isoformat(), mid))
    r = casey.post(UNDO_URL % mid)
    assert r.status_code == 200, r.text
    assert bd_db.execute("select company_id from bd.contacts where id = %s", (DANA,)).fetchone()["company_id"] == PRAIRIE
    assert _stars(bd_db, PRAIRIE, COTTONWOOD) == [(PRAIRIE, None), (COTTONWOOD, AVERY)]


def test_a_merge_that_moves_the_person_star_still_undoes_it(bd_seeded, bd_as_user, bd_db):
    """The `lead` key keeps working until Primary contacts (#1015)."""
    avery, casey = bd_as_user(AVERY), bd_as_user(CASEY)
    assert avery.put("/api/bd/contacts/%d/star" % DANA).status_code == 200
    mid = _merge(casey, PRAIRIE, BLUESTEM)
    lead = lambda co: bd_db.execute("select starred_contact_id from bd.companies where id = %s",   # noqa: E731
                                    (co,)).fetchone()["starred_contact_id"]
    assert lead(BLUESTEM) == DANA
    assert casey.post(UNDO_URL % mid).status_code == 200
    assert (lead(PRAIRIE), lead(BLUESTEM)) == (DANA, None)


# ── the account's owner still serves account delete and Start week ───────────────────────────────
def test_the_owner_helper_still_finds_the_accounts_owner(bd_seeded, bd_db):
    """Kaw Valley holds only maintenance people (Avery's), Bluestem Avery's and Blair's BD people
    (Avery owns it by name), Osage Plains nobody's."""
    got = contacts_service.account_owner_refs(bd_db, [KAW, BLUESTEM, 18])
    assert got == {KAW: {"id": AVERY, "name": "Avery Quill"}, BLUESTEM: {"id": AVERY, "name": "Avery Quill"}, 18: None}
    assert contacts_service.account_owner(bd_db, KAW) == {"id": AVERY, "name": "Avery Quill"}


def test_start_week_and_delete_still_follow_the_owner(bd_seeded, bd_as_user):
    blair, avery = bd_as_user(BLAIR), bd_as_user(AVERY)
    assert blair.put("/api/bd/contacts/accounts/%d/start-week" % KAW, json={"start_week": "2026-11-16"}).status_code == 403
    assert avery.put("/api/bd/contacts/accounts/%d/start-week" % KAW, json={"start_week": "2026-11-16"}).status_code == 200
    asked = avery.get("/api/bd/contacts/accounts/%d/people" % KAW).json()
    url = "/api/bd/contacts/accounts/%d?people=%d&check=%s" % (KAW, len(asked["people"]), asked["check"])
    assert blair.delete(url).status_code == 403
    assert avery.delete(url).status_code == 200


# ── the words ────────────────────────────────────────────────────────────────────────────────────
STAR_WORDS = re.compile(r"starred account|starred compan|account stars?\b|STARRED ACCOUNT|/accounts/\{id\}/star\b|"
                        r"load_stars|STARRED_REASON|STAR_OVERRIDES|star_owners|star_holders|star the merge moved", re.I)


@pytest.mark.parametrize("rel", ["docs/bd/api-contract.md", "backend/bd/weekly.py", "backend/bd/routers/week.py",
                                 "backend/bd/routers/accounts.py", "backend/bd/routers/account_merge.py",
                                 "frontend/bd/js/bd-admin.js", "frontend/bd/js/bd-core.js", "frontend/bd/js/bd-week.js",
                                 "frontend/bd/js/bd-contacts.js", "frontend/bd/js/bd-contact.js",
                                 "frontend/bd/js/bd-shared.js", "backend/bd/priority.py"])
def test_no_page_doc_or_docstring_describes_account_stars(rel):
    text = (ROOT / rel).read_text(encoding="utf-8")
    hits = [m.group(0) for m in STAR_WORDS.finditer(text)]
    assert hits == [], "%s still describes account stars: %s" % (rel, hits[:5])


def test_the_weekly_docstrings_say_maintenance_then_bd():
    for doc in (weekly.__doc__, week_router.__doc__, weekly.build_batch.__doc__, weekly.pick_weekly.__doc__,
                weekly.rank_contacts.__doc__, weekly.ten_more.__doc__):
        assert "STARRED ACCOUNT" not in doc and "Starred account" not in doc and "starred pick" not in doc
    assert "1. DUE MAINTENANCE" in weekly.__doc__ and "0. STARRED" not in weekly.__doc__
    assert "THE STAR (" not in account_merge.__doc__
