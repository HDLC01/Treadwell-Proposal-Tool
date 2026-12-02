-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates or changes in schema bd.
set local search_path = bd, pg_catalog;

-- 012: Starred accounts (#860, GLOSSARY.md "Starred account"). A salesperson stars a company so that
-- it is on This Week every week, at the top of the Weekly 10, until the star is taken off.
--
--   * companies.starred_by: the salesperson whose star it is (the account's owner when it was
--     starred), or null. A column, not a table of (user, company) pairs: an account has ONE owner, so
--     it carries at most one star, and the Friday build reads one salesperson's stars with
--     `where starred_by = <owner>` (the partial index below). At most five per salesperson is the
--     server's rule (bd/routers/accounts.py), checked under a lock of that user's row.
--   * companies.starred_at: when it was starred; set exactly when starred_by is (the check).
--
-- A merged-away account keeps its star and is never read by the build (merged_into is not null);
-- Undo of the merge brings it back as it was. Taking the star off sets both to null.
--
-- ADDITIVE ONLY: two nullable columns, their check and a partial index; null on every account already
-- there, so every list and view reads as before. It applies to a database holding live rows and keeps
-- every one. grants.sql walks the catalog, so bd_app's privileges need no change.
-- tests/test_bd_migrate_012_account_stars.py.
alter table companies add column if not exists starred_by bigint references users (id);
alter table companies add column if not exists starred_at timestamptz;
alter table companies drop constraint if exists companies_star_has_a_time;
alter table companies add constraint companies_star_has_a_time
  check ((starred_by is null) = (starred_at is null));
create index if not exists companies_starred_by_idx on companies (starred_by) where starred_by is not null;
