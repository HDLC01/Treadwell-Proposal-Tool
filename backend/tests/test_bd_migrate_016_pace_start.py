"""Migration 016 (Pace counts from, #941) on a database that already holds people, the way it reaches
prod (by hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

016 is additive: one nullable date column on users, pace_start (the day that person's pace starts
counting; empty means January 1). Every person already there reads as before, with no date. All data is
made up (example.com addresses).
"""
from __future__ import annotations

import shutil

import psycopg
import pytest

import _bd_db

FILE = "016_pace_start.sql"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_app_login(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_016(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if not path.name.startswith("016_"):
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)


def _columns(conn):
    return [r[0] for r in conn.execute(
        "select column_name from information_schema.columns where table_schema = 'bd' and table_name = 'users'"
        " order by ordinal_position").fetchall()]


def test_016_adds_the_pace_start_and_keeps_every_person(fresh_db, tmp_path):
    _before_016(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        conn.execute("insert into bd.users (email, name, role) values"
                     " ('avery.quill@example.com', 'Avery Quill', 'salesperson'),"
                     " ('blair.fenn@example.com', 'Blair Fenn', 'salesperson')")
        before_cols = _columns(conn)
        users = conn.execute("select * from bd.users order by id").fetchall()
        assert "pace_start" not in before_cols
    assert _bd_db.migrate(fresh_db) == [FILE]
    with _bd_db.connect(fresh_db) as conn:
        assert _columns(conn) == before_cols + ["pace_start"]
        assert [tuple(r)[:-1] for r in conn.execute("select * from bd.users order by id").fetchall()] == \
            [tuple(r) for r in users]
        assert conn.execute("select count(*) from bd.users where pace_start is not null").fetchone()[0] == 0
        assert conn.execute("select data_type from information_schema.columns where table_schema = 'bd'"
                            " and table_name = 'users' and column_name = 'pace_start'").fetchone()[0] == "date"
    assert _bd_db.migrate(fresh_db) == []                  # applied once


def test_bd_app_reads_and_writes_the_date(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        uid = conn.execute("insert into bd.users (email, name, role) values"
                           " ('avery.quill@example.com', 'Avery Quill', 'salesperson') returning id").fetchone()[0]
    with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:
        app.execute("update bd.users set pace_start = '2026-12-07' where id = %s", (uid,))
        assert str(app.execute("select pace_start from bd.users where id = %s", (uid,)).fetchone()[0]) == "2026-12-07"
        app.execute("update bd.users set pace_start = null where id = %s", (uid,))
        assert app.execute("select pace_start from bd.users where id = %s", (uid,)).fetchone()[0] is None
