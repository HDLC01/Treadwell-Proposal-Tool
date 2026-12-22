"""Migration 035 (Redo summary, #1098, spec #1095) on a database that already holds checked and edited calls, the
way it reaches prod (by hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

035 is additive: two new columns on call_checks.
  * transcript_changed (default false): a person changed the transcript since the summary worker last finished
    with the call. Redo summary shows only while it is true (open question 7, Hanz: yes). A call whose transcript
    was edited before 035 (#1097, staging only: its first transcript kept) after its summary run was done, or with
    no run, starts true.
  * redo_at (null): when someone last pressed Redo summary, so the call says Claude is writing a NEW summary.
No existing row is changed otherwise or deleted. bd_app keeps its privileges on the table (grants.sql). All data
is made up (example.com addresses).
"""
from __future__ import annotations

import shutil

import pytest

import _bd_db
from bd.ops import cutover

FILE = "035_call_redo.sql"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_app_login(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_035(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if path.name != FILE:          # every other migration, a later one too
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)


def _seed(conn):
    """Avery, Dana, and four Recorded calls on Dana: one checked and never edited, one whose transcript was fixed
    after its summary (its first transcript kept), one whose transcript was fixed before Claude's summary was
    written, and one whose summary alone was edited. Returns (avery, {name: id})."""
    avery = conn.execute("insert into bd.users (email, name, role) values ('avery.quill@example.com', 'Avery Quill',"
                         " 'salesperson') returning id").fetchone()[0]
    co = conn.execute("insert into bd.companies (name, normalized_name) values ('Redo Test Co', 'redo test co')"
                      " returning id").fetchone()[0]
    dana = conn.execute("insert into bd.contacts (company_id, name, owner_id) values (%s, 'Dana Test', %s)"
                        " returning id", (co, avery)).fetchone()[0]
    ids = {}
    for n, name in enumerate(("plain", "fixed", "early", "said")):
        ids[name] = conn.execute(
            "insert into bd.interactions (contact_id, kind, direction, outcome, occurred_at, user_id, provider,"
            " external_id, transcript, summary) values (%s, 'call', 'out', 'answered', now(), %s, 'record-a-call',"
            " %s, 'Hi.', 'A call.') returning id", (dana, avery, "1:A-%d" % n)).fetchone()[0]
        conn.execute("insert into bd.call_checks (interaction_id, accepted_at) values (%s, now())"
                     " on conflict (interaction_id) do nothing", (ids[name],))
        conn.execute("insert into bd.call_summary_runs (interaction_id, attempts, done_at)"
                     " values (%s, 1, '2026-12-21 14:00+00')", (ids[name],))
    conn.execute("update bd.call_summary_runs set done_at = '2026-12-21 18:00+00' where interaction_id = %s",
                 (ids["early"],))
    conn.execute("update bd.call_checks set edited_at = '2026-12-21 15:00+00', edited_by = %s,"
                 " first_transcript = 'Hi there.' where interaction_id = %s", (avery, ids["early"]))
    conn.execute("update bd.call_checks set edited_at = '2026-12-21 15:00+00', edited_by = %s,"
                 " first_transcript = 'Hi there.' where interaction_id = %s", (avery, ids["fixed"]))
    conn.execute("update bd.call_checks set edited_at = '2026-12-21 16:00+00', edited_by = %s"
                 " where interaction_id = %s", (avery, ids["said"]))
    return avery, ids


def _columns(conn, table):
    return [r[0] for r in conn.execute(
        "select column_name from information_schema.columns where table_schema = 'bd' and table_name = %s"
        " order by ordinal_position", (table,)).fetchall()]


def test_035_adds_the_two_columns_backfills_a_fixed_transcript_and_keeps_every_row(fresh_db, tmp_path):
    _before_035(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        _avery, ids = _seed(conn)
        before = {t: conn.execute("select * from bd.%s order by 1" % t).fetchall()
                  for t in ("users", "companies", "contacts", "interactions", "call_checks")}
    assert _bd_db.migrate(fresh_db) == [FILE]
    with _bd_db.connect(fresh_db) as conn:
        for t in ("users", "companies", "contacts", "interactions"):
            assert conn.execute("select * from bd.%s order by 1" % t).fetchall() == before[t], t
        assert _columns(conn, "call_checks")[-2:] == ["transcript_changed", "redo_at"]
        old = [tuple(r) for r in before["call_checks"]]
        assert [tuple(r)[:len(old[0])] for r in conn.execute("select * from bd.call_checks order by 1")] == old
        got = dict(conn.execute("select interaction_id, transcript_changed from bd.call_checks").fetchall())
        assert got[ids["plain"]] is False
        assert got[ids["fixed"]] is True, "fixed after its summary: Redo summary shows"
        assert got[ids["early"]] is False, "Claude's summary was written after the fix"
        assert got[ids["said"]] is False, "a summary edit is not a transcript edit"
        assert conn.execute("select count(*) from bd.call_checks where redo_at is not null").fetchone()[0] == 0
        grants = {r[0] for r in conn.execute(
            "select privilege_type from information_schema.role_table_grants"
            " where table_schema = 'bd' and table_name = 'call_checks' and grantee = 'bd_app'").fetchall()}
        assert grants == {"SELECT", "INSERT", "UPDATE", "DELETE"}
    assert _bd_db.migrate(fresh_db) == []                         # applied once


def test_bd_app_writes_the_new_columns(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        _avery, ids = _seed(conn)
    with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:
        app.execute("update bd.call_checks set transcript_changed = true, redo_at = now(), accepted_at = null"
                    " where interaction_id = %s", (ids["plain"],))
        row = app.execute("select transcript_changed, redo_at, accepted_at from bd.call_checks"
                          " where interaction_id = %s", (ids["plain"],)).fetchone()
        assert row[0] is True and row[1] is not None and row[2] is None


def test_the_cut_over_carries_the_new_columns():
    t = next(t for t in cutover.TOOL_ONLY_TABLES if t.tool == "call_checks")
    assert t.columns[-2:] == (("transcript_changed", cutover.BOOL), ("redo_at", cutover.TS))
