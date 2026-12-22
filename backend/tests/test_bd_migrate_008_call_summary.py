"""Migration 008 (the call summary, #848) on a database that already holds people, contacts and calls,
the way it reaches prod (by hand, with bd.migrate, with 007) and staging (the regenerated schema_pg.sql).

008 is additive: one new table, call_summary_runs (one row per recorded call the summary worker has
tried: how many times, when to try again, when it was done), and nothing else. Every row already there
is kept as it was. All data is made up (555-01xx numbers, example.com addresses).
"""
from __future__ import annotations

import shutil

import psycopg
import pytest

import _bd_db

FILE = "008_call_summary.sql"
# Later migrations that read call_summary_runs (035 Redo summary, #1098): they need 008 first, so they run after it.
LATER = ("035_call_redo.sql",)


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_bd_app(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_008(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        # Every other migration, a later one too, but not those that read call_summary_runs (LATER).
        if not path.name.startswith("008_") and path.name not in LATER:
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)


def _everything(conn):
    out = {}
    for table in ("users", "companies", "contacts", "interactions", "ai_recommendations", "call_intents"):
        out[table] = conn.execute("select * from bd.%s order by 1" % table).fetchall()
    return out


def _people_and_a_call(conn):
    uid = conn.execute("insert into bd.users (email, name, role) values"
                       " ('avery.quill@example.com', 'Avery Quill', 'salesperson') returning id").fetchone()[0]
    co = conn.execute("insert into bd.companies (name, normalized_name) values"
                      " ('Fernhill Test Co', 'fernhill test co') returning id").fetchone()[0]
    cid = conn.execute("insert into bd.contacts (company_id, name, phone, owner_id) values"
                       " (%s, 'Dana Test', '913-555-0101', %s) returning id", (co, uid)).fetchone()[0]
    iid = conn.execute("insert into bd.interactions (contact_id, kind, outcome, occurred_at, duration_s, provider,"
                       " external_id, user_id, transcript) values (%s, 'call', 'answered', now(), 95,"
                       " 'treadwell-recorder', '1:PC-1', %s, 'Avery: hi') returning id", (cid, uid)).fetchone()[0]
    return uid, cid, iid


def test_008_adds_the_summary_runs_table_and_keeps_every_row(fresh_db, tmp_path):
    _before_008(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        _uid, cid, iid = _people_and_a_call(conn)
        conn.execute("insert into bd.ai_recommendations (contact_id, interaction_id, action, source)"
                     " values (%s, %s, 'Call back', 'fallback')", (cid, iid))
        before = _everything(conn)
        assert conn.execute("select to_regclass('bd.call_summary_runs')").fetchone() == (None,)

    assert _bd_db.migrate(fresh_db) == [FILE, *LATER]

    with _bd_db.connect(fresh_db) as conn:
        assert _everything(conn) == before
        conn.execute("insert into bd.call_summary_runs (interaction_id, attempts, next_at, last_error)"
                     " values (%s, 1, now(), 'RuntimeError')", (iid,))
        conn.execute("delete from bd.interactions where id = %s", (iid,))
        assert conn.execute("select count(*) from bd.call_summary_runs").fetchone()[0] == 0, \
            "a deleted call takes its row with it"
    assert _bd_db.migrate(fresh_db) == []                  # applied once


@pytest.mark.parametrize("statement", [
    "insert into bd.call_summary_runs (interaction_id) values (999)",                 # no such call
    "insert into bd.call_summary_runs (interaction_id, attempts) values (1, -1)",
    "insert into bd.call_summary_runs (interaction_id) values (1)",                   # one row per call
    "insert into bd.call_summary_runs (interaction_id, last_error) values (2, repeat('x', 81))",
])
def test_the_table_refuses_what_cannot_be(fresh_db, statement):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        uid, cid, iid = _people_and_a_call(conn)
        conn.execute("insert into bd.interactions (contact_id, kind, outcome, occurred_at, provider, external_id,"
                     " user_id) values (%s, 'call', 'answered', now(), 'treadwell-recorder', '1:PC-2', %s)", (cid, uid))
        conn.execute("insert into bd.call_summary_runs (interaction_id) values (%s)", (iid,))
    with _bd_db.connect(fresh_db) as conn, pytest.raises(psycopg.errors.IntegrityError):
        conn.execute(statement)
