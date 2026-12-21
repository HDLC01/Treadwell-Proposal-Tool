"""Migration 033 (Custom cadence, #1107, spec #1106) on a database that already holds rows, the way it reaches
prod (by hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

033 is additive: one new table, return_weeks (one return week per company and list owner), and two task
columns with a default of false, custom_cadence (taken off with Custom cadence) and return_row (a return
week's guaranteed row). Every row already there is kept as it was, and its tasks read false in both. bd_app
gets the new table through grants.sql. All data is made up (example.com addresses).
"""
from __future__ import annotations

import shutil

import psycopg
import pytest

import _bd_db

FILE = "033_custom_cadence.sql"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_app_login(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_033(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if not path.name.startswith("033_"):
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)


def _people(conn):
    """Avery (salesperson), Prairie Ridge Builders, Dana there, and a Friday batch with Dana's row snoozed the
    old way (Not this week). Returns (avery, company, dana, task)."""
    avery = conn.execute("insert into bd.users (email, name, role) values ('avery.quill@example.com', 'Avery Quill',"
                         " 'salesperson') returning id").fetchone()[0]
    co = conn.execute("insert into bd.companies (name, normalized_name) values ('Prairie Ridge Builders',"
                      " 'prairie ridge builders') returning id").fetchone()[0]
    dana = conn.execute("insert into bd.contacts (company_id, name, email, owner_id) values (%s, 'Dana Whitlow',"
                        " 'dana.whitlow@prairieridge.example.com', %s) returning id", (co, avery)).fetchone()[0]
    batch = conn.execute("insert into bd.task_batches (owner_id, week_start, kind) values (%s, '2026-11-02', 'friday')"
                         " returning id", (avery,)).fetchone()[0]
    task = conn.execute("insert into bd.tasks (batch_id, contact_id, kind, reason, reasons, score, status,"
                        " snoozed_until, snooze_reason) values (%s, %s, 'new', 'Never contacted.', '{Never contacted}',"
                        " 40, 'snoozed', '2026-11-09', 'On vacation') returning id", (batch, dana)).fetchone()[0]
    return avery, co, dana, task


def _return_week(conn, co, avery, **kw):
    cols = {"company_id": co, "owner_id": avery, "week_start": "2026-11-16"}
    cols.update(kw)
    conn.execute("insert into bd.return_weeks (" + ", ".join(cols) + ") values ("
                 + ", ".join(["%s"] * len(cols)) + ")", list(cols.values()))


def test_033_adds_the_table_and_the_marks_and_keeps_every_row(fresh_db, tmp_path):
    _before_033(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        _people(conn)
        before = {t: conn.execute("select * from bd.%s order by 1" % t).fetchall()
                  for t in ("users", "companies", "contacts", "task_batches")}
        old_task = conn.execute("select id, status, snoozed_until, snooze_reason from bd.tasks").fetchall()
    assert _bd_db.migrate(fresh_db) == [FILE]
    with _bd_db.connect(fresh_db) as conn:
        for t in ("users", "companies", "contacts", "task_batches"):
            assert conn.execute("select * from bd.%s order by 1" % t).fetchall() == before[t], t
        # The old Not this week row keeps its snooze and reason, and reads false in both new marks.
        assert conn.execute("select id, status, snoozed_until, snooze_reason from bd.tasks").fetchall() == old_task
        assert conn.execute("select custom_cadence, return_row from bd.tasks").fetchall() == [(False, False)]
        assert conn.execute("select count(*) from bd.return_weeks").fetchone()[0] == 0
    assert _bd_db.migrate(fresh_db) == []                         # applied once


def test_one_return_week_per_company_and_owner(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        avery, co, dana, _task = _people(conn)
        _return_week(conn, co, avery, contact_id=dana, set_by=avery)
        set_at, old_steps, prev = conn.execute("select set_at, old_steps, prev from bd.return_weeks").fetchone()
        assert set_at is not None, "set_at defaults to now"
        assert (old_steps, prev) == ({}, None), "no old steps and nothing replaced unless the route says so"
        with pytest.raises(psycopg.errors.UniqueViolation):
            _return_week(conn, co, avery, week_start="2026-11-23")
    with _bd_db.connect(fresh_db) as conn:
        # Another salesperson keeps their own at the same company.
        blair = conn.execute("insert into bd.users (email, name, role) values ('blair.fenn@example.com',"
                             " 'Blair Fenn', 'salesperson') returning id").fetchone()[0]
        _return_week(conn, co, blair, week_start="2026-12-07")
        assert conn.execute("select count(*) from bd.return_weeks").fetchone()[0] == 2


@pytest.mark.parametrize("change", [
    {"week_start": "2026-11-18"},                                   # a Wednesday, not a Monday
    {"early_from": "2026-11-11"},                                   # a Wednesday
    {"early_from": "2026-11-16"},                                   # not before the return week
    {"early_from": "2026-11-23"},                                   # after it
])
def test_the_checks(fresh_db, change):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        avery, co, _dana, _task = _people(conn)
        with pytest.raises(psycopg.errors.CheckViolation):
            _return_week(conn, co, avery, **change)


def test_an_early_week_before_the_return_week_is_kept(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        avery, co, _dana, _task = _people(conn)
        _return_week(conn, co, avery, early_from="2026-11-09")
        assert str(conn.execute("select early_from from bd.return_weeks").fetchone()[0]) == "2026-11-09"


def test_deleting_the_company_deletes_its_return_weeks_and_the_person_only_lets_go(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        avery, co, dana, task = _people(conn)
        _return_week(conn, co, avery, contact_id=dana)
        conn.execute("delete from bd.tasks where id = %s", (task,))
        conn.execute("delete from bd.contacts where id = %s", (dana,))
        assert conn.execute("select contact_id from bd.return_weeks").fetchall() == [(None,)]
        conn.execute("delete from bd.companies where id = %s", (co,))
        assert conn.execute("select count(*) from bd.return_weeks").fetchone()[0] == 0
