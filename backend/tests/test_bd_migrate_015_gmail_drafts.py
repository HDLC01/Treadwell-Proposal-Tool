"""Migration 015 (Gmail follow-up drafts) on a database that already holds rows, the way it reaches prod
(by hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

015 is additive: two new tables, gmail_connections (one per BD login that connected Gmail, its refresh
token encrypted) and gmail_connect_states (one per Connect click, used once). Nothing already there
changes. bd_app gets both through grants.sql. All data is made up (example.com addresses).
"""
from __future__ import annotations

import shutil

import psycopg
import pytest

import _bd_db

FILE = "015_gmail_drafts.sql"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_app_login(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_015(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if path.name[:4] not in ("015_", "017_"):     # 017 changes 015's tables: it waits for 015
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)


def _tables(conn):
    return [r[0] for r in conn.execute("select relname from pg_class where relnamespace = 'bd'::regnamespace"
                                       " and relkind = 'r' order by 1").fetchall()]


def _user(conn, email="avery.quill@example.com"):
    return conn.execute("insert into bd.users (email, name, role) values (%s, 'Avery Quill', 'salesperson')"
                        " returning id", (email,)).fetchone()[0]


def test_015_adds_two_tables_and_keeps_every_row(fresh_db, tmp_path):
    _before_015(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        _user(conn)
        before = _tables(conn)
        users = conn.execute("select * from bd.users order by id").fetchall()
    assert _bd_db.migrate(fresh_db) == [FILE, "017_gmail_per_person.sql"]
    with _bd_db.connect(fresh_db) as conn:
        assert _tables(conn) == sorted(before + ["gmail_connect_states", "gmail_connections"])
        assert conn.execute("select * from bd.users order by id").fetchall() == users
    assert _bd_db.migrate(fresh_db) == []


def test_bd_app_reads_and_writes_both_tables_with_row_level_security(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        uid = _user(conn)
        for t in ("gmail_connections", "gmail_connect_states"):
            assert conn.execute("select relrowsecurity from pg_class where oid = %s::regclass", ("bd." + t,)).fetchone()[0]
    with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:
        app.execute("insert into bd.gmail_connections (user_id, gmail_address, refresh_token_enc, scopes)"
                    " values (%s, 'avery.quill@example.com', 'gAAAA-encrypted', 'x')", (uid,))
        app.execute("insert into bd.gmail_connect_states (nonce, user_id, code_verifier, redirect_uri, expires_at)"
                    " values (%s, %s, 'v', 'https://x.example.com/api/bd/gmail/callback', now())", ("n" * 43, uid))
        assert app.execute("select count(*) from bd.gmail_connections").fetchone()[0] == 1
        app.execute("delete from bd.gmail_connect_states")


def test_a_connection_is_live_with_a_token_or_ended_with_a_reason(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        uid = _user(conn)
    bad = [
        ("refresh_token_enc, disconnected_at, disconnected_reason", "null, null, null"),      # live, no token
        ("refresh_token_enc, disconnected_at, disconnected_reason", "'t', now(), 'expired'"),  # ended, still a token
        ("refresh_token_enc, disconnected_at, disconnected_reason", "null, now(), null"),     # ended, no reason
        ("refresh_token_enc, disconnected_at, disconnected_reason", "null, now(), 'gone'"),   # an unknown reason
    ]
    for cols, vals in bad:
        with _bd_db.connect(fresh_db) as conn, pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("insert into bd.gmail_connections (user_id, gmail_address, %s) values (%%s,"
                         " 'a@example.com', %s)" % (cols, vals), (uid,))
    with _bd_db.connect(fresh_db) as conn, pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("insert into bd.gmail_connections (user_id, gmail_address, refresh_token_enc)"
                     " values (%s, 'Avery@Example.com', 't')", (uid,))
    with _bd_db.connect(fresh_db) as conn:
        conn.execute("insert into bd.gmail_connections (user_id, gmail_address, disconnected_at, disconnected_reason)"
                     " values (%s, 'a@example.com', now(), 'disconnected')", (uid,))
        conn.execute("delete from bd.users where id = %s", (uid,))
        assert conn.execute("select count(*) from bd.gmail_connections").fetchone()[0] == 0, "goes with the login"
