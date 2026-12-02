"""Migration 006 (phone numbers from any country, Hanz 2026-12-01) on a database that already holds
contacts, the way it reaches prod and staging.

The new rule reads a + as the start of a country code. A number SAVED before 006 as "+816 555 0110"
(a + but no 1) was a US number under the old rule; 006 rewrites it to "+1 816 555 0110" so it stays the
same US number, before it derives phone_e164 again for every + number. All numbers are fictional:
US 555-01xx and the UK's drama range 020 7946 0xxx.
"""
from __future__ import annotations

import shutil

import pytest

import _bd_db

# (phone saved before 006, phone after, phone_e164 after)
ROWS = [
    ("816.555.0110", "816.555.0110", "+18165550110"),
    ("+1 816 555 0110", "+1 816 555 0110", "+18165550110"),
    ("+816 555 0110", "+1 816 555 0110", "+18165550110"),
    ("+(913) 555-0117", "+1 (913) 555-0117", "+19135550117"),
    ("  +913.555.0117", "  +1 913.555.0117", "+19135550117"),
    ("+1234567890", "+1 1234567890", "+11234567890"),
    ("+44 20 7946 0958", "+44 20 7946 0958", "+442079460958"),
    ("+44 (0)20 7946 0123", "+44 (0)20 7946 0123", "+442079460123"),
    ("020 7946 0958", "020 7946 0958", None),
    (None, None, None),
]


@pytest.fixture
def fresh_db(bd_admin):
    _bd_db.ensure_bd_app(bd_admin)
    with _bd_db.new_database(bd_admin) as url, _bd_db.cluster_lock(bd_admin, exclusive=False):
        yield url


def test_006_keeps_every_saved_us_number_and_reads_the_rest(fresh_db, tmp_path):
    older = tmp_path / "older"
    older.mkdir()
    for path in (_bd_db.BACKEND / "bd" / "migrations").glob("*.sql"):
        if not path.name.startswith("006_"):
            shutil.copy(path, older / path.name)
    _bd_db.migrate(fresh_db, directory=older)
    with _bd_db.connect(fresh_db) as conn:
        co = conn.execute("insert into bd.companies (name, normalized_name) values"
                          " ('Fernhill Test Co', 'fernhill test co') returning id").fetchone()[0]
        ids = [conn.execute("insert into bd.contacts (company_id, name, phone) values (%s, %s, %s) returning id",
                            (co, "Person %d" % i, raw)).fetchone()[0] for i, (raw, _, _) in enumerate(ROWS)]
        before = dict(conn.execute("select id, phone_e164 from bd.contacts").fetchall())
    assert before[ids[2]] == "+18165550110"          # the old rule read "+816 555 0110" as US
    assert before[ids[6]] is None                    # and a UK number as nothing

    assert _bd_db.migrate(fresh_db) == ["006_any_country_phones.sql"]

    with _bd_db.connect(fresh_db) as conn:
        after = {r[0]: (r[1], r[2]) for r in conn.execute("select id, phone, phone_e164 from bd.contacts")}
        by_key = [r[0] for r in conn.execute("select id from bd.contacts where right(phone_e164, 10) = '2079460958'")]
    for i, (raw, phone_after, e164_after) in enumerate(ROWS):
        assert after[ids[i]] == (phone_after, e164_after), raw
    assert by_key == [ids[6]]
    assert _bd_db.migrate(fresh_db) == []            # applied once
