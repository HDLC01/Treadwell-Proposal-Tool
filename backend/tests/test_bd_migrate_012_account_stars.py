"""Migration 012 (Starred accounts, #860) on a database that already holds accounts, the way it reaches
prod (by hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

012 is additive: two nullable columns on companies, starred_by (the salesperson whose star it is, a
user) and starred_at (when), null on every account already there, both set or both null, and a partial
index for the Friday build's read of one salesperson's stars. Every row reads as before. All data is
made up (example.com addresses).
"""
from __future__ import annotations

import shutil

import psycopg
import pytest

import _bd_db

FILE = "012_account_stars.sql"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_bd_app(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_012(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if not path.name.startswith("012_"):
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)


def _columns(conn, table):
    return [r[0] for r in conn.execute(
        "select column_name from information_schema.columns where table_schema = 'bd' and table_name = %s"
        " order by ordinal_position", (table,)).fetchall()]


def _seed(conn):
    uid = conn.execute("insert into bd.users (email, name, role) values"
                       " ('avery.quill@example.com', 'Avery Quill', 'salesperson') returning id").fetchone()[0]
    for k in range(3):
        co = conn.execute("insert into bd.companies (name, normalized_name) values (%s, %s) returning id",
                          ("Star Test Co %d" % k, "star test co %d" % k)).fetchone()[0]
        conn.execute("insert into bd.contacts (company_id, name, owner_id) values (%s, %s, %s)",
                     (co, "Dana Test %d" % k, uid))
    return uid


def test_012_adds_the_star_and_keeps_every_row(fresh_db, tmp_path):
    _before_012(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        _seed(conn)
        before_cols = _columns(conn, "companies")
        companies = conn.execute("select * from bd.companies order by id").fetchall()
        view = conn.execute("select * from bd.contacts_summary order by id").fetchall()
        assert "starred_by" not in before_cols

    assert _bd_db.migrate(fresh_db) == [FILE]

    with _bd_db.connect(fresh_db) as conn:
        assert _columns(conn, "companies") == before_cols + ["starred_by", "starred_at"]
        assert [tuple(r)[:-2] for r in conn.execute("select * from bd.companies order by id").fetchall()] == \
            [tuple(r) for r in companies]
        assert conn.execute("select count(*) from bd.companies where starred_by is not null"
                            " or starred_at is not null").fetchone()[0] == 0
        assert [tuple(r) for r in conn.execute("select * from bd.contacts_summary order by id").fetchall()] == \
            [tuple(r) for r in view], "the view is untouched"
        assert conn.execute("select count(*) from pg_indexes where schemaname = 'bd'"
                            " and indexname = 'companies_starred_by_idx'").fetchone()[0] == 1
    assert _bd_db.migrate(fresh_db) == []                  # applied once


def test_a_star_names_a_real_user_and_carries_its_time(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        uid = _seed(conn)
        conn.execute("update bd.companies set starred_by = %s, starred_at = now() where name = 'Star Test Co 0'", (uid,))
    with _bd_db.connect(fresh_db) as conn, pytest.raises(psycopg.errors.ForeignKeyViolation):
        conn.execute("update bd.companies set starred_by = 99999, starred_at = now() where name = 'Star Test Co 1'")
    with _bd_db.connect(fresh_db) as conn, pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("update bd.companies set starred_by = (select id from bd.users limit 1)"
                     " where name = 'Star Test Co 2'")
