-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file touches in schema bd.
set local search_path = bd, pg_catalog;

-- 030: the Nightly search (#1069, spec #1064; GLOSSARY.md "Nightly search"). The nightly worker
-- (bd/nightly_search.py) queues one automatic Find email run at a time, at most 10 a night, and Find email's
-- worker puts the best result into each still-empty field as an Unconfirmed email or phone (027).
--
--   * find_runs.pressed_at: when a person pressed Find email while this automatic run was open on the contact
--     (settled question 4). The press answers the open run, as any press on an open run does; the run keeps no
--     starter and its automatic mark, so it never counts in the person's limits. Only the fill is skipped: its
--     results stay as found details (the person is watching for them and picks with Use), and the contact's one
--     automatic search is used up. Only ever set on an automatic run (the check below).
--   * find_runs_automatic_created_idx: the night's count ("automatic runs created in this night", at most 10,
--     so a restart never doubles a night) reads automatic runs by created_at.
--
-- ADDITIVE ONLY: one nullable column (every run already there reads null: nobody pressed on it), one check that
-- every existing row passes, one index. It applies to a database holding live rows and keeps every one; no row
-- is rewritten. grants.sql walks the catalog, so bd_app's privileges need no change.
-- tests/test_bd_migrate_030_nightly_search.py.
alter table find_runs
  add column pressed_at timestamptz,
  add constraint find_runs_pressed_automatic_check check (pressed_at is null or automatic);
create index find_runs_automatic_created_idx on find_runs (created_at) where automatic;
