"""Migration 013 (Record a Call, #884) on a database that already holds calls, the way it reaches prod
(by hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

013 is additive: one new table, call_recordings, one row per call made with Record a Call, keyed by the
call (its interaction). It holds the audio file's details (its file name, format, size, length, when it
was saved) and leaves room for #887 (the Dropbox copy's path and time, and when the server copy was
deleted). No existing row or column changes. All data is made up (example.com addresses).
"""
from __future__ import annotations

import shutil

import psycopg
import pytest

import _bd_db

FILE = "013_call_recordings.sql"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_bd_app(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_013(url, tmp_path):
    """Every migration before 013 applied; returns a folder holding those and 013 (021 changes 013's table
    and has its own test)."""
    older, upto = tmp_path / "older", tmp_path / "upto"
    older.mkdir()
    upto.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if path.name < "013_":
            shutil.copy(path, older / path.name)
        if path.name < "014_":
            shutil.copy(path, upto / path.name)
    _bd_db.migrate(url, directory=older)
    return upto


def _columns(conn, table):
    return [r[0] for r in conn.execute(
        "select column_name from information_schema.columns where table_schema = 'bd' and table_name = %s"
        " order by ordinal_position", (table,)).fetchall()]


def _seed(conn):
    uid = conn.execute("insert into bd.users (email, name, role) values"
                       " ('avery.quill@example.com', 'Avery Quill', 'salesperson') returning id").fetchone()[0]
    co = conn.execute("insert into bd.companies (name, normalized_name) values ('Rec Test Co', 'rec test co')"
                      " returning id").fetchone()[0]
    cid = conn.execute("insert into bd.contacts (company_id, name, owner_id) values (%s, 'Dana Test', %s)"
                       " returning id", (co, uid)).fetchone()[0]
    iid = conn.execute("insert into bd.interactions (contact_id, kind, outcome, occurred_at, user_id, duration_s)"
                       " values (%s, 'call', 'no_answer', now(), %s, 192) returning id", (cid, uid)).fetchone()[0]
    return uid, cid, iid


def test_013_adds_the_recordings_table_and_keeps_every_row(fresh_db, tmp_path):
    upto = _before_013(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        _seed(conn)
        before = {t: _columns(conn, t) for t in ("interactions", "contacts")}
        calls = conn.execute("select * from bd.interactions order by id").fetchall()
        assert _columns(conn, "call_recordings") == []

    assert _bd_db.migrate(fresh_db, directory=upto) == [FILE]

    with _bd_db.connect(fresh_db) as conn:
        assert {t: _columns(conn, t) for t in before} == before, "no existing table changes"
        assert conn.execute("select * from bd.interactions order by id").fetchall() == calls
        assert _columns(conn, "call_recordings") == [
            "interaction_id", "file_name", "format", "size_bytes", "duration_s", "created_at",
            "dropbox_path", "dropbox_copied_at", "audio_deleted_at"]
        assert conn.execute("select count(*) from bd.call_recordings").fetchone()[0] == 0
        rls = conn.execute("select relrowsecurity from pg_class where oid = 'bd.call_recordings'::regclass").fetchone()[0]
        assert rls is True, "grants.sql walks the catalog: the new table gets row level security"
        grants = {r[0] for r in conn.execute(
            "select privilege_type from information_schema.role_table_grants"
            " where table_schema = 'bd' and table_name = 'call_recordings' and grantee = 'bd_app'").fetchall()}
        assert grants == {"SELECT", "INSERT", "UPDATE", "DELETE"}
    assert _bd_db.migrate(fresh_db, directory=upto) == []  # applied once


def _insert(conn, iid, **over):
    row = {"interaction_id": iid, "file_name": "%d.webm" % iid, "format": "webm", "size_bytes": 4096,
           "duration_s": 192}
    row.update(over)
    cols = ", ".join(row)
    marks = ", ".join(["%s"] * len(row))
    conn.execute("insert into bd.call_recordings (" + cols + ") values (" + marks + ")", tuple(row.values()))


@pytest.mark.parametrize("over", [
    {"format": "wav"},                                   # only the formats a browser records
    {"file_name": "../../etc/passwd"},                   # a plain name, never a path
    {"file_name": "7.webm"},                             # named by its own call
    {"file_name": "%(iid)d.mp4"},                        # and its own format
    {"size_bytes": 0},
    {"duration_s": -1},
    {"dropbox_copied_at": "2026-11-04T10:00:00-06:00"},  # a copy has a path
])
def test_a_recording_row_is_checked(fresh_db, over):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        _uid, _cid, iid = _seed(conn)
    if over.get("file_name") == "%(iid)d.mp4":
        over = {"file_name": "%d.mp4" % iid}
    with _bd_db.connect(fresh_db) as conn, pytest.raises(psycopg.errors.CheckViolation):
        _insert(conn, iid, **over)


def test_a_recording_belongs_to_one_call_and_goes_with_it(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        _uid, _cid, iid = _seed(conn)
        _insert(conn, iid)
    with _bd_db.connect(fresh_db) as conn, pytest.raises(psycopg.errors.UniqueViolation):
        _insert(conn, iid)
    with _bd_db.connect(fresh_db) as conn, pytest.raises(psycopg.errors.ForeignKeyViolation):
        _insert(conn, iid + 1000)
    with _bd_db.connect(fresh_db) as conn:
        conn.execute("delete from bd.interactions where id = %s", (iid,))
        assert conn.execute("select count(*) from bd.call_recordings").fetchone()[0] == 0
