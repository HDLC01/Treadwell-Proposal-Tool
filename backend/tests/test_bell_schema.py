"""The bell's tables are on both tool databases, each with its own grant (#969, spec #967).

Prod is Supabase and staging is the VPS Postgres behind PostgREST: two databases, so the DDL is
written twice and applied twice by hand. A table declared in only one file is a bell that works on
one of them. The grant goes beside each table, because the blanket grant on staging was measured
not to cover tables added after it ran, and on prod RLS goes on every table (no policies: the tool
holds the service-role key).

Read as text, like test_schema_rls.py: the artefact is a .sql file a person pastes into an editor.
"""
import pathlib
import re

import pytest

import notification_store

BACKEND = pathlib.Path(__file__).resolve().parents[1]
FILES = ("supabase_schema.sql", "staging/schema_pg.sql", "ops/notifications.sql")


def _sql(rel):
    return re.sub(r"\s+", " ", (BACKEND / rel).read_text(encoding="utf-8"))


def _block(sql, table):
    start = sql.index("create table if not exists public.%s (" % table)
    return sql[start:sql.index(");", start)]


def test_the_store_names_six_tables():
    """Events, a row per person, cards, source cursors and health, the role lists and the Foreman
    directory. If this list grows, both schema files have to grow with it (the tests below)."""
    assert set(notification_store.TABLES) == {
        "notification_events", "notifications", "notification_cards", "notification_sources",
        "notification_roles", "notification_foremen"}


@pytest.mark.parametrize("rel", FILES)
@pytest.mark.parametrize("table", sorted(notification_store.TABLES))
def test_each_table_is_declared_with_its_own_grant_in_every_file(rel, table):
    sql = _sql(rel)
    assert "create table if not exists public.%s (" % table in sql, (rel, table)
    assert "grant select, insert, update, delete on public.%s to service_role;" % table in sql, (
        "%s has no grant of its own in %s: every bell read answers empty and every write fails "
        "on that database" % (table, rel))


@pytest.mark.parametrize("rel", ("supabase_schema.sql", "ops/notifications.sql"))
@pytest.mark.parametrize("table", sorted(notification_store.TABLES))
def test_prod_locks_every_table_with_rls(rel, table):
    assert "alter table public.%s enable row level security;" % table in _sql(rel), (rel, table)


@pytest.mark.parametrize("table", sorted(notification_store.TABLES))
def test_the_two_databases_get_the_same_columns(table):
    """Staging is where Hanz checks a change. A column only prod has is a feature staging can't
    show, and one only staging has is a write that fails on prod."""
    prod = _block(_sql("supabase_schema.sql"), table)
    assert _block(_sql("staging/schema_pg.sql"), table) == prod, table
    assert _block(_sql("ops/notifications.sql"), table) == prod, table


def test_a_replayed_item_can_never_make_a_second_event():
    """The flood guard is the database's, not the code's: the source key is unique, a person gets
    an event once, and a person has one card per subject."""
    sql = _sql("supabase_schema.sql")
    assert "source_key text not null unique" in _block(sql, "notification_events")
    assert "unique (event_id, person_email)" in _block(sql, "notifications")
    assert "primary key (person_email, subject_kind, subject_key)" in _block(sql, "notification_cards")


def test_the_row_id_the_seen_mark_uses_is_ever_increasing():
    """Seen goes up to a row id, never a time: an event found late can be older than items already
    seen, and must still count as new."""
    sql = _sql("supabase_schema.sql")
    assert "id bigint generated always as identity primary key" in _block(sql, "notifications")


def test_the_badge_and_the_card_order_have_their_indexes():
    sql = _sql("supabase_schema.sql")
    assert ("on public.notification_cards (person_email, pinned desc, unread_count desc, "
            "last_changed_at desc)") in sql
    assert re.search(r"on public\.notifications \(person_email\) where level = 'urgent' and "
                     r"read_at is null", sql)


def test_staging_is_told_to_reload_its_schema_cache():
    """PostgREST caches the schema; without the reload the first bell read on staging errors."""
    assert "notify pgrst, 'reload schema';" in _sql("ops/notifications.sql")
