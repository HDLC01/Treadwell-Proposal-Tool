"""Migration 021 (Record a Call's transcript, #885) on a database that already holds recorded calls, the
way it reaches prod (by hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

021 is additive: call_recordings gains three empty columns and keeps every row.
    transcribed_at      when the transcript was made (also for a recording with no speech in it, so the
                        page never offers to make it again)
    heard_outcome       how the recording says the call went: answered, voicemail or no_answer
    outcome_picked_at   when a person picked the call's outcome; theirs wins over what the recording says
All data is made up (example.com addresses).
"""
from __future__ import annotations

import shutil

import psycopg
import pytest

import _bd_db

FILE = "021_recording_transcript.sql"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_bd_app(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_021(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if not path.name.startswith("021_"):
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)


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
    iid = conn.execute("insert into bd.interactions (contact_id, kind, outcome, occurred_at, user_id, duration_s,"
                       " provider, external_id) values (%s, 'call', 'no_answer', now(), %s, 192, 'record-a-call',"
                       " '1:rec-1') returning id", (cid, uid)).fetchone()[0]
    conn.execute("insert into bd.call_recordings (interaction_id, file_name, format, size_bytes, duration_s)"
                 " values (%s, %s, 'webm', 4096, 192)", (iid, "%d.webm" % iid))
    return iid


def test_021_adds_three_empty_columns_and_keeps_every_row(fresh_db, tmp_path):
    _before_021(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        iid = _seed(conn)
        before = conn.execute("select * from bd.call_recordings").fetchall()
        calls = conn.execute("select * from bd.interactions order by id").fetchall()
        cols = _columns(conn, "call_recordings")

    assert _bd_db.migrate(fresh_db) == [FILE]

    with _bd_db.connect(fresh_db) as conn:
        assert _columns(conn, "call_recordings") == cols + ["transcribed_at", "heard_outcome", "outcome_picked_at"]
        after = conn.execute("select * from bd.call_recordings").fetchall()
        assert [r[:len(cols)] for r in after] == before
        assert conn.execute("select transcribed_at, heard_outcome, outcome_picked_at from bd.call_recordings"
                            " where interaction_id = %s", (iid,)).fetchone() == (None, None, None)
        assert conn.execute("select * from bd.interactions order by id").fetchall() == calls
    assert _bd_db.migrate(fresh_db) == []                  # applied once


@pytest.mark.parametrize("sets", [
    "heard_outcome = 'meeting_set'",                       # only what a recording can say
    "heard_outcome = 'answered'",                          # heard without being transcribed
    "transcribed_at = now()",                              # transcribed without being heard
])
def test_what_was_heard_is_checked(fresh_db, sets):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        iid = _seed(conn)
    with _bd_db.connect(fresh_db) as conn, pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("update bd.call_recordings set " + sets + " where interaction_id = %s", (iid,))


def test_a_heard_transcript_is_stored(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        iid = _seed(conn)
        for heard in ("answered", "voicemail", "no_answer"):
            conn.execute("update bd.call_recordings set transcribed_at = now(), heard_outcome = %s,"
                         " outcome_picked_at = now() where interaction_id = %s", (heard, iid))
