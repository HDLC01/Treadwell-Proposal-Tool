-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates in schema bd.
set local search_path = bd, pg_catalog;

-- 032: Check the call (#1096, spec #1095; GLOSSARY.md "Recorded call", "Call summary", "Waiting for you to
-- check"). Every Recorded call filed from now on waits for its salesperson's check, and Claude's next step
-- waits with it (bd/call_check.py, bd/call_summary.py):
--
--   * call_checks: one row per Recorded call, keyed by the call and deleted with it, like call_summary_runs
--     and call_recordings. A call WAITS while accepted_at is null and is CHECKED once it is set; accepted_by
--     is who pressed Accept, null when nobody did (this file's rows, a recording with no speech). edited_at
--     and edited_by are who last edited the call's summary, held step or transcript (#1097), and
--     first_transcript is the transcript as it was before its first edit, kept once. A call with no row is
--     not a Recorded call and has no check.
--   * every Recorded call already in the CRM (both providers: the Call recorder's 'treadwell-recorder' and
--     Record a Call's 'record-a-call') gets a row marked checked by nobody, at the time this file runs, so
--     only calls filed after the release wait (settled with Hanz, Q7).
--   * ai_recommendations.status gains 'held': Claude's step on a call that waits. It reaches nothing (not
--     the contact, not This Week, not the suggestion under a person's step, no bell) until Accept applies it
--     by Option B. `promised` keeps whether the contact asked for that day, which Option B reads at Accept.
--     ai_recommendations_held_idx finds a call's held step: every timeline row and Interaction answer looks it
--     up by the call (serialize.INTERACTION_SELECT), and the table had only its (contact_id, status) index.
--
-- ADDITIVE ONLY: a new table, one new column with a default, a check that allows one more value and a partial
-- index. No existing row is changed or deleted, so a rollback is going back to the old code (it never reads
-- a held row: every reader asks for 'pending' or 'confirmed'). grants.sql walks the catalog, so bd_app's
-- privileges need no change. tests/test_bd_migrate_032_call_checks.py.
create table call_checks (
  interaction_id    bigint primary key references interactions (id) on delete cascade,
  accepted_at       timestamptz,
  accepted_by       bigint references users (id),
  edited_at         timestamptz,
  edited_by         bigint references users (id),
  first_transcript  text,
  created_at        timestamptz not null default bd_now(),
  constraint call_checks_accepted_by_check check (accepted_by is null or accepted_at is not null),
  constraint call_checks_edited_by_check check (edited_by is null or edited_at is not null)
);
create index call_checks_waiting_idx on call_checks (interaction_id) where accepted_at is null;

insert into call_checks (interaction_id, accepted_at)
select i.id, bd_now() from interactions i where i.provider in ('treadwell-recorder', 'record-a-call')
on conflict (interaction_id) do nothing;

alter table ai_recommendations add column promised boolean not null default false;
alter table ai_recommendations drop constraint ai_recommendations_status_check;
alter table ai_recommendations add constraint ai_recommendations_status_check
  check (status in ('pending', 'confirmed', 'changed', 'dismissed', 'held'));
create index ai_recommendations_held_idx on ai_recommendations (interaction_id) where status = 'held';
