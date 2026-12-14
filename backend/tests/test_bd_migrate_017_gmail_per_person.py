"""Migration 017 (one Gmail connection per person, #956) on a database that already holds connections,
the way it reaches prod (by hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

017 is additive: the Gmail connections and the Connect states get an email key beside the BD login key,
filled from each BD login's email, and the BD login key may be empty for a person with no BD login.
Every row stays, found by its BD login AND by its email, and the code before 017 (which only knows the
BD login key) still works against it: rollback is going back to that code. All data is made up
(example.com addresses).
"""
from __future__ import annotations

import shutil

import psycopg
import pytest

import _bd_db

FILE = "017_gmail_per_person.sql"
AVERY = "avery.quill@example.com"
BLAIR = "blair.fenn@example.com"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_app_login(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_017(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if not path.name.startswith("017_"):
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)


def _user(conn, email, name):
    return conn.execute("insert into bd.users (email, name, role) values (%s, %s, 'salesperson') returning id",
                        (email, name)).fetchone()[0]


def _connections(conn):
    return conn.execute("select user_id, gmail_address, refresh_token_enc, scopes, connected_at, updated_at,"
                        " disconnected_at, disconnected_reason from bd.gmail_connections order by user_id").fetchall()


def test_017_keeps_every_connection_and_finds_it_by_its_bd_login_and_by_its_email(fresh_db, tmp_path):
    _before_017(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        avery, blair = _user(conn, AVERY, "Avery Quill"), _user(conn, BLAIR, "Blair Fenn")
        conn.execute("insert into bd.gmail_connections (user_id, gmail_address, refresh_token_enc, scopes)"
                     " values (%s, %s, 'gAAAA-avery', 'a b')", (avery, AVERY))
        conn.execute("insert into bd.gmail_connections (user_id, gmail_address, disconnected_at, disconnected_reason)"
                     " values (%s, %s, now(), 'expired')", (blair, BLAIR))
        conn.execute("insert into bd.gmail_connect_states (nonce, user_id, code_verifier, redirect_uri, expires_at)"
                     " values (%s, %s, 'v', 'https://x.example.com/api/bd/gmail/callback', now() + interval '5 min')",
                     ("n" * 43, avery))
        before = _connections(conn)
        users = conn.execute("select * from bd.users order by id").fetchall()
    assert _bd_db.migrate(fresh_db) == [FILE]
    with _bd_db.connect(fresh_db) as conn:
        assert _connections(conn) == before, "every connection is kept as it was"
        assert conn.execute("select * from bd.users order by id").fetchall() == users
        for uid, email in ((avery, AVERY), (blair, BLAIR)):
            by_login = conn.execute("select gmail_address from bd.gmail_connections where user_id = %s",
                                    (uid,)).fetchone()
            by_email = conn.execute("select gmail_address from bd.gmail_connections where email = %s",
                                    (email,)).fetchone()
            assert by_login == by_email and by_login[0] == email
        assert conn.execute("select user_id, email from bd.gmail_connect_states").fetchall() == [(avery, AVERY)]
    assert _bd_db.migrate(fresh_db) == []                  # applied once


def test_the_code_before_017_still_works_against_it(fresh_db):
    """What bd/gmail_drafts.py did before 017, statement for statement, as bd_app: rollback is the old
    code, so it must keep connecting, reading, ending and using a Connect state."""
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        uid = _user(conn, AVERY, "Avery Quill")
    with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:
        app.execute("insert into bd.gmail_connect_states (nonce, user_id, code_verifier, redirect_uri, expires_at)"
                    " values (%s, %s, 'v', 'https://x.example.com/api/bd/gmail/callback', now() + interval '5 min')",
                    ("s" * 43, uid))
        assert app.execute("delete from bd.gmail_connect_states where nonce = %s and user_id = %s and expires_at > now()"
                           " returning code_verifier", ("s" * 43, uid)).fetchone() == ("v",)
        upsert = ("insert into bd.gmail_connections (user_id, gmail_address, refresh_token_enc, scopes, connected_at,"
                  " updated_at) values (%s, %s, %s, %s, now(), now())"
                  " on conflict (user_id) do update set gmail_address = excluded.gmail_address,"
                  " refresh_token_enc = excluded.refresh_token_enc, scopes = excluded.scopes,"
                  " connected_at = excluded.connected_at, updated_at = excluded.updated_at,"
                  " disconnected_at = null, disconnected_reason = null")
        app.execute(upsert, (uid, AVERY, "gAAAA-one", "a b"))
        app.execute(upsert, (uid, AVERY, "gAAAA-two", "a b"))                 # connecting again
        assert app.execute("select refresh_token_enc, email from bd.gmail_connections where user_id = %s",
                           (uid,)).fetchone() == ("gAAAA-two", AVERY), "found by its email too"
        assert app.execute("update bd.gmail_connections set refresh_token_enc = null, disconnected_at = now(),"
                           " disconnected_reason = 'disconnected', updated_at = now() where user_id = %s"
                           " and disconnected_at is null returning user_id", (uid,)).fetchone() == (uid,)
        assert app.execute("select user_id from bd.gmail_connections where disconnected_at is null").fetchall() == []


def test_a_person_with_no_bd_login_has_a_connection_of_their_own(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:
        app.execute("insert into bd.gmail_connections (email, gmail_address, refresh_token_enc, scopes)"
                    " values ('riley.park@example.com', 'riley.park@example.com', 'gAAAA-riley', 'a b')")
        app.execute("insert into bd.gmail_connect_states (nonce, email, code_verifier, redirect_uri, expires_at)"
                    " values (%s, 'riley.park@example.com', 'v', 'https://x.example.com/api/bd/gmail/callback',"
                    " now())", ("r" * 43,))
        assert app.execute("select user_id from bd.gmail_connections where email = 'riley.park@example.com'"
                           ).fetchone() == (None,)
    with _bd_db.connect(fresh_db) as conn, pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute("insert into bd.gmail_connections (email, gmail_address, refresh_token_enc)"
                     " values ('riley.park@example.com', 'riley.park@example.com', 't')")   # one per person
    for bad in ("Riley.Park@Example.com", "no-at-sign", None):
        with _bd_db.connect(fresh_db) as conn, pytest.raises((psycopg.errors.CheckViolation,
                                                              psycopg.errors.NotNullViolation)):
            conn.execute("insert into bd.gmail_connections (email, gmail_address, refresh_token_enc)"
                         " values (%s, 'x@example.com', 't')", (bad,))
