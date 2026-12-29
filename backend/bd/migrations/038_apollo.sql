-- Applied only by backend/bd/migrate.py or by the generated BD part of
-- backend/staging/schema_pg.sql, each inside ONE transaction, so the SET LOCAL below puts every
-- object this file creates or changes in schema bd.
set local search_path = bd, pg_catalog;

-- 038: Apollo in the Nightly search (#1146, spec #1144). The schema only: nothing reads it yet. 037 is kept
-- for Company history.
--
--   * found_details.provider: who brought the result back, 'claude' (every row already there) or 'apollo'.
--     The columns after it are Apollo's alone and stay empty on a Claude row:
--       apollo_person_id, match_confidence    Apollo's person and how sure it is of the match
--       email_status, phone_type, do_not_call what Apollo says of the email or the number
--       employer_name, employer_domain        where Apollo says the person works
--       moved                                 that employer is not the contact's company. A moved value is
--                                             never 'filled'.
--       moved_dismissed_by / _at              Not right: who pressed it on a moved row, and when
--     An Apollo row's source_url is the Apollo person record link, under 018's check.
--   * find_runs.apollo_queued: true for a run queued by Apollo's order. It does not count in the Nightly
--     search's 10 a night, and only such a run may carry an empty `wanted` (Claude is asked for nothing).
--     Such a run always says `wanted`: null means every empty field (034), the opposite of nothing.
--   * apollo_lookups: one row per Apollo lookup, and the tool's own credit count. `night` is the Central date;
--     the week's and the month's spend are sums over it. credits_charged is null until the answer settles
--     the cost; until then the reserved credits count. came_back holds fixed words only. A phone arrives
--     later: request_id, request_state and give_up_at follow it.
--     Delete for good keeps the row, because the credits were still spent: the contact and found detail
--     links are emptied by their foreign keys.
--   * apollo_state: ONE row (id 1), made by whoever first needs it: a stop (until when, and why) and when
--     the catch-up group was fixed.
--   * apollo_catch_up: the catch-up group, fixed once (fixed_at), each contact looked up once (looked_up_at).
--
-- ADDITIVE AND SAFE ON A LIVE DATABASE: new columns with a constant default or none (every row already there
-- reads 'claude', false or null), checks every existing row passes, one check relaxed, three new empty tables.
-- It keeps every row and rewrites none. grants.sql walks the catalog, so bd_app's privileges need no change.
-- "if not exists" / "if exists" throughout, so a hand re-run on prod at promotion is harmless.
-- tests/test_bd_migrate_038_apollo.py.
alter table found_details
  add column if not exists provider text not null default 'claude',
  add column if not exists apollo_person_id text,
  add column if not exists email_status text,
  add column if not exists phone_type text,
  add column if not exists do_not_call boolean not null default false,
  add column if not exists match_confidence text,
  add column if not exists employer_name text,
  add column if not exists employer_domain text,
  add column if not exists moved boolean not null default false,
  add column if not exists moved_dismissed_by bigint references users (id),
  add column if not exists moved_dismissed_at timestamptz;

alter table found_details
  drop constraint if exists found_details_provider_check,
  drop constraint if exists found_details_apollo_only_check,
  drop constraint if exists found_details_moved_check,
  drop constraint if exists found_details_apollo_length_check;
alter table found_details
  add constraint found_details_provider_check check (provider in ('claude', 'apollo')),
  add constraint found_details_apollo_only_check check (
    provider = 'apollo' or (
      apollo_person_id is null and email_status is null and phone_type is null and not do_not_call
      and match_confidence is null and employer_name is null and employer_domain is null and not moved
      and moved_dismissed_by is null and moved_dismissed_at is null)),
  add constraint found_details_moved_check check (
    (not moved or status <> 'filled')
    and (moved or (moved_dismissed_by is null and moved_dismissed_at is null))),
  add constraint found_details_apollo_length_check check (
    length(apollo_person_id) <= 100 and length(email_status) <= 40 and length(phone_type) <= 40
    and length(match_confidence) <= 40 and length(employer_name) <= 300 and length(employer_domain) <= 300);

alter table find_runs
  add column if not exists apollo_queued boolean not null default false;
alter table find_runs
  drop constraint if exists find_runs_apollo_queued_automatic_check,
  drop constraint if exists find_runs_wanted_check;
alter table find_runs
  add constraint find_runs_apollo_queued_automatic_check check (not apollo_queued or (automatic and wanted is not null)),
  add constraint find_runs_wanted_check check (
    wanted is null or (automatic and (cardinality(wanted) > 0 or apollo_queued)
                       and wanted <@ array['email', 'phone']::text[]));

create table if not exists apollo_lookups (
  id                bigint generated by default as identity primary key,
  contact_id        bigint references contacts (id) on delete set null,
  night             date not null,
  lookup_group      text not null check (lookup_group in
                      ('this_week', 'catch_up', 'everyone_else', 'trial', 'copied_from_trial')),
  asked             text[] not null check (cardinality(asked) > 0 and asked <@ array['email', 'phone']::text[]),
  came_back         text[] not null default '{}' check (came_back <@ array[
                      'verified_email', 'guessed_email', 'mobile', 'company_line', 'do_not_call',
                      'may_have_moved', 'low_confidence', 'phone_on_its_way', 'nothing_found']::text[]),
  credits_reserved  integer not null default 0 check (credits_reserved >= 0),
  credits_charged   integer check (credits_charged >= 0),
  apollo_person_id  text check (length(apollo_person_id) <= 100),
  request_id        text check (length(request_id) <= 200),
  request_state     text check (request_state in ('on_its_way', 'arrived', 'gave_up')),
  give_up_at        timestamptz,
  email_detail_id   bigint references found_details (id) on delete set null,
  phone_detail_id   bigint references found_details (id) on delete set null,
  created_at        timestamptz not null default bd_now(),
  updated_at        timestamptz not null default bd_now(),
  constraint apollo_lookups_on_its_way_check check (
    request_state is distinct from 'on_its_way' or (request_id is not null and give_up_at is not null))
);
-- This week's and this month's spend: both are a range of nights.
create index if not exists apollo_lookups_night_idx on apollo_lookups (night);
-- Apollo's own 90-day wait per contact and field (asked and came_back are read from the rows it finds).
create index if not exists apollo_lookups_contact_idx on apollo_lookups (contact_id, night desc);

create table if not exists apollo_state (
  id                 integer primary key default 1 check (id = 1),
  stopped_until      timestamptz,
  stop_reason        text check (length(stop_reason) between 1 and 200),
  catch_up_fixed_at  timestamptz,
  updated_at         timestamptz not null default bd_now(),
  constraint apollo_state_stop_check check ((stopped_until is null) = (stop_reason is null))
);

create table if not exists apollo_catch_up (
  contact_id    bigint primary key references contacts (id) on delete cascade,
  fixed_at      timestamptz not null default bd_now(),
  looked_up_at  timestamptz
);
