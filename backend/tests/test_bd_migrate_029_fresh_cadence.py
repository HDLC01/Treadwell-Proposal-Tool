"""Migration 029 (Fresh cadence from the restore day, #1018, spec #1009 decided 12) on a database that already
holds contacts, interactions and a restored company, the way it reaches prod (by hand, with bd.migrate) and
staging (the regenerated schema_pg.sql).

029 changes no table. It re-creates contacts_summary with `create or replace view`: every column keeps its
name, place and type, and ONE column more comes at the end, cadence_from (the company's restore day). The
cadence fields now read it (tests/test_bd_fresh_cadence.py holds the rules on both sides). All data is
made up (example.com addresses).
"""
from __future__ import annotations

import shutil

import pytest

import _bd_db

FILE = "029_fresh_cadence.sql"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_app_login(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_029(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if path.name < "029_":                     # every migration before 029, none after it
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)


def _through_029(url, tmp_path):
    """Apply 029 and nothing after it (a later file may re-create the view again)."""
    through = tmp_path / "through"
    through.mkdir(exist_ok=True)
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if path.name < "030_":
            shutil.copy(path, through / path.name)
    return _bd_db.migrate(url, directory=through)


def _types(conn, table):
    return [tuple(r) for r in conn.execute(
        "select column_name, data_type from information_schema.columns where table_schema = 'bd'"
        " and table_name = %s order by ordinal_position", (table,)).fetchall()]


def _columns(conn, table):
    return [t[0] for t in _types(conn, table)]


def _seed(conn):
    """Avery's two BD accounts, each with Dana-like history: a live talk on Jun 1 and voicemails on Jul 1
    and Aug 1. Woken Co was restored on Nov 2; Steady Co was never archived."""
    avery = conn.execute("insert into bd.users (email, name, role) values"
                         " ('avery.quill@example.com', 'Avery Quill', 'salesperson') returning id").fetchone()[0]
    people = {}
    for name, fresh in (("Woken Co", "2026-11-02"), ("Steady Co", None)):
        co = conn.execute("insert into bd.companies (name, normalized_name, cadence_from) values (%s, %s, %s)"
                          " returning id", (name, name.lower(), fresh)).fetchone()[0]
        cid = conn.execute("insert into bd.contacts (company_id, name, owner_id) values (%s, %s, %s) returning id",
                           (co, "Dana " + name, avery)).fetchone()[0]
        for kind, outcome, day in (("call", "answered", "2026-06-01"), ("voicemail", "voicemail", "2026-07-01"),
                                   ("voicemail", "voicemail", "2026-08-01")):
            conn.execute("insert into bd.interactions (contact_id, kind, outcome, occurred_at, provider)"
                         " values (%s, %s, %s, %s, 'manual')", (cid, kind, outcome, day + "T16:00:00Z"))
        people[name] = cid
    return people


def _cadence(conn, cid):
    r = conn.execute("select next_due_date, cadence_status, attempts_since_live from bd.contacts_summary"
                     " where id = %s", (cid,)).fetchone()
    return (r[0].isoformat() if r[0] else None, r[1], r[2])


def test_029_keeps_every_column_in_its_place_and_adds_cadence_from_at_the_end(fresh_db, tmp_path):
    _before_029(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        conn.execute("set bd.today = '2026-11-04'")
        people = _seed(conn)
        view_types = _types(conn, "contacts_summary")
        tables = {t: _types(conn, t) for t in ("companies", "contacts", "interactions")}
        rows = conn.execute("select * from bd.contacts order by id").fetchall()
        assert "cadence_from" not in [c for c, _ in view_types]
        # Before 029 the restore day is stored but not read: both are behind, with two tries.
        assert _cadence(conn, people["Woken Co"]) == _cadence(conn, people["Steady Co"]) == \
            ("2026-08-31", "behind", 2)

    assert _through_029(fresh_db, tmp_path) == [FILE]

    with _bd_db.connect(fresh_db) as conn:
        conn.execute("set bd.today = '2026-11-04'")
        assert _types(conn, "contacts_summary") == view_types + [("cadence_from", "date")], \
            "every column keeps its name, place and type; one more at the end"
        assert {t: _types(conn, t) for t in tables} == tables, "no table changes"
        assert conn.execute("select * from bd.contacts order by id").fetchall() == rows, "every row is kept"
        assert _cadence(conn, people["Woken Co"]) == ("2027-02-01", "on_track", 0), "fresh from the restore day"
        assert _cadence(conn, people["Steady Co"]) == ("2026-08-31", "behind", 2), "never archived: unchanged"
    assert _through_029(fresh_db, tmp_path) == []          # applied once


def test_bd_app_still_reads_the_view(fresh_db, tmp_path):
    _through_029(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        people = _seed(conn)
    with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:
        app.execute("set bd.today = '2026-11-04'")
        got = app.execute("select cadence_from from bd.contacts_summary where id = %s",
                          (people["Woken Co"],)).fetchone()[0]
        assert got.isoformat() == "2026-11-02"


def test_the_view_keeps_the_archive_and_the_primary_of_the_files_before_it(fresh_db, tmp_path):
    """028's archived_at (the company's) and 026's is_primary survive the re-creation."""
    _through_029(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        people = _seed(conn)
        cid = people["Steady Co"]
        conn.execute("update bd.contacts set primary_at = now() where id = %s", (cid,))
        conn.execute("update bd.companies set archived_at = now() where id = (select company_id from bd.contacts"
                     " where id = %s)", (cid,))
        r = conn.execute("select archived_at is not null, is_primary from bd.contacts_summary where id = %s",
                         (cid,)).fetchone()
        assert tuple(r) == (True, True)
