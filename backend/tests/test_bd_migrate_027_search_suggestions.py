"""Migration 027 (BD search suggestions, #1066, spec #1064) on a database that already holds rows, the way it
reaches prod (by hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

027 is additive: find_runs gains `automatic` (false for every run already there: a person pressed it), an automatic
run has no starter, at most one automatic run per contact may finish (failed ones are allowed beside it: settled
question 2; dropped by 034, #1105), and a found detail may now be 'filled' (the one the Nightly search put into the
contact's field). All data is made up (example.com addresses, 555-01xx phones).
"""
from __future__ import annotations

import shutil

import psycopg
import pytest

import _bd_db
from bd.ops import cutover

FILE = "027_search_suggestions.sql"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_app_login(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_027(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if path.name < "027_":                     # every migration before 027, none after it (#1069: 030)
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)


def _through_027(url, tmp_path):
    """Apply 027 and nothing after it (#1069: 030 adds a find_runs column of its own)."""
    through = tmp_path / "through"
    through.mkdir(exist_ok=True)
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if path.name < "028_":
            shutil.copy(path, through / path.name)
    return _bd_db.migrate(url, directory=through)


def _contact(conn, name="Dana Whitlow"):
    uid = conn.execute("insert into bd.users (email, name, role) values ('avery.quill@example.com', 'Avery Quill',"
                       " 'salesperson') on conflict (email) do update set name = excluded.name returning id").fetchone()[0]
    co = conn.execute("insert into bd.companies (name, normalized_name) values ('Prairie Ridge Builders',"
                      " 'prairie ridge builders') on conflict do nothing returning id").fetchone()
    co = co[0] if co else conn.execute("select id from bd.companies order by id limit 1").fetchone()[0]
    cid = conn.execute("insert into bd.contacts (company_id, name, phone, owner_id) values (%s, %s,"
                       " '913-555-0101', %s) returning id", (co, name, uid)).fetchone()[0]
    return uid, cid


def _run(conn, cid, started_by=None, automatic=True, state="done"):
    done = state in ("done", "failed")
    return conn.execute(
        "insert into bd.find_runs (contact_id, started_by, automatic, state, finished_at, failure)"
        " values (%s, %s, %s, %s, %s, %s) returning id",
        (cid, started_by, automatic, state, "2026-11-04 15:00:00+00" if done else None,
         "The search took too long." if state == "failed" else None)).fetchone()[0]


def test_027_adds_the_automatic_mark_false_on_every_run_and_keeps_every_row(fresh_db, tmp_path):
    _before_027(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        uid, cid = _contact(conn)
        rid = conn.execute("insert into bd.find_runs (contact_id, started_by, state, finished_at) values"
                           " (%s, %s, 'done', now()) returning id", (cid, uid)).fetchone()[0]
        conn.execute("insert into bd.found_details (contact_id, run_id, kind, value, found, status, status_by)"
                     " values (%s, %s, 'phone', '+19135550142', false, 'used', %s)", (cid, rid, uid))
        runs = conn.execute("select * from bd.find_runs order by id").fetchall()
        details = conn.execute("select * from bd.found_details order by id").fetchall()
    assert _through_027(fresh_db, tmp_path) == [FILE]
    with _bd_db.connect(fresh_db) as conn:
        after = conn.execute("select * from bd.find_runs order by id").fetchall()
        assert [tuple(r)[:-1] for r in after] == [tuple(r) for r in runs]
        assert [r[-1] for r in after] == [False]                  # a person pressed every run already there
        assert conn.execute("select * from bd.found_details order by id").fetchall() == details
        assert conn.execute("select data_type, is_nullable, column_default from information_schema.columns"
                            " where table_schema = 'bd' and table_name = 'find_runs'"
                            " and column_name = 'automatic'").fetchone() == ("boolean", "NO", "false")
    assert _through_027(fresh_db, tmp_path) == []                 # applied once


def test_a_found_detail_may_be_filled_by_search_and_nothing_else_new(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        _uid, cid = _contact(conn)
        rid = _run(conn, cid)
        conn.execute("insert into bd.found_details (contact_id, run_id, kind, value, found, status)"
                     " values (%s, %s, 'phone', '+19135550142', false, 'filled')", (cid, rid))
        for ok_status in ("shown", "used", "not_them"):
            conn.execute("update bd.found_details set status = %s", (ok_status,))
    with _bd_db.connect(fresh_db) as conn:
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("update bd.found_details set status = 'confirmed'")


def test_only_an_email_or_a_phone_may_be_filled_never_a_profile_link(fresh_db):
    """The Nightly search fills a field; a profile page is never put into one."""
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        _uid, cid = _contact(conn)
        rid = _run(conn, cid)
        conn.execute("insert into bd.found_details (contact_id, run_id, kind, value, found, status)"
                     " values (%s, %s, 'profile', 'https://example.com/in/rory', false, 'shown')", (cid, rid))
    with _bd_db.connect(fresh_db) as conn:
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("update bd.found_details set status = 'filled'")


def test_an_automatic_run_has_no_starter(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        uid, cid = _contact(conn)
        _run(conn, cid, started_by=uid, automatic=False)          # a person's run, as before
        _run(conn, cid, started_by=None, automatic=True)
    with _bd_db.connect(fresh_db) as conn:
        _uid, cid2 = _contact(conn, "Rory Sandell")
        with pytest.raises(psycopg.errors.CheckViolation):
            _run(conn, cid2, started_by=uid, automatic=True)


def test_one_finished_automatic_search_per_contact_failed_ones_do_not_count(fresh_db, tmp_path):
    """Settled question 2: a failed or stopped automatic run does not use up the contact's one search. The rule as
    027 made it: 034 (#1105) drops it, so a contact can be searched again after 90 days
    (test_bd_migrate_034_nightly_retry.py)."""
    _through_027(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        uid, cid = _contact(conn)
        _run(conn, cid, state="failed")
        _run(conn, cid, state="failed")
        _run(conn, cid, state="done")
        _run(conn, cid, started_by=uid, automatic=False)          # a person may still search by hand
    with _bd_db.connect(fresh_db) as conn:
        with pytest.raises(psycopg.errors.UniqueViolation):
            _run(conn, cid, state="done")
    with _bd_db.connect(fresh_db) as conn:
        assert conn.execute("select count(*) from bd.find_runs where contact_id = %s and automatic"
                            " and state = 'done'", (cid,)).fetchone()[0] == 1


def test_bd_app_writes_an_automatic_run_and_a_filled_detail(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        _uid, cid = _contact(conn)
    with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:
        rid = _run(app, cid)
        app.execute("insert into bd.found_details (contact_id, run_id, kind, value, found, status)"
                    " values (%s, %s, 'phone', '+19135550142', false, 'filled')", (cid, rid))
        assert app.execute("select automatic from bd.find_runs where id = %s", (rid,)).fetchone()[0] is True
        assert app.execute("select status from bd.found_details").fetchone()[0] == "filled"


def test_the_cut_over_copy_carries_the_automatic_mark():
    """find_runs is the tool's own table: the cut-over copies its columns as they are."""
    runs = next(t for t in cutover.MAP + cutover.TOOL_ONLY_TABLES if t.tool == "find_runs")
    assert ("automatic", cutover.BOOL) in runs.columns
