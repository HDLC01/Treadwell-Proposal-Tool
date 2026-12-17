-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file touches in schema bd.
set local search_path = bd, pg_catalog;

-- 024: carry-over (#1012, spec #1009 A2; GLOSSARY.md "Carried-over row", "Friday batch"). When the
-- Friday batch is built, every row its salesperson left open (neither Done nor "Not this week") moves to
-- the top of next week's Weekly 10 (bd/weekly.py build_batch). The old row is kept, marked `carried`, and
-- stays in its week's total as not done; next week holds a copy of it.
--
--   * status gains 'carried': open, done, snoozed, carried. A carried task is on a later week's list now.
--   * carried_from_task_id: on a copy, the task it was made from, else null. The copy keeps that task's
--     people, kind and reasons, and the people marked not the right person on it (those are events keyed
--     by task id, read through this link: no event is copied). When the old task is deleted, the copy
--     stays and its link goes (on delete set null). Indexed: Done on an old carried row over the weekend
--     finds its copy by it.
--
-- ADDITIVE ONLY, so it applies to a database holding live rows and keeps every one: the status check is
-- replaced by a wider one (every row already there passes it), and one new nullable column and its
-- index; nothing is written or changed. grants.sql walks the catalog, so bd_app's grants on the table
-- cover the new column with no change to that file. tests/test_bd_migrate_024_task_carried.py.
alter table tasks drop constraint if exists tasks_status_check;
alter table tasks add constraint tasks_status_check check (status in ('open', 'done', 'snoozed', 'carried'));

alter table tasks
  add column carried_from_task_id bigint references tasks (id) on delete set null;

create index tasks_carried_from_idx on tasks (carried_from_task_id) where carried_from_task_id is not null;
