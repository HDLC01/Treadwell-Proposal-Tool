"""Migration 026 (Primary contacts, #1015, spec #1009) on a database that already holds accounts with a
Starred contact, the way it reaches prod (by hand, with bd.migrate) and staging (the regenerated
schema_pg.sql).

026 is additive: contacts gain primary_at and primary_by (who marked them, set null when that user goes),
contacts_summary is re-created with ONE column more at the end, is_primary, and every column it had keeps
its name, place and type. The one Starred contact per company (companies.starred_contact_id, 014) becomes
a Primary contact, but only while that person is still at that company: a star on someone who moved
counted nowhere and is not copied. Who starred them, and when, comes from their latest contact_starred
event. starred_contact_id stays as it was, inert. All data is made up (example.com addresses).
"""
from __future__ import annotations

import shutil

import pytest

import _bd_db
from bd.ops import cutover

FILE = "026_primary_contacts.sql"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_app_login(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_026(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if path.name < "026_":                     # every migration before 026, none after it (#1017: 027)
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)


def _through_026(url, tmp_path):
    """Apply 026 and nothing after it (#1017: 027 changes the view again)."""
    through = tmp_path / "through"
    through.mkdir(exist_ok=True)
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if path.name < "027_":
            shutil.copy(path, through / path.name)
    return _bd_db.migrate(url, directory=through)


def _columns(conn, table):
    return [r[0] for r in conn.execute(
        "select column_name from information_schema.columns where table_schema = 'bd' and table_name = %s"
        " order by ordinal_position", (table,)).fetchall()]


def _types(conn, table):
    return [tuple(r) for r in conn.execute(
        "select column_name, data_type from information_schema.columns where table_schema = 'bd'"
        " and table_name = %s order by ordinal_position", (table,)).fetchall()]


def _seed(conn):
    """Avery's three accounts: Dana starred at Star Co 0 and still there; Lee starred at Star Co 1, then moved
    to Star Co 2 (the star stayed behind on Star Co 1); Star Co 2 has no star."""
    avery = conn.execute("insert into bd.users (email, name, role) values"
                         " ('avery.quill@example.com', 'Avery Quill', 'salesperson') returning id").fetchone()[0]
    cos = [conn.execute("insert into bd.companies (name, normalized_name) values (%s, %s) returning id",
                        ("Star Co %d" % k, "star co %d" % k)).fetchone()[0] for k in range(3)]
    dana = conn.execute("insert into bd.contacts (company_id, name, owner_id) values (%s, 'Dana Test', %s)"
                        " returning id", (cos[0], avery)).fetchone()[0]
    sam = conn.execute("insert into bd.contacts (company_id, name, owner_id) values (%s, 'Sam Test', %s)"
                       " returning id", (cos[0], avery)).fetchone()[0]
    lee = conn.execute("insert into bd.contacts (company_id, name, owner_id) values (%s, 'Lee Test', %s)"
                       " returning id", (cos[1], avery)).fetchone()[0]
    conn.execute("update bd.companies set starred_contact_id = %s where id = %s", (dana, cos[0]))
    conn.execute("update bd.companies set starred_contact_id = %s where id = %s", (lee, cos[1]))
    conn.execute("insert into bd.events (kind, actor_id, contact_id, data, at) values"
                 " ('contact_starred', %s, %s, '{}', '2026-12-01T15:00:00Z')", (avery, dana))
    conn.execute("update bd.contacts set company_id = %s where id = %s", (cos[2], lee))     # Lee moved
    return avery, cos, {"dana": dana, "sam": sam, "lee": lee}


def test_026_adds_primary_columns_and_the_views_is_primary_at_the_end(fresh_db, tmp_path):
    _before_026(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        conn.execute("set bd.today = '2026-12-15'")
        _seed(conn)
        contact_cols = _columns(conn, "contacts")
        view_types = _types(conn, "contacts_summary")
        contacts = conn.execute("select * from bd.contacts order by id").fetchall()
        companies = conn.execute("select * from bd.companies order by id").fetchall()
        view = conn.execute("select * from bd.contacts_summary order by id").fetchall()
        assert "primary_at" not in contact_cols and "is_primary" not in [c for c, _ in view_types]

    assert _through_026(fresh_db, tmp_path) == [FILE]

    with _bd_db.connect(fresh_db) as conn:
        conn.execute("set bd.today = '2026-12-15'")
        assert _columns(conn, "contacts") == contact_cols + ["primary_at", "primary_by"]
        assert [tuple(r)[:-2] for r in conn.execute("select * from bd.contacts order by id").fetchall()] == \
            [tuple(r) for r in contacts], "every contact keeps every value"
        assert [tuple(r) for r in conn.execute("select * from bd.companies order by id").fetchall()] == \
            [tuple(r) for r in companies], "starred_contact_id stays as it was, inert"
        assert _types(conn, "contacts_summary") == view_types + [("is_primary", "boolean")], \
            "every column keeps its name, place and type; is_primary at the end"
        assert [tuple(r)[:-1] for r in conn.execute("select * from bd.contacts_summary order by id").fetchall()] == \
            [tuple(r) for r in view], "every view row reads as before"
    assert _through_026(fresh_db, tmp_path) == []                  # applied once


def test_the_starred_person_still_there_is_copied_and_one_who_moved_is_not(fresh_db, tmp_path):
    _before_026(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        avery, _cos, p = _seed(conn)
    _through_026(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        got = {r[0]: (r[1], r[2], r[3]) for r in conn.execute(
            "select c.id, c.primary_at is not null, c.primary_by, cs.is_primary from bd.contacts c"
            " join bd.contacts_summary cs on cs.id = c.id").fetchall()}
        assert got[p["dana"]] == (True, avery, True), "copied, with who starred them"
        assert got[p["sam"]] == (False, None, False)
        assert got[p["lee"]] == (False, None, False), "the star stayed behind on Star Co 1: not copied"
        at = conn.execute("select primary_at from bd.contacts where id = %s", (p["dana"],)).fetchone()[0]
        assert at.isoformat().startswith("2026-12-01T15:00:00"), "when they were starred"


def test_primary_by_is_set_null_when_that_user_goes(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        avery, cos, p = _seed(conn)
        emery = conn.execute("insert into bd.users (email, name, role) values"
                             " ('emery.stoll@example.com', 'Emery Stoll', 'admin') returning id").fetchone()[0]
        conn.execute("update bd.contacts set primary_at = now(), primary_by = %s where id = %s", (emery, p["sam"]))
        conn.execute("delete from bd.users where id = %s", (emery,))
        assert conn.execute("select primary_at is not null, primary_by from bd.contacts where id = %s",
                            (p["sam"],)).fetchone() == (True, None)
        assert conn.execute("select is_primary from bd.contacts_summary where id = %s", (p["sam"],)).fetchone()[0] is True


def test_bd_app_marks_and_unmarks_a_primary_contact(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        avery, _cos, p = _seed(conn)
    with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:
        app.execute("update bd.contacts set primary_at = now(), primary_by = %s where id = %s", (avery, p["sam"]))
        assert app.execute("select count(*) from bd.contacts_summary where is_primary").fetchone()[0] == 1
        app.execute("update bd.contacts set primary_at = null, primary_by = null where id = %s", (p["sam"],))
        assert app.execute("select is_primary from bd.contacts_summary where id = %s", (p["sam"],)).fetchone()[0] is False


def test_the_cutover_map_knows_the_two_tool_only_columns():
    contacts = next(t for t in cutover.MAP if t.tool == "contacts")
    assert ("primary_at", cutover.TS) in contacts.tool_only and ("primary_by", cutover.BIGINT) in contacts.tool_only
