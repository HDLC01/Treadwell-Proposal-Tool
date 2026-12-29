"""Company history on GET /api/bd/contacts/{id}/interactions (#1176, spec #1140, GLOSSARY.md
"Company history"): every logged entry stamped with the person's company family, plus the person's own
entries whatever company they are stamped with, plus the person's own events.

On the fixture seed (bd/ops/fixture_seed.py):
    Bluestem (16)        Lena 27, Sam 28, Ines 29. Entry 105: Blair's email on Lena.
    Kaw Valley (17)      maintenance: Hal 30 (entries 106, 107), Nora 31.
    Prairie Ridge        10: Dana 21 (101, 102). 11, a likely duplicate: Rory 22, D. Whitlow 33.
    Cedar Creek 14/15    Priya 25 (104), Owen Pratt 26 (108); merged in one test.
Everything is made up.
"""
from __future__ import annotations

import psycopg
import pytest

AVERY, BLAIR, CASEY, EMERY = 1, 2, 3, 5
DANA, RORY, PRIYA, OWEN, LENA, SAM, INES, HAL, NORA, WES, DWHITLOW = 21, 22, 25, 26, 27, 28, 29, 30, 31, 32, 33


def history(client, cid):
    r = client.get("/api/bd/contacts/%d/interactions" % cid)
    assert r.status_code == 200, r.text
    return r.json()["items"]


def entries(client, cid):
    """{entry id: the id of the person it is on}."""
    return {i["interaction"]["id"]: i["interaction"]["contact"]["id"]
            for i in history(client, cid) if i["type"] == "interaction"}


def log(client, cid, **body):
    body = body or {"kind": "note", "summary": "Made-up note."}
    r = client.post("/api/bd/contacts/%d/interactions" % cid, json=body)
    assert r.status_code == 200, r.text
    return r.json()["interaction"]["id"]


def move(client, cid, company_id):
    r = client.patch("/api/bd/contacts/%d" % cid, json={"company": {"id": company_id}})
    assert r.status_code == 200, r.text


def test_an_entry_on_one_person_shows_on_everyone_at_the_account(bd_seeded, bd_as_user):
    avery = bd_as_user(AVERY)
    for cid in (SAM, INES, LENA):
        assert entries(avery, cid) == {105: LENA}, cid
    [item] = [i for i in history(avery, SAM) if i["type"] == "interaction"]
    assert item["interaction"]["contact"]["name"] == "Lena Ortiz"
    events = [i["event"] for i in history(avery, SAM) if i["type"] == "event"]
    assert all(e["contact"]["id"] == SAM for e in events), "events stay the page person's"


def test_newest_first_across_people(bd_seeded, bd_as_user):
    avery = bd_as_user(AVERY)
    new = log(avery, SAM)
    ids = [i["interaction"]["id"] for i in history(avery, INES) if i["type"] == "interaction"]
    assert ids == [new, 105]


def test_a_maintenance_account_shares_history_too(bd_seeded, bd_as_user):
    avery = bd_as_user(AVERY)
    assert entries(avery, NORA) == {106: HAL, 107: HAL}


def test_a_likely_duplicate_account_shares_nothing(bd_seeded, bd_as_user):
    avery = bd_as_user(AVERY)
    assert entries(avery, DANA) == {101: DANA, 102: DANA}
    assert entries(avery, RORY) == {}
    assert entries(avery, DWHITLOW) == {}


def test_a_merged_accounts_entries_show_on_the_survivors_people(bd_seeded, bd_as_user):
    avery = bd_as_user(AVERY)
    assert entries(avery, PRIYA) == {104: PRIYA}
    r = bd_as_user(CASEY).post("/api/bd/contacts/accounts/15/merge", json={"into": 14, "name_from": 14})
    assert r.status_code == 200, r.text
    assert entries(avery, PRIYA) == {104: PRIYA, 108: OWEN}
    assert entries(avery, OWEN) == {104: PRIYA, 108: OWEN}


def test_a_moved_persons_entries_stay_at_the_old_company_and_on_their_own_page(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    move(bd_as_user(EMERY), LENA, 18)
    assert entries(avery, SAM) == {105: LENA}
    assert entries(avery, WES) == {}
    assert entries(avery, LENA) == {105: LENA}
    new = log(avery, LENA)
    assert entries(avery, WES) == {new: LENA}
    assert entries(avery, SAM) == {105: LENA}
    assert entries(avery, LENA) == {105: LENA, new: LENA}


def test_a_moved_persons_entry_still_says_their_current_company(bd_seeded, bd_as_user, bd_db):
    bd_db.execute("insert into bd.call_checks (interaction_id) values (105)")
    move(bd_as_user(EMERY), LENA, 18)
    now = {"id": 18, "name": "Osage Plains Brewing"}
    for cid in (SAM, LENA):
        [item] = [i for i in history(bd_as_user(AVERY), cid) if i["type"] == "interaction"]
        assert item["interaction"]["contact"]["company"] == now, cid
    week = bd_as_user(BLAIR).get("/api/bd/week").json()["week"]
    assert [(i["id"], i["contact"]["company"]) for i in week["calls_to_check"]] == [(105, now)]


def test_a_cleared_stamp_leaves_the_entry_on_its_own_persons_page_only(bd_seeded, bd_as_user, bd_db):
    """As a company delete leaves it (migration 037's on delete set null)."""
    bd_db.execute("update bd.interactions set company_id = null where id = 105")
    avery = bd_as_user(AVERY)
    assert entries(avery, LENA) == {105: LENA}
    assert entries(avery, SAM) == {}


def test_deleting_a_person_removes_their_entries_from_the_companys_history(bd_seeded, bd_as_user):
    r = bd_as_user(EMERY).delete("/api/bd/contacts/%d" % LENA)
    assert r.status_code == 200, r.text
    assert entries(bd_as_user(AVERY), SAM) == {}


def test_only_history_reads_the_recorded_company(bd_seeded, bd_as_user, bd_db):
    """The contact (its Next step card, suggestion box and header) and This Week answer the same whether
    a colleague's entry is in Company history or not, and the Claude draft reads the person's own."""
    from bd import gmail_drafts

    def seen():
        return [bd_as_user(AVERY).get("/api/bd/contacts/%d" % SAM).json(),
                bd_as_user(BLAIR).get("/api/bd/week").json()]

    assert entries(bd_as_user(AVERY), SAM) == {105: LENA}
    before = seen()
    assert gmail_drafts._recent(bd_db, SAM, None) == []
    bd_db.execute("update bd.interactions set company_id = null where id = 105")
    assert seen() == before


class Recorded:
    """Every statement the app runs, while on."""

    def __init__(self, monkeypatch):
        self.log = []
        real = psycopg.Cursor.execute

        def execute(cur, query, params=None, **kw):
            self.log.append((query, params))
            return real(cur, query, params, **kw)
        monkeypatch.setattr(psycopg.Cursor, "execute", execute)


def test_history_is_read_in_a_fixed_number_of_queries_through_the_new_index(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    history(avery, SAM)                                  # warm the pool
    with pytest.MonkeyPatch.context() as patch:
        seen = Recorded(patch)
        history(avery, SAM)
    few = len(seen.log)

    bd_db.execute(
        "with p as (insert into bd.contacts (company_id, name, category, owner_id, source)"
        " select 16, 'Made-up person ' || n, 'bd', 1, 'manual' from generate_series(1, 12) n returning id)"
        " insert into bd.interactions (contact_id, kind, occurred_at, user_id)"
        " select id, 'note', now(), 1 from p")
    with pytest.MonkeyPatch.context() as patch:
        seen = Recorded(patch)
        assert len(entries(avery, SAM)) == 13
    assert len(seen.log) == few, [str(q)[:60] for q, _ in seen.log]
    [(query, params)] = [(q, p) for q, p in seen.log if isinstance(q, str) and "from interactions i " in q]

    with bd_db.transaction():
        bd_db.execute("set local enable_seqscan = off")
        plan = "\n".join(str(list(r.values())[0]) for r in bd_db.execute("explain " + query, params).fetchall())
    assert "interactions_company_idx" in plan, plan


@pytest.mark.parametrize("who", [BLAIR, CASEY, 4, EMERY, 6])
def test_company_history_is_the_same_for_every_role(bd_seeded, bd_as_user, who):
    assert entries(bd_as_user(who), INES) == {105: LENA}
