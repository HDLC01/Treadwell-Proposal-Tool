-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file touches in schema bd.
set local search_path = bd, pg_catalog;

-- 027: BD search suggestions (#1066, spec #1064; GLOSSARY.md "Nightly search", "Unconfirmed email",
-- "Unconfirmed phone"). The Nightly search (a later ticket, #1069) runs Find email's own search for a
-- contact missing an email or a phone, with nobody pressing it, and puts its best result into the empty
-- field as an Unconfirmed email or phone. A person then presses Confirmed or Wrong, remove.
--
--   * find_runs.automatic: true for a run the Nightly search queued. An automatic run has no starter
--     (started_by is null), so it never counts in anyone's 50 a day or 5 a minute (find_email
--     _check_limits counts runs by started_by).
--   * One automatic search per contact (settled question 2): at most ONE automatic run that finished
--     (state done) per contact, the partial unique index below. A failed or stopped automatic run does
--     not use up the contact's search, so failed ones are allowed beside it; the worker caps the tries.
--     The worker (#1069) checks for a finished one before it queues another, and turns this index's
--     violation into a failed run, so a run is never left stuck in 'running' (find_runs_one_open_idx).
--   * found_details.status gains 'filled': the Found detail the Nightly search put into the contact's
--     field. Whether the field is unconfirmed is worked out, never stored on the contact: a contact's
--     Email (lower case) or Phone (E.164, contacts.phone_e164) equal to a 'filled' detail of that kind is
--     unconfirmed (serialize.CONTACT_SELECT), so any writer of a different value ends it on its own.
--     Confirmed sets the detail to 'used'; Wrong, remove sets it to 'not_them' and empties the field.
--
-- ADDITIVE ONLY: one new column with a constant default (every run already there reads false: a person
-- pressed it), one new index, one more value allowed in an existing check (only an email or a phone may be
-- 'filled', never a profile link), and an index for the lookup.
-- It applies to a database holding live rows and keeps every one; no row is rewritten. grants.sql walks
-- the catalog, so bd_app's privileges need no change. tests/test_bd_migrate_027_search_suggestions.py.
alter table find_runs
  add column automatic boolean not null default false,
  add constraint find_runs_automatic_no_starter_check check (not automatic or started_by is null);
create unique index find_runs_one_automatic_idx on find_runs (contact_id) where automatic and state = 'done';

alter table found_details drop constraint found_details_status_check;
alter table found_details
  add constraint found_details_status_check check (status in ('shown', 'used', 'not_them', 'filled')),
  add constraint found_details_filled_kind_check check (status <> 'filled' or kind in ('email', 'phone'));
create index found_details_filled_idx on found_details (contact_id, kind) where status = 'filled';
