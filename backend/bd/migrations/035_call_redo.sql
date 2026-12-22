-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates in schema bd.
set local search_path = bd, pg_catalog;

-- 035: Redo summary (#1098, spec #1095; GLOSSARY.md "Redo summary"). After a person fixes a Recorded call's
-- transcript, Redo summary has Claude write the Call summary and the next step again from the transcript as it
-- is now, through the summary worker (bd/call_summary.py redo):
--
--   * call_checks.transcript_changed: a person changed the call's transcript (#1097's edit) since the summary
--     worker last finished with the call (Claude's summary written, or a person's words left alone). Redo summary
--     shows, and is allowed, only while it is true, as Hanz settled spec #1095 open question 7. The worker sets it
--     back to false when it finishes with the call. A call whose transcript was edited before this file (#1097,
--     staging only: first_transcript is kept only by a transcript edit) after its summary run was done, or with no
--     run, starts true.
--   * call_checks.redo_at: when someone last pressed Redo summary, so the call says Claude is writing a NEW
--     summary while its run waits (serialize.call_check `redoing`).
--
-- ADDITIVE ONLY: a boolean column with a default of false and a nullable timestamp; only the new column is filled
-- on rows already there. Going back to the old code is a rollback (it never reads them). grants.sql walks the
-- catalog, so bd_app's privileges need no change. tests/test_bd_migrate_035_call_redo.py.
alter table call_checks add column transcript_changed boolean not null default false;
alter table call_checks add column redo_at timestamptz;

update call_checks cc set transcript_changed = true
where cc.first_transcript is not null and cc.edited_at is not null
  and not exists (select 1 from call_summary_runs r
                  where r.interaction_id = cc.interaction_id and r.done_at is not null and r.done_at >= cc.edited_at);
