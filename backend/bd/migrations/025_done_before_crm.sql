-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file touches in schema bd.
set local search_path = bd, pg_catalog;

-- 025: Done before the CRM (#1014, spec #1009 P7; GLOSSARY.md "Done before the CRM"). A BD admin sets
-- each person's number on BD Admin, beside their Pace counts from: the companies they finished before
-- they used the CRM (RJ's is 20, the weeks of Nov 23 and Nov 30). The pace on This Week adds it to the
-- companies marked Done, only while the person's Pace counts from date is in today's Central year
-- (bd/pace.py done_before_crm, BDCore.paceBeforeCrm), and the caption says "includes N done before the CRM".
--
--   * users.done_before_crm: a whole number, not null, default 0, never below 0. 0 adds nothing.
--
-- ADDITIVE ONLY: one new column with a constant default, so every person already there reads 0 and
-- every pace reads as it did until an admin sets a number. It applies to a database holding live rows and
-- keeps every one. grants.sql walks the catalog, so bd_app's privileges need no change.
-- tests/test_bd_migrate_025_done_before_crm.py.
alter table users
  add column done_before_crm integer not null default 0
  constraint users_done_before_crm_check check (done_before_crm >= 0);
