"""Migration 031 (the No-answer email, #990, spec #988) on a database that already holds rows, the way it
reaches prod (by hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

031 is additive: one new table, no_answer_emails (one row per email shown or saved: whether one is DUE is
worked out on read and never stored), and one settings row, no_answer_tries_from, set to the day the file
runs (Central): release day, before which no entry counts as an Unanswered try. Every row already there is
kept as it was. bd_app gets the new table through grants.sql. All data is made up (example.com addresses,
555-01xx phones).
"""
from __future__ import annotations

import shutil

import psycopg
import pytest

import _bd_db
from bd.ops import cutover, fixture_seed

FILE = "031_no_answer_emails.sql"
# Later files that build on 031 (#994's 036 re-creates contacts_summary reading no_answer_emails): held back with
# it, and applied after it.
BUILDS_ON = ("036_",)


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_app_login(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_031(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if not path.name.startswith(("031_",) + BUILDS_ON):
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)


def _people(conn):
    """Avery (salesperson), Prairie Ridge Builders and Dana there, with one voicemail. Returns their ids."""
    avery = conn.execute("insert into bd.users (email, name, role) values ('avery.quill@example.com', 'Avery Quill',"
                         " 'salesperson') returning id").fetchone()[0]
    co = conn.execute("insert into bd.companies (name, normalized_name) values ('Prairie Ridge Builders',"
                      " 'prairie ridge builders') returning id").fetchone()[0]
    dana = conn.execute("insert into bd.contacts (company_id, name, email, phone, owner_id) values (%s, 'Dana Whitlow',"
                        " 'dana.whitlow@prairieridge.example.com', '913-555-0101', %s) returning id",
                        (co, avery)).fetchone()[0]
    iid = conn.execute("insert into bd.interactions (contact_id, kind, direction, outcome, occurred_at, user_id)"
                       " values (%s, 'voicemail', 'out', 'voicemail', now(), %s) returning id",
                       (dana, avery)).fetchone()[0]
    return avery, co, dana, iid


def _row(conn, co, dana, avery, iid, **kw):
    cols = {"company_id": co, "contact_id": dana, "owner_id": avery, "try_interaction_id": iid,
            "week_start": "2026-11-02"}
    cols.update(kw)
    return conn.execute("insert into bd.no_answer_emails (" + ", ".join(cols) + ") values ("
                        + ", ".join(["%s"] * len(cols)) + ") returning id", list(cols.values())).fetchone()[0]


def test_031_adds_the_table_and_release_day_and_keeps_every_row(fresh_db, tmp_path):
    _before_031(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        _people(conn)
        conn.execute("insert into bd.settings (key, value) values ('bd_cadence', '\"monthly\"')")
        before = {t: conn.execute("select * from bd.%s order by 1" % t).fetchall()
                  for t in ("users", "companies", "contacts", "interactions", "settings")}
    assert _bd_db.migrate(fresh_db)[0] == FILE
    with _bd_db.connect(fresh_db) as conn:
        for t in ("users", "companies", "contacts", "interactions"):
            assert conn.execute("select * from bd.%s order by 1" % t).fetchall() == before[t], t
        settings = {r[0]: r[1] for r in conn.execute("select key, value from bd.settings").fetchall()}
        assert settings["bd_cadence"] == "monthly", "a stored setting is kept"
        # Release day: the day the file ran, in Central (bd_today() with no override is the Central date now).
        today = conn.execute("select bd.bd_today()::text").fetchone()[0]
        assert settings["no_answer_tries_from"] == today
        assert conn.execute("select count(*) from bd.no_answer_emails").fetchone()[0] == 0
    assert _bd_db.migrate(fresh_db) == []                         # applied once


def test_a_database_that_already_has_release_day_keeps_it(fresh_db, tmp_path):
    _before_031(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        conn.execute("insert into bd.settings (key, value) values ('no_answer_tries_from', '\"2026-12-01\"')")
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        assert conn.execute("select value from bd.settings where key = 'no_answer_tries_from'").fetchone()[0] == "2026-12-01"


def test_one_saved_email_per_company_a_week_and_one_row_per_try(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        avery, co, dana, iid = _people(conn)
        _row(conn, co, dana, avery, iid, saved_at="2026-11-04T10:00:00-06:00", saved_by=avery)
        # A second saved email that week at the same company: refused (a second tab's save).
        with pytest.raises(psycopg.errors.UniqueViolation):
            _row(conn, co, dana, avery, iid + 1, saved_at="2026-11-05T10:00:00-06:00", saved_by=avery)
        # Shown, not saved, the same week: allowed (only a saved one fills the week).
        _row(conn, co, dana, avery, iid + 2, shown_at="2026-11-05T10:00:00-06:00")
        # Saved the next week: allowed.
        _row(conn, co, dana, avery, iid + 3, week_start="2026-11-09", saved_at="2026-11-10T10:00:00-06:00",
             saved_by=avery)
        # The same try twice: refused (the shown mark and the save of one email are one row).
        with pytest.raises(psycopg.errors.UniqueViolation):
            _row(conn, co, dana, avery, iid + 2)


@pytest.mark.parametrize("change, error", [
    ({"kind": "auto"}, psycopg.errors.CheckViolation),
    ({"week_start": "2026-11-04"}, psycopg.errors.CheckViolation),          # a Wednesday, not a Monday
    ({"saved_at": "2026-11-04T10:00:00-06:00"}, psycopg.errors.CheckViolation),   # saved by nobody
])
def test_the_checks(fresh_db, change, error):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        avery, co, dana, iid = _people(conn)
        with pytest.raises(error):
            _row(conn, co, dana, avery, iid, **change)


def test_the_try_is_kept_when_its_entry_is_deleted_and_the_person_and_company_go_their_way(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        avery, co, dana, iid = _people(conn)
        rid = _row(conn, co, dana, avery, iid, shown_at="2026-11-04T10:00:00-06:00")
        conn.execute("delete from bd.interactions where id = %s", (iid,))
        assert conn.execute("select try_interaction_id from bd.no_answer_emails where id = %s",
                            (rid,)).fetchone()[0] == iid
        conn.execute("delete from bd.contacts where id = %s", (dana,))
        assert conn.execute("select contact_id from bd.no_answer_emails where id = %s", (rid,)).fetchone()[0] is None
        conn.execute("delete from bd.companies where id = %s", (co,))
        assert conn.execute("select count(*) from bd.no_answer_emails").fetchone()[0] == 0


def test_bd_app_shows_claims_and_gives_back_an_email(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        avery, co, dana, iid = _people(conn)
    with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:
        rid = _row(app, co, dana, avery, iid, shown_at="2026-11-04T10:00:00-06:00")
        app.execute("update bd.no_answer_emails set saved_at = now(), saved_by = %s where id = %s", (avery, rid))
        app.execute("update bd.no_answer_emails set saved_at = null, saved_by = null where id = %s", (rid,))
        app.execute("update bd.no_answer_emails set saved_at = now(), saved_by = %s, gmail_draft_id = 'r-1'"
                    " where id = %s", (avery, rid))
        assert app.execute("select gmail_draft_id from bd.no_answer_emails").fetchone()[0] == "r-1"
        assert app.execute("select value from bd.settings where key = 'no_answer_tries_from'").fetchone() is not None


def test_the_test_reset_and_the_cut_over_know_the_table():
    """The tests' reset empties it (children before companies, contacts and users) and restarts its ids; the
    cut-over copy lists it with the tables only schema bd has (never copied forward)."""
    tables = fixture_seed.APP_TABLES
    assert "no_answer_emails" in tables
    assert tables.index("no_answer_emails") < min(tables.index(t) for t in ("contacts", "companies", "users"))
    assert "no_answer_emails" in fixture_seed.IDENTITY_TABLES
    t = next(t for t in cutover.TOOL_ONLY_TABLES if t.tool == "no_answer_emails")
    assert [c for c, _type in t.columns] == [
        "id", "company_id", "contact_id", "owner_id", "kind", "try_interaction_id", "week_start", "shown_at",
        "saved_at", "saved_by", "gmail_draft_id", "created_at"]
