"""Migration 014 (Starred contacts, #861) on a database that already holds accounts, the way it reaches
prod (by hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

014 is additive: one nullable column on companies, starred_contact_id (the company's Starred contact, a
contact), null on every account already there. Every row reads as before. A contact erased for good
takes the star with them. All data is made up (example.com addresses).
"""
from __future__ import annotations

import shutil

import psycopg
import pytest

import _bd_db

FILE = "014_contact_stars.sql"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_bd_app(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_014(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if path.name < "014_":                  # only the older ones: later ones (026) build on 014
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)
    upto = tmp_path / "upto"                    # the older ones and 014, to apply 014 alone next
    shutil.copytree(older, upto)
    shutil.copy(_bd_db.BACKEND / "bd" / "migrations" / FILE, upto / FILE)
    return upto


def _columns(conn, table):
    return [r[0] for r in conn.execute(
        "select column_name from information_schema.columns where table_schema = 'bd' and table_name = %s"
        " order by ordinal_position", (table,)).fetchall()]


def _seed(conn):
    uid = conn.execute("insert into bd.users (email, name, role) values"
                       " ('avery.quill@example.com', 'Avery Quill', 'salesperson') returning id").fetchone()[0]
    people = []
    for k in range(2):
        co = conn.execute("insert into bd.companies (name, normalized_name) values (%s, %s) returning id",
                          ("Star Test Co %d" % k, "star test co %d" % k)).fetchone()[0]
        people.append(conn.execute("insert into bd.contacts (company_id, name, owner_id) values (%s, %s, %s)"
                                   " returning id", (co, "Dana Test %d" % k, uid)).fetchone()[0])
    return people


def test_014_adds_the_starred_contact_and_keeps_every_row(fresh_db, tmp_path):
    upto = _before_014(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        _seed(conn)
        before_cols = _columns(conn, "companies")
        companies = conn.execute("select * from bd.companies order by id").fetchall()
        view = conn.execute("select * from bd.contacts_summary order by id").fetchall()
        assert "starred_contact_id" not in before_cols

    assert _bd_db.migrate(fresh_db, directory=upto) == [FILE]

    with _bd_db.connect(fresh_db) as conn:
        assert _columns(conn, "companies") == before_cols + ["starred_contact_id"]
        assert [tuple(r)[:-1] for r in conn.execute("select * from bd.companies order by id").fetchall()] == \
            [tuple(r) for r in companies]
        assert conn.execute("select count(*) from bd.companies where starred_contact_id is not null").fetchone()[0] == 0
        assert [tuple(r) for r in conn.execute("select * from bd.contacts_summary order by id").fetchall()] == \
            [tuple(r) for r in view], "the view is untouched"
    assert _bd_db.migrate(fresh_db, directory=upto) == []  # applied once


def test_a_star_names_a_real_contact_and_goes_when_they_are_erased(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        dana, _ = _seed(conn)
        conn.execute("update bd.companies set starred_contact_id = %s where name = 'Star Test Co 0'", (dana,))
    with _bd_db.connect(fresh_db) as conn, pytest.raises(psycopg.errors.ForeignKeyViolation):
        conn.execute("update bd.companies set starred_contact_id = 99999 where name = 'Star Test Co 1'")
    with _bd_db.connect(fresh_db) as conn:
        conn.execute("delete from bd.contacts where id = %s", (dana,))
        assert conn.execute("select starred_contact_id from bd.companies where name = 'Star Test Co 0'").fetchone()[0] is None
