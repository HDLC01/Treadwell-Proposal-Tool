"""Migration 030 (the Nightly search, #1069, spec #1064) on a database that already holds rows, the way it
reaches prod (by hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

030 is additive: find_runs gains `pressed_at` (null for every run already there), the moment a person pressed
Find email while an automatic run was open on the contact (settled question 4: that run keeps no starter, its
results stay as found details, and nothing is filled), only ever on an automatic run; and an index for the
night's count of automatic runs. All data is made up (example.com addresses, 555-01xx phones).
"""
from __future__ import annotations

import shutil

import psycopg
import pytest

import _bd_db
from bd.ops import cutover

FILE = "030_nightly_search.sql"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_app_login(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_030(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if not path.name.startswith("030_"):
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


def test_030_adds_pressed_at_null_on_every_run_and_keeps_every_row(fresh_db, tmp_path):
    _before_030(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        uid, cid = _contact(conn)
        conn.execute("insert into bd.find_runs (contact_id, started_by, state, finished_at) values"
                     " (%s, %s, 'done', now())", (cid, uid))
        conn.execute("insert into bd.find_runs (contact_id, automatic, state) values (%s, true, 'queued')", (cid,))
        runs = conn.execute("select * from bd.find_runs order by id").fetchall()
    assert _bd_db.migrate(fresh_db) == [FILE]
    with _bd_db.connect(fresh_db) as conn:
        after = conn.execute("select * from bd.find_runs order by id").fetchall()
        assert [tuple(r)[:-1] for r in after] == [tuple(r) for r in runs]
        assert [r[-1] for r in after] == [None, None]
        assert conn.execute("select data_type, is_nullable from information_schema.columns"
                            " where table_schema = 'bd' and table_name = 'find_runs'"
                            " and column_name = 'pressed_at'").fetchone() == ("timestamp with time zone", "YES")
    assert _bd_db.migrate(fresh_db) == []                         # applied once


def test_only_an_automatic_run_can_be_pressed_on(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        uid, cid = _contact(conn)
        conn.execute("insert into bd.find_runs (contact_id, automatic, state, pressed_at)"
                     " values (%s, true, 'queued', now())", (cid,))
    with _bd_db.connect(fresh_db) as conn:
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("insert into bd.find_runs (contact_id, started_by, state, pressed_at, finished_at)"
                         " values (%s, %s, 'done', now(), now())", (cid, uid))


def test_bd_app_marks_a_press_on_an_automatic_run(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        _uid, cid = _contact(conn)
    with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:
        rid = app.execute("insert into bd.find_runs (contact_id, automatic) values (%s, true) returning id",
                          (cid,)).fetchone()[0]
        app.execute("update bd.find_runs set pressed_at = now() where id = %s", (rid,))
        assert app.execute("select pressed_at is not null from bd.find_runs").fetchone()[0] is True


def test_the_cut_over_copy_carries_pressed_at():
    """find_runs is the tool's own table: the cut-over copies its columns as they are."""
    runs = next(t for t in cutover.MAP + cutover.TOOL_ONLY_TABLES if t.tool == "find_runs")
    assert ("pressed_at", cutover.TS) in runs.columns
