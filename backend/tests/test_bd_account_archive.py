"""Archive company, the Archived tab and Restore (#1017, spec #1009 decided 14 to 16; GLOSSARY.md "Archived
account"), through the BD HTTP API against the test Postgres.

THE RULES (bd/routers/account_archive.py, bd/routers/accounts.py, bd/routers/week.py, bd/weekly.py):
  * POST /api/bd/contacts/accounts/{id}/archive {archived, reason?}: the account's owner or a BD admin;
    any other salesperson 403, the assistant and the manager 403 at the door. A reason over 200 is 400.
    It takes the company lock, then the list lock.
  * Archive snoozes every open task of every person there on this week's list and later ones, with
    closed_by_archive; the week reads those rows as taken off "archived"; "N of 10 done" and the total do
    not move. Undo, Done and "Not this week" on such a row answer 409 "Restore <Company> first.".
  * Restore reopens what the archive took off on this week's list or later (an earlier week's stays off),
    and stores the Central restore day in companies.cadence_from (for #1018).
  * Each person gets "Archived <Company>" / "Restored <Company>" on their history; the account one
    company_archived / company_restored audit row.
  * GET accounts ?category=archived lists archived, unmerged companies (who, when, why, people, owner, the
    tabs they came from); the BD and Maintenance tabs leave them out; search finds their people with tab
    "archived"; GET /api/bd/contacts?archived=true means "at an archived company".
  * The old per-person route (POST /api/bd/contacts/{id}/archive) is gone.

THE FIXTURE SEED (bd/ops/fixture_seed.py), today Wed 2026-11-04: Avery (1) owns Prairie Ridge Builders LLC
(10: Dana 21, open follow-up 302 on Avery's Friday batch 201, week of Nov 2), Kaw Valley Cold Storage (17,
maintenance: Hal 30 with open 301, Nora 31) and Bluestem Logistics (16: Lena 27 Avery's, Sam 28 Blair's,
Ines 29 Devon's; Avery owns it, "+1"). Cedar Creek Concrete (14: Priya 25, done task 303). Osage Plains
Brewing (18: Wes 32, nobody's). All data is made up (example.com addresses).
"""
from __future__ import annotations

import psycopg
import pytest

from bd import weekly

AVERY, BLAIR, CASEY, DEVON, EMERY = 1, 2, 3, 4, 5
RESTORE_PRAIRIE = "Restore Prairie Ridge Builders LLC first."


def url(cid):
    return "/api/bd/contacts/accounts/%d/archive" % cid


def task(db, tid):
    return db.execute("select status, closed_by_archive, snoozed_until, done_at, done_by from bd.tasks where id = %s",
                      (tid,)).fetchone()


def company(db, cid):
    return db.execute("select archived_at, archived_by, archive_reason, cadence_from from bd.companies where id = %s",
                      (cid,)).fetchone()


def week(client, ws="2026-11-02"):
    r = client.get("/api/bd/week?week_start=" + ws)
    assert r.status_code == 200, r.text
    return r.json()["week"]


def row_of(wk, company_id):
    return next(r for r in wk["rows"] if r["company"]["id"] == company_id)


# ── who may ──────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("who,code", [(AVERY, 200), (EMERY, 200), (BLAIR, 403), (CASEY, 403), (DEVON, 403)])
def test_only_the_accounts_owner_or_a_bd_admin_archives(bd_seeded, bd_as_user, bd_db, who, code):
    r = bd_as_user(who).post(url(10), json={"archived": True})
    assert r.status_code == code, r.text
    assert (company(bd_db, 10)["archived_at"] is not None) == (code == 200)
    if code == 403:
        assert task(bd_db, 302)["status"] == "open", "a refusal changes nothing"


def test_a_salesperson_who_owns_someone_there_but_not_the_account_is_refused(bd_seeded, bd_as_user, bd_db):
    """Blair owns Sam at Bluestem, but Avery owns the account (the tie goes to Avery by name)."""
    r = bd_as_user(BLAIR).post(url(16), json={"archived": True})
    assert r.status_code == 403
    assert r.json()["message"] == "Only the account's owner or a BD admin can archive or restore it."


def test_an_account_nobody_owns_is_the_admins(bd_seeded, bd_as_user, bd_db):
    assert bd_as_user(AVERY).post(url(18), json={}).status_code == 403
    assert bd_as_user(EMERY).post(url(18), json={}).status_code == 200


def test_the_checks(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    r = avery.post(url(10), json={"archived": "yes", "reason": 3})
    assert r.status_code == 400 and r.json()["fields"] == {"archived": "Use true or false.", "reason": "Use text."}
    r = avery.post(url(10), json={"reason": "r" * 201})
    assert r.status_code == 400 and r.json()["fields"] == {"reason": "Keep this to 200 characters or fewer."}
    assert avery.post(url(10), json=[True]).status_code == 400
    assert avery.post(url(999), json={}).status_code == 404
    assert avery.post("/api/bd/contacts/accounts/abc/archive", json={}).status_code == 404
    assert company(bd_db, 10)["archived_at"] is None
    assert bd_db.execute("select count(*) as n from bd.events where kind like 'company_%%'").fetchone()["n"] == 0
    # Exactly 200 is fine.
    assert avery.post(url(10), json={"reason": "r" * 200}).status_code == 200


def test_a_merged_away_account_cannot_be_archived(bd_seeded, bd_as_user, bd_db):
    bd_db.execute("update bd.companies set merged_into = 10, merged_at = now() where id = 11")
    r = bd_as_user(EMERY).post(url(11), json={})
    assert r.status_code == 409


def test_archive_takes_the_company_lock_then_the_list_lock(bd_seeded, bd_as_user, bd_db, monkeypatch, bd_db_url):
    seen = []
    real = weekly.lock_lists

    def spy(conn, *a, **kw):
        with psycopg.connect(bd_db_url, autocommit=True) as other:
            try:
                other.execute("set lock_timeout = '200ms'")
                other.execute("select id from bd.companies where id = 10 for update")
                seen.append("company free")
            except psycopg.errors.LockNotAvailable:
                seen.append("company locked")
        return real(conn, *a, **kw)
    monkeypatch.setattr(weekly, "lock_lists", spy)
    assert bd_as_user(AVERY).post(url(10), json={}).status_code == 200
    assert seen and set(seen) == {"company locked"}


# ── archive ──────────────────────────────────────────────────────────────────────────────────────
def test_archive_takes_off_the_open_rows_and_restore_the_same_week_reopens_them(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    before = week(avery)
    r = avery.post(url(10), json={"archived": True, "reason": " Call us next year "})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    acct = body["account"]
    assert (acct["id"], acct["name"], acct["archive_reason"], acct["archived_by"], acct["cadence_from"]) == \
        (10, "Prairie Ridge Builders LLC", "Call us next year", {"id": AVERY, "name": "Avery Quill"}, None)
    assert acct["archived_at"].endswith("-06:00")
    assert (body["people"], body["taken_off"], body["reopened"]) == (1, 1, 0)
    assert task(bd_db, 302)["status"] == "snoozed" and task(bd_db, 302)["closed_by_archive"] is True
    assert company(bd_db, 10)["archived_by"] == AVERY

    after = week(avery)
    row = row_of(after, 10)
    assert (row["status"], row["taken_off"]) == ("snoozed", "archived")
    assert row_of(after, 14)["taken_off"] is None
    assert (after["done_count"], after["total"]) == (before["done_count"], before["total"]), \
        "an archive never moves N of 10 done or the total"

    r = bd_as_user(EMERY).post(url(10), json={"archived": False})
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["account"]["archived_at"], body["account"]["archived_by"], body["account"]["archive_reason"]) == \
        (None, None, None)
    assert body["account"]["cadence_from"] == "2026-11-04"
    assert (body["taken_off"], body["reopened"]) == (0, 1)
    assert task(bd_db, 302)["status"] == "open" and task(bd_db, 302)["closed_by_archive"] is False
    assert company(bd_db, 10)["cadence_from"].isoformat() == "2026-11-04", "the Central restore day"
    assert row_of(week(avery), 10)["taken_off"] is None


def test_archive_reaches_every_person_and_later_weeks_and_leaves_done_rows(bd_seeded, bd_as_user, bd_db, bd_today):
    """Next week's list exists (built Fri Nov 6). Archived on Saturday: the copy on next week's list comes
    off too; the done row 303 at Cedar Creek is another company and stays."""
    bd_today("2026-11-06")
    batch = weekly.build_batch(bd_db, AVERY, "2026-11-06")["batch"]["id"]
    copies = [r["id"] for r in bd_db.execute(
        "select t.id from bd.tasks t join bd.contacts c on c.id = t.contact_id where t.batch_id = %s"
        " and c.company_id = 16 and t.status = 'open'", (batch,)).fetchall()]
    assert copies, "Bluestem is picked on next week's list"
    bd_today("2026-11-07")
    assert bd_as_user(AVERY).post(url(16), json={}).status_code == 200
    for tid in copies:
        assert (task(bd_db, tid)["status"], task(bd_db, tid)["closed_by_archive"]) == ("snoozed", True)
    assert task(bd_db, 303)["status"] == "done"


def test_restoring_in_a_later_week_reopens_nothing_from_past_weeks(bd_seeded, bd_as_user, bd_db, bd_today):
    assert bd_as_user(AVERY).post(url(10), json={}).status_code == 200
    bd_today("2026-11-11")
    r = bd_as_user(AVERY).post(url(10), json={"archived": False})
    assert r.status_code == 200 and r.json()["reopened"] == 0
    assert task(bd_db, 302)["status"] == "snoozed"
    assert company(bd_db, 10)["cadence_from"].isoformat() == "2026-11-11"
    assert row_of(week(bd_as_user(AVERY)), 10)["taken_off"] == "archived", "last week's row still says why"


def test_archive_twice_and_restore_twice_change_nothing_more(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    assert avery.post(url(10), json={}).status_code == 200
    at = company(bd_db, 10)["archived_at"]
    r = avery.post(url(10), json={"reason": "again"})
    assert r.status_code == 200 and r.json()["taken_off"] == 0
    assert company(bd_db, 10)["archived_at"] == at and company(bd_db, 10)["archive_reason"] is None
    assert avery.post(url(10), json={"archived": False}).status_code == 200
    r = avery.post(url(10), json={"archived": False})
    assert r.status_code == 200 and r.json()["reopened"] == 0
    kinds = [e["kind"] for e in bd_db.execute("select kind from bd.events where kind like 'company_%%' order by id")]
    assert kinds == ["company_archived", "company_restored"]


def test_the_history_names_the_company_on_each_person(bd_seeded, bd_as_user, bd_db):
    assert bd_as_user(AVERY).post(url(16), json={"reason": "Closed for winter"}).status_code == 200
    assert bd_as_user(EMERY).post(url(16), json={"archived": False}).status_code == 200
    rows = bd_db.execute("select contact_id, kind, actor_id, detail from bd.events where kind in ('archived', 'restored')"
                         " order by id").fetchall()
    assert [(r["contact_id"], r["kind"], r["actor_id"], r["detail"]) for r in rows] == [
        (27, "archived", AVERY, "Archived Bluestem Logistics"), (28, "archived", AVERY, "Archived Bluestem Logistics"),
        (29, "archived", AVERY, "Archived Bluestem Logistics"),
        (27, "restored", EMERY, "Restored Bluestem Logistics"), (28, "restored", EMERY, "Restored Bluestem Logistics"),
        (29, "restored", EMERY, "Restored Bluestem Logistics")]
    audit = bd_db.execute("select kind, contact_id, data from bd.events where kind like 'company_%%' order by id").fetchall()
    assert [(a["kind"], a["contact_id"], a["data"]["company_id"], a["data"]["people"]) for a in audit] == [
        ("company_archived", None, 16, 3), ("company_restored", None, 16, 3)]
    assert audit[0]["data"]["reason"] == "Closed for winter"
    tl = bd_as_user(AVERY).get("/api/bd/contacts/27/interactions").json()
    words = [i["event"]["detail"] for i in tl["items"] if i.get("event") and i["event"]["action"] in ("archived", "restored")]
    assert sorted(words) == ["Archived Bluestem Logistics", "Restored Bluestem Logistics"]


# ── the rows while archived ──────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("button", ["done", "snooze", "reopen"])
def test_the_task_buttons_say_restore_first_and_change_nothing(bd_seeded, bd_as_user, bd_db, button):
    if button == "reopen":
        bd_as_user(AVERY).post("/api/bd/tasks/302/done", json={})
    assert bd_as_user(AVERY).post(url(10), json={}).status_code == 200
    before = task(bd_db, 302)
    body = {"return_week": "2_weeks"} if button == "snooze" else {}
    r = bd_as_user(AVERY).post("/api/bd/tasks/302/" + button, json=body)
    assert r.status_code == 409 and r.json()["message"] == RESTORE_PRAIRIE
    assert task(bd_db, 302) == before


# ── the Friday batch and Give me another ─────────────────────────────────────────────────────────
def test_a_friday_batch_neither_picks_nor_carries_an_archived_company(bd_seeded, bd_as_user, bd_db, bd_today):
    """Prairie Ridge (302 open) and Bluestem are archived: neither is carried nor picked on next week's list."""
    for cid in (10, 16):
        assert bd_as_user(AVERY).post(url(cid), json={}).status_code == 200
    bd_db.execute("update bd.tasks set status = 'open', closed_by_archive = false where id = 302")   # a stale open row
    bd_today("2026-11-06")
    batch = weekly.build_batch(bd_db, AVERY, "2026-11-06")["batch"]["id"]
    on = {r["company_id"] for r in bd_db.execute(
        "select c.company_id from bd.tasks t join bd.contacts c on c.id = t.contact_id where t.batch_id = %s",
        (batch,)).fetchall()}
    assert on and not on & {10, 16}
    assert task(bd_db, 302)["status"] == "snoozed", "carry-over's still-qualifies check reads the company's archive"


def test_give_me_another_never_adds_an_archived_company(bd_seeded, bd_as_user, bd_db):
    avery = bd_as_user(AVERY)
    for cid in (12, 16):              # Marisa's Cottonwood and Bluestem: Avery's others are on the list
        assert avery.post(url(cid), json={}).status_code == 200
    r = avery.post("/api/bd/week/ten-more", json={})
    assert r.status_code == 409, r.text
    assert r.json()["message"] == "Everyone on your list is already covered this week."


# ── the Archived tab, the other tabs and search ──────────────────────────────────────────────────
def test_the_archived_tab_lists_who_when_why_people_owner_and_tabs(bd_seeded, bd_as_user, bd_db):
    assert bd_as_user(AVERY).post(url(16), json={"reason": "Closed for winter"}).status_code == 200
    assert bd_as_user(EMERY).post(url(17), json={}).status_code == 200
    bd_db.execute("update bd.companies set archived_at = now(), merged_into = 10, merged_at = now() where id = 11")   # merged away
    for who in (AVERY, CASEY, DEVON):
        r = bd_as_user(who).get("/api/bd/contacts/accounts?category=archived")
        assert r.status_code == 200, r.text
    body = r.json()
    assert body["category"] == "archived" and body["total"] == 2
    items = {a["id"]: a for a in body["items"]}
    blue = items[16]
    assert (blue["name"], blue["category"], blue["people_count"], blue["archive_reason"], blue["tabs"]) == \
        ("Bluestem Logistics", "archived", 3, "Closed for winter", ["bd"])
    assert blue["archived_by"] == {"id": AVERY, "name": "Avery Quill"}
    assert blue["owner"] == {"id": AVERY, "name": "Avery Quill"} and blue["account_owner"] == blue["owner"], \
        "the owner is still worked out while archived"
    assert sorted(p["id"] for p in blue["people"]) == [27, 28, 29]
    assert blue["archived_at"].endswith("-06:00")
    kaw = items[17]
    assert (kaw["tabs"], kaw["archived_by"]["id"], kaw["archive_reason"], kaw["people_count"]) == \
        (["maintenance"], EMERY, None, 2)
    bd = bd_as_user(AVERY).get("/api/bd/contacts/accounts").json()
    mt = bd_as_user(AVERY).get("/api/bd/contacts/accounts?category=maintenance").json()
    assert not {11, 16} & {a["id"] for a in bd["items"]} and bd["total"] == 6, "8 accounts less the two archived"
    assert mt["items"] == [] and mt["total"] == 0


def test_the_category_check_names_the_archived_tab(bd_seeded, bd_as_user):
    r = bd_as_user(AVERY).get("/api/bd/contacts/accounts?category=asleep")
    assert r.status_code == 400 and r.json()["fields"] == {"category": "Use bd, maintenance, archived or done."}


def test_the_owner_of_an_archived_account_can_restore_it(bd_seeded, bd_as_user, bd_db):
    assert bd_as_user(EMERY).post(url(10), json={}).status_code == 200
    assert bd_as_user(BLAIR).post(url(10), json={"archived": False}).status_code == 403
    assert bd_as_user(AVERY).post(url(10), json={"archived": False}).status_code == 200


def test_search_finds_people_at_an_archived_company_on_the_archived_tab(bd_seeded, bd_as_user, bd_db):
    assert bd_as_user(AVERY).post(url(16), json={}).status_code == 200
    items = bd_as_user(AVERY).get("/api/bd/contacts/search?q=bluestem").json()["items"]
    assert [(i["tab"], i["account"]["id"], i["account_match"]) for i in items] == [("archived", 16, True)]
    items = bd_as_user(AVERY).get("/api/bd/contacts/search?q=lena").json()["items"]
    assert [(i["tab"], [p["id"] for p in i["people"]]) for i in items] == [("archived", [27])]


def test_the_contacts_list_reads_the_companys_archive(bd_seeded, bd_as_user, bd_db):
    assert bd_as_user(AVERY).post(url(16), json={}).status_code == 200
    c = bd_as_user(AVERY)
    got = c.get("/api/bd/contacts?archived=true").json()
    assert sorted(i["id"] for i in got["items"]) == [27, 28, 29]
    assert all(i["archived_at"] for i in got["items"])
    live = {i["id"] for i in c.get("/api/bd/contacts?limit=500").json()["items"]}
    assert not live & {27, 28, 29} and 21 in live


def test_the_contact_page_carries_the_accounts_archive(bd_seeded, bd_as_user, bd_db):
    c = bd_as_user(AVERY)
    acct = c.get("/api/bd/contacts/27").json()["account"]
    assert acct == {"id": 16, "name": "Bluestem Logistics", "owner": {"id": AVERY, "name": "Avery Quill"}, "people": 3,
                    "archived_at": None, "archived_by": None, "archive_reason": None}
    assert c.post(url(16), json={"reason": "Closed for winter"}).status_code == 200
    body = c.get("/api/bd/contacts/28").json()
    assert body["contact"]["archived_at"] == body["account"]["archived_at"] is not None
    assert (body["account"]["archived_by"], body["account"]["archive_reason"]) == \
        ({"id": AVERY, "name": "Avery Quill"}, "Closed for winter")


def test_the_per_person_archive_route_is_gone(bd_seeded, bd_as_user, bd_db):
    r = bd_as_user(AVERY).post("/api/bd/contacts/21/archive", json={"archived": True})
    assert r.status_code == 404
    assert company(bd_db, 10)["archived_at"] is None and task(bd_db, 302)["status"] == "open"


def test_me_says_who_may_archive(bd_seeded, bd_as_user):
    got = {who: bd_as_user(who).get("/api/bd/me").json()["can"]["archive_company"]
           for who in (AVERY, BLAIR, CASEY, DEVON, EMERY)}
    assert got == {AVERY: True, BLAIR: True, CASEY: False, DEVON: False, EMERY: True}
