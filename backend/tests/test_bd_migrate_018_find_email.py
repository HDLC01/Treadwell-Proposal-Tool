"""Migration 018 (Find email, #998) on a database that already holds rows, the way it reaches prod (by
hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

018 is additive: two new tables, find_runs (one per press of Find email) and found_details (what a run
brought back). Nothing already there changes. bd_app gets both through grants.sql. All data is made up
(example.com addresses, 555-01xx phones).
"""
from __future__ import annotations

import shutil

import psycopg
import pytest

import _bd_db

FILE = "018_find_email.sql"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_app_login(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_018(url, tmp_path):
    """Every migration before 018 applied; returns a folder holding those and 018 (027 changes 018's tables
    and has its own test)."""
    older, upto = tmp_path / "older", tmp_path / "upto"
    older.mkdir()
    upto.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if path.name < "018_":
            shutil.copy(path, older / path.name)
        if path.name < "019_":
            shutil.copy(path, upto / path.name)
    _bd_db.migrate(url, directory=older)
    return upto


def _tables(conn):
    return [r[0] for r in conn.execute("select relname from pg_class where relnamespace = 'bd'::regnamespace"
                                       " and relkind = 'r' order by 1").fetchall()]


def _contact(conn):
    uid = conn.execute("insert into bd.users (email, name, role) values ('avery.quill@example.com', 'Avery Quill',"
                       " 'salesperson') returning id").fetchone()[0]
    co = conn.execute("insert into bd.companies (name, normalized_name) values ('Prairie Ridge Builders',"
                      " 'prairie ridge builders') returning id").fetchone()[0]
    cid = conn.execute("insert into bd.contacts (company_id, name, phone, owner_id) values (%s, 'Dana Whitlow',"
                       " '913-555-0101', %s) returning id", (co, uid)).fetchone()[0]
    return uid, cid


def test_018_adds_two_tables_and_keeps_every_row(fresh_db, tmp_path):
    upto = _before_018(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        _contact(conn)
        before = _tables(conn)
        contacts = conn.execute("select * from bd.contacts order by id").fetchall()
    assert _bd_db.migrate(fresh_db, directory=upto) == [FILE]
    with _bd_db.connect(fresh_db) as conn:
        assert _tables(conn) == sorted(before + ["find_runs", "found_details"])
        assert conn.execute("select * from bd.contacts order by id").fetchall() == contacts
    assert _bd_db.migrate(fresh_db, directory=upto) == []


def test_bd_app_reads_and_writes_both_tables_with_row_level_security(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        uid, cid = _contact(conn)
        for t in ("find_runs", "found_details"):
            assert conn.execute("select relrowsecurity from pg_class where oid = %s::regclass", ("bd." + t,)).fetchone()[0]
    with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:
        run = app.execute("insert into bd.find_runs (contact_id, started_by) values (%s, %s) returning id, state",
                          (cid, uid)).fetchone()
        assert run[1] == "queued"
        app.execute("insert into bd.found_details (contact_id, run_id, kind, value, source_url, found, reason)"
                    " values (%s, %s, 'email', 'dana.whitlow@prairieridge.example.com',"
                    " 'https://prairieridge.example.com/team', true, 'On the team page')", (cid, run[0]))
        app.execute("update bd.find_runs set state = 'done', finished_at = now() where id = %s", (run[0],))
        assert app.execute("select status from bd.found_details").fetchone()[0] == "shown"
        app.execute("delete from bd.found_details")
        app.execute("delete from bd.find_runs")


def test_one_open_run_per_contact(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        uid, cid = _contact(conn)
        first = conn.execute("insert into bd.find_runs (contact_id, started_by) values (%s, %s) returning id",
                             (cid, uid)).fetchone()[0]
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute("insert into bd.find_runs (contact_id, started_by) values (%s, %s)", (cid, uid))
        conn.execute("update bd.find_runs set state = 'failed', failure = 'The search took too long.',"
                     " finished_at = now() where id = %s", (first,))
        conn.execute("insert into bd.find_runs (contact_id, started_by) values (%s, %s)", (cid, uid))


@pytest.mark.parametrize("sets", [
    "state = 'failed', finished_at = now()",                                 # failed without a reason
    "state = 'done', finished_at = now(), failure = 'x'",                    # a reason on a run that worked
    "state = 'done'",                                                        # finished with no time
    "state = 'lost', finished_at = now()",                                   # not a state
], ids=["failed-no-reason", "done-with-reason", "done-no-time", "unknown-state"])
def test_a_run_says_how_it_ended(fresh_db, sets):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        uid, cid = _contact(conn)
        rid = conn.execute("insert into bd.find_runs (contact_id, started_by) values (%s, %s) returning id",
                           (cid, uid)).fetchone()[0]
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("update bd.find_runs set " + sets + " where id = %s", (rid,))


@pytest.mark.parametrize("cols,vals", [
    ("kind, value, source_url, found", "'fax', '913-555-0101', null, false"),                    # not a kind
    ("kind, value, source_url, found", "'email', 'd@x.example.com', null, true"),               # found, no page
    ("kind, value, source_url, found", "'email', 'd@x.example.com', 'javascript:alert(1)', true"),  # not http
    ("kind, value, source_url, found", "'profile', 'javascript:alert(1)', null, false"),         # a link that isn't
    ("kind, value, source_url, found, status", "'phone', '+19135550101', null, false, 'gone'"),  # not a status
], ids=["kind", "found-no-page", "source-not-http", "profile-not-http", "status"])
def test_a_found_detail_the_server_would_never_store_is_refused(fresh_db, cols, vals):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        uid, cid = _contact(conn)
        rid = conn.execute("insert into bd.find_runs (contact_id, started_by) values (%s, %s) returning id",
                           (cid, uid)).fetchone()[0]
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("insert into bd.found_details (contact_id, run_id, %s) values (%%s, %%s, %s)" % (cols, vals),
                         (cid, rid))


def test_a_contact_with_runs_is_not_deleted_behind_their_back(fresh_db):
    """No ON DELETE action: Delete for good erases the runs and found details itself, first."""
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        uid, cid = _contact(conn)
        conn.execute("insert into bd.find_runs (contact_id, started_by) values (%s, %s)", (cid, uid))
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            conn.execute("delete from bd.contacts where id = %s", (cid,))
