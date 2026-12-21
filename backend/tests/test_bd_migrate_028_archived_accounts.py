"""Migration 028 (Archived accounts, #1017, spec #1009) on a database that already holds per-person archives,
the way it reaches prod (by hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

028 is additive: companies gain archived_at, archived_by (set null when that user goes), archive_reason and
cadence_from; contacts_summary is re-created with every column keeping its name, place and type, and only
its archived_at now reads the COMPANY's archive. Staging data: a company whose every person was archived
becomes an Archived account (the latest archive time, by whom and why, from the latest "archived" event);
every other per-person archive is cleared. All data is made up (example.com addresses).
"""
from __future__ import annotations

import shutil

import pytest

import _bd_db
from bd.ops import cutover

FILE = "028_archived_accounts.sql"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_app_login(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_028(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if path.name < "028_":                     # every migration before 028, none after it
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)


def _through_028(url, tmp_path):
    """Apply 028 and nothing after it (#1018: 029 re-creates the view with one column more)."""
    through = tmp_path / "through"
    through.mkdir(exist_ok=True)
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if path.name < "029_":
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
    """Avery's three accounts, the staging way (per-person archives):
       Sleepy Co: both people archived (Dana on Dec 1, Sam on Dec 3, by Emery, "Call us next year").
       Half Co:   Lee archived, Kim not.
       Live Co:   nobody archived."""
    avery = conn.execute("insert into bd.users (email, name, role) values"
                         " ('avery.quill@example.com', 'Avery Quill', 'salesperson') returning id").fetchone()[0]
    emery = conn.execute("insert into bd.users (email, name, role) values"
                         " ('emery.stoll@example.com', 'Emery Stoll', 'admin') returning id").fetchone()[0]
    cos = {}
    for name in ("Sleepy Co", "Half Co", "Live Co"):
        cos[name] = conn.execute("insert into bd.companies (name, normalized_name) values (%s, %s) returning id",
                                 (name, name.lower())).fetchone()[0]

    def person(name, co, archived=None):
        return conn.execute("insert into bd.contacts (company_id, name, owner_id, archived_at) values (%s, %s, %s, %s)"
                            " returning id", (cos[co], name, avery, archived)).fetchone()[0]
    p = {"dana": person("Dana Test", "Sleepy Co", "2026-12-01T15:00:00Z"),
         "sam": person("Sam Test", "Sleepy Co", "2026-12-03T16:00:00Z"),
         "lee": person("Lee Test", "Half Co", "2026-12-02T15:00:00Z"),
         "kim": person("Kim Test", "Half Co"),
         "jo": person("Jo Test", "Live Co")}
    for who, actor, at, why in ((p["dana"], avery, "2026-12-01T15:00:00Z", "Old reason"),
                                (p["sam"], emery, "2026-12-03T16:00:00Z", " Call us next year "),
                                (p["lee"], avery, "2026-12-02T15:00:00Z", None)):
        conn.execute("insert into bd.events (kind, actor_id, contact_id, detail, data, at) values"
                     " ('archived', %s, %s, %s, '{}', %s)", (actor, who, why, at))
    return {"avery": avery, "emery": emery}, cos, p


def test_028_adds_the_company_columns_and_keeps_the_views_columns(fresh_db, tmp_path):
    _before_028(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        conn.execute("set bd.today = '2026-12-15'")
        _seed(conn)
        company_cols = _columns(conn, "companies")
        contact_cols = _columns(conn, "contacts")
        view_types = _types(conn, "contacts_summary")
        assert "archived_at" not in company_cols

    assert _through_028(fresh_db, tmp_path) == [FILE]

    with _bd_db.connect(fresh_db) as conn:
        conn.execute("set bd.today = '2026-12-15'")
        assert _columns(conn, "companies") == company_cols + ["archived_at", "archived_by", "archive_reason",
                                                               "cadence_from"]
        assert _columns(conn, "contacts") == contact_cols, "contacts keeps archived_at, inert"
        assert _types(conn, "contacts_summary") == view_types, "every column keeps its name, place and type"
        types = dict(_types(conn, "companies"))
        assert (types["archived_at"], types["archived_by"], types["archive_reason"], types["cadence_from"]) == \
            ("timestamp with time zone", "bigint", "text", "date")
    assert _through_028(fresh_db, tmp_path) == []          # applied once


def test_a_fully_archived_company_becomes_an_archived_account_and_a_partly_archived_one_is_cleared(fresh_db, tmp_path):
    _before_028(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        users, cos, p = _seed(conn)
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        conn.execute("set bd.today = '2026-12-15'")
        got = {r[0]: r[1:] for r in conn.execute(
            "select name, archived_at is not null, archived_by, archive_reason, cadence_from"
            " from bd.companies order by id").fetchall()}
        assert got["Sleepy Co"] == (True, users["emery"], "Call us next year", None), \
            "the latest archive's time, who and why"
        assert got["Half Co"] == (False, None, None, None)
        assert got["Live Co"] == (False, None, None, None)
        at = conn.execute("select archived_at from bd.companies where id = %s", (cos["Sleepy Co"],)).fetchone()[0]
        assert at.isoformat().startswith("2026-12-03T16:00:00"), "the latest of the people's archive times"
        people = {r[0]: r[1] for r in conn.execute("select id, archived_at is not null from bd.contacts").fetchall()}
        assert people[p["lee"]] is False, "a per-person archive at a company that stays live is cleared"
        assert people[p["kim"]] is False and people[p["jo"]] is False
        view = {r[0]: r[1] for r in conn.execute("select id, archived_at from bd.contacts_summary").fetchall()}
        assert view[p["dana"]] == view[p["sam"]] == at, "the view reads the company's archive"
        assert view[p["lee"]] is None and view[p["kim"]] is None and view[p["jo"]] is None


def test_the_view_follows_the_company_not_the_person(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        _users, cos, p = _seed(conn)
        conn.execute("update bd.contacts set archived_at = now() where id = %s", (p["jo"],))
        assert conn.execute("select archived_at from bd.contacts_summary where id = %s",
                            (p["jo"],)).fetchone()[0] is None, "a person's own archived_at is inert"
        conn.execute("update bd.companies set archived_at = now() where id = %s", (cos["Half Co"],))
        assert conn.execute("select count(*) from bd.contacts_summary where company_id = %s and archived_at is not null",
                            (cos["Half Co"],)).fetchone()[0] == 2


def test_archived_by_is_set_null_when_that_user_goes(fresh_db, tmp_path):
    _before_028(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        users, cos, _p = _seed(conn)
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        conn.execute("delete from bd.events where actor_id = %s", (users["emery"],))
        conn.execute("delete from bd.users where id = %s", (users["emery"],))
        assert conn.execute("select archived_at is not null, archived_by from bd.companies where id = %s",
                            (cos["Sleepy Co"],)).fetchone() == (True, None)


def test_bd_app_archives_and_restores_a_company(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        users, cos, _p = _seed(conn)
    with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:
        app.execute("update bd.companies set archived_at = now(), archived_by = %s, archive_reason = 'x' where id = %s",
                    (users["avery"], cos["Live Co"]))
        app.execute("update bd.companies set archived_at = null, archived_by = null, archive_reason = null,"
                    " cadence_from = '2026-12-15' where id = %s", (cos["Live Co"],))
        assert app.execute("select cadence_from from bd.companies where id = %s",
                           (cos["Live Co"],)).fetchone()[0].isoformat() == "2026-12-15"


def test_the_cutover_map_knows_the_four_tool_only_columns():
    companies = next(t for t in cutover.MAP if t.tool == "companies")
    for col in (("archived_at", cutover.TS), ("archived_by", cutover.BIGINT), ("archive_reason", cutover.TEXT),
                ("cadence_from", cutover.DATE)):
        assert col in companies.tool_only


def test_a_cleared_person_archive_reopens_their_rows_this_week_and_later(fresh_db, tmp_path):
    """The old per-person archive snoozed the person's open tasks on EVERY week with closed_by_archive.
    028 clears the archive of a person whose company stays live, so their rows must not keep reading
    "Archived" (This Week then says to restore a company that is not archived, with no Undo): this week's
    and later weeks' rows reopen, an earlier week's stay closed, and the flag goes on all of them, as the
    old Restore did. People at a company that becomes an Archived account keep theirs, for its Restore."""
    _before_028(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        users, _cos, p = _seed(conn)
        this_week = conn.execute("select bd.bd_today() - (extract(isodow from bd.bd_today())::int - 1)").fetchone()[0]

        def batch(week):
            return conn.execute("insert into bd.task_batches (owner_id, week_start, kind) values (%s, %s, 'friday')"
                                " returning id", (users["avery"], week)).fetchone()[0]
        weeks = {"before": batch(this_week.fromordinal(this_week.toordinal() - 7)), "this": batch(this_week),
                 "after": batch(this_week.fromordinal(this_week.toordinal() + 7))}

        def task(week, who, status="snoozed", by_archive=True):
            return conn.execute("insert into bd.tasks (batch_id, contact_id, kind, status, closed_by_archive)"
                                " values (%s, %s, 'followup', %s, %s) returning id",
                                (weeks[week], p[who], status, by_archive)).fetchone()[0]
        t = {"lee_before": task("before", "lee"), "lee_this": task("this", "lee"), "lee_after": task("after", "lee"),
             "dana_this": task("this", "dana"), "kim_this": task("this", "kim", by_archive=False)}
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        got = {r[0]: (r[1], r[2]) for r in conn.execute(
            "select id, status, closed_by_archive from bd.tasks").fetchall()}
    assert got[t["lee_this"]] == ("open", False), "this week's row reopens"
    assert got[t["lee_after"]] == ("open", False), "a later week's row reopens"
    assert got[t["lee_before"]] == ("snoozed", False), "an earlier week stays closed, without the archive mark"
    assert got[t["dana_this"]] == ("snoozed", True), "an Archived account's rows wait for its Restore"
    assert got[t["kim_this"]] == ("snoozed", False), "a row snoozed some other way is left alone"
