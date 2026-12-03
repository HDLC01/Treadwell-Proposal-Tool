"""Migration 007 (the Call recorder, #846) on a database that already holds people, contacts and calls,
the way it reaches prod (by hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

007 is additive: two new tables, recorder_keys and call_intents, and nothing else. Every row already
there is kept as it was. All data is made up (555-01xx numbers, example.com addresses).
"""
from __future__ import annotations

import re
import shutil

import psycopg
import pytest

import _bd_db

FILE = "007_call_recorder.sql"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_bd_app(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _folder(tmp_path, name, keep):
    """The migrations folder with only the numbered files `keep` lets in (grants.sql always)."""
    out = tmp_path / name
    out.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if not re.match(r"[0-9]{3}_", path.name) or keep(path.name):
            shutil.copy(path, out / path.name)
    return out


def _before_007(url, tmp_path):
    """The folder as it was before 007 (a later file, like 009's change to recorder_keys, needs 007)."""
    _bd_db.migrate(url, directory=_folder(tmp_path, "older", lambda n: n < FILE[:4]))
    return _folder(tmp_path, "through_007", lambda n: n <= FILE)


def _everything(conn):
    out = {}
    for table in ("users", "companies", "contacts", "interactions", "unmatched_calls", "integration_events"):
        out[table] = conn.execute("select * from bd.%s order by 1" % table).fetchall()
    return out


def test_007_adds_the_recorder_tables_and_keeps_every_row(fresh_db, tmp_path):
    through_007 = _before_007(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        uid = conn.execute("insert into bd.users (email, name, role) values"
                           " ('avery.quill@example.com', 'Avery Quill', 'salesperson') returning id").fetchone()[0]
        co = conn.execute("insert into bd.companies (name, normalized_name) values"
                          " ('Fernhill Test Co', 'fernhill test co') returning id").fetchone()[0]
        cid = conn.execute("insert into bd.contacts (company_id, name, phone, owner_id) values"
                           " (%s, 'Dana Test', '913-555-0101', %s) returning id", (co, uid)).fetchone()[0]
        conn.execute("insert into bd.interactions (contact_id, kind, outcome, occurred_at, duration_s, provider,"
                     " external_id, user_id) values (%s, 'call', 'answered', now(), 95, 'quo', 'Q-1', %s)", (cid, uid))
        conn.execute("insert into bd.unmatched_calls (provider, external_id, occurred_at) values ('quo', 'Q-2', now())")
        before = _everything(conn)
        assert conn.execute("select to_regclass('bd.recorder_keys'), to_regclass('bd.call_intents')").fetchone() == (None, None)

    assert _bd_db.migrate(fresh_db, directory=through_007) == [FILE]

    with _bd_db.connect(fresh_db) as conn:
        assert _everything(conn) == before
        assert conn.execute("select count(*) from bd.recorder_keys").fetchone()[0] == 0
        assert conn.execute("select count(*) from bd.call_intents").fetchone()[0] == 0
        kid = conn.execute("insert into bd.recorder_keys (user_id, label, key_hash, hint) values"
                           " (%s, 'Avery''s PC', repeat('a', 64), 'twrec_abcd') returning id", (uid,)).fetchone()[0]
        iid = conn.execute("insert into bd.call_intents (user_id, contact_id, phone) values"
                           " (%s, %s, '913-555-0101') returning id", (uid, cid)).fetchone()[0]
        assert kid == 1 and iid == 1
    assert _bd_db.migrate(fresh_db, directory=through_007) == []          # applied once


@pytest.mark.parametrize("statement", [
    "insert into bd.recorder_keys (user_id, label, key_hash, hint) values (1, '  ', repeat('b', 64), 'twrec_b')",
    "insert into bd.recorder_keys (user_id, label, key_hash, hint) values (1, 'PC', 'not-a-hash', 'twrec_b')",
    "insert into bd.recorder_keys (user_id, label, key_hash, hint) values (1, 'PC', repeat('a', 64), 'twrec_a')",
    "insert into bd.recorder_keys (user_id, label, key_hash, hint, turned_off_at) values"
    " (1, 'PC', repeat('c', 64), 'twrec_c', '2020-01-01')",
    "insert into bd.call_intents (user_id, contact_id) values (1, 999)",
    "update bd.call_intents set used_at = now()",
    "update bd.call_intents set merged_at = now()",          # only a used intent was joined to a log
])
def test_the_tables_refuse_what_cannot_be(fresh_db, statement):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        conn.execute("insert into bd.users (id, email, name, role) values (1, 'avery.quill@example.com', 'Avery', 'salesperson')")
        conn.execute("insert into bd.companies (id, name, normalized_name) values (1, 'Fernhill', 'fernhill')")
        conn.execute("insert into bd.contacts (id, company_id, name) values (1, 1, 'Dana Test')")
        conn.execute("insert into bd.recorder_keys (user_id, label, key_hash, hint) values (1, 'PC', repeat('a', 64), 'twrec_a')")
        conn.execute("insert into bd.call_intents (user_id, contact_id) values (1, 1)")
    with _bd_db.connect(fresh_db) as conn, pytest.raises(psycopg.errors.IntegrityError):
        conn.execute(statement)
