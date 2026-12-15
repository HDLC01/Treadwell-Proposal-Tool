"""Migration 022 (who pressed Done, #1011, spec #1009) on a database that already holds done rows, the
way it reaches prod (by hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

022 is additive: tasks gain one nullable column, done_by, the BD login who pressed Done. It references
users and is set null when that login is deleted. A row closed by a logged call before this ships keeps
done_by null: nobody can say who finished it, so the CRM does not guess. All data is made up
(example.com addresses).
"""
from __future__ import annotations

import shutil

import pytest

import _bd_db

FILE = "022_task_done_by.sql"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_bd_app(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_022(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if not path.name.startswith("022_"):
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)


def _columns(conn, table):
    return [r[0] for r in conn.execute(
        "select column_name from information_schema.columns where table_schema = 'bd' and table_name = %s"
        " order by ordinal_position", (table,)).fetchall()]


def _seed(conn):
    """Two people, one company, one Friday batch: a task done by a logged call, one open, one snoozed."""
    avery = conn.execute("insert into bd.users (email, name, role) values"
                         " ('avery.quill@example.com', 'Avery Quill', 'salesperson') returning id").fetchone()[0]
    co = conn.execute("insert into bd.companies (name, normalized_name) values ('Done By Test Co', 'done by test co')"
                      " returning id").fetchone()[0]
    people = [conn.execute("insert into bd.contacts (company_id, name, owner_id) values (%s, %s, %s) returning id",
                           (co, name, avery)).fetchone()[0] for name in ("Dana Test", "Rory Test", "Sam Test")]
    batch = conn.execute("insert into bd.task_batches (owner_id, week_start, kind) values (%s, '2026-12-14', 'friday')"
                         " returning id", (avery,)).fetchone()[0]
    for cid, status, done in zip(people, ("done", "open", "snoozed"), ("2026-12-15 16:00+00", None, None)):
        conn.execute("insert into bd.tasks (batch_id, contact_id, kind, status, done_at) values (%s, %s, 'new', %s, %s)",
                     (batch, cid, status, done))
    return avery, batch


def test_022_adds_done_by_empty_on_every_row_and_keeps_every_task(fresh_db, tmp_path):
    _before_022(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        _seed(conn)
        cols = _columns(conn, "tasks")
        before = conn.execute("select * from bd.tasks order by id").fetchall()
        assert "done_by" not in cols

    assert _bd_db.migrate(fresh_db) == [FILE]

    with _bd_db.connect(fresh_db) as conn:
        assert _columns(conn, "tasks") == cols + ["done_by"]
        after = conn.execute("select * from bd.tasks order by id").fetchall()
        assert [r[:len(cols)] for r in after] == before
        # A row closed by a logged call before this ships has no name: the CRM does not guess.
        assert conn.execute("select count(*) from bd.tasks where done_by is not null").fetchone()[0] == 0
        assert conn.execute("select data_type, is_nullable from information_schema.columns where table_schema = 'bd'"
                            " and table_name = 'tasks' and column_name = 'done_by'").fetchone() == ("bigint", "YES")
    assert _bd_db.migrate(fresh_db) == []                  # applied once


def test_done_by_references_users_and_is_set_null_when_the_user_is_deleted(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        avery, _ = _seed(conn)
        blair = conn.execute("insert into bd.users (email, name, role) values"
                             " ('blair.fenn@example.com', 'Blair Fenn', 'admin') returning id").fetchone()[0]
        conn.execute("update bd.tasks set done_by = %s where status = 'done'", (blair,))
        assert conn.execute("select count(*) from bd.tasks where done_by = %s", (blair,)).fetchone()[0] == 1
        rule = conn.execute(
            "select confdeltype, (select relname from pg_class where oid = confrelid) from pg_constraint"
            " where conrelid = 'bd.tasks'::regclass and contype = 'f'"
            " and conkey = array[(select attnum from pg_attribute where attrelid = 'bd.tasks'::regclass"
            "                    and attname = 'done_by')]::smallint[]").fetchone()
        assert rule == ("n", "users")                     # n = ON DELETE SET NULL
        conn.execute("delete from bd.users where id = %s", (blair,))
        row = conn.execute("select status, done_by, done_at from bd.tasks where status = 'done'").fetchone()
        assert row[0] == "done" and row[1] is None and row[2] is not None   # the Done stays; its name goes
    with _bd_db.connect(fresh_db) as conn:
        with pytest.raises(Exception):
            conn.execute("update bd.tasks set done_by = 999999 where status = 'done'")


def test_bd_app_writes_and_clears_done_by(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        avery, _ = _seed(conn)
    with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:
        app.execute("update bd.tasks set done_by = %s where status = 'open'", (avery,))
        assert app.execute("select count(*) from bd.tasks where done_by = %s", (avery,)).fetchone()[0] == 1
        app.execute("update bd.tasks set done_by = null")
        assert app.execute("select count(*) from bd.tasks where done_by is not null").fetchone()[0] == 0
