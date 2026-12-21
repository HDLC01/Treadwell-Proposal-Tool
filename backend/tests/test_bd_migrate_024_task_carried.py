"""Migration 024 (carry-over, #1012, spec #1009 A2) on a database that already holds open, done and
snoozed rows, the way it reaches prod (by hand, with bd.migrate) and staging (the regenerated
schema_pg.sql).

024 is additive: the task status check gains `carried` (open, done, snoozed, carried), and tasks gain
one nullable column, carried_from_task_id, the task a carried-over copy was made from. It references
tasks and is set null when that task is deleted. Every row already there keeps its values, and nothing
is carried by the migration itself: the Friday batch carries. All data is made up (example.com
addresses).
"""
from __future__ import annotations

import shutil

import pytest

import _bd_db

FILE = "024_task_carried.sql"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_bd_app(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_024(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if not path.name.startswith("024_"):
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)


def _columns(conn, table):
    return [r[0] for r in conn.execute(
        "select column_name from information_schema.columns where table_schema = 'bd' and table_name = %s"
        " order by ordinal_position", (table,)).fetchall()]


def _seed(conn):
    """Three people, one company, one Friday batch: a task done, one open, one snoozed."""
    avery = conn.execute("insert into bd.users (email, name, role) values"
                         " ('avery.quill@example.com', 'Avery Quill', 'salesperson') returning id").fetchone()[0]
    co = conn.execute("insert into bd.companies (name, normalized_name) values ('Carry Test Co', 'carry test co')"
                      " returning id").fetchone()[0]
    people = [conn.execute("insert into bd.contacts (company_id, name, owner_id) values (%s, %s, %s) returning id",
                           (co, name, avery)).fetchone()[0] for name in ("Dana Test", "Rory Test", "Sam Test")]
    batch = conn.execute("insert into bd.task_batches (owner_id, week_start, kind) values (%s, '2026-12-14', 'friday')"
                         " returning id", (avery,)).fetchone()[0]
    for cid, status, done in zip(people, ("done", "open", "snoozed"), ("2026-12-15 16:00+00", None, None)):
        conn.execute("insert into bd.tasks (batch_id, contact_id, kind, status, done_at) values (%s, %s, 'new', %s, %s)",
                     (batch, cid, status, done))
    return avery, people, batch


def test_024_adds_carried_from_task_id_and_keeps_every_task(fresh_db, tmp_path):
    _before_024(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        _seed(conn)
        cols = _columns(conn, "tasks")
        before = conn.execute("select * from bd.tasks order by id").fetchall()
        assert "carried_from_task_id" not in cols
        with pytest.raises(Exception):          # before 024 a task cannot be carried
            conn.execute("update bd.tasks set status = 'carried' where status = 'open'")

    assert _bd_db.migrate(fresh_db) == [FILE]

    with _bd_db.connect(fresh_db) as conn:
        assert _columns(conn, "tasks") == cols + ["carried_from_task_id"]
        after = conn.execute("select * from bd.tasks order by id").fetchall()
        assert [r[:len(cols)] for r in after] == before
        # Nothing is carried by the migration: the Friday batch carries.
        assert conn.execute("select count(*) from bd.tasks where status = 'carried'"
                            " or carried_from_task_id is not null").fetchone()[0] == 0
        assert conn.execute("select data_type, is_nullable from information_schema.columns where table_schema = 'bd'"
                            " and table_name = 'tasks' and column_name = 'carried_from_task_id'").fetchone() == (
            "bigint", "YES")
    assert _bd_db.migrate(fresh_db) == []                  # applied once


def test_the_status_check_is_open_done_snoozed_carried(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        _seed(conn)
        conn.execute("update bd.tasks set status = 'carried' where status = 'open'")
        assert conn.execute("select count(*) from bd.tasks where status = 'carried'").fetchone()[0] == 1
        check = conn.execute("select pg_get_constraintdef(oid) from pg_constraint"
                             " where conrelid = 'bd.tasks'::regclass and conname = 'tasks_status_check'").fetchone()[0]
        for word in ("open", "done", "snoozed", "carried"):
            assert "'%s'" % word in check
    with _bd_db.connect(fresh_db) as conn:
        with pytest.raises(Exception):
            conn.execute("update bd.tasks set status = 'moved'")


def test_carried_from_task_id_references_tasks_and_is_set_null_when_that_task_goes(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        avery, people, batch = _seed(conn)
        old = conn.execute("select id from bd.tasks where status = 'open'").fetchone()[0]
        conn.execute("update bd.tasks set status = 'carried' where id = %s", (old,))
        nxt = conn.execute("insert into bd.task_batches (owner_id, week_start, kind) values (%s, '2026-12-21', 'friday')"
                           " returning id", (avery,)).fetchone()[0]
        copy = conn.execute("insert into bd.tasks (batch_id, contact_id, kind, carried_from_task_id)"
                            " values (%s, %s, 'new', %s) returning id", (nxt, people[1], old)).fetchone()[0]
        rule = conn.execute(
            "select confdeltype, (select relname from pg_class where oid = confrelid) from pg_constraint"
            " where conrelid = 'bd.tasks'::regclass and contype = 'f'"
            " and conkey = array[(select attnum from pg_attribute where attrelid = 'bd.tasks'::regclass"
            "                    and attname = 'carried_from_task_id')]::smallint[]").fetchone()
        assert rule == ("n", "tasks")                     # n = ON DELETE SET NULL
        assert conn.execute("select indexdef from pg_indexes where schemaname = 'bd'"
                            " and indexname = 'tasks_carried_from_idx'").fetchone() is not None
        conn.execute("delete from bd.task_batches where id = %s", (batch,))      # the old week goes
        row = conn.execute("select status, carried_from_task_id from bd.tasks where id = %s", (copy,)).fetchone()
        assert row == ("open", None)                      # the copy stays; its link goes
    with _bd_db.connect(fresh_db) as conn:
        with pytest.raises(Exception):
            conn.execute("update bd.tasks set carried_from_task_id = 999999")


def test_bd_app_carries_and_links_a_copy(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        avery, people, batch = _seed(conn)
        nxt = conn.execute("insert into bd.task_batches (owner_id, week_start, kind) values (%s, '2026-12-21', 'friday')"
                           " returning id", (avery,)).fetchone()[0]
    with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:
        old = app.execute("update bd.tasks set status = 'carried' where status = 'open' returning id").fetchone()[0]
        app.execute("insert into bd.tasks (batch_id, contact_id, kind, carried_from_task_id) values (%s, %s, 'new', %s)",
                    (nxt, people[1], old))
        assert app.execute("select count(*) from bd.tasks where carried_from_task_id = %s", (old,)).fetchone()[0] == 1
