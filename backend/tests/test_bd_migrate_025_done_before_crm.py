"""Migration 025 (Done before the CRM, #1014, spec #1009 P7) on a database that already holds people, the
way it reaches prod (by hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

025 is additive: users gain done_before_crm, a whole number a BD admin sets on BD Admin (the companies a
person finished before they used the CRM; RJ's is 20). Not null, default 0, never below 0. Every person
already there reads 0, so nobody's pace moves until an admin sets a number. All data is made up
(example.com addresses).
"""
from __future__ import annotations

import shutil

import psycopg
import pytest

import _bd_db
from bd.ops import cutover

FILE = "025_done_before_crm.sql"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_app_login(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_025(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if not path.name.startswith("025_"):
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)


def _columns(conn):
    return [r[0] for r in conn.execute(
        "select column_name from information_schema.columns where table_schema = 'bd' and table_name = 'users'"
        " order by ordinal_position").fetchall()]


def test_025_adds_done_before_crm_at_0_and_keeps_every_person(fresh_db, tmp_path):
    _before_025(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        conn.execute("insert into bd.users (email, name, role, pace_start) values"
                     " ('avery.quill@example.com', 'Avery Quill', 'salesperson', '2026-11-23'),"
                     " ('blair.fenn@example.com', 'Blair Fenn', 'manager', null)")
        before_cols = _columns(conn)
        users = conn.execute("select * from bd.users order by id").fetchall()
        assert "done_before_crm" not in before_cols
    assert _bd_db.migrate(fresh_db) == [FILE]
    with _bd_db.connect(fresh_db) as conn:
        assert _columns(conn) == before_cols + ["done_before_crm"]
        after = conn.execute("select * from bd.users order by id").fetchall()
        assert [tuple(r)[:-1] for r in after] == [tuple(r) for r in users]
        assert [r[-1] for r in after] == [0, 0]                  # everyone already there reads 0
        assert conn.execute("select data_type, is_nullable, column_default from information_schema.columns"
                            " where table_schema = 'bd' and table_name = 'users'"
                            " and column_name = 'done_before_crm'").fetchone() == ("integer", "NO", "0")
    assert _bd_db.migrate(fresh_db) == []                  # applied once


def test_a_new_person_gets_0_and_a_number_below_0_is_refused(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        uid = conn.execute("insert into bd.users (email, name, role) values"
                           " ('avery.quill@example.com', 'Avery Quill', 'salesperson') returning id").fetchone()[0]
        assert conn.execute("select done_before_crm from bd.users where id = %s", (uid,)).fetchone()[0] == 0
        check = conn.execute("select pg_get_constraintdef(oid) from pg_constraint where conrelid = 'bd.users'::regclass"
                             " and conname = 'users_done_before_crm_check'").fetchone()[0]
        assert "done_before_crm >= 0" in check
    for bad in (-1, None):
        with _bd_db.connect(fresh_db) as conn:
            with pytest.raises((psycopg.errors.CheckViolation, psycopg.errors.NotNullViolation)):
                conn.execute("update bd.users set done_before_crm = %s where id = %s", (bad, uid))
    with _bd_db.connect(fresh_db) as conn:
        assert conn.execute("select done_before_crm from bd.users where id = %s", (uid,)).fetchone()[0] == 0


def test_bd_app_reads_and_writes_the_number(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        uid = conn.execute("insert into bd.users (email, name, role) values"
                           " ('avery.quill@example.com', 'Avery Quill', 'salesperson') returning id").fetchone()[0]
    with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:
        app.execute("update bd.users set done_before_crm = 20 where id = %s", (uid,))
        assert app.execute("select done_before_crm from bd.users where id = %s", (uid,)).fetchone()[0] == 20
        app.execute("update bd.users set done_before_crm = 0 where id = %s", (uid,))
        assert app.execute("select done_before_crm from bd.users where id = %s", (uid,)).fetchone()[0] == 0


def test_the_cut_over_copy_knows_the_column_is_the_tools_alone():
    """The old BD never had it, so the cut-over leaves it at its default, as it does pace_start."""
    users = next(t for t in cutover.MAP if t.tool == "users")
    assert ("done_before_crm", cutover.INT) in users.tool_only
    assert "done_before_crm" not in dict(users.columns)
