-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates in schema bd.
set local search_path = bd, pg_catalog;

-- 013: Record a Call (#883, #884; GLOSSARY.md "Record a Call", "Recorded call"). A salesperson records
-- a call made on their own phone, held on speaker, through the computer's microphone in the browser.
-- On Stop the page uploads the audio first; the server saves it on the tool's data volume
-- (BD_RECORDINGS_DIR, named <interaction id>.<format>) and files the call on the contact as a
-- Recorded call (interaction kind call, provider record-a-call). This table is the audio's details,
-- one row per such call, keyed by the call.
--
--   * file_name: the file on the data volume, always "<interaction_id>.<format>" (the check), so a row
--     can never name another call's file or a path.
--   * format: what the browser recorded: webm (Chrome, Edge, Firefox), ogg (Firefox) or mp4 (Safari).
--   * size_bytes, duration_s: the file's size and the call's length (the page's own timer, the same
--     length the call carries).
--   * dropbox_path, dropbox_copied_at: for #887, the copy kept for good in the private Dropbox archive
--     (GLOSSARY.md "Record a Call"); null until it is made (a copied time always has its path).
--   * audio_deleted_at: for #887's 90-day cleanup, when the server copy was deleted. Play then says the
--     recording is no longer on the server.
-- Deleting the call deletes its row (on delete cascade); the routes that delete a call or a contact
-- also remove the file.
--
-- ADDITIVE ONLY, so it applies to a database holding live rows and keeps every one: one new table,
-- nothing else is written or changed. grants.sql walks the catalog, so bd_app gets it (row level
-- security, its policy, select/insert/update/delete) with no change to that file.
-- tests/test_bd_migrate_013_call_recordings.py.
create table call_recordings (
  interaction_id     bigint primary key references interactions (id) on delete cascade,
  file_name          text not null,
  format             text not null check (format in ('webm', 'ogg', 'mp4')),
  size_bytes         bigint not null check (size_bytes > 0),
  duration_s         integer not null check (duration_s >= 0),
  created_at         timestamptz not null default bd_now(),
  dropbox_path       text,
  dropbox_copied_at  timestamptz,
  audio_deleted_at   timestamptz,
  check (file_name = interaction_id::text || '.' || format),
  check (dropbox_copied_at is null or dropbox_path is not null)
);
