-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates in schema bd.
set local search_path = bd, pg_catalog;

-- 008: the call summary (#845, #848). The summary worker (bd/call_summary_worker.py) asks Claude, one
-- call at a time, to summarise a recorded call from its transcript and name the next step. This table
-- is its bookkeeping: which recorded calls it has tried, how often, and when to try again.
--
-- ADDITIVE ONLY, so it applies to a database holding live rows and keeps every one: one new table,
-- nothing else is written or changed. grants.sql walks the catalog, so bd_app gets it (row level
-- security, its policy, select/insert/update/delete) with no change to that file.
-- tests/test_bd_migrate_008_call_summary.py.

-- One row per recorded call the worker has tried. A failure (Claude unavailable, a limit reached, a
-- reply that is not the JSON asked for) writes nothing on the call or the contact; it counts an attempt
-- here and sets next_at, which grows with each failure, so the call is tried again later. done_at is
-- set when the summary was written (or a person's own words got there first), and the call is never
-- tried again. last_error is the kind of the last failure (an exception's class name, "malformed"),
-- never a word of the call. Deleting the call deletes its row.
create table call_summary_runs (
  interaction_id  bigint primary key references interactions (id) on delete cascade,
  attempts        integer not null default 0 check (attempts >= 0),
  next_at         timestamptz,
  last_error      text check (last_error is null or length(last_error) <= 80),
  done_at         timestamptz,
  updated_at      timestamptz not null default bd_now()
);
create index call_summary_runs_next_idx on call_summary_runs (next_at) where done_at is null;
