"""Migration 036 (Maintenance accounts and the new Maintenance clock, #994, spec #988) on a database that already
holds contacts, interactions and a saved No-answer email, the way it reaches prod (by hand, with bd.migrate, at
promotion) and staging (the regenerated schema_pg.sql).

036 changes no table and no row. It adds three functions (bd_tries_needed, bd_no_answer_release and the one walk,
bd_no_answer_walk) and re-creates contacts_summary with `create or replace view`: every column keeps its name,
place and type (026's is_primary, 028's archived_at and 029's cadence_from included), and ONE column more comes at
the end, maintenance_clock_at. maintenance_due_date and maintenance_due now run from it (tests/
test_bd_maintenance_clock.py holds the rules on both sides). All data is made up (example.com addresses).
"""
from __future__ import annotations

import shutil

import pytest

import _bd_db

FILE = "036_maintenance_clock.sql"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_app_login(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if path.name < FILE:                       # every migration before 036, none after it
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)


def _through(url, tmp_path):
    """Apply 036 and nothing after it (a later file may re-create the view again)."""
    through = tmp_path / "through"
    through.mkdir(exist_ok=True)
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if path.name <= FILE:
            shutil.copy(path, through / path.name)
    return _bd_db.migrate(url, directory=through)


def _types(conn, table):
    return [tuple(r) for r in conn.execute(
        "select column_name, data_type from information_schema.columns where table_schema = 'bd'"
        " and table_name = %s order by ordinal_position", (table,)).fetchall()]


def _seed(conn):
    """Avery's Maintenance account Kaw Valley: Hal (an answered call on Jun 1, then our voicemail on Nov 3, after
    release day) and Nora (a saved No-answer email To her on Nov 4); a restored company's person keeps
    cadence_from; Hal is a Primary contact. Release day is Nov 3."""
    avery = conn.execute("insert into bd.users (email, name, role) values"
                         " ('avery.quill@example.com', 'Avery Quill', 'salesperson') returning id").fetchone()[0]
    co = conn.execute("insert into bd.companies (name, normalized_name, cadence_from) values"
                      " ('Kaw Valley', 'kaw valley', '2026-01-05') returning id").fetchone()[0]
    hal = conn.execute("insert into bd.contacts (company_id, name, owner_id, category, primary_at) values"
                       " (%s, 'Hal Example', %s, 'maintenance', now()) returning id", (co, avery)).fetchone()[0]
    nora = conn.execute("insert into bd.contacts (company_id, name, owner_id, category) values"
                        " (%s, 'Nora Example', %s, 'maintenance') returning id", (co, avery)).fetchone()[0]
    conn.execute("insert into bd.interactions (contact_id, kind, outcome, occurred_at, provider) values"
                 " (%s, 'call', 'answered', '2026-06-01T15:00:00Z', 'manual'),"
                 " (%s, 'voicemail', 'voicemail', '2026-11-03T16:00:00Z', 'manual')", (hal, hal))
    vm = conn.execute("insert into bd.interactions (contact_id, kind, outcome, occurred_at, provider) values"
                      " (%s, 'voicemail', 'voicemail', '2026-10-01T15:00:00Z', 'manual') returning id",
                      (nora,)).fetchone()[0]
    conn.execute("insert into bd.no_answer_emails (company_id, contact_id, owner_id, try_interaction_id, week_start,"
                 " saved_at, saved_by, gmail_draft_id) values (%s, %s, %s, %s, '2026-11-02',"
                 " '2026-11-04T16:00:00Z', %s, 'r-1')", (co, nora, avery, vm, avery))
    conn.execute("insert into bd.settings (key, value) values ('no_answer_tries_from', '\"2026-11-03\"')"
                 " on conflict (key) do update set value = excluded.value")
    return hal, nora


def _due(conn, cid):
    r = conn.execute("select maintenance_due_date, maintenance_due from bd.contacts_summary where id = %s",
                     (cid,)).fetchone()
    return (r[0].isoformat() if r[0] else None, r[1])


def test_036_keeps_every_column_in_its_place_and_adds_maintenance_clock_at_at_the_end(fresh_db, tmp_path):
    _before(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        conn.execute("set bd.today = '2026-11-04'")
        hal, nora = _seed(conn)
        view_types = _types(conn, "contacts_summary")
        tables = {t: _types(conn, t) for t in ("companies", "contacts", "interactions", "no_answer_emails",
                                               "settings")}
        rows = {t: conn.execute("select * from bd.%s order by 1" % t).fetchall()
                for t in ("contacts", "interactions", "no_answer_emails", "settings")}
        assert "maintenance_clock_at" not in [c for c, _ in view_types]
        # Before 036 any follow-up restarts the 120 days: Hal's voicemail of Nov 3, Nora's of Oct 1.
        assert _due(conn, hal) == ("2027-03-03", False)
        assert _due(conn, nora) == ("2027-01-29", False)

    assert _through(fresh_db, tmp_path) == [FILE]

    with _bd_db.connect(fresh_db) as conn:
        conn.execute("set bd.today = '2026-11-04'")
        assert _types(conn, "contacts_summary") == view_types + [("maintenance_clock_at", "timestamp with time zone")], \
            "every column keeps its name, place and type; one more at the end"
        assert {t: _types(conn, t) for t in tables} == tables, "no table changes"
        for t, before in rows.items():
            assert conn.execute("select * from bd.%s order by 1" % t).fetchall() == before, "every %s row is kept" % t
        # Hal: our voicemail after release day no longer restarts it; his Jun 1 talk does (due Sep 29). The
        # restore day (Jan 5) + 120 is earlier, so it changes nothing.
        assert _due(conn, hal) == ("2026-09-29", True)
        # Nora: the saved No-answer email To her on Nov 4 restarts it.
        assert _due(conn, nora) == ("2027-03-04", False)
        r = conn.execute("select is_primary, cadence_from, maintenance_clock_at from bd.contacts_summary"
                         " where id = %s", (hal,)).fetchone()
        assert (r[0], r[1].isoformat(), r[2].isoformat()) == (True, "2026-01-05", "2026-06-01T15:00:00+00:00")
    assert _through(fresh_db, tmp_path) == []          # applied once


def test_a_bd_contact_has_no_maintenance_clock(fresh_db, tmp_path):
    _through(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        co = conn.execute("insert into bd.companies (name, normalized_name) values ('Bd Co', 'bd co')"
                          " returning id").fetchone()[0]
        cid = conn.execute("insert into bd.contacts (company_id, name) values (%s, 'Pat Example') returning id",
                           (co,)).fetchone()[0]
        conn.execute("insert into bd.interactions (contact_id, kind, outcome, occurred_at, provider) values"
                     " (%s, 'call', 'answered', '2026-06-01T15:00:00Z', 'manual')", (cid,))
        r = conn.execute("select maintenance_clock_at, maintenance_due_date, maintenance_due from bd.contacts_summary"
                         " where id = %s", (cid,)).fetchone()
        assert tuple(r) == (None, None, False)


def test_bd_app_reads_the_view_and_runs_the_functions(fresh_db, tmp_path):
    _through(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        hal, nora = _seed(conn)
        company = conn.execute("select company_id from bd.contacts where id = %s", (hal,)).fetchone()[0]
    with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:
        app.execute("set bd.today = '2026-11-04'")
        got = app.execute("select maintenance_clock_at is not null, maintenance_due from bd.contacts_summary"
                          " where id = %s", (hal,)).fetchone()
        assert tuple(got) == (True, True)
        assert app.execute("select bd.bd_tries_needed(true), bd.bd_tries_needed(false)").fetchone() == (2, 1)
        assert app.execute("select bd.bd_no_answer_release()::text").fetchone()[0] == "2026-11-03"
        # Hal's voicemail of Nov 3 was made while he was due (Sep 29), and the email saved To Nora on Nov 4
        # started the count again: nothing counts now.
        assert app.execute("select count(*) from bd.bd_no_answer_walk(%s)", (company,)).fetchone()[0] == 0


@pytest.mark.parametrize("value, want", [('{"bd": 3, "maintenance": 4}', (4, 3)), ('{"bd": 9, "maintenance": 0}', (2, 1)),
                                         ('{"bd": "2"}', (2, 1)), ('{"maintenance": 2.5}', (2, 1)), ('7', (2, 1))])
def test_a_stored_number_outside_1_to_5_reads_as_the_default(fresh_db, tmp_path, value, want):
    _through(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        conn.execute("insert into bd.settings (key, value) values ('tries_before_email', %s::jsonb)", (value,))
        assert conn.execute("select bd.bd_tries_needed(true), bd.bd_tries_needed(false)").fetchone() == want


@pytest.mark.parametrize("value", ['"2026-13-45"', '"soon"', '20261103', 'null'])
def test_a_release_day_that_is_not_a_date_reads_as_none(fresh_db, tmp_path, value):
    _through(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        conn.execute("insert into bd.settings (key, value) values ('no_answer_tries_from', %s::jsonb)"
                     " on conflict (key) do update set value = excluded.value", (value,))
        assert conn.execute("select bd.bd_no_answer_release()").fetchone()[0] is None
