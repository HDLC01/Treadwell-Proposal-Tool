-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file touches in schema bd.
set local search_path = bd, pg_catalog;

-- 021: Record a Call's transcript (#883, #885; GLOSSARY.md "Record a Call", "Recorded call"). After the
-- upload, the page makes the transcript in the browser and sends it to the call
-- (POST /api/bd/interactions/{id}/transcript). The server keeps it on the call as one voice track and
-- decides how the call went from it with the Call recorder's opening-words rule. Three columns on the
-- recording's row:
--
--   * transcribed_at: when the transcript was made. Also set for a recording with no speech in it (the
--     call has no transcript then, and is a No answer), so the page never offers to make it again.
--   * heard_outcome: how the recording says the call went: answered, voicemail or no_answer. Set with
--     transcribed_at (the check), never without it.
--   * outcome_picked_at: when a person picked the call's outcome (PATCH /api/bd/interactions/{id}).
--     What they picked wins: a transcript that arrives later never changes it.
--
-- ADDITIVE ONLY, so it applies to a database holding live rows and keeps every one: three new nullable
-- columns on call_recordings (013), nothing else is written or changed. grants.sql walks the catalog,
-- so bd_app's grants on the table cover the new columns with no change to that file.
-- tests/test_bd_migrate_021_recording_transcript.py.
alter table call_recordings
  add column transcribed_at     timestamptz,
  add column heard_outcome      text check (heard_outcome in ('answered', 'voicemail', 'no_answer')),
  add column outcome_picked_at  timestamptz,
  add constraint call_recordings_heard_check check ((transcribed_at is null) = (heard_outcome is null));
