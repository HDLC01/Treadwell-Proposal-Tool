-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates in schema bd.
set local search_path = bd, pg_catalog;

-- 033: Custom cadence (#1107, spec #1106; GLOSSARY.md "Custom cadence", "Return week"). Custom cadence on
-- This Week takes a company's row off this week's list and names the week it comes back: its RETURN WEEK.
-- In that week the Friday batch puts the company on the list for sure, whatever its score; after that week
-- the usual schedule picks up again (one date, no lasting change). Nothing is emailed or sent.
--
--   * return_weeks: ONE return week per company and list owner (a This Week row is one salesperson's week at
--     one company, so the date belongs to the company on that salesperson's list; another salesperson who
--     owns someone at the same company is not affected). week_start is the Monday of the return week
--     (Central). early_from is the Monday from which the company is scored normally again before its return
--     week: a next step or promised call a PERSON saved after the date was chosen, dated in an earlier week
--     (bd/return_weeks.py). contact_id is the person whose row or page it was chosen on (the history line
--     goes on their timeline; deleting them keeps the date). set_by / set_at: who chose it and when.
--     old_steps: the next step and promise dates the company's people on that list had when the date was
--     chosen, {"<contact id>": ["YYYY-MM-DD" or null, ...]}. A save that sends one of those again (a step's
--     wording edited, the Undo of "Clear next step") is not a step set after the date and lets nothing back.
--     prev: the return week this choice replaced, {"week_start", "early_from", "old_steps"}, else null, so
--     Undo puts it back as it was.
--     The Friday batch of the return week deletes the row once that week's list has the company's row (or
--     cannot have it: then a history line says it was dropped). Deleting the company deletes its rows.
--   * tasks.custom_cadence: the task was taken off with Custom cadence (status snoozed, snoozed_until its
--     return week's Monday), so This Week reads "Back the week of <date>" rather than "Not this week".
--   * tasks.return_row: the task is a return week's guaranteed row (the Friday batch put it on the list
--     because the salesperson chose this week). A forced re-run moves an open one to the new batch, as it
--     moves carried copies.
--
-- ADDITIVE ONLY: a new table and two new task columns with a default of false. No existing row changes
-- meaning, so going back to the old code is a rollback (the cut-over's reverse copy does not carry them:
-- a rollback loses the return weeks and both marks, bd/ops/cutover.py). grants.sql walks the catalog, so
-- bd_app's privileges need no change. tests/test_bd_migrate_033_custom_cadence.py.
create table return_weeks (
  company_id  bigint not null references companies (id) on delete cascade,
  owner_id    bigint not null references users (id),
  week_start  date not null,
  early_from  date,
  contact_id  bigint references contacts (id) on delete set null,
  set_by      bigint references users (id),
  set_at      timestamptz not null default bd_now(),
  old_steps   jsonb not null default '{}'::jsonb,
  prev        jsonb,
  primary key (company_id, owner_id),
  constraint return_weeks_week_start_check check (extract(isodow from week_start) = 1),
  constraint return_weeks_early_from_check check (
    early_from is null or (extract(isodow from early_from) = 1 and early_from < week_start))
);
create index return_weeks_owner_week_idx on return_weeks (owner_id, week_start);

alter table tasks add column custom_cadence boolean not null default false;
alter table tasks add column return_row boolean not null default false;
