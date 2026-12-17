"""Migration 011 (the Start week, #866) on a database that already holds Maintenance accounts, the way
it reaches prod (by hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

011 is additive: one nullable column, companies.start_week (a Monday or null), null on every account
already there, and contacts_summary re-created with `create or replace` (same columns, same places,
one more at the end). With no start week anywhere, every row of every table and every existing column
of the view reads exactly as before. All data is made up (example.com addresses).
"""
from __future__ import annotations

import shutil

import psycopg
import pytest

import _bd_db

FILE = "011_start_week.sql"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_bd_app(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_011(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if path.name < "011_":                  # only the older ones: later ones (026) build on 011
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)
    upto = tmp_path / "upto"                    # the older ones and 011, to apply 011 alone next
    shutil.copytree(older, upto)
    shutil.copy(_bd_db.BACKEND / "bd" / "migrations" / FILE, upto / FILE)
    return upto


def _accounts(conn):
    """A due maintenance account, a not-yet-due one and a BD one, with their history."""
    uid = conn.execute("insert into bd.users (email, name, role) values"
                       " ('avery.quill@example.com', 'Avery Quill', 'salesperson') returning id").fetchone()[0]
    for k, (cat, day) in enumerate((("maintenance", None), ("maintenance", "2026-10-01"), ("bd", "2026-06-01"))):
        co = conn.execute("insert into bd.companies (name, normalized_name) values (%s, %s) returning id",
                          ("Migrate Test Co %d" % k, "migrate test co %d" % k)).fetchone()[0]
        cid = conn.execute("insert into bd.contacts (company_id, name, category, owner_id) values (%s, %s, %s, %s)"
                           " returning id", (co, "Dana Test %d" % k, cat, uid)).fetchone()[0]
        if day:
            conn.execute("insert into bd.interactions (contact_id, kind, outcome, occurred_at, user_id)"
                         " values (%s, 'call', 'answered', %s, %s)", (cid, day + "T16:00:00Z", uid))


def _view(conn):
    return conn.execute("select * from bd.contacts_summary order by id").fetchall()


def _columns(conn, table):
    return [r[0] for r in conn.execute(
        "select column_name from information_schema.columns where table_schema = 'bd' and table_name = %s"
        " order by ordinal_position", (table,)).fetchall()]


def test_011_adds_the_start_week_and_keeps_every_row_and_answer(fresh_db, tmp_path):
    upto = _before_011(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        conn.execute("set bd.today = '2026-11-04'")
        _accounts(conn)
        companies = conn.execute("select * from bd.companies order by id").fetchall()
        view = _view(conn)
        view_cols = _columns(conn, "contacts_summary")
        assert "start_week" not in _columns(conn, "companies")
        due = [(r[view_cols.index("maintenance_due")], r[view_cols.index("maintenance_due_date")]) for r in view]

    assert _bd_db.migrate(fresh_db, directory=upto) == [FILE]

    with _bd_db.connect(fresh_db) as conn:
        conn.execute("set bd.today = '2026-11-04'")
        assert _columns(conn, "companies")[-1] == "start_week"
        assert [tuple(r)[:-1] for r in conn.execute("select * from bd.companies order by id").fetchall()] == \
            [tuple(r) for r in companies]
        assert conn.execute("select count(*) from bd.companies where start_week is not null").fetchone()[0] == 0
        assert _columns(conn, "contacts_summary") == view_cols + ["start_week"], "same columns, one more at the end"
        assert [tuple(r)[:-1] for r in _view(conn)] == [tuple(r) for r in view], "every answer reads as before"
        assert due == [(True, None), (False, view[1][view_cols.index("maintenance_due_date")]), (False, None)]
    assert _bd_db.migrate(fresh_db, directory=upto) == []  # applied once


def test_the_start_week_must_be_a_monday(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        conn.execute("insert into bd.companies (name, normalized_name, start_week) values"
                     " ('Monday Test Co', 'monday test co', '2026-12-07')")
    with _bd_db.connect(fresh_db) as conn, pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("insert into bd.companies (name, normalized_name, start_week) values"
                     " ('Tuesday Test Co', 'tuesday test co', '2026-12-08')")
