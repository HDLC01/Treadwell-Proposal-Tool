"""Migration 032 (Check the call, #1096, spec #1095) on a database that already holds calls, the way it reaches
prod (by hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

032 is additive:
  * call_checks, one row per Recorded call, keyed by the call and deleted with it: waiting (accepted_at null)
    or checked (accepted_at set; accepted_by the person who pressed Accept, null when nobody did), who last
    edited it and when, and the first transcript (kept once, when the transcript is first changed);
  * every Recorded call already in the CRM (both providers: the Call recorder's and Record a Call's) gets a
    row marked checked by nobody, so only calls filed after the release wait (Q7);
  * ai_recommendations.status gains 'held' (Claude's step on a call that waits for its check), and the table
    gains `promised` (the contact asked for that day), so a held step keeps what Option B needs at Accept;
    a partial index finds a call's held step by the call (every timeline row looks it up).
No existing row is changed or deleted. bd_app gets the new table through grants.sql. All data is made up
(example.com addresses).
"""
from __future__ import annotations

import shutil

import psycopg
import pytest

import _bd_db
from bd.ops import cutover, fixture_seed

FILE = "032_call_checks.sql"
# Later migrations that change call_checks (035 Redo summary, #1098): they need 032 first, so they run after it.
LATER = ("035_call_redo.sql",)
CHECK_COLUMNS = ["interaction_id", "accepted_at", "accepted_by", "edited_at", "edited_by", "first_transcript",
                 "created_at"]


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_app_login(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_032(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        # Every other migration, a later one too (033 and on), but not those that change call_checks (LATER).
        if path.name != FILE and path.name not in LATER:
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)


def _columns(conn, table):
    return [r[0] for r in conn.execute(
        "select column_name from information_schema.columns where table_schema = 'bd' and table_name = %s"
        " order by ordinal_position", (table,)).fetchall()]


def _seed(conn):
    """Avery, Dana at a company, and four calls on Dana: a Call recorder one, a Record a Call one, a typed
    one and a phone system's. Returns (avery, dana, {name: interaction id})."""
    avery = conn.execute("insert into bd.users (email, name, role) values ('avery.quill@example.com', 'Avery Quill',"
                         " 'salesperson') returning id").fetchone()[0]
    co = conn.execute("insert into bd.companies (name, normalized_name) values ('Check Test Co', 'check test co')"
                      " returning id").fetchone()[0]
    dana = conn.execute("insert into bd.contacts (company_id, name, owner_id) values (%s, 'Dana Test', %s)"
                        " returning id", (co, avery)).fetchone()[0]
    ids = {}
    for name, provider, ext in (("recorder", "treadwell-recorder", "1:R-1"), ("record", "record-a-call", "1:A-1"),
                                ("typed", "manual", None), ("phone", "quo", "AC1")):
        ids[name] = conn.execute(
            "insert into bd.interactions (contact_id, kind, direction, outcome, occurred_at, user_id, provider,"
            " external_id, transcript) values (%s, 'call', 'out', 'answered', now(), %s, %s, %s, 'Hi.') returning id",
            (dana, avery, provider, ext)).fetchone()[0]
    return avery, dana, ids


def test_032_adds_the_check_table_marks_every_recorded_call_checked_and_keeps_every_row(fresh_db, tmp_path):
    _before_032(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        _avery, dana, ids = _seed(conn)
        conn.execute("insert into bd.ai_recommendations (contact_id, interaction_id, action, source, status)"
                     " values (%s, %s, 'Call Dana', 'ai', 'pending')", (dana, ids["recorder"]))
        before = {t: conn.execute("select * from bd.%s order by 1" % t).fetchall()
                  for t in ("users", "companies", "contacts", "interactions")}
        recs = conn.execute("select id, contact_id, interaction_id, action, source, status from bd.ai_recommendations"
                            " order by id").fetchall()
    assert _bd_db.migrate(fresh_db) == [FILE, *LATER]
    with _bd_db.connect(fresh_db) as conn:
        for t, rows in before.items():
            assert conn.execute("select * from bd.%s order by 1" % t).fetchall() == rows, t
        assert conn.execute("select id, contact_id, interaction_id, action, source, status from bd.ai_recommendations"
                            " order by id").fetchall() == recs
        assert conn.execute("select bool_and(promised = false) from bd.ai_recommendations").fetchone()[0] is True
        # 032's own columns first (035 adds two after them).
        assert _columns(conn, "call_checks")[:len(CHECK_COLUMNS)] == CHECK_COLUMNS
        # Both providers' calls are checked, by nobody; a typed call and a phone system's have no check.
        rows = conn.execute("select interaction_id, accepted_at is not null, accepted_by from bd.call_checks"
                            " order by interaction_id").fetchall()
        assert rows == [(ids["recorder"], True, None), (ids["record"], True, None)]
        grants = {r[0] for r in conn.execute(
            "select privilege_type from information_schema.role_table_grants"
            " where table_schema = 'bd' and table_name = 'call_checks' and grantee = 'bd_app'").fetchall()}
        assert grants == {"SELECT", "INSERT", "UPDATE", "DELETE"}
    assert _bd_db.migrate(fresh_db) == []                         # applied once


def test_a_check_goes_with_its_call_and_a_person_stays_named(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        avery, _dana, ids = _seed(conn)
        conn.execute("insert into bd.call_checks (interaction_id) values (%s)", (ids["typed"],))
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute("insert into bd.call_checks (interaction_id) values (%s)", (ids["typed"],))
    with _bd_db.connect(fresh_db) as conn, pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("update bd.call_checks set accepted_by = %s where interaction_id = %s", (avery, ids["typed"]))
    with _bd_db.connect(fresh_db) as conn, pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("update bd.call_checks set edited_by = %s where interaction_id = %s", (avery, ids["typed"]))
    with _bd_db.connect(fresh_db) as conn:
        conn.execute("delete from bd.interactions where id = %s", (ids["recorder"],))
        assert conn.execute("select count(*) from bd.call_checks where interaction_id = %s",
                            (ids["recorder"],)).fetchone()[0] == 0


def test_a_held_suggestion_is_allowed_and_a_made_up_status_is_not(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        _avery, dana, ids = _seed(conn)
        conn.execute("insert into bd.ai_recommendations (contact_id, interaction_id, action, source, status, promised)"
                     " values (%s, %s, 'Call Dana', 'ai', 'held', true)", (dana, ids["record"]))
    with _bd_db.connect(fresh_db) as conn, pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("insert into bd.ai_recommendations (contact_id, action, source, status)"
                     " values (%s, 'Call Dana', 'ai', 'later')", (dana,))


def test_a_calls_held_step_is_found_by_an_index_on_the_call(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        [(definition,)] = conn.execute(
            "select indexdef from pg_indexes where schemaname = 'bd' and indexname = 'ai_recommendations_held_idx'"
        ).fetchall()
    assert "(interaction_id)" in definition and "WHERE (status = 'held'::text)" in definition, definition


def test_bd_app_files_and_accepts_a_check(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        avery, _dana, ids = _seed(conn)
    with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:
        app.execute("insert into bd.call_checks (interaction_id) values (%s)", (ids["typed"],))
        app.execute("update bd.call_checks set accepted_at = now(), accepted_by = %s where interaction_id = %s",
                    (avery, ids["typed"]))
        assert app.execute("select accepted_by from bd.call_checks where interaction_id = %s",
                           (ids["typed"],)).fetchone()[0] == avery


def test_the_test_reset_and_the_cut_over_know_the_table():
    """The tests' reset empties it (before interactions and users); it has no identity column. The cut-over
    lists it with the tables only schema bd has, and ai_recommendations' new column as schema bd's own."""
    tables = fixture_seed.APP_TABLES
    assert "call_checks" in tables
    assert tables.index("call_checks") < min(tables.index(t) for t in ("interactions", "users"))
    assert "call_checks" not in fixture_seed.IDENTITY_TABLES
    t = next(t for t in cutover.TOOL_ONLY_TABLES if t.tool == "call_checks")
    assert [c for c, _type in t.columns][:len(CHECK_COLUMNS)] == CHECK_COLUMNS
    recs = next(t for t in cutover.MAP if t.tool == "ai_recommendations")
    assert ("promised", cutover.BOOL) in recs.tool_only
