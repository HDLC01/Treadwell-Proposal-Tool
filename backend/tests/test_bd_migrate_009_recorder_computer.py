"""Migration 009 (the recorder status, #852) on a database that already holds people and recorder keys,
the way it reaches prod (by hand, with bd.migrate, with 007 and 008) and staging (the regenerated
schema_pg.sql).

009 is additive: one new column, recorder_keys.computer_name (the latest name the recorder reported on
a check-in, at most 64 printable characters), null on every key already there. Nothing else changes and
every row is kept as it was. All data is made up (555-01xx numbers, example.com addresses).
"""
from __future__ import annotations

import shutil

import psycopg
import pytest

import _bd_db

FILE = "009_recorder_computer.sql"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_bd_app(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_009(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if not path.name.startswith("009_"):
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)


def _everything(conn):
    out = {}
    for table in ("users", "contacts", "recorder_keys", "call_intents"):
        out[table] = conn.execute("select * from bd.%s order by 1" % table).fetchall()
    return out


def _a_person_and_a_key(conn):
    uid = conn.execute("insert into bd.users (email, name, role) values"
                       " ('avery.quill@example.com', 'Avery Quill', 'salesperson') returning id").fetchone()[0]
    co = conn.execute("insert into bd.companies (name, normalized_name) values"
                      " ('Fernhill Test Co', 'fernhill test co') returning id").fetchone()[0]
    cid = conn.execute("insert into bd.contacts (company_id, name, phone, owner_id) values"
                       " (%s, 'Dana Test', '913-555-0101', %s) returning id", (co, uid)).fetchone()[0]
    kid = conn.execute("insert into bd.recorder_keys (user_id, label, key_hash, hint, last_seen_at) values"
                       " (%s, 'Avery''s PC', repeat('a', 64), 'twrec_abcd', now()) returning id", (uid,)).fetchone()[0]
    conn.execute("insert into bd.call_intents (user_id, contact_id, phone) values (%s, %s, '913-555-0101')", (uid, cid))
    return uid, kid


def test_009_adds_the_computer_name_and_keeps_every_row(fresh_db, tmp_path):
    _before_009(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        _uid, kid = _a_person_and_a_key(conn)
        before = _everything(conn)
        assert conn.execute("select count(*) from information_schema.columns where table_schema = 'bd'"
                            " and table_name = 'recorder_keys' and column_name = 'computer_name'").fetchone()[0] == 0

    assert _bd_db.migrate(fresh_db) == [FILE]

    with _bd_db.connect(fresh_db) as conn:
        after = _everything(conn)
        assert after["users"] == before["users"] and after["contacts"] == before["contacts"]
        assert after["call_intents"] == before["call_intents"]
        assert [tuple(r)[:-1] for r in after["recorder_keys"]] == [tuple(r) for r in before["recorder_keys"]], \
            "the keys keep every value; the new column comes last"
        assert conn.execute("select computer_name from bd.recorder_keys where id = %s", (kid,)).fetchone() == (None,)
        conn.execute("update bd.recorder_keys set computer_name = 'AVERY-PC' where id = %s", (kid,))
        conn.execute("update bd.recorder_keys set computer_name = repeat('x', 64) where id = %s", (kid,))
    assert _bd_db.migrate(fresh_db) == []                  # applied once


@pytest.mark.parametrize("name", ["", "repeat('x', 65)", "'PC' || chr(1)", "'PC' || chr(10)"])
def test_the_column_refuses_a_name_that_cannot_be(fresh_db, name):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        _uid, kid = _a_person_and_a_key(conn)
    with _bd_db.connect(fresh_db) as conn, pytest.raises(psycopg.errors.IntegrityError):
        conn.execute("update bd.recorder_keys set computer_name = %s where id = %s" % (name or "''", kid))
