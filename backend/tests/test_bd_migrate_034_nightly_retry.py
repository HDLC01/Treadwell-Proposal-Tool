"""Migration 034 (the Nightly search tries again after 90 days, #1105, spec #1102 S3) on a database that already
holds rows, the way it reaches prod (by hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

034 drops find_runs_one_automatic_idx (027: at most one finished automatic run per contact), so a contact the
search found nothing for can be searched again; find_runs_one_open_idx (one open search per contact) stays. And
find_runs gains `wanted`: the fields an automatic run was queued for ("email", "phone"), null on every run already
there (they ask for every empty field, as before). No row is changed or deleted. All data is made up
(example.com addresses, 555-01xx phones).
"""
from __future__ import annotations

import shutil

import psycopg
import pytest

import _bd_db
from bd.ops import cutover

FILE = "034_nightly_retry.sql"
BUILDS_ON_IT = "038_apollo.sql"     # relaxes the check on `wanted` (#1146), so it cannot run before 034


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_app_login(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_034(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if path.name not in (FILE, BUILDS_ON_IT):   # every other migration, a later one too (035, #1098)
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)
    return older


def _contact(conn):
    uid = conn.execute("insert into bd.users (email, name, role) values ('avery.quill@example.com', 'Avery Quill',"
                       " 'salesperson') returning id").fetchone()[0]
    co = conn.execute("insert into bd.companies (name, normalized_name) values ('Prairie Ridge Builders',"
                      " 'prairie ridge builders') returning id").fetchone()[0]
    cid = conn.execute("insert into bd.contacts (company_id, name, phone, owner_id) values (%s, 'Dana Whitlow',"
                       " '913-555-0101', %s) returning id", (co, uid)).fetchone()[0]
    return uid, cid


def _indexes(conn):
    return {r[0] for r in conn.execute("select indexname from pg_indexes where schemaname = 'bd'"
                                       " and tablename = 'find_runs'").fetchall()}


def _done(conn, cid, **extra):
    cols = ", ".join(["contact_id", "automatic", "state", "started_at", "finished_at"] + list(extra))
    vals = ", ".join(["%s", "true", "'done'", "now()", "now()"] + ["%s"] * len(extra))
    return conn.execute("insert into bd.find_runs (" + cols + ") values (" + vals + ") returning id",
                        (cid, *extra.values())).fetchone()[0]


def test_034_drops_the_one_finished_automatic_run_rule_adds_wanted_and_keeps_every_row(fresh_db, tmp_path):
    older = _before_034(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        uid, cid = _contact(conn)
        conn.execute("insert into bd.find_runs (contact_id, started_by, state, finished_at) values"
                     " (%s, %s, 'done', now())", (cid, uid))
        _done(conn, cid)
        conn.execute("insert into bd.find_runs (contact_id, automatic, state, finished_at, failure)"
                     " values (%s, true, 'failed', now(), 'The search took too long.')", (cid,))
        with pytest.raises(psycopg.errors.UniqueViolation):       # before 034: one finished automatic run, ever
            _done(conn, cid)
        runs = conn.execute("select * from bd.find_runs order by id").fetchall()
        assert "find_runs_one_automatic_idx" in _indexes(conn)
    shutil.copy(_bd_db.BACKEND / "bd" / "migrations" / FILE, older / FILE)
    assert _bd_db.migrate(fresh_db, directory=older) == [FILE]
    with _bd_db.connect(fresh_db) as conn:
        after = conn.execute("select * from bd.find_runs order by id").fetchall()
        assert [tuple(r)[:-1] for r in after] == [tuple(r) for r in runs]
        assert [r[-1] for r in after] == [None, None, None]
        assert conn.execute("select data_type, is_nullable from information_schema.columns"
                            " where table_schema = 'bd' and table_name = 'find_runs'"
                            " and column_name = 'wanted'").fetchone() == ("ARRAY", "YES")
        idx = _indexes(conn)
        assert "find_runs_one_automatic_idx" not in idx and "find_runs_one_open_idx" in idx
        _done(conn, cid)                                           # a second finished automatic search: allowed now
        assert conn.execute("select count(*) from bd.find_runs where automatic and state = 'done'").fetchone()[0] == 2
    assert _bd_db.migrate(fresh_db, directory=older) == []         # applied once


def test_one_open_search_per_contact_still_holds(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        _uid, cid = _contact(conn)
        conn.execute("insert into bd.find_runs (contact_id, automatic) values (%s, true)", (cid,))
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute("insert into bd.find_runs (contact_id, automatic) values (%s, true)", (cid,))


@pytest.mark.parametrize("automatic, wanted, allowed", [
    (True, ["email"], True),
    (True, ["phone"], True),
    (True, ["email", "phone"], True),
    (True, None, True),
    (True, [], False),                     # an automatic run is queued for at least one field
    (True, ["profile"], False),            # only an email or a phone is wanted
    (True, ["email", "fax"], False),
    (False, ["email"], False),             # only an automatic run says what it was queued for
])
def test_wanted_names_only_email_or_phone_and_only_on_an_automatic_run(fresh_db, automatic, wanted, allowed):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        uid, cid = _contact(conn)
    sql = ("insert into bd.find_runs (contact_id, started_by, automatic, wanted) values (%s, %s, %s, %s)")
    args = (cid, None if automatic else uid, automatic, wanted)
    with _bd_db.connect(fresh_db) as conn:
        if allowed:
            conn.execute(sql, args)
        else:
            with pytest.raises(psycopg.errors.CheckViolation):
                conn.execute(sql, args)


def test_bd_app_queues_an_automatic_run_with_its_fields_and_a_second_finished_one(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        _uid, cid = _contact(conn)
        _done(conn, cid)
    with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:
        rid = app.execute("insert into bd.find_runs (contact_id, automatic, wanted) values (%s, true, %s)"
                          " returning id", (cid, ["email"])).fetchone()[0]
        app.execute("update bd.find_runs set state = 'done', finished_at = now() where id = %s", (rid,))
        assert app.execute("select wanted from bd.find_runs where id = %s", (rid,)).fetchone()[0] == ["email"]


def test_the_cut_over_copy_carries_wanted():
    """find_runs is the tool's own table: the cut-over copies its columns as they are."""
    runs = next(t for t in cutover.MAP + cutover.TOOL_ONLY_TABLES if t.tool == "find_runs")
    assert ("wanted", cutover.TEXTS) in runs.columns
