-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file touches in schema bd.
set local search_path = bd, pg_catalog;

-- 034: the Nightly search tries again after 90 days (#1105, spec #1102 S3; GLOSSARY.md "Nightly search").
-- Until now each contact got one finished automatic search, ever, held by 027's partial unique index. The rule is
-- per field now (bd/nightly_search.py): a field that is empty, with no found detail of its kind still shown, is
-- searched again once 90 days have passed since the contact's latest finished automatic search (or since a later
-- Wrong, remove of that field), so a contact can hold more than one finished automatic run.
--
--   * find_runs_one_automatic_idx is dropped. find_runs_one_open_idx (one open search per contact, 018) stays and
--     still stops two looks making two runs.
--   * find_runs.wanted: the fields an automatic run was queued for ("email", "phone"), so the worker asks Claude
--     only for those and the fill fills only those. Null on every run already there (and on a person's run from
--     before #1103): such a run asks for every empty field, as before. Only an automatic run carries it, and it
--     names at least one field.
--
-- ADDITIVE AND SAFE ON A LIVE DATABASE: one index dropped (a rule relaxed, no row touched), one nullable column
-- (every run already there reads null), one check every existing row passes. It keeps every row and rewrites
-- none. grants.sql walks the catalog, so bd_app's privileges need no change. "if exists", so a hand re-run on prod
-- at promotion is harmless. tests/test_bd_migrate_034_nightly_retry.py.
drop index if exists find_runs_one_automatic_idx;

alter table find_runs
  add column wanted text[],
  add constraint find_runs_wanted_check check (
    wanted is null or (automatic and cardinality(wanted) > 0 and wanted <@ array['email', 'phone']::text[]));
