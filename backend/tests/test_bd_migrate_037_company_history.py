"""Migration 037 (Company history, #1175, spec #1140) on a database that already holds live rows, the way it
reaches prod (by hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

037 gives every logged entry the account its person was at when it was saved (interactions.company_id), and the
two shared draft lines the same inside data.company_id. The database stamps both on insert; the backfill takes
each person's current company, except that a merge made before 037 and not undone says the lines saved before it
were saved at the account merged away. All data is made up (example.com addresses).
"""
from __future__ import annotations

import json
import shutil
import threading
import time

import pytest

import _bd_db

FILE = "037_company_history.sql"
DRAFTS = ("email_drafted", "no_answer_email_drafted")


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_app_login(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _copy(tmp_path, name, keep):
    out = tmp_path / name
    out.mkdir(exist_ok=True)
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if keep(path.name):
            shutil.copy(path, out / path.name)
    return out


def _before(url, tmp_path):
    _bd_db.migrate(url, directory=_copy(tmp_path, "older", lambda n: n < FILE))


def _through(url, tmp_path):
    return _bd_db.migrate(url, directory=_copy(tmp_path, "through", lambda n: n <= FILE))


def _company(conn, name):
    return conn.execute("insert into bd.companies (name, normalized_name) values (%s, %s) returning id",
                        (name, name.lower())).fetchone()[0]


def _person(conn, company, name):
    return conn.execute("insert into bd.contacts (company_id, name) values (%s, %s) returning id",
                        (company, name)).fetchone()[0]


def _entry(conn, contact, saved, kind="note"):
    return conn.execute("insert into bd.interactions (contact_id, kind, occurred_at, created_at) values"
                        " (%s, %s, %s, %s) returning id", (contact, kind, saved, saved)).fetchone()[0]


def _draft(conn, contact, saved, kind="email_drafted"):
    return conn.execute("insert into bd.events (kind, contact_id, data, at) values (%s, %s, '{\"n\": 1}', %s)"
                        " returning id", (kind, contact, saved)).fetchone()[0]


def _merged(conn, loser, into, people, at, undone=False):
    data = {"company_id": loser, "into": into, "contacts": people, "people": len(people)}
    eid = conn.execute("insert into bd.events (kind, data, at) values ('company_merged', %s::jsonb, %s) returning id",
                       (json.dumps(data), at)).fetchone()[0]
    if undone:
        conn.execute("insert into bd.events (kind, data) values ('company_merge_undone', %s::jsonb)",
                     (json.dumps({"merge_id": eid, "company_id": loser, "into": into}),))
    else:
        conn.execute("update bd.companies set merged_into = %s, merged_at = %s where id = %s", (into, at, loser))
    return eid


def _stamp(conn, entry):
    return conn.execute("select company_id from bd.interactions where id = %s", (entry,)).fetchone()[0]


def _line(conn, event):
    return conn.execute("select data from bd.events where id = %s", (event,)).fetchone()[0]


def _seed(conn):
    """Aco merged into Bco (Feb), Bco into Cco (Apr): Ann came all the way, Ben was at Bco from the start. Mia
    was moved by hand to Hand Co. Ula's merge (Undone Co into Cco) was undone."""
    co = {n: _company(conn, n) for n in ("Aco", "Bco", "Cco", "Old Co", "Hand Co", "Undone Co")}
    who = {"ann": _person(conn, co["Cco"], "Ann Example"), "ben": _person(conn, co["Cco"], "Ben Example"),
           "mia": _person(conn, co["Hand Co"], "Mia Example"), "ula": _person(conn, co["Undone Co"], "Ula Example")}
    rows = {}
    for key, person, saved in (("ann_a", "ann", "2026-01-10T15:00:00Z"), ("ann_b", "ann", "2026-03-10T15:00:00Z"),
                               ("ann_c", "ann", "2026-05-10T15:00:00Z"), ("ben_b", "ben", "2026-01-10T15:00:00Z"),
                               ("ben_c", "ben", "2026-05-10T15:00:00Z"), ("mia", "mia", "2026-01-10T15:00:00Z"),
                               ("ula", "ula", "2026-01-10T15:00:00Z")):
        rows[key] = _entry(conn, who[person], saved)
    lines = {"ann_a": _draft(conn, who["ann"], "2026-01-11T15:00:00Z"),
             "ann_b": _draft(conn, who["ann"], "2026-03-11T15:00:00Z", "no_answer_email_drafted"),
             "mia": _draft(conn, who["mia"], "2026-01-11T15:00:00Z"),
             "other": _draft(conn, who["mia"], "2026-01-11T15:00:00Z", "owner_changed")}
    _merged(conn, co["Aco"], co["Bco"], [who["ann"]], "2026-02-01T15:00:00Z")
    _merged(conn, co["Bco"], co["Cco"], [who["ann"], who["ben"]], "2026-04-01T15:00:00Z")
    _merged(conn, co["Undone Co"], co["Cco"], [who["ula"]], "2026-03-01T15:00:00Z", undone=True)
    return co, who, rows, lines


def test_037_backfills_every_entry_and_draft_line_and_keeps_every_row(fresh_db, tmp_path):
    _before(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        co, who, rows, lines = _seed(conn)
        before = {t: conn.execute("select to_jsonb(x) from bd.%s x order by id" % t).fetchall()
                  for t in ("companies", "contacts", "interactions", "events")}
        views = conn.execute("select table_name, column_name from information_schema.columns c where table_schema"
                             " = 'bd' and table_name in (select table_name from information_schema.views where"
                             " table_schema = 'bd') order by 1, ordinal_position").fetchall()

    assert _through(fresh_db, tmp_path) == [FILE]

    with _bd_db.connect(fresh_db) as conn:
        want = {"ann_a": "Aco", "ann_b": "Bco", "ann_c": "Cco", "ben_b": "Bco", "ben_c": "Cco", "mia": "Hand Co",
                "ula": "Undone Co"}
        assert {k: _stamp(conn, rows[k]) for k in want} == {k: co[v] for k, v in want.items()}
        assert conn.execute("select count(*) from bd.interactions where company_id is null").fetchone()[0] == 0
        assert _line(conn, lines["ann_a"]) == {"n": 1, "company_id": co["Aco"]}
        assert _line(conn, lines["ann_b"]) == {"n": 1, "company_id": co["Bco"]}
        assert _line(conn, lines["mia"]) == {"n": 1, "company_id": co["Hand Co"]}
        assert _line(conn, lines["other"]) == {"n": 1}, "only the two draft lines record an account"
        for t, old in before.items():
            now = conn.execute("select to_jsonb(x) from bd.%s x order by id" % t).fetchall()
            assert len(now) == len(old), t
            for (a,), (b,) in zip(old, now):
                if t == "interactions":
                    b.pop("company_id")
                if t == "events" and a["kind"] in DRAFTS:
                    b["data"].pop("company_id")
                assert a == b, t
        assert conn.execute("select table_name, column_name from information_schema.columns c where table_schema"
                            " = 'bd' and table_name in (select table_name from information_schema.views where"
                            " table_schema = 'bd') order by 1, ordinal_position").fetchall() == views
        names = {r[0] for r in conn.execute("select indexname from pg_indexes where schemaname = 'bd'")}
        assert {"interactions_company_idx", "events_draft_company_idx"} <= names
    assert _through(fresh_db, tmp_path) == []          # applied once


def test_the_database_stamps_new_rows_and_never_rewrites_them(fresh_db, tmp_path):
    _through(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        a, b = _company(conn, "Aco"), _company(conn, "Bco")
        ann = _person(conn, a, "Ann Example")
    with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:           # bd_app: the grants are enough
        early = _entry(app, ann, "2020-01-01T15:00:00Z")                  # dated long ago: still today's account
        lines = [_draft(app, ann, "2026-05-01T15:00:00Z", kind) for kind in DRAFTS]
        added = _draft(app, ann, "2026-05-01T15:00:00Z", "owner_changed")
        assert _stamp(app, early) == a
        assert [_line(app, e)["company_id"] for e in lines] == [a, a]
        assert "company_id" not in _line(app, added)
        app.execute("update bd.contacts set company_id = %s where id = %s", (b, ann))
        app.execute("update bd.interactions set summary = 'edited' where id = %s", (early,))
        assert _stamp(app, early) == a and _line(app, lines[0])["company_id"] == a
        assert _stamp(app, _entry(app, ann, "2020-01-01T15:00:00Z")) == b


def test_an_entry_saved_during_a_move_waits_and_gets_the_new_account(fresh_db, tmp_path):
    _through(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        a, b = _company(conn, "Aco"), _company(conn, "Bco")
        ann = _person(conn, a, "Ann Example")
    got = {}

    def save():
        with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:
            got["stamp"] = _stamp(app, _entry(app, ann, "2026-05-01T15:00:00Z"))

    with _bd_db.connect(fresh_db, autocommit=False) as mover:
        mover.execute("update bd.contacts set company_id = %s where id = %s", (b, ann))
        thread = threading.Thread(target=save)
        thread.start()
        time.sleep(0.5)
        assert thread.is_alive(), "the save waits for the move"
        mover.commit()
    thread.join(10)
    assert got == {"stamp": b}


def test_a_merge_and_an_entry_at_the_same_moment_never_deadlock(fresh_db, tmp_path):
    """The log routes hold the person FOR UPDATE, then insert (the new foreign key takes a key share on the
    company); a merge holds the companies (contacts_service.lock_companies), then moves the people."""
    from psycopg.rows import dict_row

    from bd import contacts_service

    _through(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        a, b = _company(conn, "Aco"), _company(conn, "Bco")
        ann = _person(conn, a, "Ann Example")
    failed = []

    with _bd_db.connect(fresh_db, autocommit=False) as saver:
        saver.execute("select id from bd.contacts where id = %s for update", (ann,))

        def merge():
            try:
                with _bd_db.connect(_bd_db.app_login_url(fresh_db), autocommit=False, row_factory=dict_row) as app:
                    contacts_service.lock_companies(app, [a, b])
                    app.execute("update bd.contacts set company_id = %s where company_id = %s", (b, a))
                    app.commit()
            except Exception as exc:  # noqa: BLE001
                failed.append(exc)

        thread = threading.Thread(target=merge)
        thread.start()
        time.sleep(0.5)
        entry = _entry(saver, ann, "2026-05-01T15:00:00Z")
        saver.commit()
        thread.join(10)
    assert not failed
    with _bd_db.connect(fresh_db) as conn:
        assert _stamp(conn, entry) == a


def test_deleting_a_company_clears_the_stamp_and_keeps_the_entry(fresh_db, tmp_path):
    _through(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        a, b = _company(conn, "Aco"), _company(conn, "Bco")
        ann = _person(conn, a, "Ann Example")
        entry = _entry(conn, ann, "2026-05-01T15:00:00Z")
        conn.execute("update bd.contacts set company_id = %s where id = %s", (b, ann))
    with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:
        app.execute("delete from bd.companies where id = %s", (a,))
        assert app.execute("select company_id, contact_id from bd.interactions where id = %s",
                           (entry,)).fetchone() == (None, ann)
