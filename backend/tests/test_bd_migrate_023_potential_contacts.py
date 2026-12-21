"""Migration 023 (Potential BD Contacts' decisions, #1026, spec #1022) on a database that already holds rows,
the way it reaches prod (by hand, with bd.migrate) and staging (the regenerated schema_pg.sql).

023 is additive: one new table, potential_contacts, one row per PERSON (the lower-cased email) once
somebody corrects or decides about them. It copies the old per-project review's decisions (candidates
rows that were added or ignored) into it by email, the latest decision winning; with none it writes
nothing. The old candidates table is left exactly as it was (spec: no longer read, not dropped). bd_app
gets the new table through grants.sql. All data is made up (example.com addresses, 555-01xx phones).
"""
from __future__ import annotations

import json
import shutil

import psycopg
import pytest

import _bd_db
from bd import potential_contacts

FILE = "023_potential_contacts.sql"


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_app_login(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def _before_023(url, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if not path.name.startswith("023_"):
            shutil.copy(path, older / path.name)
    _bd_db.migrate(url, directory=older)


def _tables(conn):
    return [r[0] for r in conn.execute("select relname from pg_class where relnamespace = 'bd'::regnamespace"
                                       " and relkind = 'r' order by 1").fetchall()]


def _people(conn):
    """Two logins and one BD contact (Dana, id returned)."""
    avery = conn.execute("insert into bd.users (email, name, role) values ('avery.quill@example.com', 'Avery Quill',"
                         " 'salesperson') returning id").fetchone()[0]
    casey = conn.execute("insert into bd.users (email, name, role) values ('casey.moret@example.com', 'Casey Moret',"
                         " 'assistant') returning id").fetchone()[0]
    co = conn.execute("insert into bd.companies (name, normalized_name) values ('Prairie Ridge Builders',"
                      " 'prairie ridge builders') returning id").fetchone()[0]
    dana = conn.execute("insert into bd.contacts (company_id, name, email, phone, owner_id) values (%s, 'Dana Whitlow',"
                        " 'dana.whitlow@prairieridge.example.com', '913-555-0101', %s) returning id",
                        (co, avery)).fetchone()[0]
    return avery, casey, dana


_N = [0]


def _candidate(conn, email, status, decided_at=None, **kw):
    _N[0] += 1
    cols = {"project_id": kw.pop("project_id", "00000000-0000-4000-8000-%012d" % _N[0]),
            "project_name": "Warehouse floor", "company": " Prairie Ridge Builders ", "contact_name": "Dana Whitlow",
            "email": email, "phone": "913-555-0101", "quote_total": "48250.00", "quote_date": "2026-10-15",
            "status": status, "decided_at": decided_at}
    cols.update(kw)
    names = ", ".join(cols)
    marks = ", ".join(["%s"] * len(cols))
    return conn.execute("insert into bd.candidates (" + names + ") values (" + marks + ") returning id",
                        list(cols.values())).fetchone()[0]


def _rows(conn):
    return {r[0]: r[1:] for r in conn.execute(
        "select email, state, contact_id, decided_by, decided_at, snapshot, name, company, phone"
        " from bd.potential_contacts order by email").fetchall()}


# ── additive ───────────────────────────────────────────────────────────────────────────────────────
def test_023_adds_one_table_and_keeps_every_row(fresh_db, tmp_path):
    _before_023(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        _people(conn)
        _candidate(conn, "eli@brightwater.example.com", "new")
        before = _tables(conn)
        contacts = conn.execute("select * from bd.contacts order by id").fetchall()
        candidates = conn.execute("select * from bd.candidates order by id").fetchall()
    assert _bd_db.migrate(fresh_db) == [FILE]
    with _bd_db.connect(fresh_db) as conn:
        assert _tables(conn) == sorted(before + ["potential_contacts"])
        assert conn.execute("select * from bd.contacts order by id").fetchall() == contacts
        assert conn.execute("select * from bd.candidates order by id").fetchall() == candidates, \
            "the old per-project table is kept as it was, not dropped"
    assert _bd_db.migrate(fresh_db) == []


def test_with_no_old_decisions_the_copy_writes_nothing(fresh_db, tmp_path):
    _before_023(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        _people(conn)
        _candidate(conn, "eli@brightwater.example.com", "new")
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        assert _rows(conn) == {}


# ── the copy ───────────────────────────────────────────────────────────────────────────────────────
def test_old_added_and_ignored_rows_are_copied_by_email_latest_decision_winning(fresh_db, tmp_path):
    _before_023(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        avery, casey, dana = _people(conn)
        # Dana: set aside on one project, then added on a later one: added wins
        _candidate(conn, "Dana.Whitlow@PrairieRidge.example.com ", "ignored", "2026-09-01 15:00+00",
                   added_by=casey, quote_date="2026-08-20", project_name="Dock Floor")
        _candidate(conn, "dana.whitlow@prairieridge.example.com", "added", "2026-10-16 15:00+00",
                   added_by=avery, contact_id=dana, quote_date="2026-10-15", project_name="Warehouse floor")
        _candidate(conn, "dana.whitlow@prairieridge.example.com", "new", None, quote_date="2026-10-30",
                   project_name="Office Annex")
        # Eli: added, then set aside later: the set-aside wins and carries no BD contact
        _candidate(conn, "eli@brightwater.example.com", "added", "2026-09-10 15:00+00", added_by=avery,
                   contact_id=dana, contact_name="Eli Marchetti", company="Brightwater")
        _candidate(conn, "ELI@brightwater.example.com", "ignored", "2026-09-12 15:00+00", added_by=casey,
                   contact_name="Eli Marchetti", company="Brightwater")
        # Ann: only "new": nobody decided, so no row
        _candidate(conn, "ann@kawriver.example.com", "new")
        # Bo: decided with no time recorded: when the old row was made stands in
        _candidate(conn, "bo@cedarcreek.example.com", "ignored", None, added_by=None, contact_name=None, company=None,
                   created_at="2026-07-01 15:00+00")
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        rows = _rows(conn)
    assert sorted(rows) == ["bo@cedarcreek.example.com", "dana.whitlow@prairieridge.example.com",
                            "eli@brightwater.example.com"]
    state, contact, by, at, snap, name, company, phone = rows["dana.whitlow@prairieridge.example.com"]
    assert (state, contact, by, at.isoformat()) == ("added", dana, avery, "2026-10-16T15:00:00+00:00")
    assert (name, company, phone) == (None, None, None), "the old row's details were the tool's, not typed"
    assert snap == {"name": "Dana Whitlow", "company": "Prairie Ridge Builders", "proposals": [
        {"project_id": snap["proposals"][0]["project_id"], "project_name": "Office Annex", "scope_name": None,
         "pipeline": "direct", "bid": 48250.0, "sent_at": "2026-10-30", "outcome": None},
        {"project_id": snap["proposals"][1]["project_id"], "project_name": "Warehouse floor", "scope_name": None,
         "pipeline": "direct", "bid": 48250.0, "sent_at": "2026-10-15", "outcome": None},
        {"project_id": snap["proposals"][2]["project_id"], "project_name": "Dock Floor", "scope_name": None,
         "pipeline": "direct", "bid": 48250.0, "sent_at": "2026-08-20", "outcome": None},
    ]}
    state, contact, by, at, snap, *_ = rows["eli@brightwater.example.com"]
    assert (state, contact, by) == ("not_a_bd_contact", None, casey)
    assert (snap["name"], snap["company"]) == ("Eli Marchetti", "Brightwater")
    state, contact, by, at, snap, *_ = rows["bo@cedarcreek.example.com"]
    assert (state, by, at.isoformat()) == ("not_a_bd_contact", None, "2026-07-01T15:00:00+00:00")
    assert snap["name"] is None and snap["company"] is None


def test_a_snapshot_keeps_at_most_the_newest_five_proposals(fresh_db, tmp_path):
    _before_023(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        avery, _casey, _dana = _people(conn)
        for day in range(1, 8):
            _candidate(conn, "eli@brightwater.example.com", "ignored" if day == 7 else "new",
                       "2026-10-20 15:00+00" if day == 7 else None, added_by=avery if day == 7 else None,
                       quote_date="2026-10-%02d" % day, project_name="Floor %d" % day)
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        snap = _rows(conn)["eli@brightwater.example.com"][4]
    assert [p["project_name"] for p in snap["proposals"]] == ["Floor 7", "Floor 6", "Floor 5", "Floor 4", "Floor 3"]


def _skipped_addresses():
    """Every kind of address the page never lists (bd/potential_contacts.py), so the copy's own rule and
    the page's cannot drift apart."""
    out = ["Mia <noreply@procore.com>", "ann@a.example.com, bo@b.example.com", "mia thornton@a.example.com",
           "not-an-address", "", "avery.quill@example.com", "kyle@" + potential_contacts.TREADWELL_DOMAIN]
    out += ["bids@" + d for d in potential_contacts.SKIP_DOMAINS]
    out += ["team@mail." + d for d in potential_contacts.SKIP_DOMAINS]
    out += [local + "@brightwater.example.com" for local in sorted(potential_contacts.SKIP_LOCAL_PARTS)]
    out += ["noreply+bids@brightwater.example.com"]
    out += ["m" * 250 + "@brightwater.example.com"]                # longer than an address can be (254)
    return out


def test_an_address_the_page_never_lists_is_never_copied(fresh_db, tmp_path):
    _before_023(fresh_db, tmp_path)
    with _bd_db.connect(fresh_db) as conn:
        avery, _casey, _dana = _people(conn)
        for email in _skipped_addresses():
            _candidate(conn, email, "ignored", "2026-10-01 15:00+00", added_by=avery)
        _candidate(conn, None, "ignored", "2026-10-01 15:00+00", added_by=avery)
        _candidate(conn, "estimating@brightwater.example.com", "ignored", "2026-10-01 15:00+00", added_by=avery)
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        assert list(_rows(conn)) == ["estimating@brightwater.example.com"], "a shared mailbox is a real person"


def test_the_page_skips_every_address_the_copy_skips():
    """The other half of the parity: each address above is one the page leaves out too."""
    for email in _skipped_addresses():
        key = potential_contacts.person_key(email)
        assert key is None or potential_contacts.skipped(key, (potential_contacts.TREADWELL_DOMAIN,),
                                                         {"avery.quill@example.com"}), email


# ── the table's rules ──────────────────────────────────────────────────────────────────────────────
def test_bd_app_reads_and_writes_the_table_with_row_level_security(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        avery, _casey, dana = _people(conn)
        assert conn.execute("select relrowsecurity from pg_class where oid = 'bd.potential_contacts'::regclass").fetchone()[0]
    with _bd_db.connect(_bd_db.app_login_url(fresh_db)) as app:
        row = app.execute("insert into bd.potential_contacts (email, company) values ('eli@brightwater.example.com',"
                          " 'Brightwater Cider House') returning state, created_at, updated_at").fetchone()
        assert row[0] == "to_review" and row[1] is not None and row[2] is not None
        app.execute("update bd.potential_contacts set state = 'added', contact_id = %s, decided_by = %s,"
                    " decided_at = now(), snapshot = %s", (dana, avery, json.dumps({"name": "Eli"})))
        app.execute("delete from bd.potential_contacts")


@pytest.mark.parametrize("cols,vals", [
    ("email", "'Eli@brightwater.example.com'"),                        # not lower-cased
    ("email", "' eli@brightwater.example.com'"),                       # not trimmed
    ("email", "'brightwater.example.com'"),                            # not an address
    ("email, state", "'eli@b.example.com', 'ignored'"),                # not a state
    ("email, state", "'eli@b.example.com', 'added'"),                  # decided with no time
    ("email, contact_id", "'eli@b.example.com', 1"),                   # a BD contact on someone not added
    ("email, company", "'eli@b.example.com', ''"),                     # an empty override (none is null)
    ("email, name", "'eli@b.example.com', repeat('x', 201)"),          # a name longer than Add contact takes
    ("email, snapshot", "'eli@b.example.com', '[]'::jsonb"),           # a snapshot is an object
], ids=["case", "spaces", "no-at", "state", "decided-no-time", "contact-not-added", "empty-company", "long-name",
        "snapshot-array"])
def test_a_row_the_server_would_never_write_is_refused(fresh_db, cols, vals):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        _people(conn)
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("insert into bd.potential_contacts (%s) values (%s)" % (cols, vals))


def test_one_row_per_person(fresh_db):
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        conn.execute("insert into bd.potential_contacts (email) values ('eli@brightwater.example.com')")
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute("insert into bd.potential_contacts (email) values ('eli@brightwater.example.com')")


def test_deleting_the_added_bd_contact_for_good_leaves_the_decision_pointing_at_nothing(fresh_db):
    """Delete for good still works on a contact Add made; the person then reads as never decided (decided 14)."""
    _bd_db.migrate(fresh_db)
    with _bd_db.connect(fresh_db) as conn:
        avery, _casey, dana = _people(conn)
        conn.execute("insert into bd.potential_contacts (email, state, contact_id, decided_by, decided_at)"
                     " values ('dana.whitlow@prairieridge.example.com', 'added', %s, %s, now())", (dana, avery))
        conn.execute("delete from bd.contacts where id = %s", (dana,))
        assert conn.execute("select state, contact_id from bd.potential_contacts").fetchone() == ("added", None)
