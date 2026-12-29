"""Migration 038 (Apollo's lookup table and found-detail columns, #1146, spec #1144) on a database that already
holds rows, the way it reaches prod (by hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

038 adds the columns found_details needs to tell Apollo results apart, find_runs.apollo_queued (with `wanted`
allowed to be empty on such a run), and three new tables: apollo_lookups (the credit count), apollo_state (the
one row the stops need) and apollo_catch_up (who is in the catch-up group). No row is changed or deleted. All
data is made up (example.com addresses, 555-01xx phones).
"""
from __future__ import annotations

import datetime as dt
import shutil

import psycopg
import pytest

import _bd_db
from bd.ops import cutover, fixture_seed

FILE = "038_apollo.sql"
NEW_TABLES = ("apollo_lookups", "apollo_state", "apollo_catch_up")
APOLLO_ONLY = {"apollo_person_id": "p-1", "email_status": "verified", "phone_type": "mobile",
               "do_not_call": True, "match_confidence": "high", "employer_name": "Acme Builders",
               "employer_domain": "example.com", "moved": True,
               "moved_dismissed_at": dt.datetime(2026, 12, 30, tzinfo=dt.timezone.utc)}


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_app_login(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_038(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if path.name != FILE:          # every other migration, a later one too
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)


def _contact(conn):
    uid = conn.execute("insert into bd.users (email, name, role) values ('avery.quill@example.com', 'Avery Quill',"
                       " 'salesperson') returning id").fetchone()[0]
    co = conn.execute("insert into bd.companies (name, normalized_name) values ('Prairie Ridge Builders',"
                      " 'prairie ridge builders') returning id").fetchone()[0]
    cid = conn.execute("insert into bd.contacts (company_id, name, phone, owner_id) values (%s, 'Dana Whitlow',"
                       " '913-555-0101', %s) returning id", (co, uid)).fetchone()[0]
    return uid, cid


def _insert(conn, table, **values):
    cols = ", ".join(values)
    marks = ", ".join(["%s"] * len(values))
    return conn.execute("insert into bd." + table + " (" + cols + ") values (" + marks + ") returning *",
                        tuple(values.values())).fetchone()


def _run(conn, cid, **extra):
    return _insert(conn, "find_runs", contact_id=cid, **extra)[0]


def _detail(conn, cid, run_id, **extra):
    values = {"contact_id": cid, "run_id": run_id, "kind": "phone", "value": "+19135550102", "found": False}
    values.update(extra)
    return _insert(conn, "found_details", **values)[0]


def _lookup(conn, cid, **extra):
    values = {"contact_id": cid, "night": dt.date(2026, 12, 30), "lookup_group": "this_week",
              "asked": ["email", "phone"], "credits_reserved": 9}
    values.update(extra)
    return conn.execute("insert into bd.apollo_lookups (" + ", ".join(values) + ") values ("
                        + ", ".join(["%s"] * len(values)) + ") returning id", tuple(values.values())).fetchone()[0]


def _columns(conn, table):
    return [r[0] for r in conn.execute("select column_name from information_schema.columns where table_schema = 'bd'"
                                       " and table_name = %s order by ordinal_position", (table,)).fetchall()]


# ── on a database that holds live rows ─────────────────────────────────────────────────────────
def test_038_keeps_every_row_rewrites_none_and_old_rows_read_claude(fresh_db, tmp_path):
    _before_038(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        uid, cid = _contact(conn)
        by_person = _run(conn, cid, started_by=uid, state="done", finished_at="2026-12-01")
        nightly = _run(conn, cid, automatic=True, wanted=["email", "phone"], state="done", finished_at="2026-12-02")
        _detail(conn, cid, by_person, status="used", status_by=uid)
        _detail(conn, cid, nightly, kind="email", value="dana@example.com", status="filled", found=True,
                source_url="https://example.com/team")
        runs = conn.execute("select * from bd.find_runs order by id").fetchall()
        details = conn.execute("select * from bd.found_details order by id").fetchall()
        run_cols, detail_cols = _columns(conn, "find_runs"), _columns(conn, "found_details")
        versions = conn.execute("select xmin::text from bd.find_runs union all"
                                " select xmin::text from bd.found_details").fetchall()
    assert _bd_db.migrate(fresh_db) == [FILE]
    with _bd_db.connect(fresh_db) as conn:
        assert conn.execute("select %s from bd.find_runs order by id" % ", ".join(run_cols)).fetchall() == runs
        assert conn.execute("select %s from bd.found_details order by id"
                            % ", ".join(detail_cols)).fetchall() == details
        assert conn.execute("select xmin::text from bd.find_runs union all"
                            " select xmin::text from bd.found_details").fetchall() == versions   # none rewritten
        assert conn.execute("select provider, do_not_call, moved, " + ", ".join(
            c for c in APOLLO_ONLY if c not in ("do_not_call", "moved")) + ", moved_dismissed_by"
            " from bd.found_details").fetchall() == [("claude", False, False) + (None,) * 8] * 2
        assert conn.execute("select apollo_queued from bd.find_runs").fetchall() == [(False,), (False,)]
        for table in NEW_TABLES:
            assert conn.execute("select count(*) from bd." + table).fetchone()[0] == 0
    assert _bd_db.migrate(fresh_db) == []                          # applied once


def test_038_run_again_by_hand_is_harmless(fresh_db):
    _bd_db.migrate(fresh_db)
    before = _bd_db.snapshot(fresh_db)
    sql = (_bd_db.BACKEND / "bd" / "migrations" / FILE).read_text(encoding="utf-8")
    with _bd_db.connect(fresh_db) as conn:
        with conn.transaction():
            conn.execute(sql)
    after = _bd_db.snapshot(fresh_db)
    assert after["columns"] == before["columns"]
    assert after["constraints"] == before["constraints"]
    assert after["indexes"] == before["indexes"]


# ── found_details ──────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("column", sorted(APOLLO_ONLY) + ["moved_dismissed_by"])
def test_an_apollo_only_column_stays_empty_on_a_claude_row(fresh_db, column):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        uid, cid = _contact(conn)
        rid = _run(conn, cid)
        value = uid if column == "moved_dismissed_by" else APOLLO_ONLY[column]
        with pytest.raises(psycopg.errors.CheckViolation):
            _detail(conn, cid, rid, **{column: value})


def test_an_apollo_row_holds_every_new_column(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        uid, cid = _contact(conn)
        rid = _run(conn, cid)
        _detail(conn, cid, rid, provider="apollo", moved_dismissed_by=uid,
                source_url="https://app.apollo.io/#/people/p-1", **APOLLO_ONLY)


@pytest.mark.parametrize("extra", [
    {"provider": "someone_else"},
    {"provider": "apollo", "moved": True, "status": "filled"},           # a moved value never fills
    {"provider": "apollo", "moved_dismissed_at": APOLLO_ONLY["moved_dismissed_at"]},  # Not right is for a moved row
    {"provider": "apollo", "source_url": "javascript:alert(1)"},         # the old check still holds
])
def test_found_details_refuses(fresh_db, extra):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        _uid, cid = _contact(conn)
        rid = _run(conn, cid)
        with pytest.raises(psycopg.errors.CheckViolation):
            _detail(conn, cid, rid, **extra)


# ── find_runs ──────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("automatic, apollo_queued, wanted, allowed", [
    (True, True, [], True),                # Apollo's order queued it: Claude may be asked for nothing
    (True, True, ["email"], True),
    (True, True, None, False),             # null means "ask for every empty field" (034): say [] for nothing
    (True, False, [], False),              # the Nightly search's own run still names a field
    (True, True, ["fax"], False),
    (False, True, None, False),            # only an automatic run is queued by Apollo's order
])
def test_only_a_run_apollo_queued_may_want_nothing(fresh_db, automatic, apollo_queued, wanted, allowed):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        uid, cid = _contact(conn)
        extra = {"automatic": automatic, "apollo_queued": apollo_queued, "wanted": wanted,
                 "started_by": None if automatic else uid}
        if allowed:
            _run(conn, cid, **extra)
        else:
            with pytest.raises(psycopg.errors.CheckViolation):
                _run(conn, cid, **extra)


# ── the new tables ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("extra", [
    {"lookup_group": "someone"},
    {"asked": []},
    {"asked": ["profile"]},
    {"came_back": ["a_fax"]},
    {"credits_reserved": -1},
    {"credits_charged": -1},
    {"request_state": "lost"},
    {"request_state": "on_its_way"},       # a phone on its way has a request id and a give-up time
])
def test_apollo_lookups_refuses(fresh_db, extra):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        _uid, cid = _contact(conn)
        with pytest.raises(psycopg.errors.CheckViolation):
            _lookup(conn, cid, **extra)


@pytest.mark.parametrize("group", ["this_week", "catch_up", "everyone_else", "trial", "copied_from_trial"])
def test_apollo_lookups_takes_every_group_and_outcome(fresh_db, group):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        _uid, cid = _contact(conn)
        _lookup(conn, cid, lookup_group=group, credits_charged=9, apollo_person_id="p-1", came_back=[
            "verified_email", "guessed_email", "mobile", "company_line", "do_not_call", "may_have_moved",
            "low_confidence", "phone_on_its_way", "nothing_found"])
        _lookup(conn, cid, lookup_group=group, request_id="req-1", request_state="on_its_way",
                give_up_at="2026-12-31T09:00:00+00:00")


def test_apollo_state_is_one_row(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        conn.execute("insert into bd.apollo_state (stopped_until, stop_reason, catch_up_fixed_at)"
                     " values (now(), 'credits_gone', now())")
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute("insert into bd.apollo_state default values")
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("insert into bd.apollo_state (id) values (2)")
        with pytest.raises(psycopg.errors.CheckViolation):        # a stop says why
            conn.execute("update bd.apollo_state set stop_reason = null")


def test_a_contact_is_in_the_catch_up_group_once(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        _uid, cid = _contact(conn)
        conn.execute("insert into bd.apollo_catch_up (contact_id) values (%s)", (cid,))
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute("insert into bd.apollo_catch_up (contact_id) values (%s)", (cid,))


def test_delete_for_good_keeps_the_spend_and_drops_the_catch_up_place(fresh_db):
    """contacts_service.erase_contact deletes found details, runs, then the contact: a lookup must not block
    it, and its credits stay counted."""
    from bd import contacts_service

    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        _uid, cid = _contact(conn)
        rid = _run(conn, cid)
        did = _detail(conn, cid, rid, provider="apollo")
        _lookup(conn, cid, phone_detail_id=did, email_detail_id=did, credits_charged=9)
        conn.execute("insert into bd.apollo_catch_up (contact_id) values (%s)", (cid,))
    with psycopg.connect(_bd_db.app_login_url(fresh_db), row_factory=psycopg.rows.dict_row) as app:
        contacts_service.erase_contact(app, cid)
    with _bd_db.connect(fresh_db) as conn:
        assert conn.execute("select contact_id, email_detail_id, phone_detail_id, credits_charged"
                            " from bd.apollo_lookups").fetchall() == [(None, None, None, 9)]
        assert conn.execute("select count(*) from bd.apollo_catch_up").fetchone()[0] == 0


def test_the_spend_and_wait_indexes_are_there(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        names = {r[0] for r in conn.execute("select indexname from pg_indexes where schemaname = 'bd'"
                                            " and tablename = 'apollo_lookups'").fetchall()}
    assert {"apollo_lookups_night_idx", "apollo_lookups_contact_idx"} <= names


def test_bd_app_reads_and_writes_the_new_tables(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        _uid, cid = _contact(conn)
    with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:
        lid = _lookup(app, cid)
        app.execute("update bd.apollo_lookups set credits_charged = 1 where id = %s", (lid,))
        app.execute("insert into bd.apollo_state default values")
        app.execute("update bd.apollo_state set catch_up_fixed_at = now()")
        app.execute("insert into bd.apollo_catch_up (contact_id) values (%s)", (cid,))
        app.execute("update bd.apollo_catch_up set looked_up_at = now()")
        for table in NEW_TABLES:
            assert app.execute("select count(*) from bd." + table).fetchone()[0] == 1
            app.execute("delete from bd." + table)


# ── the tools that list BD's tables ────────────────────────────────────────────────────────────
def test_the_cut_over_and_the_fixture_seed_know_the_new_tables_and_columns(fresh_db):
    """The cut-over's preflight compares its map with schema bd column by column, and the fixture seed empties
    every table it lists."""
    _bd_db.migrate(fresh_db)
    listed = {t.tool: [c for c, _ in t.columns] for t in cutover.TOOL_ONLY_TABLES}
    with _bd_db.connect(fresh_db) as conn:
        for table in NEW_TABLES + ("find_runs", "found_details"):
            assert sorted(listed[table]) == sorted(_columns(conn, table)), table
    for table in NEW_TABLES:
        assert table in fixture_seed.APP_TABLES
