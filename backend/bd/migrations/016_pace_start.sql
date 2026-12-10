-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates or changes in schema bd.
set local search_path = bd, pg_catalog;

-- 016: Pace counts from (#941, GLOSSARY.md "Pace counts from"). Each person's pace on This Week counts
-- from their own date: their goal for the year shrinks to their share of the year left, and only
-- touches from that date count. An admin sets it on BD Admin.
--
--   * users.pace_start: the day that person's pace starts counting, or null. Null means January 1.
--     The pace uses it only when it falls in today's Central year (bd/pace.py effective_start,
--     BDCore.paceStart): a date from an earlier year is January 1 again, so on Jan 1 everyone's pace
--     is the full year unless an admin gives them a later date in the new year. A date later than
--     today is kept: nothing is due and nothing counts until it.
--
-- ADDITIVE ONLY: one nullable column, null on every person already there, so every pace reads as it
-- did (from January 1) until a date is set. It applies to a database holding live rows and keeps
-- every one. grants.sql walks the catalog, so bd_app's privileges need no change.
-- tests/test_bd_migrate_016_pace_start.py.
alter table users add column if not exists pace_start date;
