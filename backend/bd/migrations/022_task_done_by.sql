-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file touches in schema bd.
set local search_path = bd, pg_catalog;

-- 022: who pressed Done (#1011, spec #1009; GLOSSARY.md "Done"). Only Done takes a row off This Week
-- now (logging a call, meeting, email or text leaves it open), so every Done is a person's: the task
-- routes set done_by with done_at on every task of the row (POST /api/bd/tasks/{id}/done), and Undo
-- (reopen) clears both. This Week and the contact page read "Done by <name>".
--
--   * done_by: the BD login who pressed Done, or null. A row closed by a logged call before this ships
--     keeps null: nobody can say who finished it, so the CRM does not guess, and it reads "Done" with
--     its date only. When that login is deleted the Done stays and its name goes (on delete set null).
--
-- ADDITIVE ONLY, so it applies to a database holding live rows and keeps every one: one new nullable
-- column on tasks (001), nothing else is written or changed. grants.sql walks the catalog, so bd_app's
-- grants on the table cover the new column with no change to that file.
-- tests/test_bd_migrate_022_task_done_by.py.
alter table tasks
  add column done_by bigint references users (id) on delete set null;
