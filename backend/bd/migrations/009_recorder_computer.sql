-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file changes in schema bd.
set local search_path = bd, pg_catalog;

-- 009: the recorder status (#845, #852). The Call recorder reports its computer's name on each check-in
-- (the X-Recorder-Computer header on GET /api/bd/recorder/intent and POST /api/bd/recorder/calls), and
-- the CRM keeps the latest one per key: the BD header's recorder chip says which computer the recorder
-- runs on, and BD Admin's Call recorders list shows it beside each key's status.
--
-- ADDITIVE ONLY, so it applies to a database holding live rows and keeps every one: one new nullable
-- column, null on every key already there until its recorder next checks in with a name. Nothing else
-- is written or changed. grants.sql walks the catalog, so bd_app's privileges need no change.
-- tests/test_bd_migrate_009_recorder_computer.py.

-- At most 64 printable characters, no control character; bd/recorder.py's computer_name() keeps only
-- plain printable ASCII, trimmed, and ignores anything else, so this check never refuses a check-in.
alter table recorder_keys add column computer_name text
  check (computer_name is null or (length(computer_name) between 1 and 64 and computer_name !~ '[[:cntrl:]]'));
